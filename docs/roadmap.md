# Future Roadmap: from prototype to production

## What exists today
A working simulated-call prototype: deterministic engine, Claude (or free-model) conversation agent with safety guards, browser voice and text console, operations dashboard, 378 automated tests. See `docs/agent_design.md` for what was verified and what was not.

## Gaps to close before production

### 1. Verification that was not possible in the prototype (first priority)
- Live tests with a real model, real STT/TTS providers, a real microphone and speaker (checklist in `docs/voice_manual_test.md`).
- Speech accuracy and latency measurement per language with native speakers. Only Hindi, English and Hinglish are in voice scope; the other seven languages are text-only and unverified by voice.
- Native-speaker review of all canned replies.

### 2. Telephony and voice quality
- Real outbound calling through an approved, consent-based provider; DNC registry integration; call recording with consent.
- Streaming STT and TTS, echo cancellation and proper barge-in, noise handling over phone-quality audio.

### 3. Data and integration
- Replace the workbook with live feeds: retailer master, purchase history, distributor inventory.
- Push orders to the distributor/ERP system with idempotent APIs; reservation release and a real order-cancellation workflow (today a cancellation after confirmation only creates a human escalation).
- PostgreSQL, Redis for call state, backups.

### 4. Product depth
- Pricing schemes and promotions, credit and payment status, delivery windows.
- Learned recommendations (propensity models) on top of the explainable rules, always checked by the same stock and guard layer.
- Better quantity understanding for voice (units, boxes, litres) tested on real transcripts.

### 5. Operations and governance
- Authentication, roles, audit logs, data-protection review, secret management.
- Human-rep workbench for escalations, complaints and callbacks.
- Monitoring, alerting, cost controls, A/B testing framework.

### 6. Phased rollout
1. Internal pilot with staff acting as retailers.
2. Small live pilot in one region with a control group (see `docs/business_impact.md`).
3. Add languages one at a time, each gated by its own accuracy test.
4. Scale by region following `docs/architecture_and_scale.md`.
