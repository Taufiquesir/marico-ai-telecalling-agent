import type { Toast } from "../state/callReducer";
import { formatDuration } from "../state/callReducer";
import type { Summary } from "../types";

export function Toasts({ toasts, onDismiss }: { toasts: Toast[]; onDismiss: (id: number) => void }) {
  return (
    <div className="toasts" role="alert" aria-live="assertive">
      {toasts.map((t) => (
        <div key={t.id} className={`toast ${t.level}`}>
          <span>{t.text}</span><button onClick={() => onDismiss(t.id)} aria-label="Dismiss">×</button>
        </div>
      ))}
    </div>
  );
}

export function SummaryDialog({ summary, onClose }: { summary: Summary; onClose: () => void }) {
  const order = summary.order as { order_id?: string; order_value_inr?: number; total_units?: number } | null;
  const ops = summary.operations;
  return (
    <div className="overlay" role="dialog" aria-modal="true" aria-label="Call summary">
      <div className="dialog">
        <h2>Call completed</h2>
        <dl className="facts">
          <dt>Retailer</dt><dd className="mono">{summary.retailer_id}</dd>
          <dt>Duration</dt><dd>{formatDuration(summary.duration_seconds)}</dd>
          <dt>Retailer turns</dt><dd>{summary.turns}</dd>
          <dt>Final state</dt><dd>{summary.state}</dd>
          <dt>Ended because</dt><dd>{summary.ended_reason ?? "—"}</dd>
          <dt>Order</dt><dd>{order?.order_id ? `${order.order_id} · ${order.total_units} units · ₹${order.order_value_inr}` : "No order placed"}</dd>
          <dt>Callbacks / complaints / escalations</dt><dd>{ops.callbacks.length} / {ops.complaints.length} / {ops.escalations.length}</dd>
          <dt>Outcome saved</dt><dd>{summary.persisted ? "Yes" : "Not saved"}</dd>
        </dl>
        <button className="btn primary" onClick={onClose}>Close</button>
      </div>
    </div>
  );
}
