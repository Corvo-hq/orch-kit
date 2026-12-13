#!/usr/bin/env python3
"""Which worktrees a finished worker can give back, and which ones nobody is using any more. Decides only; board.py acts.

A worker counts as finished when its last event is done or pr-open and that is RELEASE_AFTER_S old: of 244 times a worker
was given more work after reporting done, 193 came within two hours, and closing its pane there would throw its context away.
"""
import hashlib
import json
import os
import re
import subprocess
from datetime import datetime

import in_use
import result_gate

RELEASE_AFTER_S = 2 * 3600
RELEASE_RETRY_S = 3600
ORPHAN_AFTER_S = 3 * 86400
ORPHAN_SCAN_S = 3600
STRAY_TEMP_AFTER_S = 86400  # a worktree in a temp folder (scratchpad, /var/folders): a day without a card or a process
FINISHED = ("done", "pr-open")
BUSY = ("working", "blocked")
IDLE_PANE_CLOSED_S = 2 * 3600  # a pane whose card is Done, In Review, or that belongs to no card
IDLE_PANE_OPEN_S = 12 * 3600  # a pane whose card is still open: its PM may still want its helper
WAITING = ("question", "blocked")  # orch owes this agent an answer: never closed for being idle
CARD_IN_NAME = re.compile(r"(?:^|[-_])k(\d+)(?:[-_]|$)", re.IGNORECASE)


def inside(path, parent):
    return bool(path) and (path == parent or path.startswith(parent + "/"))


def last_events(path):
    """{agent: (kind, epoch)}: the newest event of every agent. An unparseable line or time is skipped, never guessed."""
    last = {}
    try:
        with open(path, encoding="utf-8", errors="replace") as stream:
            for line in stream:
                try:
                    ev = json.loads(line)
                    when = datetime.fromisoformat(str(ev["ts"]).replace("Z", "+00:00")).timestamp()
                except (ValueError, KeyError, TypeError):
                    continue
                if ev.get("agent") and ev.get("kind"):
                    last[ev["agent"]] = (ev["kind"], when)
    except OSError:
        return {}
    return last


def card_refs(t):
    """[(path, agent)] every place the card says someone worked in."""
    refs = [(o.get("cwd"), o.get("agent")) for o in t.get("result_sources", []) if isinstance(o, dict)]
    refs += [(r.get("cwd"), r.get("agent")) for r in (t.get("launch"), t.get("cleanup_on_done")) if isinstance(r, dict)]
    refs.append((t.get("cwd"), None))
    return [(p, a) for p, a in refs if isinstance(p, str) and os.path.isabs(p)]


def candidates(d, listed, events, now, checkout):
    """Linked worktrees of cards not Done whose every worker has finished. listed: `herdr agent list`. checkout: board.checkout_kind."""
    found = {}
    for t in d["tasks"]:
        if t["s"] == "done":
            continue
        for path, agent in card_refs(t):
            if not os.path.isdir(path):
                continue
            kind, top, main = checkout(path)
            if kind != "linked":
                continue
            row = found.setdefault(top, {"path": top, "repo": main, "cards": [], "agents": set()})
            if t["k"] not in row["cards"]:
                row["cards"].append(t["k"])
            if agent:
                row["agents"].add(agent)
    out = []
    for top, row in found.items():
        live = [a for a in listed if inside(a.get("cwd"), top)]
        if any(a.get("agent_status") in BUSY for a in live):
            continue
        names = {a.get("name") for a in live if a.get("name")}
        if not all(_finished(events.get(n), now) for n in names):
            continue
        # Workers no longer in herdr cannot finish any more; a recent event of theirs still means orch may be reading it.
        if any(events.get(n) and now - events[n][1] < RELEASE_AFTER_S for n in row["agents"] - names):
            continue
        out.append(dict(row, agents=sorted(row["agents"] | names)))
    return sorted(out, key=lambda r: r["path"])


