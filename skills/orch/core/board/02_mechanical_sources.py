# ---------- mechanical sources ----------


def ci_label(roll):
    runs = list(roll or [])
    if not runs:
        return "CI 尚未確認"
    concl = {str(c.get("conclusion") or c.get("state") or "").upper() for c in runs}
    if concl & {
        "FAILURE",
        "ERROR",
        "STALE",
        "TIMED_OUT",
        "STARTUP_FAILURE",
        "CANCELLED",
        "ACTION_REQUIRED",
    }:
        return "CI 紅"  # an already failed check is not hidden by another check still running
    statuses = {str(c.get("status") or "COMPLETED").upper() for c in runs}
    pending = {"QUEUED", "IN_PROGRESS", "WAITING", "REQUESTED", "PENDING"}
    if statuses - pending - {"COMPLETED"}:
        return "CI 尚未確認"
    if concl & {"PENDING", "EXPECTED"} or statuses & pending:
        return "CI 跑中"
    if concl <= {"SUCCESS", "NEUTRAL", "SKIPPED"} and concl - {"SKIPPED"}:
        return "CI 綠"
    return "CI 尚未確認"  # unknown/new upstream values must never look green or ready for release


def is_automation(pr):
    a = pr.get("author") or {}
    return (
        bool(a.get("is_bot"))
        or str(a.get("login", "")).startswith("app/")
        or str(a.get("login", "")).endswith("[bot]")
    )


def in_scope(pr, me):
    """Board scope (user rule): the user's own or assigned PRs; never drafts or automation."""
    if pr.get("isDraft") or is_automation(pr):
        return False
    return (pr.get("author") or {}).get("login") == me or any(
        x.get("login") == me for x in pr.get("assignees") or []
    )


def gh_me(d):
    if not d.get("me"):
        r = FORGE.whoami()
        if not r.returncode:
            d["me"] = r.stdout.strip()
    return d.get("me", "")


def open_prs(repo, cache=None):
    """Open PRs by number, or None when GitHub could not be read. With cache (a json path in the watch dir) only the
    PRs whose head or review changed, or whose checks are not settled, are fetched in full; see open_prs_cached."""
    try:
        if os.environ.get(
            "ORCH_FAKE_PRS"
        ):  # offline fixtures, never fall through to the network
            with open(os.environ["ORCH_FAKE_PRS"]) as f:
                return {p["number"]: p for p in json.load(f)}
        if cache:
            return open_prs_cached(repo, cache)
        r = FORGE.pr_list(repo, "open", "100", PR_FIELDS)
        return None if r.returncode else {p["number"]: p for p in json.loads(r.stdout)}
    except (OSError, ValueError, KeyError, TypeError):
        return None


def pr_cache(board):
    return wfile(board, "pr-cache.json")


CHECK_PENDING = {"QUEUED", "IN_PROGRESS", "WAITING", "REQUESTED", "PENDING", "EXPECTED"}
PR_NO_CHECKS_GRACE = 300  # seconds after a new head during which "no checks yet" still means CI may not have started


def checks_running(roll):
    """True while any check has not reached a final state; completed (success, failure, skipped, cancelled…) is final."""
    return any(str(c.get("status") or "COMPLETED").upper() in CHECK_PENDING
               or ("conclusion" not in c and str(c.get("state") or "").upper() in CHECK_PENDING)
               for c in roll or [])


def heavy_stale(old, light, head_age=None):
    """True when the cached files/checks/merge state of a PR may no longer hold: its head, review, base or draft
    changed, a check is still running, it has no checks within PR_NO_CHECKS_GRACE of a new head, or its merge state
    is UNKNOWN. Final checks (skipped, cancelled, failed, none after the grace) are not stale: a PR that stays that
    way must not push every tick into a full list. A re-run of a red check shows on the next full list."""
    if not old or any(old.get(k) != light.get(k) for k in ("headRefOid", "reviewDecision", "baseRefName", "isDraft")):
        return True
    roll = old.get("statusCheckRollup")
    if checks_running(roll) or (not roll and head_age is not None and head_age < PR_NO_CHECKS_GRACE):
        return True
    return str(old.get("mergeStateStatus") or "UNKNOWN").upper() == "UNKNOWN"


