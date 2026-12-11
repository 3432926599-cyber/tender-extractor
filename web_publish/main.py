# -*- coding: utf-8 -*-
"""唯一入口：上传 docx → AI 全文抽取 → 返回邮件正文数据与批注副本。"""
import base64
import os
import tempfile
from pathlib import Path

from fastapi import FastAPI, UploadFile, File, Form, HTTPException
from fastapi.staticfiles import StaticFiles

from config import AI_KEY, AI_BASE, AI_MODEL
from parser import load_docx
from extractor import extract, AIError
from commenter import build_annotated_docx

app = FastAPI(title="标书信息提取")
HERE = Path(__file__).resolve().parent
CONCLUSIONS = [
    "排除主观评分因素，预计我方扣X分，主要来自客观评分项，具体以勾选结果为准。",
    "技术部分主观评分占比较高，后续还需结合技术方案、平台能力及相关证明材料进一步评估，以明确我方整体竞争力。",
]


@app.get("/api/config")
async def client_config():
    """线上版服务端内置 Key：前端据此隐藏配置面板，访问者无需填写。"""
    return {
        "serverKeyConfigured": bool(AI_KEY),
        "baseUrl": AI_BASE,
        "model": AI_MODEL,
    }


@app.post("/api/parse")
async def parse(
    file: UploadFile = File(...),
    aiEnabled: str = Form("true"),
    aiBaseUrl: str = Form(""),
    aiApiKey: str = Form(""),
    aiModel: str = Form(""),
):
    name = file.filename or ""
    if not name.lower().endswith(".docx"):
        raise HTTPException(status_code=400, detail="仅支持 .docx 文件")

    # 前端填的 Key 优先，服务端内置 Key 兜底
    key = (aiApiKey or "").strip() or AI_KEY
    base = (aiBaseUrl or "").strip() or AI_BASE
    model = (aiModel or "").strip() or AI_MODEL
    if not key:
        raise HTTPException(status_code=400, detail="未配置 API Key，无法解析")

    tmp = ""
    try:
        with tempfile.NamedTemporaryFile(suffix=".docx", delete=False) as f:
            tmp = f.name
            f.write(await file.read())
        doc, blocks = load_docx(tmp)
        try:
            data = extract(blocks, key, base, model)
        except AIError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

        data.update({
            "fileName": name,
            "conclusions": list(CONCLUSIONS),
            "mode": "ai_primary",
            "modeNote": ("AI 主导抽取已启用：全文逐段送AI识读（不再预先截取段落），"
                         "每条值都锚定到原文证据。未在本文件出现的字段显示「未找到」，请人工填写。"),
            "annotatedDoc": "",
            "annotatedName": f"{Path(name).stem}_批注版.docx",
            "annotatedCount": 0,
            "annotationError": "",
        })
        try:
            raw, n = build_annotated_docx(doc, blocks, data["fields"], data.get("objectiveItems", []))
            data["annotatedDoc"] = base64.b64encode(raw).decode("ascii")
            data["annotatedCount"] = n
        except Exception as exc:
            data["annotationError"] = str(exc)[:120]
        return data
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"解析失败：{exc}") from exc
    finally:
        if tmp and os.path.exists(tmp):
            os.remove(tmp)


@app.get("/api/health")
async def health():
    return {"status": "ok"}


app.mount("/", StaticFiles(directory=str(HERE / "static"), html=True), name="static")


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=int(os.getenv("PORT", "3000")))
