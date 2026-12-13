#!/usr/bin/env python3
"""Cleanup engine behind cleanup-merged.sh (same CLI). No daemon, no remote branch deletion, never --force.

A worktree/branch is removable only when every check passes; anything unknown is kept. Merged PR branches are matched
by SHA, ancestry, or (after a rebase) `git cherry` against the merged PR's fetched head with no extra patch. Each item
reports its result and time on stderr (stdout stays JSON/text), checks have per-item and per-command deadlines, and a
slow or failing item never stops the others. Destructive steps (close, remove, branch -D) are never interrupted by the
item deadline. Tests: ORCH_FAKE_GH_ALL=<gh pr list JSON>, ORCH_FAKE_HERDR=<dir with agents.json, workspaces.json>.
--release <worktree>: a worker that finished on a card still open. Its branch needs no merged PR, only every commit on a
remote or on main; a pushed branch keeps its local ref, so nothing here can lose a commit.
--stray: also a worktree no open card, pane or process uses, quiet ORPHAN_AFTER_S (a day in a temp folder), including
locked (its lock's pid gone), detached and scratchpad ones. Before removing it: unpushed commits go to a verified git
bundle (and refs/orch-keep/), ignored outputs and .orch/ to a tar.gz, with RESTORE.md beside them; an uncommitted change,
an ignored .env* unlike the main checkout's, a secret-looking name or more than ARCHIVE_MAX bytes keeps it. Its branch stays.
"In use" (process cwd, open file, arguments, tmux, runner lock, git lock pid) is in_use.py, shared with bp check.
"""

import argparse
import fcntl
import hashlib
import json
import os
import re
import shutil
import signal
from shlex import quote as q
import subprocess
import sys
import tarfile
import tempfile
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import in_use  # noqa: E402
import release_workers  # noqa: E402
import result_gate  # noqa: E402
if os.path.dirname(os.path.dirname(os.path.abspath(__file__))) not in sys.path:
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # skills/orch: ports and adapters
import adapters  # noqa: E402

TEXT_SUFFIXES = {".md", ".txt", ".log", ".json", ".jsonl", ".csv", ".tsv", ".diff", ".patch", ".yaml", ".yml",
                 ".html", ".sh", ".py", ".js", ".ts", ".toml"}
SECRET_NAME = result_gate.SECRET_NAME
# Shells and agents a pane runs in. The version-only name is how the Claude Code binary shows up in lsof.
PANE_COMM = re.compile(r"^-?(zsh|bash|sh|fish|login|claude|codex|agy|cursor-agent|pi|caffeinate|\d+\.\d+\.\d+)$")
PANE_START_S = 60
FAILURES = (OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired)
ARCHIVE_MAX = 200 * 1024 * 1024



def archive_dir():
    """Where removed worktrees' .orch notes go: settings.json archive_dir, default ~/.orch/archive/notes."""
    sys.dont_write_bytecode = True
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import orch_home
    return Path(orch_home.setting("archive_dir") or "~/.orch/archive/notes").expanduser()

class Keep(ValueError):
    pass


class ItemTimeout(TimeoutError):
    pass


def background_pids(rows):
    """Pids of what a pane's agent left running: not a shell or agent, started after the pane did; an unknown age counts.
    rows: (pid, comm, age_s)."""
    pane = [age for _, comm, age in rows if PANE_COMM.match(comm) and age is not None]
    started = max(pane) if pane else None
    return {pid for pid, comm, age in rows if not PANE_COMM.match(comm)
            and (started is None or age is None or age < started - PANE_START_S)}


def background_procs(rows):
    """Names of what a pane's agent left running. rows: (comm, age_s)."""
    keep = background_pids([(i, comm, age) for i, (comm, age) in enumerate(rows)])
    return sorted({rows[i][0] for i in keep})


def short(path):
    home = os.path.expanduser("~")
    return path.replace(home, "~", 1) if path.startswith(home) else path


