"""What each job type does. Later phases add theirs here (e.g. "invoice.extract" in A4).

A handler gets a JobContext and returns a small JSON-able result (shown on the Jobs tab).
Raising an exception fails the attempt; the queue retries it.
"""

import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from sqlalchemy.orm import Session

from app.ai import einvoice_qr
from app.ai.factory import get_extractor
from app.core.config import Settings
from app.core.users import CompanyContext
from app.integrations.bc.factory import get_bc_client
from app.integrations.erp.factory import get_erp_writer
from app.integrations.gsp.factory import get_gst_portal, get_gstr2b_source
from app.integrations.storage.factory import get_storage
from app.jobs import queue
from app.jobs.queue import ClaimedJob
from app.services import audit, escalation
from app.services.approvals import posting
from app.services.approvals import service as approvals
from app.services.bc_sync import webhooks
from app.services.bc_sync.sync import BcSync, load_connection
from app.services.invoices.extraction import DEFER_SECONDS, extract_document
from app.services.itc import service as itc
from app.services.matching.service import match_invoice, requeue_waiting
from app.services.msme import service as msme
from app.services.validation.service import validate_invoice


@dataclass(frozen=True)
class JobContext:
    session: Session
    settings: Settings
    company: CompanyContext
    job: ClaimedJob


Handler = Callable[[JobContext], Any]
HANDLERS: dict[str, Handler] = {}

# Repeating jobs created by seed_local: (name, job type, payload); interval from settings.
SCHEDULES: tuple[tuple[str, str, dict[str, Any]], ...] = (
    ("bc-sync", "bc.sync", {"mode": "delta"}),
)

# Repeating jobs the worker creates by itself if missing: name, job type, payload, seconds.
ALWAYS_SCHEDULES: tuple[tuple[str, str, dict[str, Any], int], ...] = (
    ("approvals-catch-up", "approvals.catch_up", {}, 300),
    ("exceptions-escalate", "exceptions.escalate", {}, 900),
    ("msme-check", "msme.check", {}, 3600),
    ("gstr2b-auto", "gstr2b.auto", {}, 86400),
    ("bc-webhooks", "bc.webhooks", {}, 6 * 3600),
    ("bc-sync-full", "bc.sync", {"mode": "full"}, 86400),
    ("email-poll", "email.poll", {}, 300),  # invoices by email (MAIL_PROVIDER); off = no-op
    ("notify-send", "notify.send", {}, 120),  # retries of email notifications (NOTIFY_PROVIDER)
)


def handler(job_type: str) -> Callable[[Handler], Handler]:
    def register(fn: Handler) -> Handler:
        HANDLERS[job_type] = fn
        return fn

    return register


@handler("bc.sync")
def bc_sync(ctx: JobContext) -> dict[str, Any]:
    connection = load_connection(
        ctx.session, ctx.settings.sp_tenant_code, ctx.settings.sp_company_name
    )
    if connection is None:
        raise RuntimeError("Company not set up: run scripts\\seed_local.ps1")
    mode = ctx.job.payload.get("mode", "delta")
    summary = BcSync(
        ctx.session,
        get_bc_client(ctx.settings),
        connection,
        bank_hash_key=ctx.settings.bank_hash_key_bytes(),
    ).run("full" if mode == "full" else "delta")
    result: dict[str, Any] = {
        "mode": summary.mode,
        "ok": summary.ok,
        "written": sum(s.records_written for s in summary.steps),
        "warnings": sum(len(s.warnings) for s in summary.steps),
    }
    if summary.ok:  # new receipts may let waiting invoices match now
        result["rematch"] = requeue_waiting(ctx.session, ctx.company)
        result["msme"] = msme.check(ctx.session, ctx.company)  # payments may close deadlines
    if ctx.job.payload.get("reason") == "webhook":
        result["resources"] = ctx.job.payload.get("resources", [])
    if result["written"] or not summary.ok or summary.mode == "full":
        # (an empty delta run, e.g. every 15 minutes, isn't worth an activity entry)
        audit.record(
            ctx.session,
            audit.system_actor(ctx.company, "job"),
            "bc.sync",
            "erp_connection",
            connection.id,
            after=result,
        )
    if not summary.ok:
        failed = next(s for s in summary.steps if s.status == "failed")
        raise RuntimeError(f"BC sync failed at {failed.step}: {failed.error}")
    return result


@handler("email.poll")
def email_poll(ctx: JobContext) -> dict[str, Any]:
    """Reads the invoice mailbox (MAIL_PROVIDER): allowed attachments become documents."""
    from app.integrations.mail.factory import get_mailbox
    from app.services import email_intake

    mailbox = get_mailbox(ctx.settings)
    if mailbox is None:
        return {"skipped": "MAIL_PROVIDER=none"}
    return email_intake.poll(
        ctx.session,
        ctx.company,
        mailbox,
        get_storage(ctx.settings),
        email_intake.Rules.from_settings(ctx.settings),
        ctx.settings.mail_batch_size,
    )


@handler("notify.send")
def notify_send(ctx: JobContext) -> dict[str, Any]:
    """Sends the queued email notifications (NOTIFY_PROVIDER). Queued as soon as one is
    written; the repeating run every 2 minutes tries failed sends again (3 times)."""
    from app.integrations.mail.factory import get_sender
    from app.services import notifications

    sender = get_sender(ctx.settings)
    if sender is None:
        return {"skipped": "NOTIFY_PROVIDER=none"}
    return notifications.send_queued(ctx.session, sender, ctx.settings)


