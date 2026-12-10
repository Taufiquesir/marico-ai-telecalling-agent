"""Identity verification: Devanagari/Latin names, ASR variants, retries, wrong-person rules, callback escalation."""
from __future__ import annotations

import json

import pytest

from agent.safety import detect_wrong_person
from engine.identity_matching import MATCH, MISMATCH, NO_NAME, PARTIAL, match_name, normalise_text, phonetic_key
from engine.operations import start_call
from engine.retailer_service import get_retailer_context, verify_identity
from tests.agent_helpers import NOW, add_parachute, count, new_call, say, tool_json, use
from tests.conftest import RETAILER, scalar

REGISTERED = "Modern Kirana Store"


# ------------------------------------------------------------------ matcher: names in both scripts
@pytest.mark.parametrize("stated", [
    "Modern Kirana Store", "modern kirana store", "MODERN KIRANA STORE", "Modern", "Modern Kirana", "Modern Stores ji",
    "मॉडर्न किराना स्टोर", "मोडर्न किराना स्टोर", "मॉडर्न", "माडर्न किराना", "मॉडर्न किराना स्टोर जी",
    "Modern किराना Store", "मॉडर्न Kirana Store", "Modern Kirna Store", "Modren Kirana Store", "Modern-Kirana, Store!",
    "  Modern   Kirana​ Store  ", "Modern's Kirana Store"])
def test_correct_names_match_in_any_script_and_spelling(stated):
    assert match_name(stated, REGISTERED).status == MATCH


@pytest.mark.parametrize("stated,registered", [
    ("गुप्ता स्टोर", "Gupta Stores"), ("गुप्ता स्टोर्स", "Gupta Stores"), ("गुप्ता जी", "Gupta Stores"),
    ("शर्मा जी", "Sharma Traders"), ("शर्मा ट्रेडर्स", "Sharma Traders"), ("महालक्ष्मी डेली नीड्स", "Mahalaxmi Daily Needs"),
    ("Maha Laxmi Daily Needs", "Mahalaxmi Daily Needs"), ("Mahalakshmi daily needs", "Mahalaxmi Daily Needs"),
    ("कृष्णा सुपर स्टोर", "Krishna Super Store"), ("Sharma ji", "Sharma Traders")])
def test_hindi_and_english_names_of_other_retailers(stated, registered):
    assert match_name(stated, registered).status == MATCH


def test_registered_aliases_are_accepted():
    assert match_name("आधुनिक भंडार", [REGISTERED, "Aadhunik Bhandar"]).status == MATCH
    assert match_name("आधुनिक भंडार", REGISTERED).status != MATCH


def test_the_observed_asr_output_is_not_a_match_and_not_a_crash():
    res = match_name("नेटवर्क कम्पनी", REGISTERED)
    assert res.status == MISMATCH and res.matched == ()
    assert match_name("Network Company", REGISTERED).status == MISMATCH


@pytest.mark.parametrize("stated,registered,status", [
    ("Gupta Traders", "Sharma Traders", MISMATCH), ("गुप्ता स्टोर", REGISTERED, MISMATCH),
    ("Sharma Gupta", "Sharma Traders", PARTIAL), ("Modern Karan", REGISTERED, PARTIAL),
    ("Traders", "Sharma Traders", NO_NAME), ("जी", "Sharma Traders", NO_NAME), ("स्टोर", REGISTERED, NO_NAME),
    ("", REGISTERED, NO_NAME), ("Sharma", "Mahalaxmi Daily Needs", MISMATCH)])
def test_other_names_are_partial_mismatch_or_empty(stated, registered, status):
    assert match_name(stated, registered).status == status


def test_normalisation_and_phonetic_keys():
    assert normalise_text("  Ｍｏｄｅｒｎ ‍ Kirana-Store!! ") == "modern kirana store"
    assert phonetic_key("Mahalaxmi") == phonetic_key("महालक्ष्मी") == phonetic_key("Mahalakshmi")
    assert phonetic_key("Gupta") == phonetic_key("गुप्ता")


