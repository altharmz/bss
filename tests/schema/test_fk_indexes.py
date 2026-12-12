"""Every foreign key without a covering index is in tests/schema/fk-unindexed.txt, with a reason.

An unindexed foreign key makes every DELETE or key UPDATE of the parent row scan the child
table, and so does every join from parent to child. The set found after `alembic upgrade
head` must equal the file's set: a new unindexed foreign key fails, and so does a line
that no longer matches one (#680, docs/decisions/data-model.md, "Foreign keys without an
index").

A foreign key is covered by an index on its table (not an expression index; a partial one
only when its predicate is nothing but `<fk column> IS NOT NULL`) when the index's leading
columns are
- the foreign key's columns, in any order, or
- some of them, whose referenced parent columns are a unique key of the parent: equality
  on them already finds exactly one parent's children. The same-account composites
  (`billing_account_id, customer_bill_id -> customer_bill`) are covered by an index on
  `customer_bill_id`, since the bill's id alone is its primary key.
Partitioned tables are checked on the parent (its partitions inherit both the foreign key
and the index).
"""

import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.smoke

ALLOWLIST = Path(__file__).resolve().parent / "fk-unindexed.txt"

FOREIGN_KEYS = """
SELECT c.conrelid, c.conrelid::regclass::text, c.confrelid, c.confrelid::regclass::text,
       c.conkey::int[], c.confkey::int[],
       ARRAY(SELECT a.attname::text FROM unnest(c.conkey) k
             JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = k)
FROM pg_constraint c JOIN pg_class r ON r.oid = c.conrelid
WHERE c.contype = 'f' AND NOT r.relispartition
  AND r.relnamespace = 'public'::regnamespace
"""

INDEXES = """
SELECT i.indrelid, (i.indkey::int2[])::int[], i.indisunique,
       pg_get_expr(i.indpred, i.indrelid),
       ARRAY(SELECT a.attname::text FROM unnest(i.indkey::int2[]) k
             JOIN pg_attribute a ON a.attrelid = i.indrelid AND a.attnum = k)
FROM pg_index i JOIN pg_class t ON t.oid = i.indrelid
WHERE t.relnamespace = 'public'::regnamespace AND NOT t.relispartition
"""

NOT_NULL = re.compile(r"^\(*(\w+) IS NOT NULL\)*$")


def _predicate_columns(predicate: str | None) -> set[str] | None:
    """The columns a partial index requires to be not null; None for any other predicate."""
    if predicate is None:
        return set()
    columns = set()
    for term in predicate.split(" AND "):
        match = NOT_NULL.match(term.strip())
        if not match:
            return None
        columns.add(match.group(1))
    return columns


def _leading(key: list[int], fk_columns: set[int]) -> set[int]:
    """The index's longest leading run of the foreign key's columns."""
    run = set()
    for attnum in key:
        if attnum not in fk_columns:
            break
        run.add(attnum)
    return run


def unindexed(conn) -> set[str]:
    """`table.col[,col] -> parent` for every foreign key no index covers."""
    indexes: dict[int, list[tuple[list[int], bool, set[str] | None, set[str]]]] = {}
    for table, key, unique, predicate, names in conn.execute(INDEXES):
        indexes.setdefault(table, []).append(
            (key, unique, _predicate_columns(predicate), set(names))
        )

    def unique_keys(table: int) -> list[set[int]]:
        return [
            set(key)
            for key, unique, required, _ in indexes.get(table, [])
            if unique and required == set() and 0 not in key
        ]

    found = set()
    for child, child_name, parent, parent_name, conkey, confkey, names in conn.execute(
        FOREIGN_KEYS
    ):
        to_parent = dict(zip(conkey, confkey, strict=True))
        covered = False
        for key, _, required, _ in indexes.get(child, []):
            if required is None or not required <= set(names):
                continue
            run = _leading(key, set(conkey))
            if not run:
                continue
            referenced = {to_parent[attnum] for attnum in run}
            if run == set(conkey) or any(u <= referenced for u in unique_keys(parent)):
                covered = True
                break
        if not covered:
            found.add(f"{child_name}.{','.join(sorted(names))} -> {parent_name}")
    return found


def allowlisted() -> dict[str, str]:
    """The file's entries and their reasons; an entry without a reason is an error."""
    entries = {}
    for number, line in enumerate(ALLOWLIST.read_text().splitlines(), start=1):
        if not line.strip() or line.startswith("#"):
            continue
        entry, _, reason = line.partition("#")
        assert reason.strip(), f"fk-unindexed.txt:{number} has no # reason: {line}"
        entries[entry.strip()] = reason.strip()
    return entries


def test_unindexed_foreign_keys_are_the_allowlisted_ones(db_conn):
    found = unindexed(db_conn)
    expected = set(allowlisted())
    new = sorted(found - expected)
    stale = sorted(expected - found)
    assert not new and not stale, (
        "tests/schema/fk-unindexed.txt is out of date.\n"
        + "".join(
            f"unindexed (add an index, or the line with a # reason): {line}\n" for line in new
        )
        + "".join(f"indexed or gone (remove the line): {line}\n" for line in stale)
    )


def test_a_new_unindexed_foreign_key_is_found(db_conn):
    # negative control, with the cases the rule distinguishes
    db_conn.execute(
        """
        CREATE TABLE fk_probe_parent (id int PRIMARY KEY, scope int NOT NULL,
                                      UNIQUE (scope, id));
        CREATE TABLE fk_probe_child (
            id int PRIMARY KEY, scope int NOT NULL, plain int, partial int, guarded int,
            expression int, composite int, inside int,
            FOREIGN KEY (plain) REFERENCES fk_probe_parent,
            FOREIGN KEY (partial) REFERENCES fk_probe_parent,
            FOREIGN KEY (guarded) REFERENCES fk_probe_parent,
            FOREIGN KEY (expression) REFERENCES fk_probe_parent,
            FOREIGN KEY (scope, composite) REFERENCES fk_probe_parent (scope, id),
            FOREIGN KEY (scope, inside) REFERENCES fk_probe_parent (scope, id));
        CREATE INDEX ON fk_probe_child (partial) WHERE partial > 0;
        CREATE INDEX ON fk_probe_child (guarded) WHERE guarded IS NOT NULL;
        CREATE INDEX ON fk_probe_child ((expression + 0));
        CREATE INDEX ON fk_probe_child (composite);
        CREATE INDEX ON fk_probe_child (id, inside);
        """
    )
    probe = {line for line in unindexed(db_conn) if line.startswith("fk_probe_")}
    assert probe == {
        "fk_probe_child.plain -> fk_probe_parent",
        "fk_probe_child.partial -> fk_probe_parent",  # a predicate other than IS NOT NULL
        "fk_probe_child.expression -> fk_probe_parent",
        "fk_probe_child.inside,scope -> fk_probe_parent",  # not the leading column
    }
