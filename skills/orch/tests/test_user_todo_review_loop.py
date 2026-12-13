"""A card with a user to-do (bp ask --card) and a working agent no longer flips between In Review and In Progress.

The bug: the tick moved the card to rev because a released card had a linked user to-do, rev_agent_sync moved it
back three minutes later because its agent was working, and woke orch each time (four wakes in 15 minutes).
In-memory boards and a patched clock only.
"""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
sys.dont_write_bytecode = True
import board  # noqa: E402


def released_card_with_a_user_todo(working=True):
    d = board.normalize({"v": 4, "repo": "o/r", "cfg": {}, "tasks": [
        {"k": 1, "s": "prog", "t": "工具收斂", "a": "dev-a", "rest": "無", "l": "https://example.test/result",
         "lgtm": [{"op": "grant", "scope": "result", "result": "https://example.test/result", "by": "user",
                   "source": "user 說可以", "at": "11-09 17:42"}]}],
        "asks": [{"h": 3, "k": "要你確認", "t": "切換前先停 watch", "card": "K1", "at": "11-09 17:40"}]})
    d["_live"] = {"dev-a": {"st": "working" if working else "idle", "stage": "dev", "sum": ""}}
    d.setdefault("_seen", {})
    return d


class Loop(unittest.TestCase):
    def ticks(self, d, minutes):
        """One recompute + rev_agent_sync per minute, the clock moving on; returns the states seen and the wakes."""
        states, wake = [], []
        start = 1_800_000_000
        for m in range(minutes):
            with patch.object(board.time, "time", return_value=start + 60 * m):
                board.recompute_card(d, d["tasks"][0])
                board.rev_agent_sync(d, wake)
            states.append(d["tasks"][0]["s"])
        return states, wake

    def test_a_working_agent_keeps_the_card_in_progress_and_orch_is_not_woken(self):
        d = released_card_with_a_user_todo()
        states, wake = self.ticks(d, 15)
        self.assertEqual(set(states), {"prog"})
        self.assertEqual(wake, [])

    def test_once_the_agent_stops_the_card_goes_to_review(self):
        d = released_card_with_a_user_todo()
        self.ticks(d, 3)
        d["_live"]["dev-a"]["st"] = "idle"
        states, wake = self.ticks(d, 2)
        self.assertEqual(states[-1], "rev")
        self.assertEqual(wake, [])

    def test_a_card_already_in_review_still_falls_back_on_lasting_work(self):
        d = released_card_with_a_user_todo(working=False)
        board.recompute_card(d, d["tasks"][0])
        self.assertEqual(d["tasks"][0]["s"], "rev")
        d["tasks"][0]["review_request"] = {"kind": "result", "text": "看結果"}
        d["_live"]["dev-a"]["st"] = "working"
        states, wake = self.ticks(d, 5)
        self.assertEqual(states[-1], "prog")  # rev_agent_sync's rule for real work on a reviewed card is unchanged
        self.assertEqual(len(wake), 1)


if __name__ == "__main__":
    unittest.main()
