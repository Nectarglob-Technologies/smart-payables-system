"""The Microsoft Graph mailbox against a mocked Graph, and the fake mailbox's .eml reading."""

import json
from email.message import EmailMessage
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import SecretStr

from app.core.config import Settings
from app.integrations.mail.base import MailError, OutgoingMail
from app.integrations.mail.fake import FakeMailbox, read_eml
from app.integrations.mail.graph import GraphMailbox
from app.services.email_intake import file_kind

ROOT = "https://graph.microsoft.com/v1.0/users/ap-invoices%40example.com"


class Graph:
    """Answers like Microsoft Graph for one mailbox."""

    def __init__(self, folders: list[str] | None = None, deny: bool = False) -> None:
        self.folders = {name: f"folder-{name}" for name in folders or []}
        self.deny = deny
        self.moved: list[tuple[str, str]] = []
        self.sent: list[dict[str, Any]] = []
        self.logins = 0

    def __call__(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url.startswith("https://login.microsoftonline.com/"):
            self.logins += 1
            return httpx.Response(200, json={"access_token": "token"})
        assert request.headers["Authorization"] == "Bearer token"
        if self.deny:
            return httpx.Response(403, json={"error": {"code": "ErrorAccessDenied",
                                                       "message": "Access is denied."}})  # fmt: skip
        path = request.url.path
        if path.endswith("/mailFolders/inbox/messages"):
            assert request.url.params["$orderby"] == "receivedDateTime asc"
            return httpx.Response(200, json={"value": [{
                "id": "AAMk1", "internetMessageId": "<abc@vendor>", "subject": "Invoice 778",
                "from": {"emailAddress": {"name": "Apex", "address": "Accounts@ApexSteel.example"}},
                "receivedDateTime": "2026-12-17T04:30:00Z", "hasAttachments": True,
            }]})  # fmt: skip
        if path.endswith("/messages/AAMk1/attachments"):
            return httpx.Response(200, json={"value": [
                {"@odata.type": "#microsoft.graph.fileAttachment", "id": "att1",
                 "name": "INV-778.pdf", "contentType": "application/pdf", "size": 12,
                 "isInline": False},
                {"@odata.type": "#microsoft.graph.fileAttachment", "id": "att2",
                 "name": "image001.png", "contentType": "image/png", "size": 900,
                 "isInline": True},
                {"@odata.type": "#microsoft.graph.itemAttachment", "id": "att3",
                 "name": "FW: old invoice", "size": 5000, "isInline": False},
            ]})  # fmt: skip
        if path.endswith("/attachments/att1/$value"):
            return httpx.Response(200, content=b"%PDF-1.7 invoice")
        if path.endswith("/mailFolders") and request.method == "GET":
            name = request.url.params["$filter"].split("'")[1]
            found = [{"id": self.folders[name]}] if name in self.folders else []
            return httpx.Response(200, json={"value": found})
        if path.endswith("/mailFolders") and request.method == "POST":
            name = json.loads(request.content)["displayName"]
            self.folders[name] = f"folder-{name}"
            return httpx.Response(201, json={"id": self.folders[name]})
        if path.endswith("/sendMail"):
            self.sent.append(json.loads(request.content))
            return httpx.Response(202)
        if path.endswith("/move"):
            self.moved.append((path.split("/")[-2], json.loads(request.content)["destinationId"]))
            return httpx.Response(201, json={"id": "AAMk1-moved"})
        return httpx.Response(404, json={"error": {"message": f"unexpected {path}"}})


def _settings(**changes: Any) -> Settings:
    values: dict[str, Any] = {
        "mail_provider": "graph", "mail_mailbox": "ap-invoices@example.com",
        "mail_tenant_id": "tenant", "mail_client_id": "client",
        "mail_client_secret": SecretStr("secret"),
    }  # fmt: skip
    return Settings(**(values | changes))


def _box(graph: Graph, **changes: Any) -> GraphMailbox:
    return GraphMailbox(_settings(**changes), http=httpx.Client(transport=httpx.MockTransport(graph)),
                        sleep=lambda _: None)  # fmt: skip


def test_reads_the_inbox_and_downloads_only_what_is_asked_for() -> None:
    graph = Graph()
    (message,) = _box(graph).new_messages(25)
    assert message.internet_message_id == "<abc@vendor>"
    assert message.sender_email == "accounts@apexsteel.example"
    assert message.received_at.isoformat() == "2026-12-17T04:30:00+00:00"
    pdf, logo, forwarded = message.attachments
    assert (pdf.name, pdf.is_inline, pdf.kind) == ("INV-778.pdf", False, "file")
    assert logo.is_inline and forwarded.kind == "item"
    assert pdf.content() == b"%PDF-1.7 invoice"


def test_moves_into_folders_and_creates_them_the_first_time() -> None:
    graph = Graph(folders=["Processed"])
    box = _box(graph)
    (message,) = box.new_messages(25)
    box.move(message, "Processed")
    box.move(message, "Rejected")  # not there yet: created
    box.move(message, "Rejected")  # found in the cache
    assert graph.moved == [("AAMk1", "folder-Processed"), ("AAMk1", "folder-Rejected"),
                           ("AAMk1", "folder-Rejected")]  # fmt: skip
    assert graph.logins == 1


def test_missing_settings_and_no_permission_say_what_to_do() -> None:
    with pytest.raises(MailError, match="MAIL_CLIENT_SECRET"):
        _box(Graph(), mail_client_secret=SecretStr(""))
    with pytest.raises(MailError, match="Application Mail.ReadWrite"):
        _box(Graph(deny=True)).new_messages(25)


def test_the_file_type_comes_from_the_content() -> None:
    assert file_kind(b"%PDF-1.4 ...") == "pdf"
    assert file_kind(b"\xff\xd8\xff\xe0 jpeg") == "jpg"
    assert file_kind(b"\x89PNG\r\n\x1a\n...") == "png"
    assert file_kind(b"II*\x00 tiff") == "tiff"
    assert file_kind(b"MZ\x90 a program called invoice.pdf") is None
    assert file_kind(b"PK\x03\x04 zip or word") is None


def test_the_fake_mailbox_reads_eml_files_and_moves_them(tmp_path: Path) -> None:
    m = EmailMessage()
    m["From"] = "Pune Fasteners <Billing@PuneFasteners.example>"
    m["Subject"] = "Invoice PF/1150"
    m["Message-ID"] = "<pf1150@vendor>"
    m.set_content("see attached")
    m.add_attachment(b"%PDF-1.7", maintype="application", subtype="pdf", filename="PF-1150.pdf")
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    (inbox / "a.eml").write_bytes(bytes(m))
    message = read_eml(inbox / "a.eml")
    assert message.sender_email == "billing@punefasteners.example"
    assert [a.name for a in message.attachments] == ["PF-1150.pdf"]
    assert message.attachments[0].content() == b"%PDF-1.7"

    box = FakeMailbox(tmp_path)
    (found,) = box.new_messages(10)
    box.move(found, "Processed")
    assert (tmp_path / "Processed" / "a.eml").exists() and not (inbox / "a.eml").exists()
    with pytest.raises(MailError):
        box.move(found, "Processed")


MAIL = OutgoingMail(
    to=["tester@example.com"],
    subject="[SP TEST \u2192 Tax team] Action needed",
    html="<p>Hello</p>",
    headers={"X-SP-Team": "Tax team", "X-SP-Event": "exception.opened"},
)


def test_sends_notifications_with_the_team_headers() -> None:
    graph = Graph()
    _box(graph).send_mail(MAIL)
    (sent,) = graph.sent
    assert sent["saveToSentItems"] is True
    message = sent["message"]
    assert message["subject"] == MAIL.subject
    assert message["body"] == {"contentType": "HTML", "content": "<p>Hello</p>"}
    assert message["toRecipients"] == [{"emailAddress": {"address": "tester@example.com"}}]
    assert {"name": "X-SP-Team", "value": "Tax team"} in message["internetMessageHeaders"]


def test_sending_without_mail_send_says_what_to_do() -> None:
    with pytest.raises(MailError, match="Application Mail.Send"):
        _box(Graph(deny=True)).send_mail(MAIL)


def test_the_fake_sender_writes_eml_files(tmp_path: Path) -> None:
    FakeMailbox(tmp_path, "ap@example.com").send_mail(MAIL)
    (written,) = (tmp_path / "Sent").glob("*.eml")
    text = written.read_text()
    assert "X-SP-Team: Tax team" in text and "tester@example.com" in text
