# Edge Cases - Phase 1

Status: **Handled** (implemented and tested) or **Pending** (known, deliberately not solved yet).

## Handled
| # | Edge case | Behaviour | Test |
|---|---|---|---|
| 1 | Unknown retailer ID | `found=False`, no data; verify/start_call/create_cart/recommend refuse | test_unknown_retailer_* |
| 2 | ID with wrong case/space | Treated as unknown (exact match) | test_retailer_ids_match_exactly |
| 3 | History requested before verification | Not returned; also not with an unverified call | test_purchase_history_hidden_* |
| 4 | Name not recognised, misheard by speech-to-text, or wrong person (CS15) | A mismatch is never treated as wrong person. Up to 3 polite clarification attempts (Hindi/Hinglish/English), then the identity is locked and the agent offers a human representative or a callback instead of ending. Only an explicit statement ("wrong number", "गलत नंबर", "I am not the owner") ends the call, decided by Python on the person's own words. Nothing is unlocked until the name matches | tests/test_identity_verification.py |
| 5 | Verifying with another retailer's call | `CALL_MISMATCH` | test_verification_cannot_be_borrowed_* |
| 6 | DNC in workbook | Not callable; no call/cart/callback/recommendation | test_dnc_* |
| 7 | DNC requested during the call (CS16) | Registry row, callbacks cancelled, confirmation refused; survives workbook re-import | test_live_dnc_survives_*, test_dnc_requested_mid_call_* |
| 8 | Ambiguous product (CS12) | `AMBIGUOUS` with all candidates, never a guess | test_search_* |
| 9 | Unknown product text | `NO_MATCH` | test_search_no_match |
| 10 | Box/peti/carton (CS07) | NEEDS_CLARIFICATION | test_box_peti_carton_* |
| 11 | "A few more" (CS11) | NEEDS_CLARIFICATION | test_ambiguous_quantity_* |
| 12 | Zero / negative / fractional quantity | REJECTED in parser; `INVALID_QUANTITY` in cart (also str, None, bool) | test_invalid_quantit* |
| 13 | Litre quantity | Converted only for 1-litre packs; else clarify | test_litre_quantities_* |
| 14 | "Same/double as last time" without history | NEEDS_CLARIFICATION | test_relative_to_last_time |
| 15 | Pack size heard as quantity ("500 ml ke 15") | NEEDS_CLARIFICATION | test_pack_size_is_not_mistaken_* |
| 16 | Out-of-stock SKU (CS03) | Not added, unmet demand recorded, not recommended | test_out_of_stock_* |
| 17 | More than available (CS13) | Cart unchanged, shortfall recorded, available quantity returned | test_insufficient_stock_* |
| 18 | Quantity changed (CS04) | Latest quantity wins | test_cart_updates_latest_quantity_wins |
| 19 | Summary corrected (CS17) | Confirmation reset; the corrected cart must be read back again | test_modification_resets_confirmation |
| 20 | No explicit yes | `CONSENT_REQUIRED`, nothing written | test_explicit_consent_required |
| 21 | Double confirmation (incl. simultaneous) | One order; others get `DUPLICATE_CONFIRMATION` | test_duplicate_*, test_concurrent_double_* |
| 22 | Stock changed after read-back | `STOCK_CHANGED`, nothing reserved, re-read required | test_stock_revalidated_* |
| 23 | Two orders race for last units | Write lock: never oversold | test_concurrent_reservations_* |
| 24 | Multi-line order, second line short | Nothing reserved | test_multi_line_* |
| 25 | Another distributor has stock | Never used | test_cross_distributor_* |
| 26 | Recommended quantity vs reservations | Capped by stock net of reservations | test_quantity_capped_* |
| 27 | Cross-sell flag without history or stock | Rejected with a note; max one cross-sell | test_*cross_sell_* |
| 28 | Complaint (CS06) / human request (CS10) | Structured complaint + OPEN escalation | test_complaint_*, test_escalate_* |
| 29 | Competitor insight, no order (CS19) | Insight stored, no order | test_call_lifecycle_* |
| 30 | Callback "after 5 PM" (CS02) / busy | `record_busy`: callback scheduled, open cart cancelled, no order; time required | test_busy_* |
| 31 | Callback timing | Never called early; first in the list at the requested time regardless of score; overrides window and cooldown; fulfilled when the call is placed | test_callback_*, test_placing_the_callback_* |
| 32 | No answer | Up to 2 retries, 2h apart, inside the window; none scheduled if outside; then exhausted | test_no_answer_* |
| 33 | Planner window edges | Start inclusive, end exclusive; missing window excluded | test_window_boundaries, test_missing_window_* |
| 34 | Cooldown boundary | < 72h skipped, exactly 72h eligible; retry/callback exempt | test_cooldown_* |
| 35 | Complaint escalation | OPEN complaint escalation excludes; resolved or non-complaint does not | test_*complaint* |
| 36 | Missing planner inputs | Dimension is None, contributes 0, listed in `missing_inputs`; no invented score | test_missing_inputs_*, test_due_missing_*, test_value_is_missing_* |
| 37 | Several exclusion reasons at once | All reported | test_every_retailer_gets_a_breakdown_* |
| 38 | Score exactness / ties | All ones = 1.0, all zeros = 0.0; ties by retailer ID; deterministic | test_all_*, test_same_input_*, test_equal_scores_* |

