import os

# 凭据只从环境变量读取；公开仓库不内置任何 API Key。
#   TENDER_AI_API_KEY  — 必填，服务端持有，绝不下发浏览器
#   TENDER_AI_BASE_URL — 可选，OpenAI 兼容接口地址，默认 DeepSeek
#   TENDER_AI_MODEL    — 可选，默认 deepseek-flash
# 线上实例由部署环境注入 Key；本地开发可复制 .env.example 后自行设置环境变量。
# 实测（2026-12）：智谱 GLM 免费档（4.7-flash 拥塞 429 / 4.5-flash 长文本超时+限流）
# 不适用于本项目的长文本并发抽取，保持 DeepSeek 默认。
AI_KEY = os.getenv("TENDER_AI_API_KEY", "").strip()
AI_BASE = os.getenv("TENDER_AI_BASE_URL", "https://api.deepseek.com").strip().rstrip("/")
AI_MODEL = os.getenv("TENDER_AI_MODEL", "deepseek-flash").strip()
