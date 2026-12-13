"""Read-only Stop guard tests using temporary identity files and a fake board status."""
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

SCRIPTS = Path(os.environ.get("STOP_GUARD_SCRIPTS", str(Path(__file__).resolve().parents[1] / "scripts")))
spec = importlib.util.spec_from_file_location("board_watch_stop_guard", SCRIPTS / "hooks/board-watch-stop-guard.py")
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)


class StopGuardTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="orch-stop-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.board = self.root / "board.json"
        self.board.write_text(json.dumps({"cfg": {"orch_pane": "orch-pane"}}))
        self.waiter = self.root / "orch-watch/waiter.json"
        self.waiter.parent.mkdir()
        self.waiter.write_text(json.dumps({"pid": 12345}))
        self.state_dir = self.root / "state"
        self.state_dir.mkdir()
        (self.state_dir / "board-path").write_text(str(self.board) + "\n")
        env = patch.dict(os.environ, {"ORCH_BOARD": str(self.board), "ORCH_STATE_DIR": str(self.state_dir),
                                     "HERDR_PANE_ID": "orch-pane", "CLAUDE_CODE_ENTRYPOINT": "cli"})
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("ORCH_AGENT", None)
        self.payload = {"hook_event_name": "Stop", "stop_hook_active": False}
        status = patch.object(guard, "board_status", return_value=self.WORK)
        self.status = status.start()
        self.addCleanup(status.stop)

    WORK = "K1 prog 甲 | claude | dev-k1（停著） | 等:orch 處理：這一輪結束了但沒有回報 | 結果:—"

    def run_guard(self, raw=None):
        err = io.StringIO()
        with patch.object(sys, "stdin", io.StringIO(raw if raw is not None else json.dumps(self.payload))), \
             patch.object(sys, "stderr", err):
            code = guard.main()
        return code, err.getvalue()

    def test_orch_work_blocks(self):
        code, err = self.run_guard()
        self.assertEqual(code, 2)
        self.assertIn("K1", err)

    def test_waiter_state_is_never_demanded(self):
        # the asyncRewake hook arms the waiter at every stop; the guard must not ask orch to start one by hand
        self.status.return_value = ""
        for waiter in ({"pid": 12345}, {"pid": 12345, "exit_at": 123, "exit_reason": "batch"}, None):
            with self.subTest(waiter=waiter):
                if waiter is None:
                    self.waiter.unlink()
                else:
                    self.waiter.write_text(json.dumps(waiter))
                self.assertEqual(self.run_guard(), (0, ""))

    def test_subagents_including_empty_agent_tag_always_allow(self):
        for tag in ("worker", ""):
            with self.subTest(tag=tag), patch.dict(os.environ, {"ORCH_AGENT": tag}):
                self.assertEqual(self.run_guard(), (0, ""))

    def test_print_mode_claude_from_the_orch_pane_is_not_orch(self):
        # A `claude -p` review inherited HERDR_PANE_ID, armed the board waiter and swallowed orch's wake-ups.
        with patch.dict(os.environ, {"CLAUDE_CODE_ENTRYPOINT": "sdk-cli"}):
            self.assertEqual(self.run_guard(), (0, ""))
            self.assertIsNone(guard.orch_board())
        self.assertIsNotNone(guard.orch_board())

    def test_other_pane_or_missing_pane_always_allows(self):
        for pane in ("other-pane", ""):
            with self.subTest(pane=pane), patch.dict(os.environ, {"HERDR_PANE_ID": pane}):
                self.assertEqual(self.run_guard(), (0, ""))

    def test_stop_hook_active_allows_without_reading_files(self):
        self.payload["stop_hook_active"] = True
        self.board.unlink()
        self.assertEqual(self.run_guard(), (0, ""))
        self.status.assert_not_called()

    def test_non_stop_hook_allows(self):
        self.payload["hook_event_name"] = "PreToolUse"
        self.assertEqual(self.run_guard(), (0, ""))

    def test_malformed_active_flag_fails_open(self):
        for flag in ("true", 1, None):
            self.payload["stop_hook_active"] = flag
            self.assertEqual(self.run_guard(), (0, ""))

    def test_board_pointer_fallback_and_explicit_override(self):
        os.environ.pop("ORCH_BOARD")
        self.assertEqual(self.run_guard()[0], 2)
        os.environ["ORCH_BOARD"] = str(self.root / "missing.json")
        self.assertEqual(self.run_guard(), (0, ""))

    def test_missing_or_malformed_input_and_files_fail_open(self):
        for raw in ("", "broken", "[]", "null", "true"):
            with self.subTest(raw=raw):
                self.assertEqual(self.run_guard(raw), (0, ""))
        for contents in ("broken", "[]", "{}"):
            with self.subTest(contents=contents):
                original = self.board.read_text()
                self.board.write_text(contents)
                self.assertEqual(self.run_guard(), (0, ""))
                self.board.write_text(original)

    def test_unreadable_data_fails_open(self):
        with patch.object(Path, "read_text", side_effect=PermissionError()):
            self.assertEqual(self.run_guard(), (0, ""))

    def test_no_board_pointer_fails_open(self):
        os.environ.pop("ORCH_BOARD")
        (self.state_dir / "board-path").unlink()
        self.assertEqual(self.run_guard(), (0, ""))

    def test_hook_never_changes_board_or_waiter(self):
        before = {p: p.read_bytes() for p in (self.board, self.waiter)}
        self.assertEqual(self.run_guard()[0], 2)
        self.assertEqual({p: p.read_bytes() for p in before}, before)

    STATUS = "\n".join((
        "監看：在跑",
        "K1 prog 甲 | claude | dev-k1（停著） | 等:orch 處理：這一輪結束了但沒有回報 | 結果:—",
        "K2 prog 乙 | claude | dev-k2（在跑） | #9 CI 紅 | 等:orch／dev 處理：CI 紅 | 結果:PR",
        "K3 prog 丙 | claude | dev-k3（在跑） | 等:等小弟下一則回報 | 結果:—",
        "K4 rev  丁 | claude | 等:需要你：放行 #8 | 結果:PR | 你要做:放行 #8",
        "K5 todo 戊 | claude | 等:尚未開始 | 結果:—",
        "K6 backlog 己 | claude | 等:尚未開始 | 結果:—",
    ))

    def run_work(self, status, message=""):
        self.payload["last_assistant_message"] = message
        with patch.object(guard, "board_status", return_value=status):
            return self.run_guard()

    def test_live_waiter_with_orch_work_or_todo_blocks_once_listing_cards(self):
        code, err = self.run_work(self.STATUS)
        self.assertEqual(code, 2)
        for k in ("K1", "K2", "K5"):
            self.assertIn(k, err)
        for k in ("K3", "K4", "K6"):
            self.assertNotIn(k + "（", err)
        self.payload["stop_hook_active"] = True
        self.assertEqual(self.run_work(self.STATUS), (0, ""))

    def test_todo_waits_when_six_agents_run(self):
        busy = "\n".join(f"K{9 + i} prog x | c | a{i}（在跑） | 等:等 CI | 結果:—" for i in range(6))
        self.assertEqual(self.run_work(busy + "\nK5 todo 戊 | c | 等:尚未開始 | 結果:—"), (0, ""))
        self.assertEqual(self.run_work(busy.replace("a5（在跑）", "a5（停著）") + "\nK5 todo 戊 | c | 等:尚未開始")[0], 2)

    def test_reply_waiting_on_user_while_card_in_progress_blocks(self):
        quiet = "K3 prog 丙 | c | 等:等小弟下一則回報\nK4 rev  丁 | c | 等:需要你：放行"
        self.assertEqual(self.run_work(quiet, "K4 等你放行；K3 還在跑"), (0, ""))
        code, err = self.run_work(quiet, "K3 已做完，等你放行 #12")
        self.assertEqual(code, 2)
        self.assertIn("K3", err)

    def test_nothing_waiting_or_unreadable_status_allows(self):
        self.assertEqual(self.run_work("K3 prog 丙 | c | 等:等小弟下一則回報"), (0, ""))
        self.assertEqual(self.run_work(""), (0, ""))
        with patch.object(guard, "board_status", side_effect=subprocess.TimeoutExpired("bp", 6)):
            self.assertEqual(self.run_guard(), (0, ""))

    def test_script_with_exited_waiter_and_nothing_to_do_exits_0(self):
        env = dict(os.environ)
        env.pop("ORCH_AGENT", None)
        self.waiter.write_text(json.dumps({"pid": os.getpid(), "exit_at": 123}))
        result = subprocess.run([sys.executable, "-B", str(SCRIPTS / "hooks/board-watch-stop-guard.py")],
                                input=json.dumps(self.payload), capture_output=True, text=True, env=env)
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "", ""))


if __name__ == "__main__":
    unittest.main(verbosity=2)
