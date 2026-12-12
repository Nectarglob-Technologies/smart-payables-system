# Smart Payables System

India AP compliance and control layer for Microsoft Dynamics 365 Business Central:
GST checks, GSTR-2B / ITC protection, duplicate and bank-fraud controls, matching,
debit notes, exceptions and approvals.

**Current stage:** A1, local foundation (everything runs on this laptop).

## Folders

| Folder | Holds |
|---|---|
| `backend/` | Python API (FastAPI), a self-contained uv project: `pyproject.toml`, `uv.lock`, `.venv`, `.env`, migrations, tests |
| `frontend/` | React web app (Vite + Fluent UI) |
| `scripts/` | PowerShell commands for everyday work |
| `sql/` | Database and role creation scripts (the baseline schema) |
| `docs/` | Project notes |

## First-time setup (Windows)

Needs: Git, uv, Node.js LTS, PostgreSQL with the `smart_payables` database already
created by the `sql\` scripts (`scripts\db_setup.ps1` does that on a new machine).

```powershell
cd C:\Projects\smart-payables-system
Set-ExecutionPolicy -Scope CurrentUser RemoteSigned      # once per Windows user
Get-ChildItem -Recurse -Filter *.ps1 | Unblock-File      # once, after extracting a ZIP

scripts\setup.ps1          # uv sync (backend\.venv + uv.lock), backend\.env, npm install
notepad backend\.env       # set DB_APP_PASSWORD and DB_OWNER_PASSWORD
scripts\migrate.ps1        # records the baseline (your schema already exists)
scripts\test.ps1           # fast tests
scripts\test.ps1 -Integration   # + tests against your local database
```

## Everyday commands

| Command | Does |
|---|---|
| `scripts\run_api.ps1` | API at http://localhost:8000 (docs at /docs) |
| `scripts\run_web.ps1` | Web app at http://localhost:5173 (start the API first, in another window) |
| `scripts\test.ps1` | Tests (`-Integration` adds the database tests) |
| `scripts\lint.ps1` | ruff + mypy (`-Fix` to auto-fix) |
| `scripts\migrate.ps1` | Apply database migrations (`-Show` for the current version) |

Run a single Python command in the backend environment: `cd backend; uv run python ...`.
Add a package: `cd backend; uv add <package>` (updates `pyproject.toml` and `uv.lock`; commit both).

## Rules

- Money is always `Decimal` (`app.core.money`), never `float`.
- The app connects as `pay_app`; migrations as `pay_owner`. Table changes only through Alembic.
- Outside services (storage, AI, later BC/GSP/queue) are used only through their interfaces in
  `app/integrations` and `app/ai`; `backend\.env` picks the local or real version.
- `backend\.env` holds secrets and is never committed. `uv.lock` is always committed.

## Troubleshooting

| Problem | Fix |
|---|---|
| `running scripts is disabled on this system` | `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` |
| `uv is not installed` | `winget install astral-sh.uv`, then a new PowerShell window |
| `/health/ready` says unreachable | Check `DB_*` in `backend\.env`; is PostgreSQL running? |
| `password authentication failed` in migrate | `DB_OWNER_PASSWORD` in `backend\.env` is wrong |
| Web page says API not reachable | Start `scripts\run_api.ps1` first |
