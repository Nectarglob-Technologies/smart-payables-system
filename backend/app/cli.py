"""Command line for the PowerShell scripts.

uv run python -m app.cli seed-local      test company, BC connection, demo users, rules, schedules
uv run python -m app.cli sync [--full]   copy BC data into the database
uv run python -m app.cli worker          run background jobs until Ctrl+C
uv run python -m app.cli reset-local     empty all local data (keeps tables and reference data)
uv run python -m app.cli make-samples    write the sample invoice PDFs to samples\\invoices
uv run python -m app.cli fake-bc receive PO-1004 40   fake BC only: goods received in BC
uv run python -m app.cli bc-quality      what in the synced BC data needs fixing (B0)
uv run python -m app.cli bc-posting-check   is BC ready for creating purchase invoices (B6a)
uv run python -m app.cli bc-webhooks [status|ensure|remove]   BC change notifications (B0)
uv run python -m app.cli ai-pilot D:\\pilot [--template] [--fresh]   reading accuracy (B1)
uv run python -m app.cli ai-replay [--limit 20]   read saved Azure answers again, free (B1)
uv run python -m app.cli fake-mail BC A [--from x@y] [--file F] [--logo] [--bad x.exe]
                                          test emails into the fake invoice mailbox
"""

import argparse
import logging
import sys
import uuid
from pathlib import Path

from sqlalchemy import create_engine, text

from app.core.config import BACKEND_DIR, get_settings
from app.core.users import load_company, seed_demo_users
from app.db.session import _session_factory
from app.integrations.bc.base import BcEntity
from app.integrations.bc.contract import missing_fields
from app.integrations.bc.factory import fake_changes_file, get_bc_client
from app.jobs.handlers import SCHEDULES
from app.jobs.queue import save_schedule
from app.jobs.worker import Worker
from app.rules.service import seed_default_rules
from app.services.bc_sync import sql as q
from app.services.bc_sync.sync import BcSync, load_connection
from app.services.matching.service import requeue_waiting

NIL = uuid.UUID(int=0)


def seed_local() -> int:
    """Creates (or updates) tenant, company and BC connection from backend/.env. Safe to rerun."""
    settings = get_settings()
    sandbox = settings.bc_mode == "sandbox"
    with _session_factory()() as session:
        tenant_id = session.execute(
            text(q.SEED_TENANT),
            {"code": settings.sp_tenant_code, "name": "Local development"},
        ).scalar_one()
        company_id = session.execute(
            text(q.SEED_COMPANY),
            {
                "tenant_id": tenant_id,
                "name": settings.sp_company_name,
                "legal_name": settings.sp_company_name,
                "pan": "AABCS1234K",
            },
        ).scalar_one()
        session.execute(
            text(q.SEED_CONNECTION),
            {
                "company_id": company_id,
                "environment_name": settings.bc_environment if sandbox else "fake",
                "erp_tenant_id": uuid.UUID(settings.bc_tenant_id)
                if sandbox and _is_uuid(settings.bc_tenant_id)
                else None,
                "erp_company_id": NIL,  # BC's company id is looked up by name on each sync
                "base_url": "https://api.businesscentral.dynamics.com" if sandbox else "fake://bc",
                "auth_client_id": uuid.UUID(settings.bc_client_id)
                if sandbox and _is_uuid(settings.bc_client_id)
                else NIL,
                "secret_ref": "BC_CLIENT_SECRET",
            },
        )
        company = load_company(session, settings.sp_tenant_code, settings.sp_company_name)
        if company is None:  # can't happen: the company was just created
            raise RuntimeError("Company was not created")
        users = seed_demo_users(session, company)
        seed_default_rules(session)
        minutes = settings.bc_sync_interval_minutes
        for name, job_type, payload in SCHEDULES:
            if job_type == "bc.sync" and minutes <= 0:
                session.execute(
                    text("UPDATE pay.job_schedule SET enabled = false WHERE name = :n"), {"n": name}
                )
                continue
            save_schedule(session, name, job_type, max(minutes, 1) * 60, payload)
        session.commit()
    print(f"Ready: company '{settings.sp_company_name}', BC mode '{settings.bc_mode}'.")
    print(f"       {users} demo users, default rules, BC sync every {minutes} min (worker).")
    return 0


