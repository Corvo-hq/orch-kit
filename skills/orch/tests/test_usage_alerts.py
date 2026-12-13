"""Usage dedup regressions: real JSON commits and fresh tick processes, fake usage/network.

USAGE_SCRIPTS selects the pre-fix copy. No credentials or live board are read.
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

SCRIPTS = Path(os.environ.get("USAGE_SCRIPTS", str(Path(__file__).resolve().parents[1] / "scripts")))
sys.path.insert(0, str(SCRIPTS))
sys.dont_write_bytecode = True
import board  # noqa: E402


def fixture_cli(args):
    with patch.object(sys, "argv", ["board.py", *args]), \
         patch.object(board, "build", return_value="fixture"), \
         patch.object(board, "watch_banner", return_value=""), \
         patch.object(board, "state_banner", return_value=""), \
         patch.object(board, "retry_cleanup_pending", return_value=[]), \
         patch.object(board, "open_prs", return_value=None), \
         patch.object(board, "agents", return_value={}), \
         patch.object(board, "autofill", return_value=[]), \
         patch.object(board, "check", return_value=[]), \
         patch.object(board, "orphan_reminder", return_value=[]), \
         contextlib.redirect_stdout(io.StringIO()):
        board.main()


class UsagePersistenceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="orch-usage-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root / "board.json"
        self.usage = self.root / "usage.txt"
        self.usage.write_text("")
        env = patch.dict(os.environ, {"ORCH_BOARD": str(self.path),
            "ORCH_STATE_DIR": str(self.root / "state"), "ORCH_FAKE_USAGE": str(self.usage),
            "ORCH_EVENTS": str(self.root / "events.jsonl"), "HERDR_PANE_ID": "orch-pane",
            "ORCH_WATCH_FULL_EVERY": "0", "ORCH_WATCH_STEP": "0",
            "USAGE_SCRIPTS": str(SCRIPTS.resolve())})
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("ORCH_AGENT", None)
        self.path.write_text(json.dumps(board.normalize({"v": 4, "repo": "fixture", "cfg": {
            "orch_pane": "orch-pane", "events": str(self.root / "events.jsonl")},
            "tasks": [{"k": 30, "s": "prog", "t": "用量測試", "a": "worker"}]})))

    def sample(self, reset="11-02 03:00", value=97):
        self.usage.write_text(f"claude-spare 5h=0% (reset no active window) week={value}% (reset {reset})\n")

    def process(self, *args):
        subprocess.run([sys.executable, "-B", str(Path(__file__).resolve()), "--fixture-cli",
                        "-b", str(self.path), *args], check=True, capture_output=True, text=True)

    def alerts(self):
        return [w for w in board.read_wake(str(self.path))
                if w["t"].startswith("usage-threshold claude-spare 週用量")]

    def daemon_round(self):
        ticks = []
        def dispatch(*cmd, **kwargs):
            fixture = list(cmd[4:])
            if "--events-only" not in cmd:
                fixture.append("--usage")
            result = subprocess.run([sys.executable, "-B", str(Path(__file__).resolve()),
                "--fixture-cli", "-b", str(self.path), *fixture], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            if "--events-only" not in cmd:
                ticks.append(cmd)
                if len(ticks) == 3:
                    Path(board.wfile(str(self.path), "daemon.stop")).touch()
            return result
        with patch.object(board, "sh", side_effect=dispatch), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(board.watch_daemon(str(self.path)), 0)
        self.assertEqual(len(ticks), 3)

    def test_same_account_week_survives_fresh_tick_processes(self):
        self.sample()
        for _ in range(3):
            self.process("tick", "--usage")
        self.assertEqual(len(self.alerts()), 2)
        state = json.loads(self.path.read_text())["_seen"]["usage_alerts"]["claude-spare"]["wk"]
        self.assertEqual(sorted(state["sent"]), [75, 90])

    def test_same_week_survives_daemon_restart_and_orch_edit(self):
        self.sample()
        self.daemon_round()
        self.process("set", "K30", "d=orch 確認過")
        self.process("tick", "--events-only")
        self.daemon_round()
        self.assertEqual(len(self.alerts()), 2)

    def test_missing_reset_placeholder_does_not_rearm_same_week(self):
        for reset in ("11-02 03:00", "no active window", "11-02 03:00"):
            self.sample(reset=reset)
            self.process("tick", "--usage")
        self.assertEqual(len(self.alerts()), 2)

    def test_same_window_with_whitespace_does_not_rearm(self):
        for reset in ("11-02 03:00", "11-02 03:00 ", "11-02 03:00"):
            self.sample(reset=reset)
            self.process("tick", "--usage")
        self.assertEqual(len(self.alerts()), 2)

    def test_stale_window_reappearing_does_not_repeat_a_previously_sent_threshold(self):
        for reset in ("week-a", "week-b", "week-a", "week-b"):
            self.sample(reset=reset)
            self.process("tick", "--usage")
        self.assertEqual(len(self.alerts()), 4)

    def test_placeholder_between_daemon_runs_and_orch_edit_keeps_receipts(self):
        self.sample()
        self.daemon_round()
        self.sample(reset="no active window")
        self.process("tick", "--usage")
        self.process("set", "K30", "d=orch 再次確認")
        self.sample()
        self.daemon_round()
        self.assertEqual(len(self.alerts()), 2)

    def test_legacy_receipts_migrate_without_realerting(self):
        self.sample()
        data = json.loads(self.path.read_text())
        data["_seen"]["usage_alerts"] = {"claude-spare": {"wk": {
            "sent": [75, 90], "reset": "11-02 03:00"}}}
        self.path.write_text(json.dumps(data))
        self.process("tick", "--usage")
        self.assertEqual(self.alerts(), [])
        state = json.loads(self.path.read_text())["_seen"]["usage_alerts"]["claude-spare"]["wk"]
        self.assertEqual(state["sent"], [75, 90])

    def test_current_sent_cache_cannot_erase_saved_window_receipts(self):
        self.sample()
        self.process("tick", "--usage")
        with board.Board(str(self.path), orch_edit=True) as data:
            data["_seen"]["usage_alerts"]["claude-spare"]["wk"]["sent"] = []
            data["tasks"][0]["d"] = "舊寫入者只更新目前標記"
        self.process("tick", "--usage")
        self.assertEqual(len(self.alerts()), 2)

    def test_real_new_week_alerts_and_revisiting_old_week_does_not(self):
        for reset in ("11-02 03:00", "11-09 03:00", "11-02 03:00"):
            self.sample(reset=reset)
            self.process("tick", "--usage")
        self.assertEqual(len(self.alerts()), 4)

    def test_new_wakes_record_the_window_for_later_diagnosis(self):
        self.sample()
        self.process("tick", "--usage")
        alerts = self.alerts()
        self.assertEqual(len(alerts), 2)
        for threshold, alert in zip((75, 90), alerts):
            self.assertEqual(alert.get("account"), "claude-spare")
            self.assertEqual(alert.get("metric"), "wk")
            self.assertEqual(alert.get("threshold"), threshold)
            self.assertTrue(alert.get("window", "").endswith("11-02 03:00"))


if __name__ == "__main__":
    if sys.argv[1:2] == ["--fixture-cli"]:
        fixture_cli(sys.argv[2:])
    else:
        unittest.main(verbosity=2)
