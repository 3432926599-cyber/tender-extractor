# -*- coding: utf-8 -*-
"""端到端花销探针：注入带 usage 捕获的 chat，跑每份标书一次完整解析。
系统本身无 token 埋点，历史评测跑无法回溯，此脚本补测真实 token。
"""
import sys, os, json, re, time, urllib.request
HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, "..", "web_publish"))
import extractor as E
from parser import load_docx
from config import AI_KEY, AI_BASE, AI_MODEL

FILES = [
    ("T01", "T01_询比文件.docx"),
    ("T02", "T02_某通信运营商甲公司短信通道询比.docx"),
    ("T03", "T03_某通信运营商湖南公司某医疗保障局.docx"),
    ("T04", "T04_某航空公司5G短信通道.docx"),
    ("T05", "T05_某保险机构重庆短信平台.docx"),
    ("T06", "T06_某消费金融机构短信服务.docx"),
    ("T07", "T07_非9XXXX短信框架.docx"),
]

usage_log = []
def ask_with_usage(prompt):
    payload = json.dumps({"model": AI_MODEL, "temperature": 0,
                          "messages": [{"role": "user", "content": prompt}]},
                         ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        f"{AI_BASE}/chat/completions", data=payload,
        headers={"Content-Type": "application/json; charset=utf-8",
                 "Authorization": f"Bearer {AI_KEY}"}, method="POST")
    with urllib.request.urlopen(req, timeout=90) as resp:
        raw = resp.read().decode("utf-8", "replace")
    obj = json.loads(raw)
    u = obj.get("usage", {}) or {}
    usage_log.append({
        "prompt_tokens": u.get("prompt_tokens", 0),
        "completion_tokens": u.get("completion_tokens", 0),
        "cache_hit": u.get("prompt_cache_hit_tokens", 0),
        "cache_miss": u.get("prompt_cache_miss_tokens", 0),
        "prompt_chars": len(prompt),
    })
    text = obj["choices"][0]["message"]["content"] or ""
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip())
    m = re.search(r"\{[\s\S]*\}", text)
    if not m:
        return {}
    try:
        d = json.loads(m.group(0))
    except Exception:
        return {}
    return d if isinstance(d, dict) else {}

out = {}
for tid, fn in FILES:
    doc, blocks = load_docx(os.path.join(HERE, fn))
    usage_log.clear()
    t0 = time.time()
    try:
        res = E.extract(blocks, AI_KEY, AI_BASE, AI_MODEL, chat=ask_with_usage)
        elapsed = round(time.time() - t0, 1)
        pt = sum(u["prompt_tokens"] for u in usage_log)
        ct = sum(u["completion_tokens"] for u in usage_log)
        hit = sum(u["cache_hit"] for u in usage_log)
        miss = sum(u["cache_miss"] for u in usage_log)
        verified = sum(1 for f in res["fields"] if f["verification"] == "verified")
        out[tid] = {"file": fn, "blocks": len(blocks), "elapsed": elapsed,
                    "calls": len(usage_log), "prompt_tokens": pt,
                    "completion_tokens": ct, "cache_hit": hit, "cache_miss": miss,
                    "verified": verified, "review": res.get("reviewCount")}
        print(f"{tid}: {elapsed}s | calls={len(usage_log)} | in={pt} out={ct} "
              f"cache_hit={hit} | {verified}/9 verified", flush=True)
    except Exception as e:
        out[tid] = {"file": fn, "error": f"{type(e).__name__}: {e}"}
        print(f"{tid}: ERROR {e}", flush=True)
    time.sleep(3)

with open(os.path.join(HERE, "cost_probe_result.json"), "w", encoding="utf-8") as fp:
    json.dump(out, fp, ensure_ascii=False, indent=2)
print("saved cost_probe_result.json", flush=True)
