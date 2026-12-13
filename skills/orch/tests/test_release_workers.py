"""Every repo on the board is cleaned, finished workers give back their pane and worktree, idle worktrees get a reminder.

Real git in disposable repos; herdr and gh are always the ORCH_FAKE_* fixtures, so nothing here can close a real pane or
touch the live board. ORCH_EVENTS, ORCH_AGENT and ORCH_CARD never come from the pane running the tests.
"""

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
sys.path.insert(0, str(SCRIPTS))
sys.dont_write_bytecode = True
import board  # noqa: E402
import cleanup_merged  # noqa: E402
import release_workers  # noqa: E402
import result_gate  # noqa: E402


def git(*args, cwd):
    r = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=False,
                       env=dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t"))
    if r.returncode:
        raise AssertionError(f"git {args}: {r.stderr}")
    return r.stdout.strip()


class Fixture(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="orch-")
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.events = self.base / "events.jsonl"
        self.events.write_text("")
        self.herdr = self.base / "herdr"
        self.herdr.mkdir()
        self.fake_agents = self.base / "fake-agents.json"
        self.fake_gh = self.base / "gh.json"
        self.fake_gh.write_text("[]")
        self.board_path = str(self.base / "board.json")
        env = patch.dict(os.environ, {
            "ORCH_STATE_DIR": str(self.base / "state"),
            "ORCH_BOARD": self.board_path,
            "ORCH_EVENTS": str(self.events),
            "ORCH_AGENT": "",
            "ORCH_CARD": "",
            "ORCH_FAKE_HERDR": str(self.herdr),
            "ORCH_FAKE_AGENTS": str(self.fake_agents),
            "ORCH_FAKE_GH_ALL": str(self.fake_gh),
        })
        env.start()
        self.addCleanup(env.stop)
        board._CHECKOUT_CACHE.clear()
        self.main = self.repo("main-repo", remote=True)
        self.set_live([], [])
        self.write_board([])

    def repo(self, name, remote=False):
        path = self.base / name
        path.mkdir()
        git("init", "-q", "-b", "main", cwd=path)
        (path / ".gitignore").write_text(".orch/\nexperiments/\ndata/\n")
        git("add", ".", cwd=path)
        git("commit", "-qm", "init", cwd=path)
        if remote:
            bare = self.base / f"{name}.git"
            git("init", "-q", "--bare", "-b", "main", str(bare), cwd=self.base)
            git("remote", "add", "origin", str(bare), cwd=path)
            git("push", "-q", "origin", "main", cwd=path)
            git("fetch", "-q", "origin", cwd=path)
        return path

    def worktree(self, repo, name, commits=0, push=False):
        path = repo / ".worktrees" / name
        git("worktree", "add", "-q", "-b", f"feat/{name}", str(path), cwd=repo)
        for i in range(commits):
            (path / f"f{i}.txt").write_text(str(i))
            git("add", ".", cwd=path)
            git("commit", "-qm", f"c{i}", cwd=path)
        if push:
            git("push", "-q", "origin", f"feat/{name}", cwd=path)
        return str(path)

    def set_live(self, agents, workspaces):
        (self.herdr / "agents.json").write_text(json.dumps({"agents": agents}))
        (self.herdr / "workspaces.json").write_text(json.dumps({"workspaces": workspaces}))
        self.fake_agents.write_text(json.dumps({"result": {"agents": agents}}))

    def pane(self, name, path, status="idle", ws="w9"):
        self.set_live([{"name": name, "agent_status": status, "cwd": path, "pane_id": ws + ":p1", "workspace_id": ws}],
                      [{"workspace_id": ws, "pane_count": 1, "tab_count": 1, "worktree": {"checkout_path": path}}])

    def write_board(self, tasks, **cfg):
        data = board.normalize({"v": 4, "repo": "fixture", "tasks": tasks, "cfg": dict(
            {"repo_dir": str(self.main), "events": str(self.events), "auto_cleanup": "full"}, **cfg)})
        Path(self.board_path).write_text(json.dumps(data))

    def card(self, k=1, s="backlog", path="", agent="dev-a", **extra):
        return dict({"k": k, "s": s, "t": f"卡 {k}", "who": "claude-main", "a": agent, "cwd": path,
                     "result_sources": [{"agent": agent, "cwd": path, "result": ""}]}, **extra)

    def event(self, agent, kind, age_s):
        when = time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime(time.time() - age_s))
        with self.events.open("a") as f:
            f.write(json.dumps({"ts": when, "agent": agent, "kind": kind}) + "\n")

    def loaded(self):
        return board.load(self.board_path)

    def closed(self):
        log = self.herdr / "closed.log"
        return log.read_text().split() if log.exists() else []

    def why(self, path):
        return self.loaded()["_seen"].get("release", {}).get(path, {}).get("why", "")


