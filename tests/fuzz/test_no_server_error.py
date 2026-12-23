"""No operation answers a server error, whatever the request (#726).

A property-based run over every operation of the app's own OpenAPI document, on a
populated database, with the boundary values that found the 500s of the 2026-12-13 deep
analysis: strings past 255 characters and past the 2,704-byte B-tree entry, integers past
int4, bigint and 2**64, arrays nested past the parser's depth limit, bodies past the size
limit (#715, #716). The only check is the response status: below 500, except the 503s a
route answers on purpose (`INTENDED_503`).

Why not the schemathesis CLI or its pytest plugin: the app's OpenAPI declares no request
bodies (handlers read the TMF body themselves) and no `maxLength`, so a generator that
follows it never sends a body or a long string, and it cannot reach the ids of real rows.
Schemathesis is used as a library for what the document does declare (path, query and
header parameters); the rest comes from here:

- **Bodies** are mutations of a corpus: the bodies the demo seed sent while it populated
  the database (`tests/tmf_gaps.py` `populate`, which creates one of every resource), so
  most reach the database before a value goes wrong. An operation the seed never called
  gets a small JSON object built from common TMF attribute names.
- **Path parameters** are pinned to ids the seed used or a list returns, with an
  occasional generated one; **query strings** also come from the seed's list filters.
- **Boundary values** replace a few leaves of every body and query, chosen by hypothesis.
- **A fixed sweep** per operation sends what a generated JSON value cannot: a body nested
  100,000 levels deep, a body over the size limit, and list offsets past bigint.

The hypothesis seed changes daily (`seed_for_today`) and is printed with every failure;
`BSS_FUZZ_SEED=<n>` in the test container's environment replays a run
(`./scripts/task-compose run --rm -e BSS_FUZZ_SEED=<n> oneoff pytest tests/fuzz`). Marked
`slow`: the nightly run (`make test-all`) runs it, and by hand `make test-marked
MARKS=slow`. docs/decisions/harness.md, "The no-5xx fuzz".
"""

import json
import os
import random
import re
import string
import time
from collections import defaultdict
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from urllib.parse import parse_qsl, quote, unquote, urlsplit

import pytest
import schemathesis
from hypothesis import HealthCheck, Phase, given, settings
from hypothesis import seed as hypothesis_seed
from hypothesis import strategies as st

from tests import tmf_gaps

pytestmark = pytest.mark.slow

# Generated cases per operation; with the fixed sweep this keeps the test near three minutes
# on the workstation (docs/decisions/harness.md).
EXAMPLES = 12
# 503 on purpose: the billing status of a stale or failed run, the health of a down database
INTENDED_503 = frozenset({"GET /billing-status", "GET /healthz"})
SESSION = "/internal/v1/session"
CREDENTIALS = {"username": "i.petrova", "password": "test-password-123"}
WRITES = ("POST", "PUT", "PATCH")

# --- boundary values ------------------------------------------------------------------


def incompressible(length: int, alphabet: str = string.ascii_letters + string.digits) -> str:
    """A fixed string Postgres cannot compress: a repeated character would be stored in a
    few bytes and fit a B-tree entry at any length."""
    return "".join(random.Random(length).choices(alphabet, k=length))  # noqa: S311


LONG = incompressible(4_096)
BOUNDARY_STRINGS = (
    "",
    " ",
    "x" * 255,
    "x" * 256,
    incompressible(2_705),
    # 2,800 bytes in 1,400 characters: past a B-tree entry in UTF-8
    incompressible(1_400, "абвгдежзийклмнопрстуфхцчшщъыьэюя"),
    LONG,
    "9" * 40,
    "-1",
    "2026-02-30T25:61:00Z",
    "../../etc/passwd",
    "'; SELECT 1; --",
    "\u0000",
)
# strings of a corpus body the sweep makes long, at most
LONG_PER_OPERATION = 12
BOUNDARY_INTEGERS = (
    -1,
    0,
    2**31 - 1,
    2**31,
    2**63 - 1,
    2**63,
    2**64,
    -(2**63) - 1,
    10**40,
)
BOUNDARY_NUMBERS = (1e308, -1e308, 1e-320, 0.1, 123456789012345.678)
# Depths at and past the body parser's limit of 64 (app/api/deps.py check_json_depth)
NESTING = (2, 63, 64, 65, 200)
DEEP = 100_000
# Attribute names for operations without a corpus body
NAMES = (
    "name",
    "description",
    "@type",
    "id",
    "value",
    "amount",
    "unit",
    "status",
    "state",
    "reason",
    "username",
    "password",
    "role",
    "code",
    "quantity",
    "validFor",
    "relatedParty",
    "billingAccount",
)

