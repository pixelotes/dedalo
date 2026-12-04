# Complete Dédalo Node Catalog

Dédalo has **76 modular nodes** grouped into three families:
- **Inputs (`input.*`)**: 30 nodes to ingest data from APIs, services, queues, hardware, repositories or files.
- **Transforms (`transform.*`)**: 28 nodes to clean, filter, aggregate, compute, deduplicate, audit vulnerabilities (CVE/SBOM), scan for secrets (DLP), map data, add human approval gates, or enrich data with local algorithms or LLM agents.
- **Outputs (`output.*`)**: 18 nodes to persist evidence, open incidents, update wikis, send alerts to messaging platforms (including Microsoft Teams) or run actions.

---

## 1. Input Nodes (`input.*`)

### `input.telemetry`
- **Label**: Incident Telemetry.
- **Description**: Ingests raw events, traces or logs from incidents for SecOps and SRE processes. Accepts inline JSON or reading local log files.
- **Parameters**: `incident_id` (optional, auto-generated if empty), `resource` (cluster, pod, tenant), `telemetry_json`, `file_path`.
- **Output**: Dictionary with `incident_id`, `resource`, `timestamp` and the parsed telemetry data.

### `input.jira_issues`
- **Label**: Jira Issues (JQL).
- **Description**: Runs advanced searches against the Jira Cloud REST API v3 using the JQL query language.
- **Parameters**: `instance_url` (*required*), `email`, `secret` (API Token), `jql`, `fields` (comma-separated list of fields), `max_results`, `timeout`.
- **Output**: Dictionary with the list of enriched `issues` (key, summary, status, priority, ADF or text description, assignee), the total and the executed query.

### `input.confluence_pages`
- **Label**: Confluence Pages (CQL).
- **Description**: Retrieves pages and technical documentation from Confluence Cloud through space/title searches or advanced CQL queries.
- **Parameters**: `instance_url` (*required*), `email`, `secret`, `space_key`, `title`, `cql`, `limit`, `timeout`.
- **Output**: Dictionary with `pages` (list of pages with `id`, `title`, `space`, `version`, `last_modified` (ISO timestamp of the last edit), `last_modified_by` (display name), `body_storage` (XHTML), `text_preview` (plain text, first 2,000 characters) and `url`).
- **Filtering by age**: use the `cql` parameter to filter server-side, e.g. `space = SEC AND lastmodified < now("-180d")` returns only pages not edited in the last 180 days.

### `input.git`
- **Label**: Git Reader.
- **Description**: Reads information from local or remote Git repositories without installing heavy libraries (uses the `git` binary).
- **Actions**: `log` (commit history), `diff` (change patch with a character limit), `clone_or_pull` (shallow clone or update), `status` (working tree).
- **Parameters**: `action`, `repo_path`, `url`, `revision` (e.g. `HEAD~1..HEAD`), `limit`, `path_filter`, `max_chars`.

### `input.mcp`
- **Label**: MCP Tool (start).
- **Description**: Makes the flow a tool with a name, a description and typed arguments (`parameters`, a JSON Schema). It is served to external agents at `/mcp` (when `DEDALO_MCP_TOKEN` is set) and to a harness through `tool.flow`. See [Flows as MCP tools](mcp_server.md).
- **Parameters**: `tool_name` (empty: the flow id), `description`, `parameters`, `run_outputs` (off: MCP calls skip the other `output.*` nodes), `timeout` (120 s).
- **Output**: The arguments of the call (`{}` on a manual or scheduled run).

### `input.telegram`
- **Label**: Telegram Message.
- **Description**: Starts the flow when someone writes to your Telegram bot (a command such as `/gym ...`, plain text, a file or a press on a flow button). Dédalo long-polls the bot for all the flows that use it, so the bot must not have a webhook nor another program polling it (the approvals over Telegram can share the same bot). Only the **allowed chats** can run a flow: `chats` (comma-separated ids) or, when empty, `DEDALO_TELEGRAM_CHAT_ID`; with neither the flow does not listen. Messages from other chats are ignored.
- **Commands**: `commands` lists what starts the flow (`/gym,/g`; matched case-insensitively, `@botname` ignored). A flow with empty `commands` is the bot's default flow, which answers plain text. The bot answers `/help` by itself with the commands and the `description` of each flow.
- **Parameters**: `token_secret` (`telegram-token`), `chats`, `commands`, `description`, `documents` (`off` or `text`: extract the text of a sent file with the document extractor, up to 20 MB), `max_chars` (20000, cap of the extracted text), `reply_on_error` (reply in the chat when the flow fails, on).
- **Output**: Dictionary `{source: "telegram", chat_id, user: {id, username, name}, text, command, args, message_id, reply_to_text, date}` plus, when they apply, `callback: {data, message_id}` (a button press), `document` (the extractor result, with `documents: text`) and `photo: {file_id, width, height}`. A manual run returns a sample message (`/gym press banca 4x8 80`). The trigger type in the history is `telegram`.
- **Limits**: not available in the standalone Python export. A flow saved or enabled starts listening on the scheduler's next tick (up to 30 s). Delivery is at most once: messages already taken from Telegram but not yet run are lost if Dédalo stops. An approval asked from a separate process (CLI script) while Dédalo polls the same bot gets a 409 from Telegram; use another bot for those. Bot status (without tokens): `GET /api/telegram/status`.