def open_prs_cached(repo, path):
    """Every tick: one light list (no files, checks or merge state). The heavy fields are fetched per PR only where
    heavy_stale says so; a full list runs when the cache is empty or older than PR_FULL_EVERY, when a PR left the open
    set (a merge moves main, so every merge state may change), or when more than PR_HEAVY_MAX PRs need refreshing."""
    snap = read_json(path)
    mine = snap.get("repo") == repo
    old = {int(k): v for k, v in (snap.get("prs") or {}).items()} if mine else {}
    head_at = (snap.get("head_at") or {}) if mine else {}  # {number: [head, first seen]}
    now_s = time.time()

    def age(n, p):
        seen = head_at.get(str(n))
        return now_s - seen[1] if seen and seen[0] == p.get("headRefOid") else None

    full = not old or now_s - float(snap.get("full_at") or 0) >= PR_FULL_EVERY
    if not full:
        r = FORGE.pr_list(repo, "open", "100", PR_LIGHT)
        if r.returncode:
            return None
        light = {p["number"]: p for p in json.loads(r.stdout)}
        stale = [n for n, p in light.items() if heavy_stale(old.get(n), p, age(n, p))]
        full = bool(set(old) - set(light)) or len(stale) > PR_HEAVY_MAX
    if full:
        r = FORGE.pr_list(repo, "open", "100", PR_FIELDS)
        if r.returncode:
            return None
        prs = {p["number"]: p for p in json.loads(r.stdout)}
        full_at = now_s
    else:
        fresh = {}
        if stale:
            from concurrent.futures import ThreadPoolExecutor

            with ThreadPoolExecutor(max_workers=len(stale)) as pool:
                views = dict(zip(stale, pool.map(lambda n: FORGE.pr_view(n, repo, ",".join(PR_HEAVY)), stale)))
            if any(r.returncode for r in views.values()):
                return None
            fresh = {n: json.loads(r.stdout) for n, r in views.items()}
        prs = {n: {**p, **{k: (fresh.get(n) or old[n]).get(k) for k in PR_HEAVY}} for n, p in light.items()}
        full_at = float(snap.get("full_at") or 0)
    heads = {str(n): (head_at[str(n)] if age(n, p) is not None else [p.get("headRefOid"), now_s]) for n, p in prs.items()}
    write_json(path, {"repo": repo, "at": now_s, "full_at": full_at, "prs": prs, "head_at": heads})
    return prs


def recent_prs(repo, path):
    """The last tick's PRs when they are at most PR_SNAPSHOT_FRESH seconds old (bp check), else None."""
    snap = read_json(path)
    if snap.get("repo") != repo or time.time() - float(snap.get("at") or 0) > PR_SNAPSHOT_FRESH:
        return None
    return {int(k): v for k, v in (snap.get("prs") or {}).items()}


def closed_pr(repo, n):
    try:
        fake = os.environ.get("ORCH_FAKE_PRS")
        if fake:
            if not os.path.exists(fake + ".closed"):
                return None
            with open(fake + ".closed") as f:
                return json.load(f).get(str(n))
        r = FORGE.pr_view(n, repo, PR_FIELDS)
        return None if r.returncode else json.loads(r.stdout)
    except (OSError, ValueError, KeyError, TypeError):
        return None


def pr_size(pr):
    code = gen = 0
    for f in pr.get("files") or []:
        n = f.get("additions", 0) + f.get("deletions", 0)
        if GENERATED.search(f.get("path", "")):
            gen += n
        else:
            code += n
    return code, gen


def parse_status(text):
    out = {}
    lines = text.splitlines()
    for i, line in enumerate(lines):
        m = re.match(r"(stage|summary|pr):\s*(.*)", line)
        if m and m.group(1) not in out:
            v = m.group(2).strip()
            if v in ("|", ">") and i + 1 < len(lines):
                v = lines[i + 1].strip()
            out[m.group(1)] = v
    return out


def shared_section(text, name):
    """Shared checkouts keep one status.md with a `## <task>` section per agent and a time | stage | summary table."""
    key = re.sub(r"[^a-z0-9]", "", name.lower())
    best = None
    for sec in re.split(r"(?m)^## ", text)[1:]:
        head = sec.split("\n", 1)[0]
        if key and key in re.sub(r"[^a-z0-9]", "", head.lower()):
            rows = [
                r
                for r in sec.splitlines()
                if r.startswith("|") and not re.match(r"\|\s*[-:]", r)
            ]
            if len(rows) > 1:
                cells = [c.strip() for c in rows[-1].strip("|").split("|")]
                if len(cells) >= 3:
                    best = {"stage": cells[1], "summary": cells[2], "when": cells[0]}
    return best or {}


def md5(path):
    try:
        return (
            hashlib.md5(open(path, "rb").read()).hexdigest()[:8]
            if os.path.getsize(path)
            else ""
        )
    except OSError:
        return ""


_CHECKOUT_CACHE = {}


def checkout_kind(cwd, cache=None):
    """('main'|'linked'|'', toplevel, main checkout path); intentional process cache."""
    cache = _CHECKOUT_CACHE if cache is None else cache
    if cwd not in cache:
        r = sh(
            "git",
            "-C",
            cwd,
            "rev-parse",
            "--path-format=absolute",
            "--git-dir",
            "--git-common-dir",
            "--show-toplevel",
            timeout=10,
        )
        parts = r.stdout.split() if not r.returncode else []
        cache[cwd] = (
            (
                "main" if parts[0] == parts[1] else "linked",
                parts[2],
                os.path.dirname(parts[1]),
            )
            if len(parts) == 3
            else ("", cwd, "")
        )
    return cache[cwd]


