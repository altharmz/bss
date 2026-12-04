"""make promo-video (#624): the temporary MCP token's lifecycle (scripts/promo-record.sh) and
the beat-grid plan (frontend/e2e-promo/post/plan.py). Stdlib only: no Docker, no network.

promo-record.sh runs in a copy of scripts/ with a fake task-compose that logs every call
and plays the MCP token CLI, the e2e users helper and the recording; the recording's exit
code (or a hang, for the signal case) comes from the environment.
"""

import json
import os
import shutil
import signal
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RECORD = ROOT / "scripts/promo-record.sh"
PLAN = ROOT / "frontend/e2e-promo/post/plan.py"
TOKEN = "s3cret-token-value"  # noqa: S105 - a fake, the test checks it never leaks

FAKE_COMPOSE = r"""#!/usr/bin/env bash
echo "$*" >> "$LOG"
case "$*" in
  *"tokens list"*)
    echo "static tokens"
    echo "  id                name                   scope  created               revoked"
    echo "  stale1            promo-20261201-101010  write  2026-12-01 10:10:10Z  -"
    echo "  old2   promo-20261130-090909  write  2026-11-30 09:09:09Z  2026-11-30 09:20:00Z"
    echo "  keep3             ci                     read   2026-11-01 08:00:00Z  -"
    ;;
  *"tokens create"*)
    [ "${CREATE_FAILS:-}" ] && { echo "refused: database locked" >&2; exit 1; }
    echo "id abc123 name promo scope write" >&2
    echo "The token is shown this once; only its hash is stored:" >&2
    echo "$TOKEN_VALUE"
    ;;
  *" e2e "*)
    echo "token-seen=$([ "$PROMO_MCP_TOKEN" = "$TOKEN_VALUE" ] && echo yes || echo no)" >> "$LOG"
    touch "$STARTED"
    [ "${RECORD_HANGS:-}" ] && sleep 30
    exit "${RECORD_RC:-0}"
    ;;
esac
exit 0
"""


