# Marico AI Telecalling Agent (prototype)

An AI telecalling agent for Marico's General Trade retailers. It decides whom to call, recommends what to reorder and how much, checks distributor stock, confirms the order explicitly and produces a structured order. All data is synthetic. Calls are **simulated** in a browser; there is no real telephony.

## How it works
- **Deterministic engine (Python/SQLite)** owns every business decision: identity, recommendations, quantities, stock, prices (distributor billing price, never MRP), consent, DNC and order creation.
- **Conversation agent** (Claude, or a free/local OpenAI-compatible model) only converses and calls tools. Every tool call passes a policy layer; the model cannot change prices, stock or confirm an order by itself.
- **Console** (React) with live transcript, cart, tool log, escalations and final order JSON; voice via the browser or pluggable STT/TTS; text mode always available.

## Setup
```bash
python -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python scripts/load_data.py          # workbook -> data/processed/marico.db
.venv/bin/python scripts/init_ops_schema.py    # operational tables
cd frontend && npm install && npm run build && cd ..
```

## Run
Choose a model (one of):
```bash
export ANTHROPIC_API_KEY="..."                                   # Claude
# or a free/local model:
export MARICO_LLM_PROVIDER=groq GROQ_API_KEY="..." MARICO_LLM_MODEL="<tool-calling model>"   # also gemini | openrouter | ollama
```
```bash
.venv/bin/python -m uvicorn api.main:app --host 127.0.0.1 --port 8000   # open http://127.0.0.1:8000 in Chrome
```
Demo: select a retailer (for example R003, Hindi), Start, talk or type, review the read-back, confirm explicitly, read the order JSON, End call.

## Tests (no network or API key needed)
```bash
.venv/bin/python -m pytest -q                              # 377 tests at the last run
cd frontend && npx vitest run && npx tsc -b                # 20 tests, type check
.venv/bin/python scripts/e2e_browser_smoke.py text         # real headless Chrome, scripted model
.venv/bin/python scripts/e2e_browser_smoke.py voice        # Chrome fake microphone + mock STT
.venv/bin/python scripts/demo_conversations.py all         # scripted Hindi / English / switch calls
```

## Documents (`docs/`)
| Deliverable | File |
|---|---|
| B. Architecture and scaling to 5 lakh calls/day | `architecture_and_scale.md`, `agent_design.md` |
| C. Business logic (when to call, what/how much to recommend, cross-sell, escalation) | `business_logic.md`, `edge_cases.md` |
| D. Business impact | `business_impact.md` |
| E. Future roadmap | `roadmap.md` |
| Data quality audit | `data_quality_report.md` |
| Manual voice test procedure | `voice_manual_test.md` |

## What has and has not been verified
- **Tested with mocks and fakes:** the full Python suite and frontend unit tests (scripted model, mock STT/TTS, fake HTTP for provider adapters).
- **Tested in real headless Chrome:** text flow to a confirmed order; fake-microphone voice flow (scripted model, mock STT).
- **Not tested:** the live Claude API or any free provider, real speech recognition, real TTS audio, a real microphone/speaker, latency, voice in languages other than Hindi/English/Hinglish. Run `docs/voice_manual_test.md` and `scripts/live_checks.py smoke` with your own key to check these.

## Known limitations
No telephony, no authentication, in-memory call state, utterance-based (not streaming) audio, confirmed-order cancellation only escalates to a human. See `docs/edge_cases.md` (R1 to R15).
