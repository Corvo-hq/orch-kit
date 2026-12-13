"""One contract per port, run against the real adapter (with a runner that only records) and against the fake.

The real adapters must produce, word for word, the commands core ran before they moved behind the ports; the fakes must
answer the same calls without any outside tool. Then the dispatch flow itself: launch.sh with the fake terminal picked in
settings.json runs from start to the delivered prompt, dry and for real, and never touches herdr.

Nothing here reaches a real terminal, forge, agent, board or ~/.orch: every run gets a temp HOME, ORCH_HOME,
ORCH_STATE_DIR and ORCH_BOARD.
Run: python3 -m unittest discover -s tests -p 'test_*.py'
"""
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
from unittest import mock

KIT = Path(__file__).resolve().parents[1]
ORCH = KIT / "skills/orch"
for p in (str(ORCH), str(ORCH / "scripts")):
    if p not in sys.path:
        sys.path.insert(0, p)
sys.dont_write_bytecode = True
import adapters  # noqa: E402
from adapters.agent import kinds as agent_kinds  # noqa: E402

CORPUS = KIT / "tests/fixtures/guard-corpus.json"
GUARD = ORCH / "scripts/hooks/pane-guard.py"
AGENTS_JSON = {"result": {"agents": [{"name": "dev-1", "pane_id": "w1:p1", "agent_status": "idle", "cwd": "/wt",
                                      "workspace_id": "w1", "agent": "claude"}]}}
WORKSPACES_JSON = {"result": {"workspaces": [{"workspace_id": "w1", "worktree": {"checkout_path": "/wt", "repo_root": "/r"}}]}}
PRS = [{"number": 12, "state": "OPEN", "isDraft": False, "headRefName": "feat/x", "headRefOid": "a" * 40},
       {"number": 9, "state": "MERGED", "isDraft": False, "headRefName": "feat/old", "headRefOid": "b" * 40}]


def recorder(answers):
    """A runner that runs nothing: it records (argv, kwargs) and answers by the command's first two words."""
    calls = []

    def run(*cmd, **kw):
        calls.append((cmd, kw))
        return subprocess.CompletedProcess(cmd, 0, answers.get(tuple(cmd[1:3]), ""), "")
    return calls, run


def clean_env(tmp, **extra):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("ORCH_", "HERDR_")) and k != "CLAUDE_CONFIG_DIR"}
    env.update(HOME=str(tmp / "home"), ORCH_HOME=str(tmp / "home/.orch"), ORCH_STATE_DIR=str(tmp / "state"),
               ORCH_BOARD=str(tmp / "no-board.json"), PYTHONDONTWRITEBYTECODE="1", GIT_CONFIG_GLOBAL="/dev/null",
               GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.com", GIT_COMMITTER_NAME="t",
               GIT_COMMITTER_EMAIL="t@example.com")
    env.update(extra)
    return env


