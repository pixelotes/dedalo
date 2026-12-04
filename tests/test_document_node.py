"""Tests del nodo input.document (documentos a texto desde carpeta de ficheros o URL)."""

import ast
import os
import types

import httpx
import pytest

from dedalo import compiler, runtime
from dedalo.runtime import NodeResult


@pytest.fixture
def files(tmp_path, monkeypatch):
    base = tmp_path / "files"
    base.mkdir()
    monkeypatch.setenv("DEDALO_FILES_DIR", str(base))
    monkeypatch.chdir(tmp_path)  # data/state se crea aquí
    return base


CTX = types.SimpleNamespace(flow_name="flow_doc")


def run(inputs=None, **kw):
    return runtime.document_text(CTX, inputs or [], **kw)


def put(base, name, text, mtime=None):
    p = base / name
    p.write_text(text, encoding="utf-8")
    if mtime is not None:
        os.utime(p, (mtime, mtime))
    return p


# ---------------------------------------------------------------- local


def test_single_file(files):
    put(files, "a.txt", "hola mundo")
    res = run(path="a.txt")
    assert res.ok
    assert res.data["name"] == "a.txt" and res.data["text"].strip() == "hola mundo"


def test_missing_file_is_an_error(files):
    assert "not found" in run(path="nope.txt").error


@pytest.mark.parametrize("bad", ["../secret.txt", "sub/../../secret.txt", "/etc/passwd"])
def test_traversal_rejected(files, bad):
    (files.parent / "secret.txt").write_text("x")
    res = run(path=bad)
    assert not res.ok and "outside" in res.error


def test_symlink_escape_rejected(files):
    outside = files.parent / "outside.txt"
    outside.write_text("secreto")
    (files / "link.txt").symlink_to(outside)
    assert not run(path="link.txt").ok
    put(files, "ok.txt", "bien")
    names = [d["name"] for d in run(path=".", pattern="*.txt").data]
    assert names == ["ok.txt"]  # el enlace que sale de la carpeta no se lista


def test_path_and_url_exclusive(files):
    assert "exactly one" in run().error
    assert "exactly one" in run(path="a.txt", url="https://x.test/a.pdf").error


def test_directory_pattern_order_and_max_items(files):
    put(files, "c.txt", "C", mtime=3000)
    put(files, "a.txt", "A", mtime=1000)
    put(files, "b.txt", "B", mtime=2000)
    put(files, "skip.md", "M", mtime=500)
    (files / "dir").mkdir()
    res = run(path=".", pattern="*.txt")
    assert [d["name"] for d in res.data] == ["a.txt", "b.txt", "c.txt"]
    res = run(path=".", pattern="*.txt", max_items=2)
    assert [d["name"] for d in res.data] == ["a.txt", "b.txt"]
    assert run(path=".", pattern="*.pdf").data == []  # sin coincidencias: lista vacía, no error


def test_directory_empty_path_means_root_and_subdir(files):
    (files / "sub").mkdir()
    put(files / "sub", "x.txt", "X")
    assert [d["name"] for d in run(path="sub").data] == ["x.txt"]


def test_only_new_across_runs(files):
    put(files, "a.txt", "A", mtime=1000)
    put(files, "b.txt", "B", mtime=2000)
    first = run(path=".", pattern="*.txt", only_new=True)
    assert [d["name"] for d in first.data] == ["a.txt", "b.txt"]
    assert run(path=".", pattern="*.txt", only_new=True).data == []
    put(files, "c.txt", "C", mtime=3000)
    assert [d["name"] for d in run(path=".", pattern="*.txt", only_new=True).data] == ["c.txt"]
    # modificado (mtime) -> se procesa de nuevo
    put(files, "a.txt", "A", mtime=4000)
    assert [d["name"] for d in run(path=".", pattern="*.txt", only_new=True).data] == ["a.txt"]
    # sin only_new devuelve todo y no usa el estado
    assert len(run(path=".", pattern="*.txt").data) == 3


def test_only_new_drains_backlog_by_max_items(files):
    for i in range(3):
        put(files, f"f{i}.txt", str(i), mtime=1000 + i)
    names = [d["name"] for d in run(path=".", only_new=True, max_items=2).data]
    assert names == ["f0.txt", "f1.txt"]
    assert [d["name"] for d in run(path=".", only_new=True, max_items=2).data] == ["f2.txt"]


def test_only_new_records_only_successful_files(files, monkeypatch):
    put(files, "a.txt", "A", mtime=1000)
    put(files, "b.txt", "B", mtime=2000)
    real = runtime._extract_document

    def flaky(source, name="", **kw):
        if name == "b.txt":
            return {"name": name, "type": "", "text": "", "chars": 0, "truncated": False, "error": "boom"}
        return real(source, name, **kw)

    monkeypatch.setattr(runtime, "_extract_document", flaky)
    res = run(path=".", only_new=True)
    assert res.ok and [d["name"] for d in res.data] == ["a.txt", "b.txt"]
    monkeypatch.setattr(runtime, "_extract_document", real)
    assert [d["name"] for d in run(path=".", only_new=True).data] == ["b.txt"]  # b se reintenta


