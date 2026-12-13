"""Cleanup v2 (docs/cleanup-v2.md): what is in use is never cleaned, what nobody uses is, after saving what it holds.

One test per case seen on 11-15, plus orch's additions. ps, lsof and tmux are stubs first on PATH that print a fixture;
herdr is the ORCH_FAKE_* fixtures and a fake TerminalPort. Real git runs only in disposable repos, so nothing here can
close a real pane or remove a real worktree.
"""

import json
import os
import re
from pathlib import Path
import subprocess
import tarfile
import time
import unittest
from unittest.mock import patch

from test_release_workers import Fixture, git, board, cleanup_merged, release_workers  # noqa: F401
import in_use


class FakeTerminal:
    """close_pane drops the pane from the ORCH_FAKE_AGENTS fixture, the way herdr would; read shows an idle prompt."""

    def __init__(self, agents_file, screen_ok=True):
        self.agents_file, self.closed, self.screen_ok = Path(agents_file), [], screen_ok

    def close_pane(self, pane, **kw):
        self.closed.append(pane)
        data = json.loads(self.agents_file.read_text())
        data["result"]["agents"] = [a for a in data["result"]["agents"] if a.get("pane_id") != pane]
        self.agents_file.write_text(json.dumps(data))
        return subprocess.CompletedProcess(["close"], 0, "", "")

    def read(self, pane, source=None, **kw):
        return subprocess.CompletedProcess(["read"], 0 if self.screen_ok else 1, "❯ \n", "")

    def close_workspace(self, ws, **kw):
        raise AssertionError("an idle pane never closes its whole workspace")


