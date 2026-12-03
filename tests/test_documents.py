import io
import sys
import types
import zipfile

import pytest

from dedalo import runtime
from dedalo.runtime import _extract_document as ex

W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
S = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
R = 'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'
A = 'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"'


def mkzip(files: dict, **kw) -> io.BytesIO:
    bio = io.BytesIO()
    with zipfile.ZipFile(bio, "w", zipfile.ZIP_DEFLATED) as z:
        for k, v in files.items():
            z.writestr(k, v)
    bio.seek(0)
    return bio


def docx(body: str) -> io.BytesIO:
    return mkzip({
        "[Content_Types].xml": '<Types><Override ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>',
        "word/document.xml": f"<w:document {W}><w:body>{body}</w:body></w:document>",
    })


def p(text, style=""):
    st = f'<w:pPr><w:pStyle w:val="{style}"/></w:pPr>' if style else ""
    return f"<w:p>{st}<w:r><w:t>{text}</w:t></w:r></w:p>"


def xlsx(sheets: dict, shared=()) -> io.BytesIO:
    wb = "".join(f'<sheet name="{n}" sheetId="{i}" r:id="rId{i}"/>' for i, n in enumerate(sheets, 1))
    rels = "".join(f'<Relationship Id="rId{i}" Target="worksheets/sheet{i}.xml"/>' for i in range(1, len(sheets) + 1))
    files = {
        "[Content_Types].xml": '<Types><Override ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/></Types>',
        "xl/workbook.xml": f"<workbook {S} {R}><sheets>{wb}</sheets></workbook>",
        "xl/_rels/workbook.xml.rels": f"<Relationships>{rels}</Relationships>",
        "xl/sharedStrings.xml": f"<sst {S}>" + "".join(f"<si><t>{s}</t></si>" for s in shared) + "</sst>",
    }
    for i, rows in enumerate(sheets.values(), 1):
        files[f"xl/worksheets/sheet{i}.xml"] = f"<worksheet {S}><sheetData>{rows}</sheetData></worksheet>"
    return mkzip(files)


def pptx(n=3) -> io.BytesIO:
    files = {"[Content_Types].xml": '<Types><Override ContentType="application/vnd.openxmlformats-officedocument.presentationml.slide+xml"/></Types>'}
    for i in range(1, n + 1):
        files[f"ppt/slides/slide{i}.xml"] = f"<p:sld {A} xmlns:p='x'><a:p><a:r><a:t>Slide text {i}</a:t></a:r></a:p></p:sld>"
    return mkzip(files)


T = 'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0" xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0" xmlns:office="o"'


def odf(mime: str, body: str) -> io.BytesIO:
    return mkzip({"mimetype": mime, "content.xml": f"<office:document-content {T}><office:body>{body}</office:body></office:document-content>"})


def test_docx_text_headings_tables():
    body = (
        p("Report", "Title") + p("Intro", "Heading1") + p("Sub", "Heading2") + p("plain text")
        + "<w:p><w:r><w:t>a</w:t><w:tab/><w:t>b</w:t><w:br/><w:t>c</w:t></w:r></w:p>"
        + "<w:tbl><w:tr><w:tc>" + p("A1") + "</w:tc><w:tc>" + p("B1") + "</w:tc></w:tr>"
        "<w:tr><w:tc>" + p("A2") + "</w:tc><w:tc>" + p("B2") + "</w:tc></w:tr></w:tbl>"
    )
    r = ex(docx(body), "x.bin")
    assert r["type"] == "docx" and not r["truncated"] and "error" not in r
    assert "# Report\n" in r["text"] and "# Intro\n" in r["text"] and "## Sub\n" in r["text"]
    assert "plain text\n" in r["text"] and "a\tb\nc" in r["text"]
    assert "A1 | B1\nA2 | B2" in r["text"]
    assert r["chars"] == len(r["text"])


def test_xlsx_shared_strings_gaps_and_types():
    rows = (
        '<row r="1"><c r="A1" t="s"><v>0</v></c><c r="C1" t="s"><v>1</v></c></row>'
        '<row r="2"><c r="A2"><v>42</v></c><c r="B2" t="b"><v>1</v></c><c r="C2" t="inlineStr"><is><t>inl</t></is></c><c r="D2" t="str"><v>fx</v></c></row>'
        '<row r="3"/>'
        '<row r="5"><c r="B5"><v>7</v></c></row>'
    )
    r = ex(xlsx({"Data": rows}, ["Name", "Qty"]))
    assert r["type"] == "xlsx" and r["sheets"] == ["Data"]
    assert r["text"] == "## Data\nName\t\tQty\n42\tTRUE\tinl\tfx\n\t7\n"


