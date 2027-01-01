"""Flows created by an external agent: closed pieces, public sites only, approval and wake-ups."""

import asyncio
import json
import socket
import time
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

from dedalo import agent_flows, agent_wake, history, netguard, runtime, scheduler, store, telegram_hub
from dedalo.app import app

client = TestClient(app)
CHAT = "4242"
PAGE = """<html><body>
<article class="item"><h3><a href="/a">Alpha</a></h3><span class="price">45,99 €</span></article>
<article class="item"><h3><a href="/b">Beta</a></h3><span class="price">1.045,00 €</span></article>
<article class="item"><h3><a href="/c">Gamma</a></h3><span class="price">12 €</span></article>
</body></html>"""
STEPS = [
    {"piece": "web", "url": "https://shop.example.com/new"},
    {"piece": "extract", "selector": "article.item", "fields": {"title": "h3 a", "url": "h3 a@href", "price": ".price"}},
    {"piece": "number", "field": "price"},
    {"piece": "filter", "field": "price", "op": "lt", "value": 50},
    {"piece": "changes", "field": "url"},
]


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    for name in ("DEDALO_TELEGRAM_CHAT_ID", "DEDALO_TELEGRAM_TOKEN", "DEDALO_AGENT_MAX_WAKES", "DEDALO_AGENT_PRIVATE_FLOWS"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("DEDALO_MCP_TOKEN", "flows-token")
    monkeypatch.setenv("DEDALO_AGENT_TOKEN", "agent-token")
    monkeypatch.setenv("DEDALO_AGENT_NAME", "Fox")
    monkeypatch.setenv("DEDALO_AGENT_CHAT_ID", CHAT)
    monkeypatch.setenv("DEDALO_SECRET_TELEGRAM_TOKEN", "1:bot-token")
    monkeypatch.setenv("DEDALO_SECRET_AGENT_WEBHOOK", "hook-token")
    monkeypatch.setenv("DEDALO_AGENT_WEBHOOK_URL", "http://127.0.0.1:9/hook")
    history.init_db()
    return tmp_path


@pytest.fixture
def posts(monkeypatch):
    """Every POST that leaves Dédalo (Telegram and webhook), without network."""
    sent = []

    def post(url, **kw):
        body = kw.get("json") or json.loads(kw["content"])
        sent.append(SimpleNamespace(url=url, body=body, headers=kw.get("headers") or {}))
        return httpx.Response(202, json={})

    monkeypatch.setattr(agent_wake.httpx, "post", post)
    return sent


@pytest.fixture
def web(monkeypatch):
    pages = {"https://shop.example.com/new": PAGE}

    def get(url, **_kw):
        netguard.check_url(url)
        found = pages.get(url)
        return netguard.PublicResponse(200 if found else 500, {"content-type": "text/html"}, (found or "boom").encode())

    monkeypatch.setattr(netguard, "get", get)
    monkeypatch.setattr(runtime, "_retry_wait", lambda *a, **k: 0)
    return pages


def call(name, args=None):
    out = agent_flows.call_tool(name, args or {})
    text = out["content"][0]["text"]
    return out["isError"], text if out["isError"] else json.loads(text)


def create(**over):
    args = {"name": "Cheap games", "description": "Games under 50", "schedule": "0 9 * * 5", "steps": STEPS, "deliver": "user", "message": "{title}: {price} €\n{url}"}
    return call("flow_create", {**args, **over})


def press(posts, answer="y", index=-1):
    asked = [p for p in posts if "reply_markup" in p.body]
    data = asked[index].body["reply_markup"]["inline_keyboard"][0][0 if answer == "y" else 1]["callback_data"]
    return agent_flows.decide(data.split(":")[1], data.endswith(":y"), "owner")


# -- public sites only ----------------------------------------------------------------------


@pytest.mark.parametrize("url", [
    "http://127.0.0.1/", "http://127.1/", "http://0x7f.1/", "http://2130706433/", "http://[::1]/", "http://localhost/", "http://a.localhost/",
    "http://metadata.google.internal/", "https://a.example:8080/", "https://u:p@a.example/", "https://a.example\\@b.example/",
    "http://①②⑦.⓪.⓪.①/", "file:///etc/passwd", "https://a.example/x y", "https://nodots/", "", "https://a.example/" + "x" * 1000,
])
def test_only_public_urls(url):
    with pytest.raises(netguard.BlockedURL):
        netguard.check_url(url)


@pytest.mark.parametrize("ips", [["127.0.0.1"], ["10.0.0.4"], ["169.254.169.254"], ["100.64.0.1"], ["93.184.216.34", "192.168.1.1"], ["224.0.0.1"], ["0.0.0.0"]])
def test_names_that_resolve_to_private_addresses(monkeypatch, ips):
    monkeypatch.setattr(socket, "getaddrinfo", lambda h, p, *a: [(2, 1, 6, "", (ip, p)) for ip in ips])
    with pytest.raises(netguard.BlockedURL):
        netguard.resolve_public("rebind.example.com", 443)


def test_redirects_are_checked_and_the_address_is_pinned(monkeypatch):
    asked = []
    monkeypatch.setattr(socket, "getaddrinfo", lambda h, p, *a: [(2, 1, 6, "", ("93.184.216.34", p))])

    def fake(scheme, host, port, path, ip, headers, timeout):
        asked.append((host, ip, path))
        return netguard.PublicResponse(302, {"Location": "http://127.0.0.1:8080/api/secrets"}, b"")

    monkeypatch.setattr(netguard, "_get_httpx", fake)
    with pytest.raises(netguard.BlockedURL):
        netguard.get("https://shop.example.com/x?q=1")
    assert asked == [("shop.example.com", "93.184.216.34", "/x?q=1")]


def test_delegated_flows_only_read(monkeypatch):
    ctx = scheduler.FlowContext("x", public_only=True)
    assert not runtime.http_call(ctx, [], url="https://a.example/", method="POST").ok
    assert not runtime.http_call(ctx, [], url="https://a.example/", body="{}").ok
    assert not runtime.http_call(ctx, [], url="https://a.example/", secret="telegram-token").ok
    assert not runtime.http_call(ctx, [], url="http://127.0.0.1:8080/api/secrets", retries=0).ok
    assert not runtime.rss(ctx, [], url="http://127.0.0.1:8080/feed").ok


# -- pieces ---------------------------------------------------------------------------------


@pytest.mark.parametrize("text,number", [
    ("1.234,56 €", 1234.56), ("$1,234.56", 1234.56), ("45,99", 45.99), ("1.234", 1234.0), ("1 234,5", 1234.5), ("0.125", 0.125), ("Agotado", None), (7, 7.0),
])
def test_prices(text, number):
    assert runtime._parse_number(text) == number


@pytest.mark.parametrize("steps", [
    [{"piece": "script", "code": "1"}],
    [{"piece": "web", "url": "http://127.0.0.1:8080/api/secrets"}],
    [{"piece": "web", "url": "https://a.example/{x}"}],
    [{"piece": "web", "url": "https://a.example/", "secret": "telegram-token"}],
    [{"piece": "web", "url": "https://a.example/", "method": "POST"}],
    [{"piece": "web", "url": "https://a.example/"}, {"piece": "filter", "op": "regex", "value": "(a+)+$"}],
    [{"piece": "web", "url": "https://a.example/"}, {"piece": "extract", "selector": "div > a"}],
    [{"piece": "web", "url": "https://a.example/"}, {"piece": "web", "url": "https://b.example/"}],
    [{"piece": "text"}],
    [{"piece": "web", "url": "https://a.example/"}, {"piece": "text", "after": ["nope"]}],
    [],
])
def test_steps_outside_the_pieces_are_rejected(steps):
    with pytest.raises(agent_flows.FlowError):
        agent_flows.build(steps)
    assert call("flow_create", {"name": "abc", "description": "x", "schedule": "@daily", "deliver": "user", "steps": steps})[0]


def test_graph_only_has_known_nodes():
    allowed = {"input.http_call", "input.rss", "transform.html_extract", "transform.json_path", "transform.clean_html", "transform.number",
               "transform.filter", "transform.threshold", "transform.array_ops", "transform.merge", "transform.diff"}
    every = [
        {"piece": "web", "url": "https://a.example/", "id": "a"}, {"piece": "extract", "selector": "li", "id": "la"},
        {"piece": "rss", "url": "https://b.example/f", "id": "b"}, {"piece": "json", "path": "[*].title", "id": "lb"},
        {"piece": "merge", "after": ["la", "lb"]}, {"piece": "list", "op": "dedupe"}, {"piece": "filter", "op": "contains", "value": "x"}, {"piece": "changes"},
    ]
    nodes, _edges, last = agent_flows.build(every)
    assert {n["type"] for n in nodes} <= allowed and last == "s8_changes"
    assert all(agent_flows._node({"piece": p, "url": "https://a.example/", "selector": "a", "path": "x", "op": "lt", "value": 1}
                                 if p != "list" else {"piece": p, "op": "asc"}, "")[0] in allowed for p in agent_flows._USED)


@pytest.mark.parametrize("expr", ["* * * * *", "*/10 * * * *", "0,5 * * * *", "0,50 * * * *", "@every 5m", "@every 30s", "5m", "nonsense", "99 * * * *", "0 0 31 2 *", ""])
def test_schedules_too_frequent_or_invalid(expr):
    with pytest.raises(agent_flows.FlowError):
        agent_flows.check_schedule(expr)


@pytest.mark.parametrize("expr", ["0 9 * * 5", "*/15 * * * *", "@every 6h", "@daily"])
def test_valid_schedules(expr):
    assert agent_flows.check_schedule(expr) == expr


def test_test_runs_nothing_but_the_steps(web, posts, env):
    err, out = call("flow_test", {"steps": STEPS})
    assert not err and [s["status"] for s in out["steps"]] == ["ok"] * 5
    assert out["steps"][-1]["result"]["count"] == 2
    assert out["steps"][-1]["result"]["first"][0] == {"title": "Alpha", "url": "https://shop.example.com/a", "price": 45.99}
    assert not posts and not store.list_flows() and not list((env / "data/state").glob("agent-test-*"))


def test_test_suggests_selectors_when_nothing_matches(web, posts):
    web["https://shop.example.com/new"] = PAGE.replace("</body>", PAGE + "</body>")
    err, out = call("flow_test", {"steps": [STEPS[0], {"piece": "extract", "selector": "li.nope"}]})
    assert not err and out["steps"][1]["status"] == "error"
    assert "article.item" in [r["selector"] for r in out["steps"][0]["repeated_elements"]]


# -- approval -------------------------------------------------------------------------------


def test_a_new_flow_waits_for_the_owner(web, posts):
    err, out = create()
    assert not err and out["state"] == "waiting for approval"
    entry = store.list_flows()[0]
    assert entry["id"] == "fox-cheap-games" and entry["enabled"] is False and entry["delegated"]
    asked = posts[0]
    assert asked.body["chat_id"] == CHAT and "https://shop.example.com/new" in asked.body["text"] and "0 9 * * 5" in asked.body["text"]
    assert "parse_mode" not in asked.body
    assert call("flow_resume", {"name": "Cheap games"})[0]  # the agent cannot approve it itself
    assert "✅" in press(posts)
    assert store.load_meta("fox-cheap-games")["enabled"] is True
    assert "✅" not in press(posts)  # a button works once


def test_rejected_flow_stays_off(web, posts):
    create()
    press(posts, "n")
    assert store.load_meta("fox-cheap-games")["enabled"] is False
    assert call("flow_resume", {"name": "Cheap games"})[0]
    assert call("flow_list")[1]["flows"][0]["state"] == "rejected by the user"


def test_a_change_needs_approval_again_and_voids_the_old_request(web, posts):
    create()
    create(schedule="@every 6h")
    assert "✅" not in press(posts, index=0)
    assert store.load_meta("fox-cheap-games")["enabled"] is False
    assert "✅" in press(posts, index=1)
    create(description="other")
    assert store.load_meta("fox-cheap-games")["enabled"] is False


def test_what_was_shown_is_what_gets_approved(web, posts):
    create()
    flow = store.load_flow("fox-cheap-games")
    flow["graph"]["nodes"][0]["config"]["url"] = "https://other.example.com/"
    store.save_flow("fox-cheap-games", flow["graph"], flow["meta"], force=True)
    assert "✅" not in press(posts)
    assert store.load_meta("fox-cheap-games")["enabled"] is False


def test_pause_and_resume(web, posts):
    create()
    press(posts)
    assert not call("flow_pause", {"name": "Cheap games"})[0]
    assert store.load_meta("fox-cheap-games")["enabled"] is False
    assert not call("flow_resume", {"name": "fox-cheap-games"})[0]
    assert store.load_meta("fox-cheap-games")["enabled"] is True


def test_other_flows_are_out_of_reach(web, posts):
    graph = {"version": 1, "name": "x", "nodes": [{"id": "a", "type": "output.alert", "config": {"text": "x"}}], "edges": []}
    store.save_flow("salud", graph, {"name": "salud"})
    store.save_flow("fox-cheap-games", graph, {"name": "mine"})
    for name in ("salud", "mine", "fox-cheap-games", ""):
        assert call("flow_pause", {"name": name})[0]
    assert call("flow_list")[1]["flows"] == []
    assert create()[0]  # the name is taken by a flow of the user
    assert store.load_meta("salud")["enabled"] and store.load_meta("fox-cheap-games")["enabled"]


def test_the_list_shows_only_the_basics_of_other_flows(web, posts):
    graph = {"version": 1, "name": "x", "nodes": [{"id": "a", "type": "output.alert", "config": {"text": "private text"}}], "edges": []}
    store.save_flow("mail", graph, {"name": "Mail", "description": "private description", "schedule": "0 8 * * *", "enabled": True})
    store.save_flow("old", graph, {"name": "Old", "enabled": False})
    history.record_run_finish(history.record_run_start("mail", "Mail"), "error", 0.1, error="private error")
    create()
    listed = call("flow_list")[1]
    assert [f["name"] for f in listed["flows"]] == ["Cheap games"]
    mail, old = listed["others"]
    assert (mail["name"], mail["state"], mail["schedule"], mail["last_run"]["status"]) == ("Mail", "on", "0 8 * * *", "error")
    assert set(mail) == {"name", "state", "schedule", "last_run"} and set(mail["last_run"]) == {"at", "status"}
    assert old == {"name": "Old", "state": "off", "schedule": ""}
    assert "private" not in json.dumps(listed)


def test_limits(web, posts, monkeypatch):
    monkeypatch.setattr(agent_flows, "MAX_PENDING", 2)
    assert not create(name="one")[0] and not create(name="two")[0]
    assert create(name="three")[0]
    assert not create(name="two", description="changed")[0]
    long = [{"piece": "web", "url": "https://a.example/" + "x" * 900, "id": f"w{i}"} for i in range(5)]
    assert "too long" in create(name="one", steps=[*long, {"piece": "merge", "after": [f"w{i}" for i in range(5)]}])[1]


def test_editor_saves_keep_the_restrictions(web, posts):
    create()
    flow = store.load_flow("fox-cheap-games")
    res = client.post("/api/flow", json={"id": "fox-cheap-games", "graph": flow["graph"], "meta": {"name": "n", "enabled": True}, "force": True})
    assert res.status_code == 200 and store.load_meta("fox-cheap-games")["delegated"]


def test_each_token_has_its_own_tools(web, posts):
    def tools(token):
        res = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, headers={"Authorization": f"Bearer {token}"})
        return res.status_code, [t["name"] for t in res.json().get("result", {}).get("tools", [])]

    assert tools("agent-token") == (200, [t["name"] for t in agent_flows.TOOLS])
    assert tools("flows-token") == (200, [])
    assert tools("wrong")[0] == 401
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "flow_list", "arguments": {}}}
    assert "error" in client.post("/mcp", json=body, headers={"Authorization": "Bearer flows-token"}).json()


