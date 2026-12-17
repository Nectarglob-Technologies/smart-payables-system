"""A9: every call the web app makes has an API endpoint (read from the source, no server).

If someone adds a button that calls a path the API doesn't have, or renames an endpoint the
web app still uses, this test names it.
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ROUTE = re.compile(r'@router\.(get|post|put|patch|delete)\("([^"]+)"')
PREFIX = re.compile(r'APIRouter\(prefix="([^"]*)"')
CALL = re.compile(
    r'(?:getJson|postJson|putJson|deleteJson|getBlob|openFile)\s*(?:<[^>]*>)?\(\s*[`"](/api/v1[^`"?]*)'
)


def _routes() -> set[str]:
    found: set[str] = set()
    for file in (ROOT / "backend" / "app" / "api").glob("*.py"):
        source = file.read_text(encoding="utf-8")
        prefix = PREFIX.search(source)
        for _, path in ROUTE.findall(source):
            found.add(_shape((prefix.group(1) if prefix else "") + path))
    return found


def _shape(path: str) -> str:
    """'/api/v1/invoices/{invoice_id}/lines' and '/api/v1/invoices/${id}/lines' look alike."""
    return re.sub(r"\$?\{[^}]*\}", "{}", path.rstrip("/"))


def _calls() -> set[str]:
    found: set[str] = set()
    for file in (ROOT / "frontend" / "src").glob("*.tsx"):
        found |= {_shape(p) for p in CALL.findall(file.read_text(encoding="utf-8"))}
    return found


def test_every_web_app_call_has_an_endpoint() -> None:
    routes, calls = _routes(), _calls()
    assert len(calls) > 20, "the pattern no longer finds the web app's API calls"
    assert calls - routes == set()
