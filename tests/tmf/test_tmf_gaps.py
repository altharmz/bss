"""The TMF gap list (tests/tmf_gaps.py) equals tests/tmf-gaps.txt, line for line.

A closed gap must leave the file, and a new one cannot appear unnoticed. Rule: what the
vendored specs define is implemented (docs/decisions/tmf-api.md, "Following TMF").
The file's `# accepted deviations` section holds the gaps kept on purpose, each with its
reason; the probe still finds them, so they are locked the same way.
"""

from datetime import datetime, timedelta
from pathlib import Path

import pytest

from tests import apidata, timeline, tmf_gaps

GAPS_FILE = Path(__file__).resolve().parents[1] / "tmf-gaps.txt"
DEVIATIONS = "# accepted deviations"


def sections() -> tuple[list[str], list[str]]:
    """(open gaps, accepted deviations), comments and blank lines left out."""
    gaps: list[str] = []
    deviations: list[str] = []
    target = gaps
    for line in GAPS_FILE.read_text().splitlines():
        if line.startswith(DEVIATIONS):
            target = deviations
        elif line and not line.startswith("#"):
            target.append(line)
    return gaps, deviations


def recorded() -> list[str]:
    gaps, deviations = sections()
    return gaps + deviations


# the nested part seeds a history and probes every resource in it: marked slow (#424)
@pytest.mark.parametrize(
    "part",
    [
        pytest.param(part, marks=pytest.mark.slow) if part == tmf_gaps.NESTED else part
        for part in tmf_gaps.PARTS
    ],
)
def test_the_gap_list_is_the_recorded_one(api, db_conn, part):
    # in parts, so xdist runs them side by side (the whole probe took over a minute)
    found = tmf_gaps.gaps(api, part)
    if part == tmf_gaps.NESTED:  # on the short history, one billing run a day
        daily = db_conn.execute("SELECT count(*) FROM billing_run WHERE kind = 'daily'")
        assert daily.fetchone() == (tmf_gaps.SEED_DAYS,)
    expected = [line for line in recorded() if tmf_gaps.part_of(line) == part]
    closed = sorted(set(expected) - set(found))
    opened = sorted(set(found) - set(expected))
    assert not closed and not opened, (
        "tests/tmf-gaps.txt is out of date.\n"
        + "".join(f"closed (remove the line): {line}\n" for line in closed)
        + "".join(f"open (not recorded): {line}\n" for line in opened)
    )


def with_control(monkeypatch) -> None:
    """Make every spec schema define the control attribute, which nothing implements."""
    properties = tmf_gaps.properties

    def defining_control(api, schema, seen=frozenset()):
        found = properties(api, schema, seen)
        return {**found, tmf_gaps.CONTROL: {"type": "string"}} if found else found

    monkeypatch.setattr(tmf_gaps, "properties", defining_control)


def test_the_probe_finds_a_refused_attribute(api, monkeypatch):
    # negative control: an attribute the specs defined but the app refuses is reported,
    # at the top and nested. One operation is enough: the probe is the same for every
    # one, and the full probe never reports the control (it is not in tmf-gaps.txt, so
    # test_the_gap_list_is_the_recorded_one would fail).
    only = frozenset({"TMF676 POST /payment"})
    lines = tmf_gaps.probe_writes(api.client, only=only)
    assert not any(line.endswith(tmf_gaps.CONTROL) for line in lines)
    with_control(monkeypatch)
    lines = tmf_gaps.probe_writes(api.client, only=only)
    assert "TMF676 POST /payment refused zzProbe" in lines
    assert "TMF676 POST /payment refused paymentMethod.zzProbe" in lines


def test_the_probe_finds_a_missing_nested_attribute(api, monkeypatch):
    # negative control: a nested attribute the specs defined and no response carries
    apidata.account(api)
    only = frozenset({"billingAccount"})
    # as the write probe finds it: POST compares accountBalance, it does not store it
    server_set = {"TMF666 POST /billingAccount accountBalance"}
    line = "TMF666 GET /billingAccount/{id} missing accountBalance.zzProbe"
    assert line not in tmf_gaps.probe_nested_reads(api.client, [], server_set, only)
    with_control(monkeypatch)
    assert line in tmf_gaps.probe_nested_reads(api.client, [], server_set, only)


def test_prepaid_probe_seeds_a_transfer_with_owned_numbers_and_a_channel_href(api, db_conn):
    now = api.clock.now()
    tmf_gaps._prepaid(api, apidata.customer(api))
    (moved,) = api.get(f"{tmf_gaps.BASES['TMF654']}/transferBalance").json()
    assert moved["status"] == "created"
    assert api.clock.now() == now
    assert db_conn.execute("SELECT count(*) FROM billing_run WHERE kind = 'daily'").fetchone() == (
        0,
    )
    assert moved["channel"]["href"] == "https://example.com/channel/probe"
    sender_id = moved["logicalResource"][0]["id"]
    receiver_id = moved["receiverLogicalResource"]["id"]
    assert sender_id != receiver_id
    for number_id in (sender_id, receiver_id):
        assert api.get(f"{tmf_gaps.BASES['TMF639']}/resource/{number_id}").json()["name"]


def test_prepaid_probe_seeds_a_bucket_with_a_funded_period(api):
    now = api.clock.now()
    start = timeline.midnight(api.clock.today())
    account_id = tmf_gaps._funded_allowance(api, apidata.customer(api))
    assert api.clock.now() == now
    url = f"{tmf_gaps.BASES['TMF654']}/bucket"
    query = f"{url}?partyAccount.id={account_id}&usageType=data"
    (bucket,) = api.get(query).json()
    end = datetime.fromisoformat(bucket["validFor"]["endDateTime"])
    assert datetime.fromisoformat(bucket["validFor"]["startDateTime"]) == start
    assert end > now
    assert api.get(bucket["href"]).json() == bucket
    assert "requestedDate" not in bucket and "confirmationDate" not in bucket
    line = "TMF654 GET /bucket/{id} missing validFor.endDateTime"
    assert line not in tmf_gaps.probe_nested_reads(api.client, [], set(), frozenset({"bucket"}))

    for instant, status in (
        (start - timedelta(microseconds=1), 404),
        (start, 200),
        (end - timedelta(microseconds=1), 200),
        (end, 404),
    ):
        api.clock.set(instant)
        assert api.get(bucket["href"]).status_code == status
        assert bool(api.get(query).json()) == (status == 200)


def test_every_recorded_line_belongs_to_a_part():
    # a line no part reports would never be compared
    assert {tmf_gaps.part_of(line) for line in recorded()} <= set(tmf_gaps.PARTS)
    assert tmf_gaps.part_of("TMF666 GET /billingAccount/{id} missing contact.zzProbe") == "nested"
    assert tmf_gaps.part_of("TMF666 GET /billingAccount/{id} missing zzProbe") == "TMF666"
    assert tmf_gaps.part_of("TMF654 GET /topupBalance endpoint absent") == "TMF654"


def test_the_recorded_list_is_sorted_and_unique():
    for section in sections():
        assert section == sorted(set(section))
    gaps, deviations = sections()
    assert not set(gaps) & set(deviations)
