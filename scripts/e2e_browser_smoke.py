"""Real-browser smoke test of the console (headless Google Chrome + the real FastAPI/uvicorn/WebSocket stack).

    .venv/bin/python scripts/e2e_browser_smoke.py text     # typed conversation through the UI, order confirmed
    .venv/bin/python scripts/e2e_browser_smoke.py voice    # fake microphone device -> VAD -> WebM/Opus -> WebSocket -> STT

WHAT THIS IS: the model is SCRIPTED and, in "voice" mode, speech recognition is a MOCK; Chrome's fake audio
device plays a generated tone. It proves the browser UI, microphone permission, recording, WebSocket binary
transport and server pipeline work together in a real browser.
WHAT THIS IS NOT: a test with a real human voice, a real speech recogniser, real Claude, or audible TTS.
Requires: `cd frontend && npm install && npm run build`, google-chrome on PATH, `pip install websockets`.
Screenshots are written to a temp directory that is printed at the end.
"""
from __future__ import annotations

import base64
import json
import math
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import wave
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import uvicorn  # noqa: E402
from websockets.sync.client import connect  # noqa: E402

from agent.testing import ScriptedLLM, say, use  # noqa: E402
from api.app import create_app  # noqa: E402
from config.settings import WORKBOOK_PATH  # noqa: E402
from engine.db import get_engine  # noqa: E402
from engine.ops_schema import ensure_schema  # noqa: E402
from scripts.load_data import load_workbook_to_db  # noqa: E402
from voice.stt.base import STTResult  # noqa: E402
from voice.stt.browser import BrowserSTT  # noqa: E402
from voice.stt.mock import MockSTT  # noqa: E402
from voice.tts.browser import BrowserTTS  # noqa: E402
from voice.tts.mock import MockTTS  # noqa: E402

PORT, DEBUG_PORT = 8013, 9335
GREET = "Namaste ji, main Marico ka AI assistant hoon. Aap kaun bol rahe hain?"
VERIFY = [use(("verify_identity", {"stated_name": "Modern Kirana Store"})), say("Dhanyavaad ji. Kya abhi samay hai?")]
FLOW = [*VERIFY, use(("report_retailer_intent", {"intent": "PROCEED"})), say("Ji, kya chahiye?"),
        use(("search_products", {"query": "Parachute 500 ml"}), ("add_item", {"sku_id": "P001", "quantity_text": "das"})), say("Das pieces add kar diye ji."),
        use(("get_summary", {})), say("Aapka order total ₹1,760 hai. Kya main confirm kar doon?"),
        use(("confirm_order", {})), say("Kya aap clearly haan bolenge ji?"),
        use(("confirm_order", {})), say("Dhanyavaad ji! Order confirm ho gaya.")]


def start_server(mode: str) -> None:
    eng = get_engine(f"sqlite:///{tempfile.mkdtemp()}/smoke.db")
    load_workbook_to_db(WORKBOOK_PATH, engine=eng)
    ensure_schema(eng)
    steps = FLOW if mode == "text" else VERIFY
    stt = BrowserSTT() if mode == "text" else MockSTT(STTResult("Haan main Modern Kirana Store se bol raha hoon", 0.92, "hi", "mock"))
    tts = BrowserTTS() if mode == "text" else MockTTS()
    app = create_app(engine=eng, llm=ScriptedLLM([say(GREET), *steps]), stt=stt, tts=tts, clock=lambda: datetime(2026, 11, 20, 17, 30), serve_frontend=True)
    threading.Thread(target=uvicorn.run, args=(app,), kwargs=dict(host="127.0.0.1", port=PORT, log_level="warning"), daemon=True).start()
    for _ in range(40):
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{PORT}/health"); return
        except Exception:
            time.sleep(0.25)
    raise SystemExit("server did not start")


def fake_mic_wav(path: Path) -> None:
    """10 s file: 5 s silence (the call rings), 1.5 s tone, silence."""
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000)
        w.writeframes(b"".join(struct.pack("<h", int(12000 * math.sin(2 * math.pi * 300 * i / 16000)) if 80000 <= i < 104000 else 0) for i in range(160000)))


