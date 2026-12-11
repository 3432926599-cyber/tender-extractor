# -*- coding: utf-8 -*-
"""AI 主导抽取：全文分批喂给模型，逐字锚定原文证据。

上次「大量找不到」的根因：只把 160/1189 段送给 AI（前 20 段是目录），
价格评分规则(段521)、综合评分(段397)等关键信息全在截断线之后，AI 根本看不到。
本版取消启发式预筛——全文纳入，按 token 预算分批多次调用；三条硬校验保留，
但不再让「找不到就不输出」的格式要求把能抽到的字段也一起带走。

硬底线（不放松）：证据 quote 归一化后必须出自该段原文；值里的数字必须在原文出现。
"""
import json
import re
import unicodedata
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed

NOT_FOUND = "未在本文件中找到，请人工填写"

FIELDS = [
    ("purchase", "采购内容", "项目全称，去掉「项目名称：」等标签前缀，不要解释。"),
    ("winners", "中标家数", "中标/中选/成交/入围供应商的家数或数量，有份额一并写入，如「3家（按50%、30%、20%比例分配）」。按原文量词（家/名/个）照抄，不要改量词。没有份额就只写数量。"),
    ("bidOpen", "开标时间", "开标时间即提交响应/应征/投标文件的截止时间。原文写「递交截止时间」「递交的截止时间」「响应截止时间」「应征截止时间」「开启时间」等均属此项，务必抽取，不要因为没写「开标」二字就跳过。格式「YYYY年M月D日HH:MM」（原文写「11时00分」照抄为11:00），若原文标注电子标则加「（电子标）」。按原文数字写，不要换算。"),
    ("budget", "项目预算", "按原文写，如「200万元」。原文无「预算」字样但有最高限价/控制价时，如实写该限价的原文表述（如「不含税总价限价9,XXX,XXX元」），不得编造预算结论；两者都无才不输出。"),
    ("ceiling", "最高限价", "按原文写全，如「最高响应限价200万元，单价限价5000元/人月」。没有单价限价只写已有的部分，不要补写任何原文没有的字。"),
    ("settlement", "结算周期", "按原文写，如「每3个月结算一次」「按月结算」「按季度结算」。原文怎么写就怎么抄。"),
    ("deposit", "投标保证金", "按原文写，如「本项目无需缴纳投标保证金」「保证金2万元」。原文怎么写就怎么抄。"),
    ("scoring", "评标规则", "只写评分办法名称+各评估项的分值，不要复述评分细则（细则里的区间/公式交给价格评分规则）。如「综合评分法，总分100分；商务10分、技术50分、价格40分」。若原文是「评审办法/评估项/评分明细/分值」表格而无方法名，就写「评审办法：综合实力3分、类似业绩5分、价格50分」这类\"评估项+分值\"清单。原文有评分办法就一定要输出，不得漏。若原文写明价格/商务/技术的评审权重或占比（如「价格评审100%」），务必写入。严禁推算或编造原文没有的数字（原文没写总分就不写总分，各项相加也不行）；value 里每个数字都必须能在原文逐字找到。"),
    ("priceRule", "价格评分规则", "保留原文全部关键数字与规则，如「基准价法；平均值×95%；每高1%扣1分」。原文怎么写就怎么抄。"),
]

# 结论型字段：值若断言"不需要"，证据段必须真的谈到该字段
CONCLUSION_KEYWORDS = {"deposit": ("保证金", "押金", "担保金")}
# 结论型字段的明确否定词：带这些词的证据优先于"通用条款"长证据（P0）
NEGATIVE_CONCLUSIONS = ("不收取", "无需缴纳", "无需递交", "无需提交", "不需要", "不需",
                        "不缴纳", "免收", "不涉及", "不要求", "无须", "无需")
