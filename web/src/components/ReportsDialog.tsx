import { useEffect, useState } from "react";
import { Mail, Pause, Pencil, Play, Plus, Send, Trash2 } from "lucide-react";
import { del, get, post, put, type DashboardFilter } from "../api";
import { useApp } from "../app-state";
import { presetLabel } from "./DashboardFilters";
import { Confirm, Modal, Spinner, fmtDate } from "./ui";

export interface Report {
  id: string; dashboard_id: string; subject: string; recipients: string[];
  frequency: "daily" | "weekly" | "monthly"; weekday: number | null; day: number | null; hour: number; timezone: string;
  params: [string, string][]; attach_workbook: boolean; enabled: boolean; schedule: string; owner: string | null;
  next_run_at: string | null; last_run_at: string | null; last_status: "sent" | "partial" | "failed" | null; last_error: string | null;
}
interface ReportList { reports: Report[]; mail_configured: boolean; available: boolean }
type Form = Omit<Report, "id" | "dashboard_id" | "schedule" | "owner" | "next_run_at" | "last_run_at" | "last_status" | "last_error" | "recipients"> & { id?: string; recipients: string };

const WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];
const FILTER_KEY = /^f[vftr]\d+$/;

function zones(): string[] {
  const intl = Intl as unknown as { supportedValuesOf?: (k: string) => string[] };
  const all = intl.supportedValuesOf?.("timeZone") ?? [];
  return all.includes("UTC") ? all : ["UTC", ...all];
}

const localZone = (): string => Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";

/** The dashboard filters a report's saved parameters select, in words. */
export function describeParams(params: [string, string][], filters: DashboardFilter[]): string[] {
  const by = new Map<number, { values: string[]; from?: string; to?: string; period?: string }>();
  for (const [k, v] of params) {
    const i = Number(k.slice(2));
    const e = by.get(i) ?? { values: [] };
    if (k.startsWith("fv")) e.values.push(v);
    else if (k.startsWith("ff")) e.from = v;
    else if (k.startsWith("ft")) e.to = v;
    else e.period = v;
    by.set(i, e);
  }
  const out: string[] = [];
  [...by.entries()].sort(([a], [b]) => a - b).forEach(([i, e]) => {
    const f = filters[i];
    if (!f) return;
    const label = f.label || f.field;
    if (e.values.length) out.push(`${label}: ${e.values.join(", ")}`);
    else if (e.period && e.period !== "custom") out.push(`${label}: ${presetLabel(e.period)}`);
    else if (e.from || e.to) out.push(`${label}: ${e.from ?? "…"} to ${e.to ?? "…"}`);
  });
  return out;
}

function currentParams(params: URLSearchParams): [string, string][] {
  const out: [string, string][] = [];
  params.forEach((v, k) => { if (FILTER_KEY.test(k)) out.push([k, v]); });
  return out;
}

function StatusLine({ r }: Readonly<{ r: Report }>) {
  if (!r.enabled) return <span className="badge badge-warning">Paused</span>;
  if (!r.last_status) return <span className="muted">Not sent yet</span>;
  const cls = r.last_status === "sent" ? "badge-success" : r.last_status === "partial" ? "badge-warning" : "badge-danger";
  const word = r.last_status === "sent" ? "Sent" : r.last_status === "partial" ? "Partly sent" : "Failed";
  return <span><span className={`badge ${cls}`}>{word}</span> {fmtDate(r.last_run_at, true)}</span>;
}