class TempDir(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(prefix="ports-")
        self.addCleanup(t.cleanup)
        self.tmp = Path(t.name).resolve()


# ---------- TerminalPort ----------

class TerminalContract:
    """Shared: every method answers like the terminal does, through the runner the caller gave."""

    def test_list_agents_is_the_terminals_json(self):
        agents = json.loads(self.terminal.list_agents(timeout=20).stdout)["result"]["agents"]
        self.assertEqual([a["name"] for a in agents], ["dev-1"])
        self.assertEqual(agents[0]["pane_id"], "w1:p1")

    def test_read_gives_the_screen_text(self):
        self.assertIn("auto mode on", self.terminal.read("w1:p1", source="visible", timeout=5).stdout)
        self.assertIn("auto mode on", self.terminal.read("dev-1", timeout=5).stdout)

    def test_list_workspaces_is_the_terminals_json(self):
        ws = json.loads(self.terminal.list_workspaces(timeout=10).stdout)["result"]["workspaces"]
        self.assertEqual(ws[0]["workspace_id"], "w1")
        self.assertEqual(ws[0]["worktree"]["checkout_path"], "/wt")

    def test_close_workspace_succeeds(self):
        self.assertEqual(self.terminal.close_workspace("w1", timeout=7).returncode, 0)


class HerdrTerminal(TerminalContract, TempDir):
    def setUp(self):
        super().setUp()
        self.calls, run = recorder({("agent", "list"): json.dumps(AGENTS_JSON), ("agent", "read"): "❯ \nauto mode on",
                                    ("workspace", "list"): json.dumps(WORKSPACES_JSON)})
        self.terminal = adapters.load("terminal", "herdr", run=run)

    def test_the_exact_commands_core_ran_before(self):
        t = self.terminal
        t.list_agents(timeout=20)
        t.list_agents()
        t.read("w1:p1", source="visible", timeout=5)
        t.read("dev-1", timeout=5)
        t.list_workspaces(timeout=10)
        t.list_workspaces(check=True)
        t.close_workspace("w3", check=True, timeout=7)
        self.assertEqual(self.calls, [
            (("herdr", "agent", "list"), {"timeout": 20}),  # board herdr_agents
            (("herdr", "agent", "list"), {}),  # check-shared-worktrees, orch_events
            (("herdr", "agent", "read", "w1:p1", "--source", "visible"), {"timeout": 5}),  # board pane_background
            (("herdr", "agent", "read", "dev-1"), {"timeout": 5}),  # board stall_screen_error
            (("herdr", "workspace", "list"), {"timeout": 10}),  # board cleanup_finished, herdr_repo_roots
            (("herdr", "workspace", "list"), {"check": True}),  # cleanup_merged refresh_live
            (("herdr", "workspace", "close", "w3"), {"check": True, "timeout": 7}),  # cleanup_merged, never --group
        ])

    def test_the_runner_result_comes_back_unchanged(self):
        sentinel = object()
        t = adapters.load("terminal", "herdr", run=lambda *a, **kw: sentinel)
        self.assertIs(t.list_agents(), sentinel)  # check-shared-worktrees' sh() gives text, pr_gate's gives JSON


class FakeTerminal(TerminalContract, TempDir):
    def setUp(self):
        super().setUp()
        state = self.tmp / "fake"
        state.mkdir()
        (state / "panes.json").write_text(json.dumps({"w1:p1": {"cwd": "/wt", "name": "dev-1", "workspace": "w1",
                                                                "status": "idle", "repo": "/r"}}))
        p = mock.patch.dict(os.environ, {"ORCH_FAKE_TERMINAL": str(state)})
        p.start()
        self.addCleanup(p.stop)
        self.state = state
        self.terminal = adapters.load("terminal", "fake")

    def test_every_call_is_logged(self):
        self.terminal.list_agents()
        self.terminal.read("w1:p1", source="visible")
        log = [json.loads(x) for x in (self.state / "log.jsonl").read_text().splitlines()]
        self.assertEqual(log, [["agent", "list"], ["agent", "read", "w1:p1", "--source", "visible"]])

    def test_closing_a_workspace_takes_its_agents_away(self):
        self.terminal.close_workspace("w1")
        self.assertEqual(json.loads(self.terminal.list_agents().stdout)["result"]["agents"], [])


# ---------- ForgePort ----------

class ForgeContract:
    def test_pr_view_is_one_pr(self):
        pr = json.loads(self.forge.pr_view(12, "o/r", "number,state,headRefOid").stdout)
        self.assertEqual((pr["number"], pr["state"]), (12, "OPEN"))

    def test_pr_list_is_a_list(self):
        prs = json.loads(self.forge.pr_list("o/r", "open", "100", "number,state").stdout)
        self.assertEqual([p["number"] for p in prs], [12])

    def test_repo_view_with_jq_is_text(self):
        self.assertEqual(self.forge.repo_view("nameWithOwner", jq=".nameWithOwner").stdout.strip(), "o/r")
        self.assertEqual(json.loads(self.forge.repo_view("nameWithOwner").stdout)["nameWithOwner"], "o/r")

    def test_whoami_is_the_login(self):
        self.assertEqual(self.forge.whoami().stdout.strip(), "me")

    def test_merge_deny_rules_stop_a_merge_and_let_a_read_through(self):
        rules = self.forge.merge_deny_rules()
        self.assertTrue(rules(["pr", "merge", "12"]))
        self.assertTrue(rules(["api", "-X", "PUT", "repos/o/r/pulls/12/merge"]))
        self.assertTrue(rules(["alias", "set", "m", "pr merge"]))
        self.assertIsNone(rules(["pr", "view", "12"]))
        self.assertIsNone(rules(["api", "repos/o/r/pulls/12"]))

    def test_the_whole_guard_corpus_passes_through_merge_deny_rules(self):
        spec = importlib.util.spec_from_file_location("pane_guard_contract", GUARD)
        guard = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(guard)
        rows = json.loads(CORPUS.read_text(encoding="utf-8"))
        seen = []
        rules = self.forge.merge_deny_rules()

        def through_adapter(args, line=""):
            seen.append(args)
            return rules(args, line)
        with mock.patch.object(guard, "check_gh", through_adapter), tempfile.TemporaryDirectory() as tmp:
            changed = [(r["cmd"], r["blocked"]) for r in rows
                       if bool(guard.verdict(r["cmd"], dict(r["env"], ORCH_STATE_DIR=tmp, HOME=tmp))) != r["blocked"]]
        self.assertEqual(changed, [])
        self.assertGreater(len(seen), 50, "the gh cases really went through the adapter's rules")


class GithubForge(ForgeContract, TempDir):
    def setUp(self):
        super().setUp()
        self.calls, run = recorder({("pr", "view"): json.dumps(PRS[0]), ("pr", "list"): json.dumps(PRS[:1]),
                                    ("api", "user"): "me\n"})

        def run_or_repo(*cmd, **kw):  # repo view answers by whether -q was asked
            if cmd[1:3] == ("repo", "view"):
                self.calls.append((cmd, kw))
                text = "o/r\n" if "-q" in cmd else json.dumps({"nameWithOwner": "o/r"})
                return subprocess.CompletedProcess(cmd, 0, text, "")
            return run(*cmd, **kw)
        self.forge = adapters.load("forge", "github", run=run_or_repo)

    def test_the_exact_commands_core_ran_before(self):
        f = self.forge
        fields = "number,title,headRefName"
        f.whoami()
        f.pr_list("o/r", "open", "100", fields)
        f.pr_view(12, "o/r", fields)
        f.repo_view("nameWithOwner", jq=".nameWithOwner", check=True)
        f.pr_list("o/r", "all", "1000", "number,state,headRefName,headRefOid,mergedAt", check=True)
        f.repo_view("nameWithOwner")
        f.pr_view(7, "o/x", "state,isDraft,headRefOid,statusCheckRollup")
        self.assertEqual(self.calls, [
            (("gh", "api", "user", "-q", ".login"), {}),  # board gh_me
            (("gh", "pr", "list", "--repo", "o/r", "--state", "open", "--limit", "100", "--json", fields), {}),  # open_prs
            (("gh", "pr", "view", "12", "--repo", "o/r", "--json", fields), {}),  # board closed_pr, pr_gate
            (("gh", "repo", "view", "--json", "nameWithOwner", "-q", ".nameWithOwner"), {"check": True}),  # cleanup
            (("gh", "pr", "list", "--repo", "o/r", "--state", "all", "--limit", "1000", "--json",
              "number,state,headRefName,headRefOid,mergedAt"), {"check": True}),  # cleanup_merged github_prs
            (("gh", "repo", "view", "--json", "nameWithOwner"), {}),  # pr_gate main
            (("gh", "pr", "view", "7", "--repo", "o/x", "--json", "state,isDraft,headRefOid,statusCheckRollup"), {}),  # rev_gate
        ])

    def test_merge_deny_rules_is_pane_guards_own_check(self):
        rules = self.forge.merge_deny_rules()
        self.assertEqual(rules.__name__, "check_gh")
        self.assertEqual(Path(rules.__code__.co_filename).resolve(), GUARD.resolve())


class FakeForge(ForgeContract, TempDir):
    def setUp(self):
        super().setUp()
        (self.tmp / "prs.json").write_text(json.dumps(PRS))
        (self.tmp / "repo.json").write_text(json.dumps({"nameWithOwner": "o/r"}))
        (self.tmp / "user.json").write_text(json.dumps({"login": "me"}))
        p = mock.patch.dict(os.environ, {"ORCH_FAKE_FORGE": str(self.tmp)})
        p.start()
        self.addCleanup(p.stop)
        self.forge = adapters.load("forge", "fake")

    def test_an_unknown_pr_fails_like_gh(self):
        self.assertNotEqual(self.forge.pr_view(404, "o/r", "number").returncode, 0)


# ---------- the registry ----------

class Registry(TempDir):
    def test_settings_pick_the_adapter_and_the_default_is_herdr_and_github(self):
        home = self.tmp / "orch-home"
        home.mkdir()
        with mock.patch.dict(os.environ, {"ORCH_HOME": str(home)}):
            self.assertEqual(adapters.load("terminal").name, "herdr")
            self.assertEqual(adapters.load("forge").name, "github")
            self.assertEqual(adapters.load("agent").name, "claude-codex-cursor-agy")
            (home / "settings.json").write_text(json.dumps({"adapters": {"terminal": "fake", "forge": "fake"}}))
            self.assertEqual(adapters.load("terminal").name, "fake")
            self.assertEqual(adapters.load("forge").name, "fake")

    def test_an_unknown_name_or_kind_is_refused_not_replaced(self):
        with self.assertRaisesRegex(ValueError, "固定清單"):
            adapters.load("terminal", "tmux")
        with self.assertRaisesRegex(ValueError, "沒有這種"):
            adapters.load("pager")

    def test_a_forge_adapter_without_merge_deny_rules_is_refused(self):
        mod = types.ModuleType("adapters_test_forge_without_rules")

        class Adapter:
            name = "bare"

            def __init__(self, run):
                self.run = run

            def pr_view(self, *a, **kw):
                return None
        mod.Adapter = Adapter
        with mock.patch.dict(sys.modules, {mod.__name__: mod}), \
                mock.patch.dict(adapters.REGISTRY["forge"], {"bare": mod.__name__}):
            with self.assertRaisesRegex(ValueError, "merge_deny_rules"):
                adapters.load("forge", "bare")


# ---------- AgentPort ----------

TODAY = {  # what launch.sh's case $kind blocks said before they moved into adapters/agent/<kind>.zsh
    "claude": {"hooks": "settings", "bin": "", "ready_re": "auto mode on",
               "busy_re": "[·✢✳✶✻✽] [A-Z][a-z]+…|esc to interrupt", "busy_zh": "工作中的 spinner",
               "trust_keys": ["down", "enter"], "update_re": "", "hooks_review_re": ""},
    "codex": {"hooks": "guard-for", "bin": "codex", "ready_re": "· Ready ·",
              "busy_re": "Working \\(|· Working ·|esc to interrupt", "busy_zh": "Working",
              "trust_keys": ["down", "enter"], "update_re": "Update available",
              "hooks_review_re": "review required\\|t trust all"},
    "cursor": {"hooks": "guard-for", "bin": "cursor-agent", "ready_re": "Plan, search, build anything",
               "busy_re": "ctrl\\+c to stop", "busy_zh": "ctrl+c to stop", "trust_keys": ["down", "enter"],
               "update_re": "", "hooks_review_re": ""},
    "agy": {"hooks": "guard-for", "bin": "agy", "ready_re": "\\? for shortcuts", "busy_re": "esc to cancel",
            "busy_zh": "esc to cancel", "trust_keys": ["enter"], "update_re": "", "hooks_review_re": ""},
}


class AgentContract:
    def test_every_kind_declares_the_whole_port_and_has_a_guard(self):
        for kind in self.agents.kinds:
            with self.subTest(kind):
                caps = self.agents.capabilities(kind)
                self.assertTrue(caps["has_guard"], "launch.sh refuses an adapter without a guard")
                self.assertIn(caps["hooks"], ("settings", "guard-for"))
                self.assertTrue(caps["cli"], "agent_cli must be defined")
                for field in ("ready_re", "busy_re", "busy_zh", "trust_re"):
                    self.assertTrue(caps[field], field)
                self.assertTrue(caps["trust_keys"])

    def test_pi_has_no_adapter(self):
        with self.assertRaises(ValueError):
            self.agents.script("pi")


class RealAgents(AgentContract, unittest.TestCase):
    agents = adapters.load("agent", "claude-codex-cursor-agy")

    def test_each_kind_says_what_launch_sh_said_before(self):
        for kind, want in TODAY.items():
            with self.subTest(kind):
                caps = self.agents.capabilities(kind)
                self.assertEqual({k: caps[k] for k in want}, want)
                self.assertEqual(caps["trust_re"], "Yes, I trust this folder")


class FakeAgents(AgentContract, unittest.TestCase):
    agents = adapters.load("agent", "fake")

    def test_the_fake_can_be_made_guardless_for_the_refusal_test(self):
        with mock.patch.dict(os.environ, {"ORCH_FAKE_AGENT_GUARD": "0"}):
            self.assertFalse(self.agents.capabilities("claude")["has_guard"])


# ---------- TerminalPort, zsh side ----------

ZSH_ARGV = r'''source "$1"; shift
"term_$1" "${@:2}"
for w in "${term_argv[@]}"; do print -rn -- "$w"; print -rn -- $'\0'; done'''


def zsh_argv(script, op, *args, env=None):
    r = subprocess.run(["zsh", "-f", "-c", ZSH_ARGV, "zsh", str(script), op, *args], capture_output=True, text=True,
                       env=env, timeout=30)
    assert r.returncode == 0, r.stderr
    return r.stdout.split("\0")[:-1]


ZSH_TODAY = [  # launch.sh and launch-deliver.zsh before the move
    (("agent_list",), ["herdr", "agent", "list"]),
    (("workspace_list",), ["herdr", "workspace", "list"]),
    (("worktree_open", "/r", "/r/.worktrees/x", "lbl"),
     ["herdr", "worktree", "open", "--cwd", "/r", "--path", "/r/.worktrees/x", "--label", "lbl", "--no-focus"]),
    (("worktree_create", "/r", "feat/x", "origin/main", "/r/.worktrees/feat-x", "lbl"),
     ["herdr", "worktree", "create", "--cwd", "/r", "--branch", "feat/x", "--base", "origin/main", "--path",
      "/r/.worktrees/feat-x", "--label", "lbl", "--no-focus"]),
    (("worktree_create", "/r", "feat/x", "origin/main", "/r/.worktrees/feat-x", ""),  # an empty label stays an argument
     ["herdr", "worktree", "create", "--cwd", "/r", "--branch", "feat/x", "--base", "origin/main", "--path",
      "/r/.worktrees/feat-x", "--label", "", "--no-focus"]),
    (("tab_create", "w1", "/wt", "lbl"), ["herdr", "tab", "create", "--workspace", "w1", "--cwd", "/wt", "--label", "lbl"]),
    (("pane_run", "w1:p1", "export A=1; claude"), ["herdr", "pane", "run", "w1:p1", "export A=1; claude"]),
    (("send_keys", "w1:p1", "down"), ["herdr", "pane", "send-keys", "w1:p1", "down"]),
    (("agent_keys", "w1:p1", "enter"), ["herdr", "agent", "send-keys", "w1:p1", "enter"]),
    (("rename", "w1:p1", "dev-1"), ["herdr", "agent", "rename", "w1:p1", "dev-1"]),
    (("rename", "w1:p1", ""), ["herdr", "agent", "rename", "w1:p1"]),  # `herdr agent rename $pane $name` dropped it
    (("read", "w1:p1", "40"), ["herdr", "pane", "read", "w1:p1", "--source", "visible", "--lines", "40"]),
    (("prompt", "w1:p1", "do it", "20000"),
     ["herdr", "agent", "prompt", "w1:p1", "do it", "--wait", "--until", "working", "--until", "blocked", "--timeout", "20000"]),
]


class ZshTerminal(TempDir):
    def test_herdr_zsh_builds_todays_commands(self):
        for call, want in ZSH_TODAY:
            with self.subTest(call):
                self.assertEqual(zsh_argv(ORCH / "adapters/terminal/herdr.zsh", *call), want)

    def test_fake_zsh_sends_the_same_words_to_the_fake_program(self):
        prog = str(ORCH / "adapters/terminal/fake_terminal.py")
        for call, want in ZSH_TODAY:
            with self.subTest(call):
                self.assertEqual(zsh_argv(ORCH / "adapters/terminal/fake.zsh", *call), ["python3", prog] + want[1:])

    def test_term_runs_through_the_fake_and_logs_it(self):
        state = self.tmp / "fake"
        r = subprocess.run(["zsh", "-f", "-c", 'source "$1"; term agent_list; term pane_run w1:p1 "echo hi"', "zsh",
                            str(ORCH / "adapters/terminal/fake.zsh")], capture_output=True, text=True, timeout=30,
                           env=clean_env(self.tmp, ORCH_FAKE_TERMINAL=str(state)))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout)["result"]["agents"], [])
        log = [json.loads(x) for x in (state / "log.jsonl").read_text().splitlines()]
        self.assertEqual(log, [["agent", "list"], ["pane", "run", "w1:p1", "echo hi"]])


