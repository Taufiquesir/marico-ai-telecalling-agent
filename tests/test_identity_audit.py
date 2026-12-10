"""Audit additions: fresh-call reset, locked state across a second call, partial/no-name cannot unlock, DNC/consent intact."""
from __future__ import annotations

from agent.conversation import ConversationManager
from agent.testing import ScriptedLLM
from tests.agent_helpers import add_parachute, clock, count, new_call, say, use
from tests.conftest import DNC_RETAILER, RETAILER, scalar


def _say(mgr, llm, sid, heard, stated=None):
    llm.reply(use(("verify_identity", {"stated_name": stated or heard})), say("ok"))
    return mgr.process_retailer_message(sid, heard)


def test_lock_and_counter_do_not_leak_into_a_fresh_call(engine):
    mgr, llm, sid = new_call(engine)
    for _ in range(3):
        _say(mgr, llm, sid, "नेटवर्क कम्पनी")
    assert mgr.get_session(sid).identity_locked
    llm.reply(say("Namaste ji, main Marico ka AI assistant hoon. Aap kaun?"))
    start = mgr.start_conversation(RETAILER)
    assert start["ok"]
    s2 = mgr.get_session(start["session_id"])
    assert s2.identity_attempts == 0 and not s2.identity_locked and not s2.verified
    _say(mgr, llm, start["session_id"], "Modern Kirana Store")
    assert mgr.get_session(start["session_id"]).verified


def test_partial_and_no_name_never_set_verified_or_unlock_history(engine):
    mgr, llm, sid = new_call(engine)
    _say(mgr, llm, sid, "Modern Karan Store")        # PARTIAL
    _say(mgr, llm, sid, "store ji")                  # NO_NAME
    s = mgr.get_session(sid)
    assert not s.verified and scalar(engine, "SELECT identity_verified FROM calls") == 0
    add_parachute(mgr, llm, sid)
    assert count(engine, "cart_items") == 0 and count(engine, "orders") == 0


def test_do_not_call_retailer_cannot_start_a_call(engine):
    llm = ScriptedLLM([say("hi")])
    mgr = ConversationManager(engine, llm, clock=clock)
    assert not mgr.start_conversation(DNC_RETAILER)["ok"]
