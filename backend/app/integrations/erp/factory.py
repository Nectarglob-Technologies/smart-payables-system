"""Picks the ERP writer from settings (ERP_TYPE; only business_central so far)."""

from app.core.config import Settings
from app.integrations.erp.base import ErpWriter


def get_erp_writer(settings: Settings) -> ErpWriter:
    if settings.erp_type == "business_central":
        from app.integrations.bc.factory import get_bc_writer

        return get_bc_writer(settings)
    raise ValueError(f"Unknown ERP_TYPE: {settings.erp_type}")
