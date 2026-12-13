# ---------- what a card shows: computed from facts; the one line is the only hand-written part ----------


def line_width(text):
    return sum(1 if unicodedata.east_asian_width(c) in "FWA" else 0.5 for c in str(text))


def line_problem(text, t=None):
    """Why this cannot be a card's one line ('' when it can)."""
    text = str(text)
    if line_width(text) > LINE_MAX:
        return f"超過 {LINE_MAX} 個全形字（現在 {line_width(text):g}），請改短"
    if "\n" in text:
        return "只能一行"
    if AGENT_NAME.search(text) or any(n in text for n in split_a(t or {})):
        return "不寫小弟名稱"
    if REMOVED_LABEL.search(text):
        return "不寫已拿掉的欄位字樣（目前等、做到、依賴…）"
    return ""


def line_problems(text, t=None):
    """Every reason this cannot be a card's one line, so one try can fix them all ([] when it can)."""
    text, out = str(text), []
    try:
        validate_text(text)
    except ValueError as exc:
        out.append(str(exc).split("，")[0])
    first = line_problem(text, t)
    if first:
        out.append(first)
    if first != "只能一行" and "\n" in text:
        out.append("只能一行")
    names = AGENT_NAME.search(text) or any(n in text for n in split_a(t or {}))
    if names and "不寫小弟名稱" not in out:
        out.append("不寫小弟名稱")
    if REMOVED_LABEL.search(text) and not any(x.startswith("不寫已拿掉") for x in out):
        out.append("不寫已拿掉的欄位字樣（目前等、做到、依賴…）")
    return out


def line_soft(problem):
    """A card line problem that only warns: too long, or a laptop path (the page and phone view hide paths anyway)."""
    return problem.startswith("超過") or "筆電路徑" in problem


def fix_line(text, t=None):
    """A version of text that passes line_problems, or '' when none can be made safely (then no example is shown)."""
    s = phone_text(str(text)).replace("\r", "")
    s = re.sub(r"\s*\n\s*", "；", s.strip())
    s = LOCAL_PATH.sub(lambda m: (m.group(1) or m.group(2) or "") + "〔筆電檔案〕", s)
    for n in sorted(split_a(t or {}), key=len, reverse=True):
        s = s.replace(n, "小弟")
    s = AGENT_NAME.sub("小弟", s)
    s = REMOVED_LABEL.sub("", s)
    s = re.sub(r"\s{2,}", " ", s).strip(" ；")
    if line_width(s) > LINE_MAX:
        cut = ""
        for c in s:
            if line_width(cut + c) > LINE_MAX - 1:
                break
            cut += c
        s = cut.rstrip(" ；，") + "…"
    return s if s and not line_problems(s, t) else ""


def iso_epoch(value):
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except (TypeError, ValueError):
        return 0


def blocking_cards(d, t):
    """K numbers of unfinished cards this one waits on: K12 / #881 in dep, an exact ref in after, the PR it is stacked on."""
    out = []

    def add(card, pr=None):
        if card and card is not t and card["s"] != "done" and card["k"] not in out:
            if not (pr and pr_state(card, pr) in ("merged", "closed")):
                out.append(card["k"])

    text = str(t.get("dep") or "")
    for k in re.findall(r"(?<![A-Za-z0-9])K(\d+)", text):
        add(next((x for x in d["tasks"] if x["k"] == int(k)), None))
    for n in re.findall(r"#(\d+)", text):
        add(card_of_pr(d, int(n)), int(n))
    after = str(t.get("after") or "").strip()
    if re.fullmatch(r"K\d+|#\d+", after):
        add(after_card(d, after))
    if t.get("on"):
        add(card_of_pr(d, int(t["on"])), int(t["on"]))
    return out


def card_status(d, t, view=None):
    """(one of CARD_STATES, K numbers it waits on). A Done card has no state: its column already says it."""
    if t["s"] == "done":
        return "", []
    view = view or card_facts(d, t)
    live = d.get("_live") or {}
    agents = [live.get(n) or {} for n in split_a(t)]
    # Shells left open after a done report keep a card in progress, but not one already handed to the user.
    if any((live.get(n) or {}).get("st") == "working" and not (t["s"] == "rev" and shells_after_done(d, t, n))
           for n in split_a(t)):
        return "在跑", []
    if view["holder"] == "user":
        return "等你", []
    blockers = blocking_cards(d, t)
    agent_stuck = any(agent_blocked(t, a) for a in agents)
    unknown_dep = view["holder"] == "dep" and not blockers and t["s"] in ("prog", "rev")
    if view["holder"] == "orch" or agent_stuck:
        return "等 orch", []
    if unknown_dep:
        # A text dependency is orch's to sort out, unless orch already set a check time that has not come yet.
        return ("等日期", []) if check_date(t) else ("等 orch", [])
    if blockers:
        return "等別的卡", blockers
    return "沒人在做", []


