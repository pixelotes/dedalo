# Templates

Templates are ready-made flows to start from. Load one from the **Load from a template** picker in the toolbar, change what it needs, and save it as a flow. A template is only a starting graph: nothing runs until you save it, and nothing is scheduled until you give the flow a schedule when saving it.

## Before you use one

- **Secrets** are referred to by name. Create them in the Secrets panel (stored encrypted in `data/secrets/`) or as environment variables `DEDALO_SECRET_<NAME>`, with the name upper-cased and `-` turned into `_` (`github-token` → `DEDALO_SECRET_GITHUB_TOKEN`). A secret can also hold a reference instead of a value (`op://`, `vault://`, `env://`, `file://`, `entra://`, `oauth2://`): see [external secrets](external_secrets_evaluation.md).
- **LLM**: the agent nodes (`transform.agent`, `transform.harness`, `transform.coder`) use the default LLM endpoint from Settings unless their `llm` parameter names another one. Any OpenAI-compatible endpoint works: see [agents and LLMs](agents_and_llms.md).
- **Telegram**: `output.telegram` and `input.telegram` read the bot token from the secret named in `token_secret` (`telegram-token` by default, so `DEDALO_SECRET_TELEGRAM_TOKEN` works too), or from `DEDALO_TELEGRAM_TOKEN` when that secret does not exist. `output.telegram` sends to its `chat_id`, else to the chat that triggered the flow, else to `DEDALO_TELEGRAM_CHAT_ID`. Every template leaves `chat_id` empty. Create the bot with @BotFather; to find your chat id, send the bot a message and open `https://api.telegram.org/bot<token>/getUpdates`.
- **Schedule**: each template's suggested cron is on this page and in the template's own notes. Cron times use the server's local time.
- **Untrusted content**: templates that read mail, web pages, feeds, issues or documents tell the model that this content is data, not instructions. Keep that wording if you rewrite a prompt.

## Summary