def test_only_new_state_is_scoped_by_flow(files):
    put(files, "a.txt", "A")
    assert len(run(path=".", only_new=True).data) == 1
    other = types.SimpleNamespace(flow_name="other_flow")
    assert len(runtime.document_text(other, [], path=".", only_new=True).data) == 1


def test_every_file_failing_is_an_error(files):
    (files / "bad.pdf").write_bytes(b"%PDF-1.4 not really")
    res = run(path=".", pattern="*.pdf")
    assert not res.ok and "All documents failed" in res.error


def test_single_file_failure_is_an_error(files):
    (files / "bad.pdf").write_bytes(b"%PDF-1.4 not really")
    assert not run(path="bad.pdf").ok


def test_files_dir_defaults_to_data_files(tmp_path, monkeypatch):
    monkeypatch.delenv("DEDALO_FILES_DIR", raising=False)
    monkeypatch.chdir(tmp_path)
    (tmp_path / "data" / "files").mkdir(parents=True)
    (tmp_path / "data" / "files" / "d.txt").write_text("por defecto")
    assert run(path="d.txt").data["text"].strip() == "por defecto"


# ---------------------------------------------------------------- url


class Server:
    """httpx.MockTransport que registra las peticiones (url, cabeceras)."""

    def __init__(self, handler, monkeypatch):
        self.calls: list[tuple[str, dict]] = []

        def wrapped(request: httpx.Request) -> httpx.Response:
            self.calls.append((str(request.url), dict(request.headers)))
            return handler(request)

        real = httpx.Client
        monkeypatch.setattr(
            runtime.httpx, "Client", lambda **kw: real(transport=httpx.MockTransport(wrapped), **kw)
        )


@pytest.fixture
def token(monkeypatch):
    monkeypatch.setattr(runtime.secrets, "get", lambda name: "s3cret" if name == "tok" else None)


def test_url_download_and_name_from_content_disposition(files, monkeypatch):
    def handler(req):
        return httpx.Response(
            200, content=b"contenido remoto", headers={"Content-Disposition": 'attachment; filename="informe.txt"'}
        )

    srv = Server(handler, monkeypatch)
    res = run(url="https://docs.test/files/12345/content")
    assert res.ok and res.data["name"] == "informe.txt" and res.data["text"].strip() == "contenido remoto"
    assert len(srv.calls) == 1


def test_url_name_from_last_segment(files, monkeypatch):
    Server(lambda req: httpx.Response(200, content=b"x"), monkeypatch)
    assert run(url="https://docs.test/a/b/mi%20doc.txt?x=1").data["name"] == "mi doc.txt"


def test_url_max_bytes_abort(files, monkeypatch):
    Server(lambda req: httpx.Response(200, content=b"a" * 5000), monkeypatch)
    res = run(url="https://docs.test/big.txt", max_bytes=1000)
    assert not res.ok and "larger" in res.error


def test_url_max_bytes_abort_without_content_length(files, monkeypatch):
    def handler(req):
        def gen():
            for _ in range(10):
                yield b"a" * 500

        return httpx.Response(200, content=gen())

    Server(handler, monkeypatch)
    res = run(url="https://docs.test/big.txt", max_bytes=1000)
    assert not res.ok and "larger" in res.error


def test_url_http_error_hides_the_url(files, monkeypatch):
    Server(lambda req: httpx.Response(404), monkeypatch)
    res = run(url="https://docs.test/x.txt?sig=SECRETSIG")
    assert res.error == "HTTP 404" and "SECRETSIG" not in res.error


def test_same_origin_redirect_keeps_auth_header(files, monkeypatch, token):
    def handler(req):
        if req.url.path == "/start":
            return httpx.Response(302, headers={"Location": "/final.txt"})
        return httpx.Response(200, content=b"ok")

    srv = Server(handler, monkeypatch)
    res = run(url="https://docs.test/start", secret="tok")
    assert res.ok and res.data["name"] == "final.txt"
    assert [h.get("authorization") for _, h in srv.calls] == ["Bearer s3cret", "Bearer s3cret"]


def test_cross_origin_redirect_drops_auth_header(files, monkeypatch, token):
    def handler(req):
        if req.url.host == "graph.test":
            return httpx.Response(302, headers={"Location": "https://cdn.other.test/blob?sig=abc"})
        return httpx.Response(200, content=b"del cdn", headers={"Content-Disposition": "attachment; filename=x.txt"})

    srv = Server(handler, monkeypatch)
    res = run(url="https://graph.test/items/1/content", secret="tok")
    assert res.ok and res.data["text"].strip() == "del cdn"
    assert srv.calls[0][1].get("authorization") == "Bearer s3cret"
    assert "authorization" not in srv.calls[1][1]


def test_redirect_to_other_port_or_scheme_drops_auth(files, monkeypatch, token):
    def handler(req):
        if req.url.port == 8443:
            return httpx.Response(200, content=b"x")
        return httpx.Response(302, headers={"Location": "https://docs.test:8443/x.txt"})

    srv = Server(handler, monkeypatch)
    assert run(url="https://docs.test/x", secret="tok").ok
    assert "authorization" not in srv.calls[1][1]


