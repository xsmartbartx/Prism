"""Public, read-only share pages (/s/<token>) and embeds (/embed/<token>).

Rendered entirely on the server: no JavaScript, no API access, no data
beyond what the shared artifact displays. Every view is counted and an
invalid, expired or revoked token returns the same 404.

A shared dashboard's filters are a plain GET form: a viewer narrows the tiles
without any script, and the filtered page has its own link.
"""

from __future__ import annotations

import html
from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import HTMLResponse, Response
from sqlalchemy.orm import Session

from core.errors import PrismError
from presentation.render.notes import render_note_html
from server.api.deps import services
from server.container import Services
from server.db.models import Chart, Dashboard, Share, Workspace
from server.errors import NotFound
from server.services.artifacts import ArtifactService
from server.services.dashboard_filters import (
    ALL,
    CUSTOM,
    PRESETS,
    Selection,
    parse_selections,
)

router = APIRouter(include_in_schema=False)

_CSS = """
:root{--bg:#f6f8fa;--card:#fff;--text:#1f2328;--muted:#59636e;--border:#d0d7de}
@media (prefers-color-scheme:dark){:root:not([data-theme=light]){--bg:#010409;--card:#0d1117;
--text:#e6edf3;--muted:#9198a1;--border:#30363d}}
:root[data-theme=dark]{--bg:#010409;--card:#0d1117;--text:#e6edf3;--muted:#9198a1;--border:#30363d}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);
font:15px/1.5 system-ui,-apple-system,Segoe UI,Roboto,sans-serif}
main{max-width:1200px;margin:0 auto;padding:24px 16px}h1{font-size:22px;margin:0 0 4px}
.sub{color:var(--muted);margin:0 0 20px;font-size:13px}
.grid{display:grid;grid-template-columns:repeat(12,1fr);gap:12px}
.tile{background:var(--card);border:1px solid var(--border);border-radius:10px;padding:12px;
overflow:hidden;min-width:0}.tile h2{font-size:14px;margin:0 0 8px}
.tile svg{width:100%;height:auto;display:block}
.text-tile{font-size:14px;line-height:1.5}.text-tile h2{font-size:17px}.text-tile h3,
.text-tile h4{font-size:14px}.text-tile p,.text-tile ul,.text-tile ol{margin:0 0 8px}
.text-tile h2,.text-tile h3,.text-tile h4{margin:0 0 6px}.text-tile a{color:inherit}
.single{background:var(--card);border:1px solid var(--border);border-radius:10px;padding:12px}
.single svg{width:100%;height:auto;display:block}
footer{color:var(--muted);font-size:12px;margin-top:20px;text-align:center}
footer a{color:inherit}.err{padding:12px;color:var(--muted);font-size:13px}
@media (max-width:760px){.tile{grid-column:1/-1!important}}
body.embed main{padding:8px;max-width:none}
.filters{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin:0 0 16px}
.filters .f{background:var(--card);border:1px solid var(--border);border-radius:8px;
padding:6px 10px;font-size:13px}.filters summary{cursor:pointer}
.filters .opts{max-height:240px;overflow:auto;margin-top:6px;display:grid;gap:2px}
.filters input[type=date]{font:inherit;color:inherit;background:transparent;border:0}
.filters button,.filters a{font:inherit;font-size:13px;padding:6px 12px;border-radius:8px;
border:1px solid var(--border);background:var(--card);color:inherit;text-decoration:none;
cursor:pointer}.note{color:var(--muted);font-size:12px;margin:-4px 0 6px}
"""


def _page(title: str, body: str, *, theme: str | None, embed: bool, branding: bool) -> str:
    theme_attr = f' data-theme="{theme if theme in ("light", "dark") else "light"}"'
    footer = (
        "<footer>Made with Prism</footer>"
        if branding
        else ""
    )
    return (
        f'<!doctype html><html lang="en"{theme_attr}><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        '<meta name="robots" content="noindex,nofollow">'
        f"<title>{html.escape(title)}</title><style>{_CSS}</style></head>"
        f'<body class="{"embed" if embed else ""}"><main>{body}{footer}</main></body></html>'
    )


