"""PRs in other repos (xprs=owner/repo#N, PR links in reports) are tracked like the board's own: CI, conflicts,
merged; one cached light list per repo each tick; and the merge evidence gate reads their reviews.

A recording fake forge, temp dirs and in-memory boards only; nothing reaches GitHub.
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
sys.dont_write_bytecode = True
import board  # noqa: E402
import pr_gate  # noqa: E402

GREEN = [{"status": "COMPLETED", "conclusion": "SUCCESS"}]
RED = [{"status": "COMPLETED", "conclusion": "FAILURE", "name": "ci"}]
HEAD = "e" * 40


def pr(n, rollup=GREEN, merge="CLEAN"):
    return {"number": n, "title": f"PR {n}", "state": "OPEN", "isDraft": False, "baseRefName": "main",
            "headRefName": f"b{n}", "headRefOid": HEAD, "reviewDecision": "", "mergedAt": None,
            "author": {"login": "me"}, "assignees": [], "files": [], "statusCheckRollup": rollup,
            "mergeStateStatus": merge}


class FakeForge:
    def __init__(self):
        self.open = {"acme/tool": {8: pr(8), 9: pr(9, RED, "DIRTY")}}
        self.closed = {("acme/tool", 7): {"number": 7, "state": "MERGED", "mergedAt": "2026-11-09T00:00:00Z"}}
        self.calls, self.fail = [], set()

    def _out(self, data, repo):
        return subprocess.CompletedProcess([], 1 if repo in self.fail else 0, json.dumps(data), "")

    def pr_list(self, repo, state, limit, fields, **kw):
        self.calls.append(("list", repo, state))
        keep = fields.split(",")
        return self._out([{k: p.get(k) for k in keep} for p in self.open.get(repo, {}).values()], repo)

    def pr_view(self, n, repo, fields, **kw):
        self.calls.append(("view", repo, int(n)))
        p = self.open.get(repo, {}).get(int(n)) or self.closed.get((repo, int(n)))
        return self._out({k: (p or {}).get(k) for k in fields.split(",")} if p else {}, repo if p else "missing")


class Fixture(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="xpr-")
        self.addCleanup(tmp.cleanup)
        self.board_path = str(Path(tmp.name) / "board.json")
        self.forge = FakeForge()
        for p in (mock.patch.object(board, "FORGE", self.forge), mock.patch.dict(os.environ, {"ORCH_FAKE_PRS": ""})):
            p.start()
            self.addCleanup(p.stop)
        self.d = board.normalize({"v": 4, "repo": "acme/main", "cfg": {}, "tasks": [
            {"k": 1, "s": "prog", "t": "工具改版", "xprs": "acme/tool#8,acme/tool#7"},
            {"k": 2, "s": "rev", "t": "另一張", "l": "https://github.com/acme/tool/pull/9"},
            {"k": 3, "s": "done", "t": "做完的", "xprs": "acme/tool#5"}]})

    def tick(self):
        wake = []
        self.forge.calls.clear()
        logs = board.other_repo_sync(self.d, self.board_path, wake)
        return wake, logs

    def facts(self, k):
        return next(t for t in self.d["tasks"] if t["k"] == k).get("xprfacts")


class Tracking(Fixture):
    def test_open_prs_show_ci_and_merge_state(self):
        self.tick()
        self.assertEqual(board.xpr_text(self.facts(1)["acme/tool#8"]), "CI 綠｜可合併")
        self.assertEqual(board.xpr_text(self.facts(2)["acme/tool#9"]), "CI 紅｜有衝突")
        self.assertIsNone(self.facts(3))  # Done cards are not followed

    def test_a_merged_pr_is_looked_up_once(self):
        self.tick()
        self.assertEqual(board.xpr_text(self.facts(1)["acme/tool#7"]), "已合併")
        self.assertIn(("view", "acme/tool", 7), self.forge.calls)
        self.tick()
        self.assertNotIn(("view", "acme/tool", 7), self.forge.calls)

    def test_one_light_list_per_repo_after_the_first(self):
        self.tick()
        self.tick()
        lists = [c for c in self.forge.calls if c[0] == "list"]
        self.assertEqual(lists, [("list", "acme/tool", "open")])

    def test_a_merge_wakes_orch_in_the_next_batch(self):
        self.tick()
        self.forge.closed[("acme/tool", 8)] = {"number": 8, "state": "MERGED", "mergedAt": "x"}
        del self.forge.open["acme/tool"][8]
        wake, logs = self.tick()
        self.assertIn(("soon", "xpr K1 工具改版：acme/tool#8 已合併"), wake)
        self.assertTrue(logs)

    def test_ci_turning_green_wakes_and_nothing_new_is_quiet(self):
        self.tick()
        self.forge.open["acme/tool"][9] = dict(pr(9, GREEN, "CLEAN"), headRefOid="f" * 40)  # the fix is pushed
        wake, _ = self.tick()
        self.assertEqual([w for w in wake if "acme/tool#9" in w[1]], [("soon", "xpr K2 另一張：acme/tool#9 CI 綠｜可合併")])
        self.assertEqual(self.tick()[0], [])

    def test_a_read_failure_keeps_the_old_facts_marked(self):
        self.tick()
        self.forge.fail.add("acme/tool")
        wake, _ = self.tick()
        self.assertEqual(wake, [])
        self.assertEqual(board.xpr_text(self.facts(1)["acme/tool#8"]), "CI 綠｜可合併｜讀取失敗，這是舊資料")

    def test_unknown_never_looks_green(self):
        self.d["tasks"][0]["xprs"] = "acme/tool#404"
        self.tick()
        self.assertIn("查不到", board.xpr_text(self.facts(1)["acme/tool#404"]))
        self.assertEqual(board.xpr_text(None), "尚未確認")

    def test_status_and_page_facts_carry_them(self):
        self.tick()
        t = self.d["tasks"][0]
        self.assertIn("acme/tool#8 CI 綠｜可合併", board.status_line(self.d, t))
        self.assertIn("acme/tool#8 CI 綠", board.status_row(self.d, t))
        rows = board.card_facts(self.d, t)["xprs"]
        self.assertEqual(rows[0], {"n": "acme/tool#8", "repo": "acme/tool", "num": 8, "text": "CI 綠｜可合併",
                                   "state": "open"})


class ReportLinks(Fixture):
    def test_a_pr_link_of_another_repo_in_a_report_joins_the_card(self):
        t = self.d["tasks"][1]
        board.note_other_repo_links(self.d, t, {"summary": "開好 https://github.com/acme/lib/pull/3 了，"
                                                           "另見 https://github.com/acme/main/pull/50"})
        self.assertIn("acme/lib#3", t["xprs"])
        self.assertNotIn("acme/main#50", t["xprs"])  # the board's own repo is tracked the usual way


class Gates(Fixture):
    def test_review_files_for_another_repo_use_its_prefix(self):
        root = Path(tempfile.mkdtemp(prefix="xpr-gate-"))
        self.addCleanup(lambda: __import__("shutil").rmtree(root, ignore_errors=True))
        reviews = root / ".orch/reviews"
        reviews.mkdir(parents=True)
        for name in ("pr-8-codereview-round1.md", "pr-8-security.md"):  # the board repo's #8, not this one
            (reviews / name).write_text(f"結論：通過\n受審 head：{HEAD}\n", encoding="utf-8")
        self.assertEqual(pr_gate.other_repo_prefix("acme/tool", "acme/main"), "tool-")
        self.assertEqual(pr_gate.other_repo_prefix("acme/main", "acme/main"), "")
        with self.assertRaisesRegex(pr_gate.GateError, "tool-pr-8-codereview"):
            pr_gate.review_files(root, 8, HEAD, "", "tool-")
        for name in ("tool-pr-8-codereview-round1.md", "tool-pr-8-security.md"):
            (reviews / name).write_text(f"結論：通過\n受審 head：{HEAD}\n", encoding="utf-8")
        self.assertEqual(len(pr_gate.review_files(root, 8, HEAD, "", "tool-")), 2)

    def test_merge_check_for_another_repo(self):
        self.tick()
        with mock.patch.object(board, "pr_gate", return_value=("", HEAD)) as gate:
            self.assertEqual(board.merge_check_xpr(self.d, self.d["tasks"][0], "acme/tool", 8), [])
            gate.assert_called_with(self.d, self.d["tasks"][0], 8, repo="acme/tool")
            why = board.merge_check_xpr(self.d, self.d["tasks"][1], "acme/tool", 9)
        self.assertIn("acme/tool#9 CI 不是綠的（CI 紅）", why)
        self.assertIn("有衝突", why)

    def test_merge_check_refuses_what_the_board_has_not_seen(self):
        with mock.patch.object(board, "pr_gate", return_value=("", HEAD)):
            why = board.merge_check_xpr(self.d, self.d["tasks"][0], "acme/tool", 8)
        self.assertIn("acme/tool#8 看板還沒確認過（等下一輪更新）", why)

    def test_ask_takes_a_pr_of_another_repo_only_when_it_is_on_the_card(self):
        card = self.d["tasks"][0]
        ok = board.ask_problems("確認", "可以合併嗎", {"purpose": "merge", "pr": "acme/tool#8"}, card, True)
        self.assertEqual(ok, [])
        bad = board.ask_problems("確認", "可以合併嗎", {"purpose": "merge", "pr": "acme/tool#99"}, card, True)
        self.assertIn("acme/tool#99 不在 K1 上：先 bp set K1 xprs=acme/tool#99", bad)


if __name__ == "__main__":
    unittest.main()
