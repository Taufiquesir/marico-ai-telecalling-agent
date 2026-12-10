# Phase 2 - Conversational AI Brain

The agent is a thin language layer on top of the deterministic Phase 1 engine. Claude (Anthropic API) writes the words and *asks* for actions through tools; Python decides what is allowed and the engine does the work.

## Architecture

```
 retailer text --> ConversationManager (agent/conversation.py)
                     |  sanitise, detect language, DNC fast path, classify consent
                     v
                  Claude (agent/llm_client.py)  <-- system prompt + state block (agent/prompts.py)
                     |  tool_use requests
                     v
                  ToolExecutor (agent/tool_executor.py)
                     |  validate args -> state allowed? -> identity verified? -> guards -> inject ids
                     v
                  Phase 1 engine (engine/*)  --> SQLite
                     |  result + state-machine signal
                     v
                  StateMachine (agent/state_machine.py)  (state lives in Python, not in the prompt)
```

## Modules

| Module | Responsibility |
|---|---|
| `agent/llm_client.py` | Official `anthropic` SDK wrapper. Key from `ANTHROPIC_API_KEY`; model, timeout, retries, effort from `config/settings.py` (env-overridable). SDK retries only the model call (no side effects). Errors normalised to `LLMError(kind)`. |
| `agent/tools.py` | JSON-schema definitions for the 16 approved tools plus `report_retailer_intent` and `cancel_order`; strict argument validation (no unknown keys, types, enums, lengths, control characters). `retailer_id`, `call_id`, `cart_id`, distributor are never tool arguments. No SQL / code tool exists. |
| `agent/tool_executor.py` | Policy layer between Claude and the engine (see below). Idempotent per `tool_use_id`. |
| `agent/state_machine.py` | 9 main states + CALLBACK, ESCALATION, DNC, WRONG_PERSON, NO_ORDER; legal transitions enforced; signals come from Python events only. |
| `agent/conversation.py` | `start_conversation`, `process_retailer_message`, `process_tool_calls`, `generate_response`, `end_conversation`; one isolated `Session` per call. |
| `agent/session.py` | Per-call state: retailer, call, cart, verified flag, language, history, tool history, consent signal, grounded numbers, lock. |
| `agent/language.py` | Language tracking for all 10 preferred languages in the data (Hindi, Marathi, Gujarati, Tamil, Telugu, Kannada, Malayalam, Bengali, Assamese, Odia) plus English and Hinglish; canned messages per language. |
| `agent/safety.py` | Consent classifier, DNC detector, input sanitiser, redaction, reply grounding guard. |
| `agent/prompts.py` | Static persona + hard rules (cacheable) and a per-turn state block. |
| `agent/event_log.py` | Audit log (memory, logger, `agent_events` table) with redaction. |
| `agent/testing.py` | `ScriptedLLM` for tests and demos (no API calls). |

## Language

`Retailer_Master.Preferred_Language` has 10 values (Hindi 30, Tamil 15, Gujarati 10, Marathi 10, Telugu 10, Assamese/Bengali/Kannada/Malayalam/Odia 5 each). The call starts in the retailer's preferred language. Each message is classified: non-Latin script identifies the language directly (the profile breaks Hindi/Marathi and Bengali/Assamese ties); Roman script is classified Hindi / English / Hinglish from function words, otherwise the current language is kept. A switch changes only the reply language: cart, verification and state are untouched. Scripts we do not support get a polite offer of a human callback.

## Safety enforced in Python (not by the prompt)

