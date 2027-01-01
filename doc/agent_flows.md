# Flows Created by an External Agent

An assistant that runs somewhere else (Moltis, Claude...) can delegate work to Dédalo: it creates small flows that watch pages, prices or feeds on a schedule, without spending tokens when they run. It gets a closed set of pieces, never the API.

```text
agent ── /mcp (its own token) ──▶ flow_create ──▶ saved, off ──▶ Telegram: Approve / Reject ──▶ on
  ▲                                                                                          │
  └──────────── webhook: news to judge, or a flow that fails ◀───────────────────────────────┘
```

## What the agent can do

| Tool | What it does |
| --- | --- |
| `flow_test` | Runs some steps now, without saving or sending anything, and shows what each one returns. For a page without a working selector, it lists the repeated elements. |
| `flow_create` | Saves a flow, off, and asks the owner for approval. The same name replaces the earlier version, which needs approval again. |
| `flow_list` | Its flows: state, schedule, steps and last error. Of the other flows, in `others`: name, on or off, schedule, and the time and status of the last run. |
| `flow_run` | Runs now a flow of yours with access `run` and returns its result, with `arguments` if it takes any. The flow's `output.*` nodes are skipped unless you allow them. |
| `flow_pause`, `flow_resume` | Only its own flows; it can resume only the version the owner approved. |
| `owner_message` | Plain text to the owner's chat, signed with the agent's name. For agents whose answer to a webhook goes nowhere. |

A flow is a list of steps:

| Piece | Node it becomes |
| --- | --- |
| `web`, `rss` | `input.http_call` (GET), `input.rss` |
| `extract`, `json`, `text` | `transform.html_extract` (fails if nothing matches), `transform.json_path`, `transform.clean_html` |
| `number`, `filter`, `condition` | `transform.number`, `transform.filter`, `transform.threshold` |
| `list`, `merge`, `changes` | `transform.array_ops`, `transform.merge`, `transform.diff` |

`deliver` says where the results go: `user` (Telegram, no model involved), `agent` (wakes it with the data and its own instructions) or `both`. Nothing is sent when there are no results.

## Access to your own flows

Each flow you create has a level, in the editor (flow settings, *External agent*) or as `agent_access` in its metadata:

| Level | What the agent can do |
| --- | --- |
| `private` | Nothing: `flow_list` does not show it and its failures never reach the agent. |
| `visible` (default) | See its name, schedule, whether it is on and how the last run went. |
| `run` | Also run it with `flow_run` while it is on, and read the result. |

No level lets it read or change a flow of yours: outside the editor, a flow is edited only by who created it (`created_by` in its metadata: `owner`, or `agent:<name>`), and the agent needs your approval for its own. If you change `DEDALO_AGENT_NAME`, the flows created from then on belong to the new name.

Runs are one at a time and wait 90 seconds at most. `flow_run` skips the `output.*` nodes and does not mark news as seen, so the next scheduled run still reports them. What other nodes do is not skipped: an `input.http_call` with POST is sent.

A flow with access `run` that starts with `input.mcp` ([Flows as MCP tools](mcp_server.md)) can also take data from the agent:

- **Arguments**: `flow_list` shows the JSON Schema of its `parameters`, and `flow_run` checks the `arguments` against it before running anything. Any other flow refuses arguments.
- **Outputs**: with `run_outputs` on, its `output.*` nodes do run, so the agent can make it save or send, and news are marked as seen. `flow_list` shows it with `sends`.

An imported flow is never runnable until you say so here; `private` is kept.

## Limits

- Dédalo builds the graph from the steps, field by field. There is no way to ask for a script, a command, a secret, an HTTP method, a regular expression or another chat.
- Requests only reach public web sites: http(s), default port, a DNS name whose addresses are all public. Redirects are checked too and the connection is pinned to the checked address. This also holds when the owner runs the flow by hand from the list.
- The approval covers the exact graph, code and schedule shown in the message. If anything changes, the flow is off until it is approved again.
- Runs at least 15 minutes apart, 12 steps, 30 flows, 5 waiting for approval.
- Of the flows it did not create, the agent only sees what `flow_list` gives in `others`. It cannot read their contents, data or errors, or change them, except the arguments of those it can run. Its token does not serve the flows with `input.mcp` as tools of their own.
- Editing one of these flows in the editor keeps the network restriction. **The editor's own "run" and step buttons do not apply it**, as they run the graph as yours: read a flow before running it there.