def check_date(t):
    """The day of the card's follow-up check as MM-DD, or '' when none is set or its time has passed."""
    due = t.get("next_check_ts")
    if not isinstance(due, (int, float)) or due <= time.time():
        return ""
    return datetime.fromtimestamp(due, TPE).strftime("%m-%d")


def agent_blocked(t, a):
    """herdr shows a permission or question dialog, or the agent reported blocked and nobody has answered yet."""
    resolved = (t.get("ev") or {}).get("resolved_at")
    return a.get("st") == "blocked" or (a.get("st") != "working" and a.get("stage") == "blocked" and not resolved)


def card_agents(d, t):
    """One tag per tool and herdr state, for the agents on this card that herdr lists; one it does not list shows nothing.
    codex/cursor/agy come from herdr's kind. herdr says claude for both accounts, so those come from what launch.sh
    recorded at claim. A tool outside TOOLS is ''. Names are kept for hover/long press, never as the tag's text."""
    live, recorded = d.get("_live") or {}, t.get("tools") or {}
    groups = {}
    for n in split_a(t):
        a = live.get(n)
        if not a:
            continue
        tool = KIND_WHO.get(a.get("kind")) or recorded.get(n)
        st = "blocked" if agent_blocked(t, a) else a.get("st") if a.get("st") in ("working", "done") else "idle"
        groups.setdefault((tool if tool in TOOLS else "", st), []).append(n)
    tags = [{"tool": tool, "st": st, "n": len(names), "names": names} for (tool, st), names in groups.items()]
    return sorted(tags, key=lambda x: AGENT_STATES.index(x["st"]))


def card_line(t, action=""):
    """The one short line: wait, else do. Text that does not fit, or that a later report has made out of date, shows nothing."""
    if t["s"] == "done":
        return ""
    ev = t.get("ev") or {}
    if ev.get("kind") in NOTE_ENDING_EVENTS and iso_epoch(ev.get("ts")) >= iso_epoch(t.get("note_at")):
        return ""
    for key in ("wait", "do"):
        text = str(t.get(key) or "").strip()
        if text and text not in action and not line_problem(text, t):
            return text
    return ""


def card_view(d, t, view):
    """Everything the page's card shows besides its number, title and links."""
    state, blockers = card_status(d, t, view)
    agents = card_agents(d, t)
    # In words only when the agents' tags cannot say it: running shows as a spinner, an agent waiting on orch as a "!".
    told = state == "在跑" or (state == "等 orch" and any(a["st"] == "blocked" for a in agents))
    return {
        "status": state,
        "status_text": "" if told or not state else " ".join(
            [state] + [f"K{k}" for k in blockers] + ([check_date(t)] if state == "等日期" else [])),
        "agents": agents,
        "line": card_line(t, view["action"]),
    }


def card_problems(d, t):
    """What bp check says about a card that does not fit the fixed card shape."""
    shown = card_view(d, t, card_facts(d, t))
    out = []
    if shown["status"] not in (("",) if t["s"] == "done" else CARD_STATES):
        out.append(f"狀態 {shown['status']!r} 不在固定集合")
    bad = sorted(set((t.get("tools") or {}).values()) - set(TOOLS))
    if bad:
        out.append(f"工具 {'、'.join(map(str, bad))} 不在固定集合")
    if any(a["st"] == "working" and not a["tool"] for a in shown["agents"]):
        out.append("在跑但工具不明（launch.sh 開的小弟才有紀錄）")
    if t["s"] != "done":
        for key in ("wait", "do"):
            problem = line_problem(t[key], t) if t.get(key) else ""
            if problem:
                out.append(f'{key} {problem}：bp set {kid(t)} {key}="<一句話>"')
    return [f"卡片不合格 {label(t)}：{x}" for x in out]


class PayloadTooLarge(ValueError):
    pass


def payload_json(data):
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))