class PromoRecord(unittest.TestCase):
    def run_record(self, signal_after_start=False, **env):
        tmp = Path(tempfile.mkdtemp(prefix="bss-promo-"))
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        (tmp / "scripts").mkdir()
        shutil.copy(RECORD, tmp / "scripts/promo-record.sh")
        compose = tmp / "fake-compose"
        compose.write_text(FAKE_COMPOSE)
        lock = tmp / "fake-lock"
        lock.write_text('#!/usr/bin/env bash\n"$@"\n')
        for f in (compose, lock):
            f.chmod(0o755)
        log, started = tmp / "log", tmp / "started"
        process = subprocess.Popen(  # noqa: S603 - the test's own copy of the script
            [shutil.which("bash"), str(tmp / "scripts/promo-record.sh")],
            env={
                "PATH": "/usr/bin:/bin",
                "TASK_COMPOSE": str(compose),
                "TEST_LOCK": str(lock),
                "LOG": str(log),
                "STARTED": str(started),
                "TOKEN_VALUE": TOKEN,
                **env,
            },
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        if signal_after_start:
            deadline = time.monotonic() + 20
            while not started.exists() and time.monotonic() < deadline:
                time.sleep(0.05)
            self.assertTrue(started.exists(), "the recording never started")
            process.send_signal(signal.SIGTERM)
        out, err = process.communicate(timeout=20)
        calls = log.read_text().splitlines() if log.exists() else []
        return process.returncode, out + err, calls

    def assert_revoked_then_cleaned(self, calls):
        revokes = [i for i, c in enumerate(calls) if "tokens revoke abc123" in c]
        self.assertEqual(len(revokes), 1, calls)
        cleanup = [i for i, c in enumerate(calls) if "e2e_users cleanup" in c]
        self.assertGreater(cleanup[-1], revokes[0], "the users are cleared after the revoke")

    def test_success_revokes_the_token_and_never_prints_it(self):
        rc, output, calls = self.run_record()
        self.assertEqual(rc, 0, output)
        self.assertIn("token-seen=yes", calls)  # the recording got it through the environment
        self.assertNotIn(TOKEN, output)
        self.assertFalse(any(TOKEN in c for c in calls), "never on a command line")
        self.assert_revoked_then_cleaned(calls)

    def test_a_failed_recording_still_revokes_and_fails(self):
        rc, output, calls = self.run_record(RECORD_RC="1")
        self.assertEqual(rc, 1, output)
        self.assert_revoked_then_cleaned(calls)

    def test_a_signal_during_the_recording_revokes_at_once(self):
        start = time.monotonic()
        rc, output, calls = self.run_record(signal_after_start=True, RECORD_HANGS="1")
        self.assertEqual(rc, 143, output)
        self.assertLess(time.monotonic() - start, 15, "the trap did not wait for the recording")
        self.assert_revoked_then_cleaned(calls)

    def test_a_live_token_of_a_killed_run_is_revoked_first(self):
        rc, _, calls = self.run_record()
        self.assertEqual(rc, 0)
        revoked = [c.rsplit(" ", 1)[1] for c in calls if "tokens revoke" in c]
        self.assertEqual(revoked, ["stale1", "abc123"])  # not old2 (revoked) nor ci

    def test_no_token_no_recording(self):
        rc, output, calls = self.run_record(CREATE_FAILS="1")
        self.assertEqual(rc, 1)
        self.assertIn("database locked", output)
        self.assertFalse(any(" e2e " in c for c in calls), calls)


class Plan(unittest.TestCase):
    """plan.py anchors each voice line's key word on its beat (96 BPM: 0.625 s a beat)."""

    def run_plan(self, cues, words):
        tmp = Path(tempfile.mkdtemp(prefix="bss-promo-plan-"))
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        script = {
            "bpm": 96,
            "length": 90.0,
            "voice": "v",
            "sections": [],
            "presenter": {},
            "cues": cues,
        }
        (tmp / "script.json").write_text(json.dumps(script))
        vo = tmp / "vo"
        vo.mkdir()
        (vo / "manifest.json").write_text(
            json.dumps({k: {"hash": "h", "seconds": w[-1]["e"] + 0.4} for k, w in words.items()})
        )
        (vo / "words.json").write_text(
            json.dumps({k: {"hash": "h", "words": w} for k, w in words.items()})
        )
        result = subprocess.run(  # noqa: S603 - the repository's own plan.py
            [
                shutil.which("python3"),
                str(PLAN),
                str(tmp / "script.json"),
                str(vo),
                str(tmp / "timing.json"),
            ],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
            env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
        )
        timing = tmp / "timing.json"
        return result, json.loads(timing.read_text()) if timing.exists() else None

    @staticmethod
    def spoken(*items):
        return [{"w": w, "s": s, "e": e} for w, s, e in items]

    def test_the_key_word_lands_on_the_beat_and_type_on_the_nearest_half_beat(self):
        result, timing = self.run_plan(
            [
                {
                    "id": "a",
                    "section": "cost",
                    "beat": 24,
                    "key": "complex,",
                    "text": "They are complex, and expensive.",
                    "type": [
                        {"text": "Complex.", "key": "complex,"},
                        {"text": "Expensive.", "key": "expensive."},
                    ],
                }
            ],
            {
                "a": self.spoken(
                    ("They", 0.2, 0.4),
                    ("are", 0.4, 0.6),
                    ("complex,", 0.7, 1.2),
                    ("and", 1.3, 1.5),
                    ("expensive.", 1.62, 2.3),
                )
            },
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertAlmostEqual(timing["cues"]["a"]["voStart"], 24 * 0.625 - 0.7, places=3)
        self.assertEqual(timing["type"]["a.0"]["beat"], 24.0)
        # 'expensive.' starts 0.92 s after 'complex,': 1.47 beats -> the half-beat 25.5
        self.assertEqual(timing["type"]["a.1"]["beat"], 25.5)

    def test_overlapping_lines_stop_the_run_before_recording(self):
        result, timing = self.run_plan(
            [
                {"id": "a", "section": "reveal", "beat": 41, "text": "Meet the product."},
                {"id": "b", "section": "reveal", "beat": 42, "text": "Light."},
            ],
            {
                "a": self.spoken(("Meet", 0.1, 0.4), ("the", 0.4, 0.6), ("product.", 0.6, 1.4)),
                "b": self.spoken(("Light.", 0.1, 0.6)),
            },
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("a ends at", result.stderr)
        self.assertIsNone(timing)

    def test_an_unknown_key_word_is_refused(self):
        result, _ = self.run_plan(
            [{"id": "a", "section": "close", "beat": 10, "key": "bill.", "text": "To order."}],
            {"a": self.spoken(("To", 0.1, 0.3), ("order.", 0.3, 0.8))},
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("key word 'bill.'", result.stderr)


if __name__ == "__main__":
    unittest.main()