def worker() -> int:
    settings = get_settings()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    Worker(settings, _session_factory(), poll_seconds=settings.worker_poll_seconds).run_forever()
    return 0


# Everything our app writes. tenant CASCADE empties companies, users, BC copies, invoices,
# audit log...; reference data (states, GST rates, HSN codes) has no link to a tenant and stays.
RESET_TABLES = ("pay.tenant", "pay.gstin_lookup", "pay.job", "pay.job_schedule")


def reset_local(yes: bool) -> int:
    """Empties the local database. Uses pay_owner: the app role can't truncate (audit log)."""
    settings = get_settings()
    if settings.app_env != "local":
        print("reset-local only runs when APP_ENV=local.", file=sys.stderr)
        return 1
    if not yes:
        answer = input(f"Delete ALL data in database '{settings.db_name}'? Type yes: ")
        if answer.strip().lower() != "yes":
            print("Nothing deleted.")
            return 1
    engine = create_engine(settings.database_url(owner=True))
    with engine.begin() as conn:
        conn.execute(text(f"TRUNCATE {', '.join(RESET_TABLES)} RESTART IDENTITY CASCADE"))
    engine.dispose()
    changes = fake_changes_file(settings)
    if changes.exists():
        changes.unlink()
    print("Local data deleted. Next: scripts\\seed_local.ps1, then scripts\\sync_bc.ps1")
    return 0


def sync(full: bool) -> int:
    settings = get_settings()
    with _session_factory()() as session:
        connection = load_connection(session, settings.sp_tenant_code, settings.sp_company_name)
        if connection is None:
            print("Company not set up yet: run scripts\\seed_local.ps1 first.", file=sys.stderr)
            return 1
        client = get_bc_client(settings)
        print(f"Syncing from {client.describe()} ({'full' if full else 'changes only'})")
        summary = BcSync(
            session, client, connection, bank_hash_key=settings.bank_hash_key_bytes()
        ).run("full" if full else "delta")
        company = load_company(session, settings.sp_tenant_code, settings.sp_company_name)
        if summary.ok and company is not None:
            waiting = requeue_waiting(session, company)
            session.commit()
            if waiting:
                print(f"  {waiting} invoice(s) waiting for goods will be matched again (worker)")
    for step in summary.steps:
        print(
            f"  {step.step:<20} {step.status:<10} read {step.records_read:>4}"
            f"  written {step.records_written:>4}"
        )
        for warning in step.warnings:
            print(f"      ! {warning}")
        for reason, count in step.ignored.items():
            print(f"      - ignored on purpose: {count} {reason}")
        if step.error:
            print(f"      ERROR {step.error}")
    print("OK" if summary.ok else "FAILED: see the error above")
    return 0 if summary.ok else 1


def bc_check() -> int:
    """Reads each connector API and reports count, contract gaps and one sample record.
    Needs no database: useful as the very first test of a new BC connection."""
    settings = get_settings()
    try:
        client = get_bc_client(settings)
    except Exception as exc:
        print(f"Can't create the BC client: {exc}", file=sys.stderr)
        return 1
    print(f"Checking {client.describe()}")
    problems = 0
    for entity in BcEntity:
        try:
            records = list(client.fetch(entity))
        except Exception as exc:
            problems += 1
            print(f"  FAIL {entity}: {exc}")
            continue
        gaps = sorted({name for r in records for name in missing_fields(entity, r)})
        state = "WARN" if gaps else "OK  "
        problems += 1 if gaps else 0
        print(f"  {state} {entity:<24} {len(records):>4} record(s)")
        if gaps:
            print(f"       missing fields: {', '.join(gaps)}")
        if records:
            sample = {k: records[0][k] for k in list(records[0])[:8]}
            print(f"       first: {sample}")
    print("OK" if problems == 0 else f"{problems} problem(s): send this output to the team")
    return 0 if problems == 0 else 1


