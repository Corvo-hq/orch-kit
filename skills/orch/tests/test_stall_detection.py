"""Offline stall regressions: disposable boards, fake clocks and fake herdr screens.

STALL_SCRIPTS selects the untouched baseline to reproduce failures.
No test talks to the real board, watcher, herdr, network or event log.
"""
import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, os.environ.get("STALL_SCRIPTS", str(SCRIPTS)))
sys.dont_write_bytecode = True
import board  # noqa: E402
import orch_events  # noqa: E402


class StallTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="orch-stall-")
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.events = self.base / "events.jsonl"
        self.path = str(self.base / "board.json")
        env = patch.dict(os.environ, {
            "ORCH_BOARD": self.path, "ORCH_EVENTS": str(self.events),
            "ORCH_STATE_DIR": str(self.base / "state"), "HERDR_PANE_ID": "orch-pane"})
        env.start()
        self.addCleanup(env.stop)
        self.clock = 1_800_000_000.0
        self.card = {"k": 30, "s": "prog", "t": "停住測試", "a": "worker"}
        self.data = board.normalize({"v": 4, "repo": "fixture", "tasks": [self.card],
            "cfg": {"events": str(self.events), "orch_pane": "orch-pane"},
            "_seen": {"ev_path": str(self.events), "ev_off": 0}})
        self.live = {"worker": {"st": "working", "stage": "dev", "sum": "處理中",
            "cwd": str(self.base / "worker"), "pane": "worker-pane", "q": ""}}
        self.screen = subprocess.CompletedProcess([], 0, "Selected model is at capacity", "")
        screen_patch = patch.object(board, "sh", side_effect=lambda *a, **kw: self.screen)
        self.sh = screen_patch.start()
        self.addCleanup(screen_patch.stop)

    def sync(self, advance=0, state=None, live=True):
        self.clock += advance
        if state:
            self.live["worker"]["st"] = state
        wakes = []
        with patch.object(board.time, "time", return_value=self.clock):
            board.sync(self.data, None, self.live if live else None, wakes)
        self.all_wakes = wakes
        return [w for w in wakes if w[1].startswith("idle-unreported ")]

    def report(self, kind, agent="worker", card="K30"):
        ev = orch_events.make(kind, "有回報", agent=agent, card=card)
        orch_events.append(str(self.events), ev)

    def new_turn(self, agent="worker", card="K30"):
        # A new stop starts only after the agent reports again; a herdr working sample alone does not rearm.
        self.report("started", agent=agent, card=card)
        self.sync(state="working")

    def restart_process(self):
        # Only serialized board data survives a background tick/process restart.
        self.data = json.loads(json.dumps(self.data))
        self.card = self.data["tasks"][0]

    def test_idle_and_done_alert_strictly_after_ten_minutes(self):
        for state in ("idle", "done"):
            with self.subTest(state=state):
                self.new_turn()
                self.assertEqual(self.sync(state=state), [])
                self.assertEqual(self.sync(599), [])
                self.assertEqual(self.sync(1), [])
                wakes = self.sync(1)
                self.assertEqual(len(wakes), 1)
                self.assertEqual(wakes[0][0], "now")
                self.assertIn("K30", wakes[0][1])
                self.assertIn("worker", wakes[0][1])
                self.assertIn("停住 10 分鐘沒回報", wakes[0][1])

    def test_each_stop_alerts_once_across_state_flips_and_process_restarts(self):
        self.sync(state="idle")
        self.assertEqual(len(self.sync(601)), 1)
        self.restart_process()
        self.assertEqual(self.sync(600, state="done"), [])
        self.assertEqual(self.sync(600, state="idle"), [])
        self.assertEqual(self.sh.call_count, 1)

    def test_working_blip_without_report_does_not_rearm_a_sent_alert(self):
        self.sync(state="idle")
        self.assertEqual(len(self.sync(601)), 1)
        self.sync(10, state="working")
        self.sync(10, state="idle")
        self.assertEqual(self.sync(601), [])
        self.assertEqual(self.sync(3600), [])

    def test_hook_idle_unreported_counts_as_this_stops_wake(self):
        self.sync(state="working")
        self.sync(state="idle")
        self.report("idle-unreported")
        wakes = self.sync(601)
        self.assertEqual(len(wakes), 1)
        self.assertNotIn("沒回報", wakes[0][1])
        self.assertEqual(self.sync(3600), [])

    def test_background_wait_is_not_a_stall_until_the_job_ends(self):
        self.new_turn()
        self.live["worker"]["bg"] = True
        self.assertEqual(self.sync(state="done"), [])
        self.assertEqual(self.sync(7200), [])
        self.live["worker"]["bg"] = False
        self.assertEqual(self.sync(), [])
        self.assertEqual(self.sync(599), [])
        self.assertEqual(len(self.sync(2)), 1)

    def test_report_after_sent_alert_rearms_for_the_next_stop(self):
        self.sync(state="idle")
        self.assertEqual(len(self.sync(601)), 1)
        self.new_turn()
        self.sync(10, state="idle")
        self.assertEqual(self.sync(600), [])
        self.assertEqual(len(self.sync(1)), 1)

    def test_progress_report_rearms_even_when_working_transition_was_not_sampled(self):
        self.sync(state="idle")
        self.assertEqual(len(self.sync(601)), 1)
        self.report("stage")
        self.assertEqual(self.sync(60, live=False), [])
        self.assertEqual(self.sync(1), [])
        self.assertEqual(self.sync(600), [])
        self.assertEqual(len(self.sync(1)), 1)

    def test_capacity_rate_and_usage_errors_are_named_without_copying_screen(self):
        for screen, expected in (("Selected model is at capacity", "model is at capacity"),
                                 ("HTTP 429: RATE LIMIT exceeded", "rate limit"),
                                 ("You've hit your usage limit", "usage limit")):
            with self.subTest(screen=screen):
                self.new_turn()
                self.screen = subprocess.CompletedProcess([], 0, screen + "\nprivate screen detail", "")
                self.sync(state="idle")
                wakes = self.sync(601)
                self.assertEqual(len(wakes), 1)
                self.assertIn(expected, wakes[0][1])
                self.assertNotIn("private screen detail", wakes[0][1])
                self.assertEqual(self.sh.call_args.args[:3], ("herdr", "agent", "read"))
                self.assertEqual(self.sh.call_args.args[3], "worker-pane")

    def test_screen_failure_timeout_malformed_or_unrecognized_uses_plain_fallback(self):
        for output in (subprocess.CompletedProcess([], 1, "model is at capacity", "failed"),
                       subprocess.CompletedProcess([], 0, "normal prompt", ""),
                       subprocess.CompletedProcess([], 0, "", ""),
                       OSError("cannot read screen"), subprocess.TimeoutExpired("herdr", 1)):
            with self.subTest(output=output):
                self.new_turn()
                self.sync(state="idle")
                self.sh.side_effect = output if isinstance(output, Exception) else lambda *a, **kw: output
                wakes = self.sync(601)
                self.assertEqual(len(wakes), 1)
                self.assertIn("停住 10 分鐘沒回報", wakes[0][1])
                self.assertNotIn("model is at capacity", wakes[0][1])
        self.sh.side_effect = lambda *a, **kw: self.screen

    def test_terminal_reports_during_stop_suppress_extra_wake(self):
        # pr-open too: an agent that opened a PR is waiting on the review, not stalled.
        for kind in ("done", "blocked", "question", "waiting", "pr-open"):
            with self.subTest(kind=kind):
                self.sync(state="working")
                self.sync(state="idle")
                self.report(kind)
                self.sync(300, live=False)  # the event-only tick must remember it
                self.restart_process()
                self.assertEqual(self.sync(301), [])
                self.assertEqual(self.sync(600), [])
        self.sh.assert_not_called()

    def test_report_and_working_transition_in_same_tick_keeps_the_report(self):
        self.sync(state="idle")
        self.report("done")
        self.sync(30, state="working")
        self.sync(30, state="idle")
        self.assertEqual(self.sync(601), [])

    def test_done_survives_a_later_working_blip_until_new_work_reports(self):
        # Claude's idle compaction shows working for a moment about an hour after done.
        self.new_turn()
        self.report("done")
        self.sync(state="idle")
        self.sync(3600, state="working")
        self.sync(30, state="idle")
        self.assertEqual(self.sync(601), [])
        self.assertEqual(self.sync(3600), [])
        self.new_turn()
        self.sync(state="idle")
        self.assertEqual(len(self.sync(601)), 1)

    def test_working_resumes_after_report_and_rearms(self):
        self.sync(state="idle")
        self.report("waiting")
        self.sync(300)
        self.sync(1, state="working")
        self.sync(1, state="idle")
        self.assertEqual(len(self.sync(601)), 1)

    def test_previously_reported_done_suppresses_even_after_helper_overwrites_card_event(self):
        self.card["a"] = "owner,worker"
        self.report("done")
        self.report("stage", agent="owner")
        self.sync(state="idle")
        self.assertEqual(self.sync(601), [])
        self.sh.assert_not_called()

    def test_install_seeds_old_report_history_without_replaying_wakes(self):
        self.card["a"] = "owner,worker"
        self.report("done")
        self.report("stage", agent="owner")
        self.data["_seen"]["ev_off"] = self.events.stat().st_size
        self.sync(state="idle")
        self.assertEqual(self.all_wakes, [])
        self.assertEqual(self.sync(601), [])
        self.sh.assert_not_called()

    def test_done_and_inactive_agents_are_skipped_while_live_control_still_alerts(self):
        # A positive control makes the exclusion requirements fail against the old no-watch code.
        for column in ("todo", "rev", "done", "prog"):
            with self.subTest(column=column):
                self.data["tasks"] = [self.card]
                self.card.update(s=column, a="worker")
                self.data["tasks"].append({"k": 32, "s": "prog", "t": "未回報對照", "a": "helper"})
                self.live["helper"] = {**self.live["worker"], "pane": "helper-pane", "st": "working"}
                self.report("started", agent="helper", card="K32")
                self.sync(state="working")
                if column == "prog":
                    self.report("done")
                    self.sync()
                self.live["helper"]["st"] = "idle"
                self.sync(state="idle")
                wakes = self.sync(601)
                self.assertEqual(len(wakes), 1)
                self.assertIn("| helper：", wakes[0][1])
                self.assertNotIn("| worker：", wakes[0][1])

    def test_report_on_old_completed_card_does_not_suppress_new_assignment(self):
        self.data["tasks"].append({"k": 28, "s": "done", "t": "以前工作", "a": "worker"})
        self.report("done", card="K28")
        self.data["_seen"]["ev_off"] = self.events.stat().st_size
        self.sync(state="idle")
        wakes = self.sync(601)
        self.assertEqual(len(wakes), 1)
        self.assertIn("K30", wakes[0][1])

    def test_initial_event_cursor_still_skips_history_and_remembers_old_done(self):
        self.report("done")
        self.data["_seen"] = {}
        self.sync(state="idle")
        self.assertEqual(self.all_wakes, [])
        self.assertEqual(self.data["_seen"]["ev_off"], self.events.stat().st_size)
        self.assertEqual(self.sync(601), [])

    def test_terminal_report_after_omitted_working_sample_does_not_hide_other_agent(self):
        self.card["a"] = "worker,helper"
        self.live["helper"] = {**self.live["worker"], "pane": "helper-pane"}
        self.sync(state="idle")
        self.report("waiting")
        self.sync(300)
        self.sync(1, state="?")
        self.sync(1, state="working")
        self.sync(1, state="idle")
        self.assertEqual(len(self.sync(601)), 1)

    def test_legacy_done_card_facts_suppress_without_event_history(self):
        self.card["odone"] = "2026-10-29T10:00:00+08:00"
        self.card["ev"] = {"kind": "stage", "agent": "helper", "summary": "檢查中"}
        self.sync(state="idle")
        self.assertEqual(self.sync(601), [])
        self.sh.assert_not_called()

    def test_terminal_card_event_fallback_without_history(self):
        self.card["ev"] = {"kind": "done", "summary": "已交付"}
        self.sync(state="done")
        self.assertEqual(self.sync(601), [])
        self.sh.assert_not_called()

    def test_owner_done_fact_survives_incomplete_old_history(self):
        self.report("stage")
        self.data["_seen"]["ev_off"] = self.events.stat().st_size
        self.card["odone"] = "2026-10-29T10:00:00+08:00"
        self.card["ev"] = {"kind": "done", "summary": "已交付"}
        self.sync(state="done")
        self.assertEqual(self.sync(601), [])
        self.sh.assert_not_called()

    def test_todo_review_done_and_unassigned_agents_do_not_alert(self):
        for state in ("todo", "rev", "done"):
            with self.subTest(state=state):
                self.card["s"] = state
                self.sync(state="idle")
                self.assertEqual(self.sync(601), [])
        self.card.update(s="prog", a="other")
        self.sync(state="idle")
        self.assertEqual(self.sync(601), [])
        self.sh.assert_not_called()

    def test_moving_out_of_progress_cancels_timer_and_return_starts_fresh(self):
        self.sync(state="idle")
        self.sync(300)
        self.card["s"] = "todo"
        self.sync(1000)
        self.card["s"] = "prog"
        self.assertEqual(self.sync(), [])
        self.assertEqual(self.sync(600), [])
        self.assertEqual(len(self.sync(1)), 1)

    def test_reports_from_other_agent_or_card_do_not_hide_stall(self):
        self.card["a"] = "worker,helper"
        self.data["tasks"].append({"k": 32, "s": "prog", "t": "別張卡", "a": "worker"})
        self.sync(state="idle")
        self.report("done", agent="helper")
        self.report("waiting", card="K32")
        wakes = self.sync(601)
        self.assertEqual(len(wakes), 1)
        self.assertIn("K30", wakes[0][1])
        self.assertNotIn("K32", wakes[0][1])

    def test_two_stopped_agents_are_independent(self):
        self.card["a"] = "worker,helper"
        self.live["helper"] = {**self.live["worker"], "pane": "helper-pane", "st": "done"}
        self.sync(state="idle")
        wakes = self.sync(601)
        self.assertEqual(len(wakes), 2)
        self.assertTrue(any("| worker：" in w[1] for w in wakes))
        self.assertTrue(any("| helper：" in w[1] for w in wakes))
        self.assertEqual(self.sync(600), [])

    def test_missing_or_unknown_agent_breaks_continuous_stop(self):
        for absent in (True, False):
            with self.subTest(absent=absent):
                self.sync(state="idle")
                agent = self.live.pop("worker") if absent else self.live["worker"]
                if not absent:
                    agent["st"] = "?"
                self.sync(601)
                self.live["worker"] = agent
                self.assertEqual(self.sync(state="idle"), [])
                self.assertEqual(len(self.sync(601)), 1)

    def test_failed_list_and_event_only_ticks_never_read_stale_screen(self):
        self.sync(state="idle")
        self.assertEqual(self.sync(601, live=False), [])
        self.sh.assert_not_called()
        self.assertEqual(len(self.sync()), 1)

    def test_replaced_pane_gets_new_grace_period(self):
        self.sync(state="idle")
        self.live["worker"]["pane"] = "new-pane"
        self.assertEqual(self.sync(601), [])
        self.assertEqual(len(self.sync(601)), 1)

    def test_regular_background_tick_queues_now_without_state_flip_noise(self):
        Path(self.path).write_text(json.dumps(self.data))
        def tick(at, state):
            self.live["worker"]["st"] = state
            with patch.object(board.time, "time", return_value=at), \
                 patch.object(sys, "argv", ["board.py", "-b", self.path, "tick"]), \
                 patch.object(board, "agents", return_value=self.live), \
                 patch.object(board, "open_prs", return_value=None), \
                 patch.object(board, "retry_cleanup_pending", return_value=[]), \
                 patch.object(board, "autofill", return_value=[]), \
                 patch.object(board, "check", return_value=[]), \
                 patch.object(board, "sync_usage", return_value=([], [])), \
                 patch.object(board, "orphan_reminder", return_value=[]), \
                 patch.object(board, "build", return_value="fixture"), \
                 patch.object(board, "watch_banner", return_value=""), \
                 patch.object(board, "state_banner", return_value=""), \
                 contextlib.redirect_stdout(io.StringIO()):
                board.main()
        tick(self.clock, "working")
        tick(self.clock + 60, "idle")
        before = board.read_wake(self.path)
        tick(self.clock + 660, "done")
        self.assertEqual(board.read_wake(self.path), before)
        tick(self.clock + 661, "idle")
        stalls = [w for w in board.read_wake(self.path) if w["t"].startswith("idle-unreported ")]
        self.assertEqual(len(stalls), 1)
        self.assertEqual(stalls[0]["lvl"], "now")
        tick(self.clock + 1200, "done")
        self.assertEqual(len([w for w in board.read_wake(self.path)
                              if w["t"].startswith("idle-unreported ")]), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
