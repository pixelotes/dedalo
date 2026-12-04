"""Project and personal agent templates: they validate, compile, are translated, and the Telegram one is routable."""

import json
from pathlib import Path

import pytest

from dedalo import compiler, store
from dedalo.telegram_hub import collect_routes
from dedalo.templates import get_template, list_templates

NAMES = ["vigia-repositorios", "explorador-novedades", "companero-entreno", "resumen-entreno-semanal"]
ES = json.loads((Path(__file__).resolve().parent.parent / "dedalo" / "locales" / "es.json").read_text(encoding="utf-8"))


@pytest.fixture
def workdir(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("DEDALO_TELEGRAM_CHAT_ID", raising=False)
    monkeypatch.delenv("DEDALO_TELEGRAM_TOKEN", raising=False)
    monkeypatch.setenv("DEDALO_SECRET_TELEGRAM_TOKEN", "123456:test-token")
    return tmp_path


@pytest.mark.parametrize("name", NAMES)
def test_template_exists_validates_and_compiles(name):
    assert name in {t["name"] for t in list_templates()}
    graph = compiler.Graph.from_dict(get_template(name))
    assert compiler.validate(graph) == []
    assert compiler.compile(graph)


@pytest.mark.parametrize("name", NAMES)
def test_template_strings_are_translated(name):
    info = next(t for t in list_templates() if t["name"] == name)
    strings = [info["title"], info["description"], info["teaches"]]
    strings += [n["label"] for n in get_template(name)["nodes"]]
    missing = [s for s in strings if s not in ES]
    assert missing == []
    assert all(n["label"] for n in get_template(name)["nodes"])


@pytest.mark.parametrize(
    "name,cron",
    [
        ("vigia-repositorios", "0 8 * * 1"),
        ("explorador-novedades", "0 7 * * *"),
        ("resumen-entreno-semanal", "0 20 * * 0"),
    ],
)
def test_scheduled_templates_say_which_cron_to_use(name, cron):
    info = next(t for t in list_templates() if t["name"] == name)
    assert cron in info["teaches"]


def test_training_companion_is_picked_up_by_the_telegram_hub(workdir):
    store.save_flow("companero-entreno", get_template("companero-entreno"), {"name": "Entreno", "enabled": True})
    routes = collect_routes()
    flows = [r.flow_id for _token, rs in routes.values() for r in rs]
    assert flows == ["companero-entreno"]
    route = next(iter(routes.values()))[1][0]
    assert "123456789" in route.chats
    assert not route.commands  # no command list: it also takes plain text and every command


def test_weekly_summary_does_not_listen_to_telegram(workdir):
    store.save_flow("resumen-entreno-semanal", get_template("resumen-entreno-semanal"), {"name": "Resumen", "enabled": True})
    assert collect_routes() == {}


@pytest.mark.parametrize("reply,undo", [("✅ press banca 4x8 80 kg (primera vez)", True), ("Press banca: 3 sesiones, estancado.", False)])
def test_training_companion_shows_undo_only_after_a_log(workdir, monkeypatch, reply, undo):
    import httpx

    from dedalo import runtime, scheduler

    store.save_flow("companero-entreno", get_template("companero-entreno"), {"name": "Entreno", "enabled": True})
    monkeypatch.setattr(runtime, "harness_agent", lambda ctx, inputs, **kw: runtime.NodeResult("ok", data=reply))
    sent: list[dict] = []
    real = httpx.Client

    def handler(request):
        sent.append(json.loads(request.content))
        return httpx.Response(200, json={"ok": True, "result": {"message_id": 900}})

    monkeypatch.setattr(runtime.httpx, "Client", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    payload = {"source": "telegram", "chat_id": "123456789", "user": {"id": "1"}, "text": "/gym press banca 4x8 80",
               "command": "/gym", "args": "press banca 4x8 80", "message_id": 57, "reply_to_text": "", "date": "2026-12-04T10:00:00+00:00"}
    scheduler.run_flow_sync("companero-entreno", "telegram", payload=payload)
    assert len(sent) == 1 and sent[0]["text"] == reply
    assert sent[0]["reply_parameters"]["message_id"] == 57
    buttons = sent[0].get("reply_markup", {}).get("inline_keyboard")
    if undo:
        assert buttons[0][0]["text"] == "Deshacer" and buttons[0][0]["callback_data"].endswith(":undo:57")
    else:
        assert buttons is None