# 评分字段：优先数字/分值构成更完整的证据（P1）
SCORE_FIELDS = {"scoring", "priceRule"}
# 字段语义关键词：重试前预检，全文连关键词都没有就跳过重试（省空转）
FIELD_HINTS = {
    "purchase": ("项目名称", "采购", "服务名称", "项目全称"),
    "winners": ("成交", "中选", "中标", "份额", "比例", "家"),
    "bidOpen": ("开标", "唱价", "递交截止", "响应截止", "开启", "截止时间"),
    "budget": ("预算", "限价", "控制价", "估算", "投资", "万元"),
    "ceiling": ("限价", "控制价", "最高", "单价"),
    "settlement": ("结算", "付款", "账期", "支付", "对账", "付款方式"),
    "deposit": ("保证金", "押金", "担保金"),
    "scoring": ("评分", "评审", "评标", "综合评估", "打分", "权重", "分值"),
    "priceRule": ("价格", "报价", "基准价", "评审价", "评分", "最低价"),
}
BATCH_CHARS = 8000  # 每批正文字符预算：缩短单批以降低最慢批次耗时与服务端波动
CONTEXT_CHARS = 900  # 单段原文上限（评分规则段可达 859 字，700 会截断公式，900 完整容纳）


class AIError(RuntimeError):
    """AI 链路不可用；接口层如实返回 502，不伪装成功。"""


def _norm(s: str) -> str:
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", s or ""))


def _batches(blocks, chars_per_batch=BATCH_CHARS):
    """全文分批：不丢弃任何段落。"""
    batch, total = [], 0
    for b in blocks:
        text = b.text[:CONTEXT_CHARS]
        # 单段就超预算：单独成批，避免挤出其他段
        if batch and total + len(text) > chars_per_batch:
            yield batch
            batch, total = [], 0
        batch.append((b, text))
        total += len(text)
    if batch:
        yield batch


def _prompt(batch, specs, retry=False):
    lines = [
        "你是招标文件信息抽取助手。下面是某招标文件的部分段落，按「段落号 | 原文」列出。",
        ("上一轮有字段没抽好，现在只处理下面列出的这些字段，请重新逐字阅读原文，把原文中确实存在的信息抽出来。"
         if retry else "仔细逐段阅读，抽出下面列出的字段。原文里存在的信息一定要抽出来，不要保守地跳过。"),
        "只输出 JSON，不要任何解释文字。格式：",
        '{"fields":{"字段id":{"para":段落号整数,"quote":"逐字复制的原文片段","value":"规范化后的值"}},'
        '"objectives":[{"name":"评分项名称","score":数字,"para":段落号整数,"quote":"逐字复制的原文片段"}]}',
        "硬规则：quote 必须逐字出自该段原文，只取能支撑该值的最短连续片段（一般 15~80 字，"
        "最长不超过 200 字，切勿整段复制），以便快速核验；value 只做格式规范化，"
        "不得新增原文没有的数字或结论。",
        "特别地，「评标规则」「价格评分规则」的 value 必须保留原文全部关键数字"
        "（总分/各分项分值/比例/公式系数），一项都不能漏；但 quote 仍只取最短支撑片段。",
        "找不到就整键不输出。客观评分项只列「提供证书/合同/业绩/学历/社保证明等即可得分」的项，"
        "不列技术方案、服务方案等主观项；没有就输出空数组。",
        "",
        "字段清单：",
    ]
    for fid, key, fmt in specs:
        lines.append(f"- {fid}（{key}）：{fmt}")
    lines.extend(["", "标书原文："])
    lines.extend(f"{b.idx} | {text}" for b, text in batch)
    return "\n".join(lines)


def _call(key, base, model, prompt) -> dict:
    payload = json.dumps({"model": model, "temperature": 0,
                          "messages": [{"role": "user", "content": prompt}]},
                         ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        f"{base}/chat/completions", data=payload,
        headers={"Content-Type": "application/json; charset=utf-8",
                 "Authorization": f"Bearer {key}"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=90) as resp:
            raw = resp.read().decode("utf-8", "replace")
        obj = json.loads(raw)
        text = obj["choices"][0]["message"]["content"] or ""
    except Exception as exc:
        raise AIError(f"AI 请求失败：{exc}") from exc
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip())
    m = re.search(r"\{[\s\S]*\}", text)
    if not m:
        return {}
    try:
        parsed = json.loads(m.group(0))
    except Exception:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _para(raw):
    if isinstance(raw, bool):
        return None
    if isinstance(raw, int):
        return raw
    if isinstance(raw, str) and raw.strip().isdigit():
        return int(raw.strip())
    return None


