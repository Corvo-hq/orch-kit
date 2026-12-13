"""An In Review card must not fall back for Claude's idle compaction.

"Compacted while idle" made herdr report working for a few seconds, and one tick moved the card
back to In Progress. Now it falls back only when the work lasts (two samples and REV_WORKING_S) or a PR's head
moved since it was submitted.
"""
from pathlib import Path
import sys
import unittest
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
sys.dont_write_bytecode = True
import board  # noqa: E402

WORKING, IDLE = {"dev-x": {"st": "working"}}, {"dev-x": {"st": "idle"}}


def rev_card(head="aaa", submitted="aaa"):
    return {"k": 1, "s": "rev", "t": "移除 Archive", "d": "x", "a": "dev-x", "prs": [12], "prci": {"12": "CI 綠"},
            "prst": {"12": "open"}, "rest": "無", "prfacts": {"12": {"head": head}},
            "review_request": {"kind": "release", "prs": [12], "text": "", "heads": {"12": submitted}}}


class RevBlip(unittest.TestCase):
    def setUp(self):
        self.clock = 1_000_000.0
        p = mock.patch.object(board.time, "time", side_effect=lambda: self.clock)
        p.start()
        self.addCleanup(p.stop)
        self.t = rev_card()
        self.d = {"tasks": [self.t], "asks": [], "_live": {}, "_seen": {}, "log": [], "cfg": {}, "sources": {}}
        self.wake = []

    def tick(self, live, after=60):
        self.clock += after
        self.d["_live"] = live
        board.rev_agent_sync(self.d, self.wake)

    def test_idle_compaction_blip_keeps_the_review(self):
        self.tick(WORKING)
        self.tick(IDLE)
        self.tick(WORKING, after=board.REV_WORKING_S)  # a later blip starts its own clock
        self.tick(IDLE)
        self.assertEqual(self.t["s"], "rev")
        self.assertIn("review_request", self.t)
        self.assertEqual(self.wake, [])
        self.assertEqual(self.d["_seen"]["rev_working"], {})

    def test_two_quick_samples_are_not_sustained_work(self):
        self.tick(WORKING)
        self.tick(WORKING, after=5)  # e.g. a manual bp sync right after the tick
        self.assertEqual(self.t["s"], "rev")

    def test_sustained_work_moves_the_card_back(self):
        for _ in range(3):
            self.tick(WORKING)
            self.assertEqual(self.t["s"], "rev")
        self.tick(WORKING)
        self.assertEqual(self.t["s"], "prog")
        self.assertNotIn("review_request", self.t)
        self.assertEqual(self.wake[0][0], "now")
        self.assertIn("連續在跑 3 分鐘", self.wake[0][1])
        self.assertEqual(self.d["_seen"]["rev_working"], {})

    def test_new_commit_on_the_pr_moves_back_at_once(self):
        self.t["prfacts"]["12"]["head"] = "bbb"
        self.tick(WORKING)
        self.assertEqual(self.t["s"], "prog")
        self.assertIn("#12 送審後有新 commit", self.wake[0][1])

    def test_new_commit_without_a_working_agent_stays_for_orch(self):
        # Unchanged: a moved head on an idle card is shown as 「送審後版本已更新」 for orch to confirm.
        self.t["prfacts"]["12"]["head"] = "bbb"
        self.tick(IDLE)
        self.assertEqual(self.t["s"], "rev")


if __name__ == "__main__":
    unittest.main()