class ReleaseFinishedWorker(Fixture):
    def released(self, path, agent="dev-a"):
        self.event(agent, "done", 3 * 3600)
        self.pane(agent, path)
        board.release_step(self.board_path)
        return not os.path.exists(path)

    def test_card_back_in_backlog_gives_back_pane_and_worktree_with_results_saved(self):
        path = self.worktree(self.main, "research")
        report = Path(path) / ".orch/results/report.md"
        report.parent.mkdir(parents=True)
        report.write_text("結論")
        self.write_board([self.card(path=path, res_path=str(report))])
        self.assertTrue(self.released(path))
        self.assertEqual(self.closed(), ["w9"])
        t = self.loaded()["tasks"][0]
        archive = Path(t["worker_saved"][path]).parent
        self.assertEqual((archive / ".orch/results/report.md").read_text(), "結論")
        self.assertEqual(Path(t["res_path"]).read_text(), "結論")
        self.assertNotIn("feat/research", git("branch", "--list", cwd=self.main))  # nothing beyond main: branch goes too

    def test_pushed_commits_release_the_worktree_and_keep_the_local_branch(self):
        path = self.worktree(self.main, "pushed", commits=2, push=True)
        self.write_board([self.card(s="prog", path=path)])
        self.assertTrue(self.released(path))
        self.assertIn("feat/pushed", git("branch", "--list", cwd=self.main))

    def test_unpushed_commits_stay_and_say_why(self):
        path = self.worktree(self.main, "local", commits=2)
        self.write_board([self.card(s="prog", path=path)])
        self.assertFalse(self.released(path))
        self.assertEqual(self.closed(), [])
        self.assertIn("2 個 commit 還沒推", self.why(path))
        problems = "\n".join(board.check(self.loaded(), None, None))
        self.assertIn("沒放掉", problems)
        self.assertIn("2 個 commit 還沒推", problems)

    def test_recent_done_waits_because_orch_may_send_more_work(self):
        path = self.worktree(self.main, "fresh")
        self.write_board([self.card(path=path)])
        self.event("dev-a", "done", 60)
        self.pane("dev-a", path)
        board.release_step(self.board_path)
        self.assertTrue(os.path.exists(path))
        self.assertEqual(self.closed(), [])

    def test_work_resumed_after_done_is_not_finished(self):
        path = self.worktree(self.main, "resumed")
        self.write_board([self.card(path=path)])
        self.event("dev-a", "done", 5 * 3600)
        self.event("dev-a", "stage", 4 * 3600)
        self.pane("dev-a", path)
        board.release_step(self.board_path)
        self.assertTrue(os.path.exists(path))

    def test_working_or_blocked_agent_is_never_touched(self):
        for status in ("working", "blocked"):
            path = self.worktree(self.main, f"busy-{status}")
            self.write_board([self.card(path=path)])
            self.event("dev-a", "done", 5 * 3600)
            self.pane("dev-a", path, status=status)
            board.release_step(self.board_path)
            self.assertTrue(os.path.exists(path), status)
            self.assertEqual(self.closed(), [], status)

    def test_uncommitted_work_stays(self):
        path = self.worktree(self.main, "dirty")
        (Path(path) / "new.txt").write_text("x")
        self.write_board([self.card(path=path)])
        self.assertFalse(self.released(path))
        self.assertIn("未提交", self.why(path))

    def test_open_pr_stays_and_is_not_nagged_in_check(self):
        path = self.worktree(self.main, "review", commits=1, push=True)
        sha = git("rev-parse", "HEAD", cwd=path)
        self.fake_gh.write_text(json.dumps([{"number": 7, "state": "OPEN", "headRefName": "feat/review", "headRefOid": sha, "mergedAt": None}]))
        self.write_board([self.card(s="prog", path=path)])
        self.assertFalse(self.released(path))
        self.assertIn("open PR", self.why(path))
        self.assertNotIn("沒放掉", "\n".join(board.check(self.loaded(), None, None)))

    def test_failed_save_cleans_nothing(self):
        path = self.worktree(self.main, "lost")
        self.write_board([self.card(path=path, res_path=str(self.base / "scratch/gone.md"))])
        self.assertFalse(self.released(path))
        self.assertEqual(self.closed(), [])
        self.assertIn("結果保存失敗", self.why(path))

    def test_ignored_output_outside_orch_stays(self):
        path = self.worktree(self.main, "raw")
        raw = Path(path) / "experiments/run"
        raw.mkdir(parents=True)
        (raw / "scores.json").write_text("{}")
        self.write_board([self.card(path=path)])
        self.assertFalse(self.released(path))
        self.assertIn("experiments", self.why(path))

    def test_rebuildable_ignored_files_do_not_block(self):
        path = self.worktree(self.main, "deps")
        (Path(path) / "data").mkdir()
        (Path(path) / "data/dev.sqlite").write_text("x")
        self.write_board([self.card(path=path)])
        self.assertTrue(self.released(path))

    def test_background_job_left_by_the_worker_stays(self):
        path = self.worktree(self.main, "job")
        self.write_board([self.card(path=path)])
        job = subprocess.Popen(["sleep", "60"], cwd=path)
        self.addCleanup(job.wait)
        self.addCleanup(job.kill)
        self.assertFalse(self.released(path))
        self.assertIn("背景程序", self.why(path))

    def test_second_pane_in_the_workspace_stays(self):
        path = self.worktree(self.main, "shared")
        self.write_board([self.card(path=path)])
        self.event("dev-a", "done", 3 * 3600)
        self.pane("dev-a", path)
        ws = json.loads((self.herdr / "workspaces.json").read_text())
        ws["workspaces"][0]["pane_count"] = 2
        (self.herdr / "workspaces.json").write_text(json.dumps(ws))
        board.release_step(self.board_path)
        self.assertTrue(os.path.exists(path))
        self.assertIn("別的 pane", self.why(path))

    def test_worktree_shared_with_an_unfinished_worker_stays(self):
        path = self.worktree(self.main, "pair")
        self.write_board([self.card(path=path, a="dev-a,dev-b")])
        self.event("dev-a", "done", 3 * 3600)
        self.event("dev-b", "started", 3 * 3600)
        self.set_live([{"name": n, "agent_status": "idle", "cwd": path, "pane_id": f"w9:p{n}", "workspace_id": "w9"} for n in ("dev-a", "dev-b")],
                      [{"workspace_id": "w9", "pane_count": 2, "tab_count": 1, "worktree": {"checkout_path": path}}])
        board.release_step(self.board_path)
        self.assertTrue(os.path.exists(path))

    def test_main_checkout_is_never_a_candidate(self):
        self.write_board([self.card(path=str(self.main))])
        self.event("dev-a", "done", 3 * 3600)
        self.pane("dev-a", str(self.main))
        board.release_step(self.board_path)
        self.assertTrue(self.main.exists())
        self.assertEqual(self.closed(), [])

    def test_auto_cleanup_off_does_nothing(self):
        path = self.worktree(self.main, "off")
        self.write_board([self.card(path=path)], auto_cleanup="off")
        self.assertFalse(self.released(path))

    def test_safe_mode_does_not_close_the_pane(self):
        path = self.worktree(self.main, "safe")
        self.write_board([self.card(path=path)], auto_cleanup="safe")
        self.assertFalse(self.released(path))
        self.assertEqual(self.closed(), [])
        self.assertIn("還開著", self.why(path))

    def test_one_worker_per_round_and_a_kept_one_waits_an_hour(self):
        kept = self.worktree(self.main, "a-kept", commits=1)
        other = self.worktree(self.main, "b-other")
        self.write_board([self.card(1, path=kept), self.card(2, path=other, agent="dev-b")])
        self.event("dev-a", "done", 3 * 3600)
        self.event("dev-b", "done", 3 * 3600)
        board.release_step(self.board_path)
        self.assertTrue(os.path.exists(other))  # this round went to the first one
        self.assertIn("還沒推", self.why(kept))
        board.release_step(self.board_path)
        self.assertFalse(os.path.exists(other))  # not stuck behind the one that must stay

    def test_card_can_reach_done_after_its_worker_gave_back_the_worktree(self):
        path = self.worktree(self.main, "later")
        report = Path(path) / ".orch/results/r.md"
        report.parent.mkdir(parents=True)
        report.write_text("r")
        self.write_board([self.card(s="prog", path=path, res_path=str(report), result_sources=[
            {"agent": "dev-a", "cwd": path, "result": ""}, {"agent": "dev-a", "cwd": path, "result": str(report)}])])
        self.assertTrue(self.released(path))
        plans = self.main / ".orch/result-plans"
        plans.mkdir(parents=True)
        (plans / "K1.json").write_text(json.dumps({"sources": []}))
        d = self.loaded()
        manifest = Path(result_gate.prepare_done(d, d["tasks"][0]))
        self.assertIn(path, json.loads(manifest.read_text())["released"])

    def test_results_changed_after_saving_block_the_gate(self):
        path = self.worktree(self.main, "changed")
        notes = Path(path) / ".orch"
        notes.mkdir()
        (notes / "a.md").write_text("1")
        self.write_board([self.card(path=path)])
        d = self.loaded()
        t = d["tasks"][0]
        t["worker_saved"] = {path: result_gate.save_worker(d, t, path)}
        result_gate.cleanup_gate(d, path)
        (notes / "a.md").write_text("2")
        with self.assertRaises(result_gate.ResultError):
            result_gate.cleanup_gate(d, path)

    def test_secret_named_files_are_not_copied_to_the_archive(self):
        path = self.worktree(self.main, "secret")
        notes = Path(path) / ".orch"
        notes.mkdir()
        (notes / "token.txt").write_text("s")
        (notes / "tool-env.sh").write_text("s")
        (notes / "ok.md").write_text("ok")
        self.write_board([self.card(path=path)])
        d = self.loaded()
        manifest = json.loads(Path(result_gate.save_worker(d, d["tasks"][0], path)).read_text())
        self.assertEqual(list(manifest["files"]), [".orch/ok.md"])

    def tick(self, *args):
        """The real CLI, with gh and herdr on PATH replaced by stubs that fail: only the ORCH_FAKE_* fixtures can answer."""
        stubs = self.base / "stubs"
        stubs.mkdir(exist_ok=True)
        for name in ("gh", "herdr"):
            (stubs / name).write_text("#!/bin/sh\nexit 1\n")
            (stubs / name).chmod(0o755)
        env = dict(os.environ, PATH=f"{stubs}:{os.environ['PATH']}")
        return subprocess.run([sys.executable, str(SCRIPTS / "board.py"), "-b", self.board_path, "--out", str(self.base / "o.html"),
                               "tick", *args], capture_output=True, text=True, env=env, timeout=120, check=False)

    def test_real_tick_releases_and_events_only_tick_does_not(self):
        path = self.worktree(self.main, "ticked")
        self.write_board([self.card(s="prog", path=path)])
        self.event("dev-a", "done", 3 * 3600)
        self.pane("dev-a", path)
        r = self.tick("--events-only")
        self.assertEqual(r.returncode, 0, r.stderr[-400:])
        self.assertTrue(os.path.exists(path))
        r = self.tick()
        self.assertEqual(r.returncode, 0, r.stderr[-400:])
        self.assertFalse(os.path.exists(path), r.stderr[-400:])
        self.assertEqual(self.closed(), ["w9"])
        self.assertTrue(any("放掉 dev-a" in row[1] for row in self.loaded()["log"]))


