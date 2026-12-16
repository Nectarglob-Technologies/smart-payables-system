"""The Azure extractor and AI_PROVIDER=azure, with a stand-in client (never calls Azure)."""

from typing import Any

import pytest

pytest.importorskip("azure.ai.documentintelligence")

from app.ai.azure_di import AzureInvoiceExtractor  # noqa: E402
from app.ai.factory import get_extractor  # noqa: E402
from app.core.config import Settings  # noqa: E402
from tests.test_azure_interpret import apex_invoice  # noqa: E402


class _Result:
    def __init__(self, data: dict[str, Any]) -> None:
        self.data = data

    def as_dict(self) -> dict[str, Any]:
        return self.data


class _Client:
    """Records the call and answers with a prepared Layout result."""

    def __init__(self, data: dict[str, Any]) -> None:
        self.data = data
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def begin_analyze_document(self, model_id: str, **kwargs: Any) -> Any:
        self.calls.append((model_id, kwargs))
        result = _Result(self.data)
        return type("Poller", (), {"result": lambda _self: result})()


def _settings(**values: Any) -> Settings:
    base = {"ai_provider": "azure", "azure_di_endpoint": "https://x.cognitiveservices.azure.com/",
            "azure_di_key": "k"}  # fmt: skip
    return Settings(**{**base, **values})


def test_extract_sends_the_file_and_interprets_the_answer() -> None:
    client = _Client(apex_invoice().result())
    extractor = AzureInvoiceExtractor(_settings(), client=client)
    inv = extractor.extract(b"%PDF-1.4 ...", filename="apex.pdf")
    model_id, kwargs = client.calls[0]
    assert model_id == "prebuilt-layout" and kwargs["body"] == b"%PDF-1.4 ..."
    assert {getattr(f, "value", f) for f in kwargs["features"]} >= {"keyValuePairs", "barcodes"}
    assert inv.get("invoice_no").value == "APX/2026-27/0042"
    assert extractor.provider == inv.provider == "azure_document_intelligence"


def test_model_can_be_changed_in_settings() -> None:
    client = _Client(apex_invoice().result())
    AzureInvoiceExtractor(_settings(azure_di_model="prebuilt-invoice"), client=client).extract(
        b"x", filename="a.pdf"
    )
    assert client.calls[0][0] == "prebuilt-invoice"


def test_empty_file_is_refused() -> None:
    with pytest.raises(ValueError, match="Empty"):
        AzureInvoiceExtractor(_settings(), client=_Client({})).extract(b"", filename="a.pdf")


def test_factory_picks_azure() -> None:
    assert isinstance(get_extractor(_settings()), AzureInvoiceExtractor)  # no network call


def test_factory_explains_missing_endpoint_or_key() -> None:
    with pytest.raises(ValueError, match="AZURE_DI_ENDPOINT"):
        get_extractor(_settings(azure_di_key=""))
