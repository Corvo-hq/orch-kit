"""The board misread agents and a card's Done gate.

- herdr's idle/done sees only the foreground turn: background shells, monitors and subagents on Claude's status line
  mean the agent is still working.
- A result reported into main .orch by a worker whose worktree was already given back blocked Done.

herdr is always faked (board.sh is patched); git runs only in disposable repos.
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.dont_write_bytecode = True
import board  # noqa: E402
import result_gate  # noqa: E402
from test_release_workers import Fixture, git  # noqa: E402

PROMPT = "─" * 20 + "\n❯ \n" + "─" * 20 + "\n  Opus 5.5  wt   feat/x\n"
SCREENS = {
    "shell": PROMPT + "  ⏵⏵ auto mode on · PR #1377 · 1 shell\n",
    "shell+monitor": PROMPT + "  ⏵⏵ auto mode on · 2 shells, 1 monitor\n",
    "subagents": PROMPT + "  ⏵⏵ auto mode on\n\n  ⏺ main\n  ◯ fork  正在檢查 alert 模組匯出   3m 24s · ↓ 169.5k tokens\n",
    "colored": PROMPT + "  \x1b[2m⏵⏵ auto mode on · \x1b[0m\x1b[36m1 monitor\x1b[0m\n",
}
IDLE_SCREENS = {
    "plain": PROMPT + "  ⏵⏵ auto mode on (shift+tab to cycle) · PR #1483\n",
    # Counts in the transcript above the prompt box are history, not the status line.
    "transcript": "⏺ 開了 2 shells 跑測試，1 monitor 看 CI\n" + PROMPT + "  ⏵⏵ auto mode on\n",
    "no prompt": "  1 shell\n",
}


def herdr_screen(screen, calls, code=0):
    def fake(*cmd, **kw):
        if cmd[:3] == ("herdr", "agent", "read"):
            calls.append(cmd[3])
            return subprocess.CompletedProcess(cmd, code, screen, "")
        return subprocess.CompletedProcess(cmd, 1, "", "not a repo")  # checkout_kind's git probe
    return fake


class PaneBackground(unittest.TestCase):
    def test_status_line_shells_monitors_and_subagents_count(self):
        for name, screen in SCREENS.items():
            with self.subTest(name), patch.object(board, "sh", side_effect=herdr_screen(screen, [])):
                self.assertTrue(board.pane_background("w1:p1"))

    def test_plain_footer_history_and_failed_reads_do_not(self):
        for name, screen in IDLE_SCREENS.items():
            with self.subTest(name), patch.object(board, "sh", side_effect=herdr_screen(screen, [])):
                self.assertFalse(board.pane_background("w1:p1"))
        with patch.object(board, "sh", side_effect=herdr_screen(SCREENS["shell"], [], code=1)):
            self.assertFalse(board.pane_background("w1:p1"))


class AgentsSeeBackgroundWork(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="orch-")
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.fake = self.base / "agents.json"
        env = patch.dict(os.environ, {"ORCH_FAKE_AGENTS": str(self.fake)})
        env.start()
        self.addCleanup(env.stop)
        board._CHECKOUT_CACHE.clear()
        self.data = board.normalize({"v": 4, "repo": "fixture", "cfg": {"orch_pane": "orch-pane"}, "tasks": [
            {"k": 1, "s": "prog", "t": "在做", "a": "dev-a,dev-c"}, {"k": 2, "s": "done", "t": "做完", "a": "dev-b"}]})

    def listed(self, *rows):
        agents = [{"name": n, "agent": kind, "agent_status": st, "pane_id": f"{n}-pane", "cwd": str(self.base / n)}
                  for n, kind, st in rows]
        self.fake.write_text(json.dumps({"result": {"agents": agents}}))

    def live(self, screen):
        calls = []
        with patch.object(board, "sh", side_effect=herdr_screen(screen, calls)):
            return board.agents(self.data), calls

    def test_done_or_idle_claude_with_background_work_is_working(self):
        for st in ("done", "idle"):
            with self.subTest(st):
                self.listed(("dev-a", "claude", st))
                live, calls = self.live(SCREENS["shell+monitor"])
                self.assertEqual(live["dev-a"]["st"], "working")
                self.assertEqual(calls, ["dev-a-pane"])

    def test_without_background_work_herdr_state_stands(self):
        self.listed(("dev-a", "claude", "done"))
        live, _ = self.live(IDLE_SCREENS["plain"])
        self.assertEqual(live["dev-a"]["st"], "done")

    def test_only_idle_claude_agents_on_live_cards_are_read(self):
        # dev-b's card is Done, dev-c is a cursor agent (no Claude status line), dev-a is already working.
        self.listed(("dev-a", "claude", "working"), ("dev-b", "claude", "done"), ("dev-c", "cursor", "done"))
        live, calls = self.live(SCREENS["shell"])
        self.assertEqual(calls, [])
        self.assertEqual({n: a["st"] for n, a in live.items()}, {"dev-a": "working", "dev-b": "done", "dev-c": "done"})


class DoneAfterWorkerGaveBack(Fixture):
    """Worker A's worktree was given back (archived) and errand B's worktree deleted; the card's report sits in
    main .orch/results/K1. The plan lists both with no_local_results."""

    def setUp(self):
        super().setUp()
        self.a = self.worktree(self.main, "worker-a")
        self.b = str(self.main / ".worktrees/errand-b")  # already deleted
        self.report = self.main / ".orch/results/K1/report.md"
        self.report.parent.mkdir(parents=True)
        self.report.write_text("結論")
        plans = self.main / ".orch/result-plans"
        plans.mkdir(parents=True)
        (plans / "K1.json").write_text(json.dumps({"sources": [
            {"agent": "errand-b", "worktree": self.b, "no_local_results": "已收尾，結果在主目錄 .orch/results/K1"},
            {"agent": "dev-a", "worktree": self.a, "no_local_results": "已交還，結果已歸檔"}]}))

    def give_back(self, res_path):
        self.write_board([self.card(s="prog", path=self.a, agent="errand-b,dev-a", res_path=str(res_path),
                                    result_sources=[{"agent": "errand-b", "cwd": self.b, "result": ""},
                                                    {"agent": "dev-a", "cwd": self.a, "result": ""}])])
        d = self.loaded()
        t = d["tasks"][0]
        t["worker_saved"] = {self.a: result_gate.save_worker(d, t, self.a)}
        git("worktree", "remove", "--force", self.a, cwd=self.main)
        return d, t

    def test_done_saves_the_main_report_after_the_worktree_is_gone(self):
        d, t = self.give_back(self.report)
        manifest = json.loads(Path(result_gate.prepare_done(d, t)).read_text())
        self.assertIn(".orch/results/K1/report.md", manifest["main_files"])
        self.assertIn(self.a, manifest["released"])
        self.assertEqual(result_gate.verify_saved(d, t), manifest)

    def test_a_report_outside_main_orch_still_blocks(self):
        outside = self.base / "scratch/report.md"
        outside.parent.mkdir()
        outside.write_text("x")
        d, t = self.give_back(outside)
        with self.assertRaisesRegex(result_gate.ResultError, "不在參與者 worktree 或主目錄"):
            result_gate.inventory(d, t)


class ReportedFromASubdirectoryOrScratchpad(Fixture):
    """A card whose agents worked in apps/web (or deeper) of one worktree and reported files in that worktree's root .orch/;
    the lead worked from a scratchpad and reported a file in its own worktree. Done said the results were outside
    every participant's worktree."""

    def setUp(self):
        super().setUp()
        self.wt = self.worktree(self.main, "web-view-structure")
        self.lead = self.worktree(self.main, "refactor-web-boundaries")
        self.web = Path(self.wt) / "apps/web"
        (self.web / "features/inbox/view").mkdir(parents=True)
        self.scratch = self.base / "scratchpad"  # not a git directory
        self.scratch.mkdir()
        for path in (Path(self.wt) / ".orch/status-a.md", Path(self.wt) / ".orch/split-e.md",
                     Path(self.lead) / ".orch/pr-sentences.md"):
            path.parent.mkdir(exist_ok=True)
            path.write_text("結論")
        plans = self.main / ".orch/result-plans"
        plans.mkdir(parents=True)
        (plans / "K1.json").write_text(json.dumps({"sources": [
            {"agent": "vs-a", "worktree": self.wt, "paths": [".orch/status-a.md"]},
            {"agent": "vs-e", "worktree": self.wt, "paths": [".orch/split-e.md"]},
            {"agent": "lead", "worktree": self.lead, "paths": [".orch/pr-sentences.md"]}]}))

    def board_with(self, sources):
        self.write_board([self.card(s="prog", path=self.wt, agent="vs-a,vs-e,lead", result_sources=sources)])
        d = self.loaded()
        return d, d["tasks"][0]

    def test_subdirectory_and_scratchpad_cwds_count_as_their_worktree(self):
        d, t = self.board_with([
            {"agent": "vs-a", "cwd": str(self.web), "result": ""},
            {"agent": "vs-a", "cwd": str(self.web), "result": f"{self.wt}/.orch/status-a.md"},
            {"agent": "vs-e", "cwd": str(self.web / "features/inbox/view"), "result": f"{self.wt}/.orch/split-e.md"},
            {"agent": "lead", "cwd": str(self.scratch), "result": f"{self.lead}/.orch/pr-sentences.md"},
            {"agent": "lead", "cwd": str(self.scratch), "result": ""},  # nothing reported from a non-git directory
            {"agent": "lead", "cwd": self.lead, "result": ""}])
        manifest, _ = result_gate.inventory(d, t)
        files = {(s["agent"], s["worktree"]): sorted(s["files"]) for s in manifest["sources"]}
        self.assertEqual(files[("vs-a", self.wt)], [".orch/status-a.md"])
        self.assertEqual(files[("vs-e", self.wt)], [".orch/split-e.md"])
        self.assertEqual(files[("lead", self.lead)], [".orch/pr-sentences.md"])

    def test_a_plan_that_also_lists_the_subdirectory_as_a_source_still_saves_the_root_files(self):
        # The real card's plan worked around the bug by listing apps/web as a source too; that entry just has nothing to save
        plan = self.main / ".orch/result-plans/K1.json"
        sources = json.loads(plan.read_text())["sources"]
        sources.append({"agent": "vs-a", "worktree": str(self.web), "no_local_results": "子目錄，結果在 worktree 根"})
        plan.write_text(json.dumps({"sources": sources}))
        d, t = self.board_with([
            {"agent": "vs-a", "cwd": str(self.web), "result": f"{self.wt}/.orch/status-a.md"},
            {"agent": "vs-e", "cwd": str(self.web), "result": f"{self.wt}/.orch/split-e.md"},
            {"agent": "lead", "cwd": self.lead, "result": ""}])
        manifest, _ = result_gate.inventory(d, t)
        files = {(s["agent"], s["worktree"]): sorted(s["files"]) for s in manifest["sources"]}
        self.assertEqual(files[("vs-a", self.wt)], [".orch/status-a.md"])
        self.assertEqual(files[("vs-a", str(self.web))], [])

    def test_a_result_left_out_of_the_plan_is_still_caught_from_a_subdirectory(self):
        extra = Path(self.wt) / ".orch/forgotten.md"
        extra.write_text("x")
        d, t = self.board_with([{"agent": "vs-a", "cwd": str(self.web), "result": str(extra)},
                                {"agent": "vs-e", "cwd": self.wt, "result": ""},
                                {"agent": "lead", "cwd": self.lead, "result": ""}])
        with self.assertRaisesRegex(result_gate.ResultError, "漏了已回報結果"):
            result_gate.inventory(d, t)