| Rule | Where |
|---|---|
| No tool use or history before verification | `requires_verified` + state check; `verify_identity` only accepts words the retailer actually said; `get_retailer_context` is stripped before verification |
| No skipping states | `StateMachine.TRANSITIONS`; tools declare allowed states |
| Order only on explicit consent | Consent is classified from the retailer's raw text (`safety.classify_confirmation`) only in state EXPLICIT_CONFIRMATION; `confirm_order` takes no arguments and needs that signal, a read-back of the latest cart, and passes through the engine's own checks |
| "Theek hai", "Hmm", "Rukiye", questions never confirm | classifier returns AMBIGUOUS/HOLD |
| Any cart change resets confirmation | `CART_MODIFIED` -> BUILD_ORDER; engine bumps cart version so an old read-back is invalid |
| No invented quantities | `quantity_text` must be quoted from the retailer's recent words (whole-word match) and is parsed by the Phase 1 quantity parser; boxes without a conversion are refused |
| No invented SKUs / prices / stock | SKUs must have come from search/recommend/history; all numbers come from the engine; reply amounts and order ids are checked against tool results and rewritten if ungrounded |
| One cross-sell per call | `OFFER_CROSS_SELL` only after `recommend` returned one and only once |
| Do-not-call | Deterministic: phrase detected, DNC recorded, cart cancelled, call closed, model not consulted |
| Prompt injection | Retailer text is sanitised (angle brackets neutralised, 600-char cap), labelled untrusted in the prompt, and cannot widen tool powers: unknown tools, extra arguments (other retailer ids), wrong-state calls are refused |
| Duplicate side effects | `tool_use_id` results are cached per session; engine operations are atomic and `confirm_order` is idempotent |
| API failure | Fixed apology in the retailer's language, human escalation logged, call ended; no retries of tool execution; history stays valid |

## Running

```
.venv/bin/python -m pytest -q                       # no network, no API key needed
.venv/bin/python scripts/demo_conversations.py all  # scripted replays of Hindi / English / switch calls
export ANTHROPIC_API_KEY=...                        # only for live use (not required by tests)
```
`MARICO_LLM_MODEL` (default `claude-opus-5-5`), `MARICO_LLM_TIMEOUT_SECONDS`, `MARICO_LLM_MAX_RETRIES`, `MARICO_LLM_EFFORT` configure the client.

## Verification status (what is proven, and how)

Three different kinds of evidence are kept apart on purpose.

| Kind | What it proves | What it does NOT prove | Where |
|---|---|---|---|
| **Mocked-model tests** (`ScriptedLLM`) | Python-side behaviour: state machine, tool gating, consent, identity, cart/order effects, DNC, injection resistance, failure handling, isolation | Anything about what Claude actually says or chooses | `tests/test_agent_scenarios.py`, `test_agent_units.py`, `test_agent_cancel_and_safety.py` |
| **SDK-transport tests** (real `anthropic` SDK, fake HTTP) | Our use of `messages.create`: request body, auth header, system/tool blocks, `stop_reason="tool_use"` handling, `tool_result` ids, several tools per response, thinking blocks replayed unchanged, SDK retry on 429 with no duplicate side effects, refusal of truncated responses | Real API acceptance of the requests, real model behaviour | `tests/test_agent_sdk_transport.py` |
| **Live API tests** (real Claude) | Smoke conversation and language matrix | - | `scripts/live_checks.py` (hand-run, paid). **Status: NOT RUN** - `ANTHROPIC_API_KEY` was not available when Phase 2 was verified |
| **Language-quality** | Whether Claude's regional-language text is natural and correct | Needs a native speaker | Not done; `live_checks.py languages` writes transcripts for review |

### Tool-use protocol (as implemented)
- `messages.create(model, max_tokens, system=[static+cache_control, dynamic], messages, tools)`; `tool_choice` and `thinking` are not sent (Opus 5.5: thinking is always on, forced tool choice is rejected).
- `stop_reason == "tool_use"`: every `tool_use` block is executed in order; all results go back in ONE user message, `tool_result` blocks first, each with the matching `tool_use_id`; failures carry `is_error: true`. The loop repeats (max 8) until a text answer.
- Only `end_turn`, `tool_use`, `stop_sequence` are acted on. `max_tokens`, `pause_turn`, `model_context_window_exceeded` and `refusal` raise `LLMError` **before** any tool runs (a truncated tool call is never executed).
- Assistant content is stored exactly as returned (`model_dump(exclude_none=True)`), so thinking blocks and signatures are replayed unchanged. Replay was verified against the SDK's request builder, not against the live API.
- SDK retries (429/5xx/connection) apply to the model call only; tools execute after a response is received, so a retry cannot repeat a side effect. Re-delivery of a `tool_use_id` returns the stored result.
- Tool execution is limited to the 18 registered tools; unknown names return `UNKNOWN_TOOL`.