def test_xlsx_sheet_filter_and_max_rows():
    rows = "".join(f'<row r="{i}"><c r="A{i}"><v>{i}</v></c></row>' for i in range(1, 6))
    book = xlsx({"One": rows, "Two": '<row r="1"><c r="A1"><v>99</v></c></row>'})
    r = ex(book, sheets="two")
    assert r["sheets"] == ["Two"] and "99" in r["text"] and "## One" not in r["text"]
    r = ex(book, max_rows=2, sheets="One, Nope")
    assert r["text"] == "## One\n1\n2\n" and "Nope" in r["warning"]
    assert "error" in ex(book, sheets="Nope")


def test_max_chars_early_stop():
    body = "".join(p("x" * 100) for _ in range(50))
    r = ex(docx(body), max_chars=250)
    assert r["truncated"] and r["chars"] == 250 == len(r["text"])
    r = ex(docx(p("short")), max_chars=250)
    assert not r["truncated"]


def test_pptx_pages():
    r = ex(pptx(3))
    assert r["type"] == "pptx" and r["pages"] == 3
    assert r["text"].index("slide 1") < r["text"].index("Slide text 1") < r["text"].index("slide 2")
    r = ex(pptx(3), max_pages=2)
    assert r["pages"] == 2 and "Slide text 3" not in r["text"]


def test_odt_and_ods_odp():
    odt = odf(
        "application/vnd.oasis.opendocument.text",
        '<text:h text:outline-level="2">Title</text:h><text:p>Hello<text:s text:c="2"/>world<text:tab/>x</text:p>'
        '<table:table><table:table-row><table:table-cell><text:p>a</text:p></table:table-cell>'
        '<table:table-cell><text:p>b</text:p></table:table-cell></table:table-row></table:table>',
    )
    r = ex(odt)
    assert r["type"] == "odt" and "## Title\n" in r["text"] and "Hello  world\tx" in r["text"] and "a | b" in r["text"]
    ods = odf(
        "application/vnd.oasis.opendocument.spreadsheet",
        '<table:table table:name="S1"><table:table-row><table:table-cell><text:p>a</text:p></table:table-cell>'
        '<table:table-cell/><table:table-cell><text:p>c</text:p></table:table-cell></table:table-row></table:table>'
        '<table:table table:name="S2"><table:table-row><table:table-cell><text:p>z</text:p></table:table-cell></table:table-row></table:table>',
    )
    r = ex(ods)
    assert r["type"] == "ods" and r["sheets"] == ["S1", "S2"] and "a\t\tc" in r["text"]
    r = ex(ods, sheets="S2")
    assert r["sheets"] == ["S2"] and "a" not in r["text"].replace("## S2", "")
    odp = odf("application/vnd.oasis.opendocument.presentation", "<draw:page xmlns:draw='d'><text:p>one</text:p></draw:page>")
    assert ex(odp)["pages"] == 1


def test_magic_bytes_beat_extension(tmp_path):
    f = tmp_path / "fake.pdf"
    f.write_bytes(docx(p("real docx")).getvalue())
    r = ex(f)
    assert r["type"] == "docx" and r["name"] == "fake.pdf" and "real docx" in r["text"]


def test_zip_bomb_rejected():
    bomb = mkzip({"[Content_Types].xml": "wordprocessingml", "word/document.xml": "0" * (5 * 1024 * 1024)})
    r = ex(bomb)
    assert "error" in r and r["text"] == "" and "compression" in r["error"]


def test_zip_total_size_rejected(monkeypatch):
    monkeypatch.setattr(runtime, "_DOC_MAX_UNCOMPRESSED", 10)
    r = ex(docx(p("some text that is longer than ten bytes")))
    assert "error" in r


def test_unsupported_and_legacy():
    r = ex(io.BytesIO(b"\x00\x01\x02\x03binary" * 10))
    assert "error" in r and "PDF" in r["error"] and "DOCX" in r["error"]
    r = ex(io.BytesIO(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"x" * 50), "a.doc")
    assert "error" in r and ".doc" in r["error"]
    assert "error" in ex(io.BytesIO(b""))
    assert "error" in ex(io.BytesIO(b"PK\x03\x04garbage"))


def test_html_and_text_passthrough():
    r = ex(io.BytesIO(b"<html><head><style>p{}</style></head><body><script>x()</script><p>Hello   <b>world</b></p></body></html>"))
    assert r["type"] == "html" and r["text"] == "Hello world"
    r = ex(io.BytesIO("café plain".encode()))
    assert r["type"] == "text" and r["text"] == "café plain"
    r = ex(io.BytesIO("café".encode("latin-1")))
    assert r["text"] == "café"
    r = ex(io.BytesIO(b"abcdefghij" * 100), max_chars=15)
    assert r["truncated"] and r["chars"] == 15