# ------------------------------------------------------------------ engine: verification unlocks nothing unless MATCH
def test_engine_verifies_devanagari_but_partial_and_mismatch_unlock_nothing(engine):
    call = start_call(RETAILER, engine=engine, now=NOW).data["call_id"]
    assert verify_identity(RETAILER, "नेटवर्क कम्पनी", call, engine).status == "NAME_MISMATCH"
    assert verify_identity(RETAILER, "Modern Karan", call, engine).status == "PARTIAL_MATCH"
    assert get_retailer_context(RETAILER, call, engine).purchase_history is None
    ok = verify_identity(RETAILER, "मॉडर्न किराना स्टोर", call, engine)
    assert ok.verified and ok.status == "VERIFIED"
    assert get_retailer_context(RETAILER, call, engine).purchase_history


# ------------------------------------------------------------------ wrong-person detection
@pytest.mark.parametrize("text", [
    "wrong number", "Sorry ji, yeh wrong number hai", "galat number lagaya hai", "yeh number galat hai", "गलत नंबर",
    "आपने गलत नंबर लगाया है", "रॉन्ग नंबर", "मैं वो नहीं हूं", "main woh nahi hoon", "यहां कोई गुप्ता नहीं रहता",
    "yahan koi Gupta nahi rehta", "I am not the owner", "this is not the shop", "मैं दुकान का मालिक नहीं हूं"])
def test_explicit_wrong_person_statements_are_recognised(text):
    assert detect_wrong_person(text)


@pytest.mark.parametrize("text", [
    "नेटवर्क कम्पनी", "Modern Kirana Store", "haan bataiye", "abhi time nahi hai", "मैं ठीक हूं", "kaun bol raha hai",
    "कौन बोल रहा है", "gupta store hai", "wo stock nahi hai", "नहीं", "no",
    "yahan stock nahi hai", "yahan Parachute nahi hai", "यहां कोई स्टॉक नहीं है", "main wo nahi lunga", "मैं वो नहीं लूंगा", "मैं वो नहीं चाहता"])
def test_misheard_names_and_ordinary_refusals_are_not_wrong_person(text):
    assert not detect_wrong_person(text)


# ------------------------------------------------------------------ agent flow
def _say_name(mgr, llm, sid, heard, stated=None, reply="ok"):
    llm.reply(use(("verify_identity", {"stated_name": stated or heard})), say(reply))
    return mgr.process_retailer_message(sid, heard)


def test_devanagari_name_verifies_and_the_call_continues(engine):
    mgr, llm, sid = new_call(engine)
    r = _say_name(mgr, llm, sid, "मॉडर्न किराना स्टोर", reply="धन्यवाद जी। क्या अभी बात करने का समय है?")
    assert mgr.get_session(sid).verified and r.state == "PERMISSION" and not r.closed


def test_model_may_transliterate_what_was_said(engine):
    """The model passes 'Modern Kirana Store' for the heard words 'मॉडर्न किराना स्टोर': accepted (it was said)."""
    mgr, llm, sid = new_call(engine)
    r = _say_name(mgr, llm, sid, "मॉडर्न किराना स्टोर", stated="Modern Kirana Store")
    assert mgr.get_session(sid).verified and r.state == "PERMISSION"


def test_a_name_that_was_not_said_is_refused_and_not_counted(engine):
    mgr, llm, sid = new_call(engine)
    r = _say_name(mgr, llm, sid, "haan bataiye", stated="Modern Kirana Store")
    s = mgr.get_session(sid)
    assert not s.verified and s.identity_attempts == 0 and r.state == "IDENTITY_VERIFICATION"
    assert mgr.get_session(sid).tool_history[-1]["code"] == "NAME_NOT_STATED"


