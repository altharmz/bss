#!/usr/bin/env python3
"""Board administration targets through make, against the startup fixture's fake gh."""

import json
import unittest
from pathlib import Path

import test_start_task as startup_fixtures

connection = startup_fixtures.connection
OPTION_IDS = {
    "Inbox": "f75ad846",
    "Ready": "abe5d139",
    "Doing": "47fc9ee4",
    "Blocked": "98f1210e",
    "Done": "98236657",
}


def item(number, column="Ready", labels=(), priority="P2", option=None, **content):
    """A board row; option gives the Status option id when column is a renamed option."""
    row = startup_fixtures.issue(number, priority, **content)
    row["content"]["labels"] = connection([{"name": name} for name in labels])
    option = option or OPTION_IDS.get(column)
    row["fieldValueByName"] = {"name": column, "optionId": option} if column else None
    return row


class BoardAdminTests(unittest.TestCase):
    def setUp(self):
        self.f = startup_fixtures.StartupTests(methodName="runTest")
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.calls = Path(self.f.env["BSS_TEST_CALLS"])
        self.calls.write_text("")

    def make(self, target, *args):
        return self.f.call(["make", "--no-print-directory", target, *args], check=False)

    def ok(self, target, *args):
        result = self.make(target, *args)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.strip()

    def json(self, target, *args):
        return json.loads(self.ok(target, "JSON=1", *args))

    def refused(self, target, text, *args):
        result = self.make(target, *args)
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue(result.stderr.startswith(f"{target}: "), result.stderr)
        self.assertIn(text, result.stderr)
        self.assertEqual(result.stdout, "")
        return result

    def logged(self):
        return [json.loads(line) for line in self.calls.read_text().splitlines()]

    def writes(self):
        return [
            args
            for args in self.logged()
            if args[:2] in (["issue", "create"], ["issue", "edit"], ["issue", "comment"])
            or any(a.startswith("query=") and "mutation" in a for a in args)
        ]

    def rows(self):
        pages = json.loads(Path(self.f.env["BSS_TEST_BOARD"]).read_text())
        return [r for page in pages for r in page["node"]["items"]["nodes"]]

    def row(self, number):
        return next(r for r in self.rows() if r["content"]["number"] == number)

    def state(self, number):
        return (self.row(number)["fieldValueByName"] or {}).get("name")

    # make board

    def test_board_groups_by_status_in_board_order_without_done(self):
        self.f.board(
            [
                item(5, "Ready", ("docs",), title="Docs"),
                item(6, "Done", title="Finished"),
                item(7, "Inbox", (), "P3", title="Idea"),
                item(8, None, (), None, title="Loose"),
                item(9, "Blocked", ("needs-human",), "P1", title="Stuck"),
                item(10, "Ready", (), "P1", title="Second"),
                item(11, "Doing", ("agent:codex",), title="Busy"),
            ]
        )
        self.assertEqual(
            self.ok("board"),
            "Inbox: 1\n  #7 P3 [] Idea\n"
            "Ready: 2\n  #5 P2 [docs] Docs\n  #10 P1 [] Second\n"
            "Doing: 1\n  #11 P2 [agent:codex] Busy\n"
            "Blocked: 1\n  #9 P1 [needs-human] Stuck\n"
            "No status: 1\n  #8 -- [] Loose",
        )
        items = self.json("board")["items"]
        self.assertEqual([i["issue"] for i in items], [7, 5, 10, 11, 9, 8])
        self.assertEqual(
            items[1],
            {
                "issue": 5,
                "item_id": "item-5",
                "status": "Ready",
                "priority": "P2",
                "labels": ["docs"],
                "title": "Docs",
                "position": 1,
            },
        )
        self.assertEqual(items[-1]["status"], None)
        self.assertEqual(items[-1]["priority"], None)
        self.assertEqual(items[-1]["position"], 4)
        self.assertEqual(self.writes(), [])

    def test_board_without_open_items(self):
        self.f.board([item(6, "Done")])
        self.assertEqual(self.ok("board"), "board: no open items")
        self.assertEqual(self.json("board"), {"items": []})

    def test_wrong_github_host_is_refused(self):
        self.f.env["GH_HOST"] = "github.example"
        self.refused("board", "unexpected GitHub host")
        self.assertEqual(self.logged(), [])

    # make add-task

    def test_add_task_creates_with_labels_and_priority_in_inbox(self):
        self.f.board([item(81, "Ready")])
        body = 'Line one; `ticks` and "quotes"\n- [ ] step\n'
        result = self.json(
            "add-task", "TITLE=New idea", f"BODY={body}", "LABELS= docs, ,ui ", "PRIORITY=P2"
        )
        self.assertEqual(
            result,
            {
                "issue": 82,
                "url": "https://github.com/altharmz/bss/issues/82",
                "title": "New idea",
                "status": "Inbox",
                "priority": "P2",
            },
        )
        create = self.writes()[0]
        self.assertEqual(create[create.index("--body") + 1], body)
        self.assertEqual(
            [create[i + 1] for i, a in enumerate(create) if a == "--label"], ["docs", "ui"]
        )
        self.assertEqual(self.state(82), "Inbox")
        self.assertEqual(self.row(82)["priority"], {"name": "P2"})
        self.assertIn("fd42a13c", " ".join(self.writes()[1]))  # the P2 field option
        self.assertIn("f75ad846", " ".join(self.writes()[2]))  # Inbox set explicitly

    def test_add_task_ready_from_body_file(self):
        body = self.f.base / "body.md"
        body.write_text("From a file\n")
        line = self.ok("add-task", "TITLE=Filed", f"BODY_FILE={body}", "STATUS=Ready")
        self.assertEqual(line, "Created #82: https://github.com/altharmz/bss/issues/82 (Ready)")
        create = self.writes()[0]
        self.assertEqual(create[create.index("--body") + 1], "From a file\n")
        self.assertNotIn("--label", create)
        self.assertEqual(self.state(82), "Ready")

    def test_add_task_validation_writes_nothing(self):
        body = self.f.base / "body.md"
        body.write_text("x\n")
        for args, text in (
            (["BODY=x"], "add-task requires a non-empty TITLE"),
            (["TITLE=t"], "add-task requires exactly one of BODY and BODY_FILE"),
            (["TITLE=t", "BODY=x", f"BODY_FILE={body}"], "exactly one of BODY and BODY_FILE"),
            (["TITLE=t", "BODY=x", "PRIORITY=P0"], "P0 issues are created with make new-pri"),
            (
                ["TITLE=t", "BODY=x", "LABELS=agent:codex"],
                "LABELS must not contain agent labels or P0-P3",
            ),
            (
                ["TITLE=t", "BODY=x", "LABELS=docs,P1"],
                "LABELS must not contain agent labels or P0-P3",
            ),
            (["TITLE=t", "BODY=x", "STATUS=Doing"], "STATUS must be Inbox or Ready"),
            (["TITLE=t", "BODY=x", "PRIORITY=high"], "PRIORITY must be P1, P2 or P3"),
        ):
            with self.subTest(args=args):
                self.refused("add-task", text, *args)
        self.assertEqual(self.logged(), [])

    def test_add_task_adds_the_item_when_board_automation_is_late(self):
        self.f.env["BSS_TEST_FAIL"] = "noadd"
        self.assertEqual(self.json("add-task", "TITLE=Late", "BODY=x")["status"], "Inbox")
        self.assertTrue(any("addProjectV2ItemById" in " ".join(a) for a in self.writes()))
        self.assertEqual(self.state(82), "Inbox")

    def test_add_task_failure_after_creation_names_the_finish_command(self):
        self.f.env["BSS_TEST_FAIL"] = "status"
        self.refused(
            "add-task",
            "issue #82 was created but not placed: ",
            "TITLE=t",
            "BODY=x",
            "STATUS=Ready",
        )
        result = self.make("add-task", "TITLE=t", "BODY=x", "STATUS=Ready")
        self.assertIn("finish with: make move-task ISSUE=83 STATUS=Ready", result.stderr)
        result = self.make("add-task", "TITLE=t", "BODY=x", "PRIORITY=P2")
        self.assertIn(
            "finish with: make move-task ISSUE=84 STATUS=Inbox"
            " and make set-priority ISSUE=84 PRIORITY=P2",
            result.stderr,
        )

    # make move-task

    def test_allowed_moves(self):
        for current in ("Inbox", "Ready", "Blocked", None):
            for target in ("Inbox", "Ready"):
                if current == target:
                    continue
                with self.subTest(current=current, target=target):
                    self.f.board([item(81, current)])
                    result = self.json("move-task", "ISSUE=81", f"STATUS={target}")
                    self.assertEqual(result, {"issue": 81, "previous": current, "status": target})
                    self.assertEqual(self.state(81), target)
        for current in ("Inbox", "Ready", "Doing", None):
            with self.subTest(current=current, target="Blocked"):
                self.f.board([item(81, current)])
                self.json(
                    "move-task", "ISSUE=81", "STATUS=Blocked", "WAITING_ON=x", "UNBLOCKS_WHEN=y"
                )
                self.assertEqual(self.state(81), "Blocked")
        self.f.board([item(81, "Blocked", ("agent:claude",))])
        self.assertEqual(self.ok("move-task", "ISSUE=81", "STATUS=Doing"), "#81: Blocked -> Doing")
        self.assertEqual(self.state(81), "Doing")

    def test_blocked_posts_the_comment_before_the_status_change(self):
        self.f.board([item(81, "Ready")])
        line = self.ok(
            "move-task",
            "ISSUE=81",
            "STATUS=Blocked",
            "WAITING_ON=the human; `review`",
            "UNBLOCKS_WHEN=#300 merges",
        )
        self.assertEqual(line, "#81: Ready -> Blocked")
        comment, change = self.writes()
        self.assertEqual(
            comment,
            [
                "issue",
                "comment",
                "81",
                "--repo",
                "altharmz/bss",
                "--body",
                "Waiting on: the human; `review` — unblocks when: #300 merges",
            ],
        )
        self.assertIn("98f1210e", " ".join(change))

    def test_waiting_is_the_former_name_of_blocked(self):
        self.f.board([item(81, "Ready")])
        line = self.ok("move-task", "ISSUE=81", "STATUS=Waiting", "WAITING_ON=x", "UNBLOCKS_WHEN=y")
        self.assertEqual(line, "#81: Ready -> Blocked")
        self.assertEqual(self.state(81), "Blocked")
        self.assertEqual(self.writes()[0][-1], "Waiting on: x — unblocks when: y")

    def test_a_renamed_status_option_keeps_its_meaning(self):
        # The human renamed Waiting to Blocked on the board (#833); a later rename must not
        # break confirmation or the transitions, which go by the option id.
        self.f.env["BSS_TEST_STATUS_NAMES"] = json.dumps({"98f1210e": "On hold"})
        self.f.board([item(81, "Ready")])
        self.assertEqual(
            self.ok("move-task", "ISSUE=81", "STATUS=Blocked", "WAITING_ON=x", "UNBLOCKS_WHEN=y"),
            "#81: Ready -> Blocked",
        )
        self.assertEqual(self.state(81), "On hold")
        self.assertEqual(
            self.ok("move-task", "ISSUE=81", "STATUS=Blocked", "WAITING_ON=x", "UNBLOCKS_WHEN=y"),
            "#81: Blocked -> Blocked",
        )
        self.assertEqual(self.ok("move-task", "ISSUE=81", "STATUS=Ready"), "#81: Blocked -> Ready")
        self.assertEqual(self.state(81), "Ready")
        self.f.board([item(82, "On hold", ("agent:claude",), option="98f1210e")])
        self.assertEqual(self.ok("move-task", "ISSUE=82", "STATUS=Doing"), "#82: Blocked -> Doing")

    def test_a_renamed_ready_option_still_confirms_add_task(self):
        self.f.env["BSS_TEST_STATUS_NAMES"] = json.dumps({"abe5d139": "Next"})
        self.f.board([item(81, "Ready")])
        result = self.json("add-task", "TITLE=Renamed", "BODY=x", "STATUS=Ready")
        self.assertEqual(result["status"], "Ready")
        self.assertEqual(self.state(82), "Next")

    def test_move_to_the_same_status_writes_nothing(self):
        self.f.board([item(81, "Blocked")])
        self.assertEqual(
            self.ok("move-task", "ISSUE=81", "STATUS=Blocked", "WAITING_ON=a", "UNBLOCKS_WHEN=b"),
            "#81: Blocked -> Blocked",
        )
        self.assertEqual(self.writes(), [])

    def test_move_refusals_write_nothing(self):
        cases = (
            ("Ready", ["ISSUE=x", "STATUS=Ready"], "ISSUE must be an issue number"),
            ("Ready", ["ISSUE=81", "STATUS=Done"], "Done is set by closing the issue"),
            ("Ready", ["ISSUE=81", "STATUS=Later"], "STATUS must be Inbox, Ready, Blocked"),
            ("Ready", ["ISSUE=81", "STATUS=Doing"], "Doing is set by make start-task"),
            ("Ready", ["ISSUE=81", "STATUS=Blocked", "WAITING_ON=x"], "needs WAITING_ON and"),
            ("Ready", ["ISSUE=81", "STATUS=Waiting", "UNBLOCKS_WHEN=x"], "needs WAITING_ON and"),
            ("Doing", ["ISSUE=81", "STATUS=Ready"], "#81: cannot move from Doing to Ready"),
            ("Doing", ["ISSUE=81", "STATUS=Inbox"], "#81: cannot move from Doing to Inbox"),
            ("Blocked", ["ISSUE=81", "STATUS=Doing"], "#81: cannot move from Blocked to Doing"),
            ("Paused", ["ISSUE=81", "STATUS=Ready"], "#81: cannot move from Paused to Ready"),
        )
        for current, args, text in cases:
            with self.subTest(args=args, current=current):
                self.f.board([item(81, current)])
                self.refused("move-task", text, *args)
        self.f.board([item(81, "Blocked", ("agent:codex", "needs-human"))])
        self.refused("move-task", "cannot move from Blocked to Doing", "ISSUE=81", "STATUS=Doing")
        self.assertEqual(self.writes(), [])

    def test_closed_issue_is_refused(self):
        self.f.board([item(81, "Ready", state="CLOSED")])
        self.refused("move-task", "#81 is closed", "ISSUE=81", "STATUS=Inbox")
        self.assertEqual(self.writes(), [])

    def test_issue_off_the_board_is_added_first(self):
        self.f.board([item(81, "Ready")])
        hidden = item(90, None)
        Path(self.f.env["BSS_TEST_BOARD"] + ".hidden").write_text(json.dumps(hidden))
        self.assertEqual(
            self.ok("move-task", "ISSUE=90", "STATUS=Ready"), "#90: no status -> Ready"
        )
        self.assertEqual(self.state(90), "Ready")

    # make set-priority

    def test_set_priority_requires_matching_approval(self):
        self.f.board([item(81, "Ready")])
        for args in (["ISSUE=81", "PRIORITY=P1"], ["ISSUE=81", "PRIORITY=P1", "HUMAN_APPROVAL=82"]):
            with self.subTest(args=args):
                self.refused(
                    "set-priority", "set-priority needs HUMAN_APPROVAL=<issue number>", *args
                )
        self.assertEqual(self.logged(), [])

    def test_set_priority_sets_the_field_and_leaves_labels_alone(self):
        self.f.board([item(81, "Ready", ("P3", "docs"), "P2")])
        result = self.json("set-priority", "ISSUE=81", "PRIORITY=P1", "HUMAN_APPROVAL=81")
        self.assertEqual(result, {"issue": 81, "previous": "P2", "priority": "P1"})
        self.assertEqual(self.row(81)["priority"], {"name": "P1"})
        labels = {n["name"] for n in self.row(81)["content"]["labels"]["nodes"]}
        self.assertEqual(labels, {"P3", "docs"})
        [write] = self.writes()
        self.assertIn("PVTSSF_lAHOEpM-b84BpHA0zhrP5BI", " ".join(write))
        self.assertIn("08fef3c3", " ".join(write))

    def test_set_priority_without_change_writes_nothing(self):
        self.f.board([item(81, "Ready", (), "P1")])
        self.assertEqual(
            self.ok("set-priority", "ISSUE=81", "PRIORITY=P1", "HUMAN_APPROVAL=81"),
            "#81: priority P1 -> P1",
        )
        self.assertEqual(self.writes(), [])

    def test_set_priority_from_none(self):
        self.f.board([item(81, "Ready", (), None)])
        self.assertEqual(
            self.ok("set-priority", "ISSUE=81", "PRIORITY=P0", "HUMAN_APPROVAL=81"),
            "#81: priority none -> P0",
        )
        self.assertEqual(self.row(81)["priority"], {"name": "P0"})

    # make reorder-task

    def order(self):
        return [r["content"]["number"] for r in self.rows()]

    def test_reorder_requires_matching_approval(self):
        self.f.board([item(81), item(82)])
        for args in (["ISSUE=82"], ["ISSUE=82", "HUMAN_APPROVAL=81"]):
            with self.subTest(args=args):
                self.refused(
                    "reorder-task", "reorder-task needs HUMAN_APPROVAL=<issue number>", *args
                )
        self.assertEqual(self.logged(), [])

    def test_reorder_first_and_after(self):
        self.f.board([item(81), item(82), item(83), item(84)])
        self.assertEqual(
            self.ok("reorder-task", "ISSUE=83", "HUMAN_APPROVAL=83"), "#83: now first on the board"
        )
        self.assertEqual(self.order(), [83, 81, 82, 84])
        result = self.json("reorder-task", "ISSUE=83", "AFTER=82", "HUMAN_APPROVAL=83")
        self.assertEqual(result, {"issue": 83, "after": 82})
        self.assertEqual(self.order(), [81, 82, 83, 84])

    def test_reorder_after_an_unknown_issue(self):
        self.f.board([item(81), item(82)])
        self.refused(
            "reorder-task",
            "#99 is not on the BSS board",
            "ISSUE=82",
            "AFTER=99",
            "HUMAN_APPROVAL=82",
        )
        self.refused(
            "reorder-task",
            "AFTER must be a different issue",
            "ISSUE=82",
            "AFTER=82",
            "HUMAN_APPROVAL=82",
        )
        self.assertEqual(self.writes(), [])

    # make reorder-tasks

    def board_reads(self):
        """Whole-board reads: the first page of each (later pages carry a cursor)."""
        return [
            args
            for args in self.logged()
            if any(a.startswith("query=") and "items(first:" in a for a in args)
            and not any(a.startswith("cursor=") for a in args)
        ]

    def positions(self):
        return [
            args
            for args in self.logged()
            if any(a.startswith("query=") and "updateProjectV2ItemPosition" in a for a in args)
        ]

    def test_reorder_tasks_requires_the_same_issues_approved(self):
        self.f.board([item(81), item(82), item(83)])
        for args in (
            ["ISSUES=82,83"],
            ["ISSUES=82,83", "HUMAN_APPROVAL=82"],
            ["ISSUES=82,83", "HUMAN_APPROVAL=82,83,81"],
            ["ISSUES=82,83", "HUMAN_APPROVAL=82,81"],
        ):
            with self.subTest(args=args):
                self.refused(
                    "reorder-tasks", "reorder-tasks needs HUMAN_APPROVAL=<the same issues", *args
                )
        self.assertEqual(self.logged(), [])
        # the approval lists the same issues; its order does not matter
        self.ok("reorder-tasks", "ISSUES=82,83", "HUMAN_APPROVAL=83,82")
        self.assertEqual(self.order(), [82, 83, 81])

    def test_reorder_tasks_places_them_in_order_with_two_board_reads(self):
        rows = [item(n) for n in range(81, 87)]
        self.f.board(rows, split=3)
        self.assertEqual(
            self.ok("reorder-tasks", "ISSUES=85,83,81", "HUMAN_APPROVAL=85,83,81"),
            "#85, #83, #81: now first on the board, in this order",
        )
        self.assertEqual(self.order(), [85, 83, 81, 82, 84, 86])
        self.assertEqual(len(self.board_reads()), 2)
        moves = [
            (
                next(a[5:] for a in m if a.startswith("item=")),
                next((a[6:] for a in m if a.startswith("after=")), None),
            )
            for m in self.positions()
        ]
        self.assertEqual(moves, [("item-85", None), ("item-83", "item-85"), ("item-81", "item-83")])
        self.calls.write_text("")
        result = self.json("reorder-tasks", "ISSUES=81,86", "AFTER=82", "HUMAN_APPROVAL=81,86")
        self.assertEqual(result, {"issues": [81, 86], "after": 82})
        self.assertEqual(self.order(), [85, 83, 82, 81, 86, 84])
        self.assertEqual(len(self.board_reads()), 2)
        self.assertEqual(len(self.positions()), 2)

    def test_reorder_tasks_names_the_items_out_of_place(self):
        self.f.board([item(n) for n in range(81, 85)])
        self.f.env.update(BSS_TEST_STUCK="item-83", BSS_GH_RETRY_PAUSE="0")
        result = self.refused(
            "reorder-tasks",
            "the order was not confirmed on the board; out of place: #83",
            "ISSUES=84,83,82",
            "HUMAN_APPROVAL=84,83,82",
        )
        self.assertNotIn("#84", result.stderr)
        self.assertNotIn("#82", result.stderr)
        # one read before, two settled reads after, and no blind retry of the moves
        self.assertEqual(len(self.board_reads()), 3)
        self.assertEqual(len(self.positions()), 3)

    def test_reorder_tasks_refuses_bad_lists(self):
        self.f.board([item(81), item(82)])
        cases = (
            (["ISSUES=81,99", "HUMAN_APPROVAL=81,99"], "#99 not on the BSS board"),
            (["ISSUES=81", "AFTER=98", "HUMAN_APPROVAL=81"], "#98 not on the BSS board"),
            (["ISSUES=81,82", "AFTER=82", "HUMAN_APPROVAL=81,82"], "AFTER must not be one of"),
            (["ISSUES=81,81", "HUMAN_APPROVAL=81,81"], "ISSUES names an issue twice"),
            (["ISSUES=81,x", "HUMAN_APPROVAL=81"], "ISSUES must be an issue number"),
        )
        for args, text in cases:
            with self.subTest(args=args):
                self.refused("reorder-tasks", text, *args)
        self.assertEqual(self.writes(), [])


if __name__ == "__main__":
    unittest.main()