### cancel_order audit
| Question | Finding |
|---|---|
| Cancels only an unconfirmed cart? | Yes. The engine cancels only carts in status OPEN. |
| Can it cancel a confirmed order? | **No.** Engine returns `CART_CLOSED`; the tool is also blocked by state (CLOSE) and the handler returns `ORDER_ALREADY_CONFIRMED`. Confirmed-order cancellation is **not implemented**. Instead, a cancellation request after confirmation is handled deterministically: one human escalation with reason `CONFIRMED_ORDER_CANCELLATION \| order=<id> \| retailer_request: ...` (no duplicates per order), and a polite reply that a representative will help. The order and its stock reservations are left unchanged. |
| Stock reservations? | Carts hold no stock; reservations are created only at confirmation. Cancelling an open cart therefore releases nothing and changes no stock (tested). `inventory_service.release_reservations` exists but no agent tool calls it. |
| Idempotent? | A second cancel changes nothing (engine refuses with `CART_CLOSED`, timestamp unchanged; through the session the tool is refused because the call is closed). It is safe to repeat but it is not an "ok" no-op. |

### Language limitations (each tested separately; see edge_cases.md Q-section)
- **Generation by the model:** unvalidated. No live run, no native-speaker review.
- **Script detection:** works for Tamil, Telugu, Kannada, Malayalam, Gujarati, Bengali/Assamese, Odia, Devanagari (tested). Hindi vs Marathi and Bengali vs Assamese rely on the retailer profile, not on the text.
- **Romanised regional text:** not detected; the profile language is kept.
- **Regional number words:** not parsed; the agent asks for a number (tested for 8 scripts).
- **Confirmation recognition:** regional-language "yes" is not recognised; the agent re-asks and can never confirm wrongly (tested for 8 scripts).

# Phase 3 - Voice agent and operations dashboard

Phase 3 puts a browser console and a speech layer around the unchanged Phase 2 agent. There is no new conversation or business logic: `api/` and `voice/` move messages and audio in and out, and every decision is still made by `agent/` and `engine/`. It is a **simulated** call in a browser. There is no real telephony.

## Architecture

```
 Browser (React + Vite + TypeScript)                       FastAPI process (api/)                         Existing code
 ----------------------------------------------            --------------------------------------        --------------------------
 microphone -> permission (getUserMedia)                    POST /calls/start  ---------------------->   ConversationManager
   |-> A) browser recognition (Web Speech API) --text-->    POST /calls/end                               (agent/conversation.py)
   |-> B) VAD + MediaRecorder --binary frames--->  WS       GET  /calls/{id}/status|transcript|order            |
 text box (always available) --------------text---> /calls/{id}/stream                                          v
                                                            CallService (api/calls.py)                    tools -> engine -> SQLite
 transcript, cart, tools, ops, order JSON <--events--       - duplicate prevention (message ids)               |
 speaker <- speechSynthesis (browser TTS)                   - confidence + empty-speech gates                  v
 speaker <- Web Audio (server TTS, base64 mp3) <--          - STT/TTS in worker threads with timeouts     Claude (Phase 2 llm_client)
                                                            - reconnect grace, final outcome persisted
                                                            voice/stt/*  voice/tts/*  (provider adapters)
```

Pipeline per turn: microphone -> speech-to-text -> `ConversationManager.process_retailer_message` -> Python tool execution -> Claude -> text-to-speech -> browser playback. Typed text enters at the same point as recognised text.

## Files