## Gmail and Google Calendar

With the secret `agent-google`, the same token also gets these tools. Without it they do not exist, and the flows never see them.

| Tool | What it does |
| --- | --- |
| `mail_search`, `mail_read` | Search with Gmail's own syntax, and read one email as clean text: no hidden text, signatures or quoted replies, and with the host each link really goes to. Attachments are only listed. |
| `mail_draft` | Leaves a draft, new or as an answer in its thread. The owner reviews and sends it. |
| `calendar_events` | Events of the calendars shown, or of one. |
| `calendar_create` | Creates an event, without guests. Asking for the same one twice does not duplicate it. |
| `calendar_update` | Changes an event without guests, one day at a time if it repeats, and returns how it was before. |
| `calendar_delete` | Deletes one event without guests, one day at a time if it repeats, and returns what it had. Google keeps deleted events in the calendar's bin for a while. |

- **Permissions**: read messages (`gmail.messages.readonly`), create drafts (`gmail.drafts.create`), read calendars and events, and write events on the owner's own calendars (`calendar.events.owned`). Google itself refuses to send mail with them.
- **Traces**: neither the run history nor the log keeps what is read or written.
- **Limits**: 30 drafts and event changes per hour.
- **What remains**: cleaning removes hidden text, not a visible instruction written to fool the model. An agent that reads mail and also browses can be tricked into taking what it read elsewhere. Anyone with the agent's token can read the mail, so keep it as you would the password.

To connect an account:

1. In the Google Cloud console, create a project, enable the Gmail and Google Calendar APIs, and create an OAuth client of type *Desktop app*. Download its JSON.
2. On your computer, from the folder of the repository: `python3 -m dedalo.google_authorize client_secret_xxx.json`. It opens the browser and leaves the result in the clipboard, without showing it.
3. Paste it in Dédalo as the secret `agent-google`, and delete the downloaded JSON.

If you accept only some of the permissions, only the tools that can work with them appear. To disconnect it, delete the secret and remove the access in your Google account.

## When a flow fails

Every scheduled flow that fails, whoever created it, is reported to the owner in Telegram and to the agent's webhook, at most once a day per flow. A node counts as failed when the flow has no branch for its error. Tokens in URLs are removed.

Flows that handle personal data (mail, calendar, documents, databases, or that call such a flow) are only reported to the owner. Add others with `DEDALO_AGENT_PRIVATE_FLOWS`.

## Setup

| Variable | Meaning |
| --- | --- |
| `DEDALO_AGENT_TOKEN` | Token of the agent for `/mcp`. Without it, none of the tools exist. Use a different one from `DEDALO_MCP_TOKEN`. |
| `DEDALO_AGENT_NAME` | Name shown to the owner and prefix of the flow ids (`Agent`). |
| `DEDALO_AGENT_CHAT_ID` | Chat of the owner: approvals and failures (else `DEDALO_TELEGRAM_CHAT_ID`). Use a private chat: anyone in a group could approve. |
| `DEDALO_AGENT_CHAT_SECRET` | Secret with the bot token (`telegram-token`). Dédalo polls this bot, so no other program can. |
| `DEDALO_AGENT_WEBHOOK_URL` | Webhook that wakes the agent (JSON POST with a bearer token). |
| `DEDALO_AGENT_WEBHOOK_SECRET` | Secret with that token (`agent-webhook`). |
| `DEDALO_AGENT_MAX_WAKES` | Wake-ups per day, all flows together (20). Beyond it, only the owner is told. The same limit applies to `owner_message`. |
| `DEDALO_AGENT_PRIVATE_FLOWS` | Flow ids whose failures never go to the agent. |

Payload of the webhook:

```json
{"event_type": "flow.news", "flow": {"id": "...", "name": "...", "description": "..."},
 "instructions": "...", "data": [...], "warning": "..."}
```

`flow.failed` carries `errors` (`node`, `type`, `error`) instead of `instructions` and `data`. The texts come from web sites: give the woken agent as few tools as possible.
