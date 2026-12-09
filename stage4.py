"""Run in the Codespace: .venv/bin/python -m uvicorn stage4:app --port 8001"""
import os
from pathlib import Path
from fastapi.responses import FileResponse
from api import create_app
from retail_chat import MODEL, Turn, api_key, respond

database = os.environ.get("RETAIL_DB", "retail.duckdb")
app = create_app(database)
app.version = "0.4"


@app.get("/", include_in_schema=False)
def home():
    return FileResponse(Path(__file__).with_name("chat.html"))


@app.get("/chat/status")
def status():
    return {"model": MODEL, "key_configured": bool(api_key())}


@app.post("/chat", summary="通过 DeepSeek 解析本轮中文问数")
def chat(turn: Turn):
    return respond(turn, database)
