"""Tests de la división de mensajes largos de Telegram."""
from __future__ import annotations

import re

from dedalo import runtime

LIMIT = 4000


def test_short_text_unchanged():
    assert runtime._split_telegram_text("hola <b>mundo</b>", "HTML") == ["hola <b>mundo</b>"]


def test_paragraph_split_and_limit():
    paras = ["p%d " % i + "x" * 900 for i in range(10)]
    parts = runtime._split_telegram_text("\n\n".join(paras), "texto")
    assert len(parts) > 1
    assert all(len(p) <= LIMIT for p in parts)
    for p in parts:
        assert p.startswith("p")  # cut at paragraph boundaries
    assert "".join(parts).replace("\n", "").replace(" ", "") == "".join(paras).replace(" ", "")


def test_hard_cut_long_word():
    parts = runtime._split_telegram_text("a" * 9000, "texto")
    assert all(len(p) <= LIMIT for p in parts)
    assert "".join(parts) == "a" * 9000


def test_html_tags_closed_and_reopened():
    body = " ".join(["palabra"] * 1200)
    text = f'<b>intro <a href="https://x.test/?a=1&amp;b=2">{body}</a> fin</b>'
    parts = runtime._split_telegram_text(text, "HTML")
    assert len(parts) >= 2
    for p in parts:
        assert len(p) <= LIMIT
        assert p.count("<b>") == p.count("</b>")
        assert len(re.findall(r"<a href", p)) == p.count("</a>")
    assert parts[1].startswith('<b><a href="https://x.test/?a=1&amp;b=2">')
    assert parts[0].endswith("</a></b>")


def test_html_pre_code_attributes_preserved():
    code = "\n".join(f"line {i}" for i in range(1500))
    parts = runtime._split_telegram_text(f'<pre><code class="language-py">{code}</code></pre>', "HTML")
    assert len(parts) >= 2
    for p in parts:
        assert p.startswith('<pre><code class="language-py">')
        assert p.endswith("</code></pre>")


def test_never_splits_entity_or_tag():
    text = "&amp;" * 3000 + "<i>x</i>" * 1000
    parts = runtime._split_telegram_text(text, "HTML")
    assert len(parts) >= 2
    for p in parts:
        assert len(p) <= LIMIT
        assert re.sub(r"&amp;|<i>|</i>|x", "", p) == ""
        assert p.count("<i>") == p.count("</i>")


def test_markdown_fence_closed_and_reopened():
    code = "\n".join(f"print({i})" for i in range(1000))
    parts = runtime._split_telegram_text(f"intro\n```python\n{code}\n```\nfin", "Markdown")
    assert len(parts) >= 2
    for p in parts:
        assert len(p) <= LIMIT
        assert p.count("```") % 2 == 0
    assert parts[1].startswith("```python\n")


class _Resp:
    def __init__(self, status=200, text=""):
        self.status_code = status
        self.text = text


def _client(posts, fail_at=None):
    class C:
        def __init__(self, *a, **k):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            pass

        def post(self, url, json=None, **k):
            posts.append(json)
            if fail_at is not None and len(posts) == fail_at:
                return _Resp(400, "boom")
            return _Resp()

    return C


def test_max_messages_truncation(monkeypatch):
    posts: list = []
    monkeypatch.setattr(runtime.httpx, "Client", _client(posts))
    long = "\n\n".join("x" * 1500 for _ in range(20))
    monkeypatch.setenv("DEDALO_TELEGRAM_TOKEN", "t")
    res = runtime.telegram(None, [runtime.NodeResult("ok", data=long)], chat_id="1", parse_mode="texto", max_messages=2)
    assert res.ok
    assert len(posts) == 2
    assert posts[-1]["text"].endswith("(truncated)")
    assert all(len(p["text"]) <= 4096 for p in posts)
    assert "parse_mode" not in posts[0]


def test_error_midway_reports_parts_sent(monkeypatch):
    posts: list = []
    monkeypatch.setattr(runtime.httpx, "Client", _client(posts, fail_at=2))
    monkeypatch.setenv("DEDALO_TELEGRAM_TOKEN", "t")
    long = "\n\n".join("y" * 1500 for _ in range(6))
    res = runtime.telegram(None, [runtime.NodeResult("ok", data=long)], chat_id="1", parse_mode="HTML")
    assert not res.ok
    assert "1 of" in res.error and "parts sent" in res.error
    assert len(posts) == 2


def test_single_message_keeps_message(monkeypatch):
    posts: list = []
    monkeypatch.setattr(runtime.httpx, "Client", _client(posts))
    monkeypatch.setenv("DEDALO_TELEGRAM_TOKEN", "t")
    res = runtime.telegram(None, [runtime.NodeResult("ok", data="hola")], chat_id="1")
    assert res.ok and res.data == "Telegram message sent successfully"
    assert posts[0]["parse_mode"] == "HTML"


def test_code_indentation_kept_across_cut():
    md = "intro\n\n```python\n" + "\n".join(f"    v{i} = {i}" for i in range(400)) + "\n```"
    parts = runtime._split_telegram_text(md, "Markdown", 1000)
    assert len(parts) > 1
    for p in parts[1:]:
        assert p.startswith("```python\n    v")  # reopened fence, indentation intact
    html = "<pre>" + "\n".join(f"    w{i}" for i in range(400)) + "</pre>"
    hparts = runtime._split_telegram_text(html, "HTML", 1000)
    assert all(p.startswith("<pre>    w") for p in hparts)