def page_data(d, full_history=False):
    """A phone projection, never the database. Keep every live card/ask; full history stays on disk."""
    ts = int(time.time() * 1000)
    out = {k: d[k] for k in ("v", "rev", "repo", "asks", "rules", "usage") if k in d}
    out.update(
        schema_version=PAGE_SCHEMA,
        snapshot_ts=ts,
        snapshot_id=f"{d.get('rev', 0)}-{ts}",
        updated=now() + " (UTC+8)",
        updated_ts=ts,
        sources=d.get("sources", {}),
        log=[[when, phone_text(text)] for when, text in d["log"][-PAGE_LOG_MAX:]],
    )
    out["history_status"] = d.get("history_status", {"incomplete": False})
    out["asks"] = [purpose_ask_view(d, a) for a in d.get("asks", [])]
    out["_live"] = {
        n: {k: a[k] for k in ("st", "stage") if k in a}
        for n, a in d.get("_live", {}).items()
    }
    done = [t for t in d["tasks"] if t["s"] == "done"]
    chosen = [t for t in d["tasks"] if t["s"] != "done"] + (
        done if full_history else done[:PAGE_DONE_MAX]
    )
    keys = (
        "k",
        "s",
        "t",
        "d",
        "who",
        "a",
        "e",
        "dep",
        "after",
        "w",
        "sz",
        "gen",
        "on",
        "draft",
        "prs",
        "prst",
        "prci",
        "sp",
    )
    out["tasks"] = []
    for t in chosen:
        view = card_facts(d, t)
        card = {k: t[k] for k in keys if k in t}
        for field in ("t", "d", "dep", "after"):
            if isinstance(card.get(field), str):
                card[field] = phone_text(card[field])
        card.update(card_view(d, t, view))
        card.update(
            pr=primary_pr(t),
            view=view,
            ci=view["ci"],
            wait=view["wait"],
            step=view["stage"],
            do=view["action"],
            do_auto=view["action"],
        )
        if re.match(r"^https?://", str(t.get("l", "")), re.I):
            card["l"] = t["l"]
        if local_result(t):
            card["result_local"] = (
                os.path.basename(local_result(t).rstrip("/")) or "本機結果"
            )
        if t["s"] == "todo":
            card["depn"] = dep_count(d, t)
        out["tasks"].append(card)
    sp = sprint_progress(d)
    if sp:
        out["sprint"] = sp
    meta = out["projection"] = {
        "done_total": len(done),
        "done_hidden": max(0, len(done) - PAGE_DONE_MAX),
        "log_total": len(d["log"]),
        "log_hidden": max(0, len(d["log"]) - PAGE_LOG_MAX),
    }
    if full_history:
        meta["done_hidden"] = 0
        return shared_text(out)  # change detection only (visible_hash); what is sent is the capped projection below
    # Discard optional history first, never active work, decisions or health. No mutation of d.
    while len(payload_json(out).encode("utf-8")) >= PAGE_BYTE_LIMIT:
        last_done = next(
            (
                i
                for i in range(len(out["tasks"]) - 1, -1, -1)
                if out["tasks"][i]["s"] == "done"
            ),
            None,
        )
        if last_done is not None:
            out["tasks"].pop(last_done)
            meta["done_hidden"] += 1
        elif len(out["log"]) > 5:
            out["log"] = out["log"][1:]
            meta["log_hidden"] += 1
        elif any(t["view"]["notes"] for t in out["tasks"]):
            for t in out["tasks"]:
                t["view"]["notes"] = []
            meta["notes_hidden"] = True
        else:
            raise PayloadTooLarge(
                "手機資料仍達 220 KiB：未送出，所有進行中卡／決定仍保留；請 orch 縮短內容或另估容量"
            )
    return shared_text(out)


def downgrade(d):
    """The board in the v3 shape the previous skill reads (one `pr` per card), for a rollback."""
    out = json.loads(json.dumps(d))
    for t in out["tasks"]:
        n = primary_pr(t)
        for k in ("prs", "prst", "prci", "pronly", "odone"):
            t.pop(k, None)
        if n:
            t["pr"] = n
        if t["s"] == "backlog":
            t["s"] = "todo"
    for k in (
        "orphan",
        "pr_hint",
        "push_fail",
        "push_fail_since",
        "push_ok_at",
        "push_woken",
        "tpl_woken",
    ):
        out["_seen"].pop(k, None)
    out["v"] = 3
    return out