JSON_LEAVES = (
    st.none()
    | st.booleans()
    | st.integers()
    | st.floats(allow_nan=False, allow_infinity=False)
    | st.text(max_size=20)
)
JSON_VALUES = st.recursive(
    JSON_LEAVES,
    lambda inner: (
        st.lists(inner, max_size=3) | st.dictionaries(st.text(max_size=8), inner, max_size=3)
    ),
    max_leaves=8,
)
GENERIC_BODY = st.dictionaries(
    st.sampled_from(NAMES) | st.text(max_size=10), JSON_VALUES, max_size=5
)


def boundary(value: Any) -> st.SearchStrategy[Any]:
    """A boundary replacement for `value`: of its own kind, or nested in arrays."""
    if isinstance(value, bool):
        own = st.sampled_from((None, "true", 2))
    elif isinstance(value, int):
        own = st.sampled_from(BOUNDARY_INTEGERS)
    elif isinstance(value, float):
        own = st.sampled_from(BOUNDARY_NUMBERS + BOUNDARY_INTEGERS)
    elif isinstance(value, str):
        own = st.sampled_from(BOUNDARY_STRINGS)
    else:
        own = st.sampled_from(BOUNDARY_STRINGS + BOUNDARY_INTEGERS)
    nested = st.sampled_from(NESTING).map(lambda depth: _nest(value, depth))
    return st.one_of(own, own, own, nested)


def _nest(value: Any, depth: int) -> Any:
    for _ in range(depth):
        value = [value]
    return value


def mutate(draw: Callable[[st.SearchStrategy[Any]], Any], value: Any, rate: int = 8) -> Any:
    """`value` with about one leaf in `rate` replaced by a boundary value, a key sometimes
    dropped or duplicated under a long name."""
    if isinstance(value, dict):
        out = {}
        for key, item in value.items():
            roll = draw(st.integers(0, rate * 4))
            if roll == 0:
                continue  # drop the attribute
            if roll == 1:
                out[key + "x" * 300] = item  # an unknown, long attribute name
            out[key] = mutate(draw, item, rate)
        return out
    if isinstance(value, list):
        return [mutate(draw, item, rate) for item in value]
    if draw(st.integers(0, rate - 1)) == 0:
        return draw(boundary(value))
    return value


# --- the corpus: what the seed sent ---------------------------------------------------


@dataclass
class Operation:
    method: str
    path: str  # the template, `/x/{id}`
    pattern: re.Pattern[str]
    params: tuple[str, ...]
    schemathesis: Any
    bodies: list[Any] = field(default_factory=list)
    queries: list[dict[str, str]] = field(default_factory=list)
    pins: list[dict[str, str]] = field(default_factory=list)

    @property
    def key(self) -> str:
        return f"{self.method} {self.path}"


def operations(doc: dict[str, Any]) -> list[Operation]:
    schema = schemathesis.openapi.from_dict(doc)
    found = []
    for result in schema.get_all_operations():
        op = result.ok()
        params = tuple(re.findall(r"{(\w+)}", op.path))
        regex = re.sub(
            r"{\w+}", "([^/]+)", re.escape(op.path).replace(r"\{", "{").replace(r"\}", "}")
        )
        found.append(Operation(op.method.upper(), op.path, re.compile(f"^{regex}$"), params, op))
    # a literal segment wins over a parameter: /billingRun/catchUp before /billingRun/{run_id}
    return sorted(found, key=lambda op: (len(op.params), -len(op.path)))


