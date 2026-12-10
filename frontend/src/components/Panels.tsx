import { useEffect, useRef, useState } from "react";
import { formatDuration } from "../state/callReducer";
import type { CallState } from "../state/callReducer";
import type { Cart, Operations, OpsRecord, Retailer, ToolEntry, TranscriptEntry } from "../types";
import type { MicStatus } from "../useCall";

export function RetailerPicker(props: {
  retailers: Retailer[]; selected: string; onSelect: (id: string) => void; disabled: boolean;
}) {
  const [q, setQ] = useState("");
  const list = props.retailers.filter((r) => `${r.retailer_id} ${r.name} ${r.preferred_language} ${r.city}`.toLowerCase().includes(q.toLowerCase()));
  const sel = props.retailers.find((r) => r.retailer_id === props.selected);
  return (
    <section className="card">
      <h2>Retailer</h2>
      <input className="input" placeholder="Search id, name, language, city" value={q} onChange={(e) => setQ(e.target.value)} disabled={props.disabled} />
      <div className="picker" role="listbox" aria-label="Retailers">
        {list.slice(0, 60).map((r) => (
          <button key={r.retailer_id} role="option" aria-selected={r.retailer_id === props.selected} disabled={props.disabled}
            className={"row" + (r.retailer_id === props.selected ? " selected" : "")} onClick={() => props.onSelect(r.retailer_id)}>
            <span className="mono">{r.retailer_id}</span><span className="grow">{r.name}</span>
            <span className="tag">{r.preferred_language}</span>{r.do_not_call && <span className="tag danger">DNC</span>}
          </button>
        ))}
        {list.length === 0 && <p className="muted">No retailer matches.</p>}
      </div>
      {sel && (
        <dl className="facts">
          <dt>Retailer ID</dt><dd className="mono">{sel.retailer_id}</dd>
          <dt>Name</dt><dd>{sel.name}</dd>
          <dt>Preferred language</dt><dd>{sel.preferred_language}</dd>
          <dt>Distributor</dt><dd className="mono">{sel.distributor_id}</dd>
          <dt>Location</dt><dd>{sel.city}, {sel.state}</dd>
          <dt>Do Not Call</dt><dd>{sel.do_not_call ? <span className="tag danger">Yes — calls blocked</span> : "No"}</dd>
        </dl>
      )}
    </section>
  );
}

const PHASE_LABEL: Record<CallState["phase"], string> = {
  idle: "Idle", ringing: "Ringing…", connecting: "Connecting…", active: "Live", reconnecting: "Reconnecting…", ended: "Ended",
};

