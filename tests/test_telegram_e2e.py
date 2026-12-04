"""End to end: a saved flow starting with input.telegram, run by the hub through the real
run_flow_sync, replies with a button whose press comes back to the same flow."""

import asyncio
import json

import httpx
import pytest
from test_telegram_hub import BID, TOKEN, FakeTelegram, drain, msg_update

from dedalo import runtime, scheduler, store
from dedalo.telegram_hub import Bot, TelegramHub, collect_routes


@pytest.fixture(autouse=True)
def workdir(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("DEDALO_TELEGRAM_CHAT_ID", raising=False)
    monkeypatch.delenv("DEDALO_TELEGRAM_TOKEN", raising=False)
    monkeypatch.setenv("DEDALO_SECRET_TELEGRAM_TOKEN", TOKEN)
    yield tmp_path


def _save_gym_flow() -> None:
    graph = {
        "version": 1,
        "name": "gym",
        "nodes": [
            {"id": "tg", "type": "input.telegram", "config": {"commands": "/gym", "chats": "42", "description": "Gym log"}, "x": 0, "y": 0},
            {"id": "out", "type": "output.telegram", "config": {"parse_mode": "texto", "buttons": "Deshacer=undo:{message_id}"}, "x": 200, "y": 0},
        ],
        "edges": [{"source": "tg", "target": "out", "port": "ok"}],
    }
    store.save_flow("gym", graph, {"name": "Gym", "enabled": True})


async def test_message_runs_saved_flow_and_button_comes_back(monkeypatch):
    _save_gym_flow()
    sent: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:  # output.telegram (sync client)
        sent.append(json.loads(request.content))
        return httpx.Response(200, json={"ok": True, "result": {"message_id": 900}})

    real = httpx.Client
    monkeypatch.setattr(runtime.httpx, "Client", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))

    routes = collect_routes()
    assert BID in routes and [r.flow_id for r in routes[BID][1]] == ["gym"]

    fake = FakeTelegram()
    hub = TelegramHub(sem=asyncio.Semaphore(1), run_fn=scheduler.run_flow_sync, run_history={}, client_factory=fake.factory)
    bot = Bot(hub=hub, token=TOKEN, id=BID, routes=routes[BID][1])
    await bot.open()

    update = msg_update("/gym press banca 4x8 80")
    mid = update["message"]["message_id"]
    await bot.handle_updates([update])
    await drain(bot)

    assert hub.run_history["gym"]["status"] == "ok"
    assert len(sent) == 1 and sent[0]["chat_id"] == "42"  # replied to the triggering chat
    button = sent[0]["reply_markup"]["inline_keyboard"][0][0]
    assert button["text"] == "Deshacer"
    assert button["callback_data"] == f"f:{runtime._tg_flow_ref('gym')}:undo:{mid}"

    # The press comes back to the same flow with callback.data
    cq = {"id": "cq9", "data": button["callback_data"], "from": {"id": 7, "username": "ana"},
          "message": {"message_id": 900, "chat": {"id": 42, "type": "private"}, "text": "saved"}}
    await bot.handle_updates([{"update_id": 99999, "callback_query": cq}])
    await drain(bot)
    assert fake.sent("answerCallbackQuery")
    assert len(sent) == 2  # the flow ran again and answered
    await bot.close()
