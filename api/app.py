"""FastAPI application: REST endpoints + one WebSocket per call.

    POST /calls/start            POST /calls/end
    GET  /calls/{id}/status      GET  /calls/{id}/transcript      GET /calls/{id}/order
    WS   /calls/{id}/stream      GET  /retailers                  GET /health
"""
from __future__ import annotations

import json
import os
from contextlib import asynccontextmanager
from typing import Any

from pathlib import Path as FsPath

from fastapi import FastAPI, Path, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import Engine

from agent.conversation import ConversationManager
from agent.llm_client import LLMBackend, get_llm
from api import queries
from api.calls import CallError, CallService
from api.schemas import CALL_ID_PATTERN, EndCallRequest, StartCallRequest
from config.settings import LLM_API_KEY_ENV_VAR
from engine.clock import utc_now
from engine.db import default_engine
from engine.ops_schema import ensure_schema
from voice import config
from voice.stt.base import SpeechToText
from voice.stt.provider import get_stt_provider
from voice.tts.base import TextToSpeech
from voice.tts.provider import get_tts_provider

MAX_WS_TEXT_BYTES = 64_000
CallId = Path(pattern=CALL_ID_PATTERN)


def create_app(engine: Engine | None = None, llm: LLMBackend | None = None, stt: SpeechToText | None = None,
               tts: TextToSpeech | None = None, clock=utc_now, grace_seconds: float | None = None,
               allowed_origins: list[str] | None = None, serve_frontend: bool = False) -> FastAPI:
    """Build the app. Everything is injectable so tests never touch the network or the real database."""
    engine = engine or default_engine()
    ensure_schema(engine)
    llm = llm or get_llm()
    manager = ConversationManager(engine, llm, clock=clock)
    service = CallService(manager, engine, stt or get_stt_provider(), tts or get_tts_provider(), clock, grace_seconds)
    origins = config.ALLOWED_ORIGINS if allowed_origins is None else allowed_origins

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        yield
        for rec in list(service.calls.values()):         # server shutdown: close open calls cleanly (never confirms orders)
            if not rec.finalized:
                await service._finalize(rec, "OTHER", "server_shutdown")

    app = FastAPI(title="Marico AI Telecalling", version="3.0", lifespan=lifespan)
    app.add_middleware(CORSMiddleware, allow_origins=origins, allow_methods=["GET", "POST"], allow_headers=["content-type"])
    app.state.service, app.state.manager, app.state.engine = service, manager, engine

    @app.exception_handler(CallError)
    async def _call_error(_req, exc: CallError):
        return JSONResponse(status_code=exc.status, content={"error": {"code": exc.code, "message": exc.message}})

    @app.get("/health")
    def health() -> dict[str, Any]:
        return {"ok": True, "stt": service.stt.describe(), "tts": service.tts.describe(),
                "llm_configured": getattr(llm, "is_configured", lambda: True)()}

    @app.get("/retailers")
    def retailers() -> list[dict[str, Any]]:
        return queries.list_retailers(engine)

    @app.post("/calls/start", status_code=201)
    async def start_call(req: StartCallRequest) -> dict[str, Any]:
        if not getattr(llm, "is_configured", lambda: True)():
            raise CallError("LLM_NOT_CONFIGURED", "The language model is not configured on the server "
                            "(set the provider's API key; for non-Anthropic providers also MARICO_LLM_MODEL).", 503)
        return await service.start(req.retailer_id, req.mode)

    @app.post("/calls/end")
    async def end_call(req: EndCallRequest) -> dict[str, Any]:
        return await service.end(req.call_id, req.outcome, req.reason)

    @app.get("/calls/{call_id}/status")
    def call_status(call_id: str = CallId) -> dict[str, Any]:
        return service.status(service.get(call_id))

    @app.get("/calls/{call_id}/transcript")
    def call_transcript(call_id: str = CallId) -> dict[str, Any]:
        rec = service.get(call_id)
        return {"call_id": rec.call_id, "transcript": rec.transcript}

    @app.get("/calls/{call_id}/order")
    def call_order(call_id: str = CallId) -> dict[str, Any]:
        return service.order(service.get(call_id))

    @app.websocket("/calls/{call_id}/stream")
    async def stream(ws: WebSocket, call_id: str) -> None:
        origin = ws.headers.get("origin")
        same_origin = origin is not None and origin.split("://", 1)[-1] == ws.headers.get("host")
        if origin is not None and origin not in origins and not same_origin:   # stops cross-site WebSocket hijacking
            await ws.close(code=4403)
            return
        rec = service.calls.get(call_id) if len(call_id) == 32 else None
        if rec is None or rec.finalized:
            await ws.close(code=4404)
            return
        await ws.accept()
        await service.attach(rec, ws)
        try:
            while True:
                msg = await ws.receive()
                if msg["type"] == "websocket.disconnect":
                    break
                if msg.get("bytes") is not None:
                    service.audio_chunk(rec, msg["bytes"])
                    continue
                raw = msg.get("text")
                if raw is None or len(raw.encode()) > MAX_WS_TEXT_BYTES:
                    await service._send(rec, {"type": "error", "code": "bad_message", "recoverable": True, "message": "Message too large or empty."})
                    continue
                try:
                    data = json.loads(raw)
                    kind = data["type"]
                except (ValueError, KeyError, TypeError):
                    await service._send(rec, {"type": "error", "code": "bad_message", "recoverable": True, "message": "Invalid JSON message."})
                    continue
                if kind == "user_text":
                    service.spawn(rec, service.on_user_text(rec, str(data.get("id") or "") or None, data.get("text"),
                                                            str(data.get("source") or "typed")[:20], data.get("confidence")))
                elif kind == "audio_start":
                    service.audio_start(rec, data.get("mime", "audio/webm"))
                elif kind == "audio_end":
                    service.spawn(rec, service.on_audio_end(rec, str(data.get("id") or "") or None))
                elif kind == "barge_in":
                    service.barge_in(rec)
                elif kind == "ping":
                    await service._send(rec, {"type": "pong"})
                elif kind == "end":
                    service.spawn(rec, service.end(rec.call_id, "OTHER", "ended_by_client"))
                else:
                    await service._send(rec, {"type": "error", "code": "unknown_message", "recoverable": True, "message": f"Unknown message type"})
        except WebSocketDisconnect:
            pass
        finally:
            service.detach(rec, ws)

    dist = FsPath(__file__).resolve().parents[1] / "frontend" / "dist"
    if serve_frontend and dist.is_dir():                 # `npm run build` output: one process serves UI + API
        from fastapi.staticfiles import StaticFiles
        app.mount("/", StaticFiles(directory=dist, html=True), name="ui")

    return app
