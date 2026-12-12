"""Data alerts: email people when a KPI crosses a threshold.

An alert watches one KPI chart: its latest value, or its change from the period it is
compared with, above or below a number. It is checked when the chart's dataset gets new data,
and at least hourly (a KPI's latest full period moves with the calendar). Only a crossing sends
mail: ``state`` remembers which side of the threshold the KPI was on, so a KPI that stays below
it sends one email, not one an hour; optionally another says when it is back.

Thresholds are in the units people see: 25 means 25% for a percentage KPI, and a change is a
percent change (percentage points for a percentage KPI), negative for a fall. Like emailed
reports, an alert runs with its owner's access and checks are claimed with a lease, so several
processes sharing a database never send the same email twice.
"""

from __future__ import annotations

import html
import logging
import math
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import or_, select, update
from sqlalchemy.orm import Session

from core.clock import utcnow
from core.errors import PrismError
from presentation.render.format import format_number
from presentation.render.svg_renderer import kpi_figures
from presentation.spec.view_spec import EncodingChannel, MarkType, NumberFormat, ViewSpec
from server.db.models import Alert, Chart, Dataset, User, new_id
from server.errors import BadRequest, NotFound
from server.services import audit, email, reports
from server.services.artifacts import parse_specs
from server.services.context import Actor

log = logging.getLogger("prism.alerts")

MEASURES = ("value", "change")
OPERATORS = ("above", "below")
CHECK_EVERY = timedelta(hours=1)
LEASE = timedelta(minutes=10)
MAX_FAILURES = 5
MAX_THRESHOLD = 1e15
FEATURE = "alerts"


# ----------------------------------------------------------------------
# Reading a KPI
# ----------------------------------------------------------------------


@dataclass(frozen=True)
class Units:
    label: str  # "Revenue"
    unit: str  # "%" for a percentage KPI
    change_unit: str  # "%" or, for a percentage KPI, " pp"
    can_change: bool  # the KPI compares periods, so it has a change to watch


@dataclass(frozen=True)
class Reading:
    """What a KPI shows now, in the units people see (25 for 25%)."""

    label: str
    period: str | None  # "Oct 2026", for a KPI over time
    value: float | None
    value_text: str  # "182,201", "25.0%", or "no value"
    change: float | None
    change_text: str  # "+12.4%", "-3.0 pp", or ""
    compared_with: str | None  # the period the change is from: "Sep 2026", or "Oct 2025"
    unit: str
    change_unit: str
    can_change: bool


def units(view: ViewSpec) -> Units:
    ye = view.encoding_for(EncodingChannel.Y)
    label = ((ye.label if ye else None) or None) or view.title or (ye.field if ye else "") or "KPI"
    pct = view.number_format == NumberFormat.PERCENT
    over_time = view.encoding_for(EncodingChannel.X) is not None
    return Units(label, "%" if pct else "", " pp" if pct else "%", bool(view.compare and over_time))


def _number(v: Any) -> float | None:
    if v is None or isinstance(v, bool):
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def _change(value: float | None, previous: float | None, pct: bool) -> float | None:
    """Percentage points for a percentage, else the relative change in %; none from zero."""
    if value is None or previous is None:
        return None
    if pct:
        return (value - previous) * 100
    return (value - previous) / abs(previous) * 100 if previous != 0 else None


def _latest(
    view: ViewSpec, rows: list[dict[str, Any]], u: Units
) -> tuple[float | None, str | None, str | None, float | None]:
    """A KPI over time: its latest value, period, the period compared with, and the change."""
    fig = kpi_figures(view, rows)
    if fig is None:
        return None, None, None, None
    change = _change(fig.value, fig.previous, u.unit == "%") if u.can_change else None
    return fig.value, fig.period, fig.compared_with or None, change


