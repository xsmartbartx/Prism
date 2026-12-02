import { useEffect, useState } from "react";
import { CheckCircle2, Pencil, Play, Plus, ShieldCheck, Trash2, XCircle } from "lucide-react";
import { post, put, type CheckResult, type CheckRun, type ColumnContract, type DataCheck } from "../api";
import { useApp } from "../app-state";
import { Modal, fmtNum, timeAgo } from "./ui";

type Kind = DataCheck["kind"];
const KIND_LABEL: Record<Kind, string> = {
  not_empty: "is never empty",
  unique: "is unique",
  between: "is within a range",
  one_of: "is one of a list of values",
  min_rows: "has at least N rows",
};
const RANGE_TYPES = new Set(["integer", "float", "date"]);

/** The rule in words, for rules not run yet (the server's results say the same). */
function describe(c: DataCheck): string {
  if (c.kind === "min_rows") return `At least ${fmtNum(Number(c.min))} rows`;
  if (c.kind === "not_empty") return `${c.column} is never empty`;
  if (c.kind === "unique") return `${c.column} is unique`;
  if (c.kind === "between") {
    if (c.min != null && c.max != null) return `${c.column} is between ${c.min} and ${c.max}`;
    return c.min != null ? `${c.column} is at least ${c.min}` : `${c.column} is at most ${c.max}`;
  }
  return `${c.column} is one of ${(c.values ?? []).slice(0, 5).join(", ")}${(c.values?.length ?? 0) > 5 ? ` (+${(c.values?.length ?? 0) - 5})` : ""}`;
}

function Outcome({ r }: Readonly<{ r?: CheckResult }>) {
  if (!r) return <span className="muted small">Not run yet</span>;
  if (r.passed) return <span className="row small" style={{ gap: 4, color: "var(--success)", flexWrap: "nowrap" }}><CheckCircle2 size={14} /> Passed</span>;
  const what = r.note ?? `${fmtNum(r.failing)} row${r.failing === 1 ? "" : "s"}`;
  return (
    <span className="small" style={{ color: r.severity === "block" ? "var(--danger)" : "var(--warning)" }}>
      <span className="row" style={{ gap: 4, flexWrap: "nowrap", display: "inline-flex" }}><XCircle size={14} /> {what}</span>
      {r.sample.length > 0 && <span className="muted"> · e.g. {r.sample.slice(0, 3).map((s) => `“${s}”`).join(", ")}</span>}
    </span>
  );
}

function Editor({ columns, initial, onClose, onSave }: Readonly<{
  columns: ColumnContract[]; initial: DataCheck | null; onClose: () => void; onSave: (c: DataCheck) => Promise<void>;
}>) {
  const [column, setColumn] = useState(initial?.kind === "min_rows" ? "" : initial?.column ?? columns[0]?.name ?? "");
  const type = columns.find((c) => c.name === column)?.type;
  const offered: Kind[] = !column ? ["min_rows"] : ["not_empty", "unique", ...(type && RANGE_TYPES.has(type) ? (["between"] as Kind[]) : []), ...(type !== "float" ? (["one_of"] as Kind[]) : [])];
  // A rule being edited keeps its own kind on its own column, even one not offered for new rules.
  const kinds: Kind[] = initial && (initial.column ?? "") === column && !offered.includes(initial.kind) ? [initial.kind, ...offered] : offered;
  const [kind, setKind] = useState<Kind>(initial?.kind ?? "not_empty");
  const k: Kind = kinds.includes(kind) ? kind : kinds[0];
  const [min, setMin] = useState(initial?.min != null ? String(initial.min) : "");
  const [max, setMax] = useState(initial?.max != null ? String(initial.max) : "");
  const [values, setValues] = useState((initial?.values ?? []).join("\n"));
  const [severity, setSeverity] = useState<DataCheck["severity"]>(initial?.severity ?? "warn");
  const [saving, setSaving] = useState(false);
  const inputType = type === "date" ? "date" : "number";

  const build = (): DataCheck => {
    const base = { kind: k, severity } as DataCheck;
    if (k === "min_rows") return { ...base, min: Number(min) };
    if (k === "between") return { ...base, column, min: min || null, max: max || null };
    if (k === "one_of") return { ...base, column, values: values.split("\n").map((v) => v.trim()).filter(Boolean) };
    return { ...base, column };
  };
  const ready = k === "min_rows" ? Number(min) >= 1 : k === "between" ? !!(min || max) : k === "one_of" ? values.trim() !== "" : !!column;

  return (
    <Modal title={initial ? "Edit check" : "New data check"} onClose={onClose}
      footer={<>
        <button type="button" className="btn" onClick={onClose}>Cancel</button>
        <button type="button" className="btn btn-primary" disabled={!ready || saving} onClick={async () => { setSaving(true); try { await onSave(build()); } finally { setSaving(false); } }}>{saving ? "Saving…" : "Save check"}</button>
      </>}>
      <div className="stack" style={{ gap: 12 }}>
        <label className="field"><span>Column</span>
          <select className="input" value={column} onChange={(e) => setColumn(e.target.value)}>
            {columns.map((c) => <option key={c.name} value={c.name}>{c.name} · {c.type}</option>)}
            <option value="">The whole dataset (row count)</option>
          </select>
        </label>
        <label className="field"><span>Rule</span>
          <select className="input" value={k} onChange={(e) => setKind(e.target.value as Kind)}>
            {kinds.map((x) => <option key={x} value={x}>{column ? `${column} ` : "The dataset "}{KIND_LABEL[x]}</option>)}
          </select>
        </label>
        {k === "between" && (
          <div className="row" style={{ flexWrap: "nowrap" }}>
            <label className="field grow"><span>Minimum (optional)</span><input className="input" type={inputType} value={min} onChange={(e) => setMin(e.target.value)} /></label>
            <label className="field grow"><span>Maximum (optional)</span><input className="input" type={inputType} value={max} onChange={(e) => setMax(e.target.value)} /></label>
          </div>
        )}
        {k === "min_rows" && <label className="field"><span>At least this many rows</span><input className="input" type="number" min={1} value={min} onChange={(e) => setMin(e.target.value)} /></label>}
        {k === "one_of" && (
          <label className="field"><span>Allowed values, one per line</span>
            <textarea className="input" rows={4} value={values} onChange={(e) => setValues(e.target.value)} placeholder={"EU\nUS\nAPAC"} />
          </label>
        )}
        <fieldset className="field" style={{ border: 0, padding: 0, margin: 0 }}>
          <legend style={{ fontWeight: 550, fontSize: 13, marginBottom: 6 }}>When the data breaks it</legend>
          <label className="check"><input type="radio" name="severity" checked={severity === "warn"} onChange={() => setSeverity("warn")} /> Warn: load the data and show the failure here</label>
          <label className="check"><input type="radio" name="severity" checked={severity === "block"} onChange={() => setSeverity("block")} /> Block: refuse a new version that breaks it</label>
        </fieldset>
      </div>
    </Modal>
  );
}

