# ---------- sync ----------


STALL_AFTER = 10 * 60
REV_WORKING_S = 3 * 60  # an In Review card falls back only after work lasts this long (idle compaction is shorter)
STALL_REPORTED = ("done", "blocked", "question", "waiting", "idle-unreported", "pr-open")  # pr-open waits on review
IDLE_AFTER_REPORT = ("done", "blocked", "question")  # final reports a quiet, unprompted turn may follow


def quiet_idle(before, ev):
    """True only for a turn the hook saw start without a prompt, right after a done/question/blocked from the same
    agent. Unknown (no prompted field: codex, an old hook) is never quiet."""
    return before in IDLE_AFTER_REPORT and ev.get("prompted") is False


def remember_stall_report(d, t, ev, historical=False):
    """Keep each participant's report; the card's single ev field can be overwritten by helpers."""
    n, kind = ev.get("agent"), ev.get("kind")
    if (not n or n not in split_a(t)
            or kind not in (*STALL_REPORTED, "started", "stage")):
        return
    reports = d["_seen"].setdefault("stall_reports", {}).setdefault(kid(t), {})
    reports[n] = {"kind": kind, "ts": ev.get("ts", "")}
    stalls = d["_seen"].setdefault("agent_stalls", {})
    if not historical and kind in ("started", "stage"):
        # Work can resume and stop between two herdr samples. A progress report also rearms it.
        stalls.pop(n, None)
    elif not historical:
        # Any report ends the stop already alerted; a herdr working blip alone does not.
        stalls.get(n, {}).pop("sent", None)


def seed_stall_reports(d):
    """On installation, read old reports once without replaying events or changing their cursor."""
    seen, path = d["_seen"], events_file(d) or ""
    if seen.get("stall_reports_path") == path:
        return
    seen["stall_reports_path"] = path
    seen["stall_reports"], seen["agent_stalls"] = {}, {}
    cards = {kid(t): t for t in d["tasks"]}
    if path:
        history, _ = orch_events.read(path)
        for ev in history:
            if not isinstance(ev, dict):
                continue
            # Historical reports naming a Done card must not be redirected onto a new assignment.
            t = cards.get(ev.get("card")) if ev.get("card") else card_for_event(d, ev)[0]
            if t:
                remember_stall_report(d, t, ev, historical=True)
    for t in d["tasks"]:
        reports = seen["stall_reports"].get(kid(t), {})
        ev = t.get("ev") or {}
        n = ev.get("agent") or owner(t)
        if n not in reports:
            remember_stall_report(d, t, {**ev, "agent": n}, historical=True)
        if t.get("odone"):
            remember_stall_report(
                d, t, {"agent": owner(t), "kind": "done", "ts": t["odone"]}, historical=True
            )


def seed_started(d):
    """Once per events file: open rounds (started without done/pr-open) for the overtime check, without replaying."""
    seen, path = d["_seen"], events_file(d) or ""
    if seen.get("started_at_path") == path:
        return
    seen["started_at_path"], seen["started_at"] = path, {}
    if not path:
        return
    cards = {kid(t): t for t in d["tasks"]}
    history, _ = orch_events.read(path)
    for ev in history:
        if isinstance(ev, dict):
            t = cards.get(ev.get("card")) if ev.get("card") else card_for_event(d, ev)[0]
            if t:
                stuck_watch.remember(d, t["k"], ev)


def stall_cards(d, n):
    return [t for t in d["tasks"] if t["s"] == "prog" and n in split_a(t)]


def stall_identity(cards, a):
    return [sorted(kid(t) for t in cards), a.get("pane", ""), a.get("cwd", "")]


def reset_stall_work(d, live):
    """Observe resumptions BEFORE consuming events: a done arriving in this tick must still count."""
    if live is None:
        return
    states = d["_seen"].setdefault("agent_stalls", {})
    for n, state in list(states.items()):
        a, cards = live.get(n), stall_cards(d, n)
        if not a or not cards:
            states.pop(n)
            continue
        changed = state["identity"] != stall_identity(cards, a)
        resumed = a["st"] == "working" and state["st"] != "working" and not state.get("sent")
        if changed or resumed:
            states.pop(n)
            for t in cards:
                reports = d["_seen"]["stall_reports"].get(kid(t), {})
                # A done outlives a working blip (Claude's idle compaction); new work brings its own report.
                if changed or reports.get(n, {}).get("kind") != "done":
                    reports.pop(n, None)


