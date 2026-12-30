"""The catalogue as plain data, for any client that draws or checks blocks.

The console keeps no block list of its own (REQ-FLOW-API-2): types, settings,
bounds, versions and words all come from here, read off the block modules.
"""

from __future__ import annotations

from typing import Any, Literal

from stonks.strategies.flow.base import Block
from stonks.strategies.flow.document import (
    MAX_BLOCKS,
    MAX_BYTES,
    MAX_CONNECTIONS,
    FlowDocument,
)
from stonks.strategies.flow.ranges import MAX_RANGES
from stonks.strategies.flow.registry import block_registry, block_versions
from stonks.strategies.flow.words import Words

BlockState = Literal["off", "not_used", "needs_setup", "failed", "check_this", "updating", "ready"]

#: What a block says about itself, the first that applies (design section 15).
STATE_WORDS: dict[BlockState, Words] = {
    "off": Words("Off", "Κλειστό"),
    "not_used": Words("Not used", "Δεν χρησιμοποιείται"),
    "needs_setup": Words("Needs setup", "Χρειάζεται ρύθμιση"),
    "failed": Words("Failed", "Απέτυχε"),
    "check_this": Words("Check this", "Ελέγξτε το"),
    "updating": Words("Updating", "Ενημερώνεται"),
    "ready": Words("Ready", "Έτοιμο"),
}

#: ``choices`` is several of a list, ``texts`` a list of free texts, ``rows``
#: a list of conditions and ``row`` one condition.
SettingType = Literal[
    "whole", "number", "yes_no", "choice", "choices", "text", "texts", "rows", "row"
]

LIMITS: dict[str, int] = {
    "blocks": MAX_BLOCKS,
    "connections": MAX_CONNECTIONS,
    "bytes": MAX_BYTES,
    "tries": MAX_RANGES,
}

_TYPES: dict[str, SettingType] = {
    "integer": "whole",
    "number": "number",
    "boolean": "yes_no",
    "string": "text",
}


def setting_facts(block: Block) -> dict[str, dict[str, Any]]:
    """Type, bounds, default and choices of each setting, in the order of the
    block's words, from the one place they are declared: its settings model."""
    schema = block.Settings.model_json_schema(by_alias=True)
    required = set(schema.get("required", ()))
    defaults = {
        f.alias or name: None if f.is_required() else f.get_default(call_default_factory=True)
        for name, f in block.Settings.model_fields.items()
    }
    out: dict[str, dict[str, Any]] = {}
    for name in block.settings:
        prop = schema["properties"][name]
        part = next(
            (p for p in prop.get("anyOf", [prop]) if p.get("type") != "null"),
            prop,
        )
        items = part.get("items") or {}
        out[name] = {
            "type": _type_of(part, items),
            "required": name in required,
            "default": defaults[name],
            "minimum": part.get("minimum"),
            "maximum": part.get("maximum"),
            "above": part.get("exclusiveMinimum"),
            "below": part.get("exclusiveMaximum"),
            "choices": items.get("enum") or part.get("enum"),
        }
    return out


def _type_of(part: dict[str, Any], items: dict[str, Any]) -> SettingType:
    if part.get("type") == "array":
        return "choices" if "enum" in items else "texts" if items else "rows"
    if "enum" in part:
        return "choice"
    # A value of any shape is one condition.
    return _TYPES.get(str(part.get("type")), "row")


def document_schema() -> dict[str, Any]:
    """JSON Schema of a whole document, with the settings and inputs of every
    block kind, for a client or a model that writes one."""
    schema = FlowDocument.model_json_schema(by_alias=True)
    shared = schema["$defs"].pop("FlowBlock")["properties"]
    ref = {"$ref": "#/$defs/BlockId"}
    kinds: list[dict[str, Any]] = []
    for kind, block in ((k, b) for k in block_registry() for b in block_versions(k)):
        settings = block.Settings.model_json_schema(by_alias=True)
        settings.pop("title", None)
        kinds.append(
            {
                "title": block.name.en,
                "description": block.sentence.en,
                "type": "object",
                "properties": {
                    **shared,
                    "kind": {"const": kind},
                    "v": {"const": block.version},
                    "set": settings,
                    "in": {
                        "type": "object",
                        "properties": {i.name: ref for i in block.inputs},
                        "additionalProperties": ref if block.named_inputs else False,
                    },
                },
                "required": ["id", "kind"],
                "additionalProperties": False,
            }
        )
    schema["$defs"]["BlockId"] = {"type": "string", "pattern": shared["id"]["pattern"]}
    schema["properties"]["blocks"] = {
        "type": "array",
        "maxItems": MAX_BLOCKS,
        "items": {"oneOf": kinds},
    }
    return schema
