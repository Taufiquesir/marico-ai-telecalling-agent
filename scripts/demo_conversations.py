"""Replay example conversations through the real agent stack with a SCRIPTED model.

The retailer lines, the agent wording and the tool requests are scripted (no API key, no cost). What is
real: the state machine, language tracking, safety checks, tool validation/execution and the Phase 1
engine writing to a throw-away copy of the database. Use it to see the plumbing, not Claude's wording.

    .venv/bin/python scripts/demo_conversations.py [hindi|english|switch|all]
"""
from __future__ import annotations

import json
import shutil
import sys
import tempfile
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent.conversation import ConversationManager  # noqa: E402
from agent.testing import ScriptedLLM, say, use  # noqa: E402
from config.settings import WORKBOOK_PATH  # noqa: E402
from engine.db import get_engine  # noqa: E402
from engine.ops_schema import ensure_schema  # noqa: E402
from scripts.load_data import load_workbook_to_db  # noqa: E402

NOW = datetime(2026, 11, 20, 17, 30)
Step = tuple[str, list]          # (retailer line or "" for the opening, scripted model responses)


def fresh_engine():
    tmp = tempfile.mkdtemp()
    eng = get_engine(f"sqlite:///{tmp}/demo.db")
    load_workbook_to_db(WORKBOOK_PATH, engine=eng)
    ensure_schema(eng)
    return eng


def run(title: str, retailer: str, opening: str, steps: list[Step]) -> None:
    llm = ScriptedLLM([say(opening)])
    mgr = ConversationManager(fresh_engine(), llm, clock=lambda: NOW)
    start = mgr.start_conversation(retailer)
    sid = start["session_id"]
    print(f"\n{'=' * 78}\n{title}   (retailer {retailer}, call {start['call_id']})\n{'=' * 78}")
    print(f"AGENT    : {start['reply']}   [state={start['state']}, lang={start['language']}]")
    for retailer_line, responses in steps:
        llm.reply(*responses)
        r = mgr.process_retailer_message(sid, retailer_line)
        print(f"RETAILER : {retailer_line}")
        print(f"AGENT    : {r.reply}   [state={r.state}, lang={r.language}]")
    s = mgr.get_session(sid)
    print("\n-- tool-call trace --")
    n = 0
    pending = None
    for e in s.events:
        if e["type"] == "tool_call":
            pending = e["data"]
        elif e["type"] == "tool_result" and pending:
            n += 1
            args = json.dumps(pending.get("args"), ensure_ascii=False)
            print(f"{n:>2}. [{pending['state']:<21}] {pending['tool']}({args}) -> ok={e['data']['ok']} code={e['data']['code']}")
        elif e["type"] == "state_transition":
            d = e["data"]
            print(f"      state: {d['from']} -> {d['to']}  (signal {d['signal']})")
    print(f"-- order: {s.order_id}  call closed: {s.closed}  messages kept: {len(s.messages)}")


def hindi():
    run("HINDI CONVERSATION", "R002", "Namaste ji, main Marico ka AI assistant bol raha hoon. Kya main Modern Kirana Store se baat kar raha hoon?", [
        ("Haan ji, main Modern Kirana Store se bol raha hoon", [use(("verify_identity", {"stated_name": "Modern Kirana Store"})),
         say("Dhanyavaad ji. Kya abhi ek chhota sa order lene ka sahi samay hai?")]),
        ("Haan bataiye", [use(("report_retailer_intent", {"intent": "PROCEED"})), say("Ji, aapko kya chahiye is baar?")]),
        ("Parachute 500 ml das chahiye", [use(("search_products", {"query": "Parachute 500 ml"})),
         use(("add_item", {"sku_id": "P001", "quantity_text": "das"})), say("Parachute 500 ml ke das pieces add kar diye ji. Aur kuch?")]),
        ("Bas itna hi", [use(("get_summary", {})), say("Aapka order: Parachute 500 ml, 10 pieces, total ₹1,760. Kya main order confirm kar doon?")]),
        ("Theek hai", [use(("confirm_order", {})), say("Maaf kijiye ji, kya aap clearly 'haan' bol kar confirm karenge?")]),
        ("Haan confirm kar dijiye", [use(("confirm_order", {})), use(("end_call", {"outcome": "ORDER_PLACED"})),
         say("Dhanyavaad ji! Aapka order ORD-000001 confirm ho gaya hai.")]),
    ])


def english():
    run("ENGLISH CONVERSATION", "R002", "Hello, this is Marico's AI assistant. Am I speaking with Modern Kirana Store?", [
        ("Yes, this is Modern Kirana Store", [use(("verify_identity", {"stated_name": "Modern Kirana Store"})),
         say("Thank you. Is this a good time to take a quick order?")]),
        ("Sure, go ahead", [use(("report_retailer_intent", {"intent": "PROCEED"})), say("Great. What do you need today?")]),
        ("Please send me ten pieces of Parachute 500 ml", [use(("search_products", {"query": "Parachute 500 ml"})),
         use(("add_item", {"sku_id": "P001", "quantity_text": "ten"})), say("Added ten Parachute 500 ml. Anything else?")]),
        ("No, that is all", [use(("get_summary", {})), say("Your order: Parachute 500 ml, 10 pieces, total ₹1,760. Shall I confirm it?")]),
        ("Yes, confirm it", [use(("confirm_order", {})), use(("end_call", {"outcome": "ORDER_PLACED"})),
         say("Done! Your order ORD-000001 is confirmed. Thank you!")]),
    ])


def switch():
    run("LANGUAGE SWITCH (Hindi -> English, with a quantity change)", "R002", "Namaste ji, main Marico ka AI assistant hoon. Aap kaun bol rahe hain?", [
        ("Haan main Modern Kirana Store se bol raha hoon", [use(("verify_identity", {"stated_name": "Modern Kirana Store"})),
         say("Dhanyavaad ji. Kya abhi order ka sahi samay hai?")]),
        ("Haan bataiye", [use(("report_retailer_intent", {"intent": "PROCEED"})), say("Ji, kya chahiye?")]),
        ("Parachute 500 ml das chahiye", [use(("search_products", {"query": "Parachute 500 ml"})),
         use(("add_item", {"sku_id": "P001", "quantity_text": "das"})), say("Das pieces add kar diye ji. Aur kuch?")]),
        ("Please speak in English, and make it fifteen instead", [use(("update_item", {"sku_id": "P001", "quantity_text": "fifteen"})),
         say("Sure, I will continue in English. I changed it to fifteen pieces of Parachute 500 ml. Anything else?")]),
        ("No, that is all", [use(("get_summary", {})), say("Your order: Parachute 500 ml, 15 pieces, total ₹2,640. Shall I confirm?")]),
        ("Yes please confirm", [use(("confirm_order", {})), say("Confirmed! Your order ORD-000001 is placed. Thank you!")]),
    ])


if __name__ == "__main__":
    which = sys.argv[1] if len(sys.argv) > 1 else "all"
    for name, fn in (("hindi", hindi), ("english", english), ("switch", switch)):
        if which in (name, "all"):
            fn()
