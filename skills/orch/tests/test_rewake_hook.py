"""asyncRewake Stop hook (board-watch-rewake.py) and the stop guard's handling of it, on temporary boards."""
import fcntl
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
REWAKE = SCRIPTS / "hooks/board-watch-rewake.py"
sys.path.insert(0, str(SCRIPTS))
import board  # noqa: E402

spec = importlib.util.spec_from_file_location("board_watch_stop_guard_rewake", SCRIPTS / "hooks/board-watch-stop-guard.py")
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)


class RewakeHookTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="orch-")
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.board = self.base / "board.json"
        data = board.normalize({"v": 4, "repo": "k54", "tasks": []})
        data["cfg"].update(orch_pane="orch-pane", events=str(self.base / "events.jsonl"), repo_dir=str(self.base))
        self.board.write_text(json.dumps(data))
        self.watch = self.base / "orch-watch"
        self.watch.mkdir()
        # a held daemon.lock makes the waiter think the background updater runs, so no real daemon starts
        self.daemon_lock = open(self.watch / "daemon.lock", "a")
        fcntl.flock(self.daemon_lock, fcntl.LOCK_EX)
        self.addCleanup(self.daemon_lock.close)
        (self.watch / "check-told.json").write_text("[]")
        self.env = {k: v for k, v in os.environ.items() if k != "ORCH_AGENT"}
        self.env.update(ORCH_BOARD=str(self.board), ORCH_STATE_DIR=str(self.base / "state"), HERDR_PANE_ID="orch-pane",
                        ORCH_NO_CTX="1", ORCH_WATCH_STEP="0.1", ORCH_WATCH_SETTLE="0")

    def rewake(self, max_s="2", **env):
        r = subprocess.run([sys.executable, str(REWAKE), "--max", max_s], input='{"hook_event_name": "Stop"}',
                           capture_output=True, text=True, timeout=30, env={**self.env, **env})
        return r.returncode, r.stderr

    def meta(self):
        return json.loads((self.watch / "rewake.json").read_text())

    def hold(self, name):
        handle = open(self.watch / name, "a")
        fcntl.flock(handle, fcntl.LOCK_EX)
        self.addCleanup(handle.close)

    def test_batch_wakes_with_exit_2_and_moves_cursor(self):
        board.queue_wake(str(self.board), [("now", "done K1 測試")])
        code, err = self.rewake(max_s="10")
        self.assertEqual(code, 2)
        self.assertIn("件要你判斷", err)
        self.assertIn("orch: done K1 測試", err)
        self.assertEqual(board.cursor(str(self.board)), 1)
        self.assertTrue(self.meta()["shown"])

    def test_item_queued_while_armed_wakes(self):
        p = subprocess.Popen([sys.executable, str(REWAKE), "--max", "20"], stdin=subprocess.PIPE,
                             stderr=subprocess.PIPE, text=True, env=self.env)
        p.stdin.write("{}")
        p.stdin.close()
        time.sleep(1)
        board.queue_wake(str(self.board), [("now", "blocked K2")])
        self.assertEqual(p.wait(timeout=20), 2)
        self.assertIn("orch: blocked K2", p.stderr.read())
        p.stderr.close()

    def test_max_without_items_exits_quietly(self):
        board.queue_wake(str(self.board), [("soon", "不急的事")])
        code, err = self.rewake(max_s="1")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(board.cursor(str(self.board)), 0)
        self.assertTrue(self.meta()["shown"])

    def test_second_rewake_waiter_exits_at_once(self):
        self.hold("rewake.lock")
        board.queue_wake(str(self.board), [("now", "x")])
        self.assertEqual(self.rewake(), (0, ""))
        self.assertEqual(board.cursor(str(self.board)), 0)

    def test_other_watch_wait_alive_exits_at_once(self):
        self.hold("waiter.lock")
        board.queue_wake(str(self.board), [("now", "x")])
        self.assertEqual(self.rewake(), (0, ""))
        self.assertEqual(board.cursor(str(self.board)), 0)

    def test_not_orch_does_nothing(self):
        board.queue_wake(str(self.board), [("now", "x")])
        self.assertEqual(self.rewake(HERDR_PANE_ID="other-pane"), (0, ""))
        self.assertEqual(self.rewake(ORCH_AGENT="dev-x"), (0, ""))
        self.assertFalse((self.watch / "rewake.json").exists())
        self.assertEqual(board.cursor(str(self.board)), 0)

    def test_batch_spooled_by_killed_run_is_handed_over_next_stop(self):
        (self.watch / "cursor").write_text(json.dumps({"n": 3}))
        (self.watch / "rewake.json").write_text(json.dumps({"pid": 1, "cursor0": 1, "shown": False}))
        (self.watch / "rewake.out").write_text("[12:00] 1 件要你判斷：\norch: done K9 被殺前的批次\n")
        code, err = self.rewake()
        self.assertEqual(code, 2)
        self.assertIn("orch: done K9 被殺前的批次", err)
        self.assertTrue(self.meta()["shown"])
        self.assertEqual(self.rewake(max_s="0.5"), (0, ""))  # shown once, then the hook arms normally

    def test_leftover_without_batch_is_not_shown(self):
        (self.watch / "cursor").write_text(json.dumps({"n": 3}))
        (self.watch / "rewake.json").write_text(json.dumps({"pid": 1, "cursor0": 1, "shown": False}))
        (self.watch / "rewake.out").write_text("[12:00] watch: 到 0 分鐘上限，自己結束\n")
        self.assertEqual(self.rewake(max_s="0.5"), (0, ""))

    def test_other_events_are_ignored(self):
        r = subprocess.run([sys.executable, str(REWAKE)], input='{"hook_event_name": "SubagentStop"}',
                           capture_output=True, text=True, timeout=10, env=self.env)
        self.assertEqual((r.returncode, r.stderr), (0, ""))
        self.assertFalse((self.watch / "rewake.json").exists())


class StopGuardWithRewakeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="orch-guard-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.board = self.root / "board.json"
        self.board.write_text(json.dumps({"cfg": {"orch_pane": "orch-pane"}}))
        self.watch = self.root / "orch-watch"
        self.watch.mkdir()
        (self.watch / "waiter.json").write_text(json.dumps({"pid": 12345, "exit_at": 123, "exit_reason": "batch"}))
        env = patch.dict(os.environ, {"ORCH_BOARD": str(self.board), "HERDR_PANE_ID": "orch-pane"})
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("ORCH_AGENT", None)
        p = patch.object(guard, "board_status", lambda _b: "")
        p.start()
        self.addCleanup(p.stop)

    def run_guard(self):
        err = io.StringIO()
        with patch.object(sys, "stdin", io.StringIO('{"hook_event_name": "Stop", "stop_hook_active": false}')), \
             patch.object(sys, "stderr", err):
            code = guard.main()
        return code, err.getvalue()

    def test_no_live_waiter_is_not_a_reason_to_stop(self):
        # the rewake hook arms at this very stop; a manual waiter would only take its lock
        for meta in (None, {"pid": os.getpid(), "exit_at": time.time()}):
            with self.subTest(meta=meta):
                if meta is not None:
                    (self.watch / "rewake.json").write_text(json.dumps(meta))
                self.assertEqual(self.run_guard(), (0, ""))

    def test_still_holds_for_orch_work(self):
        with patch.object(guard, "board_status", lambda _b: "K5 prog 卡 | 等:orch 處理 PR\n"):
            code, err = self.run_guard()
        self.assertEqual(code, 2)
        self.assertIn("K5", err)


class BannerTests(unittest.TestCase):
    def banner(self, rewake_age=None):
        with tempfile.TemporaryDirectory(prefix="orch-banner-") as tmp:
            path = str(Path(tmp) / "board.json")
            Path(board.wfile(path, "waiter.json")).write_text(
                json.dumps({"exit_at": time.time() - 3600, "exit_reason": "wake"})
            )
            if rewake_age is not None:
                meta = Path(board.wfile(path, "rewake.json"))
                meta.write_text("{}")
                then = time.time() - rewake_age
                os.utime(meta, (then, then))
            return board.watch_banner(path)

    def test_no_stop_hook_still_warns_that_the_waiter_stopped(self):
        self.assertIn("監看已停", self.banner())

    def test_recent_stop_hook_makes_a_turn_without_waiter_normal(self):
        self.assertNotIn("監看已停", self.banner(rewake_age=3600))

    def test_stale_stop_hook_warns_again(self):
        self.assertIn("監看已停", self.banner(rewake_age=board.REWAKE_FRESH + 60))

    def test_stale_stop_hook_points_at_the_hook_not_a_manual_waiter(self):
        text = self.banner(rewake_age=board.REWAKE_FRESH + 60)
        self.assertIn("board-watch-rewake.py", text)
        self.assertNotIn("run_in_background", text)


class NoManualWaiterTests(unittest.TestCase):
    def test_nothing_shipped_tells_orch_to_start_a_waiter(self):
        # Guidance to start board-watch.sh by hand took the rewake hook's lock, then the guard nagged again: a loop
        root = SCRIPTS.parent
        files = [root / "SKILL.md", *root.glob("templates/*"), *(root / "scripts").rglob("*")]
        for f in files:
            if f.is_file() and f.suffix in (".py", ".sh", ".md", ".json", ".html", ".ts", ".zsh") and "__pycache__" not in f.parts:
                with self.subTest(file=str(f.relative_to(root))):
                    self.assertNotIn("board-watch.sh", f.read_text())
        self.assertFalse((SCRIPTS / "board-watch.sh").exists())
        self.assertFalse((SCRIPTS / "hooks/board-watch-guard.py").exists())

    def test_state_file_says_to_end_the_turn(self):
        with tempfile.TemporaryDirectory(prefix="orch-state-") as tmp:
            path = str(Path(tmp) / "board.json")
            text = board.state_md(board.normalize({"v": 4, "repo": "k54", "tasks": []}), path)
        tail = text.split("## compact 之後", 1)[1]
        self.assertIn("直接結束這個回合", tail)
        self.assertIn("gh pr checks", tail)


if __name__ == "__main__":
    unittest.main()
