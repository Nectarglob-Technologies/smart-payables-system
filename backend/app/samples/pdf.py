"""A minimal PDF writer: text, lines and rectangles on A4 pages, nothing else.

Enough to make realistic sample invoices without an extra library. The text is stored
uncompressed, so the files are real, readable PDFs (Azure Document Intelligence can read
them too) and tests can search them.
"""

from dataclasses import dataclass, field

A4_WIDTH, A4_HEIGHT = 595.0, 842.0


def _escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def text_width(text: str, size: float) -> float:
    """Rough Helvetica width: good enough for right-aligning numbers and field boxes."""
    narrow = sum(1 for c in text if c in ".,:;il1|' ")
    return (len(text) - narrow) * size * 0.56 + narrow * size * 0.28


@dataclass
class Page:
    ops: list[str] = field(default_factory=list)

    def text(
        self,
        x: float,
        y: float,
        value: str,
        *,
        size: float = 9,
        bold: bool = False,
        right: bool = False,
        gray: bool = False,
    ) -> tuple[float, float, float, float]:
        """Writes text (x, y = baseline start, or end if right=True); returns its box."""
        width = text_width(value, size)
        if right:
            x -= width
        font = "F2" if bold else "F1"
        color = "0.45 g" if gray else "0 g"
        self.ops.append(
            f"BT {color} /{font} {size:.1f} Tf {x:.2f} {y:.2f} Td ({_escape(value)}) Tj ET"
        )
        return (round(x, 1), round(y - size * 0.22, 1), round(width, 1), round(size * 1.15, 1))

    def line(self, x1: float, y1: float, x2: float, y2: float, width: float = 0.6) -> None:
        self.ops.append(f"{width:.2f} w {x1:.2f} {y1:.2f} m {x2:.2f} {y2:.2f} l S")

    def rect(self, x: float, y: float, w: float, h: float, width: float = 0.6) -> None:
        self.ops.append(f"{width:.2f} w {x:.2f} {y:.2f} {w:.2f} {h:.2f} re S")


def build_pdf(pages: list[Page], *, title: str = "") -> bytes:
    """Assembles the pages into PDF 1.4 bytes. Same input = same bytes (no timestamps)."""
    objects: list[bytes] = []
    page_ids = [5 + 2 * i for i in range(len(pages))]
    kids = " ".join(f"{pid} 0 R" for pid in page_ids)
    objects.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    objects.append(f"<< /Type /Pages /Kids [{kids}] /Count {len(pages)} >>".encode())
    fonts = "/Subtype /Type1 /Encoding /WinAnsiEncoding"
    objects.append(f"<< /Type /Font {fonts} /BaseFont /Helvetica >>".encode())
    objects.append(f"<< /Type /Font {fonts} /BaseFont /Helvetica-Bold >>".encode())
    for pid, page in zip(page_ids, pages, strict=True):
        stream = "\n".join(page.ops).encode("latin-1", errors="replace")
        objects.append(
            (
                f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {A4_WIDTH:.0f} {A4_HEIGHT:.0f}] "
                f"/Resources << /Font << /F1 3 0 R /F2 4 0 R >> >> /Contents {pid + 1} 0 R >>"
            ).encode()
        )
        objects.append(b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream")
    if title:
        objects.append(
            f"<< /Title ({_escape(title)}) /Producer (Smart Payables samples) >>".encode()
        )

    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    for offset in offsets:
        out += f"{offset:010d} 00000 n \n".encode()
    info = f" /Info {len(objects)} 0 R" if title else ""
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R{info} >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)
