"""One card, one PR: a worker cannot open a second PR on a card that already has an open one (pane-guard, so every
CLI wired to it), launch.sh says so in every brief, and bp set pr= warns when a second open PR is attached.

Temp boards and their watch folders only; the guard reads the board named by ORCH_BOARD.
"""
import contextlib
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

SKILL = Path(__file__).resolve().parents[1]
SCRIPTS = SKILL / "scripts"
sys.path.insert(0, str(SCRIPTS))
sys.dont_write_bytecode = True
import board  # noqa: E402
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_worker_events_routing import Sandbox  # noqa: E402


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


guard = load("pane_guard_one_pr", SCRIPTS / "hooks/pane-guard.py")
adapter = load("pane_guard_adapter_one_pr", SCRIPTS / "hooks/pane-guard-adapter.py")


class Fixture(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="one-pr-")
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.board = self.base / "board.json"
        (self.base / "orch-watch").mkdir()
        (self.base / "orch-watch/pr-cache.json").write_text(json.dumps(
            {"repo": "acme/main", "prs": {"12": {"number": 12, "headRefName": "feat/first"}}}))
        self.card = {"k": 5, "s": "prog", "t": "第一張卡", "a": "dev-a", "prs": [12], "prst": {}}
        self.write()
        self.env = {"ORCH_AGENT": "dev-a", "HERDR_PANE_ID": "w1:p2", "ORCH_BOARD": str(self.board),
                    "ORCH_STATE_DIR": str(self.base / "state"), "HOME": str(self.base)}

    def write(self, *more):
        self.board.write_text(json.dumps({"v": 4, "repo": "acme/main", "cfg": {"orch_pane": "w1:p1"},
                                          "tasks": [self.card, *more]}))

    def why(self, cmd, **env):
        return guard.verdict(cmd, dict(self.env, **env))