class V2(Fixture):
    def setUp(self):
        super().setUp()
        self.fake_procs()

    def fake_procs(self, ps=(), lsof=(), tmux=None):
        """ps rows (pid, ppid, etime, command); lsof rows (pid, comm, fd, name); tmux rows (session, pane_pid, path)."""
        stubs = self.base / "proc-stubs"
        stubs.mkdir(exist_ok=True)
        (stubs / "ps.txt").write_text("".join(f"{p} {pp} {e} {c}\n" for p, pp, e, c in ps))
        lines = []
        for pid, comm, fd, name in lsof:
            lines += [f"p{pid}", f"c{comm}", f"f{fd}", f"n{name}"]
        (stubs / "lsof.txt").write_text("\n".join(lines) + ("\n" if lines else ""))
        (stubs / "tmux.txt").write_text("".join(f"{s}\t{p}\t{path}\n" for s, p, path in tmux or ()))
        for name in ("ps", "lsof"):
            (stubs / name).write_text(f"#!/bin/sh\ncat '{stubs}/{name}.txt'\n")
        (stubs / "tmux").write_text("#!/bin/sh\nexit 1\n" if tmux is None else f"#!/bin/sh\ncat '{stubs}/tmux.txt'\n")
        for name in ("ps", "lsof", "tmux"):
            (stubs / name).chmod(0o755)
        if not getattr(self, "_path_patched", False):
            env = patch.dict(os.environ, {"PATH": f"{stubs}:{os.environ['PATH']}"})
            env.start()
            self.addCleanup(env.stop)
            self._path_patched = True

    def aged(self, path, hours):
        when = time.time() - hours * 3600
        gitdir = git("rev-parse", "--absolute-git-dir", cwd=path)
        for name in ("logs/HEAD", "HEAD"):
            if os.path.exists(os.path.join(gitdir, name)):
                os.utime(os.path.join(gitdir, name), (when, when))

    def detached(self, where, commits=0):
        git("worktree", "add", "-q", "--detach", str(where), "HEAD", cwd=self.main)
        for i in range(commits):
            (where / f"c{i}.txt").write_text(str(i))
            git("add", ".", cwd=where)
            git("commit", "-qm", f"c{i}", cwd=where)
        return str(where)

    def orphan_lines(self):
        d = self.loaded()
        return release_workers.orphans(d, board.herdr_agents(), board.board_repos(d), time.time(), board.short,
                                       release_workers.last_events(str(self.events)), cleanable=board.board_repos(d))

    def plan(self):
        rc, text = board.cleanup(self.loaded(), board=self.board_path, stray=True)
        self.assertEqual(rc, 0, text)
        return text

    def run_plan(self, text):
        token = text.rsplit("--yes ", 1)[1].strip()
        rc, out = board.cleanup(self.loaded(), yes=token, board=self.board_path, stray=True)
        return rc, out

    def archives(self, name):
        return sorted((cleanup_merged.archive_dir() / self.main.name).glob(f"stray-{name}-*"))

    # ---------- 1. idle panes, named or not ----------

    def panes(self, rows, idle_hours, screen_ok=True):
        """rows: herdr agent rows; idle_hours: {pane: hours idle so far}, as tick would have recorded."""
        self.fake_agents.write_text(json.dumps({"result": {"agents": rows}}))
        with board.Board(self.board_path) as d:
            d["_seen"]["idle_panes"] = {p: {"since": time.time() - h * 3600, "seq": 5} for p, h in idle_hours.items()}
        term = FakeTerminal(self.fake_agents, screen_ok)
        with patch.object(board, "TERMINAL", term):
            board.idle_pane_step(self.board_path)
        return term.closed

    def test_1_unnamed_helper_and_named_done_agent_are_closed_and_nothing_else(self):
        wt = self.worktree(self.main, "example-pm-worktree")
        self.write_board([self.card(12, s="prog", path=wt, agent="pm-k12-example"),
                          self.card(13, s="rev", path="", agent="pm-k13-example")])
        self.event("k13-helper-a", "done", 3 * 3600)
        rows = [{"name": "k13-helper-a", "pane_id": "w8:p1", "workspace_id": "w8", "agent_status": "done",
                 "cwd": str(self.main), "agent": "claude", "state_change_seq": 5}]
        # A named agent done for 3 hours on a card in In Review, not listed on the card: its name gives the card.
        self.assertEqual(self.panes(rows, {"w8:p1": 3}), ["w8:p1"])
        self.assertIn("關閒置 pane k13-helper-a", "\n".join(x[1] for x in self.loaded()["log"]))
        # A helper without a name, in a PM's worktree: 3 hours idle is not enough while its card is open, 13 hours is.
        helper = {"pane_id": "w9:p2", "workspace_id": "w9", "agent_status": "idle", "cwd": wt, "agent": "claude",
                  "state_change_seq": 5}
        self.assertEqual(self.panes([helper], {"w9:p2": 3}), [])
        self.assertEqual(self.panes([helper], {"w9:p2": 13}), ["w9:p2"])

    def test_1_same_workspace_pm_still_running_only_the_helper_closes(self):
        wt = self.worktree(self.main, "example-pm-worktree")
        self.write_board([self.card(12, s="prog", path=wt, agent="pm-k12-example")])
        pm = {"name": "pm-k12-example", "pane_id": "w5:p1", "workspace_id": "w5", "agent_status": "working",
              "cwd": wt, "agent": "claude", "state_change_seq": 9}
        helper = {"pane_id": "w5:p2", "workspace_id": "w5", "agent_status": "idle", "cwd": str(self.main),
                  "agent": "claude", "state_change_seq": 5}
        closed = self.panes([pm, helper], {"w5:p2": 13})
        self.assertEqual(closed, ["w5:p2"])  # owned through the PM's workspace even though it sits in the main checkout
        left = json.loads(self.fake_agents.read_text())["result"]["agents"]
        self.assertEqual([a["pane_id"] for a in left], ["w5:p1"])

    def test_1_never_closed_orch_owes_an_answer_or_no_owner_in_main_checkout_or_orch_pane(self):
        self.write_board([self.card(14, s="prog", path="", agent="dev-k14-example")], orch_pane="w1:p1")
        self.event("dev-k14-example", "question", 20 * 3600)
        rows = [{"name": "dev-k14-example", "pane_id": "w7:p1", "workspace_id": "w7", "agent_status": "idle",
                 "cwd": str(self.main), "agent": "claude", "state_change_seq": 5},
                {"pane_id": "w1:p1", "workspace_id": "w1", "agent_status": "idle", "cwd": str(self.main),
                 "agent": "claude", "state_change_seq": 5},
                {"pane_id": "w1:p3", "workspace_id": "w1", "agent_status": "idle", "cwd": str(self.main),
                 "agent": "claude", "state_change_seq": 5}]
        self.assertEqual(self.panes(rows, {"w7:p1": 20, "w1:p1": 20, "w1:p3": 20}), [])
        check = "\n".join(board.check(self.loaded(), None, None))
        self.assertIn("閒置 pane w1:p3", check)  # the user's own pane looks the same: only bp cleanup closes it
        self.assertIn("bp cleanup", check)
        self.assertNotIn("dev-k14-example", check)
        self.assertNotIn("w1:p1（", check)

    def test_1_panes_of_another_repo_are_never_listed_or_closed(self):
        other = self.repo("other-board-repo")
        theirs = self.worktree(other, "their-worktree")
        self.write_board([self.card(12, s="done", path="", agent="pm-k12-example")])
        rows = [{"pane_id": "w3:p1", "workspace_id": "w3", "agent_status": "idle", "cwd": theirs, "agent": "claude",
                 "state_change_seq": 5},
                {"name": "k12-their-helper", "pane_id": "w3:p2", "workspace_id": "w3", "agent_status": "idle",
                 "cwd": theirs, "agent": "claude", "state_change_seq": 5},
                {"pane_id": "w4:p1", "workspace_id": "w4", "agent_status": "idle", "cwd": str(other), "agent": "claude",
                 "state_change_seq": 5}]
        self.assertEqual(self.panes(rows, {"w3:p1": 30, "w3:p2": 30, "w4:p1": 30}), [])
        self.assertNotIn("閒置 pane", "\n".join(board.check(self.loaded(), None, None)))
        self.assertNotIn("閒置 pane", self.plan())
        mine = self.worktree(self.main, "mine")  # the same kind of pane in this board's repo is listed and closed
        rows.append({"pane_id": "w6:p1", "workspace_id": "w6", "agent_status": "idle", "cwd": mine, "agent": "claude",
                     "state_change_seq": 5})
        self.assertEqual(self.panes(rows, {"w3:p1": 30, "w3:p2": 30, "w4:p1": 30, "w6:p1": 3}), ["w6:p1"])

    def test_1_unreadable_screen_keeps_the_pane(self):
        wt = self.worktree(self.main, "example-pm-worktree")
        self.write_board([self.card(12, s="done", path=wt, agent="pm-k12-example")])
        helper = {"pane_id": "w9:p2", "workspace_id": "w9", "agent_status": "idle", "cwd": wt, "agent": "codex",
                  "state_change_seq": 5}
        self.assertEqual(self.panes([helper], {"w9:p2": 3}, screen_ok=False), [])
        self.assertIn("讀不到 pane 畫面", "\n".join(board.check(self.loaded(), None, None)))

    def test_1_pane_that_worked_after_the_dry_run_is_not_closed(self):
        wt = self.worktree(self.main, "example-pm-worktree")
        self.write_board([self.card(12, s="done", path=wt, agent="pm-k12-example")])
        helper = {"pane_id": "w9:p2", "workspace_id": "w9", "agent_status": "idle", "cwd": wt, "agent": "claude",
                  "state_change_seq": 5}
        self.write_board(self.loaded()["tasks"], auto_cleanup="safe")
        self.panes([helper], {"w9:p2": 3})  # safe: tick only lists it
        text = self.plan()
        [planned] = board.pane_plan(self.loaded())
        self.fake_agents.write_text(json.dumps({"result": {"agents": [dict(helper, state_change_seq=6)]}}))
        term = FakeTerminal(self.fake_agents)
        with patch.object(board, "TERMINAL", term):
            rc, out = self.run_plan(text)  # the token holds each pane's seq: a pane that worked since voids it
            self.assertEqual(rc, 1)
            self.assertIn("計畫與 dry-run 不同", out)
            ok, why = board.close_idle_pane(planned)  # and the close itself looks again
        self.assertFalse(ok)
        self.assertIn("又動過", why)
        self.assertEqual(term.closed, [])

    def test_1_idle_clock_restarts_when_the_pane_works_again(self):
        idle = release_workers.track_idle({}, [{"pane_id": "a", "agent_status": "idle", "state_change_seq": 1}], 100)
        same = release_workers.track_idle(idle, [{"pane_id": "a", "agent_status": "done", "state_change_seq": 1}], 900)
        moved = release_workers.track_idle(same, [{"pane_id": "a", "agent_status": "idle", "state_change_seq": 2}], 950)
        busy = release_workers.track_idle(moved, [{"pane_id": "a", "agent_status": "working", "state_change_seq": 3}], 990)
        self.assertEqual((same["a"]["since"], moved["a"]["since"], busy), (100, 950, {}))

    # ---------- 2. a worktree used only through a process's arguments ----------

    def test_2_path_only_in_process_arguments_is_in_use_not_an_orphan(self):
        path = self.detached(self.main / ".worktrees" / "example-worktree")
        self.aged(path, 96)
        self.write_board([])
        self.assertEqual(len(self.orphan_lines()), 1)  # without the process it would be an orphan
        self.fake_procs(
            ps=[(4240, 1, "2-00:00:00", "-zsh"),
                (4242, 4240, "2-00:00:00", "/bin/bash .orch/scripts/example-queue.sh --tool-root .worktrees/example-worktree")],
            lsof=[(4240, "zsh", "cwd", str(self.main)), (4242, "bash", "cwd", str(self.main))],
            tmux=[("example-session", 4240, str(self.main))])
        self.assertEqual(self.orphan_lines(), [])
        text = self.plan()
        self.assertIn("參數提到它", text)
        self.assertIn("tmux example-session", text)
        self.assertNotIn("--yes", text)
        self.assertTrue(os.path.exists(path))

    def test_2_argument_forms_cwd_open_file_and_tmux_pane(self):
        wt = str(self.base / "wt")
        snap = in_use.Snapshot({
            1: {"ppid": 0, "age_s": 9, "comm": "node", "cwd": "/x", "files": [], "args": f"node --root={wt}/sub"},
            2: {"ppid": 0, "age_s": 9, "comm": "vim", "cwd": "/x", "files": [f"{wt}/a.txt"], "args": "vim"},
            3: {"ppid": 0, "age_s": 9, "comm": "zsh", "cwd": wt, "files": [], "args": "zsh"},
            4: {"ppid": 0, "age_s": 9, "comm": "node", "cwd": "/x", "files": [], "args": f"node {wt}-other"}},
            [("s", 99, wt)])
        self.assertEqual(sorted(snap.hits(wt).items()), [(1, "參數提到它"), (2, "開著裡面的檔案"), (3, "cwd 在裡面")])
        self.assertIn("tmux s 的 pane 在裡面", snap.users(wt))

    def test_2_unreadable_process_table_is_unknown_not_nobody(self):
        stubs = self.base / "proc-stubs"
        (stubs / "lsof").write_text("#!/bin/sh\nexit 1\n")
        path = self.detached(self.main / ".worktrees" / "old")
        self.aged(path, 96)
        self.write_board([])
        self.assertIn("這輪沒掃", self.orphan_lines()[0])
        rc, text = board.cleanup(self.loaded(), board=self.board_path, stray=True)
        self.assertIn("lsof", text)
        self.assertNotIn("--yes", text)

    # ---------- 3. locked / detached: saved first, then removed, and restorable ----------

    def env_ignored(self):
        (self.main / ".gitignore").write_text(".orch/\nexperiments/\ndata/\n.env*\n")
        git("commit", "-qam", "ignore env", cwd=self.main)
        git("push", "-q", "origin", "main", cwd=self.main)
        (self.main / "apps/web").mkdir(parents=True)
        (self.main / "apps/web/.env.dev").write_text("A=1\n")

    def test_3_locked_detached_with_commits_and_outputs_is_saved_removed_and_restorable(self):
        self.env_ignored()
        path = self.detached(self.base / "example" / "locked-worktree", commits=2)
        sha = git("rev-parse", "HEAD", cwd=path)
        (Path(path) / "experiments/run").mkdir(parents=True)
        (Path(path) / "experiments/run/scores.json").write_text('{"score": 1}')
        (Path(path) / ".orch").mkdir()
        (Path(path) / ".orch/notes.md").write_text("筆記")
        (Path(path) / "apps/web").mkdir(parents=True)
        (Path(path) / "apps/web/.env.dev").write_text("A=1\n")  # launch's copy: same hash as the main checkout's
        git("worktree", "lock", "--reason", "baseline pid 99999", path, cwd=self.main)
        self.aged(path, 96)
        self.write_board([])
        text = self.plan()
        self.assertIn("2 個沒推的 commit 打 bundle", text)
        self.assertIn("locked 的 pid 已不在", text)
        rc, out = self.run_plan(text)
        self.assertEqual(rc, 0, out)
        self.assertFalse(os.path.exists(path))
        [saved] = self.archives(Path(path).name)
        with tarfile.open(saved / "outputs.tar.gz") as tar:
            self.assertEqual(sorted(tar.getnames()), [".orch/notes.md", "experiments/run/scores.json"])  # never .env*
        self.assertEqual(git("rev-list", "--count", "origin/main.." + sha, cwd=self.main), "2")
        # Restore by following RESTORE.md, after dropping the in-repo ref so only the bundle holds the commits.
        restore = (saved / "RESTORE.md").read_text()
        [ref] = set(re.findall(r"refs/orch-keep/[A-Za-z0-9_.-]+", restore))
        git("update-ref", "-d", ref, cwd=self.main)
        self.assertEqual(subprocess.run(["git", "cat-file", "-e", sha], cwd=self.main).returncode, 0)  # still in objects
        git("reflog", "expire", "--expire=now", "--all", cwd=self.main)
        git("gc", "-q", "--prune=now", cwd=self.main)
        self.assertNotEqual(subprocess.run(["git", "cat-file", "-e", sha], cwd=self.main, capture_output=True).returncode,
                            0)  # only the bundle has the commits now
        block = restore.split("```sh\n", 1)[1].split("```", 1)[0]
        r = subprocess.run(["sh", "-e", "-c", block], capture_output=True, text=True, check=False)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(git("rev-parse", "HEAD", cwd=path), sha)
        self.assertEqual((Path(path) / "experiments/run/scores.json").read_text(), '{"score": 1}')
        self.assertEqual((Path(path) / ".orch/notes.md").read_text(), "筆記")

    def test_3_live_lock_pid_different_env_and_uncommitted_change_each_keep_it(self):
        self.env_ignored()
        locked = self.detached(self.base / "a" / "locked")
        git("worktree", "lock", "--reason", "pid 4321", locked, cwd=self.main)
        env = self.detached(self.base / "a" / "env")
        (Path(env) / "apps/web").mkdir(parents=True)
        (Path(env) / "apps/web/.env.dev").write_text("A=2\n")
        dirty = self.detached(self.base / "a" / "dirty")
        (Path(dirty) / "new.txt").write_text("x")
        for p in (locked, env, dirty):
            self.aged(p, 96)
        self.fake_procs(ps=[(4321, 1, "3-00:00:00", "node example-tool")])
        self.write_board([])
        text = self.plan()
        self.assertNotIn("--yes", text)
        self.assertIn("git lock 記的程序 4321 還活著", text)
        self.assertIn("apps/web/.env.dev 和主 checkout 不同", text)
        self.assertIn("未提交", text)
        self.assertNotIn("A=2", text)
        self.assertTrue(all(os.path.exists(p) for p in (locked, env, dirty)))

    def test_3_env_copy_rule_also_applies_to_releasing_a_finished_worker(self):
        self.env_ignored()
        same, other = self.worktree(self.main, "same-env"), self.worktree(self.main, "other-env")
        for path, text in ((same, "A=1\n"), (other, "A=2\n")):
            (Path(path) / "apps/web").mkdir(parents=True)
            (Path(path) / "apps/web/.env.dev").write_text(text)
        self.write_board([self.card(1, path=same), self.card(2, path=other, agent="dev-b")])
        self.event("dev-a", "done", 3 * 3600)
        self.event("dev-b", "done", 3 * 3600)
        board.release_step(self.board_path)
        board.release_step(self.board_path)
        self.assertFalse(os.path.exists(same))  # launch's copy: nothing to save
        self.assertTrue(os.path.exists(other))
        self.assertIn(".env.dev 和主 checkout 不同", self.why(other))
        self.assertNotIn("A=2", json.dumps(self.loaded(), ensure_ascii=False))

    def test_3_nested_checkout_in_an_ignored_folder_keeps_the_worktree(self):
        path = self.detached(self.base / "example" / "nested")
        clone = Path(path) / "experiments/baseline"
        clone.mkdir(parents=True)
        git("init", "-q", cwd=clone)
        (clone / "local.txt").write_text("only here")
        self.aged(path, 96)
        self.write_board([])
        text = self.plan()
        self.assertIn("巢狀 git checkout", text)
        self.assertNotIn("--yes", text)
        self.assertTrue((clone / "local.txt").exists())

    def test_3_lock_without_a_reason_is_still_a_lock(self):
        path = self.worktree(self.main, "locked-merged", commits=1, push=True)
        sha = git("rev-parse", "HEAD", cwd=path)
        self.fake_gh.write_text(json.dumps([{"number": 3, "state": "MERGED", "headRefName": "feat/locked-merged",
                                             "headRefOid": sha, "mergedAt": "2026-11-01T00:00:00Z"}]))
        git("worktree", "lock", path, cwd=self.main)
        self.aged(path, 96)
        self.write_board([])
        rc, text = board.cleanup(self.loaded(), board=self.board_path)  # the cleanup after Done: never a locked one
        self.assertIn("locked／detached，保留待查", text)
        self.assertNotIn("--yes", text)
        text = self.plan()
        self.assertIn("locked 的 pid 已不在", text)
        rc, out = self.run_plan(text)
        self.assertEqual(rc, 0, out)
        self.assertFalse(os.path.exists(path))  # unlocked first, so git removed it
        self.assertIn("feat/locked-merged", git("branch", "--list", cwd=self.main))

    # ---------- 4. a worktree opened in a scratchpad, with no card and no pane ----------

    def test_4_scratchpad_worktree_without_card_is_found_and_removed_branch_kept(self):
        scratch = self.base / "tmp-user" / "project" / "session" / "scratchpad" / "wt"
        git("worktree", "add", "-q", "-b", "scratch/try", str(scratch), cwd=self.main)
        recent = self.base / "tmp-user" / "project" / "session" / "scratchpad" / "fresh"
        git("worktree", "add", "-q", "-b", "scratch/fresh", str(recent), cwd=self.main)
        self.aged(str(scratch), 30)  # a day and more in a temp folder
        self.aged(str(recent), 2)
        self.write_board([])
        lines = self.orphan_lines()
        self.assertEqual(len(lines), 1)
        self.assertIn("bp cleanup", lines[0])
        text = self.plan()
        self.assertIn("沒有卡、pane 或程序在用", text)
        self.assertIn("最近 24 小時內還有動靜", text)
        rc, out = self.run_plan(text)
        self.assertEqual(rc, 0, out)
        self.assertFalse(scratch.exists())
        self.assertTrue(recent.exists())
        self.assertIn("scratch/try", git("branch", "--list", cwd=self.main))

    def test_4_stray_is_only_for_bp_cleanup_not_the_automatic_cleanup_after_done(self):
        scratch = self.base / "tmpx" / "wt"
        self.detached(scratch)
        self.aged(str(scratch), 96)
        self.write_board([])
        rc, text = board.cleanup(self.loaded(), board=self.board_path)
        self.assertNotIn("--yes", text)
        self.assertIn("locked／detached，保留待查", text)

    # ---------- 5. the bench runner's temp checkout is in use while its runner lives ----------

    def test_5_runner_marker_with_live_pid_keeps_the_temp_checkout(self):
        checkout = self.base / "T" / "runner-Xy12Ab" / "checkout"
        self.detached(checkout)
        self.aged(str(checkout), 48)
        runs = self.main / ".orch/runs"
        (runs / ".running").mkdir(parents=True)
        (runs / ".running/job.json").write_text(json.dumps({"state": "running", "pid": 7001}))
        (runs / ".lock").write_text("7001")
        runner = [(7001, 1, "02:00:00", "node runner/run.mjs --repo .")]
        self.fake_procs(ps=runner, lsof=[(7001, "node", "cwd", str(self.main))])
        self.write_board([])
        self.assertEqual(self.orphan_lines(), [])
        text = self.plan()
        self.assertIn("runner 標記", text)
        self.assertNotIn("--yes", text)
        self.fake_procs()  # the runner is gone: its leftover checkout is a stray like any other
        self.assertIn("--yes", self.plan())


if __name__ == "__main__":
    unittest.main()
