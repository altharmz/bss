"""The size of the MCP connector's tools/list and the compact schemas that keep it there
(issue #720, docs/decisions/mcp.md "Compact tool schemas")."""

import json
from decimal import Decimal
from typing import Literal

from jsonschema import Draft202012Validator
from pydantic import Field

from app.api.common import Money, TmfModel
from bss_mcp import schema

# Wire bytes of a tools/list answer with every tool (write token), as the SDK sends it:
# 480,499 before #720 (the issue measured 488,065 with json.dumps' spaced separators);
# 290,880 after it. The issue asked for 200 KB; what is left above that is the curated
# one-line notes, the passthrough shape hints and the annotations, each worth
# its bytes to a client. Raise a budget only with a reason here.
LIST_BUDGET = 300 * 1024
# The largest tool, create_order, is 5,994 bytes: TMF622's item tree, already compact.
TOOL_BUDGET = 6 * 1024


def test_tools_list_stays_within_its_size_budget(mcp):
    response = mcp.rpc("tools/list", None, mcp.token("writer", "write"))
    assert response.status_code == 200, response.text
    assert len(response.content) <= LIST_BUDGET, len(response.content)
    for tool in response.json()["result"]["tools"]:
        size = len(json.dumps(tool, separators=(",", ":")))
        assert size <= TOOL_BUDGET, (tool["name"], size)


class Leaf(TmfModel):
    """A leaf. Its second sentence is not listed."""

    code: str = Field(description="Deeper than the body's attributes.")


class Tree(TmfModel):
    label: str | None = None
    children: list["Tree"] | None = None


class Typed(TmfModel):
    at_type: Literal["Typed"] = Field(alias="@type")


class Body(TmfModel):
    """The body. Only its first sentence is listed."""

    note: str | None = Field(default=None, description="A note. More about the note.")
    once: Leaf
    first: Money
    second: Money | None = None
    tree: Tree | None = None
    typed: Typed | None = None


def test_a_sub_model_used_once_is_inlined_and_a_shared_or_recursive_one_is_in_defs():
    compact = schema.model_schema(Body)
    props = compact["properties"]
    assert props["once"]["properties"]["code"] == {"type": "string"}  # no description
    assert props["first"] == {"$ref": "#/$defs/Money"}
    assert props["second"] == {"anyOf": [{"$ref": "#/$defs/Money"}, {"type": "null"}]}
    assert sorted(compact["$defs"]) == ["Money", "Tree"]
    assert compact["$defs"]["Tree"]["properties"]["children"]["items"] == {"$ref": "#/$defs/Tree"}
    assert compact["$defs"]["Money"]["properties"]["value"]["format"] == "decimal"
    Draft202012Validator.check_schema(compact)


def test_annotations_nested_closure_and_plain_nested_meta_attributes_are_dropped():
    compact = schema.model_schema(Body)
    text = json.dumps(compact)
    assert '"title"' not in text and '"default": null' not in text
    assert compact["additionalProperties"] is False  # the body stays closed
    once = compact["properties"]["once"]
    assert "additionalProperties" not in once  # the app refuses unknown attributes itself
    assert "@baseType" in compact["properties"] and "@baseType" not in once["properties"]
    typed, null = compact["properties"]["typed"]["anyOf"]
    assert null == {"type": "null"}
    assert typed["properties"]["@type"]["const"] == "Typed"  # a fixed @type stays


def test_optional_plain_types_carry_null_in_their_type():
    note = schema.model_schema(Body)["properties"]["note"]
    assert note == {"type": ["string", "null"], "description": "A note."}


def test_descriptions_are_one_sentence_on_the_body_and_its_attributes_and_none_below():
    compact = schema.model_schema(Body)
    assert compact["description"] == "The body."
    once = compact["properties"]["once"]
    assert once["description"] == "A leaf."  # the attribute's: the model's docstring
    assert "description" not in once["properties"]["code"]  # below the attributes
    assert "description" not in json.dumps(compact["$defs"])


def test_an_amount_in_a_shared_def_reaches_the_app_as_a_decimal():
    compact = schema.model_schema(Body)
    defs = compact.pop("$defs")
    body = {"first": {"unit": "USD", "value": "12.34"}, "second": {"unit": "USD", "value": "1"}}
    wire = schema.to_wire(body, compact, defs)
    assert wire["first"]["value"] == Decimal("12.34")
    assert wire["second"]["value"] == Decimal("1")


def test_a_passthrough_hint_names_the_spec_shape_without_repeating_the_attribute():
    hint = schema._document_description("TMF666 contact, as the spec defines it")
    assert hint.startswith("TMF666 spec: array of Contact_FVO; required: @type")