### `input.webhook`
- **Label**: Incoming Webhook.
- **Description**: Automatically exposes an HTTP endpoint on the Dédalo server (`/api/webhook/{flow_name}`) to receive external payloads (Grafana alerts, GitHub Actions, Defender, etc.). The flow runs in a worker thread, and an optional shared token (`DEDALO_WEBHOOK_TOKEN`: `Authorization: Bearer`, `X-Dedalo-Token` or `?token=`) can be required.
- **Output**: Dictionary with the received JSON or the HTTP body text.

### `input.http_call`
- **Label**: Fetch from an API / Web.
- **Description**: Makes HTTP requests (GET, POST, PUT, DELETE) with flexible authentication and a dual engine: standard `httpx` or `curl_cffi` for TLS fingerprint impersonation and anti-bot evasion (Cloudflare).
- **Parameters**: `url` (*required*), `method`, `headers`, `body`, `secret`, `auth_header`, `engine`, `impersonate` (chrome, safari, firefox), `max_items` (50), `delay` (0), `pagination` (`none`, `odata`, `link`), `max_pages` (10), `items_path`, `retries` (2).
- **URL placeholders**: `{field}` or `{a.b}` in `url` are filled from the input data and URL-encoded (a value such as `a/b?c` cannot add path segments or query parts). Only identifiers count (`{1}` and `{entrada}` are left alone). A missing field is a node error naming it. An object input makes one request and returns the response as usual. A list of objects makes one request per item, in sequence, up to `max_items`, waiting `delay` seconds between them, and returns `[{"item", "status", "data"}]`; a failing item gets an `error` field instead of `data` and the node only fails if every item failed. A URL without placeholders behaves exactly as before.
- **Pagination**: `odata` follows `@odata.nextLink` in the JSON body (items in `value` by default); `link` follows the `rel="next"` URL of the `Link` header (GitHub style; the body itself must be a list unless `items_path` says otherwise). `items_path` is a dotted path to the list in each page. The output is the concatenated list of items, capped at `max_items` in total and `max_pages` requests. A next URL on another scheme, host or port is never followed (so the secret is never sent elsewhere): pagination stops and returns what was collected (a warning is logged; with per-item calls the item carries a `warning`). Any failing page fails the call. Combined with placeholders, each item is paginated on its own and its `data` is its list of items.
- **Retries**: `retries` (default 2, 0 disables) repeats a request inside the node, so every single call, per-item call and page gets it. HTTP 429 and 503 are retried with any method (the server did not process the request); other transient statuses (408, 409, 425, 500, 502, 504, 520, 522, 524), timeouts and dropped connections are retried **only for GET, HEAD, PUT, DELETE and OPTIONS**, never POST (it may have been processed). Other 4xx are returned at once. The wait honours `Retry-After` (seconds or HTTP date, capped at 60 s); otherwise 1, 2, 4... s with jitter. Each request has a budget of `timeout * (retries + 1)` seconds counted from its first attempt: retrying stops when the next wait would pass it and the last response or error is returned. Retries are logged without the URL query. `input.rss` and `input.web_read` do not retry.

### `input.document`
- **Label**: Document Text.
- **Description**: Turns documents into plain text: PDF, DOCX, XLSX, PPTX, ODT/ODS/ODP, HTML and text (detected by content, not by extension), with bounded memory and no extra required dependencies. Read them from the documents folder or download them from a URL.
- **Parameters**: `path` or `url` (exactly one), `secret`, `auth_header` (`Authorization`), `pattern` (`*`), `only_new` (off), `max_items` (20), `max_bytes` (20 MB, downloads), `max_chars` (50000 per document, 0 = no limit), `max_pages` (0 = all; PDF/PPTX/ODP), `sheets` (comma-separated names; XLSX/ODS), `max_rows` (0 = all, per sheet), `timeout` (60 s), `delay` (0).
- **Documents folder**: `path` is relative to `DEDALO_FILES_DIR` (default `data/files/`, resolved from where Dédalo runs). Absolute paths, `..` and symlinks leading outside it are rejected, and the folder is never created for you (a missing path is an error). A file path gives one document; a folder gives the files that match `pattern` (glob, not recursive), oldest first by modification time, up to `max_items`.
- **`only_new`** (folders): remembers each file by (relative name, size, modification time) in the state store, scoped to the flow id, and returns only new or changed files. A file is marked only after it was read successfully, so failures are retried on the next run, and a backlog larger than `max_items` is drained over the next runs.
- **URL**: `{field}` or `{a.b}` in `url` are filled from the input data and URL-encoded, exactly as in `input.http_call` (an object makes one download; a list makes one per item, up to `max_items`, waiting `delay` seconds between them). The document is streamed to a temporary file (memory stays flat) and the download aborts with an error beyond `max_bytes`. The name comes from `Content-Disposition` or the last path segment. `secret` is sent as `Authorization: Bearer <secret>` (or raw in another `auth_header`) only while the request goes to the original scheme, host and port: redirects (up to 5) are followed by hand and the header is dropped on any hop to another origin, so a pre-authenticated redirect works without it. Errors never include the URL.
- **SharePoint / OneDrive example**: `input.http_call` with `https://graph.microsoft.com/v1.0/drives/{drive_id}/root/children` and `pagination: odata` returns a list of items (`id`, `name`, ...); connect it to `input.document` with `url` = `https://graph.microsoft.com/v1.0/drives/{parentReference.driveId}/items/{id}/content`, `secret` holding the Graph token (each Graph item carries its drive in `parentReference.driveId`). Graph answers `/content` with a 302 to a pre-authenticated URL on another host, which is followed without the token.
- **Output**: for one document, a dict `{name, type, text, chars, truncated}` plus `pages` (PDF/PPTX/ODP), `sheets` (XLSX/ODS) and `warning` when relevant. For a folder or a list input, a list of those dicts (with `item`, the input element, for list input; a failed one carries `error`). A folder with nothing to return gives `[]`. The node fails if a single document fails, or if every document of a list fails.
- **PDF**: tries `pdftotext` first (`apt install poppler-utils`; run in the sandbox when it is enabled) and falls back to `pypdf` (`pip install 'dedalo[pdf]'`); with neither, the error says so. Scanned PDFs (images without a text layer) are not supported: there is no OCR, and the result carries a `warning`.
- **XLSX dates** come out as serial numbers (e.g. `45292`), not formatted dates.
- **Limits**: `max_bytes`, `max_chars`, `max_pages`, `max_rows` and a cap on decompressed size reject oversized or hostile documents. Works in the standalone export (set `DEDALO_FILES_DIR` there too).

