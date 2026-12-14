"""Copies Business Central master data into the smart_payables database (read-only from BC).

mapping.py  BC records -> table rows, with validation (pure Python, no database)
sql.py      the SQL statements (upserts are idempotent: run twice = same result)
sync.py     runs the steps in order and records each run in sync_run
"""
