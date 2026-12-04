"""Tests del nodo input.telegram y de las novedades de output.telegram (destino, reply_to, botones)."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from dedalo import compiler, runtime

FLOW = "gym"


class _Resp:
    status_code = 200
    text = "{}"


def _client(posts: list):
    class C:
        def __init__(self, *a, **k):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            pass

        def post(self, url, json=None, **k):
            posts.append(json)
            return _Resp()

    return C


@pytest.fixture
def posts(monkeypatch):
    out: list = []
    monkeypatch.setattr(runtime.httpx, "Client", _client(out))
    monkeypatch.setenv("DEDALO_TELEGRAM_TOKEN", "t")
    monkeypatch.delenv("DEDALO_TELEGRAM_CHAT_ID", raising=False)
    return out


def _ctx(payload=None, flow=FLOW):
    return SimpleNamespace(payload=payload, flow_name=flow)


def _tg_payload(**extra):
    return {"source": "telegram", "chat_id": "42", "user": {"id": "42"}, "text": "/gym x", "command": "/gym",
            "args": "x", "message_id": 7, "reply_to_text": "", "date": "2026-01-01T00:00:00+00:00", **extra}


def _send(ctx, data="hola", **cfg):
    return runtime.telegram(ctx, [runtime.NodeResult("ok", data=data)], **cfg)


# -- input.telegram -----------------------------------------------------------

def test_trigger_returns_telegram_payload():
    payload = _tg_payload()
    res = runtime.telegram_trigger(_ctx(payload), [])
    assert res.ok and res.data is payload


def test_trigger_sample_without_payload():
    for ctx in (_ctx(None), _ctx({"source": "webhook"})):
        res = runtime.telegram_trigger(ctx, [])
        assert res.ok and res.data["source"] == "telegram"
        assert res.data["command"] == "/gym" and res.data["args"] == "press banca 4x8 80"


def test_spec_defaults():
    spec = compiler.NODE_TYPES["input.telegram"]
    assert spec.category == "input" and spec.runtime_fn == "telegram_trigger"
    assert spec.optional == {
        "token_secret": "telegram-token", "chats": "", "commands": "", "description": "",
        "documents": "off", "max_chars": 20000, "reply_on_error": True,
    }
    out = compiler.NODE_TYPES["output.telegram"].optional
    assert out["reply_to"] is False and out["buttons"] == ""


def test_standalone_export_rejected():
    g = compiler.Graph(
        name="gym",
        nodes=[compiler.Node(id="n1", type="input.telegram", config={}),
               compiler.Node(id="n2", type="output.telegram", config={})],
        edges=[compiler.Edge(source="n1", target="n2", port="ok")],
    )
    with pytest.raises(compiler.GraphError) as exc:
        compiler.compile_standalone(g)
    assert "input.telegram" in str(exc.value)


# -- output.telegram: destination and reply -----------------------------------

def test_replies_to_payload_chat(posts):
    assert _send(_ctx(_tg_payload())).ok
    assert posts[0]["chat_id"] == "42"
    assert "reply_parameters" not in posts[0]


def test_explicit_chat_id_wins(posts, monkeypatch):
    monkeypatch.setenv("DEDALO_TELEGRAM_CHAT_ID", "99")
    _send(_ctx(_tg_payload()), chat_id="5")
    assert posts[0]["chat_id"] == "5"


def test_env_fallback_without_telegram_payload(posts, monkeypatch):
    monkeypatch.setenv("DEDALO_TELEGRAM_CHAT_ID", "99")
    _send(_ctx({"source": "webhook", "chat_id": "1"}))
    assert posts[0]["chat_id"] == "99"


def test_no_destination_is_error(posts):
    assert not _send(_ctx(None)).ok


def test_reply_parameters_first_part_only(posts):
    long = "\n\n".join("x" * 1500 for _ in range(4))
    assert _send(_ctx(_tg_payload()), data=long, parse_mode="texto", reply_to=True).ok
    assert len(posts) > 1
    assert posts[0]["reply_parameters"] == {"message_id": 7, "allow_sending_without_reply": True}
    assert all("reply_parameters" not in p for p in posts[1:])


def test_reply_to_ignored_without_telegram_trigger(posts):
    _send(_ctx(None), chat_id="1", reply_to=True)
    assert "reply_parameters" not in posts[0]


# -- output.telegram: buttons -------------------------------------------------

def test_buttons_inline_keyboard_on_last_part(posts):
    long = "\n\n".join("x" * 1500 for _ in range(4))
    inputs = [runtime.NodeResult("ok", data={"id": 42})]
    res = runtime.telegram(_ctx(_tg_payload()), inputs + [runtime.NodeResult("ok", data=long)],
                           parse_mode="texto", buttons="Deshacer=undo:{id}")
    assert res.ok and len(posts) > 1
    assert all("reply_markup" not in p for p in posts[:-1])
    expected = "f:" + runtime._tg_flow_ref(FLOW) + ":undo:42"
    assert posts[-1]["reply_markup"] == {"inline_keyboard": [[{"text": "Deshacer", "callback_data": expected}]]}


def test_buttons_rows(posts):
    _send(_ctx(None), chat_id="1", buttons="A=a;B=b\nC=c")
    rows = posts[0]["reply_markup"]["inline_keyboard"]
    assert [[b["text"] for b in r] for r in rows] == [["A", "B"], ["C"]]
    assert rows[0][0]["callback_data"] == "f:" + runtime._tg_flow_ref(FLOW) + ":a"


def test_url_button(posts):
    _send(_ctx(None), chat_id="1", buttons="Docs=https://example.com/a?b=c")
    assert posts[0]["reply_markup"]["inline_keyboard"] == [[{"text": "Docs", "url": "https://example.com/a?b=c"}]]


def test_button_data_too_long(posts):
    res = _send(_ctx(None), chat_id="1", buttons="Largo=" + "ñ" * 30)
    assert not res.ok and "Largo" in res.error
    assert posts == []


def test_button_missing_field(posts):
    res = runtime.telegram(_ctx(None), [runtime.NodeResult("ok", data={"a": 1}), runtime.NodeResult("ok", data="hi")],
                           chat_id="1", buttons="Undo=undo:{id}")
    assert not res.ok and "Undo" in res.error and "id" in res.error
    assert posts == []


def test_button_field_falls_back_to_the_triggering_message(posts):
    # an agent's text reaches output.telegram: {message_id} comes from the Telegram payload
    res = runtime.telegram(_ctx(_tg_payload()), [runtime.NodeResult("ok", data="✅ press banca 4x8 80 kg")],
                           parse_mode="texto", buttons="Deshacer=undo:{message_id}")
    assert res.ok, res.error
    mid = _tg_payload()["message_id"]
    assert posts[0]["reply_markup"]["inline_keyboard"][0][0]["callback_data"].endswith(f":undo:{mid}")


def test_button_field_prefers_the_input_over_the_trigger(posts):
    runtime.telegram(_ctx(_tg_payload()), [runtime.NodeResult("ok", data={"message_id": 99}), runtime.NodeResult("ok", data="hi")],
                     parse_mode="texto", buttons="Deshacer=undo:{message_id}")
    assert posts[0]["reply_markup"]["inline_keyboard"][0][0]["callback_data"].endswith(":undo:99")
