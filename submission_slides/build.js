const pptxgen = require("pptxgenjs");
const G = "0B3D3A", G2 = "145C57", MINT = "DDEFEA", SAF = "F2A900", INK = "1B2B2A", MUTE = "5C6F6D", WHITE = "FFFFFF", BG = "F6F9F8", RED = "B3412F";
const H = "Cambria", B = "Calibri";

function deck() { const p = new pptxgen(); p.layout = "LAYOUT_WIDE"; p.theme = { headFontFace: H, bodyFontFace: B }; return p; }
const T = (s, text, o) => s.addText(text, { isTextBox: true, fontFace: B, color: INK, margin: 0, valign: "top", ...o });
function title(s, t, sub) {
  s.background = { color: WHITE };
  T(s, t, { x: 0.6, y: 0.4, w: 12.1, h: 0.8, fontFace: H, fontSize: 34, bold: true, color: G });
  if (sub) T(s, sub, { x: 0.6, y: 1.2, w: 12.1, h: 0.45, fontSize: 16, color: MUTE });
}
function foot(s, n, tag) { T(s, tag, { x: 0.6, y: 7.05, w: 9, h: 0.3, fontSize: 10, color: MUTE }); T(s, String(n), { x: 12.2, y: 7.05, w: 0.5, h: 0.3, fontSize: 10, color: MUTE, align: "right" }); }
function box(s, x, y, w, h, head, body, o = {}) {
  s.addShape("roundRect", { x, y, w, h, rectRadius: 0.08, fill: { color: o.fill || MINT }, line: { color: o.fill || MINT } });
  T(s, head, { x: x + 0.18, y: y + 0.12, w: w - 0.36, h: 0.4, fontSize: o.hs || 16, bold: true, color: o.hc || G });
  if (body) T(s, body, { x: x + 0.18, y: y + 0.55, w: w - 0.36, h: h - 0.65, fontSize: o.bs || 15, color: o.bc || INK });
}
function arrow(s, x, y, w, h) { s.addShape("rightArrow", { x, y, w, h, fill: { color: SAF }, line: { color: SAF } }); }