def _finished(event, now):
    return bool(event) and event[0] in FINISHED and now - event[1] >= RELEASE_AFTER_S


def _git(*args, cwd):
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, timeout=30, check=False,
                          env=dict(os.environ, GIT_OPTIONAL_LOCKS="0"))


def worktrees(repo):
    rows, cur = [], {}
    for line in _git("worktree", "list", "--porcelain", cwd=repo).stdout.splitlines() + [""]:
        if not line:
            if cur:
                rows.append(cur)
                cur = {}
            continue
        key, _, value = line.partition(" ")
        cur[key] = value or True
    return rows[1:]  # the first row is the main checkout


def last_move(path):
    """When HEAD last moved here. The reflog is what status and other read-only git commands never touch."""
    gitdir = _git("rev-parse", "--absolute-git-dir", cwd=path).stdout.strip()
    for name in ("logs/HEAD", "HEAD"):
        try:
            return os.path.getmtime(os.path.join(gitdir, name))
        except OSError:
            pass
    return None


def quiet_after(path):
    return STRAY_TEMP_AFTER_S if in_use.in_temp(path) else ORPHAN_AFTER_S


def file_hash(path):
    """sha256 of a file, read in blocks; its content is never kept or printed."""
    h = hashlib.sha256()
    with open(path, "rb") as stream:
        for block in iter(lambda: stream.read(1 << 16), b""):
            h.update(block)
    return h.hexdigest()


def env_copy(path, rel, main):
    """True when <path>/<rel> (an ignored .env*) has the same hash as <main>/<rel>: launch copied it, nothing to save."""
    if not main:
        return False
    src, dst = os.path.join(path, rel), os.path.join(main, rel)
    try:
        return os.path.isfile(dst) and not os.path.islink(src) and file_hash(src) == file_hash(dst)
    except OSError:
        return False


def is_env(rel):
    return os.path.basename(rel.rstrip("/")).startswith(".env")


def ignored_outputs(path, main, git=None):
    """(outputs, blocked) of the ignored paths a removal deletes. Rebuildable ones are left out, and so is an ignored .env*
    whose hash equals the main checkout's file at the same path (a copy). blocked: any other .env* or secret-looking name;
    those are never archived, a person decides. A directory is listed once, as git matched it ("experiments/")."""
    git = git or (lambda *a: _git(*a, cwd=path))
    r = git("status", "--porcelain", "-z", "--ignored=matching")
    if r.returncode:
        raise OSError("git status 失敗，看不出 ignored 的檔")
    outputs, blocked = [], []
    for row in r.stdout.split("\0"):
        if not row.startswith("!! "):
            continue
        rel = row[3:]
        if is_env(rel):
            if not env_copy(path, rel, main):
                blocked.append(rel)
            continue
        if result_gate.REBUILDABLE.search(rel):
            continue
        (blocked if result_gate.SECRET_NAME.search(os.path.basename(rel.rstrip("/"))) else outputs).append(rel)
    return outputs, blocked


def suggest(repo, path, row, short):
    """The next step for a human; nothing here runs it. Lists everything a plain remove would lose, or says it loses nothing."""
    remove = f"git -C {short(repo)} worktree remove {short(path)}"
    needs = []
    status = _git("status", "--porcelain", "--untracked-files=all", cwd=path)
    if status.returncode or status.stdout.strip():
        needs.append(f"未提交內容（git -C {short(path)} diff 與未追蹤檔）")
    notes = sum(len([n for n in names if n != "status.md"]) for _, _, names in os.walk(os.path.join(path, ".orch")))
    if notes:
        needs.append(f".orch 裡 {notes} 個檔（確認已在主目錄）")
    try:
        ignored, secret = ignored_outputs(path, repo)
    except OSError:
        ignored, secret = ["（讀不到）"], []
    if ignored:
        needs.append(f"ignored 的 {'、'.join(ignored[:3])}")
    if secret:
        needs.append(f"和主 checkout 不同的 {'、'.join(secret[:3])}（不封存，人工處理）")
    base = next((b for b in ("origin/main", "main", "master")
                 if _git("rev-parse", "--verify", "--quiet", b + "^{commit}", cwd=repo).returncode == 0), "main")
    count = _git("rev-list", "--count", row["HEAD"], "--not", "--remotes", base, cwd=repo).stdout.strip()
    if count != "0":
        branch = str(row.get("branch", "")).removeprefix("refs/heads/") or row["HEAD"]
        needs.append(f"{count or '?'} 個不在遠端的 commit（git -C {short(repo)} bundle create <備份檔> {branch} ^{base}）")
    return f"先保存 {'、'.join(needs)}，再 {remove}" if needs else f"內容都在 main 或遠端：{remove}"