def read(view: ViewSpec, rows: list[dict[str, Any]]) -> Reading:
    """The KPI's latest value and its change, as its tile shows them."""
    if view.mark != MarkType.KPI:
        raise BadRequest("Alerts watch KPI charts, and this chart is no longer a KPI")
    u = units(view)
    pct = u.unit == "%"
    raw: float | None
    period: str | None = None
    compared_with: str | None = None
    change: float | None = None
    if view.encoding_for(EncodingChannel.X) is not None:
        raw, period, compared_with, change = _latest(view, rows, u)
    else:
        ye = view.encoding_for(EncodingChannel.Y)
        raw = _number(rows[0].get(ye.field)) if rows and ye else None
    value_text = (
        format_number(raw, view.number_format, locale=view.locale, currency=view.currency)
        if raw is not None
        else "no value"
    )
    return Reading(
        label=u.label,
        period=period,
        value=raw * 100 if raw is not None and pct else raw,
        value_text=value_text,
        change=change,
        change_text=f"{change:+.1f}{u.change_unit.strip()}" if change is not None else "",
        compared_with=compared_with,
        unit=u.unit,
        change_unit=u.change_unit,
        can_change=u.can_change,
    )


def measured(r: Reading, measure: str) -> float | None:
    return r.change if measure == "change" else r.value


def crossed(value: float, operator: str, threshold: float) -> bool:
    return value > threshold if operator == "above" else value < threshold


def number_text(x: float) -> str:
    """A threshold as typed: 50000 → "50,000", 12.5 → "12.5", -10 → "-10"."""
    return f"{x:,.4f}".rstrip("0").rstrip(".")


def describe(measure: str, operator: str, threshold: float, u: Units) -> str:
    """ "Revenue is below 50,000", "the change in Margin is above 2 pp"."""
    if measure == "change":
        return f"the change in {u.label} is {operator} {number_text(threshold)}{u.change_unit}"
    return f"{u.label} is {operator} {number_text(threshold)}{u.unit}"


def _capital(text: str) -> str:
    return text[:1].upper() + text[1:]


# ----------------------------------------------------------------------
# Alerts as entered
# ----------------------------------------------------------------------


def _view(chart: Chart) -> ViewSpec:
    return parse_specs(chart.query_spec, chart.view_spec)[1]


def _chart(s: Session, a: Actor, chart_id: str) -> Chart:
    chart = s.get(Chart, chart_id)
    if chart is None or chart.workspace_id != a.workspace_id:
        raise NotFound("Chart not found")
    return chart


def _get(s: Session, a: Actor, alert_id: str) -> Alert:
    al = s.get(Alert, alert_id)
    if al is None or al.workspace_id != a.workspace_id:
        raise NotFound("Alert not found")
    return al


def clean(body: dict[str, Any], u: Units) -> dict[str, Any]:
    """Check an alert as entered; raise BadRequest saying what to fix."""
    measure = body.get("measure") or "value"
    if measure not in MEASURES:
        raise BadRequest("Watch the KPI's value or its change")
    if measure == "change" and not u.can_change:
        raise BadRequest(
            "This KPI is not compared with an earlier period, so it has no change to watch: "
            "set *Compare with* on the chart first"
        )
    operator = body.get("operator")
    if operator not in OPERATORS:
        raise BadRequest("Choose above or below")
    threshold = body.get("threshold")
    if (
        isinstance(threshold, bool)
        or not isinstance(threshold, (int, float))
        or not math.isfinite(threshold)
        or abs(threshold) > MAX_THRESHOLD
    ):
        raise BadRequest("Enter the threshold as a number")
    return {
        "measure": measure,
        "operator": operator,
        "threshold": float(threshold),
        "recipients": reports.clean_recipients(body.get("recipients"), "An alert"),
        "notify_recovery": bool(body.get("notify_recovery", True)),
        "enabled": bool(body.get("enabled", True)),
    }


def out(al: Alert, chart: Chart) -> dict[str, Any]:
    u = units(_view(chart))
    return {
        "id": al.id,
        "chart_id": al.chart_id,
        "measure": al.measure,
        "operator": al.operator,
        "threshold": al.threshold,
        "recipients": list(al.recipients),
        "notify_recovery": al.notify_recovery,
        "enabled": al.enabled,
        "description": _capital(describe(al.measure, al.operator, al.threshold, u)),
        "state": al.state,
        "last_value": al.last_value,
        "last_text": al.last_text,
        "last_checked_at": al.last_checked_at,
        "last_notified_at": al.last_notified_at,
        "last_error": al.last_error,
        "owner_id": al.owner_id,
        "created_at": al.created_at,
    }


def list_alerts(s: Session, a: Actor, chart_id: str) -> tuple[Chart, list[Alert]]:
    a.require("explore")
    chart = _chart(s, a, chart_id)
    rows = s.scalars(
        select(Alert).where(Alert.chart_id == chart.id).order_by(Alert.created_at)
    ).all()
    return chart, list(rows)


