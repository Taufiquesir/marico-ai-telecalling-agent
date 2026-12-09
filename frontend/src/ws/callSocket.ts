import type { ServerEvent } from "../types";

export type SocketStatus = "connecting" | "open" | "reconnecting" | "closed";

export interface CallSocketOptions {
  url: string;
  onEvent: (ev: ServerEvent) => void;
  onStatus: (s: SocketStatus) => void;
  makeSocket?: (url: string) => WebSocket;
  backoffMs?: number[];
  heartbeatMs?: number;
}

/**
 * WebSocket wrapper with safe reconnection.
 * - Text messages that carry an id are remembered until the server acknowledges them (the retailer
 *   transcript entry with that id, or "duplicate_ignored"); after a reconnect they are re-sent and the
 *   server de-duplicates by id, so nothing is lost and nothing is processed twice.
 * - Audio is NOT replayed after a reconnect (a half-recorded utterance cannot be resumed).
 */
export class CallSocket {
  private ws: WebSocket | null = null;
  private attempt = 0;
  private intentionalClose = false;
  private pending = new Map<string, string>();      // id -> serialized message
  private timer: ReturnType<typeof setTimeout> | null = null;
  private heartbeat: ReturnType<typeof setInterval> | null = null;
  private readonly backoff: number[];

  constructor(private o: CallSocketOptions) {
    this.backoff = o.backoffMs ?? [500, 1000, 2000, 4000, 8000, 8000, 8000, 8000];
  }

  connect(): void {
    this.o.onStatus(this.attempt === 0 ? "connecting" : "reconnecting");
    const ws = (this.o.makeSocket ?? ((u) => new WebSocket(u)))(this.o.url);
    this.ws = ws;
    ws.binaryType = "arraybuffer";
    ws.onopen = () => {
      this.attempt = 0;
      this.o.onStatus("open");
      for (const msg of this.pending.values()) ws.send(msg);              // resend unacknowledged text
      this.heartbeat = setInterval(() => this.sendJson({ type: "ping" }), this.o.heartbeatMs ?? 20000);
    };
    ws.onmessage = (m) => {
      if (typeof m.data !== "string") return;
      let ev: ServerEvent;
      try { ev = JSON.parse(m.data) as ServerEvent; } catch { return; }
      this.acknowledge(ev);
      this.o.onEvent(ev);
    };
    ws.onclose = (e) => {
      if (this.heartbeat) clearInterval(this.heartbeat);
      this.heartbeat = null;
      if (this.intentionalClose || e.code === 1000 || e.code === 4404 || e.code === 4403 || e.code === 4409) {
        this.o.onStatus("closed");
        return;
      }
      if (this.attempt >= this.backoff.length) { this.o.onStatus("closed"); return; }
      this.o.onStatus("reconnecting");
      this.timer = setTimeout(() => this.connect(), this.backoff[this.attempt++]);
    };
    ws.onerror = () => undefined;                                          // onclose follows and handles it
  }

  private acknowledge(ev: ServerEvent): void {
    if (ev.type === "transcript" && ev.entry.speaker === "retailer" && ev.entry.id) this.pending.delete(ev.entry.id);
    else if (ev.type === "duplicate_ignored" && ev.id) this.pending.delete(ev.id);
    else if (ev.type === "ready") for (const e of ev.transcript) if (e.id) this.pending.delete(e.id);
  }

  /** Queue a message that must survive a reconnect (needs an id). */
  sendReliable(id: string, obj: Record<string, unknown>): void {
    const msg = JSON.stringify({ ...obj, id });
    this.pending.set(id, msg);
    if (this.ws?.readyState === WebSocket.OPEN) this.ws.send(msg);
  }

  sendJson(obj: Record<string, unknown>): boolean {
    if (this.ws?.readyState !== WebSocket.OPEN) return false;
    this.ws.send(JSON.stringify(obj));
    return true;
  }

  sendBinary(data: ArrayBuffer): boolean {
    if (this.ws?.readyState !== WebSocket.OPEN) return false;
    this.ws.send(data);
    return true;
  }

  get pendingCount(): number { return this.pending.size; }

  close(): void {
    this.intentionalClose = true;
    if (this.timer) clearTimeout(this.timer);
    if (this.heartbeat) clearInterval(this.heartbeat);
    this.pending.clear();
    this.ws?.close(1000);
    this.ws = null;
  }
}