def orphans(d, listed, repos, now, short, events, cleanable=(), snapshot=None):
    """One reminder line per worktree nobody is using, quiet for ORPHAN_AFTER_S (a day in a temp folder): no open card, or
    a worker on an open card that stopped without reporting done. A finished worker on an open card is release_step's,
    with its own reason. A worktree some process, tmux pane or runner still uses (in_use.py) is never listed.
    cleanable: repos `bp cleanup` covers; their lines say it can save and remove the worktree in one go."""
    try:
        snap = snapshot or in_use.Snapshot.take()
    except in_use.Unknown as e:
        return [f"孤兒 worktree 這輪沒掃：{e}（不是 0 個）"]
    open_refs = [(p, t["k"]) for t in d["tasks"] if t["s"] != "done" for p, _ in card_refs(t)]
    lines = []
    for repo in repos:
        for row in worktrees(repo):
            path = os.path.realpath(row["worktree"])
            if row.get("prunable") or not os.path.isdir(path):
                continue
            live = [a for a in listed if inside(a.get("cwd"), path)]
            if any(a.get("agent_status") in BUSY for a in live):
                continue
            cards = sorted({k for p, k in open_refs if inside(os.path.realpath(p), path)})
            names = [a["name"] for a in live if a.get("name")]
            if cards and (not names or all(_finished(events.get(n), now) for n in names)):
                continue
            if any(events.get(n) and now - events[n][1] < ORPHAN_AFTER_S for n in names):
                continue
            moved = last_move(path)
            if moved is None or now - moved < quiet_after(path):
                continue
            if not live and snap.users(path, main=repo, locked=row.get("locked")):
                continue  # in use by a process, tmux or a runner: not an orphan, whatever git says
            branch = str(row.get("branch", "")).removeprefix("refs/heads/") or "detached"
            branch += "，locked" if row.get("locked") else ""
            idle = f"，{'、'.join(names)} 閒著" if names else ""
            when = datetime.fromtimestamp(moved).strftime("%m-%d")
            fix = suggest(repo, path, row, short)
            if not cards and repo in cleanable:
                fix += "；或 bp cleanup 一次做完（先 bundle／封存，再收）"
            if cards:
                owner = "、".join(f"K{k}" for k in cards)
                lines.append(f"worktree {short(path)}（{branch}，最後動靜 {when}，{owner} 未完成{idle}，沒回報 done）："
                             f"還要做就叫它繼續；不要了：{fix}")
            else:
                lines.append(f"孤兒 worktree {short(path)}（{branch}，最後動靜 {when}，沒有未完成的卡{idle}）：{fix}")
    return lines


# ---------- idle panes: herdr panes nobody needs, named or not ----------


def track_idle(seen, listed, now):
    """{pane: {"since", "seq"}}: when each idle/done pane was first seen in its current state. herdr keeps no time, so
    tick keeps this; a new state_change_seq (it worked again) starts the clock over, a busy or gone pane drops out."""
    out = {}
    for a in listed:
        pane = a.get("pane_id")
        if not pane or a.get("agent_status") not in ("idle", "done"):
            continue
        old = seen.get(pane) if isinstance(seen.get(pane), dict) else {}
        seq = a.get("state_change_seq")
        out[pane] = old if "since" in old and old.get("seq") == seq else {"since": now, "seq": seq}
    return out