@handler("invoice.extract")
def invoice_extract(ctx: JobContext) -> dict[str, Any]:
    """Reads an uploaded document with the AI (AI_PROVIDER) and saves the invoice to review.

    Over the Azure daily page limit (B1) the document waits: the same job is queued again
    for an hour later, until the next day's allowance starts.
    """
    document_id = uuid.UUID(str(ctx.job.payload["document_id"]))
    result = extract_document(
        ctx.session,
        storage=get_storage(ctx.settings),
        extractor=get_extractor(ctx.settings),
        company=ctx.company,
        document_id=document_id,
        bank_key=ctx.settings.bank_hash_key_bytes(),
        qr_keys=einvoice_qr.load_keys(ctx.settings.einvoice_qr_keys),
        daily_page_cap=ctx.settings.azure_di_daily_page_cap,
    )
    if "deferred" in result:
        hour = int(time.time() // DEFER_SECONDS)  # a new key each hour: never deduped away
        queue.enqueue(
            ctx.session,
            "invoice.extract",
            dict(ctx.job.payload),
            company_id=ctx.company.company_id,
            dedupe_key=f"invoice.extract.deferred:{document_id}:{hour}",
            delay_seconds=DEFER_SECONDS,
        )
    return result


@handler("invoice.validate")
def invoice_validate(ctx: JobContext) -> dict[str, Any]:
    """GST, duplicate and bank-change checks on a submitted invoice; opens exceptions."""
    return validate_invoice(
        ctx.session,
        ctx.company,
        uuid.UUID(str(ctx.job.payload["invoice_id"])),
        gst_portal=get_gst_portal(ctx.settings),
        cache_hours=ctx.settings.gstin_cache_hours,
    )


@handler("invoice.match")
def invoice_match(ctx: JobContext) -> dict[str, Any]:
    """3-way match against PO lines and goods receipts; opens variance exceptions."""
    return match_invoice(ctx.session, ctx.company, uuid.UUID(str(ctx.job.payload["invoice_id"])))


@handler("outbox.send")
def outbox_send(ctx: JobContext) -> dict[str, Any]:
    """Posts an approved invoice / debit note to BC (purchase invoice / credit memo)."""
    return posting.send(
        ctx.session,
        ctx.company,
        uuid.UUID(str(ctx.job.payload["message_id"])),
        get_erp_writer(ctx.settings),
        final_attempt=ctx.job.attempts >= ctx.job.max_attempts,
    )


@handler("approvals.catch_up")
def approvals_catch_up(ctx: JobContext) -> dict[str, Any]:
    """Creates missing approvals, debit notes and postings (every 5 minutes)."""
    return approvals.catch_up(ctx.session, ctx.company)


@handler("bc.webhooks")
def bc_webhooks(ctx: JobContext) -> dict[str, Any]:
    """Keeps BC's change notifications alive (every 6 hours; B0). Polling only without a URL."""
    if not webhooks.webhooks_enabled(ctx.settings):
        return {"skipped": "BC_MODE isn't sandbox or BC_WEBHOOK_URL is empty: polling only"}
    connection = load_connection(
        ctx.session, ctx.settings.sp_tenant_code, ctx.settings.sp_company_name
    )
    if connection is None:
        raise RuntimeError("Company not set up: run scripts\\seed_local.ps1")
    client = get_bc_client(ctx.settings)
    report = webhooks.ensure_subscriptions(ctx.session, ctx.settings, connection, client)  # type: ignore[arg-type]
    if report["failed"]:
        raise RuntimeError(
            "Webhook subscriptions failed for "
            + ", ".join(report["failed"])
            + ": is scripts\\run_webhook.ps1 running and the tunnel up?"
        )
    return report


@handler("exceptions.escalate")
def exceptions_escalate(ctx: JobContext) -> dict[str, Any]:
    """Overdue exceptions go to the AP manager, then the finance head (every 15 minutes)."""
    return escalation.run(ctx.session, ctx.company)


@handler("msme.check")
def msme_check(ctx: JobContext) -> dict[str, Any]:
    """MSME pay-by dates, warnings 7 days ahead, closes paid ones (hourly)."""
    return msme.check(ctx.session, ctx.company)


@handler("gstr2b.auto")
def gstr2b_auto(ctx: JobContext) -> dict[str, Any]:
    """From the 15th, fetches and reconciles last month's GSTR-2B (daily)."""
    return itc.auto_fetch(ctx.session, ctx.company, get_gstr2b_source(ctx.settings))


@handler("test.echo")
def test_echo(ctx: JobContext) -> dict[str, Any]:
    """Does nothing but succeed: proves the worker runs (Jobs tab, "Run test job")."""
    return {"echo": ctx.job.payload.get("message", "hello"), "attempt": ctx.job.attempts}


@handler("test.fail")
def test_fail(ctx: JobContext) -> None:
    """Always fails: shows retries and the Retry button (Jobs tab, "Run failing test job")."""
    raise RuntimeError(
        f"Deliberate test failure (attempt {ctx.job.attempts} of {ctx.job.max_attempts})"
    )