def visible_hash(d, projected=None):
    projected = page_data(d, full_history=True) if projected is None else projected
    keep = {
        k: v
        for k, v in projected.items()
        if k
        not in (
            "updated",
            "updated_ts",
            "snapshot_ts",
            "snapshot_id",
            "rev",
            "_live",
            "sources",
        )
    }
    # Successful polling is a heartbeat, not a content change. Errors/recovery ARE content changes.
    keep["sources"] = {
        n: {"error": s.get("error")} for n, s in d.get("sources", {}).items()
    }
    # A card's computed state follows working/idle flips and the clock; those are not news either.
    keep["tasks"] = [dict({k: v for k, v in t.items() if k not in ("status", "status_text", "agents")},
                          view=dict(t["view"], prs=[
        {k: v for k, v in p.items() if k != "checked_at"} for p in t["view"]["prs"]
    ])) for t in keep["tasks"]]
    # usage moves every minute; only a 10 % step or a read failure is worth a new view
    keep["usage"] = [
        {
            "n": u["n"],
            "err": u.get("err"),
            "def": u.get("def"),
            **{
                k: None if u.get(k) is None else int(u[k] // 10)
                for k in ("h5", "wk", "mo")
            },
        }
        for u in d["usage"]
    ]
    keep["_live"] = {
        n: a.get("stage") for n, a in d.get("_live", {}).items()
    }  # working/idle flips are not news
    return hashlib.md5(
        json.dumps(keep, ensure_ascii=False, sort_keys=True).encode()
    ).hexdigest()[:10]


def build(d, out):
    bad = [t.get("t") for t in d["tasks"] if t.get("s") not in COLS]
    if bad:
        sys.exit(
            "INVALID status code, cards would vanish: " + " / ".join(map(str, bad))
        )
    try:
        data = page_data(d)
    except PayloadTooLarge:
        # Publishing the reader must remain possible even when the legacy preview cannot fit.
        data = page_data(dict(d, tasks=[]))
        data.update(preview_incomplete=True, preview_total=len(d["tasks"]))
    with open(TEMPLATE) as f:
        html = f.read().replace(
            "/*__DATA__*/null", payload_json(data).replace("</", "<\\/")
        ).replace("Orch Kanban", html_escape(orch_home.setting("brand.board_title", "Orch Kanban")))
    match = re.search(r"<script>([\s\S]*?)</script>", html)
    if not match:
        sys.exit("範本缺少 script；不要發布")
    script = match.group(1)
    tmp = out + ".check.js"
    with open(tmp, "w") as f:
        f.write(script)
    chk = sh("node", "--check", tmp)
    if chk.returncode:
        os.remove(tmp)
        sys.exit("SYNTAX ERROR, do not publish:\n" + chk.stderr)
    stub = (
        "const els={};const mk=()=>({addEventListener(){},querySelectorAll:()=>[],classList:{toggle(){}}});"
        "global.localStorage={getItem:()=>null,setItem(){}};global.setInterval=()=>0;"
        "global.document={getElementById:id=>els[id]||(els[id]=mk()),querySelectorAll:()=>[],addEventListener(){},visibilityState:'visible'};"
        "eval(require('fs').readFileSync(process.argv[1],'utf8').replace(/const /g,'var '));"
        "const b=(els.board.innerHTML||'')+(els.blist.innerHTML||'');if(!els.board.innerHTML)throw new Error('board empty');"
        "const n=(b.match(/class=\"card\"/g)||[]).length;if(n!==+process.argv[2])throw new Error('rendered '+n+' cards, expected '+process.argv[2]);"
        "const k=(b.match(/class=\"kno\"/g)||[]).length;if(k!==n)throw new Error('K number on '+k+' of '+n+' cards');"
        "console.log('rendered',n,'cards',b.length,'chars')"
    )
    run = sh("node", "-e", stub, tmp, str(len(data["tasks"])))
    os.remove(tmp)
    if run.returncode:
        sys.exit("RENDER ERROR, do not publish:\n" + run.stderr.strip()[-600:])
    with open(out, "w") as f:
        f.write(html)
    if not data.get("preview_incomplete"):
        write_page_json(d, data)
    return run.stdout.strip()


def write_page_json(d, data):
    """Atomically replace the file the local board server reads. The file's mtime is the age the page shows, so a tick
    that stops writing turns the page red by itself. A failure here must never stop a board command."""
    path = d["cfg"].get("board_json")
    if not path:
        return
    tmp = None
    try:
        os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".board-", suffix=".json", dir=os.path.dirname(path))  # mode 600
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(payload_json(data))
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
        d["_seen"].pop("board_json_err", None)
    except OSError as exc:
        d["_seen"]["board_json_err"] = f"{now()} {type(exc).__name__}"
        if tmp and os.path.exists(tmp):
            os.unlink(tmp)


