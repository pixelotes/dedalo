"""Telegram hub: long-polls the bots of the flows that start with `input.telegram` and runs them.

One asyncio task and one `httpx.AsyncClient` per bot token (a bot serves every flow that uses its
token). The scheduler calls `TelegramHub.reconcile()` on every tick: it starts a poller for each
token with listening flows, stops the ones left without flows and updates the routes in place.

Routing (per message, only from the chats each flow allows):
  - `/cmd` or `/cmd@thisbot` → the flow whose `commands` include `/cmd` (first by flow id on conflict);
  - anything else → the bot's default flow (empty `commands`) for that chat;
  - `/help`, `/start` or nothing to run → an automatic help with the commands of that chat.
Button presses: `agentflow:<nonce>:y|n` approve the flows of an external agent (see agent_flows),
`dedalo:<nonce>:y|n` are approvals (handed to runtime._tg_hub_answer, so the
approver does not poll getUpdates itself) and `f:<ref>:<data>` go back to the flow with that ref.

The payload each run receives as `ctx.payload` is described next to `runtime.TG_PAYLOAD_SOURCE`.
Messages of one chat run in order; different chats run in parallel through the scheduler's
semaphore. Tokens are never logged nor persisted: a bot is identified by sha256(token)[:12].
"""

from __future__ import annotations

import asyncio
import datetime
import json
import logging
import os
import re
import tempfile
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Callable

import httpx

from dedalo import agent_flows, agent_wake, runtime, secrets, store
from dedalo.i18n import tr

log = logging.getLogger(__name__)

API = "https://api.telegram.org"
POLL_TIMEOUT = 50  # getUpdates long poll (seconds)
MAX_BACKOFF = 60.0
CONFLICT_RETRY = 60.0  # 409: a webhook is set or another process polls the same bot
MAX_FILE_BYTES = 20 * 1024 * 1024  # Bot API getFile limit
MAX_QUEUE = 20  # pending messages per chat; more are dropped
FIRST_START_MAX_AGE = 300  # first start (no stored offset): skip messages older than this (s)
HELP_COMMANDS = ("/help", "/start")

_CMD_RE = re.compile(r"^(/[A-Za-z0-9_]+)(?:@([A-Za-z0-9_]+))?(?:\s+(.*))?$", re.DOTALL)


def _offset_file():
    return store.STATE_DIR / "telegram_hub.json"


def _load_offset(bot_id: str) -> int:
    try:
        data = json.loads(_offset_file().read_text(encoding="utf-8"))
        return int((data.get(bot_id) or {}).get("offset") or 0)
    except (OSError, ValueError, TypeError, AttributeError):
        return 0


_OFFSET_LOCK = threading.Lock()


def _save_offset(bot_id: str, offset: int) -> None:
    with _OFFSET_LOCK:  # several bots write the same small file from worker threads
        _save_offset_locked(bot_id, offset)


def _save_offset_locked(bot_id: str, offset: int) -> None:
    path = _offset_file()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            data = {}
    except (OSError, ValueError):
        data = {}
    data[bot_id] = {"offset": int(offset), "updated_at": int(time.time())}
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
    os.replace(tmp, path)


def _split(value: Any) -> list[str]:
    return [p.strip() for p in re.split(r"[,\s;]+", str(value or "")) if p.strip()]


def _short(exc: BaseException, limit: int = 200) -> str:
    text = str(exc) or type(exc).__name__
    return text if len(text) <= limit else text[:limit] + "…"


@dataclass(frozen=True)
class Route:
    """A flow listening on a bot: what reaches it and how."""

    flow_id: str
    name: str
    description: str
    chats: frozenset[str]
    commands: tuple[str, ...]
    documents: str = "off"
    max_chars: int = 20000
    reply_on_error: bool = True


