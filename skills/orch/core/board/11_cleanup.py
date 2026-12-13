# ---------- cleanup of Done cards ----------


def board_repos(d):
    """Main checkouts of every repo a card ever worked in, the board's own first. A worktree already gone still names its repo
    through whatever folder of it is left."""
    repos, seen = [], set()
    if d["cfg"].get("repo_dir"):
        repos.append(os.path.realpath(d["cfg"]["repo_dir"]))
    for t in d["tasks"]:
        for path, _ in release_workers.card_refs(t):
            while path not in seen and not os.path.isdir(path) and os.path.dirname(path) != path:
                seen.add(path)
                path = os.path.dirname(path)
            if path in seen:
                continue
            seen.add(path)
            main = checkout_kind(path)[2]
            if main and os.path.realpath(main) not in repos:
                repos.append(os.path.realpath(main))
    return repos


def cleanup(d, yes=None, close_idle=False, board=None, stray=False):
    """Run cleanup-merged.sh for every repo on the board, also covering the scratch worktrees of Done cards without a PR.
    One repo's failure stays in the text and never stops the others. --yes takes the one token of the whole dry run.
    stray (bp cleanup): also idle panes tick found (pane_plan) and worktrees nothing claims (cleanup-merged.sh --stray:
    locked, detached, scratchpad; saved to a bundle/tar.gz first). The automatic cleanup after Done never does that."""
    if not cleanup_installed():
        return 2, "沒裝 cleanup 功能，沒清理：跑 corvo-update 勾選它"
    repos = board_repos(d)
    if not repos:
        return 2, "沒有設定 repo_dir（bp config repo_dir=<主 checkout>），沒清理"
    scratch = sorted(
        {
            t["cwd"]
            for t in d["tasks"]
            if t["s"] == "done"
            and not prs_of(t)
            and t.get("cwd")
            and checkout_kind(t["cwd"])[0] == "linked"
        }
    )
    flags = ["--board", board] if board else []
    if d["cfg"].get("orch_pane"):
        flags += ["--keep-pane", d["cfg"]["orch_pane"]]
    for p in scratch:
        flags += ["--scratch", p]
    if close_idle:
        flags.append("--close-idle")
    if stray:
        flags.append("--stray")
    panes = pane_plan(d) if stray else []
    engine = ["bash", os.path.join(HERE, "cleanup-merged.sh"), "--repo"]
    plans = [(repo, cleanup_sh(*engine, repo, *flags)) for repo in repos]
    tokens = {}
    for repo, r in plans:
        m = re.search(r"確認執行：cleanup-merged\.sh .*--yes (\w+)", r.stdout)
        if m:
            tokens[repo] = m.group(1)
    # With one repo the token is the engine's own, so a single-repo board reads exactly as before.
    token = next(iter(tokens.values())) if len(tokens) == 1 and not panes else (
        hashlib.sha256(json.dumps([tokens, [[c["pane"], c.get("seq")] for c in panes]], sort_keys=True).encode()).hexdigest()[:12]
        if tokens or panes else None)
    pane_rows = []
    if yes:
        if yes != token:
            return 1, "計畫與 dry-run 不同；沒有清理，請重新 dry-run"
        plans = [(repo, cleanup_sh(*engine, repo, *flags, "--yes", tokens[repo])) for repo in tokens]
        for c in panes:
            ok, why = close_idle_pane(c)
            pane_rows.append(f"  {'完成' if ok else '失敗'} 關閒置 pane {c['name'] or c['pane']}" + ("" if ok else f"：{why}"))
    elif panes:
        pane_rows = ["閒置 pane（只關這個 pane，同 workspace 的其他 pane 不動）："] + [
            f" - {c['name'] or c['pane']}（{short(c['cwd'])}，{c['why']}）" for c in panes]
    rc, rows = (1 if yes and any("失敗 關閒置" in r for r in pane_rows) else 0), list(pane_rows)
    for repo, r in plans:
        rc = rc or r.returncode
        text = re.sub(r"確認執行：cleanup-merged\.sh .*\n?", "", (r.stdout + r.stderr)).strip()
        if len(repos) == 1:
            rows.append(text)
        elif text and text != "沒有可清理的 worktree 或分支。":
            rows.append(f"[{short(repo)}]\n{text}")
    if panes and len(repos) == 1 and rows and rows[-1] == "沒有可清理的 worktree 或分支。":
        rows.pop()
    text = "\n".join(rows) or "沒有可清理的 worktree 或分支。"
    if token and not yes:
        # the confirm line goes back through bp, which passes the same --scratch list to every repo
        text += f"\n確認執行：bp cleanup {'--close-idle ' if close_idle else ''}--yes {token}"
    return rc, text


