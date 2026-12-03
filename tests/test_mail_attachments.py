"""Texto de adjuntos en input.imap y en la herramienta mail_attachment."""
import json
from email.message import EmailMessage
from unittest.mock import patch

import pytest

from dedalo import runtime, secrets
from test_documents import docx, p, xlsx

DOCX = docx(p("Hola factura 42")).getvalue()
XLSX = xlsx({"Hoja": '<row r="1"><c r="A1" t="s"><v>0</v></c></row>'}, shared=["Total 99"]).getvalue()


def make_email(*attachments: tuple[str, bytes, str]) -> bytes:
    msg = EmailMessage()
    msg["Subject"] = "Con adjuntos"
    msg["From"] = "a@x.es"
    msg["Message-ID"] = "<m@x>"
    msg.set_content("Cuerpo del correo")
    for name, data, mime in attachments:
        main, sub = mime.split("/")
        msg.add_attachment(data, maintype=main, subtype=sub, filename=name)
    return msg.as_bytes()


RAW = make_email(
    ("factura.docx", DOCX, "application/octet-stream"),
    ("datos.xlsx", XLSX, "application/octet-stream"),
    ("foto.png", b"\x89PNG....", "image/png"),
)


class OneMailIMAP:
    raw = RAW

    def __init__(self, *a, **kw):
        self.capabilities = ("IMAP4REV1",)

    def login(self, u, p):
        return "OK", [b""]

    def select(self, f):
        return "OK", [b"1"]

    def search(self, charset, crit):
        return "OK", [b"7"]

    def fetch(self, mid, cmd):
        return "OK", [(b"7 (RFC822 {1}", self.raw)]

    def uid(self, cmd, *args):
        assert cmd == "FETCH"
        return "OK", [(b"1 (UID 7 BODY[] {1}", self.raw), b")"]

    def logout(self):
        return "BYE", [b""]


@pytest.fixture(autouse=True)
def fake_imap(monkeypatch):
    monkeypatch.setattr(secrets, "get", lambda name: "pw" if name else "")
    monkeypatch.setattr("imaplib.IMAP4_SSL", OneMailIMAP)


def read(**kw):
    return runtime.imap_read(None, [], host="h", username="u", secret="s", **kw)


def test_names_mode_is_unchanged():
    res = read()
    assert res.ok
    mail = res.data[0]
    assert mail["attachments"] == ["factura.docx", "datos.xlsx", "foto.png"]
    assert "Cuerpo del correo" in mail["body"]
    assert read(attachments="names").data == res.data


def test_text_mode_shape():
    atts = read(attachments="text").data[0]["attachments"]
    assert [a["name"] for a in atts] == ["factura.docx", "datos.xlsx", "foto.png"]
    doc, sheet, img = atts
    assert doc["type"] == "docx" and "Hola factura 42" in doc["text"]
    assert doc["size"] == len(DOCX) and doc["truncated"] is False and doc["chars"] == len(doc["text"])
    assert sheet["type"] == "xlsx" and "Total 99" in sheet["text"]
    assert img == {"name": "foto.png", "type": "png", "skipped": "type"}


def test_type_filter_and_size_cap_and_chars():
    atts = read(attachments="text", attachment_types="xlsx").data[0]["attachments"]
    assert atts[0] == {"name": "factura.docx", "type": "docx", "skipped": "type"}
    assert atts[1]["text"]
    big = read(attachments="text", max_attachment_bytes=10).data[0]["attachments"]
    assert big[0]["skipped"] == "size" and big[0]["size"] == len(DOCX) and "text" not in big[0]
    short = read(attachments="text", max_attachment_chars=5).data[0]["attachments"][0]
    assert short["truncated"] is True and len(short["text"]) <= 5


def test_extraction_error_does_not_fail_node(monkeypatch):
    def boom(*a, **kw):
        raise RuntimeError("kaboom")

    monkeypatch.setattr(runtime, "_extract_document", boom)
    res = read(attachments="text")
    assert res.ok
    first = res.data[0]["attachments"][0]
    assert first["error"] == "kaboom" and first["text"] == ""
    assert "Cuerpo del correo" in res.data[0]["body"]
    monkeypatch.setattr(runtime, "_extract_document", lambda *a, **kw: {"error": "bad pdf", "text": "", "type": "pdf"})
    assert read(attachments="text").data[0]["attachments"][0]["error"] == "bad pdf"


def test_invalid_attachments_mode():
    assert read(attachments="all").failed


# -- tool.mail: mail_attachment -----------------------------------------------


def cfg(actions="list,read,attachment", **kw):
    return runtime.tool_mail(None, [], host="h", username="u", secret="s", actions=actions, **kw).data["config"]


def test_mail_attachment_happy_path_and_case_insensitive():
    with_exact = json.loads(runtime._mail_attachment(cfg(), {"id": "7", "name": "factura.docx"}))
    assert with_exact["id"] == "7" and with_exact["type"] == "docx"
    assert "Hola factura 42" in with_exact["text"] and with_exact["truncated"] is False
    folded = json.loads(runtime._mail_attachment(cfg(), {"id": "7", "name": "DATOS.XLSX"}))
    assert folded["name"] == "datos.xlsx" and "Total 99" in folded["text"]


def test_mail_attachment_unknown_name_lists_available():
    out = runtime._mail_attachment(cfg(), {"id": "7", "name": "nada.pdf"})
    assert out.startswith("Error") and "factura.docx" in out and "datos.xlsx" in out


def test_mail_attachment_limits_and_bad_id():
    small = json.loads(runtime._mail_attachment(cfg(attachment_max_bytes=10), {"id": "7", "name": "factura.docx"}))
    assert small["skipped"] == "size"
    short = json.loads(runtime._mail_attachment(cfg(attachment_max_chars=5), {"id": "7", "name": "factura.docx"}))
    assert short["truncated"] is True
    with pytest.raises(ValueError):
        runtime._mail_attachment(cfg(), {"id": "7 OR 1", "name": "x"})


def test_mail_attachment_tool_offered_only_when_requested():
    default = {t.name for t in runtime._build_mail_tools(cfg("list,read"), None)}
    assert default == {"mail_list", "mail_read"}
    tools = {t.name: t for t in runtime._build_mail_tools(cfg(), None)}
    assert tools["mail_attachment"].risk == "read" and not tools["mail_attachment"].needs_approval()
    assert "untrusted" in tools["mail_attachment"].description
    assert tools["mail_attachment"].parameters["required"] == ["id", "name"]
    with patch("imaplib.IMAP4_SSL", OneMailIMAP):
        assert "Hola factura 42" in tools["mail_attachment"].handler({"id": "7", "name": "factura.docx"})
    read = json.loads(runtime._mail_read(cfg(), {"id": "7"}))
    assert read["attachments"] == ["factura.docx", "datos.xlsx", "foto.png"]
