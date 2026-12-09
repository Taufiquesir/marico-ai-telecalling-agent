export interface Retailer {
  retailer_id: string; name: string; city: string; state: string; preferred_language: string;
  distributor_id: string; outlet_type: string; do_not_call: boolean;
}
export interface Capabilities {
  voice_tier: "initial" | "unverified"; speech_lang: string; note: string | null;
  stt: { provider: string; server_side: boolean; supports_confidence: boolean };
  tts: { provider: string; server_side: boolean };
}
export interface StartResponse extends Capabilities {
  call_id: string; db_call_id: number; retailer_id: string; mode: "voice" | "text"; language: string;
  language_name: string; greeting: string; state: string; started_at: string;
}
export interface TranscriptEntry {
  seq: number; speaker: "agent" | "retailer"; text: string; ts: string; confidence?: number | null;
  source?: string; language?: string; id?: string | null; system?: boolean; degraded?: boolean;
  rejected?: string; tts?: "browser" | "server_audio" | "failed" | "none" | "interrupted"; speech_lang?: string;
}
export interface CartLine {
  sku_id: string; product_name: string; pack_size: string; quantity_units: number; unit_price_inr: number;
  line_value_inr: number; available_units: number; stock_ok: boolean; stock_status_label?: string | null;
}
export interface Cart { cart_id: number | null; status: string | null; lines: CartLine[]; total_units: number; order_value_inr: number }
export interface ToolEntry { ts: string; tool: string; args: unknown; state: string; ok: boolean; code: string }
export interface OpsRecord { [k: string]: unknown }
export interface Operations { callbacks: OpsRecord[]; complaints: OpsRecord[]; escalations: OpsRecord[] }
export interface Status {
  call_id: string; retailer_id: string; mode: string; state: string; language: string; identity_verified: boolean;
  connected: boolean; ended: boolean; ended_reason: string | null; order_id: string | null; degraded: boolean;
  started_at: string; ended_at: string | null; duration_seconds: number;
}
export interface Snapshot { status: Status; cart: Cart; tools: ToolEntry[]; operations: Operations; order: Record<string, unknown> | null; capabilities: Capabilities }
export interface Summary extends Status { turns: number; order: Record<string, unknown> | null; operations: Operations; persisted: boolean }

export type ServerEvent =
  | { type: "ready"; resync: boolean; transcript: TranscriptEntry[]; snapshot: Snapshot }
  | { type: "transcript"; entry: TranscriptEntry }
  | { type: "agent_thinking" }
  | { type: "agent_audio"; seq: number; mime: string; audio_b64: string }
  | { type: "audio_dropped"; seq: number; reason: string }
  | { type: "snapshot"; snapshot: Snapshot }
  | { type: "error"; code: string; message: string; recoverable: boolean; kind?: string }
  | { type: "hint"; code: string; message: string }
  | { type: "no_speech"; message: string }
  | { type: "duplicate_ignored"; id: string | null; reason?: string }
  | { type: "call_ended"; summary: Summary }
  | { type: "pong" };
