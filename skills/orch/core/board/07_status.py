# ---------- status / away / state (read-only, no network) ----------


def status_line(d, t):
    live = d.get("_live", {})
    ags = []
    for n in split_a(t):
        a = live.get(n)
        stage = str(
            t.get("stage_ev") or (a or {}).get("stage") or ""
        )  # events are newer than status.md when both exist
        ags.append(
            f"{n}（{('只剩背景 shell' if a.get('shells_only') else '在跑') if a and a['st'] == 'working' else '停著' if a else '不在'}"
            f"{'·' + str(STAGE_ZH.get(stage, stage)) if stage else ''}）"
        )
    links = "、".join(k for k, _ in result_links(t, d.get("repo", ""))) or "—"
    facts = card_facts(d, t)
    wait, todo = facts["wait"], facts["action"]
    pr = "；".join([f"#{p['n']} {p['text']}" for p in facts["prs"]] + [f"{x['n']} {x['text']}" for x in facts["xprs"]])
    parts = [
        f"{kid(t)} {t['s']:<4} {t['t'][:24]}",
        t.get("who", "?"),
        " ".join(ags),
        pr,
        f"等:{wait}",
        f"結果:{links}",
    ]
    if todo:
        parts.append(f"你要做:{todo}")
    return " | ".join(p for p in parts if p)


STATUS_ROW_MAX = 100  # characters per bp status line; bp status --wide prints the old full lines


def clip(text, n):
    text = str(text)
    return text if len(text) <= n else text[: n - 1] + "…"


def agents_short(d, t):
    """Who is running by name (two at most), everyone else as counts: a card with 50 helpers stays one short line."""
    live = d.get("_live", {})
    names = split_a(t)
    working = [n for n in names if (live.get(n) or {}).get("st") == "working" and not live[n].get("shells_only")]
    shells = [n for n in names if (live.get(n) or {}).get("st") == "working" and live[n].get("shells_only")]
    stopped = [n for n in names if live.get(n) and live[n].get("st") != "working"]
    gone = [n for n in names if not live.get(n)]
    parts = []
    if working:
        parts.append("在跑 " + "、".join(working[:2]) + (f" 等 {len(working)} 個" if len(working) > 2 else ""))
    if shells:
        parts.append(f"只剩 shell {len(shells)}")
    if stopped:
        parts.append(f"停 {len(stopped)}")
    if gone:
        parts.append(f"不在 {len(gone)}")
    return "·".join(parts)


def status_row(d, t):
    """One bp status line per card, at most STATUS_ROW_MAX characters; bp card Kn has the rest."""
    facts = card_facts(d, t)
    prs = [f"#{p['n']} {p['text']}" for p in facts["prs"]] + [f"{x['n']} {x['text']}" for x in facts["xprs"]]
    pr = "；".join(clip(p, 24) for p in prs[:2]) + (f"；另 {len(prs) - 2} 張" if len(prs) > 2 else "")
    parts = [
        f"{kid(t)} {t['s']:<4} {clip(t['t'], 16)}",
        agents_short(d, t),
        f"你要做:{clip(facts['action'], 20)}" if facts["action"] else "",
        f"等:{clip(facts['wait'], 22)}" if facts["wait"] else "",
        pr,
    ]
    return clip(" | ".join(p for p in parts if p), STATUS_ROW_MAX)


def check_rows(items, limit=6):
    """check items one per line: every 需要 user item and up to `limit` 需要 orch items, each clipped; noise as a count."""
    groups = {"orch": [], "user": [], "noise": []}
    for x in items:
        groups[group_check(x)].append(x)
    rows = []
    for g, name in (("user", "需要 user"), ("orch", "需要 orch")):
        xs = groups[g]
        if xs:
            rows.append(f"check {name} {len(xs)} 件（全文：bp check）")
            shown = xs if g == "user" else xs[:limit]
            rows += ["  · " + clip(x, STATUS_ROW_MAX - 4) for x in shown]
            if len(xs) > len(shown):
                rows.append(f"  …另 {len(xs) - len(shown)} 件")
    if groups["noise"]:
        rows.append(f"check 雜訊 {len(groups['noise'])} 件（bp check 看）")
    return rows or ["check：沒有遺漏"]