LAUNCH_KEYS = ("version", "cwd", "branch", "workspace", "pane", "agent", "repo_dir", "created", "explicit", "role")
CLEANUP_RETRY_MAX = 8  # back-off 1, 2, 4 … 60 minutes: the 8th try is about 2 hours after Done, then the reason stays


def remember_launch(d, t, ev):
    """launch.sh's started receipt: where the card's owner really works (herdr's returned worktree, not orch's cwd)."""
    r = ev.get("launch")
    if ev.get("src") != "launch" or ev.get("kind") != "started" or not isinstance(r, dict):
        return
    repo_dir = d.get("cfg", {}).get("repo_dir")
    cwd = r.get("cwd")
    if (
        not repo_dir
        or not ev.get("agent")
        or ev["agent"] != owner(t)
        or r.get("agent") != ev["agent"]
        or not isinstance(cwd, str)
        or cwd != ev.get("cwd")
        or not os.path.isabs(cwd)
        or r.get("repo_dir") != os.path.realpath(repo_dir)
    ):
        return
    t["launch"] = {k: r[k] for k in LAUNCH_KEYS if k in r}
    t["cwd"] = cwd
    t.pop("cleanup_pending", None)
    # Only a new errand launched with --cleanup-on-done may later have its own window closed automatically.
    if (
        r.get("version") == 1
        and r.get("created") is True
        and r.get("explicit") is True
        and r.get("role") == "errand"
        and str(r.get("agent", "")).startswith("errand")
    ):
        t["cleanup_on_done"] = dict(t["launch"])
    else:
        t.pop("cleanup_on_done", None)


def queue_cleanup_intent(t):
    """Done-time intent, saved in the same board write that makes the card Done, so tick can retry a blocked cleanup."""
    if t.get("keep") or t.get("cleanup_pending"):
        return
    r = t.get("cleanup_on_done") or t.get("launch")
    r = r if isinstance(r, dict) else {}
    path = r.get("cwd") or t.get("cwd")
    if not isinstance(path, str) or not os.path.isabs(path):
        return  # nothing durable to retry; the immediate cleanup still runs once
    t["cleanup_pending"] = {
        "cwd": path,
        "branch": r.get("branch"),
        "workspace": r.get("workspace"),
        "retry_at": time.time() + 60,
        "attempts": 0,
        "why": "Done；等待收尾",
    }


def cleanup_sh(*cmd):
    """cleanup-merged.sh bounds every check and command itself; an outer cap could kill a removal half-way.
    Its per-item progress (stderr) goes straight to our stderr; stdout is the JSON/text result."""
    try:
        r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=None, text=True, check=False)
    except OSError as e:
        return subprocess.CompletedProcess(cmd, 1, "", f"cleanup 啟動失敗：{type(e).__name__}")
    r.stderr = ""
    return r


def cleanup_finished(d, path, branch, workspace, repo=None):
    """True only when the checkout, its local branch and its herdr window are all confirmed gone."""
    try:
        if os.path.exists(path):
            return False
        if branch:
            refs = sh("git", "-C", repo or d["cfg"]["repo_dir"], "for-each-ref", "--format=%(objectname)",
                      "refs/heads/" + branch, timeout=10)
            if refs.returncode != 0 or refs.stdout.strip():
                return False
        ws = TERMINAL.list_workspaces(timeout=10)
        windows = json.loads(ws.stdout)["result"]["workspaces"] if ws.returncode == 0 else None
        if not isinstance(windows, list):
            return False
        return not any(
            (workspace and w.get("workspace_id") == workspace)
            or (w.get("worktree") or {}).get("checkout_path") == path
            for w in windows
        )
    except (OSError, ValueError, KeyError, TypeError):
        return False  # unknown is pending, never success


