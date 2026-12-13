"""A worker on a real card reports to the board's events file, wherever its repo is, and orch is woken once.

Temporary boards, temporary git repos and a fake herdr only; never the installed board, panes or daemon.
EVENTS_SCRIPTS selects an unmodified scripts copy to reproduce the failures.
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

SCRIPTS = Path(os.environ.get("EVENTS_SCRIPTS") or Path(__file__).resolve().parents[1] / "scripts")
sys.path.insert(0, str(SCRIPTS))
sys.dont_write_bytecode = True
import board  # noqa: E402
import orch_events  # noqa: E402
import result_gate  # noqa: E402

FAKE_HERDR = """#!/bin/sh
case "$1 $2" in
  "agent list") echo '{"result":{"agents":[]}}' ;;
  "workspace list") echo '{"result":{"workspaces":[]}}' ;;
esac
"""
GIT_ID = ["-c", "user.name=t", "-c", "user.email=t@example.com"]


def git(cwd, *args):
    subprocess.run(["git", "-C", str(cwd), *GIT_ID, *args], check=True, capture_output=True, text=True)


def new_repo(path):
    path.mkdir(parents=True)
    git(path, "init", "-q")
    git(path, "commit", "-q", "--allow-empty", "-m", "init")
    return path


def new_worktree(repo, name):
    wt = repo / ".worktrees" / name
    git(repo, "worktree", "add", "-q", "-b", name, str(wt))
    return wt


def lines(path):
    return [json.loads(x) for x in path.read_text().splitlines()] if path.exists() else []


# A done an agent reports carries its four fields.
DONE_FIELDS = ("--status", "做完", "--verify", "單元測試：OK", "--rest", "無", "--risk", "無")


class Sandbox(unittest.TestCase):
    """A board whose repo is `main`, and a separate repo `other` that a worker can run in."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="orch-events-")
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.main = new_repo(self.base / "main")
        self.other = new_repo(self.base / "other")
        self.board_events = self.main / ".orch" / "events.jsonl"
        self.other_events = self.other / ".orch" / "events.jsonl"
        self.board_path = self.base / "board.json"
        self.state = self.base / "state"
        self.board_path.write_text(json.dumps({
            "v": 4, "repo": "owner/main",
            "cfg": {"events": str(self.board_events), "repo_dir": str(self.main)},
            "_seen": {"ev_path": str(self.board_events), "ev_off": 0},
            "tasks": [{"k": 7, "s": "prog", "t": "跨 repo 工作", "a": "worker"}],
        }))
        (self.base / "bin").mkdir()
        herdr = self.base / "bin" / "herdr"
        herdr.write_text(FAKE_HERDR)
        herdr.chmod(0o755)

    def env(self, **extra):
        env = {k: v for k, v in os.environ.items()
               if k not in ("ORCH_AGENT", "ORCH_CARD", "ORCH_EVENTS", "ORCH_BOARD", "HERDR_PANE_ID", "HERDR_SOCKET_PATH")}
        env.update(PATH=f"{self.base / 'bin'}:{os.environ['PATH']}", ORCH_STATE_DIR=str(self.state),
                   ORCH_BOARD=str(self.board_path), PYTHONDONTWRITEBYTECODE="1")
        env.update(extra)
        return env