class Cleaner:
    def __init__(self, args):
        self.a = args
        # The terminal and forge settings.json picks (adapters/); their commands run through self.run like the rest.
        self.terminal = adapters.load("terminal", run=lambda *cmd, **kw: self.run(*cmd, **kw))
        self.forge = adapters.load("forge", run=lambda *cmd, **kw: self.run(*cmd, **kw))
        self.deadline = None
        self.proofs = {}
        self.board = result_gate.cleanup_board(args.board)
        common = self.git("rev-parse", "--path-format=absolute", "--git-common-dir", cwd=args.repo, check=True).stdout.strip()
        self.main = str(Path(common).parent.resolve())
        self.protected = {"main", "master", "develop", self.git("symbolic-ref", "--quiet", "--short", "HEAD").stdout.strip()}
        # A card the user moved to Done with --keep: its branches stay even when they look merged.
        for t in self.board.get("tasks", []):
            if t.get("keep"):
                for record in (t.get("launch"), t.get("cleanup_on_done"), t.get("cleanup_pending")):
                    if isinstance(record, dict) and record.get("branch"):
                        self.protected.add(str(record["branch"]))
        remotes = self.git("remote", check=True).stdout.split()
        self.remote = "origin" if "origin" in remotes else (remotes[0] if remotes else None)
        self.base = next((b for b in ([f"{self.remote}/main"] if self.remote else []) + ["main", "master"]
                          if self.git("rev-parse", "--verify", "--quiet", b + "^{commit}").returncode == 0), None)
        if not self.base:
            raise Keep("找不到 main，不能判斷內容在不在主線")
        fake = os.environ.get("ORCH_FAKE_GH_ALL")
        if fake:
            self.prs = json.loads(Path(fake).read_text())
        else:
            self.prs = self.github_prs()
        self.by_head = {}
        for p in self.prs:
            self.by_head.setdefault(p["headRefName"], []).append(p)
        self.refresh_live()
        self.only = {os.path.realpath(p) for p in args.only}
        self.scratch = {os.path.realpath(p) for p in args.scratch}
        self.release = {os.path.realpath(p) for p in args.release}
        if args.owned_card:
            t = self.card(args.owned_card)
            receipt = t.get("cleanup_on_done") or {}
            if not isinstance(receipt, dict):
                raise Keep("cleanup-on-done 缺完整 launch receipt")
            path = receipt.get("cwd")
            if not path or not Path(path).is_absolute():
                raise Keep("沒有新 errand 的明示收尾 receipt")
            path = os.path.realpath(path)
            if self.only and self.only != {path}:
                raise Keep("owned-card 只能清此卡記錄的專屬路徑")
            self.only, self.scratch = {path}, self.scratch | {path}
        self.stray = bool(args.stray)
        self.snap_at = 0
        self.take_snapshot()

    def take_snapshot(self):
        """ps + lsof + tmux once; unreadable is unknown, and unknown keeps everything."""
        try:
            self.snap = in_use.Snapshot.take(lambda *cmd: self.run(*cmd))
        except in_use.Unknown as e:
            raise Keep(f"{e}，不能確認目錄使用者") from e
        self.snap_at = time.monotonic()

    def github_prs(self):
        if not self.remote:
            return []  # a local-only repo has no PRs; its branches are judged against main
        repo = self.forge.repo_view("nameWithOwner", jq=".nameWithOwner", check=True).stdout.strip()
        return json.loads(self.forge.pr_list(repo, "all", "1000", "number,state,headRefName,headRefOid,mergedAt",
                                             check=True).stdout)

    def in_use(self, path, ws, locked=None):
        """Raise Keep when anything uses path. With a herdr workspace the pane's own shell and agent are expected; what
        it started later still counts."""
        hits = self.snap.hits(path)
        skip = set()
        if ws:
            rows = [(pid, self.snap.procs[pid]["comm"], self.snap.procs[pid]["age_s"]) for pid in hits]
            left = background_pids(rows)
            if left:
                names = sorted({self.snap.procs[pid]["comm"] or "?" for pid in left})
                raise Keep(f"小弟停了但還有背景程序：{'、'.join(names[:3])}")
            skip = set(hits)
        users = self.snap.users(path, main=self.main, locked=locked, skip=skip)
        if users:
            first = "仍有程序的 cwd 在此目錄" if users[0].endswith("cwd 在裡面") else "在用"
            raise Keep(f"{first}：{'；'.join(users[:2])}" + ("…" if len(users) > 2 else ""))

    def run(self, *cmd, cwd=None, check=False, timeout=None, stdin=None):
        if timeout is None:
            timeout = self.a.command_timeout
            if self.deadline is not None:
                timeout = min(timeout, max(0.01, self.deadline - time.monotonic()))
        r = subprocess.run(cmd, cwd=cwd or getattr(self, "main", self.a.repo), capture_output=True,
                           text=True, timeout=timeout, check=False, input=stdin)
        if check and r.returncode:
            raise Keep(f"{cmd[0]} {cmd[1] if len(cmd) > 1 else ''} 失敗：{r.stderr.strip()[:160]}")
        return r

    def git(self, *args, cwd=None, check=False, timeout=None):
        return self.run("git", *args, cwd=cwd, check=check, timeout=timeout)

    @contextmanager
    def budget(self):
        """Per-item deadline for checks only. Never wrap a destructive command in it."""
        previous = self.deadline
        self.deadline = time.monotonic() + self.a.item_timeout

        def expired(*_):
            raise ItemTimeout("單項逾時，保留待下輪")

        old_handler = signal.signal(signal.SIGALRM, expired)
        old_timer = signal.setitimer(signal.ITIMER_REAL, self.a.item_timeout)
        try:
            yield
        finally:
            signal.setitimer(signal.ITIMER_REAL, *old_timer)
            signal.signal(signal.SIGALRM, old_handler)
            self.deadline = previous

    def herdr(self, *args):
        fake = os.environ.get("ORCH_FAKE_HERDR")
        if fake:
            return json.loads((Path(fake) / ("agents.json" if args[0] == "agent" else "workspaces.json")).read_text())
        listed = self.terminal.list_agents if args[0] == "agent" else self.terminal.list_workspaces
        return json.loads(listed(check=True).stdout)["result"]

    def close_workspace(self, ws):
        fake = os.environ.get("ORCH_FAKE_HERDR")
        if not fake:
            self.terminal.close_workspace(ws, check=True, timeout=self.a.remove_timeout)  # never --group
            return
        with (Path(fake) / "closed.log").open("a") as f:
            f.write(ws + "\n")
        # The fixture mirrors a successful close, not just an attempted request.
        for name, key, field in (("workspaces.json", "workspaces", "workspace_id"), ("agents.json", "agents", "workspace_id")):
            p = Path(fake) / name
            data = json.loads(p.read_text())
            data[key] = [x for x in data[key] if x.get(field) != ws]
            p.write_text(json.dumps(data))

    def refresh_live(self):
        self.workspaces = self.herdr("workspace", "list")["workspaces"]
        self.agents = self.herdr("agent", "list")["agents"]

    def card(self, ref):
        if not re.fullmatch(r"K[0-9]+", ref):
            raise Keep("--owned-card 必須是 K 編號")
        t = next((t for t in self.board["tasks"] if t["k"] == int(ref[1:])), None)
        if t is None:
            raise Keep("找不到卡片")
        return t

    def cherry(self, p, sha):
        head = p["headRefOid"]
        if not re.fullmatch(r"[0-9a-f]{40}", head):
            raise Keep("PR head 不明")
        ref = f"refs/orch-cleanup/{uuid.uuid4().hex}/{int(p['number'])}"
        fetched = None
        try:
            self.git("-c", "gc.auto=0", "-c", "maintenance.auto=false", "fetch", "--no-tags", "--no-write-fetch-head",
                     "--refmap=", self.remote or "origin", f"refs/pull/{int(p['number'])}/head:{ref}", check=True)
            fetched = self.git("rev-parse", "--verify", ref + "^{commit}", check=True).stdout.strip()
            if fetched != head:
                raise Keep("fetch 到的 PR head 與 merged 快照不同")
            self.git("merge-base", head, sha, check=True)
            if self.git("rev-list", "--merges", f"{head}..{sha}", check=True).stdout.strip():
                raise Keep("本地有 PR head 不涵蓋的 merge commit；cherry 不足以證明")
            rows = self.git("cherry", head, sha, check=True).stdout.splitlines()
            if any(not re.fullmatch(r"- [0-9a-f]{40}", row) for row in rows):
                raise Keep(f"本地有 #{p['number']} PR head 不涵蓋的 patch")
            count = int(self.git("rev-list", "--count", f"{head}..{sha}", check=True).stdout.strip())
            if len(rows) != count:
                raise Keep("cherry 沒有涵蓋全部本地獨有提交")
            # git cherry ignores whitespace; indentation or spacing inside a string can matter, so check verbatim too.
            local_ids = self.verbatim_ids(f"{head}..{sha}")
            published = set(self.verbatim_ids(f"{sha}..{head}").values())
            if len(local_ids) != count or any(i not in published for i in local_ids.values()):
                raise Keep("本地 patch 只在忽略空白時才和 PR 相同（例如縮排不同），保留")
            return {"method": "pr-head-cherry", "pr": p["number"], "head": head, "local": sha, "patches": len(rows)}
        finally:
            # Only our freshly allocated ref; never touch branch/remote refs or FETCH_HEAD.
            self.git("update-ref", "-d", ref, *([fetched] if fetched else []), check=True)

    def verbatim_ids(self, rev_range):
        """{commit: whitespace-sensitive patch id} for the non-merge commits of rev_range."""
        log = self.git("log", "--no-merges", "--no-color", "--no-ext-diff", "--no-renames", "-p", "--format=commit %H",
                       rev_range, check=True).stdout
        out = self.run("git", "patch-id", "--verbatim", check=True, stdin=log).stdout
        return {parts[1]: parts[0] for parts in (line.split() for line in out.splitlines()) if len(parts) == 2}

    def merged_check(self, branch, sha):
        if branch in self.protected:
            raise Keep("受保護的分支（main／目前分支／卡片標了 --keep）")
        ps = self.by_head.get(branch, [])
        if any(p.get("state") not in ("OPEN", "MERGED", "CLOSED") for p in ps):
            raise Keep("PR 狀態未知")
        if any(p["state"] == "OPEN" for p in ps):
            raise Keep("同名分支仍有 open PR")
        merged = sorted((p for p in ps if p["state"] == "MERGED"), key=lambda p: p["mergedAt"])
        if not merged:
            raise Keep("沒有已 merge 的 PR")
        p = merged[-1]
        head = p["headRefOid"]
        cached = self.proofs.get(branch)
        if cached and cached["local"] == sha and cached["head"] == head:
            return cached  # immutable content proof, reused for the same upstream within this invocation
        if sha == head:
            proof = {"method": "exact", "pr": p["number"], "head": head, "local": sha}
        else:
            ancestor = self.git("merge-base", "--is-ancestor", sha, head)
            if ancestor.returncode == 0:
                proof = {"method": "ancestor", "pr": p["number"], "head": head, "local": sha}
            elif ancestor.returncode in (1, 128):
                proof = self.cherry(p, sha)
            else:
                raise Keep("祖先檢查失敗，不能當成安全")
        self.proofs[branch] = proof
        return proof

    def scratch_check(self, branch, sha):
        if branch in self.protected:
            raise Keep("受保護的分支（main／目前分支／卡片標了 --keep）")
        if any(p["state"] == "OPEN" for p in self.by_head.get(branch, [])):
            raise Keep("仍有 open PR")
        count = self.git("rev-list", "--count", f"{self.base}..{sha}", check=True).stdout.strip()
        if count == "0":
            return {"method": "scratch-main", "local": sha}
        # A card can leave its PR unattached (other repo, or only a link): the merged PR of this branch still proves it.
        if any(p["state"] == "MERGED" for p in self.by_head.get(branch, [])):
            return self.merged_check(branch, sha)
        raise Keep(f"scratch 有 {count} 個 commit 不在 main")

    def release_check(self, branch, sha):
        try:
            return self.scratch_check(branch, sha)
        except Keep as e:
            if "open PR" in str(e) or "受保護" in str(e):
                raise
        unpushed = self.git("rev-list", "--count", sha, "--not", "--remotes", self.base, check=True).stdout.strip()
        if unpushed != "0":
            raise Keep(f"有 {unpushed} 個 commit 還沒推上遠端：先 push，或 git bundle 保存後手動清")
        return {"method": "pushed", "local": sha}

    def upstream_check(self, branch, sha, proof):
        if proof["method"] == "pushed":
            return  # already checked against every remote ref, whatever this branch happens to track
        r = self.git("for-each-ref", "--format=%(upstream)%00%(upstream:track)", "refs/heads/" + branch, check=True)
        rows = r.stdout.splitlines()
        if len(rows) != 1:
            raise Keep("本地分支已變動／不存在")
        upstream, _, tracking = rows[0].partition("\0")
        if not upstream or tracking == "[gone]":
            return  # known unset/deleted tracking ref, not a command error
        upsha = self.git("rev-parse", "--verify", upstream + "^{commit}", check=True).stdout.strip()
        count = int(self.git("rev-list", "--count", f"{upsha}..{sha}", check=True).stdout.strip())
        if count and not (proof["method"] == "pr-head-cherry" and proof["local"] == sha and proof["head"] == upsha):
            raise Keep(f"有 {count} 個未推送提交；不是同一 PR rebase 的已證明版本")

    def ignored(self, path):
        """(outputs, blocked): release_workers.ignored_outputs through our own deadline-bound git."""
        return release_workers.ignored_outputs(path, self.main, git=lambda *a: self.git(*a, cwd=path))

    def ignored_outputs(self, path):
        left, blocked = self.ignored(path)
        if blocked:
            raise Keep(f"ignored 的 {'、'.join(blocked[:3])} 和主 checkout 不同或主 checkout 沒有：不封存，請人工處理")
        if left:
            raise Keep(f"ignored 裡有可能還要的產出，先保存：{'、'.join(left[:3])}" + ("…" if len(left) > 3 else ""))

    def stray_check(self, path, branch, sha, locked):
        """A worktree nothing claims: no open card, no herdr pane, quiet long enough. What has to be saved is in the proof."""
        if branch in self.protected:
            raise Keep("受保護的分支（main／目前分支／卡片標了 --keep）")
        if branch and any(p["state"] == "OPEN" for p in self.by_head.get(branch, [])):
            raise Keep("仍有 open PR")
        cards = sorted({t["k"] for t in self.board.get("tasks", []) if t.get("s") != "done"
                        for p, _ in release_workers.card_refs(t) if self.inside(os.path.realpath(p), path)})
        if cards:
            raise Keep(f"{'、'.join(f'K{k}' for k in cards)} 未完成，卡上指到這裡")
        panes = [a.get("name") or a.get("pane_id") or "?" for a in self.agents if self.inside(a.get("cwd"), path)]
        if panes or any((w.get("worktree") or {}).get("checkout_path") == path for w in self.workspaces):
            raise Keep(f"herdr 還有 pane／workspace 在這裡{('：' + '、'.join(panes[:3])) if panes else ''}；閒置的會先被收")
        moved = release_workers.last_move(path)
        quiet = release_workers.quiet_after(path)
        if moved is None or time.time() - moved < quiet:
            raise Keep(f"最近 {quiet // 3600} 小時內還有動靜")
        unpushed = int(self.git("rev-list", "--count", sha, "--not", "--remotes", self.base, check=True).stdout.strip())
        outputs, blocked = self.ignored(path)
        if blocked:
            raise Keep(f"ignored 的 {'、'.join(blocked[:3])} 和主 checkout 不同或主 checkout 沒有：不封存，請人工處理")
        files, size = self.archive_files(path, outputs)
        if size > ARCHIVE_MAX:
            raise Keep(f"要封存的檔案有 {size // (1024 * 1024)}MB，超過 {ARCHIVE_MAX // (1024 * 1024)}MB：請人工處理")
        return {"method": "stray", "local": sha, "unpushed": unpushed, "files": len(files), "bytes": size,
                "locked": locked is not None}

    def archive_files(self, path, outputs):
        """git worktree remove deletes a nested checkout in an ignored folder with the rest, so one raises Keep."""
        files, size = [], 0
        roots = [r.rstrip("/") for r in outputs] + ([".orch"] if (Path(path) / ".orch").is_dir() else [])
        for root in roots:
            full = Path(path) / root
            walk = [(str(full.parent), [], [full.name])] if full.is_file() else os.walk(full, followlinks=False)
            for top, dirs, names in walk:
                if ".git" in dirs or ".git" in names:
                    raise Keep(f"{os.path.relpath(top, path)} 裡有巢狀 git checkout，移除會連它一起刪：保留待查")
                dirs[:] = sorted(d for d in dirs if not (Path(top) / d).is_symlink()
                                 and not result_gate.REBUILDABLE.search(d + "/"))
                for name in sorted(names):
                    src = Path(top) / name
                    rel = os.path.relpath(src, path)
                    if src.is_symlink() or not src.is_file():
                        continue
                    if name.startswith(".env"):
                        if release_workers.env_copy(path, rel, self.main):
                            continue
                        raise Keep(f"{rel} 和主 checkout 不同或主 checkout 沒有：不封存，請人工處理")
                    if result_gate.SECRET_NAME.search(name):
                        raise Keep(f"{rel} 檔名像密鑰：不封存，請人工處理")
                    files.append(rel)
                    size += src.stat().st_size
        return sorted(set(files)), size

    def nested_check(self, path):
        """git status does not see a checkout nested in an ignored folder, and removal would delete it with the parent."""
        listed = self.git("worktree", "list", "--porcelain", check=True).stdout.splitlines()
        if any(line.startswith("worktree ") and self.inside(os.path.realpath(line[9:]), path) and os.path.realpath(line[9:]) != path
               for line in listed):
            raise Keep("裡面還有另一個 worktree；先處理它，這個保留")
        for top, dirs, files in os.walk(Path(path) / ".orch", followlinks=False):
            if ".git" in dirs or ".git" in files:
                raise Keep(".orch 裡有巢狀 git checkout（例如 baseline），保留待查")
            dirs[:] = [d for d in dirs if d not in ("node_modules", ".venv", "__pycache__") and not (Path(top) / d).is_symlink()]

    @staticmethod
    def inside(cwd, path):
        return bool(cwd) and (cwd == path or cwd.startswith(path + "/"))

    @staticmethod
    def stage(path, name):
        for rel in ([f".orch/status-{name}.md"] if name else []) + [".orch/status.md"]:
            try:
                m = re.search(r"(?m)^stage:\s*(\S+)", (Path(path) / rel).read_text())
                if m:
                    return m.group(1)
            except FileNotFoundError:
                pass
        return ""

    def proof(self, path, branch, sha, locked):
        """Which rule clears this worktree. A locked or detached one, or a branch with no merged PR, is a stray: only
        under --stray, and only once stray_check found nothing that claims it."""
        if locked is None and branch:
            if path in self.release:
                return self.release_check(branch, sha)
            if path in self.scratch:
                return self.scratch_check(branch, sha)
            try:
                return self.merged_check(branch, sha)
            except Keep as e:
                if not (self.stray and str(e) == "沒有已 merge 的 PR"):
                    raise
        elif not self.stray:
            raise Keep("locked／detached，保留待查（bp cleanup 會看能不能先保存再收）")
        return self.stray_check(path, branch, sha, locked)

    def safety(self, path, branch, sha, locked=None):
        proof = self.proof(path, branch, sha, locked)
        if self.git("status", "--porcelain", "--untracked-files=all", cwd=path, check=True).stdout.strip():
            raise Keep("有未提交／未追蹤的變更：不刪，請先 commit 或自己保存（git -C <worktree> status 看是哪些）")
        self.nested_check(path)
        if proof["method"] != "stray":  # a stray's outputs are archived, its commits bundled
            self.ignored_outputs(path)
            self.upstream_check(branch, sha, proof)
        ags = [a for a in self.agents if self.inside(a.get("cwd"), path)]
        if any(a.get("pane_id") in self.a.keep_pane for a in ags):
            raise Keep("orch 自己的 pane 在這裡")
        if any(a.get("agent_status") in ("working", "blocked") for a in ags):
            raise Keep("agent 還在跑")
        if any((s := self.stage(path, a.get("name"))) and s not in ("done", "pr-open") for a in ags):
            raise Keep("agent 進度尚未完成")
        ws = next((w for w in self.workspaces if (w.get("worktree") or {}).get("checkout_path") == path), None)
        if not ws and any(a.get("agent_status") == "working" and a.get("cwd") == self.main for a in self.agents):
            raise Keep("主 checkout 有 working agent，可能仍用絕對路徑工作")
        self.in_use(path, ws, locked)
        if ws and path in self.release and ws.get("pane_count", 1) != 1:
            raise Keep(f"herdr workspace {ws['workspace_id']} 裡還有別的 pane")
        if ws and not self.a.close_idle:
            raise Keep(f"herdr workspace {ws['workspace_id']} 還開著：user 同意關掉後加 --close-idle")
        result_gate.cleanup_gate(self.board, path, stray=proof["method"] == "stray")
        if self.a.owned_card:
            result_gate.owned_cleanup_guard(self.board, self.a.owned_card, path, branch, self.agents, self.workspaces)
        return ws["workspace_id"] if ws else None, proof

    @staticmethod
    def progress(text):
        print(text, file=sys.stderr, flush=True)  # keep JSON stdout parseable; board can inherit live progress

    @staticmethod
    def why(proof):
        if proof["method"] == "scratch-main":
            return "scratch，沒有超出 main 的 commit"
        if proof["method"] == "pushed":
            return "小弟做完、結果已保存，commit 都在遠端；本地分支留著"
        if proof["method"] == "stray":
            keep = ([f"{proof['unpushed']} 個沒推的 commit 打 bundle"] if proof["unpushed"] else []) + (
                [f"{proof['files']} 個 ignored／.orch 檔封存"] if proof["files"] else [])
            return ("沒有卡、pane 或程序在用" + ("，locked 的 pid 已不在" if proof["locked"] else "")
                    + ("；先" + "、".join(keep) if keep else "；沒有要保存的") + "；分支留著")
        if proof["method"] == "pr-head-cherry":
            return f"#{proof['pr']} 已 merge；{proof['patches']} 個本地 patch 都在 PR head"
        return f"#{proof['pr']} 已 merge"

    def add(self, kind, path, branch, sha, ws, proof, why=None):
        self.items.append({"kind": kind, "path": path, "branch": branch, "sha": sha, "workspace": ws,
                           "proof": proof, "why": why or self.why(proof)})
        if proof.get("method") == "stray":
            self.items[-1]["locked"] = self.locked.get(path)

    def plan(self):
        self.items, self.keep, self.prune, self.locked = [], [], [], {}
        wts, cur = [], {}
        for line in self.git("worktree", "list", "--porcelain", check=True).stdout.splitlines() + [""]:
            if not line:
                if cur:
                    wts.append(cur)
                    cur = {}
                continue
            key, _, value = line.partition(" ")
            cur[key] = value or True
        in_use = {str(w.get("branch", "")).removeprefix("refs/heads/") for w in wts}
        for w in wts:
            path = os.path.realpath(w["worktree"])
            if path == self.main or (self.only and path not in self.only):
                continue
            if w.get("prunable"):
                self.prune.append(path)  # only git's record of a directory that is already gone
                continue
            start = time.monotonic()
            try:
                with self.budget():
                    branch = str(w.get("branch", "")).removeprefix("refs/heads/")
                    if "locked" in w:  # porcelain prints a bare `locked` for a lock without a reason
                        self.locked[path] = w["locked"] if isinstance(w["locked"], str) else ""
                    ws, proof = self.safety(path, branch, w["HEAD"], self.locked.get(path))
                    self.add("worktree", path, branch, w["HEAD"], ws, proof)
            except FAILURES as e:
                self.keep.append({"path": path, "why": self.reason(e)})
            self.progress(f"檢查 {path} [{time.monotonic() - start:.3f}s]")
        # Branch-only removal stays restricted to verified merged PRs. No automatic scratch aliases.
        if not self.only:
            for line in self.git("for-each-ref", "--format=%(refname:short) %(objectname)", "refs/heads", check=True).stdout.splitlines():
                branch, sha = line.split()
                if branch in in_use:
                    continue
                start = time.monotonic()
                try:
                    with self.budget():
                        self.add("branch", "", branch, sha, None, self.merged_check(branch, sha))
                except FAILURES as e:
                    if self.a.verbose or str(e) != "沒有已 merge 的 PR":
                        self.keep.append({"path": "分支 " + branch, "why": self.reason(e)})
                self.progress(f"檢查分支 {branch} [{time.monotonic() - start:.3f}s]")
        elif self.a.owned_card:
            t = self.card(self.a.owned_card)
            receipt = t.get("cleanup_on_done") or {}
            path, branch = receipt.get("cwd"), receipt.get("branch")
            if path and not Path(path).exists() and branch not in in_use:
                start = time.monotonic()
                try:
                    with self.budget():
                        ref = self.git("for-each-ref", "--format=%(objectname)", "refs/heads/" + str(branch), check=True).stdout.strip()
                        if ref:
                            proof = self.scratch_check(branch, ref)
                            result_gate.owned_cleanup_guard(self.board, self.a.owned_card, path, branch, self.agents, self.workspaces)
                            self.add("branch", "", branch, ref, None, proof, "已收目錄的專屬 errand 分支，沒有超出 main 的 commit")
                except FAILURES as e:
                    self.keep.append({"path": str(path), "why": self.reason(e)})
                self.progress(f"檢查已移目錄的 owned 分支 [{time.monotonic() - start:.3f}s]")
        encoded = json.dumps({"prune": self.prune, "items": self.items}, sort_keys=True).encode()
        self.token = hashlib.sha256(encoded).hexdigest()[:12] if (self.items or self.prune) else None
        return {"plan": self.items, "keep": self.keep, "prune": self.prune, "token": self.token}

    def backup_text(self, path, branch):
        """Archive only text deliverables of <worktree>/.orch; nested worktrees, dependencies and binaries are skipped."""
        notes = Path(path) / ".orch"
        if not notes.is_dir():
            return None
        parent = archive_dir() / Path(self.main).name
        parent.mkdir(parents=True, exist_ok=True)
        dest = Path(tempfile.mkdtemp(prefix=".partial-", dir=parent))
        try:
            copied, skipped = [], []
            for top, dirs, files in os.walk(notes, followlinks=False):
                dirs[:] = sorted(d for d in dirs if d not in ("node_modules", ".git", ".venv", "__pycache__")
                                 and not (Path(top) / d).is_symlink() and not (Path(top) / d / ".git").exists())
                for name in sorted(files):
                    src = Path(top) / name
                    rel = src.relative_to(notes)
                    if src.is_symlink() or src.suffix.lower() not in TEXT_SUFFIXES or SECRET_NAME.search(name):
                        skipped.append(str(rel))
                        continue
                    raw = src.read_bytes()
                    try:
                        raw.decode("utf-8")
                    except UnicodeDecodeError:
                        skipped.append(str(rel))
                        continue
                    if b"\0" in raw:
                        skipped.append(str(rel))
                        continue
                    target = dest / rel
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(raw)
                    copied.append(str(rel))
            (dest / "BACKUP-INDEX.json").write_text(json.dumps({"copied": copied, "skipped": skipped}, ensure_ascii=False))
            final = parent / f"{branch.replace('/', '-')}-{time.time_ns()}"
            os.rename(dest, final)
            return str(final)
        finally:
            if dest.exists():
                shutil.rmtree(dest)  # only our own unfinished .partial-* copy

    def preserve(self, item):
        """Everything a stray's removal would lose, in <archive_dir>/<repo>/stray-<name>-<sha>-<ns>/, verified before
        anything is removed: commits.bundle (+ refs/orch-keep/<name> in the repo), outputs.tar.gz, RESTORE.md."""
        path, sha, proof = item["path"], item["sha"], item["proof"]
        name = f"{Path(path).name}-{sha[:8]}"
        parent = archive_dir() / Path(self.main).name
        parent.mkdir(parents=True, exist_ok=True)
        dest = Path(tempfile.mkdtemp(prefix=".partial-", dir=parent))
        try:
            restore = [f"# 還原 {short(path)}", "", f"- 原路徑：{path}", f"- 分支：{item['branch'] or '（detached）'}",
                       f"- commit：{sha}", f"- 收掉的原因：{item['why']}", "", "```sh"]
            start = item["branch"] or sha
            if proof["unpushed"]:
                ref = f"refs/orch-keep/{name}"
                self.git("update-ref", ref, sha, check=True)
                bundle = dest / "commits.bundle"
                self.git("bundle", "create", str(bundle), ref, "--not", "--remotes", self.base, check=True,
                         timeout=self.a.remove_timeout)
                self.git("bundle", "verify", str(bundle), check=True, timeout=self.a.remove_timeout)
                restore += [f"# {proof['unpushed']} 個沒推的 commit：repo 裡還有 {ref}；repo 沒了就從 bundle 拿回",
                            f"git -C {q(self.main)} fetch {q(final_name(parent, name) + '/commits.bundle')} {q(ref + ':' + ref)}"]
                start = ref if not item["branch"] else item["branch"]
            restore.append(f"git -C {q(self.main)} worktree add {q(path)} {q(start)}")
            files, _ = self.archive_files(path, release_workers.ignored_outputs(path, self.main,
                                                                                 git=lambda *a: self.git(*a, cwd=path))[0])
            if files:
                with tarfile.open(dest / "outputs.tar.gz", "w:gz") as tar:
                    for rel in files:
                        tar.add(str(Path(path) / rel), arcname=rel, recursive=False)
                with tarfile.open(dest / "outputs.tar.gz") as tar:
                    if sorted(tar.getnames()) != files:
                        raise Keep("封存檔內容和清單不符，保留")
                restore.append(f"tar -xzf {q(final_name(parent, name) + '/outputs.tar.gz')} -C {q(path)}")
            restore += ["```", "", "`.env*` 不在封存檔裡：和主 checkout 同一份，要用就從主 checkout 複製。"]
            (dest / "RESTORE.md").write_text("\n".join(restore) + "\n")
            final = Path(final_name(parent, name))
            os.rename(dest, final)
            return str(final)
        finally:
            if dest.exists():
                shutil.rmtree(dest)  # only our own unfinished .partial-* copy

    @staticmethod
    def reason(e):
        if isinstance(e, (subprocess.TimeoutExpired, TimeoutError)):
            return "單項逾時，保留待下輪"
        text = str(e)
        if "Directory not empty" in text or "directory not empty" in text:
            return "仍有活動程序或產檔，待查（不 force）"
        return text[:240]

    def recheck(self, item):
        """Re-verify a planned worktree right before acting on it; returns its workspace id."""
        self.board = result_gate.cleanup_board(self.a.board)
        self.refresh_live()
        self.take_snapshot()
        ws, proof = self.safety(item["path"], item["branch"], item["sha"], item.get("locked"))
        if ws != item["workspace"] or proof != item["proof"]:
            raise Keep("安全條件已改變；重新 dry-run")
        return ws

    def remove(self, item):
        branch, sha = item["branch"], item["sha"]
        stray = item["proof"]["method"] == "stray"
        with self.budget():
            where = ("rev-parse", "refs/heads/" + branch) if branch else ("-C", item["path"], "rev-parse", "HEAD")
            if self.git(*where, check=True).stdout.strip() != sha:
                raise Keep("分支在 dry-run 後改動")
            if item["kind"] == "worktree":
                ws = self.recheck(item)
            elif self.a.owned_card:
                self.board = result_gate.cleanup_board(self.a.board)
                self.refresh_live()
                receipt = self.card(self.a.owned_card).get("cleanup_on_done") or {}
                result_gate.owned_cleanup_guard(self.board, self.a.owned_card, receipt.get("cwd"), branch, self.agents, self.workspaces)
                self.scratch_check(branch, sha)
            else:
                self.merged_check(branch, sha)
        if stray:
            saved = self.preserve(item)  # bundle + tar + RESTORE.md, verified; never cut off half-way by the item alarm
            with self.budget():
                if self.recheck(item) != ws:
                    raise Keep("workspace 在封存期間改變")
            result_gate.cleanup_gate(result_gate.cleanup_board(self.a.board), item["path"], stray=True)
            if item["proof"]["locked"]:
                self.git("worktree", "unlock", item["path"], check=True)
            self.git("worktree", "remove", item["path"], check=True, timeout=self.a.remove_timeout)  # never --force
            return f"移除 {short(item['path'])}（{'分支 ' + branch + ' 留著，' if branch else ''}還原方法在 {short(saved)}/RESTORE.md）"
        if item["kind"] == "worktree":
            self.backup_text(item["path"], branch)  # local copy, never cut off half-way by the item alarm
            with self.budget():
                if self.recheck(item) != ws:
                    raise Keep("workspace 在備份期間改變")
            # Destructive steps from here on: each has its own timeout, none is interrupted by the item alarm.
            if ws:
                self.close_workspace(ws)
                self.refresh_live()
                if any(w.get("workspace_id") == ws for w in self.workspaces) or any(a.get("workspace_id") == ws for a in self.agents):
                    raise Keep("關窗尚未確認完成，保留目錄待下輪")
            result_gate.cleanup_gate(result_gate.cleanup_board(self.a.board), item["path"])
            self.git("worktree", "remove", item["path"], check=True, timeout=self.a.remove_timeout)  # never --force
        closed = f"關 workspace {item['workspace']}、" if item.get("workspace") else ""
        if item["proof"]["method"] == "pushed":
            return closed + f"移除 {short(item['path'])}（分支 {branch} 留著）"
        self.git("branch", "-D", branch, check=True, timeout=self.a.remove_timeout)  # tip/content proven, never remote
        return closed + (f"移除 {short(item['path'])} ＋ 分支 {branch}" if item["path"] else f"分支 {branch}")

    def execute(self):
        if self.a.yes != self.token:
            raise Keep("計畫與 dry-run 不同；沒有清理，請重新 dry-run")
        done, failed, outcomes = [], [], []
        if self.prune:
            r = self.git("worktree", "prune")
            (done if r.returncode == 0 else failed).append(
                f"prune {len(self.prune)} 筆" + ("" if r.returncode == 0 else f"：{r.stderr.strip()[:120]}"))
        for item in self.items:
            started = time.monotonic()
            label = item["path"] or item["branch"]
            self.progress(f"開始 {label}")
            try:
                message, status = self.remove(item), "done"
                done.append(message)
            except FAILURES as e:
                message, status = self.reason(e), "kept"
                failed.append(f"{short(label)}：{message}")
            elapsed = round(time.monotonic() - started, 3)
            outcomes.append({**item, "outcome": status, "duration_s": elapsed, "message": message})
            self.progress(f"{status} {label} [{elapsed:.3f}s] {message}")
        return {"done": done, "failed": failed, "items": outcomes, "keep": self.keep}


