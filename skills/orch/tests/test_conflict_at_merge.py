"""A conflict on a card that is not heading to a merge is solved at merge time: no wake, not orch's wait, shown as
有衝突（合併前再解）. Once the card is in review, sent for review, released or has a merge request, it wakes orch.

In-memory boards only; refresh_pr gets the PR as the updater would have read it.
"""
from pathlib import Path
import sys
import unittest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
sys.dont_write_bytecode = True
import board  # noqa: E402

GREEN = [{"status": "COMPLETED", "conclusion": "SUCCESS"}]
RED = [{"status": "COMPLETED", "conclusion": "FAILURE"}]


def pr(merge="CLEAN", rollup=GREEN):
    return {"number": 12, "title": "PR", "state": "OPEN", "isDraft": False, "baseRefName": "main", "headRefName": "b",
            "headRefOid": "a" * 40, "reviewDecision": "", "files": [], "statusCheckRollup": rollup,
            "mergeStateStatus": merge, "author": {"login": "me"}, "assignees": []}


def board_with(**card):
    return board.normalize({"v": 4, "repo": "o/r", "cfg": {}, "asks": card.pop("asks", []), "tasks": [
        dict({"k": 1, "s": "prog", "t": "功能", "prs": [12], "rest": "無"}, **card)]})


class ConflictAtMerge(unittest.TestCase):
    def refresh(self, d, *prs_seen):
        wake, logs = [], []
        for p in prs_seen:
            board.refresh_pr(d, d["tasks"][0], {12: p}, logs, wake)
        return wake, logs

    def test_a_conflict_before_review_wakes_nobody_and_is_solved_at_merge(self):
        d = board_with()
        wake, logs = self.refresh(d, pr(), pr("DIRTY"))
        self.assertEqual([w for w in wake if "conflict" in w[1]], [])
        self.assertTrue(any("合併前再解" in x for x in logs))
        facts = board.card_facts(d, d["tasks"][0])
        self.assertIn("有衝突（合併前再解）", facts["prs"][0]["text"])
        self.assertNotIn("orch／dev 處理", facts["wait"])

    def test_heading_to_a_merge_a_conflict_wakes_orch(self):
        cases = {"in review": dict(s="rev", l="https://example.test/r"),
                 "sent for review": dict(review_request={"kind": "release", "prs": [12]}),
                 "released": dict(lgtm=[{"op": "grant", "prs": [12], "by": "user", "source": "user 說可以", "at": "11-09 17:42"}]),
                 "merge request": dict(asks=[{"h": 1, "k": "要你確認", "t": "可以合併嗎", "card": "K1", "purpose": "merge"}])}
        for name, card in cases.items():
            with self.subTest(name):
                d = board_with(**card)
                wake, _ = self.refresh(d, pr(), pr("DIRTY"))
                self.assertTrue(any(w[1].startswith("conflict #12") for w in wake))
                self.assertNotIn("合併前再解", board.card_facts(d, d["tasks"][0])["prs"][0]["text"])

    def test_red_ci_still_wakes_whatever_the_card(self):
        d = board_with()
        wake, _ = self.refresh(d, pr(), pr("DIRTY", RED))
        self.assertTrue(any(w[1].startswith("ci-red #12") for w in wake))
        self.assertIn("orch／dev 處理", board.card_facts(d, d["tasks"][0])["wait"])

    def test_a_later_conflict_is_not_an_urgent_board_change(self):
        d = board_with()
        self.refresh(d, pr())
        before = board.important_signature(d)
        self.refresh(d, pr("DIRTY"))
        self.assertEqual(board.important_signature(d), before)


if __name__ == "__main__":
    unittest.main()
