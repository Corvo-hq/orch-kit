"""Wake-noise regressions; all writes use temporary boards, never installed bp.

NOISE_SCRIPTS selects an unmodified scripts copy to reproduce failures.
CLI dispatch is exercised in-process with network, rendering and cleanup stubbed.
"""
import contextlib
import copy
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, os.environ.get("NOISE_SCRIPTS", str(SCRIPTS)))
sys.dont_write_bytecode = True
import board  # noqa: E402
import orch_events  # noqa: E402


class NoiseTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="orch-noise-")
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.path = str(self.base / "board.json")
        self.env = patch.dict(os.environ, {
            "ORCH_BOARD": self.path, "ORCH_EVENTS": str(self.base / "events.jsonl"),
            "ORCH_STATE_DIR": str(self.base / "state"), "HERDR_PANE_ID": "orch-pane"})
        self.env.start()
        self.addCleanup(self.env.stop)
        os.environ.pop("ORCH_AGENT", None)
        data = board.normalize({"v": 4, "repo": "fixture", "cfg": {
                                    "orch_pane": "orch-pane", "events": os.environ["ORCH_EVENTS"]},
                                "_seen": {"ev_path": os.environ["ORCH_EVENTS"], "ev_off": 0},
                                "tasks": [{"k": 30, "s": "prog", "t": "測試", "a": "worker"}],
                                "_live": {"worker": {"st": "working", "stage": "dev", "sum": "開發"}}})
        Path(self.path).write_text(json.dumps(data))
        with board.Board(self.path):
            pass

    def wakes(self):
        return board.read_wake(self.path)

    def load(self):
        return json.loads(Path(self.path).read_text())

    def mutate(self, change):
        with board.Board(self.path) as data:
            change(data)

    def cli(self, *args, run_cleanup=False):
        # This is not a bp process; all effects are confined to the disposable board.
        with patch.object(sys, "argv", ["board.py", "-b", self.path, *args]), \
             patch.object(board, "build", return_value="fixture chars"), \
             patch.object(board, "watch_banner", return_value=""), \
             patch.object(board, "state_banner", return_value=""), \
             patch.object(board, "prepare_done"), \
             (contextlib.nullcontext() if run_cleanup else patch.object(board, "clean_card", return_value="")), \
             patch.object(board, "queue_cleanup_intent"), \
             contextlib.redirect_stdout(io.StringIO()):
            board.main()

    def test_live_state_only_changes_are_silent(self):
        for state in ("idle", "done", "working", "idle"):
            self.mutate(lambda d: d["_live"]["worker"].update(st=state))
        self.assertEqual(self.wakes(), [])
        self.assertEqual(self.load()["_live"]["worker"]["st"], "idle")

    def test_live_stage_and_summary_each_wake(self):
        for change in ({"stage": "review-1"}, {"sum": "檢查完成"}):
            before = len(self.wakes())
            self.mutate(lambda d: d["_live"]["worker"].update(**change))
            self.assertEqual(len(self.wakes()), before + 1)

    def test_small_usage_and_reset_clock_changes_are_silent(self):
        for value in (1.1, 1.2, 2.1):
            self.mutate(lambda d: d["usage"][0].update(h5=value, wk=value, mo=value,
                                                       r5=f"{value}h", rw=f"{value}d", rm="30d", ok="now"))
        self.assertEqual(self.wakes(), [])
        self.assertEqual(self.load()["usage"][0]["wk"], 2.1)

    def test_usage_errors_and_default_model_changes_still_wake(self):
        for change in ({"err": "讀取失敗", "err_kind": "auth"},
                       {"def": {"model": "new", "effort": "high"}}):
            before = len(self.wakes())
            self.mutate(lambda d: d["usage"][0].update(**change))
            self.assertEqual(len(self.wakes()), before + 1)

    def test_usage_note_percentages_do_not_reintroduce_noise(self):
        for value in (1.1, 1.2, 1.3):
            self.mutate(lambda d: d["usage"][-1].update(note=f"Gemini 週 {value}%"))
            self.mutate(lambda d: d["usage"][-2].update(note=f"Auto {value}%・API 0%・超額 $1.00"))
        self.assertEqual(self.wakes(), [])

    def test_check_order_and_duplicates_are_silent_but_new_item_wakes(self):
        self.mutate(lambda d: d["_seen"].update(check=["甲", "乙"]))
        count = len(self.wakes())
        for items in (["乙", "甲"], ["甲", "乙", "甲"]):
            self.mutate(lambda d: d["_seen"].update(check=items))
            self.assertEqual(len(self.wakes()), count)
        self.mutate(lambda d: d["_seen"].update(check=["乙", "丙", "甲"]))
        self.assertEqual(len(self.wakes()), count + 1)
        self.assertIn("丙", self.wakes()[-1]["t"])

    def test_own_set_add_move_and_following_tick_are_silent(self):
        for args in (("set", "K30", "d=orch 已確認"),
                     ("add", "todo", "新增卡", "等安排"),
                     ("move", "K30", "todo")):
            self.cli(*args)
            with board.Board(self.path):
                pass
            self.assertEqual(self.wakes(), [])
        self.assertEqual(self.load()["tasks"][0]["d"], "orch 已確認")
        self.assertEqual(len(self.load()["tasks"]), 2)

    def test_tagged_agent_even_empty_tag_does_not_suppress_wake(self):
        for tag in ("worker", ""):
            with patch.dict(os.environ, {"ORCH_AGENT": tag}):
                self.cli("set", "K30", f"d=小弟修改{tag}")
        self.assertEqual(len(self.wakes()), 2)

    def test_own_move_done_acknowledges_nested_cleanup_bookkeeping(self):
        # No real cleanup, git or herdr: only exercise the nested pending-record writes.
        data = self.load()
        data["cfg"].update(repo_dir=str(self.base), auto_cleanup="safe")
        data["tasks"][0]["cwd"] = str(self.base / "gone-worker")
        data["_seen"]["wake_content"] = board.wake_content(data)
        data["_seen"]["wake_signature"] = board.wake_signature(data)
        Path(self.path).write_text(json.dumps(data))
        with patch.object(board, "clean_card_once", return_value="等待下一次收尾"), \
             patch.object(board, "cleanup_finished", return_value=False):
            self.cli("move", "K30", "done", run_cleanup=True)
        self.assertEqual(self.wakes(), [])
        self.assertEqual(self.load()["tasks"][0]["cleanup_pending"]["attempts"], 1)
        with board.Board(self.path):
            pass
        self.assertEqual(self.wakes(), [])

    def test_daemon_cleanup_pending_change_in_orch_environment_still_wakes(self):
        with patch.object(board, "prepare_done"):
            self.mutate(lambda d: d["tasks"][0].update(s="done"))
        before = len(self.wakes())
        board.set_pending(self.path, 30, {"why": "背景清理失敗", "attempts": 1})
        self.assertEqual(len(self.wakes()), before + 1)

    def test_other_terminal_and_unidentified_tool_still_wake(self):
        with patch.dict(os.environ, {"HERDR_PANE_ID": "other-pane"}):
            self.cli("set", "K30", "d=別人修改")
        os.environ.pop("HERDR_PANE_ID")
        self.cli("set", "K30", "d=工具修改")
        self.assertEqual(len(self.wakes()), 2)

    def test_external_edit_before_own_write_is_not_acknowledged_away(self):
        data = self.load()
        data["tasks"][0]["d"] = "外部更新"
        Path(self.path).write_text(json.dumps(data))
        self.cli("set", "K30", "wait=orch 已看到")
        self.assertEqual(len(self.wakes()), 1)
        self.assertIn("外部更新", self.wakes()[0]["t"])
        self.assertNotIn("orch 已看到", self.wakes()[0]["t"])
        with board.Board(self.path):
            pass
        self.assertEqual(len(self.wakes()), 1)

    def test_own_overwrite_still_reports_external_value(self):
        data = self.load()
        data["tasks"][0]["d"] = "外部內容即使被覆寫也要通知"
        Path(self.path).write_text(json.dumps(data))
        self.cli("set", "K30", "d=orch 新內容")
        self.assertIn("外部內容即使被覆寫也要通知", self.wakes()[0]["t"])
        self.assertNotIn("orch 新內容", self.wakes()[0]["t"])

    def test_own_edit_failure_does_not_acknowledge_or_wake(self):
        before = Path(self.path).read_bytes()
        with self.assertRaises(ValueError):
            self.cli("set", "K30", "malformed")
        self.assertEqual(Path(self.path).read_bytes(), before)
        self.assertEqual(self.wakes(), [])

    def test_external_card_ci_pr_and_new_check_still_wake(self):
        for change in (lambda d: d["tasks"][0].update(d="外部更新"),
                       lambda d: d["tasks"][0].update(prci={"7": "綠"}),
                       lambda d: d["tasks"][0].update(prst={"7": "merged"}),
                       lambda d: d["_seen"].update(check=["新的待處理項目"])):
            before = len(self.wakes())
            self.mutate(change)
            self.assertEqual(len(self.wakes()), before + 1)

    def test_each_report_event_survives_own_edit_and_is_consumed_once(self):
        self.cli("set", "K30", "d=已安排")
        data = self.load()
        data["cfg"]["events"] = os.environ["ORCH_EVENTS"]
        data["_seen"].update(ev_path=os.environ["ORCH_EVENTS"], ev_off=0)
        expected = []
        for kind in orch_events.KINDS:
            expected.append(kind)
            orch_events.append(os.environ["ORCH_EVENTS"], orch_events.make(
                kind, "小弟回報", agent="worker", card="K30"))
        wakes = []
        self.assertEqual(board.read_events(data, wakes, []), len(expected))
        self.assertEqual(len(wakes), len(expected))
        self.assertEqual([w[0] for w in wakes], ["log" if k in ("started", "stage") else "now" for k in expected])
        self.assertEqual(board.read_events(data, wakes, []), 0)

    def test_events_only_tick_in_orch_environment_is_not_suppressed(self):
        orch_events.append(os.environ["ORCH_EVENTS"], orch_events.make(
            "stage", "又有進展", agent="worker", card="K30", stage="review-1"))
        with patch.object(board, "check", return_value=[]):
            self.cli("tick", "--events-only")
        self.assertTrue(any("又有進展" in w["t"] for w in self.wakes()))
        self.assertTrue(any(w["t"].startswith("board-change ") for w in self.wakes()))

    def usage(self, **values):
        self.mutate(lambda d: d["usage"][0].update(**values))

    def alerts(self):
        return [w for w in self.wakes() if w["t"].startswith("usage-threshold ")]

    def test_usage_thresholds_strictly_above_and_once(self):
        self.usage(wk=75, h5=90)
        self.assertEqual(self.wakes(), [])
        self.usage(wk=75.1)
        self.assertEqual(len(self.alerts()), 1)
        self.assertIn("週用量首次超過 75%", self.alerts()[0]["t"])
        self.usage(wk=90)
        self.assertEqual(len(self.alerts()), 1)
        self.usage(wk=90.1, h5=90.1)
        self.assertEqual(len(self.alerts()), 3)
        for value in (91, 92, 89, 94):
            self.usage(wk=value, h5=value)
        self.assertEqual(len(self.alerts()), 3)
        self.assertEqual(len(self.wakes()), 3)
        self.assertTrue(all(w["lvl"] == "now" for w in self.alerts()))

    def test_large_jump_alerts_both_weekly_thresholds_once(self):
        self.usage(wk=95)
        self.assertEqual(len(self.alerts()), 2)
        self.usage(wk=96)
        self.assertEqual(len(self.alerts()), 2)

    def test_usage_alerts_are_per_account_and_persist_across_transactions(self):
        self.usage(wk=76)
        self.mutate(lambda d: d["usage"][1].update(wk=76))
        self.assertEqual(len(self.alerts()), 2)
        self.assertIn("claude-main", self.alerts()[0]["t"])
        self.assertIn("claude-spare", self.alerts()[1]["t"])
        for _ in range(3):
            with board.Board(self.path):
                pass
        self.assertEqual(len(self.alerts()), 2)

    def test_new_quota_window_rearms_only_its_metric(self):
        self.usage(wk=95, h5=95, rw="week-a", r5="5h-a")
        self.assertEqual(len(self.alerts()), 3)
        self.usage(wk=1, h5=1, rw="week-b", r5="5h-a")
        self.usage(wk=95, h5=95)
        self.assertEqual(len(self.alerts()), 5)
        self.usage(h5=1, r5="5h-b")
        self.usage(h5=95)
        self.assertEqual(len(self.alerts()), 6)

    def test_missing_reset_metadata_does_not_repeat_same_window_alert(self):
        self.usage(wk=76)
        self.usage(wk=77, rw="week-a")
        self.mutate(lambda d: d["usage"][0].pop("rw"))
        self.usage(wk=78, rw="week-a")
        self.assertEqual(len(self.alerts()), 1)

    def test_same_clock_5h_window_next_day_rearms_but_midnight_does_not(self):
        self.usage(h5=91, r5="02:00", ok="10-29 23:00")
        self.usage(h5=92, r5="02:00", ok="10-30 01:00")
        self.assertEqual(len(self.alerts()), 1)
        self.usage(h5=1, r5="02:00", ok="10-30 23:00")
        self.usage(h5=91, r5="02:00", ok="10-31 01:00")
        self.assertEqual(len(self.alerts()), 2)

    def test_read_error_and_unknown_value_do_not_spend_threshold_alert(self):
        self.usage(wk=None)
        self.usage(wk=95, err="讀取失敗")
        self.assertEqual(self.alerts(), [])
        self.mutate(lambda d: d["usage"][0].pop("err"))
        self.assertEqual(len(self.alerts()), 2)

    def test_failed_and_readonly_threshold_updates_do_not_spend_alert(self):
        with self.assertRaises(RuntimeError):
            with board.Board(self.path) as data:
                data["usage"][0]["wk"] = 76
                raise RuntimeError("abort")
        with board.Board(self.path, write=False) as data:
            data["usage"][0]["wk"] = 76
        self.assertEqual(self.wakes(), [])
        self.usage(wk=76)
        self.assertEqual(len(self.alerts()), 1)

    def test_legacy_snapshot_is_reprojected_without_noise_or_losing_external_edit(self):
        data = self.load()
        old_content = copy.deepcopy(data["_seen"]["wake_content"])
        old_content["_live"]["worker"]["st"] = "working"
        old_content["usage"][0].update(wk=1.1, h5=1.1)
        old_content["check"] = ["乙", "甲"]
        data["_seen"].update(wake_content=old_content, wake_signature="old-policy-signature", check=["甲", "乙"])
        data["usage"][0].update(wk=1.2, h5=1.2)
        data["_live"]["worker"]["st"] = "idle"
        Path(self.path).write_text(json.dumps(data))
        with board.Board(self.path):
            pass
        self.assertEqual(self.wakes(), [])
        data = self.load()
        data["tasks"][0]["d"] = "遷移後的外部修改"
        Path(self.path).write_text(json.dumps(data))
        with board.Board(self.path):
            pass
        self.assertEqual(len(self.wakes()), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