def main(mode: str) -> int:
    if not (ROOT / "frontend" / "dist").is_dir():
        raise SystemExit("Build the UI first: cd frontend && npm install && npm run build")
    out = Path(tempfile.mkdtemp())
    start_server(mode)
    flags = ["--headless=new", "--no-sandbox", "--disable-gpu", f"--remote-debugging-port={DEBUG_PORT}", f"--user-data-dir={tempfile.mkdtemp()}", "--window-size=1500,950"]
    if mode == "voice":
        wav = out / "fake_mic.wav"; fake_mic_wav(wav)
        flags += ["--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream", f"--use-file-for-fake-audio-capture={wav}%noloop"]
    chrome = subprocess.Popen(["google-chrome", *flags, "about:blank"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    results: dict[str, bool] = {}
    try:
        for _ in range(40):
            try:
                tabs = json.load(urllib.request.urlopen(f"http://127.0.0.1:{DEBUG_PORT}/json")); break
            except Exception:
                time.sleep(0.25)
        page = next(t for t in tabs if t["type"] == "page")
        with connect(page["webSocketDebuggerUrl"], max_size=50_000_000) as ws:
            counter = [0]

            def cdp(method, **params):
                counter[0] += 1
                ws.send(json.dumps({"id": counter[0], "method": method, "params": params}))
                while True:
                    m = json.loads(ws.recv())
                    if m.get("id") == counter[0]:
                        return m.get("result", m)

            def js(expr):
                return cdp("Runtime.evaluate", expression=expr, returnByValue=True, awaitPromise=True).get("result", {}).get("value")

            def wait(expr, t=15.0):
                end = time.time() + t
                while time.time() < end:
                    if js(expr):
                        return True
                    time.sleep(0.3)
                return False

            def shot(name):
                (out / name).write_bytes(base64.b64decode(cdp("Page.captureScreenshot", format="png")["data"]))

            def click(label):
                js(f"document.evaluate(\"//button[text()='{label}']\",document,null,9,null).singleNodeValue.click()")

            def type_and_send(text):
                js(f"""(()=>{{const i=document.querySelector('input[aria-label="Type a message"]');
                  Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set.call(i,{json.dumps(text)});
                  i.dispatchEvent(new Event('input',{{bubbles:true}}));}})()""")
                time.sleep(0.2); js("document.querySelector('form.textrow button').click()")

            cdp("Page.enable"); cdp("Runtime.enable"); cdp("Page.navigate", url=f"http://127.0.0.1:{PORT}/")
            results["retailer list rendered"] = wait("document.querySelectorAll('.picker .row').length > 5")
            if mode == "text":                      # voice mode is on by default in the console
                js("document.querySelector('.check input').click()")
            click("Start call")
            results["call goes live after simulated ringing"] = wait("document.querySelector('.status.active')!==null")
            if mode == "text":
                for line in ["Haan main Modern Kirana Store se bol raha hoon", "Haan bataiye", "Parachute 500 ml das chahiye", "bas itna hi"]:
                    type_and_send(line); time.sleep(1.2)
                results["cart shows the item"] = wait("document.body.innerText.includes('Parachute Coconut Oil')")
                results["awaiting explicit confirmation"] = wait("document.body.innerText.includes('EXPLICIT_CONFIRMATION')")
                type_and_send("Theek hai"); time.sleep(1.5)
                results["ambiguous 'Theek hai' placed no order"] = not js("document.body.innerText.includes('ORD-')")
                type_and_send("Haan confirm kar dijiye")
                results["summary dialog with order id"] = wait("document.querySelector('[role=dialog]')?.innerText.includes('ORD-')")
                shot("text_summary.png")
            else:
                results["microphone permission granted -> listening"] = wait("document.body.innerText.includes('Mic: listening')")
                results["recorded audio -> STT -> agent reply in transcript"] = wait("document.querySelector('.transcript').innerText.includes('Dhanyavaad ji')", 25)
                shot("voice_transcript.png")
                click("End call")
                results["call summary shown after End call"] = wait("document.querySelector('[role=dialog]')!==null")
    finally:
        chrome.terminate()
    for name, ok in results.items():
        print(("PASS " if ok else "FAIL ") + name)
    print(f"screenshots: {out}")
    return 0 if all(results.values()) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 and sys.argv[1] in ("text", "voice") else "text"))
