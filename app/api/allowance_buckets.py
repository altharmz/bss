"""Current funded allowances projected from the same summary as the usage screens."""

from decimal import Decimal
from itertools import groupby
from operator import itemgetter
from zoneinfo import ZoneInfo

from app.api.account import account_href
from app.api.common import ref
from app.api.inventory import product_href
from app.api.resource_inventory import BASE as RESOURCE_BASE
from app.billing import bucket_keys, data_pool
from app.billing.core import midnight
from app.config import settings
from app.network import profile, usage
from app.repository import buckets
from app.repository import data_pool as pools
from app.repository import usage as records
from app.repository._sql import fetch_all

# accounts read per candidate query of the list without an account (#714)
ACCOUNT_PAGE = 50


def current(conn, day, base, account_id=None, *, first_page_only=False):
    """The buckets current on `day`, account by account (by account id): of `account_id`
    only, or of every account with a funded line, read ACCOUNT_PAGE accounts at a time so a
    page of the list costs the same whatever the number of funded lines."""
    if account_id is not None:
        yield from _accounts(conn, day, base, [account_id])
        return
    after = None
    while True:
        accounts = [
            row["billing_account_id"]
            for row in fetch_all(
                conn,
                """SELECT DISTINCT billing_account_id FROM funded_interval
                   WHERE period @> %s::date
                   AND (%s::uuid IS NULL OR billing_account_id > %s)
                   ORDER BY billing_account_id LIMIT %s""",
                (day, after, after, ACCOUNT_PAGE),
            )
        ]
        if not accounts:
            return
        yield from _accounts(conn, day, base, accounts)
        if first_page_only or len(accounts) < ACCOUNT_PAGE:
            return
        after = accounts[-1]


def _accounts(conn, day, base, accounts):
    candidates = fetch_all(
        conn,
        """SELECT p.id, p.name, p.billing_account_id FROM product p
           WHERE p.billing_account_id = ANY(%s::uuid[])
           AND EXISTS (SELECT 1 FROM funded_interval f
                       WHERE f.product_id = p.id AND f.period @> %s::date)
           ORDER BY p.billing_account_id, p.id""",
        (accounts, day),
    )
    if not candidates:
        return
    ids = [p["id"] for p in candidates]
    numbers = {n["product_id"]: n for n in buckets.numbers(conn, ids, day)}
    entries = _allowances(conn, day, accounts, ids)
    for _, products in groupby(candidates, key=itemgetter("billing_account_id")):
        yield from _account_buckets(base, products, numbers, entries)


def _allowances(conn, day, accounts, ids):
    """The allowance fields of usage.summary for a batch, without thresholds or caps."""
    places = [(pid, day) for pid in ids]
    periods = records.periods_of(conn, places)
    keys = {pid: (pid, p["period_start"], p["period_end"]) for (pid, _), p in periods.items()}
    totals = records.used_many(conn, list(keys.values()))
    told = records.told_profiles(conn, ids)
    offerings = records.offerings_on(conn, [place for place in places if place[0] not in told])
    cycles = pools.cycle_days(conn, accounts)
    pool_keys = [data_pool.period_key(aid, cycle, day) for aid, cycle in cycles.items()]
    lines = pools.lines(conn, pool_keys)
    offering_ids = set(offerings.values()) | {line["offering_id"] for line in lines}
    profiles = {
        row["id"]: profile.effective(row["spec_details"], row["offering_details"])
        for row in pools.network_offerings(conn, list(offering_ids))
        if profile.is_line(row["spec_details"])
    }
    by_account: dict = {aid: [] for aid in accounts}
    for line in lines:
        by_account[line["account_id"]].append(line)
    shared = {}
    for key in pool_keys:
        pool = data_pool.build(key, by_account[key[0]], profiles.get)
        if pool:
            for member in pool.members:
                shared[member] = pool
    used = pools.used(conn, [(pool.key, member) for member, pool in shared.items()])
    entries: dict = {}
    for pid, key in keys.items():
        limits = usage.included(told.get(pid) or profiles.get(offerings.get((pid, day))))
        entries[pid] = []
        for zone in records.ZONES:
            for kind in usage.UNITS:
                _, start, end = key
                limit = limits[zone, kind]
                spent = totals[key][zone, kind]
                pooled = (zone, kind) == ("domestic", "data") and pid in shared
                if pooled:
                    pool = shared[pid]
                    start, end = pool.start, pool.end
                    limit, spent = pool.size_mb(day) * usage.MIB, used[pool.key]
                if limit > 0:
                    entries[pid].append((zone, kind, start, end, pooled, max(limit - spent, 0)))
    return entries


def _account_buckets(base, candidates, numbers, entries):
    result = {}
    tz = ZoneInfo(settings.billing_tz)
    for product in candidates:
        pid, aid = product["id"], product["billing_account_id"]
        for zone, kind, start, end, pooled, remaining in entries.get(pid, []):
            owner = bucket_keys.pool_owner(aid) if pooled else bucket_keys.line_owner(pid)
            uid = bucket_keys.bucket_id(base, owner, start, zone, kind)
            if uid not in result:
                divisor, unit = {
                    "data": (usage.MIB, "MB"),
                    "voice": (60, "min"),
                    "sms": (1, "msg"),
                }[kind]
                remaining = Decimal(remaining) / divisor
                result[uid] = {
                    "id": uid,
                    "href": f"{base}/bucket/{uid}",
                    "@type": "Bucket",
                    "name": f"{zone} {kind}",
                    "usageType": kind,
                    "status": "active",
                    "remainingValue": {"amount": remaining, "units": unit},
                    "validFor": {
                        "startDateTime": midnight(start, tz),
                        "endDateTime": midnight(end, tz),
                    },
                    "isShared": pooled,
                    "product": [],
                    "logicalResource": [],
                    "partyAccount": ref(
                        "BillingAccount", account_href(aid), aid, ref_type="PartyAccountRef"
                    ),
                }
            body = result[uid]
            body["product"].append(ref("Product", product_href(pid), pid, product["name"]))
            if number := numbers.get(pid):
                nid = number["id"]
                body["logicalResource"].append(
                    ref("LogicalResource", f"{RESOURCE_BASE}/resource/{nid}", nid, number["name"])
                )
    return result.values()