class LaunchPathTests(Sandbox):
    def launch(self, events, card="K7", env=None):
        brief = self.base / "brief.json"
        brief.write_text(json.dumps({"task": "t", "allowed": "a", "forbidden": "f", "outputs": "o", "card": card,
                                     "status": ".orch/status.md", "events": str(events)}))
        return subprocess.run(["zsh", str(SCRIPTS / "launch.sh"), str(self.other), "worker", "feat/x", "x", "go",
                               "--card", card, "--brief", str(brief), "--dry-run"],
                              capture_output=True, text=True, env=env or self.env(), timeout=60)

    def assert_reports_to(self, out, want, not_want):
        register = next(x for x in out.splitlines() if "orch_events.py register" in x)
        run = next(x for x in out.splitlines() if "herdr pane run" in x)
        prompt = next(x for x in out.splitlines() if "herdr agent prompt" in x)
        self.assertIn(f"--events {want}", register)
        self.assertIn(f"ORCH_EVENTS={want}", run)
        self.assertIn(f"事件檔 {want}", prompt)
        self.assertNotIn(str(not_want), out)

    def test_real_card_in_another_repo_uses_the_boards_file_everywhere(self):
        r = self.launch(self.board_events)
        self.assertIn("[dry-run] herdr agent prompt", r.stdout, r.stdout + r.stderr)
        self.assert_reports_to(r.stdout, self.board_events, self.other_events)
        settings = json.loads((self.state / "agent-settings" / "worker.json").read_text())
        self.assertIn(f"ORCH_EVENTS='{self.board_events}'", settings["hooks"]["Stop"][0]["hooks"][0]["command"])

    def test_brief_naming_the_old_per_repo_file_is_refused_with_the_right_path(self):
        r = self.launch(self.other_events)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn(str(self.board_events), r.stderr)
        self.assertNotIn("[dry-run]", r.stdout)

    def test_brief_naming_a_symlink_to_the_boards_file_passes_and_the_real_path_is_used(self):
        self.other_events.parent.mkdir()
        self.board_events.parent.mkdir()
        self.board_events.touch()
        self.other_events.symlink_to(self.board_events)
        r = self.launch(self.other_events)
        self.assertIn("[dry-run] herdr agent prompt", r.stdout, r.stdout + r.stderr)
        register = next(x for x in r.stdout.splitlines() if "orch_events.py register" in x)
        self.assertIn(f"--events {self.board_events}", register)

    def test_relative_events_path_in_the_brief_is_refused(self):
        r = self.launch(os.path.relpath(self.board_events, self.other))
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)

    def test_card_none_keeps_the_repos_own_file(self):
        data = json.loads(self.board_path.read_text())  # only orch's own pane may launch without a card
        data["cfg"]["orch_pane"] = "w1:p1"
        self.board_path.write_text(json.dumps(data))
        r = self.launch(self.other_events, card="none", env=self.env(HERDR_PANE_ID="w1:p1"))
        self.assertIn("[dry-run] herdr agent prompt", r.stdout, r.stdout + r.stderr)
        self.assert_reports_to(r.stdout, self.other_events, self.board_events)

    def test_events_file_prints_only_the_path(self):
        r = subprocess.run([sys.executable, str(SCRIPTS / "board.py"), "events-file"],
                           capture_output=True, text=True, env=self.env(), timeout=60)
        self.assertEqual(r.stdout.strip(), str(self.board_events), r.stderr)

    def test_no_board_refuses_at_the_card_check(self):
        env = self.env()
        env.pop("ORCH_BOARD")
        r = self.launch(self.other_events, env=env)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("refused", r.stdout)


