# Changelog

Format based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

### Added

- Gmail and Google Calendar for the external agent: `mail_search`, `mail_read`, `mail_draft`, `calendar_events`, `calendar_create`, `calendar_update` and `calendar_delete`, served to its token when the secret `agent-google` exists. It cannot send mail, invite anyone or touch events with guests, and nothing it reads goes to the history. `python3 -m dedalo.google_authorize` connects the account. See `doc/agent_flows.md`.
- Access level per flow for the external agent (`private`, `visible` or `run`), set in the editor. With `run`, the agent can run the flow with the new tool `flow_run` and read its result. Default `visible`, as before.
- Knowledge store nodes: `output.semantic` stores items, `input.semantic` searches them and `tool.semantic` gives an agent `search_memory`, and with `allow_write` `remember` and `forget`.
  - A store is one SQLite file in `data/state/semantic/`. Keyword search (BM25, SQLite FTS5, prefix matching) needs nothing else; embeddings from any OpenAI-compatible `/embeddings` endpoint are optional, and `hybrid` merges both rankings by reciprocal rank fusion.
  - Vectors are searched with a sign-bit Hamming filter and a float16 re-rank of the best 200. Unchanged documents are not embedded again, and a store refuses an embedding model other than its own.
  - `output.semantic` can mirror a source (`prune`, which never empties a source on an empty batch) and forget documents not seen for `forget_days`. `input.semantic` also returns a ready-to-prompt `context`.
  - They work in the standalone export. The export header now imports `sqlite3`, `heapq` and `operator`, which `transform.classify` also needs.
- `input.http_call` fills `{field}` placeholders in the URL from the input data, URL-encoded. A list input makes one request per item, up to `max_items`, with an optional `delay` between requests.
- `input.http_call` can follow pagination (`odata` with `@odata.nextLink`, or `link` with the `Link` header as GitHub uses) and return every item as one list, capped by `max_pages` and `max_items`. It never follows a next link to another host, so the secret is not sent elsewhere.
- `input.document` turns documents into text: PDF, DOCX, XLSX, PPTX, ODT, ODS, ODP, HTML and plain text, detected by content rather than by extension.
  - It reads a file or a folder inside the documents folder (`DEDALO_FILES_DIR`, `data/files` by default). With `only_new` it returns only new or changed files.
  - It can also download from a URL, with the same `{field}` placeholders as `input.http_call`. The secret is dropped on redirects to another host, as SharePoint downloads through Microsoft Graph need.
  - Office files are parsed with the standard library, in streaming and with bounded memory, and are guarded against zip bombs.
  - PDFs use `pdftotext` (sandboxed when `DEDALO_SANDBOX` is on), then `pypdf` (`pip install 'dedalo[pdf]'`), and otherwise fail with an install hint.
- `input.imap` with `attachments: text` returns the text of each attachment, filtered by type and size. Oversized attachments are skipped without decoding them.
- `tool.mail` has a read action, `attachment` (`mail_attachment`), so an agent can read the text of one attachment. It is not in the default actions.
- Secrets can be OAuth2 client-credentials references: `entra://tenant/client_id?scope=...&secret=name` for Microsoft Entra ID, or `oauth2://host/path?client_id=...&secret=name` for other servers. The token is cached in memory until five minutes before it expires, and every node that takes a secret uses it as a bearer token. The setup for Microsoft Graph, Defender and Log Analytics is in `doc/external_secrets_evaluation.md`.
- `input.http_call` retries rate limits and transient errors (`retries`, 2 by default).
  - It waits 1, 2, 4… seconds, or what `Retry-After` asks for, up to 60 s.
  - 429 and 503 are retried with any method. Other server errors, timeouts and dropped connections are retried only for idempotent methods, so a POST is never repeated after it may have been processed.