export function CallControls(props: {
  state: CallState; mic: MicStatus; heard?: string; inputMode: string; startedAt: number | null; wantVoice: boolean; setWantVoice: (v: boolean) => void;
  bargeIn: boolean; setBargeIn: (v: boolean) => void; canStart: boolean; onStart: () => void; onEnd: () => void; onInterrupt: () => void;
}) {
  const { state } = props;
  const [now, setNow] = useState(Date.now());
  useEffect(() => { const t = setInterval(() => setNow(Date.now()), 500); return () => clearInterval(t); }, []);
  const live = state.phase === "active" || state.phase === "reconnecting" || state.phase === "connecting";
  const seconds = props.startedAt && state.phase !== "idle" && state.phase !== "ringing" ? (now - props.startedAt) / 1000 : 0;
  const cap = state.call;
  return (
    <section className="card">
      <h2>Call</h2>
      <div className="callhead">
        <span className={`status ${state.phase}`}>{PHASE_LABEL[state.phase]}</span>
        <span className="timer mono" aria-label="Call duration">{formatDuration(seconds)}</span>
      </div>
      <div className="indicators">
        <span className={`ind ${props.mic === "listening" ? "on" : props.mic === "denied" || props.mic === "unavailable" ? "bad" : ""}`}>
          Mic: {props.mic}
        </span>
        <span className={`ind ${state.retailerSpeaking ? "on" : ""}`}>Retailer speaking</span>
        <span className={`ind ${state.agentSpeaking ? "on" : ""}`}>Agent speaking</span>
        <span className={`ind ${state.thinking ? "on" : ""}`}>Agent thinking</span>
      </div>
      {props.mic === "listening" && props.inputMode !== "text" && <p className="hint" role="status">{props.heard ? `Hearing: ${props.heard}` : "Listening... just speak, no typing needed."}</p>}
      {props.mic === "listening" && <div className="meter" aria-hidden><div style={{ width: `${Math.min(100, state.micLevel * 600)}%` }} /></div>}
      {!live && state.phase !== "ringing" && (
        <>
          <label className="check"><input type="checkbox" checked={props.wantVoice} onChange={(e) => props.setWantVoice(e.target.checked)} /> Use microphone (voice mode)</label>
          <button className="btn primary" disabled={!props.canStart} onClick={props.onStart}>Start call</button>
        </>
      )}
      {(live || state.phase === "ringing") && (
        <div className="btnrow">
          <button className="btn danger" onClick={props.onEnd} disabled={state.phase === "ringing"}>End call</button>
          <button className="btn" onClick={props.onInterrupt} disabled={!state.agentSpeaking}>Interrupt agent</button>
        </div>
      )}
      <label className="check"><input type="checkbox" checked={props.bargeIn} onChange={(e) => props.setBargeIn(e.target.checked)} /> Voice barge-in (use headphones; speakers echo)</label>
      {cap && (
        <dl className="facts small">
          <dt>Input</dt><dd>{props.inputMode}</dd>
          <dt>STT</dt><dd>{cap.stt.provider} · confidence {cap.stt.supports_confidence ? "reported" : "not reported"}</dd>
          <dt>TTS</dt><dd>{cap.tts.provider}</dd>
          <dt>Language</dt><dd>{cap.language_name} ({cap.speech_lang}) · voice {cap.voice_tier === "initial" ? "in initial scope" : "unverified"}</dd>
        </dl>
      )}
      {cap?.note && <p className="warn">{cap.note}</p>}
    </section>
  );
}

function ConfidenceTag({ e }: { e: TranscriptEntry }) {
  if (e.speaker !== "retailer") return null;
  if (e.rejected) return <span className="tag warn">low confidence — asked to repeat</span>;
  if (e.source === "typed") return <span className="tag">typed</span>;
  return <span className="tag">{e.confidence != null ? `confidence ${(e.confidence * 100).toFixed(0)}%` : "confidence n/a"}</span>;
}

export function Transcript({ entries, thinking }: { entries: TranscriptEntry[]; thinking: boolean }) {
  const end = useRef<HTMLDivElement>(null);
  useEffect(() => { end.current?.scrollIntoView?.({ block: "end" }); }, [entries.length, thinking]);
  return (
    <div className="transcript" role="log" aria-live="polite" aria-label="Live transcript">
      {entries.length === 0 && <p className="muted">The conversation will appear here.</p>}
      {entries.map((e) => (
        <div key={e.seq} className={`msg ${e.speaker}`}>
          <div className="meta"><strong>{e.speaker === "agent" ? "AI Agent" : "Retailer"}</strong><time>{e.ts.slice(11, 19)}</time>
            <ConfidenceTag e={e} />{e.system && <span className="tag">repeat request</span>}{e.tts === "failed" && <span className="tag warn">voice failed</span>}</div>
          <p>{e.text}</p>
        </div>
      ))}
      {thinking && <div className="msg agent thinking"><p>…</p></div>}
      <div ref={end} />
    </div>
  );
}

