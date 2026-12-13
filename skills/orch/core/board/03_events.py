# ---------- events (agents report here; see orch_events.py) ----------


def events_file(d):
    p = d["cfg"].get("events") or os.environ.get("ORCH_EVENTS")
    if not p and d["cfg"].get("repo_dir"):
        p = os.path.join(d["cfg"]["repo_dir"], ".orch", "events.jsonl")
    return p


def active_cards(d, agent):
    """Not-done cards that list this agent, the one it reported on most recently first."""
    hits = [t for t in d["tasks"] if agent and agent in split_a(t) and t["s"] != "done"]
    return sorted(
        hits, key=lambda t: str((t.get("ev") or {}).get("ts", "")), reverse=True
    )


def owner(t):
    names = split_a(t)
    return names[0] if names else ""


def foreign_event(d, ev):
    """The event comes from a checkout of another repo, so its PR number is not a number in d["repo"].
    git decides, not a path prefix: the board repo's own worktrees can live outside repo_dir. A checkout already gone counts as ours."""
    cwd, repo_dir = ev.get("cwd"), d["cfg"].get("repo_dir")
    if not (cwd and isinstance(cwd, str) and repo_dir):
        return False
    top = orch_events.main_checkout(cwd)
    return bool(top) and os.path.realpath(top) != os.path.realpath(repo_dir)


def card_for_event(d, ev):
    """(card, why): the card the event says, unless it is Done and the agent has a live card; why explains a redirect.
    A Done card with no live card for the agent comes back as is: the caller wakes orch instead of dropping the event."""
    agent, named = ev.get("agent", ""), None
    m = re.fullmatch(r"K(\d+)", str(ev.get("card") or ""))
    if m:
        named = next((t for t in d["tasks"] if t["k"] == int(m.group(1))), None)
    if named and named["s"] != "done":
        return named, ""
    live = active_cards(d, agent)
    if live:
        return live[0], (f"{ev['card']} 已完成，改記到 {kid(live[0])}" if named else "")
    if named:
        return named, ""
    if ev.get("pr") and not foreign_event(d, ev):
        t = card_of_pr(d, int(ev["pr"]))
        if t and t["s"] != "done":
            return t, ""
    return None, ""