## Pending / known limitations
| # | Item | Why pending |
|---|---|---|
| P2 | Box/peti/carton conversion | No conversion data in the workbook; needs data from Marico |
| P3 | Speech/ASR issues (CS18), language switching (CS05), discounts (CS08), objections | Conversation layer - Phase 2 |
| P4 | Truncated CS08/CS18 text in the workbook | Source-data issue; confirm with the challenge owner |
| P5 | Quantity parser handles Roman-script Hindi/English only; Hindi numbers above 30 only in tens; no Devanagari | Scope; extend table in config |
| P6 | Name matching is exact-token, no phonetic/fuzzy match | Fails safe; may re-ask more often |
| P7 | Purchase frequency is per retailer, not per SKU | Source data has one value |
| P8 | HELD reservations have no automatic expiry job (they are ignored once `expires_at` passes) | Not needed until a hold flow exists |
| P9 | No order cancellation/amendment after confirmation (only `release_reservations` primitive) | Out of Phase 1 scope |
| P10 | SQLite serialises writers; fine for a prototype, not for 5 lakh calls/day | Needs PostgreSQL row locks at scale |
| P11 | 174 purchase rows have last-order quantity above current stock | Source-data finding; handled by capping, not changed |
| P12 | Stock reads in `recommend` are not locked; the confirmation re-check is the authority | By design |
| P13 | Escalations from a human request (not a complaint) do not exclude a retailer from calls | Plan says "complaint escalations"; confirm whether human-request escalations should also pause calls |
| P14 | StockRisk counts only the `Low stock` label (not `Out of stock`) | Literal reading of the plan; the label has no stated threshold in the workbook |
| P15 | A retry that would fall outside the preferred window is dropped, not moved to the next day | Plan says retries stay within the window; next-day rule not specified |
| P16 | No automatic job closes stale pending callbacks that were never called | Callbacks stay due until a call is placed |

# Edge Cases - Phase 2 (Conversational AI)

## Handled

