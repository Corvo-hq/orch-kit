"""The tick's PR read: a light list every tick, the slow fields only for PRs that changed, and the same answers.

A recording fake forge stands in for GitHub; the cache lives in a temp dir. Nothing reaches the network or a board.
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
sys.dont_write_bytecode = True
import board  # noqa: E402

GREEN = [{"status": "COMPLETED", "conclusion": "SUCCESS"}]
RUNNING = [{"status": "IN_PROGRESS", "conclusion": ""}]


def pr(n, head="a1", rollup=GREEN, merge="CLEAN", review="", files=None):
    return {"number": n, "title": f"PR {n}", "state": "OPEN", "isDraft": False, "baseRefName": "main",
            "headRefName": f"b{n}", "headRefOid": head, "reviewDecision": review, "mergedAt": None,
            "author": {"login": "me"}, "assignees": [], "files": files or [{"path": "a.py", "additions": 1, "deletions": 0}],
            "statusCheckRollup": rollup, "mergeStateStatus": merge}


class FakeForge:
    """Answers pr_list / pr_view from self.prs, keeping only the fields asked for, and records each call."""

    def __init__(self, prs):
        self.prs = {p["number"]: p for p in prs}
        self.calls = []
        self.fail = False

    def _out(self, data):
        return subprocess.CompletedProcess([], 1 if self.fail else 0, json.dumps(data), "")

    def pr_list(self, repo, state, limit, fields, **kw):
        self.calls.append(("list", fields))
        keep = fields.split(",")
        return self._out([{k: p.get(k) for k in keep} for p in self.prs.values()])

    def pr_view(self, number, repo, fields, **kw):
        self.calls.append(("view", number))
        return self._out({k: self.prs[int(number)].get(k) for k in fields.split(",")})


class PrCache(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="pr-cache-")
        self.path = os.path.join(self.tmp.name, "pr-cache.json")
        self.forge = FakeForge([pr(1), pr(2), pr(3, rollup=RUNNING)])
        self.patch = mock.patch.object(board, "FORGE", self.forge)
        self.patch.start()
        self.env = mock.patch.dict(os.environ, {"ORCH_FAKE_PRS": ""})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.patch.stop()
        self.tmp.cleanup()

    def read(self):
        self.forge.calls.clear()
        return board.open_prs("o/r", cache=self.path)

    def snap(self, **change):  # edit the cache file as an older tick would have left it
        data = json.loads(Path(self.path).read_text(encoding="utf-8"))
        data.update(change)
        Path(self.path).write_text(json.dumps(data), encoding="utf-8")

    def full(self):
        return {p["number"]: dict(p) for p in self.forge.prs.values()}

    def test_first_read_is_one_full_list(self):
        self.assertEqual(self.read(), self.full())
        self.assertEqual(self.forge.calls, [("list", board.PR_FIELDS)])

    def test_unchanged_prs_cost_one_light_list_and_running_checks_one_view(self):
        self.read()
        self.assertEqual(self.read(), self.full())
        self.assertEqual(self.forge.calls, [("list", board.PR_LIGHT), ("view", 3)])
        self.assertNotIn("files", board.PR_LIGHT)
        self.assertNotIn("statusCheckRollup", board.PR_LIGHT)

    def test_checks_turning_green_show_on_the_next_tick(self):
        self.read()
        self.forge.prs[3]["statusCheckRollup"] = GREEN
        self.assertEqual(self.read()[3]["statusCheckRollup"], GREEN)
        self.read()
        self.assertEqual(self.forge.calls, [("list", board.PR_LIGHT)])  # settled: nothing left to refresh

    def test_final_checks_are_not_refreshed_every_tick(self):
        # The review's case: five PRs whose checks are only skipped, cancelled, failed or absent stayed "stale"
        # forever and turned every tick into a light list plus a full list.
        finals = ([{"status": "COMPLETED", "conclusion": "SKIPPED"}], [{"status": "COMPLETED", "conclusion": "CANCELLED"}],
                  [{"status": "COMPLETED", "conclusion": "FAILURE"}], [], [{"state": "ERROR"}])
        self.forge.prs = {n: pr(n, rollup=roll) for n, roll in zip(range(10, 15), finals)}
        self.read()
        self.snap(head_at={str(n): ["a1", time.time() - board.PR_NO_CHECKS_GRACE - 1] for n in range(10, 15)})
        self.read()
        self.assertEqual(self.forge.calls, [("list", board.PR_LIGHT)])

    def test_a_new_head_without_checks_is_watched_for_a_while(self):
        self.forge.prs = {20: pr(20, head="h1", rollup=[])}
        self.read()
        self.forge.prs[20]["statusCheckRollup"] = RUNNING  # CI registers a minute after the push
        self.assertEqual(self.read()[20]["statusCheckRollup"], RUNNING)
        self.assertIn(("view", 20), self.forge.calls)

    def test_a_red_pr_rerun_green_shows_on_the_next_full_list(self):
        self.forge.prs[2]["statusCheckRollup"] = [{"status": "COMPLETED", "conclusion": "FAILURE"}]
        self.read()
        self.forge.prs[2]["statusCheckRollup"] = GREEN
        self.read()
        self.assertNotIn(("view", 2), self.forge.calls)
        self.snap(full_at=time.time() - board.PR_FULL_EVERY - 1)
        self.assertEqual(self.read()[2]["statusCheckRollup"], GREEN)

    def test_a_new_push_refreshes_that_pr(self):
        self.read()
        self.forge.prs[1].update(headRefOid="b2", statusCheckRollup=RUNNING,
                                 files=[{"path": "b.py", "additions": 9, "deletions": 1}])
        got = self.read()
        self.assertEqual(got, self.full())
        self.assertIn(("view", 1), self.forge.calls)

    def test_a_review_decision_refreshes_merge_state(self):
        self.read()
        self.forge.prs[2].update(reviewDecision="APPROVED", mergeStateStatus="BLOCKED")
        self.assertEqual(self.read()[2]["mergeStateStatus"], "BLOCKED")
        self.assertIn(("view", 2), self.forge.calls)

    def test_a_merged_pr_triggers_a_full_list(self):
        self.read()
        del self.forge.prs[1]
        self.forge.prs[2]["mergeStateStatus"] = "BEHIND"  # main moved
        got = self.read()
        self.assertEqual(got, self.full())
        self.assertEqual(self.forge.calls[-1], ("list", board.PR_FIELDS))

    def test_many_changes_take_one_full_list(self):
        self.forge.prs.update({n: pr(n) for n in range(4, 10)})
        self.read()
        for n in range(1, 10):
            self.forge.prs[n]["headRefOid"] = "new"
        self.assertEqual(self.read(), self.full())
        self.assertEqual([c for c in self.forge.calls if c[0] == "view"], [])
        self.assertEqual(self.forge.calls[-1], ("list", board.PR_FIELDS))

    def test_an_old_cache_takes_a_full_list(self):
        self.read()
        self.snap(full_at=time.time() - board.PR_FULL_EVERY - 1)
        self.read()
        self.assertEqual(self.forge.calls, [("list", board.PR_FIELDS)])

    def test_another_repo_never_reads_this_cache(self):
        self.read()
        self.forge.calls.clear()
        board.open_prs("o/other", cache=self.path)
        self.assertEqual(self.forge.calls, [("list", board.PR_FIELDS)])

    def test_a_github_failure_is_none_and_keeps_the_cache(self):
        self.read()
        before = Path(self.path).read_text(encoding="utf-8")
        self.forge.fail = True
        self.assertIsNone(self.read())
        self.assertEqual(Path(self.path).read_text(encoding="utf-8"), before)

    def test_bp_check_reuses_a_fresh_snapshot_only(self):
        self.read()
        self.assertEqual(board.recent_prs("o/r", self.path), self.full())
        self.assertIsNone(board.recent_prs("o/other", self.path))
        self.snap(at=time.time() - board.PR_SNAPSHOT_FRESH - 1)
        self.assertIsNone(board.recent_prs("o/r", self.path))

    def test_without_a_cache_it_is_the_old_single_list(self):
        self.forge.calls.clear()
        self.assertEqual(board.open_prs("o/r"), self.full())
        self.assertEqual(self.forge.calls, [("list", board.PR_FIELDS)])


if __name__ == "__main__":
    unittest.main()