def apply_event(d, ev, wake, logs):
    """Record every event and wake orch; the waiter batches changes through SETTLE.
    No event moves a card to Done: that is orch (bp move) or the PR rule in pr_rule()."""
    kind = ev.get("kind")
    t, why = card_for_event(d, ev)
    who = ev.get("agent") or "?"
    summ = ev.get("summary", "")
    level = orch_events.LEVEL.get(kind)
    if t is None:
        if level:
            wake.append(
                (
                    level,
                    f'事件對不到卡：{who} {kind}「{summ}」→ bp add prog "<標題>" "<一句話>" --a {who}',
                )
            )
        return
    if kind == "loop":
        # The turn hook's own line, not the agent reporting: never the card's ev, flag or helper list.
        stuck_watch.loop_wake(d, t, who, summ, status_line(d, t), wake)
        return
    if t["s"] == "done":
        # A completed card must not silently swallow its agent's subsequent events.
        wake.append(
            (
                "now",
                f'{kind} {label(t)} 已完成，但 {who} 還在動作：「{summ}」→ 新工作就 bp add prog "<標題>" "<一句話>" --a {who}，'
                f"不是就叫它停",
            )
        )
        logs.append(f"{who} 對已完成的 {label(t)} 送了 {kind}")
        return
    if why:
        logs.append(f"{who} 的 {kind}：{why}")
    if ev.get("agent") and ev["agent"] not in split_a(t) and ev["agent"] != "orch":
        t["a"] = ",".join(split_a(t) + [ev["agent"]])
    is_owner = bool(ev.get("agent")) and ev["agent"] == owner(t)
    t["ev"] = {k: ev.get(k) for k in ("kind", "stage", "summary", "ts") if ev.get(k)}
    if ev.get("agent") and ev["agent"] != owner(t):
        t["ev"]["agent"] = ev["agent"]
    before = d["_seen"].get("stall_reports", {}).get(kid(t), {}).get(who, {}).get("kind")
    quiet = kind == "idle-unreported" and quiet_idle(before, ev)
    if not quiet:  # a quieted stop keeps the final report as the agent's last, so the stall alarm stays right
        remember_stall_report(d, t, ev)
    note_other_repo_links(d, t, ev)
    stuck_watch.remember(d, t["k"], ev)
    remember_launch(d, t, ev)
    link = str(ev.get("result_link", ""))
    if ev.get("agent") and (ev.get("cwd") or is_local_result(link)):
        source = {
            "agent": ev["agent"],
            "cwd": ev.get("cwd", ""),
            "result": link if is_local_result(link) else "",
        }
        if source not in t.setdefault("result_sources", []):
            t["result_sources"].append(source)
    if re.match(r"^https?://", link, re.I):
        t["l"] = link
        if str(t.get("flag", "")).startswith("做完了，但沒有結果連結"):
            t.pop("flag")
    elif is_local_result(link):
        t["res_path"] = link
    if kind in ("started", "stage", "done", "pr-open", "waiting"):
        t.pop("flag", None)
    if ev.get("agent") in split_a(t) and kind in ("started", "stage", "blocked", "question"):
        t.pop(
            "odone", None
        )  # work resumed on the card (owner or a later helper): an earlier owner done no longer counts for the PR rule
    if ev.get("stage"):
        t["stage_ev"] = ev["stage"]
    if kind in ("started", "stage", "waiting"):
        if t["s"] in ("todo", "backlog"):
            t["s"] = "prog"
            if kind == "started":
                logs.append(f"開始：{label(t)}")
        # started/stage need nothing from orch; waiting means the agent stopped with only progress reported.
        wake.append(("now" if kind == "waiting" else "log", f"{kind} {status_line(d, t)} | {who}：{summ}"))
    elif kind in ("blocked", "question"):
        if t.get("review_request") or t.get("review_question"):
            t["review_suspended"] = {"kind": kind, "summary": summ, "at": ev.get("ts") or orch_events.now_iso(), "agent": who}
        if t["s"] in ("backlog", "todo", "rev"):
            t["s"] = "prog"
        t["flag"] = f"有問題要回：{summ}"
        logs.append(f"{who} 有問題要回：{label(t)}")
        wake.append(("now", f"{kind} {status_line(d, t)} | {who}：{summ}"))
    elif kind == "pr-open":
        n = int(ev["pr"]) if ev.get("pr") else None
        hint = ""
        if n and foreign_event(d, ev):
            # Attached, the board would track the same number in d["repo"], and that PR's merge could close this card.
            hint = f"（#{n} 是別的 repo 的 PR，看板不追它的狀態，送審時查）"
            remember_other_repo_pr(t, ev, n)
            n = None
        if n and n not in prs_of(t):
            other = card_of_pr(d, n)
            if is_owner and ev.get("card") and not other:
                t["prs"] = (
                    prs_of(t) + [n]
                )  # the card's own agent named this card and this PR: an explicit attachment
            else:
                hint = (
                    f"（#{n} 已在 {label(other)}）"
                    if other
                    else f"（#{n} 沒掛上：不是負責人回報的；要掛就 bp set {kid(t)} pr={n}）"
                )
        if n in prs_of(t):
            if t["s"] in ("todo", "backlog"):
                t["s"] = "prog"
            recompute_card(d, t)  # opening/repeating a PR is not a user review request
            logs.append(f"PR 待 orch 確認 CI／審查：{label(t)}（#{n}）")
        still_open = [m for m in prs_of(t) if m != n and pr_state(t, m) not in ("merged", "closed")]
        if n and still_open:
            hint += ("（這張卡已有開著的 PR " + "、".join(f"#{m}" for m in still_open)
                     + "：建議想一下能不能併進同一張；PR 大不一定是分開的理由，審查可以照模組分段看）")
        wake.append(("now", f"pr-open {status_line(d, t)} | {who}：{summ}{hint}"))
    elif kind == "done":
        # "rest": the 尚餘 scope line report.sh read from the agent's status file. Older events and bp's own have none.
        left = None
        if "rest" in ev and not orch_events.rest_done(ev["rest"]):
            left = phone_text(str(ev["rest"] or "").strip()) or "狀態檔沒寫尚餘 scope"
        # "status": 做完／做完但有疑慮／卡住／缺資料. Stuck or missing context is not the end of the card.
        status = str(ev.get("status") or "")
        stuck = status in ("卡住", "缺資料")
        if left is None:
            if is_owner:
                if stuck:
                    t.pop("odone", None)
                else:
                    t["odone"] = ev.get("ts") or now()
                if "rest" in ev:
                    t["rest"] = "無"
        else:
            if is_owner:
                t.pop("odone", None)  # not really done: the PR rule must not close the card on this report
            if ev.get("rest"):
                t["rest"] = left[:200]
            if t["s"] == "rev":
                t["s"] = "prog"
                recompute_card(d, t)
            logs.append(f"{who} 回報做完但尚餘 scope 不是無：{label(t)} 留進行中")
        if not has_result(t):
            t["flag"] = "做完了，但尚未提供結果"
        needs = ev.get("needs", "")
        nxt = {"無": "bp move {k} done"}.get(
            needs, "這一輪好了；整張卡都好才送 In Review（bp rev-check {k}），否則留進行中"
        )
        if left is not None:
            shown = left[:60].replace("{", "{{").replace("}", "}}")  # nxt goes through str.format below
            nxt = (f"尚餘 scope 不是「無」（{shown}），卡留進行中：派下一步把它做完，或範圍真的變了就請小弟"
                   "把尚餘 scope 改成 無 重新回報；不要移 In Review 或 Done")
        if stuck:
            if t["s"] == "rev":
                t["s"] = "prog"
                recompute_card(d, t)
            nxt = f"小弟回報「{status}」：先看它卡在哪、缺什麼，回它或派人補；卡留進行中"
        if status and status != "做完":
            extra = "｜".join(f"{name}：{phone_text(str(ev[k]))[:80]}" for k, name in (("verify", "驗證"), ("risk", "風險"))
                             if ev.get(k))
            summ = f"【{status}】{summ}" + (f"（{extra}）" if extra else "")
        logs.append(f"{who} 做完{'' if is_owner else '一輪'}：{label(t)}")
        wake.append(
            (
                "now",
                f"done {status_line(d, t)} | {who}{'' if is_owner else '（幫手）'}：{summ} → {nxt.format(k=kid(t))}",
                {
                    "kind": "done",
                    "agent": who,
                    "card": kid(t),
                    "ev_ts": ev.get("ts", ""),
                },
            )
        )
        pr_rule(d, t, logs, wake)
    elif kind == "idle-unreported":
        t["flag"] = f"停了沒回報：{summ}"
        # Every unreported stop of work wakes orch, repeats and follow-up work included. Only a turn nobody prompted
        # (a background job's notice, idle compaction) right after a final report rides the next batch instead.
        wake.append(("soon" if quiet else "now", f"idle-unreported {status_line(d, t)} | {who}：{summ}"))


