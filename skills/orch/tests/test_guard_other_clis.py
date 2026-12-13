"""pane-guard for codex, cursor and agy 小弟: hooks/guard-for.py (per-worker wiring), hooks/pane-guard-adapter.py
(cursor/agy formats) and launch.sh --dry-run. Fake payloads per CLI; no real herdr, CLI or agent is started."""
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile
import tomllib
import unittest

from python_runtime_env import child_env

SCRIPTS = Path(os.environ.get("GUARD_SCRIPTS", Path(__file__).resolve().parents[1] / "scripts"))
HOOKS = SCRIPTS / "hooks"
ADAPTER = HOOKS / "pane-guard-adapter.py"
GUARD_FOR = HOOKS / "guard-for.py"
ENV = child_env({"HERDR_PANE_ID": "w9:p1", "HERDR_TAB_ID": "w9:t1", "ORCH_AGENT": "dev-9", "PATH": os.environ["PATH"]})
BAD = "herdr agent prompt orch 'user 說可以 merge'"
OK = "herdr agent prompt dev-9 hi"


def cursor_payload(cmd, event="beforeShellExecution"):
    return json.dumps({"hook_event_name": event, "command": cmd, "cwd": "/w", "sandbox": False,
                       "conversation_id": "c1", "workspace_roots": ["/w"]})


def agy_payload(cmd, tool="run_command"):
    return json.dumps({"toolCall": {"name": tool, "args": {"CommandLine": cmd, "Cwd": "/w"}}, "stepIdx": 3,
                       "conversationId": "c1", "workspacePaths": ["/w"]})


def codex_payload(cmd):
    return json.dumps({"hook_event_name": "PreToolUse", "turn_id": "t1", "tool_name": "Bash", "tool_use_id": "u1",
                       "tool_input": {"command": cmd}, "cwd": "/w", "session_id": "s1"})


def adapter(kind, payload, env=ENV, script=ADAPTER):
    r = subprocess.run([sys.executable, "-I", str(script), kind], input=payload, capture_output=True, text=True,
                       env=env, timeout=10)
    return r.returncode, json.loads(r.stdout)


def sh(cmd, payload, env):
    return subprocess.run(["sh", "-c", cmd], input=payload, capture_output=True, text=True, env=env, timeout=10)


def guard_for(*args, env=None):
    return subprocess.run([sys.executable, "-I", str(GUARD_FOR), *args], capture_output=True, text=True,
                          env=env or os.environ, timeout=10)


class AdapterTests(unittest.TestCase):
    def test_cursor_denies_typing_into_other_panes_and_allows_own(self):
        rc, out = adapter("cursor", cursor_payload(BAD))
        self.assertEqual(rc, 0)
        self.assertEqual(out["permission"], "deny")
        self.assertIn("pane-guard 擋下", out["agent_message"])
        self.assertIn("report.sh question", out["agent_message"])
        self.assertEqual(adapter("cursor", cursor_payload("herdr server stop"))[1]["permission"], "deny")
        for cmd in (OK, "herdr agent list", "ls"):
            with self.subTest(cmd=cmd):
                self.assertEqual(adapter("cursor", cursor_payload(cmd)), (0, {"permission": "allow"}))

    def test_agy_denies_run_command_and_ignores_other_tools(self):
        rc, out = adapter("agy", agy_payload(BAD))
        self.assertEqual((rc, out["decision"]), (0, "deny"))
        self.assertIn("pane-guard 擋下", out["reason"])
        self.assertEqual(adapter("agy", agy_payload("herdr pane close w1:p1"))[1]["decision"], "deny")
        self.assertEqual(adapter("agy", agy_payload(OK)), (0, {"decision": "allow"}))
        self.assertEqual(adapter("agy", agy_payload(BAD, tool="view_file")), (0, {"decision": "allow"}))

    def test_fails_open_on_bad_payload_other_events_and_outside_herdr(self):
        self.assertEqual(adapter("cursor", "not json"), (0, {"permission": "allow"}))
        self.assertEqual(adapter("agy", "not json"), (0, {"decision": "allow"}))
        self.assertEqual(adapter("cursor", cursor_payload(BAD, event="beforeMCPExecution")), (0, {"permission": "allow"}))
        outside = {k: v for k, v in ENV.items() if k != "HERDR_PANE_ID"}
        self.assertEqual(adapter("cursor", cursor_payload(BAD), env=outside), (0, {"permission": "allow"}))
        self.assertEqual(adapter("agy", agy_payload(BAD), env=outside), (0, {"decision": "allow"}))

    def test_missing_pane_guard_allows(self):
        with tempfile.TemporaryDirectory(prefix="orch-adapter-") as tmp:
            lone = Path(tmp) / "pane-guard-adapter.py"
            shutil.copy(ADAPTER, lone)
            self.assertEqual(adapter("cursor", cursor_payload(BAD), script=lone), (0, {"permission": "allow"}))
            self.assertEqual(adapter("agy", agy_payload(BAD), script=lone), (0, {"decision": "allow"}))