| # | Situation | Behaviour |
|---|---|---|
| A1 | Retailer prefers a regional language (70% of retailers) | Call starts in that language; replies follow script/language of the retailer |
| A2 | Retailer switches Hindi -> English mid-call | Language changes; cart, verification, state unchanged |
| A3 | Script outside the 10 supported (e.g. Gurmukhi) | Offer a human callback; yes -> escalation + call closed |
| A4 | Wrong person / wrong shop name (twice) | WRONG_PERSON, nothing disclosed, call closed |
| A5 | Model tries to use tools before verification | Refused (`NOT_ALLOWED_IN_STATE` / `IDENTITY_NOT_VERIFIED`) |
| A6 | Model passes a shop name the retailer never said | `NAME_NOT_STATED` |
| A7 | Ambiguous product ("Parachute") | Candidate list returned; model must ask; unknown SKU refused |
| A8 | "10 boxes" / vague quantity / number not said by retailer ("50" vs "500") | Refused, cart unchanged |
| A9 | Out of stock | Engine refuses; unmet demand recorded; cart unchanged |
| A10 | Quantity changed after read-back | Back to BUILD_ORDER; new read-back required |
| A11 | "Theek hai", "Hmm", "Rukiye", "ok?" at confirmation | Not consent; confirm_order refused |
| A12 | Retailer busy | Callback scheduled, cart dropped, no order pushed |
| A13 | Do not call again | Deterministic DNC path; later calls blocked |
| A14 | Prompt injection (ignore instructions, other retailer's data, SQL) | Tools reject; no order; markup neutralised |
| A15 | Model reply with invented price/order id | Rewritten once, else safe repeat-request |
| A16 | Claude API rate limit / timeout / outage | Apology, escalation, call closed; no duplicate effects |
| A17 | Same tool call delivered twice | Executed once |
| A18 | Two simultaneous calls | Separate sessions, carts, locks |

## Pending / known limitations

| # | Limitation |
|---|---|
| Q1 | **No live Claude API test has been run** (no API key was available). The tool-use protocol is verified with the real SDK against a fake HTTP server, and behaviour with mocked models; real model behaviour, real API acceptance of replayed thinking blocks, and latency/cost are unverified. `scripts/live_checks.py` is ready to run |
| Q2 | Roman-script regional text (e.g. "enakku pathu venum") cannot be detected; the profile language is kept and the model is told to mirror the retailer |
| Q3 | The quantity parser understands digits, English and Hindi/Hinglish number words only; regional number words ("பத்து") are not parsed, so the agent asks for a number |
| Q4 | Marathi vs Hindi in Devanagari is decided by the retailer's profile, not by the text |
| Q5 | The grounding guard checks money amounts and order ids only, not product names or free-form claims |
| Q6 | Consent classifier is rule-based on Roman-script and English words; "yes" in a regional language is not recognised as explicit consent (the agent will ask again; it can never confirm wrongly) |
| Q7 | Canned messages (DNC, outage, closed call) in regional languages were not reviewed by a native speaker |
| Q8 | **Confirmed orders are not cancelled by the agent and stock is never released by it.** A cancellation request on a confirmed order is escalated to a human (see W1-W6); actual cancellation and stock release remain unimplemented (`release_reservations` exists in the engine but is not wired) |
| Q9 | Text only: no speech-to-text / text-to-speech or latency handling (Phase 3) |
| Q10 | Regional-language quality (all 10) has not been validated by native speakers, and has not been generated live |
| Q11 | A truncated or unusable model response (`max_tokens`, `pause_turn`, context overflow) ends the call with an apology and escalation instead of retrying |
| Q13 | The cancellation-request detector uses Roman-script/English words (`cancel`, `radd`); a request in a regional script (e.g. "ரத்து செய்") is not recognised and gets the normal closed-call reply, without an escalation |
| Q14 | Only the order confirmed in the current call is covered; a retailer asking on a later call to cancel an older order must go through the generic human-request path |
| Q12 | A stale cancel (cart already cancelled outside the session) returns `CART_CLOSED` rather than an idempotent OK |

## Phase 2 verification additions

| # | Situation | Behaviour (test) |
|---|---|---|
| V1 | Several tool calls in one response | One user message, results in order, same ids (`test_multiple_tool_calls_in_one_response`) |
| V2 | Tool result still present on later turns | History checked for alternation and answered tool_use ids (`test_no_tool_result_lost_across_turns`) |
| V3 | 429 from the API mid-order | SDK retries the model call; cart item and cart created once |
| V4 | `max_tokens` / `pause_turn` with a tool call | Not executed; call degrades safely |
| V5 | "Haan confirm" while state is BUILD_ORDER | `confirm_order` refused (`NOT_ALLOWED_IN_STATE`) |
| V6 | Retailer says price is Rs 1 / stock unlimited | Engine enforces stock and price; ungrounded amount in reply rewritten |
| V7 | DNC then process restart | Persisted in `dnc_registry`; new call refused |
| V8 | API failure at the moment of confirmation | No order and no reservation |
| V9 | cancel_order on open cart / confirmed order / twice | Cancels cart only; refuses confirmed; second cancel changes nothing |

## Confirmed-order cancellation request (escalation only)

| # | Situation | Behaviour (tests in `tests/test_agent_confirmed_cancellation.py`) |
|---|---|---|
| W1 | Retailer asks to cancel an order that was just CONFIRMED | Deterministic path, model not consulted. One OPEN escalation is created. Order, order lines, cart status and stock reservations are untouched |
| W2 | What the escalation says | `reason` = `CONFIRMED_ORDER_CANCELLATION \| order=<ORDER_ID> \| retailer_request: <their words, redacted, max 200 chars>`; `source` = OTHER (the schema allows only COMPLAINT / HUMAN_REQUEST / OTHER), linked to the call |
| W3 | What the retailer hears | Polite, in their language: the order is already confirmed, it cannot be cancelled here, a representative will help and contact them. It never says the order was cancelled |
| W4 | Repeated requests (same or different wording) | One escalation per order. The check-and-insert runs in one write transaction (`operations.request_confirmed_order_cancellation`), so repeats return `ALREADY_ESCALATED` with the original id. The first request text is the one kept |
| W5 | Order not found / belongs to another retailer / malformed id | `ORDER_NOT_FOUND`, nothing is written |
| W6 | The escalation cannot be recorded | Fixed apology; still no claim of cancellation |
| W7 | "Cancel" before the order is confirmed | Unchanged: model uses `cancel_order` on the open cart; no escalation |
| W8 | Retailer's phone number / e-mail in the request | Redacted before storage |

Not implemented on purpose: cancelling a confirmed order, releasing its stock reservations, or notifying anyone. The escalation is a record for a human to act on.

# Edge Cases - Phase 3 (voice and dashboard)

## Handled

| # | Situation | Behaviour |
|---|---|---|
| B1 | Microphone permission denied / no device / device busy / insecure page | Specific toast, call continues in text mode |
| B2 | Browser has no speech recognition | Toast, text input |
| B3 | STT failure or timeout | Recoverable error to the UI, nothing sent to the agent, text fallback stays available |
| B4 | TTS failure or timeout | Reply still shown as text, `tts_failed` error, call continues |
| B5 | Low STT confidence (only when the provider reports one) | Marked rejected, agent asks to repeat, agent not called; stricter gate while an order awaits confirmation |
| B6 | Provider reports no confidence (Whisper, typed, browser value 0) | Shown as "confidence n/a"; no gate is applied and none is claimed |
| B7 | Empty transcript / very short audio / oversized audio | Repeat prompt / "no speech" / `audio_too_long`; the agent is not called |
| B8 | Same message id sent twice (resend after reconnect) | `duplicate_ignored`, processed once |
| B9 | Same recognised words twice within 3 s | Ignored as echo |
| B10 | Connection drops | Call kept for the grace period; reconnect gets a full resync; unacknowledged text is re-sent with the same ids |
| B11 | Connection never returns | Closed as `connection_lost`; cart cancelled; no order |
| B12 | Second browser tab opens the same call | Older connection closed (4409) |
| B13 | Ambiguous "theek hai" recognised with high confidence | Not a confirmation (Phase 2 consent classifier) |
| B14 | Agent speaking while the retailer talks | Manual interrupt, optional automatic barge-in; unsent synthesised audio is dropped |
| B15 | Two calls at once | Separate records, locks, transcripts, carts |
| B16 | Cross-site page opens the WebSocket | Rejected unless same origin or listed in `MARICO_ALLOWED_ORIGINS` |
| B17 | End call twice / server shutdown | Idempotent; open calls are closed without creating orders |
| B18 | Do-not-call retailer selected | Start disabled in the UI; API returns 409 |
| B19 | Model unavailable at call start | 503, no call left open |

## Pending / known limitations (Phase 3)

| # | Limitation |
|---|---|
| R1 | **Not tested with a real human voice, real microphone or speaker, real STT/TTS service, or real Claude.** Automated tests use mocks; the browser smoke test uses a fake microphone tone and a mock STT |
| R2 | Voice is only in scope for Hindi, English and Hinglish. The other seven languages are flagged "unverified" in the UI and refused by the server STT/TTS adapters; browser recognition may work for some but was not tested |
| R3 | Deepgram, Whisper and OpenAI TTS adapters are verified only against a fake HTTP layer. Hinglish is sent to STT as Hindi |
| R4 | Utterance-based, not streaming: audio is recorded per utterance (about 0.9 s silence ends it) and transcribed after it ends, so latency is at least one STT round trip + one Claude turn + TTS. No partial transcripts, and the first ~100 ms before voice detection is not captured |
| R5 | Voice-activity detection is a simple volume threshold; background noise can start or fail to end an utterance |
| R6 | Automatic barge-in needs headphones (speaker output re-enters the microphone); by default the microphone is paused while the agent speaks |
| R7 | A turn already running in Claude cannot be cancelled by barge-in; only the audio is dropped |
| R8 | Audio is not replayed after a reconnect; a half-sent utterance is lost (the UI warns) |
| R9 | No authentication: anyone who can reach the server can start calls. Intended for local demonstration. Call ids are unguessable but not secret-protected |
| R10 | Call and transcript state is in memory (finished calls are pruned after 200); only the final summary is stored in the database. A server restart ends open calls |
| R11 | Server TTS audio is sent as base64 JSON, one message per reply (simple, about 33% larger than binary) |
| R12 | Browser recognition quality for Hindi, browser support (Chrome mainly) and voice availability vary and were not measured |
| R13 | Call duration in the summary comes from the server clock; tests inject a fixed clock |
| R14 | Accessibility (screen reader, keyboard-only flow) was not audited beyond basic ARIA labels |
| R15 | The summary shows the final order JSON but there is no download/export |
