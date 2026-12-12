"""Reads the project's sql/*.sql scripts so a migration can run them.

The scripts are written for psql. psql commands such as "\\set ON_ERROR_STOP on" are not
SQL, so they are removed here; the migration's transaction already stops on the first error.
"""

from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SQL_DIR = PROJECT_ROOT / "sql"


def load_sql_script(path: Path) -> str:
    lines = path.read_text(encoding="utf-8").splitlines()
    return "\n".join(line for line in lines if not line.lstrip().startswith("\\"))
