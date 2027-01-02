"""Usage from the network: storing a record once, matching it to a line, and following
the plan allowance (docs/decisions/usage.md).

Pure rules and the one `ingest` path the worker's feed and TMF635 POST share. The BSS
rates nothing here and enforces nothing: the network caps and throttles, the BSS shows
usage against what the network was told and notes the 80% and 100% marks.
"""

from dataclasses import dataclass
from datetime import date, datetime
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

import psycopg

from app.billing import data_pool
from app.ids import uuid7
from app.ordering import network as network_orders
from app.repository import data_pool as pool_repo
from app.repository import products
from app.repository import usage as repo
from app.repository._sql import Row

MIB = 1024 * 1024
THRESHOLDS = (80, 100)
UNITS = {"data": "bytes", "voice": "seconds", "sms": "messages"}


@dataclass(frozen=True)
class Incoming:
    network_record_id: str
    kind: str
    quantity: int
    event_at: datetime
    msisdn: str | None = None
    imsi: str | None = None
    roaming: bool = False
    throttled: bool = False
    product_id: UUID | None = None  # named by the caller (TMF635 POST): no matching
    international: bool = False  # a voice or SMS record to a non-US destination (#200)


# the profile characteristic of each zone's allowance, and its size in the record unit
ALLOWANCES: dict[tuple[str, str], tuple[str, int]] = {
    ("domestic", "data"): ("dataAllowanceMb", MIB),
    ("domestic", "voice"): ("voiceMinutes", 60),
    ("domestic", "sms"): ("smsCount", 1),
    ("roaming", "data"): ("roamingDataMb", MIB),
    ("roaming", "voice"): ("roamingMinutes", 60),
    ("roaming", "sms"): ("roamingSmsCount", 1),
    ("international", "voice"): ("internationalMinutes", 60),
}


def included(profile: dict[str, Any] | None) -> dict[tuple[str, str], int]:
    """The allowance of a profile per (zone, kind) in the record unit (0: nothing included,
    no threshold). Roaming usage counts only against the roaming allowances, international
    calls only against internationalMinutes (international SMS has none)."""
    profile = profile or {}
    out = repo.empty_totals()
    for key, (name, unit) in ALLOWANCES.items():
        out[key] = int(profile.get(name) or 0) * unit
    return out


def zone(row: Row) -> str:
    return repo.zone_of(row["kind"], row["roaming"], row.get("international", False))


def line_profile(conn: psycopg.Connection, product_id: UUID, day: date) -> dict[str, Any] | None:
    """What the network was last told for the line, else the offering's effective profile
    (a product that never got a command)."""
    told = repo.told_profile(conn, product_id)
    if told is not None:
        return told
    return network_orders.offering_profile(conn, products.offering_on(conn, product_id, day))


def ingest(
    conn: psycopg.Connection,
    incoming: Incoming,
    *,
    now: datetime,
    tz: ZoneInfo,
    uid: UUID | None = None,
    meta: dict[str, str | None] | None = None,
) -> tuple[Row, bool]:
    """Store the record once. Returns (row, created); a known network id returns the stored
    row untouched. A matched record is checked against the plan allowance. `uid` and
    `meta`: the id and `@baseType`/`@schemaLocation` a TMF635 client sent.

    The unique key is (network_record_id, event_date), so a resend with another date is
    found first by the id alone and treated as a replay. Two concurrent first inserts of one
    id with different dates can both be stored: an accepted race (usage.md, "Partitions")."""
    stored = repo.by_network_id(conn, incoming.network_record_id)
    if stored is not None:
        return stored, False
    if incoming.product_id is not None:
        product = repo.product_row(conn, incoming.product_id)
    else:
        day = incoming.event_at.astimezone(tz).date()
        product = repo.product_on(conn, incoming.msisdn, incoming.imsi, day)
    return store(conn, incoming, product, now=now, tz=tz, uid=uid, meta=meta)