_FINAL = {}


def final_name(parent, name):
    """One archive folder name per stray per run, the same in RESTORE.md and on disk."""
    return _FINAL.setdefault((str(parent), name), str(Path(parent) / f"stray-{name}-{time.time_ns()}"))


def engine_lock(repo):
    """One cleanup engine per repo at a time. Held by this process, so it outlives a killed caller (bp tick)."""
    common = subprocess.run(["git", "-C", repo, "rev-parse", "--path-format=absolute", "--git-common-dir"],
                            capture_output=True, text=True, timeout=10, check=False).stdout.strip()
    if not common:
        raise Keep(f"不是 git repo：{repo}")
    state = Path(os.environ.get("ORCH_STATE_DIR") or Path.home() / ".cache/orchestrator") / "cleanup-locks"
    state.mkdir(parents=True, exist_ok=True)
    handle = (state / (hashlib.sha256(str(Path(common).resolve()).encode()).hexdigest()[:16] + ".lock")).open("a")
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as e:
        handle.close()
        raise Keep("另一個清理還在跑（同一個 repo），這輪不動，下輪再試") from e
    return handle


def print_plan(c):
    if not (c.items or c.prune):
        print("沒有可清理的 worktree 或分支。")
    else:
        print("清理計畫（dry-run：沒有移除或關閉任何東西；PR 被 rebase 時只會抓 PR head 物件到暫存 ref 比對）：")
    i = 0
    for path in c.prune:
        i += 1
        print(f" {i}. 清掉已不存在的 worktree 紀錄 {short(path)}（git worktree prune，只動 git 的登記）")
    for item in c.items:
        i += 1
        if item["kind"] == "worktree":
            close = f"關 herdr workspace {item['workspace']}、" if item["workspace"] else ""
            drop = "" if item["proof"]["method"] == "pushed" else f"，刪本地分支 {item['branch']}"
            print(f" {i}. {close}移除 worktree {short(item['path'])}{drop}（{item['why']}）")
        else:
            print(f" {i}. 刪本地分支 {item['branch']}（{item['why']}，沒有 worktree）")
    if c.keep:
        print("保留：")
        for item in c.keep:
            print(f" - {short(item['path'])}：{item['why']}")
    if c.token:
        print(f"確認執行：cleanup-merged.sh {'--close-idle ' if c.a.close_idle else ''}{'--stray ' if c.a.stray else ''}--yes {c.token}")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--repo", default=os.getcwd())
    p.add_argument("--board")
    p.add_argument("--only", action="append", default=[])
    p.add_argument("--scratch", action="append", default=[])
    p.add_argument("--release", action="append", default=[])
    p.add_argument("--keep-pane", action="append", default=[])
    p.add_argument("--close-idle", action="store_true")
    p.add_argument("--stray", action="store_true")
    p.add_argument("--owned-card")
    p.add_argument("--yes")
    p.add_argument("--json", action="store_true")
    p.add_argument("-v", dest="verbose", action="store_true")
    p.add_argument("--item-timeout", type=float, default=30)
    p.add_argument("--command-timeout", type=float, default=10)
    p.add_argument("--remove-timeout", type=float, default=600)
    a = p.parse_args()
    try:
        if a.item_timeout <= 0 or a.command_timeout <= 0 or a.remove_timeout <= 0:
            raise Keep("timeout 必須大於零")
        _lock = engine_lock(a.repo)  # held until this process exits
        c = Cleaner(a)
        plan = c.plan()
        result = c.execute() if a.yes else plan
        if a.json:
            print(json.dumps(result, ensure_ascii=False))
        elif a.yes:
            print(f"清理完成 {len(result['done'])} 項" + (f"，失敗／保留 {len(result['failed'])} 項" if result["failed"] else ""))
            for x in result["done"]:
                print("  完成", x)
            for x in result["failed"]:
                print("  失敗", x)
        else:
            print_plan(c)
        return 1 if a.yes and result["failed"] else 0
    except FAILURES as e:
        why = Cleaner.reason(e)
        print(f"未清理：{why}", file=sys.stderr if a.json else sys.stdout)
        if a.json:
            print(json.dumps({"error": why, "plan": [], "keep": [{"path": "", "why": why}], "prune": [], "token": None,
                              "done": [], "failed": [why], "items": []}, ensure_ascii=False))
        return 1


if __name__ == "__main__":
    sys.exit(main())
