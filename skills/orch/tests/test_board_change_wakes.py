"""Notification regressions use disposable boards and no daemon or network."""

import contextlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, os.environ.get("GONE_SCRIPTS", str(SCRIPTS)))
sys.dont_write_bytecode = True
import board  # noqa: E402


class BoardChangeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="orch-board-")
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.path = str(self.base / "board.json")
        data = board.normalize({"v": 4, "repo": "fixture", "tasks": [
            {"k": 20, "s": "prog", "t": "修正收卡", "wait": "等檢查"},
            {"k": 22, "s": "prog", "t": "第二張卡", "wait": "等報告"}]})
        Path(self.path).write_text(json.dumps(data))
        self.env = patch.dict(os.environ, {
            "ORCH_STATE_DIR": str(self.base / "state"), "ORCH_BOARD": self.path,
            "ORCH_EVENTS": str(self.base / "events.jsonl"), "ORCH_NO_CTX": "1"})
        self.env.start()
        self.addCleanup(self.env.stop)

    def wakes(self):
        return board.read_wake(self.path)

    def test_multiple_cards_and_fields_share_one_notification(self):
        with board.Board(self.path) as data:
            data["tasks"][0].update(wait="可收卡", d="已驗證")
            data["tasks"][1]["wait"] = "報告已交"
        wakes = self.wakes()
        self.assertEqual(len(wakes), 1)
        self.assertEqual(wakes[0]["lvl"], "log")
        text = wakes[0]["t"]
        for expected in ("K20 wait", "等檢查", "可收卡", "K20 d", "已驗證",
                         "K22 wait", "等報告", "報告已交", "→"):
            self.assertIn(expected, text)

    def test_added_removed_cards_and_fields_are_explicit(self):
        with board.Board(self.path) as data:
            data["tasks"][0].pop("wait")
            data["tasks"].pop()
            data["tasks"].append({"k": 30, "s": "todo", "t": "新任務"})
        text = self.wakes()[0]["t"]
        for expected in ("K20 wait", "等檢查", "（無）", "K22 刪除", "K30 新增", "新任務"):
            self.assertIn(expected, text)

    def test_long_values_are_shortened_and_newlines_escaped(self):
        with board.Board(self.path) as data:
            data["tasks"][0]["wait"] = "新內容\n" + "長" * 500
        text = self.wakes()[0]["t"]
        self.assertIn("K20 wait", text)
        self.assertIn("新內容", text)
        self.assertIn("…", text)
        self.assertNotIn("長" * 81, text)
        self.assertNotIn("\n", text)

    def test_non_card_and_nested_fields_are_described(self):
        with board.Board(self.path) as data:
            data["cfg"]["auto_cleanup"] = "safe"
            data["tasks"][0]["prfacts"] = {"7": {"state": "open", "checked_at": 1}}
            data["usage"][0]["h5"] = 1.1
        text = self.wakes()[0]["t"]
        for expected in ("cfg.auto_cleanup", "safe", "K20 prfacts", "open"):
            self.assertIn(expected, text)
        self.assertNotIn("usage[0].h5", text)  # numeric telemetry is not actionable
        self.assertEqual(len(self.wakes()), 1)

    def test_external_edit_uses_previous_successful_snapshot(self):
        with board.Board(self.path):
            pass
        data = json.loads(Path(self.path).read_text())
        data["tasks"][1]["wait"] = "外部更新"
        Path(self.path).write_text(json.dumps(data))
        with board.Board(self.path):
            pass
        text = self.wakes()[0]["t"]
        for expected in ("K22 wait", "等報告", "外部更新", "→"):
            self.assertIn(expected, text)

    def test_heartbeat_noop_failed_and_readonly_transactions_do_not_wake(self):
        with board.Board(self.path) as data:
            data["tasks"][0]["prfacts"] = {"7": {"state": "open", "checked_at": 1}}
        count = len(self.wakes())
        with board.Board(self.path) as data:
            data["tasks"][0]["prfacts"]["7"]["checked_at"] = 2
            data["usage"][0]["ok"] = "11:00"
            data["updated_ts"] = 999
        with board.Board(self.path):
            pass
        with board.Board(self.path, write=False) as data:
            data["tasks"][0]["wait"] = "唯讀不寫"
        with self.assertRaises(RuntimeError):
            with board.Board(self.path) as data:
                data["tasks"][0]["wait"] = "交易失敗"
                raise RuntimeError("abort")
        self.assertEqual(len(self.wakes()), count)

    def test_only_user_decisions_and_lgtm_wake(self):
        mutations = (
            (lambda d: d["tasks"][0].update(wait="只是進度"), "log"),
            (lambda d: d["tasks"][0].update(a="dev,errand"), "log"),
            (lambda d: d["usage"][0].update(err="逾時"), "log"),
            (lambda d: d["_seen"].setdefault("check", []).append("K20 沒寫 who（哪個工具/帳號）"), "log"),
            (lambda d: d["_seen"]["check"].append("K20 需確認"), "log"),
            (lambda d: d["tasks"][0].setdefault("lgtm", []).append({"prs": [7]}), "now"),
            (lambda d: d["tasks"][0].setdefault("dec", []).append(["10-31", "照做"]), "now"),
            (lambda d: d["asks"].append({"h": 1, "k": "確認", "t": "請確認"}), "now"),
        )
        for mutate, level in mutations:
            with board.Board(self.path) as data:
                mutate(data)
            self.assertEqual(self.wakes()[-1]["lvl"], level, self.wakes()[-1]["t"])

    def test_ci_green_merge_state_and_summary_changes_only_log(self):
        mutations = (
            lambda d: d["tasks"][0].update(prci={"7": "CI 跑中"}),
            lambda d: d["tasks"][0].update(prci={"7": "CI 綠"}, ci="CI 綠"),
            lambda d: d["tasks"][0].update(prfacts={"7": {"merge_state": "CLEAN"}}),
            lambda d: d["tasks"][0].update(prfacts={"7": {"merge_state": "UNKNOWN"}}),
            lambda d: d.setdefault("_live", {}).update(worker={"st": "idle", "stage": "dev", "sum": "第一版"}),
            lambda d: d["_live"]["worker"].update(sum="第二版摘要"),
        )
        for mutate in mutations:
            with board.Board(self.path) as data:
                mutate(data)
            self.assertEqual(self.wakes()[-1]["lvl"], "log", self.wakes()[-1]["t"])

    def test_logged_board_changes_are_not_printed_but_consumed(self):
        for text in ("進度一", "進度二"):
            with board.Board(self.path) as data:
                data["tasks"][0]["wait"] = text
        self.assertEqual(len(self.wakes()), 2)
        board.queue_wake(self.path, [("now", "done K22 報告已交")])
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            board.deliver(self.path, self.wakes(), {})
        text = output.getvalue()
        self.assertNotIn("board-change", text)
        self.assertIn("done K22 報告已交", text)
        self.assertEqual(board.cursor(self.path), self.wakes()[-1]["n"])

    def test_card_order_change_is_described_and_still_wakes(self):
        with board.Board(self.path) as data:
            data["tasks"].reverse()
        self.assertEqual(len(self.wakes()), 1)
        self.assertIn("卡片順序: [20,22]→[22,20]", self.wakes()[0]["t"])

    def test_first_check_list_edit_does_not_mutate_before_snapshot(self):
        with board.Board(self.path) as data:
            data["_seen"].setdefault("check", []).append("K20 需確認")
        self.assertIn('check[0]: （無）→"K20 需確認"', self.wakes()[0]["t"])

    def test_legacy_signature_without_snapshot_still_wakes_for_external_edit(self):
        data = json.loads(Path(self.path).read_text())
        data["_seen"]["wake_signature"] = board.wake_signature(data)
        data["tasks"][0]["wait"] = "安裝前的外部修改"
        Path(self.path).write_text(json.dumps(data))
        with board.Board(self.path):
            pass
        self.assertEqual(len(self.wakes()), 1)
        self.assertEqual(self.wakes()[0]["lvl"], "log")
        self.assertIn("前次欄位快照尚未建立", self.wakes()[0]["t"])
        with board.Board(self.path) as data:
            data["tasks"][0]["wait"] = "下次有差異"
        self.assertIn('"安裝前的外部修改"→"下次有差異"', self.wakes()[-1]["t"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