def herdr_agents(unnamed=False):
    """Named agents (unnamed=True: every agent pane, the helpers a PM opened without a name too); None when herdr fails."""
    if os.environ.get(
        "ORCH_FAKE_AGENTS"
    ):  # tests: a JSON file shaped like `herdr agent list`
        return io_read_json(os.environ["ORCH_FAKE_AGENTS"])["result"]["agents"]
    r = TERMINAL.list_agents(timeout=20)
    try:
        return [a for a in json.loads(r.stdout)["result"]["agents"] if unnamed or a.get("name")]
    except (ValueError, KeyError, TypeError):
        return None


# Claude's status line under the prompt: "1 shell, 1 monitor", and one "◯ <type>  <task>" row per running subagent.
BG_COUNT = re.compile(r"\b\d+\s+(?:shells?|monitors?|subagents?|(?:local |background )?agents?|background tasks?)\b")
BG_AGENT_ROW = re.compile(r"^\s*◯\s+\S")
BG_SHELLS = re.compile(r"\d+\s+shells?")  # left-open shells (a dev server, a watch): not work that should block review
ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")


def pane_background(pane):
    """herdr's idle/done sees only the foreground turn; background shells, monitors and subagents keep the agent busy.
    Returns "work" (subagents, monitors, background tasks), "shells" (only left-open shells) or "" (nothing)."""
    try:
        r = TERMINAL.read(pane, source="visible", timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        return False
    if r.returncode:
        return False
    lines = ANSI.sub("", r.stdout).splitlines()
    prompt = max((i for i, line in enumerate(lines) if line.lstrip().startswith("❯")), default=None)
    if prompt is None:
        return ""
    below = lines[prompt + 1:]
    if any(BG_AGENT_ROW.match(x) for x in below):
        return "work"
    found = [m.group(0) for x in below for m in BG_COUNT.finditer(x)]
    if not found:
        return ""
    return "shells" if all(BG_SHELLS.fullmatch(f) for f in found) else "work"


def agents(d):
    listed = herdr_agents()
    if listed is None:
        return None
    on_cards = {n for t in d["tasks"] if t["s"] != "done" for n in split_a(t)}
    own_pane = d["cfg"].get("orch_pane")
    listed = [
        a
        for a in listed
        if a.get("name") and a.get("name") != "orch" and a.get("pane_id") != own_pane
    ]
    per_cwd = Counter(a.get("cwd") for a in listed)
    # herdr's idle/done misses background work; read those panes at once instead of one after another.
    look = [a.get("pane_id") or a["name"] for a in listed
            if a.get("agent_status", "?") in ("idle", "done") and a.get("agent") == "claude" and a["name"] in on_cards]
    # Same for each checkout's git probe: fill checkout_kind's process cache in parallel before the loop reads it.
    cwds = sorted({a.get("cwd") or "" for a in listed} - set(_CHECKOUT_CACHE))
    busy = {}
    if look or cwds:
        from concurrent.futures import ThreadPoolExecutor

        with ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(checkout_kind, cwds))
            busy = {p: bg for p, bg in zip(look, pool.map(pane_background, look)) if bg}
    out = {}
    for a in listed:
        n, cwd = a["name"], a.get("cwd") or ""
        shared = per_cwd[cwd] > 1
        co, top, main = checkout_kind(cwd)
        info, misplaced = {}, ""
        own = os.path.join(cwd, ".orch", f"status-{n}.md")
        common = os.path.join(cwd, ".orch", "status.md")
        in_main = (
            os.path.join(main, ".orch", f"status-{n}.md")
            if main and co == "linked"
            else ""
        )
        if os.path.exists(own):
            info = parse_status(open(own).read())
        elif os.path.exists(common):
            text = open(common).read()
            info = (
                parse_status(text)
                if not shared and re.search(r"(?m)^stage:", text)
                else shared_section(text, n)
            )
        elif in_main and os.path.exists(in_main):
            info, misplaced = (
                parse_status(open(in_main).read()),
                in_main,
            )  # read it anyway; check tells orch to fix the brief
        qown = os.path.join(cwd, ".orch", f"questions-{n}.md")
        q = (
            md5(qown)
            if os.path.exists(qown)
            else ("" if shared else md5(os.path.join(cwd, ".orch", "questions.md")))
        )
        m = re.search(r"/pull/(\d+)", info.get("pr", ""))
        st = a.get("agent_status", "?")
        bg = busy.get(a.get("pane_id") or n, "") if st in ("idle", "done") else ""
        if bg and a.get("agent") == "claude" and n in on_cards:
            st = "working"
        out[n] = {
            "st": st,
            "shells_only": bg == "shells",  # only shells left open; shells_after_done() decides whether review waits
            "bg": str((a.get("tokens") or {}).get("orch_stage", "")).endswith("-bg"),
            "stage": info.get("stage", ""),
            "sum": info.get("summary", "")[:70],
            "pr": int(m.group(1)) if m else None,
            "q": q,
            "pane": a.get("pane_id", ""),
            "cwd": cwd,
            "kind": a.get("agent", ""),
            "co": co,
            "top": top,
            "main": main,
            "misplaced": misplaced,
        }
    return out


