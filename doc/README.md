# Dédalo Documentation

Welcome to the technical documentation and architecture guide for **Dédalo**, the ultralight visual orchestrator and workflow compiler designed to run continuously on resource-constrained hardware (such as a Raspberry Pi with 15–35 MB of RAM).

---

## 📚 Documentation Index

1. **[Philosophy and Architecture](philosophy_and_architecture.md)**
   - The project's mission and motivation.
   - Why we compile to plain Python instead of using reactive engines or heavy queues.
   - Key technical decisions: no frontend bundlers, a deterministic execution model, secrets encrypted at rest and skip sentinels (`SKIPPED`).

2. **[Complete Node Catalog](node_catalog.md)**
   - Exhaustive catalog of the **76 available nodes**:
     - **30 Input Nodes (`input.*`)**: Webhooks, MCP tool start (`input.mcp`), API calls, Git, incident telemetry, Jira, Confluence, WHOIS/RDAP, DNS DoH, Pi/Linux sensors, RSS, IMAP, iCalendar (`input.calendar`), sub-flows (`input.subflows`), etc.
     - **28 Transform Nodes (`transform.*`)**: LLM agents, ReAct Coder, SecOps Analyzer and Planner, CVE/SBOM Audit, Secret Scanner (DLP), JSON Path extraction, Data Mapper, Human Approval Gate (`transform.approval`), list operators, hash diffs, fuzzy deduplication, regex, CSS selectors, sanitization and Python scripts.
     - **18 Output Nodes (`output.*`)**: Return Result (`output.return`), Microsoft Teams, Evidence Vault with gzip+sha256, Jira operations (create, comment, transition), Confluence pages (create, replace, append), Git commits/push, SQLite, Telegram, Discord, Slack, MQTT, etc.

3. **[Native Agents and Artificial Intelligence](agents_and_llms.md)**
   - Why we avoid bloated frameworks such as LangChain, LangGraph or monolithic SDKs.
   - The multi-turn ReAct micro-harness (`transform.coder`) with real tools (`bash`, `read`, `write`, `edit`, `grep`, `find`, `ls`).
   - Memory compaction algorithms: **Blackhole** and **Luhn+** for finite context windows.
   - In-memory secret masking (`sanitize_secrets`) for cybersecurity and infrastructure flows.
   - **[Agent harness and tool nodes](agent_harness.md)**: `transform.harness` with `tool.mail`, `tool.http`, `tool.mcp`, `tool.flow` and `tool.memory`, human approval over Telegram and state between runs.
   - **[Flows as MCP tools](mcp_server.md)**: `input.mcp` and `output.return` turn a flow into a tool served at `/mcp` and to the harness.
   - **[Flows created by an external agent](agent_flows.md)**: an assistant creates flows from a closed set of pieces, the owner approves them in Telegram, and Dédalo wakes the assistant when it is needed.

4. **[Standalone Export and Tree-Shaking](standalone_export.md)**
   - How to compile any visual graph into a single, fully self-contained `.py` file.
   - *Tree-shaking* algorithm: dynamic inclusion of only the libraries actually used (`httpx`, `gzip`, `sqlite3`, etc.).
   - Execution modes: interactive, cron daemon, and deployment with Docker or Systemd.

5. **[Use Cases and Representative Workflows](use_cases_and_workflows.md)**
   - Step-by-step diagrams and production-ready flows:
     - **Kubernetes Triage and Remediation with Evidence Preservation**.
     - **Identity Audit: Detecting Zombie Users in SaaS vs Entra ID**.
     - **Automatic Jira Cloud Issue Lifecycle Management**.
     - **Living Documentation in Confluence: Reading, Extracting and Updating Across Spaces**.
     - **Secure Morning Email Briefing (Anti-Injection)**.
     - **Morning Report Made of Sub-flows**.
     - **Edge Infrastructure Monitoring (Raspberry Pi, SSL Certificates and Latencies)**.

6. **[Sub-flows](subflows.md)**
   - Flows that call other flows in parallel (`input.subflows`): why, quick start and parameters.
   - Result format (`ok`, `error`, `skipped`, `timeout`), silent sub-flows (`skip_outputs`), payload, state and history.
   - A complete morning-report example (calendar, weather, mail, news), limits and troubleshooting.

7. **[Templates](templates.md)**
   - Every starter template: what it does, how it is built, which inputs it reads and which secrets it needs.
   - Seven agent templates: chief of staff, IT operations analyst, compliance companion, editorial manager, repository watcher, research scout and training companion (with its weekly summary).

8. **[Dependencies and Performance](dependencies_and_performance.md)**
   - Detailed analysis of the technology stack (FastAPI/Starlette, uvicorn, httpx, optional curl_cffi).
   - Why Node.js, React, Webpack and unnecessary dependencies are not used.
   - Benchmarks and real measurements of memory and CPU usage.