def note_other_repo_links(d, t, ev):
    """PR links of other repos in a report (pr, summary, result link) join the card's xprs, so the updater tracks them."""
    text = " ".join(str(ev.get(k) or "") for k in ("pr", "summary", "result_link", "verify"))
    found = [f"{r}#{n}" for r, n in rev_gate.PR_URL.findall(text) if r.lower() != str(d.get("repo", "")).lower()]
    if found:
        known = [x for x in str(t.get("xprs") or "").split(",") if x]
        t["xprs"] = ",".join(dict.fromkeys(known + found))


def remember_other_repo_pr(t, ev, n):
    """So move … rev can check it. Taken from the checkout's origin; a clone with an odd remote is corrected with bp set xprs=."""
    r = sh("git", "-C", str(ev.get("cwd") or "."), "remote", "get-url", "origin", timeout=5)
    m = re.search(r"github\.com[:/]([\w.-]+/[\w.-]+?)(?:\.git)?$", r.stdout.strip()) if r.returncode == 0 else None
    if m:
        known = [x for x in str(t.get("xprs") or "").split(",") if x]
        t["xprs"] = ",".join(dict.fromkeys(known + [f"{m.group(1)}#{n}"]))


def pr_rule(d, t, logs, wake):
    """The only automatic move to Done: every PR attached to the card is merged, and either the card's owner reported
    done or the card is pr-only (pronly=1). All PRs merged or closed without that: one hint to orch per PR set."""
    ns = prs_of(t)
    if t["s"] == "done" or t.get("review_suspended") or not ns:
        return
    states = [pr_state(t, n) for n in ns]
    if any(s not in ("merged", "closed") for s in states):
        return
    sig = ",".join(f"{n}:{s}" for n, s in zip(ns, states))
    # A series card with a helper still at work has scope left .
    live = d.get("_live") or {}
    busy = any(live.get(a.strip(), {}).get("st") in ("working", "blocked") for a in str(t.get("a") or "").split(","))
    # A done whose status file still listed scope left (rest= not 無) is not the end of the card either.
    unfinished = bool(str(t.get("rest") or "").strip()) and not orch_events.rest_done(t.get("rest"))
    if (all(s == "merged" for s in states) and (t.get("odone") or t.get("pronly")) and not busy and not unfinished
            and not user_action_requested(t)):
        try:
            prepare_done(d, t)
        except SystemExit as e:
            t["flag"] = str(e)
            if d["_seen"].setdefault("result_gate", {}).get(str(t["k"])) != str(e):
                wake.append(("now", str(e)))
                d["_seen"]["result_gate"][str(t["k"])] = str(e)
            return
        t["s"] = "done"
        t["w"] = now("%m-%d")
        for k in ("ci", "sz", "gen", "on", "draft", "do_auto", "flag", "wait_auto"):
            t.pop(k, None)
        put_first_done(d, t)
        logs.append(
            f"完成：{label(t)}（PR {'、'.join('#' + str(n) for n in ns)} 都已 merge）"
        )
        d["_seen"]["cleanup_due"] = True
        queue_cleanup_intent(t)
        d["_seen"].setdefault("clean_cards", []).append(t["k"])
        return
    hinted = d["_seen"].setdefault("pr_hint", {})
    if hinted.get(str(t["k"])) == sig:
        return
    hinted[str(t["k"])] = sig
    closed = [f"#{n}" for n, s in zip(ns, states) if s == "closed"]
    why = (
        "還沒有負責小弟的 done" if not closed else f"{'、'.join(closed)} 是關閉沒 merge"
    )
    if unfinished and not closed:
        why = f"尚餘 scope：{phone_text(str(t['rest']))[:40]}"
    wake.append(
        (
            "now",
            f"pr-merged {label(t)} 的 PR 都已 merge 或關閉（{why}）：要不要移 Done → bp move {kid(t)} done，"
            f"還有後續就留著",
        )
    )


def read_events(d, wake, logs):
    path = events_file(d)
    if not path:
        return 0
    seen = d["_seen"]
    if (
        seen.get("ev_path") != path
    ):  # a new events file starts from its current end: old lines are history, not news
        start = (
            os.path.getsize(path)
            if os.path.exists(path) and not os.environ.get("ORCH_EVENTS_REPLAY")
            else 0
        )
        seen["ev_path"], seen["ev_off"] = path, start
    evs, seen["ev_off"] = orch_events.read(path, seen.get("ev_off", 0))
    for ev in evs:
        apply_event(d, ev, wake, logs)
    return len(evs)


