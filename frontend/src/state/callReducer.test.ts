import { describe, expect, it } from "vitest";
import { formatDuration, initialState, mergeEntry, reducer } from "./callReducer";
import type { Snapshot, Summary, TranscriptEntry } from "../types";

const entry = (seq: number, speaker: "agent" | "retailer" = "agent", extra: Partial<TranscriptEntry> = {}): TranscriptEntry =>
  ({ seq, speaker, text: `t${seq}`, ts: "2026-11-20T17:30:00", ...extra });
const snap = {} as Snapshot;

describe("callReducer", () => {
  it("never duplicates a transcript entry replayed after reconnect", () => {
    let s = reducer(initialState, { kind: "server", ev: { type: "ready", resync: true, transcript: [entry(1), entry(2, "retailer")], snapshot: snap } });
    s = reducer(s, { kind: "server", ev: { type: "transcript", entry: entry(2, "retailer") } });
    s = reducer(s, { kind: "server", ev: { type: "transcript", entry: entry(3) } });
    expect(s.transcript.map((e) => e.seq)).toEqual([1, 2, 3]);
  });
  it("orders entries by sequence and merges updates", () => {
    expect(mergeEntry([entry(2), entry(1)], entry(3)).map((e) => e.seq)).toEqual([1, 2, 3]);
    expect(mergeEntry([entry(1)], entry(1, "agent", { tts: "failed" }))[0].tts).toBe("failed");
  });
  it("shows errors as toasts without stacking identical ones", () => {
    const err = { type: "error" as const, code: "stt_failed", message: "Speech recognition failed.", recoverable: true };
    let s = reducer(initialState, { kind: "server", ev: err });
    s = reducer(s, { kind: "server", ev: err });
    expect(s.toasts).toHaveLength(1);
    expect(s.toasts[0].level).toBe("warn");
  });
  it("tracks thinking and clears it when the agent answers", () => {
    let s = reducer(initialState, { kind: "server", ev: { type: "agent_thinking" } });
    expect(s.thinking).toBe(true);
    s = reducer(s, { kind: "server", ev: { type: "transcript", entry: entry(2) } });
    expect(s.thinking).toBe(false);
  });
  it("moves through reconnecting and back, and reports a lost connection", () => {
    let s = reducer({ ...initialState, phase: "active" }, { kind: "socket", status: "reconnecting" });
    expect(s.phase).toBe("reconnecting");
    s = reducer(s, { kind: "socket", status: "open" });
    expect(s.phase).toBe("active");
    s = reducer(s, { kind: "socket", status: "closed" });
    expect(s.phase).toBe("ended");
    expect(s.toasts[0].text).toMatch(/lost/i);
  });
  it("shows the summary when the call ends and does not complain about a normal close afterwards", () => {
    const summary = { turns: 3 } as Summary;
    let s = reducer({ ...initialState, phase: "active", agentSpeaking: true }, { kind: "server", ev: { type: "call_ended", summary } });
    expect(s.phase).toBe("ended"); expect(s.summary).toBe(summary); expect(s.agentSpeaking).toBe(false);
    s = reducer(s, { kind: "socket", status: "closed" });
    expect(s.toasts).toHaveLength(0);
  });
  it("formats durations", () => { expect(formatDuration(65)).toBe("01:05"); expect(formatDuration(0)).toBe("00:00"); });
});
