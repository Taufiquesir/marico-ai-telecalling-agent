"""Helpers for API/voice tests: app over an isolated DB, scripted model, mock speech providers."""
from __future__ import annotations

import base64
import time

from starlette.testclient import TestClient

from agent.testing import ScriptedLLM, say, use
from api.app import create_app
from tests.agent_helpers import GREET, NOW
from voice.stt.mock import MockSTT
from voice.tts.mock import MockTTS
from voice.tts.browser import BrowserTTS

__all__ = ["make_client", "start", "recv_until", "send_text", "drain", "wait_for", "say", "use", "GREET", "MockSTT", "MockTTS", "BrowserTTS"]


def make_client(engine, steps=(), stt=None, tts=None, grace=60.0, greeting=GREET, **kw):
    llm = ScriptedLLM([say(greeting), *steps])
    app = create_app(engine=engine, llm=llm, stt=stt or MockSTT(), tts=tts or BrowserTTS(), clock=lambda: NOW,
                     grace_seconds=grace, **kw)
    return TestClient(app), llm, app


def start(client, retailer="R002", mode="text"):
    r = client.post("/calls/start", json={"retailer_id": retailer, "mode": mode})
    assert r.status_code == 201, r.text
    return r.json()


def recv_until(ws, kind, limit=40):
    """Read events until one of type ``kind`` arrives; returns (that event, all events seen)."""
    seen = []
    for _ in range(limit):
        ev = ws.receive_json()
        seen.append(ev)
        if ev["type"] == kind:
            return ev, seen
    raise AssertionError(f"no '{kind}' event; saw {[e['type'] for e in seen]}")


def send_text(ws, text, msg_id, **extra):
    ws.send_json({"type": "user_text", "id": msg_id, "text": text, **extra})


def drain(ws):
    """Read the events of one finished turn (until its snapshot)."""
    return recv_until(ws, "snapshot")[1]


def wait_for(cond, timeout=3.0):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.05)
    return False


def b64(data: bytes) -> str:
    return base64.b64encode(data).decode()