- `tool.document` gives an agent the tools `read_document` (a URL on `allowed_hosts`, with `*.` for subdomains, or a file in the documents folder) and `list_documents`. Both are read-only and use the same extractor as `input.document`; the secret goes only to the original host.
- `input.telegram` starts a flow from a Telegram message.
  - **Polling:** the scheduler long-polls each bot, with no public URL and no extra thread, in both server and `--daemon` mode.
  - **Routing:** commands (`/gym`) go to the flow that declares them, plain text goes to the bot's default flow, and `/help` lists the commands. Only chats on the allow list are heard.
  - **Order:** messages from one chat run in order.
  - **Feedback:** the bot shows "typing…" while the flow runs, and replies with an error message when the flow fails.
  - **Documents:** with `documents: text`, a sent document reaches the flow as extracted text.
  - **Startup:** the read position is kept across restarts, and old messages are skipped the first time a bot is enabled.
  - **Status:** `GET /api/telegram/status` shows each bot's status, without tokens.
- `output.telegram` replies to the chat that triggered the flow when `chat_id` is empty. It can quote the message (`reply_to`) and add `buttons` (`Deshacer=undo:{id}`): a press runs the same flow again with `callback.data`.
- `input.confluence_pages` returns `last_modified` and `last_modified_by` for each page. Its help shows how to filter by age with CQL.

- Eight agent templates, documented in `doc/templates.md` with what each one does, its inputs and the secrets it needs:
  - `jefe-de-gabinete`: morning brief from mail and calendar.
  - `analista-it`: Microsoft Graph security alerts and Defender recommendations.
  - `companero-compliance`: weekly review of ISO 27001, ISO 9001 and TISAX documents.
  - `gestor-editorial`: editorial plan for a blog.
  - `vigia-repositorios`: GitHub issues, PRs, Dependabot alerts and releases.
  - `explorador-novedades`: daily feed digest by topic.
  - `companero-entreno` and `resumen-entreno-semanal`: a gym log over Telegram with an undo button, and its weekly summary.
- `output.telegram` button placeholders fall back to the Telegram message that started the flow, so `Deshacer=undo:{message_id}` works after an agent.
- `input.document` returns each file's `path` inside the documents folder.

### Changed

- Human approvals on Telegram go through the bot reader when Dédalo is already polling that bot, so the two never take each other's updates.
- The Docker image includes `poppler-utils` for PDF text extraction.
- The Docker image precompiles bytecode for the app, its dependencies and the standard library. The image sets `PYTHONDONTWRITEBYTECODE` and ships no `.pyc`, so every start used to compile everything from source, which cost startup time and resident memory.
- `output.telegram` splits long texts into several messages instead of cutting them at 4000 characters. It cuts at paragraphs or lines, closes and reopens HTML tags and Markdown code fences, and stops at `max_messages` (5) with a truncation note.

### Fixed

- Email cleaning (`transform.clean_email`, `input.imap`, `tool.mail`) no longer loses legitimate mail:
  - A white background was taken for white text, and emptied the message. Text is now compared with the color behind it.
  - A mention of privacy or data protection removed the whole paragraph. Only the lines that are a legal notice go.
  - A hidden element without its end tag hid the rest of the message.
  - An HTML message made only of tables or spans kept its tags.
  - Text hidden by a class in a `<style>` block is now dropped.
  - Links keep the host they go to, as in `Confirm [example.com]`.
  - `transform.clean_email` has `strip_quotes` (off by default), which leaves out the earlier messages quoted in a reply.
- `opentelemetry-api` is capped below 1.46, which changed `get_logger` and made FastAPI 0.165.1 fail every request with a `TypeError`.
- `input.rss` with `only_new` keeps the seen items of each feed apart, so several feeds in one flow no longer overwrite each other. The old per-flow file is read once, so nothing is reported again.
- Four templates (`resumen-correos-diario`, `auditoria-commits-git`, `auto-reparar-scraper`, `triaje-errores-coder`) passed `output.telegram` a parameter it does not take, which failed the run at the Telegram step. They now use the default `telegram-token` secret and `DEDALO_TELEGRAM_CHAT_ID`.
- The agent harness honours a `Retry-After` header given as an HTTP date, not only as seconds.
- Exported standalone scripts import `threading`, which flows using `input.imap` with `only_new` needed.

## [0.1.1] - 2026-11-29

### Added

- The flow list is grouped by how each flow starts (automatic, MCP tools, pieces called by other flows, manual), with a text filter, chips for agents and for the flows a flow calls or is used by, and filters by those tags. All of it is read from the graph.

### Changed

- The Python export button is disabled, with the reason, for flows that call other flows, and reads "Export as CLI script" for MCP tool flows: the script is not an MCP server.