def match(ops: list[Operation], method: str, path: str) -> tuple[Operation, dict[str, str]] | None:
    for op in ops:
        if op.method == method and (hit := op.pattern.match(path)):
            return op, dict(zip(op.params, map(unquote, hit.groups()), strict=True))
    return None


@contextmanager
def recording(api: Any, ops: list[Operation]) -> Iterator[None]:
    """Record into `ops` the bodies, queries and path parameters of every request `api`
    sends that answers 2xx."""
    send = api.request

    def request(method: str, url: str, **kwargs: Any):
        response = send(method, url, **kwargs)
        parts = urlsplit(url)
        found = match(ops, method.upper(), parts.path)
        if found and response.status_code < 300:
            op, params = found
            if params and params not in op.pins:
                op.pins.append(params)
            if parts.query:
                op.queries.append(dict(parse_qsl(parts.query)))
            body = kwargs.get("json")
            if body is None and isinstance(kwargs.get("content"), str | bytes):
                try:
                    body = json.loads(kwargs["content"])
                except ValueError:
                    body = None
            if body is not None:
                op.bodies.append(body)
        return response

    api.request = request
    try:
        yield
    finally:
        api.request = send


def pin_from_lists(client: Any, ops: list[Operation]) -> None:
    """Ids for path parameters the seed never used: the first rows of the collection the
    parameter follows (`/x` for `/x/{id}`), one level at a time."""
    lists = {op.path: op for op in ops if op.method == "GET" and not op.path.endswith("}")}
    for op in sorted(ops, key=lambda op: len(op.params)):
        if not op.params or op.pins:
            continue
        pins: list[dict[str, str]] = [{}]
        for name in op.params:
            prefix = op.path.split("{" + name + "}")[0].rstrip("/")
            nxt = []
            for pinned in pins[:2]:
                if (collection := lists.get(prefix)) is None:
                    continue
                url = collection.path.format(**pinned) if collection.params else collection.path
                if not all(p in pinned for p in collection.params):
                    continue
                response = client.get(f"{url}?limit=2")
                items = response.json() if response.status_code == 200 else []
                for item in items if isinstance(items, list) else []:
                    if isinstance(item, dict) and isinstance(item.get("id"), str):
                        nxt.append({**pinned, name: item["id"]})
            if not nxt:
                break
            pins = nxt
        else:
            op.pins = pins


def _segment(path: str, name: str) -> str:
    """The literal segment before `{name}`: `billingAccount` for `/x/billingAccount/{id}`."""
    return path.split("{" + name + "}")[0].rstrip("/").rsplit("/", 1)[-1]


def share_pins(ops: list[Operation]) -> None:
    """Ids for the rest: the same resource under another base path (`/internal/v1/
    billingAccount/{account_id}` and TMF666's), else any id of a parameter of that name."""
    by_segment: dict[tuple[str, str], list[str]] = defaultdict(list)
    by_name: dict[str, list[str]] = defaultdict(list)
    for op in ops:
        for pinned in op.pins:
            for name, value in pinned.items():
                by_segment[(_segment(op.path, name), name)].append(value)
                by_name[name].append(value)
    for op in ops:
        if not op.params or op.pins:
            continue
        found = [by_segment.get((_segment(op.path, n), n)) or by_name.get(n) for n in op.params]
        if all(found):
            op.pins = [
                {
                    name: values[i % len(values)]
                    for name, values in zip(op.params, found, strict=True)
                }
                for i in range(2)
            ]


SERVER_SET = ("id", "href", "@baseType", "@schemaLocation", "lastUpdate", "creationDate")


def borrow_bodies(client: Any, ops: list[Operation]) -> None:
    """Bodies for writes the seed never sent: a PATCH or PUT takes the POST bodies of its
    collection and each attribute of the row it changes as a patch of its own; a POST
    takes a listed row without its server-set attributes."""
    by_key = {op.key: op for op in ops}
    for op in ops:
        if op.method not in WRITES or op.bodies:
            continue
        if op.method == "POST":
            listed = client.get(f"{op.path}?limit=2") if not op.params else None
            if listed is not None and listed.status_code == 200 and isinstance(listed.json(), list):
                op.bodies = [
                    {k: v for k, v in row.items() if k not in SERVER_SET}
                    for row in listed.json()
                    if isinstance(row, dict)
                ]
            continue
        collection = op.path.rsplit("/{", 1)[0]
        if (post := by_key.get(f"POST {collection}")) is not None:
            op.bodies = list(post.bodies)
        if op.pins and f"GET {op.path}" in by_key:
            row = client.get(fill(op, op.pins[0]))
            if row.status_code == 200 and isinstance(row.json(), dict):
                op.bodies += [{k: v} for k, v in row.json().items() if k not in SERVER_SET]