def set_pending(board, k, pending, orch_edit=False):
    """Write (or with None drop) a Done card's pending record; a card no longer Done, or kept, has none."""
    with Board(board, orch_edit=orch_edit) as current:
        row = next((x for x in current["tasks"] if x["k"] == k), None)
        if row is None:
            return False
        if pending is None or row["s"] != "done" or row.get("keep"):
            row.pop("cleanup_pending", None)
            return False
        row["cleanup_pending"] = pending
        return True


def clean_card(board, k, retry=False, orch_edit=False):
    """A card reached Done (or its retry is due): clean_card_once with a durable per-card pending record.
    Success clears it; blocked or unknown keeps it for tick (back-off, at most CLEANUP_RETRY_MAX tries).
    A card kept with `move … done --keep` is never touched."""
    d = load(board)
    t = next((x for x in d["tasks"] if x["k"] == k), None)
    if t is None or t["s"] != "done" or t.get("keep"):
        return ""
    old = t.get("cleanup_pending") if isinstance(t.get("cleanup_pending"), dict) else {}
    receipt = t.get("cleanup_on_done") or t.get("launch")
    receipt = receipt if isinstance(receipt, dict) else {}
    path = receipt.get("cwd") or t.get("cwd") or old.get("cwd")
    tracked = (
        bool(d["cfg"].get("repo_dir"))
        and d["cfg"].get("auto_cleanup") != "off"
        and isinstance(path, str)
        and os.path.isabs(path)
    )
    if tracked and os.path.exists(path):
        kind, top, main = checkout_kind(path, cache={})  # fresh: a failed lookup must not be reused
        if kind == "main":
            tracked = False  # the main checkout is never cleaned, so never retried
        elif kind == "linked":
            path = top
            old = dict(old, repo=main)
        # kind "" (lookup failed or not a checkout) stays pending: unknown is retried, never dropped
    if not tracked:
        if old:
            set_pending(board, k, None, orch_edit=orch_edit)
        return clean_card_once(board, k, retry=retry)
    branch = receipt.get("branch") or old.get("branch")
    workspace = receipt.get("workspace") or old.get("workspace")
    if not branch and os.path.isdir(path):
        r = sh("git", "-C", path, "symbolic-ref", "--quiet", "--short", "HEAD", timeout=5)
        branch = r.stdout.strip() if r.returncode == 0 else None
    attempts = int(old.get("attempts") or 0) + 1
    pending = dict(old, cwd=path, branch=branch, workspace=workspace, attempts=attempts,
                   retry_at=time.time() + min(60 * 2 ** (attempts - 1), 3600))
    # Written before any side effect: an interrupted attempt is retried, never forgotten.
    if not set_pending(board, k, pending, orch_edit=orch_edit):
        return ""
    message = clean_card_once(board, k, retry=retry)
    complete = cleanup_finished(load(board), path, branch, workspace, old.get("repo"))
    pending["why"] = message or "歸屬／資源狀態未知，待 orch 核對"
    if attempts >= CLEANUP_RETRY_MAX and not complete:
        pending["stopped"] = True
        pending["why"] += f"（已試 {attempts} 次，停止自動重試；要再試就 bp move {kid(t)} done）"
        message = pending["why"]
    set_pending(board, k, None if complete else pending, orch_edit=orch_edit)
    if retry and not complete and old.get("why") == pending["why"]:
        return ""  # same reason as last time: keep it on the card, don't flood the log every retry
    return message


def retry_cleanup_pending(board):
    """Called by sync/tick (outside the board lock): at most one due card per round, no extra process or daemon."""
    d = load(board)
    if not d["cfg"].get("repo_dir") or d["cfg"].get("auto_cleanup") == "off":
        return []
    now_ts = time.time()
    ready = sorted(
        (
            t
            for t in d["tasks"]
            if t["s"] == "done"
            and not t.get("keep")
            and isinstance(t.get("cleanup_pending"), dict)
            and not t["cleanup_pending"].get("stopped")
            and (t["cleanup_pending"].get("retry_at") or 0) <= now_ts
        ),
        key=lambda t: t["cleanup_pending"].get("retry_at") or 0,
    )
    if not ready:
        return []
    t = ready[0]
    try:
        text = clean_card(board, t["k"], retry=True)
    except Exception as e:  # never retried again by itself: one log line, not one per tick
        why = f"補收出錯（{type(e).__name__}），已停止自動重試；要再試就 bp move {kid(t)} done"
        set_pending(board, t["k"], dict(t["cleanup_pending"], stopped=True, why=why))
        text = f"{kid(t)} {why}"
    return [text] if text else []


