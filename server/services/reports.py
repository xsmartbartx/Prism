"""Dashboards emailed on a schedule.

A report schedule sends one dashboard to a list of addresses daily, weekly or monthly at an
hour in a time zone. The message carries each tile's figures (a KPI's value and change, the
first rows of a chart's data) and, optionally, the dashboard's Excel workbook, with a link to
open it. It runs with its owner's access: the person who last saved it, who must still be
able to explore the workspace. Filters are kept as the dashboard's query parameters, so a
relative period (*last month*) is worked out on each run.

Runs are claimed with a lease in the database (like scheduled refreshes), so several
processes sharing a database never send the same report twice.
"""

from __future__ import annotations

import html
import logging
import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlencode
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import or_, select, update
from sqlalchemy.orm import Session

from core.clock import utcnow
from core.errors import PrismError
from presentation.render.format import format_category, format_number
from presentation.render.notes import render_note_html
from presentation.render.svg_renderer import kpi_figures
from presentation.spec.view_spec import EncodingChannel, MarkType, ViewSpec
from server.db.models import Dashboard, Membership, ReportSchedule, Role, User, new_id
from server.errors import BadRequest, NotFound
from server.services import audit, email
from server.services.context import Actor
from server.services.dashboard_content import (
    ChartPart,
    DashboardContent,
    TextPart,
    collect,
    selection_text,
    workbook,
)

log = logging.getLogger("prism.reports")

FREQUENCIES = ("daily", "weekly", "monthly")
WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
MAX_RECIPIENTS = 20
MAX_PARAMS = 200
MAX_FAILURES = 5
PREVIEW_ROWS = 10
LEASE = timedelta(minutes=15)
FEATURE = "email_reports"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
_EXPLORE_ROLES = {Role.EXPLORER, Role.AUTHOR, Role.STEWARD, Role.ADMIN}
# One plain address (the HTML form rule): no names, quotes, commas or spaces.
_ADDRESS = re.compile(
    r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
    r"(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)+$"
)
_PARAM = re.compile(r"^f[vftr]\d{1,2}$")


# ----------------------------------------------------------------------
# Schedule
# ----------------------------------------------------------------------


@dataclass(frozen=True)
class When:
    frequency: str
    hour: int
    timezone: str
    weekday: int | None = None
    day: int | None = None


def next_run(when: When, after: datetime) -> datetime:
    """The first time after ``after`` (UTC) the schedule is due, as UTC.

    A local hour that a clock change skips runs an hour later that day; one it repeats runs
    once, at its first occurrence."""
    tz = ZoneInfo(when.timezone)
    local = after.astimezone(tz)
    d = local.date() - timedelta(days=1)
    for _ in range(40):  # a monthly day comes round within 31 days
        d += timedelta(days=1)
        if when.frequency == "weekly" and d.weekday() != when.weekday:
            continue
        if when.frequency == "monthly" and d.day != when.day:
            continue
        at = datetime(d.year, d.month, d.day, when.hour, tzinfo=tz).astimezone(UTC)
        if at > after:
            return at
    raise AssertionError("unreachable: every schedule is due within 40 days")


def describe(when: When) -> str:
    """*every Monday at 08:00 (Europe/Warsaw)*"""
    at = f"at {when.hour:02d}:00 ({when.timezone})"
    if when.frequency == "weekly" and when.weekday is not None:
        return f"every {WEEKDAYS[when.weekday]} {at}"
    if when.frequency == "monthly":
        return f"on day {when.day} of every month {at}"
    return f"every day {at}"


def _when(r: ReportSchedule) -> When:
    return When(r.frequency, r.hour, r.timezone, r.weekday, r.day)


def clean_recipients(raw: Any, what: str = "A report") -> list[str]:
    """Email addresses as entered: checked, without duplicates (any case), 1 to 20 of them."""
    recipients: list[str] = []
    for item in raw if isinstance(raw, list) else []:
        addr = str(item).strip()
        if not addr:
            continue
        if len(addr) > 254 or not _ADDRESS.match(addr):
            raise BadRequest(f"{addr[:80]} is not an email address")
        if addr.lower() not in {r.lower() for r in recipients}:
            recipients.append(addr)
    if not recipients:
        raise BadRequest("Add at least one recipient")
    if len(recipients) > MAX_RECIPIENTS:
        raise BadRequest(f"{what} can go to at most {MAX_RECIPIENTS} addresses")
    return recipients


