# ---------- one source of current facts (CLI, wake text and page all use this) ----------


def parse_pr_numbers(items):
    try:
        ns = [
            int(n.strip().lstrip("#"))
            for item in items
            for n in item.split(",")
            if n.strip()
        ]
        if any(n <= 0 for n in ns):
            raise ValueError("PR must be positive")
        return list(dict.fromkeys(ns))
    except (TypeError, ValueError):
        sys.exit("PR 範圍請用正整數，例如 1134 1136 或 --prs 12,15；沒有寫入")


def active_lgtm(t):
    """Replay structured decisions only; legacy prose and GitHub APPROVED never grant permission."""
    active = {}
    for entry in t.get("lgtm", []):
        keys = [str(n) for n in entry.get("prs", [])]
        if entry.get("scope") == "result":
            keys = ["result"]
        for key in keys:
            if entry.get("op") == "grant":
                active[key] = entry
            elif entry.get("op") == "revoke":
                active.pop(key, None)
    if "result" in active and active["result"].get("result") != (
        t.get("l") or local_result(t)
    ):
        active.pop("result")  # a later result is not covered by an earlier acceptance
    return active


def user_lgtm(t):
    return {
        n: grant
        for n, grant in active_lgtm(t).items()
        if grant.get("by") == "user" and grant.get("source") and grant.get("at")
    }


def purpose_ask_view(d, ask):
    """Projection only. Local H, old heads and merge blockers are never edited here."""
    view: dict = dict(ask, _scope_state="current")
    if ask.get("purpose") == "lgtm" and d.get("sources", {}).get("github", {}).get("error"):
        text = "GitHub 讀取失敗，放行問題待 orch 核對｜原題：" + (ask.get("q") or ask.get("t", ""))
        view.update(t=text, k="待 orch 核對", _scope_state="unknown")
        if "q" in view:
            view["q"] = text
        return view
    if ask.get("purpose") != "lgtm" or not ask.get("prs") or not ask.get("heads"):
        return view
    card = next((t for t in d["tasks"] if kid(t) == ask.get("card")), None)
    if card is None:
        return view
    if card.get("review_suspended"):
        text = "新阻塞待 orch 處理，原放行問題已暫停｜原題：" + (ask.get("q") or ask.get("t", ""))
        view.update(t=text, k="待 orch 核對", _scope_state="unknown")
        if "q" in view:
            view["q"] = text
        return view
    current, stale, unknown = [], [], []
    timestamp = int(time.time() * 1000)
    for n in ask["prs"]:
        fact = (card.get("prfacts") or {}).get(str(n), {})
        checked, asked_at = fact.get("checked_at"), ask.get("purpose_checked_at")
        head, asked_head = fact.get("head"), ask["heads"].get(str(n))
        fresh = (
            isinstance(head, str)
            and isinstance(asked_head, str)
            and re.fullmatch(r"[a-f0-9]{40}", head)
            and re.fullmatch(r"[a-f0-9]{40}", asked_head)
            and isinstance(checked, (int, float))
            and not fact.get("error")
            and 0 <= timestamp - checked <= 300000
        )
        if fresh and head == asked_head:
            current.append(n)
        elif fresh and isinstance(asked_at, (int, float)) and 0 < asked_at <= checked:
            stale.append(n)
        else:
            unknown.append(n)
    original = ask.get("request_text") or ask.get("q") or ask.get("t", "")
    scope = lambda ns: "、".join(f"#{n}" for n in ns)
    if current:
        text = f"本次待確認 {scope(current)}｜{original}"
    else:
        text = (
            "舊版本問題待 orch 核對／清理（這道舊題目前不用你再答）"
            if stale and not unknown
            else "授權問題版本待 orch 確認，尚不能判定是否仍需你"
        )
        text += "｜原題：" + original
    if stale and current:
        text += f"；{scope(stale)} 是舊版範圍，待 orch 清理"
    if unknown and current:
        text += f"；{scope(unknown)} 版本尚未確認"
    view.update(
        t=text,
        _scope_state="current"
        if current
        else "stale"
        if stale and not unknown
        else "unknown",
        _current_prs=current,
        _stale_prs=stale,
        _unknown_prs=unknown,
    )
    if "q" in view:
        view["q"] = text
    if not current:
        view["k"] = "待 orch 核對"
    return view


def linked_asks(d, t):
    # Do NOT guess identity from prose or delete all asks when a release is answered.
    return [a for a in d["asks"] if a.get("card") == kid(t)]