def status(d, out_items, wide=False):
    rows = []
    pending = 0
    path = events_file(d)
    if path and os.path.exists(path):
        pending = max(0, os.path.getsize(path) - d["_seen"].get("ev_off", 0))
    rows.append(
        f"看板 {d.get('updated', '?')}｜事件檔{'有 ' + str(pending) + ' bytes 還沒讀' if pending else '已讀完'}｜"
        f"live 看板 {('寫入 ' + d['cfg']['board_json'] if wide else '已設定') if d['cfg'].get('board_json') else '未設定 board_json'}"
        + (f"｜看板檔寫入失敗 {d['_seen']['board_json_err']}" if d["_seen"].get("board_json_err") else "")
    )
    order = {"prog": 0, "rev": 1, "todo": 2, "backlog": 3}
    cards = sorted(
        [t for t in d["tasks"] if t["s"] != "done"],
        key=lambda t: (
            (order[t["s"]],)
            + (
                (t.get("e") or t.get("sz") or 1e9, t["k"])
                if t["s"] == "rev"
                else todo_key(d, t)
                if t["s"] == "todo"
                else (0, t["k"])
            )
        ),
    )
    rows += [(status_line if wide else status_row)(d, t) for t in cards]
    done = [t for t in d["tasks"] if t["s"] == "done"][:3]
    if done:
        rows.append("最近 Done：" + "、".join(label(t) for t in done))
    for a in d["asks"]:
        rows.append(f"H{a['h']} {a['k']}：{(a.get('q') or a['t'])[:70]}")
    if d["_seen"].get("cleanup"):
        rows.append("清理：" + d["_seen"]["cleanup"])
    rows += check_summary(out_items) if wide else check_rows(out_items)
    rows.append("用量：" + " · ".join(usage_short(u) for u in d["usage"]))
    return "\n".join(rows)


def usage_short(u):
    if u.get("err") and not u.get("ok"):
        return f"{u['n']} 讀不到（{u['err'][:20]}）"
    s = (
        f"{u['n']} 月{fmt_pct(u.get('mo'))}"
        if "mo" in u
        else f"{u['n']} 5h{fmt_pct(u.get('h5'))} 週{fmt_pct(u.get('wk'))}"
    )
    return s + ("（舊）" if u.get("err") else "")


def fmt_pct(v):
    return "–" if v is None else f"{v:g}%"


def away(d, since=None):
    since = since or d.get("seen_at") or ""
    rows = [e for e in d["log"] if str(e[0]) > since]
    done = [m for _, m in rows if re.match(r"(完成|#\d+ 已 merge)", m)]
    look = [m for _, m in rows if m.startswith("等你看")]
    stuck = [m for _, m in rows if re.search(r"有問題要回|卡住|停了沒回報", m)]
    new_asks = [a for a in d["asks"] if str(a.get("at", "")) > since]
    head = f"自 {since or '（沒有記錄）'} 以來："
    if not (done or look or stuck or new_asks):
        return head + "沒有新的完成或要你處理的事。"
    out = [head]
    if done:
        out.append(
            f"做完 {len(done)} 件："
            + "；".join(re.sub(r"^(完成|#\d+ 已 merge)：", "", m) for m in done[:6])
        )
    if look:
        out.append(f"等你看 {len(look)} 件：" + "；".join(m[4:] for m in look[:6]))
    if stuck:
        out.append(f"卡住 {len(stuck)} 件：" + "；".join(stuck[:4]))
    if new_asks:
        out.append("新的注意事項：" + "、".join(f"H{a['h']}" for a in new_asks))
    return "\n".join(out)


def state_path(d):
    """<main checkout>/.orch/orch-state.md (repo_dir, else beside the events file)."""
    if d["cfg"].get("repo_dir"):
        return os.path.join(d["cfg"]["repo_dir"], ".orch", "orch-state.md")
    ev = events_file(d)
    return (
        os.path.join(os.path.dirname(os.path.abspath(ev)), "orch-state.md")
        if ev
        else None
    )