# ---------- AC7: the whole dispatch flow on the fake terminal ----------

@unittest.skipUnless(shutil.which("zsh") and shutil.which("jq"), "launch.sh needs zsh and jq")
class DispatchOnFakeTerminal(TempDir):
    def setUp(self):
        super().setUp()
        home = self.tmp / "home/.orch"
        home.mkdir(parents=True)
        (home / "settings.json").write_text(json.dumps({"adapters": {"terminal": "fake"}}))
        (home / "accounts.json").write_text(json.dumps({"claude": [{"name": "claude-b", "config_dir": str(self.tmp / "home/.claude-b")}]}))
        self.repo = self.tmp / "repo"
        env = clean_env(self.tmp)
        for cmd in (["git", "init", "-q", "-b", "main", str(self.repo)],
                    ["git", "-C", str(self.repo), "commit", "-q", "--allow-empty", "-m", "init"],
                    ["git", "init", "-q", "--bare", "-b", "main", str(self.tmp / "origin.git")],
                    ["git", "-C", str(self.repo), "remote", "add", "origin", str(self.tmp / "origin.git")],
                    ["git", "-C", str(self.repo), "push", "-q", "origin", "main"],
                    ["git", "-C", str(self.repo), "fetch", "-q", "origin"]):
            subprocess.run(cmd, check=True, env=env, capture_output=True)
        self.events = self.repo / ".orch/events.jsonl"
        self.brief = self.tmp / "brief.json"
        self.brief.write_text(json.dumps({"task": "t", "card": "none", "allowed": "a", "forbidden": "f", "outputs": "o",
                                          "status": ".orch/status.md", "events": str(self.events)}))
        # A herdr on PATH that only records: the fake terminal must never reach it.
        (self.tmp / "bin").mkdir()
        self.herdr_log = self.tmp / "herdr-called"
        (self.tmp / "bin/herdr").write_text(f'#!/bin/sh\necho "$@" >> "{self.herdr_log}"\nexit 1\n')
        (self.tmp / "bin/herdr").chmod(0o755)
        self.state = self.tmp / "fake-terminal"
        # --card none is orch's: launch from the pane a throwaway board names as cfg.orch_pane
        self.board = self.tmp / "board.json"
        self.board.write_text(json.dumps({"v": 4, "repo": "o/r", "tasks": [], "cfg": {"orch_pane": "w9:orch"}}))

    def launch(self, *extra, **env_extra):
        env_extra = {"ORCH_BOARD": str(self.board), "HERDR_PANE_ID": "w9:orch", **env_extra}
        env = clean_env(self.tmp, ORCH_FAKE_TERMINAL=str(self.state), PATH=f"{self.tmp / 'bin'}:{os.environ['PATH']}",
                        ORCH_LAUNCH_POLL="0.05", ORCH_LAUNCH_READY_WAIT="5", ORCH_LAUNCH_LAND_WAIT="2", **env_extra)
        return subprocess.run(["zsh", str(ORCH / "scripts/launch.sh"), str(self.repo), "dev-7", "feat/x", "lbl", "do it",
                               "--card", "none", "--bin", "claude-b", "--brief", str(self.brief), *extra],
                              capture_output=True, text=True, env=env, timeout=120)

    def calls(self, name="log.jsonl"):
        path = self.state / name
        return [json.loads(x) for x in path.read_text().splitlines()] if path.exists() else []

    def test_dry_run_completes_on_the_fake_terminal(self):
        r = self.launch("--dry-run")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        prog = str(ORCH / "adapters/terminal/fake_terminal.py")
        self.assertIn(f"[dry-run] python3 {prog} worktree create --cwd {self.repo} --branch feat/x", r.stdout)
        self.assertIn(f"[dry-run] python3 {prog} pane run '<pane>' 'export ORCH_AGENT=dev-7", r.stdout)
        self.assertIn(f"[dry-run] python3 {prog} agent rename '<pane>' dev-7", r.stdout)
        self.assertIn(f"[dry-run] python3 {prog} agent prompt '<pane>'", r.stdout)
        self.assertIn("[dry-run] started cwd=", r.stdout)
        self.assertNotIn("herdr pane run", r.stdout)
        self.assertEqual(self.calls(), [["agent", "list"]], "dry run only asks for duplicate names")
        self.assertFalse(self.herdr_log.exists(), "herdr was called")

    def test_a_real_run_dispatches_through_the_fake_terminal(self):
        r = self.launch()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("dev-7 prompted", r.stdout)
        verbs = [c[:2] for c in self.calls()]
        for want in (["worktree", "create"], ["pane", "run"], ["pane", "read"], ["agent", "rename"], ["agent", "prompt"]):
            self.assertIn(want, verbs)
        self.assertLess(verbs.index(["pane", "run"]), verbs.index(["agent", "rename"]))
        run = self.calls("runs.jsonl")[0]
        self.assertIn("ORCH_AGENT=dev-7", run[1])
        self.assertIn(".claude-b claude --settings", run[1])
        prompt = self.calls("prompts.jsonl")[0]
        self.assertIn("先讀任務書", prompt[1])
        wt = self.repo / ".worktrees/feat-x"
        branch = subprocess.run(["git", "-C", str(wt), "symbolic-ref", "--short", "HEAD"], capture_output=True, text=True)
        self.assertEqual(branch.stdout.strip(), "feat/x")
        started = [json.loads(x) for x in self.events.read_text().splitlines() if '"started"' in x]
        self.assertEqual(started[-1]["agent"], "dev-7")
        self.assertEqual(started[-1]["launch"]["cwd"], str(wt))
        self.assertFalse(self.herdr_log.exists(), "herdr was called")

    def test_an_agent_adapter_without_a_guard_is_refused_before_any_pane(self):
        (self.tmp / "home/.orch/settings.json").write_text(json.dumps({"adapters": {"terminal": "fake", "agent": "fake"}}))
        r = self.launch("--dry-run", ORCH_FAKE_AGENT_GUARD="0")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("agent_has_guard", r.stdout)
        self.assertEqual(self.calls(), [])

    def test_an_unknown_terminal_name_stops_launch(self):
        (self.tmp / "home/.orch/settings.json").write_text(json.dumps({"adapters": {"terminal": "tmux"}}))
        r = self.launch("--dry-run")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("固定清單", r.stdout)
        self.assertFalse(self.herdr_log.exists())


if __name__ == "__main__":
    unittest.main()
