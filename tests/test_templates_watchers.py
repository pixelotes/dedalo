"""Security and compliance watcher templates: CVE finder (Telegram and Jira), vulnerability alerts and
legislation watcher. They validate, are translated, and run end to end against mocked services."""

import json
import subprocess
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from dedalo import compiler, runtime, scheduler, store
from dedalo.templates import get_template, list_templates

NAMES = ["buscador-cve", "buscador-cve-jira", "avisador-vulnerabilidades", "vigia-legislacion"]
ES = json.loads((Path(__file__).resolve().parent.parent / "dedalo" / "locales" / "es.json").read_text(encoding="utf-8"))
REAL_CLIENT = httpx.Client


@pytest.fixture
def workdir(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DEDALO_SECRET_TELEGRAM_TOKEN", "123456:test-token")
    monkeypatch.setenv("DEDALO_TELEGRAM_CHAT_ID", "42")
    monkeypatch.setenv("DEDALO_SECRET_ATLASSIAN_TOKEN", "atl-token")
    monkeypatch.setattr(runtime, "_has_curl_cffi", lambda: False)
    monkeypatch.setattr(runtime.time, "sleep", lambda s: None)
    return tmp_path


def mock_http(monkeypatch, handler):
    monkeypatch.setattr(runtime.httpx, "Client", lambda *a, **kw: REAL_CLIENT(transport=httpx.MockTransport(handler), **kw))


def state(scope, key):
    return runtime.state_read(None, [], scope=scope, key=key).data


def run(name):
    store.save_flow(name, get_template(name), {"name": name, "enabled": True})
    return scheduler.run_flow_sync(name, "manual")


@pytest.mark.parametrize("name", NAMES)
def test_template_listed_valid_and_compiles(name):
    assert name in {t["name"] for t in list_templates()}
    graph = compiler.Graph.from_dict(get_template(name))
    assert compiler.validate(graph) == []
    assert compiler.compile(graph)


@pytest.mark.parametrize("name", NAMES)
def test_template_strings_are_translated(name):
    info = next(t for t in list_templates() if t["name"] == name)
    strings = [info["title"], info["description"], info["teaches"]] + [n["label"] for n in get_template(name)["nodes"]]
    assert [s for s in strings if s not in ES] == []


@pytest.mark.parametrize(
    "name,cron",
    [("buscador-cve", "0 7 * * *"), ("buscador-cve-jira", "0 7 * * *"), ("avisador-vulnerabilidades", "0 6 * * *"), ("vigia-legislacion", "0 8 * * 1")],
)
def test_templates_say_which_cron_to_use(name, cron):
    assert cron in next(t for t in list_templates() if t["name"] == name)["teaches"]


# -- CVE finder ----------------------------------------------------------------------------


def nvd_cve(cid, desc, score=None, sev=None):
    cve = {"id": cid, "published": "2026-12-03T10:00:00.000", "vulnStatus": "Received", "descriptions": [{"lang": "en", "value": desc}], "metrics": {}}
    if score is not None:
        cve["metrics"]["cvssMetricV31"] = [{"cvssData": {"baseScore": score, "baseSeverity": sev}}]
    return {"cve": cve}


NVD = {
    "Acrobat": [nvd_cve("CVE-2026-1001", "Acrobat Reader use after free", 7.8, "HIGH"), nvd_cve("CVE-2026-1002", "A plugin for Acrobat in FooSoft", 5.0, "MEDIUM")],
    "FortiOS": [nvd_cve("CVE-2026-2001", "FortiOS heap overflow", 9.8, "CRITICAL")],
}
KEV = {"vulnerabilities": [
    {"cveID": "CVE-2026-2001", "vendorProject": "Fortinet", "product": "FortiOS", "dateAdded": "2026-12-03", "requiredAction": "Apply updates", "shortDescription": "x"},
    {"cveID": "CVE-2019-9999", "vendorProject": "Microsoft", "product": "Exchange Server", "dateAdded": "2099-01-01", "requiredAction": "Patch", "shortDescription": "Old Exchange flaw now exploited"},
]}


def cve_services(monkeypatch, *, telegram_ok=True, jira_fail=()):
    calls = {"nvd": [], "telegram": [], "jira": []}

    def handler(request):
        url = urlsplit(str(request.url))
        if url.hostname == "services.nvd.nist.gov":
            q = parse_qs(url.query)
            calls["nvd"].append(q)
            return httpx.Response(200, json={"totalResults": 0, "vulnerabilities": NVD.get(q["keywordSearch"][0], [])})
        if url.hostname == "www.cisa.gov":
            return httpx.Response(200, json=KEV)
        if url.hostname == "api.telegram.org":
            calls["telegram"].append(json.loads(request.content))
            return httpx.Response(200 if telegram_ok else 500, json={"ok": telegram_ok, "result": {"message_id": 1}})
        if url.hostname == "your-company.atlassian.net":
            body = json.loads(request.content)
            calls["jira"].append(body)
            if any(c in body["fields"]["summary"] for c in jira_fail):
                return httpx.Response(400, json={"errorMessages": ["bad"]})
            return httpx.Response(201, json={"key": f"SEC-{len(calls['jira'])}", "id": "1"})
        raise AssertionError(f"unexpected request {request.url}")

    mock_http(monkeypatch, handler)
    return calls


def cve_agent(monkeypatch, jira=False):
    seen = []

    def agent(ctx, inputs, **kw):
        data = next(r.data for r in inputs if r.ok and isinstance(r.data, dict))
        seen.append(data)
        cves = [{"id": c["id"], "decision": "descartar" if "plugin" in c["descripcion"] else "notificar", "motivo": "m"} for c in data["cves"]]
        keep = [c for c in cves if c["decision"] == "notificar"]
        if jira:
            issues = [{"cve": c["id"], "summary": f"{c['id']} resumen", "analysis": "a", "labels": "cve,high"} for c in keep]
            return runtime.NodeResult("ok", data={"issues": issues, "cves": cves})
        text = "\n".join(c["id"] for c in keep)
        return runtime.NodeResult("ok", data={"mensaje": text, "cves": cves})

    monkeypatch.setattr(runtime, "harness_agent", agent)
    return seen


def test_cve_finder_notifies_once_and_remembers(workdir, monkeypatch):
    calls = cve_services(monkeypatch)
    seen = cve_agent(monkeypatch)
    run("buscador-cve")

    queries = [q["keywordSearch"][0] for q in calls["nvd"]]
    assert queries == ["Acrobat", "Exchange Server", "FortiOS"]
    assert all(q["pubStartDate"][0].endswith(".000Z") and q["resultsPerPage"] == ["200"] for q in calls["nvd"])
    ids = [c["id"] for c in seen[0]["cves"]]
    assert ids[0] == "CVE-2026-2001" and seen[0]["cves"][0]["explotada"]  # exploited first
    assert "CVE-2019-9999" in ids  # new in KEV, matched by product words, though published long ago
    assert seen[0]["cves"][ids.index("CVE-2019-9999")]["explotada"]
    assert len(calls["telegram"]) == 1 and "CVE-2026-1001" in calls["telegram"][0]["text"]
    memory = state("buscador-cve", "cves")
    assert memory["CVE-2026-1001"]["estado"] == "notificada"
    assert memory["CVE-2026-1002"]["estado"] == "descartada"

    run("buscador-cve")  # same data: nothing new, the agent is not called
    assert len(seen) == 1 and len(calls["telegram"]) == 1


def test_cve_finder_retries_what_telegram_did_not_deliver(workdir, monkeypatch):
    cve_services(monkeypatch, telegram_ok=False)
    cve_agent(monkeypatch)
    run("buscador-cve")
    memory = state("buscador-cve", "cves")
    assert "CVE-2026-1001" not in memory  # not sent: comes back on the next run
    assert memory["CVE-2026-1002"]["estado"] == "descartada"


def test_cve_finder_jira_keeps_ticket_keys_and_retries_failed_tickets(workdir, monkeypatch):
    calls = cve_services(monkeypatch, jira_fail=("CVE-2026-1001",))
    cve_agent(monkeypatch, jira=True)
    run("buscador-cve-jira")
    assert len(calls["jira"]) == 3
    assert calls["jira"][0]["fields"]["labels"] == ["cve", "high"]
    memory = state("buscador-cve-jira", "cves")
    assert memory["CVE-2026-2001"]["estado"].startswith("ticket SEC-")
    assert "CVE-2026-1001" not in memory  # its ticket failed: tried again next run
    assert memory["CVE-2026-1002"]["estado"] == "descartada"


# -- Vulnerability alerts ----------------------------------------------------------------------


TRIVY = {"Results": [{"Target": "alpine:3.19.0", "Vulnerabilities": [
    {"VulnerabilityID": "CVE-2026-7001", "PkgName": "openssl", "InstalledVersion": "3.1.4-r0", "FixedVersion": "3.1.4-r5", "Severity": "CRITICAL", "Title": "openssl bug"},
    {"VulnerabilityID": "CVE-2026-7002", "PkgName": "busybox", "InstalledVersion": "1.36", "FixedVersion": "", "Severity": "LOW", "Title": "minor"},
]}]}
OSV_RECORD = {
    "id": "GHSA-aaaa", "aliases": ["CVE-2026-8001"], "summary": "lodash prototype pollution",
    "severity": [{"type": "CVSS_V3", "score": "CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H"}],
    "affected": [{"package": {"name": "other"}, "ranges": [{"events": [{"fixed": "9.9"}]}]},
                 {"package": {"name": "lodash"}, "ranges": [{"events": [{"introduced": "0"}, {"fixed": "4.17.21"}]}]}],
}


def vuln_services(monkeypatch, *, trivy_fails=False):
    sent = []

    def handler(request):
        url = urlsplit(str(request.url))
        if url.path == "/v1/querybatch":
            n = len(json.loads(request.content)["queries"])
            return httpx.Response(200, json={"results": [{"vulns": [{"id": "GHSA-aaaa", "modified": "x"}]}] + [{}] * (n - 1)})
        if url.path == "/v1/vulns/GHSA-aaaa":
            return httpx.Response(200, json=OSV_RECORD)
        if url.hostname == "api.telegram.org":
            sent.append(json.loads(request.content)["text"])
            return httpx.Response(200, json={"ok": True, "result": {"message_id": 1}})
        raise AssertionError(f"unexpected request {request.url}")

    mock_http(monkeypatch, handler)
    monkeypatch.setattr(runtime.shutil, "which", lambda name: "/usr/bin/trivy")
    real_run = subprocess.run

    def fake_run(cmd, **kw):
        if cmd[:2] != ["trivy", "image"]:
            return real_run(cmd, **kw)
        if trivy_fails:
            return subprocess.CompletedProcess(cmd, 1, "", "registry unreachable")
        return subprocess.CompletedProcess(cmd, 0, json.dumps(TRIVY) if cmd[-1] == "alpine:3.19.0" else '{"Results": []}', "")

    monkeypatch.setattr(subprocess, "run", fake_run)
    return sent


def test_vulnerability_alerts_report_new_findings_once(workdir, monkeypatch):
    sent = vuln_services(monkeypatch)
    seen = []
    monkeypatch.setattr(runtime, "harness_agent", lambda ctx, inputs, **kw: seen.append(inputs[0].data) or runtime.NodeResult("ok", data="alerta"))
    run("avisador-vulnerabilidades")

    found = {(h["objetivo"], h["paquete"], h["id"], h["severidad"], h["corregida"]) for h in seen[0]["nuevos"]}
    assert found == {("alpine:3.19.0", "openssl", "CVE-2026-7001", "CRITICAL", "3.1.4-r5"), ("componentes", "lodash", "CVE-2026-8001", "CRITICAL", "4.17.21")}
    assert "memoria" in seen[0] and seen[0]["errores"] == []
    assert sent == ["alerta"]
    assert set(state("avisador-vulnerabilidades", "hallazgos")) == {"alpine:3.19.0|openssl|CVE-2026-7001", "componentes|lodash|CVE-2026-8001"}

    run("avisador-vulnerabilidades")  # nothing new: no agent, no message
    assert len(seen) == 1 and sent == ["alerta"]


def test_vulnerability_alerts_keep_memory_of_targets_that_failed(workdir, monkeypatch):
    vuln_services(monkeypatch)
    monkeypatch.setattr(runtime, "harness_agent", lambda ctx, inputs, **kw: runtime.NodeResult("ok", data="alerta"))
    run("avisador-vulnerabilidades")
    vuln_services(monkeypatch, trivy_fails=True)
    seen = []
    monkeypatch.setattr(runtime, "harness_agent", lambda ctx, inputs, **kw: seen.append(inputs[0].data) or runtime.NodeResult("ok", data="error"))
    run("avisador-vulnerabilidades")
    assert seen[0]["nuevos"] == [] and {e["objetivo"] for e in seen[0]["errores"]} == {"alpine:3.19.0", "python:3.11-slim"}
    assert "alpine:3.19.0|openssl|CVE-2026-7001" in state("avisador-vulnerabilidades", "hallazgos")  # not forgotten


# -- Legislation watcher -----------------------------------------------------------------------


def law_services(monkeypatch, pages):
    posted = []

    def handler(request):
        url = urlsplit(str(request.url))
        if url.path.endswith("/rest/api/content/search"):
            return httpx.Response(200, json={"size": len(pages), "results": pages})
        if url.path.endswith("/rest/api/content") and request.method == "GET":
            return httpx.Response(200, json={"results": []})
        if url.path.endswith("/rest/api/content") and request.method == "POST":
            posted.append(json.loads(request.content))
            return httpx.Response(200, json={"id": "77", "title": "t", "version": {"number": 1}, "space": {"key": "SEC"}, "_links": {}})
        raise AssertionError(f"unexpected request {request.method} {request.url}")

    mock_http(monkeypatch, handler)
    queries = []

    def search(ctx, inputs, *, query, **kw):
        queries.append(query.replace("{entrada}", runtime.Inputs(inputs).text()))
        return runtime.NodeResult("ok", data=[{"title": "Reglamento X", "url": "https://eur-lex.europa.eu/x", "snippet": "s"}])

    monkeypatch.setattr(runtime, "web_search", search)
    return posted, queries


def test_legislation_watcher_writes_the_page_from_the_agent_text(workdir, monkeypatch):
    posted, queries = law_services(monkeypatch, pages=[])
    seen = []

    def agent(ctx, inputs, **kw):
        seen.append([r.data for r in inputs])
        return runtime.NodeResult("ok", data="Última revisión: hoy\n\nEstado actual\n\nReglamento X: en vigor")

    monkeypatch.setattr(runtime, "harness_agent", agent)
    run("vigia-legislacion")
    assert queries[0] == "seguridad de la información Unión Europea nueva ley reglamento"
    topic, results, page = seen[0]
    assert topic == "seguridad de la información Unión Europea"
    assert results == {"resultados": [{"title": "Reglamento X", "url": "https://eur-lex.europa.eu/x", "snippet": "s"}]}  # merged, deduplicated
    assert page["pages"] == [] and 'title="Observatorio legislativo"' in page["cql"]
    body = posted[0]["body"]["storage"]["value"]
    assert posted[0]["title"] == "Observatorio legislativo" and "<p>Reglamento X: en vigor</p>" in body


def test_legislation_watcher_does_not_touch_the_page_without_changes(workdir, monkeypatch):
    posted, _ = law_services(monkeypatch, pages=[])
    monkeypatch.setattr(runtime, "harness_agent", lambda ctx, inputs, **kw: runtime.NodeResult("skipped", data={"response": "NO_CHANGES"}))
    run("vigia-legislacion")
    assert posted == []


# -- Runtime fixes the watchers rely on --------------------------------------------------------


def test_cvss3_scores_match_the_reference_calculator():
    assert runtime._cvss3_score("CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H") == 9.8
    assert runtime._cvss3_score("CVSS:3.0/AV:N/AC:L/PR:N/UI:N/S:C/C:H/I:N/A:N") == 8.6
    assert runtime._cvss3_score("CVSS:3.1/AV:L/AC:H/PR:H/UI:R/S:U/C:L/I:N/A:N") == 1.8
    assert runtime._cvss3_score("CVSS:3.1/AV:N/AC:L/PR:L/UI:N/S:C/C:L/I:L/A:N") == 6.4
    assert runtime._cvss3_score("CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:N/I:N/A:N") == 0.0
    assert runtime._cvss3_score("CVSS:4.0/AV:N/AC:L") is None and runtime._cvss3_score("junk") is None


def test_osv_record_without_severity_is_unknown_not_medium():
    sev, fixed, cve = runtime._extract_severity_and_fix({"id": "DSA-1", "affected": []})
    assert (sev, fixed, cve) == ("UNKNOWN", "", "DSA-1")


def test_component_lines_accept_purls():
    comps = runtime._parse_sbom_components("pkg:npm/lodash@4.17.20\nrequests==2.25.0  # api\n# note")
    assert [(c["name"], c["version"], c["ecosystem"], c["purl"]) for c in comps] == [
        ("lodash", "4.17.20", "npm", "pkg:npm/lodash@4.17.20"), ("requests", "2.25.0", "PyPI", "")]


def test_jira_batch_goes_on_after_a_failed_ticket(monkeypatch):
    monkeypatch.setattr(runtime.secrets, "get", lambda name: "tok")

    def handler(request):
        body = json.loads(request.content)
        if "bad" in body["fields"]["summary"]:
            return httpx.Response(400, json={"errorMessages": ["no"]})
        return httpx.Response(201, json={"key": "SEC-9", "id": "9"})

    mock_http(monkeypatch, handler)
    data = {"issues": [{"summary": "bad one"}, {"summary": "good one"}]}
    res = runtime.jira_issue_output(None, [runtime.NodeResult("ok", data=data)], instance_url="https://x.atlassian.net", email="a@example.com", secret="s", project_key="SEC")
    assert res.ok and res.data["processed"] == 2
    assert "error" in res.data["results"][0] and res.data["results"][1]["key"] == "SEC-9"
    res = runtime.jira_issue_output(None, [runtime.NodeResult("ok", data={"issues": [{"summary": "bad"}]})], instance_url="https://x.atlassian.net", email="a@example.com", secret="s", project_key="SEC")
    assert not res.ok
