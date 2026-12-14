"""Command line for the PowerShell scripts.

uv run python -m app.cli seed-local      create our test company and its BC connection
uv run python -m app.cli sync [--full]   copy BC data into the database
"""

import argparse
import sys
import uuid

from sqlalchemy import text

from app.core.config import get_settings
from app.db.session import _session_factory
from app.integrations.bc.base import BcEntity
from app.integrations.bc.contract import missing_fields
from app.integrations.bc.factory import get_bc_client
from app.services.bc_sync import sql as q
from app.services.bc_sync.sync import BcSync, load_connection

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
        session.commit()
    print(f"Ready: company '{settings.sp_company_name}', BC mode '{settings.bc_mode}'.")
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
    for step in summary.steps:
        print(
            f"  {step.step:<20} {step.status:<10} read {step.records_read:>4}"
            f"  written {step.records_written:>4}"
        )
        for warning in step.warnings:
            print(f"      ! {warning}")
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
    args = parser.parse_args(argv)
    if args.command == "seed-local":
        return seed_local()
    if args.command == "bc-check":
        return bc_check()
    return sync(full=args.full)


if __name__ == "__main__":
    raise SystemExit(main())
