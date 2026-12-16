"""Builds Azure Layout results (the JSON Studio shows) for tests, without calling Azure.

Each line you add goes into "content" with its words, spans, polygons and confidence, the
same way Azure reports them. Tables and key-value pairs point at those spans. Positions are
in inches from the top-left of an A4 page, as Azure reports PDFs.
"""

from typing import Any

from app.services.bc_sync.mapping import gstin_check_char

CHAR_WIDTH = 0.08  # inches per character: rough, enough for boxes
LINE_HEIGHT = 0.16


def valid_gstin(first14: str) -> str:
    return first14 + gstin_check_char(first14)


def _poly(x: float, y: float, width: float, height: float = LINE_HEIGHT) -> list[float]:
    return [x, y, x + width, y, x + width, y + height, x, y + height]


class Layout:
    def __init__(self, *, unit: str = "inch", width: float = 8.2639, height: float = 11.6944):
        self.content = ""
        self.size = (unit, width, height)
        self.pages: list[dict[str, Any]] = []
        self.new_page()
        self.tables: list[dict[str, Any]] = []
        self.pairs: list[dict[str, Any]] = []
        self.low: dict[str, float] = {}  # word -> confidence, for blurry words

    @property
    def page(self) -> dict[str, Any]:
        return self.pages[-1]

    def new_page(self) -> None:
        unit, width, height = self.size
        self.pages.append({
            "pageNumber": len(self.pages) + 1, "width": width, "height": height, "unit": unit,
            "words": [], "lines": [], "barcodes": [],
        })  # fmt: skip

    def line(self, text: str, x: float, y: float) -> dict[str, Any]:
        """Adds one printed line; returns it (with its span) for pairs and tables."""
        if self.content:
            self.content += "\n"
        start = self.content.__len__()
        self.content += text
        cursor = 0
        for word in text.split(" "):
            if not word:
                cursor += 1
                continue
            offset = start + text.index(word, cursor)
            wx = x + (offset - start) * CHAR_WIDTH
            self.page["words"].append({
                "content": word, "span": {"offset": offset, "length": len(word)},
                "polygon": _poly(wx, y, len(word) * CHAR_WIDTH),
                "confidence": self.low.get(word, 0.99),
            })  # fmt: skip
            cursor = offset - start + len(word)
        line = {
            "content": text,
            "spans": [{"offset": start, "length": len(text)}],
            "polygon": _poly(x, y, len(text) * CHAR_WIDTH),
        }
        self.page["lines"].append(line)
        return line

    def part(self, line: dict[str, Any], text: str) -> dict[str, Any]:
        """The part of a line holding `text`, as a key, value or cell element."""
        start = line["spans"][0]["offset"] + line["content"].index(text)
        x = line["polygon"][0] + (start - line["spans"][0]["offset"]) * CHAR_WIDTH
        return {
            "content": text,
            "spans": [{"offset": start, "length": len(text)}],
            "boundingRegions": [
                {
                    "pageNumber": self.page["pageNumber"],
                    "polygon": _poly(x, line["polygon"][1], len(text) * CHAR_WIDTH),
                }
            ],
        }

    def pair(self, label: str, value: str, x: float, y: float, confidence: float = 0.95) -> None:
        """'Label value' on one line, reported as a key-value pair."""
        line = self.line(f"{label} {value}", x, y)
        self.pairs.append(
            {
                "key": self.part(line, label),
                "value": self.part(line, value),
                "confidence": confidence,
            }
        )

    def table(self, rows: list[list[str]], x: float, y: float, header_rows: int = 1) -> None:
        cells = []
        for r, row in enumerate(rows):
            line = self.line(" ".join(c for c in row if c), x, y + r * LINE_HEIGHT * 1.6)
            for c, text in enumerate(row):
                cell: dict[str, Any] = {"rowIndex": r, "columnIndex": c, "content": text}
                if r < header_rows:
                    cell["kind"] = "columnHeader"
                if text:
                    cell.update({k: v for k, v in self.part(line, text).items() if k != "content"})
                cells.append(cell)
        self.tables.append({
            "rowCount": len(rows), "columnCount": max(len(r) for r in rows), "cells": cells,
            "boundingRegions": [{"pageNumber": self.page["pageNumber"], "polygon": _poly(x, y, 7, 1)}],
        })  # fmt: skip

    def qr(self, value: str) -> None:
        self.page["barcodes"].append(
            {"kind": "QRCode", "value": value, "polygon": _poly(6.5, 0.5, 1.4, 1.4),
             "confidence": 0.98}
        )  # fmt: skip

    def result(self, *, wrapped: bool = False) -> dict[str, Any]:
        result = {
            "apiVersion": "2024-11-30", "modelId": "prebuilt-layout", "content": self.content,
            "pages": self.pages, "tables": self.tables, "keyValuePairs": self.pairs,
        }  # fmt: skip
        return {"status": "succeeded", "analyzeResult": result} if wrapped else result
