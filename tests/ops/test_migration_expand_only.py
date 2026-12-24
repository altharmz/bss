"""New migrations are expand-only (#712): the serving release runs on the schema they leave.

scripts/deploy.sh migrates while the previous release still serves and only then runs
`up -d`, so for that window the old code runs on the new schema; a rollback runs the old
release on whatever schema the downgrade leaves. A migration's upgrade therefore must not
take away what the previous release reads or writes: no `drop_column`, `drop_table`,
`drop_constraint`, `rename_table`, no `alter_column` that renames (`new_column_name=`) or
sets `nullable=False`, and no SQL string with `DROP` (but `DROP NOT NULL` and `DROP INDEX`,
which relax), `RENAME` or `SET NOT NULL`. A statement marked `# contract: <reason>` (on one
of its lines or the comment line directly above it) is the contract step of an
expand/contract change: the reason says why the previous release no longer needs it.

A static scan of the migration sources, not a database run: the module minus `downgrade()`
and docstrings, so the module-level SQL constants the upgrade runs count too. Migrations up
to BASELINE were on master before the check and are not scanned.
docs/decisions/infra.md "Expand-only migrations".
"""

import ast
import io
import re
import sys
import tokenize
from dataclasses import dataclass
from pathlib import Path

import pytest

pytestmark = pytest.mark.smoke

ROOT = Path(__file__).resolve().parents[2]
VERSIONS = ROOT / "alembic" / "versions"
# The head when the check came in (#712): this and every earlier revision is not scanned.
BASELINE = 121

CONTRACT_OPS = {"drop_column", "drop_table", "drop_constraint", "rename_table"}
# DROP, except DROP NOT NULL / DROP INDEX (they relax: the old release still works)
SQL = re.compile(r"\bDROP\b(?!\s+(?:NOT\s+NULL|INDEX)\b)|\bRENAME\b|\bSET\s+NOT\s+NULL\b", re.I)
MARKER = re.compile(r"#\s*contract:\s*\S")


@dataclass(frozen=True)
class Finding:
    line: int
    what: str


def _docstrings(tree: ast.Module) -> set[int]:
    """The ids of the docstring nodes of the module and its functions and classes."""
    found = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Module | ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            body = node.body
            if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
                found.add(id(body[0].value))
    return found


def _scanned(tree: ast.Module) -> list[ast.AST]:
    """Every node outside `downgrade()`."""
    nodes: list[ast.AST] = []
    stack: list[ast.AST] = [tree]
    while stack:
        node = stack.pop()
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and node.name == "downgrade":
            continue
        nodes.append(node)
        stack.extend(ast.iter_child_nodes(node))
    return nodes


def _op_finding(call: ast.Call) -> str | None:
    func = call.func
    name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", None)
    if name in CONTRACT_OPS:
        return f"{name}()"
    if name == "alter_column":
        for keyword in call.keywords:
            if keyword.arg == "new_column_name":
                return "alter_column(new_column_name=...) renames a column"
            if (
                keyword.arg == "nullable"
                and isinstance(keyword.value, ast.Constant)
                and keyword.value.value is False
            ):
                return "alter_column(nullable=False)"
    return None


def _statement_span(tree: ast.Module, line: int) -> tuple[int, int]:
    """The lines of the innermost statement that holds `line`."""
    spans = [
        (node.lineno, node.end_lineno)
        for node in ast.walk(tree)
        if isinstance(node, ast.stmt)
        and node.end_lineno is not None
        and node.lineno <= line <= node.end_lineno
    ]
    return min(spans, key=lambda span: span[1] - span[0], default=(line, line))


def findings(source: str) -> list[Finding]:
    """The contract steps in a migration's source that carry no `# contract:` marker."""
    tree = ast.parse(source)
    lines = source.splitlines()
    docstrings = _docstrings(tree)
    raw: list[Finding] = []
    for node in _scanned(tree):
        if isinstance(node, ast.Call) and (what := _op_finding(node)):
            raw.append(Finding(node.lineno, what))
        elif (
            isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and id(node) not in docstrings
        ) or isinstance(node, ast.JoinedStr):
            end = node.end_lineno or node.lineno
            for number in range(node.lineno, end + 1):
                if found := SQL.search(lines[number - 1]):
                    raw.append(Finding(number, f"SQL {found.group(0).upper()}"))
    comments: dict[int, str] = {}
    for token in tokenize.generate_tokens(io.StringIO(source).readline):
        if token.type == tokenize.COMMENT:
            comments[token.start[0]] = token.string
    marked = {n for n, text in comments.items() if MARKER.search(text)}
    result = []
    for finding in sorted(set(raw), key=lambda f: (f.line, f.what)):
        first, last = _statement_span(tree, finding.line)
        span = set(range(first, last + 1))
        above = first - 1
        if above in marked and lines[above - 1].lstrip().startswith("#"):
            span.add(above)
        if not span & marked:
            result.append(finding)
    return result


def _revision(source: str) -> str | None:
    """The `revision = "..."` of a migration (annotated or not)."""
    for node in ast.parse(source).body:
        if isinstance(node, ast.Assign):
            targets, value = node.targets, node.value
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            targets, value = [node.target], node.value
        else:
            continue
        named = any(isinstance(t, ast.Name) and t.id == "revision" for t in targets)
        if named and isinstance(value, ast.Constant):
            return str(value.value)
    return None


