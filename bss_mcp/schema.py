"""Tool input schemas from the app's request models, and the way back: tool arguments
checked against them and turned into the exact JSON the app expects.

Money: the app reads amounts as exact JSON numbers (app/api/tmfjson.py) and refuses
strings. An MCP client's JSON parser turns numbers into binary floats, so the tools ask
for **decimal strings** instead ("19.99") and refuse a JSON float anywhere in the
arguments; the string becomes a Decimal and goes to the app as an exact number.
"""

import copy
import re
from decimal import Decimal
from functools import cache
from typing import Any

from jsonschema import Draft202012Validator
from pydantic import BaseModel

from app.api import specschema

MONEY_VALUE = {
    "type": "string",
    "format": "decimal",
    "pattern": r"^-?\d{1,10}(\.\d{1,2})?$",
    "description": 'An exact amount as a decimal string with at most 2 decimal places, e.g. "19.99"'
    " - never a JSON number.",
}
# Every Decimal of the request models is an amount with the app's Money rules (at most 2
# decimals, never rounded), so one schema serves them all.


def model_schema(model: type[BaseModel]) -> dict[str, Any]:
    """The JSON schema of a request model as the app reads it (camelCase aliases), compact
    (docs/decisions/mcp.md, issue #720): a sub-model used once is inlined, one used more
    than once or containing itself stays in `$defs` (lifted to the tool schema's root by
    bss_mcp.tools, so `#/$defs/<name>` resolves there); titles, `default: null` and the
    nested `additionalProperties: false` (the app forbids unknown attributes at every
    level) are dropped; an optional `anyOf [X, null]` becomes X with `null` added to its
    type; descriptions are kept, first sentence only, on the model and its attributes and
    dropped below; every Decimal (Money.value, an internal amount) is a decimal string."""
    raw = model.model_json_schema(by_alias=True, mode="validation")
    defs = copy.deepcopy(raw.pop("$defs", {}))
    if "$ref" in raw:  # a model that contains itself is all in $defs
        raw = copy.deepcopy(defs[_ref_name(raw["$ref"])])
    uses: dict[str, int] = {}
    reach = {name: _refs(body) for name, body in defs.items()}
    pending, seen = list(_refs(raw)), set()
    for name in _ref_list(raw):
        uses[name] = uses.get(name, 0) + 1
    while pending:
        name = pending.pop()
        if name in seen:
            continue
        seen.add(name)
        for used in _ref_list(defs[name]):
            uses[used] = uses.get(used, 0) + 1
        pending.extend(reach[name])
    shared = {n for n in seen if uses.get(n, 0) > 1 or n in _closure(n, reach)}
    compact = _Compact(defs, shared)
    out = compact.node(raw, level=0, depth=0)
    kept: dict[str, Any] = {}
    while compact.wanted - kept.keys():
        name = sorted(compact.wanted - kept.keys())[0]
        kept[name] = compact.node(defs[name], level=DEEP, depth=0)
    if kept:
        out["$defs"] = dict(sorted(kept.items()))
    return out


DEEP = 2  # a level whose descriptions are dropped: below the body's own attributes
FIRST_SENTENCE = re.compile(r"(?<=[.!?])\s+(?=[A-Z`])")


def _ref_name(ref: str) -> str:
    return ref.rsplit("/", 1)[-1]


def _ref_list(node: Any) -> list[str]:
    """Every $ref in `node`, by def name, once per occurrence."""
    if isinstance(node, list):
        return [name for item in node for name in _ref_list(item)]
    if not isinstance(node, dict):
        return []
    if "$ref" in node:
        return [_ref_name(node["$ref"])]
    return [name for value in node.values() for name in _ref_list(value)]


def _refs(node: Any) -> set[str]:
    return set(_ref_list(node))


def _closure(start: str, reach: dict[str, set[str]]) -> set[str]:
    """The defs reachable from `start`'s body (itself only if it contains itself)."""
    found: set[str] = set()
    pending = list(reach[start])
    while pending:
        name = pending.pop()
        if name not in found:
            found.add(name)
            pending.extend(reach[name])
    return found