def release_pending(t):
    req, approved = t.get("review_request") or {}, user_lgtm(t)
    return [
        n
        for n in req.get("prs", [])
        if n in prs_of(t)
        and str(n) not in approved
        and pr_state(t, n) not in ("merged", "closed")
    ]


def review_head_changed(t, n):
    submitted = (t.get("review_request") or {}).get("heads", {}).get(str(n))
    current = (t.get("prfacts") or {}).get(str(n), {}).get("head")
    return bool(submitted and current and submitted != current)


def review_action(d, t):
    if t.get("review_suspended"):
        return ""
    presentations = [purpose_ask_view(d, a) for a in linked_asks(d, t)]
    actions = [
        (a.get("q") or a.get("t", ""))
        for a in presentations
        if a.get("_scope_state") == "current"
    ]
    req = t.get("review_request") or {}
    if req.get("kind") == "release":
        ns = release_pending(t)
        # Known red/pending/draft PRs go back to orch; never ask the user to fix CI.
        ready = [
            n
            for n in ns
            if not d.get("sources", {}).get("github", {}).get("error")
            and (t.get("prci") or {}).get(str(n)) == "CI 綠"
            and not (t.get("prfacts") or {}).get(str(n), {}).get("error")
            and not (t.get("prfacts") or {}).get(str(n), {}).get("draft")
            and not review_head_changed(t, n)
        ]
        if ready:
            actions.insert(
                0,
                "放行 "
                + "、".join(f"#{n}" for n in ready)
                + ("；" + req["text"] if req.get("text") else ""),
            )
        elif ns and req.get("warned"):  # orch's call: shown to the user with what is not ready, not hidden
            actions.insert(0, "看 " + "、".join(f"#{n}" for n in ns) + "（orch 照指示送審，還沒好："
                           + "；".join(req["warned"]) + "）" + ("；" + req["text"] if req.get("text") else ""))
    elif req.get("kind") in ("question", "result"):
        actions.insert(0, req.get("text") or "看結果，確認是否接受")
    if t.get("review_question"):
        actions.insert(0, t["review_question"].get("text") or "請回答本次一般問題")
    return "；".join(x for x in actions if x)


def recompute_card(d, t):
    if t["s"] == "done":
        return
    if t.get("review_suspended"):
        t["s"] = "prog"
        return
    if t.get("review_request") or t.get("review_question") or t.get("lgtm"):
        ready = review_action(d, t) and has_result(t)
        # Never move a card INTO review while one of its agents works (a user to-do linked to a released card made the
        # tick move it to rev, rev_agent_sync move it back three minutes later and wake orch, again and again). A card
        # already in review keeps rev_agent_sync's blip tolerance.
        if ready and t["s"] != "rev" and rev_findings(d, t, pr_checks=False)[0]:
            return
        t["s"] = "rev" if ready else "prog"


def resume_review(t):
    if t.get("review_suspended"):
        require_orch_write("恢復暫停的送審")
        suspended = t.pop("review_suspended")
        if t.get("flag") == "有問題要回：" + suspended.get("summary", ""):
            t.pop("flag")
        if (t.get("ev") or {}).get("kind") in ("blocked", "question"):
            t["ev"]["resolved_at"] = orch_events.now_iso()
        if t.get("stage_ev") in ("blocked", "question"):
            t.pop("stage_ev")


def request_review(d, t, kv):
    if kv.get("resume"):
        if not (t.get("review_request") or t.get("review_question")):
            sys.exit("沒有原送審可恢復；請明示新的送審範圍")
        resume_review(t)
        if "do" in kv:
            update_review_text(t, kv["do"])
        return
    ns = prs_of(t)
    scope = parse_pr_numbers([str(kv.get("review-prs", ""))]) or ns
    if any(n not in ns for n in scope):
        sys.exit("送審範圍有不在這張卡的 PR")
    kind = "question" if kv.get("question") else "release" if ns else "result"
    request = {
        "kind": kind,
        "prs": scope,
        "text": kv.get("do", ""),
        "heads": {
            str(n): (t.get("prfacts") or {}).get(str(n), {}).get("head") for n in scope
        },
        "at": orch_events.now_iso(),
        "by": "orch",
    }
    warned = t.pop("_rev_warned", None)
    if warned:
        request["warned"] = warned  # orch sent it although these were not ready: the user is told what is missing
    resume_review(t)
    if kind == "question" and (t.get("review_request") or {}).get("kind") in ("release", "result"):
        t["review_question"] = request  # independent question never replaces an existing release scope
    else:
        t["review_request"] = request