class BackgroundProcs(unittest.TestCase):
    def test_pane_shell_and_agent_are_not_background(self):
        self.assertEqual(cleanup_merged.background_procs([("zsh", 7000), ("2.1.319", 6998)]), [])

    def test_cursor_agent_runs_as_node_started_with_the_pane(self):
        self.assertEqual(cleanup_merged.background_procs([("zsh", 7000), ("node", 6997), ("node", 6994)]), [])

    def test_test_runner_started_later_is_background(self):
        self.assertEqual(cleanup_merged.background_procs([("zsh", 7000), ("2.1.319", 6998), ("zsh", 21), ("node", 20), ("Python", 1500)]),
                         ["Python", "node"])

    def test_no_pane_at_all_means_everything_counts(self):
        self.assertEqual(cleanup_merged.background_procs([("sleep", 3)]), ["sleep"])


class EveryRepo(Fixture):
    def test_board_repos_finds_other_repos_even_when_the_worktree_is_gone(self):
        other = self.repo("other")
        path = self.worktree(other, "x")
        git("worktree", "remove", path, cwd=other)
        self.write_board([self.card(s="done", path=path)])
        self.assertEqual(board.board_repos(self.loaded()), [str(self.main), str(other)])

    def done_card(self, path, k=1, agent="dev-a"):
        plans = self.main / ".orch/result-plans"
        plans.mkdir(parents=True, exist_ok=True)
        (plans / f"K{k}.json").write_text(json.dumps({"sources": [{"agent": agent, "worktree": path, "no_local_results": "只有程式"}]}))
        t = self.card(k, s="done", path=path, agent=agent)
        d = {"cfg": {"repo_dir": str(self.main)}, "tasks": [t]}
        t["saved_results"] = result_gate.prepare_done(d, t)
        return t

    def test_bp_cleanup_clears_a_repo_without_remote(self):
        other = self.repo("local-only")
        path = self.worktree(other, "worker")
        self.write_board([self.done_card(path)])
        rc, text = board.cleanup(self.loaded(), board=self.board_path)
        self.assertEqual(rc, 0, text)
        token = text.rsplit("--yes ", 1)[1].strip()
        self.assertTrue(os.path.exists(path))  # the dry run touched nothing
        rc, text = board.cleanup(self.loaded(), yes=token, board=self.board_path)
        self.assertEqual(rc, 0, text)
        self.assertFalse(os.path.exists(path))

    def test_repo_without_remote_never_asks_github(self):
        other = self.repo("no-remote")
        path = self.worktree(other, "worker")
        stubs = self.base / "stubs"
        stubs.mkdir()
        calls = self.base / "gh-calls"
        (stubs / "gh").write_text(f"#!/bin/sh\necho x >> {calls}\nexit 1\n")
        (stubs / "gh").chmod(0o755)
        self.write_board([self.done_card(path)])
        env = {k: v for k, v in os.environ.items() if k != "ORCH_FAKE_GH_ALL"}
        env["PATH"] = f"{stubs}:{env['PATH']}"
        r = subprocess.run(["bash", str(SCRIPTS / "cleanup-merged.sh"), "--repo", str(other), "--board", self.board_path,
                            "--scratch", path, "--json"], capture_output=True, text=True, env=env, check=False)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse(calls.exists())
        self.assertEqual([x["path"] for x in json.loads(r.stdout)["plan"]], [path])

    def test_one_token_covers_every_repo_and_a_wrong_one_cleans_nothing(self):
        one, two = self.repo("one"), self.repo("two")
        a, b = self.worktree(one, "a"), self.worktree(two, "b")
        self.write_board([self.done_card(a, 1), self.done_card(b, 2, "dev-b")])
        rc, text = board.cleanup(self.loaded(), board=self.board_path)
        self.assertEqual(rc, 0, text)
        self.assertEqual(text.count("確認執行"), 1)
        rc, _ = board.cleanup(self.loaded(), yes="000000000000", board=self.board_path)
        self.assertEqual(rc, 1)
        self.assertTrue(os.path.exists(a) and os.path.exists(b))
        rc, text2 = board.cleanup(self.loaded(), yes=text.rsplit("--yes ", 1)[1].strip(), board=self.board_path)
        self.assertEqual(rc, 0, text2)
        self.assertFalse(os.path.exists(a) or os.path.exists(b))

    def test_a_broken_repo_does_not_stop_the_others(self):
        good = self.repo("good")
        path = self.worktree(good, "g")
        broken = self.repo("broken")
        keep = self.worktree(broken, "b")
        self.write_board([self.done_card(path, 1), self.done_card(keep, 2, "dev-b")])
        real = board.cleanup_sh

        def flaky(*cmd):
            if str(broken) in cmd:
                return subprocess.CompletedProcess(cmd, 1, "未清理：gh 失敗\n", "")
            return real(*cmd)

        with patch.object(board, "cleanup_sh", flaky):
            rc, text = board.cleanup(self.loaded(), board=self.board_path)
            self.assertEqual(rc, 1)
            self.assertIn("gh 失敗", text)
            rc, _ = board.cleanup(self.loaded(), yes=text.rsplit("--yes ", 1)[1].strip(), board=self.board_path)
        self.assertFalse(os.path.exists(path))
        self.assertTrue(os.path.exists(keep))

    def test_done_card_in_another_repo_is_cleaned_through_that_repo(self):
        other = self.repo("relayish")
        path = self.worktree(other, "w")
        self.write_board([self.done_card(path)])
        self.pane("dev-a", path)
        text = board.clean_card_once(self.board_path, 1)
        self.assertIn("收掉", text)
        self.assertFalse(os.path.exists(path))
        self.assertEqual(self.closed(), ["w9"])

    def test_retry_closes_the_pane_only_under_full(self):
        other = self.repo("retry")
        path = self.worktree(other, "w")
        self.write_board([self.done_card(path)], auto_cleanup="safe")
        self.pane("dev-a", path)
        self.assertIn("還開著", board.clean_card_once(self.board_path, 1, retry=True))
        self.assertTrue(os.path.exists(path))
        self.write_board(self.loaded()["tasks"], auto_cleanup="full")
        board.clean_card_once(self.board_path, 1, retry=True)
        self.assertFalse(os.path.exists(path))

    def test_card_without_attached_pr_is_proven_by_the_merged_pr_of_its_branch(self):
        path = self.worktree(self.main, "pr", commits=2, push=True)
        sha = git("rev-parse", "HEAD", cwd=path)
        self.fake_gh.write_text(json.dumps([{"number": 3, "state": "MERGED", "headRefName": "feat/pr", "headRefOid": sha, "mergedAt": "2026-11-01T00:00:00Z"}]))
        self.write_board([self.done_card(path)])
        self.assertIn("收掉", board.clean_card_once(self.board_path, 1))
        self.assertFalse(os.path.exists(path))

    def test_scratch_with_commits_and_no_merged_pr_still_stays(self):
        path = self.worktree(self.main, "scratchy", commits=1, push=True)
        self.write_board([self.done_card(path)])
        self.assertIn("不在 main", board.clean_card_once(self.board_path, 1))
        self.assertTrue(os.path.exists(path))