def _describe(description: str) -> str:
    """A passthrough attribute's shape summary, or a curated description's first sentence."""
    summary = _document_description(description)
    if summary != description:
        return summary
    return FIRST_SENTENCE.split(" ".join(description.split()), maxsplit=1)[0]


class _Compact:
    def __init__(self, defs: dict[str, Any], shared: set[str]) -> None:
        self.defs = defs
        self.shared = shared
        self.wanted: set[str] = set()

    def node(self, node: Any, level: int, depth: int) -> Any:
        """`level`: 0 the model, 1 its attributes, DEEP and more below."""
        if depth > 32:
            raise ValueError("schema nests too deep")
        if isinstance(node, list):
            return [self.node(item, level, depth) for item in node]
        if not isinstance(node, dict):
            return node
        if "$ref" in node:
            name = _ref_name(node["$ref"])
            if name in self.shared:
                self.wanted.add(name)
                return {"$ref": f"#/$defs/{name}"}
            inlined = self.node(self.defs[name], level, depth + 1)
            if level >= DEEP:
                inlined.pop("description", None)
            return inlined
        if _is_pydantic_decimal(node):
            return dict(MONEY_VALUE) if level < DEEP else _without_description(MONEY_VALUE)
        nullable = _nullable(node)
        if nullable is not None:
            merged = self.node(nullable, level, depth)
            merged["type"] = [merged["type"], "null"]
            if "description" in node and level < DEEP:
                merged["description"] = _describe(node["description"])
            return merged
        out: dict[str, Any] = {}
        for key, value in node.items():
            if key == "title" or (key == "default" and value is None):
                continue  # annotations, noise in a tool schema
            if key == "additionalProperties" and value is False and level > 0:
                continue  # the app refuses unknown attributes at every level itself
            if key == "description":
                if level < DEEP:
                    out[key] = _describe(value)
                continue
            if key == "properties":  # names here are attributes, never keywords
                required = node.get("required", [])
                out[key] = {
                    n: self.node(sub, level + 1, depth)
                    for n, sub in value.items()
                    if level == 0 or not _plain_meta(n, sub, required)
                }
            else:
                out[key] = self.node(value, level, depth)
        return out


META = ("@type", "@baseType", "@schemaLocation")


def _plain_meta(name: str, node: dict[str, Any], required: list[str]) -> bool:
    """A TMF meta attribute of a nested object that only says "an optional string": not
    listed (an unlisted attribute is still accepted - nested objects are not closed - and
    the app checks it). A required one or one with a fixed value (a Literal @type) stays."""
    if name not in META or name in required:
        return False
    branches = node.get("anyOf", [node])
    return all(set(b) <= {"type", "minLength"} for b in branches) and set(node) <= {
        "anyOf",
        "type",
        "minLength",
        "default",
        "title",
    }


def _without_description(node: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in node.items() if key != "description"}


def _nullable(node: dict[str, Any]) -> dict[str, Any] | None:
    """X of an optional `anyOf [X, {type: null}]` that can carry `null` in its own type:
    one plain type, no enum or const (they would refuse the null)."""
    branches = node.get("anyOf")
    if not isinstance(branches, list) or len(branches) != 2 or {"type": "null"} not in branches:
        return None
    other = branches[0] if branches[1] == {"type": "null"} else branches[1]
    if not isinstance(other.get("type"), str) or other["type"] == "null":
        return None
    if {"enum", "const", "$ref", "anyOf", "oneOf", "allOf"} & other.keys():
        return None
    return {**other, **{k: v for k, v in node.items() if k not in ("anyOf", "description")}}


def _is_pydantic_decimal(node: dict[str, Any]) -> bool:
    """Pydantic's schema of a Decimal: a number, or a numeric string."""
    branches = node.get("anyOf")
    if not isinstance(branches, list) or len(branches) != 2:
        return False
    types = sorted(str(b.get("type")) for b in branches if isinstance(b, dict))
    return types == ["number", "string"]