// ============================== SOLUTION DECK (5 slides)
{
  const p = deck(); p.title = "Marico AI Telecalling Agent - Solution";
  let s = p.addSlide(); s.background = { color: G };
  T(s, "AI Telecalling Agent for General Trade", { x: 0.7, y: 1.5, w: 11.5, h: 1.6, fontFace: H, fontSize: 46, bold: true, color: WHITE });
  T(s, "An intelligent sales channel: it knows what each retailer usually buys, recommends the right quantity, checks distributor stock, and captures a confirmed order.", { x: 0.7, y: 3.3, w: 9.5, h: 1.2, fontSize: 20, color: MINT });
  const st = [["10", "languages in the agent (voice: Hindi, English, Hinglish)"], ["377", "automated Python tests passing"], ["Yes", "explicit confirmation required before any order is created"]];
  st.forEach((a, i) => { const x = 0.7 + i * 4.1; T(s, a[0], { x, y: 5.0, w: 3.6, h: 0.9, fontFace: H, fontSize: 48, bold: true, color: SAF }); T(s, a[1], { x, y: 5.9, w: 3.6, h: 0.7, fontSize: 14, color: MINT }); });
  T(s, "Simulated calls in a browser; synthetic data; no real telephony", { x: 0.7, y: 6.95, w: 11, h: 0.3, fontSize: 11, color: MINT });

  s = p.addSlide(); title(s, "Solution architecture", "The language model talks; deterministic Python decides everything that has a business consequence");
  const y = 2.1, w = 2.25, h = 1.6;
  const cols = [["Retailer", "Browser console: mic or text (phone line in production)"], ["Voice layer", "Speech-to-text and text-to-speech behind swappable providers"], ["Conversation agent", "LLM + state machine + consent classifier, 10 languages"], ["Policy layer", "Validates every tool call; ids come from the session, never the model"], ["Business engine", "Recommendation, stock, cart, order, escalation"]];
  cols.forEach((c, i) => { const x = 0.6 + i * 2.5; box(s, x, y, w, h + 0.3, c[0], c[1], { fill: i === 3 ? G : MINT, hc: i === 3 ? SAF : G, bc: i === 3 ? WHITE : INK, bs: 13 }); if (i < 4) arrow(s, x + w + 0.02, y + 0.85, 0.2, 0.3); });
  box(s, 0.6, 4.4, 5.9, 2.2, "Data and integration", "Excel workbook loaded to SQLite: retailers, products, history, distributor stock, preferences. Orders reserve stock atomically and are saved as structured JSON (retailer, distributor, SKU, quantity, value, consent).", { fill: BG, bs: 15 });
  box(s, 6.75, 4.4, 5.95, 2.2, "Operations dashboard (React + WebSocket)", "Live transcript with timestamps, cart with billing prices and stock, conversation state, tool log, callbacks, complaints, escalations, final order JSON, call summary.", { fill: BG, bs: 15 });
  foot(s, 2, "Solution architecture");

  s = p.addSlide(); title(s, "Technology stack and key integrations");
  const rows = [["Layer", "Choice", "Integration point"],
    ["Language model", "Claude (SDK) or any free/local OpenAI-compatible model", "One backend interface; swap by environment variable"],
    ["Speech-to-text", "Browser recognition (default); Deepgram and Whisper adapters", "voice/stt provider abstraction, confidence used only if reported"],
    ["Text-to-speech", "Browser synthesis (default); OpenAI TTS adapter", "voice/tts provider abstraction, text fallback kept"],
    ["Backend", "Python, FastAPI, WebSocket, SQLAlchemy, SQLite", "REST /calls/start, /end, status, transcript, order; WS stream"],
    ["Frontend", "React, Vite, TypeScript, Web Audio", "Same WebSocket; reconnect and barge-in handled"],
    ["Data", "Synthetic Excel workbook", "Loaded once; distributor stock read per retailer mapping"]];
  s.addTable(rows.map((r, i) => r.map(c => ({ text: c, options: { bold: i === 0, color: i === 0 ? WHITE : INK, fill: { color: i === 0 ? G : (i % 2 ? WHITE : BG) }, fontFace: B, fontSize: 13, valign: "middle" } }))),
    { x: 0.6, y: 1.5, w: 12.1, colW: [2.1, 5.0, 5.0], rowH: 0.7, border: { type: "solid", color: "D5E2DF", pt: 0.75 } });
  T(s, "Not yet integrated: real telephony, a live distributor/ERP feed, authentication. Provider adapters were tested against fake HTTP only.", { x: 0.6, y: 6.55, w: 12.1, h: 0.4, fontSize: 13, color: RED, italic: true });
  foot(s, 3, "Technology stack");

  s = p.addSlide(); title(s, "Business logic the agent follows", "All rules live in Python and are explainable per call");
  const bl = [["When to call", "Priority = 0.40 Due + 0.25 Value + 0.20 Stock risk + 0.15 Cross-sell. Preferred window, 3-day cooldown, DNC excluded, 2 no-answer retries."],
    ["What to recommend", "SKUs due when days since last order reach the retailer's purchase cycle, most overdue first, in stock at the mapped distributor."],
    ["How much", "min( monthly avg x cycle/30 ; 1.2 x max(last, previous) ; available stock ). Never above stock."],
    ["When to cross-sell", "One per call, only if the flag is supported by purchase history and the SKU is in stock."],
    ["When to escalate", "Complaints, human request, confirmed-order cancellation, unsupported language, model failure. Duplicates prevented."]];
  bl.forEach((b, i) => { const x = 0.6 + (i % 3) * 4.1, yy = 1.9 + Math.floor(i / 3) * 2.55; box(s, x, yy, 3.9, 2.35, b[0], b[1], { bs: 15 }); });
  box(s, 8.8 + 0, 4.45, 3.9, 2.35, "Hard stops", "No order without an explicit yes after read-back. Ambiguous 'theek hai' never confirms. DNC retailers cannot be called. Prices are distributor billing price, not MRP.", { fill: G, hc: SAF, bc: WHITE, bs: 15 });
  foot(s, 4, "Business logic");

  s = p.addSlide(); title(s, "What is proven, and what is not", "Stated plainly so the demo can be trusted");
  box(s, 0.6, 1.9, 4.6, 4.4, "Tested with mocks", "377 Python tests and 20 frontend tests: identity, DNC, stock, ambiguous confirmation, duplicate orders, cancellation escalation, session isolation, STT/TTS failures, reconnect, text fallback, provider parsing.", { bs: 16 });
  box(s, 5.4, 1.9, 3.7, 4.6, "Tested in real Chrome", "Headless Chrome, real server and WebSocket: a full text call to a confirmed order; fake-microphone audio through to the agent (mock STT, scripted model).", { bs: 16 });
  box(s, 9.3, 1.9, 3.4, 4.6, "Not tested", "Live LLM, real speech recognition, real TTS audio, real microphone and speaker, latency, voice beyond Hindi, English and Hinglish.", { fill: "F7E3DE", hc: RED, bs: 16 });
  foot(s, 5, "Verification status");
  p.writeFile({ fileName: "Marico_Solution_Presentation.pptx" });
}