def _render_tile(
    svc: Services,
    s: Session,
    chart: Chart,
    theme: str | None,
    selections: list[Selection] | None = None,
) -> str:
    try:
        r = svc.artifacts.render_chart(
            s, None, chart, theme=theme or "light", selections=selections
        )
    except PrismError:
        return '<div class="err">This chart is unavailable.</div>'
    note = (
        f'<p class="note">Not filtered by {html.escape(", ".join(r.skipped))}</p>'
        if r.skipped
        else ""
    )
    return note + r.svg


def _filter_form(
    svc: Services, s: Session, dash: Dashboard, selections: list[Selection], theme: str | None
) -> str:
    chosen = {sel.index: sel for sel in selections}
    keep_theme = (
        f'<input type="hidden" name="theme" value="{theme}">' if theme in ("light", "dark") else ""
    )
    parts = [keep_theme]
    for i, d in enumerate(dash.filters or []):
        try:
            opts = svc.artifacts.filter_options(s, None, dash, i)
        except PrismError:
            continue
        label = html.escape(opts["label"])
        sel = chosen.get(i)
        if d["kind"] == "date_range":
            period = (sel.preset or CUSTOM) if sel else ALL
            choices = [(ALL, "All time"), *PRESETS.items(), (CUSTOM, "Custom range")]
            menu = "".join(
                f'<option value="{k}"{" selected" if k == period else ""}>{html.escape(v)}</option>'
                for k, v in choices
            )
            note = ""
            if sel and sel.preset and sel.start and sel.end:
                note = f'<span class="note">{sel.start.isoformat()} – {sel.end.isoformat()}</span>'
            # The date inputs hold a custom range only; "Custom range" makes them count.
            start = sel.start.isoformat() if sel and sel.start and not sel.preset else ""
            end = sel.end.isoformat() if sel and sel.end and not sel.preset else ""
            # Widen the data's span to cover a saved selection, or the browser would refuse to
            # submit the form (an out-of-range date input is invalid) after a data refresh.
            lo = min(x for x in (opts.get("min"), start, end) if x) if opts.get("min") else ""
            hi = max(x for x in (opts.get("max"), start, end) if x) if opts.get("max") else ""
            bounds = f'min="{lo}" max="{hi}"'
            parts.append(
                f'<span class="f">{label} '
                f'<select name="fr{i}" aria-label="{label} period">{menu}</select> {note}'
                f'<input type="date" name="ff{i}" value="{start}" {bounds} '
                f'aria-label="{label} from"> – '
                f'<input type="date" name="ft{i}" value="{end}" {bounds} '
                f'aria-label="{label} to"></span>'
            )
            continue
        picked = list(sel.values) if sel else []
        # Selected values come first even when they are not among the offered ones (beyond
        # the first 200, or gone after a refresh): a form only submits what it renders, so
        # leaving them out would drop them silently on the next Apply.
        shown = picked + [v for v in opts["values"] if v not in picked]
        boxes = "".join(
            f'<label><input type="checkbox" name="fv{i}" value="{html.escape(v)}"'
            f'{" checked" if v in picked else ""}> {html.escape(v)}</label>'
            for v in shown
        )
        if opts.get("truncated"):
            boxes += f'<span class="note">First {len(opts["values"])} values</span>'
        if opts.get("omitted_long"):
            boxes += '<span class="note">Some values are too long to filter by</span>'
        count = f" · {len(picked)} selected" if picked else ""
        parts.append(
            f'<details class="f"><summary>{label}{count}</summary>'
            f'<div class="opts">{boxes}</div></details>'
        )
    clear = "?theme=" + theme if theme in ("light", "dark") else "?"
    parts.append(f'<button type="submit">Apply</button><a href="{clear}">Clear</a>')
    return f'<form class="filters" method="get">{"".join(parts)}</form>'


