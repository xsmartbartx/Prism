import { Fragment, useEffect, useRef, useState, type KeyboardEvent as ReactKeyboardEvent, type MouseEvent } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { AlertTriangle, ArrowDown, ArrowUp, Check, ChevronRight, Copy, ImageDown, FileSpreadsheet, Mail, Pencil, Plus, Printer, Share2, Trash2, Type, X } from "lucide-react";
import { can, del, download, get, getText, put, type Chart, type Dashboard, type DashboardFilter, type Tile, type TileDrill, type TileRender } from "../api";
import { effectiveTheme, useApp, useLoad } from "../app-state";
import { CrossFilterChip, FilterBar, FilterEditor, crossValueLabel, drilledParams, filterQuery, pickedParams, readCross, withoutCross } from "../components/DashboardFilters";
import { Note } from "../components/Note";
import ReportsDialog from "../components/ReportsDialog";
import ShareDialog from "../components/ShareDialog";
import { copyImage, imageName, saveBlob, svgToPng } from "../image";
import { ChartSvg, Confirm, Empty, ErrorBox, Modal, PageLoading } from "../components/ui";

/**
 * One tile. A saved tile renders through the dashboard, so the viewer's filters narrow it;
 * a tile just added in the editor (not saved yet) renders on its own.
 */
interface Pick { field: string; grain: string | null; value: string; additive: boolean }

/** The charts on a layout (text tiles have none). */
const chartIdsOf = (layout: Tile[]): string[] => layout.flatMap((t) => (t.chart_id ? [t.chart_id] : []));

/** Up to this many marks become keyboard stops; a denser chart is left to the dashboard filters. */
const MAX_FOCUSABLE_MARKS = 60;

