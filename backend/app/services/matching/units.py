"""Units of measure (B2): an invoice in tonnes against a PO in kilograms.

The item's own units come from BC (pay.item_unit_of_measure: MT = 1000 KG, BOX = 100 PCS).
Common units are also known without BC, within one kind (mass, count, length), so KG vs MT
converts even when the item has no MT unit in BC. Different spellings ("Kgs", "Nos.", "Ton")
are the same unit.
"""

import re
from decimal import Decimal

# Spellings -> one code
SYNONYMS: dict[str, str] = {
    "KGS": "KG", "KILO": "KG", "KILOGRAM": "KG", "KILOGRAMS": "KG",
    "GM": "G", "GMS": "G", "GRAM": "G", "GRAMS": "G",
    "TON": "MT", "TONS": "MT", "TONNE": "MT", "TONNES": "MT", "MTS": "MT", "MTON": "MT",
    "QTL": "QTL", "QUINTAL": "QTL",
    "NOS": "PCS", "NO": "PCS", "NUMBERS": "PCS", "PC": "PCS", "PIECE": "PCS", "PIECES": "PCS",
    "EA": "PCS", "EACH": "PCS", "UNIT": "PCS", "UNITS": "PCS", "UN": "PCS",
    "DOZ": "DOZEN", "DZ": "DOZEN",
    "BOXES": "BOX", "BX": "BOX",
    "MTR": "M", "MTRS": "M", "METER": "M", "METERS": "M", "METRE": "M", "METRES": "M",
    "HR": "HOUR", "HRS": "HOUR", "HOURS": "HOUR",
}  # fmt: skip

# Units of the same kind, in one reference unit per kind
STANDARD: dict[str, tuple[str, Decimal]] = {
    "KG": ("mass", Decimal(1)),
    "G": ("mass", Decimal("0.001")),
    "MT": ("mass", Decimal(1000)),
    "QTL": ("mass", Decimal(100)),
    "PCS": ("count", Decimal(1)),
    "DOZEN": ("count", Decimal(12)),
    "M": ("length", Decimal(1)),
    "CM": ("length", Decimal("0.01")),
    "MM": ("length", Decimal("0.001")),
    "HOUR": ("time", Decimal(1)),
}


def normalize(code: str | None) -> str | None:
    """'Kgs.' -> 'KG', 'Nos' -> 'PCS'; None when empty."""
    if not code:
        return None
    clean = re.sub(r"[^A-Z]", "", code.upper())
    return SYNONYMS.get(clean, clean) or None


def factor(
    from_uom: str | None, to_uom: str | None, item_units: dict[str, Decimal]
) -> Decimal | None:
    """How many `to_uom` are in one `from_uom` (1 MT -> 1000 KG = 1000). None if unknown.

    item_units: the item's units from BC, code -> base units in it (normalized codes).
    """
    a, b = normalize(from_uom), normalize(to_uom)
    if a is None or b is None or a == b:  # unknown on one side: taken as the same unit
        return Decimal(1)
    units = {normalize(k) or k: v for k, v in item_units.items()}
    if a in units and b in units:
        return units[a] / units[b]
    kind_a, kind_b = STANDARD.get(a), STANDARD.get(b)
    if kind_a and kind_b and kind_a[0] == kind_b[0]:
        return kind_a[1] / kind_b[1]
    return None
