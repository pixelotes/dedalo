"""Newsletter generator template: it validates, is translated, filters and cleans feed items, and emails the draft."""

import json
import smtplib
from email.utils import format_datetime
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from dedalo import compiler, runtime, scheduler, store
from dedalo.templates import get_template, list_templates

NAME = "generador-newsletter"
ES = json.loads((Path(__file__).resolve().parent.parent / "dedalo" / "locales" / "es.json").read_text(encoding="utf-8"))
NOW = datetime.now(timezone.utc)


def item(title, desc, link, days_ago=1, rfc=True):
    when = NOW - timedelta(days=days_ago)
    return {"title": title, "link": link, "guid": link, "date": format_datetime(when) if rfc else when.isoformat(), "description": desc}


FEEDS = {
    "https://www.bleepingcomputer.com/feed/": [
        item("New ransomware hits hospitals", "<p>The <b>ransomware</b> gang &amp; its tools.</p><script>x()</script>", "https://a.example.com/1"),
        item("Old ransomware story", "ransomware", "https://a.example.com/old", days_ago=30),
        item("Gardening tips", "Nothing about security, said the author", "https://a.example.com/garden"),
    ],
    "https://krebsonsecurity.com/feed/": [
        item("New ransomware hits hospitals", "same story, same title", "https://b.example.com/dup"),
        item("Phishing kit uses AI voices", "Attackers used AI.", "https://b.example.com/2", rfc=False),
    ],
    "https://therecord.media/feed": [
        item("Zero-day in VPN", "A zero-day vulnerability. The post Zero-day in VPN appeared first on The Record.", "https://c.example.com/3"),
    ],
}


@pytest.fixture
def workdir(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DEDALO_SECRET_SMTP_PASSWORD", "pw")
    return tmp_path


def run_with(monkeypatch, feeds, reply="# Boletín\n\nborrador"):
    monkeypatch.setattr(runtime, "rss", lambda ctx, inputs, *, url, **kw: runtime.NodeResult("ok", data=feeds.get(url, [])))
    seen = []
    monkeypatch.setattr(runtime, "agent", lambda ctx, inputs, **kw: seen.append((kw, [r.data for r in inputs])) or runtime.NodeResult("ok", data=reply))
    sent = []

    class FakeSMTP:
        def __init__(self, host, port, timeout=None):
            self.host = host

        def starttls(self):
            pass

        def login(self, user, password):
            self.login_as = (user, password)

        def send_message(self, msg):
            sent.append(msg)

        def quit(self):
            pass

    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)
    store.save_flow(NAME, get_template(NAME), {"name": NAME, "enabled": True})
    scheduler.run_flow_sync(NAME, "manual")
    return seen, sent


def test_template_listed_valid_compiles_and_is_translated():
    info = next(t for t in list_templates() if t["name"] == NAME)
    graph = compiler.Graph.from_dict(get_template(NAME))
    assert compiler.validate(graph) == [] and compiler.compile(graph)
    strings = [info["title"], info["description"], info["teaches"]] + [n["label"] for n in get_template(NAME)["nodes"]]
    assert [s for s in strings if s not in ES] == []
    assert "0 8 * * 5" in info["teaches"]


def test_newsletter_keeps_recent_on_topic_clean_items_and_emails_the_draft(workdir, monkeypatch):
    seen, sent = run_with(monkeypatch, FEEDS)
    kw, (settings, data) = seen[0]
    assert "Idioma: español" in settings and "exactly this structure" in kw["prompt"]
    titles = [n["titulo"] for n in data["noticias"]]
    assert sorted(titles) == ["New ransomware hits hospitals", "Phishing kit uses AI voices", "Zero-day in VPN"]  # old, off-topic and duplicate dropped
    first = next(n for n in data["noticias"] if n["titulo"].startswith("New ransomware"))
    assert first["texto"] == "The ransomware gang & its tools." and first["fuente"] == "a.example.com"
    zero = next(n for n in data["noticias"] if n["titulo"].startswith("Zero-day"))
    assert zero["texto"] == "A zero-day vulnerability." and set(zero["temas"]) == {"zero-day", "vulnerability"}
    assert data["nombre"] == "Boletín de seguridad" and data["idioma"] == "español" and data["periodo_dias"] == 7
    assert titles == ["Phishing kit uses AI voices", "Zero-day in VPN", "New ransomware hits hospitals"]  # topics in the title weigh 3, in the text 1

    assert len(sent) == 1
    msg = sent[0]
    assert msg["Subject"] == "Borrador de newsletter " + datetime.now().strftime("%Y-%m-%d")
    assert msg["To"] == "you@example.com" and "borrador" in msg.get_payload()[0].get_payload(decode=True).decode()


def test_ai_topic_matches_whole_words_only(workdir, monkeypatch):
    seen, _ = run_with(monkeypatch, {"https://therecord.media/feed": [item("Mayor said hello", "He said it again", "https://x.example.com/1")]})
    assert seen == []  # 'AI' is not found inside 'said': nothing to write about


def test_nothing_new_sends_nothing(workdir, monkeypatch):
    seen, sent = run_with(monkeypatch, {})
    assert seen == [] and sent == []
