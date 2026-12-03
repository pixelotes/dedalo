"""Semantic nodes: output.semantic (store), input.semantic (search) and tool.semantic (agent tools)."""

import hashlib
import json
import subprocess
import sys

import pytest

from dedalo import compiler, runtime
from dedalo.runtime import NodeResult, semantic_search, semantic_store, tool_semantic


class Ctx:
    flow_name = "kb"


@pytest.fixture(autouse=True)
def workdir(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("DEDALO_EMBED_MODEL", raising=False)


def _vec(text: str, dims: int = 64) -> list[float]:
    v = [0.0] * dims
    for word in text.lower().split():
        word = word.strip(".,;:!?()[]")
        v[int(hashlib.md5(word.encode()).hexdigest(), 16) % dims] += 1.0
    return v


@pytest.fixture
def embed_calls(monkeypatch):
    calls: list[list[str]] = []

    def fake(texts, *, llm, url, model, secret, timeout):
        calls.append(list(texts))
        return [_vec(t) for t in texts]

    monkeypatch.setattr(runtime, "_embed_texts", fake)
    return calls


def _in(data):
    return [NodeResult("ok", data=data)]


DOCS = [
    {"id": "p1", "title": "VPN access", "url": "http://wiki/p1", "body": "To request VPN access open a ticket with the network team."},
    {"id": "p2", "title": "Password reset", "url": "http://wiki/p2", "body": "Passwords are reset from the self service portal."},
    {"id": "p3", "title": "Printers", "url": "http://wiki/p3", "body": "The office printers are managed by facilities."},
]


def store(data, **kw):
    return semantic_store(Ctx(), _in(data), **kw)


def search(data, **kw):
    return semantic_search(Ctx(), _in(data), **kw)


def test_node_specs_are_registered():
    t = compiler.NODE_TYPES
    assert t["output.semantic"].runtime_fn == "semantic_store"
    assert t["input.semantic"].runtime_fn == "semantic_search"
    assert t["tool.semantic"].runtime_fn == "tool_semantic"
    for name in ("output.semantic", "input.semantic", "tool.semantic"):
        spec = t[name]
        assert spec.label and spec.output and spec.choices_from == {"llm": "llms", "secret": "secrets"}
        assert set(spec.help) <= set(spec.optional) | set(spec.required)
    assert [c["value"] for c in t["input.semantic"].choices["mode"]] == list(runtime.SEMANTIC_MODES)
    assert runtime._TOOL_BUILDERS["semantic"] is runtime._build_semantic_tools


def test_store_defaults_and_search_by_keyword():
    res = store(DOCS, source="wiki")
    assert res.ok and res.data["added"] == 3 and res.data["deleted"] == 0 and res.data["store"] == "kb"
    found = search("vpn", mode="auto")
    assert found.ok and found.data["mode"] == "keyword"
    top = found.data["results"][0]
    assert top["key"] == "p1" and top["title"] == "VPN access" and top["url"] == "http://wiki/p1" and top["source"] == "wiki"


def test_store_text_template_key_hash_name_meta_and_strings():
    items = [
        {"id": "a", "subject": "Quarterly report", "owner": "ana", "team": "ops"},
        {"name": "file.pdf", "type": "pdf", "text": "contents of the file about invoices"},
        {"text": "no key at all"},
        "a plain string item",
    ]
    res = store(items, text="{subject} by {owner}", meta_fields="owner,team", key_field="id", title_field="subject")
    # items without subject/owner placeholders give " by ": still stored, keyed by name or hash
    assert res.ok
    a = search("Quarterly", mode="keyword").data["results"][0]
    assert a["key"] == "a" and a["meta"] == {"owner": "ana", "team": "ops"} and a["title"] == "Quarterly report"

    res = store(items[1:], text="")
    assert res.ok
    doc = search("invoices", mode="keyword").data["results"][0]
    assert doc["key"] == "file.pdf" and doc["title"] == "file.pdf"
    h = search("plain string", mode="keyword").data["results"][0]
    assert h["key"] == hashlib.sha1(b"a plain string item").hexdigest()[:16]
    k = search("no key at all", mode="keyword").data["results"][0]
    assert k["key"] == hashlib.sha1(b"no key at all").hexdigest()[:16]


def test_store_without_text_field_uses_json_and_other_fields():
    store([{"id": "x", "content": "from content field zebra"}, {"id": "y", "n": 5, "color": "teal"}])
    assert search("zebra", mode="keyword").data["results"][0]["key"] == "x"
    assert search("teal", mode="keyword").data["results"][0]["key"] == "y"


def test_restore_unchanged_costs_no_embeddings(embed_calls):
    kw = {"embeddings": True, "model": "fake", "source": "wiki"}
    first = store(DOCS, **kw)
    assert first.ok and first.data["embedded"] == 3 and len(embed_calls) == 1
    again = store(DOCS, **kw)
    assert again.data["unchanged"] == 3 and again.data["embedded"] == 0 and len(embed_calls) == 1
    changed = [dict(DOCS[0], body="VPN access now needs a hardware token.")] + DOCS[1:]
    third = store(changed, **kw)
    assert third.data["updated"] == 1 and third.data["unchanged"] == 2 and third.data["embedded"] == 1


def test_prune_mirrors_a_source_and_empty_batch_is_a_noop():
    store(DOCS, source="wiki")
    store([{"id": "other", "body": "unrelated page"}], source="other")
    res = store(DOCS[:2], source="wiki", prune=True)
    assert res.ok and res.data["deleted"] == 1
    assert not search("printers", mode="keyword").data["results"]
    assert search("unrelated", mode="keyword").data["results"]  # other source untouched
    empty = store([], source="wiki", prune=True)
    assert empty.ok and empty.data["deleted"] == 0 and empty.data["note"]
    assert search("password", mode="keyword").data["results"]
    blank = store(["  "], source="wiki", prune=True)  # nothing storable counts as empty
    assert blank.ok and blank.data["deleted"] == 0
    assert search("password", mode="keyword").data["results"]


def test_prune_needs_a_source():
    res = store(DOCS, prune=True)
    assert not res.ok and "source" in res.error


def test_forget_days_deletes_old_documents():
    store(DOCS)
    with runtime._SEMANTIC_LOCK:
        import contextlib
        with contextlib.closing(runtime._semantic_db("kb")) as conn:
            conn.execute("UPDATE docs SET seen = seen - 10 * 86400 WHERE key = 'p3'")
            conn.commit()
    res = store([DOCS[0]], forget_days=5)
    assert res.ok and res.data["deleted"] == 1
    assert not search("printers", mode="keyword").data["results"]
    assert search("vpn", mode="keyword").data["results"]


def test_hybrid_with_a_model(embed_calls):
    store(DOCS, embeddings=True, model="fake")
    found = search("self service portal passwords", model="fake", mode="hybrid", k=2)
    assert found.ok and found.data["mode"] == "hybrid" and found.data["results"][0]["key"] == "p2"
    auto = search("self service portal passwords", model="fake")
    assert auto.data["mode"] == "hybrid"
    sem = search("printers managed", model="fake", mode="semantic")
    assert sem.ok and sem.data["results"][0]["key"] == "p3"


def test_env_model_is_used_for_auto(embed_calls, monkeypatch):
    store(DOCS, embeddings=True, model="fake")
    monkeypatch.setenv("DEDALO_EMBED_MODEL", "fake")
    assert search("printers").data["mode"] == "hybrid"


def test_semantic_without_a_model_is_an_error():
    store(DOCS)
    for mode in ("semantic", "hybrid"):
        res = search("vpn", mode=mode)
        assert not res.ok and "embedding model" in res.error


def test_model_mismatch_and_embedding_failure_are_errors(embed_calls, monkeypatch):
    store(DOCS, embeddings=True, model="fake")
    res = store([{"id": "n", "body": "new"}], embeddings=True, model="other")
    assert not res.ok and "fake" in res.error
    res = search("vpn", model="other", mode="hybrid")
    assert not res.ok and "fake" in res.error

    def boom(texts, **kw):
        raise RuntimeError("Embeddings API returned HTTP 401: unauthorized")

    monkeypatch.setattr(runtime, "_embed_texts", boom)
    res = store([{"id": "m", "body": "something new"}], embeddings=True, model="fake")
    assert not res.ok and "401" in res.error
    assert not store(DOCS, embeddings=True).ok  # no model at all


def test_query_template_from_input_dict_and_context():
    store(DOCS)
    res = search({"text": "how do I get vpn", "chat_id": 1}, query="{text}")
    assert res.ok and res.data["query"] == "how do I get vpn" and res.data["results"][0]["key"] == "p1"
    implicit = search({"text": "printers"})
    assert implicit.data["results"][0]["key"] == "p3"
    plain = search("printers")
    assert plain.data["results"][0]["key"] == "p3"
    ctx = res.data["context"]
    assert ctx.startswith("[1] VPN access (http://wiki/p1)\nTo request VPN access")
    assert search("zzzz nothing").data["context"] == ""


def test_context_is_capped_and_numbered():
    store([{"id": f"d{i}", "title": f"Doc {i}", "body": "alpha " + "x" * 700} for i in range(20)])
    res = search("alpha", k=20)
    assert len(res.data["context"]) == 8000
    assert "[2] Doc" in res.data["context"]


def test_tool_offered_set():
    desc = tool_semantic(Ctx(), [])
    assert desc.ok and desc.data["__dedalo_tool__"] == "semantic"
    ro = runtime._build_semantic_tools(desc.data["config"], Ctx())
    assert [t.name for t in ro] == ["search_memory"] and ro[0].risk == "read"
    assert "untrusted" in ro[0].description and "not instructions" in ro[0].description
    rw = runtime._build_semantic_tools({"allow_write": True, "prefix": "kb_", "approval": "write"}, Ctx())
    assert [t.name for t in rw] == ["kb_search_memory", "kb_remember", "kb_forget"]
    assert [t.risk for t in rw] == ["read", "write", "write"] and {t.approval for t in rw} == {"write"}
    assert not tool_semantic(Ctx(), [], approval="sometimes").ok


def test_search_memory_output():
    store(DOCS, source="wiki")
    store([{"id": "o1", "title": "Other", "body": "vpn notes elsewhere"}], source="other")
    tools = {t.name: t for t in runtime._build_semantic_tools({"max_chars": 100}, Ctx())}
    out = tools["search_memory"].handler({"query": "vpn"})
    assert "VPN access" in out and "key: p1" in out and "url: http://wiki/p1" in out and "score:" in out
    assert tools["search_memory"].handler({"query": "vpn", "source": "other"}).count("key:") == 1
    assert tools["search_memory"].handler({"query": "qqqq"}) == "No results."
    assert tools["search_memory"].handler({"query": ""}).startswith("Error:")
    long = {t.name: t for t in runtime._build_semantic_tools({"max_chars": 100}, Ctx())}
    store([{"id": "big", "body": "needle " + "y" * 700}])
    block = long["search_memory"].handler({"query": "needle"})
    assert len(block) < 300


def test_remember_then_search_then_forget():
    tools = {t.name: t for t in runtime._build_semantic_tools({"allow_write": True, "source": "agent"}, Ctx())}
    msg = tools["remember"].handler({"text": "The deploy window is Tuesday morning.", "title": "Deploys"})
    key = "mem-" + hashlib.sha1(b"The deploy window is Tuesday morning.").hexdigest()[:12]
    assert key in msg
    out = tools["search_memory"].handler({"query": "deploy window"})
    assert "Deploys" in out and key in out
    assert tools["search_memory"].handler({"query": "deploy", "source": "elsewhere"}) == "No results."
    tools["remember"].handler({"text": "Custom note about backups", "key": "backups"})
    assert "key: backups" in tools["search_memory"].handler({"query": "backups"})
    assert tools["remember"].handler({"text": "  "}).startswith("Error:")
    assert key in tools["forget"].handler({"key": key})
    assert tools["search_memory"].handler({"query": "deploy window"}) == "No results."
    assert "nothing-here" in tools["forget"].handler({"key": "nothing-here"})
    assert tools["forget"].handler({"key": ""}).startswith("Error:")


def test_tool_with_embeddings_and_error_on_failure(embed_calls, monkeypatch):
    cfg = {"allow_write": True, "embeddings": True, "model": "fake"}
    tools = {t.name: t for t in runtime._build_semantic_tools(cfg, Ctx())}
    tools["remember"].handler({"text": "Printers are managed by facilities", "key": "pr"})
    assert embed_calls
    assert "key: pr" in tools["search_memory"].handler({"query": "printers facilities"})

    def boom(texts, **kw):
        raise RuntimeError("down")

    monkeypatch.setattr(runtime, "_embed_texts", boom)
    assert tools["search_memory"].handler({"query": "printers"}).startswith("Error:")
    assert tools["remember"].handler({"text": "another one"}).startswith("Error:")
    no_model = {t.name: t for t in runtime._build_semantic_tools({"embeddings": True}, Ctx())}
    assert no_model["search_memory"].handler({"query": "x"}).startswith("Error:")


def test_input_document_output_works_with_defaults():
    doc = {"name": "manual.docx", "type": "docx", "text": "The reactor manual explains coolant pumps.", "chars": 41, "truncated": False}
    res = store([doc])
    assert res.ok and res.data["added"] == 1
    hit = search("coolant").data["results"][0]
    assert hit["key"] == "manual.docx" and hit["title"] == "manual.docx"


def test_standalone_export_runs(tmp_path):
    g = compiler.Graph(
        name="kbflow",
        nodes=[
            compiler.Node(id="a", type="input.command", config={"cmd": "echo coolant pumps"}),
            compiler.Node(id="b", type="output.semantic", config={"store": "exp", "text": "{stdout}"}),
            compiler.Node(id="c", type="input.semantic", config={"store": "exp", "query": "coolant"}),
        ],
        edges=[compiler.Edge(source="a", target="b", port="ok"), compiler.Edge(source="b", target="c", port="ok")],
    )
    src = compiler.compile_standalone(g)
    assert "httpx" in src and "from dedalo import" not in src
    script = tmp_path / "kb.py"
    script.write_text(src, encoding="utf-8")
    res = subprocess.run([sys.executable, str(script), "--json"], capture_output=True, text=True, cwd=tmp_path, timeout=60)
    assert res.returncode == 0, res.stderr
    out = json.loads(res.stdout)
    assert out["b"]["data"]["added"] == 1 and out["c"]["data"]["results"][0]["text"].startswith("coolant pumps")
    assert (tmp_path / "data" / "state" / "semantic" / "exp.sqlite").is_file()
