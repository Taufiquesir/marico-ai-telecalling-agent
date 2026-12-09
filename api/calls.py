"""Call runtime: connects the browser (text or audio) to the EXISTING Phase 2 ConversationManager.

This module contains no conversation or business logic. It moves messages in and out, runs speech
providers, applies speech-quality gates (confidence, empty audio), prevents duplicate messages, keeps a
transcript and tells the browser what happened. State, tools, consent, orders: all in agent/ and engine/.
"""
from __future__ import annotations

import asyncio
import base64
import logging
import re
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

from fastapi import WebSocket
from sqlalchemy import Engine

from agent.conversation import ConversationManager
from agent.safety import sanitize_retailer_text
from api import queries
from engine import operations
from engine.clock import fmt_ts, utc_now
from voice import config
from voice.languages import bcp47, language_name, repeat_prompt, voice_tier
from voice.stt.base import SpeechToText, STTError
from voice.tts.base import TextToSpeech, TTSError

log = logging.getLogger("marico.api")
_NORM = re.compile(r"\W+")


class CallError(Exception):
    def __init__(self, code: str, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.code, self.message, self.status = code, message, status


@dataclass
class CallRecord:
    call_id: str                       # public, unguessable id (= conversation session id)
    db_call_id: int
    retailer_id: str
    distributor_id: str
    mode: str
    started_at: Any
    ended_at: Any = None
    ended_reason: str | None = None
    finalized: bool = False
    persisted: bool = False
    transcript: list[dict[str, Any]] = field(default_factory=list)
    seen_ids: dict[str, str] = field(default_factory=dict)         # client message id -> status (duplicate prevention)
    audio: bytearray = field(default_factory=bytearray)
    audio_mime: str = "audio/webm"
    audio_overflow: bool = False
    ws: WebSocket | None = None
    send_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    turn_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    epoch: int = 0                                                  # bumped by barge-in
    grace_task: asyncio.Task | None = None
    last_voice: tuple[str, float] | None = None
    unclear_streak: int = 0
    tasks: set[asyncio.Task] = field(default_factory=set)


class CallService:
    def __init__(self, manager: ConversationManager, engine: Engine, stt: SpeechToText, tts: TextToSpeech,
                 clock=utc_now, grace_seconds: float | None = None) -> None:
        self.manager, self.engine, self.stt, self.tts, self.clock = manager, engine, stt, tts, clock
        self.grace = config.RECONNECT_GRACE_SECONDS if grace_seconds is None else grace_seconds
        self.calls: dict[str, CallRecord] = {}
        queries.ensure_summary_table(engine)

    # ------------------------------------------------------------------ lifecycle
    async def start(self, retailer_id: str, mode: str) -> dict[str, Any]:
        if not queries.retailer_exists(self.engine, retailer_id):
            raise CallError("UNKNOWN_RETAILER", "Retailer not found.", 404)
        res = await asyncio.to_thread(self.manager.start_conversation, retailer_id)
        if not res.get("ok"):
            code = res.get("code", "START_FAILED")
            status = {"DO_NOT_CALL": 409, "SESSION_EXISTS": 409, "LLM_UNAVAILABLE": 503}.get(code, 400)
            if code == "LLM_UNAVAILABLE":
                msg = "The AI model is unavailable; the call was not started."
            else:
                msg = res.get("message", "Could not start the call.")
            raise CallError(code, msg, status)
        s = self.manager.get_session(res["session_id"])
        rec = CallRecord(res["session_id"], res["call_id"], retailer_id, s.distributor_id, mode, self.clock())
        self.calls[rec.call_id] = rec
        self._add(rec, "agent", res["reply"], language=s.language)
        self._prune()
        info = self.capabilities(s.language)
        return {"call_id": rec.call_id, "db_call_id": rec.db_call_id, "retailer_id": retailer_id, "mode": mode,
                "language": s.language, "language_name": language_name(s.language), "greeting": res["reply"],
                "state": res["state"], "started_at": fmt_ts(rec.started_at), **info}

    def capabilities(self, language: str) -> dict[str, Any]:
        return {"voice_tier": voice_tier(language), "speech_lang": bcp47(language),
                "stt": self.stt.describe(), "tts": self.tts.describe(),
                "note": None if voice_tier(language) == "initial" else
                "Voice is not verified for this language; text mode is recommended."}

    def get(self, call_id: str) -> CallRecord:
        rec = self.calls.get(call_id)
        if rec is None:
            raise CallError("UNKNOWN_CALL", "Call not found.", 404)
        return rec

    async def end(self, call_id: str, outcome: str = "OTHER", reason: str = "ended_by_operator") -> dict[str, Any]:
        rec = self.get(call_id)
        async with rec.turn_lock:                       # let an in-flight turn finish first
            await self._finalize(rec, outcome, reason)
        return self.status(rec)

    async def _finalize(self, rec: CallRecord, outcome: str, reason: str) -> None:
        """Close the call exactly once: end the conversation (never creates an order), persist, notify."""
        if rec.finalized:
            return
        rec.finalized = True
        if rec.grace_task and rec.grace_task is not asyncio.current_task():
            rec.grace_task.cancel()
        try:
            await asyncio.to_thread(self.manager.end_conversation, rec.call_id, outcome, reason)
        except Exception:  # noqa: BLE001
            log.exception("end_conversation failed")
        rec.ended_at, rec.ended_reason = self.clock(), reason
        s = self.manager.get_session(rec.call_id)
        order = queries.order_for_call(self.engine, rec.db_call_id)
        try:
            rec.persisted = await asyncio.to_thread(
                queries.save_summary, self.engine, db_call_id=rec.db_call_id, session_id=rec.call_id, retailer_id=rec.retailer_id,
                language=s.language, final_state=s.state.value, ended_reason=reason, transcript=rec.transcript, order=order,
                now=rec.ended_at)
        except Exception:  # noqa: BLE001
            log.exception("could not persist call summary")
        await self._send(rec, {"type": "snapshot", "snapshot": self.snapshot(rec)})     # final cart/state/order for the UI
        await self._send(rec, {"type": "call_ended", "summary": self.summary(rec)})
        if rec.ws is not None:
            try:
                await rec.ws.close(code=1000)
            except Exception:  # noqa: BLE001
                pass
            rec.ws = None

    def _prune(self) -> None:
        done = [c for c in self.calls.values() if c.finalized]
        for old in sorted(done, key=lambda c: c.ended_at or c.started_at)[: max(0, len(done) - config.MAX_FINISHED_CALLS_KEPT)]:
            self.calls.pop(old.call_id, None)

    # ------------------------------------------------------------------ connection handling
    async def attach(self, rec: CallRecord, ws: WebSocket) -> None:
        if rec.ws is not None and rec.ws is not ws:
            try:
                await rec.ws.close(code=4409)           # a newer connection replaces the old one
            except Exception:  # noqa: BLE001
                pass
        rec.ws = ws
        if rec.grace_task:
            rec.grace_task.cancel()
            rec.grace_task = None
        await self._send(rec, {"type": "ready", "resync": True, "transcript": rec.transcript, "snapshot": self.snapshot(rec)})

    def detach(self, rec: CallRecord, ws: WebSocket) -> None:
        if rec.ws is not ws:
            return
        rec.ws = None
        rec.audio.clear()                               # drop partial audio of a dead connection
        if not rec.finalized and self.grace >= 0:
            rec.grace_task = asyncio.create_task(self._grace(rec))

    async def _grace(self, rec: CallRecord) -> None:
        try:
            await asyncio.sleep(self.grace)
        except asyncio.CancelledError:
            return
        async with rec.turn_lock:
            if rec.ws is None:                           # still disconnected: the retailer hung up
                await self._finalize(rec, "OTHER", "connection_lost")

    async def _send(self, rec: CallRecord, event: dict[str, Any]) -> bool:
        ws = rec.ws
        if ws is None:
            return False
        try:
            async with rec.send_lock:
                await ws.send_json(event)
            return True
        except Exception:  # noqa: BLE001 - a dead socket must never break the call logic
            if rec.ws is ws:
                rec.ws = None
            return False

    def spawn(self, rec: CallRecord, coro) -> None:
        task = asyncio.create_task(coro)
        rec.tasks.add(task)
        task.add_done_callback(rec.tasks.discard)

    # ------------------------------------------------------------------ incoming messages
    def _add(self, rec: CallRecord, speaker: str, text: str, **extra: Any) -> dict[str, Any]:
        entry = {"seq": len(rec.transcript) + 1, "speaker": speaker, "text": text, "ts": fmt_ts(self.clock()), **extra}
        rec.transcript.append(entry)
        return entry

    def barge_in(self, rec: CallRecord) -> None:
        rec.epoch += 1                                   # any audio still being produced for the agent is dropped

    async def on_user_text(self, rec: CallRecord, msg_id: str | None, text: str, source: str = "typed",
                           confidence: float | None = None) -> None:
        try:
            await self._user_text(rec, msg_id, text, source, confidence)
        except Exception:  # noqa: BLE001
            log.exception("turn failed")
            await self._send(rec, {"type": "error", "code": "internal_error", "recoverable": True,
                                   "message": "Something went wrong handling that message. Please try again."})

    async def _user_text(self, rec: CallRecord, msg_id: str | None, text: str, source: str, confidence: float | None) -> None:
        if not isinstance(text, str):
            await self._send(rec, {"type": "error", "code": "bad_message", "recoverable": True, "message": "text must be a string"})
            return
        if msg_id:
            if msg_id in rec.seen_ids:
                await self._send(rec, {"type": "duplicate_ignored", "id": msg_id})
                return
            rec.seen_ids[msg_id] = "received"
        clean = sanitize_retailer_text(text)
        if source != "typed":                            # same words twice within 3 s from recognition = engine echo
            norm, now = _NORM.sub(" ", clean.lower()).strip(), time.monotonic()
            if rec.last_voice and rec.last_voice[0] == norm and now - rec.last_voice[1] < 3.0:
                await self._send(rec, {"type": "duplicate_ignored", "id": msg_id, "reason": "repeated_recognition"})
                return
            rec.last_voice = (norm, now)
        if confidence is not None and not (0.0 < float(confidence) <= 1.0):
            confidence = None                            # 0 / out of range = "unknown", never treated as a real score
        if source == "typed":
            confidence = None
        async with rec.turn_lock:
            if rec.finalized:
                await self._send(rec, {"type": "error", "code": "call_closed", "recoverable": False, "message": "The call has ended."})
                return
            s = self.manager.get_session(rec.call_id)
            if not clean:
                await self._ask_repeat(rec, "empty_transcript")
                return
            threshold = (config.MIN_STT_CONFIDENCE_CONFIRMATION if s.state.value == "EXPLICIT_CONFIRMATION"
                         else config.MIN_STT_CONFIDENCE)
            entry = self._add(rec, "retailer", clean, source=source, confidence=confidence, id=msg_id, language=s.language)
            await self._send(rec, {"type": "transcript", "entry": entry})
            if confidence is not None and confidence < threshold:
                entry["rejected"] = "low_confidence"     # shown in the transcript, NOT given to the agent
                await self._ask_repeat(rec, "low_confidence")
                return
            rec.unclear_streak = 0
            await self._send(rec, {"type": "agent_thinking"})
            epoch = rec.epoch
            result = await asyncio.to_thread(self.manager.process_retailer_message, rec.call_id, clean)
            await self._agent_reply(rec, result.reply, result.language, epoch,
                                    degraded=result.degraded)
            if result.closed:
                await self._finalize(rec, "OTHER", "agent_closed")
            else:
                await self._send(rec, {"type": "snapshot", "snapshot": self.snapshot(rec)})

    async def _ask_repeat(self, rec: CallRecord, why: str) -> None:
        s = self.manager.get_session(rec.call_id)
        rec.unclear_streak += 1
        text = repeat_prompt(s.language)
        await self._agent_reply(rec, text, s.language, rec.epoch, system=True, why=why)
        if rec.unclear_streak >= 3:
            await self._send(rec, {"type": "hint", "code": "use_text", "message": "Speech is not being understood. You can type instead."})

    async def _agent_reply(self, rec: CallRecord, text: str, language: str, epoch: int, *, degraded: bool = False,
                           system: bool = False, why: str | None = None) -> None:
        entry = self._add(rec, "agent", text, language=language, system=system, degraded=degraded, why=why)
        audio_event = None
        if self.tts.server_side:
            try:
                res = await asyncio.wait_for(asyncio.to_thread(self.tts.synthesize, text, language),
                                             config.PROVIDER_TIMEOUT_SECONDS + 2)
                entry["tts"] = "server_audio"
                audio_event = {"type": "agent_audio", "seq": entry["seq"], "mime": res.mime, "audio_b64": base64.b64encode(res.audio).decode()}
            except (TTSError, asyncio.TimeoutError) as exc:
                entry["tts"] = "failed"
                kind = exc.kind if isinstance(exc, TTSError) else "timeout"
                await self._send(rec, {"type": "error", "code": "tts_failed", "kind": kind, "recoverable": True,
                                       "message": "Voice playback failed; the reply is shown as text."})
        else:
            entry["tts"] = "browser" if self.tts.name == "browser" else "none"
        entry["speech_lang"] = bcp47(language)
        await self._send(rec, {"type": "transcript", "entry": entry})
        if audio_event:
            if rec.epoch != epoch:                       # the retailer talked over the agent while it was being synthesised
                entry["tts"] = "interrupted"
                await self._send(rec, {"type": "audio_dropped", "seq": entry["seq"], "reason": "barge_in"})
            else:
                await self._send(rec, audio_event)

    # ------------------------------------------------------------------ audio (server-side STT)
    def audio_start(self, rec: CallRecord, mime: str) -> None:
        rec.audio.clear()
        rec.audio_overflow = False
        rec.audio_mime = mime if isinstance(mime, str) and len(mime) < 80 else "audio/webm"

    def audio_chunk(self, rec: CallRecord, data: bytes) -> None:
        if rec.audio_overflow:
            return
        if len(rec.audio) + len(data) > config.MAX_AUDIO_BYTES:
            rec.audio_overflow = True
            rec.audio.clear()
            return
        rec.audio.extend(data)

    async def on_audio_end(self, rec: CallRecord, msg_id: str | None) -> None:
        try:
            await self._audio_end(rec, msg_id)
        except Exception:  # noqa: BLE001
            log.exception("audio turn failed")
            await self._send(rec, {"type": "error", "code": "internal_error", "recoverable": True, "message": "Audio could not be processed."})

    async def _audio_end(self, rec: CallRecord, msg_id: str | None) -> None:
        if msg_id:
            if msg_id in rec.seen_ids:
                await self._send(rec, {"type": "duplicate_ignored", "id": msg_id})
                return
            rec.seen_ids[msg_id] = "audio"
        audio, mime, overflow = bytes(rec.audio), rec.audio_mime, rec.audio_overflow
        rec.audio.clear()
        rec.audio_overflow = False
        if rec.finalized:
            return
        if overflow:
            await self._send(rec, {"type": "error", "code": "audio_too_long", "recoverable": True, "message": "That recording was too long; please speak in shorter turns."})
            return
        if not self.stt.server_side:
            await self._send(rec, {"type": "error", "code": "stt_unavailable", "recoverable": True,
                                   "message": "Server speech recognition is not configured; use browser recognition or type."})
            return
        if len(audio) < config.MIN_AUDIO_BYTES:
            await self._send(rec, {"type": "no_speech", "message": "No speech detected."})
            return
        s = self.manager.get_session(rec.call_id)
        try:
            res = await asyncio.wait_for(asyncio.to_thread(self.stt.transcribe, audio, mime, s.language),
                                         config.PROVIDER_TIMEOUT_SECONDS + 2)
        except asyncio.TimeoutError:
            await self._send(rec, {"type": "error", "code": "stt_failed", "kind": "timeout", "recoverable": True,
                                   "message": "Speech recognition timed out. Please repeat or type."})
            return
        except STTError as exc:
            await self._send(rec, {"type": "error", "code": "stt_failed", "kind": exc.kind, "recoverable": True,
                                   "message": "Speech recognition failed. Please repeat or type."})
            return
        await self._user_text(rec, None, res.text, f"stt:{res.provider}", res.confidence)

    # ------------------------------------------------------------------ read models
    def duration(self, rec: CallRecord) -> int:
        end = rec.ended_at or self.clock()
        return max(0, int((end - rec.started_at).total_seconds()))

    def status(self, rec: CallRecord) -> dict[str, Any]:
        s = self.manager.get_session(rec.call_id)
        return {"call_id": rec.call_id, "retailer_id": rec.retailer_id, "mode": rec.mode, "state": s.state.value,
                "language": s.language, "identity_verified": s.verified, "connected": rec.ws is not None,
                "ended": rec.finalized, "ended_reason": rec.ended_reason, "order_id": s.order_id, "degraded": s.degraded,
                "started_at": fmt_ts(rec.started_at), "ended_at": fmt_ts(rec.ended_at) if rec.ended_at else None,
                "duration_seconds": self.duration(rec)}

    def tool_log(self, rec: CallRecord) -> list[dict[str, Any]]:
        s = self.manager.get_session(rec.call_id)
        out, pending = [], None
        for e in s.events:
            if e["type"] == "tool_call":
                pending = e
            elif e["type"] == "tool_result" and pending is not None:
                out.append({"ts": pending["ts"], "tool": pending["data"]["tool"], "args": pending["data"].get("args"),
                            "state": pending["data"].get("state"), "ok": e["data"]["ok"], "code": e["data"]["code"]})
                pending = None
        return out[-100:]

    def order(self, rec: CallRecord) -> dict[str, Any]:
        s = self.manager.get_session(rec.call_id)
        order = queries.order_for_call(self.engine, rec.db_call_id)
        cart = queries.cart_view(self.engine, s.cart_id, rec.distributor_id, self.clock())
        return {"call_id": rec.call_id, "status": "CONFIRMED" if order else "NO_CONFIRMED_ORDER", "order": order, "cart": cart}

    def snapshot(self, rec: CallRecord) -> dict[str, Any]:
        s = self.manager.get_session(rec.call_id)
        return {"status": self.status(rec), "cart": queries.cart_view(self.engine, s.cart_id, rec.distributor_id, self.clock()),
                "tools": self.tool_log(rec), "operations": queries.operations_view(self.engine, rec.db_call_id),
                "order": queries.order_for_call(self.engine, rec.db_call_id), "capabilities": self.capabilities(s.language)}

    def summary(self, rec: CallRecord) -> dict[str, Any]:
        snap = self.snapshot(rec)
        return {**snap["status"], "turns": sum(1 for t in rec.transcript if t["speaker"] == "retailer"),
                "order": snap["order"], "operations": snap["operations"], "persisted": rec.persisted}
