"""The schema conventions hold after `alembic upgrade head` (#725).

- every table has a primary key;
- no column is `timestamp without time zone`, `real` or `double precision` (instants are
  `timestamptz`, money and quantities `numeric`);
- every `numeric` column has a scale (`numeric(12,2)` for money).

A break is allowed only as a line of tests/schema/conventions-allow.txt with a `# reason`;
the set found must equal the file's set, so a new break fails and so does a stale line
(docs/decisions/data-model.md, "Schema conventions"). Partitions are checked on their
parent; they inherit its columns and primary key.
"""

from pathlib import Path

import pytest

pytestmark = pytest.mark.smoke

ALLOWLIST = Path(__file__).resolve().parent / "conventions-allow.txt"

NO_PRIMARY_KEY = """
SELECT t.relname || ' (no primary key)'
FROM pg_class t
WHERE t.relnamespace = 'public'::regnamespace AND t.relkind IN ('r', 'p')
  AND NOT t.relispartition
  AND NOT EXISTS (SELECT FROM pg_constraint c WHERE c.conrelid = t.oid AND c.contype = 'p')
"""

BAD_COLUMNS = """
SELECT t.relname || '.' || a.attname || ' (' || format_type(a.atttypid, a.atttypmod) || ')'
FROM pg_attribute a
JOIN pg_class t ON t.oid = a.attrelid
WHERE t.relnamespace = 'public'::regnamespace AND t.relkind IN ('r', 'p')
  AND NOT t.relispartition AND a.attnum > 0 AND NOT a.attisdropped
  AND (a.atttypid IN ('timestamp'::regtype, 'real'::regtype, 'double precision'::regtype,
                      'timestamp[]'::regtype, 'real[]'::regtype, 'double precision[]'::regtype)
       OR (a.atttypid IN ('numeric'::regtype, 'numeric[]'::regtype) AND a.atttypmod = -1))
"""


def breaks(conn) -> set[str]:
    """`table (no primary key)` and `table.column (type)` for every break of a convention."""
    return {row[0] for query in (NO_PRIMARY_KEY, BAD_COLUMNS) for row in conn.execute(query)}


def allowlisted() -> dict[str, str]:
    """The file's entries and their reasons; an entry without a reason is an error."""
    entries = {}
    for number, line in enumerate(ALLOWLIST.read_text().splitlines(), start=1):
        if not line.strip() or line.startswith("#"):
            continue
        entry, _, reason = line.partition("#")
        assert reason.strip(), f"conventions-allow.txt:{number} has no # reason: {line}"
        entries[entry.strip()] = reason.strip()
    return entries


def test_the_schema_breaks_no_convention_but_the_allowlisted(db_conn):
    found = breaks(db_conn)
    expected = set(allowlisted())
    new = sorted(found - expected)
    stale = sorted(expected - found)
    assert not new and not stale, (
        "tests/schema/conventions-allow.txt is out of date.\n"
        + "".join(f"breaks a convention (fix it, or the line with a # reason): {b}\n" for b in new)
        + "".join(f"fixed or gone (remove the line): {line}\n" for line in stale)
    )


def test_a_break_of_each_convention_is_found(db_conn):
    # negative control: one throwaway table per rule, and one that keeps them all
    db_conn.execute(
        """
        CREATE TABLE conv_probe_no_pk (id int);
        CREATE TABLE conv_probe_cols (
            id int PRIMARY KEY, naive timestamp, naive_list timestamp[], single real,
            double double precision, unscaled numeric, unscaled_list numeric[],
            money numeric(12,2), instant timestamptz, whole numeric(10), counted bigint);
        CREATE TABLE conv_probe_parted (id int, at timestamptz, PRIMARY KEY (id, at))
            PARTITION BY RANGE (at);
        CREATE TABLE conv_probe_parted_1 PARTITION OF conv_probe_parted
            FOR VALUES FROM ('2026-01-01') TO ('2027-01-01');
        CREATE TABLE conv_probe_ok (id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
                                    amount numeric(12,2), at timestamptz);
        """
    )
    probe = {b for b in breaks(db_conn) if b.startswith("conv_probe_")}
    assert probe == {
        "conv_probe_no_pk (no primary key)",
        "conv_probe_cols.naive (timestamp without time zone)",
        "conv_probe_cols.naive_list (timestamp without time zone[])",
        "conv_probe_cols.single (real)",
        "conv_probe_cols.double (double precision)",
        "conv_probe_cols.unscaled (numeric)",
        "conv_probe_cols.unscaled_list (numeric[])",
    }