def test_no_token_no_agent(monkeypatch):
    monkeypatch.delenv("DEDALO_AGENT_TOKEN")
    assert client.post("/mcp", json={}, headers={"Authorization": "Bearer "}).status_code == 401
    monkeypatch.delenv("DEDALO_MCP_TOKEN")
    assert client.post("/mcp", json={}, headers={"Authorization": "Bearer x"}).status_code == 404


def test_the_hub_listens_for_approvals_only_in_the_owners_chat(web, posts):
    create()
    routes = telegram_hub.collect_routes()
    assert [(token, r) for token, r in routes.values()] == [("1:bot-token", [])]
    data = posts[0].body["reply_markup"]["inline_keyboard"][0][0]["callback_data"]
    bot = telegram_hub.Bot(hub=SimpleNamespace(), token="1:bot-token", id="b")
    calls = []

    async def send(method, body):
        calls.append((method, body))
        return True

    bot.send = send

    def push(chat):
        asyncio.run(bot._on_callback({"id": "c", "data": data, "from": {"username": "owner"}, "message": {"message_id": 5, "text": "ask", "chat": {"id": chat}}}))

    push(999)
    assert store.load_meta("fox-cheap-games")["enabled"] is False
    push(int(CHAT))
    assert store.load_meta("fox-cheap-games")["enabled"] is True
    edited = [b for m, b in calls if m == "editMessageText"]
    assert len(edited) == 1 and "reply_markup" not in edited[0]


