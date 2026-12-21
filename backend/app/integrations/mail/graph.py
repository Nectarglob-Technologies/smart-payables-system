"""The real mailbox: Microsoft Graph (MAIL_PROVIDER=graph).

Logs in as an app (Microsoft Entra client credentials: MAIL_TENANT_ID, MAIL_CLIENT_ID,
MAIL_CLIENT_SECRET). Its right to read and move mail comes from Exchange Online's RBAC for
Applications: the role "Application Mail.ReadWrite" scoped to the one invoice mailbox
(docs\\email_intake.md), not a tenant-wide Graph permission. Reads the inbox oldest first,
downloads only the attachments the intake keeps, and moves each handled email to Processed,
Rejected or Failed (created in the mailbox the first time they're needed).
"""

import time
from collections.abc import Callable
from datetime import datetime
from typing import Any
from urllib.parse import quote

import httpx

from app.core.config import Settings
from app.integrations.mail.base import (
    Folder,
    MailAttachment,
    MailError,
    MailMessage,
    OutgoingMail,
)

LOGIN_URL = "https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token"
GRAPH = "https://graph.microsoft.com/v1.0"
SCOPE = "https://graph.microsoft.com/.default"
RETRY_STATUSES = {429, 500, 502, 503, 504}
MAX_ATTEMPTS = 4
KINDS = {
    "#microsoft.graph.fileAttachment": "file",
    "#microsoft.graph.itemAttachment": "item",
    "#microsoft.graph.referenceAttachment": "reference",
}