def clean(body: dict[str, Any]) -> dict[str, Any]:
    """Check a schedule as entered; raise BadRequest saying what to fix."""
    subject = str(body.get("subject") or "").strip()
    if not subject or len(subject) > 200 or "\n" in subject or "\r" in subject:
        raise BadRequest("Enter a subject of up to 200 characters on one line")
    recipients = clean_recipients(body.get("recipients"))
    frequency = body.get("frequency")
    if frequency not in FREQUENCIES:
        raise BadRequest("Choose daily, weekly or monthly")
    hour = body.get("hour")
    if not isinstance(hour, int) or isinstance(hour, bool) or not 0 <= hour <= 23:
        raise BadRequest("Choose an hour from 0 to 23")
    weekday = day = None
    if frequency == "weekly":
        weekday = body.get("weekday")
        if not isinstance(weekday, int) or isinstance(weekday, bool) or not 0 <= weekday <= 6:
            raise BadRequest("Choose the day of the week")
    if frequency == "monthly":
        day = body.get("day")
        if not isinstance(day, int) or isinstance(day, bool) or not 1 <= day <= 28:
            raise BadRequest("Choose a day of the month from 1 to 28 (every month has those)")
    tz = str(body.get("timezone") or "UTC")
    try:
        if len(tz) > 64:
            raise ValueError(tz)
        ZoneInfo(tz)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise BadRequest(f"{tz[:64]} is not a time zone") from exc
    params: list[list[str]] = []
    for pair in body.get("params") or []:
        if (
            not isinstance(pair, (list, tuple))
            or len(pair) != 2
            or not all(isinstance(x, str) for x in pair)
        ):
            raise BadRequest("Filters must be [name, value] pairs")
        key, value = pair
        if _PARAM.match(key) and len(value) <= 200:
            params.append([key, value])  # anything else (cross-filters, drill) is left out
    if len(params) > MAX_PARAMS:
        raise BadRequest("Too many filter values")
    return {
        "subject": subject,
        "recipients": recipients,
        "frequency": frequency,
        "weekday": weekday,
        "day": day,
        "hour": hour,
        "timezone": tz,
        "params": params,
        "attach_workbook": bool(body.get("attach_workbook", True)),
        "enabled": bool(body.get("enabled", True)),
    }


def _dashboard(s: Session, a: Actor, dashboard_id: str) -> Dashboard:
    d = s.get(Dashboard, dashboard_id)
    if d is None or d.workspace_id != a.workspace_id:
        raise NotFound("Dashboard not found")
    return d


def _get(s: Session, a: Actor, report_id: str) -> ReportSchedule:
    r = s.get(ReportSchedule, report_id)
    if r is None or r.workspace_id != a.workspace_id:
        raise NotFound("Report not found")
    return r


def out(s: Session, r: ReportSchedule) -> dict[str, Any]:
    owner = s.get(User, r.owner_id) if r.owner_id else None
    return {
        "id": r.id,
        "dashboard_id": r.dashboard_id,
        "subject": r.subject,
        "recipients": list(r.recipients),
        "frequency": r.frequency,
        "weekday": r.weekday,
        "day": r.day,
        "hour": r.hour,
        "timezone": r.timezone,
        "params": [list(p) for p in r.params],
        "attach_workbook": r.attach_workbook,
        "enabled": r.enabled,
        "schedule": describe(_when(r)),
        "owner": owner.email if owner else None,
        "next_run_at": r.next_run_at.isoformat() if r.next_run_at else None,
        "last_run_at": r.last_run_at.isoformat() if r.last_run_at else None,
        "last_status": r.last_status,
        "last_error": r.last_error,
        "created_at": r.created_at.isoformat(),
    }


def list_reports(s: Session, a: Actor, dashboard_id: str) -> list[ReportSchedule]:
    a.require("explore")
    d = _dashboard(s, a, dashboard_id)
    return list(
        s.scalars(
            select(ReportSchedule)
            .where(ReportSchedule.dashboard_id == d.id)
            .order_by(ReportSchedule.created_at)
        )
    )


def _apply(r: ReportSchedule, a: Actor, fields: dict[str, Any]) -> None:
    for key, value in fields.items():
        setattr(r, key, value)
    r.owner_id = a.user_id  # it now runs with the access of whoever saved it last
    r.next_run_at = next_run(_when(r), utcnow()) if r.enabled else None
    r.lease_until = r.lease_token = None
    if r.enabled:
        r.failures = 0