class Guard(Fixture):
    def test_a_second_pr_on_the_same_card_is_refused_with_the_branch(self):
        why = self.why("gh pr create --title x --body y")
        self.assertIn("K5 已有 #12", why)
        self.assertIn("推到它的分支 feat/first", why)
        self.assertEqual(guard.message(why), "pane-guard 擋下：" + why[:why.rindex(" [one-pr]")])

    def test_every_way_of_creating_a_pr_counts(self):
        for cmd in ("gh pr new -t x", "cd repo && gh pr create --fill", "gh api -X POST repos/acme/main/pulls -f title=x",
                    "gh api repos/acme/main/pulls -f title=x -f head=b -f base=main", "gh -R acme/main pr create"):
            with self.subTest(cmd=cmd):
                self.assertIn("K5 已有 #12", self.why(cmd) or "")

    def test_full_urls_odd_paths_and_graphql_count_too(self):
        # The review of the guards PR: these created a PR without being seen.
        for cmd in ("gh api https://api.github.com/repos/acme/main/pulls -f title=x",
                    "gh api repos/acme/main//pulls -f title=x", "gh api repos/acme/main/./pulls -f title=x",
                    "gh api /repos/acme/x/../main/pulls -f title=x",
                    "gh api graphql -f query='mutation{createPullRequest(input:{}){pullRequest{number}}}'",
                    "gh api graphql -f query='mutation { createPullRequest (input: {}) { pullRequest { id } } }'"):
            with self.subTest(cmd=cmd):
                self.assertIn("K5 已有 #12", self.why(cmd) or "")

    def test_reading_through_the_api_is_fine(self):
        for cmd in ("gh api https://api.github.com/repos/acme/main/pulls", "gh api repos/acme/main/pulls/12",
                    "gh api graphql -f query='query{repository(owner:\"a\",name:\"b\"){pullRequests(first:1){totalCount}}}'"):
            with self.subTest(cmd=cmd):
                self.assertIsNone(self.why(cmd))

    def test_reading_prs_is_fine(self):
        for cmd in ("gh pr view 12", "gh pr list", "gh api repos/acme/main/pulls", "gh pr edit 12 --body x",
                    "git push origin feat/first"):
            with self.subTest(cmd=cmd):
                self.assertIsNone(self.why(cmd))

    def test_merged_or_closed_prs_do_not_count(self):
        self.card["prst"] = {"12": "merged"}
        self.write()
        self.assertIsNone(self.why("gh pr create --fill"))
        self.card["prst"] = {"12": "closed"}
        self.write()
        self.assertIsNone(self.why("gh pr create --fill"))

    def test_a_card_without_prs_opens_its_first(self):
        self.card["prs"] = []
        self.write()
        self.assertIsNone(self.why("gh pr create --fill"))

    def test_orch_split_lets_a_second_pr_through(self):
        self.card["split"] = "前端與後端分開審"
        self.write()
        self.assertIsNone(self.why("gh pr create --fill"))

    def test_an_open_pr_in_another_repo_counts_too(self):
        self.card.update(prs=[], xprfacts={"acme/tool#8": {"st": "open"}})
        self.write()
        (self.base / "orch-watch/pr-cache-acme_tool.json").write_text(json.dumps(
            {"repo": "acme/tool", "prs": {"8": {"number": 8, "headRefName": "fix/tool"}}}))
        why = self.why("gh pr create --fill")
        self.assertIn("K5 已有 acme/tool#8", why)
        self.assertIn("fix/tool", why)

    def test_without_the_branch_it_says_how_to_find_it(self):
        (self.base / "orch-watch/pr-cache.json").unlink()
        self.assertIn("gh pr view 12 --json headRefName", self.why("gh pr create --fill"))

    def test_the_card_is_the_workers_own(self):
        other = {"k": 6, "s": "prog", "t": "別張", "a": "dev-b", "prs": [30]}
        self.card["prs"] = []
        self.write(other)
        self.assertIsNone(self.why("gh pr create --fill"))  # dev-b's PR is not dev-a's card's
        self.card["prs"] = [12]
        self.card["a"] = "dev-a"
        two = dict(other, a="dev-a,dev-b", prs=[])
        self.write(two)
        self.assertIsNone(self.why("gh pr create --fill"))  # on two live cards: unknown which, let it through
        self.assertIn("K5 已有 #12", self.why("gh pr create --fill", ORCH_CARD="K5"))

    def test_orch_and_an_unreadable_board_are_never_blocked(self):
        env = {k: v for k, v in self.env.items() if k != "ORCH_AGENT"}
        self.assertIsNone(guard.verdict("gh pr create --fill", env))
        self.assertIsNone(self.why("gh pr create --fill", ORCH_BOARD=str(self.base / "missing.json")))

    def test_other_clis_get_the_same_refusal(self):
        with patch.dict(os.environ, self.env, clear=False):
            cursor = adapter.decide("cursor", json.dumps({"command": "gh pr create --fill"}), dict(self.env))
            agy = adapter.decide("agy", json.dumps({"toolCall": {"name": "run_command",
                                                                 "args": {"CommandLine": "gh pr create --fill"}}}),
                                 dict(self.env))
        self.assertEqual(cursor["permission"], "deny")
        self.assertIn("K5 已有 #12", cursor["agent_message"])
        self.assertEqual(agy["decision"], "deny")

    def test_a_worker_cannot_set_split(self):
        for cmd in ("bp set K5 split=要拆", "bp set K5 --split 要拆"):
            with self.subTest(cmd=cmd):
                self.assertIn("split", self.why(cmd) or "")