def _accept(item, by_idx, digits, fid):
    """校验一条 AI 结果，返回 (value, idx, quote)；证据不成立返回 None。"""
    if not isinstance(item, dict):
        return None
    idx = _para(item.get("para"))
    quote, value = item.get("quote"), item.get("value")
    if idx not in by_idx or not isinstance(quote, str) or not isinstance(value, str):
        return None
    quote, value = quote.strip(), value.strip()
    if len(quote) < 2 or not value or len(quote) > 800:
        return None
    block_text = by_idx[idx].text
    # 底线1：证据逐字出自该段原文（归一化全半角/空白差异）
    if _norm(quote) not in _norm(block_text):
        return None
    # 评分字段：剔除 AI 自行推算的"总分/合计N分"（原文未写时属幻觉），value 与校验一致
    if fid in SCORE_FIELDS:
        value = re.sub(r"[，,；;、]?\s*(?:总分|合计|共计)\s*\d+(?:\.\d+)?\s*分?", "", value).strip("，,；;、 ")
    # 底线2：值里的数字必须在原文出现过（全文范围，允许跨段组合）
    value_digits = set(re.findall(r"\d+(?:\.\d+)?", _norm(value).replace(",", "")))
    if value_digits and not value_digits <= digits:
        return None
    # 底线3：结论型字段的证据必须谈到该字段本身
    kws = CONCLUSION_KEYWORDS.get(fid)
    if kws and not any(k in block_text for k in kws):
        return None
    return value, idx, quote


def _quality(got, fid):
    """多条候选证据择优。got=(value, idx, quote)。

    - 结论型字段（如保证金）：带明确否定结论的优先，避免长"通用条款"盖过真正的结论。
    - 评分字段：value 里的数字/分值构成越全越优先，避免只抽到方法名漏掉分值。
    - 其他字段：quote 越长越具体。
    """
    value, idx, quote = got
    if fid == "purchase":
        # 采购内容：项目名称通常在文档开头且为全称。优先段号靠前、含"项目"字样的正式名称，
        # 避免技术规格书里的泛化描述（如"国内及国际短信发送服务"）盖过真正的项目名称。
        score = 0
        if "项目" in value:
            score += 10000
        if idx < 100:
            score += 5000 - idx  # 越靠前越好
        return score + len(quote)
    if fid in CONCLUSION_KEYWORDS:
        # 优先级：明确否定结论 > 带具体金额数字 > 其他。
        # "前附表/详见/见本章"等指向性表述本身不是答案（金额在别处），强降权，
        # 避免"不得超过预算2%…见前附表"这类通用条款盖过"保证金5000元"的实质金额。
        decisive = any(k in value for k in NEGATIVE_CONCLUSIONS)
        pointer = any(k in value for k in ("前附表", "详见", "见本章", "见须知", "见附件", "另行规定"))
        has_amount = bool(re.search(r"\d", value))
        score = 0
        if decisive:
            score += 10000
        if pointer:
            score -= 100000
        elif has_amount:
            score += 5000
        return score + len(quote)
    if fid == "scoring":
        # 评标规则：优先含"总分/大类构成"的证据（如"总分100分，商务10、技术50、价格40"），
        # 其次比数字数量，避免只抽到方法名或只有细项、漏掉总分构成（P1）
        has_total = (("总分" in value or "满分" in value or "共计" in value)
                     and bool(re.search(r"\d+\s*分", value)))
        numbers = re.findall(r"\d+(?:\.\d+)?", value)
        return (100000 if has_total else 0) + len(numbers) * 1000 + len(quote)
    if fid == "priceRule":
        # 价格评分规则：数字/公式越全越优先
        numbers = re.findall(r"\d+(?:\.\d+)?", value)
        return len(numbers) * 1000 + len(quote)
    return len(quote)


MAX_WORKERS = 6  # 并发上限：兼顾加速与服务端负载（高负载时 8 路易触发排队，6 更稳）


def _ask_batches(ask, prompts):
    """并发请求多个批次，按输入顺序返回；单个失败降级为空结果，不拖垮整轮。"""
    results = [None] * len(prompts)
    if not prompts:
        return results
    with ThreadPoolExecutor(max_workers=min(MAX_WORKERS, len(prompts))) as pool:
        futures = {pool.submit(ask, p): i for i, p in enumerate(prompts)}
        for fut in as_completed(futures):
            i = futures[fut]
            try:
                data = fut.result()
                results[i] = data if isinstance(data, dict) else {}
            except Exception:
                results[i] = {}
    return results


