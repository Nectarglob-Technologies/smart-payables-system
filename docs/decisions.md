# Decisions

| # | Decision | Why |
|---|---|---|
| 1 | Product: India AP compliance and control layer on top of Business Central, not a full AP platform | BC (Payables Agent, 2026 wave 1 matching) and add-ons cover capture and basic matching; India GST, ITC and fraud controls are the gap |
| 2 | Backend in Python (FastAPI), managed with uv inside `backend\` | Team skill is Python |
| 3 | PostgreSQL database `smart_payables`, schema `pay`, roles `pay_owner` / `pay_app` / `pay_readonly` | Same server locally and on Azure; the app can't change tables or rewrite the audit log |
| 4 | Local-first: Stage A builds every feature on the laptop, Stage B moves to GitHub and Azure | Outside services sit behind interfaces with local versions, so the move is a settings change |
| 5 | Business rules in GoRules ZEN; money calculations in Python `Decimal` | Rules editable per customer; every rupee calculated in one tested place |
| 6 | Data reconciliation with pandas | Data sizes are small; team knows it |
