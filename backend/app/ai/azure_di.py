"""Real extractor: Azure AI Document Intelligence (A4d, B1).

Same interface as FakeInvoiceExtractor. One call to Azure reads the page (text, tables,
key-value pairs, QR codes, positions); app/ai/interpret.py then decides what each value is.

Settings (backend/.env.fake or .env.bc):
    AI_PROVIDER=azure
    AZURE_DI_ENDPOINT=https://sp-docintel-dev.cognitiveservices.azure.com/
    AZURE_DI_KEY=<KEY 1 from the portal: resource -> Keys and Endpoint>
    AZURE_DI_MODEL=prebuilt-layout      (or prebuilt-invoice: same output plus its own fields,
                                         used by interpret.py as a second opinion)
    AZURE_DI_MAX_PAGES=10               only the first pages of a longer file are read (cost)

The full answer is returned with the result (ExtractedInvoice.raw) and saved next to the
document, so it can be read again later (python -m app.cli ai-replay) without paying again.
"""

import io
from typing import Any

from app.ai.base import ExtractedInvoice
from app.ai.interpret import PROVIDER, interpret
from app.core.config import Settings

# Free add-ons, same price per page (Microsoft: key-value pairs work with layout and invoice)
FEATURES = ("keyValuePairs", "barcodes")


class AzureExtractionError(RuntimeError):
    """Azure refused or failed: the message says what to do (shown on the Jobs tab)."""


class AzureInvoiceExtractor:
    provider = PROVIDER  # extraction_run.provider

    def __init__(self, settings: Settings, client: Any = None) -> None:
        self.model_id = settings.azure_di_model
        self.max_pages = max(settings.azure_di_max_pages, 0)
        self.client = client or _client(settings)

    def extract(self, content: bytes, *, filename: str) -> ExtractedInvoice:
        if not content:
            raise ValueError("Empty file")
        data = self.analyze(content, filename=filename)
        result = interpret(data)
        notes = list(result.notes)
        total = count_pages(content, filename)
        if self.max_pages and total and total > self.max_pages:
            notes.insert(
                0, f"Only pages 1-{self.max_pages} of {total} were read (AZURE_DI_MAX_PAGES)"
            )
        return ExtractedInvoice(
            result.document_kind, result.fields, result.lines, provider=result.provider,
            model_id=result.model_id or self.model_id, pages=result.pages,
            qr_token=result.qr_token, notes=tuple(notes), raw=data,
            handwritten=result.handwritten,
        )  # fmt: skip

    def analyze(self, content: bytes, *, filename: str) -> dict[str, Any]:
        """One call to Azure; its answer as JSON (what Studio's Result tab shows)."""
        options: dict[str, Any] = {
            "body": content,
            "features": list(FEATURES),
            "output_content_format": "text",  # spans line up with plain text
        }
        total = count_pages(content, filename)
        if self.max_pages and total and total > self.max_pages:
            options["pages"] = f"1-{self.max_pages}"
        try:
            poller = self.client.begin_analyze_document(self.model_id, **options)
            result = poller.result()
        except Exception as exc:  # the SDK's errors, explained
            raise AzureExtractionError(explain(exc, self.model_id)) from exc
        return result.as_dict() if hasattr(result, "as_dict") else dict(result)


def count_pages(content: bytes, filename: str) -> int | None:
    """Pages in a PDF (None if it can't be told; images are 1 page)."""
    if content[:5] != b"%PDF-" and not filename.lower().endswith(".pdf"):
        return 1
    try:
        from pypdf import PdfReader

        return len(PdfReader(io.BytesIO(content)).pages)
    except Exception:  # damaged or encrypted: Azure decides
        return None


def explain(exc: Exception, model_id: str) -> str:
    """A message a person can act on, from an Azure SDK error."""
    status = getattr(exc, "status_code", None) or getattr(
        getattr(exc, "response", None), "status_code", None
    )
    name = type(exc).__name__
    if status == 401 or name == "ClientAuthenticationError":
        return "Azure refused the key (401): check AZURE_DI_KEY and AZURE_DI_ENDPOINT"
    if status == 403:
        return "Azure refused access (403): the key or network rules don't allow this resource"
    if status == 404:
        return f"Azure doesn't know model {model_id!r} or the endpoint is wrong (404)"
    if status == 429:
        return "Azure is busy or the free tier's limit is reached (429): retried later"
    if status == 400:
        return f"Azure couldn't read the file (400): {exc}"[:500]
    if name in ("ServiceRequestError", "ConnectionError", "ServiceResponseError"):
        return f"Azure can't be reached ({name}): check the internet connection and endpoint"
    return f"Azure Document Intelligence failed ({name}): {exc}"[:500]


def _client(settings: Settings) -> Any:
    from azure.ai.documentintelligence import DocumentIntelligenceClient
    from azure.core.credentials import AzureKeyCredential

    endpoint = settings.azure_di_endpoint.strip()
    key = settings.azure_di_key.get_secret_value().strip()
    if not endpoint or not key:
        raise ValueError(
            "AI_PROVIDER=azure needs AZURE_DI_ENDPOINT and AZURE_DI_KEY (backend/.env)"
        )
    return DocumentIntelligenceClient(endpoint, AzureKeyCredential(key))