# --- sending ------------------------------------------------------------------------


@dataclass
class Failure:
    op: str
    status: int
    request: str
    response: str

    def __str__(self) -> str:
        return f"{self.op} -> {self.status}\n  request: {self.request}\n  response: {self.response}"


class Runner:
    def __init__(self, client: Any, conn: Any) -> None:
        self.client = client
        self.conn = conn
        self.failures: list[Failure] = []
        self.sent = 0

    def sign_in(self) -> None:
        response = self.client.post(SESSION, json=CREDENTIALS)
        if response.status_code == 429:
            # the cases used up the sign-in throttle, and the test clock never moves on
            self.conn.execute("DELETE FROM sign_in_attempt")
            self.conn.commit()
            response = self.client.post(SESSION, json=CREDENTIALS)
        assert response.status_code == 200, response.text

    def send(
        self,
        op: Operation,
        path: str,
        *,
        query: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        body: Any = None,
        content: bytes | None = None,
    ) -> None:
        kwargs: dict[str, Any] = {"params": query or {}, "headers": dict(headers or {})}
        if content is not None:
            kwargs["content"] = content
            kwargs["headers"]["Content-Type"] = "application/json"
        elif body is not None:
            kwargs["content"] = json.dumps(body, default=str).encode()  # str: a Decimal
            content_type = (
                "application/merge-patch+json" if op.method == "PATCH" else "application/json"
            )
            kwargs["headers"]["Content-Type"] = content_type
        response = self.client.request(op.method, path, **kwargs)
        self.sent += 1
        if response.status_code == 401:
            self.sign_in()  # the case signed out or changed the password: sign in again
        if response.status_code >= 500 and not (
            response.status_code == 503 and op.key in INTENDED_503
        ):
            shown = (
                content[:200].decode(errors="replace") + "..."
                if content
                else json.dumps(body, default=str)
            )
            self.failures.append(
                Failure(
                    op.key,
                    response.status_code,
                    f"{op.method} {path} query={kwargs['params']!r} body={shown[:600]}",
                    response.text[:300],
                )
            )


def fill(op: Operation, values: dict[str, Any]) -> str:
    return op.path.format(**{name: quote(str(values[name]), safe="") for name in op.params})


def run_generated(runner: Runner, op: Operation, run_seed: int) -> None:
    pins = st.sampled_from(op.pins) if op.pins else st.just({})
    bodies = st.sampled_from(op.bodies) if op.bodies else GENERIC_BODY
    queries = st.sampled_from(op.queries) if op.queries else st.just({})

    @hypothesis_seed(run_seed)
    @settings(
        max_examples=EXAMPLES,
        deadline=None,
        database=None,
        phases=[Phase.generate],
        suppress_health_check=list(HealthCheck),
    )
    @given(data=st.data())
    def case(data: Any) -> None:
        generated = data.draw(op.schemathesis.as_strategy())
        draw = data.draw
        params = dict(generated.path_parameters or {})
        if op.params and draw(st.integers(0, 9)) > 0:  # mostly a real row
            params.update(draw(pins))
        params = {name: params.get(name, "x") for name in op.params}
        if params and draw(st.integers(0, 4)) == 0:
            name = draw(st.sampled_from(sorted(params)))
            params[name] = draw(boundary(params[name]).filter(lambda v: not isinstance(v, list)))
        query = {**draw(queries), **dict(generated.query or {})}
        if op.method == "GET" and draw(st.integers(0, 3)) == 0:
            query[draw(st.sampled_from(("offset", "limit")))] = draw(st.integers(-5, 2**64))
        query = mutate(draw, query, rate=4)
        headers = {
            name: str(value)
            for name, value in dict(generated.headers or {}).items()
            if name.lower() not in ("cookie", "content-type", "content-length", "x-bss-request")
            and name.lower().startswith(("if-", "idempotency", "x-"))
        }
        body = mutate(draw, draw(bodies)) if op.method in WRITES else None
        runner.send(op, fill(op, params), query=query, headers=headers, body=body)

    case()