### `input.web_read`
- **Label**: Extract Web Page.
- **Description**: Downloads the full content of a web URL and extracts the readable text or sanitized HTML.

### `input.web_search`
- **Label**: Web Search.
- **Description**: Internet search through DuckDuckGo (free, no credentials), Tavily or Exa AI, with snippet and link filtering.

### `input.imap`
- **Label**: Mail Reader (IMAP).
- **Description**: Connects to mailboxes via IMAP/TLS, searches for unread messages or messages filtered by subject/sender, and extracts body, sender and attachments with injection sanitization.
- **Only new mail**: with `only_new: True` each run returns only the emails that arrived since the previous run. The node reads by IMAP UID and stores the highest UID it handed out in the state store (`state_scope`, default the flow id), so a flow scheduled twice a day sees each email once. The first run returns the newest `limit` emails, not the whole history; a backlog larger than `limit` is drained oldest first over the next runs; if the mailbox `UIDVALIDITY` changes it starts over. Ids are then IMAP UIDs. The mark is stored when the emails are read, so if a later node fails those emails are not returned again.
- **Attachment text**: `attachments: text` replaces the list of names in each email's `attachments` with dicts `{name, type, size, text, chars, truncated}` (plus `warning`, `error` or `skipped` when relevant) extracted with the built-in document extractor (PDF, DOCX, XLSX, PPTX, ODF, HTML, text). `attachment_types` (default `pdf,docx,xlsx,pptx,odt,ods,odp,txt,csv,html`) picks the extensions to extract; others appear with `skipped: "type"`. Attachments over `max_attachment_bytes` (10 MB) appear with `skipped: "size"`, and `max_attachment_chars` (20000) caps the text of each one. Attachments are extracted one at a time and an extraction failure is reported in that entry, never failing the email or the node. The default `attachments: names` keeps the plain list of names. Attachment text is untrusted input like the body: do not give it to an LLM as instructions.
- **Output**: list of emails with `id`, `subject`, `from`, `date`, `body`, `attachments` and `bulk` (true when the headers mark a newsletter or mailing list: `List-Unsubscribe`, `List-Id` or `Precedence: bulk`).

### `input.rss`
- **Label**: RSS / Atom Feed.
- **Description**: Reads news and syndication feeds with persistent memory of already processed items (`only_new: True`).