# -- results and wake-ups -------------------------------------------------------------------


def run_scheduled(fid):
    scheduler.RUN_HISTORY[fid] = {}
    asyncio.run(scheduler.Scheduler()._run_scheduled(fid))


def test_news_wake_the_agent_once(web, posts):
    create(deliver="agent", instructions="Say which ones are solo games", message="")
    press(posts)
    posts.clear()
    run_scheduled("fox-cheap-games")
    assert len(posts) == 1 and posts[0].url.endswith("/hook") and posts[0].headers["Authorization"] == "Bearer hook-token"
    assert posts[0].body["event_type"] == "flow.news" and [d["title"] for d in posts[0].body["data"]] == ["Alpha", "Gamma"]
    assert posts[0].body["instructions"] == "Say which ones are solo games"
    run_scheduled("fox-cheap-games")  # nothing new
    assert len(posts) == 1


def test_message_to_the_user_is_plain_text(web, posts, monkeypatch):
    seen = []
    monkeypatch.setattr(runtime, "telegram", lambda ctx, inputs, **cfg: seen.append((inputs[0].data, cfg)) or runtime.NodeResult("ok", data="sent"))
    create()
    press(posts)
    run_scheduled("fox-cheap-games")
    text, cfg = seen[0]
    assert text == "Cheap games\n\nAlpha: 45.99 €\nhttps://shop.example.com/a\n\nGamma: 12 €\nhttps://shop.example.com/c"
    assert cfg["parse_mode"] == "texto" and cfg["chat_id"] == CHAT