def fake_bc_receive(order_no: str, qty: str, line_no: int) -> int:
    """Pretends stores posted a goods receipt in BC. The next sync brings it in."""
    from decimal import Decimal, InvalidOperation

    from app.integrations.bc.fake import FakeBcClient

    settings = get_settings()
    if settings.bc_mode != "fake":
        print("Only with BC_MODE=fake: in real BC, post the receipt in BC itself.", file=sys.stderr)
        return 1
    try:
        amount = Decimal(qty)
        number = FakeBcClient(changes_file=fake_changes_file(settings)).receive(
            order_no.upper(), amount, line_no
        )
    except (InvalidOperation, KeyError, ValueError) as exc:
        print(f"Not done: {exc}", file=sys.stderr)
        return 1
    print(f"Receipt {number}: {amount} received on {order_no.upper()} line {line_no}.")
    print("Next: scripts\\sync_bc.ps1 (waiting invoices are then matched again by the worker)")
    return 0


def fake_bc_fail_next(count: int) -> int:
    """The next posting(s) to the fake BC fail: to see retries and the posting-failed exception."""
    from app.integrations.bc.fake import FakeBcClient

    settings = get_settings()
    if settings.bc_mode != "fake":
        print("Only with BC_MODE=fake.", file=sys.stderr)
        return 1
    FakeBcClient(changes_file=fake_changes_file(settings)).fail_next_postings(count)
    print(f"The next {count} posting(s) to the fake BC will fail.")
    return 0


def fake_bc_pay(invoice_no: str, amount: str | None) -> int:
    """Pretends finance paid a posted invoice in BC. The next sync brings the payment in."""
    from decimal import Decimal, InvalidOperation

    from app.integrations.bc.fake import FakeBcClient

    settings = get_settings()
    if settings.bc_mode != "fake":
        print("Only with BC_MODE=fake: in real BC, post the payment in BC itself.", file=sys.stderr)
        return 1
    try:
        value = Decimal(amount) if amount else None
        posted_no = FakeBcClient(changes_file=fake_changes_file(settings)).pay(invoice_no, value)
    except (InvalidOperation, KeyError, ValueError) as exc:
        print(f"Not done: {exc}", file=sys.stderr)
        return 1
    print(f"Paid {value if value is not None else 'in full'}: {invoice_no} ({posted_no}).")
    print("Next: scripts\\sync_bc.ps1 (the payment shows on the MSME tab)")
    return 0


def bc_posting_check() -> int:
    """B6a: is BC ready for Smart Payables to create purchase invoices? Read only."""
    from app.services.bc_sync import posting_check

    settings = get_settings()
    with _session_factory()() as session:
        connection = load_connection(session, settings.sp_tenant_code, settings.sp_company_name)
        if connection is None:
            print("Company not set up yet: run scripts\\seed_local.ps1 first.", file=sys.stderr)
            return 1
        checks = posting_check.check(session, settings, connection.company_id)
    marks = {"ok": "OK   ", "info": "info ", "warning": "WARN ", "error": "ERROR"}
    for c in checks:
        print(f"  {marks[c['level']]} {c['title']}")
        if c["level"] != "ok" or c["code"] == "post_mode":
            print(f"        {c['detail']}")
    errors = sum(1 for c in checks if c["level"] == "error")
    print(f"{errors} problem(s) to fix before posting." if errors else "Ready for posting.")
    return 1 if errors else 0


def bc_quality() -> int:
    """Data-quality report on the synced BC data (B0). Read only."""
    from app.services.bc_sync import quality

    settings = get_settings()
    with _session_factory()() as session:
        connection = load_connection(session, settings.sp_tenant_code, settings.sp_company_name)
        if connection is None:
            print("Company not set up yet: run scripts\\seed_local.ps1 first.", file=sys.stderr)
            return 1
        data = quality.report(session, connection.company_id)
    totals = data["totals"]
    print(
        f"Synced: {totals['vendors']} vendors, {totals['items']} items, "
        f"{totals['open_orders']} open orders, {totals['receipts']} receipts, "
        f"{totals['company_gstins']} GSTIN(s) of our company"
    )
    for check in data["checks"]:
        mark = {"error": "ERROR", "warning": "WARN ", "info": "info "}[check["severity"]]
        state = "OK   " if check["count"] == 0 else mark
        print(f"  {state} {check['title']}: {check['count']}")
        if check["count"]:
            print(f"        why: {check['why']}")
            for example in check["examples"]:
                print(f"        - {example}")
            if check["count"] > len(check["examples"]):
                print(f"        … and {check['count'] - len(check['examples'])} more")
    print(f"{data['errors']} error(s), {data['warnings']} warning(s). Fix them in BC, then sync.")
    return 1 if data["errors"] else 0