@cache
def _document_description(description: str) -> str:
    """Summarize passthrough fields without inlining the spec's polymorphic trees:
    "TMF666 contact, as the spec defines it" becomes "TMF666 spec: array of Contact_FVO;
    required: @type, contactType"."""
    if not description.endswith(", as the spec defines it"):
        return description
    api, attribute, *_ = description.split()
    attribute = attribute.rstrip(",")
    if api not in specschema.SPEC_FILES:
        return description
    summaries: set[str] = set()
    for name in specschema.schemas(api):
        if not name.endswith("_FVO"):
            continue
        node = specschema.properties(api, name).get(attribute)
        if node is None:
            continue
        array = node.get("type") == "array"
        target = node.get("items", {}) if array else node
        ref = target.get("$ref", "").rsplit("/", 1)[-1]
        if not ref:
            continue
        _, required, _ = specschema._flatten(api, target)
        summary = f"array of {ref}" if array else f"object {ref}"
        if required:
            summary += f"; required: {', '.join(sorted(required))}"
        summaries.add(summary)
    # compact (#720): the attribute's name is the key it describes, "as the spec defines
    # it" is what "<API> spec" says
    return f"{api} spec" + (": " + " or ".join(sorted(summaries)) if summaries else "")


# --- arguments -> the app ---


def find_float(value: Any, path: str = "") -> str | None:
    """The path of the first JSON float in the arguments, or None. A float is refused
    outright: an amount must not have been through binary floating point."""
    if isinstance(value, float):
        return path or "(arguments)"
    if isinstance(value, dict):
        for key, item in value.items():
            found = find_float(item, f"{path}.{key}" if path else str(key))
            if found:
                return found
    if isinstance(value, list):
        for i, item in enumerate(value):
            found = find_float(item, f"{path}[{i}]")
            if found:
                return found
    return None


def errors(schema: dict[str, Any], arguments: dict[str, Any]) -> list[str]:
    """Why the arguments do not match the tool's input schema (empty: they do)."""
    out = []
    for error in sorted(Draft202012Validator(schema).iter_errors(arguments), key=str):
        where = "/".join(str(p) for p in error.absolute_path) or "(arguments)"
        out.append(f"{where}: {error.message}")
    return out


def to_wire(value: Any, schema: dict[str, Any], defs: dict[str, Any]) -> Any:
    """The arguments as the app reads them: decimal strings become Decimal (sent as exact
    JSON numbers by app.api.tmfjson). `defs`: the tool schema's `$defs`, where a `$ref`
    points. Call only after `errors` found nothing."""
    if isinstance(value, dict):
        props = _branch_props(schema, defs)
        return {key: to_wire(item, props.get(key, {}), defs) for key, item in value.items()}
    if isinstance(value, list):
        items = _branch(schema, "items", defs)
        return [to_wire(item, items, defs) for item in value]
    if isinstance(value, str) and _is_decimal(schema, defs):
        return Decimal(value)
    return value


def _resolve(schema: dict[str, Any], defs: dict[str, Any]) -> dict[str, Any]:
    while "$ref" in schema:
        schema = defs[_ref_name(schema["$ref"])]
    return schema


def _branches(schema: dict[str, Any], defs: dict[str, Any]) -> list[dict[str, Any]]:
    schema = _resolve(schema, defs)
    nested = [*schema.get("anyOf", []), *schema.get("oneOf", [])]
    return [schema, *(_resolve(branch, defs) for branch in nested)]


def _branch_props(schema: dict[str, Any], defs: dict[str, Any]) -> dict[str, Any]:
    props: dict[str, Any] = {}
    for branch in _branches(schema, defs):
        props.update(branch.get("properties", {}))
    return props


def _branch(schema: dict[str, Any], key: str, defs: dict[str, Any]) -> dict[str, Any]:
    for branch in _branches(schema, defs):
        if isinstance(branch.get(key), dict):
            return branch[key]
    return {}


def _is_decimal(schema: dict[str, Any], defs: dict[str, Any]) -> bool:
    return any(branch.get("format") == "decimal" for branch in _branches(schema, defs))
