# -*- coding: utf-8 -*-
"""docx → 有序文本块。全文纳入，不预筛；记录章节用于来源定位。"""
from dataclasses import dataclass
from docx import Document
from docx.oxml.ns import qn
from docx.table import Table
from docx.text.paragraph import Paragraph


@dataclass
class Block:
    idx: int          # 文档顺序号，AI 用它引用证据
    text: str         # 逐字原文（去首尾空白，不改内容）
    chapter: str = "" # 所属章节，仅用于前端展示定位
    element: object = None  # python-docx 对象，仅供批注定位


def load_docx(path: str):
    """返回 (Document, [Block])。表格整行作为一个块，避免份额行被拆散。"""
    doc = Document(path)
    blocks: list[Block] = []
    chapter = ""

    def add(text, element):
        t = text.strip()
        if t:
            blocks.append(Block(len(blocks), t, chapter, element))

    for child in doc.element.body.iterchildren():
        if child.tag == qn("w:p"):
            p = Paragraph(child, doc)
            t = p.text.strip()
            # 章/节标题：更新 chapter（不丢弃该段本身）
            if t and len(t) <= 60:
                import re
                m = re.match(r"^(第[一二三四五六七八九十百\d]+[章节篇]\s*.+)$", t)
                if m:
                    chapter = t
            add(t, p)
        elif child.tag == qn("w:tbl"):
            for row in Table(child, doc).rows:
                cells, seen = [], set()
                for c in row.cells:
                    t = c.text.strip()
                    if t and t not in seen:
                        seen.add(t)
                        cells.append(t)
                anchor = next((c.paragraphs[0] for c in row.cells
                               if c.text.strip() and c.paragraphs), None)
                add(" | ".join(cells), anchor)
    return doc, blocks