def current(svc: Any, s: Session, a: Actor, chart: Chart) -> Reading:
    """What the KPI shows now, to the person (or the alert's owner) asking."""
    r = svc.artifacts.render_chart(s, a, chart)
    return read(r.view, list(r.outcome.result.rows))


def _apply(al: Alert, a: Actor, fields: dict[str, Any]) -> None:
    """Save as entered; the next scheduler round checks it afresh (and mails if it is over)."""
    for k, v in fields.items():
        setattr(al, k, v)
    al.owner_id = a.user_id  # it runs with the access of whoever saved it last
    al.state = "unknown"
    al.last_value = al.last_text = al.last_error = None
    al.data_version = None
    al.last_checked_at = None
    al.failures = 0
    al.lease_until = al.lease_token = None


def create(svc: Any, s: Session, a: Actor, chart_id: str, body: dict[str, Any]) -> Alert:
    from server.services.licensing import require_feature

    a.require("explore")
    chart = _chart(s, a, chart_id)
    require_feature(svc, s, FEATURE)
    view = _view(chart)
    if view.mark != MarkType.KPI:
        raise BadRequest("Alerts watch KPI charts: make this chart a KPI to set one")
    u = units(view)
    fields = clean(body, u)
    al = Alert(workspace_id=a.workspace_id, chart_id=chart.id)
    _apply(al, a, fields)
    s.add(al)
    s.flush()
    audit.record(
        s,
        a,
        "alert.create",
        target_type="chart",
        target_id=chart.id,
        description=f"Set an alert on “{chart.name}”: "
        + describe(al.measure, al.operator, al.threshold, u),
        details={"alert": al.id, "recipients": len(al.recipients)},
    )
    return al


def update_alert(svc: Any, s: Session, a: Actor, alert_id: str, body: dict[str, Any]) -> Alert:
    from server.services.licensing import require_feature

    a.require("explore")
    al = _get(s, a, alert_id)
    chart = _chart(s, a, al.chart_id)
    fields = clean(body, units(_view(chart)))
    if fields["enabled"]:
        require_feature(svc, s, FEATURE)  # pausing one stays possible on any plan
    _apply(al, a, fields)
    audit.record(
        s,
        a,
        "alert.update",
        target_type="chart",
        target_id=chart.id,
        description=f"Changed an alert on “{chart.name}”" + ("" if al.enabled else " (paused)"),
        details={"alert": al.id},
    )
    return al


def delete(s: Session, a: Actor, alert_id: str) -> Chart:
    a.require("explore")
    al = _get(s, a, alert_id)
    chart = _chart(s, a, al.chart_id)
    audit.record(
        s,
        a,
        "alert.delete",
        target_type="chart",
        target_id=chart.id,
        description=f"Removed an alert on “{chart.name}”",
        details={"alert": al.id},
    )
    s.delete(al)
    return chart


# ----------------------------------------------------------------------
# The message
# ----------------------------------------------------------------------


def chart_link(svc: Any, chart_id: str) -> str:
    return f"{svc.settings.base_url.rstrip('/')}/charts/{chart_id}"


def compose(
    kind: str,
    *,
    what: str,
    reading: Reading,
    chart_name: str,
    link: str,
    owner: str,
    notify_recovery: bool,
) -> reports.Report:
    """The email for a crossing: ``kind`` "triggered", or "recovered" (back on the other side)."""
    now = f"{reading.value_text}" + (f" in {reading.period}" if reading.period else "")
    if reading.change_text:
        now += f" ({reading.change_text} vs {reading.compared_with})"
    if kind == "triggered":
        subject = f"Alert: {what}"
        lead = f"{_capital(what)}: {reading.label} is {now}."
        after = "You will get another email when it is back. " if notify_recovery else ""
    else:
        subject = f"Back to normal: no longer {what}"
        lead = f"{reading.label} is {now}, so it is no longer true that {what}."
        after = ""
    footer = (
        f"You get this email because {owner} set an alert on “{chart_name}” in Prism. "
        f"{after}To change or stop it, open the chart and click Alerts."
    )
    text = f"{lead}\n\nOpen the chart: {link}\n\n{footer}\n"
    h = html.escape
    colour = "#b42318" if kind == "triggered" else "#067647"
    page = (
        '<div style="font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif;'
        'color:#1f2937;max-width:560px">'
        f'<p style="font-size:13px;color:{colour};font-weight:600;margin:0 0 6px">'
        f"{'Alert' if kind == 'triggered' else 'Back to normal'}</p>"
        f'<p style="font-size:15px;margin:0 0 12px">{h(lead)}</p>'
        f'<p style="font-size:26px;font-weight:700;margin:0 0 16px;color:{colour}">'
        f"{h(reading.value_text)}"
        + (
            ' <span style="font-size:14px;font-weight:500;color:#6b7280">'
            f"{h(reading.period)}</span>"
            if reading.period
            else ""
        )
        + "</p>"
        f'<p style="margin:0 0 20px"><a href="{h(link, quote=True)}" style="background:#6d5dfc;'
        'color:#fff;padding:8px 14px;border-radius:6px;text-decoration:none">Open the chart</a></p>'
        f'<p style="font-size:12px;color:#6b7280">{h(footer)}</p></div>'
    )
    return reports.Report(subject, text, page, None)


