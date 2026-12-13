#!/usr/bin/env python3
"""Is anyone using this folder? One read-only snapshot shared by release_workers.py, cleanup_merged.py and bp check.

A folder is in use when any of these holds (docs/cleanup-v2.md):
  - a process's cwd, or a file it has open, is inside it                         (lsof, every fd at once)
  - a path in a process's arguments is inside it; a relative one is resolved     (ps; catches `--tool-root .worktrees/x`)
    against that process's cwd
  - a tmux pane sits in it                                                       (tmux list-panes; no server is no pane)
  - a runner lock or `.running` marker names a live pid: in the folder itself, or under the main checkout's .orch/
    (then every detached checkout of that repo in a temp folder counts, which is how the bench runner works)
  - git's lock reason names a live pid
Nothing here acts. A process table that cannot be read raises Unknown: unknown is never "nobody".
Messages name pid and program, never a command line (it may hold a token or customer text).
"""
import json
import os
import re
import subprocess
import tempfile

MARKER_DEPTH = 2  # .orch/<runs>/.lock and .orch/<runs>/.running/<job>.json
SKIP_DIRS = {"node_modules", ".git", ".venv", "__pycache__", ".worktrees"}
LOCK_NAME = re.compile(r"^\.lock(-[\w.-]+)?$")
LOCK_PID = re.compile(r"pid\D{0,3}(\d+)", re.IGNORECASE)


class Unknown(RuntimeError):
    pass


def age_seconds(value):
    """ps etime ([dd-]hh:mm:ss or mm:ss) in seconds; anything else raises ValueError, never a guess."""
    days, clock = value.split("-", 1) if "-" in value else ("0", value)
    parts = [int(p) for p in clock.split(":")]
    if len(parts) == 2:
        parts.insert(0, 0)
    if len(parts) != 3 or any(n < 0 for n in parts) or not days.isdigit():
        raise ValueError("invalid etime")
    return int(days) * 86400 + parts[0] * 3600 + parts[1] * 60 + parts[2]


def temp_roots():
    roots = {"/tmp", "/private/tmp", "/var/folders", "/private/var/folders", os.path.realpath(tempfile.gettempdir())}
    return sorted(r.rstrip("/") for r in roots if r)


def in_temp(path):
    return any(inside(path, r) for r in temp_roots())


def inside(path, parent):
    return bool(path) and bool(parent) and (path == parent or path.startswith(parent.rstrip("/") + "/"))


def aliases(path):
    """The spellings a process may use for one folder: macOS reaches /tmp and /var through /private."""
    real = os.path.realpath(path)
    out = {os.path.normpath(path), real}
    for p in list(out):
        if p.startswith("/private/"):
            out.add(p[len("/private"):])
    return out


def _default_run(*cmd):
    return subprocess.run(cmd, capture_output=True, text=True, timeout=20, check=False)


