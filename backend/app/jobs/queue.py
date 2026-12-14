"""The job queue (pay.job). The web app enqueues; the worker claims, runs and marks jobs.

Retries: a failed job waits RETRY_DELAYS[attempt] seconds and runs again, up to max_attempts;
after that it's "failed" and shows a Retry button on the Jobs tab.
"""

import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.context import to_json
from app.db import platform_sql as q

RETRY_DELAYS = (30, 120, 600, 1800)  # seconds before the 2nd, 3rd, 4th, 5th attempt


@dataclass(frozen=True)
class ClaimedJob:
    id: uuid.UUID
    company_id: uuid.UUID | None
    job_type: str
    payload: dict[str, Any]
    attempts: int
    max_attempts: int
    created_by: uuid.UUID | None


def enqueue(
    session: Session,
    job_type: str,
    payload: dict[str, Any] | None = None,
    *,
    company_id: uuid.UUID | None = None,
    created_by: uuid.UUID | None = None,
    dedupe_key: str | None = None,
    delay_seconds: int = 0,
    max_attempts: int = 3,
) -> uuid.UUID | None:
    """Adds a job. Returns its id, or None if the same dedupe_key is already waiting/running."""
    row = session.execute(
        text(q.ENQUEUE_JOB),
        {
            "company_id": company_id,
            "job_type": job_type,
            "payload": to_json(payload or {}),
            "delay_seconds": delay_seconds,
            "max_attempts": max_attempts,
            "dedupe_key": dedupe_key,
            "created_by": created_by,
        },
    ).first()
    return None if row is None else row.id


def claim_next(session: Session, worker_id: str) -> ClaimedJob | None:
    row = session.execute(text(q.CLAIM_JOB), {"worker_id": worker_id}).first()
    if row is None:
        return None
    return ClaimedJob(
        id=row.id,
        company_id=row.company_id,
        job_type=row.job_type,
        payload=dict(row.payload or {}),
        attempts=row.attempts,
        max_attempts=row.max_attempts,
        created_by=row.created_by,
    )


def mark_succeeded(session: Session, job_id: uuid.UUID, result: Any = None) -> None:
    session.execute(text(q.MARK_JOB_SUCCEEDED), {"job_id": job_id, "result": to_json(result)})


def mark_failed(session: Session, job: ClaimedJob, error: str) -> bool:
    """Schedules a retry if attempts remain; returns True if the job is now finally failed."""
    if job.attempts < job.max_attempts:
        delay = RETRY_DELAYS[min(job.attempts - 1, len(RETRY_DELAYS) - 1)]
        session.execute(
            text(q.MARK_JOB_RETRY),
            {"job_id": job.id, "delay_seconds": delay, "error": error[:4000]},
        )
        return False
    session.execute(text(q.MARK_JOB_FAILED), {"job_id": job.id, "error": error[:4000]})
    return True


def retry_failed(session: Session, job_id: uuid.UUID) -> bool:
    """Puts a failed job back in the queue (Retry button). False if it wasn't failed."""
    return session.execute(text(q.RETRY_FAILED_JOB), {"job_id": job_id}).first() is not None


def enqueue_due_schedules(session: Session, company_id: uuid.UUID | None) -> list[str]:
    """Enqueues every schedule whose time has come; returns their names."""
    started: list[str] = []
    for row in session.execute(text(q.DUE_SCHEDULES)).all():
        enqueue(
            session,
            row.job_type,
            dict(row.payload or {}),
            company_id=company_id,
            dedupe_key=f"schedule:{row.name}",
        )
        session.execute(
            text(q.ADVANCE_SCHEDULE), {"name": row.name, "interval_seconds": row.interval_seconds}
        )
        started.append(row.name)
    return started


def save_schedule(
    session: Session,
    name: str,
    job_type: str,
    interval_seconds: int,
    payload: dict[str, Any] | None = None,
) -> None:
    session.execute(
        text(q.UPSERT_SCHEDULE),
        {
            "name": name,
            "job_type": job_type,
            "payload": to_json(payload or {}),
            "interval_seconds": interval_seconds,
        },
    )