/** The dataset's data checks: rules, how the current version fares, and editing (authors). */
export function ChecksCard({ datasetId, checks, run, columns, editable, canRun, onChange }: Readonly<{
  datasetId: string; checks: DataCheck[]; run?: CheckRun; columns: ColumnContract[];
  editable: boolean; canRun: boolean; onChange: () => void;
}>) {
  const { toast } = useApp();
  const [editing, setEditing] = useState<number | null | undefined>(undefined);
  const [running, setRunning] = useState(false);
  const [saving, setSaving] = useState(false);
  // The list as last saved: a second change made before the page reloads starts from it.
  const [items, setItems] = useState<DataCheck[]>(checks);
  useEffect(() => setItems(checks), [checks]);
  const busy = saving || running;
  const results = run && run.results.length === items.length ? run.results : undefined;
  const failed = results?.filter((r) => !r.passed).length ?? 0;

  const save = async (next: DataCheck[], message: string) => {
    if (saving) return;
    setSaving(true);
    try {
      const r = await put<{ checks: DataCheck[] }>(`/api/v1/datasets/${datasetId}/checks`, { checks: next });
      setItems(r.checks);
      toast(message);
      onChange();
      setEditing(undefined);
    } catch (e) {
      toast((e as Error).message, "error");
    } finally {
      setSaving(false);
    }
  };
  const runNow = async () => {
    setRunning(true);
    try {
      await post(`/api/v1/datasets/${datasetId}/checks/run`, {});
      onChange();
    } catch (e) {
      toast((e as Error).message, "error");
    } finally {
      setRunning(false);
    }
  };

  if (!items.length && !editable) return null;
  return (
    <div className="card">
      <div className="card-head">
        <h2 className="row" style={{ gap: 8 }}><ShieldCheck size={16} /> Data checks{" "}
          {results && items.length > 0 && (failed ? <span className="badge badge-warning">{failed} failing</span> : <span className="badge badge-success">all passing</span>)}
        </h2>
        <div className="row">
          {canRun && items.length > 0 && <button type="button" className="btn btn-sm" onClick={runNow} disabled={busy}><Play size={14} /> {running ? "Running…" : "Run now"}</button>}
          {editable && <button type="button" className="btn btn-sm" onClick={() => setEditing(null)} disabled={busy}><Plus size={14} /> Add check</button>}
        </div>
      </div>
      {items.length === 0 ? (
        <p className="muted card-pad" style={{ margin: 0 }}>Add rules the data must meet, such as <em>Order ID is unique</em> or <em>Revenue is never empty</em>. They run on every refresh; a refresh that breaks a <strong>blocking</strong> check is refused, so charts keep showing the last good data.</p>
      ) : (
        <div className="table-wrap" style={{ border: 0 }}>
          <table className="table">
            <thead><tr><th>Check</th><th>When broken</th><th>Current data</th>{editable && <th />}</tr></thead>
            <tbody>
              {items.map((c, i) => (
                <tr key={`${describe(c)}${i}`}>
                  <td>{results?.[i]?.check ?? describe(c)}</td>
                  <td>{c.severity === "block" ? <span className="badge badge-danger">blocks refresh</span> : <span className="badge">warns</span>}</td>
                  <td><Outcome r={results?.[i]} /></td>
                  {editable && (
                    <td className="num" style={{ whiteSpace: "nowrap" }}>
                      <button type="button" className="btn btn-ghost btn-icon btn-sm" aria-label={`Edit ${describe(c)}`} onClick={() => setEditing(i)} disabled={busy}><Pencil size={14} /></button>
                      <button type="button" className="btn btn-ghost btn-icon btn-sm" aria-label={`Remove ${describe(c)}`} onClick={() => void save(items.filter((_, j) => j !== i), "Check removed")} disabled={busy}><Trash2 size={14} /></button>
                    </td>
                  )}
                </tr>
              ))}
            </tbody>
          </table>
          {run && <p className="muted small card-pad" style={{ margin: 0 }}>Last run {timeAgo(run.ran_at)} on the current version.</p>}
        </div>
      )}
      {editing !== undefined && (
        <Editor columns={columns} initial={editing === null ? null : items[editing]} onClose={() => setEditing(undefined)}
          onSave={(c) => save(editing === null ? [...items, c] : items.map((x, j) => (j === editing ? c : x)), editing === null ? "Check added" : "Check saved")} />
      )}
    </div>
  );
}