def cleanup_installed():
    return os.path.exists(os.path.join(HERE, "cleanup-merged.sh"))


def release_one(board, c, close_idle):
    """Save the worker's results on every open card, then give back its pane and worktree. Returns (what was done, why kept)."""
    d = load(board)
    saved = {}
    try:
        for k in c["cards"]:
            t = next(x for x in d["tasks"] if x["k"] == k)
            saved[k] = result_gate.save_worker(d, t, c["path"])
    except (OSError, ValueError, KeyError, TypeError, StopIteration) as e:
        return "", f"結果保存失敗：{e}"
    with Board(board) as current:
        for row in current["tasks"]:
            if row["k"] in saved:
                row.setdefault("worker_saved", {})[c["path"]] = saved[row["k"]]
    orch_pane = d["cfg"].get("orch_pane")
    cmd = ["bash", os.path.join(HERE, "cleanup-merged.sh"), "--repo", c["repo"], "--board", board, "--json",
           "--only", c["path"], "--release", c["path"]]
    cmd += ["--close-idle"] if close_idle else []
    cmd += ["--keep-pane", orch_pane] if orch_pane else []
    r = cleanup_sh(*cmd)
    try:
        plan = json.loads(r.stdout)
        kept = [x["why"] for x in plan["keep"]]
        if not plan.get("token"):
            return "", "；".join(kept) or "清理計畫是空的"
        res = json.loads(cleanup_sh(*cmd, "--yes", plan["token"]).stdout)
    except ValueError:
        return "", f"清理沒跑成：{(r.stderr or r.stdout).strip()[-120:]}"
    if res["failed"] or os.path.exists(c["path"]):
        return "", "；".join(res["failed"]) or "目錄還在"
    # The reported file now lives only in the archive: point the card there.
    with Board(board) as current:
        for row in current["tasks"]:
            ref = str(row.get("res_path") or "")
            if row["k"] in saved and release_workers.inside(ref, c["path"]):
                row["res_path"] = os.path.join(os.path.dirname(saved[row["k"]]), os.path.relpath(ref, c["path"]))
    return "；".join(res["done"]), ""


def release_step(board):
    """sync/tick, outside the board lock: at most one worker per round; one that must stay is retried hourly, its reason in bp check."""
    d = load(board)
    mode = d["cfg"].get("auto_cleanup", "safe")
    if not d["cfg"].get("repo_dir") or mode == "off" or not cleanup_installed():
        return []
    listed = herdr_agents()
    if listed is None:
        return []
    now_ts = time.time()
    found = release_workers.candidates(d, listed, release_workers.last_events(events_file(d)), now_ts, checkout_kind)
    known = d["_seen"].get("release", {})
    due = next((c for c in found if known.get(c["path"], {}).get("at", 0) + release_workers.RELEASE_RETRY_S <= now_ts), None)
    done, why = release_one(board, due, close_idle=mode == "full") if due else ("", "")
    with Board(board) as current:
        rows = current["_seen"].setdefault("release", {})
        for path in [p for p in rows if p not in {c["path"] for c in found}]:
            rows.pop(path)  # no longer waiting: gone, picked up again, or the card moved on
        if due and done:
            rows.pop(due["path"], None)
            add_log(current, f"放掉 {'、'.join(due['agents'])}（{'、'.join('K' + str(k) for k in due['cards'])}）：{done}")
        elif due:
            rows[due["path"]] = {"at": now_ts, "why": why, "who": "、".join(due["agents"])}
    return [done] if done else []


def pane_plan(d, listed=None, now_ts=None):
    """Idle panes that can be closed now, from the idle clock tick keeps in _seen.idle_panes (none before tick ran)."""
    listed = herdr_agents(unnamed=True) if listed is None else listed
    if not listed:
        return []
    events = release_workers.last_events(events_file(d))
    keep = {d["cfg"]["orch_pane"]} if d["cfg"].get("orch_pane") else set()
    idle = {p: v for p, v in d["_seen"].get("idle_panes", {}).items() if isinstance(v, dict)}
    return release_workers.idle_panes(d, listed, idle, events, now_ts or time.time(), checkout_kind, keep, board_repos(d))


