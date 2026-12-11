# -*- coding: utf-8 -*-
"""最小回归：锚定 / 防幻觉 / 重试 / 缺失字段 / 批注零改动 / 接口契约。"""
import asyncio
import io
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PUB = ROOT / "web_publish"
sys.path.insert(0, str(PUB))

from docx import Document
from parser import load_docx
from extractor import extract, AIError
from commenter import build_annotated_docx

LINES = [
    "XX智慧园区运维服务项目", "第一章 询比公告",
    "项目名称：XX智慧园区运维服务项目", "项目预算：120万元",
    "最高响应限价：115万元，单价限价5000元/人月",
    "开标时间：2026年12月20日14:30（电子标）",
    "成交供应商规则：N＞5家时选3家，按50%、30%、20%比例分配；N=5家时选2家",
    "结算周期：每3个月结算一次", "本项目无需缴纳投标保证金",
    "第二章 评审办法", "综合评分法，总分100分，商务部分10分、技术部分70分、价格部分20分",
    "价格评分：取有效报价平均值×95%作为基准价；等于基准价得20分；每高1%扣1分；每低1%扣0.5分",
]
VALUES = {
    "purchase": ("XX智慧园区运维服务项目", "项目名称：XX智慧园区运维服务项目"),
    "winners": ("3家（N＞5家时，按50%、30%、20%比例分配）", "N＞5家时选3家，按50%、30%、20%比例分配"),
    "bidOpen": ("2026年12月20日14:30（电子标）", "2026年12月20日14:30（电子标）"),
    "budget": ("120万元", "项目预算：120万元"),
    "ceiling": ("最高响应限价115万元，单价限价5000元", "最高响应限价：115万元，单价限价5000元/人月"),
    "settlement": ("每3个月结算一次", "结算周期：每3个月结算一次"),
    "deposit": ("本项目不需要", "本项目无需缴纳投标保证金"),
    "scoring": ("综合评分法，总分100分；商务部分10分、技术部分70分、价格部分20分", "综合评分法，总分100分"),
    "priceRule": ("基准价法；取有效报价平均值×95%作为基准价；等于基准价得20分。", "基准价"),
}

ok = True
def check(label, cond):
    global ok
    ok &= bool(cond)
    print(("PASS  " if cond else "FAIL  ") + label)


def sample_path(td, with_objective=True):
    p = Path(td) / "s.docx"
    d = Document()
    for line in LINES:
        d.add_paragraph(line)
    if with_objective:
        t = d.add_table(rows=1, cols=3)
        for c, v in zip(t.rows[0].cells, ["业绩经验", "提供近三年合同证明", "6.0"]):
            c.text = v
    d.save(str(p))
    return p


def find_idx(blocks, needle):
    return next(b.idx for b in blocks if needle in b.text)


def make_chat(blocks, override=None, retry_override=None, drop=()):
    override = override or {}
    calls = []

    def chat(prompt):
        calls.append(prompt)
        is_retry = "上一轮有字段没抽好" in prompt
        cfg = (retry_override if is_retry else override) or {}
        fields = {}
        for fid, (value, quote) in VALUES.items():
            if fid in drop and not is_retry:
                continue
            v, q = cfg.get(fid, (value, quote))
            fields[fid] = {"para": find_idx(blocks, quote.split("：")[0][:4]),
                           "quote": q, "value": v}
        out = {"fields": fields}
        if not is_retry:
            out["objectives"] = [{"name": "业绩经验", "score": 6,
                                  "para": find_idx(blocks, "业绩经验"),
                                  "quote": "业绩经验 | 提供近三年合同证明 | 6.0"}]
        return json.loads(json.dumps(out, ensure_ascii=False))
    chat.calls = calls
    return chat


with tempfile.TemporaryDirectory() as td:
    path = sample_path(td)
    original = path.read_bytes()
    doc, blocks = load_docx(str(path))

    # 1. 正常全量 + 客观项
    r = extract(blocks, "k", "https://x", "m", chat=make_chat(blocks))
    check("9 字段", len(r["fields"]) == 9)
    check("全部 verified", all(f["verification"] == "verified" for f in r["fields"]))
    check("值正确", next(f for f in r["fields"] if f["id"] == "budget")["value"] == "120万元")
    check("客观项 1 条", len(r["objectives"]) == 1 and r["objectives"][0]["score"] == 6)
    check("来源 quote 是原文子串", all(
        f["source"]["quote"] in next(b.text for b in blocks if b.idx == f["source"]["para"])
        for f in r["fields"]))

    # 2. 篡改证据 → 拒绝
    bad = make_chat(blocks, {"budget": ("120万元", "这段文本根本不在原文中")},
                    retry_override={"budget": ("120万元", "这段文本根本不在原文中")})
    r = extract(blocks, "k", "https://x", "m", chat=bad)
    bf = next(f for f in r["fields"] if f["id"] == "budget")
    check("篡改证据被拒且标未找到", bf["verification"] == "not_found" and bf["source"]["para"] == 0)

    # 3. 幻觉数字 → 拒绝
    bad = make_chat(blocks, {"budget": ("9999万元", "项目预算：120万元")},
                    retry_override={"budget": ("9999万元", "项目预算：120万元")})
    r = extract(blocks, "k", "https://x", "m", chat=bad)
    check("原文没有的数字被拒", next(f for f in r["fields"] if f["id"] == "budget")["verification"] == "not_found")

    # 4. 结论字段证据不相关 → 拒绝
    bad = make_chat(blocks, {"deposit": ("本项目不需要", "XX智慧园区运维服务项目")},
                    retry_override={"deposit": ("本项目不需要", "XX智慧园区运维服务项目")})
    r = extract(blocks, "k", "https://x", "m", chat=bad)
    check("保证金证据不相关被拒", next(f for f in r["fields"] if f["id"] == "deposit")["verification"] == "not_found")

    # 5. 首轮缺失 → 定向重试救回
    chat = make_chat(blocks, drop=("budget",))
    r = extract(blocks, "k", "https://x", "m", chat=chat)
    check("失败字段触发重试", len(chat.calls) == 2)
    check("重试救回字段", next(f for f in r["fields"] if f["id"] == "budget")["verification"] == "verified")

    # 6. 缺失字段不重试也标未找到
    chat = make_chat(blocks, drop=("budget",), retry_override={"budget": ("999万元", "不在原文")})
    r = extract(blocks, "k", "https://x", "m", chat=chat)
    check("原文确无标未找到", next(f for f in r["fields"] if f["id"] == "budget")["verification"] == "not_found")
    check("未找到字段不进正文值", next(f for f in r["fields"] if f["id"] == "budget")["value"].startswith("未在本文件"))

    # 7. 批注副本：源文件零改动
    from commenter import build_annotated_docx
    raw, n = build_annotated_docx(doc, blocks, r["fields"], r["objectives"])
    check("批注副本非空", len(raw) > 1000 and n >= 0)
    check("源文件字节零改动", path.read_bytes() == original)

print("\n" + ("ALL PASS" if ok else "HAS FAILURES"))
raise SystemExit(0 if ok else 1)