def bc_webhooks(action: str) -> int:
    """Webhook subscriptions in BC (B0): status / ensure (create or renew) / remove."""
    from app.services.bc_sync import webhooks

    settings = get_settings()
    if settings.bc_mode != "sandbox":
        print("Webhooks need BC_MODE=sandbox (the fake BC is read directly).", file=sys.stderr)
        return 1
    client = get_bc_client(settings)
    with _session_factory()() as session:
        connection = load_connection(session, settings.sp_tenant_code, settings.sp_company_name)
        if connection is None:
            print("Company not set up yet: run scripts\\seed_local.ps1 first.", file=sys.stderr)
            return 1
        try:
            if action == "remove":
                removed = webhooks.remove_subscriptions(session, connection, client)  # type: ignore[arg-type]
                session.commit()
                print(f"Removed {removed} subscription(s). The regular sync keeps running.")
                return 0
            if action == "ensure":
                report = webhooks.ensure_subscriptions(session, settings, connection, client)  # type: ignore[arg-type]
                session.commit()
                for line in report["subscriptions"]:
                    extra = line.get("error") or line.get("expires") or ""
                    print(f"  {line['entity']:<24} {line['action']:<8} {extra}")
                print("OK" if not report["failed"] else "FAILED: see the errors above")
                return 0 if not report["failed"] else 1
        except webhooks.WebhookSetupError as exc:
            print(str(exc), file=sys.stderr)
            return 1
    company = client.company_id().lower()  # type: ignore[attr-defined]
    subscriptions = [
        sub
        for sub in client.list_subscriptions()  # type: ignore[attr-defined]
        if f"companies({company})" in str(sub.get("resource", "")).lower()
    ]
    print(f"Listener: {settings.bc_webhook_url or '(BC_WEBHOOK_URL not set: polling only)'}")
    if not subscriptions:
        print("No webhook subscriptions in BC for this company.")
    for sub in subscriptions:
        entity = str(sub.get("resource", "")).rstrip("/").rsplit("/", 1)[-1]
        expires, url = sub.get("expirationDateTime"), sub.get("notificationUrl")
        print(f"  {entity:<24} expires {expires}  -> {url}")
    return 0


def make_samples(out: Path, copies: list[str] | None = None) -> int:
    """Writes one PDF per sample invoice (docs\\test_scenarios.md). Same files every time.
    B4b: --copy F BC G writes fresh copies with new invoice numbers (to test again)."""
    from datetime import datetime

    from app.samples.invoices import SAMPLES, fresh_copy, render

    out.mkdir(parents=True, exist_ok=True)
    if copies:
        unknown = [c for c in copies if c.upper() not in SAMPLES]
        if unknown:
            print(f"Unknown sample(s): {', '.join(unknown)}. Known: {', '.join(SAMPLES)}")
            return 1
        folder = out / "copies"
        folder.mkdir(exist_ok=True)
        stamp = datetime.now().strftime("%H%M%S")
        for index, code in enumerate(copies, start=1):
            sample = fresh_copy(SAMPLES[code.upper()], f"{stamp}{index}")
            (folder / sample.filename).write_bytes(render(sample).pdf)
            print(f"  {sample.filename:<56} invoice {sample.invoice_no}")
        print(f"{len(copies)} fresh copies in {folder}")
        return 0
    for sample in SAMPLES.values():
        (out / sample.filename).write_bytes(render(sample).pdf)
        print(f"  {sample.filename:<40} {sample.purpose}")
    print(f"{len(SAMPLES)} sample invoices in {out}")
    return 0


# ------------------------------------------------------------------ invoices by email