def close_idle_pane(c):
    """(closed, why not). Looks again first: an unreadable screen may hide background work, so it is never closed."""
    listed = herdr_agents(unnamed=True)
    if listed is None:
        return False, "herdr 沒回應"
    now_row = next((a for a in listed if a.get("pane_id") == c["pane"]), None)
    if now_row is None:
        return True, ""  # already gone
    if (now_row.get("agent_status") not in ("idle", "done") or (now_row.get("name") or "") != c["name"]
            or now_row.get("state_change_seq") != c.get("seq")):
        return False, "pane 狀態變了（計畫之後又動過）"
    background = pane_background(c["pane"])
    if background is False:
        return False, "讀不到 pane 畫面，看不出背景有沒有東西在跑"
    if background:
        return False, "背景還有東西在跑（shell、monitor 或 subagent）"
    r = TERMINAL.close_pane(c["pane"], timeout=20)
    if getattr(r, "returncode", 1):
        return False, f"關 pane 失敗：{(getattr(r, 'stderr', '') or '').strip()[:120]}"
    again = herdr_agents(unnamed=True)
    if again is None or any(a.get("pane_id") == c["pane"] for a in again):
        return False, "關 pane 尚未確認完成"
    return True, ""


def idle_pane_step(board):
    """sync/tick, outside the board lock: keep each pane's idle clock; under auto_cleanup=full close at most one pane that
    is due (a pane with no card only outside a main checkout). The rest are listed in bp check, and bp cleanup closes them."""
    d = load(board)
    mode = d["cfg"].get("auto_cleanup", "safe")
    if mode == "off":
        return []
    listed = herdr_agents(unnamed=True)
    if listed is None:
        return []
    now_ts = time.time()
    idle = release_workers.track_idle(d["_seen"].get("idle_panes", {}), listed, now_ts)
    d["_seen"]["idle_panes"] = idle
    due = pane_plan(d, listed, now_ts)
    closed, why = None, ""
    pick = next((c for c in due if c["auto"]), None) if mode == "full" else None
    if pick:
        ok, why = close_idle_pane(pick)
        closed = pick if ok else None
    with Board(board) as current:
        current["_seen"]["idle_panes"] = {p: v for p, v in idle.items() if not closed or p != closed["pane"]}
        current["_seen"]["idle_due"] = [
            f"閒置 pane {c['name'] or c['pane']}（{short(c['cwd'])}，{c['why']}）可以關"
            + ("" if c["auto"] and mode == "full" else "：bp cleanup 看計畫")
            + (f"；這輪沒關成：{why}" if pick and c is pick and not closed else "")
            for c in due if not closed or c is not closed]
        if closed:
            add_log(current, f"關閒置 pane {closed['name'] or closed['pane']}：{closed['why']}")
    return [closed["pane"]] if closed else []


def herdr_repo_roots():
    """Repos with a herdr window but no card: their old worktrees get a reminder too, never a cleanup."""
    if os.environ.get("ORCH_FAKE_AGENTS"):
        return []  # a test's fixture board must never walk the real repos
    r = TERMINAL.list_workspaces(timeout=10)
    try:
        windows = json.loads(r.stdout)["result"]["workspaces"]
        return [os.path.realpath(w["worktree"]["repo_root"]) for w in windows if (w.get("worktree") or {}).get("repo_root")]
    except (ValueError, KeyError, TypeError):
        return []


def orphan_step(board):
    """Hourly, outside the board lock: the git calls behind `孤兒 worktree` lines, which bp check then only reads."""
    d = load(board)
    now_ts = time.time()
    if not d["cfg"].get("repo_dir") or now_ts - d["_seen"].get("orphan_wt_at", 0) < release_workers.ORPHAN_SCAN_S:
        return
    listed = herdr_agents()
    if listed is None:
        return
    events = release_workers.last_events(events_file(d))
    repos = board_repos(d)
    repos += [r for r in herdr_repo_roots() if r not in repos]
    lines = release_workers.orphans(d, listed, repos, now_ts, short, events, cleanable=board_repos(d))
    with Board(board) as current:
        current["_seen"]["orphan_wt_at"] = now_ts
        current["_seen"]["orphan_wt"] = lines