def checked(source: str) -> bool:
    """Whether a migration is after the baseline (a revision that is no number always is)."""
    revision = _revision(source)
    return not (revision and revision.isdigit() and int(revision) <= BASELINE)


def offenders() -> list[str]:
    """Every unmarked contract step in a migration after the baseline, as path:line: what."""
    files = sorted(VERSIONS.glob("*.py"))
    assert len(files) >= BASELINE, "the scan found suspiciously few migrations"
    found = []
    for path in files:
        source = path.read_text()
        if checked(source):
            found += [f"{path.relative_to(ROOT)}:{f.line}: {f.what}" for f in findings(source)]
    return found


MIGRATION = '''"""A migration."""
from alembic import op
import sqlalchemy as sa

revision = "0200"
down_revision = "0199"

{upgrade}

def downgrade() -> None:
    op.drop_column("customer", "nickname")
    op.execute("ALTER TABLE customer DROP COLUMN nickname")
'''


def migration(upgrade: str) -> str:
    return MIGRATION.format(upgrade=upgrade)


EXPAND = """
CHECK = "ALTER TABLE customer ALTER COLUMN nickname DROP NOT NULL"

def upgrade() -> None:
    \"\"\"Drop nothing: a docstring may say drop.\"\"\"
    op.add_column("customer", sa.Column("nickname", sa.Text()))
    op.alter_column("customer", "nickname", nullable=True)
    op.create_index("customer_nickname_idx", "customer", ["nickname"])
    op.execute("DROP INDEX IF EXISTS customer_old_idx")
    op.execute(CHECK)
"""


def test_an_expand_only_migration_passes():
    assert findings(migration(EXPAND)) == []


@pytest.mark.parametrize(
    ("upgrade", "what"),
    [
        ('op.drop_column("customer", "nickname")', "drop_column()"),
        ('op.drop_table("customer_note")', "drop_table()"),
        ('op.drop_constraint("customer_check", "customer")', "drop_constraint()"),
        ('op.rename_table("customer_note", "note")', "rename_table()"),
        ('batch.drop_column("nickname")', "drop_column()"),
        (
            'op.alter_column("customer", "nick", new_column_name="nickname")',
            "alter_column(new_column_name=...) renames a column",
        ),
        ('op.alter_column("customer", "nickname", nullable=False)', "alter_column(nullable=False)"),
        ('op.execute("ALTER TABLE customer DROP COLUMN nickname")', "SQL DROP"),
        ('op.execute("drop table customer_note")', "SQL DROP"),
        ('op.execute("ALTER TABLE customer RENAME COLUMN nick TO nickname")', "SQL RENAME"),
        ('op.execute(f"ALTER TABLE {TABLE} ALTER COLUMN x SET NOT NULL")', "SQL SET NOT NULL"),
        ('op.get_bind().execute(sa.text("DROP TABLE customer_note"))', "SQL DROP"),
    ],
)
def test_a_contract_step_without_the_marker_fails(upgrade, what):
    source = migration(f"def upgrade() -> None:\n    {upgrade}\n")
    assert findings(source) == [Finding(9, what)]


def test_sql_in_a_module_constant_counts():
    source = migration('SQL = """\n    ALTER TABLE customer\n        DROP COLUMN nickname\n"""\n')
    assert findings(source) == [Finding(10, "SQL DROP")]


@pytest.mark.parametrize(
    "upgrade",
    [
        'op.drop_column("customer", "nickname")  # contract: unread since 0190 (#900)',
        '# contract: unread since 0190 (#900)\n    op.drop_column("customer", "nickname")',
        'op.execute(\n        "ALTER TABLE customer DROP COLUMN nickname"\n    )  # contract: gone',
    ],
)
def test_a_contract_step_with_the_marker_passes(upgrade):
    assert findings(migration(f"def upgrade() -> None:\n    {upgrade}\n")) == []


@pytest.mark.parametrize(
    "upgrade",
    [
        'op.drop_column("customer", "nickname")  # contract:',
        'op.drop_column("customer", "nickname")  # contracted: no',
        '# contract: the other statement\n    op.add_column("customer", sa.Column("x", sa.Text()))'
        '\n    op.drop_column("customer", "nickname")',
    ],
)
def test_a_marker_without_a_reason_or_elsewhere_does_not_count(upgrade):
    assert findings(migration(f"def upgrade() -> None:\n    {upgrade}\n")) != []


def test_a_marker_inside_the_sql_text_does_not_count():
    upgrade = 'op.execute("""\n        DROP TABLE x  # contract: not a comment\n    """)'
    assert findings(migration(f"def upgrade() -> None:\n    {upgrade}\n")) != []


def test_the_baseline_and_earlier_are_not_checked():
    assert not checked('revision = "0121"\n')
    assert not checked('revision: str = "0007"\n')
    assert checked('revision = "0122"\n')
    assert checked('revision = "a1b2c3"\n')


def test_every_migration_after_the_baseline_is_expand_only():
    assert offenders() == [], MESSAGE + str(offenders())


MESSAGE = (
    "a migration takes away what the serving release may still use; make it expand-only"
    " or mark the contract step `# contract: <why the previous release no longer needs it>`"
    " (docs/decisions/infra.md, Expand-only migrations): "
)


if __name__ == "__main__":
    # make lint / make migration-check run the scan alone: no pytest, so no test lock
    found = offenders()
    print(MESSAGE + "\n  " + "\n  ".join(found) if found else "every new migration is expand-only")
    sys.exit(1 if found else 0)