def create(
    svc: Any, s: Session, a: Actor, dashboard_id: str, body: dict[str, Any]
) -> ReportSchedule:
    from server.services.licensing import require_feature

    a.require("explore")
    require_feature(svc, s, FEATURE)
    d = _dashboard(s, a, dashboard_id)
    fields = clean(body)
    r = ReportSchedule(workspace_id=a.workspace_id, dashboard_id=d.id, failures=0)
    _apply(r, a, fields)
    s.add(r)
    s.flush()
    audit.record(
        s,
        a,
        "report.create",
        target_type="dashboard",
        target_id=d.id,
        description=f"Scheduled dashboard {d.name} by email {describe(_when(r))}",
        details={"report": r.id, "recipients": len(r.recipients)},
    )
    return r


def update_report(
    svc: Any, s: Session, a: Actor, report_id: str, body: dict[str, Any]
) -> ReportSchedule:
    from server.services.licensing import require_feature

    a.require("explore")
    r = _get(s, a, report_id)
    fields = clean(body)
    if fields["enabled"]:
        require_feature(svc, s, FEATURE)
    _apply(r, a, fields)
    audit.record(
        s,
        a,
        "report.update",
        target_type="dashboard",
        target_id=r.dashboard_id,
        description=(
            f"Changed the emailed report “{r.subject}” ({describe(_when(r))})"
            if r.enabled
            else f"Paused the emailed report “{r.subject}”"
        ),
        details={"report": r.id, "recipients": len(r.recipients), "enabled": r.enabled},
    )
    return r


def delete(s: Session, a: Actor, report_id: str) -> None:
    a.require("explore")
    r = _get(s, a, report_id)
    audit.record(
        s,
        a,
        "report.delete",
        target_type="dashboard",
        target_id=r.dashboard_id,
        description=f"Removed the emailed report “{r.subject}”",
        details={"report": r.id},
    )
    s.delete(r)


# ----------------------------------------------------------------------
# The message
# ----------------------------------------------------------------------


@dataclass(frozen=True)
class Report:
    subject: str
    text: str
    html: str
    attachment: tuple[str, bytes, str] | None


def _measures(view: ViewSpec) -> set[str]:
    return {
        e.field for e in view.encodings if e.channel in (EncodingChannel.Y, EncodingChannel.SIZE)
    }


def _heading(view: ViewSpec, column: str) -> str:
    for e in view.encodings:
        if e.field == column and e.label:
            return e.label
    return column


def cell(view: ViewSpec, column: str, value: Any) -> str:
    """A value as the chart shows it: measures in the chart's number format, dates by grain."""
    if column in _measures(view):
        return format_number(value, view.number_format, locale=view.locale, currency=view.currency)
    if isinstance(value, int) and not isinstance(value, bool):
        return str(value)  # years, codes: never thousands-grouped
    x = view.encoding_for(EncodingChannel.X)
    grain = view.time_grain if x is not None and x.field == column else None
    return format_category(value, locale=view.locale, time_grain=grain)


def headline(part: ChartPart) -> tuple[str, str, bool | None] | None:
    """A KPI's figure: (what and when, value [and change], good news?), or None for others."""
    view = part.view
    if view.mark != MarkType.KPI:
        return None
    fig = kpi_figures(view, part.rows)
    if fig is not None:
        return fig.head, fig.value_text + (f" · {fig.delta}" if fig.delta else ""), fig.good
    ye = view.encoding_for(EncodingChannel.Y)
    field = ye.field if ye else (part.columns[0] if part.columns else None)
    if field is None or not part.rows:
        return part.name, "No data", None
    label = (ye.label if ye and ye.label else None) or view.title or part.name
    return label, cell(view, field, part.rows[0].get(field)), None


def _filters_line(content: DashboardContent) -> str:
    return " · ".join(f"{sel.label}: {selection_text(sel)}" for sel in content.selections)