def withdraw_review(t):
    for field in ("review_request", "review_question"):
        t.pop(field, None)


def update_review_text(t, text):
    request = t.get("review_question") or t.get("review_request")
    if request:
        request["text"] = text  # preserve kind, PR scope, heads, and original submission metadata


def require_orch_write(action):
    if "ORCH_AGENT" in os.environ:
        sys.exit(f"小弟環境不可{action}；請由 orch 核對明示來源")


def provenance(source):
    return {"written_by": os.environ.get("ORCH_AGENT", "orch"), "source": source, "recorded_at": orch_events.now_iso()}


def provenance_note(record):
    writer, source = record.get("written_by"), record.get("source")
    if writer == "orch" and source:
        return f"〔orch 記錄；來源：{source}〕"
    return f"〔非 orch 寫入／未核對：{writer or '來源未記錄'}；不可當 user 同意〕"


def record_lgtm(
    d, t, ns=None, revoke=False, by="user", source=""
):
    require_orch_write("記錄 user 放行")
    if t["s"] == "done":
        sys.exit("卡已完成；不重開舊交付來記放行，請核對卡號")
    ns = list(dict.fromkeys(prs_of(t) if ns is None else ns))
    if any(n not in prs_of(t) for n in ns):
        sys.exit("放行範圍含不在這張卡的 PR；沒有寫入任何決定")
    if not ns and not has_result(t):
        sys.exit("沒有可放行的 PR 或結果")
    if not str(by).strip() or not str(source).strip():
        sys.exit("放行須記錄誰與明示來源")
    # A legacy rev card is only given a release question after an explicit lgtm command, never on load.
    if t["s"] == "rev" and prs_of(t) and not t.get("review_request"):
        request_review(d, t, {})
    entry = {
        "id": f"{kid(t)}-{len(t.get('lgtm', [])) + 1}",
        "op": "revoke" if revoke else "grant",
        "scope": "prs" if ns else "result",
        "prs": ns,
        "heads": {
            str(n): (t.get("prfacts") or {}).get(str(n), {}).get("head") for n in ns
        },
        "at": orch_events.now_iso(),
        "by": by,
        "source": source,
        **provenance(source),
    }
    if not ns:
        entry["result"] = t.get("l") or local_result(t)
        # Accepting a result is not completing/preserving the delivery.
        if (t.get("review_request") or {}).get("kind") == "result":
            t.pop("review_request")
    t.setdefault("lgtm", []).append(entry)
    if not revoke:
        clear_lgtm_asks(d, t, ns)
    if revoke:
        # Withdrawal does not invent a new actionable question; orch explicitly re-submits if needed.
        if (t.get("review_request") or {}).get("kind") in ("release", "result"):
            t.pop("review_request", None)
    recompute_card(d, t)
    scope = "、".join(f"#{n}" for n in ns) or "本次結果"
    text = f"{'撤回放行' if revoke else '已放行'} {label(t)}：{scope}（不自動 merge）"
    add_log(d, text)
    return text


def aggregate_ci(t):
    ns = [n for n in prs_of(t) if pr_state(t, n) not in ("merged", "closed")]
    if not ns:
        return ""
    labels = [(t.get("prci") or {}).get(str(n), "CI 尚未確認") for n in ns]
    if len(labels) == 1:
        return labels[0]
    counts = Counter(
        "CI 紅"
        if "CI 紅" in x
        else "有衝突"
        if "有衝突" in x
        else "CI 跑中"
        if "跑中" in x
        else "CI 綠"
        if x == "CI 綠"
        else "CI 尚未確認"
        for x in labels
    )
    return "／".join(
        f"{counts[x]} 個{x}"
        for x in ("CI 紅", "有衝突", "CI 跑中", "CI 尚未確認", "CI 綠")
        if counts[x]
    )


def merge_bound(d, t):
    """The card is on its way to a merge: in review, sent for review, released, or with a merge request open. Only
    then is a conflict orch's to handle now; before that it is solved at merge time (rebase once, not every day)."""
    return bool(t.get("s") == "rev" or t.get("review_request") or t.get("lgtm")
                or any(a.get("purpose") == "merge" and a.get("card") == kid(t) for a in d.get("asks", [])))


def conflict_later(d, t, ci):
    """A conflict on a card that is not heading to a merge yet, and nothing else red."""
    return "有衝突" in str(ci) and "CI 紅" not in str(ci) and not merge_bound(d, t)