def test_observed_failure_three_misheard_turns_do_not_end_the_call(engine):
    """Regression for: 'नेटवर्क कम्पनी' -> NOT_VERIFIED -> FAILED_FINAL -> WRONG_PERSON -> call ended after two turns."""
    mgr, llm, sid = new_call(engine)
    for n in (1, 2):
        r = _say_name(mgr, llm, sid, "नेटवर्क कम्पनी", reply="माफ़ कीजिए जी, क्या आप दुकान का नाम फिर से बता सकते हैं?")
        s = mgr.get_session(sid)
        assert s.identity_attempts == n and not s.verified
        assert r.state == "IDENTITY_VERIFICATION" and not r.closed
        assert s.tool_history[-1]["code"] == "IDENTITY_NOT_VERIFIED"
    assert scalar(engine, "SELECT outcome FROM calls") is None            # still open, nothing recorded as wrong person
    r = _say_name(mgr, llm, sid, "मॉडर्न किराना", stated="मॉडर्न किराना")   # third attempt, now heard correctly
    assert mgr.get_session(sid).verified and r.state == "PERMISSION"


def test_clarification_prompts_are_polite_hindi_and_vary_by_attempt(engine):
    mgr, llm, sid = new_call(engine)
    _say_name(mgr, llm, sid, "नेटवर्क कम्पनी")
    out1 = json.loads(tool_json(llm)) if isinstance(tool_json(llm), str) else tool_json(llm)
    first = out1["data"]["suggested_reply"]
    _say_name(mgr, llm, sid, "नेटवर्क कम्पनी")
    second = (json.loads(tool_json(llm)) if isinstance(tool_json(llm), str) else tool_json(llm))["data"]["suggested_reply"]
    assert first != second and ("ji" in first.lower() or "जी" in first)
    assert "not a wrong person" in json.dumps(out1).lower() or "NOT a wrong person" in json.dumps(out1)


def test_retry_exhaustion_offers_human_or_callback_and_does_not_end_or_wrong_person(engine):
    mgr, llm, sid = new_call(engine)
    for _ in range(3):
        r = _say_name(mgr, llm, sid, "नेटवर्क कम्पनी")
    s = mgr.get_session(sid)
    assert s.identity_locked and not s.verified
    assert s.tool_history[-1]["code"] == "IDENTITY_UNRESOLVED"
    assert r.state == "IDENTITY_VERIFICATION" and not r.closed
    assert scalar(engine, "SELECT outcome FROM calls") is None
    # no more guessing once locked: even the correct name is refused (prevents brute-forcing the name)
    r = _say_name(mgr, llm, sid, "Modern Kirana Store")
    assert not mgr.get_session(sid).verified
    assert mgr.get_session(sid).tool_history[-1]["code"] == "IDENTITY_UNRESOLVED"


def test_unresolved_identity_can_be_handed_to_a_human_with_an_escalation(engine):
    mgr, llm, sid = new_call(engine)
    for _ in range(3):
        _say_name(mgr, llm, sid, "नेटवर्क कम्पनी")
    llm.reply(use(("escalate_to_human", {"reason": "identity could not be verified by the assistant"})),
              say("ठीक है जी, हमारा प्रतिनिधि आपसे संपर्क करेगा। धन्यवाद!"))
    mgr.process_retailer_message(sid, "हां प्रतिनिधि से बात करा दीजिए")
    assert count(engine, "escalations") == 1 and count(engine, "orders") == 0
    assert not mgr.get_session(sid).verified


def test_unresolved_identity_can_be_handed_to_a_callback(engine):
    mgr, llm, sid = new_call(engine)
    for _ in range(3):
        _say_name(mgr, llm, sid, "नेटवर्क कम्पनी")
    llm.reply(use(("schedule_callback", {"requested_for": "2026-11-21T17:00:00", "reason": "identity could not be verified"})),
              say("ठीक है जी, हम कल शाम को दोबारा कॉल करेंगे।"))
    mgr.process_retailer_message(sid, "कल शाम को कॉल कर लीजिए")
    assert count(engine, "callbacks") == 1 and count(engine, "orders") == 0