def compose(
    content: DashboardContent,
    *,
    subject: str,
    link: str,
    when_text: str,
    owner: str,
    at: datetime,
    attach: bytes | None,
) -> Report:
    """The message for one run: plain text and HTML with the same figures."""
    e = html.escape
    day = f"{at.day} {at:%B %Y}, {at:%H:%M} {at.tzname() or ''}".strip()
    filters = _filters_line(content)
    text: list[str] = [content.name, f"As of {day}"]
    if filters:
        text.append(f"Filters: {filters}")
    text.append(f"Open the dashboard: {link}")
    muted = "color:#5b6472;font-size:13px"
    body: list[str] = [
        f'<h1 style="font-size:22px;margin:0 0 4px">{e(content.name)}</h1>',
        f'<p style="{muted};margin:0 0 4px">As of {e(day)}</p>',
    ]
    if filters:
        body.append(f'<p style="{muted};margin:0 0 4px">Filters: {e(filters)}</p>')
    body.append(
        f'<p style="margin:12px 0 20px"><a href="{e(link, quote=True)}" '
        'style="display:inline-block;background:#4f46e5;color:#fff;text-decoration:none;'
        'padding:8px 14px;border-radius:6px;font-weight:600">Open the dashboard</a></p>'
    )
    for part in content.parts:
        if isinstance(part, TextPart):
            text += ["", part.text]
            body.append(f'<div style="margin:16px 0">{render_note_html(part.text)}</div>')
            continue
        text += ["", part.name.upper() if part.view.mark != MarkType.KPI else part.name]
        body.append(f'<h2 style="font-size:16px;margin:24px 0 8px">{e(part.name)}</h2>')
        figure = headline(part)
        if figure is not None:
            head, value, good = figure
            text.append(f"{head}: {value}")
            colour = "#15803d" if good else "#b91c1c" if good is False else "#111827"
            body.append(
                f'<p style="{muted};margin:0">{e(head)}</p>'
                f'<p style="font-size:24px;font-weight:650;margin:2px 0;color:{colour}">'
                f"{e(value)}</p>"
            )
        elif not part.rows:
            text.append("No data")
            body.append(f'<p style="{muted}">No data</p>')
        else:
            shown = part.rows[:PREVIEW_ROWS]
            heads = [_heading(part.view, c) for c in part.columns]
            numeric = [c in _measures(part.view) for c in part.columns]
            text.append(" | ".join(heads))
            th = "".join(
                f'<th style="text-align:{"right" if n else "left"};padding:4px 10px 4px 0;'
                f'border-bottom:1px solid #d1d5db;font-size:13px">{e(h)}</th>'
                for h, n in zip(heads, numeric, strict=True)
            )
            trs = []
            for row in shown:
                cells = [cell(part.view, c, row.get(c)) for c in part.columns]
                text.append(" | ".join(cells))
                tds = "".join(
                    f'<td style="padding:4px 10px 4px 0;border-bottom:1px solid #f0f1f3;'
                    f'font-size:13px;text-align:{"right" if n else "left"}">{e(v)}</td>'
                    for v, n in zip(cells, numeric, strict=True)
                )
                trs.append(f"<tr>{tds}</tr>")
            body.append(
                '<table style="border-collapse:collapse;width:100%">'
                f"<thead><tr>{th}</tr></thead><tbody>{''.join(trs)}</tbody></table>"
            )
            if len(part.rows) > len(shown):
                rest = (
                    "all of them are in the attached workbook."
                    if attach
                    else "open the dashboard for all of them."
                )
                more = f"First {len(shown)} of {len(part.rows)} rows; {rest}"
                text.append(more)
                body.append(f'<p style="{muted}">{e(more)}</p>')
        for note in part.notes:
            text.append(f"Note: {note}")
            body.append(f'<p style="{muted};font-style:italic;margin:4px 0">{e(note)}</p>')
    footer = (
        f"Sent by Prism for {owner}, who scheduled this report {when_text}. "
        "To stop receiving it, ask them or a workspace admin."
    )
    text += ["", "--", footer]
    body.append(
        f'<p style="{muted};margin-top:28px;border-top:1px solid #e5e7eb;padding-top:12px">'
        f"{e(footer)}</p>"
    )
    document = (
        '<!doctype html><html><body style="margin:0;padding:24px;background:#f9fafb">'
        '<div style="max-width:680px;margin:0 auto;background:#fff;border:1px solid #e5e7eb;'
        "border-radius:8px;padding:24px;font-family:-apple-system,Segoe UI,Roboto,Helvetica,"
        f'Arial,sans-serif;color:#111827">{"".join(body)}</div></body></html>'
    )
    attachment = None
    if attach is not None:
        name = re.sub(r"[^\w\- ]+", "", content.name).strip() or "Dashboard"
        attachment = (f"{name} {at:%Y-%m-%d}.xlsx", attach, XLSX)
    return Report(subject, "\n".join(text) + "\n", document, attachment)


def link(svc: Any, dashboard_id: str, params: Iterable[tuple[str, str]]) -> str:
    pairs = list(params)
    query = f"?{urlencode(pairs)}" if pairs else ""
    return f"{svc.settings.base_url.rstrip('/')}/dashboards/{dashboard_id}{query}"


