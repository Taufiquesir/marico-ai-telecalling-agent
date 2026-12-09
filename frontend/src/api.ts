import type { Retailer, StartResponse, Status, TranscriptEntry } from "./types";

export class ApiError extends Error {
  constructor(public code: string, message: string, public status: number) { super(message); }
}

async function call<T>(path: string, init?: RequestInit): Promise<T> {
  let res: Response;
  try {
    res = await fetch(path, { headers: { "content-type": "application/json" }, ...init });
  } catch {
    throw new ApiError("network", "Cannot reach the server. Is the API running on port 8000?", 0);
  }
  const body = await res.json().catch(() => ({}));
  if (!res.ok) {
    const err = (body as { error?: { code: string; message: string }; detail?: unknown }).error;
    throw new ApiError(err?.code ?? "http_" + res.status, err?.message ?? `Request failed (${res.status})`, res.status);
  }
  return body as T;
}

export const api = {
  retailers: () => call<Retailer[]>("/retailers"),
  health: () => call<{ ok: boolean; llm_configured: boolean; stt: { provider: string }; tts: { provider: string } }>("/health"),
  start: (retailer_id: string, mode: "voice" | "text") =>
    call<StartResponse>("/calls/start", { method: "POST", body: JSON.stringify({ retailer_id, mode }) }),
  end: (call_id: string) => call<Status>("/calls/end", { method: "POST", body: JSON.stringify({ call_id, outcome: "OTHER" }) }),
  order: (call_id: string) => call<Record<string, unknown>>(`/calls/${call_id}/order`),
  transcript: (call_id: string) => call<{ transcript: TranscriptEntry[] }>(`/calls/${call_id}/transcript`),
};

export const streamUrl = (callId: string): string => {
  const proto = location.protocol === "https:" ? "wss" : "ws";
  return `${proto}://${location.host}/calls/${callId}/stream`;
};
