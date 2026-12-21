"""The worker: a separate program (scripts\\run_worker.ps1) that runs background jobs.

Loop: enqueue due schedules -> claim one job -> run its handler -> mark the result.
Each step has its own transaction, so a crash in a handler never loses the queue state.
Stop with Ctrl+C: the current job finishes first.
"""

import json
import logging
import os
import socket
import time
from collections.abc import Callable

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.users import CompanyContext, load_company
from app.jobs import queue
from app.jobs.handlers import ALWAYS_SCHEDULES, HANDLERS, JobContext
from app.rules.service import seed_default_rules
from app.services import audit

INSERT_SCHEDULE_IF_MISSING = """
INSERT INTO pay.job_schedule (name, job_type, payload, interval_seconds)
VALUES (:name, :job_type, CAST(:payload AS jsonb), :seconds)
ON CONFLICT (name) DO NOTHING
"""

log = logging.getLogger("smart_payables.worker")


class Worker:
    def __init__(
        self, settings: Settings, session_factory: Callable[[], Session], poll_seconds: float = 2.0
    ) -> None:
        self.settings = settings
        self.session_factory = session_factory
        self.poll_seconds = poll_seconds
        self.worker_id = f"{socket.gethostname()}:{os.getpid()}"
        self._stop = False

    def company(self, session: Session) -> CompanyContext:
        company = load_company(session, self.settings.sp_tenant_code, self.settings.sp_company_name)
        if company is None:
            raise RuntimeError("Company not set up: run scripts\\seed_local.ps1 first")
        return company

    def ensure_setup(self) -> None:
        """At start: rule templates that changed become new default versions, and repeating
        jobs this version needs are created (existing ones are left as they are)."""
        with self.session_factory() as session:
            seed_default_rules(session)
            for name, job_type, payload, seconds in ALWAYS_SCHEDULES:
                if job_type == "email.poll" and self.settings.mail_provider == "none":
                    continue  # email intake off: no empty job every 5 minutes
                if job_type == "notify.send" and self.settings.notify_provider == "none":
                    continue
                session.execute(
                    text(INSERT_SCHEDULE_IF_MISSING),
                    {
                        "name": name,
                        "job_type": job_type,
                        "payload": json.dumps(payload),
                        "seconds": seconds,
                    },
                )
            session.commit()

    def run_forever(self) -> None:
        log.info("Worker %s started (Ctrl+C to stop)", self.worker_id)
        try:
            self.ensure_setup()
        except Exception as exc:  # e.g. database not migrated yet: the loop below reports it
            log.error("Worker setup problem: %s", exc)
        try:
            while not self._stop:
                try:
                    busy = self.run_once()
                except Exception as exc:  # e.g. database down or company not seeded: keep trying
                    log.error("Worker problem: %s (trying again in 30 s)", exc)
                    time.sleep(30)
                    continue
                if not busy:
                    time.sleep(self.poll_seconds)
        except KeyboardInterrupt:
            log.info("Worker stopped")

    def run_once(self) -> bool:
        """Runs at most one job. Returns False when there was nothing to do."""
        with self.session_factory() as session:
            company = self.company(session)
            started = queue.enqueue_due_schedules(session, company.company_id)
            session.commit()
        for name in started:
            log.info("Schedule %s: job queued", name)

        with self.session_factory() as session:
            job = queue.claim_next(session, self.worker_id)
            session.commit()
        if job is None:
            return False

        log.info(
            "Running %s (%s, attempt %s/%s)", job.job_type, job.id, job.attempts, job.max_attempts
        )
        try:
            handler = HANDLERS.get(job.job_type)
            if handler is None:
                raise RuntimeError(f"No handler for job type {job.job_type!r}")
            with self.session_factory() as session:
                result = handler(JobContext(session, self.settings, company, job))
                session.commit()
            with self.session_factory() as session:
                queue.mark_succeeded(session, job.id, result)
                session.commit()
            log.info("Done %s", job.job_type)
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"
            with self.session_factory() as session:
                final = queue.mark_failed(session, job, error)
                if final:
                    audit.record(
                        session,
                        audit.system_actor(company, "job"),
                        "job.failed",
                        "job",
                        job.id,
                        after={"job_type": job.job_type, "attempts": job.attempts, "error": error},
                    )
                session.commit()
            log.warning("%s %s: %s", "Failed" if final else "Will retry", job.job_type, error)
        return True