def stall_screen_error(n, a):
    """Read only at alert time; never copy arbitrary screen text, paths or secrets into the wake."""
    try:
        r = TERMINAL.read(a.get("pane") or n, timeout=5)
        if r.returncode:
            return ""
        screen = ANSI.sub("", r.stdout)
        for pattern, reason in (
            (r"\bmodel\s+is\s+at\s+capacity\b", "model is at capacity"),
            (r"\brate[\s_-]+limit\b", "rate limit"),
            (r"\busage[\s_-]+limit\b", "usage limit"),
        ):
            if re.search(pattern, screen, re.I):
                return reason
    except (OSError, subprocess.TimeoutExpired):
        pass
    return ""


def stalled_agent_wakes(d, live, wake):
    if live is None:
        return  # events-only ticks and failed lists cannot confirm a stopped agent
    states = d["_seen"].setdefault("agent_stalls", {})
    clock = time.time()
    for n, a in live.items():
        cards = stall_cards(d, n)
        if not cards:
            continue
        state = states.setdefault(
            n, {"identity": stall_identity(cards, a), "st": a["st"]}
        )
        state["st"] = a["st"]
        if a["st"] not in ("idle", "done") or a.get("bg"):
            state.pop("since", None)
            if a["st"] != "working":
                state.pop("sent", None)
            continue
        since = state.setdefault("since", clock)
        if state.get("sent") or clock - since <= STALL_AFTER:
            continue
        unreported = [
            t for t in cards
            if d["_seen"]["stall_reports"].get(kid(t), {}).get(n, {}).get("kind")
            not in STALL_REPORTED
        ]
        if not unreported:
            continue
        reason = stall_screen_error(n, a)
        text = f"停住 {int((clock - since) // 60)} 分鐘沒回報"
        if reason:
            text += f"；畫面顯示 {reason}"
        labels = '、'.join(label(t) for t in unreported)
        wake.append(("now", f"idle-unreported {labels} | {n}：{text}"))
        state["sent"] = True


def refresh_pr(d, t, prs, logs, wake, checked_at=None):
    """Confirm each PR, then derive the whole card BEFORE composing any wake text."""
    checked_at = int(time.time() * 1000) if checked_at is None else checked_at
    head_of = {p.get("headRefName"): n for n, p in prs.items()}
    st, ci, facts = (
        t.setdefault("prst", {}),
        t.setdefault("prci", {}),
        t.setdefault("prfacts", {}),
    )
    news, complete = [], True
    for n in prs_of(t):
        key = str(n)
        p = prs.get(n)
        if p is None and st.get(key) in ("merged", "closed"):
            continue  # immutable completion cache; absent checked_at stays explicitly unknown on the page
        p = p if p is not None else closed_pr(d["repo"], n)
        if not p or p.get("state") not in ("OPEN", "MERGED", "CLOSED"):
            facts.setdefault(key, {})["error"] = "本次未能確認"
            complete = False
            continue
        old_state, old_ci = st.get(key), ci.get(key, "")
        st[key] = {"OPEN": "open", "MERGED": "merged", "CLOSED": "closed"}[p["state"]]
        facts[key] = {
            "head": p.get("headRefOid"),
            "draft": bool(p.get("isDraft")),
            "review": p.get("reviewDecision") or "UNKNOWN",
            "merge_state": p.get("mergeStateStatus") or "UNKNOWN",
            "checked_at": checked_at,
        }
        if st[key] == "open":
            lab = ci_label(p.get("statusCheckRollup"))
            ms = p.get("mergeStateStatus")
            if ms == "DIRTY" or (ms == "UNKNOWN" and "有衝突" in old_ci):
                lab = (lab + "，" if lab else "") + "有衝突"
            if lab:
                ci[key] = lab
            else:
                ci.pop(key, None)
            if lab and "CI 紅" in lab and "CI 紅" not in old_ci:
                news.append(("ci-red", n))
            if lab and "CI 尚未確認" in lab and old_ci == "CI 綠":
                news.append(("ci-unconfirmed", n))
            if lab and "有衝突" in lab and "有衝突" not in old_ci:
                if merge_bound(d, t):
                    news.append(("conflict", n))
                else:  # resolved at merge time: recorded, nobody woken
                    logs.append(f"#{n} 有衝突（{label(t)} 還沒送審，合併前再解）")
        else:
            ci.pop(key, None)
            if st[key] != old_state:
                rest = [
                    f"#{x}"
                    for x in prs_of(t)
                    if st.get(str(x)) not in ("merged", "closed")
                ]
                logs.append(
                    f"#{n} {'已 merge' if st[key] == 'merged' else '已關閉'}（{label(t)}"
                    + (f"，還剩 {'、'.join(rest)}）" if rest else "）")
                )
    if not ci:
        t.pop("prci", None)
    for k in ("ci", "sz", "gen", "on", "draft"):
        t.pop(k, None)
    t["ci"] = aggregate_ci(t)
    n = primary_pr(t)
    p = prs.get(n) if n else None
    if p:
        code, gen = pr_size(p)
        t["sz"] = code
        if gen:
            t["gen"] = gen
        on = head_of.get(p.get("baseRefName"))
        if on:
            t["on"] = on
        if p.get("isDraft"):
            t["draft"] = True
    recompute_card(d, t)
    t["do_auto"] = card_facts(d, t)["action"]
    for kind, n in news:
        wake.append(("log" if kind == "ci-unconfirmed" else "now", f"{kind} #{n} {status_line(d, t)}"))
    return complete