# ----------------------------------------------------------------------
# Checks
# ----------------------------------------------------------------------


@dataclass
class Check:
    """What one check found, decided inside the transaction, recorded after any mail."""

    data_version: str | None = None
    state: str | None = None  # the new state; None leaves it (no value, or an error)
    value: float | None = None
    text: str | None = None
    notify: str | None = None  # "triggered" | "recovered"
    message: reports.Report | None = None
    cfg: email.SmtpSettings | None = None
    recipients: tuple[str, ...] = ()
    error: str | None = None
    outcome: reports.Outcome | None = None


def _pause(s: Session, al: Alert, reason: str) -> None:
    al.enabled = False
    al.lease_until = al.lease_token = None
    al.last_checked_at = utcnow()
    al.last_error = reason
    chart = s.get(Chart, al.chart_id)
    audit.record(
        s,
        None,
        "alert.failed",
        target_type="chart",
        target_id=al.chart_id,
        description=f"An alert on “{chart.name if chart else al.chart_id}” was paused: {reason}",
        details={"alert": al.id},
        workspace_id=al.workspace_id,
    )


def _judge(al: Alert, reading: Reading, check: Check) -> None:
    """Where the KPI stands against the threshold, and which email, if any, that calls for."""
    value = measured(reading, al.measure)
    if value is None:
        check.text = (
            f"No change: no data for {reading.compared_with or 'the period compared with'}"
            if al.measure == "change" and reading.value is not None
            else "The KPI has no value"
        )
        return
    hit = crossed(value, al.operator, al.threshold)
    check.value = value
    check.text = reading.value_text + (f" in {reading.period}" if reading.period else "")
    if al.measure == "change":
        check.text += f" ({reading.change_text})"
    check.state = "triggered" if hit else "ok"
    if hit and al.state != "triggered":
        check.notify = "triggered"
    elif not hit and al.state == "triggered" and al.notify_recovery:
        check.notify = "recovered"


def _decide(svc: Any, s: Session, al: Alert, actor: Actor, chart: Chart) -> Check:
    ds = s.get(Dataset, chart.dataset_id)
    check = Check(data_version=ds.current_version_id if ds else None)
    try:
        reading = current(svc, s, actor, chart)
        _judge(al, reading, check)
        if check.notify is None:
            return check
        cfg = email.load(s, svc.secret_key)
    except PrismError as exc:  # the chart no longer runs or is no longer a KPI; bad mail settings
        check.error = str(exc)
        return check
    if cfg is None:
        check.error = "Mail is not set up (Settings → Email)"
        return check
    owner = s.get(User, al.owner_id) if al.owner_id else None
    check.message = compose(
        check.notify,
        what=describe(al.measure, al.operator, al.threshold, units(_view(chart))),
        reading=reading,
        chart_name=chart.name,
        link=chart_link(svc, chart.id),
        owner=owner.name if owner else "someone",
        notify_recovery=al.notify_recovery,
    )
    check.recipients = tuple(al.recipients)
    check.cfg = cfg
    return check


