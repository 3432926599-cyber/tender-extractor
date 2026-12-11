# -*- coding: utf-8 -*-
"""真实标书评测：逐份跑 extract，保存结构化结果到 eval_result.json。"""
import sys, os, json, time
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "web_publish"))
from parser import load_docx
from extractor import extract
from config import AI_KEY, AI_BASE, AI_MODEL

HERE = os.path.dirname(__file__)
FILES = [
    ("T01", "T01_询比文件.docx"),
    ("T02", "T02_某通信运营商甲公司短信通道询比.docx"),
    ("T03", "T03_某通信运营商湖南公司某医疗保障局.docx"),
    ("T04", "T04_某航空公司5G短信通道.docx"),
    ("T05", "T05_某保险机构重庆短信平台.docx"),
    ("T06", "T06_某消费金融机构短信服务.docx"),
    ("T07", "T07_非9XXXX短信框架.docx"),
]

# 支持只跑指定标书：python run_eval.py T06 T07；不带参数跑全量
only = set(sys.argv[1:])
if only:
    FILES = [(t, f) for t, f in FILES if t in only]

out_path = os.path.join(HERE, "eval_result.json")
if only and os.path.exists(out_path):
    with open(out_path, encoding="utf-8") as fp:
        out = json.load(fp)
else:
    out = {}

for tid, fn in FILES:
    path = os.path.join(HERE, fn)
    doc, blocks = load_docx(path)
    t0 = time.time()
    try:
        d = extract(blocks, AI_KEY, AI_BASE, AI_MODEL)
        elapsed = round(time.time() - t0, 1)
        out[tid] = {
            "file": fn,
            "blocks": len(blocks),
            "elapsed": elapsed,
            "reviewCount": d.get("reviewCount"),
            "objectiveCount": len(d.get("objectiveItems", [])),
            "fields": [
                {"key": f["key"], "id": f["id"], "value": f["value"],
                 "verification": f["verification"],
                 "para": f["source"]["para"], "quote": f["source"]["quote"]}
                for f in d["fields"]
            ],
        }
        v = sum(1 for f in d["fields"] if f["verification"] == "verified")
        print(f"{tid}: {elapsed}s | {v}/9 verified | 复核{d.get('reviewCount')}", flush=True)
    except Exception as e:
        out[tid] = {"file": fn, "error": f"{type(e).__name__}: {e}"}
        print(f"{tid}: ERROR {e}", flush=True)
    # 每份之间稍作停顿，降低服务端排队概率
    time.sleep(3)

with open(out_path, "w", encoding="utf-8") as fp:
    json.dump(out, fp, ensure_ascii=False, indent=2)
print("已保存 eval_result.json", flush=True)
