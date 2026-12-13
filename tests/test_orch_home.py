"""Personal settings that guard something must keep guarding when the setting is absent.

- forbid_dispatch: missing (or not a list) refuses plain `claude`, the account orch itself runs on; only an explicit list
  changes that, and corvo-setup writes [] for a single-account machine on purpose.
- usage_gate never refuses with an empty reason.
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPTS = Path(__file__).resolve().parents[1] / "skills/orch/scripts"


def orch_home(home, *args):
    env = {**os.environ, "ORCH_HOME": str(home), "PYTHONDONTWRITEBYTECODE": "1"}
    return subprocess.run([sys.executable, str(SCRIPTS / "orch_home.py"), *args], capture_output=True, text=True, env=env)


class ForbidDispatch(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp())

    def tearDown(self):
        subprocess.run(["rm", "-rf", str(self.home)], check=False)

    def accounts(self, data):
        (self.home / "accounts.json").write_text(json.dumps(data))

    def test_no_accounts_file_refuses_claude(self):
        self.assertEqual(orch_home(self.home, "forbidden", "claude").returncode, 0)

    def test_accounts_without_the_key_refuse_claude(self):
        self.accounts({"claude": [{"name": "claude-a"}]})
        self.assertEqual(orch_home(self.home, "forbidden", "claude").returncode, 0)
        self.assertEqual(orch_home(self.home, "forbidden", "claude-a").returncode, 1)

    def test_a_broken_value_still_refuses_claude(self):
        self.accounts({"claude": [{"name": "claude-a"}], "forbid_dispatch": "nope"})
        self.assertEqual(orch_home(self.home, "forbidden", "claude").returncode, 0)

    def test_only_an_explicit_list_changes_it(self):
        self.accounts({"forbid_dispatch": []})
        self.assertEqual(orch_home(self.home, "forbidden", "claude").returncode, 1)
        self.accounts({"forbid_dispatch": ["claude-x"]})
        self.assertEqual(orch_home(self.home, "forbidden", "claude").returncode, 1)
        self.assertEqual(orch_home(self.home, "forbidden", "claude-x").returncode, 0)


class UsageGateReason(unittest.TestCase):
    def test_no_account_picked_always_says_why(self):
        with tempfile.TemporaryDirectory() as tmp:
            home, board = Path(tmp) / "home", Path(tmp) / "board.json"
            home.mkdir()
            (home / "accounts.json").write_text(json.dumps({"claude": [{"name": "claude-a"}],
                                                            "usage_rules": {"claude-a": {"keep_week": 50}}}))
            board.write_text(json.dumps({"usage": []}))
            env = {**os.environ, "ORCH_HOME": str(home), "ORCH_BOARD": str(board), "PYTHONDONTWRITEBYTECODE": "1"}
            r = subprocess.run([sys.executable, str(SCRIPTS / "usage_gate.py"), "claude"], capture_output=True, text=True, env=env)
        self.assertEqual(r.returncode, 3, r.stdout)
        self.assertIn("claude-a", r.stdout)
        self.assertNotRegex(r.stdout.strip(), r"：$")


if __name__ == "__main__":
    unittest.main()