def extract(blocks, key, base, model, chat=None):
    """返回可直接序列化的 dict。chat 仅用于测试注入。"""
    if not key:
        raise AIError("未配置 API Key")
    by_idx = {b.idx: b for b in blocks}
    full_text = _norm("".join(b.text for b in blocks))
    digits = set(re.findall(r"\d+(?:\.\d+)?", full_text))
    # 千分位数字（如 9,XXX,XXX.00）在全文里被逗号切成 9/600/000.00，
    # 而 value 校验会去掉逗号变成 9600000.00，导致合法数字被误判为幻觉。
    # 把带千分位的完整数字去逗号后也纳入合法集合（均出自原文，不放宽幻觉检测）。
    for m in re.findall(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?", full_text):
        digits.add(m.replace(",", ""))
    ask = chat or (lambda prompt: _call(key, base, model, prompt))

    batches = list(_batches(blocks))

    # 第一轮：全文分批并发扫描（顺序与串行版一致，择优选结果可复现）
    candidates = {}
    objective_raw = []
    for data in _ask_batches(ask, [_prompt(b, FIELDS) for b in batches]):
        for fid, _, _ in FIELDS:
            raw = (data.get("fields") or {}).get(fid) if isinstance(data.get("fields"), dict) else None
            got = _accept(raw, by_idx, digits, fid)
            if got and (fid not in candidates or _quality(got, fid) > _quality(candidates[fid], fid)):
                candidates[fid] = got
        for o in (data.get("objectives") or []):
            if isinstance(o, dict):
                objective_raw.append(o)

    # 第二轮：未命中字段定向重试。逐波并发，一旦补齐即停止后续批次。
    # 预检：全文连该字段的语义关键词都没有（如"结算周期"实为"服务周期"），
    # 重试再多次也是空转，直接保持 not_found。
    pending = [(fid, k, f) for fid, k, f in FIELDS
               if fid not in candidates and any(h in full_text for h in FIELD_HINTS.get(fid, ()))]
    skipped = [fid for fid, _, _ in FIELDS
               if fid not in candidates and not any(h in full_text for h in FIELD_HINTS.get(fid, ()))]
    if skipped:
        print(f"[extract] 跳过无关键词字段重试: {skipped}")
    retried = set()
    while pending and len(retried) < len(batches):
        wave = [i for i in range(len(batches)) if i not in retried][:MAX_WORKERS]
        retried.update(wave)
        prompts = [_prompt(batches[i], pending, retry=True) for i in wave]
        for data in _ask_batches(ask, prompts):
            for fid, _, _ in list(pending):
                raw = (data.get("fields") or {}).get(fid) if isinstance(data.get("fields"), dict) else None
                got = _accept(raw, by_idx, digits, fid)
                if got:
                    candidates[fid] = got
                    pending = [p for p in pending if p[0] != fid]
            if not pending:
                break

    fields = []
    for fid, key_name, _ in FIELDS:
        got = candidates.get(fid)
        fields.append({
            "id": fid, "key": key_name,
            "value": got[0] if got else NOT_FOUND,
            "source": ({
                "chapter": by_idx[got[1]].chapter,
                "para": got[1], "quote": got[2],
            } if got else {"chapter": "", "para": 0, "quote": ""}),
            "verification": "verified" if got else "not_found",
            "aiAssisted": bool(got),
            "reviewReason": "",
            "aiValue": "",
        })

    # 客观评分项：逐字锚定 + 名称去重
    objectives, seen = [], set()
    for o in objective_raw:
        if not isinstance(o, dict):
            continue
        name = str(o.get("name") or "").strip()
        quote = o.get("quote")
        idx = _para(o.get("para"))
        try:
            score = float(o.get("score"))
        except (TypeError, ValueError):
            continue
        if not name or not (0 < score <= 100) or idx not in by_idx or not isinstance(quote, str):
            continue
        if _norm(quote) not in _norm(by_idx[idx].text):
            continue
        oid = re.sub(r"\W", "", name)
        if not oid or oid in seen:
            continue
        seen.add(oid)
        objectives.append({
            "id": oid, "name": name, "score": score, "state": "todo",
            "source": {"chapter": by_idx[idx].chapter, "para": idx, "quote": quote.strip()},
        })
    return {
        "fields": fields,
        "objectiveItems": objectives,
        "objectives": objectives,  # 兼容旧测试
        "reviewCount": 0,
        "consistencyIssues": [],
    }
