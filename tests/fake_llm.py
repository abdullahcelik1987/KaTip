"""Testler için OpenAI uyumlu sahte LLM sunucusu."""
from __future__ import annotations

import json
import socket
import threading
import time

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

CANNED = {
    "suggested_title": "Veri Ambarı Geçiş Planı",
    "suggested_tags": ["Mimari", "#veri ambari"],
    "summary": "Snowflake geçişi değerlendirildi.",
    "references": ["PRJ-1024"],
    "decisions": [{"decision_text": "Geçiş Ocak'ta başlar", "related_person": "Ayşe"}],
    "todos": [{"title": "Maliyet analizi", "context": "Lisans", "owner_name": "Mehmet"},
              {"title": "", "context": "boş başlık atlanmalı", "owner_name": ""}],
    "daily_logs": [{"person_name": "Mehmet", "completed_work": "ETL", "new_or_ongoing_work": "Rapor", "blockers": "yok"}],
    "persona_notes": [{"person_name": "Ayşe", "note_text": "Geçiş sahibi"}, {"person_name": "", "note_text": "isimsiz"}],
}


class FakeLLM:
    def __init__(self, reject_json_mode: bool = False, wrap_in_fence: bool = False):
        self.requests: list[dict] = []
        self.reject_json_mode = reject_json_mode
        self.wrap_in_fence = wrap_in_fence
        self.app = FastAPI()

        @self.app.post("/v1/chat/completions")
        async def chat(req: Request):
            body = await req.json()
            self.requests.append(body)
            if self.reject_json_mode and "response_format" in body:
                return JSONResponse(status_code=400, content={"error": {"message": "response_format not supported"}})
            system = body["messages"][0]["content"]
            if "Bağlantı testi" in body["messages"][-1]["content"]:
                content = "OK"
            elif "bölümü var" in system:
                content = "- Not: Snowflake geçişi konuşuldu"
            else:
                content = json.dumps(CANNED, ensure_ascii=False)
                if self.wrap_in_fence:
                    content = "<think>düşünüyorum</think>\n```json\n" + content + "\n```"
            return {"id": "x", "object": "chat.completion", "created": int(time.time()), "model": body["model"],
                    "choices": [{"index": 0, "finish_reason": "stop",
                                 "message": {"role": "assistant", "content": content}}],
                    "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}}

    def __enter__(self):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        self.server = uvicorn.Server(uvicorn.Config(self.app, host="127.0.0.1", port=self.port, log_level="error"))
        self.thread = threading.Thread(target=self.server.run, daemon=True)
        self.thread.start()
        for _ in range(100):
            if self.server.started:
                break
            time.sleep(0.05)
        return self

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}/v1"

    def __exit__(self, *exc):
        self.server.should_exit = True
        self.thread.join(timeout=5)
