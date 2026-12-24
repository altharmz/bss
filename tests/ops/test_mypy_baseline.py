"""mypy on app/ and bss_mcp/ against a baseline that may only shrink (#724).

`make lint` runs this module (`python -m tests.ops.test_mypy_baseline`): mypy with the
configuration of pyproject.toml, its errors compared with mypy-baseline.txt. An error the
baseline does not hold fails the lint; so does a baseline entry that no longer occurs, so
that a fix is recorded at once (`make mypy-baseline` drops it). The update writes only
entries that are in both, so no tool path adds one: a new error is fixed, or suppressed in
the code with `# type: ignore[code]` and a reason. Entries carry no line numbers, which
move with every edit: an entry is the file, the message and the code, and the baseline
holds it as often as it occurs. The tests below cover the comparison and the slices
already shrunk out of the baseline; running mypy is make lint's (15 s, too slow for the
hook's smoke run). docs/decisions/infra.md, "Type checking"."""

import re
import subprocess
import sys
from collections import Counter
from pathlib import Path

import pytest

pytestmark = pytest.mark.smoke

ROOT = Path(__file__).resolve().parents[2]
BASELINE = ROOT / "mypy-baseline.txt"
HEADER = (
    "# mypy errors accepted for now (#724): it may only shrink. Written by make mypy-baseline,\n"
    '# never by hand; docs/decisions/infra.md, "Type checking".\n'
)
# path:line[:column]: error: message  [code]
ERROR = re.compile(r"^(?P<path>[^:\s]+\.py):\d+(?::\d+)?: error: (?P<rest>.*)$")
# mypy names other lines in some messages ("defined on line 12"): they move as well
LINE_REFERENCE = re.compile(r"\bline \d+\b")


def entries(output: str) -> Counter[str]:
    """The errors of mypy's output as baseline entries ("path: message  [code]"), each as
    often as it occurs; notes and the summary line are left out."""
    found: Counter[str] = Counter()
    for line in output.splitlines():
        if match := ERROR.match(line.strip()):
            found[f"{match['path']}: {LINE_REFERENCE.sub('line N', match['rest'])}"] += 1
    return found


def parse_baseline(text: str) -> Counter[str]:
    return Counter(line for line in text.splitlines() if line and not line.startswith("#"))


def render(found: Counter[str]) -> str:
    return HEADER + "".join(f"{entry}\n" for entry in sorted(found.elements()))


def compare(current: Counter[str], baseline: Counter[str]) -> tuple[Counter[str], Counter[str]]:
    """(new: errors beyond the baseline, fixed: baseline entries that no longer occur)."""
    return current - baseline, baseline - current


def shrunk(current: Counter[str], baseline: Counter[str]) -> Counter[str]:
    """The baseline an update writes: only what is in both, never a new entry."""
    return current & baseline