def store(
    conn: psycopg.Connection,
    incoming: Incoming,
    product: Row | None,
    *,
    now: datetime,
    tz: ZoneInfo,
    uid: UUID | None = None,
    meta: dict[str, str | None] | None = None,
) -> tuple[Row, bool]:
    """`ingest` for a caller that has just looked the network id up, found nothing, and read
    the product (repo.product_row)."""
    day = incoming.event_at.astimezone(tz).date()
    row = repo.insert(
        conn,
        network_record_id=incoming.network_record_id,
        kind=incoming.kind,
        quantity=incoming.quantity,
        roaming=incoming.roaming,
        throttled=incoming.throttled,
        msisdn=incoming.msisdn,
        imsi=incoming.imsi,
        event_at=incoming.event_at,
        event_date=day,
        product=product,
        now=now,
        international=incoming.international,
        uid=uid,
        meta=meta,
    )
    if row is None:
        stored = repo.by_network_id(conn, incoming.network_record_id)
        assert stored is not None
        return stored, False
    if product is not None:
        check_thresholds(conn, row, now=now)
    return row, True


def ingest_batch(
    conn: psycopg.Connection, batch: list[Incoming], *, now: datetime, tz: ZoneInfo
) -> int:
    """The feed's path (#281): store a batch as `ingest` would store its records one after
    another, with a few statements for the batch instead of several per record. Returns how
    many records were new. A network id seen before (stored, or earlier in the batch) is a
    replay; the matching, the plan periods, the allowances and the thresholds are those of
    `ingest`, a threshold being noted at the record that reached it."""
    first: dict[str, Incoming] = {}
    for incoming in batch:
        first.setdefault(incoming.network_record_id, incoming)
    known = repo.known_network_ids(conn, list(first))
    fresh = [incoming for key, incoming in first.items() if key not in known]
    if not fresh:
        return 0
    days = [incoming.event_at.astimezone(tz).date() for incoming in fresh]
    lines = repo.products_on(
        conn,
        [(incoming.msisdn, incoming.imsi, day) for incoming, day in zip(fresh, days, strict=True)],
    )
    stored = repo.insert_many(
        conn,
        [
            {
                "id": uuid7(),
                "network_record_id": incoming.network_record_id,
                "kind": incoming.kind,
                "quantity": incoming.quantity,
                "roaming": incoming.roaming,
                "throttled": incoming.throttled,
                "msisdn": incoming.msisdn,
                "imsi": incoming.imsi,
                "event_at": incoming.event_at,
                "event_date": day,
                "product_id": None if line is None else line["product_id"],
                "billing_account_id": None if line is None else line["billing_account_id"],
                "status": "rejected" if line is None else "notRated",
                "rejection_reason": "noLine" if line is None else None,
                "international": incoming.international,
            }
            for incoming, day, line in zip(fresh, days, lines, strict=True)
        ],
        now,
    )
    _check_thresholds_of(conn, [row for row in stored if row["product_id"] is not None], now=now)
    return len(stored)


