"""The baseline migration can read the project's sql scripts."""

import pytest

from migrations.sql_loader import SQL_DIR, load_sql_script

SCRIPTS = ["02_schema.sql", "03_grants.sql", "04_reference_data.sql"]


@pytest.mark.parametrize("name", SCRIPTS)
def test_scripts_exist_and_have_no_psql_commands(name: str) -> None:
    path = SQL_DIR / name
    assert path.is_file(), f"Missing {path}: copy the sql folder into the project root"
    sql = load_sql_script(path)
    assert sql.strip()
    assert not any(line.lstrip().startswith("\\") for line in sql.splitlines())