export default function ReportsDialog({ dashboardId, name, filters, params, onClose }: Readonly<{
  dashboardId: string; name: string; filters: DashboardFilter[]; params: URLSearchParams; onClose: () => void;
}>) {
  const { toast } = useApp();
  const [list, setList] = useState<ReportList | null>(null);
  const [form, setForm] = useState<Form | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [removing, setRemoving] = useState<Report | null>(null);
  const [sending, setSending] = useState<Report | null>(null);

  const load = () => get<ReportList>(`/api/v1/dashboards/${dashboardId}/reports`).then(setList).catch((e) => toast((e as Error).message, "error"));
  useEffect(() => {
    void load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [dashboardId]);

  const fresh = (): Form => ({
    subject: name, recipients: "", frequency: "weekly", weekday: 0, day: 1, hour: 8, timezone: localZone(),
    params: currentParams(params), attach_workbook: true, enabled: true,
  });
  const edit = (r: Report): Form => ({ ...r, recipients: r.recipients.join("\n") });
  const body = (f: Form, enabled = f.enabled) => ({
    subject: f.subject, recipients: f.recipients.split(/[\s,;]+/).filter(Boolean), frequency: f.frequency,
    weekday: f.frequency === "weekly" ? f.weekday : null, day: f.frequency === "monthly" ? f.day : null,
    hour: f.hour, timezone: f.timezone, params: f.params, attach_workbook: f.attach_workbook, enabled,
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
    if (form.id) await put(`/api/v1/reports/${form.id}`, body(form));
    else await post(`/api/v1/dashboards/${dashboardId}/reports`, body(form));
    toast(form.id ? "Report saved" : "Report scheduled");
    setForm(null);
    await load();
  });
  const toggle = (r: Report) => run(r.id, async () => {
    await put(`/api/v1/reports/${r.id}`, body(edit(r), !r.enabled));
    toast(r.enabled ? "Report paused" : "Report resumed");
    await load();
  });
  const preview = (r: Report) => run(r.id, async () => {
    await post(`/api/v1/reports/${r.id}/send`, { only_me: true });
    toast("Preview sent to you");
  });
  const sendAll = async (r: Report) => {
    const out = await post<{ status: string; sent: number; to: number; error: string | null }>(`/api/v1/reports/${r.id}/send`, { only_me: false });
    toast(out.status === "sent" ? `Sent to ${out.sent} ${out.sent === 1 ? "person" : "people"}` : `Sent to ${out.sent} of ${out.to}. ${out.error ?? ""}`, out.status === "sent" ? "info" : "error");
    await load();
  };

  const set = (patch: Partial<Form>) => setForm((f) => (f ? { ...f, ...patch } : f));
  const shown = currentParams(params);

  return (
    <Modal title={`Email “${name}”`} onClose={onClose} wide>
      {list === null ? <Spinner /> : form ? (
        <div className="stack">
          <label className="field">Subject<input className="input" value={form.subject} maxLength={200} onChange={(e) => set({ subject: e.target.value })} /></label>
          <label className="field">Recipients<span className="hint">Email addresses, one per line or separated by commas (up to 20). Each person gets their own copy.</span>
            <textarea className="input" rows={3} value={form.recipients} onChange={(e) => set({ recipients: e.target.value })} placeholder="ada@example.com" />
          </label>
          <div className="row" style={{ flexWrap: "wrap" }}>
            <label className="field" style={{ width: 130 }}>Every
              <select className="input" value={form.frequency} onChange={(e) => set({ frequency: e.target.value as Form["frequency"] })}>
                <option value="daily">Day</option><option value="weekly">Week</option><option value="monthly">Month</option>
              </select>
            </label>
            {form.frequency === "weekly" && (
              <label className="field" style={{ width: 150 }}>On
                <select className="input" value={form.weekday ?? 0} onChange={(e) => set({ weekday: Number(e.target.value) })}>
                  {WEEKDAYS.map((d, i) => <option key={d} value={i}>{d}</option>)}
                </select>
              </label>
            )}
            {form.frequency === "monthly" && (
              <label className="field" style={{ width: 110 }}>On day
                <select className="input" value={form.day ?? 1} onChange={(e) => set({ day: Number(e.target.value) })}>
                  {Array.from({ length: 28 }, (_, i) => i + 1).map((d) => <option key={d} value={d}>{d}</option>)}
                </select>
              </label>
            )}
            <label className="field" style={{ width: 100 }}>At
              <select className="input" value={form.hour} onChange={(e) => set({ hour: Number(e.target.value) })}>
                {Array.from({ length: 24 }, (_, h) => <option key={h} value={h}>{String(h).padStart(2, "0")}:00</option>)}
              </select>
            </label>
            <label className="field grow" style={{ minWidth: 200 }}>Time zone
              <select className="input" value={form.timezone} onChange={(e) => set({ timezone: e.target.value })}>
                {zones().map((z) => <option key={z} value={z}>{z.replace(/_/g, " ")}</option>)}
              </select>
            </label>
          </div>
          <div className="stack" style={{ gap: 6, fontWeight: 550, fontSize: 13 }}>Filters
            <span className="muted" style={{ fontWeight: 400, fontSize: 12 }}>{form.params.length ? describeParams(form.params, filters).join(" · ") || "Saved filters no longer on the dashboard" : "None: everything, or each date filter's default period"}</span>
            <div className="row">
              <button type="button" className="btn btn-sm" disabled={shown.length === 0} onClick={() => set({ params: shown })} title={shown.length ? describeParams(shown, filters).join(" · ") : "No filters are chosen on the dashboard"}>Use the filters shown now</button>
              {form.params.length > 0 && <button type="button" className="btn btn-sm btn-ghost" onClick={() => set({ params: [] })}>No filters</button>}
            </div>
          </div>
          <label className="check"><input type="checkbox" checked={form.attach_workbook} onChange={(e) => set({ attach_workbook: e.target.checked })} /> Attach all the data as an Excel workbook</label>
          <p className="muted small">The email shows each chart's figures (a KPI's value and change, a chart's first 10 rows) and a link to the dashboard. It is sent with your access: recipients see what you can see, filtered as set here.</p>
          <div className="row">
            <button className="btn btn-primary" onClick={save} disabled={busy !== null || !form.subject.trim() || !form.recipients.trim()} aria-busy={busy === "save"}>{form.id ? "Save" : "Schedule"}</button>
            <button className="btn" onClick={() => setForm(null)}>Cancel</button>
          </div>
        </div>
      ) : (
        <div className="stack">
          {!list.available && <div className="alert alert-info">Emailed reports are part of the Pro and Business plans (Settings → Plan &amp; billing).</div>}
          {list.available && !list.mail_configured && <div className="alert alert-warning">Mail is not set up yet, so reports cannot be sent. The instance owner sets it up under Settings → Email.</div>}
          {list.reports.length === 0 ? (
            <p className="muted small">Send this dashboard by email every day, week or month: its figures in the message, all its data in a workbook.</p>
          ) : list.reports.map((r) => (
            <div key={r.id} className="card" style={{ padding: "10px 12px" }}>
              <div className="row-between" style={{ alignItems: "flex-start", gap: 12 }}>
                <div className="small stack" style={{ gap: 2, minWidth: 0 }}>
                  <strong style={{ fontSize: 14 }}>{r.subject}</strong>
                  <span>{r.schedule[0].toUpperCase() + r.schedule.slice(1)}, to {r.recipients.length === 1 ? r.recipients[0] : `${r.recipients.length} people`}</span>
                  {describeParams(r.params, filters).length > 0 && <span className="muted">{describeParams(r.params, filters).join(" · ")}</span>}
                  <span><StatusLine r={r} />{r.enabled && r.next_run_at && <span className="muted"> · next {fmtDate(r.next_run_at, true)}</span>}</span>
                  {r.last_error && <span style={{ color: "var(--warning)" }} role="note">{r.last_error}</span>}
                  {r.owner && <span className="muted">Sent with the access of {r.owner}</span>}
                </div>
                <div className="row" style={{ flexWrap: "nowrap", gap: 4 }}>
                  <button className="btn btn-sm" disabled={busy !== null || !list.mail_configured} onClick={() => preview(r)} title="Send it to yourself now" aria-busy={busy === r.id}><Mail size={14} /> Preview</button>
                  <button className="btn btn-sm btn-ghost btn-icon" disabled={busy !== null || !list.mail_configured} onClick={() => setSending(r)} aria-label="Send now to everyone" title="Send now to everyone"><Send size={14} /></button>
                  <button className="btn btn-sm btn-ghost btn-icon" disabled={busy !== null} onClick={() => toggle(r)} aria-label={r.enabled ? "Pause" : "Resume"} title={r.enabled ? "Pause" : "Resume"}>{r.enabled ? <Pause size={14} /> : <Play size={14} />}</button>
                  <button className="btn btn-sm btn-ghost btn-icon" disabled={busy !== null} onClick={() => setForm(edit(r))} aria-label="Edit"><Pencil size={14} /></button>
                  <button className="btn btn-sm btn-ghost btn-icon" disabled={busy !== null} onClick={() => setRemoving(r)} aria-label="Delete"><Trash2 size={14} /></button>
                </div>
              </div>
            </div>
          ))}
          <div><button className="btn btn-primary" disabled={!list.available} onClick={() => setForm(fresh())}><Plus size={16} /> New emailed report</button></div>
        </div>
      )}
      {removing && <Confirm title="Delete report?" message={<>Stop emailing <strong>{removing.subject}</strong> and delete it?</>} onClose={() => setRemoving(null)}
        onConfirm={async () => { try { await del(`/api/v1/reports/${removing.id}`); toast("Report deleted"); await load(); } catch (e) { toast((e as Error).message, "error"); } }} />}
      {sending && <Confirm title="Send now?" danger={false} confirmLabel="Send" message={<>Email <strong>{sending.subject}</strong> now to {sending.recipients.length === 1 ? sending.recipients[0] : `all ${sending.recipients.length} recipients`}?</>} onClose={() => setSending(null)}
        onConfirm={async () => { try { await sendAll(sending); } catch (e) { toast((e as Error).message, "error"); } }} />}
    </Modal>
  );
}