### Fixed

- Standalone scripts accept the `-j` short flag for `--json`, as documented.

## [0.1.0] - 2026-11-29

### Fixed

- Context compaction no longer separates parallel tool calls from their results, which strict servers rejected.

### Added

- Built-in MCP server at `/mcp` (stateless Streamable HTTP, token required in `DEDALO_MCP_TOKEN`): flows that start with the new `input.mcp` node are served as tools with a name, a description and typed arguments, and return the data of the new `output.return` node, optionally checked against a JSON Schema. `tool.flow` reads the same contract, so the harness gets typed arguments too. See `doc/mcp_server.md`.
- `transform.harness` node: generic agent harness built on the `transform.coder` ReAct loop, with tools from connected `tool.*` nodes, a turn and time budget, `skip_if_response` and human approval of risky calls over Telegram (Approve/Deny buttons). See `doc/agent_harness.md`.
- Tool nodes: `tool.mail` (IMAP/SMTP), `tool.http`, `tool.mcp` (Streamable HTTP client, no SDK), `tool.flow` and `tool.memory`, each with an approval policy (`never`, `write`, `always`).
- `input.state` and `output.state` nodes: key/value state between runs in `data/state/memory/`, shared with `tool.memory`.
- `avisar-facturas` template: daily invoice alert agent (mail + memory + Telegram).
- `transform.harness`: `output_schema` for structured results through a `submit_result` tool, validated with a built-in JSON Schema subset and sent back to the model when invalid.
- `transform.harness`: retries with backoff for rate limits, 5xx and dropped connections (`retries`), token usage in the output and in `data/state/usage.sqlite`, and `max_tokens`, `token_budget` and `daily_token_budget` limits.
- `input.imap`: `only_new` returns only the mail that arrived since the previous run (tracked by IMAP UID in the state store), and every email has a `bulk` flag from its mailing-list headers.
- `transform.classify` node and `tool.classifier`: a fast embeddings + nearest-examples classifier that decides the easy items and sends the rest to an agent, which teaches it back with `learn_label`.

- `input.subflows` node: runs other flows in parallel with a timeout and returns each result (status, data, error); sub-flows skip their `output.*` nodes by default, are limited to 3 levels with cycle detection, and are linked to the parent run in the history. Not available in the standalone export. See `doc/subflows.md`.
- `input.calendar` node: reads iCalendar (`.ics`) URLs, such as Google Calendar's secret address, with recurring event expansion; the URL is meant to be stored as a secret.
- External secret references (`op://`, `vault://`, `env://`, `file://`) with an in-memory TTL cache, `GET /api/secrets/info` and `POST /api/secrets/test`; `OP_*`, `VAULT_*`, `BAO_*` and `BWS_*` are hidden from shell commands (`DEDALO_ENV_ALLOW` re-exposes some).

- Internationalization (English/Spanish) of the UI, node catalog, templates and messages.
- Optional webhook token (`DEDALO_WEBHOOK_TOKEN`), body size limit (`DEDALO_MAX_BODY_MB`) and security headers with CSP.
- Encryption of secrets at rest, environment filtering and optional command isolation with bubblewrap.
- `Host` (`DEDALO_ALLOWED_HOSTS`) and `Origin` validation; CORS is removed.
- Elastic License 2.0, `NOTICE`, security policy and contribution guide.

### Changed

- `transform.coder` now runs on the shared `_react_loop`; its behaviour and output are unchanged.
- BREAKING: the default language is now English (UI, messages, docs). Set DEDALO_LANG=es to keep Spanish messages in scheduled runs and webhooks; the UI language is chosen in Settings.
- Webhooks run in a thread and no longer block the server.
- `/api/history/purge` requires `days` between 1 and 3650.
- `list_flows` uses a cache keyed by file date and size, 500 errors on save, import and export no longer expose internal details, and startup is ~100 ms faster (lazy imports).
- The scheduler runs flows in parallel (`DEDALO_MAX_CONCURRENT_FLOWS`, 2 by default).
- The history SQLite database is initialized only once per process, and that initialization is now thread-safe (concurrent first runs no longer fail with `database is locked`).
- The CI TruffleHog and Trivy actions are pinned by SHA.