def test_model_cannot_declare_wrong_person_after_a_mismatch(engine):
    """The observed model behaviour: report WRONG_PERSON on its own. It is refused unless the person said so."""
    mgr, llm, sid = new_call(engine)
    _say_name(mgr, llm, sid, "नेटवर्क कम्पनी")
    llm.reply(use(("report_retailer_intent", {"intent": "WRONG_PERSON"})), use(("end_call", {"outcome": "WRONG_PERSON"})),
              say("Maaf kijiye ji."))
    mgr.process_retailer_message(sid, "नेटवर्क कम्पनी")
    s = mgr.get_session(sid)
    assert "WRONG_PERSON_NOT_CONFIRMED" in [t["code"] for t in s.tool_history]
    assert s.state.value != "WRONG_PERSON"


def test_wrong_person_in_hindi_ends_politely_and_shares_nothing(engine):
    mgr, llm, sid = new_call(engine)
    llm.reply(use(("report_retailer_intent", {"intent": "WRONG_PERSON"})), say("माफ़ कीजिए जी, गलत नंबर लग गया। धन्यवाद!"))
    r = mgr.process_retailer_message(sid, "आपने गलत नंबर लगाया है")
    assert r.closed and scalar(engine, "SELECT outcome FROM calls") == "WRONG_PERSON"
    blob = json.dumps([m for q in llm.requests for m in q["messages"]], ensure_ascii=False)
    assert "Modern Kirana" not in blob and "purchase_history" not in blob


def test_unverified_retailer_can_never_place_an_order(engine):
    mgr, llm, sid = new_call(engine)
    for _ in range(3):
        _say_name(mgr, llm, sid, "नेटवर्क कम्पनी")
    add_parachute(mgr, llm, sid)
    llm.reply(use(("confirm_order", {})), say("ok"))
    mgr.process_retailer_message(sid, "haan confirm kar dijiye")
    codes = [t["code"] for t in mgr.get_session(sid).tool_history]
    assert "ITEM_ADDED" not in codes and "ORDER_CONFIRMED" not in codes
    assert count(engine, "orders") == 0 and count(engine, "cart_items") == 0


def test_partial_name_asks_for_the_full_name(engine):
    mgr, llm, sid = new_call(engine)
    _say_name(mgr, llm, sid, "Modern Karan Store")
    assert mgr.get_session(sid).tool_history[-1]["code"] == "IDENTITY_PARTIAL"
    assert not mgr.get_session(sid).verified


def test_dnc_still_blocks_the_call_before_any_identity_check(engine):
    from agent.conversation import ConversationManager
    from agent.testing import ScriptedLLM
    from tests.agent_helpers import clock
    from tests.conftest import DNC_RETAILER
    mgr = ConversationManager(engine, ScriptedLLM([say("hi")]), clock=clock)
    assert not mgr.start_conversation(DNC_RETAILER)["ok"]


# ------------------------------------------------------------------ regression: every real dataset name must verify
def test_every_registered_dataset_name_verifies_itself_in_latin_and_upper_case(engine):
    from sqlalchemy import text
    with engine.connect() as c:
        names = {r[0] for r in c.execute(text("SELECT Retailer_Name FROM retailer_master"))}
    assert len(names) > 40 and any(n.startswith("A1 ") for n in names)       # includes the digit-bearing "A1 ..." names
    bad = [n for n in names for v in (n, n.upper(), n.lower()) if match_name(v, n).status != MATCH]
    assert not bad, bad


@pytest.mark.parametrize("stated", ["A1 Stores", "a1 stores", "A 1 Stores", "A1"])
def test_digit_bearing_names_match_and_wrong_digits_do_not(stated):
    assert match_name(stated, "A1 Stores").status == MATCH
    assert match_name("A2 Stores", "A1 Stores").status != MATCH
