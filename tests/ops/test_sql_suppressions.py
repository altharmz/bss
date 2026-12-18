"""Every dynamic SQL suppression says why the text is safe (#705): a `noqa: S608` in app/ or
bss_mcp/ carries a reason after it (`# noqa: S608 - fixed SQL`), so the next edit that
interpolates a request value has to argue with it. A static scan of the source comments."""

import io
import re
import sys
import tokenize
from pathlib import Path

import pytest

pytestmark = pytest.mark.smoke

ROOT = Path(__file__).resolve().parents[2]
SCANNED = ("app", "bss_mcp")
# the codes of a noqa, then what follows them
NOQA = re.compile(r"noqa:\s*(?P<codes>[A-Z]+[0-9]+(?:\s*,\s*[A-Z]+[0-9]+)*)(?P<rest>.*)")
REASON = re.compile(r"\s*-\s*\S")


def bare(source: str) -> list[int]:
    """The lines of `source` whose comment suppresses S608 without a reason."""
    lines = []
    for token in tokenize.generate_tokens(io.StringIO(source).readline):
        if token.type != tokenize.COMMENT:
            continue
        for found in NOQA.finditer(token.string):
            codes = re.split(r"\s*,\s*", found["codes"])
            if "S608" in codes and not REASON.match(found["rest"]):
                lines.append(token.start[0])
    return lines


@pytest.mark.parametrize(
    "comment",
    [
        "# noqa: S608",
        "# noqa: S608   ",
        "# noqa: E501, S608",
        "# noqa: S608 -",
        "# ruff: noqa: S608",
    ],
)
def test_a_bare_suppression_is_found(comment):
    assert bare(f"query = build()  {comment}\n") == [1]


@pytest.mark.parametrize(
    "comment",
    ["# noqa: S608 - fixed SQL", "# noqa: S608, E501 - TABLE is code", "# noqa: E501"],
)
def test_a_reasoned_or_other_suppression_passes(comment):
    assert bare(f"query = build()  {comment}\n") == []


def test_a_noqa_inside_a_string_is_not_a_comment():
    assert bare('text = "# noqa: S608"\n') == []


def offenders() -> list[str]:
    """Every bare S608 suppression in the scanned packages, as path:line."""
    files = sorted(path for part in SCANNED for path in (ROOT / part).rglob("*.py"))
    assert len(files) > 50, "the scan found suspiciously few files"
    return [f"{path.relative_to(ROOT)}:{line}" for path in files for line in bare(path.read_text())]


MESSAGE = "a `noqa: S608` without a reason (`# noqa: S608 - why`): "


def test_every_dynamic_sql_suppression_has_a_reason():
    assert offenders() == [], MESSAGE + str(offenders())


if __name__ == "__main__":
    # make lint runs the scan alone: no pytest, so it need not wait for the test lock
    found = offenders()
    print(MESSAGE + ", ".join(found) if found else "every noqa: S608 has a reason")
    sys.exit(1 if found else 0)
