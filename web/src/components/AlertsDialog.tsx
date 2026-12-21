import { useEffect, useState } from "react";
import { Pause, Pencil, Play, Plus, Trash2 } from "lucide-react";
import { del, get, post, put } from "../api";
import { useApp } from "../app-state";
import { Confirm, Modal, Spinner, fmtDate } from "./ui";

export interface Alert {
  id: string; chart_id: string; measure: "value" | "change"; operator: "above" | "below"; threshold: number;
  recipients: string[]; notify_recovery: boolean; enabled: boolean; description: string;
  state: "unknown" | "ok" | "triggered"; last_value: number | null; last_text: string | null;
  last_checked_at: string | null; last_notified_at: string | null; last_error: string | null;
}
/** What the KPI shows now, in the units people see (25 for 25%). */
interface Reading {
  label: string; period: string | null; value: number | null; value_text: string; change: number | null; change_text: string;
  unit: string; change_unit: string; can_change: boolean; compared_with: string | null;
}
interface AlertList { alerts: Alert[]; current: Reading | null; current_error: string | null; mail_configured: boolean; available: boolean }
interface Form { id?: string; measure: Alert["measure"]; operator: Alert["operator"]; threshold: string; recipients: string; notify_recovery: boolean; enabled: boolean }

function Status({ a }: Readonly<{ a: Alert }>) {
  if (!a.enabled) return <span className="badge badge-warning">Paused</span>;
  if (a.state === "triggered") return <span className="badge badge-danger">Alerting</span>;
  if (a.state === "ok") return <span className="badge badge-success">Watching</span>;
  if (a.last_error) return <span className="badge badge-warning" title="It tries again at the next check">Failed</span>;
  return <span className="muted">{a.last_checked_at ? a.last_text ?? "Checked" : "Not checked yet"}</span>;
}

function Now({ list }: Readonly<{ list: AlertList }>) {
  const now = list.current;
  if (!now) return list.current_error ? <p className="small" role="note" style={{ color: "var(--warning)", margin: 0 }}>{list.current_error}</p> : null;
  return (
    <p className="small" style={{ margin: 0 }}>
      <span className="muted">Now: </span><strong>{now.label} {now.value_text}</strong>{now.period && <span className="muted"> in {now.period}</span>}
      {now.change_text && <span className="muted"> · {now.change_text} vs {now.compared_with}</span>}
    </p>
  );
}

const validThreshold = (t: string): boolean => t.trim() !== "" && Number.isFinite(Number(t));

function AlertForm({ form, now, busy, saving, onChange, onSave, onCancel }: Readonly<{
  form: Form; now: Reading | null; busy: boolean; saving: boolean;
  onChange: (patch: Partial<Form>) => void; onSave: () => void; onCancel: () => void;
}>) {
  const unit = form.measure === "change" ? (now?.change_unit.trim() ?? "%") : (now?.unit ?? "");
  const thresholdOk = validThreshold(form.threshold);
  return (
    <div className="stack">
      <div className="row" style={{ flexWrap: "wrap", alignItems: "flex-end" }}>
        <label className="field" style={{ width: 170 }}>Alert when<select className="input" value={form.measure} onChange={(e) => onChange({ measure: e.target.value as Form["measure"] })}>
          <option value="value">its value</option>
          <option value="change" disabled={!now?.can_change}>its change{now?.can_change ? "" : " (needs Compare with)"}</option>
        </select></label>
        <label className="field" style={{ width: 130 }}>is<select className="input" value={form.operator} onChange={(e) => onChange({ operator: e.target.value as Form["operator"] })}>
          <option value="below">below</option><option value="above">above</option>
        </select></label>
        <label className="field" style={{ width: 170 }}>Threshold{unit && <span className="hint">in {unit === "pp" ? "percentage points" : unit}</span>}
          <input className="input" type="number" step="any" value={form.threshold} onChange={(e) => onChange({ threshold: e.target.value })} aria-invalid={form.threshold !== "" && !thresholdOk} />
        </label>
      </div>
      {form.measure === "change" && <p className="muted small" style={{ margin: 0 }}>The change from the period the KPI compares with{now?.compared_with ? ` (now ${now.compared_with})` : ""}, as the KPI shows it. Use a negative number for a fall: below −10 means “fell by more than 10{unit}”.</p>}
      <label className="field">Email<span className="hint">Addresses, one per line or separated by commas (up to 20).</span>
        <textarea className="input" rows={2} value={form.recipients} onChange={(e) => onChange({ recipients: e.target.value })} placeholder="ada@example.com" />
      </label>
      <label className="check"><input type="checkbox" checked={form.notify_recovery} onChange={(e) => onChange({ notify_recovery: e.target.checked })} /> Also email when it is back</label>
      <p className="muted small">Checked whenever the data changes, and at least hourly. An email goes out when the KPI crosses the threshold, not on every check. It runs with your access.</p>
      <div className="row">
        <button className="btn btn-primary" onClick={onSave} disabled={busy || !thresholdOk || !form.recipients.trim()} aria-busy={saving}>{form.id ? "Save" : "Set alert"}</button>
        <button className="btn" onClick={onCancel}>Cancel</button>
      </div>
    </div>
  );
}