def run_mypy() -> str:
    result = subprocess.run(
        [sys.executable, "-m", "mypy", "-n", "auto", "--no-error-summary", "--no-color-output"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    # 0: clean, 1: type errors; anything else is mypy failing (a crash, a bad config)
    if result.returncode not in (0, 1) or (result.returncode == 1 and not entries(result.stdout)):
        sys.stderr.write(result.stdout + result.stderr)
        raise SystemExit(f"mypy failed (exit {result.returncode})")
    return result.stdout


def error_lines(output: str, new: Counter[str]) -> list[str]:
    """mypy's own lines (with line numbers) for the new errors."""
    left = Counter(new)
    shown = []
    for line in output.splitlines():
        entry = next(iter(entries(line)), None)
        if entry is not None and left[entry] > 0:
            left[entry] -= 1
            shown.append(line)
    return shown


def main(argv: list[str]) -> int:
    output = run_mypy()
    current = entries(output)
    baseline = parse_baseline(BASELINE.read_text())
    if argv == ["--update"]:
        # make mypy-baseline writes stdout to the file: shrinking only
        sys.stdout.write(render(shrunk(current, baseline)))
        return 0
    new, fixed = compare(current, baseline)
    for line in error_lines(output, new):
        print(line)
    if new:
        print(
            f"mypy: {sum(new.values())} new error(s) above: fix them, or `# type: ignore[code]`"
            " with a reason; the baseline never grows"
        )
    if fixed:
        print(
            f"mypy: {sum(fixed.values())} baseline entr(y/ies) no longer occur - well done:"
            " run make mypy-baseline to drop them"
        )
        for entry in sorted(fixed.elements()):
            print(f"  fixed: {entry}")
    if not new and not fixed:
        print(f"mypy: no new errors ({sum(current.values())} in the baseline)")
    return 1 if new or fixed else 0


OUTPUT = """\
app/a.py:10: error: Item "None" of "X | None" has no attribute "id"  [union-attr]
app/a.py:10: note: See https://mypy.readthedocs.io/
app/a.py:20:5: error: Name "f" already defined on line 3  [no-redef]
app/b.py:7: error: Item "None" of "X | None" has no attribute "id"  [union-attr]
app/b.py:9: error: Item "None" of "X | None" has no attribute "id"  [union-attr]
Found 4 errors in 2 files (checked 3 source files)
"""


def test_entries_leave_out_line_numbers_notes_and_the_summary():
    assert entries(OUTPUT) == Counter(
        {
            'app/a.py: Item "None" of "X | None" has no attribute "id"  [union-attr]': 1,
            'app/a.py: Name "f" already defined on line N  [no-redef]': 1,
            'app/b.py: Item "None" of "X | None" has no attribute "id"  [union-attr]': 2,
        }
    )


def test_an_error_that_moved_to_another_line_is_still_in_the_baseline():
    baseline = entries(OUTPUT)
    moved = OUTPUT.replace("app/a.py:10:", "app/a.py:42:").replace(":20:5:", ":77:1:")
    assert compare(entries(moved), baseline) == (Counter(), Counter())


def test_a_new_error_is_reported():
    baseline = entries(OUTPUT)
    more = OUTPUT + "app/c.py:1: error: Incompatible return value type  [return-value]\n"
    new, fixed = compare(entries(more), baseline)
    assert new == Counter({"app/c.py: Incompatible return value type  [return-value]": 1})
    assert fixed == Counter()


def test_one_more_of_a_known_error_is_new():
    baseline = entries(OUTPUT)
    more = (
        OUTPUT
        + 'app/b.py:30: error: Item "None" of "X | None" has no attribute "id"  [union-attr]\n'
    )
    new, _ = compare(entries(more), baseline)
    assert new == Counter(
        {'app/b.py: Item "None" of "X | None" has no attribute "id"  [union-attr]': 1}
    )


def test_a_fixed_error_is_reported_as_stale():
    baseline = entries(OUTPUT)
    fewer = OUTPUT.replace("app/b.py:9:", "app/b.py:9: note: was")
    new, fixed = compare(entries(fewer), baseline)
    assert new == Counter()
    assert fixed == Counter(
        {'app/b.py: Item "None" of "X | None" has no attribute "id"  [union-attr]': 1}
    )


def test_an_update_only_shrinks_the_baseline():
    baseline = entries(OUTPUT)
    current = entries(OUTPUT.replace("app/b.py:9:", "app/b.py:9: note: was")) + Counter(
        {"app/c.py: new  [misc]": 1}
    )
    written = parse_baseline(render(shrunk(current, baseline)))
    assert written == baseline - Counter(
        {'app/b.py: Item "None" of "X | None" has no attribute "id"  [union-attr]': 1}
    )
    assert "app/c.py: new  [misc]" not in written


def test_new_errors_are_shown_with_their_line_numbers():
    new = Counter({'app/b.py: Item "None" of "X | None" has no attribute "id"  [union-attr]': 1})
    assert error_lines(OUTPUT, new) == [
        'app/b.py:7: error: Item "None" of "X | None" has no attribute "id"  [union-attr]'
    ]


# a repository row read as optional where the caller knows it exists (#845): `_sql.present`
# or a narrowed return type, never a baseline entry again
ROW_READ_AS_OPTIONAL = re.compile(
    r'"(dict\[str, Any\]|tuple\[Any, \.\.\.\]) \| None"|"None" object is not iterable'
)


def test_the_baseline_holds_no_row_read_as_optional():
    assert [e for e in parse_baseline(BASELINE.read_text()) if ROW_READ_AS_OPTIONAL.search(e)] == []


# a base class made by `documents_model` (#859): the call site names `DocumentsModel` for
# mypy (`if TYPE_CHECKING:`), never a baseline entry again
DYNAMIC_BASE_CLASS = re.compile(
    r"Invalid base class|is not valid as a type|Unsupported dynamic base class"
)


def test_the_baseline_holds_no_dynamic_base_class():
    assert [e for e in parse_baseline(BASELINE.read_text()) if DYNAMIC_BASE_CLASS.search(e)] == []


# app/billing/ under its strict flags (#860): annotated, never a baseline entry again
def test_the_baseline_holds_no_billing_entry():
    assert [e for e in parse_baseline(BASELINE.read_text()) if e.startswith("app/billing/")] == []


def test_a_documents_model_is_a_documents_model_with_any_document_fields():
    from app.api.common import DocumentsModel, TmfModel, documents_model

    model = documents_model("ExampleDocuments", "TMF000", ("contactMedium",))
    assert issubclass(model, DocumentsModel) and issubclass(model, TmfModel)
    sent = model.model_validate({"contactMedium": [{"mediumType": "email"}]})
    assert sent.contact_medium == [{"mediumType": "email"}]
    assert "DocumentsModel" not in str(model.model_json_schema())


def test_present_passes_a_dict_or_tuple_row_and_raises_for_none():
    from app.repository._sql import present

    assert present({"id": 1}) == {"id": 1}
    assert present((7,))[0] == 7
    with pytest.raises(LookupError, match="bill not found"):
        present(None, "bill")


if __name__ == "__main__":
    # make lint runs the check alone: no pytest, so it need not wait for the test lock
    sys.exit(main(sys.argv[1:]))