class ReportRoutingTests(Sandbox):
    """What launch.sh sets up, then the real report.sh and turn hook from a worktree in the other repo."""

    def setUp(self):
        super().setUp()
        self.wt = new_worktree(self.other, "feat-x")
        self.worker = {"ORCH_AGENT": "worker", "ORCH_CARD": "K7", "ORCH_EVENTS": str(self.board_events)}

    def report(self, *args, **env):
        return subprocess.run(["bash", str(SCRIPTS / "report.sh"), *args], cwd=self.wt, capture_output=True,
                              text=True, env=self.env(**env), timeout=30)

    def hook(self, event, **env):
        payload = {"hook_event_name": event, "session_id": "s1", "cwd": str(self.wt), "last_assistant_message": "結束"}
        subprocess.run([sys.executable, str(SCRIPTS / "hooks" / "orch-turn-hook.py")], input=json.dumps(payload),
                       capture_output=True, text=True, env=self.env(**env), timeout=30)

    def test_report_lands_once_in_the_boards_file_and_wakes_orch_once(self):
        r = self.report("done", "做完了", "--card", "K7", *DONE_FIELDS, **self.worker)
        self.assertEqual(r.returncode, 0, r.stderr)
        got = lines(self.board_events)
        self.assertEqual([e["kind"] for e in got], ["done"])
        self.assertEqual(os.path.realpath(got[0]["cwd"]), str(self.wt))
        self.assertFalse(self.other_events.exists())
        d, wake = board.load(str(self.board_path)), []
        self.assertEqual(board.read_events(d, wake, []), 1)
        self.assertEqual(board.read_events(d, wake, []), 0)
        self.assertEqual([w[0] for w in wake], ["now"])
        self.assertIn("done", wake[0][1])

    def test_new_pane_registration_moves_a_running_worker_with_a_stale_env(self):
        pane = "w9:p1"
        register = [sys.executable, str(SCRIPTS / "orch_events.py"), "register", "--pane", pane, "--agent", "worker",
                    "--card", "K7", "--events", str(self.board_events)]
        subprocess.run(register, check=True, capture_output=True, env=self.env())
        stale = {"ORCH_AGENT": "worker", "ORCH_CARD": "K7", "ORCH_EVENTS": str(self.other_events), "HERDR_PANE_ID": pane}
        self.hook("UserPromptSubmit", **stale)
        self.hook("Stop", **stale)
        r = self.report("question", "要我做嗎", **stale)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual([e["kind"] for e in lines(self.board_events)], ["idle-unreported", "question"])
        self.assertFalse(self.other_events.exists())

    def test_turn_hook_writes_one_line_to_the_boards_file(self):
        self.hook("UserPromptSubmit", **self.worker)
        self.hook("Stop", **self.worker)
        self.hook("Stop", **self.worker)
        got = lines(self.board_events)
        self.assertEqual([e["kind"] for e in got], ["idle-unreported"])
        self.assertEqual(got[0]["card"], "K7")
        self.assertFalse(self.other_events.exists())

    def test_the_hook_says_whether_a_prompt_started_the_turn(self):
        self.hook("UserPromptSubmit", **self.worker)
        self.hook("Stop", **self.worker)
        self.hook("Stop", **self.worker)  # the same turn's stop again: still the prompted turn, written once
        got = lines(self.board_events)
        self.assertEqual([(e["kind"], e.get("prompted")) for e in got], [("idle-unreported", True)])

    def test_without_a_turn_start_prompted_is_unknown(self):
        self.hook("Stop", **self.worker)  # codex-like: no UserPromptSubmit ever seen for this session
        got = lines(self.board_events)
        self.assertEqual([e["kind"] for e in got], ["idle-unreported"])
        self.assertNotIn("prompted", got[0])

    def test_turn_hook_sees_the_report_already_in_the_boards_file(self):
        self.hook("UserPromptSubmit", **self.worker)
        self.report("done", "做完了", "--card", "K7", *DONE_FIELDS, **self.worker)
        self.hook("Stop", **self.worker)
        self.assertEqual([e["kind"] for e in lines(self.board_events)], ["done"])