export function TextInput({ disabled, onSend }: { disabled: boolean; onSend: (t: string) => void }) {
  const [v, setV] = useState("");
  return (
    <form className="textrow" onSubmit={(e) => { e.preventDefault(); if (v.trim()) { onSend(v); setV(""); } }}>
      <input className="input grow" value={v} disabled={disabled} maxLength={600} placeholder={disabled ? "Start a call to chat" : "Type as the retailer (text mode)…"}
        onChange={(e) => setV(e.target.value)} aria-label="Type a message" />
      <button className="btn primary" disabled={disabled || !v.trim()}>Send</button>
    </form>
  );
}

const inr = (n: number) => `₹${n.toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;

export function CartPanel({ cart, confirmed }: { cart: Cart | undefined; confirmed: boolean }) {
  const lines = cart?.lines ?? [];
  return (
    <section className="card">
      <h2>Order cart {confirmed && <span className="tag ok">CONFIRMED</span>}</h2>
      {lines.length === 0 ? <p className="muted">No items yet.</p> : (
        <div className="scroll"><table>
          <thead><tr><th>Product</th><th>SKU</th><th>Pack</th><th className="num">Qty</th><th className="num">Price</th><th className="num">Total</th><th>Stock</th></tr></thead>
          <tbody>{lines.map((l) => (
            <tr key={l.sku_id}><td>{l.product_name}</td><td className="mono">{l.sku_id}</td><td>{l.pack_size}</td>
              <td className="num">{l.quantity_units}</td><td className="num">{inr(l.unit_price_inr)}</td><td className="num">{inr(l.line_value_inr)}</td>
              <td>{l.stock_ok ? <span className="tag ok">{l.available_units} avail.</span> : <span className="tag danger">only {l.available_units}</span>}</td></tr>))}
          </tbody>
          <tfoot><tr><td colSpan={3}>Order total</td><td className="num">{cart?.total_units}</td><td /><td className="num">{inr(cart?.order_value_inr ?? 0)}</td><td /></tr></tfoot>
        </table></div>
      )}
      <p className="muted small">Prices are distributor billing prices. Stock is re-checked when the order is confirmed.</p>
    </section>
  );
}

function RecordTable({ title, rows }: { title: string; rows: OpsRecord[] }) {
  return (
    <div>
      <h3>{title} <span className="tag">{rows.length}</span></h3>
      {rows.length === 0 ? <p className="muted small">None</p> : (
        <ul className="records">{rows.map((r, i) => <li key={i}><code>{JSON.stringify(r)}</code></li>)}</ul>
      )}
    </div>
  );
}

export function OperationsPanel(props: { state: string | undefined; tools: ToolEntry[]; ops: Operations | undefined; order: Record<string, unknown> | null | undefined }) {
  return (
    <section className="card">
      <h2>Operations</h2>
      <p>Conversation state: <span className="tag state">{props.state ?? "—"}</span></p>
      <h3>Tool execution log</h3>
      {props.tools.length === 0 ? <p className="muted small">No tools used yet.</p> : (
        <div className="scroll short"><table>
          <thead><tr><th>Time</th><th>Tool</th><th>Result</th><th>Args</th></tr></thead>
          <tbody>{[...props.tools].reverse().map((t, i) => (
            <tr key={i}><td className="mono">{t.ts.slice(11, 19)}</td><td className="mono">{t.tool}</td>
              <td><span className={`tag ${t.ok ? "ok" : "danger"}`}>{t.code}</span></td><td className="mono small">{JSON.stringify(t.args)}</td></tr>))}
          </tbody>
        </table></div>
      )}
      <RecordTable title="Callbacks" rows={props.ops?.callbacks ?? []} />
      <RecordTable title="Complaints" rows={props.ops?.complaints ?? []} />
      <RecordTable title="Escalations" rows={props.ops?.escalations ?? []} />
      <h3>Final order JSON</h3>
      {props.order ? <pre className="json">{JSON.stringify(props.order, null, 2)}</pre> : <p className="muted small">No confirmed order. Orders are created only after an explicit confirmation.</p>}
    </section>
  );
}
