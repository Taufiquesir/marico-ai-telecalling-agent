import { useEffect, useState } from "react";
import { api } from "./api";
import { CallControls, CartPanel, OperationsPanel, RetailerPicker, TextInput, Transcript } from "./components/Panels";
import { SummaryDialog, Toasts } from "./components/Overlays";
import { useCall } from "./useCall";
import type { Retailer } from "./types";

export default function App() {
  const call = useCall();
  const { state } = call;
  const [retailers, setRetailers] = useState<Retailer[]>([]);
  const [selected, setSelected] = useState("R002");
  const [wantVoice, setWantVoice] = useState(true);
  const [health, setHealth] = useState<{ llm_configured: boolean } | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);

  useEffect(() => {
    api.retailers().then(setRetailers).catch((e: Error) => setLoadError(e.message));
    api.health().then(setHealth).catch(() => undefined);
  }, []);

  const sel = retailers.find((r) => r.retailer_id === selected);
  const inCall = ["ringing", "connecting", "active", "reconnecting"].includes(state.phase);
  const live = state.phase === "active" || state.phase === "reconnecting";
  const snap = state.snapshot;

  return (
    <div className="app">
      <header className="top">
        <div><h1>Marico AI Telecalling Console</h1><p className="muted">Simulated browser calls · no real telephony</p></div>
        <span className="tag">{state.call ? `Call ${state.call.call_id.slice(0, 8)}` : "No active call"}</span>
      </header>
      {loadError && <p className="banner error">{loadError}</p>}
      {health && !health.llm_configured && <p className="banner error">The language model is not configured on the server (set the provider's API key, and MARICO_LLM_MODEL for non-Anthropic providers): calls cannot start.</p>}
      <main className="grid">
        <div className="col">
          <RetailerPicker retailers={retailers} selected={selected} onSelect={setSelected} disabled={inCall} />
          <CallControls state={state} mic={call.mic} heard={call.heard} inputMode={call.inputMode} startedAt={call.startedAt} wantVoice={wantVoice} setWantVoice={setWantVoice}
            bargeIn={call.bargeInEnabled} setBargeIn={call.setBargeInEnabled} canStart={Boolean(sel && !sel.do_not_call)}
            onStart={() => void call.start(selected, wantVoice)} onEnd={() => void call.end()} onInterrupt={call.interrupt} />
        </div>
        <div className="col wide">
          <section className="card tall">
            <h2>Live transcript</h2>
            <Transcript entries={state.transcript} thinking={state.thinking} />
            <TextInput disabled={!live} onSend={(t) => call.sendText(t)} />
          </section>
        </div>
        <div className="col">
          <CartPanel cart={snap?.cart} confirmed={Boolean(snap?.order)} />
          <OperationsPanel state={snap?.status.state} tools={snap?.tools ?? []} ops={snap?.operations} order={snap?.order} />
        </div>
      </main>
      <Toasts toasts={state.toasts} onDismiss={call.dismissToast} />
      {state.summary && <SummaryDialog summary={state.summary} onClose={call.reset} />}
    </div>
  );
}