def release_problems(d):
    """Why finished workers keep their pane and worktree, and worktrees nobody needs. An open PR is the normal case, not a problem."""
    out = []
    for path, row in sorted(d["_seen"].get("release", {}).items()):
        if "open PR" not in row.get("why", ""):
            out.append(f"{row.get('who', '小弟')} 做完了，{short(path)} 沒放掉：{row.get('why', '原因不明')}")
    return out + list(d["_seen"].get("orphan_wt", [])) + list(d["_seen"].get("idle_due", []))


def orphan_reminder(d):
    """Read-only, at most once a day per board (date in _seen): never kills, never schedules anything."""
    if not cleanup_installed():
        return []
    today = datetime.now(TPE).strftime("%Y-%m-%d")
    if d["_seen"].get("orphan_day") == today:
        return []
    d["_seen"]["orphan_day"] = today
    r = sh(sys.executable, os.path.join(HERE, "orphan_candidates.py"), "--json", timeout=30)
    try:
        data = json.loads(r.stdout)
    except (ValueError, TypeError):
        data = {}
    if not isinstance(data, dict) or data.get("status") != "ok":
        return [("soon", "孤兒程序候選檢查沒跑成：狀態未知（不是 0 個），沒有 kill")]
    if not data.get("count"):
        return []
    return [
        (
            "soon",
            f"孤兒程序候選 {data['root_count']} 組／{data['count']} 個（超過 6 小時、父程序已不在；只提醒，沒有 kill）："
            "跑 scripts/orphan_candidates.py 看前 10 組分類",
        )
    ]


