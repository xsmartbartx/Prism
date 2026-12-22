"""Background thread for scheduled link refreshes, data alerts, emailed reports and the plan.

Prism serves with one worker per process, so a thread is enough. Each round claims due work
with a lease in the database (``links.run_due``, ``alerts.run_due``, ``reports.run_due``),
so several processes sharing a database never refresh a link or send an email twice.
Alerts run after refreshes, so new data is checked in the same round. An instance linked to
NEXORA also reads its plan again about once an hour (``nexora_plan.run_due``).
"""

from __future__ import annotations

import logging
import threading
from typing import Any

from server.services import alerts, links, nexora_plan, reports

log = logging.getLogger("prism.scheduler")


class Scheduler:
    def __init__(self, svc: Any, interval_s: float = 30.0) -> None:
        self.svc = svc
        self.interval_s = interval_s
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="prism-scheduler", daemon=True)
        self._thread.start()
        log.info(
            "Scheduler is on: refreshes, data alerts and emailed reports (checks every %.0f s)",
            self.interval_s,
        )

    def stop(self, timeout: float = 10.0) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout)

    def _run(self) -> None:
        while not self._stop.wait(self.interval_s):
            for name, run_due in (
                ("plan", nexora_plan.run_due),
                ("refresh", links.run_due),
                ("alert", alerts.run_due),
                ("report", reports.run_due),
            ):
                try:
                    # Work through a backlog in batches, but stop promptly on shutdown.
                    for _ in range(20):
                        if self._stop.is_set() or not run_due(self.svc):
                            break
                except Exception:
                    log.exception("Scheduled %s round failed", name)
