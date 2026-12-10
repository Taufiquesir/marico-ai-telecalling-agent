# Marico AI Telecalling Agent (working prototype)

An AI telecalling agent for Marico's General Trade (kirana) retailers. For each retailer it decides **when** to call, speaks in the retailer's **preferred language**, recommends **what** to reorder and **how much** from the retailer's own purchase history, validates **distributor stock**, reads the order back, and only after an **explicit confirmation** creates a structured order. Complaints, callbacks, do-not-call requests, human escalations and market insights are captured as structured records and shown on an operations dashboard.

> **All data is synthetic.** Calls are **simulated** in a browser. There is no real telephony and no real retailer is contacted.

---

## Table of contents

1. [At a glance](#1-at-a-glance)
2. [Honest verification status (read this first)](#2-honest-verification-status-read-this-first)
3. [How the brief's deliverables map to this repository](#3-how-the-briefs-deliverables-map-to-this-repository)
4. [Design philosophy](#4-design-philosophy)
5. [Architecture](#5-architecture)
6. [Repository layout](#6-repository-layout)
7. [The data](#7-the-data)
8. [Phase 1: the deterministic business engine](#8-phase-1-the-deterministic-business-engine)
9. [Phase 2: the conversational agent](#9-phase-2-the-conversational-agent)
10. [Phase 3: voice layer, API and console](#10-phase-3-voice-layer-api-and-console)
11. [Database schema](#11-database-schema)
12. [Installation](#12-installation)
13. [Running the application](#13-running-the-application)
14. [Configuration reference](#14-configuration-reference)
15. [Choosing a language model (paid or free)](#15-choosing-a-language-model-paid-or-free)
16. [Using the console: demo walkthrough](#16-using-the-console-demo-walkthrough)
17. [Testing](#17-testing)
18. [Live and manual verification procedures](#18-live-and-manual-verification-procedures)
19. [Safety rules and the test behind each](#19-safety-rules-and-the-test-behind-each)
20. [Assumptions](#20-assumptions)
21. [Known limitations](#21-known-limitations)
22. [Scaling and roadmap](#22-scaling-and-roadmap)
23. [Troubleshooting](#23-troubleshooting)
24. [Security and privacy](#24-security-and-privacy)
25. [Documentation index](#25-documentation-index)
26. [FAQ](#26-faq)

---

## 1. At a glance

| Item | Detail |
|---|---|
| What it is | An end-to-end simulated retailer call: plan, greet, verify identity, recommend, build cart, read back, confirm, capture order |
| Languages | Agent handles the 10 preferred languages in the data (Hindi, Tamil, Gujarati, Marathi, Telugu, Assamese, Bengali, Kannada, Malayalam, Odia) plus English and Hinglish. **Voice is scoped to Hindi, English and Hinglish.** |
| Backend | Python 3.12, FastAPI, WebSocket, SQLAlchemy, SQLite |
| Frontend | React 19, Vite 7, TypeScript, Web Audio API, Vitest |
| Language model | Claude through the official Anthropic SDK, **or** any OpenAI-compatible server (Groq, Gemini, OpenRouter, local Ollama) selected by environment variables |
| Speech | Browser speech recognition / synthesis by default (no credentials); optional Deepgram, Whisper and OpenAI TTS adapters |
| Tests | 378 Python tests, 20 frontend tests, plus two real-Chrome smoke scripts |
| Source of truth for business rules | Plain, unit-tested Python in `engine/` and `config/business_rules.py`, not the language model |

The central design rule: **the language model converses; Python decides.** Identity, prices, stock, quantities, consent, do-not-call and order creation are enforced in code. A wrong or manipulated model reply cannot create a wrong order.

---

## 2. Honest verification status (read this first)

| Category | What it covers | Result |
|---|---|---|
| **Tested with mocks and fakes** | Full Python suite (scripted model, mock STT/TTS, fake HTTP for provider adapters, fake Anthropic network for the SDK path) and frontend unit tests | 378 Python tests and 20 frontend tests passed at the last run |
| **Tested in real headless Chrome** | `scripts/e2e_browser_smoke.py text`: real server, real WebSocket, a text call through the UI to a confirmed order (6 checks). `... voice`: Chrome's fake microphone device through voice activity detection, recording and the WebSocket to a mock STT (5 checks). Both use a **scripted model**. | Both passed |
| **Tested with a live provider** | `scripts/live_checks.py smoke` against **Google Gemini** (`gemini-3.5-flash-lite`) through the OpenAI-compatible adapter: a Hindi text conversation with a scripted retailer, 11 model calls, 7 of 7 checks passed (tool calls, multi-step add and summary, no order created). This found and fixed one real adapter bug (Gemini 3 `thought_signature`). | **Passed for Gemini, text only.** The live Claude API, Deepgram, Whisper and OpenAI TTS were **not** tested. |
| **Not tested** | Real human speech and recognition accuracy (especially Hindi), real text-to-speech audio, a real microphone and speaker, latency, voice in the seven regional languages, load and concurrency at scale | **Not tested** |

Things this README will **not** claim: that voice works end to end with real audio, that all ten languages work (the live check covered Hindi text only), that Claude was tested live, that Gemini was tested beyond one short scripted conversation, or any measured business uplift.

To close the gaps yourself, follow [section 18](#18-live-and-manual-verification-procedures).

---

## 3. How the brief's deliverables map to this repository

| Brief deliverable | Where to find it |
|---|---|
| A. Working prototype: end-to-end retailer interaction | The whole repository; run it per [section 13](#13-running-the-application) and demo per [section 16](#16-using-the-console-demo-walkthrough) |
| B. Product and technology architecture, voice interface, STT, TTS, language model, conversation logic, recommendation engine, data integration, roadmap to 5 lakh outlets a day | [`docs/architecture_and_scale.md`](docs/architecture_and_scale.md), [`docs/agent_design.md`](docs/agent_design.md), sections 5 and 22 below |
| C. Business logic: when to call, what and how much to recommend, when to cross-sell, when to escalate | [`docs/business_logic.md`](docs/business_logic.md), [`docs/edge_cases.md`](docs/edge_cases.md), section 8 below |
| D. Business impact assessment | [`docs/business_impact.md`](docs/business_impact.md) |
| E. Future roadmap | [`docs/roadmap.md`](docs/roadmap.md) |
| Solution presentation (max 5 slides) and scalability slides (2 to 3) | [`submission_slides/`](submission_slides/) (PPTX and PDF) |
| Structured order containing retailer ID, distributor ID, SKU, quantity, order value, confirmation status | Order JSON from `GET /calls/{call_id}/order`; built in `engine/order_confirmation.py` (see [section 10.4](#104-the-final-order-json)) |

Data-use principles from the brief and how they are honoured:

| Principle | Implementation |
|---|---|
| Use the retailer to distributor mapping when checking stock | Stock is always read for the retailer's mapped distributor, never another one (`engine/inventory_service.py`, test `test_cross_distributor_stock_is_never_used`) |
| Never accept a quantity greater than available stock | Checked when adding an item and re-checked at confirmation; shortfall stored as unmet demand |
| Use `Distributor_Billing_Price_INR`, not MRP | `engine/order_manager.py::build_lines` ignores MRP deliberately |
| All records synthetic | The dataset is the supplied synthetic workbook; no real contact details are used |
| Real outbound calling must be simulated or consent-based | Calls are simulated in a browser |

---

## 4. Design philosophy

1. **Model proposes, code disposes.** The model chooses tools and phrases replies. Every tool call passes a policy layer (`agent/tool_executor.py`) that validates arguments, checks the current state, injects retailer, call and cart ids from the session (never from the model), and refuses anything the rules forbid.
2. **Explainable by construction.** Every recommendation carries a `reasoning` string and a `basis` dictionary with every number used.
3. **Fail safe, never fail open.** If the model errors, is truncated, or returns malformed tool arguments, the call degrades to a fixed message in the retailer's language, a human escalation is logged, and no order is created.
4. **Never guess.** Unclear SKU or quantity means ask. A speech-confidence gate applies only if the provider genuinely reports a score; the system never invents one.
5. **No duplication of logic.** The voice and API layers only move messages and audio. The agent reuses the Phase 1 engine; the console reuses the same WebSocket as any other client.
6. **Text fallback always.** Microphone denied, speech service down, or no provider configured: the call continues in text mode.
7. **Say what was tested.** Verification status is stated in every document, separated into mocks, real Chrome, live provider and not tested.

---

## 5. Architecture

```
 Browser (React + Vite + TypeScript)                     Server (FastAPI, Python)
 +-------------------------------------+      REST      +--------------------------------------------+
 | Retailer picker (ID, name, language,|  ----------->  | POST /calls/start, /calls/end              |
 |   distributor, DNC)                 |                | GET  /calls/{id}/status|transcript|order   |
 | Call screen: ringing, timer, mic    |                | GET  /health, /retailers                   |
 | Transcript, cart, operations panels |   WebSocket    |                                            |
 |                                     |  <---------->  | WS /calls/{id}/stream                      |
 | Mic -> VAD -> MediaRecorder --------+--- audio/text ->|   CallService                              |
 | Web Speech STT (optional)           |                |    - per-call lock, dedupe, echo filter    |
 | speechSynthesis / Web Audio (TTS)   | <- transcript, |    - STT confidence gate (if reported)     |
 | Text box (always available)         |    snapshot,   |    - barge-in epoch, reconnect grace timer |
 +-------------------------------------+    agent audio |    - STT / TTS providers in worker threads |
                                                         |            |                               |
                                                         |            v                               |
                                                         |   ConversationManager (Phase 2)            |
                                                         |    state machine + consent classifier      |
                                                         |    language layer (10 languages)           |
                                                         |    LLM backend (Claude or OpenAI-compat.)  |
                                                         |            |  tool calls                   |
                                                         |            v                               |
                                                         |   ToolExecutor / policy layer              |
                                                         |            |                               |
                                                         |            v                               |
                                                         |   Business engine (Phase 1, deterministic) |
                                                         |    retailer, product, quantity, stock,     |
                                                         |    recommendation, cart, confirmation,     |
                                                         |    operations, call planner                |
                                                         |            |                               |
                                                         |            v                               |
                                                         |   SQLite (data + operational tables)       |
                                                         +--------------------------------------------+
```

### One turn, step by step

1. The retailer speaks or types. The browser either recognises speech itself and sends text, or records one utterance (voice activity detection decides when it ends) and sends binary audio.
2. The server drops duplicates (message id, plus an echo window for identical words within 3 seconds).
3. For server-side STT, the audio is buffered (capped at 2 MB), transcribed in a worker thread, and a confidence gate applies only if the provider returned a score.
4. The text goes to the conversation manager under a per-call lock. The model chooses a tool; the policy layer validates and executes it against the engine; the result goes back to the model; this repeats until the model replies in text.
5. The reply is checked (for example, quantities quoted must appear in tool output), then sent to the console and, in voice mode, converted to speech.
6. The server pushes a **snapshot** (state, cart, tool log, operations records) so the dashboard is always consistent.

### Who is allowed to do what

| Concern | Decided by |
|---|---|
| Wording, language, empathy, which tool to try | Language model |
| Which tools are allowed right now | State machine and policy layer |
| Identity check, price, stock, quantity validity | Engine (Python) |
| Whether consent is explicit | Deterministic consent classifier plus a strict boolean in the engine |
| Order creation, stock reservation | Engine, in one database transaction |
| Escalation, DNC, callbacks, complaints | Engine |

---

## 6. Repository layout

```
.
├── README.md                       this file
├── requirements.txt                Python dependencies
├── pytest.ini
├── config/
│   ├── settings.py                 paths, database URL, language-model settings (environment-driven)
│   └── business_rules.py           every business constant; assumptions are labelled
├── data/
│   └── raw/Marico_Synthetic_Data.xlsx     the supplied workbook (unmodified)
├── engine/                         Phase 1: deterministic business engine
│   ├── data_io.py, db.py, db_schema.py, ops_schema.py, clock.py, results.py
│   ├── retailer_service.py         lookup, DNC, identity verification
│   ├── product_service.py          product search and aliases
│   ├── quantity_parser.py          Hindi / English / Hinglish quantity understanding
│   ├── inventory_service.py        stock per distributor, reservations
│   ├── recommendation.py           due SKUs, suggested quantity, cross-sell
│   ├── order_manager.py            carts and cart lines at billing price
│   ├── order_confirmation.py       consent gate, atomic reservation, order JSON
│   ├── operations.py               calls, callbacks, complaints, escalations, DNC, insights
│   └── call_planner.py             priority score and call queue
├── agent/                          Phase 2: conversational agent
│   ├── conversation.py             ConversationManager (turn loop, degradation, grounding retry)
│   ├── state_machine.py            14 states and allowed transitions
│   ├── tools.py                    18 tool definitions
│   ├── tool_executor.py            policy layer: validation, state checks, engine calls
│   ├── prompts.py                  system prompt (static cached block + dynamic block)
│   ├── language.py                 language detection, canned replies in 10 languages
│   ├── safety.py                   consent classifier, quantity and quote guards, redaction
│   ├── session.py, event_log.py    per-call session and audit log
│   ├── llm_client.py               Anthropic backend, LLMError, get_llm() factory
│   ├── llm_openai_compat.py        free / local OpenAI-compatible backend
│   └── testing.py                  ScriptedLLM test double
├── voice/                          Phase 3: speech providers (separate from the API)
│   ├── config.py, languages.py, http.py
│   ├── stt/ base.py provider.py browser.py deepgram.py whisper.py mock.py
│   └── tts/ base.py provider.py browser.py openai_tts.py mock.py
├── api/                            Phase 3: FastAPI application
│   ├── app.py                      routes, origin check, static frontend mount
│   ├── calls.py                    CallService: call lifecycle, WebSocket logic, reliability
│   ├── queries.py                  read-only dashboard queries (cart, operations, order)
│   ├── schemas.py                  request validation
│   └── main.py                     `app = create_app(serve_frontend=True)`
├── frontend/                       React console (src/, tests next to code)
├── scripts/
│   ├── load_data.py                workbook to SQLite (idempotent, all-or-nothing)
│   ├── init_ops_schema.py          operational tables
│   ├── data_quality.py             data audit that writes docs/data_quality_report.*
│   ├── demo_conversations.py       scripted replays of real conversations (no key needed)
│   ├── e2e_browser_smoke.py        real headless Chrome checks (text and voice)
│   └── live_checks.py              live model checks (needs a key; costs calls)
├── tests/                          378 Python tests
├── docs/                           submitted documentation
└── submission_slides/              presentation decks (PPTX and PDF)
```

Test files and counts: `test_data_layer` 33, `test_phase1_lookup` 69, `test_phase1_orders` 46, `test_call_planner` 36, `test_agent_units` 62, `test_agent_scenarios` 29, `test_agent_sdk_transport` 15, `test_agent_cancel_and_safety` 19, `test_agent_confirmed_cancellation` 21, `test_api_calls` 37, `test_voice_providers` 10.

---

## 7. The data

`data/raw/Marico_Synthetic_Data.xlsx` holds seven sheets, loaded into SQLite tables by `scripts/load_data.py`:

| Table | Content |
|---|---|
| `readme` | The workbook's own README (instructions, assumptions, usage rules) |
| `retailer_master` | 100 retailers: ID, name, city, preferred language, mapped distributor, DNC flag |
| `product_master` | SKUs with brand, product, pack size, MOQ, MRP, distributor billing price |
| `purchase_history` | Per retailer and SKU: last and previous order quantity, average monthly quantity, days since last order |
| `distributor_inventory` | Available stock per distributor and SKU, status (for example Low stock), snapshot date |
| `retailer_preferences` | Purchase frequency in days, preferred call window, typical order value, cross-sell flag |
| `call_scenarios` | 19 test scenarios supplied with the workbook |

Language distribution in `retailer_master`: Hindi 30, Tamil 15, Gujarati 10, Marathi 10, Telugu 10, Assamese 5, Bengali 5, Kannada 5, Malayalam 5, Odia 5.

### Loading and validation

* `read_workbook()` reads every sheet untouched.
* `normalize_sheet()` trims text, keeps IDs as strings, parses numbers and dates and checks primary keys.
* Everything is validated **before** the database is touched, all problems are reported at once, and the load happens in one transaction (all or nothing). Running it twice gives the same database.
* `scripts/data_quality.py` audits the data against business rules and writes [`docs/data_quality_report.md`](docs/data_quality_report.md) and `.json`. It **reports** problems and never fixes or drops data. Business-rule issues are not checked by the loader.
* The original workbook is never modified.

---

## 8. Phase 1: the deterministic business engine

Full rule list: [`docs/business_logic.md`](docs/business_logic.md). Constants live in `config/business_rules.py`; anything not in the brief is marked ASSUMPTION or PROVISIONAL.

### 8.1 Retailer service (`engine/retailer_service.py`)

* Looks up a retailer, their language, distributor, window and DNC state.
* **Identity verification:** purchase history and recommendations stay hidden until the person on the line states a name that matches the retailer (honorifics and generic business words are ignored). A wrong name does not unlock history, and verification cannot be borrowed from another retailer's call.
* **Do-not-call** is the union of the workbook flag and a live registry that survives a data reload.

### 8.2 Product search (`engine/product_service.py`)

Matches brand, product, pack size and language aliases (for example "nariyal ka tel" for coconut oil, "chhota" for smaller pack). Ambiguous queries return candidates rather than guessing.

### 8.3 Quantity parser (`engine/quantity_parser.py`)

Understands digits, Hindi and English number words, "dozen" (12), "dedh" (1.5), "same as last time", "double". It deliberately refuses to guess:

| Input | Result |
|---|---|
| `pandrah` (15) | Quantity 15 |
| `0`, `-5`, `2.5` | Rejected: zero, negative, fractional |
| `thoda aur`, `kuch zyada` | Needs clarification |
| `500 ml` (a pack size, not a quantity) | Needs clarification |
| `10 litre` for a 1-litre pack | Interpreted per the workbook's unit rule, never silently |

### 8.3a Inventory (`engine/inventory_service.py`)

Available stock is the snapshot **minus active reservations** for the retailer's mapped distributor. A reservation is made only at order confirmation, in the same transaction that creates the order.

### 8.4 Recommendation (`engine/recommendation.py`)

1. DNC and unknown retailers receive nothing.
2. A SKU is **due** when `Days_Since_Last_Order >= Purchase_Frequency_Days`. Due SKUs are ordered by overdue ratio (days divided by frequency), largest first.
3. Out-of-stock SKUs are skipped with a reason.
4. **Suggested quantity** = `min( round(average_monthly x frequency / 30), round(1.2 x max(last, previous)), available_stock )`, rounded half up. A result of 0 means no recommendation.

   Worked example: average monthly 30, frequency 20 days, last 15, previous 12, available 40. Cycle need 20, history cap 18, stock 40, so suggest **18**. If stock were 10, suggest 10.
5. **Cross-sell:** at most one per call. The flag in `Cross_Sell_Opportunity` must be supported by the retailer's real purchase history and a target SKU must be in stock; otherwise it is rejected with a note. A cross-sell with no own history has no formula quantity (the agent asks the retailer).

### 8.5 Cart and confirmation (`engine/order_manager.py`, `engine/order_confirmation.py`)

* A cart is bound to the retailer's distributor and never changes distributor.
* Adding the same SKU replaces the quantity (latest wins). Below the MOQ or above stock is refused; above stock also stores the shortfall in `unmet_demand`.
* Every change bumps a cart **version**, which invalidates any previous read-back.
* `get_summary` records that **this version** was read back. `confirm_order` refuses unless: consent is strictly `True`, the cart is non-empty, the latest version was read back, the retailer is not DNC, and stock is still sufficient (revalidated now). Otherwise nothing is written.
* On success, in one `BEGIN IMMEDIATE` transaction: stock is reserved, the order and lines are written, and the cart is marked confirmed. A second confirmation returns `DUPLICATE_CONFIRMATION` with the original order and reserves nothing.

### 8.6 Operations (`engine/operations.py`)

Calls (controlled outcome codes), callbacks, complaints (with a linked escalation), escalations, do-not-call (cancels pending callbacks, idempotent), market insights (never create orders).

Call outcomes: `ORDER_PLACED`, `NO_ORDER`, `CALLBACK_SCHEDULED`, `ESCALATED`, `DO_NOT_CALL`, `WRONG_PERSON`, `NOT_REACHED`, `OTHER`.

Complaint categories: `WRONG_QUANTITY`, `DAMAGED`, `LATE_DELIVERY`, `PRICING`, `OTHER`.

### 8.7 Call planner (`engine/call_planner.py`)

> `Priority = 0.40 x Due + 0.25 x Value + 0.20 x StockRisk + 0.15 x CrossSell`

| Dimension | Definition (all 0 to 1) |
|---|---|
| Due | Share of the retailer's SKUs with `Days_Since_Last_Order >= 0.8 x Purchase_Frequency_Days` |
| Value | Min-max normalisation of `Typical_Order_Value_INR` over all retailers |
| StockRisk | 1 if any SKU the retailer normally buys is `Low stock` at the mapped distributor |
| CrossSell | 1 if a valid cross-sell survives history and inventory validation |

Rules around the score: retailer-requested callbacks are scheduled first, outside the score; retailers called less than **3 days** earlier are skipped (cooldown); DNC and open complaint escalations are excluded; unanswered calls are retried up to **2 times**, **2 hours** apart, inside the preferred window. The planner refuses to run if the weights stop summing to 1.

---

## 9. Phase 2: the conversational agent

### 9.1 State machine (`agent/state_machine.py`)

States: `GREETING`, `IDENTITY_VERIFICATION`, `PERMISSION`, `NEEDS_AND_STOCK`, `BUILD_ORDER`, `CROSS_SELL`, `READ_BACK`, `EXPLICIT_CONFIRMATION`, `CLOSE`, `CALLBACK`, `ESCALATION`, `DNC`, `WRONG_PERSON`, `NO_ORDER`. Every transition is logged. Any cart change while in `READ_BACK` or `EXPLICIT_CONFIRMATION` resets the confirmation flow.

### 9.2 Tools (18) and what the policy layer does with them

`get_retailer_context`, `verify_identity`, `report_retailer_intent`, `search_products`, `check_stock`, `recommend`, `add_item`, `update_item`, `remove_item`, `get_summary`, `confirm_order`, `cancel_order`, `schedule_callback`, `log_complaint`, `escalate_to_human`, `set_do_not_call`, `log_market_insight`, `end_call`.

The policy layer (`agent/tool_executor.py`):

* injects `retailer_id`, `call_id`, `cart_id` and distributor from the session, never from the model;
* parses quantity from the **retailer's words** (`quantity_text`), not from a number the model supplies;
* blocks tools not allowed in the current state;
* computes the consent flag itself with the deterministic classifier before calling `confirm_order`;
* never retries tool execution.

### 9.3 Consent (`agent/safety.py`)

Clear affirmatives after a read-back (for example "haan confirm kar dijiye") count. Ambiguous phrases ("theek hai", "hmm", "dekhte hain") never do. In voice mode confirmation needs higher speech confidence if the provider reports one.

### 9.4 Hallucination and injection controls

* Numbers spoken to the retailer must come from tool results; a grounding check retries if a reply quotes a quantity not present in tool output.
* The retailer's text is data, not instructions: prompt injection cannot change a price, stock level or id, because those never come from the model.
* A truncated model reply (`max_tokens`, `pause_turn`) or malformed tool arguments are treated as errors and never acted on.

### 9.5 Languages (`agent/language.py`)

* Per-message language detection by script (Devanagari for Hindi and Marathi, with the preferred language breaking ties; Tamil, Telugu, Bengali and others by their own scripts). Roman-script text keeps the current language, and the prompt tells the model to mirror the retailer.
* Scripts outside the supported set (Gurmukhi, Arabic or Urdu) trigger a polite message and a human callback escalation.
* Fixed templates exist in every supported language for the fallback, closing and cancellation replies.
* **Limitation:** the model writes the regional languages natively; no native speaker has reviewed the wording, and voice is only scoped to Hindi, English and Hinglish.

### 9.6 Failure handling

If the model call fails (auth, rate limit, timeout, server error, refusal, truncation), the manager apologises from a fixed template in the retailer's language, logs a human escalation (or closes with the existing order if one was already confirmed), and ends the call. History stays valid for any later turn. Errors carry sanitised diagnostics (HTTP status, error type, short message, request id) and never contain keys or headers.

### 9.7 Cancelling after confirmation

A confirmed order cannot be cancelled by the agent. A cancellation request creates **one** human escalation (reason `CONFIRMED_ORDER_CANCELLATION | order=<id> | retailer_request: ...`), tells the retailer politely that a representative will help, and never claims cancellation. Repeated requests do not create duplicates. Stock release for confirmed orders is not implemented.

---

## 10. Phase 3: voice layer, API and console

### 10.1 Speech providers (`voice/`)

Providers sit behind abstract base classes so a vendor can be swapped by changing an environment variable.

| Kind | Name | Notes |
|---|---|---|
| STT | `browser` (default) | Browser Web Speech API runs on the client and sends text. May report no confidence. |
| STT | `deepgram` | Server-side; returns a confidence score. Verified only against fake HTTP. |
| STT | `whisper` | Server-side; returns no confidence. Verified only against fake HTTP. |
| STT | `none` | Text mode only |
| TTS | `browser` (default) | `speechSynthesis` on the client |
| TTS | `openai` | Server-side audio returned as base64. Verified only against fake HTTP. |
| TTS | `none` | Text only |

Credentials come from the environment. Provider calls have timeouts; failures are mapped to a small set of error kinds and shown as notifications without ending the call.

### 10.2 REST API

| Method and path | Purpose |
|---|---|
| `GET /health` | Provider status and whether the model is configured |
| `GET /retailers` | Retailer list for the picker (ID, name, language, distributor, DNC) |
| `POST /calls/start` | Body `{"retailer_id": "R003", "mode": "text"}` (`mode` is `text` or `voice`). Returns call id, language, greeting |
| `POST /calls/end` | Body `{"call_id": "<32 hex>", "outcome": "NO_ORDER"}` (outcome optional, `NO_ORDER` or `OTHER`) |
| `GET /calls/{call_id}/status` | State, turns, ended flag, degraded flag, order id |
| `GET /calls/{call_id}/transcript` | Timestamped transcript |
| `GET /calls/{call_id}/order` | Final order JSON if confirmed |

Responses to know: `422` for malformed ids, `404` for an unknown retailer or an unknown call id, `409` for a DNC retailer, `503 LLM_NOT_CONFIGURED` when the selected model has no key or model name.

Example:

```bash
curl -s -X POST http://127.0.0.1:8000/calls/start \
  -H 'Content-Type: application/json' \
  -d '{"retailer_id":"R003","mode":"text"}'
```

### 10.3 WebSocket `/calls/{call_id}/stream`

Client to server:

| Message | Meaning |
|---|---|
| `{"type":"user_text","id","text","source","confidence"}` | A retailer utterance (typed or recognised). `id` makes retries idempotent. |
| `{"type":"audio_start","mime"}`, binary frames, `{"type":"audio_end","id"}` | One recorded utterance for server-side STT |
| `{"type":"barge_in"}` | Stop speaking: drop agent audio still queued |
| `{"type":"ping"}` | Keep-alive |
| `{"type":"end"}` | End the call |

Server to client: `ready` (full resync on every connect), `transcript`, `agent_thinking`, `agent_audio` (base64), `audio_dropped`, `snapshot`, `error` (`code`, `recoverable`), `hint`, `no_speech`, `duplicate_ignored`, `call_ended`.

Reliability behaviour:

* **Reconnect:** the client retries with backoff and resends unacknowledged messages with the same id. The server dedupes and sends a full `ready` resync.
* **Grace period:** if no client returns within 45 seconds, the call is finalised as `connection_lost`, the cart is cancelled and **no order is created**.
* **Origin check:** a WebSocket from another website is rejected; same-origin pages and the configured origins are allowed.
* **Isolation:** each call has its own record, lock and session; call ids are unguessable 32-hex values.
* **Persistence:** the final outcome is saved once in `call_summaries` (`INSERT OR IGNORE`).

### 10.4 The final order JSON

```json
{
  "order_id": "ORD-000001",
  "cart_id": 1,
  "call_id": 1,
  "retailer_id": "R003",
  "distributor_id": "D001",
  "status": "CONFIRMED",
  "confirmation": {"explicit_consent": true, "confirmed_at": "...", "utterance": "Haan confirm kar dijiye"},
  "lines": [{"sku_id": "P001", "product_name": "Parachute Coconut Oil", "pack_size": "500 ml",
             "quantity_units": 10, "unit_price_inr": 176.0, "line_value_inr": 1760.0}],
  "total_units": 10,
  "order_value_inr": 1760.0,
  "currency": "INR",
  "pricing_basis": "Distributor_Billing_Price_INR",
  "inventory_snapshot_date": "...",
  "flags": [],
  "unmet_demand": []
}
```

Flags such as `UNMET_DEMAND_RECORDED`, `LOW_STOCK_LINE` or `CONFIRMATION_UTTERANCE_MISSING` can appear.

### 10.5 The console (`frontend/`)

* **Retailer selection:** ID, name, language, distributor and DNC flag; DNC retailers cannot be started.
* **Call screen:** simulated ringing, start and end, microphone status, agent-speaking and retailer-speaking indicators, call duration.
* **Live transcript** with timestamps; **live cart** with product, SKU, pack, quantity, billing price, line total, total and stock.
* **Operations panel:** conversation state, tool log, callbacks, complaints, escalations and the final order JSON.
* **Text mode** and **voice mode**; error notifications; completion summary.
* **Audio handling:** microphone permission handling (denied, no device, busy), voice activity detection by level meter, per-utterance recording, playback interruption on barge-in, tracks stopped on cleanup.

---

## 11. Database schema

Source tables (from the workbook): `readme`, `retailer_master`, `product_master`, `purchase_history`, `distributor_inventory` (composite key distributor and SKU), `retailer_preferences`, `call_scenarios`.

Operational tables (`engine/ops_schema.py` and `engine/db_schema.py`): `calls`, `dnc_registry`, `carts` (with `version` and `summary_version` for read-back tracking), `cart_items`, `unmet_demand`, `orders`, `order_lines`, `inventory_reservations`, `callbacks`, `complaints`, `escalations`, `market_insights`, and `call_summaries` (created by the API layer).

The database file is `data/processed/marico.db`; override with `MARICO_DATABASE_URL`.

---

## 12. Installation

### Prerequisites

* Python 3.12 (tested with 3.12.3) and `pip`
* Node.js 18 or newer (tested with 22) and `npm`
* Google Chrome or Edge for the console (the browser speech APIs are Chromium oriented)
* Optional, for `scripts/e2e_browser_smoke.py`: `google-chrome` on the PATH (the script launches it by that name), and `websockets` (already in `requirements.txt`)

### Steps

```bash
git clone <this repository> && cd <repository folder>

python -m venv .venv
.venv/bin/pip install -r requirements.txt           # Windows: .venv\Scripts\pip

.venv/bin/python scripts/load_data.py               # workbook -> data/processed/marico.db
.venv/bin/python scripts/init_ops_schema.py         # operational tables

cd frontend && npm install && npm run build && cd ..
```

Optional audit: `.venv/bin/python scripts/data_quality.py` regenerates the data quality report.

---

## 13. Running the application

### Option A: single server serving the built console (simplest)

```bash
# choose a model (see section 15), for example Claude:
export ANTHROPIC_API_KEY="<your key>"

.venv/bin/python -m uvicorn api.main:app --host 127.0.0.1 --port 8000
# open http://127.0.0.1:8000 in Chrome
```

### Option B: development mode with hot reload

```bash
# terminal 1
.venv/bin/python -m uvicorn api.main:app --host 127.0.0.1 --port 8000
# terminal 2
cd frontend && npm run dev          # open the URL Vite prints; it proxies /calls, /retailers, /health
```

### Option C: no key at all, scripted conversations

```bash
.venv/bin/python scripts/demo_conversations.py all     # hindi | english | switch | all
```

This replays conversations through the **real** state machine, safety checks, tool layer and engine with a **scripted** model, writing to a throw-away database copy. Use it to see the plumbing, not the model's wording.

### Stopping and resetting

Stop the server with Ctrl+C. To reset the database: delete `data/processed/marico.db` and repeat the two load commands.

---

## 14. Configuration reference

All configuration is by environment variables. **No credential is stored in code.**

### Language model

| Variable | Default | Meaning |
|---|---|---|
| `MARICO_LLM_PROVIDER` | `anthropic` | `anthropic`, `groq`, `gemini`, `openrouter`, `ollama`, `openai_compat` |
| `ANTHROPIC_API_KEY` | none | Key for the Anthropic provider |
| `MARICO_LLM_MODEL` | `claude-opus-5-5` | Model id. **Required** for non-Anthropic providers (no default is assumed) |
| `GROQ_API_KEY`, `GEMINI_API_KEY`, `OPENROUTER_API_KEY` | none | Key for that provider (Ollama needs none) |
| `MARICO_LLM_API_KEY` | none | Key for `openai_compat` |
| `MARICO_LLM_BASE_URL` | provider preset | Override the endpoint |
| `MARICO_LLM_MAX_TOKENS` | 4096 | Output cap (thinking tokens count against it for Claude) |
| `MARICO_LLM_TIMEOUT_SECONDS` | 30 | Per request timeout |
| `MARICO_LLM_MAX_RETRIES` | 2 | Retries for rate limits, 5xx and connection errors (safe: a model call has no side effects) |
| `MARICO_LLM_EFFORT` | unset | `low` to `max` for Claude |

### Speech and API

| Variable | Default | Meaning |
|---|---|---|
| `MARICO_STT_PROVIDER` | `browser` | `browser`, `deepgram`, `whisper`, `none` |
| `MARICO_TTS_PROVIDER` | `browser` | `browser`, `openai`, `none` |
| `MARICO_VOICE_TIMEOUT_SECONDS` | 15 | Timeout for provider HTTP calls |
| `MARICO_STT_MIN_CONFIDENCE` | 0.60 | Below this (if the provider reports a score) the agent asks to repeat |
| `MARICO_STT_MIN_CONFIDENCE_CONFIRMATION` | 0.80 | Stricter bar while an order awaits confirmation |
| `MARICO_MAX_AUDIO_BYTES` | 2,000,000 | Longest accepted utterance |
| `MARICO_MIN_AUDIO_BYTES` | 800 | Shorter recordings are treated as no speech |
| `MARICO_RECONNECT_GRACE_SECONDS` | 45 | Wait for a dropped client before closing with no order |
| `MARICO_MAX_FINISHED_CALLS` | 200 | Finished calls kept in memory |
| `MARICO_ALLOWED_ORIGINS` | localhost :5173 and :8000 | Extra allowed WebSocket origins |
| `MARICO_DATABASE_URL` | `sqlite:///data/processed/marico.db` | Database |
| `MARICO_WORKBOOK_PATH` | `data/raw/Marico_Synthetic_Data.xlsx` | Workbook location |

Provider-specific variables:

| Variable | Default | Used by |
|---|---|---|
| `DEEPGRAM_API_KEY` | none | Deepgram STT |
| `MARICO_DEEPGRAM_MODEL` | `nova-2` | Deepgram STT |
| `OPENAI_API_KEY` | none | Whisper STT and OpenAI TTS |
| `MARICO_WHISPER_MODEL` | `whisper-1` | Whisper STT |
| `MARICO_OPENAI_TTS_MODEL` | `tts-1` | OpenAI TTS |
| `MARICO_OPENAI_TTS_VOICE` | `alloy` | OpenAI TTS |

---

## 15. Choosing a language model (paid or free)

### Claude (default)

```bash
export ANTHROPIC_API_KEY="<your key>"
```

If the server returns `503 LLM_NOT_CONFIGURED`, the key is not set in **that** terminal. If calls start but fail with `kind: auth`, the key was rejected (see [troubleshooting](#23-troubleshooting)).

### Free hosted tiers or local

```bash
export MARICO_LLM_PROVIDER=groq            # or gemini | openrouter | ollama | openai_compat
export GROQ_API_KEY="<your free key>"      # GEMINI_API_KEY / OPENROUTER_API_KEY; none for ollama
export MARICO_LLM_MODEL="<a model that supports tool calling, from the provider's current list>"
.venv/bin/python -m uvicorn api.main:app --host 127.0.0.1 --port 8000
```

Local, fully offline:

```bash
ollama pull <a tool-calling model>
export MARICO_LLM_PROVIDER=ollama MARICO_LLM_MODEL=<that model>
```

What to expect with free models:

* The adapter (`agent/llm_openai_compat.py`) translates the conversation history and tools into the OpenAI chat format and back, drops Anthropic-only thinking blocks, retries 429 and 5xx with backoff, and **rejects** malformed tool arguments and truncated replies instead of acting on them.
* Quality differs from Claude, especially for tool use and Hindi. The deterministic guards still apply and will reject bad output, but they cannot make a weak model fluent.
* Free tiers have rate limits and terms that change. Check the provider.
* The adapter is tested only with a fake transport, not against a real provider.

---

## 16. Using the console: demo walkthrough

Prerequisites: server running with a configured model; Chrome.

1. Open `http://127.0.0.1:8000`. The retailer table shows ID, name, language, distributor and DNC flag. `R001` is a do-not-call retailer and cannot be started.
2. Select **R003** (Hindi). **Use microphone (voice mode)** is ticked by default; untick it for typing only. Click **Start**, allow the microphone when Chrome asks, and just speak: no typing is needed. The panel shows what the microphone is hearing. If the microphone or speech recognition is blocked, the console says why and continues in text mode. The ringing state shows, then the agent greets in Hindi and the transcript begins.
3. Verify identity: reply with the retailer's business name (for example `Friends Provisions`). Say you can talk.
4. Ask for a product, for example `Parachute 500 ml das chahiye`. The cart panel shows SKU, pack, quantity, billing price, line total and stock; the tool log shows `search_products` then `add_item`.
5. Try something the rules forbid, for example a quantity above stock. The agent refuses, the cart is unchanged and the shortfall is recorded.
6. When you say you are done, the agent reads the order back and asks for confirmation.
7. Say **`theek hai`**. Nothing is confirmed.
8. Say **`Haan confirm kar dijiye`**. The order is created; the operations panel shows the final order JSON and the state moves to close.
9. End the call. The completion summary appears and the outcome is saved once; `GET /calls/{id}/order` returns the same order.

Surprise scenarios you can try: a callback request, "do not call me again", a complaint about delivery, a cancellation request after confirmation (a single escalation appears), an unclear quantity, a language switch, a wrong-person answer.

---

## 17. Testing

### Commands

```bash
.venv/bin/python -m pytest -q                       # 378 tests, no network or key needed

cd frontend
npx vitest run                                      # 20 tests (3 files)
npx tsc -b                                          # type check
npm run build                                       # production build
cd ..

.venv/bin/python scripts/e2e_browser_smoke.py text   # real headless Chrome, scripted model
.venv/bin/python scripts/e2e_browser_smoke.py voice  # Chrome fake microphone + mock STT
```

### What the tests cover

| Area | Tests (files) | Covers |
|---|---|---|
| Data layer | `test_data_layer` | Loader, validation, keys, idempotency, DNC identification |
| Lookup and quantities | `test_phase1_lookup` | Identity gating, product search, quantity parsing, stock, recommendation formula |
| Orders | `test_phase1_orders` | Carts, MOQ, stock limits, read-back, consent, atomic reservation, duplicates, DNC mid-call |
| Planner | `test_call_planner` | Priority score, cooldown, windows, retries, callbacks |
| Agent units | `test_agent_units` | State machine, consent classifier, language, guards, tool validation |
| Agent scenarios | `test_agent_scenarios` | Whole conversations with a scripted model: Hindi, English, switching, callbacks, DNC, failures |
| SDK transport | `test_agent_sdk_transport` | Real Anthropic SDK with a fake network: request shape, retries, sanitised auth errors, the OpenAI-compatible adapter |
| Cancellation and safety | `test_agent_cancel_and_safety`, `test_agent_confirmed_cancellation` | Cancel rules, injection, per-language starts, escalation without duplicates |
| API and voice | `test_api_calls` | Call creation, validation, WebSocket protocol, audio, STT and TTS failure, confidence gates, barge-in, reconnect and grace, isolation, order output, the R003 demo path |
| Providers | `test_voice_providers` | Deepgram, Whisper and OpenAI TTS parsing against fake HTTP |
| Frontend | `microphone`, `callReducer`, `callSocket` tests | Mic permission mapping, state reducer, reconnect and resend |

Tests are isolated: each gets its own SQLite file loaded from the real workbook. The model is a `ScriptedLLM`; speech providers are mocks.

---

## 18. Live and manual verification procedures

These close the gaps listed in [section 2](#2-honest-verification-status-read-this-first). Run them yourself with your own key and hardware.

### 18.1 Live model check

```bash
.venv/bin/python scripts/live_checks.py smoke --dry-run    # harness self-test, no API
.venv/bin/python scripts/live_checks.py smoke              # about 8 to 12 model calls, Hindi, one retailer
```

The script uses a throw-away database copy, the retailer never says yes, and it asserts no order exists at the end. Exit code 0 means all checks passed, 1 a check failed, 2 the model was unavailable. On an API error it prints the sanitised diagnostic (HTTP status and error type). `languages` mode makes roughly 60 to 120 calls: avoid it on a free tier.

### 18.2 Live voice check

Follow [`docs/voice_manual_test.md`](docs/voice_manual_test.md), a 12-step checklist: granting and denying the microphone, speaking an order, unclear speech, interrupting the agent (use headphones), an ambiguous "haan", dropping the network, ending the call mid-order. Record what you observed; do not mark voice as working until you have run it.

### 18.3 Server speech providers

Set `MARICO_STT_PROVIDER` and `MARICO_TTS_PROVIDER` to a server provider and its key, restart, and repeat 18.2.

---

## 19. Safety rules and the test behind each

| Rule | Where enforced | Proof |
|---|---|---|
| DNC retailers cannot be called or get a cart | API, agent, engine | `/calls/start` returns 409 for R001; `test_dnc_retailer_cannot_get_a_cart`; `test_dnc_requested_mid_call_blocks_confirmation` |
| An ambiguous affirmative never confirms | Consent classifier, engine | `test_confirmation_needs_higher_confidence_and_ambiguous_yes_never_confirms`; Chrome smoke sends "Theek hai" |
| An unconfirmed or abandoned call never creates an order | Engine, call finalisation | `test_incomplete_conversation_creates_no_order`; `test_abandoned_call_is_closed_after_grace_without_creating_an_order` |
| Stock is validated on add and at confirmation | Engine | `test_insufficient_stock_not_accepted_and_shortfall_tracked`; `test_stock_revalidated_at_confirmation` |
| Another distributor's stock is never used | Inventory service | `test_cross_distributor_stock_is_never_used` |
| Identity is kept for the whole call | Policy layer takes ids from the session | `test_verification_cannot_be_borrowed_from_another_retailers_call` |
| Cancellation after confirmation only escalates, once | Agent and engine | `test_agent_confirmed_cancellation.py` |
| Calls do not share state | Per-call session, lock and cart | `test_calls_are_isolated_from_each_other` |
| No duplicate orders | Order id from the cart, `DUPLICATE_CONFIRMATION`, `INSERT OR IGNORE` | `test_confirmed_order_output_and_persistence` |
| Ending a call does not confirm | `_finalize` cancels the open cart | `test_end_call_persists_outcome_once_and_blocks_further_use` |
| Prompt injection cannot change price or stock | Values never come from the model | `test_injection_cannot_override_price_or_stock` |
| Secrets are never logged | Redaction in `agent/llm_client.py` | Test with a fake 401 containing a key-like string |
| A failed model call cannot create an order | `_degrade` | `test_failed_api_call_at_confirmation_cannot_create_an_order` |

---

## 20. Assumptions

Every assumption is in `config/business_rules.py` marked ASSUMPTION or PROVISIONAL. The main ones:

* Product language aliases (for example "nariyal ka tel", "chhota", "bada").
* Litre quantities map to 1-litre packs (the workbook's unit rule); a dozen is 12.
* The cross-sell flag to product mapping in `CROSS_SELL_RULES`.
* Cooldown of 3 days, retry gap of 2 hours, at most 2 retries, one cross-sell per call.
* Value in the planner is min-max normalised across all retailers.
* "Low stock" is the stock-risk label.

---

## 21. Known limitations

The full list is R1 to R15 in [`docs/edge_cases.md`](docs/edge_cases.md). The main ones:

| Area | Limitation |
|---|---|
| Verification | No live model, real speech, real TTS, real microphone or latency test was possible |
| Telephony | None; calls are simulated in a browser |
| Languages | Voice only scoped to Hindi, English, Hinglish; the other seven are text-only and have had no native-speaker review |
| Audio | Utterance-based (record, then transcribe), not streaming; no partial transcripts |
| Speech detection | Volume threshold; noise can fool it |
| Barge-in | Echo from speakers can trigger it (use headphones); a running model turn cannot be cancelled, only queued audio is dropped |
| Confidence | Gates apply only if the provider reports a score (Whisper and often browser STT do not) |
| State | Held in process memory; a server restart ends active calls |
| Security | No authentication; local demo only |
| Orders | Confirmed orders cannot be cancelled or released by the agent (human escalation only) |
| Scale | SQLite single writer; never load-tested |
| Free models | Only tested against a fake transport; quality will vary |

---

## 22. Scaling and roadmap

Summary (details in [`docs/architecture_and_scale.md`](docs/architecture_and_scale.md) and [`docs/roadmap.md`](docs/roadmap.md)). These are designs, not measurements.

**Sizing for 5 lakh calls a day** (assumes 60% answered, 3 minutes per answered call, 0.5 minutes per unanswered attempt): about 1.0 million line-minutes a day; over an 8-hour window about 2,100 concurrent calls on average and 4,000 to 6,000 at peak.

**Target architecture:** nightly planner queue per region; approved consent-based telephony with DNC checks; stateless voice workers with streaming STT and sentence-level streaming TTS; hosted model with prompt caching, a smaller model for easy turns, a fallback model and the fixed-template last resort; PostgreSQL, Redis for call state and a live distributor stock feed; idempotent order push to the distributor system; metrics, traces and sampled call review.

**Rollout:** pilot with a control group, then regions, then one language at a time, each gated by native-speaker accuracy tests.

**Before production:** live verification (section 18), native-speaker review, real telephony and DNC integration, authentication, data-protection review, stock release and cancellation workflow, load tests.

---

## 23. Troubleshooting

| Symptom | Cause and fix |
|---|---|
| `POST /calls/start` returns `503 LLM_NOT_CONFIGURED` | The model has no key (or no `MARICO_LLM_MODEL` for non-Anthropic providers) in the terminal that started the server |
| Server log shows `error {"where": "llm", "kind": "auth", "status": 401, ...}` | The key was rejected. Check that it is a real API key (not the placeholder `YOUR_API_KEY`), has no spaces, quotes or newline, belongs to a workspace with access to the model, and is not an OAuth or session token. The log line now includes the HTTP status, error type and sanitised message |
| `kind: bad_request` or HTTP 404 from the model | The model id is wrong or unavailable to your key. Set `MARICO_LLM_MODEL` |
| `kind: rate_limit` | Free tier limits; wait, use a smaller test, or a different provider |
| Page loads but retailer list is empty | Database not loaded: run `scripts/load_data.py` and `scripts/init_ops_schema.py` |
| WebSocket rejected | The page origin is not allowed; use `http://127.0.0.1:8000` or set `MARICO_ALLOWED_ORIGINS` |
| Microphone denied | Allow it in the browser's site settings; the console shows the reason and continues in text mode |
| No speech recognised | Browser speech recognition needs Chrome or Edge and a secure context (`localhost` counts) |
| Agent hears itself | Speaker echo; use headphones |
| Blank page after `npm run build` fails | Run `npx tsc -b` to see type errors; `frontend/dist` must exist for single-server mode |
| `npm audit` warnings | Frontend dev-dependency advisories; they do not affect the local demo. Avoid `npm audit fix --force` |
| `ModuleNotFoundError` | Activate the virtual environment or call `.venv/bin/python` explicitly |
| Browser smoke test cannot start Chrome | The script launches `google-chrome`; install it or put it on the PATH |

---

## 24. Security and privacy

* No credentials in code; keys are read from the environment at call time and never logged. Error diagnostics redact anything resembling a key or bearer token.
* The WebSocket checks its origin; request bodies are validated (`extra="forbid"`, ID patterns).
* Call ids are unguessable. There is **no authentication**; do not expose this server to the internet.
* All data is synthetic. In production you would need consent handling, a recording policy, retention limits, access control and no personal data in logs.
* Retailer text is treated as data. The model cannot change prices, stock or ids.
* Provider adapters send audio or text to the chosen provider; use only providers you are permitted to use for this data.

---

## 25. Documentation index

| File | Content |
|---|---|
| [`docs/business_logic.md`](docs/business_logic.md) | Every Phase 1 rule |
| [`docs/agent_design.md`](docs/agent_design.md) | Phase 2 and 3 design, verification status, startup, free-model backend |
| [`docs/edge_cases.md`](docs/edge_cases.md) | Handled edge cases (B-series) and limitations (R1 to R15) |
| [`docs/architecture_and_scale.md`](docs/architecture_and_scale.md) | Technology stack and the 5 lakh a day design |
| [`docs/business_impact.md`](docs/business_impact.md) | Impact mechanisms, measurement and pilot design |
| [`docs/roadmap.md`](docs/roadmap.md) | Prototype to production roadmap |
| [`docs/voice_manual_test.md`](docs/voice_manual_test.md) | 12-step manual voice test |
| [`docs/data_quality_report.md`](docs/data_quality_report.md) | Data audit |
| [`submission_slides/`](submission_slides/) | Solution presentation (5 slides) and scalability slides (3), PPTX and PDF |

---

## 26. FAQ

**Is this a real voice agent?** The voice path is built and tested with mocks and a fake microphone in real Chrome. It has not been tested with real speech, a real microphone, or a real speech service. Use section 18 to test it.

**Does it work with a live model?** Yes for Google Gemini: one live smoke test passed (Hindi, text, scripted retailer). The Claude path is tested against the real SDK with a fake network and has not been run against the live API.

**Can it run for free?** Yes. Gemini was verified live with `MARICO_LLM_PROVIDER=gemini` and `MARICO_LLM_MODEL=gemini-3.5-flash-lite` (model names change; Google retired `gemini-2.5-flash` for new users, so check AI Studio). Other free providers and local Ollama are untested.

**Why does the model not set prices or confirm orders?** Because those must be correct and auditable. Code enforces them, so a wrong model reply cannot create a wrong order.

**Why is a confirmed order not cancelled by the agent?** Cancelling needs stock release and distributor coordination that are not built. The agent escalates once to a human instead of pretending.

**Why SQLite?** Zero setup, real transactions and one file for a prototype. Production would use PostgreSQL.

**Can I add a language?** Add it to `agent/language.py`, the canned reply tables and `voice/languages.py`, then run native-speaker tests before treating it as supported by voice.

**How do I add a speech provider?** Implement the base class in `voice/stt/base.py` or `voice/tts/base.py`, add one branch in the matching `provider.py`, and set the provider environment variable.

**Where are the business constants?** `config/business_rules.py`.

**Disclaimer:** All company-specific data in this repository is synthetic and illustrative.