class BoardWarnsOnASecondPr(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="one-pr-board-")
        self.addCleanup(tmp.cleanup)
        self.path = str(Path(tmp.name) / "board.json")
        env = patch.dict(os.environ, {"ORCH_BOARD": self.path, "ORCH_EVENTS": str(Path(tmp.name) / "events.jsonl"),
                                      "ORCH_STATE_DIR": str(Path(tmp.name) / "state"), "HERDR_PANE_ID": "orch-pane"})
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("ORCH_AGENT", None)
        data = board.normalize({"v": 4, "repo": "fixture", "cfg": {"orch_pane": "orch-pane"},
                                "tasks": [{"k": 30, "s": "prog", "t": "測試", "prs": [7]}]})
        Path(self.path).write_text(json.dumps(data))
        with board.Board(self.path):
            pass

    def cli(self, *args):
        err = io.StringIO()
        with patch.object(sys, "argv", ["board.py", "-b", self.path, *args]), \
             patch.object(board, "build", return_value="fixture chars"), \
             patch.object(board, "watch_banner", return_value=""), \
             patch.object(board, "state_banner", return_value=""), \
             contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            try:
                board.main()
            except SystemExit as e:
                return str(e.code or ""), err.getvalue()
        return "", err.getvalue()

    def data(self):
        return json.loads(Path(self.path).read_text())

    def test_a_second_open_pr_is_attached_with_a_warning_and_a_log_line(self):
        code, err = self.cli("set", "K30", "pr=8")
        self.assertEqual(code, "")
        self.assertIn("⚠ K30 測試 已有 #7 還開著，又掛上 #8", err)
        self.assertEqual(self.data()["tasks"][0]["prs"], [7, 8])
        self.assertTrue(any("第二張 PR" in str(x) for x in self.data()["log"]))

    def test_no_warning_after_the_first_is_merged_or_with_split(self):
        d = self.data()
        d["tasks"][0]["prst"] = {"7": "merged"}
        Path(self.path).write_text(json.dumps(d))
        self.assertNotIn("⚠", self.cli("set", "K30", "pr=8")[1])
        self.assertEqual(self.cli("set", "K30", "split=前後端分開審")[0], "")
        self.assertNotIn("⚠", self.cli("set", "K30", "pr=9")[1])

    def test_only_orchs_pane_sets_split(self):
        with patch.dict(os.environ, {"HERDR_PANE_ID": "w9:p9"}):
            code, _ = self.cli("set", "K30", "split=我想拆")
        self.assertIn("不可設 split", code)
        with patch.dict(os.environ, {"ORCH_AGENT": "dev-a"}):
            code, _ = self.cli("set", "K30", "split=我想拆")
        self.assertIn("不可設 split", code)


class LaunchSaysOnePr(Sandbox):
    """launch.sh puts the rule, and the card's open PR with its branch, into every brief's opening line."""

    def launch(self, prs=(), split=""):
        data = json.loads(self.board_path.read_text())
        data["tasks"][0].update(a="dev-x", prs=list(prs), split=split)
        self.board_path.write_text(json.dumps(data))
        watch = self.board_path.parent / "orch-watch"
        watch.mkdir(exist_ok=True)
        (watch / "pr-cache.json").write_text(json.dumps({"prs": {"12": {"headRefName": "feat/first"}}}))
        brief = self.base / "brief.json"
        brief.write_text(json.dumps({"task": "t", "allowed": "a", "forbidden": "f", "outputs": "o", "card": "K7",
                                     "status": ".orch/status.md", "events": str(self.board_events)}))
        r = subprocess.run(["zsh", str(SCRIPTS / "launch.sh"), str(self.other), "dev-x", "feat/x", "x", "go",
                            "--card", "K7", "--brief", str(brief), "--dry-run"],
                           capture_output=True, text=True, env=self.env(), timeout=60)
        return next((x for x in r.stdout.splitlines() if "[dry-run] herdr agent prompt" in x), r.stdout + r.stderr)

    def test_a_card_with_an_open_pr_names_it_and_its_branch(self):
        line = self.launch(prs=[12])
        self.assertIn("這張卡只開一張 PR：已有 #12（分支 feat/first），修改推到它的分支，不要開新的 PR。", line)

    def test_a_card_without_a_pr_still_gets_the_rule(self):
        self.assertIn("這張卡只開一張 PR：開好後之後的修改都推到同一個分支。", self.launch())

    def test_a_split_card_says_orch_allowed_it(self):
        self.assertIn("這張卡只開一張 PR（orch 已允許拆：前後端分開）。", self.launch(prs=[12], split="前後端分開"))


if __name__ == "__main__":
    unittest.main()