def fake_mail(
    codes: list[str],
    files: list[Path],
    sender: str | None,
    subject: str | None,
    logo: bool,
    extra: list[str],
    original: bool,
) -> int:
    """Writes ONE test email into the fake mailbox's inbox (MAIL_PROVIDER=fake), with sample
    invoices (fresh copies, new numbers) and/or your own files attached."""
    from datetime import datetime
    from email.message import EmailMessage
    from email.utils import format_datetime, make_msgid

    from app.integrations.bc.fake import VENDORS
    from app.samples.invoices import SAMPLES, fresh_copy, render

    settings = get_settings()
    inbox = settings.mail_fake_root / "inbox"
    inbox.mkdir(parents=True, exist_ok=True)
    unknown = [c for c in codes if c.upper() not in SAMPLES]
    if unknown:
        print(f"Unknown sample(s): {', '.join(unknown)}. Known: {', '.join(SAMPLES)}")
        return 1
    emails = {number: email for number, _, _, _, _, email in VENDORS}
    message = EmailMessage()
    message.set_content("Dear team,\n\nPlease find our invoice attached.\n\nRegards")
    stamp = datetime.now().strftime("%H%M%S")
    attached: list[str] = []
    first_vendor = None
    for index, code in enumerate(codes, start=1):
        sample = SAMPLES[code.upper()]
        if not original:
            sample = fresh_copy(sample, f"{stamp}{index}")
        first_vendor = first_vendor or sample.vendor_no
        message.add_attachment(
            render(sample).pdf, maintype="application", subtype="pdf", filename=sample.filename
        )
        attached.append(f"{sample.filename} (invoice {sample.invoice_no})")
    for path in files:
        content = path.read_bytes()
        message.add_attachment(
            content, maintype="application", subtype="octet-stream", filename=path.name
        )
        attached.append(path.name)
    for name in extra:  # files that must be refused: wrong type, renamed
        message.add_attachment(
            b"MZ\x90\x00 not an invoice" if name.lower().endswith((".exe", ".pdf")) else
            b"PK\x03\x04 zip", maintype="application", subtype="octet-stream", filename=name,
        )  # fmt: skip
        attached.append(f"{name} (not a real invoice file)")
    address = sender or emails.get(first_vendor or "", "") or "someone@unknown.example"
    message["From"] = address
    message["To"] = settings.mail_mailbox or "ap-invoices@example.com"
    message["Subject"] = subject or f"Invoice {', '.join(codes) or 'attached'}"
    message["Date"] = format_datetime(datetime.now().astimezone())
    message["Message-ID"] = make_msgid(domain="fake-mailbox.local")
    if logo:  # an inline logo in the signature: must be ignored
        png = (
            b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
            b"\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\rIDATx\x9cc\xf8"
            b"\x0f\x00\x00\x01\x01\x00\x05\x18\xd8N\x00\x00\x00\x00IEND\xaeB`\x82"
        )
        message.add_attachment(png, maintype="image", subtype="png", filename="logo.png",
                               disposition="inline", cid="<logo@fake>")  # fmt: skip
        attached.append("logo.png (inline logo)")
    path = inbox / f"{datetime.now():%Y%m%d-%H%M%S}-{stamp}.eml"
    path.write_bytes(bytes(message))
    print(f"Email from {address} in {inbox}:")
    for line in attached or ["(no attachment)"]:
        print(f"  {line}")
    print("The worker reads it within 5 minutes, or: Email intake tab -> Check mailbox now")
    return 0


# ------------------------------------------------------------------ B1: reading invoices


def ai_pilot(folder: Path, models: list[str], template: bool, fresh: bool) -> int:
    """Reads the pilot invoices with each model and compares with expected.csv."""
    from app.ai import pilot
    from app.ai.azure_di import AzureInvoiceExtractor
    from app.ai.interpret import interpret

    if not folder.is_dir():
        print(f"Folder {folder} not found")
        return 1
    if template:
        path = pilot.write_template(folder)
        print(f"Fill in {path} (one row per invoice and field), then run without --template.")
        return 0
    expected_csv = folder / "expected.csv"
    if not expected_csv.exists():
        print(f"{expected_csv} not found: run with --template first, then fill it in.")
        return 1
    expected = pilot.read_expected(expected_csv)
    files = [f for f in pilot.invoice_files(folder) if f.name in expected]
    if not files:
        print("No invoice in expected.csv matches a file in the folder.")
        return 1
    settings = get_settings()
    comparisons = []
    called = 0
    for model in models:
        extractor = None
        for file in files:
            cache = pilot.cached_answer(folder, model, file)
            if cache.exists() and not fresh:
                import json

                data = json.loads(cache.read_text(encoding="utf-8"))
            else:
                if extractor is None:
                    extractor = AzureInvoiceExtractor(
                        settings.model_copy(update={"azure_di_model": model})
                    )
                print(f"  Azure {model}: {file.name}")
                data = extractor.analyze(file.read_bytes(), filename=file.name)
                pilot.save_answer(cache, data)
                called += 1
            comparisons += pilot.compare(file.name, model, expected[file.name], interpret(data))
    print()
    for line in pilot.report(comparisons, models):
        print(line)
    details = folder / "pilot_report.csv"
    pilot.write_details(details, comparisons)
    print(f"\nEvery value: {details}. Azure calls this run: {called} (saved answers reused).")
    return 0


