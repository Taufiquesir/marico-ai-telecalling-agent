# Product and Technology Architecture, and the Roadmap to 5 Lakh Calls a Day

## 1. What is built (prototype)

| Layer | Prototype choice | Where |
|---|---|---|
| Voice interface | Browser console (React + Web Audio). The retailer is simulated in the browser; no real telephony. Text mode is always available. | `frontend/` |
| Speech-to-text | Pluggable. Default: browser speech recognition. Adapters for Deepgram and Whisper, tested only against a fake HTTP layer. | `voice/stt/` |
| Text-to-speech | Pluggable. Default: browser speech synthesis. Adapter for OpenAI TTS, tested only against a fake HTTP layer. | `voice/tts/` |
| Language model | Claude through the official SDK, or any OpenAI-compatible free/local model (Groq, Gemini, OpenRouter, Ollama). The model only talks and chooses tools. | `agent/llm_client.py`, `agent/llm_openai_compat.py` |
| Conversation logic | State machine (greeting, identity, offer, read-back, explicit confirmation, close), consent classifier, language layer for 10 languages. | `agent/` |
| Recommendation engine | Deterministic, explainable, stock-aware Python. | `engine/recommendation.py` |
| Data integration | Workbook loaded into SQLite; engine reads and writes there. Orders, callbacks, complaints, escalations and call summaries are stored. | `engine/`, `scripts/load_data.py` |
| Order capture API | FastAPI REST + WebSocket. | `api/` |

Flow of one turn: retailer speech or text, STT, conversation manager, Claude (or another model) chooses a tool, the policy layer validates the call, the Python engine executes it, the result goes back to the model, the reply is spoken.

Key design decision: **the model never decides anything that has a business or safety consequence.** Identity, price, stock, quantities, consent, DNC, confirmation and cancellation are enforced in Python, so a weak or manipulated model cannot create a wrong order.

## 2. Roadmap to 5 lakh outlets called in a day

This is a design and sizing exercise. None of it has been built or load-tested. Figures below are arithmetic on stated assumptions, not measurements.

### Sizing (assumptions are explicit; change them to re-size)
- 500,000 calls per day. Assume 60% are answered and the average answered call lasts 3 minutes, and unanswered attempts cost about 0.5 minutes of line time.
- Line-minutes per day = 300,000 x 3 + 200,000 x 0.5 = 1,000,000.
- Spread evenly over an 8-hour calling window (480 minutes): about 2,100 concurrent calls on average.
- Retailers prefer certain time windows, so plan for a peak of 2 to 3 times the average: roughly 4,000 to 6,000 concurrent calls.

### Target architecture
1. **Telephony:** a cloud telephony / SIP provider with an approved, consent-based outbound setup, number pool and regional caller IDs. Dial outcomes (no answer, busy, voicemail) feed the retry rules already in the planner.
2. **Call orchestration:** the planner (`engine/call_planner.py`) runs nightly per distributor/region and writes a queue. Stateless workers pull from the queue, respect the preferred time window, the 3-day cooldown and the retry limits.
3. **Realtime voice workers:** horizontally scaled containers, one call per session, WebSocket/media streaming. Move from per-utterance audio to streaming STT and sentence-by-sentence streaming TTS to cut latency.
4. **Model serving:** hosted LLM with prompt caching (the static system prompt is already a cached block), rate-limit-aware queues, a smaller model for simple turns and a larger one for hard turns, and a fallback model on failure. The existing fixed-template fallback stays as the last resort.
5. **Data layer:** replace SQLite with PostgreSQL. The write path that reserves stock must stay a single atomic transaction per order. Inventory moves from a daily snapshot to a near-real-time feed from the distributor management system. Call state moves from process memory to Redis so any worker can resume a call.
6. **Integration:** confirmed orders are pushed to the distributor/DMS or order system through an idempotent API (the order id already prevents duplicates).
7. **Observability:** per-call traces (the event log exists), dashboards for answer rate, completion rate, latency per stage, fallback rate, escalation reasons, and order-level audit.
8. **Quality and safety:** call recording with consent, transcript review sampling by language, regression suite of scripted scenarios (the current 377 tests are the starting point), canary rollout by region.

### Main risks at scale
- Speech accuracy for Indian languages and noisy shops; each language needs its own accuracy test with native speakers.
- Concurrency limits and cost of STT, TTS and LLM providers; needs negotiated capacity and load tests.
- Stock accuracy: orders are only as good as the inventory feed.
- Regulatory: consent, DNC registry compliance, call recording and data protection.