def _resolve(svc: Services, s: Session, token: str, *, embed: bool) -> Share:
    from server.services.licensing import current_state

    share = ArtifactService.resolve_share(s, token)
    if embed and (not share.allow_embed or "embed" not in current_state(svc, s).plan.features):
        raise NotFound("Embedding is not enabled for this link")
    return share


def _build(
    svc: Services,
    s: Session,
    share: Share,
    theme: str | None,
    params: list[tuple[str, str]] | None = None,
) -> tuple[str, str]:
    ws = s.get(Workspace, share.workspace_id)
    ws_name = ws.name if ws else ""
    if share.artifact_type == "chart":
        chart = s.get(Chart, share.artifact_id)
        if chart is None:
            raise NotFound("Not found")
        body = (
            f"<h1>{html.escape(chart.name)}</h1>"
            f'<p class="sub">{html.escape(chart.description or ws_name)}</p>'
            f'<div class="single">{_render_tile(svc, s, chart, theme)}</div>'
        )
        return chart.name, body
    dash = s.get(Dashboard, share.artifact_id)
    if dash is None:
        raise NotFound("Not found")
    selections = parse_selections(dash.filters or [], params or [])
    tiles = []
    for t in sorted(dash.layout, key=lambda t: (t.get("y", 0), t.get("x", 0))):
        if not t.get("chart_id"):
            if t.get("text"):
                x, w = int(t.get("x", 0)), int(t.get("w", 6))
                tiles.append(
                    f'<section class="tile text-tile" style="grid-column:{x + 1}/span {w}">'
                    f"{render_note_html(str(t['text']))}</section>"
                )
            continue
        chart = s.get(Chart, t["chart_id"])
        if chart is None or chart.workspace_id != share.workspace_id:
            continue
        x, w = int(t.get("x", 0)), int(t.get("w", 6))
        tile = _render_tile(svc, s, chart, theme, selections)
        tiles.append(
            f'<section class="tile" style="grid-column:{x + 1}/span {w}">'
            f"<h2>{html.escape(chart.name)}</h2>{tile}</section>"
        )
    form = _filter_form(svc, s, dash, selections, theme) if dash.filters else ""
    body = (
        f"<h1>{html.escape(dash.name)}</h1>"
        f'<p class="sub">{html.escape(dash.description or ws_name)}</p>'
        f'{form}<div class="grid">{"".join(tiles)}</div>'
    )
    return dash.name, body


def _respond(request: Request, token: str, theme: str | None, *, embed: bool) -> Response:
    from server.services.licensing import show_branding

    svc: Services = request.app.state.services
    try:
        with svc.db.transaction() as s:
            share = _resolve(svc, s, token, embed=embed)
            title, body = _build(svc, s, share, theme, request.query_params.multi_items())
            branding = show_branding(svc, s)
    except NotFound:
        page = _page(
            "Link unavailable",
            "<h1>Link unavailable</h1><p class='sub'>This link is invalid, expired or has been "
            "revoked. Ask the person who shared it for a new one.</p>",
            theme=theme,
            embed=embed,
            branding=False,
        )
        return HTMLResponse(page, status_code=404, headers={"Cache-Control": "no-store"})
    headers: dict[str, Any] = {"Cache-Control": "private, max-age=60"}
    if embed:
        headers["Content-Security-Policy"] = (
            "default-src 'none'; style-src 'unsafe-inline'; img-src data:; frame-ancestors *"
        )
        headers["X-Frame-Options"] = ""
    return HTMLResponse(
        _page(title, body, theme=theme, embed=embed, branding=branding), headers=headers
    )


@router.get("/s/{token}")
def share_page(
    request: Request,
    token: str,
    theme: str | None = Query(default=None, pattern="^(light|dark)$"),
    svc: Services = Depends(services),
) -> Response:
    return _respond(request, token, theme, embed=False)


@router.get("/embed/{token}")
def embed_page(
    request: Request,
    token: str,
    theme: str | None = Query(default=None, pattern="^(light|dark)$"),
    svc: Services = Depends(services),
) -> Response:
    return _respond(request, token, theme, embed=True)