def build(svc: Any, s: Session, a: Actor, r: ReportSchedule, now: datetime) -> Report:
    d = s.get(Dashboard, r.dashboard_id)
    if d is None:
        raise NotFound("Dashboard not found")
    params = [(str(k), str(v)) for k, v in r.params]
    content = collect(svc, s, a, d, params)
    owner = s.get(User, r.owner_id) if r.owner_id else None
    owner_label = owner.email if owner else "a former member"
    xlsx = (
        workbook(content, by=f"{owner_label} (emailed report)", at=now)
        if r.attach_workbook
        else None
    )
    return compose(
        content,
        subject=r.subject,
        link=link(svc, d.id, params),
        when_text=describe(_when(r)),
        owner=owner_label,
        at=now.astimezone(ZoneInfo(r.timezone)),
        attach=xlsx,
    )


# ----------------------------------------------------------------------
# Sending
# ----------------------------------------------------------------------


@dataclass(frozen=True)
class Outcome:
    status: str  # sent | partial | failed
    sent: int
    error: str | None = None


def deliver(svc: Any, report: Report, to: list[str], cfg: email.SmtpSettings) -> Outcome:
    """One message per recipient, so they do not see each other and one refusal stops none."""
    sent, errors = 0, []
    for addr in to:
        try:
            msg = email.message(
                cfg,
                [addr],
                report.subject,
                report.text,
                report.html,
                attachments=[report.attachment] if report.attachment else (),
            )
            email.send(cfg, msg)
            sent += 1
        except email.EmailError as exc:
            errors.append(f"{addr}: {exc}")
    if not errors:
        return Outcome("sent", sent)
    status = "partial" if sent else "failed"
    detail = "; ".join(errors[:3]) + (f"; and {len(errors) - 3} more" if len(errors) > 3 else "")
    return Outcome(status, sent, detail)


def owner_actor(
    s: Session, owner_id: str | None, workspace_id: str, what: str = "report"
) -> Actor | None:
    """Who a report or alert runs as: its owner, if they may still explore the workspace."""
    user = s.get(User, owner_id) if owner_id else None
    if user is None or not user.is_active:
        return None
    role = s.scalar(
        select(Membership.role).where(
            Membership.user_id == user.id, Membership.workspace_id == workspace_id
        )
    )
    if role is None or Role(role) not in _EXPLORE_ROLES:
        return None
    return Actor(
        user_id=user.id,
        label=f"{user.email} ({what})",
        workspace_id=workspace_id,
        role=Role(role),
        via="system",
    )


def send_now(svc: Any, a: Actor, report_id: str, *, only_me: bool) -> dict[str, Any]:
    """Send a report at once: to everyone on it, or only to the person asking (a preview).

    A preview changes nothing on the schedule; a full send is recorded as its last run."""
    from server.services.licensing import require_feature

    a.require("explore")
    now = utcnow()
    with svc.db.transaction() as s:
        r = _get(s, a, report_id)
        require_feature(svc, s, FEATURE)
        cfg = email.load(s, svc.secret_key)
        if cfg is None:
            raise BadRequest(
                "Mail is not set up: the instance owner sets it under Settings → Email"
            )
        me = s.get(User, a.user_id) if a.user_id else None
        if only_me and me is None:
            raise BadRequest("Previews go to a person; an API key has no address")
        to = [me.email] if only_me and me is not None else list(r.recipients)
        report = build(svc, s, a, r, now)
        subject = r.subject
    outcome = deliver(svc, report, to, cfg)
    with svc.db.transaction() as s:
        r = _get(s, a, report_id)
        if not only_me:
            r.last_run_at, r.last_status, r.last_error = now, outcome.status, outcome.error
        audit.record(
            s,
            a,
            "report.send",
            target_type="dashboard",
            target_id=r.dashboard_id,
            description=(
                f"Sent the emailed report “{subject}” "
                + ("to themselves as a preview" if only_me else f"to {outcome.sent} of {len(to)}")
            ),
            details={
                "report": r.id,
                "via": "preview" if only_me else "manual",
                "status": outcome.status,
                "sent": outcome.sent,
            },
        )
    if outcome.status == "failed":
        raise BadRequest(f"The report was not sent. {outcome.error}")
    return {"status": outcome.status, "sent": outcome.sent, "to": len(to), "error": outcome.error}


