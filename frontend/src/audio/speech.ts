/** Browser speech: recognition (Web Speech API) and playback (speechSynthesis / Web Audio). */

interface RecognitionResultLike { isFinal: boolean; 0: { transcript: string; confidence: number } }
interface RecognitionEventLike { resultIndex: number; results: ArrayLike<RecognitionResultLike> }
interface RecognitionLike {
  lang: string; continuous: boolean; interimResults: boolean; maxAlternatives: number;
  onresult: ((e: RecognitionEventLike) => void) | null; onerror: ((e: { error: string }) => void) | null;
  onend: (() => void) | null; onspeechstart: (() => void) | null; start(): void; stop(): void; abort(): void;
}
type RecognitionCtor = new () => RecognitionLike;

export function recognitionSupported(): boolean {
  const w = window as unknown as Record<string, unknown>;
  return Boolean(w.SpeechRecognition ?? w.webkitSpeechRecognition);
}

export interface BrowserRecognizerHandlers {
  onFinal: (text: string, confidence: number | null) => void;
  onSpeechStart?: () => void;
  onInterim?: (text: string) => void;
  onError?: (code: string) => void;
}

/** Continuous recognition that restarts itself (browsers end sessions after silence). */
export class BrowserRecognizer {
  private rec: RecognitionLike | null = null;
  private wanted = false;
  private paused = false;

  constructor(private lang: string, private h: BrowserRecognizerHandlers) {}

  start(): boolean {
    const w = window as unknown as Record<string, RecognitionCtor | undefined>;
    const Ctor = w.SpeechRecognition ?? w.webkitSpeechRecognition;
    if (!Ctor) return false;
    this.wanted = true;
    const rec = new Ctor();
    rec.lang = this.lang; rec.continuous = true; rec.interimResults = true; rec.maxAlternatives = 1;
    rec.onspeechstart = () => this.h.onSpeechStart?.();
    rec.onresult = (e) => {
      for (let i = e.resultIndex; i < e.results.length; i++) {
        const r = e.results[i];
        if (!r.isFinal) { if (!this.paused) this.h.onInterim?.(r[0].transcript.trim()); continue; }
        const text = r[0].transcript.trim();
        const c = r[0].confidence;
        if (text && !this.paused) this.h.onFinal(text, c > 0 && c <= 1 ? c : null);
      }
    };
    rec.onerror = (e) => { if (e.error !== "no-speech" && e.error !== "aborted") this.h.onError?.(e.error); };
    rec.onend = () => { if (this.wanted) setTimeout(() => this.wanted && this.restart(), 250); };
    this.rec = rec;
    try { rec.start(); } catch { /* already started */ }
    return true;
  }

  private restart(): void { try { this.rec?.start(); } catch { /* already running */ } }
  setPaused(p: boolean): void { this.paused = p; }
  setLang(lang: string): void { this.lang = lang; if (this.rec) this.rec.lang = lang; }
  stop(): void {
    this.wanted = false;
    if (this.rec) { this.rec.onend = null; this.rec.onresult = null; try { this.rec.abort(); } catch { /* ignore */ } }
    this.rec = null;
  }
}

/** Plays agent speech and supports barge-in (stop immediately). */
export class AgentVoice {
  private ctx: AudioContext | null = null;
  private source: AudioBufferSourceNode | null = null;
  private token = 0;
  private current: SpeechSynthesisUtterance | null = null;   // keep a reference: Chrome can drop 'onend' for collected utterances
  private watchdog: ReturnType<typeof setTimeout> | null = null;
  onStart?: () => void;
  onEnd?: () => void;

  /** Browser TTS. Picks a voice for the language when one exists; otherwise the browser default speaks it. */
  speak(text: string, lang: string): void {
    if (!("speechSynthesis" in window)) { this.onEnd?.(); return; }
    this.stop();
    const my = ++this.token;
    const u = new SpeechSynthesisUtterance(text);
    u.lang = lang;
    const v = speechSynthesis.getVoices().find((x) => x.lang === lang) ?? speechSynthesis.getVoices().find((x) => x.lang.startsWith(lang.slice(0, 2)));
    if (v) u.voice = v;
    this.current = u;
    const finish = () => { if (this.token !== my) return; this.clearWatchdog(); if (this.current === u) this.current = null; this.onEnd?.(); };
    u.onstart = () => this.token === my && this.onStart?.();
    u.onend = u.onerror = finish;
    // If the browser never reports the end of speech, resume listening anyway.
    this.clearWatchdog();
    this.watchdog = setTimeout(finish, Math.max(4000, text.length * 110) + 2000);
    speechSynthesis.speak(u);
  }

  /** Server-synthesised audio (base64) through the Web Audio API. */
  async play(b64: string): Promise<void> {
    this.stop();
    const my = ++this.token;
    this.ctx ??= new AudioContext();
    if (this.ctx.state === "suspended") await this.ctx.resume();
    const bytes = Uint8Array.from(atob(b64), (c) => c.charCodeAt(0));
    const buf = await this.ctx.decodeAudioData(bytes.buffer);
    if (this.token !== my) return;                         // interrupted while decoding
    const src = this.ctx.createBufferSource();
    src.buffer = buf; src.connect(this.ctx.destination);
    src.onended = () => { if (this.token === my) this.onEnd?.(); };
    this.source = src;
    this.onStart?.();
    src.start();
  }

  /** Immediately silence the agent (barge-in, call end). */
  private clearWatchdog(): void { if (this.watchdog) { clearTimeout(this.watchdog); this.watchdog = null; } }

  stop(): void {
    this.token++;
    this.clearWatchdog();
    if ("speechSynthesis" in window) speechSynthesis.cancel();
    if (this.source) { this.source.onended = null; try { this.source.stop(); } catch { /* not started */ } this.source = null; }
  }

  dispose(): void { this.stop(); void this.ctx?.close().catch(() => undefined); this.ctx = null; }
}

/** Short two-tone ring, purely cosmetic (simulated outbound ring). */
export function ringTone(ms: number): () => void {
  let ctx: AudioContext | null = null;
  try { ctx = new AudioContext(); } catch { return () => undefined; }
  const c = ctx;
  const gain = c.createGain(); gain.gain.value = 0.04; gain.connect(c.destination);
  const osc = c.createOscillator(); osc.frequency.value = 440; osc.connect(gain); osc.start();
  const t = setInterval(() => { gain.gain.value = gain.gain.value ? 0 : 0.04; }, 800);
  const stop = () => { clearInterval(t); try { osc.stop(); } catch { /* stopped */ } void c.close().catch(() => undefined); };
  setTimeout(stop, ms);
  return stop;
}