def _route_of(trigger: dict[str, Any], env_chats: list[str]) -> Route | None:
    cfg = trigger.get("config") or {}
    chats = _split(cfg.get("chats")) or env_chats
    if not chats:
        return None
    commands = []
    for c in _split(cfg.get("commands")):
        c = c.lower().split("@", 1)[0]
        commands.append(c if c.startswith("/") else "/" + c)
    try:
        max_chars = int(cfg.get("max_chars") or 20000)
    except (TypeError, ValueError):
        max_chars = 20000
    roe = cfg.get("reply_on_error", True)
    if isinstance(roe, str):
        roe = roe.strip().lower() not in ("", "0", "false", "no", "off")
    return Route(
        flow_id=trigger["flow_id"],
        name=str(trigger.get("name") or trigger["flow_id"]),
        description=str(cfg.get("description") or "").strip(),
        chats=frozenset(chats),
        commands=tuple(dict.fromkeys(commands)),
        documents="text" if str(cfg.get("documents") or "off").lower() == "text" else "off",
        max_chars=max_chars,
        reply_on_error=bool(roe),
    )


_WARNED: set[str] = set()


def _warn_once(key: str, msg: str, *args: Any) -> None:
    if key not in _WARNED:
        _WARNED.add(key)
        log.warning(msg, *args)


def collect_routes() -> dict[str, tuple[str, list[Route]]]:
    """{bot id: (token, routes sorted by flow id)} for the enabled flows that can listen. Blocking."""
    env_chats = _split(os.environ.get("DEDALO_TELEGRAM_CHAT_ID", ""))
    env_token = os.environ.get("DEDALO_TELEGRAM_TOKEN", "")
    out: dict[str, tuple[str, list[Route]]] = {}
    for trig in store.telegram_triggers():
        route = _route_of(trig, env_chats)
        if route is None:
            _warn_once(f"chats:{trig['flow_id']}", "Telegram flow %s has no chats (nor DEDALO_TELEGRAM_CHAT_ID): not listening", trig["flow_id"])
            continue
        name = str((trig.get("config") or {}).get("token_secret") or "").strip()
        try:
            token = (secrets.get(name) if name else None) or env_token
        except Exception as exc:  # provider down, bad reference...: never the value
            _warn_once(f"secret:{trig['flow_id']}:{name}", "Telegram flow %s: cannot read secret %r (%s)", trig["flow_id"], name, type(exc).__name__)
            token = ""
        if not token:
            _warn_once(f"token:{trig['flow_id']}", "Telegram flow %s has no bot token: not listening", trig["flow_id"])
            continue
        bid = runtime._tg_bot_id(token)
        out.setdefault(bid, (token, []))[1].append(route)
    if agent_flows.token() and agent_wake.chat_id():  # approvals of the flows an external agent creates
        token = agent_wake.bot_token()
        if token:
            out.setdefault(runtime._tg_bot_id(token), (token, []))
    for _, routes in out.values():
        routes.sort(key=lambda r: r.flow_id)
    return out


@dataclass
class _Job:
    route: Route
    payload: dict[str, Any]
    document: dict[str, Any] | None = None  # Telegram document to download and extract first