PDF = b"%PDF-1.4\n%fake"


class FakeProc:
    def __init__(self, out: bytes, rc=0, chunk=4):
        self._buf = io.BytesIO(out)
        self._chunk = chunk
        self.returncode = rc
        self.killed = False
        self.stdout = self

    def read1(self, n):
        return self._buf.read(self._chunk)

    def close(self):
        pass

    def kill(self):
        self.killed = True

    def wait(self):
        return self.returncode


def test_pdf_pdftotext(monkeypatch):
    calls = []

    def popen(argv, **kw):
        calls.append(argv)
        return FakeProc("Hola é\fPagina dos\f".encode())

    monkeypatch.setattr(runtime.shutil, "which", lambda n: "/usr/bin/pdftotext" if n == "pdftotext" else None)
    monkeypatch.setattr(runtime.subprocess, "Popen", popen)
    monkeypatch.setenv("DEDALO_SANDBOX", "off")
    r = ex(io.BytesIO(PDF), "a.pdf", max_pages=2)
    assert r["type"] == "pdf" and r["pages"] == 2 and "Hola é" in r["text"] and "Pagina dos" in r["text"]
    assert calls[0][:2] == ["/usr/bin/pdftotext", "-enc"] and "-l" in calls[0] and calls[0][-1] == "-"
    assert "warning" not in r


def test_pdf_pdftotext_stops_at_max_chars(monkeypatch):
    procs = []

    def popen(argv, **kw):
        procs.append(FakeProc(b"x" * 100000, chunk=1000))
        return procs[0]

    monkeypatch.setattr(runtime.shutil, "which", lambda n: "/usr/bin/pdftotext" if n == "pdftotext" else None)
    monkeypatch.setattr(runtime.subprocess, "Popen", popen)
    monkeypatch.setenv("DEDALO_SANDBOX", "off")
    r = ex(io.BytesIO(PDF), max_chars=2500)
    assert r["truncated"] and r["chars"] == 2500 and procs[0].killed


def test_pdf_pdftotext_failure(monkeypatch):
    monkeypatch.setattr(runtime.shutil, "which", lambda n: "/usr/bin/pdftotext" if n == "pdftotext" else None)
    monkeypatch.setattr(runtime.subprocess, "Popen", lambda argv, **kw: FakeProc(b"", rc=1))
    monkeypatch.setenv("DEDALO_SANDBOX", "off")
    r = ex(io.BytesIO(PDF))
    assert "pdftotext failed" in r["error"] and r["text"] == ""


def _fake_pypdf(monkeypatch, pages):
    mod = types.ModuleType("pypdf")

    class Page:
        def __init__(self, t):
            self.t = t

        def extract_text(self):
            return self.t

    class PdfReader:
        def __init__(self, src):
            self.pages = [Page(t) for t in pages]

    mod.PdfReader = PdfReader
    monkeypatch.setitem(sys.modules, "pypdf", mod)


def test_pdf_pypdf_fallback(monkeypatch):
    monkeypatch.setattr(runtime.shutil, "which", lambda n: None)
    _fake_pypdf(monkeypatch, ["page one text", "page two text", "page three text"])
    r = ex(io.BytesIO(PDF), max_pages=2)
    assert r["pages"] == 2 and "page two" in r["text"] and "three" not in r["text"]
    r = ex(io.BytesIO(PDF), max_chars=15)
    assert r["truncated"] and r["chars"] == 15


def test_pdf_no_backend(monkeypatch):
    monkeypatch.setattr(runtime.shutil, "which", lambda n: None)
    monkeypatch.setitem(sys.modules, "pypdf", None)  # fuerza ImportError
    r = ex(io.BytesIO(PDF))
    assert r["text"] == "" and "pdftotext" in r["error"] and "dedalo[pdf]" in r["error"]


def test_pdf_empty_text_warning(monkeypatch):
    monkeypatch.setattr(runtime.shutil, "which", lambda n: None)
    _fake_pypdf(monkeypatch, ["", "  "])
    r = ex(io.BytesIO(PDF))
    assert "error" not in r and "scanned" in r["warning"] and "OCR" in r["warning"]


def test_pdf_real_with_pypdf(monkeypatch, tmp_path):
    pypdf = pytest.importorskip("pypdf")
    w = pypdf.PdfWriter()
    w.add_blank_page(100, 100)
    f = tmp_path / "blank.pdf"
    with open(f, "wb") as fh:
        w.write(fh)
    monkeypatch.setattr(runtime.shutil, "which", lambda n: None)
    r = ex(f)
    assert r["type"] == "pdf" and "warning" in r