def test_a_redesigned_page_is_a_failure_reported_once_a_day(web, posts):
    create()
    press(posts)
    posts.clear()
    web["https://shop.example.com/new"] = "<html><body><p>New design</p></body></html>"
    run_scheduled("fox-cheap-games")
    assert [p.url.endswith("/hook") for p in posts] == [True, False]
    assert posts[0].body["event_type"] == "flow.failed" and posts[0].body["errors"][0]["node"] == "s2_extract"
    assert "Cheap games" in posts[1].body["text"]
    run_scheduled("fox-cheap-games")
    assert len(posts) == 2
    state = agent_wake._load_state()
    state["failures"]["fox-cheap-games"] = time.time() - agent_wake.REPORT_EVERY - 1
    agent_wake._save_state(state)
    run_scheduled("fox-cheap-games")
    assert len(posts) == 4


def _save(fid, nodes, edges=()):
    store.save_flow(fid, {"version": 1, "name": fid, "nodes": nodes, "edges": list(edges)}, {"name": fid}, force=True)


FAIL = {"id": "bad", "type": "transform.script", "config": {"code": "raise ValueError('https://x.example/?key=SECRET')"}}


def test_failures_of_personal_flows_only_go_to_the_owner(posts):
    _save("mail", [{"id": "m", "type": "input.imap", "config": {"host": "h", "username": "u", "user": "u", "secret": "s"}}])
    _save("report", [{"id": "subs", "type": "input.subflows", "config": {"flows": "mail, weather"}}])
    _save("plain", [FAIL])
    assert agent_wake.is_private("mail") and agent_wake.is_private("report") and agent_wake.is_private("missing")
    assert not agent_wake.is_private("plain")
    agent_wake.after_run("report", {"subs": {"status": "error", "error": "x"}})
    assert len(posts) == 1 and "api.telegram.org" in posts[0].url
    run_scheduled("plain")
    assert [p.url.endswith("/hook") for p in posts[1:]] == [True, False]
    assert "SECRET" not in json.dumps([p.body for p in posts])