def other_repo_prs_of(d, t):
    """[(owner/repo, number)] of a card's PRs outside the board repo: xprs=owner/repo#N and PR links on the card."""
    return rev_gate.other_repo_prs(t, d.get("repo", ""))


def xpr_text(f):
    """One line for a PR in another repo, in the same words the board uses for its own PRs. Unknown never looks green."""
    if not f:
        return "尚未確認"
    if f.get("error") and not f.get("st"):
        return "讀取失敗"
    st = f.get("st")
    if st == "merged":
        text = "已合併"
    elif st == "closed":
        text = "已關閉（未合併）"
    elif st != "open":
        text = "查不到（repo 或號碼不對就 bp set Kn xprs=owner/repo#N）"
    else:
        parts = ["draft"] if f.get("draft") else []
        parts.append(f.get("ci") or "CI 尚未確認")
        merge = str(f.get("merge") or "UNKNOWN").upper()
        parts.append({"DIRTY": "有衝突", "BEHIND": "要同步 main", "CLEAN": "可合併"}.get(merge, "可否合併未確認"))
        text = "｜".join(parts)
    return text + ("｜讀取失敗，這是舊資料" if f.get("error") else "")


def other_repo_wanted(d):
    want = {}
    for t in d["tasks"]:
        if t["s"] != "done":
            for repo, n in other_repo_prs_of(d, t):
                want.setdefault(repo, set()).add(n)
    return want


def other_repo_lists(d, board):
    """{repo: open PRs or None} for every other repo named on a live card, the repos read in parallel."""
    repos = sorted(other_repo_wanted(d))
    if not repos:
        return {}
    from concurrent.futures import ThreadPoolExecutor

    def one(repo):
        slug = re.sub(r"[^A-Za-z0-9_.-]", "_", repo.lower())
        return open_prs(repo, cache=wfile(board, f"pr-cache-{slug}.json"))

    with ThreadPoolExecutor(max_workers=min(4, len(repos))) as pool:
        return dict(zip(repos, pool.map(one, repos)))


