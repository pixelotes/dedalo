"""Tests of the semantic store core: chunking, keyword (FTS5) and vector search, upserts, deletes."""

import hashlib
import sqlite3

import pytest

from dedalo import runtime as r

DIMS = 64


def bow(texts):
    """Deterministic bag-of-words embedder."""
    out = []
    for t in texts:
        v = [0.0] * DIMS
        for w in t.lower().split():
            v[int(hashlib.md5(w.encode()).hexdigest(), 16) % DIMS] += 1.0
        out.append(v)
    return out


class Counting:
    def __init__(self):
        self.calls = 0
        self.texts = 0

    def __call__(self, texts):
        self.calls += 1
        self.texts += len(texts)
        return bow(texts)


DOCS = [
    {"key": "pw", "title": "Política de contraseñas", "text": "Las contraseñas deben rotarse cada 90 días.\n\nEl MFA es obligatorio para los administradores.", "source": "conf"},
    {"key": "vac", "title": "Vacaciones", "text": "Cada empleado tiene 23 días laborables de vacaciones al año.", "source": "hr"},
] + [{"key": f"x{i}", "text": f"documento de relleno numero {i} sobre otros temas", "source": "misc"} for i in range(20)]


@pytest.fixture(autouse=True)
def workdir(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    yield tmp_path


def keys(res):
    return [x["key"] for x in res["results"]]


def test_chunks_respect_size_and_boundaries():
    text = "\n\n".join(f"Párrafo {i}. " + "palabra " * 60 + "fin." for i in range(10))
    chunks = r._semantic_chunks(text, 800)
    assert len(chunks) == 10 and all(len(c) <= 800 for c in chunks)
    assert all(c.startswith("Párrafo") for c in chunks)
    assert r._semantic_chunks("") == [] and r._semantic_chunks("  \n ") == []
    one = "x" * 3000  # no boundary at all: hard cuts
    assert all(len(c) <= 800 for c in r._semantic_chunks(one, 800))
    assert "".join(r._semantic_chunks(one, 800)) == one


def test_short_paragraphs_merge_with_sentence_overlap():
    text = "\n\n".join(f"Frase {i} uno. Frase {i} dos." for i in range(60))
    chunks = r._semantic_chunks(text, 300)
    assert len(chunks) > 1 and all(len(c) <= 330 for c in chunks)
    # each later chunk starts with the last sentence of the previous one
    for prev, nxt in zip(chunks, chunks[1:]):
        assert nxt.split("\n\n")[0] in prev


def test_keyword_search_without_embeddings():
    counts = r._semantic_upsert("s", DOCS)
    assert counts["added"] == len(DOCS) and counts["embedded"] == 0
    res = r._semantic_search("s", "¿cada cuántos días hay que cambiar la contrasena?")
    assert res["mode"] == "keyword"
    assert keys(res)[0] == "pw"  # accent-insensitive and prefix: contrasena -> contraseñas
    assert r._semantic_search("s", "vacaciones", source="conf")["results"] == []
    hit = r._semantic_search("s", "vacaciones")["results"][0]
    assert hit["title"] == "Vacaciones" and hit["source"] == "hr" and hit["score"] > 0


@pytest.mark.parametrize("query", ['"', "NEAR(", "a OR", "-- ;", "*", "()", ""])
def test_keyword_query_is_safe(query):
    r._semantic_upsert("s", DOCS)
    assert isinstance(r._semantic_search("s", query)["results"], list)


def test_unchanged_documents_are_not_reembedded():
    emb = Counting()
    first = r._semantic_upsert("s", DOCS, embed=("bow", emb))
    assert first["embedded"] == len(DOCS)
    texts = emb.texts
    again = r._semantic_upsert("s", DOCS, embed=("bow", emb))
    assert again["unchanged"] == len(DOCS) and again["embedded"] == 0 and emb.texts == texts
    changed = [dict(DOCS[0], text=DOCS[0]["text"] + " Nuevo párrafo.")]
    out = r._semantic_upsert("s", changed, embed=("bow", emb))
    assert out["updated"] == 1 and out["embedded"] == 1


def test_keyword_store_gets_vectors_when_embeddings_are_turned_on():
    r._semantic_upsert("s", DOCS)
    out = r._semantic_upsert("s", DOCS, embed=("bow", bow))
    assert out["updated"] == len(DOCS)
    assert r._semantic_stats("s")["embedded_chunks"] == r._semantic_stats("s")["chunks"]


def test_embeddings_are_grouped(monkeypatch):
    monkeypatch.setattr(r, "SEMANTIC_EMBED_GROUP", 5)
    emb = Counting()
    r._semantic_upsert("s", DOCS, embed=("bow", emb))
    assert emb.calls >= len(DOCS) // 5 and emb.texts == len(DOCS)


def test_semantic_and_hybrid_search():
    r._semantic_upsert("s", DOCS, embed=("bow", bow))
    sem = r._semantic_search("s", "vacaciones empleado", mode="semantic", embed=("bow", bow))
    assert sem["mode"] == "semantic" and keys(sem)[0] == "vac"
    assert -1.0 <= sem["results"][0]["score"] <= 1.0001
    assert r._semantic_search("s", "vacaciones", embed=("bow", bow))["mode"] == "hybrid"
    hyb = r._semantic_search("s", "rotarse contraseñas", mode="hybrid", embed=("bow", bow), k=3)
    assert keys(hyb)[0] == "pw" and len(hyb["results"]) <= 3
    high = r._semantic_search("s", "vacaciones empleado", mode="semantic", embed=("bow", bow), min_score=0.99)
    assert high["results"] == []


def test_semantic_source_filter():
    r._semantic_upsert("s", DOCS, embed=("bow", bow))
    res = r._semantic_search("s", "vacaciones empleado", mode="semantic", source="misc", embed=("bow", bow))
    assert res["results"] and all(x["source"] == "misc" for x in res["results"])


def test_model_is_recorded_and_enforced():
    r._semantic_upsert("s", DOCS, embed=("bow", bow))
    assert r._semantic_stats("s")["model"] == "bow"
    with pytest.raises(ValueError, match="bow"):
        r._semantic_upsert("s", DOCS, embed=("other", bow))
    with pytest.raises(ValueError, match="bow"):
        r._semantic_search("s", "x", mode="semantic", embed=("other", bow))


def test_modes_validated():
    with pytest.raises(ValueError):
        r._semantic_search("s", "x", mode="fuzzy")
    with pytest.raises(ValueError):
        r._semantic_search("s", "x", mode="semantic")


def test_wrong_vector_count_raises():
    with pytest.raises(RuntimeError):
        r._semantic_upsert("s", DOCS[:2], embed=("bad", lambda texts: bow(texts)[:-1]))


def test_delete_by_key_source_and_age(monkeypatch):
    r._semantic_upsert("s", DOCS)
    assert r._semantic_delete("s", keys=["pw"]) == 1
    assert r._semantic_delete("s", keys=[]) == 0
    assert r._semantic_delete("s", source="misc", keep_keys=["x1", "x2"]) == 18
    assert r._semantic_delete("s") == 0  # no criteria deletes nothing
    assert r._semantic_stats("s")["documents"] == 3
    now = r.time.time()
    monkeypatch.setattr(r.time, "time", lambda: now + 10 * 86400)
    assert r._semantic_delete("s", not_seen_days=5) == 3


def test_seen_is_refreshed_by_unchanged_upsert(monkeypatch):
    r._semantic_upsert("s", DOCS[:1])
    now = r.time.time()
    monkeypatch.setattr(r.time, "time", lambda: now + 10 * 86400)
    r._semantic_upsert("s", DOCS[:1])  # unchanged, but seen again
    assert r._semantic_delete("s", not_seen_days=5) == 0


def test_fts_index_follows_deletes_and_updates():
    r._semantic_upsert("s", DOCS)
    r._semantic_upsert("s", [dict(DOCS[1], text="Ahora hablamos de teletrabajo.")])
    r._semantic_delete("s", keys=["pw"])
    conn = sqlite3.connect(r._semantic_path("s"))
    assert conn.execute("SELECT COUNT(*) FROM chunks_fts WHERE chunks_fts MATCH 'vacaciones'").fetchone()[0] == 1  # title stays, chunk text changed
    assert conn.execute("SELECT COUNT(*) FROM chunks_fts WHERE chunks_fts MATCH 'contraseñas'").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM chunks_fts").fetchone()[0] == conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]


def test_meta_and_skips():
    out = r._semantic_upsert("s", [{"key": "m", "text": "hola", "meta": {"author": "ana"}}, {"key": "", "text": "x"}, {"key": "e", "text": "  "}])
    assert out["added"] == 1
    assert r._semantic_search("s", "hola")["results"][0]["meta"] == {"author": "ana"}


def test_store_name_is_sanitised():
    assert r._semantic_path("../../etc/x").parent.name == "semantic"
    assert r._semantic_path("").name == "default.sqlite"


def test_embedder_dims_and_model_id(monkeypatch):
    monkeypatch.setattr(r, "_embed_texts", lambda texts, **kw: [[1.0] * 100 for _ in texts])
    model_id, fn = r._semantic_embedder(llm="", url="", model="m", secret="", timeout=5, dims=32)
    assert model_id == "m@32" and len(fn(["a"])[0]) == 32
    monkeypatch.delenv("DEDALO_EMBED_MODEL", raising=False)
    with pytest.raises(ValueError):
        r._semantic_embedder(llm="", url="", model="", secret="", timeout=5)
