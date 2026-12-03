"""Tests of the Telegram hub (dedalo/telegram_hub.py) against a fake Bot API (httpx.MockTransport)."""

import asyncio
import json
import threading
import time
from typing import Any
from unittest.mock import MagicMock, patch

import httpx
import pytest
from test_documents import docx, p

from dedalo import runtime, scheduler, store, telegram_hub
from dedalo.runtime import AgentTool, _telegram_approver
from dedalo.telegram_hub import Bot, Route, TelegramHub

TOKEN = "123:secret-token"
BID = runtime._tg_bot_id(TOKEN)


@pytest.fixture(autouse=True)
def workdir(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("DEDALO_TELEGRAM_CHAT_ID", raising=False)
    monkeypatch.delenv("DEDALO_TELEGRAM_TOKEN", raising=False)
    runtime._TG_ANSWERS.clear()
    yield tmp_path
    with runtime._TG_HUB_COND:
        runtime._TG_HUB_BOTS.clear()
        runtime._TG_PENDING.clear()


class FakeTelegram:
    """Records every call; getUpdates answers from a queue of (status, result) or exceptions."""

    def __init__(self, username: str = "dedalo_bot"):
        self.username = username
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.updates: list[Any] = []
        self.files: dict[str, bytes] = {}

    def sent(self, method: str) -> list[dict[str, Any]]:
        return [body for m, body in self.calls if m == method]

    async def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.startswith("/file/"):
            name = path.split("/", 3)[3]
            return httpx.Response(200, content=self.files[name])
        method = path.rsplit("/", 1)[1]
        body = json.loads(request.content) if request.content else dict(request.url.params)
        self.calls.append((method, body))
        if method == "getMe":
            return httpx.Response(200, json={"ok": True, "result": {"username": self.username}})
        if method == "getUpdates":
            if not self.updates:
                await asyncio.sleep(0.02)
                return httpx.Response(200, json={"ok": True, "result": []})
            item = self.updates.pop(0)
            if isinstance(item, Exception):
                raise item
            status, result = item
            return httpx.Response(status, json={"ok": status < 400, "result": result, "description": "x"})
        if method == "getFile":
            fid = body.get("file_id")
            return httpx.Response(200, json={"ok": True, "result": {"file_id": fid, "file_path": f"documents/{fid}", "file_size": len(self.files.get(f"documents/{fid}", b""))}})
        if method == "sendMessage":
            return httpx.Response(200, json={"ok": True, "result": {"message_id": 900}})
        return httpx.Response(200, json={"ok": True, "result": True})

    def factory(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(self.handler))


class Runs:
    """Fake run_flow_sync: records calls and their start/end, can sleep or fail."""

    def __init__(self, sleep: float = 0.0, fail: str = ""):
        self.calls: list[tuple[str, str, Any]] = []
        self.events: list[str] = []
        self.sleep, self.fail = sleep, fail
        self.result: dict[str, Any] = {}
        self.lock = threading.Lock()

    def __call__(self, flow_id: str, trigger: str, *, payload: Any = None) -> dict[str, Any]:
        with self.lock:
            self.calls.append((flow_id, trigger, payload))
            self.events.append(f"start:{payload.get('text')}")
        time.sleep(self.sleep)
        with self.lock:
            self.events.append(f"end:{payload.get('text')}")
        if self.fail:
            raise RuntimeError(self.fail)
        return {"run_id": "r1", "duration": 0.01, "result": self.result}


def route(flow_id: str, commands: str = "", chats: str = "42", **kw: Any) -> Route:
    cmds = tuple(c.strip() for c in commands.split(",") if c.strip())
    return Route(flow_id=flow_id, name=kw.pop("name", flow_id.title()), description=kw.pop("description", ""),
                 chats=frozenset(chats.split(",")), commands=cmds, **kw)


_UID = iter(range(1000, 100000))


def msg_update(text: str = "", chat: int = 42, **extra: Any) -> dict[str, Any]:
    uid = next(_UID)
    message = {"message_id": uid, "date": int(time.time()), "chat": {"id": chat, "type": "private"},
               "from": {"id": 7, "is_bot": False, "first_name": "Raúl", "last_name": "G", "username": "raul"}}
    if text:
        message["text"] = text
    message.update(extra)
    return {"update_id": uid, "message": message}


async def make_bot(routes: list[Route], fake: FakeTelegram, runs: Runs, sem: int = 2) -> Bot:
    hub = TelegramHub(sem=asyncio.Semaphore(sem), run_fn=runs, run_history={}, client_factory=fake.factory)
    bot = Bot(hub=hub, token=TOKEN, id=BID, routes=routes)
    await bot.open()
    return bot


async def drain(bot: Bot) -> None:
    while bot.workers:
        await asyncio.gather(*list(bot.workers.values()), return_exceptions=True)


# -- store and scheduler -------------------------------------------------------


def _write_flow(fid: str, nodes: list[dict], enabled: bool = True, name: str = "") -> None:
    store.FLOWS_DIR.mkdir(parents=True, exist_ok=True)
    (store.FLOWS_DIR / f"{fid}.json").write_text(json.dumps({"version": 1, "name": fid, "nodes": nodes, "edges": []}))
    (store.FLOWS_DIR / f"{fid}.meta.json").write_text(json.dumps({"name": name or fid, "enabled": enabled}))


def test_store_telegram_triggers_merges_defaults_and_skips_disabled():
    _write_flow("gym", [{"id": "t", "type": "input.telegram", "config": {"commands": "/gym,/g", "chats": "42"}}], name="Gym log")
    _write_flow("off", [{"id": "t", "type": "input.telegram", "config": {}}], enabled=False)
    _write_flow("plain", [{"id": "x", "type": "input.webhook", "config": {}}])
    trig = store.telegram_triggers()
    assert [t["flow_id"] for t in trig] == ["gym"]
    t = trig[0]
    assert t["name"] == "Gym log" and t["node_id"] == "t"
    assert t["config"]["commands"] == "/gym,/g" and t["config"]["token_secret"] == "telegram-token"
    assert t["config"]["documents"] == "off" and t["config"]["max_chars"] == 20000 and t["config"]["reply_on_error"] is True


def test_collect_routes_groups_by_token_and_needs_chats(monkeypatch):
    monkeypatch.setenv("DEDALO_SECRET_TELEGRAM_TOKEN", TOKEN)
    monkeypatch.setenv("DEDALO_SECRET_OTHER_BOT", "999:other")
    _write_flow("b", [{"id": "t", "type": "input.telegram", "config": {"commands": "Gym@x", "chats": "42, 43"}}])
    _write_flow("a", [{"id": "t", "type": "input.telegram", "config": {"description": "chat"}}])  # no chats, no env
    _write_flow("c", [{"id": "t", "type": "input.telegram", "config": {"chats": "5", "token_secret": "other-bot"}}])
    routes = telegram_hub.collect_routes()
    assert set(routes) == {BID, runtime._tg_bot_id("999:other")}
    token, rs = routes[BID]
    assert token == TOKEN and [r.flow_id for r in rs] == ["b"]
    assert rs[0].commands == ("/gym",) and rs[0].chats == {"42", "43"}

    monkeypatch.setenv("DEDALO_TELEGRAM_CHAT_ID", "42")  # fallback chat: flow "a" listens too
    assert [r.flow_id for r in telegram_hub.collect_routes()[BID][1]] == ["a", "b"]


def test_run_flow_sync_sets_ctx_payload():
    store.FLOWS_DIR.mkdir(parents=True, exist_ok=True)
    (store.FLOWS_DIR / "echo.py").write_text("def run(ctx):\n    return {'p': ctx.payload}\n")
    res = scheduler.run_flow_sync("echo", "telegram", payload={"text": "hola"})
    assert res["result"] == {"p": {"text": "hola"}}
    assert scheduler.run_flow_sync("echo")["result"] == {"p": None}


# -- routing -------------------------------------------------------------------


async def test_command_routing_with_botname_and_payload():
    fake, runs = FakeTelegram(), Runs()
    bot = await make_bot([route("gym", "/gym,/g"), route("chat")], fake, runs)
    await bot.handle_updates([msg_update("/G@Dedalo_Bot 3x10 squat", reply_to_message={"text": "earlier"})])
    await drain(bot)
    fid, trigger, payload = runs.calls[0]
    assert (fid, trigger) == ("gym", "telegram")
    assert payload["source"] == "telegram" and payload["chat_id"] == "42"
    assert payload["command"] == "/g" and payload["args"] == "3x10 squat"
    assert payload["text"] == "/G@Dedalo_Bot 3x10 squat" and payload["reply_to_text"] == "earlier"
    assert payload["user"] == {"id": "7", "username": "raul", "name": "Raúl G"}
    assert isinstance(payload["message_id"], int) and payload["date"]
    assert fake.sent("sendChatAction") == [{"chat_id": "42", "action": "typing"}]
    assert bot.hub.run_history["gym"]["status"] == "ok"

    await bot.handle_updates([msg_update("/gym@another_bot hi")])  # addressed to another bot
    await drain(bot)
    assert len(runs.calls) == 1 and not fake.sent("sendMessage")
    await bot.close()


async def test_plain_text_and_unknown_command_go_to_the_default_flow():
    fake, runs = FakeTelegram(), Runs()
    bot = await make_bot([route("gym", "/gym"), route("zeta"), route("alpha")], fake, runs)
    await bot.handle_updates([msg_update("hello"), msg_update("/weather now")])
    await drain(bot)
    assert [c[0] for c in runs.calls] == ["alpha", "alpha"]  # several defaults: the first by flow id
    assert runs.calls[1][2]["command"] == "/weather"
    await bot.close()


async def test_help_for_help_start_and_when_nothing_matches():
    fake, runs = FakeTelegram(), Runs()
    bot = await make_bot([route("gym", "/gym,/g", description="Log a workout")], fake, runs)
    await bot.handle_updates([msg_update("/help"), msg_update("/start"), msg_update("just text")])
    await drain(bot)
    assert not runs.calls
    helps = fake.sent("sendMessage")
    assert len(helps) == 3 and all(h["chat_id"] == "42" for h in helps)
    assert "/gym, /g — Log a workout" in helps[0]["text"]

    bot.routes = [route("gym", "/gym"), route("chat", name="Assistant")]
    await bot.handle_updates([msg_update("/help")])
    assert "Assistant" in fake.sent("sendMessage")[-1]["text"]
    await bot.close()


async def test_unauthorized_chats_and_bots_are_ignored(caplog):
    fake, runs = FakeTelegram(), Runs()
    bot = await make_bot([route("chat")], fake, runs)
    with caplog.at_level("WARNING", logger="dedalo.telegram_hub"):
        await bot.handle_updates([msg_update("hi", chat=666), msg_update("again", chat=666)])
    assert sum("ignoring chat 666" in r.message for r in caplog.records) == 1  # logged once per chat
    upd = msg_update("hi")
    upd["message"]["from"]["is_bot"] = True
    await bot.handle_updates([upd, {"update_id": 5, "edited_message": {"text": "x", "chat": {"id": 42}}}])
    await drain(bot)
    assert not runs.calls and not fake.sent("sendMessage")
    assert TOKEN not in caplog.text
    await bot.close()


async def test_messages_of_a_chat_run_in_order_and_chats_in_parallel():
    fake, runs = FakeTelegram(), Runs(sleep=0.15)
    bot = await make_bot([route("chat", chats="42,43")], fake, runs, sem=2)
    await bot.handle_updates([msg_update("one"), msg_update("two")])
    await drain(bot)
    assert runs.events == ["start:one", "end:one", "start:two", "end:two"]

    runs.events.clear()
    await bot.handle_updates([msg_update("a", chat=42), msg_update("b", chat=43)])
    await drain(bot)
    assert runs.events[:2] in (["start:a", "start:b"], ["start:b", "start:a"])  # overlapped
    await bot.close()


async def test_flow_button_callback_routes_by_flow_ref():
    fake, runs = FakeTelegram(), Runs()
    bot = await make_bot([route("gym", "/gym"), route("chat")], fake, runs)
    data = runtime.TG_CALLBACK_PREFIX + runtime._tg_flow_ref("gym") + ":done:3"
    cq = {"id": "cq1", "data": data, "from": {"id": 7, "username": "raul"},
          "message": {"message_id": 55, "chat": {"id": 42}, "text": "Workout saved", "from": {"id": 1, "is_bot": True}}}
    await bot.handle_updates([{"update_id": 1, "callback_query": cq}])
    await drain(bot)
    fid, _, payload = runs.calls[0]
    assert fid == "gym" and payload["text"] == "" and payload["callback"] == {"data": "done:3", "message_id": 55}
    assert payload["user"]["username"] == "raul" and payload["reply_to_text"] == "Workout saved"
    assert fake.sent("answerCallbackQuery") == [{"callback_query_id": "cq1"}]

    cq2 = dict(cq, id="cq2", message=dict(cq["message"], chat={"id": 666}))  # chat not allowed
    await bot.handle_updates([{"update_id": 2, "callback_query": cq2}])
    await drain(bot)
    assert len(runs.calls) == 1 and len(fake.sent("answerCallbackQuery")) == 2  # still answered
    await bot.close()


async def test_reply_on_error():
    fake, runs = FakeTelegram(), Runs(fail="model timed out")
    bot = await make_bot([route("chat", name="Assistant"), route("gym", "/gym", reply_on_error=False)], fake, runs)
    await bot.handle_updates([msg_update("hi"), msg_update("/gym")])
    await drain(bot)
    replies = fake.sent("sendMessage")
    assert len(replies) == 1
    assert replies[0]["text"] == "⚠️ Assistant failed: model timed out"
    assert replies[0]["reply_parameters"]["message_id"]
    assert bot.hub.run_history["chat"]["status"] == "error"

    # a failed node does not raise, but the user still hears about it
    runs.fail = ""
    runs.result = {"llm": {"status": "error", "error": "rate limited"}, "out": {"status": "skipped"}}
    await bot.handle_updates([msg_update("again")])
    await drain(bot)
    assert fake.sent("sendMessage")[-1]["text"] == "⚠️ Assistant failed: rate limited"
    await bot.close()


async def test_document_is_downloaded_and_extracted():
    fake, runs = FakeTelegram(), Runs()
    fake.files["documents/F1"] = docx(p("Quarterly report", "Heading1") + p("Revenue grew.")).getvalue()
    bot = await make_bot([route("docs", documents="text", max_chars=1000)], fake, runs)
    doc = {"file_id": "F1", "file_name": "q.docx", "file_size": len(fake.files["documents/F1"])}
    await bot.handle_updates([msg_update(caption="summarize", document=doc)])
    await drain(bot)
    payload = runs.calls[0][2]
    assert payload["text"] == "summarize"
    assert payload["document"]["type"] == "docx" and "Revenue grew." in payload["document"]["text"]
    assert payload["document"]["name"] == "q.docx"

    big = {"file_id": "F2", "file_name": "big.pdf", "file_size": 21 * 1024 * 1024}
    await bot.handle_updates([msg_update(document=big)])
    await drain(bot)
    assert "larger than 20 MB" in runs.calls[1][2]["document"]["error"]
    assert not any(b.get("file_id") == "F2" for b in fake.sent("getFile"))
    await bot.close()


async def test_photo_payload_uses_the_largest_size():
    fake, runs = FakeTelegram(), Runs()
    bot = await make_bot([route("chat")], fake, runs)
    photos = [{"file_id": "s", "width": 90, "height": 60}, {"file_id": "l", "width": 1280, "height": 853}]
    await bot.handle_updates([msg_update(photo=photos)])
    await drain(bot)
    assert runs.calls[0][2]["photo"] == {"file_id": "l", "width": 1280, "height": 853}
    await bot.close()


# -- polling -------------------------------------------------------------------


async def test_offset_is_persisted_and_reloaded():
    fake, runs = FakeTelegram(), Runs()
    bot = await make_bot([route("chat")], fake, runs)
    fake.updates.append((200, [dict(msg_update("hi"), update_id=10), dict(msg_update("ho"), update_id=11)]))
    assert await bot.poll_once() == 0.0
    await drain(bot)
    assert bot.offset == 12 and bot.state == "polling"
    await bot.close()

    fake2 = FakeTelegram()
    bot2 = await make_bot([route("chat")], fake2, Runs())
    assert bot2.offset == 12
    await bot2.poll_once()
    assert fake2.sent("getUpdates")[0]["offset"] == "12"
    assert json.loads(fake2.sent("getUpdates")[0]["allowed_updates"]) == ["message", "callback_query"]
    await bot2.close()


async def test_first_start_skips_old_backlog():
    fake, runs = FakeTelegram(), Runs()
    bot = await make_bot([route("chat")], fake, runs)
    old = msg_update("old")
    old["message"]["date"] = int(time.time()) - 3600
    await bot.handle_updates([old, msg_update("new")])
    await drain(bot)
    assert [c[2]["text"] for c in runs.calls] == ["new"]
    await bot.close()


async def test_conflict_unauthorized_and_network_backoff(caplog):
    fake, runs = FakeTelegram(), Runs()
    bot = await make_bot([route("chat")], fake, runs)
    fake.updates += [(409, None), (409, None), (200, [])]
    with caplog.at_level("ERROR", logger="dedalo.telegram_hub"):
        assert await bot.poll_once() == telegram_hub.CONFLICT_RETRY
        assert await bot.poll_once() == telegram_hub.CONFLICT_RETRY
    assert bot.state == "conflict" and "webhook" in bot.error
    assert sum("409" in r.message for r in caplog.records) == 1  # logged once
    assert not any(m == "deleteWebhook" for m, _ in fake.calls)
    assert await bot.poll_once() == 0.0 and bot.state == "polling"

    fake.updates += [httpx.ConnectError("boom")] * 8
    delays = [await bot.poll_once() for _ in range(8)]
    assert delays == [1, 2, 4, 8, 16, 32, 60, 60] and bot.state == "retrying"
    fake.updates.append((200, []))
    await bot.poll_once()
    assert bot._backoff == 1.0

    fake.updates.append((401, None))
    assert await bot.poll_once() is None and bot.state == "unauthorized"
    assert all(TOKEN not in s["error"] for s in bot.hub.status())
    await bot.close()


async def test_reconcile_starts_updates_and_stops_pollers():
    fake = FakeTelegram()
    wanted: dict[str, Any] = {BID: (TOKEN, [route("chat")])}
    hub = TelegramHub(sem=asyncio.Semaphore(2), run_fn=Runs(), run_history={}, client_factory=fake.factory,
                      collect=lambda: dict(wanted))
    await hub.reconcile()
    bot = hub.bots[BID]
    task = bot.task
    await asyncio.sleep(0.05)
    assert not task.done() and runtime._tg_hub_manages(TOKEN)

    wanted[BID] = (TOKEN, [route("chat"), route("gym", "/gym")])
    await hub.reconcile()
    assert hub.bots[BID] is bot and bot.task is task  # routes updated in place
    assert [r.flow_id for r in bot.routes] == ["chat", "gym"]
    status = hub.status()
    assert status[0]["bot"] == BID and status[0]["flows"] == ["chat", "gym"] and TOKEN not in json.dumps(status)

    wanted.clear()
    await hub.reconcile()
    assert not hub.bots and task.done() and not runtime._tg_hub_manages(TOKEN)
    assert bot.client is None

    # an invalid token is not restarted on every tick
    fake.updates.append((401, None))
    wanted[BID] = (TOKEN, [route("chat")])
    await hub.reconcile()
    await asyncio.sleep(0.05)
    assert hub.bots[BID].state == "unauthorized" and hub.bots[BID].task.done()
    first = hub.bots[BID].task
    await hub.reconcile()
    assert hub.bots[BID].task is first
    await hub.stop()
    assert not hub.bots


async def test_scheduler_wires_the_hub(monkeypatch):
    monkeypatch.setattr(store, "telegram_triggers", lambda: [])
    sched = scheduler.Scheduler(check_interval=0.05)
    await sched.start()
    await asyncio.sleep(0.05)
    assert isinstance(sched.telegram, TelegramHub) and telegram_hub.status() == []
    await sched.stop()
    assert sched.telegram is None and telegram_hub._ACTIVE is None


# -- approvals -----------------------------------------------------------------


async def test_approval_callback_is_delivered_by_the_hub(monkeypatch):
    monkeypatch.setenv("DEDALO_SECRET_TG_TEST", TOKEN)

    def no_poll(*a, **kw):
        raise AssertionError("the approver must not call getUpdates while the hub polls the bot")

    monkeypatch.setattr(runtime, "_telegram_poll_answers", no_poll)
    fake, runs = FakeTelegram(), Runs()
    bot = await make_bot([route("chat")], fake, runs)  # open() marks the bot as hub-managed
    assert runtime._tg_hub_manages(TOKEN)

    sent: dict[str, Any] = {}

    def post(self, url, json=None, **kw):
        resp = MagicMock(status_code=200)
        if url.endswith("/sendMessage"):
            sent.update(json)
            resp.json.return_value = {"result": {"message_id": 7}}
        return resp

    approve = _telegram_approver(token_secret="tg-test", chat_id="42", timeout_s=30, flow_name="invoices")
    tool = AgentTool("mail_send", "d", {}, lambda a: "", risk="dangerous", approval="write")
    result: dict[str, Any] = {}
    with patch("httpx.Client.post", post):
        th = threading.Thread(target=lambda: result.update(r=approve(tool, {"to": "a@b.c"})))
        th.start()
        for _ in range(200):
            if sent:
                break
            await asyncio.sleep(0.01)
        data = sent["reply_markup"]["inline_keyboard"][0][0]["callback_data"]
        nonce = data.split(":")[1]
        assert runtime._TG_PENDING[nonce] == (BID, "42")

        def cq(i, chat, who):
            return {"update_id": i, "callback_query": {"id": f"q{i}", "data": data, "message": {"chat": {"id": chat}}, "from": {"username": who}}}

        await bot.handle_updates([cq(1, 999, "mallory")])  # another chat: does not count
        await asyncio.sleep(0.05)
        assert th.is_alive()
        await bot.handle_updates([cq(2, 42, "raul")])
        await asyncio.to_thread(th.join, 10)
    assert result["r"] == (True, "approved by raul")
    assert len(fake.sent("answerCallbackQuery")) == 2
    assert nonce not in runtime._TG_PENDING and not runtime._TG_ANSWERS
    await bot.close()
    assert not runtime._tg_hub_manages(TOKEN)