// ============================== SCALABILITY DECK (3 slides)
{
  const p = deck(); p.title = "Marico AI Telecalling Agent - Scalability";
  let s = p.addSlide(); title(s, "Sizing: what 5 lakh calls a day means", "Arithmetic on stated assumptions; to be replaced by pilot measurements");
  const st = [["1.0 M", "line-minutes per day", "300k answered x 3 min + 200k unanswered x 0.5 min"], ["~2,100", "average concurrent calls", "spread over an 8-hour calling window"], ["4-6 k", "peak concurrent calls", "2 to 3 times average (preferred time windows)"]];
  st.forEach((a, i) => { const x = 0.6 + i * 4.15; s.addShape("roundRect", { x, y: 1.9, w: 3.9, h: 2.6, rectRadius: 0.08, fill: { color: i === 1 ? G : MINT }, line: { color: i === 1 ? G : MINT } });
    T(s, a[0], { x: x + 0.2, y: 2.05, w: 3.5, h: 1.0, fontFace: H, fontSize: 48, bold: true, color: i === 1 ? SAF : G });
    T(s, a[1], { x: x + 0.2, y: 3.1, w: 3.5, h: 0.4, fontSize: 16, bold: true, color: i === 1 ? WHITE : G });
    T(s, a[2], { x: x + 0.2, y: 3.55, w: 3.5, h: 0.8, fontSize: 12, color: i === 1 ? MINT : MUTE }); });
  T(s, "What has to scale", { x: 0.6, y: 4.85, w: 6, h: 0.4, fontSize: 18, bold: true, color: G });
  T(s, [{ text: "Telephony lines and number pool", options: { bullet: true, breakLine: true } }, { text: "STT, LLM and TTS capacity (the main cost and rate-limit risk)", options: { bullet: true, breakLine: true } }, { text: "Stock reservation without double-selling", options: { bullet: true } }],
    { x: 0.6, y: 5.3, w: 6.0, h: 1.5, fontSize: 15, paraSpaceAfter: 6 });
  T(s, "Prototype today", { x: 7.0, y: 4.85, w: 5, h: 0.4, fontSize: 18, bold: true, color: G });
  T(s, "One process, SQLite, in-memory call state. Never load-tested. Everything on this page is a design, not a measurement.", { x: 7.0, y: 5.3, w: 5.7, h: 1.4, fontSize: 15, color: RED });
  foot(s, 1, "Scalability approach");

  s = p.addSlide(); title(s, "Target architecture at scale", "Same engine and guards; the plumbing around them becomes distributed");
  const lay = [["Planner", "Nightly per region: ranked queue, windows, cooldown, retries"], ["Telephony", "Approved consent-based SIP/cloud provider, DNC check"], ["Voice workers", "Stateless containers, one call per session, streaming STT/TTS"], ["Model serving", "Prompt caching, small model for easy turns, fallback model and fixed template"], ["Data", "PostgreSQL, Redis call state, live distributor stock feed"], ["Order sync", "Idempotent push to distributor/ERP"]];
  lay.forEach((c, i) => { const x = 0.6 + (i % 3) * 4.1, yy = 1.9 + Math.floor(i / 3) * 2.0; box(s, x, yy, 3.9, 1.8, c[0], c[1], { fill: i === 2 || i === 3 ? G : MINT, hc: i === 2 || i === 3 ? SAF : G, bc: i === 2 || i === 3 ? WHITE : INK, bs: 15 }); });
  box(s, 0.6, 5.95, 12.1, 0.95, "Observability and quality", null, { fill: BG });
  T(s, "Per-call traces, answer and fallback rates, latency per stage, escalation reasons, sampled call review per language, canary rollout by region.", { x: 4.9, y: 6.12, w: 7.6, h: 0.65, fontSize: 13 });
  foot(s, 2, "Scalability approach");

  s = p.addSlide(); title(s, "From pilot to 5 lakh retailers: geographies and languages", "Each step is gated by measured results, not by the calendar");
  const ph = [["1  Pilot", "One region, a few distributors, test group vs rep-called control. 4 to 6 weeks. Hindi, English, Hinglish."], ["2  Region", "Add distributors and regions as the live stock feed and order sync are proven. Load-test telephony and model capacity."], ["3  Languages", "One language at a time (the remaining regional languages), each gated by native-speaker accuracy tests."], ["4  Nationwide", "Multi-region deployment, capacity contracts with providers, cost per order tracked weekly."]];
  ph.forEach((c, i) => { const x = 0.6 + i * 3.08; box(s, x, 1.9, 2.9, 3.4, c[0], c[1], { bs: 15, hs: 18 }); if (i < 3) arrow(s, x + 2.92, 3.35, 0.16, 0.3); });
  box(s, 0.6, 5.55, 12.1, 1.3, "Main risks", "Speech accuracy in noisy shops and regional languages  |  provider concurrency and cost  |  stock feed accuracy  |  consent, DNC and data-protection compliance", { fill: "F7E3DE", hc: RED, bs: 16 });
  foot(s, 3, "Scalability approach");
  p.writeFile({ fileName: "Marico_Scalability_Slides.pptx" });
}