def test_flows_can_be_marked_private(posts, monkeypatch):
    _save("plain", [FAIL])
    monkeypatch.setenv("DEDALO_AGENT_PRIVATE_FLOWS", "other, plain")
    run_scheduled("plain")
    assert [p.url.endswith("/hook") for p in posts] == [False]


def test_handled_errors_are_not_failures(posts):
    _save("handled", [FAIL, {"id": "ok", "type": "output.alert", "config": {"text": "x"}}], [{"source": "bad", "target": "ok", "port": "error"}])
    run_scheduled("handled")
    assert not posts


def test_daily_limit_of_wake_ups(posts, monkeypatch):
    monkeypatch.setenv("DEDALO_AGENT_MAX_WAKES", "1")
    _save("one", [FAIL])
    _save("two", [FAIL])
    run_scheduled("one")
    run_scheduled("two")
    assert [p.url.endswith("/hook") for p in posts] == [True, False, False]  # the owner always knows


def test_the_agent_can_write_to_the_owner(posts, monkeypatch):
    monkeypatch.setenv("DEDALO_AGENT_MAX_WAKES", "1")
    assert call("owner_message", {"text": " <b>Look</b> at this "}) == (False, {"sent": True})
    assert posts[0].body["text"] == "Fox: <b>Look</b> at this"
    assert posts[0].body["chat_id"] == CHAT and "parse_mode" not in posts[0].body and "reply_markup" not in posts[0].body
    assert call("owner_message", {"text": "again"})[0]  # daily limit
    assert call("owner_message", {"text": "  "})[0]
    assert call("owner_message", {"text": "x", "chat_id": "5"})[0]
    assert len(posts) == 1