def ai_replay(limit: int) -> int:
    """Reads saved Azure answers again with the current rules; shows what would change.

    Nothing is changed in the database: it's for checking a rule improvement on real
    invoices without paying Azure again.
    """
    import json

    from app.ai.interpret import interpret
    from app.integrations.storage.factory import get_storage

    settings = get_settings()
    storage = get_storage(settings)
    rows_sql = text(
        "SELECT r.id, r.raw_result_blob_path, d.original_filename, i.id AS invoice_id "
        "FROM pay.extraction_run r JOIN pay.document d ON d.id = r.document_id "
        "JOIN pay.invoice i ON i.document_id = d.id "
        "WHERE r.raw_result_blob_path IS NOT NULL AND r.status = 'succeeded' "
        "ORDER BY r.started_at DESC LIMIT :limit"
    )
    fields_sql = text(
        "SELECT field_name, raw_value FROM pay.extracted_field "
        "WHERE extraction_run_id = :run_id AND invoice_line_id IS NULL"
    )
    changed = 0
    with _session_factory()() as session:
        runs = session.execute(rows_sql, {"limit": limit}).all()
        if not runs:
            print("No saved Azure answers yet (they're kept from B1 on, with AI_PROVIDER=azure).")
            return 0
        for run in runs:
            data = json.loads(storage.read(run.raw_result_blob_path).decode("utf-8"))
            now = interpret(data)
            before = {f.field_name: f.raw_value for f in session.execute(
                fields_sql, {"run_id": run.id})}  # fmt: skip
            diffs = [
                (name, before.get(name), now.fields[name].value if name in now.fields else None)
                for name in sorted(set(before) | set(now.fields))
                if name != "bank_account_no"
                and before.get(name) != (now.fields[name].value if name in now.fields else None)
            ]
            if diffs:
                changed += 1
                print(f"{run.original_filename}")
                for name, old, new in diffs:
                    print(f"    {name:<16} {old!s:<30} -> {new}")
    print(f"\n{len(runs)} invoice(s) read again, {changed} would read differently.")
    return 0