def sync_usage(d):
    if os.environ.get("ORCH_FAKE_USAGE"):
        r = subprocess.CompletedProcess(
            [], 0, open(os.environ["ORCH_FAKE_USAGE"]).read(), ""
        )
    elif os.path.exists(os.path.join(HERE, "usage.sh")):
        r = sh("bash", os.path.join(HERE, "usage.sh"), timeout=90)
    else:  # the usage feature is not installed
        return [], []
    got, err, err_kinds, dflt = {}, {}, {}, {}
    num = lambda x: None if x in ("n/a", None) else float(x.rstrip("%"))
    for line in r.stdout.splitlines():
        m = re.match(
            r"(\S+) 5h=(n/a|[\d.]+%)(?: \(reset ([^)]+)\))? week=(n/a|[\d.]+%)(?: \(reset ([^)]+)\))?(?: note=(.*))?$",
            line,
        )
        if m:
            got[m.group(1)] = dict(
                h5=num(m.group(2)),
                r5=m.group(3) or "",
                wk=num(m.group(4)),
                rw=m.group(5) or "",
                note=m.group(6) or "",
            )
            continue
        m = re.match(
            r"(\S+) month=(n/a|[\d.]+%)(?: \(reset ([^)]+)\))?(?: note=(.*))?$", line
        )
        if m:
            got[m.group(1)] = dict(
                mo=num(m.group(2)), rm=m.group(3) or "", note=m.group(4) or ""
            )
            continue
        m = re.match(
            r'(\S+) default model="([^"]*)" effort="([^"]*)"(?: launch="([^"]*)")?',
            line,
        )
        if m:
            dflt[m.group(1)] = dict(
                model=m.group(2) or "未知",
                effort=m.group(3) or "未知",
                launch=m.group(4) or "",
            )
            continue
        m = re.match(
            r"(\S+) error (expired|auth|ratelimit|network|timeout|missing|parse|other) (.*)",
            line,
        )
        if m:
            err[m.group(1)] = m.group(3).strip()
            err_kinds[m.group(1)] = m.group(2)
            continue
        m = re.match(r"(\S+) error (.*)", line)  # old usage.sh: english reason only
        if m:
            err[m.group(1)] = "讀取失敗（" + m.group(2).strip()[:40] + "）"
    for u in d["usage"]:
        src = USAGE_SRC.get(u["n"], u["n"])
        if src in dflt:
            u["def"] = dflt[src]
        if src in got:
            for k in ("h5", "r5", "wk", "rw", "mo", "rm", "note"):
                u.pop(k, None)
            u.update(
                {
                    k: v
                    for k, v in got[src].items()
                    if v not in ("", None) or k in ("h5", "wk", "mo")
                },
                ok=now(),
            )
            u.pop("err", None)
            u.pop("err_kind", None)
        else:
            u["err"] = err.get(
                src, "usage.sh 沒有這個工具的資料" if r.stdout else "usage.sh 沒有回應"
            )
            u["err_kind"] = err_kinds.get(src, "other")
    d["_seen"]["usage_at"] = datetime.now(TPE).timestamp()
    unknown = [
        u["n"]
        for u in d["usage"]
        if (u.get("def") or {}).get("model", "未知") == "未知"
        or (u.get("def") or {}).get("effort", "未知") == "未知"
    ]
    auto_ask(
        d,
        "usage-default",
        "確認",
        f"用量區 {'、'.join(unknown)} 讀不到預設 model 或 effort，先顯示「未知」；要我派人查它的設定檔嗎？"
        if unknown
        else "",
    )
    return sorted(got), sorted(err)


def auto_ask(d, tag, kind, text):
    """One machine-owned attention item per tag: created, updated, or removed (text == '')."""
    cur = next((a for a in d["asks"] if a.get("auto") == tag), None)
    if not text:
        if cur:
            d["asks"].remove(cur)
        return
    if cur:
        cur["t"] = text
    else:
        d["asks"].append(
            {"h": d["next_h"], "k": CHIP[kind], "t": text, "auto": tag, "at": now()}
        )
        d["next_h"] += 1


