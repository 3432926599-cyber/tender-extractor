# -*- coding: utf-8 -*-
"""在内存副本上挂批注；源文件只读，绝不 save 回去。"""
import io


def build_annotated_docx(doc, blocks, fields, objectives):
    by_idx = {b.idx: b for b in blocks}
    notes = {}
    for f in fields:
        p = f["source"]["para"]
        if f["verification"] == "verified" and p:
            notes.setdefault(p, []).append(f"【{f['key']}】{f['value']}")
    for o in objectives:
        p = o["source"]["para"]
        if p:
            notes.setdefault(p, []).append(f"【客观评分项·{o['name']}】{o['score']:g}分")

    count = 0
    for idx, texts in notes.items():
        block = by_idx.get(idx)
        if not block or block.element is None:
            continue
        runs = list(block.element.runs)
        if not runs:
            continue
        for text in texts:
            doc.add_comment(runs=runs, text=text, author="标书信息提取", initials="BI")
            count += 1

    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue(), count