def test_nothing_happens_when_it_is_not_configured(posts, monkeypatch):
    monkeypatch.delenv("DEDALO_AGENT_WEBHOOK_URL")
    monkeypatch.delenv("DEDALO_AGENT_CHAT_ID")
    _save("plain", [FAIL])
    run_scheduled("plain")
    assert not posts


def test_clip_keeps_whole_elements():
    data = [{"t": "x" * 50}] * 100
    out = agent_wake.clip(data, 500)
    assert isinstance(out, list) and 0 < len(out) < 10
    assert agent_wake.clip("y" * 100, 10) == "y" * 10 + "…"


REPORT = [
    {"id": "make", "type": "transform.script", "config": {"code": "return 'three offers'"}},
    {"id": "tell", "type": "output.alert", "config": {"text": "sent"}},
]


def _offer(fid, access, nodes=REPORT):
    _save(fid, nodes, [{"source": "make", "target": "tell"}] if nodes is REPORT else [])
    store.update_meta(fid, {"agent_access": access})


def test_the_agent_runs_only_the_flows_with_that_access():
    for access in ("private", "visible", "run", "nonsense"):
        _offer(f"f-{access}", access)
    others = {f["name"]: f.get("can_run") for f in call("flow_list")[1]["others"]}
    assert others == {"f-visible": None, "f-run": True}
    assert call("flow_run", {"name": "f-run"}) == (False, {"name": "f-run", "result": "three offers"})
    run = history.list_runs(flow_id="f-run")[0]
    assert [s["node_id"] for s in history.get_run(run["id"])["steps"]] == ["make"]  # the message is not sent
    refused = {call("flow_run", {"name": n})[1].replace(n, "X") for n in ("f-private", "f-visible", "f-nonsense", "missing")}
    assert len(refused) == 1  # the answer does not tell which ones exist
    store.update_meta("f-run", {"enabled": False})
    assert call("flow_run", {"name": "f-run"})[0]


def test_a_failed_run_does_not_tell_the_error():
    _offer("bad", "run", [FAIL])
    error, text = call("flow_run", {"name": "bad"})
    assert error and "SECRET" not in text and "example" not in text


def test_the_access_survives_a_save_that_does_not_mention_it():
    _offer("offers", "run")
    _save("offers", REPORT)
    assert store.load_meta("offers")["agent_access"] == "run"
    graph = store.load_flow("offers")["graph"]
    store.save_flow("offers", graph, {"name": "offers", "agent_access": "visible"}, force=True)
    assert "agent_access" not in store.load_meta("offers")


def test_failures_of_a_private_flow_never_reach_the_agent(posts):
    _offer("quiet", "private", [FAIL])
    run_scheduled("quiet")
    assert [p.url.endswith("/hook") for p in posts] == [False]


def test_an_imported_flow_is_never_runnable():
    _offer("offers", "run")
    flow = store.load_flow("offers")
    for before, sent, after in (("run", "run", "visible"), ("private", "visible", "private"), ("visible", "private", "private")):
        store.update_meta("offers", {"agent_access": before})
        store.import_flows_from_zip(json.dumps({"graph": flow["graph"], "meta": {"name": "offers", "agent_access": sent}}).encode())
        assert store.agent_access(store.load_meta("offers")) == after