def _is_uuid(value: str) -> bool:
    try:
        uuid.UUID(value)
    except ValueError:
        return False
    return True


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.cli")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("seed-local", help="create our test company and its BC connection")
    sync_cmd = commands.add_parser("sync", help="copy BC data into the database")
    sync_cmd.add_argument("--full", action="store_true", help="read everything, not only changes")
    commands.add_parser("bc-check", help="test each BC API against the contract")
    commands.add_parser("bc-quality", help="data-quality report on the synced BC data")
    commands.add_parser("bc-posting-check", help="is BC ready for posting (B6a)")
    hooks_cmd = commands.add_parser("bc-webhooks", help="BC change notifications (webhooks)")
    hooks_cmd.add_argument(
        "action", choices=["status", "ensure", "remove"], nargs="?", default="status"
    )
    commands.add_parser("worker", help="run background jobs until Ctrl+C")
    reset_cmd = commands.add_parser("reset-local", help="delete all local data")
    reset_cmd.add_argument("--yes", action="store_true", help="don't ask for confirmation")
    samples_cmd = commands.add_parser("make-samples", help="write the sample invoice PDFs")
    samples_cmd.add_argument(
        "--out", type=Path, default=BACKEND_DIR.parent / "samples" / "invoices", help="folder"
    )
    samples_cmd.add_argument(
        "--copy", nargs="+", metavar="CODE",
        help="fresh copies with new invoice numbers, e.g. --copy BC F G X-RATE (B4b testing)",
    )  # fmt: skip
    fake_cmd = commands.add_parser("fake-bc", help="change the fake BC data (BC_MODE=fake)")
    fake_actions = fake_cmd.add_subparsers(dest="action", required=True)
    receive_cmd = fake_actions.add_parser("receive", help="post a goods receipt for a PO line")
    receive_cmd.add_argument("order", help="PO number, e.g. PO-1004")
    receive_cmd.add_argument("qty", help="quantity received, e.g. 40")
    receive_cmd.add_argument("--line", type=int, default=10000, help="BC line no. (default 10000)")
    fail_cmd = fake_actions.add_parser("fail-next-posting", help="make the next posting(s) fail")
    fail_cmd.add_argument("count", nargs="?", type=int, default=1)
    pay_cmd = fake_actions.add_parser("pay", help="pay a posted invoice in BC (MSME, A8)")
    pay_cmd.add_argument("invoice_no", help="the vendor's invoice no., e.g. SPI/2291")
    pay_cmd.add_argument("amount", nargs="?", help="default: everything still owed")
    pilot_cmd = commands.add_parser("ai-pilot", help="reading accuracy on real invoices (B1)")
    pilot_cmd.add_argument("folder", type=Path, help="folder with the invoices and expected.csv")
    pilot_cmd.add_argument("--template", action="store_true", help="write expected.csv to fill in")
    pilot_cmd.add_argument("--fresh", action="store_true", help="call Azure again (costs pages)")
    pilot_cmd.add_argument(
        "--models", default="prebuilt-layout,prebuilt-invoice", help="comma-separated"
    )
    mail_cmd = commands.add_parser("fake-mail", help="a test email into the fake mailbox")
    mail_cmd.add_argument("samples", nargs="*", help="sample codes to attach, e.g. BC A")
    mail_cmd.add_argument("--file", type=Path, action="append", default=[], help="attach a file")
    mail_cmd.add_argument("--from", dest="sender", help="sender (default: the vendor's email)")
    mail_cmd.add_argument("--subject")
    mail_cmd.add_argument("--logo", action="store_true", help="add an inline logo (ignored)")
    mail_cmd.add_argument(
        "--bad", action="append", default=[], metavar="NAME",
        help="attach a fake file that must be refused, e.g. --bad invoice.pdf.exe",
    )  # fmt: skip
    mail_cmd.add_argument(
        "--original", action="store_true", help="the original samples, not fresh copies"
    )
    replay_cmd = commands.add_parser("ai-replay", help="read saved Azure answers again (free)")
    replay_cmd.add_argument("--limit", type=int, default=20)
    args = parser.parse_args(argv)
    if args.command == "ai-pilot":
        models = [m.strip() for m in args.models.split(",") if m.strip()]
        return ai_pilot(args.folder, models, args.template, args.fresh)
    if args.command == "ai-replay":
        return ai_replay(args.limit)
    if args.command == "seed-local":
        return seed_local()
    if args.command == "bc-check":
        return bc_check()
    if args.command == "bc-quality":
        return bc_quality()
    if args.command == "bc-posting-check":
        return bc_posting_check()
    if args.command == "bc-webhooks":
        return bc_webhooks(args.action)
    if args.command == "worker":
        return worker()
    if args.command == "reset-local":
        return reset_local(args.yes)
    if args.command == "fake-bc" and args.action == "pay":
        return fake_bc_pay(args.invoice_no, args.amount)
    if args.command == "fake-bc" and args.action == "fail-next-posting":
        return fake_bc_fail_next(args.count)
    if args.command == "fake-bc":
        return fake_bc_receive(args.order, args.qty, args.line)
    if args.command == "fake-mail":
        return fake_mail(
            args.samples, args.file, args.sender, args.subject, args.logo, args.bad, args.original
        )
    if args.command == "make-samples":
        return make_samples(args.out, args.copy)
    return sync(full=args.full)


if __name__ == "__main__":
    raise SystemExit(main())
