"""Every template is valid, compiles, and only sets parameters its nodes accept."""

import pytest

from dedalo import compiler
from dedalo.templates import TEMPLATES


@pytest.mark.parametrize("tpl", TEMPLATES, ids=lambda t: t.name)
def test_template_validates_and_compiles(tpl):
    graph = compiler.Graph.from_dict(tpl.graph)
    assert compiler.validate(graph) == []
    compiler.compile(graph)


@pytest.mark.parametrize("tpl", TEMPLATES, ids=lambda t: t.name)
def test_template_params_exist(tpl):
    # an unknown key reaches the runtime function as an unexpected keyword and fails the run
    for node in tpl.graph["nodes"]:
        spec = compiler.NODE_TYPES[node["type"]]
        known = set(spec.optional) | set(spec.required) | {"fan_in"} | ({spec.code_field} if spec.code_field else set())
        assert set(node["config"]) <= known, (node["id"], set(node["config"]) - known)


def test_template_names_are_unique():
    names = [t.name for t in TEMPLATES]
    assert len(names) == len(set(names))