def _check_thresholds_of(conn: psycopg.Connection, records: list[Row], *, now: datetime) -> None:
    """`check_thresholds` for the batch's stored records, in their order."""
    pooled = _pooled_records(conn, [row for row in records if counts_in_pool(row)])
    _note_pool(conn, pooled, now=now)
    in_pool = {id(row) for row, _ in pooled}
    records = [row for row in records if id(row) not in in_pool]
    places = sorted({(row["product_id"], row["event_date"]) for row in records})
    if not places:
        return
    periods = repo.periods_of(conn, places)
    places = [place for place in places if place in periods]
    told = repo.told_profiles(conn, sorted({product_id for product_id, _ in places}))
    untold = [place for place in places if place[0] not in told]
    offerings = repo.offerings_on(conn, untold) if untold else {}
    by_offering = {
        offering_id: network_orders.offering_profile(conn, offering_id)
        for offering_id in set(offerings.values())
    }
    allowance = {
        place: included(told[place[0]] if place[0] in told else by_offering[offerings[place]])
        for place in places
    }
    # only the records whose kind has an allowance in their period can reach a threshold
    counted = []
    for row in records:
        place = (row["product_id"], row["event_date"])
        if place in periods and allowance[place][(zone(row), row["kind"])] > 0:
            period = periods[place]
            counted.append((row, (row["product_id"], period["period_start"], period["period_end"])))
    if not counted:
        return
    totals = repo.used_many(conn, sorted({key for _, key in counted}))
    # the totals hold the whole batch: walking it backwards gives each record the total
    # that `ingest` would have seen right after storing it
    reached = []
    for row, key in reversed(counted):
        pool = (zone(row), row["kind"])
        total = totals[key][pool]
        totals[key][pool] -= row["quantity"]
        limit = allowance[(row["product_id"], row["event_date"])][pool]
        reached.append((row, key, total, limit))
    for row, key, total, limit in reversed(reached):
        for pct in THRESHOLDS:
            if total * 100 >= limit * pct:
                repo.insert_threshold(
                    conn,
                    product_id=row["product_id"],
                    period_start=key[1],
                    period_end=key[2],
                    allowance=row["kind"],
                    threshold=pct,
                    record_id=row["id"],
                    used_amount=total,
                    included=limit,
                    now=now,
                    zone=zone(row),
                )


def counts_in_pool(record: Row) -> bool:
    """Only domestic data is pooled; voice, SMS and roaming stay per line."""
    return record["kind"] == "data" and zone(record) == "domestic"


def profiles(conn: psycopg.Connection):
    return data_pool.cached(lambda offering_id: network_orders.offering_profile(conn, offering_id))


def _pooled_records(
    conn: psycopg.Connection, records: list[Row]
) -> list[tuple[Row, data_pool.Pool]]:
    """The records (of `counts_in_pool`) whose line is a member of its account's pool on
    the record's date, with the pool, in their order."""
    if not records or not data_pool.pooled_offerings(conn):
        return []
    places = sorted({(row["billing_account_id"], row["event_date"]) for row in records})
    keys, found = data_pool.pools(conn, places, profiles(conn))
    out = []
    for row in records:
        key = keys.get((row["billing_account_id"], row["event_date"]))
        pool = None if key is None else found.get(key)
        if pool is not None and row["product_id"] in pool.members:
            out.append((row, pool))
    return out


def _note_pool(
    conn: psycopg.Connection, items: list[tuple[Row, data_pool.Pool]], *, now: datetime
) -> list[int]:
    """Note the 80% and 100% marks of each record's pool, once per account, pool period and
    threshold, as `ingest` would note them record by record; returns those noted now."""
    if not items:
        return []
    pools = {pool.key: pool for _, pool in items}
    totals = pool_repo.used(
        conn, sorted({(key, member) for key, pool in pools.items() for member in pool.members})
    )
    # the totals hold every record stored so far: walking back gives each record the total
    # right after it was stored
    seen = []
    for row, pool in reversed(items):
        seen.append((row, pool, totals[pool.key]))
        totals[pool.key] -= row["quantity"]
    reached = []
    for row, pool, total in reversed(seen):
        limit = pool.size_mb(row["event_date"]) * MIB
        if limit <= 0:
            continue
        for pct in THRESHOLDS:
            if total * 100 >= limit * pct and pool_repo.insert_threshold(
                conn,
                key=pool.key,
                threshold=pct,
                product_id=row["product_id"],
                record_id=row["id"],
                used_amount=total,
                included=limit,
                now=now,
            ):
                reached.append(pct)
    return reached