function AlertRow({ a, busy, onToggle, onEdit, onDelete }: Readonly<{
  a: Alert; busy: boolean; onToggle: () => void; onEdit: () => void; onDelete: () => void;
}>) {
  const to = a.recipients.length === 1 ? a.recipients[0] : `${a.recipients.length} people`;
  return (
    <div className="card" style={{ padding: "10px 12px" }}>
      <div className="row-between" style={{ alignItems: "flex-start", gap: 12 }}>
        <div className="small stack" style={{ gap: 2, minWidth: 0 }}>
          <strong style={{ fontSize: 14 }}>{a.description}</strong>
          <span>Emails {to}{a.notify_recovery ? ", and again when it is back" : ""}</span>
          <span><Status a={a} />{a.last_text && a.enabled && a.state !== "unknown" && <span className="muted"> · {a.last_text}</span>}</span>
          {a.last_checked_at && <span className="muted">Checked {fmtDate(a.last_checked_at, true)}{a.last_notified_at && ` · last email ${fmtDate(a.last_notified_at, true)}`}</span>}
          {a.last_error && <span style={{ color: "var(--warning)" }} role="note">{a.last_error}</span>}
        </div>
        <div className="row" style={{ flexWrap: "nowrap", gap: 4 }}>
          <button className="btn btn-sm btn-ghost btn-icon" disabled={busy} onClick={onToggle} aria-label={a.enabled ? "Pause" : "Resume"} title={a.enabled ? "Pause" : "Resume"}>{a.enabled ? <Pause size={14} /> : <Play size={14} />}</button>
          <button className="btn btn-sm btn-ghost btn-icon" disabled={busy} onClick={onEdit} aria-label="Edit"><Pencil size={14} /></button>
          <button className="btn btn-sm btn-ghost btn-icon" disabled={busy} onClick={onDelete} aria-label="Delete"><Trash2 size={14} /></button>
        </div>
      </div>
    </div>
  );
}

export default function AlertsDialog({ chartId, name, onClose }: Readonly<{ chartId: string; name: string; onClose: () => void }>) {
  const { me, toast } = useApp();
  const [list, setList] = useState<AlertList | null>(null);
  const [form, setForm] = useState<Form | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [removing, setRemoving] = useState<Alert | null>(null);

  const load = () => get<AlertList>(`/api/v1/charts/${chartId}/alerts`).then(setList).catch((e) => toast((e as Error).message, "error"));
  useEffect(() => {
    void load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [chartId]);

  const now = list?.current ?? null;
  const fresh = (): Form => ({
    measure: "value", operator: "below", recipients: me?.user.email ?? "", notify_recovery: true, enabled: true,
    threshold: now?.value != null ? String(Math.round(now.value * 100) / 100) : "",
  });
  const edit = (a: Alert): Form => ({ ...a, threshold: String(a.threshold), recipients: a.recipients.join("\n") });
  const body = (f: Form, enabled = f.enabled) => ({
    measure: f.measure, operator: f.operator, threshold: Number(f.threshold),
    recipients: f.recipients.split(/[\s,;]+/).filter(Boolean), notify_recovery: f.notify_recovery, enabled,
  });

  const run = async (key: string, action: () => Promise<void>) => {
    if (busy) return;
    setBusy(key);
    try {
      await action();
    } catch (e) {
      toast((e as Error).message, "error");
    } finally {
      setBusy(null);
    }
  };
  const save = () => run("save", async () => {
    if (!form) return;
    if (form.id) await put(`/api/v1/alerts/${form.id}`, body(form));
    else await post(`/api/v1/charts/${chartId}/alerts`, body(form));
    toast(form.id ? "Alert saved" : "Alert set");
    setForm(null);
    await load();
  });
  const toggle = (a: Alert) => run(a.id, async () => {
    await put(`/api/v1/alerts/${a.id}`, body(edit(a), !a.enabled));
    toast(a.enabled ? "Alert paused" : "Alert resumed");
    await load();
  });

  const set = (patch: Partial<Form>) => setForm((f) => (f ? { ...f, ...patch } : f));

  return (
    <Modal title={`Alerts on “${name}”`} onClose={onClose} wide>
      {list === null ? <Spinner /> : (
        <div className="stack">
          <Now list={list} />
          {form ? (
            <AlertForm form={form} now={now} busy={busy !== null} saving={busy === "save"} onChange={set} onSave={save} onCancel={() => setForm(null)} />
          ) : (
            <>
              {!list.available && <div className="alert alert-info">Data alerts are part of the Pro and Business plans (Settings → Plan &amp; billing).</div>}
              {list.available && !list.mail_configured && <div className="alert alert-warning">Mail is not set up yet, so alerts cannot be sent. The instance owner sets it up under Settings → Email.</div>}
              {list.alerts.length === 0 ? (
                <p className="muted small">Get an email when this KPI goes above or below a number, for example when revenue falls under target.</p>
              ) : list.alerts.map((a) => (
                <AlertRow key={a.id} a={a} busy={busy !== null} onToggle={() => toggle(a)} onEdit={() => setForm(edit(a))} onDelete={() => setRemoving(a)} />
              ))}
              <div><button className="btn btn-primary" disabled={!list.available} onClick={() => setForm(fresh())}><Plus size={16} /> New alert</button></div>
            </>
          )}
        </div>
      )}
      {removing && <Confirm title="Delete alert?" message={<>Stop watching <strong>{removing.description}</strong> and delete the alert?</>} onClose={() => setRemoving(null)}
        onConfirm={async () => { try { await del(`/api/v1/alerts/${removing.id}`); toast("Alert deleted"); await load(); } catch (e) { toast((e as Error).message, "error"); } }} />}
    </Modal>
  );
}
