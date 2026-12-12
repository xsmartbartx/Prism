"""Data alerts: email when a KPI crosses a threshold."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends
from fastapi.responses import Response
from pydantic import BaseModel, Field

from core.errors import PrismError
from server.api.deps import actor, services
from server.container import Services
from server.services import alerts, email
from server.services.context import Actor

router = APIRouter(prefix="/api/v1", tags=["alerts"])


class AlertIn(BaseModel):
    measure: Literal["value", "change"] = "value"
    operator: Literal["above", "below"]
    threshold: float
    recipients: list[str] = Field(max_length=100)
    notify_recovery: bool = True
    enabled: bool = True


@router.get("/charts/{chart_id}/alerts")
def list_alerts(
    chart_id: str, a: Actor = Depends(actor), svc: Services = Depends(services)
) -> dict[str, Any]:
    """The chart's alerts, what its KPI shows now, whether mail is set up and the plan has them."""
    from server.services.licensing import current_state

    with svc.db.transaction() as s:
        chart, items = alerts.list_alerts(s, a, chart_id)
        now: dict[str, Any] | None = None
        error: str | None = None
        try:
            now = alerts.reading_out(alerts.current(svc, s, a, chart))
        except PrismError as exc:
            error = str(exc)
        return {
            "alerts": [alerts.out(al, chart) for al in items],
            "current": now,
            "current_error": error,
            "mail_configured": email.is_configured(s),
            "available": alerts.FEATURE in current_state(svc, s).plan.features,
        }


@router.post("/charts/{chart_id}/alerts", status_code=201)
def create_alert(
    chart_id: str, body: AlertIn, a: Actor = Depends(actor), svc: Services = Depends(services)
) -> dict[str, Any]:
    with svc.db.transaction() as s:
        al = alerts.create(svc, s, a, chart_id, body.model_dump())
        return alerts.out(al, alerts.list_alerts(s, a, chart_id)[0])


@router.put("/alerts/{alert_id}")
def update_alert(
    alert_id: str, body: AlertIn, a: Actor = Depends(actor), svc: Services = Depends(services)
) -> dict[str, Any]:
    with svc.db.transaction() as s:
        al = alerts.update_alert(svc, s, a, alert_id, body.model_dump())
        return alerts.out(al, alerts.list_alerts(s, a, al.chart_id)[0])


@router.delete("/alerts/{alert_id}", status_code=204)
def delete_alert(
    alert_id: str, a: Actor = Depends(actor), svc: Services = Depends(services)
) -> Response:
    with svc.db.transaction() as s:
        alerts.delete(s, a, alert_id)
    return Response(status_code=204)