def _pause(s: Session, r: ReportSchedule, reason: str) -> None:
    r.enabled = False
    r.next_run_at = None
    r.lease_until = r.lease_token = None
    r.last_run_at = utcnow()
    r.last_status = "failed"
    r.last_error = reason
    audit.record(
        s,
        None,
        "report.failed",
        target_type="dashboard",
        target_id=r.dashboard_id,
        description=f"The emailed report “{r.subject}” was paused: {reason}",
        details={"report": r.id, "via": "schedule"},
        workspace_id=r.workspace_id,
    )


def _run_one(svc: Any, report_id: str, token: str, now: datetime) -> None:
    from server.services.licensing import current_state

    with svc.db.transaction() as s:
        r = s.get(ReportSchedule, report_id)
        if r is None or r.lease_token != token:
            return
        if FEATURE not in current_state(svc, s).plan.features:
            _pause(s, r, "Email reports are not included in the current plan.")
            return
        actor = owner_actor(s, r.owner_id, r.workspace_id)
        if actor is None:
            _pause(
                s,
                r,
                "The person who scheduled it can no longer explore this workspace; "
                "someone who can must save it again.",
            )
            return
        outcome: Outcome | None = None
        report: Report | None = None
        cfg: email.SmtpSettings | None = None
        try:
            cfg = email.load(s, svc.secret_key)
            if cfg is None:
                outcome = Outcome("failed", 0, "Mail is not set up (Settings → Email)")
            else:
                report = build(svc, s, actor, r, now)
        except PrismError as exc:  # mail settings unreadable, a chart that cannot run, …
            outcome = Outcome("failed", 0, str(exc))
        recipients = list(r.recipients)
    if outcome is None and report is not None and cfg is not None:
        outcome = deliver(svc, report, recipients, cfg)
    assert outcome is not None
    _record(svc, report_id, token, outcome, actor)


def _record(svc: Any, report_id: str, token: str, outcome: Outcome, actor: Actor | None) -> None:
    with svc.db.transaction() as s:
        r = s.get(ReportSchedule, report_id)
        if r is None or r.lease_token != token:
            return  # changed or removed while it ran: the new settings stand
        r.lease_until = r.lease_token = None
        r.last_run_at = utcnow()
        r.last_status, r.last_error = outcome.status, outcome.error
        r.failures = r.failures + 1 if outcome.status == "failed" else 0
        r.next_run_at = next_run(_when(r), utcnow())
        audit.record(
            s,
            actor,
            "report.send" if outcome.status != "failed" else "report.failed",
            target_type="dashboard",
            target_id=r.dashboard_id,
            description=(
                f"Sent the emailed report “{r.subject}” to {outcome.sent} of {len(r.recipients)}"
                if outcome.status != "failed"
                else f"The emailed report “{r.subject}” was not sent: {outcome.error}"
            ),
            details={
                "report": r.id,
                "via": "schedule",
                "status": outcome.status,
                "sent": outcome.sent,
            },
            workspace_id=r.workspace_id,
        )
        if r.failures >= MAX_FAILURES:
            _pause(s, r, f"It failed {r.failures} times in a row. Last error: {outcome.error}")


def run_due(svc: Any, now: datetime | None = None, limit: int = 10) -> int:
    """Send up to ``limit`` reports that are due. Returns how many ran."""
    now = now or utcnow()
    with svc.db.transaction() as s:
        due = s.scalars(
            select(ReportSchedule.id)
            .where(
                ReportSchedule.enabled.is_(True),
                ReportSchedule.next_run_at <= now,
                or_(ReportSchedule.lease_until.is_(None), ReportSchedule.lease_until < now),
            )
            .order_by(ReportSchedule.next_run_at)
            .limit(limit)
        ).all()
    ran = 0
    for report_id in due:
        token = new_id()
        with svc.db.transaction() as s:
            claimed_at = utcnow()
            claimed = s.execute(
                update(ReportSchedule)
                .where(
                    ReportSchedule.id == report_id,
                    ReportSchedule.enabled.is_(True),
                    ReportSchedule.next_run_at <= now,
                    or_(
                        ReportSchedule.lease_until.is_(None),
                        ReportSchedule.lease_until < claimed_at,
                    ),
                )
                .values(lease_until=claimed_at + LEASE, lease_token=token)
            )
            if getattr(claimed, "rowcount", 0) != 1:
                continue  # another process took it
        try:
            _run_one(svc, report_id, token, now)
        except Exception:  # a bug must not stop the other reports or keep the lease
            log.exception("Emailed report %s failed", report_id)
            _record(svc, report_id, token, Outcome("failed", 0, "Internal error"), None)
        ran += 1
    return ran