class Orphans(Fixture):
    def aged(self, path, days=4):
        when = time.time() - days * 86400
        gitdir = git("rev-parse", "--absolute-git-dir", cwd=path)
        os.utime(os.path.join(gitdir, "logs/HEAD"), (when, when))

    def lines(self):
        d = self.loaded()
        events = release_workers.last_events(str(self.events))
        return release_workers.orphans(d, board.herdr_agents(), board.board_repos(d), time.time(), board.short, events)

    def test_idle_worktree_gets_a_reminder_with_the_remove_command(self):
        path = self.worktree(self.main, "old")
        self.aged(path)
        self.write_board([])
        rows = self.lines()
        self.assertEqual(len(rows), 1)
        self.assertIn("孤兒 worktree", rows[0])
        self.assertIn("worktree remove", rows[0])

    def test_results_in_orch_and_ignored_outputs_are_named_before_removing(self):
        path = self.worktree(self.main, "old")
        (Path(path) / ".orch").mkdir()
        (Path(path) / ".orch/result.md").write_text("x")
        (Path(path) / ".orch/status.md").write_text("x")
        (Path(path) / "experiments").mkdir()
        (Path(path) / "experiments/raw.json").write_text("{}")
        self.aged(path)
        self.write_board([])
        row = self.lines()[0]
        self.assertIn(".orch 裡 1 個檔", row)
        self.assertIn("experiments", row)
        self.assertNotIn("內容都在 main", row)

    def test_repo_with_a_herdr_window_but_no_card_is_reminded_and_never_cleaned(self):
        other = self.repo("no-card")
        path = self.worktree(other, "old")
        self.aged(path)
        self.write_board([])
        with patch.object(board, "herdr_repo_roots", lambda: [str(other)]):
            board.orphan_step(self.board_path)
        self.assertIn("孤兒 worktree", "\n".join(board.check(self.loaded(), None, None)))
        self.assertNotIn(str(other), board.board_repos(self.loaded()))
        self.assertTrue(os.path.exists(path))

    def test_unpushed_commits_suggest_a_bundle_first(self):
        path = self.worktree(self.main, "old", commits=2)
        self.aged(path)
        self.write_board([])
        self.assertIn("bundle create", self.lines()[0])

    def test_dirty_tree_suggests_saving_the_diff_first(self):
        path = self.worktree(self.main, "old")
        (Path(path) / "new.txt").write_text("x")
        self.aged(path)
        self.write_board([])
        self.assertIn("未提交", self.lines()[0])

    def test_recent_open_card_and_working_agent_are_not_orphans(self):
        recent = self.worktree(self.main, "recent")
        carded = self.worktree(self.main, "carded")
        busy = self.worktree(self.main, "busy")
        self.aged(carded)
        self.aged(busy)
        self.write_board([self.card(path=carded)])
        self.pane("dev-z", busy, status="working")
        self.assertEqual(self.lines(), [], recent)

    def test_done_card_with_an_idle_pane_is_reminded_with_the_pane_named(self):
        path = self.worktree(self.main, "stuck")
        self.aged(path)
        self.write_board([self.card(s="done", path=path)])
        self.pane("dev-a", path)
        self.assertIn("dev-a 閒著", self.lines()[0])

    def test_worker_that_stopped_without_done_on_an_open_card_is_reminded(self):
        path = self.worktree(self.main, "silent")
        self.aged(path)
        self.write_board([self.card(path=path)])
        self.event("dev-a", "stage", 5 * 86400)
        self.pane("dev-a", path)
        row = self.lines()[0]
        self.assertIn("K1 未完成", row)
        self.assertIn("沒回報 done", row)

    def test_finished_worker_on_an_open_card_is_left_to_the_release_step(self):
        path = self.worktree(self.main, "released")
        self.aged(path)
        self.write_board([self.card(path=path)])
        self.event("dev-a", "done", 5 * 86400)
        self.pane("dev-a", path)
        self.assertEqual(self.lines(), [])

    def test_reminder_reaches_bp_check_and_only_rescans_hourly(self):
        path = self.worktree(self.main, "old")
        self.aged(path)
        self.write_board([])
        board.orphan_step(self.board_path)
        self.assertIn("孤兒 worktree", "\n".join(board.check(self.loaded(), None, None)))
        git("worktree", "remove", path, cwd=self.main)
        board.orphan_step(self.board_path)
        self.assertIn("孤兒 worktree", "\n".join(board.check(self.loaded(), None, None)))  # same hour, same answer


if __name__ == "__main__":
    unittest.main()
