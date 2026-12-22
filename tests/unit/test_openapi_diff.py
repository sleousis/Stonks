"""The breaking change check of the REST contract (REQ-API-CONTRACT-5)."""

from __future__ import annotations

import copy
import json
from typing import Any

from tools.openapi_diff import (
    breaking_changes,
    main,
    new_enum_values,
    owner_note,
    unlisted_values,
)


def _spec() -> dict[str, Any]:
    return {
        "paths": {
            "/api/orders": {
                "get": {
                    "parameters": [{"in": "query", "name": "ticker", "required": False}],
                    "responses": {
                        "200": {
                            "content": {
                                "application/json": {
                                    "schema": {"$ref": "#/components/schemas/Page"}
                                }
                            }
                        }
                    },
                },
                "post": {
                    "requestBody": {
                        "required": True,
                        "content": {
                            "application/json": {"schema": {"$ref": "#/components/schemas/OrderIn"}}
                        },
                    },
                    "responses": {"201": {"description": "ok"}},
                },
            }
        },
        "components": {
            "schemas": {
                "Page": {
                    "properties": {
                        "items": {"type": "array", "items": {"$ref": "#/components/schemas/Order"}},
                        "total": {"type": "integer"},
                    }
                },
                "Order": {
                    "properties": {
                        "client_id": {"type": "string"},
                        "quantity": {"type": "number"},
                        "limit_price": {"anyOf": [{"type": "number"}, {"type": "null"}]},
                    }
                },
                "OrderIn": {
                    "properties": {"ticker": {"type": "string"}, "note": {"type": "string"}},
                    "required": ["ticker"],
                },
            }
        },
    }


def test_the_same_contract_has_no_breaking_change():
    assert breaking_changes(_spec(), _spec()) == []


def test_additions_and_new_optional_inputs_are_not_breaking():
    new = _spec()
    new["paths"]["/api/fills"] = {"get": {"responses": {}}}
    new["components"]["schemas"]["Order"]["properties"]["state"] = {"type": "string"}
    new["paths"]["/api/orders"]["get"]["parameters"].append(
        {"in": "query", "name": "cursor", "required": False}
    )
    assert breaking_changes(_spec(), new) == []


def test_a_removed_operation_is_breaking():
    new = _spec()
    del new["paths"]["/api/orders"]["post"]
    found = [str(b) for b in breaking_changes(_spec(), new)]
    assert found == ["POST /api/orders: operation removed"]


def test_a_removed_or_retyped_response_field_is_breaking_even_nested():
    new = _spec()
    props = new["components"]["schemas"]["Order"]["properties"]
    del props["client_id"]
    props["quantity"] = {"type": "string"}
    found = [str(b) for b in breaking_changes(_spec(), new)]
    assert found == [
        "Order: response field `client_id` removed",
        "Order: response field `quantity` changed type number -> string",
    ]


def test_nullable_or_integer_to_number_is_not_retyping():
    old = _spec()
    old["components"]["schemas"]["Order"]["properties"]["quantity"] = {"type": "integer"}
    new = _spec()
    new["components"]["schemas"]["Order"]["properties"]["quantity"] = {
        "anyOf": [{"type": "integer"}, {"type": "number"}, {"type": "null"}]
    }
    assert breaking_changes(old, new) == []


def test_a_new_required_input_is_breaking():
    new = _spec()
    new["paths"]["/api/orders"]["get"]["parameters"].append(
        {"in": "query", "name": "portfolio_id", "required": True}
    )
    new["components"]["schemas"]["OrderIn"]["required"] = ["ticker", "note"]
    found = [str(b) for b in breaking_changes(_spec(), new)]
    assert found == [
        "GET /api/orders: new required query parameter `portfolio_id`",
        "OrderIn: request field `note` is now required",
    ]


def test_the_owner_note_is_read_from_unreleased_only():
    changelog = (
        "# Changelog\n\n## [Unreleased]\n\n### Accounts\n\n- x\n\n"
        "### Breaking API changes\n\n- Chat views speak camelCase.\n\n"
        "## [1.0.0] - 2026-12-05\n"
    )
    assert owner_note(changelog) == "- Chat views speak camelCase."
    assert owner_note("## [Unreleased]\n\n### Breaking API changes\n\n### Fixed\n- y\n") is None
    old_only = "## [Unreleased]\n\n### Fixed\n\n## [1.0.0]\n\n### Breaking API changes\n\n- old\n"
    assert owner_note(old_only) is None


def test_main_fails_without_a_note_and_passes_with_one(tmp_path, capsys):
    old, new = tmp_path / "old.json", tmp_path / "new.json"
    old.write_text(json.dumps(_spec()), encoding="utf-8")
    changed = copy.deepcopy(_spec())
    del changed["paths"]["/api/orders"]["post"]
    new.write_text(json.dumps(changed), encoding="utf-8")
    log = tmp_path / "CHANGELOG.md"
    log.write_text("## [Unreleased]\n\n### Fixed\n\n- y\n", encoding="utf-8")
    args = ["--old", str(old), "--new", str(new), "--changelog", str(log)]
    assert main(args) == 1
    assert "POST /api/orders: operation removed" in capsys.readouterr().out
    log.write_text(
        "## [Unreleased]\n\n### Breaking API changes\n\n- Orders are placed on /api/tickets.\n",
        encoding="utf-8",
    )
    assert main(args) == 0
    same = ["--old", str(old), "--new", str(old), "--changelog", str(log)]
    assert main(same) == 0


# ---- REQ-API-CONTRACT-9: new enum values are announced ----------------------------


def _with_status(values: list[str]) -> dict[str, Any]:
    spec = _spec()
    spec["components"]["schemas"]["Order"]["properties"]["status"] = {
        "anyOf": [{"type": "string", "enum": values}, {"type": "null"}]
    }
    return spec


def test_a_new_response_enum_value_is_found_but_not_breaking():
    old, new = _with_status(["filled"]), _with_status(["filled", "parked"])
    assert breaking_changes(old, new) == []
    assert [str(v) for v in new_enum_values(old, new)] == ["Order.status: new value `parked`"]
    assert new_enum_values(new, old) == []


def test_main_fails_until_the_changelog_names_each_new_value(tmp_path, capsys):
    old, new = tmp_path / "old.json", tmp_path / "new.json"
    old.write_text(json.dumps(_with_status(["filled"])), encoding="utf-8")
    new.write_text(json.dumps(_with_status(["filled", "parked"])), encoding="utf-8")
    log = tmp_path / "CHANGELOG.md"
    log.write_text("## [Unreleased]\n\n### Fixed\n\n- y\n", encoding="utf-8")
    args = ["--old", str(old), "--new", str(new), "--changelog", str(log)]
    assert main(args) == 1
    assert "`parked`" in capsys.readouterr().out
    log.write_text(
        "## [Unreleased]\n\n### New API values\n\n- Order `status`: `parked`.\n\n## [1.0.0]\n",
        encoding="utf-8",
    )
    assert main(args) == 0
    assert (
        unlisted_values(
            log.read_text("utf-8"),
            new_enum_values(_with_status(["filled"]), _with_status(["filled", "parked", "held"])),
        )[0].value
        == "held"
    )