@dataclass
class Bot:
    """One polled bot token: its routes, poller task, client and per-chat queues."""

    hub: "TelegramHub" = field(repr=False)
    token: str = field(repr=False)
    id: str
    routes: list[Route] = field(default_factory=list)
    state: str = "starting"  # starting | polling | retrying | conflict | unauthorized | stopped
    error: str = ""
    username: str = ""
    offset: int = 0
    client: httpx.AsyncClient | None = None
    task: asyncio.Task | None = None
    queues: dict[str, deque] = field(default_factory=dict)
    workers: dict[str, asyncio.Task] = field(default_factory=dict)
    _backoff: float = 1.0
    _skip_before: float = 0.0  # first start: ignore older messages
    _logged_chats: set[str] = field(default_factory=set)
    _logged_conflicts: set[str] = field(default_factory=set)

    # -- lifecycle -------------------------------------------------------------

    def start(self) -> None:
        self.state, self.error = "starting", ""
        self.task = asyncio.create_task(self._run(), name=f"telegram-hub-{self.id}")

    async def stop(self) -> None:
        tasks = [t for t in [self.task, *self.workers.values()] if t and not t.done()]
        for t in tasks:
            t.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self.workers.clear()
        self.queues.clear()
        await self.close()
        if self.state != "unauthorized":
            self.state = "stopped"

    async def close(self) -> None:
        runtime._tg_hub_register(self.id, False)
        if self.client is not None:
            client, self.client = self.client, None
            try:
                await client.aclose()
            except Exception:
                pass

    async def open(self) -> None:
        """Client, stored offset and bot username; marks the bot as hub-managed for approvals."""
        if self.client is None:
            self.client = self.hub.client_factory()
        self.offset = await asyncio.to_thread(_load_offset, self.id)
        if not self.offset:
            self._skip_before = time.time() - FIRST_START_MAX_AGE
        runtime._tg_hub_register(self.id, True)
        try:
            resp = await self.client.get(self._url("getMe"), timeout=15.0)
            if resp.status_code < 400:
                self.username = str((resp.json().get("result") or {}).get("username") or "")
        except Exception:
            pass  # only used to ignore commands addressed to other bots

    async def _run(self) -> None:
        try:
            await self.open()
            while True:
                delay = await self.poll_once()
                if delay is None:
                    return
                if delay:
                    await asyncio.sleep(delay)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # a bug, not the network: the next reconcile restarts the task
            self.state, self.error = "error", _short(exc)
            log.exception("Telegram bot %s poller crashed", self.id)
        finally:
            await self.close()

    # -- polling ---------------------------------------------------------------

    def _url(self, method: str) -> str:
        return f"{API}/bot{self.token}/{method}"

    def _scrub(self, text: str) -> str:
        return str(text).replace(self.token, "***") if self.token else str(text)

    async def poll_once(self) -> float | None:
        """One getUpdates call and its handling. Returns the seconds to wait before the next one,
        or None when the poller must stop (invalid token)."""
        assert self.client is not None
        params: dict[str, Any] = {"timeout": POLL_TIMEOUT, "allowed_updates": json.dumps(["message", "callback_query"])}
        if self.offset:
            params["offset"] = self.offset
        try:
            resp = await self.client.get(self._url("getUpdates"), params=params, timeout=POLL_TIMEOUT + 15)
        except httpx.HTTPError as exc:
            return self._failed(tr("Network error: {error}", error=self._scrub(_short(exc)) or type(exc).__name__))
        if resp.status_code == 409:
            if self.state != "conflict":
                log.error(
                    "Telegram bot %s: getUpdates conflict (409). A webhook is set or another process polls this bot; "
                    "remove the webhook or stop the other poller. Retrying every %ds.", self.id, int(CONFLICT_RETRY),
                )
            self.state = "conflict"
            self.error = tr("Conflict: a webhook is set or another process is polling this bot")
            return CONFLICT_RETRY
        if resp.status_code in (401, 404):
            self.state, self.error = "unauthorized", tr("Invalid bot token")
            log.error("Telegram bot %s: invalid token (HTTP %s); poller stopped", self.id, resp.status_code)
            return None
        if resp.status_code >= 400:
            retry = 0.0
            try:
                retry = float(((resp.json().get("parameters") or {}).get("retry_after")) or 0)
            except Exception:
                pass
            return self._failed(tr("Telegram API error {status}", status=resp.status_code), retry)
        try:
            updates = resp.json().get("result") or []
        except ValueError:
            return self._failed(tr("Invalid response from Telegram"))
        self._backoff = 1.0
        self.state, self.error = "polling", ""
        await self.handle_updates(updates)
        return 0.0

    def _failed(self, error: str, retry_after: float = 0.0) -> float:
        self.state, self.error = "retrying", error
        delay = max(self._backoff, retry_after)
        self._backoff = min(self._backoff * 2, MAX_BACKOFF)
        return min(delay, MAX_BACKOFF)

    async def handle_updates(self, updates: list[dict[str, Any]]) -> None:
        """Routes a batch of updates and persists the next offset."""
        if not updates:
            return
        for upd in updates:
            try:
                self.offset = max(self.offset, int(upd.get("update_id", 0)) + 1)
            except (TypeError, ValueError):
                continue
            try:
                if upd.get("message"):
                    await self._on_message(upd["message"])
                elif upd.get("callback_query"):
                    await self._on_callback(upd["callback_query"])
                # edited messages, channel posts...: ignored
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("Telegram bot %s: error handling update %s", self.id, upd.get("update_id"))
        self._skip_before = 0.0
        try:
            await asyncio.to_thread(_save_offset, self.id, self.offset)
        except Exception:
            log.warning("Telegram bot %s: cannot persist the update offset", self.id, exc_info=True)

    # -- routing ---------------------------------------------------------------

    def _routes_for(self, chat: str) -> list[Route]:
        return [r for r in self.routes if chat in r.chats]

    def _first(self, routes: list[Route], what: str) -> Route:
        routes = sorted(routes, key=lambda r: r.flow_id)
        if len(routes) > 1:
            key = f"{what}:" + ",".join(r.flow_id for r in routes)
            if key not in self._logged_conflicts:
                self._logged_conflicts.add(key)
                log.warning(
                    "Telegram bot %s: %s is claimed by several flows (%s); running %s",
                    self.id, what, ", ".join(r.flow_id for r in routes), routes[0].flow_id,
                )
        return routes[0]

    def _allowed(self, chat: str) -> list[Route]:
        routes = self._routes_for(chat)
        if not routes and chat not in self._logged_chats:
            self._logged_chats.add(chat)
            log.warning("Telegram bot %s: ignoring chat %s (not in any flow's chats)", self.id, chat)
        return routes

    def _parse_command(self, text: str) -> tuple[str, str] | None:
        """('/cmd', args), ('', text) for plain text, or None for a command addressed to another bot."""
        m = _CMD_RE.match(text.strip()) if text.startswith("/") else None
        if not m:
            return "", text
        bot = m.group(2) or ""
        if bot and self.username and bot.lower() != self.username.lower():
            return None
        return m.group(1).lower(), (m.group(3) or "").strip()

    async def _on_message(self, msg: dict[str, Any]) -> None:
        sender = msg.get("from") or {}
        if sender.get("is_bot"):
            return
        chat = str((msg.get("chat") or {}).get("id", ""))
        routes = self._allowed(chat)
        if not routes:
            return
        if self._skip_before and float(msg.get("date") or 0) < self._skip_before:
            return
        text = str(msg.get("text") or msg.get("caption") or "")
        if not (text or msg.get("document") or msg.get("photo")):
            return  # joins, stickers, service messages...
        parsed = self._parse_command(text)
        if parsed is None:
            return
        command, args = parsed
        route: Route | None = None
        if command:
            matches = [r for r in routes if command in r.commands]
            if matches:
                route = self._first(matches, command)
        if route is None and command not in HELP_COMMANDS:
            defaults = [r for r in routes if not r.commands]
            if defaults:
                route = self._first(defaults, "the default flow")
        if route is None:
            await self.send("sendMessage", {"chat_id": chat, "text": self.help_text(chat)})
            return
        payload = _payload(msg, command, args)
        document = msg.get("document") if route.documents == "text" else None
        self._enqueue(chat, _Job(route, payload, document))

    async def _on_callback(self, cq: dict[str, Any]) -> None:
        try:
            data = str(cq.get("data") or "")
            msg = cq.get("message") or {}
            chat = str((msg.get("chat") or {}).get("id", ""))
            who_d = cq.get("from") or {}
            who = str(who_d.get("username") or who_d.get("first_name") or "?")
            if data.startswith("dedalo:"):
                parts = data.split(":")
                if len(parts) == 3:
                    runtime._tg_hub_answer(self.id, parts[1], chat, parts[2] == "y", who)
            elif data.startswith(agent_flows.CALLBACK_PREFIX):
                await self._on_agent_flow(data, msg, chat, who)
            elif data.startswith(runtime.TG_CALLBACK_PREFIX):
                ref, _, value = data[len(runtime.TG_CALLBACK_PREFIX):].partition(":")
                routes = [r for r in self._allowed(chat) if runtime._tg_flow_ref(r.flow_id) == ref]
                if routes:
                    payload = _payload(msg, "", "", sender=who_d)
                    payload["text"] = ""
                    payload["reply_to_text"] = str(msg.get("text") or msg.get("caption") or "")
                    payload["date"] = datetime.datetime.now().astimezone().isoformat(timespec="seconds")
                    payload["callback"] = {"data": value, "message_id": msg.get("message_id")}
                    self._enqueue(chat, _Job(routes[0], payload))
        finally:
            await self.send("answerCallbackQuery", {"callback_query_id": cq.get("id")})

    async def _on_agent_flow(self, data: str, msg: dict[str, Any], chat: str, who: str) -> None:
        """Approve / Reject of a flow created by the external agent. Only counts in the owner's chat."""
        parts = data.split(":")
        if len(parts) != 3 or parts[2] not in ("y", "n") or chat != agent_wake.chat_id():
            return
        outcome = await asyncio.to_thread(agent_flows.decide, parts[1], parts[2] == "y", who)
        text = f"{str(msg.get('text') or '')[:3600]}\n\n{outcome}".strip()
        await self.send("editMessageText", {"chat_id": chat, "message_id": msg.get("message_id"), "text": text,
                                            "link_preview_options": {"is_disabled": True}})

    def help_text(self, chat: str) -> str:
        lines = [tr("Available commands:")]
        default: Route | None = None
        for r in self._routes_for(chat):
            if not r.commands:
                default = default or r
                continue
            lines.append(f"{', '.join(r.commands)} — {r.description or r.name}")
        if default is not None:
            lines.append(tr("Any other message — {what}", what=default.description or default.name))
        lines.append(tr("/help — this list"))
        return "\n".join(lines)

    # -- running ---------------------------------------------------------------

    def _enqueue(self, chat: str, job: _Job) -> None:
        q = self.queues.setdefault(chat, deque())
        if len(q) >= MAX_QUEUE:
            log.warning("Telegram bot %s: chat %s has %d pending messages; dropping one", self.id, chat, len(q))
            return
        q.append(job)
        if chat not in self.workers:
            self.workers[chat] = asyncio.create_task(self._worker(chat))

    async def _worker(self, chat: str) -> None:
        q = self.queues[chat]
        try:
            while q:
                job = q.popleft()
                try:
                    await self._process(chat, job)
                except asyncio.CancelledError:
                    raise
                except Exception:
                    log.exception("Telegram bot %s: error running %s", self.id, job.route.flow_id)
        finally:
            self.workers.pop(chat, None)
            self.queues.pop(chat, None)

    async def _process(self, chat: str, job: _Job) -> None:
        route, payload = job.route, job.payload
        if job.document:
            payload["document"] = await self.fetch_document(job.document, route.max_chars)
        hist = self.hub.run_history
        async with self.hub.sem:
            await self.send("sendChatAction", {"chat_id": chat, "action": "typing"})
            hist[route.flow_id] = {"last_run": time.time(), "status": "running"}
            try:
                res = await asyncio.to_thread(self.hub.run_fn, route.flow_id, "telegram", payload=payload)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                hist[route.flow_id]["status"] = "error"
                hist[route.flow_id]["error"] = str(exc)
                error = _short(exc)
            else:
                hist[route.flow_id].update({
                    "status": "ok",
                    "duration": res.get("duration"),
                    "last_success": time.time(),
                    "run_id": res.get("run_id"),
                })
                # a failed node does not raise: the user would get no answer at all
                result = res.get("result")
                failed = [r.get("error") for r in result.values() if isinstance(r, dict) and r.get("status") == "error"] if isinstance(result, dict) else []
                error = _short(Exception(failed[0])) if failed else ""
        if error and route.reply_on_error:
            body: dict[str, Any] = {"chat_id": chat, "text": tr("⚠️ {flow} failed: {error}", flow=route.name, error=error)}
            if payload.get("message_id") and not payload.get("callback"):
                body["reply_parameters"] = {"message_id": payload["message_id"], "allow_sending_without_reply": True}
            await self.send("sendMessage", body)

    async def fetch_document(self, doc: dict[str, Any], max_chars: int) -> dict[str, Any]:
        """getFile + download into a spooled temp file + _extract_document in a thread."""
        name = str(doc.get("file_name") or "document")

        def failed(msg: str) -> dict[str, Any]:
            return {"name": name, "type": "", "text": "", "chars": 0, "truncated": False, "error": msg}

        too_big = tr("The file is larger than {mb} MB", mb=MAX_FILE_BYTES // (1024 * 1024))
        if int(doc.get("file_size") or 0) > MAX_FILE_BYTES:
            return failed(too_big)
        assert self.client is not None
        try:
            resp = await self.client.get(self._url("getFile"), params={"file_id": doc.get("file_id")}, timeout=30.0)
            if resp.status_code >= 400:
                return failed(tr("Telegram getFile failed ({status})", status=resp.status_code))
            info = resp.json().get("result") or {}
            if int(info.get("file_size") or 0) > MAX_FILE_BYTES:
                return failed(too_big)
            path = str(info.get("file_path") or "")
            if not path:
                return failed(tr("Telegram returned no file path"))
            spool = tempfile.SpooledTemporaryFile(max_size=1024 * 1024)
            try:
                total = 0
                async with self.client.stream("GET", f"{API}/file/bot{self.token}/{path}", timeout=120.0) as fresp:
                    if fresp.status_code >= 400:
                        return failed(tr("Telegram file download failed ({status})", status=fresp.status_code))
                    async for chunk in fresp.aiter_bytes():
                        total += len(chunk)
                        if total > MAX_FILE_BYTES:
                            return failed(too_big)
                        spool.write(chunk)
                spool.seek(0)
                return await asyncio.to_thread(runtime._extract_document, spool, name, max_chars=max_chars)
            finally:
                spool.close()
        except httpx.HTTPError as exc:
            return failed(tr("Network error: {error}", error=self._scrub(_short(exc)) or type(exc).__name__))

    async def send(self, method: str, body: dict[str, Any]) -> bool:
        """Calls a Bot API method; failures are logged (without the token), never raised."""
        if self.client is None:
            return False
        try:
            resp = await self.client.post(self._url(method), json=body, timeout=20.0)
            if resp.status_code >= 400:
                log.warning("Telegram bot %s: %s failed (HTTP %s): %s", self.id, method, resp.status_code, resp.text[:150])
                return False
            return True
        except httpx.HTTPError as exc:
            log.warning("Telegram bot %s: %s failed: %s", self.id, method, self._scrub(_short(exc)))
            return False


def _payload(msg: dict[str, Any], command: str, args: str, sender: dict[str, Any] | None = None) -> dict[str, Any]:
    """ctx.payload for a message (see the contract above runtime.TG_PAYLOAD_SOURCE)."""
    frm = sender if sender is not None else (msg.get("from") or {})
    reply = msg.get("reply_to_message") or {}
    try:
        date = datetime.datetime.fromtimestamp(float(msg.get("date") or time.time())).astimezone().isoformat(timespec="seconds")
    except (TypeError, ValueError, OSError):
        date = ""
    payload: dict[str, Any] = {
        "source": runtime.TG_PAYLOAD_SOURCE,
        "chat_id": str((msg.get("chat") or {}).get("id", "")),
        "user": {
            "id": str(frm.get("id", "")),
            "username": str(frm.get("username") or ""),
            "name": " ".join(p for p in (frm.get("first_name"), frm.get("last_name")) if p),
        },
        "text": str(msg.get("text") or msg.get("caption") or ""),
        "command": command,
        "args": args,
        "message_id": msg.get("message_id"),
        "reply_to_text": str(reply.get("text") or reply.get("caption") or ""),
        "date": date,
    }
    photos = msg.get("photo") or []
    if photos:
        big = max(photos, key=lambda p: (int(p.get("width") or 0) * int(p.get("height") or 0), int(p.get("file_size") or 0)))
        payload["photo"] = {"file_id": big.get("file_id"), "width": big.get("width"), "height": big.get("height")}
    return payload


def _default_client() -> httpx.AsyncClient:
    # A long poll per bot plus a few calls: a small pool is enough on a Pi.
    return httpx.AsyncClient(timeout=POLL_TIMEOUT + 15, limits=httpx.Limits(max_connections=4, max_keepalive_connections=2))


class TelegramHub:
    """All the polled bots of this process."""

    def __init__(
        self,
        *,
        sem: asyncio.Semaphore | None = None,
        run_fn: Callable[..., dict[str, Any]] | None = None,
        run_history: dict[str, dict[str, Any]] | None = None,
        client_factory: Callable[[], httpx.AsyncClient] | None = None,
        collect: Callable[[], dict[str, tuple[str, list[Route]]]] | None = None,
    ):
        if run_fn is None or run_history is None:
            from dedalo import scheduler  # late: the scheduler imports this module

            run_fn = run_fn or (lambda fid, trigger, **kw: scheduler.run_flow_sync(fid, trigger, **kw))
            run_history = scheduler.RUN_HISTORY if run_history is None else run_history
        self.sem = sem or asyncio.Semaphore(2)
        self.run_fn = run_fn
        self.run_history = run_history
        self.client_factory = client_factory or _default_client
        self.collect = collect or collect_routes
        self.bots: dict[str, Bot] = {}

    async def reconcile(self) -> None:
        """Starts, updates and stops the pollers to match the enabled flows."""
        try:
            wanted = await asyncio.to_thread(self.collect)
        except Exception:
            log.warning("Telegram hub: cannot list the Telegram flows", exc_info=True)
            return
        for bid, (token, routes) in wanted.items():
            bot = self.bots.get(bid)
            if bot is None:
                bot = self.bots[bid] = Bot(hub=self, token=token, id=bid)
            bot.routes = routes  # in place: the poll keeps running
            if bot.state == "unauthorized":
                continue  # same token, still invalid: a new token is a new bot id
            if bot.task is None or bot.task.done():
                bot.start()
        for bid in [b for b in self.bots if b not in wanted]:
            bot = self.bots.pop(bid)
            await bot.stop()
            log.info("Telegram bot %s: no flows left, poller stopped", bid)

    async def stop(self) -> None:
        bots, self.bots = list(self.bots.values()), {}
        for bot in bots:
            await bot.stop()

    def status(self) -> list[dict[str, Any]]:
        return [
            {
                "bot": b.id,
                "username": b.username,
                "flows": [r.flow_id for r in b.routes],
                "state": b.state,
                "error": b.error,
                "pending": sum(len(q) for q in b.queues.values()),
            }
            for b in self.bots.values()
        ]


_ACTIVE: TelegramHub | None = None


def set_active(hub: TelegramHub | None) -> None:
    global _ACTIVE
    _ACTIVE = hub


def status() -> list[dict[str, Any]]:
    """Status of the bots polled by the running scheduler (no tokens): [{bot, username, flows, state, error, pending}]."""
    return _ACTIVE.status() if _ACTIVE else []