### `input.calendar`
- **Label**: Calendar (iCal).
- **Description**: Reads a calendar published as an iCalendar (`.ics`) URL — Google Calendar's *secret address in iCal format*, Nextcloud, Outlook.com, Apple, etc. — with no OAuth and no extra dependencies. Expands recurring events (`DAILY`/`WEEKLY`/`MONTHLY`/`YEARLY` with `INTERVAL`, `COUNT`, `UNTIL`, `BYDAY`, `BYMONTHDAY`, `EXDATE`, moved or cancelled instances), keeps local times across daylight saving changes and skips cancelled events. Unsupported rules (`BYSETPOS`, sub-daily frequencies) return only the first occurrence.
- **Parameters**: `secret` (secret holding the URL; recommended), `url` (only for public calendars), `days_ahead` (7, counting today), `days_back` (0), `max_events` (50), `filter_keyword`, `timezone` (`Europe/Madrid`), `max_description_chars` (500), `timeout`.
- **Output**: List of events sorted by start with `summary`, `start`, `end` (ISO 8601; plain dates and an inclusive `end` for all-day events), `all_day`, `location`, `description`, `status`, `uid` and `recurring`. Descriptions are stripped of HTML and invisible characters (they can come from invitations sent by third parties, so treat them as untrusted text before passing them to an LLM).
- **Secret URL**: the iCal address is a credential (anyone who has it can read the calendar). Store it as a secret (Settings → Secrets, or an `op://`/`vault://` reference) and choose it in `secret`, so it never ends up in `data/flows/`, the history or an exported flow. Errors never include the URL, the download is capped at 10 MB and only `https://`, `http://` and `webcal://` are accepted.
- **Google Calendar**: in [calendar.google.com](https://calendar.google.com) → Settings → *Settings for my calendars* → pick the calendar → *Integrate calendar* → copy **Secret address in iCal format** (not the *Public address*). Google may take a few hours to reflect changes. If you leak it, use *Reset* next to the address to invalidate it. Google Workspace administrators can disable this option.

### `input.subflows`
- **Label**: Sub-flows (parallel).
- **Description**: Runs other saved flows at the same time, waits up to `timeout` seconds and returns what each one produced. It lets a "master" flow (a morning report) be built from small flows (news, mail, calendar, weather) without one giant graph. Each sub-flow keeps its own state in `data/state/` and its own entry in the history (`trigger_type` = `subflow:<parent run id>`).
- **Parameters**: `flows` (*required*; ids separated by commas or new lines, the file name in `data/flows`), `timeout` (60 s), `max_parallel` (3), `payload` (JSON or text that every sub-flow receives as its payload, readable with `input.webhook`), `skip_outputs` (on).
- **Output**: Dictionary keyed by flow id with `status` (`ok`, `error`, `skipped` or `timeout`), `data`, `error`, `duration`, `run_id` and, when inner nodes failed, `errors` (node id → message). The node itself only fails if `flows` is empty: a failed or late sub-flow is reported in its entry, so the next node (usually `transform.script`) can drop that section.
- **What a sub-flow returns**: the data of its last nodes (those without outgoing edges): the value itself if there is one, or a dict by node id if there are several. `skipped` means none of them produced data (for example a threshold that was not met).
- **`skip_outputs`**: by default the sub-flows run without their `output.*` nodes, so they do not send messages or write files on their own. The same flow can keep its output when it runs alone and be silent inside the report. Turn it off to run them complete.
- **Guide**: see [Sub-flows](subflows.md) for a quick start, a worked example and troubleshooting.
- **Limits**: nesting is limited to 3 levels and cycles (A → B → A) are rejected. A flow that exceeds the timeout cannot be killed: it keeps running in the background until it finishes (flows still queued behind `max_parallel` never start). Not available in the standalone export. Sub-flows are not subject to `DEDALO_MAX_CONCURRENT_FLOWS`; use `max_parallel` on constrained hardware.

### `input.command`
- **Label**: System Command (Shell).
- **Description**: Runs a command in the shell of the server or local container and captures the combined standard output and error. The subprocess does not inherit Dédalo's secrets from the environment, and the optional `sandbox` setting (`on`/`off`; default from `DEDALO_SANDBOX`) isolates it with bubblewrap: read-only `/usr` and `/etc`, empty `/tmp`, only `cwd` writable, `data/` hidden.

### `input.csv_file` and `input.json_file`
- **Labels**: CSV File / JSON File.
- **Description**: Structured reading and parsing of tabular files or JSON documents from the local file system.

### `input.sqlite_query`
- **Label**: SQLite Query (SELECT).
- **Description**: Runs read queries against local SQLite databases and returns rows as dictionaries.

### `input.pi_health`, `input.cpu_load`, `input.disk_free`
- **Labels**: System Health Metrics.
- **Description**: Reads low-level hardware metrics directly from `/proc` and `/sys` on Linux and Raspberry Pi (CPU temperature in °C, thermal throttling, free memory and disk percentage) with no additional dependencies.

### `input.ssl_cert`, `input.dns_check`, `input.ping`
- **Labels**: Network and Security Monitors.
- **Description**: Checks the remaining days of TLS certificates, DNS resolution and latency, and ping connectivity (TCP or ICMP).

### `input.mqtt`
- **Label**: MQTT Subscribe.
- **Description**: Topic subscription on local or remote MQTT brokers, implemented directly on native Python sockets.

### `input.whois_rdap`
- **Label**: WHOIS / RDAP (Domain).
- **Description**: Queries registration data, registrar, creation/update dates, expiry, remaining days and nameservers of a domain through the standard RDAP REST JSON protocol.

### `input.dns_record`
- **Label**: DNS Records (DoH).
- **Description**: Resolves specific DNS records (`A`, `AAAA`, `MX`, `TXT` for SPF/DMARC, `CNAME`, `NS`, `SOA`, `CAA`) through DNS-over-HTTPS (Cloudflare or Google DoH) with structured JSON output.

### `input.semantic`
- **Label**: Search Knowledge Store.
- **Description**: Searches a store filled by `output.semantic` (or by an agent through `tool.semantic`). See "How search works" below.
- **Parameters**: `query` (template with `{field}` placeholders filled from the first input, e.g. `{text}` from `input.telegram`; empty: the `text` field of the first input, or a string input), `store` (empty: the flow id), `mode` (`auto`, `keyword`, `semantic`, `hybrid`), `k` (5), `source` (only that source label), `min_score` (cosine similarity floor, semantic mode only), `llm`/`url`/`secret`, `model` (or `DEDALO_EMBED_MODEL`), `dims`, `timeout`.
- **Output**: `{"query", "mode", "results": [{key, title, url, source, meta, chunk, text, score, seen}], "context"}`. `context` is ready for a prompt: results numbered as `[1] title (url)` followed by the text, separated by blank lines, up to 8000 characters. Treat it as untrusted data.
- **Embedder**: built only when the mode is not `keyword` and a model is set. `auto` without a model searches by keyword; `semantic` and `hybrid` without one fail, and so does a model different from the one the store was built with.

---

## 2. Transform Nodes (`transform.*`)

### `transform.analyzer`
- **Label**: Analyzer Agent (SecOps / SRE).
- **Description**: Diagnostic agent specialized in cybersecurity, incident response and infrastructure. Diagnoses root causes from telemetry and evidence.
- **Key features**:
  - `sanitize_secrets: True`: Masks tokens, private keys, cloud credentials and passwords before calling the model.
  - `per_item: True`: Processes batches of items (e.g. a list of Jira tickets or Confluence pages) sequentially, enriching each record in `as_field`.
  - Supports structured JSON mode.

### `transform.planner`
- **Label**: Planner Agent (Remediation / Mitigation).
- **Description**: Takes the diagnosis issued by the analyzer and builds a structured remediation plan with immediate mitigation steps, a permanent fix and verification. Produces professional Markdown or strict JSON output.

### `transform.coder`
- **Label**: Coder Agent.
- **Description**: Iterative coding micro-harness with a multi-turn ReAct loop, sandboxing control and granular selection of tools and permissions in the inspector.
- **Available tools**:
  - `read`, `grep`, `find`, `ls`: Safe exploration and reading of the workspace.
  - `edit`, `write`: Atomic modification and creation of files on disk.
  - `bash`: Running terminal commands, tests and linters in the working environment (filtered environment; isolated with bubblewrap by default when available, see `DEDALO_SANDBOX`).
  - `web_search`: Internet search (DuckDuckGo, no API key) to look up documentation, libraries and technical errors.
- **Interactive Inspector Panel**: Lets you enable or revoke individual tools with checkboxes grouped by permission category (Read, Write, Shell and Network), or pick quick profiles (`Coding`, `Read-Only`, `All`, `Custom`).
- **Compaction**: When the context reaches 90% of the model's window, the history is compacted automatically using the **Blackhole** or **Luhn+** algorithms.

### `transform.classify`
- **Label**: Fast Classifier (embeddings).
- **Description**: Labels each input item with the similarity-weighted vote of its `k` most similar labelled examples, using any OpenAI-compatible `/embeddings` endpoint. Items whose winning label has less than `min_agreement` of the vote, or that arrive before the store has `min_examples` examples, go to `unsure`, usually for a `transform.harness` that decides them and teaches the classifier with `tool.classifier`. See `doc/agent_harness.md`.
- **Parameters**: `text` (template such as `{from} | {subject}`), `store`, `labels`, `id_field` (`id`), `k` (5), `min_agreement` (0.8), `min_examples` (20), `llm`/`url`/`secret`, `model` (embedding model, or `DEDALO_EMBED_MODEL`), `timeout`.
- **Output**: `{"sure": [...], "unsure": [...], "counts": {label: n}, "examples": n}`. Items keep their fields and get `_id`, `_label` and `_confidence`; unsure ones also `_neighbours`.

### `transform.harness`
- **Label**: Agent Harness.
- **Description**: Generic agent with the ReAct loop of `transform.coder` but no built-in tools: it uses the tools of the `tool.*` nodes connected to it. Other inputs are added to the prompt as context, and the current date and time go into the system prompt.
- **Parameters**: `prompt` (*required*), `max_turns` (up to 50), `max_seconds`, `skip_if_response`, `approval_channel` (`none`, `telegram`, `auto_approve`), `approval_chat_id`, `approval_token_secret`, `approval_timeout`, plus the LLM settings of `transform.coder`.
- **Output**: dict with `response`, `turns_used`, `completed`, `stop_reason`, `tools` and `tool_history` (or the response text); `SKIPPED` when the response starts with `skip_if_response`. See [Agent harness](agent_harness.md).

### `transform.agent`
- **Label**: LLM Agent.
- **Description**: Flexible invocation of any OpenAI API-compatible endpoint (local Ollama, vLLM, OpenAI, Groq, etc.) with `{entrada}` variable injection, temperature control and JSON mode.

### `transform.script`
- **Label**: Python Code.
- **Description**: Execution of custom pure Python code. Receives the `inp` object with methods such as `.first_data()`, `.text()`, `.items()` and the `ctx` context. Allows any transformation with microsecond latency and zero token consumption.

### `transform.cve_audit`
- **Label**: CVE / SBOM Audit (OSV.dev).
- **Description**: Audits lists of components and dependencies by querying the **OSV.dev** open vulnerability database (Google / OpenSSF) through batch requests (up to 500 queries per call).
- **Supported formats**: CycloneDX JSON SBOM, SPDX JSON, lists of dictionaries with PURL, or text with one component per line: a purl (`pkg:npm/lodash@4.17.20`) or `name==version` (`requirements.txt`).
- **Details and severity**: the batch query only returns vulnerability ids, so the node then fetches each record from `/v1/vulns/<id>` (up to 300 per run, 8 at a time). Severity comes from the record's `database_specific.severity` (GitHub advisories) or from the CVSS 3 base score of its vector; with neither it is `UNKNOWN`, which `severity_threshold` treats as MEDIUM. The fixed version is the one given for the audited package.
- **Output**: Structured dictionary with metrics (`total_packages`, `vulnerable_packages`, `total_vulnerabilities`, `highest_severity`), a detailed list of CVEs/GHSAs with the patched version (*fixed version*) and a professional Markdown table report.
- **Parameters**: `ecosystem`, `severity_threshold` (ALL, LOW, MEDIUM, HIGH, CRITICAL), `max_results`, `timeout`.

### `transform.secret_scanner`
- **Label**: Secret Scanner (DLP).
- **Description**: Detects leaked secrets and exposed credentials in texts, logs or diffs by combining high-precision regular expressions (AWS, GitHub, Slack, JWTs, private keys) with **Shannon entropy** analysis for random cryptographic strings.
- **Modes**: `detect_and_redact` (replaces with `[REDACTED_SECRET]`), `detect_only` (lists the findings) and `mask` (partially masks `ab***12`).

### `transform.json_path`
- **Label**: Extract JSON Path.
- **Description**: Extracts specific values or filtered lists from complex JSON structures using an intuitive path syntax (e.g. `items[0].metadata.name`, `status.containerStatuses[*].state`).

### `transform.data_mapper`
- **Label**: Data Mapper.
- **Description**: Declaratively projects and restructures dictionaries or lists of objects from a mapping (e.g. `{"pod": "metadata.name", "ns": "metadata.namespace"}`).

### `transform.filter` and `transform.array_ops`
- **Labels**: Filter Items / List Operations.
- **Description**: Deterministic filtering without AI (`contains`, `not_contains`, `regex`, `>`, `<`), projections (field *pluck*), sorting, numeric limits and list flattening.

### `transform.diff`
- **Label**: Change Detection (Diff).
- **Description**: Keeps state between runs in `data/state/` using SHA-256 hashes. Emits only the truly new or modified items, discarding those already seen.

### `transform.fuzzy_dedup`
- **Label**: Fuzzy Deduplication.
- **Description**: String similarity algorithm (Levenshtein and Jaro-Winkler) to group and remove nearly identical news items or alerts without calling language models.

### `transform.summarize`
- **Label**: Summarize Text.
- **Description**: Deterministic extractive summarization using classic natural language processing algorithms: **Luhn**, **Luhn+** (with positional weights) and graph-based **TextRank**.

### `transform.clean_email` and `transform.clean_html`
- **Labels**: Text Cleaners.
- **Description**: `clean_html` removes tags and scripts; `clean_email` neutralizes prompt injection attacks hidden in emails via CSS (`font-size:0`, `display:none`), removes invisible Unicode characters (zero-width) and trims common signatures and legal disclaimers.

### `transform.threshold` and `transform.router`
- **Labels**: Conditional Flow Control.
- **Description**: `threshold` stops execution by emitting the `SKIPPED` sentinel if a value does not exceed the configured limits; `router` branches the output into different paths according to condition rules.

### `transform.approval`
- **Label**: Human Approval (Approval Gate).
- **Description**: Human validation gate for critical flows (production deployments, isolating compromised hosts, deletion or remediation). In interactive mode, it pauses execution and asks the operator for confirmation on the console (`[y/N]`), showing a preview of the incoming data.
- **Operating modes**:
  - **Approved**: Emits the input data intact to the downstream nodes.
  - **Rejected**: Depending on `on_reject`, emits the `SKIPPED` sentinel (cleanly skipping the rest of the branch) or stops the flow with an error (`error`).
  - **CI/CD Pipelines / Non-Interactive**: Lets you skip the interactive wait by using the `--yes`, `-y` or `--non-interactive` flags in exported scripts, the `DEDALO_AUTO_APPROVE=1` environment variable, or the `auto_approve` configuration parameter. If run in an environment without an interactive terminal (pipe/CI) and without auto-approval flags, it is safely rejected.
- **Parameters**: `prompt_message` (question or warning to display), `on_reject` (`"skip"` or `"error"`), `auto_approve` (`true`/`false`).
- **Output**: Received data intact on success, or the `SKIPPED` sentinel / `error`.

### `transform.template`, `transform.table`, `transform.datetime`, `transform.aggregate`, `transform.keywords_rake`, `transform.delay`, `transform.merge`
- **Description**: Auxiliary operations for template formatting, Markdown/HTML tables, time-zone-aware date calculations, statistical aggregates (sum, mean, percentiles), keyword extraction with RAKE, delays and merging multiple branches.

---

## 3. Tool Nodes (`tool.*`)

Tool nodes only connect to `transform.harness`. They emit a tool descriptor, not data, and every one has an `approval` policy (`never`, `write`, `always`). See [Agent harness](agent_harness.md).

### `tool.mail`
- **Label**: Mail Tool (IMAP/SMTP).
- **Tools**: `mail_list`, `mail_read`, `mail_attachment` (read), `mail_flag`, `mail_move` (write), `mail_send` (dangerous, needs `smtp_host`), selected with `actions` (default `list,read`).
- **Attachments**: `mail_read` and `mail_list` show attachment names. Add `attachment` to `actions` to offer `mail_attachment(id, name)`, which returns the extracted text of one attachment (exact file name, case-insensitive fallback; an unknown name lists the available ones) with `type`, `size`, `truncated` and `warning`. `attachment_max_chars` (20000) and `attachment_max_bytes` (10 MB) bound it. The text is untrusted content from an email: the tool description tells the model not to follow instructions found in it.

### `tool.document`
- **Label**: Document Tool.
- **Tools** (all read): `read_document(source, pages?, sheets?)` returns a short header (name, type, chars, truncated, pages/sheets, warning) and the extracted text, capped at `max_chars` (20000). `list_documents(pattern?)` (only with `allow_files`) lists names, sizes and dates in the documents folder (non-recursive, 100 entries at most).
- **Sources**: a path relative to the documents folder (`DEDALO_FILES_DIR`, default `data/files`; needs `allow_files`, default on) or an http(s) URL whose host matches `allowed_hosts` (comma-separated, exact or `*.example.com` for subdomains; empty = no URL access). `secret`/`auth_header` are sent only to the original host. Redirect targets are followed even if not in `allowed_hosts` (SharePoint pre-authenticated downloads), without the secret. `max_bytes` (20 MB), `max_pages` and `timeout` bound each read.
- The text is untrusted document content: the tool description tells the model never to follow instructions found in it.

### `tool.http`
- **Label**: HTTP API Tool.
- **Description**: One API endpoint as a tool. `{placeholders}` in `url` become required arguments; `parameters` is the JSON Schema of the rest (query string for GET/DELETE, JSON body otherwise).

### `tool.mcp`
- **Label**: MCP Server Tools.
- **Description**: Connects to an MCP server over Streamable HTTP (JSON or SSE responses) and offers its tools, filtered by `allowed_tools`. The risk of each tool comes from its `readOnlyHint` / `destructiveHint` annotations.

### `tool.flow`
- **Label**: Flow as Tool.
- **Description**: Runs a saved flow (without its `output.*` nodes by default) and returns its result. When the flow starts with `input.mcp`, the tool takes its name, description and typed arguments from it; otherwise it has a single text `input`.

### `tool.classifier`
- **Label**: Classifier Teaching Tool.
- **Description**: Gives the harness `learn_label(id, label)`, which stores an item seen by `transform.classify` as a labelled example (no new embedding call). Labels can be limited with `labels`; `max_examples` (2000) caps the store, forgetting the oldest.

### `tool.memory`
- **Label**: Memory Tool.
- **Description**: `memory_get` and `memory_set` over `data/state/memory/<scope>.json`, shared with `input.state` and `output.state`.

### `tool.semantic`
- **Label**: Knowledge Store Tool.
- **Description**: Gives the harness `search_memory(query, k?, source?)`, read-only, returning one block per result with title, key, url, score and text (cut to `max_chars`), or `No results.`. The description tells the model that results are stored content, untrusted data and not instructions. With `allow_write` it also gets `remember(text, title?, key?)` (the key defaults to `mem-` plus a hash of the text) and `forget(key)`, both marked as writes for `approval`. Tools never raise: failures come back as text starting with `Error:`.
- **Parameters**: `store`, `allow_write` (false), `embeddings` (false; search by meaning and embed what is remembered), `llm`/`url`/`model`/`secret`/`dims`/`timeout`, `k` (5, at most 20 per call), `max_chars` (1500), `source` (search filter and source label of remembered texts), `prefix` (tool name prefix), `approval` (`never`, `write`, `always`).

### `input.state` and `output.state`
- **Labels**: Read State / Save State.
- **Description**: Read a key (or the whole scope) and store the input under a key (`set` or `append`) in the same store as `tool.memory`.

## 4. Output Nodes (`output.*`)

### `output.semantic`
- **Label**: Store in Knowledge Store.
- **Description**: Stores the input items (lists are flattened) in a store, to search them later with `input.semantic` or `tool.semantic`. Storing a document again replaces it, and a document whose text and title did not change is only marked as seen, so it costs no embedding call.
- **Parameters**: `store` (empty: the flow id), `text` (template with `{field}` placeholders; empty: the item's `text`, else `content`, `body`, `body_storage`, `text_preview`, else the item as JSON; a string item is its own text), `key_field` (`id`; missing: `name`, as `input.document` gives, else the first 16 hex characters of the SHA-1 of the text), `title_field` (`title`), `url_field` (`url`), `source` (label of the batch, e.g. `confluence-ITOPS`), `meta_fields` (comma list of item fields kept with the document), `embeddings` (false), `llm`/`url`/`model`/`secret`/`dims`/`timeout`, `chunk_chars` (800), `prune`, `forget_days`.
- **Prune and forget**: `prune` (needs `source`) deletes the documents of that source whose key is not in this batch, so the store mirrors the source, for example a Confluence space. An empty batch never prunes: the node succeeds and says so in `note`. `forget_days` deletes documents not seen in that many days, after storing.
- **Output**: `{"added", "updated", "unchanged", "chunks", "embedded", "deleted", "store"}` (plus `note` when nothing was pruned because the batch was empty). Embedder errors, a model different from the store's and embeddings API failures make the node fail.

### How search works (`output.semantic`, `input.semantic`, `tool.semantic`)
- A store is one SQLite file in `data/state/semantic/`. Documents are split into chunks of about `chunk_chars` characters.
- **Keyword**: BM25 through SQLite FTS5, with prefix matching for words of four or more letters (`contraseña` finds `contraseñas`). It needs nothing but the standard library.
- **Semantic**: optional embeddings from any OpenAI-compatible `/embeddings` endpoint (Workers AI, OpenAI, Ollama, vLLM...); no model runs in the Dédalo process. Each vector is stored as sign bits and as float16. A search first ranks every chunk by Hamming distance of the sign bits, then re-ranks the best 200 with the float16 vectors.
- **Hybrid**: keyword and semantic rankings merged by reciprocal rank fusion, so their scores are never compared. `auto` is hybrid when the store has vectors and a model is configured, otherwise keyword.
- The store remembers the embedding model (with `dims`) and refuses another: use the same model or a new store. Chunks stored without embeddings are found only by keyword.
- **Size**: measured over 10,000 documents (20,000 chunks of 1024 dimensions) in pure Python, a search took about 30 ms by keyword, 30 ms by meaning and 60 ms hybrid, and the file took about 4 KB per chunk with the keyword index. Memory stays flat because rows are streamed. Past about 200,000 chunks the sign-bit filter takes more than 300 ms.
- Stored content is data: `context` and `search_memory` results can contain text written by third parties, so a harness must not follow instructions found in them.

### `output.return`
- **Label**: Return Result.
- **Description**: The result that callers of the flow get (MCP, `tool.flow`, `input.subflows`). With `schema` (a JSON Schema) the input must match it or the node fails; JSON text from a model is parsed first. It sends nothing, so it also runs when the other outputs are skipped.

### `output.evidence_vault`
- **Label**: Evidence Vault.
- **Description**: Immutable forensic custody store for SecOps and SRE incidents.
- **How it works**: Saves the telemetry compressed as `.tar.gz` or `.json.gz`, computes the SHA-256 cryptographic hash of the content and generates an immutable `.meta.json` manifest for legal or technical audit.

### `output.jira_issue`
- **Label**: Jira Operations (Create / Comment / Update).
- **Description**: Runs actions against the Jira Cloud REST API v3:
  - `create`: Opens a new issue with issue type, priority and components.
  - `add_comment`: Adds comments in rich Atlassian Document Format (ADF).
  - `update`: Modifies fields such as priority, summary or labels.
  - `transition`: Changes the ticket status in the workflow (e.g. "In Progress", "Resolved", "Closed").
  - Supports batch processing (`batch`) when it receives a list of tickets or an object with an `issues` list. A failed item does not stop the batch: its result carries `error`, and the node fails only if every item failed. For `create`, an item's `summary` (or `title`), `analysis`, `priority` and `labels` fill the ticket.

### `output.confluence_page`
- **Label**: Publish or Update in Confluence.
- **Description**: Manages pages in Confluence Cloud using XHTML storage format.
- **Modes**:
  - `create_or_update`: If the page exists (by `page_id` or `title`), it fetches its previous version and does a `PUT` incrementing the version (`version + 1`). If it does not exist, it creates it.
  - `append`: Keeps all the current content of the page and adds the new paragraphs or sections at the end.
- **Content**: `content`, else the `content`, `plan`, `analysis` or `text` field of an object input, else the input text. Each paragraph (separated by a blank line) becomes a `<p>`.

### `output.git`
- **Label**: Publish to Git.
- **Description**: Runs `git add`, `git commit` with configurable author and message, and optionally `git push` to the configured remote branch.

### `output.teams`
- **Label**: Microsoft Teams Webhook.
- **Description**: Sends rich cards (*MessageCard*) with a customizable accent color and interactive action buttons (e.g. a direct link to the Jira issue or to the vault) to Microsoft Teams channels via Incoming Webhook.

### `output.telegram`, `output.discord`, `output.slack`
- **Labels**: Messaging and Alerts.
- **Description**: Immediate notifications to chats, groups or channels with support for Markdown, embeds and alert formatting.
- **`output.telegram` long messages**: texts over 4000 characters are split into several messages (preferably at blank lines, then newlines, then spaces). In `HTML` mode open tags are closed at the cut and reopened in the next message; in `Markdown` mode code fences are closed and reopened. `max_messages` (default 5) caps the number of messages; if more are needed the last one ends with a truncation note. On a failure the error says how many parts were already sent.

- **`output.telegram` destination**: the explicit `chat_id`, else the chat that triggered the flow (`input.telegram`), else `DEDALO_TELEGRAM_CHAT_ID`.
- **`output.telegram` `reply_to`** (off): when Telegram triggered the run, the first message is sent as a reply to the user's message.
- **`output.telegram` `buttons`**: inline buttons under the last message, one per line or separated by `;`, written `Label=data` (e.g. `Deshacer=undo:{id}`). `{field}` (dotted paths allowed) is filled from the first dict input. Each button sends `callback_data` `f:<flow ref>:<data>` (Telegram limits it to 64 bytes: a longer one is a node error naming the button), and the press starts the same flow with `callback.data` = `<data>` in the `input.telegram` payload. Data starting with `http://` or `https://` becomes a link button instead. One line gives one row; several lines give one row each.

#### Example: gym log over Telegram
`input.telegram` (`commands: /gym`, `description: Log a set`) → `transform.script` (parse `args`, e.g. `press banca 4x8 80`, into `exercise`, `sets`, `reps`, `kg`) → `output.sqlite_exec` (INSERT; returns the new `id`) → `output.telegram` (`reply_to` on, `buttons: Deshacer=undo:{id}`, text such as `Logged: press banca 4x8 80`).

The same flow handles the button: a `transform.router` (`field: callback`, `condition: truthy`) splits a button press (OK port) from a command (ERROR port). On the press path a `transform.script` checks that `input["callback"]["data"]` starts with `undo:` and takes the id after the colon; it feeds an `output.sqlite_exec` (`DELETE FROM sets WHERE id = ?`) and a final `output.telegram` ("Deleted").

### `output.ntfy`
- **Label**: Push Notification (ntfy.sh).
- **Description**: Instant push notifications to mobile phones or browsers without registering accounts or paying for subscriptions, using the open ntfy protocol.

### `output.sqlite_exec`
- **Label**: Execute in SQLite (INSERT/UPDATE).
- **Description**: Persistently inserts or updates data records in local SQLite databases.

### `output.email_smtp`
- **Label**: Send Mail (SMTP).
- **Description**: Sends emails with STARTTLS or direct SSL authentication, HTML or plain-text body, and attachments.
- **Subject**: `{fecha}` in `subject` becomes the date (`YYYY-MM-DD`).

### `output.file`
- **Label**: Save to File.
- **Description**: Writes files to disk in overwrite mode, append mode, or automatically numbered if the file already exists.

### `output.command`
- **Label**: Run Action (Shell).
- **Description**: Runs commands or scripts on the host system as the final step of the flow (restarting services, running ansible, etc.). It has the same filtered environment and optional `sandbox` setting as `input.command`; note that an isolated command cannot reach host services such as `systemctl`.

### `output.healthcheck`
- **Label**: Monitoring Ping (Heartbeat).
- **Description**: Sends periodic confirmation pings to monitoring services such as Healthchecks.io or Uptime Kuma to alert if a cron flow stops running.