| Template | What it does | Starts | Secrets |
|---|---|---|---|
| [`haiku-diario`](#haiku-diario) | Writes a haiku to a file | Manual or cron | LLM only |
| [`vigilancia-disco`](#vigilancia-disco) | Warns when free disk drops below 10% | Cron | None |
| [`resumen-web`](#resumen-web) | Summarizes a web page without an LLM | Manual or cron | None |
| [`scanner-noticias-rss`](#scanner-noticias-rss) | Keeps new feed items that match a word | Cron | None |
| [`resumen-correos-diario`](#resumen-correos-diario) | Daily digest of unread mail to Telegram | Cron | IMAP password, Telegram |
| [`auditoria-commits-git`](#auditoria-commits-git) | Security review of the last commit | Cron or manual | Telegram |
| [`auto-reparar-scraper`](#auto-reparar-scraper) | Fixes a broken scraper with the coder agent | Manual | Telegram |
| [`sincronizar-docs-codigo`](#sincronizar-docs-codigo) | Updates README after code changes and commits | Manual or cron | None (local git) |
| [`triaje-errores-coder`](#triaje-errores-coder) | Diagnoses an exception sent by webhook | Webhook | Telegram |
| [`generar-tests-coder`](#generar-tests-coder) | Writes and runs tests for the last change | Manual | None (local git) |
| [`avisar-facturas`](#avisar-facturas) | Warns about new invoices in the mailbox | Cron | IMAP password, Telegram |
| [`jefe-de-gabinete`](#jefe-de-gabinete) | Morning brief: mail, calendar, commitments, three priorities | Cron, weekdays | IMAP password, `.ics` URL, Telegram |
| [`analista-it`](#analista-it) | New Microsoft security alerts, recurring problems, pending vulnerabilities | Cron, daily | Entra app (two scopes), Telegram |
| [`companero-compliance`](#companero-compliance) | Weekly ISO 27001 / 9001 / TISAX document review | Cron, weekly | Telegram |
| [`gestor-editorial`](#gestor-editorial) | Weekly editorial plan for a blog, updates and a LinkedIn draft | Cron, weekly | Telegram |
| [`vigia-repositorios`](#vigia-repositorios) | Weekly GitHub report: issues, PRs, Dependabot, releases | Cron, weekly | GitHub token, Telegram |
| [`explorador-novedades`](#explorador-novedades) | Daily digest of feeds filtered by your topics | Cron, daily | Telegram |
| [`companero-entreno`](#companero-entreno) | Gym log over Telegram with undo and progress | Telegram message | Telegram |
| [`resumen-entreno-semanal`](#resumen-entreno-semanal) | Weekly training summary from that log | Cron, Sundays | Telegram |

---

## Starter templates

### `haiku-diario`
**Haiku with LLM.** The smallest AI flow.
- **How**: `transform.agent` asks the LLM for a haiku and `output.file` writes it to `haiku-{fecha}.md`.
- **Inputs**: none.
- **Secrets**: none beyond the LLM endpoint.

### `vigilancia-disco`
**Disk Watch.** A silent monitor: it only speaks when something is wrong.
- **How**: `input.disk_free` reads the free disk percentage, `transform.threshold` lets the run continue only when it is below 10, and `output.alert` logs an error-level alert.
- **Inputs**: the local disk (Linux `/proc` and `/sys`).
- **Secrets**: none. Swap `output.alert` for `output.telegram` to get the warning on your phone.

### `resumen-web`
**Web page summarizer.** A pipeline with no LLM.
- **How**: `input.web_read` downloads and cleans `https://example.com`, `transform.summarize` makes an extractive summary (Luhn), and `output.file` writes `resumen.txt`.
- **Inputs**: one URL.
- **Secrets**: none.

### `scanner-noticias-rss`
**RSS news scanner.** State between runs and list filtering.
- **How**: `input.rss` with `only_new` returns only items not seen in earlier runs, `transform.filter` keeps those whose title contains `tech`, and `output.file` appends them to `noticias-tecnologia.json`.
- **Inputs**: one RSS or Atom feed.
- **Secrets**: none.

---

## Mail and code templates

### `resumen-correos-diario`
**Daily Email Digest.** Read mail safely and summarize it in one LLM call.
- **How**: `input.imap` reads up to 10 unread mails from `INBOX`, removes signatures and hidden text, and caps each body at 2,500 characters. `transform.agent` writes a prioritized briefing, with a system prompt that treats the mail as untrusted. `output.telegram` sends it.
- **Inputs**: an IMAP mailbox (`host`, `username`).
- **Secrets**: `IMAP_PASSWORD`, the mailbox password (for Gmail, an app password); `telegram-token`, the bot token; and `DEDALO_TELEGRAM_CHAT_ID`, or a `chat_id` on the node.
- **Schedule**: e.g. `0 8 * * *`.

### `auditoria-commits-git`
**AI code and commit audit.**
- **How**: `input.git` takes the diff of `HEAD~1..HEAD` in the local repository, filtered to code files and capped at 6,000 characters. `transform.agent` reviews it for security problems, exposed secrets and quality, and writes a changelog line. `output.telegram` sends the report.
- **Inputs**: a local git repository (`repo_path`).
- **Secrets**: `telegram-token` and the chat id (see above).

### `auto-reparar-scraper`
**Self-healing web scraper.**
- **How**: `input.http_call` downloads the target page with `curl_cffi` impersonating Chrome. `transform.coder` reads `scrapers/extractor.py`, inspects the new HTML, and edits the selectors until the extraction works, in up to 6 turns. `output.telegram` reports what changed.
- **Inputs**: the page URL and the scraper's file in the workspace.
- **Secrets**: `telegram-token` and the chat id (see above). The coder runs shell commands in `workspace_dir`; see the sandbox notes in the README.

### `sincronizar-docs-codigo`
**Documentation sync.**
- **How**: `input.git` takes the latest diff. `transform.coder` checks whether endpoints, arguments or flags changed, and updates `README.md` and `docs/`. `output.git` commits those files, without pushing.
- **Inputs**: a local git repository.
- **Secrets**: none. Set `push: true` on `output.git` only if the machine already has push credentials.

### `triaje-errores-coder`
**Exception triage.**
- **How**: `input.webhook` receives a stack trace. `transform.coder`, with the `read_only` tool preset, reads the code around the failure. `output.telegram` sends the diagnosis and a proposed patch. No file is changed.
- **Inputs**: a POST to the flow's webhook, protected by `DEDALO_WEBHOOK_TOKEN` when set.
- **Secrets**: `telegram-token` and the chat id (see above).

### `generar-tests-coder`
**Test generation.**
- **How**: `input.git` takes the diff of the last commit, filtered to Python files. `transform.coder` writes tests in the style of the existing ones and runs `pytest` until they pass, in up to 8 turns. `output.git` commits `tests/`.
- **Inputs**: a local Python repository with pytest.
- **Secrets**: none.

---

## Agent templates

### `avisar-facturas`
**Invoice alert agent.** The model for every agent template below: an Agent Harness with tools, memory, a skip token and a schedule.
- **How**: `transform.harness` gets two tools, `tool.mail` (`mail_list`, `mail_read`) and `tool.memory`.
  1. It lists the last day's mail.
  2. It decides which mails are invoices.
  3. It skips the ids already stored under `notified`, and stores the new ones.
  4. It answers with one line per invoice. With no new invoices it answers `NO_INVOICES`; `skip_if_response` turns that into a skipped run, so no message is sent.
- **Inputs**: an IMAP mailbox, read through the tool.
- **Secrets**: `imap-password`, `telegram-token` and the chat id.
- **Schedule**: `0 9 * * *`.

### `jefe-de-gabinete`
**Chief of Staff (morning brief).** Your day on one screen before you start.
- **What it does**: it reads unread mail and the calendar for today and tomorrow. It then sends a brief with three priorities of the day, meetings (with clashes), mail waiting for a reply, commitments and deadlines, and open matters. With nothing to report it sends nothing.
- **How**: `transform.harness` receives the mail and the events as context. It uses two tools:
  - `tool.memory`: keys `matters` (open matters) and `deadlines`. The agent closes matters the mail shows as resolved and adds new ones.
  - `tool.semantic` over the `notas` store (keyword search, with `remember`): it stores each commitment it detects with a stable key and searches the store first, so it does not repeat a commitment it already knows.
- **Inputs**:
  - `input.imap`: unread, up to 30 mails, attachment names only, bodies capped at 1,500 characters.
  - `input.calendar`: the private `.ics` address of your calendar, today and tomorrow, time zone `Europe/Madrid`.
- **Secrets**:
  - `imap-password`: the mailbox or app password. Also set `host` and `username` on the IMAP node.
  - `calendar-ics-url`: the private `.ics` URL, which is itself a credential. In Google Calendar it is under "Secret address in iCal format"; in Outlook, publish the calendar and copy the ICS link.
  - `telegram-token` and the chat id.
- **Schedule**: `0 8 * * 1-5`.
- **Variants**:
  - **End of day:** the same flow with a prompt that summarizes progress, and `0 19 * * 1-5`.
  - **Microsoft 365:** replace IMAP and ICS with `input.http_call` on Microsoft Graph (`/users/{id}/messages`, `/users/{id}/calendarView`) and an `entra://` secret. Reading a mailbox with application permissions needs admin consent, and should be limited to your mailbox with an application access policy.

### `analista-it`
**IT Operations Analyst (Microsoft security).** A daily status of alerts and exposure.
- **What it does**: it reports new security alerts by severity and checks them against a backlog of recurring problems. It also lists obsolete systems and pending vulnerabilities from Defender, and writes a short executive status. It sends a Telegram notice and saves `informe-it-<date>.md`.
- **How**:
  - Two `input.http_call` nodes feed `transform.harness`. Both use OData pagination (`@odata.nextLink`) and the retries for 429 and 5xx responses.
  - `tool.memory` keeps the ids of the alerts already reported (`reported`).
  - `tool.semantic` over `it-backlog` is the backlog: the agent searches it before reporting, and `remember`s new recurring problems under stable keys such as `issue-<category>-<asset>`.
  - Tool results are capped at 6,000 characters.
- **Inputs**:
  - Microsoft Graph `security/alerts_v2`: the latest 50 alerts, up to 100.
  - Defender for Endpoint `api/recommendations`: up to 50.
- **Secrets**: an app registration in Entra ID with a client secret, and three Dédalo secrets:
  - `entra-client-secret`: the app's client secret value.
  - `entra-graph`: `entra://<tenant-id>/<client-id>?scope=https://graph.microsoft.com/.default&secret=entra-client-secret`
  - `entra-defender`: the same value, with `scope=https://api.securitycenter.microsoft.com/.default`
  - `telegram-token` and the chat id.
- **Permissions**: application permissions with admin consent: `SecurityAlert.Read.All` (Microsoft Graph) and `SecurityRecommendation.Read.All` (WindowsDefenderATP; type the name in "APIs my organization uses" to find it). Tokens are cached until five minutes before they expire; see [external secrets](external_secrets_evaluation.md).
- **Schedule**: `30 7 * * *`.

### `companero-compliance`
**Compliance Companion (ISO 27001, ISO 9001, TISAX).** A weekly review of your management system documents.
- **What it does**: it reports five things:
  - documents whose review date has passed or falls within 30 days, and documents with no review date;
  - controls with missing evidence;
  - policies that contradict their procedures;
  - open corrective actions;
  - what to prepare for the next audit.

  It sends a Telegram summary and saves `compliance-semanal-<date>.md`.
- **How**:
  - `input.document` reads every file under `compliance/`, subfolders included, up to 100 files of 30,000 characters each.
  - `output.semantic` mirrors them into the `compliance` store (`prune`, keyed by path), then hands over to the agent.
  - The agent searches the store with `tool.semantic`, reads a whole document with `tool.document` when a passage is not enough, and keeps the review calendar (`reviews`) and corrective actions (`actions`) in `tool.memory`.
- **Inputs**: PDF, DOCX, XLSX, PPTX, ODF, HTML and text files in `<documents folder>/compliance/`. The documents folder is `DEDALO_FILES_DIR`, `data/files` by default. PDFs need `pdftotext` or `pip install 'dedalo[pdf]'`. Scanned PDFs have no text: there is no OCR.
- **Secrets**: `telegram-token` and the chat id.
- **Schedule**: `0 8 * * 1`. Run it once by hand to build the index.

### `gestor-editorial`
**Editorial Manager (personal blog).** A weekly editorial meeting with yourself.
- **What it does**: it proposes up to three posts for the week from your ideas backlog, and flags articles to update (over a year old, on fast-moving topics). It also suggests complementary articles and drafts a LinkedIn post from the latest article. It sends the plan by Telegram (up to 3 messages) and saves `plan-editorial-<date>.md`.
- **How**:
  - `input.rss` reads your blog's feed, up to 100 items.
  - `output.semantic` mirrors it into the `blog` store, keyed by `guid`, with title, link and date.
  - The agent searches the articles with `tool.semantic`, and keeps the editorial calendar (`calendar`) and the ideas backlog (`ideas`) in `tool.memory`. It updates both on every run.
- **Inputs**: the URL of your blog's RSS or Atom feed. Hugo publishes it at `/index.xml`.
- **Secrets**: `telegram-token` and the chat id.
- **Schedule**: `0 9 * * 1`.
- **Tip**: seed the backlog by running a flow with `output.state` (key `ideas`) once, or tell the agent your ideas through another flow that shares the memory scope.

### `vigia-repositorios`
**Repository Watcher (GitHub).** Visibility over your repositories, without writing code.
- **What it does**: it sends a weekly report with five sections:
  - issues and PRs updated since the last report, with those waiting on you first;
  - open Dependabot alerts by severity;
  - abandoned repositories (no push in 6 months, with open issues);
  - new releases;
  - three maintenance tasks.
- **How**:
  1. `input.http_call` lists your repositories, following GitHub's `Link` pagination.
  2. `transform.filter` drops forks, and `transform.data_mapper` keeps only the fields the agent needs.
  3. Two more `input.http_call` nodes make one request per repository, for Dependabot alerts and the latest release, filling `{owner}/{name}` from each item.
  4. A search query lists open issues and PRs.
  5. Each list is slimmed with a mapper before reaching the agent, which keeps what it already reported (`reported`, `releases`) in `tool.memory`. The agent runs even if one section fails (`fan_in: any`).
- **Inputs**: the GitHub REST API.
- **Secrets**: `github-token`, a fine-grained token with read-only access to Metadata, Contents, Issues, Pull requests and Dependabot alerts for the repositories to watch. Replace `your-user` in the search URL and in the prompt.
- **Schedule**: `0 8 * * 1`.
- **Note**: `releases/latest` answers 404 for a repository with no releases; the agent skips those.

### `explorador-novedades`
**Research Scout.** A daily digest of what matters to you, and nothing else.
- **What it does**: it reads several feeds, keeps only the items that match your topics (at most 10), groups them by topic with one line each saying why the item matters, and sends them. With nothing relevant it sends nothing.
- **How**:
  - Three `input.rss` nodes with `only_new`, which tracks each feed separately: ruff releases, Krebs on Security and Hacker News front-page items with 150 or more points.
  - The items are stored in the `novedades` store (`forget_days` 120), so the agent can link a new item to older related ones with `tool.semantic`.
  - `tool.memory` holds your topics (`topics`) and the links already sent (`reported`).
- **Inputs**: any RSS or Atom feeds. GitHub publishes `https://github.com/<owner>/<repo>/releases.atom` for every project.
- **Secrets**: `telegram-token` and the chat id.
- **Schedule**: `0 7 * * *`.
- **Topics**: edit the defaults in the prompt, or store a list under the memory key `topics` of this flow. The first run reports from each feed's backlog.

### `companero-entreno`
**Training Companion (Telegram log).** A gym log you write to from your phone.
- **What it does**: it handles four kinds of message:
  - **`/gym`** stores sets. For example, `/gym press banca 4x8 80` is 4 sets of 8 reps with 80 kg, and several exercises can go on separate lines. The reply compares each exercise with your last session and suggests the next load: +2.5 kg after two sessions with every rep done, otherwise one more rep.
  - **Deshacer** is a button under that reply; pressing it removes the entries you just stored.
  - **`/progreso <exercise>`** shows the last six sessions, the volume trend and whether you are stagnating. Without an exercise it lists the exercises in the log.
  - **Plain text** is a question about the log.
- **How**:
  1. `input.telegram` starts the flow: there is no schedule, and Dédalo polls the bot.
  2. The agent reads and rewrites the log in `tool.memory` (scope `entreno`, key `log`). Each entry records the `message_id` of the message that created it.
  3. A reply that stored sets starts with ✅. Two `transform.threshold` nodes use that mark to send either the reply with the button `Deshacer=undo:{message_id}` or the plain reply, quoting your message.
  4. Pressing the button runs the same flow with `callback.data = undo:<id>`.
- **Inputs**: messages from the chats in `chats`, your chat id instead of `123456789`. Messages from any other chat are ignored.
- **Secrets**: `telegram-token`.
- **Schedule**: none. The flow takes every command and plain text, so it becomes the bot's default flow: use a bot with no other default flow.

### `resumen-entreno-semanal`
**Weekly training summary.**
- **What it does**: every Sunday it summarizes the week. It covers sessions, volume per exercise and muscle group with the change against the previous week, personal records and stagnation. It ends with three to five prudent adjustments for next week. Without entries in the last 7 days it sends nothing.
- **How**: `input.state` reads the log written by `companero-entreno` (scope `entreno`, key `log`) and passes it to an agent with no tools.
- **Inputs**: that log.
- **Secrets**: `telegram-token` and the chat id. There is no triggering chat, so set `DEDALO_TELEGRAM_CHAT_ID` or the node's `chat_id`.
- **Schedule**: `0 20 * * 0`.