def test_only_the_creator_edits_a_flow(web, posts, monkeypatch):
    create()
    flow_id = agent_flows._mine()[0]["id"]
    assert store.load_meta(flow_id)["created_by"] == "agent:fox"
    _offer("offers", "run")
    assert call("flow_pause", {"name": "offers"})[0] and store.load_meta("offers")["enabled"]
    assert call("flow_run", {"name": flow_id})[0]  # its own ones are tried with flow_test
    for other in ("Crow", "owner"):
        monkeypatch.setenv("DEDALO_AGENT_NAME", other)
        assert call("flow_list")[1]["flows"] == []
        assert call("flow_pause", {"name": flow_id})[0] and call("flow_pause", {"name": "offers"})[0]


def test_runs_go_one_at_a_time():
    _offer("offers", "run")
    with agent_flows._RUN_LOCK:
        assert "Another flow is running" in call("flow_run", {"name": "offers"})[1]
    assert not call("flow_run", {"name": "offers"})[0]


def test_a_run_on_demand_does_not_use_up_the_news():
    nodes = [{"id": "make", "type": "transform.script", "config": {"code": "return ['one', 'two']"}}, {"id": "new", "type": "transform.diff", "config": {}}]
    _save("news", nodes, [{"source": "make", "target": "new"}])
    store.update_meta("news", {"agent_access": "run"})
    first = call("flow_run", {"name": "news"})
    assert not first[0] and "one" in json.dumps(first[1])
    assert call("flow_run", {"name": "news"}) == first
    run_scheduled("news")
    assert call("flow_run", {"name": "news"}) != first  # the scheduled run did mark them as seen


ASK = {"type": "object", "properties": {"item": {"type": "string", "maxLength": 20}}, "required": ["item"], "additionalProperties": False}


def _taking(fid, run_outputs, access="run"):
    nodes = [
        {"id": "ask", "type": "input.mcp", "config": {"parameters": json.dumps(ASK), "run_outputs": run_outputs}},
        {"id": "new", "type": "transform.diff", "config": {}},
        {"id": "keep", "type": "output.state", "config": {"key": "item", "scope": "list"}},
    ]
    _save(fid, nodes, [{"source": "ask", "target": "new"}, {"source": "ask", "target": "keep"}])
    store.update_meta(fid, {"agent_access": access})


def test_arguments_reach_a_flow_that_declares_them():
    _taking("add", False)
    _taking("hidden", False, "visible")
    _offer("offers", "run")
    others = {f["name"]: f for f in call("flow_list")[1]["others"]}
    assert others["add"]["arguments"] == ASK and "sends" not in others["add"]
    assert "arguments" not in others["hidden"] and "arguments" not in others["offers"]
    error, out = call("flow_run", {"name": "add", "arguments": {"item": "milk"}})
    assert not error and "milk" in json.dumps(out)
    assert runtime._state_load("list") == {}  # its output nodes stay out


def test_wrong_arguments_run_nothing():
    _taking("add", True)
    _offer("offers", "run")
    for args in ({}, {"item": 3}, {"item": "x" * 21}, {"item": "milk", "other": 1}):
        error, text = call("flow_run", {"name": "add", "arguments": args})
        assert error and "Invalid arguments" in text
    assert call("flow_run", {"name": "add"})[0]  # the required one is missing
    assert "no arguments" in call("flow_run", {"name": "offers", "arguments": {"item": "milk"}})[1]
    assert call("flow_run", {"name": "offers", "arguments": "milk"})[0]
    assert not call("flow_run", {"name": "offers", "arguments": {}})[0]
    assert history.list_runs(flow_id="add") == [] and runtime._state_load("list") == {}


def test_arguments_do_not_tell_which_private_flows_exist():
    _taking("secret", True, "private")
    told = {call("flow_run", {"name": n, "arguments": {"bad": 1}})[1].replace(n, "X") for n in ("secret", "missing")}
    assert len(told) == 1


def test_output_nodes_run_only_if_the_owner_allows_them():
    _taking("add", True)
    assert call("flow_list")[1]["others"][0]["sends"] is True
    assert not call("flow_run", {"name": "add", "arguments": {"item": "milk"}})[0]
    assert runtime._state_load("list")["item"] == {"item": "milk"}
    assert list(store.STATE_DIR.glob("add_*.json"))  # what it sent counts as seen