| Path | Purpose |
|---|---|
| `voice/stt/base.py`, `provider.py` | STT interface (`transcribe(audio, mime, language) -> STTResult(text, confidence or None)`) and provider selection |
| `voice/stt/deepgram.py`, `whisper.py`, `browser.py` | Provider implementations (kept separate). Deepgram reports a real confidence; Whisper reports none; `browser` = recognition happens in the browser |
| `voice/tts/base.py`, `provider.py`, `openai_tts.py`, `browser.py` | TTS interface and providers |
| `voice/stt/mock.py`, `voice/tts/mock.py` | Test doubles |
| `voice/http.py`, `config.py`, `languages.py` | stdlib HTTP helper, env settings, language/voice-tier facts |
| `api/app.py` | FastAPI routes + WebSocket; `api/calls.py` call runtime; `api/queries.py` read-only views and outcome persistence; `api/schemas.py` request validation |
| `frontend/` | React + Vite + TypeScript console (`src/audio`, `src/ws`, `src/state`, `src/components`) |
| `scripts/e2e_browser_smoke.py` | Headless-Chrome smoke test of the real stack |

## Configuration (environment only)

| Variable | Meaning | Default |
|---|---|---|
| `ANTHROPIC_API_KEY` | Claude (required for calls) | - |
| `MARICO_STT_PROVIDER` | `browser`, `deepgram`, `whisper`, `none` | `browser` |
| `MARICO_TTS_PROVIDER` | `browser`, `openai`, `none` | `browser` |
| `DEEPGRAM_API_KEY`, `OPENAI_API_KEY` | provider credentials | - |
| `MARICO_STT_MIN_CONFIDENCE` | repeat-request gate (only if a score exists) | 0.60 |
| `MARICO_STT_MIN_CONFIDENCE_CONFIRMATION` | stricter gate while a confirmation is pending | 0.80 |
| `MARICO_RECONNECT_GRACE_SECONDS` | how long a dropped call is kept | 45 |
| `MARICO_MAX_AUDIO_BYTES`, `MARICO_VOICE_TIMEOUT_SECONDS`, `MARICO_ALLOWED_ORIGINS` | limits, provider timeout, WebSocket origins | 2 MB, 15 s, localhost |

## API

| Endpoint | Behaviour |
|---|---|
| `POST /calls/start {retailer_id, mode}` | Validates the id (`R\d{3,6}`), 404 unknown, 409 do-not-call, 503 if the key is missing or the model is down. Returns an unguessable `call_id`, greeting, language from the retailer profile, and STT/TTS capabilities |
| `POST /calls/end {call_id, outcome, reason}` | Idempotent. Ends the conversation (never creates an order), persists the outcome |
| `GET /calls/{id}/status`, `/transcript`, `/order` | `/order` returns the confirmed order JSON, or `NO_CONFIRMED_ORDER` plus a cart preview. Reading the cart never marks it as "read back" |
| `WS /calls/{id}/stream` | Origin checked (same origin or configured). Client -> server: `user_text {id,text,source,confidence}`, `audio_start {mime}`, binary frames, `audio_end {id}`, `barge_in`, `ping`, `end`. Server -> client: `ready` (full resync), `transcript`, `agent_thinking`, `agent_audio` (base64), `audio_dropped`, `snapshot`, `error {code,recoverable}`, `hint`, `no_speech`, `duplicate_ignored`, `call_ended` |
| `GET /retailers`, `/health` | Dashboard data (id, name, language, distributor, DNC); provider and key status |

