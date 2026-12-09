# Manual live voice test procedure

Automated tests use mocked providers and a scripted model. They cannot prove that speech works. Run this checklist with real hardware and write down what actually happened. Do not report voice as working until every step you rely on has passed.

## Preparation
1. Chrome (desktop) on `http://localhost:8000` or `http://localhost:5173`. Use headphones for steps 7-8.
2. `export ANTHROPIC_API_KEY=...` and start the server (see "Startup" in `agent_design.md`).
3. Choose a speech setup:
   - **A. Browser speech (no extra keys, default):** `MARICO_STT_PROVIDER=browser MARICO_TTS_PROVIDER=browser`.
   - **B. Server speech:** `MARICO_STT_PROVIDER=deepgram DEEPGRAM_API_KEY=... MARICO_TTS_PROVIDER=openai OPENAI_API_KEY=...` (confidence scores are reported by Deepgram only).
4. Open `/health` and confirm `llm_configured: true` and the providers you expect.

## Steps (note PASS/FAIL and what you saw)
1. **Permission denied:** tick "Use microphone", Start call, click *Block* in the browser prompt. Expect a warning toast, `Mic: denied`, and the call continuing in text mode. Type a reply to confirm the text fallback works.
2. **Permission granted:** reset the site permission, start again, click *Allow*. Expect `Mic: listening` and the level bar moving when you talk.
3. **Hindi call (retailer R002, Hindi):** after the ring, hear the greeting. Say your shop name ("Modern Kirana Store"). Expect the transcript to show your words and the agent to continue. Record whether the Hindi recognition was accurate.
4. **Order by voice:** say "Parachute 500 ml, das pieces". Check the cart shows 10 x P001 at the billing price, and that the tool log shows `search_products` and `add_item`.
5. **Unclear speech:** mumble or play noise. With a provider that reports confidence you should hear the "please repeat" line and see the entry marked *low confidence*. With Whisper/browser recognition (no score) expect no such gate: say so in your notes rather than assuming it worked.
6. **Never guess:** say "das petti" (boxes) or just "Parachute". Expect a question back, not a guessed item or quantity.
7. **Barge-in:** while the agent is speaking, click *Interrupt agent*: speech must stop at once. Then tick "Voice barge-in", speak over the agent: playback should stop (needs headphones, otherwise the microphone hears the agent).
8. **Confirmation safety:** at the read-back say "theek hai" -> no order. Say "haan confirm kar dijiye" -> order confirmed, summary dialog shows the order id, and the final JSON appears under Operations.
9. **Language switch:** in a new call say "please speak English". The language shown under Call should change, the cart and state must not.
10. **Connection loss:** during a call turn off Wi-Fi (or stop the server) for ~10 s, then restore. Expect "Reconnecting...", then the transcript to resync with no duplicates. Stop the server for more than 45 s: the call should end as connection lost with no order.
11. **Do not call:** in a new call say "mujhe dobara call mat karna". Expect an immediate polite close; the retailer then shows DNC.
12. **Cleanup:** after End call the browser's microphone indicator must turn off.

## Record
Browser and version, speech setup (A/B), providers, languages tried, any step that failed, rough delay between you finishing a sentence and the agent starting to speak.