def state_md(d, board=None):
    """The whole orch-state.md, generated: read after a compact. Hand-written lines go in --note, never appended."""
    out = [
        f"# orch 狀態（bp state --write 產生 {now()}；不要手改：改看板、bp decide、bp rule，再重跑）",
        "## 進行中",
    ]
    for t in [t for t in d["tasks"] if t["s"] == "prog"]:
        out.append(
            f"- {label(t)}：{t.get('who', '?')} {t.get('a', '')}；等 {card_facts(d, t)['wait']}"
        )
    out.append("## 等 user")
    for t in [t for t in d["tasks"] if t["s"] == "rev"]:
        out.append(
            f"- {label(t)}：{card_facts(d, t)['action'] or '舊卡送審待 orch 核對'}"
        )
    for a in d["asks"]:
        out.append(f"- H{a['h']} {a['k']}：{a.get('q') or a['t']}")
    live = {kid(t) for t in d["tasks"] if t["s"] != "done"}
    decided = [
        r
        for r in d["rules"]
        if r.get("cat") == "決定" and (not r.get("card") or r["card"] in live)
    ]
    if decided:
        out.append("## user 的決定（先核對orch寫入與來源，再決定是否不要再問）")
        out += [f"- {provenance_note(r)} {r['t']}（{r.get('at', '')}）" for r in decided]
    granted = [r for r in d["rules"] if r.get("cat") == "授權"]
    if granted:
        out.append("## 授權紀錄（bp rule ls；非orch或來源未核對不可當同意）")
        out += [f"- R{r['r']} {provenance_note(r)} {r['t']}" for r in granted]
    if d.get("state_note"):
        out += ["## 備註", d["state_note"]]
    out += [
        "## compact 之後",
        f"- bp use {board or '<board.json>'}；bp watch-health；bp status",
        "- " + WAITER_HOW + "；等 CI 用背景 gh pr checks <n> --watch",
    ]
    return "\n".join(out) + "\n"


def write_state(d, board):
    """Overwrite orch-state.md; the previous version moves to .orch/archive/ (kept, never deleted)."""
    path = state_path(d)
    if not path:
        sys.exit("不知道 orch-state.md 放哪：bp config repo_dir=<主 checkout>")
    text = state_md(d, board)
    moved = ""
    if os.path.exists(path):
        old = open(path).read()
        if re.sub(r"產生 [\d :-]+；", "", old) == re.sub(r"產生 [\d :-]+；", "", text):
            return f"orch-state.md 沒變（{path}）"
        arch = os.path.join(os.path.dirname(path), "archive")
        os.makedirs(arch, exist_ok=True)
        dest = os.path.join(
            arch, f"orch-state-{datetime.now(TPE).strftime('%Y%m%d-%H%M%S')}.md"
        )
        n = 1
        while os.path.exists(dest):
            n += 1
            dest = re.sub(r"(-\d+)?\.md$", f"-{n}.md", dest)
        os.replace(path, dest)
        moved = f"；舊版搬到 {dest}"
    open(path + ".tmp", "w").write(text)
    os.replace(path + ".tmp", path)
    lines = text.count("\n")
    return f"已寫 {path}（{lines} 行{'，超過 ' + str(STATE_MAX_LINES) + ' 行：縮短 --note 或清掉已完成的卡' if lines > STATE_MAX_LINES else ''}）{moved}"


def state_banner(board):
    """One line on top of every bp command while orch-state.md is over the limit (it was appended to instead of rewritten)."""
    try:
        path = state_path(io_read_json(board))
        n = sum(1 for _ in open(path)) if path and os.path.exists(path) else 0
    except (OSError, ValueError, KeyError):
        return ""
    return (
        f"⚠ orch-state.md 有 {n} 行（上限 {STATE_MAX_LINES}）：bp state --write 整份重寫，舊版會搬到 archive"
        if n > STATE_MAX_LINES
        else ""
    )


def forget_user_wait(d, t):
    """Answer general questions only; preserve formal lgtm/merge asks and release scopes."""
    refs = {kid(t)} | {f"#{x}" for x in prs_of(t)}

    def about(text):
        return any(re.search(re.escape(r) + r"(?!\d)", text) for r in refs)

    gone = []
    for a in list(d["asks"]):
        if a.get("purpose") in ("lgtm", "merge"):
            continue  # a prose decide is not a structured grant or an operational merge answer
        if about(ask_text(a) + " " + str(a.get("card", ""))):
            d["asks"].remove(a)
            gone.append(f"H{a['h']}")
    for k in ("wait", "flag", "do"):
        if t.get(k) and USER_WAIT.search(str(t[k])):
            gone.append(f"{k}「{t.pop(k)}」")
    request = t.get("review_request") or {}
    if t.get("review_question"):
        t.pop("review_question")
        gone.append("已回答獨立一般問題")
    if request.get("kind") == "question":
        t.pop("review_request")
        gone.append("已回答本次一般問題")
    if t["s"] == "rev":
        t["s"] = "rev" if review_action(d, t) and has_result(t) else "prog"
    path = state_path(d)
    if path and os.path.exists(path):
        lines = open(path).read().split("\n")
        keep = [x for x in lines if not (about(x) and USER_WAIT.search(x))]
        if len(keep) < len(lines):
            open(path + ".tmp", "w").write("\n".join(keep))
            os.replace(path + ".tmp", path)
            gone.append(f"orch-state.md {len(lines) - len(keep)} 行")
    return gone