def long_strings(value: Any) -> Iterator[Any]:
    """`value` once for each string in it, with that string replaced by 4,096 characters."""
    if isinstance(value, str):
        yield LONG
    elif isinstance(value, dict):
        for key, item in value.items():
            for replaced in long_strings(item):
                yield {**value, key: replaced}
    elif isinstance(value, list):
        for i, item in enumerate(value):
            for replaced in long_strings(item):
                yield [*value[:i], replaced, *value[i + 1 :]]


def run_sweep(runner: Runner, op: Operation) -> None:
    """The fixed boundary requests a generated JSON value cannot express."""
    params = op.pins[0] if op.pins else {name: "x" for name in op.params}
    path = fill(op, params)
    if op.method in WRITES:
        deep = b'{"name": ' + b"[" * DEEP + b"]" * DEEP + b"}"
        runner.send(op, path, content=deep)
        runner.send(op, path, content=b'{"name": "' + b"x" * (2 * 1024 * 1024) + b'"}')
        # every string of the first corpus body past a B-tree entry, one at a time
        if op.bodies:
            for body in list(long_strings(op.bodies[0]))[:LONG_PER_OPERATION]:
                runner.send(op, path, body=body)
    if op.method == "GET" and not op.path.endswith("}"):
        for value in (2**63, 2**64, 10**40):
            runner.send(op, path, query={"offset": value})
            runner.send(op, path, query={"limit": value})


def seed_for_today() -> int:
    return int(os.environ.get("BSS_FUZZ_SEED") or datetime.now(UTC).strftime("%Y%m%d"))


def order(op: Operation) -> tuple[int, str]:
    """Reads first, writes next, deletes last, so a deleted row does not hide the rest; the
    session operations at the very end."""
    rank = {"GET": 0, "POST": 1, "PUT": 1, "PATCH": 1, "DELETE": 2}.get(op.method, 1)
    return (3 if op.path.startswith(SESSION) else rank, op.key)


def test_no_operation_answers_a_server_error(api, db_conn):
    from app.main import app

    run_seed = seed_for_today()
    started = time.monotonic()
    ops = operations(app.openapi())
    with recording(api, ops):
        tmf_gaps.populate(api)
    populated = time.monotonic()
    runner = Runner(api.client, db_conn)
    pin_from_lists(api.client, ops)
    share_pins(ops)
    borrow_bodies(api.client, ops)
    for op in sorted(ops, key=order):
        run_sweep(runner, op)
        run_generated(runner, op, run_seed)
    print(
        f"no-5xx fuzz: seed {run_seed} (BSS_FUZZ_SEED), {len(ops)} operations,"
        f" {runner.sent} requests, populate {populated - started:.0f} s,"
        f" cases {time.monotonic() - populated:.0f} s;"
        f" {sum(1 for op in ops if op.bodies)} with a corpus body,"
        f" {sum(1 for op in ops if op.params and not op.pins)} parametrised without an id"
    )
    assert len(ops) > 300  # every operation of the app's document, not a filtered few
    assert not runner.failures, report(run_seed, runner.failures)


def report(run_seed: int, failures: list[Failure]) -> str:
    """Each failing operation once, with its count and first failing request."""
    by_op: dict[str, list[Failure]] = defaultdict(list)
    for failure in failures:
        by_op[failure.op].append(failure)
    lines = [
        f"{len(failures)} server errors in {len(by_op)} operations, seed {run_seed}"
        f" (rerun with BSS_FUZZ_SEED={run_seed}):"
    ]
    lines += [f"[{len(found)}x] {found[0]}" for found in by_op.values()]
    return "\n".join(lines)
