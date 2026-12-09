"""Helpers for agent tests: build a manager over an isolated DB with a scripted (mock) model."""
from __future__ import annotations

import json
from datetime import datetime

from agent.conversation import ConversationManager
from agent.testing import ScriptedLLM, say, use
from tests.conftest import RETAILER, scalar

NOW = datetime(2026, 11, 20, 17, 30, 0)
GREET = "Namaste ji, main Marico ka AI assistant hoon. Aap kaun bol rahe hain?"


def clock():
    return NOW


def new_call(engine, retailer=RETAILER, greeting=GREET, steps=None, session_id=None):
    llm = ScriptedLLM([say(greeting)] + list(steps or []))
    mgr = ConversationManager(engine, llm, clock=clock)
    start = mgr.start_conversation(retailer, session_id)
    assert start["ok"], start
    return mgr, llm, start["session_id"]


def verify(mgr, llm, sid, name="Modern Kirana Store", say_text="Shukriya ji. Kya abhi order ka sahi samay hai?"):
    llm.reply(use(("verify_identity", {"stated_name": name})), say(say_text))
    return mgr.process_retailer_message(sid, f"Haan main {name} se bol raha hoon")


def proceed(mgr, llm, sid, text="Haan bataiye"):
    llm.reply(use(("report_retailer_intent", {"intent": "PROCEED"})), say("Bataiye ji, kya chahiye?"))
    return mgr.process_retailer_message(sid, text)


def add_parachute(mgr, llm, sid, qty_word="das", utterance=None):
    llm.reply(use(("search_products", {"query": "Parachute 500 ml"})),
              use(("add_item", {"sku_id": "P001", "quantity_text": qty_word})), say(f"{qty_word} Parachute 500 ml add kiye ji. Aur kuch?"))
    return mgr.process_retailer_message(sid, utterance or f"Parachute 500 ml {qty_word} chahiye")


def read_back(mgr, llm, sid, text="Bas itna hi"):
    llm.reply(use(("get_summary", {})), say("Aapka order read back kiya. Kya main confirm kar doon?"))
    return mgr.process_retailer_message(sid, text)


def to_confirmation(engine, retailer=RETAILER, name="Modern Kirana Store"):
    mgr, llm, sid = new_call(engine, retailer)
    verify(mgr, llm, sid, name)
    proceed(mgr, llm, sid)
    add_parachute(mgr, llm, sid)
    r = read_back(mgr, llm, sid)
    assert r.state == "EXPLICIT_CONFIRMATION", r
    return mgr, llm, sid


def tool_json(llm, index=-1):
    """Decode the tool_result block of the last request that contained one."""
    for req in reversed(llm.requests):
        for msg in reversed(req["messages"]):
            if msg["role"] == "user" and isinstance(msg["content"], list):
                blocks = [b for b in msg["content"] if b.get("type") == "tool_result"]
                if blocks:
                    return json.loads(blocks[index]["content"])
    raise AssertionError("no tool result found")


def count(engine, table, where="1=1", **params):
    return scalar(engine, f"SELECT COUNT(*) FROM {table} WHERE {where}", **params)
