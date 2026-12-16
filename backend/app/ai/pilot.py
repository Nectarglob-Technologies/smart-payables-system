"""Pilot: how well do we read real invoices, with Layout and with the invoice model? (B1)

A folder with the invoices and expected.csv (the right values, typed in once by a person):

    file,field,expected
    apex-778.pdf,invoice_no,INV/2026/778
    apex-778.pdf,grand_total,127440.00
    apex-778.pdf,line_count,2

    python -m app.cli ai-pilot D:\\pilot --template     writes expected.csv to fill in
    python -m app.cli ai-pilot D:\\pilot                reads every file with both models

Each Azure answer is saved under <folder>\\_azure\\<model>\\, so running it again (after a
rule change, or to print the report again) costs nothing. --fresh calls Azure again.

What is counted, per field and model:
    correct       read right, shown green (nobody needs to look)
    checked       read right, but amber/red: a person looks for nothing (a false alarm)
    caught        read wrong or missing, and amber/red: a person looks and fixes it
    silent error  read wrong, but green: nobody would look. The number that must be 0.
"""

import csv
import json
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from app.ai.base import ExtractedInvoice
from app.services.invoices import normalize as n

GREEN = 0.9  # the review screen shows a value green from here (review.CONFIDENT)
FILE_TYPES = (".pdf", ".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp")
TEMPLATE_FIELDS = (
    "invoice_no", "invoice_date", "vendor_gstin", "buyer_gstin", "po_reference",
    "place_of_supply", "taxable_amount", "cgst_amount", "sgst_amount", "igst_amount",
    "grand_total", "irn", "line_count",
)  # fmt: skip

Outcome = Literal["correct", "checked", "caught", "silent_error"]


@dataclass(frozen=True)
class Comparison:
    file: str
    model: str
    field: str
    expected: str
    read: str | None
    confidence: float | None
    outcome: Outcome


@dataclass
class Tally:
    counts: dict[str, int] = field(default_factory=lambda: defaultdict(int))

    def add(self, outcome: Outcome) -> None:
        self.counts[outcome] += 1

    @property
    def total(self) -> int:
        return sum(self.counts.values())

    def pct(self, outcome: Outcome) -> str:
        return f"{100 * self.counts[outcome] / self.total:.0f}%" if self.total else "-"


def same_value(name: str, expected: str, read: str | None) -> bool:
    """Whether what we read means the same as the expected value (formats may differ)."""
    if read is None:
        return False
    if name in ("invoice_date", "due_date"):
        return n.parse_date(expected) is not None and n.parse_date(expected) == n.parse_date(read)
    if name.endswith("_amount") or name in ("grand_total", "round_off", "line_count"):
        a, b = n.parse_number(expected), n.parse_number(read)
        return a is not None and a == b
    if name == "place_of_supply":
        return n.state_code(expected) == n.state_code(read)
    return (n.clean_code(expected) or "").upper() == (n.clean_code(read) or "").upper()


def compare(file: str, model: str, expected: dict[str, str], result: ExtractedInvoice
            ) -> list[Comparison]:  # fmt: skip
    """One invoice read by one model, field by field (blank expected values are skipped)."""
    out: list[Comparison] = []
    for name, want in expected.items():
        if not want.strip():
            continue
        if name == "line_count":
            read: str | None = str(len(result.lines))
            confidence: float | None = 1.0
        else:
            fld = result.fields.get(name)
            read = fld.value if fld else None
            confidence = fld.confidence if fld else None
        right = same_value(name, want, read)
        green = confidence is not None and confidence >= GREEN
        outcome: Outcome = (
            ("correct" if green else "checked") if right
            else ("silent_error" if green and read is not None else "caught")
        )  # fmt: skip
        out.append(Comparison(file, model, name, want, read, confidence, outcome))
    return out


def read_expected(path: Path) -> dict[str, dict[str, str]]:
    """expected.csv -> {file: {field: value}}."""
    found: dict[str, dict[str, str]] = defaultdict(dict)
    with path.open(encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            name = (row.get("file") or "").strip()
            if name and (row.get("field") or "").strip():
                found[name][row["field"].strip()] = (row.get("expected") or "").strip()
    return dict(found)


def write_template(folder: Path) -> Path:
    """expected.csv with one row per invoice and field, to fill in (never overwritten)."""
    path = folder / "expected.csv"
    if path.exists():
        raise FileExistsError(f"{path} exists already: delete or rename it first")
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["file", "field", "expected"])
        for file in invoice_files(folder):
            for name in TEMPLATE_FIELDS:
                writer.writerow([file.name, name, ""])
    return path


def invoice_files(folder: Path) -> list[Path]:
    return sorted(p for p in folder.iterdir() if p.suffix.lower() in FILE_TYPES)


def cached_answer(folder: Path, model: str, file: Path) -> Path:
    return folder / "_azure" / model / f"{file.name}.json"


def save_answer(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, default=str), encoding="utf-8")


def report(comparisons: Iterable[Comparison], models: list[str]) -> list[str]:
    """The printed report: per field, each model side by side; then the totals."""
    rows = list(comparisons)
    by_field: dict[tuple[str, str], Tally] = defaultdict(Tally)
    by_model: dict[str, Tally] = defaultdict(Tally)
    for c in rows:
        by_field[(c.field, c.model)].add(c.outcome)
        by_model[c.model].add(c.outcome)
    fields = sorted({c.field for c in rows}, key=lambda f: (
        TEMPLATE_FIELDS.index(f) if f in TEMPLATE_FIELDS else 99, f))  # fmt: skip
    lines = ["Right first time (green and correct) per field; silent errors in brackets", ""]
    lines.append(f"{'field':<18}" + "".join(f"{m:>24}" for m in models))
    for name in fields:
        cells = []
        for model in models:
            t = by_field[(name, model)]
            errors = t.counts["silent_error"]
            cells.append(f"{t.pct('correct')} ({errors})" if t.total else "-")
        lines.append(f"{name:<18}" + "".join(f"{c:>24}" for c in cells))
    lines += ["", "Totals"]
    for model in models:
        t = by_model[model]
        lines.append(
            f"  {model:<18} {t.total} values: correct {t.pct('correct')}, "
            f"false alarms {t.counts['checked']}, caught {t.counts['caught']}, "
            f"SILENT ERRORS {t.counts['silent_error']}"
        )
    silent = [c for c in rows if c.outcome == "silent_error"]
    if silent:
        lines += ["", "Silent errors (read wrong but shown green): fix these rules first"]
        lines += [f"  {c.model:<18} {c.file}: {c.field} read {c.read!r}, should be {c.expected!r}"
                  for c in silent]  # fmt: skip
    return lines


def write_details(path: Path, comparisons: Iterable[Comparison]) -> None:
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["file", "model", "field", "expected", "read", "confidence", "outcome"])
        for c in comparisons:
            confidence = "" if c.confidence is None else f"{c.confidence:.2f}"
            writer.writerow(
                [c.file, c.model, c.field, c.expected, c.read or "", confidence, c.outcome]
            )