class ForeignPrTests(Sandbox):
    def setUp(self):
        super().setUp()
        self.env_patch = patch.dict(os.environ, {"ORCH_BOARD": str(self.board_path), "ORCH_STATE_DIR": str(self.state)})
        self.env_patch.start()
        self.addCleanup(self.env_patch.stop)
        self.d = board.load(str(self.board_path))
        self.t = self.d["tasks"][0]
        self.wt = new_worktree(self.other, "feat-x")

    def apply(self, kind, cwd, **kw):
        wake = []
        board.apply_event(self.d, orch_events.make(kind, "回報", agent="worker", card="K7", cwd=str(cwd), **kw), wake, [])
        return wake

    def test_pr_open_from_another_repo_wakes_keeps_the_link_and_does_not_attach(self):
        link = "https://github.com/other/other/pull/4"
        wake = self.apply("pr-open", self.wt, pr=4, result=link)
        self.assertEqual(board.prs_of(self.t), [])
        self.assertEqual(self.t["l"], link)
        self.assertEqual(wake[0][0], "now")
        self.assertIn("別的 repo", wake[0][1])

    def test_same_number_in_the_boards_repo_cannot_close_the_card(self):
        self.apply("pr-open", self.wt, pr=4, result="https://github.com/other/other/pull/4")
        self.apply("done", self.wt, pr=4)
        merged = {"state": "MERGED", "headRefOid": "abc"}
        with patch.object(board, "closed_pr", return_value=merged), patch.object(board, "prepare_done") as done:
            board.refresh_pr(self.d, self.t, {}, [], [])
            board.pr_rule(self.d, self.t, [], [])
        done.assert_not_called()
        self.assertEqual(self.t["s"], "prog")

    def test_pr_open_from_a_worktree_of_the_boards_repo_still_attaches(self):
        wt = new_worktree(self.main, "feat-y")
        self.apply("pr-open", wt, pr=9)
        self.assertEqual(board.prs_of(self.t), [9])

    def test_pr_open_from_the_boards_worktree_outside_repo_dir_still_attaches(self):
        elsewhere = self.base / "herdr-worktrees" / "feat-z"
        git(self.main, "worktree", "add", "-q", "-b", "feat-z", str(elsewhere))
        self.apply("pr-open", elsewhere, pr=11)
        self.assertEqual(board.prs_of(self.t), [11])

    def test_pr_open_from_a_checkout_already_gone_still_attaches(self):
        self.apply("pr-open", self.base / "gone", pr=9)
        self.assertEqual(board.prs_of(self.t), [9])

    def test_cardless_event_from_another_repo_does_not_match_by_pr_number(self):
        self.t["prs"] = [4]
        ev = orch_events.make("done", "回報", agent="helper", card="", pr=4, cwd=str(self.wt))
        self.assertIsNone(board.card_for_event(self.d, ev)[0])


class ResultTrackingTests(Sandbox):
    """cwd-based tracking must keep working for a worktree of another repo once its events reach the board."""

    def setUp(self):
        super().setUp()
        self.d = board.load(str(self.board_path))
        self.t = self.d["tasks"][0]
        self.wt = new_worktree(self.other, "feat-x")
        self.result = self.wt / ".orch" / "results" / "report.md"
        self.result.parent.mkdir(parents=True)
        self.result.write_text("結果\n")
        board.apply_event(self.d, orch_events.make("done", "回報", agent="worker", card="K7", cwd=str(self.wt),
                                                   result=str(self.result)), [], [])

    def plan(self, worktree):
        plans = self.main / ".orch" / "result-plans"
        plans.mkdir(parents=True, exist_ok=True)
        (plans / "K7.json").write_text(json.dumps({"sources": [{"agent": "worker", "worktree": str(worktree),
                                                                "paths": [".orch/results/report.md"]}]}))

    def test_source_is_recorded_with_the_foreign_cwd(self):
        self.assertEqual(self.t["result_sources"], [{"agent": "worker", "cwd": str(self.wt), "result": str(self.result)}])

    def test_results_of_a_foreign_worktree_are_saved_into_the_boards_repo(self):
        self.plan(self.wt)
        manifest_path = Path(result_gate.prepare_done(self.d, self.t))
        self.assertTrue(manifest_path.is_relative_to(self.main / ".orch" / "results" / "K7"))
        saved = next(manifest_path.parent.rglob("report.md"))
        self.assertEqual(saved.read_text(), "結果\n")
        self.assertEqual(result_gate.verify_saved(self.d, self.t)["sources"][0]["worktree"], str(self.wt))

    def test_a_plan_that_omits_the_foreign_worktree_is_refused(self):
        wt = new_worktree(self.main, "feat-y")
        (wt / ".orch" / "results").mkdir(parents=True)
        (wt / ".orch" / "results" / "report.md").write_text("別的\n")
        self.plan(wt)
        with self.assertRaises(result_gate.ResultError):
            result_gate.inventory(self.d, self.t)


if __name__ == "__main__":
    unittest.main()