class GraphMailbox:
    def __init__(
        self,
        settings: Settings,
        http: httpx.Client | None = None,
        sleep: Callable[[float], None] = time.sleep,
        address: str | None = None,  # another mailbox than MAIL_MAILBOX (the notifications')
    ) -> None:
        mailbox = (address or settings.mail_mailbox).strip()
        missing = [
            name
            for name, value in (
                ("MAIL_MAILBOX", mailbox),
                ("MAIL_TENANT_ID", settings.mail_tenant_id),
                ("MAIL_CLIENT_ID", settings.mail_client_id),
                ("MAIL_CLIENT_SECRET", settings.mail_client_secret.get_secret_value()),
            )
            if not value
        ]
        if missing:
            raise MailError(
                f"Missing in backend\\.env for MAIL_PROVIDER=graph: {', '.join(missing)}"
            )
        self._settings = settings
        self.address = mailbox
        self._http = http or httpx.Client(timeout=60)
        self._sleep = sleep
        self._token: str | None = None
        self._folders: dict[str, str] = {}
        self._root = f"{GRAPH}/users/{quote(mailbox)}"

    # ------------------------------------------------------------------ Mailbox

    def new_messages(self, limit: int) -> list[MailMessage]:
        body = self._call(
            "GET",
            f"{self._root}/mailFolders/inbox/messages",
            params={
                "$select": "id,internetMessageId,subject,from,receivedDateTime,hasAttachments",
                "$orderby": "receivedDateTime asc",
                "$top": str(max(1, min(limit, 50))),
            },
        )
        return [self._message(m) for m in body.get("value", [])]

    def move(self, message: MailMessage, folder: Folder) -> None:
        self._call(
            "POST",
            f"{self._root}/messages/{quote(message.id)}/move",
            json_body={"destinationId": self._folder_id(folder)},
        )

    def send_mail(self, mail: OutgoingMail) -> None:
        """A notification, sent from this mailbox (Exchange role "Application Mail.Send")."""
        try:
            self._send_mail(mail)
        except MailError as e:
            text = str(e)
            if "Microsoft Graph 403" in text:
                text = text.split(" (the app needs")[0] + (
                    f" (the app needs the Exchange role 'Application Mail.Send' on {self.address}:"
                    " docs\\notifications.md, step 2)"
                )
            elif "Microsoft Graph 404" in text:
                text = text.split(" (check")[0] + (
                    f" (check NOTIFY_SENDER / MAIL_MAILBOX: is {self.address} a real mailbox?)"
                )
            raise MailError(text) from e

    def _send_mail(self, mail: OutgoingMail) -> None:
        self._call(
            "POST",
            f"{self._root}/sendMail",
            json_body={
                "message": {
                    "subject": mail.subject,
                    "body": {"contentType": "HTML", "content": mail.html},
                    "toRecipients": [{"emailAddress": {"address": a}} for a in mail.to],
                    "internetMessageHeaders": [
                        {"name": k, "value": v} for k, v in mail.headers.items()
                    ],
                },
                "saveToSentItems": True,
            },
        )

    # ------------------------------------------------------------------ helpers

    def _message(self, raw: dict[str, Any]) -> MailMessage:
        sender = (raw.get("from") or {}).get("emailAddress") or {}
        message_id = str(raw["id"])
        attachments: list[MailAttachment] = []
        if raw.get("hasAttachments", True):
            listed = self._call(
                "GET",
                f"{self._root}/messages/{quote(message_id)}/attachments",
                params={"$select": "id,name,contentType,size,isInline"},
            )
            for a in listed.get("value", []):
                attachment_id = str(a["id"])
                attachments.append(
                    MailAttachment(
                        name=str(a.get("name") or "attachment"),
                        content_type=str(a.get("contentType") or ""),
                        size=int(a.get("size") or 0),
                        is_inline=bool(a.get("isInline")),
                        kind=KINDS.get(str(a.get("@odata.type")), "file"),  # type: ignore[arg-type]
                        load=self._loader(message_id, attachment_id),
                    )
                )
        received = str(raw.get("receivedDateTime") or "")
        return MailMessage(
            id=message_id,
            internet_message_id=str(raw.get("internetMessageId") or message_id),
            sender_email=str(sender.get("address") or "").lower(),
            sender_name=str(sender.get("name") or ""),
            subject=str(raw.get("subject") or ""),
            received_at=datetime.fromisoformat(received.replace("Z", "+00:00")),
            attachments=attachments,
        )

    def _loader(self, message_id: str, attachment_id: str) -> Callable[[], bytes]:
        def load() -> bytes:
            url = (
                f"{self._root}/messages/{quote(message_id)}/attachments/"
                f"{quote(attachment_id)}/$value"
            )
            content: bytes = self._send("GET", url).content
            return content

        return load

    def _folder_id(self, name: str) -> str:
        if name not in self._folders:
            found = self._call(
                "GET", f"{self._root}/mailFolders", params={"$filter": f"displayName eq '{name}'"}
            ).get("value", [])
            if found:
                self._folders[name] = str(found[0]["id"])
            else:
                made = self._call(
                    "POST", f"{self._root}/mailFolders", json_body={"displayName": name}
                )
                self._folders[name] = str(made["id"])
        return self._folders[name]

    def _call(
        self,
        method: str,
        url: str,
        *,
        params: dict[str, str] | None = None,
        json_body: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        response = self._send(method, url, params=params, json_body=json_body)
        result: dict[str, Any] = response.json() if response.content else {}
        return result

    def _send(
        self,
        method: str,
        url: str,
        *,
        params: dict[str, str] | None = None,
        json_body: dict[str, Any] | None = None,
    ) -> httpx.Response:
        refreshed = False
        for attempt in range(1, MAX_ATTEMPTS + 1):
            response = self._http.request(
                method, url, params=params, json=json_body,
                headers={"Authorization": f"Bearer {self._login()}"},
            )  # fmt: skip
            if response.status_code == 401 and not refreshed:
                self._token = None
                refreshed = True
                continue
            if response.status_code in RETRY_STATUSES and attempt < MAX_ATTEMPTS:
                wait = response.headers.get("Retry-After")
                self._sleep(float(wait) if wait and wait.isdigit() else 2.0 * attempt)
                continue
            if response.status_code >= 400:
                raise MailError(_describe(response))
            return response
        raise MailError("Microsoft Graph kept answering busy: try again later")  # pragma: no cover

    def _login(self) -> str:
        if self._token is None:
            s = self._settings
            response = self._http.post(
                LOGIN_URL.format(tenant=s.mail_tenant_id),
                data={
                    "client_id": s.mail_client_id,
                    "client_secret": s.mail_client_secret.get_secret_value(),
                    "scope": SCOPE,
                    "grant_type": "client_credentials",
                },
            )
            if response.status_code != 200:
                raise MailError(
                    "Mailbox sign-in failed: check MAIL_TENANT_ID, MAIL_CLIENT_ID and "
                    f"MAIL_CLIENT_SECRET (expired?). {_describe(response)}"
                )
            self._token = str(response.json()["access_token"])
        return self._token


def _describe(response: httpx.Response) -> str:
    try:
        error = response.json().get("error")
        detail = (
            error.get("message")
            if isinstance(error, dict)
            else response.json().get("error_description", error)
        )
    except ValueError:
        detail = response.text[:300]
    hint = ""
    if response.status_code == 403:
        hint = (
            " (the app needs the Exchange role 'Application Mail.ReadWrite' on this mailbox: "
            "docs\\email_intake.md, step 3)"
        )
    if response.status_code == 404:
        hint = " (check MAIL_MAILBOX: is it the mailbox's exact address?)"
    return f"Microsoft Graph {response.status_code}: {detail}{hint}"
