import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { CallSocket } from "./callSocket";
import type { ServerEvent } from "../types";

class FakeWS {
  static instances: FakeWS[] = [];
  readyState = 0; sent: string[] = []; binaryType = "";
  onopen: (() => void) | null = null; onclose: ((e: { code: number }) => void) | null = null;
  onmessage: ((m: { data: string }) => void) | null = null; onerror: (() => void) | null = null;
  constructor(public url: string) { FakeWS.instances.push(this); }
  send(m: string) { this.sent.push(m); }
  close(code = 1000) { this.readyState = 3; this.onclose?.({ code }); }
  open() { this.readyState = 1; this.onopen?.(); }
  drop(code = 1006) { this.readyState = 3; this.onclose?.({ code }); }
  push(ev: ServerEvent) { this.onmessage?.({ data: JSON.stringify(ev) }); }
}

function make() {
  const statuses: string[] = []; const events: ServerEvent[] = [];
  const s = new CallSocket({ url: "ws://x", onEvent: (e) => events.push(e), onStatus: (x) => statuses.push(x), makeSocket: (u) => new FakeWS(u) as unknown as WebSocket, backoffMs: [100, 200], heartbeatMs: 1e9 });
  return { s, statuses, events };
}

beforeEach(() => { FakeWS.instances = []; vi.useFakeTimers(); });
afterEach(() => vi.useRealTimers());

describe("CallSocket reconnection", () => {
  it("re-sends an unacknowledged message after a reconnect, with the SAME id (server dedupes)", () => {
    const { s, statuses } = make();
    s.connect(); FakeWS.instances[0].open();
    s.sendReliable("abc", { type: "user_text", text: "das" });
    expect(FakeWS.instances[0].sent).toHaveLength(1);
    FakeWS.instances[0].drop();
    expect(statuses.at(-1)).toBe("reconnecting");
    vi.advanceTimersByTime(100);
    FakeWS.instances[1].open();
    expect(FakeWS.instances[1].sent.map((m) => JSON.parse(m).id)).toEqual(["abc"]);
  });
  it("does not re-send a message the server already acknowledged", () => {
    const { s } = make();
    s.connect(); FakeWS.instances[0].open();
    s.sendReliable("abc", { type: "user_text", text: "das" });
    FakeWS.instances[0].push({ type: "transcript", entry: { seq: 2, speaker: "retailer", text: "das", ts: "t", id: "abc" } });
    expect(s.pendingCount).toBe(0);
    FakeWS.instances[0].drop(); vi.advanceTimersByTime(100); FakeWS.instances[1].open();
    expect(FakeWS.instances[1].sent).toHaveLength(0);
  });
  it("treats duplicate_ignored and a resync 'ready' as acknowledgements", () => {
    const { s } = make();
    s.connect(); FakeWS.instances[0].open();
    s.sendReliable("a", { type: "user_text", text: "1" }); s.sendReliable("b", { type: "user_text", text: "2" });
    FakeWS.instances[0].push({ type: "duplicate_ignored", id: "a" });
    FakeWS.instances[0].push({ type: "ready", resync: true, transcript: [{ seq: 3, speaker: "retailer", text: "2", ts: "t", id: "b" }], snapshot: {} as never });
    expect(s.pendingCount).toBe(0);
  });
  it("gives up after the backoff list is exhausted and never reconnects after close()", () => {
    const { s, statuses } = make();
    s.connect(); FakeWS.instances[0].open(); FakeWS.instances[0].drop();
    vi.advanceTimersByTime(100); FakeWS.instances[1].drop();
    vi.advanceTimersByTime(200); FakeWS.instances[2].drop();
    expect(statuses.at(-1)).toBe("closed");
    const n = FakeWS.instances.length;
    const b = make(); b.s.connect(); FakeWS.instances.at(-1)!.open(); b.s.close(); vi.advanceTimersByTime(10_000);
    expect(FakeWS.instances.length).toBe(n + 1);
  });
  it("does not reconnect after a normal close or a rejected call (4404)", () => {
    const { s } = make();
    s.connect(); FakeWS.instances[0].open(); FakeWS.instances[0].drop(4404);
    vi.advanceTimersByTime(5000);
    expect(FakeWS.instances).toHaveLength(1);
  });
  it("cannot send while disconnected", () => {
    const { s } = make();
    s.connect();
    expect(s.sendJson({ type: "ping" })).toBe(false);
    expect(s.sendBinary(new ArrayBuffer(4))).toBe(false);
  });
});