def card_facts(d, t):
    approved, rows, changed = user_lgtm(t), [], []
    for n in prs_of(t):
        key = str(n)
        p = (t.get("prfacts") or {}).get(key, {})
        grant, st = approved.get(key), pr_state(t, n)
        ci = (t.get("prci") or {}).get(key) or "CI 尚未確認"
        head_changed = bool(
            grant
            and grant.get("heads", {}).get(key)
            and p.get("head")
            and grant["heads"][key] != p["head"]
        )
        if head_changed:
            changed.append(n)
        release = (
            "版本已更新，orch 確認中"
            if head_changed
            else "已放行"
            if grant
            else "未記正式放行"
        )
        if grant and not grant.get("heads", {}).get(key):
            release += "（放行時版本未確認，orch 核對）"
        state = (
            "已合併" if st == "merged" else "已關閉（未合併）" if st == "closed" else ci
        )
        if st not in ("merged", "closed") and conflict_later(d, t, state):
            state = state.replace("有衝突", "有衝突（合併前再解）")
        text = state if st in ("merged", "closed") else f"{release}｜{state}"
        if p.get("error"):
            text += "｜讀取失敗，這是舊資料"
        elif not p.get("checked_at"):
            text += "｜未記來源確認時間"
        rows.append(
            {
                "n": n,
                "text": text,
                "ci": ci,
                "state": st or "unknown",
                "checked_at": p.get("checked_at"),
                "head_changed": head_changed,
                "approved": bool(grant),
            }
        )
    xrows = []
    for repo, n in other_repo_prs_of(d, t):
        f = (t.get("xprfacts") or {}).get(f"{repo}#{n}")
        xrows.append({"n": f"{repo}#{n}", "repo": repo, "num": n, "text": xpr_text(f),
                      "state": (f or {}).get("st") or "unknown"})
    ci, action = aggregate_ci(t), review_action(d, t)
    ev = t.get("ev") or {}
    names = [d.get("_live", {}).get(n, {}) for n in split_a(t)]
    stage = t.get("stage_ev") or next(
        (a.get("stage") for a in names if a.get("stage")), ""
    )
    stage = STAGE_ZH.get(stage, stage) or "尚未確認"
    holder = "orch"  # whose move it is: orch, user, dep (a dependency) or none
    if t["s"] == "done":
        wait, stage, action, holder = "已完成", "已完成", "", "none"
    elif t.get("review_suspended"):
        wait, stage = "orch 處理：" + phone_text(t["review_suspended"].get("summary", "新阻塞待確認")), "送審暫停，待處理阻塞"
    elif action:
        wait, holder = "需要你：" + action, "user"
    elif ev.get("kind") in ("question", "blocked", "idle-unreported") and not ev.get("resolved_at"):
        wait = "orch 處理：" + phone_text(ev.get("summary", "小弟有問題要回"))
    elif (
        t.get("flag")
        and (d.get("_seen", {}).get("result_gate") or {}).get(str(t["k"])) == t["flag"]
    ):
        wait, stage = "orch 處理成果保存：保存檢查未通過，詳見本機診斷", "交付保存待確認"
    elif any(
        purpose_ask_view(d, a).get("_scope_state") in ("unknown", "stale")
        for a in linked_asks(d, t)
    ):
        wait = "授權問題的版本待 orch 核對／清理；沒有取消原題或補授權"
    elif "CI 紅" in ci or ("有衝突" in ci and not conflict_later(d, t, ci)):
        wait = "orch／dev 處理：" + ci + ("；不用你再放行" if approved else "")
    elif t.get("review_request") and ("CI 尚未確認" in ci or d.get("sources", {}).get("github", {}).get("error") or any((t.get("prfacts") or {}).get(str(n), {}).get("error") for n in prs_of(t))):
        wait = "已送審，CI 狀態無法判讀；等 orch 核對"
    elif t.get("after") or t.get("on"):
        wait, holder = "等依賴：" + str(t.get("after") or f"#{t['on']}"), "dep"
    elif changed:
        wait = "版本已更新，orch 確認中；不用你重複放行"
    elif approved and any(str(n) in approved for n in prs_of(t)):
        uncovered = [
            n
            for n in prs_of(t)
            if str(n) not in approved and pr_state(t, n) not in ("merged", "closed")
        ]
        wait = (
            "部分 PR 已放行；其餘等 orch 確認 CI／審查，尚未送審"
            if uncovered
            else "已放行，等 CI／審查／合併"
        )
        stage = "已放行"
    elif "result" in approved:
        wait = "本次結果已放行，等 orch 確認交付／保存"
    elif any(review_head_changed(t, n) for n in prs_of(t)):
        wait = "送審後版本已更新，等 orch 確認 CI／審查"
    elif prs_of(t):
        wait = "等 CI" if "跑中" in ci else "等 orch 確認 CI／審查，尚未送審"
    elif t["s"] == "rev":
        wait = "舊卡送審範圍待 orch 核對（未記正式放行）"
    elif has_result(t) and ev.get("kind") == "done":
        wait = "本輪已交結果，等 orch 確認；不代表整卡完成"
        try:
            note_at = datetime.fromisoformat(str(t.get("note_at", "")).replace("Z", "+00:00"))
            done_at = datetime.fromisoformat(str(t.get("odone") or ev.get("ts", "")).replace("Z", "+00:00"))
            if t.get("wait") and note_at > done_at:
                wait = phone_text(t["wait"])
        except (TypeError, ValueError):
            pass  # Missing/legacy timestamps cannot establish that the note is newer.
    elif t["s"] in ("todo", "backlog"):
        wait, holder = "尚未開始", "none"
    else:
        wait, holder = "等小弟下一則回報", "none"  # working/idle is dynamic root liveness, not immutable card content
        try:
            note_at = datetime.fromisoformat(str(t.get("note_at", "")).replace("Z", "+00:00"))
            ev_at = str(ev.get("ts", ""))
            if t.get("wait") and (not ev_at or note_at > datetime.fromisoformat(ev_at.replace("Z", "+00:00"))):
                wait = phone_text(t["wait"])
        except (TypeError, ValueError):
            pass  # Missing/legacy timestamps cannot establish that the note is newer.
    notes = [
        {"field": k, "text": ("保存檢查未通過，詳見本機診斷" if k == "flag" and (d.get("_seen", {}).get("result_gate") or {}).get(str(t["k"])) == t[k] else phone_text(t[k])), "at": t.get("note_at", "未記時間")}
        for k in ("wait", "do", "step", "flag")
        if t.get(k) and t["s"] != "done"
    ]
    return {
        "xprs": xrows,
        "wait": wait,
        "action": action,
        "stage": stage,
        "ci": ci,
        "prs": rows,
        "notes": notes,
        "holder": holder,
    }


