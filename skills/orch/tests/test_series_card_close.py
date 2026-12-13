"""Offline replay of an incident: a series card must not close when one PR merges while later work is under way.

Only disposable boards; never the live board.
"""

import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
sys.dont_write_bytecode = True
import board  # noqa: E402


class SeriesCardClose(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="orch-")
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name).resolve()
        env = patch.dict(os.environ, {
            "ORCH_STATE_DIR": str(base / "state"),
            "ORCH_BOARD": str(base / "board.json"),
            "ORCH_EVENTS": str(base / "events.jsonl"),
        })
        env.start()
        self.addCleanup(env.stop)
        for name in ("prepare_done", "queue_cleanup_intent"):
            p = patch.object(board, name, lambda *a, **k: None)
            p.start()
            self.addCleanup(p.stop)
        self.card = {"k": 40, "s": "prog", "t": "系列總卡", "a": "dev-k40", "d": "設計、後端 API、搬遷",
                     "prs": [1401], "prst": {"1401": "open"}, "l": "https://example.test/r"}
        self.data = board.normalize({"v": 4, "repo": "fixture", "tasks": [self.card]})
        self.card = self.data["tasks"][0]

    def send(self, kind, agent, ts, **extra):
        wakes = []
        board.apply_event(self.data, {"kind": kind, "agent": agent, "card": "K40", "summary": kind,
                                      "ts": ts, **extra}, wakes, [])
        return wakes

    def replay_until_first_merge(self):
        self.send("done", "dev-k40", "2026-11-02T17:42:00+08:00")
        self.send("started", "dev-k376inspect", "2026-11-03T00:00:00+08:00")
        self.send("stage", "dev-k376inspect", "2026-11-03T00:04:00+08:00", stage="dev")
        self.card["prst"]["1401"] = "merged"

    def test_first_pr_merge_with_later_helper_work_does_not_close(self):
        self.replay_until_first_merge()
        wakes = []
        board.pr_rule(self.data, self.card, [], wakes)
        self.assertEqual(self.card["s"], "prog")
        self.assertTrue(any("要不要移 Done" in w[1] for w in wakes))

    def test_check_does_not_suggest_done_while_an_agent_is_working(self):
        self.replay_until_first_merge()
        self.data["_live"] = {"dev-k376inspect": {"st": "working", "stage": "dev", "sum": "後端 API"}}
        out = board.check(self.data, None, None)
        self.assertFalse(any("要不要移 Done" in line for line in out), out)

    def test_owner_done_after_merge_still_closes(self):
        self.send("started", "dev-k40", "2026-11-02T10:00:00+08:00")
        self.card["prst"]["1401"] = "merged"
        self.send("done", "dev-k40", "2026-11-02T17:42:00+08:00")
        self.assertEqual(self.card["s"], "done")


if __name__ == "__main__":
    unittest.main()
