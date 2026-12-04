"""Plantillas de trabajo: existen, validan, compilan, están traducidas y no llevan datos reales."""

import json
import re

import pytest

from dedalo import compiler, i18n, templates

NAMES = ["jefe-de-gabinete", "analista-it", "companero-compliance", "gestor-editorial"]
CATALOG = json.loads((i18n.LOCALES_DIR / "es.json").read_text(encoding="utf-8"))


def _template(name):
    return next(t for t in templates.TEMPLATES if t.name == name)


@pytest.mark.parametrize("name", NAMES)
def test_template_listed_valid_and_compiles(name):
    assert name in {t["name"] for t in templates.list_templates()}
    graph = compiler.Graph.from_dict(templates.get_template(name))
    assert compiler.validate(graph) == []
    assert compiler.compile(graph)


@pytest.mark.parametrize("name", NAMES)
def test_template_strings_are_translated(name):
    t = _template(name)
    strings = [t.title, t.description, t.teaches] + [n["label"] for n in t.graph["nodes"] if n["label"]]
    assert [s for s in strings if s not in CATALOG] == []


@pytest.mark.parametrize("name", NAMES)
def test_template_has_only_placeholder_addresses(name):
    text = json.dumps(templates.get_template(name), ensure_ascii=False)
    for addr in re.findall(r"[\w.+-]+@[\w.-]+", text):
        assert addr.endswith("example.com"), addr