def other_repo_sync(d, board, wake, listed_by_repo=None):
    """PRs in other repos named on live cards: per repo one cached light list each tick (open_prs, the same cache as
    the board repo), a merged/closed lookup once per PR that left the open list, and on each card t["xprfacts"]
    {"owner/repo#N": facts}. A change worth orch's look (merged, closed, CI red/green, a conflict) rides the next batch."""
    want = other_repo_wanted(d)
    if listed_by_repo is None:
        listed_by_repo = other_repo_lists(d, board)
    closed = d["_seen"].setdefault("xpr_closed", {})
    logs, now_facts, checked = [], {}, int(time.time() * 1000)
    for repo, ns in sorted(want.items()):
        listed = listed_by_repo.get(repo)
        for n in sorted(ns):
            key = f"{repo}#{n}"
            if listed is None:
                now_facts[key] = {"error": "GitHub 讀取失敗", "checked_at": checked}
                continue
            p = listed.get(n)
            if p:
                closed.pop(key, None)
                now_facts[key] = {"st": "open", "ci": ci_label(p.get("statusCheckRollup")),
                                  "merge": str(p.get("mergeStateStatus") or "UNKNOWN").upper(),
                                  "draft": bool(p.get("isDraft")), "head": p.get("headRefOid"), "checked_at": checked}
                continue
            if key not in closed:
                info = closed_pr(repo, n)
                if isinstance(info, dict):
                    closed[key] = ("merged" if info.get("mergedAt") or info.get("state") == "MERGED"
                                   else "closed" if info.get("state") == "CLOSED" else "unknown")
            now_facts[key] = {"st": closed.get(key, "unknown"), "checked_at": checked}
    d["_seen"]["xpr_closed"] = {k: v for k, v in closed.items() if k in now_facts}
    for t in d["tasks"]:
        if t["s"] == "done":
            continue
        keys = [f"{r}#{n}" for r, n in other_repo_prs_of(d, t)]
        if not keys:
            t.pop("xprfacts", None)
            continue
        old = t.get("xprfacts") or {}
        new = {}
        for k in keys:
            f = now_facts.get(k, {})
            if f.get("error") and old.get(k):
                f = dict(old[k], error=f["error"])  # keep the last confirmed facts, marked old
            new[k] = f
            was = old.get(k)
            if was and not f.get("error") and xpr_text(was) != xpr_text(f):
                line = f"xpr {label(t)}：{k} {xpr_text(f)}"
                logs.append(line)
                if (f.get("st") in ("merged", "closed") or f.get("ci") in ("CI 紅", "CI 綠")
                        or f.get("merge") == "DIRTY"):
                    wake.append(("soon", line))
        t["xprfacts"] = new
    return logs


DEFAULT_BRANCHES = ("main", "master")


def merged_prs_by_head(d):
    """{head branch: merged PR} for the board repo's recent merges, newest first; {} when GitHub cannot be read."""
    fake = os.environ.get("ORCH_FAKE_PRS")
    try:
        if fake:  # offline fixtures, never fall through to the network
            if not os.path.exists(fake + ".merged"):
                return {}
            with open(fake + ".merged") as f:
                rows = json.load(f)
        else:
            r = FORGE.pr_list(d["repo"], "merged", "50", "number,headRefName,headRefOid,mergedAt")
            if r.returncode:
                return {}
            rows = json.loads(r.stdout)
    except (OSError, ValueError):
        return {}
    out = {}
    for p in rows:
        out.setdefault(p.get("headRefName"), p)
    return out


def merged_base_hints(d, prs, wake, logs):
    """A PR stacked on another PR's branch: after that PR is squash-merged, the stacked one still targets a branch
    whose work is already in main. Say so once, with the two commands that fix it. Only a hint: changing the base is
    a GitHub write, orch's or the worker's to make. GitHub is asked only while such a PR exists."""
    heads = {p.get("headRefName") for p in prs.values()}
    stacked = {n: p for n, p in prs.items()
               if p.get("baseRefName") and p["baseRefName"] not in DEFAULT_BRANCHES and p["baseRefName"] not in heads}
    told = d["_seen"].get("stack_hints", {})
    keep = {}
    merged = merged_prs_by_head(d) if stacked else {}
    for n, p in sorted(stacked.items()):
        m = merged.get(p["baseRefName"])
        if not m:
            continue
        key = f"{n}:{m['number']}"
        keep[key] = True
        if key in told:
            continue
        t = card_of_pr(d, n)
        where = label(t) if t else f"#{n}"
        q = shlex.quote  # branch names come from GitHub: quote them so the line pastes safely
        tip = str(m.get("headRefOid") or "")
        old_tip = tip[:12] if re.fullmatch(r"[0-9a-f]{40}", tip) else q(f"<#{m['number']} 合併時的 head>")
        branch = p.get("headRefName") or ""
        line = (f"stacked {where}：#{n} 的 base {q(p['baseRefName'])} 已在 #{m['number']} squash 合併，"
                f"要改 base 再 rebase：gh pr edit {n} --base main；分支上 "
                f"git fetch origin && git rebase --onto origin/main {old_tip} {q(branch) if branch else q('<分支>')} "
                "&& git push --force-with-lease")
        logs.append(f"#{n} 疊在已合併的 #{m['number']} 上，要改 base 到 main 並 rebase")
        wake.append(("soon", line))
    d["_seen"]["stack_hints"] = keep