def _on_card(t, name):
    return name in [x.strip() for x in str(t.get("a", "")).split(",") if x.strip()]


def _named_owner(name, tasks):
    """(cards, how, listed): listed is True only when a card names the agent; a K number in its name may be another board's."""
    cards = [t for t in tasks if _on_card(t, name)]
    if cards:
        return cards, f"卡上的 {name}", True
    m = CARD_IN_NAME.search(name)
    if m:
        cards = [t for t in tasks if t["k"] == int(m.group(1))]
        return cards, f"名字裡的 K{m.group(1)}", False
    return [], "", False


def pane_owner(a, d, listed, checkout):
    """(cards, how, sure): a main checkout says nothing about who opened a pane; sure means this board's card names it."""
    tasks = d["tasks"]
    if a.get("name"):
        return _named_owner(a["name"], tasks)
    for b in listed:
        if b is not a and b.get("name") and b.get("workspace_id") and b.get("workspace_id") == a.get("workspace_id"):
            cards, how, sure = _named_owner(b["name"], tasks)
            if cards and sure:
                return cards, f"同 workspace 的 {b['name']}（{how}）", True
    cwd = a.get("cwd")
    if not cwd:
        return [], "", False
    kind, top, _ = checkout(cwd)
    if kind != "linked":
        return [], "", False
    top = os.path.realpath(top)
    cards = [t for t in tasks if any(inside(os.path.realpath(p), top) for p, _ in card_refs(t))]
    if cards:
        return cards, f"cwd 在卡的 worktree {os.path.basename(top)}", True
    for b in listed:
        if b.get("name") and inside(os.path.realpath(b.get("cwd") or ""), top):
            cards, how, sure = _named_owner(b["name"], tasks)
            if cards and sure:
                return cards, f"和 {b['name']} 同一個 worktree（{how}）", True
    return [], "", False


def idle_panes(d, listed, idle, events, now, checkout, keep=(), repos=()):
    """Closable idle panes, oldest first. herdr lists every repo's panes: one this board's card does not name counts only
    when its cwd is in one of repos (same git common dir), else it is another board's or the user's own and never listed."""
    repos = {os.path.realpath(r) for r in repos}
    out = []
    for a in listed:
        pane, name = a.get("pane_id"), a.get("name")
        if not pane or pane in keep or name == "orch" or pane not in idle:
            continue
        ev = events.get(name) if name else None
        if ev and ev[0] in WAITING:
            continue
        cards, how, sure = pane_owner(a, d, listed, checkout)
        kind, _, main = checkout(a["cwd"]) if a.get("cwd") else ("", "", "")
        if not sure and not (main and os.path.realpath(main) in repos):
            continue
        open_cards = [t for t in cards if t["s"] not in ("done", "rev")]
        need = IDLE_PANE_OPEN_S if open_cards else IDLE_PANE_CLOSED_S
        idle_s = now - idle[pane]["since"]
        if _finished(ev, now):
            why = f"{ev[0]} 已 {int((now - ev[1]) // 3600)} 小時"
        elif idle_s >= need and not (ev and now - ev[1] < need):
            why = f"閒置 {int(idle_s // 3600)} 小時"
        else:
            continue
        if cards:
            state = "、".join(f"K{t['k']} {t['s']}" for t in cards[:3])
            why += f"，{how}：{state}"
        else:
            why += "，沒有卡"
        out.append({"pane": pane, "workspace": a.get("workspace_id"), "name": name or "", "cwd": a.get("cwd") or "",
                    "cards": [t["k"] for t in cards], "why": why, "since": idle[pane]["since"],
                    "seq": a.get("state_change_seq"), "auto": bool(cards) or kind == "linked"})
    return sorted(out, key=lambda r: r["since"])