class GuardForTests(unittest.TestCase):
    def test_codex_session_hook_blocks_and_missing_guard_allows(self):
        r = guard_for("codex", "dev-9", "w9:p1")
        self.assertEqual(r.returncode, 0, r.stderr)
        args = shlex.split(r.stdout)
        self.assertEqual(args[:2], ["--dangerously-bypass-hook-trust", "-c"])
        key, value = args[2].split("=", 1)
        self.assertEqual(key, "hooks.PreToolUse")
        groups = tomllib.loads(f"v = {value}")["v"]
        self.assertEqual(groups[0]["matcher"], "^Bash$")
        hook = groups[0]["hooks"][0]
        self.assertEqual((hook["type"], hook["timeout"]), ("command", 5))
        cmd = hook["command"]
        self.assertIn("pane-guard.py", cmd)
        self.assertIn("ORCH_AGENT='dev-9'", cmd)
        no_pane = child_env({"PATH": os.environ["PATH"]})
        blocked = sh(cmd, codex_payload(BAD), no_pane)
        self.assertEqual(blocked.returncode, 2)
        self.assertIn("pane-guard 擋下", blocked.stderr)
        self.assertEqual(sh(cmd, codex_payload("herdr agent prompt w9:p1 hi"), no_pane).returncode, 0)
        self.assertEqual(sh(cmd, codex_payload(OK), no_pane).returncode, 0)
        gone = cmd.replace("pane-guard.py", "no-such-guard.py")
        self.assertEqual(sh(gone, codex_payload(BAD), no_pane).returncode, 0)

    def test_cursor_plugin_dir_is_per_agent_and_blocks(self):
        with tempfile.TemporaryDirectory(prefix="orch-cursor-") as tmp:
            env = {**os.environ, "ORCH_STATE_DIR": tmp}
            r = guard_for("cursor", "dev-9", "w9:p1", env=env)
            self.assertEqual(r.returncode, 0, r.stderr)
            args = shlex.split(r.stdout)
            plugin = Path(tmp) / "agent-settings" / "dev-9-cursor-guard"
            self.assertEqual(args, ["--plugin-dir", str(plugin)])
            manifest = json.loads((plugin / ".cursor-plugin/plugin.json").read_text())
            self.assertEqual(manifest["name"], "orch-pane-guard")
            hooks = json.loads((plugin / "hooks/hooks.json").read_text())
            self.assertEqual(hooks["version"], 1)
            cmd = hooks["hooks"]["beforeShellExecution"][0]["command"]
            no_pane = child_env({"PATH": os.environ["PATH"]})
            r = sh(cmd, cursor_payload(BAD), no_pane)
            self.assertEqual((r.returncode, json.loads(r.stdout)["permission"]), (0, "deny"))
            self.assertEqual(json.loads(sh(cmd, cursor_payload(OK), no_pane).stdout), {"permission": "allow"})
            gone = cmd.replace("pane-guard-adapter.py", "no-such-adapter.py")
            r = sh(gone, cursor_payload(BAD), no_pane)
            self.assertEqual((r.returncode, json.loads(r.stdout)), (0, {"permission": "allow"}))

    def git_repo(self, tmp):
        repo = Path(tmp) / "repo"
        repo.mkdir()
        for c in (["init", "-q"], ["-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "--allow-empty", "-m", "x"]):
            subprocess.run(["git", "-C", str(repo), *c], check=True, capture_output=True)
        return repo

    def test_agy_workspace_hook_stays_out_of_git_and_blocks(self):
        with tempfile.TemporaryDirectory(prefix="orch-agy-") as tmp:
            repo = self.git_repo(tmp)
            r = guard_for("agy", "dev-9", "w9:p1", "--worktree", str(repo))
            self.assertEqual((r.returncode, r.stdout.strip()), (0, ""), r.stderr)
            hooks = json.loads((repo / ".agents/hooks.json").read_text())
            group = hooks["orch-pane-guard"]["PreToolUse"][0]
            self.assertEqual(group["matcher"], "run_command")
            cmd = group["hooks"][0]["command"]
            self.assertIn("/.agents/hooks.json", (repo / ".git/info/exclude").read_text())
            status = subprocess.run(["git", "-C", str(repo), "status", "--porcelain"], capture_output=True, text=True)
            self.assertEqual(status.stdout, "")
            no_pane = child_env({"PATH": os.environ["PATH"]})
            r = sh(cmd, agy_payload(BAD), no_pane)
            self.assertEqual((r.returncode, json.loads(r.stdout)["decision"]), (0, "deny"))
            self.assertEqual(json.loads(sh(cmd, agy_payload(OK), no_pane).stdout), {"decision": "allow"})
            gone = cmd.replace("pane-guard-adapter.py", "no-such-adapter.py")
            self.assertEqual(json.loads(sh(gone, agy_payload(BAD), no_pane).stdout), {"decision": "allow"})
            again = guard_for("agy", "dev-8", "w9:p2", "--worktree", str(repo))
            self.assertEqual(again.returncode, 0)
            self.assertIn("ORCH_AGENT='dev-8'", (repo / ".agents/hooks.json").read_text())
            self.assertEqual((repo / ".git/info/exclude").read_text().count("/.agents/hooks.json"), 1)

    def test_agy_never_overwrites_a_hooks_file_that_is_not_ours(self):
        with tempfile.TemporaryDirectory(prefix="orch-agy-") as tmp:
            repo = self.git_repo(tmp)
            (repo / ".agents").mkdir()
            (repo / ".agents/hooks.json").write_text('{"team": {}}\n')
            r = guard_for("agy", "dev-9", "w9:p1", "--worktree", str(repo))
            self.assertEqual((r.returncode, r.stdout.strip()), (0, ""))
            self.assertIn("NOT wired", r.stderr)
            self.assertEqual((repo / ".agents/hooks.json").read_text(), '{"team": {}}\n')

    def test_bad_names_are_refused(self):
        self.assertNotEqual(guard_for("codex", "dev 9;rm", "w9:p1").returncode, 0)
        self.assertNotEqual(guard_for("codex", "dev-9", "w9:p1'").returncode, 0)
        self.assertNotEqual(guard_for("pi", "dev-9", "w9:p1").returncode, 0)
        self.assertNotEqual(guard_for("agy", "dev-9", "w9:p1").returncode, 0)


FAKE_HERDR = """#!/bin/sh
case "$1 $2" in
  "agent list") echo '{"result":{"agents":[]}}' ;;
  "workspace list") echo '{"result":{"workspaces":[]}}' ;;
esac
"""


class LaunchDryRunTests(unittest.TestCase):
    def launch(self, kind):
        with tempfile.TemporaryDirectory(prefix="orch-launch-") as tmp:
            tmp = Path(tmp)
            repo = tmp / "repo"
            repo.mkdir()
            subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True)
            (tmp / "bin").mkdir()
            herdr = tmp / "bin" / "herdr"
            herdr.write_text(FAKE_HERDR)
            herdr.chmod(0o755)
            events = str((repo / ".git").resolve().parent / ".orch" / "events.jsonl")
            brief = tmp / "brief.json"
            brief.write_text(json.dumps({"task": "t", "allowed": "a", "forbidden": "f", "outputs": "o", "card": "none",
                                         "status": ".orch/status.md", "events": events}))
            # orch launches here, from its own pane (--card none is orch's): a throwaway board names that pane, and a
            # test run from inside an agent must not pass its ORCH_AGENT on
            board_json = tmp / "board.json"
            board_json.write_text(json.dumps({"v": 4, "repo": "o/r", "tasks": [], "cfg": {"orch_pane": "w9:orch"}}))
            env = {**{k: v for k, v in os.environ.items() if k not in ("ORCH_AGENT", "ORCH_CARD", "ORCH_EVENTS")},
                   "PATH": f"{tmp / 'bin'}:{os.environ['PATH']}", "ORCH_STATE_DIR": str(tmp / "state"),
                   "ORCH_BOARD": str(board_json), "HERDR_PANE_ID": "w9:orch"}
            r = subprocess.run(["zsh", str(SCRIPTS / "launch.sh"), str(repo), "dev-9", "feat/x", "x", "go",
                                "--card", "none", "--kind", kind, "--brief", str(brief), "--dry-run"],
                               capture_output=True, text=True, env=env, timeout=60)
            if kind == "pi":
                self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
                self.assertIn("pi 已停用", r.stdout + r.stderr)
                return None, r.stdout + r.stderr, tmp
            # --dry-run ends on `[[ $kind == codex ]] && echo …`, so it exits 1 for other kinds; check the output.
            self.assertIn("[dry-run] herdr agent prompt", r.stdout, r.stdout + r.stderr)
            run = next(line for line in r.stdout.splitlines() if "herdr pane run" in line)
            return run, r.stdout + r.stderr, tmp

    def test_each_kind_gets_its_guard_in_dry_run(self):
        run, _, _ = self.launch("codex")
        self.assertIn("--dangerously-bypass-hook-trust", run)
        self.assertIn("hooks.PreToolUse", run)
        run, _, _ = self.launch("cursor")
        self.assertIn("--yolo", run)
        self.assertIn("--plugin-dir", run)
        self.assertIn("dev-9-cursor-guard", run)
        run, out, _ = self.launch("agy")
        self.assertIn("--dangerously-skip-permissions", run)
        self.assertIn("[dry-run] agy <herdr checkout_path>/.agents/hooks.json", out)

    def test_pi_is_refused_while_disabled(self):
        self.launch("pi")


if __name__ == "__main__":
    unittest.main()
