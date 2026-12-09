/**
 * Voice-activity detection + per-utterance recording for SERVER-side speech recognition.
 * A level meter (AnalyserNode) decides when the retailer starts/stops talking; each utterance is recorded
 * by its own MediaRecorder so the blob is a complete, decodable file. The first ~100 ms before detection
 * is not captured (documented limitation).
 */
export interface UtteranceOptions {
  threshold?: number; silenceMs?: number; maxMs?: number; minMs?: number;
  onSpeechStart?: () => void; onLevel?: (rms: number) => void;
  onUtterance: (audio: Blob, mime: string) => void;
}

export class UtteranceRecorder {
  private ctx: AudioContext | null = null;
  private analyser: AnalyserNode | null = null;
  private recorder: MediaRecorder | null = null;
  private chunks: Blob[] = [];
  private raf = 0;
  private lastVoice = 0;
  private startedAt = 0;
  private paused = false;
  private opts: Required<Omit<UtteranceOptions, "onSpeechStart" | "onLevel" | "onUtterance">> & UtteranceOptions;

  constructor(private stream: MediaStream, opts: UtteranceOptions) {
    this.opts = { threshold: 0.03, silenceMs: 900, maxMs: 15000, minMs: 400, ...opts };
  }

  start(): void {
    this.ctx = new AudioContext();
    const src = this.ctx.createMediaStreamSource(this.stream);
    this.analyser = this.ctx.createAnalyser();
    this.analyser.fftSize = 1024;
    src.connect(this.analyser);
    const buf = new Float32Array(this.analyser.fftSize);
    const tick = () => {
      if (!this.analyser) return;
      this.analyser.getFloatTimeDomainData(buf);
      let sum = 0;
      for (const v of buf) sum += v * v;
      const rms = Math.sqrt(sum / buf.length);
      this.opts.onLevel?.(rms);
      const now = performance.now();
      if (!this.paused) {
        if (rms > this.opts.threshold) {
          this.lastVoice = now;
          if (!this.recorder) this.begin(now);
        } else if (this.recorder && now - this.lastVoice > this.opts.silenceMs) this.finish();
        if (this.recorder && now - this.startedAt > this.opts.maxMs) this.finish();
      }
      this.raf = requestAnimationFrame(tick);
    };
    this.raf = requestAnimationFrame(tick);
  }

  /** Stop listening (e.g. while the agent talks and barge-in is off). Drops any partial utterance. */
  setPaused(p: boolean): void {
    this.paused = p;
    if (p && this.recorder) this.discard();
  }

  private begin(now: number): void {
    this.chunks = [];
    this.startedAt = now;
    const rec = new MediaRecorder(this.stream);
    rec.ondataavailable = (e) => { if (e.data.size) this.chunks.push(e.data); };
    rec.start();
    this.recorder = rec;
    this.opts.onSpeechStart?.();
  }

  private finish(): void {
    const rec = this.recorder;
    if (!rec) return;
    this.recorder = null;
    const long = performance.now() - this.startedAt >= this.opts.minMs;
    rec.onstop = () => {
      const blob = new Blob(this.chunks, { type: rec.mimeType });
      this.chunks = [];
      if (long && blob.size > 0) this.opts.onUtterance(blob, rec.mimeType);
    };
    if (rec.state !== "inactive") rec.stop();
  }

  private discard(): void {
    const rec = this.recorder;
    this.recorder = null;
    this.chunks = [];
    if (rec) { rec.onstop = null; rec.ondataavailable = null; if (rec.state !== "inactive") rec.stop(); }
  }

  /** Release everything: recorder, analyser loop, AudioContext. Safe to call twice. */
  dispose(): void {
    cancelAnimationFrame(this.raf);
    this.discard();
    this.analyser = null;
    void this.ctx?.close().catch(() => undefined);
    this.ctx = null;
  }
}