def sync(d, prs, live, wake, herdr_poll=False, machine=False):
    me, events = gh_me(d) if prs is not None else d.get("me", ""), []
    seen = d["_seen"]
    first = "prs" not in seen and "agents" not in seen
    seed_stall_reports(d)
    seed_started(d)
    reset_stall_work(d, live)
    read_events(d, wake, events)
    if prs is not None:
        cycle_at = int(time.time() * 1000)
        complete = True
        for t in list(d["tasks"]):  # pr_rule may reorder the original when a card reaches Done
            if t["s"] == "done" or not prs_of(t):
                continue
            complete = refresh_pr(d, t, prs, events, wake, checked_at=cycle_at) and complete
            pr_rule(d, t, events, wake)
        source = d.setdefault("sources", {}).setdefault("github", {})
        source["attempt_at"] = cycle_at
        if complete:
            source["ok_at"] = source["attempt_at"]
            source.pop("error", None)
        else:
            source["error"] = "部分 PR 本次未能確認；不要依舊綠燈判斷"
        known = {n for t in d["tasks"] for n in prs_of(t)}
        old = set(seen.get("prs", []))
        for n, p in prs.items():
            if not first and n not in old and n not in known and in_scope(p, me):
                events.append(f"新 PR #{n}：{p['title'][:40]}（看板還沒有卡）")
                wake.append(
                    (
                        "soon",
                        f'new-pr #{n}「{p["title"][:40]}」不在看板：bp add prog "#{n} <標題>" "<一句話>" --pr {n}，或 bp ignore {n}',
                    )
                )
        seen["prs"] = sorted(prs)
        merged_base_hints(d, prs, wake, events)
    for t in d["tasks"]:
        recompute_card(d, t)
    if live is not None:
        old = seen.get("agents", {})
        by_agent = {}
        for n in live:
            cards = active_cards(d, n)
            if cards:
                by_agent[n] = cards[0]
        for n, a in live.items():
            t = by_agent.get(n)
            if t is not None:
                t["cwd"] = a["cwd"]
            prev = old.get(n)
            if first or prev == a["stage"] or not a["stage"]:
                continue
            what = label(t) if t else a["sum"][:30]
            line = status_line(d, t) if t else what
            # Final stages retain their detailed messages; Board also wakes on all other live-content changes.
            if a["stage"] == "done":
                events.append(f"{n} 做完：{what}")
                wake.append(("now", f"done {line} | {n}：{a['sum']}"))
            elif a["stage"] == "pr-open":
                events.append(f"{n} 開了 PR：{what}")
                wake.append(("now", f"pr-open {line} | {n}：{a['sum']}"))
            elif a["stage"] == "blocked":
                events.append(f"{n} 卡住，有問題要回：{what}")
                wake.append(("now", f"blocked {line} | {n}：{a['sum']}"))
        seen["agents"] = {n: a["stage"] for n, a in live.items()}
        d["_live"] = {
            n: {**{k: a[k] for k in ("st", "stage", "sum")}, "kind": a.get("kind", "")}
            for n, a in live.items()
            if n in by_agent
        }
        for t in d["tasks"]:
            if t["s"] == "prog":
                t["wait_auto"] = auto_wait(t, live)
                if not t["wait_auto"]:
                    t.pop("wait_auto")
            else:
                t.pop("wait_auto", None)
        stalled_agent_wakes(d, live, wake)
        stuck_watch.overtime_wakes(d, live, wake, label, split_a)
        if machine:  # the machine's load belongs to the board this machine runs on, not a test's board
            stuck_watch.load_wakes(d, wake)
        if herdr_poll:
            herdr_poll_wakes(d, live, wake)
        else:
            d["_seen"].pop("herdr_poll", None)
    for e in events:
        add_log(d, e)
    return events


HERDR_WHY = {
    "pane_exited": "pane 結束了",
    "pane_closed": "pane 被關掉了",
    "agent_left": "CLI 離開了 pane",
    "missing": "從 herdr agent list 消失了",
}


