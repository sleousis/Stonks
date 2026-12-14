"""REQ-API-DOCS-4: one worked curl example per REST tag (``stonks.api.examples``).

If a staleness test fails, run ``uv run python -m stonks.api.docs`` and commit
``docs/api/examples`` and ``docs/site/examples.html``.
"""

from __future__ import annotations

import json
import re
import shlex
from pathlib import Path

import jsonschema
import pytest

from stonks.api import examples as ex
from stonks.api.docs import DEFAULT_SPEC

ROOT = Path(__file__).resolve().parents[2]
STEPS = [(flow, step) for flow in ex.FLOWS for step in flow.steps]


@pytest.fixture(scope="module")
def spec() -> dict:
    return json.loads((ROOT / DEFAULT_SPEC).read_text(encoding="utf-8"))


def _tags(spec: dict) -> set[str]:
    return {op["tags"][0] for item in spec["paths"].values() for op in item.values()}


def test_every_tag_has_a_short_page_with_a_curl_example(spec):
    pages = ex.render_pages(spec)
    for tag in _tags(spec):
        page = pages[f"{ex.slug(tag)}.md"]
        assert re.search(r'curl -sN?(?: -o \S+)?(?: -X [A-Z]+)? "\$STONKS/api/', page), tag
        assert len(page.splitlines()) < 120, f"{tag}: not a short page"
    assert len(pages) == len(_tags(spec)) + 1  # the index, and no two tags share a page


def test_the_common_flows_are_covered():
    assert {f.slug for f in ex.FLOWS} == {
        "read-the-day",
        "run-a-backtest",
        "place-a-paper-order",
    }


@pytest.mark.parametrize(("flow", "step"), STEPS, ids=lambda v: getattr(v, "slug", None) or v.path)
def test_a_flow_step_matches_the_contract(spec, flow, step):
    op = spec["paths"][step.path][step.method]
    known = {p["name"] for p in op.get("parameters", []) if p["in"] == "query"}
    assert set(step.query) <= known
    body = op.get("requestBody")
    assert (step.body is not None) == bool(body)
    if body:
        schema = body["content"]["application/json"]["schema"]
        jsonschema.validate(step.body, {**schema, "components": spec["components"]})
    answer = next(v for k, v in op["responses"].items() if k.startswith("2"))
    name = answer["content"]["application/json"]["schema"]["$ref"].rsplit("/", 1)[1]
    assert set(step.fields) <= set(spec["components"]["schemas"][name]["properties"])
    assert all(f"`{f}`" in step.answer + step.text for f in step.fields)


@pytest.mark.parametrize("flow", ex.FLOWS, ids=lambda f: f.slug)
def test_a_flow_is_on_the_page_of_each_of_its_tags(spec, flow):
    for tag in flow.tags:
        assert f"## {flow.title}" in ex.render_tag_page(tag, spec)


def test_curl_is_one_shell_command_with_the_token():
    text = ex.curl("post", "/api/x/{job_id}", query={"a": "b c"}, body={"n": 1})
    words = shlex.split(text.replace("\\\n", " "))
    assert words[:4] == ["curl", "-s", "-X", "POST"]
    assert words[4] == "$STONKS/api/x/$JOB_ID?a=b+c"
    assert "Authorization: Bearer $TOKEN" in words
    assert json.loads(words[-1]) == {"n": 1}


def test_an_open_route_shows_no_token(spec):
    assert "Authorization" not in ex.render_tag_page("health", spec).split("## ", 1)[1]


def test_pick_read_prefers_a_read_with_the_fewest_inputs():
    op = {"responses": {}}
    needs = {"responses": {}, "parameters": [{"name": "id", "in": "path", "required": True}]}
    ops = [("post", "/a", op), ("get", "/b/{id}", needs), ("get", "/longer", op)]
    assert ex.pick_read(ops)[1] == "/longer"


def test_the_checked_in_pages_are_current(spec):
    folder = ROOT / ex.DEFAULT_PAGES
    on_disk = {p.name: p.read_text(encoding="utf-8") for p in folder.glob("*.md")}
    assert on_disk == ex.render_pages(spec), "run `uv run python -m stonks.api.docs` and commit"
    site = (ROOT / ex.DEFAULT_SITE_PAGE).read_text(encoding="utf-8")
    assert site == ex.render_site_page(spec), "run `uv run python -m stonks.api.docs` and commit"


def test_write_examples_removes_the_page_of_a_gone_tag(spec, tmp_path):
    pages = tmp_path / "examples"
    pages.mkdir()
    (pages / "gone.md").write_text("old", encoding="utf-8")
    ex.write_examples(spec, pages, tmp_path / "site" / "examples.html")
    assert not (pages / "gone.md").exists() and (pages / "lab.md").exists()