def _check_one(svc: Any, alert_id: str, token: str) -> None:
    from server.services.licensing import current_state

    with svc.db.transaction() as s:
        al = s.get(Alert, alert_id)
        if al is None or al.lease_token != token:
            return
        if FEATURE not in current_state(svc, s).plan.features:
            _pause(s, al, "Data alerts are not included in the current plan.")
            return
        actor = reports.owner_actor(s, al.owner_id, al.workspace_id, "alert")
        if actor is None:
            _pause(
                s,
                al,
                "The person who set it can no longer explore this workspace; "
                "someone who can must save it again.",
            )
            return
        chart = s.get(Chart, al.chart_id)
        if chart is None:
            return
        check = _decide(svc, s, al, actor, chart)
    if check.message is not None and check.cfg is not None:
        check.outcome = reports.deliver(check.message, list(check.recipients), check.cfg)
        if check.outcome.status == "failed":
            check.error = f"The email was not sent. {check.outcome.error}"
    _record(svc, alert_id, token, check, actor)


def _record(svc: Any, alert_id: str, token: str, check: Check, actor: Actor | None) -> None:
    now = utcnow()
    with svc.db.transaction() as s:
        al = s.get(Alert, alert_id)
        if al is None or al.lease_token != token:
            return  # changed or removed while it ran: the new settings stand
        al.lease_until = al.lease_token = None
        al.last_checked_at = now
        al.data_version = check.data_version
        chart = s.get(Chart, al.chart_id)
        name = chart.name if chart else al.chart_id
        if check.error:
            # The state is left as it was, so a crossing not mailed is mailed at the next check.
            al.failures += 1
            al.last_error = check.error
            if check.notify:
                audit.record(
                    s,
                    actor,
                    "alert.failed",
                    target_type="chart",
                    target_id=al.chart_id,
                    description=f"An alert on “{name}” could not be sent: {check.error}",
                    details={"alert": al.id},
                    workspace_id=al.workspace_id,
                )
            if al.failures >= MAX_FAILURES:
                _pause(s, al, f"It failed {al.failures} times in a row. Last error: {check.error}")
            return
        al.failures = 0
        al.last_error = check.outcome.error if check.outcome else None
        al.last_text = check.text
        if check.state is not None:
            al.state, al.last_value = check.state, check.value
        if check.notify and check.outcome:
            al.last_notified_at = now
            audit.record(
                s,
                actor,
                f"alert.{check.notify}",
                target_type="chart",
                target_id=al.chart_id,
                description=(
                    f"Alert on “{name}” "
                    + ("went off" if check.notify == "triggered" else "is back to normal")
                    + f" ({check.text}); emailed {check.outcome.sent} of {len(al.recipients)}"
                ),
                details={"alert": al.id, "status": check.outcome.status},
                workspace_id=al.workspace_id,
            )


def run_due(svc: Any, now: datetime | None = None, limit: int = 20) -> int:
    """Check up to ``limit`` alerts whose data changed or that were not checked for an hour."""
    now = now or utcnow()
    with svc.db.transaction() as s:
        due = s.scalars(
            select(Alert.id)
            .join(Chart, Chart.id == Alert.chart_id)
            .join(Dataset, Dataset.id == Chart.dataset_id)
            .where(
                Alert.enabled.is_(True),
                or_(Alert.lease_until.is_(None), Alert.lease_until < now),
                or_(
                    Alert.last_checked_at.is_(None),
                    Alert.last_checked_at < now - CHECK_EVERY,
                    Alert.data_version != Dataset.current_version_id,
                ),
            )
            .order_by(Alert.last_checked_at.asc().nulls_first())
            .limit(limit)
        ).all()
    ran = 0
    for alert_id in due:
        token = new_id()
        with svc.db.transaction() as s:
            claimed_at = utcnow()
            claimed = s.execute(
                update(Alert)
                .where(
                    Alert.id == alert_id,
                    Alert.enabled.is_(True),
                    or_(Alert.lease_until.is_(None), Alert.lease_until < claimed_at),
                )
                .values(lease_until=claimed_at + LEASE, lease_token=token)
            )
            if getattr(claimed, "rowcount", 0) != 1:
                continue  # another process took it
        try:
            _check_one(svc, alert_id, token)
        except Exception:  # a bug must not stop the other alerts or keep the lease
            log.exception("Alert %s failed", alert_id)
            _record(svc, alert_id, token, Check(error="Internal error"), None)
        ran += 1
    return ran


def reading_out(r: Reading) -> dict[str, Any]:
    return asdict(r)
