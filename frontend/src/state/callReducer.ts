import type { ServerEvent, Snapshot, StartResponse, Summary, TranscriptEntry } from "../types";

export type Phase = "idle" | "ringing" | "connecting" | "active" | "reconnecting" | "ended";
export interface Toast { id: number; level: "error" | "warn" | "info"; text: string }

export interface CallState {
  phase: Phase;
  call: StartResponse | null;
  transcript: TranscriptEntry[];
  snapshot: Snapshot | null;
  thinking: boolean;
  agentSpeaking: boolean;
  retailerSpeaking: boolean;
  micLevel: number;
  toasts: Toast[];
  summary: Summary | null;
  nextToast: number;
}

export const initialState: CallState = {
  phase: "idle", call: null, transcript: [], snapshot: null, thinking: false, agentSpeaking: false,
  retailerSpeaking: false, micLevel: 0, toasts: [], summary: null, nextToast: 1,
};

export type Action =
  | { kind: "server"; ev: ServerEvent }
  | { kind: "ringing" }
  | { kind: "started"; call: StartResponse }
  | { kind: "socket"; status: "connecting" | "open" | "reconnecting" | "closed" }
  | { kind: "agentSpeaking"; on: boolean }
  | { kind: "retailerSpeaking"; on: boolean }
  | { kind: "level"; rms: number }
  | { kind: "toast"; level: Toast["level"]; text: string }
  | { kind: "dismissToast"; id: number }
  | { kind: "reset" };

function addToast(s: CallState, level: Toast["level"], text: string): CallState {
  if (s.toasts.some((t) => t.text === text)) return s;                     // no stacking of identical errors
  return { ...s, toasts: [...s.toasts.slice(-3), { id: s.nextToast, level, text }], nextToast: s.nextToast + 1 };
}

/** Transcript entries are keyed by server sequence number, so replays after a reconnect never duplicate. */
export function mergeEntry(list: TranscriptEntry[], entry: TranscriptEntry): TranscriptEntry[] {
  const i = list.findIndex((e) => e.seq === entry.seq);
  if (i === -1) return [...list, entry].sort((a, b) => a.seq - b.seq);
  const next = list.slice();
  next[i] = { ...next[i], ...entry };
  return next;
}

export function reducer(s: CallState, a: Action): CallState {
  switch (a.kind) {
    case "reset": return initialState;
    case "ringing": return { ...initialState, phase: "ringing" };
    case "started": return { ...s, phase: "connecting", call: a.call, transcript: [], summary: null };
    case "socket":
      if (a.status === "open") return s.phase === "reconnecting" ? { ...s, phase: "active" } : s;
      if (a.status === "reconnecting" && s.phase !== "ended") return { ...s, phase: "reconnecting" };
      if (a.status === "closed" && s.phase !== "ended" && s.phase !== "idle")
        return addToast({ ...s, phase: "ended" }, "error", "Connection to the call was lost.");
      return s;
    case "agentSpeaking": return { ...s, agentSpeaking: a.on };
    case "retailerSpeaking": return { ...s, retailerSpeaking: a.on };
    case "level": return { ...s, micLevel: a.rms };
    case "toast": return addToast(s, a.level, a.text);
    case "dismissToast": return { ...s, toasts: s.toasts.filter((t) => t.id !== a.id) };
    case "server": return onServer(s, a.ev);
  }
}

function onServer(s: CallState, ev: ServerEvent): CallState {
  switch (ev.type) {
    case "ready": return { ...s, phase: "active", transcript: ev.transcript, snapshot: ev.snapshot, thinking: false };
    case "transcript": return { ...s, transcript: mergeEntry(s.transcript, ev.entry), thinking: ev.entry.speaker === "agent" ? false : s.thinking };
    case "agent_thinking": return { ...s, thinking: true };
    case "snapshot": return { ...s, snapshot: ev.snapshot, thinking: false };
    case "error": return addToast({ ...s, thinking: false }, ev.recoverable ? "warn" : "error", ev.message);
    case "hint": return addToast(s, "info", ev.message);
    case "no_speech": return addToast(s, "info", "No speech detected.");
    case "call_ended": return { ...s, phase: "ended", summary: ev.summary, thinking: false, agentSpeaking: false, retailerSpeaking: false };
    case "audio_dropped": return { ...s, agentSpeaking: false };
    default: return s;
  }
}

export function formatDuration(totalSeconds: number): string {
  const m = Math.floor(totalSeconds / 60), sec = Math.floor(totalSeconds % 60);
  return `${String(m).padStart(2, "0")}:${String(sec).padStart(2, "0")}`;
}
