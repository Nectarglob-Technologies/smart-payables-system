"""Picks the GST portal provider from settings (GSP_PROVIDER in backend/.env)."""

from app.core.config import Settings
from app.integrations.gsp.base import GstPortal, Gstr2bSource
from app.integrations.gsp.fake import FakeGstPortal


def get_gst_portal(settings: Settings) -> GstPortal:
    if settings.gsp_provider == "fake":
        return FakeGstPortal()
    raise ValueError(f"Unknown GSP_PROVIDER: {settings.gsp_provider}")


def get_gstr2b_source(settings: Settings) -> Gstr2bSource:
    """GSTR-2B download (A8). Same provider setting as the GSTIN lookups."""
    if settings.gsp_provider == "fake":
        return FakeGstPortal()
    raise ValueError(f"Unknown GSP_PROVIDER: {settings.gsp_provider}")