class Snapshot:
    """procs: {pid: {"ppid", "age_s", "comm", "cwd", "files", "args"}}; panes: [(session, pane_pid, path)]."""

    def __init__(self, procs, panes):
        self.procs, self.panes = procs, panes

    @classmethod
    def take(cls, run=_default_run):
        try:
            ps = run("ps", "-A", "-ww", "-o", "pid=,ppid=,etime=,command=")
            lsof = run("lsof", "-n", "-w", "-Fpcfn")
        except (OSError, subprocess.TimeoutExpired) as e:
            raise Unknown(f"讀不到程序表（{type(e).__name__}）") from e
        if ps.returncode or lsof.returncode:
            raise Unknown("ps／lsof 失敗，看不出誰在用")
        procs = {}
        for line in ps.stdout.splitlines():
            fields = line.strip().split(None, 3)
            if len(fields) < 3:
                continue
            try:
                pid, ppid, age = int(fields[0]), int(fields[1]), age_seconds(fields[2])
            except ValueError:
                continue
            command = fields[3] if len(fields) == 4 else ""
            argv0 = command.split(" ", 1)[0]
            procs[pid] = {"ppid": ppid, "age_s": age, "comm": os.path.basename(argv0), "cwd": "", "files": [],
                          "args": command}
        pid = None
        fd = ""
        for line in lsof.stdout.splitlines():
            tag, value = line[:1], line[1:]
            if tag == "p":
                pid = int(value) if value.isdigit() else None
                if pid is not None and pid not in procs:
                    procs[pid] = {"ppid": 0, "age_s": None, "comm": "", "cwd": "", "files": [], "args": ""}
            elif pid is None:
                continue
            elif tag == "c":
                procs[pid]["comm"] = value
            elif tag == "f":
                fd = value
            elif tag == "n" and value.startswith("/"):
                if fd == "cwd":
                    procs[pid]["cwd"] = value
                elif fd not in ("txt", "rtd"):
                    procs[pid]["files"].append(value)
        return cls(procs, tmux_panes(run))

    def alive(self, pid):
        return pid in self.procs

    def arg_paths(self, pid):
        """Every path-looking word of a process's arguments, made absolute against its cwd when relative."""
        row = self.procs[pid]
        out = []
        for word in row["args"].split()[1:]:
            for part in (word, word.partition("=")[2]):
                part = part.strip("'\"")
                if not part or "://" in part:
                    continue
                if part.startswith("/"):
                    out.append(os.path.normpath(part))
                elif row["cwd"] and (part in (".", "..") or part.startswith(("./", "../")) or "/" in part):
                    out.append(os.path.normpath(os.path.join(row["cwd"], part)))
        return out

    def tmux_session(self, pid):
        """The tmux session a process runs under, by walking its parents up to a pane's shell."""
        by_pid = {p: s for s, p, _ in self.panes}
        seen = set()
        while pid and pid not in seen:
            if pid in by_pid:
                return by_pid[pid]
            seen.add(pid)
            pid = (self.procs.get(pid) or {}).get("ppid")
        return ""

    def hits(self, path):
        """{pid: why} for every process using path."""
        names = aliases(path)
        found = {}
        for pid, row in self.procs.items():
            if pid == os.getpid():
                continue
            why = ""
            if any(inside(row["cwd"], n) for n in names):
                why = "cwd 在裡面"
            elif any(inside(f, n) for f in row["files"] for n in names):
                why = "開著裡面的檔案"
            elif any(inside(a, n) for a in self.arg_paths(pid) for n in names):
                why = "參數提到它"
            if why:
                found[pid] = why
        return found

    def describe(self, pid, why):
        row = self.procs.get(pid) or {}
        session = self.tmux_session(pid)
        return f"程序 {pid}（{row.get('comm') or '?'}）{why}" + (f"，在 tmux {session}" if session else "")

    def users(self, path, main=None, locked=None, skip=()):
        """Why path is in use, one line per reason; [] means nobody. skip: pids that are expected (a pane's own shell)."""
        out = [self.describe(pid, why) for pid, why in sorted(self.hits(path).items()) if pid not in skip]
        names = aliases(path)
        out += [f"tmux {s} 的 pane 在裡面" for s, _, p in self.panes if any(inside(p, n) for n in names)]
        out += self.markers(path, main)
        if isinstance(locked, str) and (m := LOCK_PID.search(locked)) and self.alive(int(m.group(1))):
            out.append(f"git lock 記的程序 {m.group(1)} 還活著（{locked[:60]}）")
        return out

    def markers(self, path, main=None):
        out = []
        for name in (".running", ".lock"):
            marker = os.path.join(path, name)
            if os.path.lexists(marker):
                pid = marker_pid(marker)
                if pid is None or self.alive(pid):
                    out.append(f"裡面有 {name}" + (f"，程序 {pid} 還活著" if pid else "（沒有 pid，當成在跑）"))
        if main and in_temp(path) and not inside(os.path.realpath(path), os.path.realpath(main)):
            for marker, pid in runner_markers(main):
                if self.alive(pid):
                    out.append(f"runner 標記 {os.path.relpath(marker, main)} 的程序 {pid} 還活著（暫存目錄的 checkout 可能是它的）")
                    break
        return out


def marker_pid(path):
    """The pid a lock or `.running` marker names: the whole file as a number, or JSON {"pid": n}. None when unreadable."""
    try:
        if os.path.isdir(path):
            return None
        with open(path, encoding="utf-8", errors="replace") as stream:
            text = stream.read(4096).strip()
    except OSError:
        return None
    if text.isdigit():
        return int(text)
    try:
        value = json.loads(text).get("pid")
        return int(value) if value is not None else None
    except (ValueError, AttributeError, TypeError):
        return None


def runner_markers(main):
    """[(file, pid)] of `.lock*` files and `.running/*.json` under <main>/.orch, at most MARKER_DEPTH folders deep."""
    root = os.path.join(main, ".orch")
    found = []
    for top, dirs, files in os.walk(root):
        depth = os.path.relpath(top, root).count(os.sep) + (top != root)
        running = os.path.basename(top) == ".running"
        for name in files:
            if LOCK_NAME.match(name) or (running and name.endswith(".json")):
                pid = marker_pid(os.path.join(top, name))
                if pid:
                    found.append((os.path.join(top, name), pid))
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS and (depth < MARKER_DEPTH or d == ".running")
                   and not os.path.islink(os.path.join(top, d))] if not running else []
    return found


def tmux_panes(run):
    """[(session, pane_pid, path)]; no tmux, or no tmux server, is no pane."""
    try:
        r = run("tmux", "list-panes", "-a", "-F", "#{session_name}\t#{pane_pid}\t#{pane_current_path}")
    except (OSError, subprocess.TimeoutExpired):
        return []
    if r.returncode:
        return []
    out = []
    for line in r.stdout.splitlines():
        parts = line.split("\t")
        if len(parts) == 3 and parts[1].isdigit():
            out.append((parts[0], int(parts[1]), parts[2]))
    return out
