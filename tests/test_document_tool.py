"""Tests del nodo tool.document (herramientas read_document y list_documents para el arnés)."""

import types

import httpx
import pytest

from dedalo import compiler, runtime
from tests.test_documents import docx, p

CTX = types.SimpleNamespace(flow_name="flow_doctool")


@pytest.fixture
def files(tmp_path, monkeypatch):
    base = tmp_path / "files"
    base.mkdir()
    monkeypatch.setenv("DEDALO_FILES_DIR", str(base))
    return base


def build(**kw):
    desc = runtime.tool_document(CTX, [], **kw)
    assert desc.ok
    return {t.name: t for t in runtime._build_document_tools(desc.data["config"], CTX)}


def call(tools, name="read_document", **args):
    return tools[name].handler(args)


def put_docx(base, name, *paragraphs):
    (base / name).write_bytes(docx("".join(p(t) for t in paragraphs)).getvalue())


class Server:
    def __init__(self, handler, monkeypatch):
        self.calls: list[tuple[str, dict]] = []

        def wrapped(request):
            self.calls.append((str(request.url), dict(request.headers)))
            return handler(request)

        real = httpx.Client
        monkeypatch.setattr(runtime.httpx, "Client", lambda **kw: real(transport=httpx.MockTransport(wrapped), **kw))


def test_spec_registered():
    assert compiler.NODE_TYPES["tool.document"].runtime_fn == "tool_document"
    assert "document" in runtime._TOOL_BUILDERS


def test_tools_offered(files):
    assert set(build()) == {"read_document", "list_documents"}
    assert set(build(allow_files=False, allowed_hosts="a.com")) == {"read_document"}
    assert set(build(allow_files=True, allowed_hosts="a.com")) == {"read_document", "list_documents"}
    empty = runtime.tool_document(CTX, [], allow_files=False)
    assert not empty.ok and "allow_files" in empty.error
    assert all(t.risk == "read" for t in build().values())
    assert "untrusted" in build()["read_document"].description


def test_read_local_docx(files):
    put_docx(files, "informe.docx", "Hola mundo", "Segundo párrafo")
    out = call(build(), source="informe.docx")
    assert out.startswith("name: informe.docx")
    assert "type: docx" in out and "truncated: no" in out
    assert "Hola mundo" in out and "Segundo párrafo" in out


@pytest.mark.parametrize("bad", ["../secret.txt", "/etc/passwd", "a/../../x"])
def test_traversal_rejected(files, bad):
    (files.parent / "secret.txt").write_text("x")
    out = call(build(), source=bad)
    assert out.startswith("Error:") and "outside" in out


def test_missing_and_files_disabled(files):
    assert call(build(), source="nope.docx").startswith("Error:")
    assert call(build(allowed_hosts="a.com", allow_files=False), source="x.txt").startswith("Error:")
    assert call(build(), source="").startswith("Error:")


def test_host_not_allowed(files, monkeypatch):
    srv = Server(lambda r: httpx.Response(200, content=b"x"), monkeypatch)
    tools = build(allowed_hosts="docs.example.com")
    for url in ["https://evil.com/a.txt?token=abc", "https://docs.example.com.evil.com/a.txt", "ftp://docs.example.com/a.txt"]:
        out = call(tools, source=url)
        assert out.startswith("Error:") and "token=abc" not in out
    assert srv.calls == []


def test_wildcard_host(files, monkeypatch):
    srv = Server(lambda r: httpx.Response(200, content=b"texto remoto"), monkeypatch)
    tools = build(allowed_hosts="*.sharepoint.com")
    assert "texto remoto" in call(tools, source="https://Contoso.SharePoint.com/x/a.txt")
    assert call(tools, source="https://sharepoint.com/a.txt").startswith("Error:")
    assert call(tools, source="https://evilsharepoint.com/a.txt").startswith("Error:")
    assert len(srv.calls) == 1


def test_exact_host_sends_secret(files, monkeypatch):
    monkeypatch.setattr(runtime.secrets, "get", lambda name: "s3cret" if name == "tok" else None)
    srv = Server(lambda r: httpx.Response(200, content=b"contenido", headers={"Content-Disposition": 'attachment; filename="r.txt"'}), monkeypatch)
    tools = build(allowed_hosts="docs.example.com", secret="tok")
    out = call(tools, source="https://docs.example.com/dl?id=1")
    assert "name: r.txt" in out and "contenido" in out
    assert srv.calls[0][1]["authorization"] == "Bearer s3cret"


def test_redirect_to_other_host_drops_secret(files, monkeypatch):
    monkeypatch.setattr(runtime.secrets, "get", lambda name: "s3cret")

    def handler(req):
        if req.url.host == "docs.example.com":
            return httpx.Response(302, headers={"Location": "https://cdn.other.net/f.txt"})
        return httpx.Response(200, content=b"final")

    srv = Server(handler, monkeypatch)
    out = call(build(allowed_hosts="docs.example.com", secret="tok"), source="https://docs.example.com/x")
    assert "final" in out
    assert "authorization" not in srv.calls[1][1]


def test_max_chars_cap(files):
    put_docx(files, "big.docx", *["linea numero uno"] * 200)
    out = call(build(max_chars=100), source="big.docx")
    assert "truncated: yes" in out
    assert len(out) < 400


def test_list_documents(files):
    for n in ("a.txt", "b.txt", "c.md"):
        (files / n).write_text("hi")
    (files / "sub").mkdir()
    (files / "sub" / "d.txt").write_text("x")
    tools = build()
    out = call(tools, "list_documents")
    assert [ln.split("\t")[0] for ln in out.splitlines()] == ["a.txt", "b.txt", "c.md"]
    assert "2 bytes" in out
    out = call(tools, "list_documents", pattern="*.txt")
    assert [ln.split("\t")[0] for ln in out.splitlines()] == ["a.txt", "b.txt"]
    assert call(tools, "list_documents", pattern="*.pdf") == "No documents found."


def test_list_documents_cap(files):
    for i in range(105):
        (files / f"f{i:03}.txt").write_text("x")
    lines = call(build(), "list_documents").splitlines()
    assert len(lines) == 101 and "5 more" in lines[-1]
