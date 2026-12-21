"""Application settings, read from environment variables and backend/.env."""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL

BACKEND_DIR = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=BACKEND_DIR / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_env: str = "local"
    app_version: str = "dev"
    cors_origins: str = "http://localhost:5173"

    db_host: str = "localhost"
    db_port: int = 5432
    db_name: str = "smart_payables"
    db_app_user: str = "pay_app"
    db_app_password: SecretStr = SecretStr("")
    db_owner_user: str = "pay_owner"
    db_owner_password: SecretStr = SecretStr("")

    # A9: which ERP the payables post to (only Business Central so far; see integrations/erp)
    erp_type: Literal["business_central"] = "business_central"

    storage_backend: Literal["local"] = "local"
    storage_local_root: Path = Path("storage")

    # OCR / AI: "fake" = reads the sample invoices, "azure" = Azure AI Document Intelligence
    ai_provider: Literal["fake", "azure"] = "fake"
    azure_di_endpoint: str = ""  # https://<resource>.cognitiveservices.azure.com/
    azure_di_key: SecretStr = SecretStr("")
    azure_di_model: str = "prebuilt-layout"
    # Cost limits (B1): pages read per file, and Azure pages per day (0 = no daily limit).
    # Over the daily limit, documents wait in the queue for the next day.
    azure_di_max_pages: int = 10
    azure_di_daily_page_cap: int = 200
    # E-invoice QR signatures (B1): a file or folder with the IRPs' public keys (.pem, .cer,
    # .crt, or a .txt holding the base64 key). Empty = the QR is read but not verified.
    einvoice_qr_keys: str = ""

    # GST portal (GSTIN status) and bank account verification: fakes until real providers
    gsp_provider: Literal["fake"] = "fake"
    gstin_cache_hours: int = 24  # reuse a GSTIN answer for this long
    bank_verification_provider: Literal["fake"] = "fake"

    # Which of our own companies this installation works for (created by scripts\seed_local.ps1)
    sp_tenant_code: str = "local"
    sp_company_name: str = "Smart Payables Test Co"

    # Business Central: "fake" = built-in test data, "sandbox" = a real BC environment
    bc_mode: Literal["fake", "sandbox"] = "fake"
    bc_tenant_id: str = ""
    bc_environment: str = "BC-Project2-Dev"
    bc_company_name: str = "Smart Payables Test Co"
    bc_client_id: str = ""
    bc_client_secret: SecretStr = SecretStr("")
    bc_api_publisher: str = "smartpayables"
    bc_api_group: str = "ap"
    bc_api_version: str = "v1.0"
    # B6a: approved invoices in a real BC (BC_MODE=sandbox): "create" = a purchase invoice is
    # created in BC and an accountant posts it there; "post" = created and posted at once.
    erp_post_mode: Literal["create", "post"] = "create"
    bc_item_charge_no: str = ""  # item charge for freight spread over receipts (B2), e.g. P-FREIGHT
    bc_charge_gl_account: str = ""  # G/L account for charges/lines with no PO line, e.g. 5410
    # B6b: quantity billed but not received (recovered by a debit note): booked here and cleared
    # by the credit memo; empty = BC_CHARGE_GL_ACCOUNT
    bc_difference_gl_account: str = ""
    bc_customs_vendor_no: str = ""  # vendor for customs duty on imports (the customs authority)
    bc_customs_charge_no: str = ""  # item charge for customs duty, e.g. P-CUSTOMS

    # Near-real-time BC changes (B0): BC calls this public HTTPS address (e.g. a Cloudflare
    # tunnel to scripts\run_webhook.ps1 on port 8001) when a record changes. Empty = polling only.
    bc_webhook_url: str = ""
    bc_webhook_secret: SecretStr = SecretStr("")  # sent back by BC with every notification

    # Sign-in (docs\\sign_in.md): "local" = the "Signed in as" demo-user dropdown (development
    # and automated tests only, refused unless APP_ENV=local); "entra" = Microsoft Entra ID
    # sign-in with the users' Microsoft 365 accounts. None of these values is a secret.
    auth_mode: Literal["local", "entra"] = "local"
    entra_tenant_id: str = ""  # Directory (tenant) ID
    entra_api_client_id: str = ""  # "Smart Payables API" app registration: Application (client) ID
    entra_api_uri: str = ""  # its Application ID URI, e.g. api://<API client ID>
    entra_web_client_id: str = ""  # "Smart Payables web" app registration: Application (client) ID

    # Invoices by email (mailbox intake): "none" = off, "fake" = a folder of .eml files
    # (MAIL_FAKE_FOLDER, for tests and demos), "graph" = a Microsoft 365 mailbox via Microsoft
    # Graph, signed in as an app registration with Mail.ReadWrite (docs\email_intake.md)
    mail_provider: Literal["none", "fake", "graph"] = "none"
    mail_mailbox: str = ""  # e.g. ap-invoices@yourdomain.com
    mail_tenant_id: str = ""
    mail_client_id: str = ""
    mail_client_secret: SecretStr = SecretStr("")
    mail_fake_folder: Path = Path("mailbox")  # relative = inside backend/
    mail_allowed_types: str = "pdf,jpg,png,tiff"  # checked by the file's content, not its name
    mail_max_file_mb: int = 20
    mail_min_image_kb: int = 10  # smaller images (logos, signatures) are ignored
    mail_batch_size: int = 25  # emails handled per run (every 5 minutes)

    # Email notifications (docs\notifications.md): "none" = off, "fake" = written as .eml
    # files into <MAIL_FAKE_FOLDER>\Sent, "graph" = sent through Microsoft 365 with the MAIL_*
    # app registration (it needs the Exchange role "Application Mail.Send" on NOTIFY_SENDER)
    notify_provider: Literal["none", "fake", "graph"] = "none"
    notify_sender: str = ""  # the mailbox they're sent from; empty = MAIL_MAILBOX
    # Testing: when set, EVERY notification goes to this one address instead of the team,
    # with "[SP TEST -> <team>]" in the subject and who it was meant for at the top
    notify_test_recipient: str = ""
    # Optional team mailboxes instead of each person with the role, e.g.
    # "tax=tax-team@company.com;stores=stores@company.com"
    notify_team_addresses: str = ""
    notify_events: str = (
        "exception.opened,exception.reassigned,exception.escalated,approval.requested,"
        "approval.decided,invoice.needs_review"
    )
    app_base_url: str = "http://localhost:5173"  # for the "Open in Smart Payables" links

    # Background worker (scripts\run_worker.ps1)
    worker_poll_seconds: float = 2.0
    bc_sync_interval_minutes: int = 15  # how often the worker runs a delta BC sync; 0 = never

    # Secret key for bank account fingerprints. Set ONCE and never change it: a new key makes
    # every stored fingerprint unrecognisable. Empty is allowed only when APP_ENV=local.
    bank_hash_key: SecretStr = SecretStr("")

    def bank_hash_key_bytes(self) -> bytes:
        key = self.bank_hash_key.get_secret_value()
        if key:
            return key.encode("utf-8")
        if self.app_env == "local":
            return b"local-development-only"
        raise ValueError("BANK_HASH_KEY must be set outside local development")

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def storage_root(self) -> Path:
        """Storage folder; a relative path is taken as inside backend/."""
        root = self.storage_local_root
        return root if root.is_absolute() else BACKEND_DIR / root

    @property
    def notify_team_map(self) -> dict[str, list[str]]:
        """role -> team mailbox address(es), from NOTIFY_TEAM_ADDRESSES."""
        out: dict[str, list[str]] = {}
        for part in self.notify_team_addresses.replace(",", ";").split(";"):
            role, _, addresses = part.partition("=")
            if role.strip() and addresses.strip():
                out[role.strip().lower()] = [a.strip() for a in addresses.split("|") if a.strip()]
        return out

    @property
    def mail_fake_root(self) -> Path:
        """The fake mailbox folder; a relative path is taken as inside backend/."""
        root = self.mail_fake_folder
        return root if root.is_absolute() else BACKEND_DIR / root

    @property
    def mail_allowed(self) -> set[str]:
        """Allowed attachment types: pdf, jpg, png, tiff."""
        aliases = {"jpeg": "jpg", "tif": "tiff"}
        return {
            aliases.get(t.strip().lower().lstrip("."), t.strip().lower().lstrip("."))
            for t in self.mail_allowed_types.split(",")
            if t.strip()
        }

    def database_url(self, *, owner: bool = False) -> URL:
        """Connection URL: pay_app for the app, pay_owner for migrations.

        URL.create handles special characters in passwords safely.
        """
        user = self.db_owner_user if owner else self.db_app_user
        secret = self.db_owner_password if owner else self.db_app_password
        return URL.create(
            "postgresql+psycopg",
            username=user,
            password=secret.get_secret_value() or None,
            host=self.db_host,
            port=self.db_port,
            database=self.db_name,
        )


@lru_cache
def get_settings() -> Settings:
    return Settings()
