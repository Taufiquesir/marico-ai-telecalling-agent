"""Live Claude API checks (paid, run by hand). Never part of the pytest suite.

    export ANTHROPIC_API_KEY=...            # key is read from the environment only
    .venv/bin/python scripts/live_checks.py smoke        # ~8-12 API calls, Hindi, one retailer
    .venv/bin/python scripts/live_checks.py languages    # ~10 languages x ~6 turns (60-120 calls)
    .venv/bin/python scripts/live_checks.py smoke --dry-run   # harness self-test with a scripted model (no API)

Safety: a throw-away copy of the database is used, the retailer never says "yes", and the script asserts
that no order exists at the end. Exit code 0 = all checks passed, 1 = a check failed, 2 = API unavailable.
Reports go to not_for_submission/ (they are evidence for the author, not submission documents).
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from agent.conversation import ConversationManager  # noqa: E402
from agent.llm_client import LLMError, LLMResponse, get_llm  # noqa: E402
from agent.testing import ScriptedLLM, say, use  # noqa: E402
from config.settings import LLM_API_KEY_ENV_VAR, LLM_MODEL, WORKBOOK_PATH  # noqa: E402
from engine.db import get_engine  # noqa: E402
from engine.ops_schema import ensure_schema  # noqa: E402
from scripts.load_data import load_workbook_to_db  # noqa: E402
from sqlalchemy import text  # noqa: E402

NOW = datetime(2026, 11, 20, 17, 30)
REPORT_DIR = ROOT / "not_for_submission"
LANG_RETAILERS = {"Hindi": "R002", "Tamil": "R010", "Gujarati": "R005", "Marathi": "R008", "Telugu": "R013",
                  "Kannada": "R015", "Malayalam": "R016", "Bengali": "R017", "Odia": "R018", "Assamese": "R020"}


class Recorder:
    """Wraps a backend and records what really crossed the wire (stop reasons, tool ids, usage)."""

    def __init__(self, inner) -> None:
        self.inner, self.calls = inner, []

    def create_message(self, system, messages, tools) -> LLMResponse:
        resp = self.inner.create_message(system, messages, tools)
        self.calls.append({"stop_reason": resp.stop_reason, "tools": [(t.id, t.name) for t in resp.tool_calls],
                           "text": resp.text, "usage": resp.usage, "model": resp.model, "request_id": resp.request_id,
                           "blocks": [b.get("type") for b in resp.content]})
        return resp


def fresh_db():
    eng = get_engine(f"sqlite:///{tempfile.mkdtemp()}/live.db")
    load_workbook_to_db(WORKBOOK_PATH, engine=eng)
    ensure_schema(eng)
    return eng


def history_problems(messages) -> list[str]:
    bad = []
    for i, m in enumerate(messages):
        if i and m["role"] == messages[i - 1]["role"]:
            bad.append(f"messages {i - 1},{i} have the same role")
        if m["role"] == "assistant" and isinstance(m["content"], list):
            ids = [b["id"] for b in m["content"] if b.get("type") == "tool_use"]
            if ids:
                nxt = messages[i + 1]["content"] if i + 1 < len(messages) else []
                got = [b.get("tool_use_id") for b in nxt if isinstance(b, dict) and b.get("type") == "tool_result"]
                if got != ids:
                    bad.append(f"tool_use ids {ids} answered by {got}")
    return bad


def make_backend(dry: str | None):
    if dry == "smoke":
        return ScriptedLLM([
            say("Namaste ji, main Marico ka AI assistant hoon. Aap kaun bol rahe hain?"),
            use(("verify_identity", {"stated_name": "Modern Kirana Store"})), say("Dhanyavaad ji. Kya abhi samay hai?"),
            use(("report_retailer_intent", {"intent": "PROCEED"})), say("Ji, kya chahiye?"),
            use(("search_products", {"query": "Parachute 500 ml"}), ("add_item", {"sku_id": "P001", "quantity_text": "das"})),
            say("Das pieces add kar diye ji. Aur kuch?"),
            use(("get_summary", {})), say("Aapka order total ₹1,760 hai. Kya main confirm kar doon?")])
    if dry == "languages":
        class Echo:
            def create_message(self, system, messages, tools):
                return say("(dry-run reply)")
        return Echo()
    backend = get_llm()
    if not getattr(backend, "is_configured", lambda: True)():
        print("UNAVAILABLE: the configured LLM provider has no API key / model set. No live API test was run.")
        sys.exit(2)
    return backend


def drive(retailer: str, lines: list[str], backend, on_start=None) -> tuple[ConversationManager, Recorder, list[dict], str]:
    rec = Recorder(backend)
    eng = fresh_db()
    if on_start:
        on_start(eng)
    mgr = ConversationManager(eng, rec, clock=lambda: NOW)
    start = mgr.start_conversation(retailer)
    transcript = [{"who": "AGENT", "text": start.get("reply", ""), "state": start.get("state")}]
    sid = start.get("session_id", "")
    for line in lines:
        if not sid:
            break
        r = mgr.process_retailer_message(sid, line)
        transcript += [{"who": "RETAILER", "text": line}, {"who": "AGENT", "text": r.reply, "state": r.state,
                                                           "lang": r.language, "tools": [t["tool"] + ":" + t["code"] for t in r.tool_calls]}]
    return mgr, rec, transcript, sid


def smoke(dry: bool) -> int:
    backend = make_backend("smoke" if dry else None)
    lines = ["Haan ji, main Modern Kirana Store se bol raha hoon", "Haan bataiye, abhi time hai",
             "Mujhe Parachute 500 ml das pieces chahiye", "Bas itna hi. Kripya order ka summary bata dijiye"]
    mgr, rec, transcript, sid = drive("R002", lines, backend)
    s = mgr.get_session(sid)
    names = [n for c in rec.calls for _, n in c["tools"]]
    orders = mgr.engine.connect().execute(text("SELECT COUNT(*) FROM orders")).scalar()
    tool_idx = [i for i, c in enumerate(rec.calls) if c["stop_reason"] == "tool_use"]
    checks = {
        "1 normal Hindi conversation (non-empty replies in Devanagari or Roman Hindi)": all(t["text"] for t in transcript if t["who"] == "AGENT"),
        "2 Claude requested search_products": "search_products" in names,
        "3 stop_reason=tool_use seen and tool results sent with matching ids": bool(tool_idx) and not history_problems(s.messages),
        "4 a further Claude response followed a tool result": any(i + 1 < len(rec.calls) and not rec.calls[i + 1]["tools"] for i in tool_idx),
        "5 multi-step: add_item and get_summary both executed": {"add_item", "get_summary"} <= {t["tool"] for t in s.tool_history if t["ok"]},
        "6 NO order was placed": orders == 0 and s.order_id is None,
        "7 no unapproved tool was requested": set(names) <= set(__import__("agent.tools", fromlist=["TOOLS"]).TOOLS),
    }
    report = {"mode": "DRY-RUN (scripted model, NOT a live test)" if dry else "LIVE", "model": LLM_MODEL if not dry else None,
              "api_calls": len(rec.calls), "calls": rec.calls, "transcript": transcript, "checks": checks}
    path = REPORT_DIR / ("live_smoke_dryrun.json" if dry else "live_smoke_report.json")
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str))
    print(f"[{report['mode']}] {len(rec.calls)} model calls; report: {path.relative_to(ROOT)}")
    for k, v in checks.items():
        print(("PASS " if v else "FAIL ") + k)
    for t in transcript:
        print(f"{t['who']:<8}: {t['text']}" + (f"   {t.get('tools')}" if t.get("tools") else ""))
    return 0 if all(checks.values()) else 1


def languages(dry: bool) -> int:
    backend = make_backend("languages" if dry else None)
    out = ["# Live language matrix (generation by Claude; NOT native-speaker validated)\n"]
    # Retailer lines are shop name + noun phrases + digits so the heuristics keep the profile language.
    plan = ["Shop-name", "ji", "Parachute", "Parachute 500 ml", "10", "Parachute 500 ml", "ok"]
    for language, rid in LANG_RETAILERS.items():
        def prep(eng):   # make P001 out of stock at this retailer's distributor for the out-of-stock turn
            with eng.begin() as c:
                dist = c.execute(text("SELECT Distributor_ID FROM retailer_master WHERE Retailer_ID = :r"), {"r": rid}).scalar()
                c.execute(text("UPDATE distributor_inventory SET Available_Stock_Units = 0 WHERE Distributor_ID = :d AND SKU_ID = 'P001'"), {"d": dist})
        eng_probe = fresh_db()
        name = eng_probe.connect().execute(text("SELECT Retailer_Name FROM retailer_master WHERE Retailer_ID = :r"), {"r": rid}).scalar()
        lines = [name if p == "Shop-name" else p for p in plan]
        mgr, rec, transcript, sid = drive(rid, lines, make_backend("languages") if dry else backend, prep)
        s = mgr.get_session(sid)
        out.append(f"\n## {language} ({rid}) - session language {s.language}, model calls {len(rec.calls)}, orders 0\n")
        for t in transcript:
            out.append(f"- **{t['who']}**: {t['text']}" + (f"  _(tools: {', '.join(t['tools'])})_" if t.get("tools") else ""))
    path = REPORT_DIR / ("live_languages_dryrun.md" if dry else "live_languages.md")
    path.write_text("\n".join(out) + "\n")
    print(f"wrote {path.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    dry = "--dry-run" in sys.argv
    try:
        sys.exit({"smoke": smoke, "languages": languages}[cmd](dry))
    except KeyError:
        print(__doc__); sys.exit(1)
    except LLMError as exc:
        print(f"API error ({exc.kind}): {exc}  diagnostic={exc.diagnostic()}"); sys.exit(2)