PUBLIC_USAGE_ERRORS = {
    "expired": "登入憑證過期，請在該帳號重新登入或刷新",
    "auth": "登入或帳號權限未通過，請核對該帳號",
    "ratelimit": "被限流，稍後再讀",
    "network": "用量連線失敗，請核對網路",
    "timeout": "讀取用量逾時，稍後再讀",
    "missing": "找不到登入憑證或必要工具，請核對該帳號設定",
    "parse": "登入憑證或用量回應格式無法確認",
    "other": "來源讀取未確認，詳見本機診斷",
}


def shared_diagnostic(value, kind=None):
    if value in PUBLIC_USAGE_ERRORS.values():
        return value
    return PUBLIC_USAGE_ERRORS.get(kind, PUBLIC_USAGE_ERRORS["other"]) if isinstance(kind, str) else PUBLIC_USAGE_ERRORS["other"]


def shared_text(value: Any) -> Any:
    """Shared projection boundary: sanitize every string value, never mutate local source state."""
    if isinstance(value, str):
        return phone_text(value)
    if isinstance(value, list):
        return [shared_text(item) for item in value]
    if isinstance(value, tuple):
        return [shared_text(item) for item in value]
    if isinstance(value, dict):
        return {(phone_text(key) if isinstance(key, str) else key):
                (shared_diagnostic(item, value.get("err_kind")) if key in ("error", "err") and isinstance(item, str) and item else shared_text(item))
                for key, item in value.items()}
    return value


def important_signature(d):
    """Only decisions, user questions, new red/conflict, merges and source failures are urgent."""
    return json.dumps(
        {
            "cards": [
                [
                    t["k"],
                    t["s"],
                    t.get("lgtm"),
                    t.get("review_request"),
                    t.get("review_question"),
                    t.get("review_suspended"),
                    t.get("prst"),
                    {
                        n: bool("CI 紅" in c or ("有衝突" in c and not conflict_later(d, t, c)))
                        for n, c in (t.get("prci") or {}).items()
                    },
                ]
                for t in d["tasks"]
            ],
            "asks": d["asks"],
            "github_error": d.get("sources", {}).get("github", {}).get("error"),
        },
        sort_keys=True,
    )


def mark_important(d, reason):
    s = d["_seen"]
    s["important_seq"] = s.get("important_seq", 0) + 1
    s["important_at"] = time.time()
    s["important_reason"] = reason