def herdr_wakes(d, alerts):
    """herdr alerts -> wake items, only for agents with a not-done card (an exit only for an In Progress card: closing
    an idle agent of a card in review is orch's own doing). A cursor/agy idle that reported since it started working
    is dropped: events.jsonl is the truth, herdr only says when to look."""
    out, evf = [], events_file(d)
    for a in alerts:
        n = a.get("name") or ""
        if n == "orch" or a.get("pane") == d["cfg"].get("orch_pane"):
            continue
        cards = [t for t in active_cards(d, n) if a["kind"] != "exited" or t["s"] == "prog"]
        if not cards:
            continue
        labels = "、".join(label(t) for t in cards)
        if a["kind"] == "blocked":
            out.append(("now", f"blocked {labels} | {n}：停在確認畫面 {dur(a.get('secs', 0))}（herdr）；"
                               f"先 herdr agent read {n} 看內容，放行前問 user"))
        elif a["kind"] == "idle":
            if evf and herdr_watch.reported_since(evf, n, a.get("worked")):
                continue
            out.append(("now", f"idle-unreported {labels} | {n}：{a.get('agent') or '?'} 停下 {dur(a.get('secs', 0))} 沒回報（herdr）"))
        elif a["kind"] == "exited":
            out.append(("now", f"pane-exited {labels} | {n}：{HERDR_WHY.get(a.get('why'), '結束了')}（herdr）"))
    return out


def herdr_poll_wakes(d, live, wake):
    """While herdr's event tap is down (or herdr_tap=off): the tap's rules on tick's 60 s agent list."""
    state = d["_seen"].setdefault("herdr_poll", {})
    clock, alerts, panes = time.time(), [], set()
    for n, a in live.items():
        if a.get("pane"):
            panes.add(a["pane"])
            herdr_watch.observe(state, a["pane"], n, a.get("kind") or "", a.get("st") or "unknown", clock)
    for pane in [p for p in state if p not in panes]:
        s = state.pop(pane)
        if s.get("name") not in live:
            alerts.append(herdr_watch.gone(pane, s, "missing"))
    wake += herdr_wakes(d, alerts + herdr_watch.due(state, clock))


def herdr_tap_ok(board):
    return herdr_watch.healthy(wfile(board, "herdr-tap.json"))


def start_herdr_tap(board):
    """The daemon's herdr subscriber (herdr_watch.Tap). Its alerts become wake items through herdr_wakes."""
    orch_pane = load(board)["cfg"].get("orch_pane")

    def on_alerts(alerts):
        queue_wake(board, herdr_wakes(load(board), alerts))

    def skip(pane, name):
        return name == "orch" or pane == orch_pane

    return herdr_watch.Tap(herdr_watch.socket_path(), on_alerts, health=wfile(board, "herdr-tap.json"),
                           skip=skip, log=lambda text: print(f"[{now()}] herdr-tap {text}", flush=True)).start()


def herdr_tap_step(board, d, start, tap):
    """Start or stop the daemon's tap to follow cfg herdr_tap (the stop switch works without a daemon restart)."""
    want = d["cfg"].get("herdr_tap", "on" if orch_home.feature_on("herdr-watch") else "off") != "off"
    if want and tap is None:
        tap = start(board)
        print(f"[{now()}] herdr tap start", flush=True)
    elif not want and tap is not None:
        tap.stop()
        tap = None
        print(f"[{now()}] herdr tap off (herdr_tap=off): tick polls herdr every 60 s", flush=True)
    return tap


def split_a(t):
    return [x.strip() for x in str(t.get("a", "")).split(",") if x.strip()]


def auto_do(t):
    ci = t.get("ci", "")
    if "CI 紅" in ci:
        return "CI 紅：決定要修還是關"
    if "有衝突" in ci:
        return "有衝突：要先 rebase 才能 merge"
    if "跑中" in ci:
        return "CI 跑完再看"
    if t.get("draft"):
        return "draft：決定要不要轉 ready"
    if t.get("on"):
        return f"看 diff；merge 要等 #{t['on']} 先 merge"
    return "看 diff，沒問題就說 merge"


def auto_wait(t, live):
    parts = []
    for n in split_a(t):
        a = live.get(n)
        if not a:
            continue
        if a["stage"] == "blocked" or a["q"]:
            parts.append(f"{n} 有問題要回")
    ci = t.get("ci", "")
    if "跑中" in ci:
        parts.append("等 CI")
    elif "CI 紅" in ci:
        parts.append("CI 紅")
    if "有衝突" in ci:
        parts.append("有衝突")
    if t.get("on"):
        parts.append(f"疊在 #{t['on']} 上")
    return "、".join(parts)


