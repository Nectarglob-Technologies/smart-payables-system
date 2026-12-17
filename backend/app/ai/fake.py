"""Fake extractor: reads the sample invoices from samples\\invoices\\ perfectly (or, for the
"poor scan" sample, badly, on purpose). Free, offline and predictable.

- A sample PDF (footer marker "SP-SAMPLE:<code>") -> exactly what is printed on it, with
  realistic confidence and field positions.
- Any other file -> an empty, zero-confidence result, so a person types the data in.

Azure AI Document Intelligence (A4d) follows the same interface.
"""

from app.ai.base import DocumentKind, ExtractedInvoice, ExtractedLine, Field
from app.samples.invoices import Sample, printed_header, printed_lines, render, sample_in

HEADER_CONFIDENCE = 0.97
LINE_CONFIDENCE = 0.95


class FakeInvoiceExtractor:
    provider = "fake"  # extraction_run.provider

    def extract(self, content: bytes, *, filename: str) -> ExtractedInvoice:
        if not content:
            raise ValueError("Empty file")
        sample = sample_in(content)
        if sample is None:
            return ExtractedInvoice(
                "invoice", {}, [], provider="fake", model_id="fake-unknown", pages=1
            )
        return _read(sample)


def _read(sample: Sample) -> ExtractedInvoice:
    rendered = render(sample)
    fields: dict[str, Field] = {}
    for name, value in printed_header(sample).items():
        if name in sample.missing:
            continue
        fields[name] = Field(
            sample.misread.get(name, value),
            sample.confidence.get(name, HEADER_CONFIDENCE),
            page=1,
            box=rendered.header_boxes.get(name),
        )
    lines = []
    for values, boxes in zip(printed_lines(sample), rendered.line_boxes, strict=True):
        lines.append(
            ExtractedLine(
                {
                    name: Field(
                        value,
                        sample.confidence.get(f"line.{name}", LINE_CONFIDENCE),
                        page=1,
                        box=boxes.get(name),
                    )
                    for name, value in values.items()
                }
            )
        )
    kind: DocumentKind = "invoice" if sample.is_invoice else "not_an_invoice"
    return ExtractedInvoice(
        kind,
        fields,
        lines,
        provider="fake",
        model_id=f"fake-{sample.code}",
        pages=1,
        handwritten=sample.handwritten,
    )