def clean_card_once(board, k, retry=False):
    """One cleanup attempt for a Done card: close its idle agents' herdr workspaces, remove their worktrees + branches.
    Card-level rules here; every file-level check (PR merged by its head, clean tree, nothing unpushed, agent not
    working or unfinished, never the main checkout or a remote branch) is cleanup-merged.sh's, run with --only."""
    d = load(board)
    t = next((x for x in d["tasks"] if x["k"] == k), None)
    if t is None or t["s"] != "done":
        return ""
    try:
        result_gate.verify_saved(d, t)
    except (OSError, ValueError, KeyError, TypeError) as e:
        return f"{kid(t)} 沒收：結果未保存／hash 不符：{e}"
    repo_dir = d["cfg"].get("repo_dir")
    if not repo_dir:
        return f"{kid(t)} 沒收：沒有設定 repo_dir"
    if not cleanup_installed():
        return f"{kid(t)} 沒收：沒裝 cleanup 功能"
    if d["cfg"].get("auto_cleanup") == "off":
        return f"{kid(t)} 沒收：auto_cleanup=off（要收就 bp cleanup）"
    live = agents(d)
    if live is None:
        return f"{kid(t)} 沒收：herdr 沒回應，看不出小弟還在不在跑"
    names = split_a(t)
    busy = [n for n in names if (live.get(n) or {}).get("st") == "working"]
    if busy:
        return f"{kid(t)} 沒收：卡上 {'、'.join(busy)} 還在跑"
    waiting = []
    for n in prs_of(t):
        if pr_state(t, n) not in ("merged", "closed"):
            v = closed_pr(
                d["repo"], n
            )  # a manual move may come before the next sync saw the merge
            if not v or v["state"] == "OPEN":
                waiting.append(f"#{n}")
    if waiting:
        return f"{kid(t)} 沒收：PR {'、'.join(waiting)} 還沒 merge"
    paths, notes = [], []
    orch_pane = d["cfg"].get("orch_pane")
    # agents() leaves orch's own pane out, so look at the raw list: never a worktree orch itself sits in
    orch_cwds = [
        x.get("cwd") or ""
        for x in herdr_agents() or []
        if orch_pane and x.get("pane_id") == orch_pane
    ]
    for n in names or [""]:
        a = live.get(n) if n else None
        other = active_cards(d, n) if n else []
        if other:
            notes.append(f"{n} 還在 {kid(other[0])} 工作")
            continue
        cwd = (a or {}).get("cwd") or (t.get("cwd") if len(names) <= 1 else "")
        if not cwd or not os.path.isdir(cwd):
            continue  # agent and worktree already gone
        co, top, _ = checkout_kind(cwd)
        if co != "linked":
            notes.append(
                f"{n or kid(t)} 在主 checkout，不動"
                if co == "main"
                else f"{short(cwd)} 不是 git worktree"
            )
            continue
        if any(c == top or c.startswith(top + "/") for c in orch_cwds):
            notes.append(f"{short(top)} 有 orch 自己的 pane")
            continue
        if top not in paths:
            paths.append(top)
    receipt = None if prs_of(t) else t.get("cleanup_on_done")  # with a PR it is cleaned like any PR card
    if receipt:
        if not isinstance(receipt, dict) or not receipt.get("cwd"):
            return f"{kid(t)} 沒收：缺完整 launch receipt"
        paths = [receipt["cwd"]]  # the errand's own checkout; also finishes an interrupted branch removal
    done_txt, kept = [], []
    by_repo = {}
    for p in paths:
        # A checkout of another repo is invisible to the board repo's `git worktree list`; ask its own repo.
        main = checkout_kind(p)[2] if os.path.isdir(p) else ""
        by_repo.setdefault(main or repo_dir, []).append(p)
    for repo, group in by_repo.items():
        cmd = [
            "bash",
            os.path.join(HERE, "cleanup-merged.sh"),
            "--repo",
            repo,
            "--board",
            board,
            "--json",
        ]
        if receipt:
            cmd += ["--owned-card", kid(t), "--close-idle"]  # launch.sh --cleanup-on-done: its own window only
        elif not retry or d["cfg"].get("auto_cleanup") == "full":
            cmd.append("--close-idle")  # an explicit/PR-rule Done closes idle workspaces; a retry only under full
        if orch_pane:
            cmd += ["--keep-pane", orch_pane]
        for p in group:
            cmd += ["--only", p] + ([] if prs_of(t) else ["--scratch", p])
        r = cleanup_sh(*cmd)
        try:
            plan = json.loads(r.stdout)
        except ValueError:
            return f"{kid(t)} 沒收：清理計畫沒跑成（{(r.stderr or r.stdout).strip()[-120:]}）"
        kept += [f"{short(x['path'])}：{x['why']}" for x in plan["keep"]]
        if plan.get("token"):
            r = cleanup_sh(*cmd, "--yes", plan["token"])
            try:
                res = json.loads(r.stdout)
                done_txt, kept = done_txt + res["done"], kept + res["failed"]
            except ValueError:
                kept.append(f"執行失敗：{(r.stderr or r.stdout).strip()[-120:]}")
    parts = []
    if done_txt:
        parts.append("收掉：" + "；".join(done_txt))
    if kept or notes:
        parts.append("沒收：" + "；".join(kept + notes))
    return f"{kid(t)} " + ("，".join(parts) if parts else "沒有要收的 pane 或 worktree")


def auto_cleanup(d, board=None):
    """After a card reaches Done: dry run; with auto_cleanup=safe|full also run the confirmed plan."""
    mode = d["cfg"].get("auto_cleanup", "safe")
    if not d["cfg"].get("repo_dir") or not cleanup_installed():
        return ""  # cleanup is not set up for this board
    rc, text = cleanup(d, close_idle=(mode == "full"), board=board)
    m = re.search(r"--yes (\w+)", text)
    items = len(re.findall(r"(?m)^ \d+\. ", text))
    if not m:
        d["_seen"]["cleanup"] = ""
        return "" if rc == 0 else f"清理 dry-run 沒跑成：{text[-200:]}"
    if mode in ("safe", "full"):
        rc, done = cleanup(d, yes=m.group(1), close_idle=(mode == "full"), board=board)
        d["_seen"]["cleanup"] = ""
        add_log(d, f"自動清理 {items} 項（{mode}）" + ("" if rc == 0 else "，有失敗"))
        return f"自動清理（{mode}）：" + (done.splitlines() or [""])[0]
    d["_seen"]["cleanup"] = f"{items} 項可清，bp cleanup 看計畫（auto_cleanup=off）"
    return f"清理計畫 {items} 項（沒有執行；bp cleanup 看、bp cleanup --yes {m.group(1)} 執行）"