function TileChart({ dashboardId, id, name, theme, query, live, highlight, onPick, onDrill }: Readonly<{
  dashboardId: string; id: string; name: string; theme: string; query: string; live: boolean;
  /** Values selected by clicking this tile: shown highlighted, the rest dimmed. */
  highlight?: string[];
  onPick?: (pick: Pick) => void;
  /** Set this tile's drill path (a click on a chart with levels left below takes it one down). */
  onDrill?: (path: string[]) => void;
}>) {
  const { toast } = useApp();
  const [svg, setSvg] = useState<string | null>(null);
  // What the shown SVG was rendered for: while a new filter loads the old chart stays on screen,
  // but the image buttons wait for the chart that matches what is selected now.
  const [renderedFor, setRenderedFor] = useState("");
  const renderKey = `${dashboardId}|${id}|${theme}|${live ? query : ""}|${live}`;
  const [skipped, setSkipped] = useState<string[]>([]);
  const [warnings, setWarnings] = useState<string[]>([]);
  const [drill, setDrill] = useState<TileDrill | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    // Selections can change faster than tiles render: only the latest request may update the tile.
    // The previous chart stays up (dimmed) until the new one arrives, so clicks don't flash.
    let current = true;
    setErr(null);
    if (live) {
      get<TileRender>(`/api/v1/dashboards/${dashboardId}/charts/${id}/render?theme=${theme}${query}`)
        .then((r) => { if (current) { setSvg(r.svg); setRenderedFor(renderKey); setSkipped(r.skipped); setWarnings(r.warnings ?? []); setDrill(r.drill ?? null); } })
        .catch((e) => { if (current) setErr(e.message); });
    } else {
      setSkipped([]);
      setWarnings([]);
      setDrill(null);
      getText(`/api/v1/charts/${id}/render?theme=${theme}`)
        .then((svg) => { if (current) { setSvg(svg); setRenderedFor(renderKey); } })
        .catch((e) => { if (current) setErr(e.message); });
    }
    return () => { current = false; };
    // renderKey is derived from these.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [dashboardId, id, theme, query, live]);

  useEffect(() => {
    const el = box.current?.querySelector(".chart-svg");
    if (!el) return;
    const picking = !!highlight?.length;
    const marks = [...el.querySelectorAll<SVGElement>(".pick")];
    // Marks act as toggle buttons: reachable with Tab, announced with their tooltip text.
    const focusable = !!onPick && marks.length <= MAX_FOCUSABLE_MARKS;
    // Above the deepest drill level a mark drills down (an action); at the bottom it toggles a filter.
    const below = drill && drill.path.length < drill.levels.length - 1 ? drill.levels[drill.path.length + 1].field : null;
    el.classList.toggle("picking", picking);
    for (const m of marks) {
      const picked = picking && !!highlight?.includes(m.dataset.pick ?? "");
      m.classList.toggle("picked", picked);
      if (focusable) {
        const name = m.querySelector("title")?.textContent ?? m.dataset.pick;
        m.setAttribute("tabindex", "0");
        m.setAttribute("role", "button");
        if (below) {
          m.removeAttribute("aria-pressed");
          m.setAttribute("aria-label", `${name}. Show ${below}`);
        } else {
          m.setAttribute("aria-pressed", String(picked));
          m.setAttribute("aria-label", `${name}. Filter the other charts`);
        }
      }
    }
  }, [svg, highlight, onPick, drill]);

  const pick = (target: EventTarget, additive: boolean): boolean => {
    // While a new render loads, the marks on screen belong to the previous one: ignore them,
    // or a click would act on a drill level or selection that is no longer current.
    if (renderedFor !== renderKey) return false;
    const mark = (target as Element).closest?.<SVGElement>(".pick");
    const root = box.current?.querySelector<SVGElement>("svg[data-pick-field]");
    const value = mark?.dataset.pick;
    const field = root?.dataset.pickField;
    // While there is a level below, a click drills down; at the bottom it filters as usual.
    if (onDrill && drill && value && drill.path.length < drill.levels.length - 1) {
      onDrill([...drill.path, value]);
      return true;
    }
    if (!onPick || !value || !field) return false;
    onPick({ field, grain: root?.dataset.pickGrain ?? null, value, additive });
    return true;
  };
  const onClick = (e: MouseEvent<HTMLDivElement>) => { pick(e.target, e.shiftKey || e.metaKey || e.ctrlKey); };
  const onKeyDown = (e: ReactKeyboardEvent<HTMLDivElement>) => {
    if ((e.key === "Enter" || e.key === " ") && pick(e.target, e.shiftKey || e.metaKey || e.ctrlKey)) e.preventDefault();
  };

  if (err) return <div className="muted small">{err}</div>;
  const ready = renderedFor === renderKey;
  return (
    <>
      {warnings.map((w) => <p key={w} className="tile-note tile-warning" role="note"><AlertTriangle size={12} aria-hidden /> {w}</p>)}
      {skipped.length > 0 && <p className="tile-note">Not filtered by {skipped.join(", ")}: this chart's data has no such field.</p>}
      {drill && drill.path.length > 0 && (
        <nav className="drill-trail" aria-label={`${name} drill path`}>
          <button type="button" className="btn btn-ghost btn-sm" onClick={() => onDrill?.([])} disabled={!onDrill}>All · {drill.levels[0].field}</button>
          {drill.path.map((v, i) => {
            const label = crossValueLabel(v, drill.levels[i].grain);
            const last = i === drill.path.length - 1;
            return (
              <Fragment key={`${i}:${v}`}>
                <ChevronRight size={12} aria-hidden className="muted" />
                {last
                  ? <span aria-current="location" className="drill-here">{label}</span>
                  : <button type="button" className="btn btn-ghost btn-sm" onClick={() => onDrill?.(drill.path.slice(0, i + 1))} disabled={!onDrill}>{label}</button>}
              </Fragment>
            );
          })}
          <span className="muted small">· by {drill.levels[drill.path.length].field}</span>
        </nav>
      )}
      {svg && (
        <div className="tile-actions">
          <button type="button" className="btn btn-ghost btn-icon btn-sm" aria-label={`Download ${name} as PNG`} title={ready ? "Download as PNG (as filtered)" : "Updating…"} disabled={!ready}
            onClick={() => svgToPng(svg, { selected: highlight }).then((b) => saveBlob(b, imageName(name))).catch((e) => toast((e as Error).message, "error"))}><ImageDown size={14} /></button>
          <button type="button" className="btn btn-ghost btn-icon btn-sm" aria-label={`Copy ${name} as an image`} title={ready ? "Copy as an image" : "Updating…"} disabled={!ready}
            onClick={() => copyImage(svgToPng(svg, { selected: highlight })).then(() => toast("Chart copied: paste it anywhere")).catch((e) => toast((e as Error).message, "error"))}><Copy size={14} /></button>
        </div>
      )}
      {/* Clicks and Enter/Space on the chart's marks (which are focusable buttons) bubble up here. */}
      <div ref={box} className={onPick ? "pickable" : undefined} onClick={onClick} onKeyDown={onKeyDown}>
        <ChartSvg svg={svg} minHeight={220} />
      </div>
    </>
  );
}

export default function DashboardView() {
  const { id = "" } = useParams();
  const [params, setParams] = useSearchParams();
  const nav = useNavigate();
  const { me, toast, theme } = useApp();
  const { data, error, reload, setData } = useLoad<Dashboard>(`/api/v1/dashboards/${id}`);
  const [edit, setEdit] = useState(params.get("edit") === "1");
  const [layout, setLayout] = useState<Tile[]>([]);
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [filters, setFilters] = useState<DashboardFilter[]>([]);
  const [adding, setAdding] = useState(false);
  const [share, setShare] = useState(false);
  const [emailing, setEmailing] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [charts, setCharts] = useState<Record<string, Chart>>({});
  const editable = can.explore(me?.role);
  const t = effectiveTheme(theme);
  const fq = filterQuery(params);
  const cross = edit ? null : readCross(params);
  // The tile that was clicked keeps all its marks (highlighting the choice), so its own query
  // leaves the cross-filter out and it does not reload on every click.
  const sourceQuery = filterQuery(withoutCross(params));
  const tileQuery = (chartId: string): string => {
    if (edit) return "";
    return cross?.source === chartId ? sourceQuery : fq;
  };

  useEffect(() => {
    if (!cross) return;
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") setParams(withoutCross(params)); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [cross, params, setParams]);

  useEffect(() => {
    if (!data) return;
    setLayout([...data.layout].sort((a, b) => a.y - b.y || a.x - b.x));
    setName(data.name);
    setDescription(data.description);
    setFilters(data.filters ?? []);
    setCharts(data.charts ?? {});
  }, [data]);

  if (error) return <ErrorBox error={error} onRetry={reload} />;
  if (!data) return <PageLoading />;

  const save = async () => {
    // Flow layout: assign y in order; widths are user-chosen.
    let x = 0, y = 0;
    const flowed = layout.map((tile) => {
      if (x + tile.w > 12) { x = 0; y += 1; }
      const out = { ...tile, x, y };
      x += tile.w;
      return out;
    });
    try {
      const saved = await put<Dashboard>(`/api/v1/dashboards/${id}`, { name, description, layout: flowed, filters: filters.map((f) => ({ ...f, label: f.label.trim() || f.field })) });
      setData({ ...saved, charts });
      setEdit(false);
      setParams({});
      toast("Dashboard saved");
    } catch (e) {
      toast((e as Error).message, "error");
    }
  };

  const move = (i: number, d: number) => {
    const j = i + d;
    if (j < 0 || j >= layout.length) return;
    const copy = [...layout];
    [copy[i], copy[j]] = [copy[j], copy[i]];
    setLayout(copy);
  };

  return (
    <>
      <div className="page-head">
        <div className="grow">
          {edit ? (
            <div className="stack" style={{ gap: 6, maxWidth: 560 }}>
              <input className="input" style={{ fontSize: 20, fontWeight: 650, height: 40 }} value={name} onChange={(e) => setName(e.target.value)} aria-label="Dashboard name" />
              <input className="input" value={description} onChange={(e) => setDescription(e.target.value)} placeholder="Description (optional)" aria-label="Description" />
            </div>
          ) : (
            <>
              <h1>{data.name}</h1>
              {data.description && <p>{data.description}</p>}
            </>
          )}
        </div>
        <div className="row">
          {edit ? (
            <>
              <button className="btn" onClick={() => setAdding(true)}><Plus size={16} /> Add chart</button>
              <button className="btn" onClick={() => setLayout((l) => [...l, { text: "", x: 0, y: 0, w: 12, h: 2 }])} title="A heading or a note between the charts"><Type size={16} /> Add text</button>
              <button className="btn" onClick={() => { setEdit(false); setParams({}); void reload(); }}><X size={16} /> Cancel</button>
              <button className="btn btn-primary" onClick={save}><Check size={16} /> Save</button>
            </>
          ) : (
            editable && (
              <>
                <button type="button" className="btn" onClick={() => window.open(`/dashboards/${id}/print${fq ? `?${fq.slice(1)}` : ""}`, "_blank", "noopener")} title="Print, or save as PDF, with the current filters"><Printer size={16} /> Print</button>
                <button type="button" className="btn" onClick={() => download(`/api/v1/dashboards/${id}/export?format=xlsx${fq}`).catch((e) => toast((e as Error).message, "error"))} title="Every chart's data, with the current filters, in one workbook"><FileSpreadsheet size={16} /> Excel</button>
                <button className="btn" onClick={() => setEmailing(true)} title="Email this dashboard every day, week or month"><Mail size={16} /> Email</button>
                <button className="btn" onClick={() => setShare(true)}><Share2 size={16} /> Share</button>
                <button className="btn" onClick={() => setEdit(true)}><Pencil size={16} /> Edit</button>
                <button className="btn btn-ghost btn-icon" aria-label="Delete dashboard" onClick={() => setConfirmDelete(true)}><Trash2 size={16} /></button>
              </>
            )
          )}
        </div>
      </div>

      {edit ? (
        <div style={{ marginBottom: 16 }}>
          <FilterEditor chartIds={chartIdsOf(layout)} filters={filters} onChange={setFilters} />
        </div>
      ) : (
        layout.length > 0 && (data.filters.length > 0 || cross) && (
          <div className="filter-row">
            {data.filters.length > 0 && <FilterBar dashboardId={data.id} filters={data.filters} params={params} setParams={setParams} />}
            {cross && <CrossFilterChip cross={cross} onClear={() => setParams(withoutCross(params))} />}
          </div>
        )
      )}

      {layout.length === 0 ? (
        <div className="card">
          <Empty icon={<Plus size={22} />} title="This dashboard is empty" action={editable && <button className="btn btn-primary" onClick={() => { setEdit(true); setAdding(true); }}><Plus size={16} /> Add a chart</button>}>
            Add saved charts and choose how wide each one is.
          </Empty>
        </div>
      ) : (
        <div className="dash-grid">
          {layout.map((tile, i) => {
            const chartId = tile.chart_id;
            const c = chartId ? charts[chartId] : undefined;
            const controls = edit && (
                    <div className="row" style={{ flexWrap: "nowrap", gap: 4 }}>
                      <select className="input input-sm" style={{ width: 90 }} value={tile.w} onChange={(e) => setLayout(layout.map((x, j) => (j === i ? { ...x, w: Number(e.target.value) } : x)))} aria-label="Width">
                        {[3, 4, 6, 8, 12].map((w) => <option key={w} value={w}>{w === 12 ? "Full" : `${w}/12`}</option>)}
                      </select>
                      <button className="btn btn-ghost btn-icon btn-sm" aria-label="Move up" onClick={() => move(i, -1)}><ArrowUp size={14} /></button>
                      <button className="btn btn-ghost btn-icon btn-sm" aria-label="Move down" onClick={() => move(i, 1)}><ArrowDown size={14} /></button>
                      <button className="btn btn-ghost btn-icon btn-sm" aria-label="Remove" onClick={() => setLayout(layout.filter((_, j) => j !== i))}><X size={14} /></button>
                    </div>
            );
            if (!chartId) {
              return (
                <div key={`text${i}`} className="card dash-tile text-tile" style={{ gridColumn: `span ${tile.w}` }}>
                  {edit ? (
                    <>
                      <div className="card-head"><h3 className="muted">Text</h3>{controls}</div>
                      <div className="tile-body stack" style={{ gap: 8 }}>
                        <textarea className="input" rows={5} maxLength={4000} value={tile.text ?? ""} aria-label="Text tile" autoFocus={!tile.text}
                          placeholder={"## October in short\nRevenue **fell 7%** after the price change.\n- EU flat\n- US down"}
                          onChange={(e) => setLayout(layout.map((x, j) => (j === i ? { ...x, text: e.target.value } : x)))} />
                        <span className="muted small"># heading · **bold** · *italic* · - list · 1. list · [link](https://…)</span>
                      </div>
                    </>
                  ) : (
                    <div className="tile-body"><Note text={tile.text ?? ""} /></div>
                  )}
                </div>
              );
            }
            return (
              <div key={chartId + i} className="card dash-tile" style={{ gridColumn: `span ${tile.w}` }}>
                <div className="card-head">
                  <h3 className="truncate">{c ? <Link to={`/charts/${c.id}`} style={{ color: "inherit" }}>{c.name}</Link> : "Chart"}</h3>
                  {controls}
                </div>
                <div className="tile-body">
                  <TileChart dashboardId={data.id} id={chartId} name={c?.name ?? "Chart"} theme={t}
                    query={tileQuery(chartId)}
                    live={!edit && data.layout.some((x) => x.chart_id === chartId)}
                    highlight={cross?.source === chartId ? cross.values : undefined}
                    onPick={edit ? undefined : (pick) => setParams(pickedParams(params, { chartId, ...pick }))}
                    // Moving through the drill path drops a click selection this tile made at another level.
                    onDrill={edit ? undefined : (path) => setParams(drilledParams(cross?.source === chartId ? withoutCross(params) : params, chartId, path))} />
                </div>
              </div>
            );
          })}
        </div>
      )}

      {adding && (
        <AddChart
          existing={chartIdsOf(layout)}
          onClose={() => setAdding(false)}
          onAdd={(c) => {
            setCharts((m) => ({ ...m, [c.id]: c }));
            setLayout((l) => [...l, { chart_id: c.id, x: 0, y: 0, w: c.view.mark === "kpi" ? 3 : 6, h: 4 }]);
          }}
        />
      )}
      {share && <ShareDialog type="dashboard" id={data.id} name={data.name} onClose={() => setShare(false)} />}
      {emailing && <ReportsDialog dashboardId={data.id} name={data.name} filters={data.filters ?? []} params={params} onClose={() => setEmailing(false)} />}
      {confirmDelete && (
        <Confirm
          title="Delete dashboard?"
          message={<>Delete <strong>{data.name}</strong>? The charts themselves are kept. Shared links stop working.</>}
          onClose={() => setConfirmDelete(false)}
          onConfirm={async () => {
            await del(`/api/v1/dashboards/${id}`);
            toast("Dashboard deleted");
            nav("/dashboards");
          }}
        />
      )}
    </>
  );
}

function AddChart({ existing, onAdd, onClose }: { existing: string[]; onAdd: (c: Chart) => void; onClose: () => void }) {
  const [charts, setCharts] = useState<Chart[] | null>(null);
  useEffect(() => {
    get<Chart[]>("/api/v1/charts").then(setCharts).catch(() => setCharts([]));
  }, []);
  return (
    <Modal title="Add a chart" onClose={onClose}>
      {!charts ? (
        <PageLoading />
      ) : charts.length === 0 ? (
        <p className="muted">No saved charts yet. <Link to="/charts/new">Build one</Link> first.</p>
      ) : (
        <div className="stack" style={{ gap: 6 }}>
          {charts.map((c) => (
            <button key={c.id} className="btn" style={{ justifyContent: "space-between" }} onClick={() => { onAdd(c); onClose(); }} disabled={existing.includes(c.id)}>
              <span className="truncate">{c.name}</span>
              <span className="muted small">{existing.includes(c.id) ? "added" : c.view.mark}</span>
            </button>
          ))}
        </div>
      )}
    </Modal>
  );
}