def check_thresholds(conn: psycopg.Connection, record: Row, *, now: datetime) -> list[int]:
    """Note the 80% and 100% marks the record's kind has now reached in its plan period, or
    in its account's data pool for a pool member's domestic data. Each is stored once per
    product (or account), period and kind; the thresholds reached now are returned."""
    if counts_in_pool(record):
        pooled = _pooled_records(conn, [record])
        if pooled:
            return _note_pool(conn, pooled, now=now)
    period = repo.period_of(conn, record["product_id"], record["event_date"])
    if period is None:
        return []
    allowance = included(line_profile(conn, record["product_id"], record["event_date"]))
    kind = record["kind"]
    pool = (zone(record), kind)
    limit = allowance[pool]
    if limit <= 0:
        return []  # no allowance in the record's zone: stored and counted, no threshold
    total = repo.used(conn, record["product_id"], period["period_start"], period["period_end"])
    reached = []
    for pct in THRESHOLDS:
        if total[pool] * 100 >= limit * pct and repo.insert_threshold(
            conn,
            product_id=record["product_id"],
            period_start=period["period_start"],
            period_end=period["period_end"],
            allowance=kind,
            threshold=pct,
            record_id=record["id"],
            used_amount=total[pool],
            included=limit,
            now=now,
            zone=pool[0],
        ):
            reached.append(pct)
    return reached


def _summary_pool(conn: psycopg.Connection, product_id: UUID, day: date) -> dict[str, Any] | None:
    """The domestic data entry of a pool member: the pool's used, included and remaining in
    the pool period, with the members live on `day`."""
    line = repo.product_row(conn, product_id)
    assert line is not None  # summary() found the line's period
    pool = data_pool.pool_on(conn, line["billing_account_id"], day, profiles(conn))
    if pool is None or product_id not in pool.members:
        return None
    used = pool_repo.used(conn, [(pool.key, member) for member in pool.members])[pool.key]
    limit = pool.size_mb(day) * MIB
    return {
        "kind": "data",
        "zone": "domestic",
        "unit": UNITS["data"],
        "used": used,
        "included": limit,
        "remaining": max(limit - used, 0),
        "percent": None if limit <= 0 else used * 100 // limit,
        "thresholds": pool_repo.thresholds(conn, pool.account_id, pool.start),
        "pooled": True,
        "pool": {
            "id": str(pool.account_id),
            "startDate": pool.start,
            "endDate": pool.end,
            "members": len(pool.live(day)),
        },
    }


def summary(conn: psycopg.Connection, product_id: UUID, day: date) -> dict[str, Any]:
    """Period totals, allowance and thresholds of a line on `day`. Without a plan period
    (not prepaid, or no grant covers the day) there is no period and no allowance."""
    period = repo.period_of(conn, product_id, day)
    if period is None:
        return {"period": None, "allowances": [], "throttled": False}
    start, end = period["period_start"], period["period_end"]
    profile = line_profile(conn, product_id, day) or {}
    limits = included(profile)
    total = repo.used(conn, product_id, start, end)
    marks: dict[tuple[str, str], list[int]] = {}
    for row in repo.thresholds(conn, product_id, start):
        marks.setdefault((row["zone"], row["allowance"]), []).append(row["threshold"])
    allowances = []
    for pool_zone in repo.ZONES:
        for kind, unit in UNITS.items():
            pool = (pool_zone, kind)
            limit, total_used = limits[pool], total[pool]
            if pool_zone != "domestic" and limit <= 0 and total_used <= 0:
                continue  # a roaming or international pool is listed when it has something
            allowances.append(
                {
                    "kind": kind,
                    "zone": pool_zone,
                    "unit": unit,
                    "used": total_used,
                    "included": limit,
                    "remaining": max(limit - total_used, 0),
                    "percent": None if limit <= 0 else total_used * 100 // limit,
                    "thresholds": marks.get(pool, []),
                    "pooled": False,
                    "pool": None,
                }
            )
    shared = _summary_pool(conn, product_id, day)
    if shared is not None:  # the domestic data entry is the account pool's
        allowances = [
            shared if (entry["zone"], entry["kind"]) == ("domestic", "data") else entry
            for entry in allowances
        ]
    cap = int(profile.get("dataCapMb") or 0) * MIB
    reported = repo.latest_throttled(conn, product_id, start, end)
    return {
        "period": {"startDate": start, "endDate": end},
        "allowances": allowances,
        "throttled": bool(reported) or (cap > 0 and total[("domestic", "data")] >= cap),
    }