## Speech-quality rules (implemented in `api/calls.py`)
- Confidence is used **only if the provider returns one**. Whisper and typed text have none; the UI shows "confidence n/a". A browser-supplied value of 0 is treated as unknown.
- Below 0.60 (0.80 while the order is awaiting confirmation) the utterance is shown in the transcript, marked rejected, **not sent to the agent**, and the agent asks the retailer to repeat (a fixed line, no model call). After three misses the UI suggests typing.
- Empty transcripts, too-short audio and oversized audio never reach the agent.
- SKU and quantity are never guessed: the Phase 2 rules still apply (quantity must be quoted from the retailer's words, ambiguous products return a candidate list).
- A confident but ambiguous phrase ("theek hai") is still not a confirmation, because the Phase 2 consent classifier decides, not the speech layer.

## Reliability
- **Duplicates:** every message has an id; repeats return `duplicate_ignored`. Identical recognition results within 3 s are ignored as engine echo.
- **Reconnect:** the client retries with backoff and re-sends unacknowledged text with the same ids; the server replies with a full resync. A dropped call is kept for the grace period; after that it is closed as `connection_lost`, the cart is cancelled and **no order is created**.
- **Barge-in:** the "Interrupt agent" button, and optional automatic detection of the retailer speaking, stop playback and tell the server, which drops audio still being synthesised. A turn that is already running in the agent cannot be cancelled (tools may have run).
- **Cleanup:** on end/unmount the client stops the microphone tracks, recorder, recognition, playback and socket.
- **Persistence:** one `call_summaries` row per call (outcome, final state, redacted transcript, order JSON); inserting twice is a no-op.

## Verification status (kept separate on purpose)

| Kind | What it proves | Result |
|---|---|---|
| Automated, mocked (pytest: `test_api_calls.py` 36, `test_voice_providers.py` 10) | API validation, WebSocket protocol, STT/TTS failures, gates, duplicates, reconnect, grace-period closing, language selection, isolation, order output, provider request/response parsing against a fake HTTP layer | passing |
| Automated, frontend (vitest, 20) | Microphone permission handling, reducer (no duplicate transcript entries, toasts, call end), socket reconnection and re-send | passing |
| Real browser, scripted (`scripts/e2e_browser_smoke.py`) | UI works in headless Chrome against real uvicorn/WebSocket; Chrome's **fake** microphone device -> VAD -> WebM/Opus -> WebSocket -> mock STT -> agent reply | passing |
| **Not done** | A real human voice, a real microphone and speaker, real STT/TTS providers, real Claude, latency, Hindi speech accuracy | **not tested** |

Voice must not be described as working until the manual procedure in `docs/voice_manual_test.md` has been carried out with real hardware.

## Startup
```
.venv/bin/pip install -r requirements.txt
export ANTHROPIC_API_KEY=...                       # required for calls
cd frontend && npm install && npm run build && cd ..
.venv/bin/uvicorn api.main:app --port 8000         # UI + API on http://localhost:8000
# development with hot reload: terminal 1 as above; terminal 2: cd frontend && npm run dev  -> http://localhost:5173
```

### Final Phase 3 verification (re-run after the last edits)
- Mocked (pytest): 378 passed, including `test_demo_path_r003_text_call_to_saved_summary` (R003, Hindi, text call through REST + WebSocket to a saved summary).
- Real headless Chrome: `scripts/e2e_browser_smoke.py text` and `voice` pass. They drive retailer R002 (Modern Kirana Store), with a scripted model. The voice run uses Chrome's fake microphone tone and a mock STT.
- Frontend: vitest 20 passed, `tsc -b` clean, `npm run build` OK.
- Live model: Gemini smoke test passed (text, Hindi). Live Claude API, Deepgram/Whisper/OpenAI TTS, real human speech, real speaker output: NOT tested.

### Optional free / local model backend
`agent/llm_openai_compat.py` lets the same agent run on any OpenAI-compatible server instead of Claude. Select it with environment variables (default stays `anthropic`):
- `MARICO_LLM_PROVIDER` = `groq` | `gemini` | `openrouter` | `ollama` | `openai_compat`
- `MARICO_LLM_MODEL` (required for these providers; choose a model that supports tool calling, check the provider's current list)
- Key variable per provider: `GROQ_API_KEY`, `GEMINI_API_KEY`, `OPENROUTER_API_KEY`; Ollama needs none. `MARICO_LLM_BASE_URL` overrides the preset URL.
- Live status: `scripts/live_checks.py smoke` passed against Google Gemini (`gemini-3.5-flash-lite`, Hindi text, 11 calls, 7 of 7 checks, no order created). Gemini 3 needs each tool call's `thought_signature` echoed back; the adapter keeps and resends provider `extra_content` (test added). Other providers are untested live.
- Status of the other tests: tested only against a fake transport (message/tool translation, error mapping, malformed tool arguments and truncation rejected, no secrets in diagnostics). NOT tested against any real free provider. Weaker models may follow the prompt, tool use and Hindi less reliably; the deterministic guards (consent, quantity grounding, stock, DNC) are unchanged and still apply.
