"""Dashboards emailed on a schedule."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends
from fastapi.responses import Response
from pydantic import BaseModel, Field

from server.api.deps import actor, services
from server.container import Services
from server.services import email, reports
from server.services.context import Actor

router = APIRouter(prefix="/api/v1", tags=["reports"])


class ReportIn(BaseModel):
    subject: str = Field(min_length=1, max_length=200)
    recipients: list[str] = Field(max_length=100)
    frequency: Literal["daily", "weekly", "monthly"]
    weekday: int | None = Field(default=None, ge=0, le=6)
    day: int | None = Field(default=None, ge=1, le=28)
    hour: int = Field(ge=0, le=23)
    timezone: str = Field(default="UTC", max_length=64)
    params: list[list[str]] = Field(default_factory=list, max_length=reports.MAX_PARAMS)
    attach_workbook: bool = True
    enabled: bool = True


class SendIn(BaseModel):
    only_me: bool = False


@router.get("/dashboards/{dashboard_id}/reports")
def list_reports(
    dashboard_id: str, a: Actor = Depends(actor), svc: Services = Depends(services)
) -> dict[str, Any]:
    """The dashboard's emailed reports, whether mail is set up, and whether the plan has them."""
    from server.services.licensing import current_state

    with svc.db.transaction() as s:
        items = [reports.out(s, r) for r in reports.list_reports(s, a, dashboard_id)]
        return {
            "reports": items,
            "mail_configured": email.is_configured(s),
            "available": reports.FEATURE in current_state(svc, s).plan.features,
        }


@router.post("/dashboards/{dashboard_id}/reports", status_code=201)
def create_report(
    dashboard_id: str,
    body: ReportIn,
    a: Actor = Depends(actor),
    svc: Services = Depends(services),
) -> dict[str, Any]:
    with svc.db.transaction() as s:
        return reports.out(s, reports.create(svc, s, a, dashboard_id, body.model_dump()))


@router.put("/reports/{report_id}")
def update_report(
    report_id: str, body: ReportIn, a: Actor = Depends(actor), svc: Services = Depends(services)
) -> dict[str, Any]:
    with svc.db.transaction() as s:
        return reports.out(s, reports.update_report(svc, s, a, report_id, body.model_dump()))


@router.delete("/reports/{report_id}", status_code=204)
def delete_report(
    report_id: str, a: Actor = Depends(actor), svc: Services = Depends(services)
) -> Response:
    with svc.db.transaction() as s:
        reports.delete(s, a, report_id)
    return Response(status_code=204)


@router.post("/reports/{report_id}/send")
def send_report(
    report_id: str,
    body: SendIn | None = None,
    a: Actor = Depends(actor),
    svc: Services = Depends(services),
) -> dict[str, Any]:
    """Send now: to everyone on the report, or (``only_me``) to yourself as a preview."""
    return reports.send_now(svc, a, report_id, only_me=bool(body and body.only_me))