class ShellsLeftOpen(unittest.TestCase):
    """An agent that reported done but left a shell open (a dev server, a watch) still reads as working, so the stall
    alarms keep quiet, but it no longer keeps the card from review or pulls a reviewed card back."""

    setUp, listed, live = AgentsSeeBackgroundWork.setUp, AgentsSeeBackgroundWork.listed, AgentsSeeBackgroundWork.live

    def test_the_kind_of_background_work(self):
        for name, want in (("shell", "shells"), ("shell+monitor", "work"), ("subagents", "work"), ("colored", "work")):
            with self.subTest(name), patch.object(board, "sh", side_effect=herdr_screen(SCREENS[name], [])):
                self.assertEqual(board.pane_background("w1:p1"), want)

    def ready(self, screen, reports=("done", "pr-open")):
        """Both agents left shells after their last report on K1 (dev-a: reports[0], dev-c: reports[1])."""
        self.listed(("dev-a", "claude", "done"), ("dev-c", "claude", "done"))
        live, _ = self.live(screen)
        self.data["_live"] = live
        self.data.setdefault("_seen", {})["stall_reports"] = {
            "K1": {n: {"kind": k} for n, k in zip(("dev-a", "dev-c"), reports) if k}}
        return live

    def test_shells_after_done_or_pr_open_do_not_block_review(self):
        live = self.ready(SCREENS["shell"])
        self.assertEqual(live["dev-a"]["st"], "working")
        self.assertTrue(live["dev-a"]["shells_only"])
        self.assertEqual(board.rev_blockers(self.data, self.data["tasks"][0], pr_checks=False), [])

    def test_shells_without_a_done_report_still_block_review(self):
        # The review's case: an agent that never said done, or last said stage/question, may be running its work in
        # that shell (a build, a long test).
        for reports, blocked in (((None, "done"), ["dev-a 還在跑"]), (("stage", "pr-open"), ["dev-a 還在跑"]),
                                 (("question", "waiting"), ["dev-a 還在跑", "dev-c 還在跑"])):
            with self.subTest(reports=reports):
                self.ready(SCREENS["shell"], reports)
                self.assertEqual(board.rev_blockers(self.data, self.data["tasks"][0], pr_checks=False), blocked)

    def test_a_background_build_after_done_still_blocks_review(self):
        # The re-review's case: done, then orch gives more work; the agent starts a build in a background shell and
        # the turn ends on it (the hook tags -bg and writes no event), so the last report is still the old done.
        self.ready(SCREENS["shell"], ("done", "done"))
        self.data["_live"]["dev-a"]["bg"] = True
        self.assertEqual(board.rev_blockers(self.data, self.data["tasks"][0], pr_checks=False), ["dev-a 還在跑"])

    def test_a_reviewed_card_falls_back_when_shells_are_not_after_done(self):
        self.ready(SCREENS["shell"], ("stage", None))
        t = self.data["tasks"][0]
        t["s"] = "rev"
        self.assertEqual(board.card_status(self.data, t)[0], "在跑")

    def test_monitors_and_subagents_still_block_review(self):
        for name in ("shell+monitor", "subagents"):
            with self.subTest(name):
                self.ready(SCREENS[name])
                self.assertEqual(board.rev_blockers(self.data, self.data["tasks"][0], pr_checks=False),
                                 ["dev-a 還在跑", "dev-c 還在跑"])

    def test_a_reviewed_card_stays_in_review_and_waits_on_the_user(self):
        self.ready(SCREENS["shell"])
        t = self.data["tasks"][0]
        t["s"] = "rev"
        self.data.setdefault("_seen", {})
        wake = []
        for _ in range(3):
            board.rev_agent_sync(self.data, wake)
        self.assertEqual((t["s"], wake), ("rev", []))
        self.assertNotEqual(board.card_status(self.data, t)[0], "在跑")

    def test_a_card_in_progress_still_reads_as_running(self):
        self.ready(SCREENS["shell"])
        self.assertEqual(board.card_status(self.data, self.data["tasks"][0])[0], "在跑")


if __name__ == "__main__":
    unittest.main(verbosity=2)
