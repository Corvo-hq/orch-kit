"""A PR stacked on another PR's branch gets one hint, with both commands, once that PR is squash-merged.

A recording fake forge and an in-memory board only; nothing reaches GitHub.
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
sys.dont_write_bytecode = True
import board  # noqa: E402

TIP = "d" * 40


class FakeForge:
    def __init__(self, merged):
        self.merged, self.calls = merged, []

    def pr_list(self, repo, state, limit, fields, **kw):
        self.calls.append((repo, state))
        return subprocess.CompletedProcess([], 0, json.dumps(self.merged), "")


def pr(n, head, base="main"):
    return {"number": n, "headRefName": head, "baseRefName": base, "title": f"PR {n}"}


class StackedHint(unittest.TestCase):
    def setUp(self):
        self.d = board.normalize({"v": 4, "repo": "o/r", "cfg": {}, "tasks": [
            {"k": 5, "s": "prog", "t": "第二層", "prs": [21]}]})
        self.forge = FakeForge([{"number": 20, "headRefName": "feat/a", "headRefOid": TIP, "mergedAt": "x"}])
        for p in (mock.patch.object(board, "FORGE", self.forge), mock.patch.dict(os.environ, {"ORCH_FAKE_PRS": ""})):
            p.start()
            self.addCleanup(p.stop)

    def hint(self, prs):
        wake, logs = [], []
        board.merged_base_hints(self.d, prs, wake, logs)
        return wake, logs

    def test_a_pr_on_a_merged_branch_gets_both_commands(self):
        wake, logs = self.hint({21: pr(21, "feat/b", base="feat/a")})
        self.assertEqual(len(wake), 1)
        lvl, text = wake[0]
        self.assertEqual(lvl, "soon")
        self.assertIn("K5", text)
        self.assertIn("#21 的 base feat/a 已在 #20 squash 合併", text)
        self.assertIn("gh pr edit 21 --base main", text)
        self.assertIn(f"git rebase --onto origin/main {TIP[:12]} feat/b", text)
        self.assertTrue(logs)

    def test_branch_names_are_quoted_for_the_shell(self):
        # The review's case: a branch name is GitHub data; pasted as is it must not run anything.
        evil = "feat/x;touch${IFS}pwned"
        self.forge.merged = [{"number": 20, "headRefName": "feat/$(id)", "headRefOid": "not-a-sha", "mergedAt": "x"}]
        wake, _ = self.hint({21: pr(21, evil, base="feat/$(id)")})
        text = wake[0][1]
        self.assertIn("'feat/x;touch${IFS}pwned'", text)
        self.assertIn("base 'feat/$(id)'", text)
        self.assertNotIn(" not-a-sha", text)  # a head that is not a sha is not pasted either
        cmd = text.split("分支上 ", 1)[1]
        import shlex
        self.assertEqual(shlex.split(cmd)[9], evil)  # one argument, exactly the branch

    def test_said_once(self):
        prs = {21: pr(21, "feat/b", base="feat/a")}
        self.hint(prs)
        self.assertEqual(self.hint(prs), ([], []))

    def test_a_base_still_open_as_a_pr_is_left_alone(self):
        wake, _ = self.hint({20: pr(20, "feat/a"), 21: pr(21, "feat/b", base="feat/a")})
        self.assertEqual(wake, [])
        self.assertEqual(self.forge.calls, [])  # GitHub is not asked

    def test_prs_on_main_cost_nothing(self):
        self.assertEqual(self.hint({20: pr(20, "feat/a"), 22: pr(22, "feat/c")}), ([], []))
        self.assertEqual(self.forge.calls, [])

    def test_a_base_that_was_never_a_pr_is_left_alone(self):
        wake, _ = self.hint({21: pr(21, "feat/b", base="release/1.2")})
        self.assertEqual(wake, [])

    def test_fixed_then_stacked_again_is_said_again(self):
        self.hint({21: pr(21, "feat/b", base="feat/a")})
        self.hint({21: pr(21, "feat/b")})  # base changed to main: the hint is done
        wake, _ = self.hint({21: pr(21, "feat/b", base="feat/a")})
        self.assertEqual(len(wake), 1)

    def test_offline_fixtures_never_reach_github(self):
        with mock.patch.dict(os.environ, {"ORCH_FAKE_PRS": "/nonexistent/prs.json"}):
            wake, _ = self.hint({21: pr(21, "feat/b", base="feat/a")})
        self.assertEqual((wake, self.forge.calls), ([], []))


if __name__ == "__main__":
    unittest.main()