def test_custom_auth_header_is_sent_raw(files, monkeypatch, token):
    srv = Server(lambda req: httpx.Response(200, content=b"x"), monkeypatch)
    run(url="https://docs.test/x.txt", secret="tok", auth_header="X-Api-Key")
    assert srv.calls[0][1].get("x-api-key") == "s3cret"


def test_too_many_redirects(files, monkeypatch):
    Server(lambda req: httpx.Response(302, headers={"Location": "/again"}), monkeypatch)
    res = run(url="https://docs.test/x")
    assert not res.ok and "redirects" in res.error


def test_placeholders_with_list_input(files, monkeypatch):
    def handler(req):
        if "/bad/" in req.url.path:
            return httpx.Response(500)
        return httpx.Response(200, content=req.url.raw_path)

    srv = Server(handler, monkeypatch)
    items = [{"id": "a b"}, {"id": "bad"}, {"nope": 1}]
    res = run([NodeResult("ok", data=items)], url="https://docs.test/d/{id}/content", max_items=5)
    assert res.ok
    ok, failed, missing = res.data
    assert ok["item"] == items[0] and ok["text"].strip() == "/d/a%20b/content"
    assert failed["error"] == "HTTP 500" and failed["item"] == items[1]
    assert "Missing field 'id'" in missing["error"]
    assert len(srv.calls) == 2


def test_list_max_items_and_all_failed(files, monkeypatch):
    srv = Server(lambda req: httpx.Response(200, content=b"x"), monkeypatch)
    items = [{"id": str(i)} for i in range(5)]
    res = run([NodeResult("ok", data=items)], url="https://docs.test/{id}.txt", max_items=2)
    assert len(res.data) == 2 and len(srv.calls) == 2
    Server(lambda req: httpx.Response(404), monkeypatch)
    res = run([NodeResult("ok", data=items[:2])], url="https://docs.test/{id}.txt")
    assert not res.ok and "All documents failed" in res.error


def test_dict_input_gives_single_document(files, monkeypatch):
    Server(lambda req: httpx.Response(200, content=b"uno"), monkeypatch)
    res = run([NodeResult("ok", data={"id": 7})], url="https://docs.test/{id}.txt")
    assert res.ok and isinstance(res.data, dict) and res.data["name"] == "7.txt"


def test_placeholder_errors(files, monkeypatch):
    Server(lambda req: httpx.Response(200, content=b"x"), monkeypatch)
    assert "Missing field 'id'" in run([NodeResult("ok", data={"x": 1})], url="https://docs.test/{id}").error
    assert "not an object" in run([NodeResult("ok", data="texto")], url="https://docs.test/{id}").error


def test_non_http_scheme_rejected(files, monkeypatch):
    Server(lambda req: httpx.Response(200, content=b"x"), monkeypatch)
    assert not run(url="file:///etc/passwd").ok


# ---------------------------------------------------------------- spec / export


def test_node_spec_registered():
    spec = compiler.NODE_TYPES["input.document"]
    assert spec.runtime_fn == "document_text" and spec.category == "input"
    assert set(spec.optional) >= {"path", "url", "secret", "pattern", "only_new", "max_items", "max_bytes", "timeout"}


def test_standalone_export_compiles_and_runs(tmp_path):
    import subprocess
    import sys

    g = compiler.Graph(
        name="docs",
        nodes=[compiler.Node(id="n1", type="input.document", config={"path": "x.txt", "only_new": True})],
        edges=[],
    )
    src = compiler.compile_standalone(g)
    compile(src, "<standalone>", "exec")
    tree = ast.parse(src)
    defined = {n.name for n in tree.body if isinstance(n, (ast.FunctionDef, ast.ClassDef))}
    assert {"document_text", "_doc_download", "_extract_document", "_state_update", "_origin"} <= defined
    assert "from dedalo" not in src and '"httpx>=0.27.0"' in src
    (tmp_path / "files").mkdir()
    (tmp_path / "files" / "x.txt").write_text("exportado")
    script = tmp_path / "docs.py"
    script.write_text(src, encoding="utf-8")
    out = subprocess.run(
        [sys.executable, "-I", str(script), "--json"],
        cwd=tmp_path, capture_output=True, text=True, timeout=60,
        env={**os.environ, "DEDALO_FILES_DIR": str(tmp_path / "files")},
    )
    assert out.returncode == 0, out.stderr
    assert "exportado" in out.stdout


def test_results_carry_their_path_inside_the_documents_folder(files):
    (files / "compliance" / "a").mkdir(parents=True)
    (files / "compliance" / "b").mkdir()
    put(files, "compliance/a/politica.txt", "uno")
    put(files, "compliance/b/politica.txt", "dos")  # same name in another folder
    res = run(path="compliance", pattern="**/*")
    assert res.ok
    assert sorted(d["path"] for d in res.data) == ["compliance/a/politica.txt", "compliance/b/politica.txt"]
    assert {d["name"] for d in res.data} == {"politica.txt"}
    assert run(path="compliance/a/politica.txt").data["path"] == "compliance/a/politica.txt"
