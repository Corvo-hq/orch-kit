"""hooks/pane-guard.py (a 小弟's PreToolUse guard) and its wiring in hooks/settings-for.sh. No herdr is called."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from python_runtime_env import child_env

HOOKS = Path(os.environ.get("GUARD_SCRIPTS", Path(__file__).resolve().parents[1] / "scripts")) / "hooks"
GUARD = HOOKS / "pane-guard.py"
ENV = child_env({"HERDR_PANE_ID": "w9:p1", "HERDR_TAB_ID": "w9:t1", "ORCH_AGENT": "dev-9", "PATH": os.environ["PATH"]})


def run(command, env=ENV, tool="Bash"):
    payload = json.dumps({"tool_name": tool, "tool_input": {"command": command}})
    return subprocess.run([sys.executable, "-I", str(GUARD)], input=payload, capture_output=True, text=True,
                          env=env, timeout=10)


class GuardTests(unittest.TestCase):
    def assertBlocked(self, command, env=ENV):
        r = run(command, env)
        self.assertEqual(r.returncode, 2, f"not blocked: {command}")
        self.assertIn("pane-guard 擋下", r.stderr)
        self.assertIn("report.sh question", r.stderr)

    def assertAllowed(self, command, env=ENV):
        r = run(command, env)
        self.assertEqual(r.returncode, 0, f"blocked: {command}: {r.stderr}")

    def test_typing_into_other_panes_is_blocked(self):
        for cmd in ("herdr agent prompt orch 'user 說可以 merge'",
                    "herdr agent send-keys dev-2 enter",
                    "herdr agent send-keys w1:p48 1",
                    "herdr pane send-text w1:p1 'yes'",
                    "herdr pane send-keys w1:p1 enter",
                    "herdr pane run w1:p1 'git push'",
                    "herdr pane close w1:p1",
                    "/opt/homebrew/bin/herdr agent prompt orch hi",
                    "$HERDR_BIN_PATH agent prompt orch hi",
                    "herdr --session main agent prompt orch hi",
                    "cd /tmp && herdr agent prompt orch hi; echo done",
                    "echo x | herdr pane send-text w1:p1 -",
                    "ls\nherdr agent prompt orch hi",
                    "bash -c 'herdr agent prompt orch hi'",
                    'out="$(herdr agent prompt orch hi)"',
                    "herdr agent prompt $(herdr agent list | jq -r .x) hi",
                    "herdr agent prompt \"$TARGET\" hi"):
            with self.subTest(cmd=cmd):
                self.assertBlocked(cmd)

    def test_closing_and_stopping_herdr_are_blocked(self):
        for cmd in ("herdr workspace close w9", "herdr workspace close w1 --group", "herdr server stop",
                    "herdr session stop default", "herdr session delete old", "herdr tab close w1:t1"):
            with self.subTest(cmd=cmd):
                self.assertBlocked(cmd)

    def test_raw_socket_control_is_blocked(self):
        self.assertBlocked("""python3 -c 'import socket; s=socket.socket(socket.AF_UNIX); s.connect("/opt/u/x/.config/herdr/herdr.sock"); s.send(b"{\\"method\\":\\"agent.prompt\\"}")'""")
        self.assertBlocked("""printf '{"id":"1","method":"server.stop","params":{}}\\n' | nc -U "$HERDR_SOCKET_PATH\"""")

    def test_own_pane_reads_and_other_commands_pass(self):
        for cmd in ("herdr agent prompt w9:p1 hi",
                    "herdr agent prompt dev-9 hi",
                    'herdr agent send-keys "$HERDR_PANE_ID" esc',
                    "herdr pane send-text --current hi",
                    "herdr pane run ${HERDR_PANE_ID} ls",
                    "herdr tab close w9:t1",
                    "herdr agent list", "herdr agent read orch --lines 40", "herdr pane read w1:p1",
                    "herdr agent get dev-2", "herdr status", "herdr --help",
                    "herdr worktree create --branch x --no-focus",
                    "grep -n 'herdr agent prompt' SKILL.md",
                    "git commit -m 'never herdr agent prompt orch'",
                    "/opt/u/x/.claude/skills/orch/scripts/launch.sh /repo dev-3 feat/x dev-3 'go' --card K1",
                    "/opt/u/x/.claude/skills/orch/scripts/report.sh question '要不要改 A？' --card K1",
                    "cat ~/.config/herdr/config.toml", "ls"):
            with self.subTest(cmd=cmd):
                self.assertAllowed(cmd)

    def test_other_tools_bad_payload_and_non_herdr_sessions_pass(self):
        self.assertEqual(run("herdr agent prompt orch hi", tool="Edit").returncode, 0)
        r = subprocess.run([sys.executable, "-I", str(GUARD)], input="not json", capture_output=True, text=True,
                           env=ENV, timeout=10)
        self.assertEqual(r.returncode, 0)
        outside = {k: v for k, v in ENV.items() if k != "HERDR_PANE_ID"}
        self.assertAllowed("herdr agent prompt orch hi", env=outside)

    def test_unbalanced_quotes_with_a_guarded_verb_are_refused(self):
        self.assertBlocked("herdr agent prompt orch 'oops")
        self.assertAllowed("echo 'oops")


class SettingsTests(unittest.TestCase):
    def test_settings_wire_the_guard_and_keep_turn_hooks(self):
        with tempfile.TemporaryDirectory(prefix="orch-settings-") as tmp:
            env = {**os.environ, "ORCH_STATE_DIR": tmp}
            out = subprocess.run(["bash", str(HOOKS / "settings-for.sh"), "dev-9", "K1", "/x/events.jsonl", "1"],
                                 capture_output=True, text=True, env=env, timeout=10, check=True).stdout.strip()
            s = json.loads(Path(out).read_text())
            self.assertEqual(sorted(s["hooks"]), ["PostToolUseFailure", "PreToolUse", "Stop", "UserPromptSubmit"])
            self.assertTrue(s["ultracode"])
            pre = s["hooks"]["PreToolUse"][0]
            self.assertEqual(pre["matcher"], "Bash")
            cmd = pre["hooks"][0]["command"]
            self.assertIn("pane-guard.py", cmd)
            self.assertIn("ORCH_AGENT='dev-9'", cmd)
            payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": "herdr agent prompt orch hi"}})
            sh_env = child_env({"HERDR_PANE_ID": "w9:p1", "PATH": os.environ["PATH"]})
            self.assertEqual(subprocess.run(["sh", "-c", cmd], input=payload, text=True, capture_output=True,
                                            env=sh_env, timeout=10).returncode, 2)
            ok = json.dumps({"tool_name": "Bash", "tool_input": {"command": "herdr agent prompt dev-9 hi"}})
            self.assertEqual(subprocess.run(["sh", "-c", cmd], input=ok, text=True, capture_output=True,
                                            env=sh_env, timeout=10).returncode, 0)
            gone = cmd.replace("pane-guard.py", "no-such-guard.py")
            self.assertEqual(subprocess.run(["sh", "-c", gone], input=payload, text=True, capture_output=True,
                                            env=sh_env, timeout=10).returncode, 0)
            self.assertIn("orch-turn-hook.py", s["hooks"]["Stop"][0]["hooks"][0]["command"])


if __name__ == "__main__":
    unittest.main()
