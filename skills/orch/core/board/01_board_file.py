# ---------- board file ----------


def point_at(board, out=""):
    os.makedirs(os.path.dirname(POINTER), exist_ok=True)
    with open(POINTER, "w", encoding="utf-8") as pointer:
        pointer.write(board + "\n" + out)


def repo_board():
    """<main checkout>/.orch/board.json of the repo this command runs in; None outside a git repo."""
    r = sh("git", "rev-parse", "--path-format=absolute", "--git-common-dir")
    return os.path.join(os.path.dirname(r.stdout.strip()), ".orch", "board.json") if r.returncode == 0 else None


def init_board(board):
    """A new board: its repo, events file and the team's standing rules filled in, .orch/ kept out of git."""
    folder = os.path.dirname(os.path.abspath(board))
    main = os.path.dirname(folder)
    os.makedirs(folder, exist_ok=True)
    url = sh("git", "-C", main, "remote", "get-url", "origin").stdout.strip()
    found = re.search(r"[:/]([^/:]+/[^/]+?)(?:\.git)?$", url)
    events = os.path.join(folder, "events.jsonl")
    # Lines already in an events file are history; everything after this moment is news, even before the first sync.
    start = os.path.getsize(events) if os.path.exists(events) else 0
    with open(board, "w", encoding="utf-8") as f:
        json.dump({"repo": found.group(1) if found else "", "cfg": {"repo_dir": main, "events": events},
                   "_seen": {"ev_path": events, "ev_off": start, "plain_wait_start": start}}, f)
    common = sh("git", "-C", main, "rev-parse", "--path-format=absolute", "--git-common-dir")
    if common.returncode == 0 and sh("git", "-C", main, "check-ignore", "-q", ".orch/x").returncode:
        exclude = os.path.join(common.stdout.strip(), "info", "exclude")
        os.makedirs(os.path.dirname(exclude), exist_ok=True)
        with open(exclude, "a", encoding="utf-8") as f:
            f.write(".orch/\n")
    seed = os.path.join(os.path.dirname(HERE), "..", "..", "team", "standing-rules.json")
    if os.path.exists(seed) and not os.path.exists(rules_path(board)):
        with open(seed, encoding="utf-8") as src, open(rules_path(board), "w", encoding="utf-8") as dst:
            dst.write(src.read())


PLAIN_WAKE = ("done", "pr-open", "question", "blocked", "idle-unreported", "waiting")


def plain_wait(board, max_s, batch):
    """bp wait, for a machine without the watch feature: block until a 小弟 needs orch, print the batch, exit."""
    d = load(board)
    path, cursor_file, start = events_file(d), wfile(board, "plain-wait.json"), time.time()
    offset = read_json(cursor_file).get("offset", d["_seen"].get("plain_wait_start", 0))

    def fresh():
        try:
            with open(path, "rb") as f:
                f.seek(offset)
                raw = f.read()
        except OSError:
            return [], offset
        whole = raw[: raw.rfind(b"\n") + 1]
        rows = []
        for line in whole.splitlines():
            try:
                rows.append(json.loads(line))
            except ValueError:
                pass
        return rows, offset + len(whole)

    while True:
        rows, _ = fresh()
        if any(e.get("kind") in PLAIN_WAKE for e in rows):
            break
        if time.time() - start >= max_s:
            print("bp wait：到上限，這段時間沒有小弟需要你。重開 bp wait 繼續等。")
            return
        time.sleep(min(3, max(0.1, max_s - (time.time() - start))))
    time.sleep(batch)  # events that arrive together come as one batch
    rows, offset = fresh()
    with open(cursor_file, "w", encoding="utf-8") as f:
        json.dump({"offset": offset}, f)
    sh(sys.executable, os.path.join(HERE, "board.py"), "-b", board, "tick", "--events-only", timeout=120)
    for e in rows:
        if e.get("kind") in PLAIN_WAKE:
            extra = "".join(f" {k}={e[k]}" for k in ("pr", "result_link", "needs") if e.get(k))
            print(f"orch: {e['kind']} {e.get('card') or '沒有卡'} {e.get('agent', '')}{extra}：{e.get('summary', '')}")


def board_paths(args):
    board = out = None
    if "-b" in args:
        i = args.index("-b")
        board = args[i + 1]
        del args[i : i + 2]
    if "--out" in args:
        i = args.index("--out")
        out = args[i + 1]
        del args[i : i + 2]
    if (
        not board
        and len(args) >= 2
        and args[0] in ("sync", "build", "check")
        and args[1].endswith(".json")
    ):
        board = args.pop(1)
        if len(args) >= 2 and args[1].endswith(".html"):
            out = args.pop(1)
    if not board:
        board = os.environ.get("ORCH_BOARD")
    if not board and os.path.exists(POINTER):
        lines = open(POINTER).read().split("\n")
        board, out = (
            lines[0],
            out or (lines[1] if len(lines) > 1 and lines[1] else None),
        )
    # No board picked: refuse. Only an explicit `bp use` creates one, never another command run from some repo (launch.sh's
    # card check would otherwise make a new board in whatever repo it was started from).
    if not board:
        sys.exit("no board: run `bp use [board.json] [out.html]` first (no argument: this repo's .orch/board.json)")
    return board, out or os.path.join(
        os.path.dirname(os.path.abspath(board)), "orch-board.html"
    )


def normalize(d, notes=None):
    """Load-time fixes and migrations; every fix is reported in `notes` (shown by check/status)."""
    notes = notes if notes is not None else []
    for k, v in (
        ("asks", []),
        ("tasks", []),
        ("usage", []),
        ("log", []),
        ("rules", []),
        ("cfg", {}),
        ("_seen", {}),
    ):
        d.setdefault(k, v)
    for t in d["tasks"]:
        s = str(t.get("s", "")).strip().lower()
        if s in ALIAS:
            notes.append(f"已修正欄位代碼：「{t.get('t')}」 {t['s']} -> {ALIAS[s]}")
            t["s"] = ALIAS[s]
        w = str(t.get("who", "")).strip()
        if w and w not in WHO and w.lower() in WHO_ALIAS:
            t["who"] = WHO_ALIAS[w.lower()]
    if d.get("v") is None:
        # v1 boards sometimes had new log lines inserted at the head instead of appended: put them back in time order.
        log, k = d["log"], 0
        while k < len(log) and not re.search(r"\d\d:\d\d", str(log[k][0])):
            k += 1
        if 0 < k < len(log) and str(log[0][0])[:5] >= max(
            str(e[0])[:5] for e in log[k:]
        ):
            d["log"] = sorted(log[k:], key=lambda e: str(e[0])) + log[:k][::-1]
        d["v"] = 2
    if d["v"] < 3:
        # v3: permanent K numbers (in the order the cards are listed today), H numbers for asks, stray keys folded in.
        n = max([t.get("k", 0) for t in d["tasks"]] + [0])
        for t in d["tasks"]:
            if not t.get("k"):
                n += 1
                t["k"] = n
        d["next_k"] = n + 1
        for i, a in enumerate(d["asks"], 1):
            a.setdefault("h", i)
        d["next_h"] = len(d["asks"]) + 1
        for t in d["tasks"]:
            if t.get(
                "desc"
            ):  # `set desc=` was used as if it were the description; it is the newer text
                t["d"] = t.pop("desc")
            if t.get("title"):
                t.pop("title")
        d["v"] = 3
        notes.append(
            f"已遷移到 v3：{len(d['tasks'])} 張卡編成 K1–K{n}、{len(d['asks'])} 則注意事項編成 H1–H{len(d['asks'])}"
        )
    if d["v"] < 4:
        # v4: a card holds a list of PRs (prs) attached on purpose; their states live in prst. A Done card's PR counts as merged.
        moved = 0
        for t in d["tasks"]:
            n = t.pop("pr", None)
            if n:
                t["prs"] = [int(n)]
                if t["s"] == "done":
                    t["prst"] = {
                        str(n): "closed"
                        if "已關閉" in str(t.get("d", ""))
                        else "merged"
                    }
                moved += 1
        d["v"] = 4
        notes.append(
            f"已遷移到 v4：{moved} 張卡的 PR 改成 prs 清單（一卡可掛多個 PR；bp downgrade 可轉回 v3）"
        )
    d.setdefault("next_k", max([t["k"] for t in d["tasks"]] + [0]) + 1)
    d.setdefault("next_h", max([a.get("h", 0) for a in d["asks"]] + [0]) + 1)
    d.setdefault("next_r", max([r.get("r", 0) for r in d["rules"]] + [0]) + 1)
    have = {u["n"] for u in d["usage"]}
    for name in USAGE_NAMES:
        if name not in have:
            d["usage"].append({"n": name})
    d["usage"] = [u for u in d["usage"] if u["n"] in USAGE_NAMES]
    order = {n: i for i, n in enumerate(USAGE_NAMES)}
    d["usage"].sort(key=lambda u: order.get(u["n"], 99))
    return d


def rules_path(board):
    """調度規則 live in their own file (orch-rules.json beside board.json) so they can be edited by hand or with `bp rule`."""
    return os.path.join(os.path.dirname(os.path.abspath(board)), "orch-rules.json")


def read_rules(board, d, notes):
    p = rules_path(board)
    if os.path.exists(p):
        try:
            d["rules"] = io_read_json(p)
        except ValueError as e:
            notes.append(
                f"規則檔 {short(p)} 不是合法 JSON（{e}），先用 board.json 裡的舊版本"
            )
    for i, r in enumerate(
        d["rules"]
    ):  # hand-added rows may lack a number or a category
        r.setdefault("cat", "其他")
        if not r.get("r"):
            r["r"] = max([x.get("r") or 0 for x in d["rules"]] + [0]) + 1
    d["next_r"] = max([r["r"] for r in d["rules"]] + [0]) + 1
    return d


def write_rules(board, d):
    p = rules_path(board)
    old = open(p).read() if os.path.exists(p) else ""
    new = json.dumps(d["rules"], ensure_ascii=False, indent=1) + "\n"
    if new != old:
        tmp = p + ".tmp"
        open(tmp, "w").write(new)
        os.replace(tmp, p)


def rev_agent_sync(d, wake):
    """A card already in In Review that got a working agent again is not waiting on the user any more.
    Like reset_stall_work's done, the review outlives a working blip (Claude's idle compaction): it falls back only
    once the work holds over two herdr samples and REV_WORKING_S, or at once when a PR's head moved since submission."""
    seen, clock = d["_seen"].setdefault("rev_working", {}), time.time()
    tracked = {}
    for t in d["tasks"]:
        if t["s"] != "rev" or not rev_blockers(d, t, pr_checks=False):
            continue
        row = seen.get(kid(t)) or {"since": clock, "ticks": 0}
        row["ticks"] += 1
        moved = [f"#{n}" for n in prs_of(t) if review_head_changed(t, n)]
        if not moved and (row["ticks"] < 2 or clock - row["since"] < REV_WORKING_S):
            tracked[kid(t)] = row
            continue
        withdraw_review(t)
        t["s"] = "prog"
        why = f"{'、'.join(moved)} 送審後有新 commit" if moved else f"小弟已連續在跑 {int((clock - row['since']) // 60)} 分鐘"
        line = f"{label(t)} 又有小弟在跑（{why}），移回進行中：確認那個小弟在做什麼，做完重新 bp move {kid(t)} rev"
        add_log(d, line)
        wake.append(("now", line))
    d["_seen"]["rev_working"] = tracked


def due_checks(d, wake):
    current = time.time()
    for t in d["tasks"]:
        due = t.get("next_check_ts")
        if due and (t["s"] == "done" or due <= current):
            t.pop("next_check_ts")
            if t["s"] != "done":
                wake.append(("now", f"next-check {status_line(d, t)} | 到了你記的後續檢查時間"))


def user_last_seen(board):
    """Seconds since epoch of the user's last real message, from the UserPromptSubmit hook; 0 when unknown."""
    at = read_json(wfile(board, "user-last.json"), {}).get("ts", 0)
    return at if isinstance(at, (int, float)) else 0


def idle_wake(d, board, live, wake):
    """Once per idle stretch: nothing here repeats until an agent event or the user starts a new one."""
    seen, current = d["_seen"], time.time()
    if any(lvl != "log" for lvl, *_ in wake):
        seen["activity_at"] = current
        seen.pop("idle_fired", None)
    last = seen.setdefault("activity_at", current)
    if user_last_seen(board) > last:
        seen["activity_at"] = last = user_last_seen(board)
        seen.pop("idle_fired", None)
    cards = [t for t in d["tasks"] if t["s"] == "prog"]
    agents_now = d.get("_live") or {}
    running = any((agents_now.get(n) or {}).get("st") == "working" for t in cards for n in split_a(t))
    if live is None or not cards or running or seen.get("idle_fired") or current - last < IDLE_WAKE_S:
        return
    seen["idle_fired"] = True
    wake.append(("now", f"idle {len(cards)} 張進行中的卡沒人在跑，{int((current - last) // 3600)} 小時沒有事件：做一次巡檢；"
                        "沒事就回報一行。"))


def stranded_card(d, t, live):
    """A card in progress with nobody on it and nothing it waits for."""
    if t["s"] != "prog" or any((live.get(n) or {}).get("st") in ("working", "blocked") or (live.get(n) or {}).get("bg") for n in split_a(t)):
        return False
    if t.get("after") or t.get("on") or t.get("dep") or t.get("review_request") or t.get("review_question"):
        return False
    return not (WAITING_ON_OTHERS.search(card_facts(d, t)["wait"]) or WAITING_ON_OTHERS.search(str(t.get("wait") or "")))


def stranded_wake(d, live, wake):
    """Wake orch once per situation; the clock and the once restart when the card gets a new event or note."""
    seen, current = d["_seen"].setdefault("stranded", {}), time.time()
    tracked = {}
    for t in d["tasks"]:
        if not stranded_card(d, t, live):
            continue
        ev = t.get("ev") or {}
        sig = f"{ev.get('ts')}|{t.get('note_at')}"
        row = seen.get(str(t["k"])) or {}
        row = row if row.get("sig") == sig else {"since": current, "sig": sig}
        if not row.get("told") and current - row["since"] >= STRANDED_S:
            row["told"] = True
            last = (f"{ev.get('agent') or owner(t) or '?'} {ev.get('kind')}「{phone_text(str(ev.get('summary', '')))[:40]}」"
                    f"（{str(ev.get('ts', ''))[5:16].replace('T', ' ')}）") if ev.get("kind") else "沒有紀錄"
            wake.append(("now", f"沒人在跑 {label(t)}：沒有 working 小弟，也沒在等 user 或別的卡，已 {int((current - row['since']) // 60)} 分鐘。"
                                f"上次動作：{last}。派工、移 rev 或 backlog，或 bp set {kid(t)} wait=\"在等什麼\""))
        tracked[str(t["k"])] = row
    d["_seen"]["stranded"] = tracked


def is_primary_board(board):
    """Real notifications only for the board this machine actually runs on, never a test's temporary board."""
    if not os.path.exists(os.path.join(HERE, "notify-user.sh")):  # the notify feature is not installed
        return False
    pointer = os.path.join(os.environ.get("ORCH_STATE_DIR") or os.path.expanduser("~/.cache/orchestrator"), "board-path")
    try:
        with open(pointer) as f:
            return os.path.realpath(os.path.expanduser(f.readline().strip())) == os.path.realpath(board)
    except OSError:
        return False


def ask_age(a, current):
    if isinstance(a.get("at_ts"), (int, float)):
        return current - a["at_ts"]
    try:
        when = datetime.strptime(f"{datetime.now(TPE).year}-{a.get('at')}", "%Y-%m-%d %H:%M").replace(tzinfo=TPE)
    except ValueError:
        return None
    return current - when.timestamp()


def auto_notify_jobs(d, board):
    """What the rule used to ask orch to remember. Marked before sending, so the same thing never goes out twice."""
    if not is_primary_board(board):
        return []
    current = time.time()
    sent = d["_seen"].setdefault("auto_notified", [])
    silent = current - user_last_seen(board) >= USER_SILENT_S
    jobs = []
    live_keys = set()

    def once(key, due, job):
        live_keys.add(key)
        if due and key not in sent:
            sent.append(key)
            jobs.append(job)

    for t in d["tasks"]:
        ev = t.get("ev") or {}
        if t["s"] == "done" or ev.get("kind") != "blocked" or ev.get("resolved_at") or not ev.get("ts"):
            continue
        try:
            age = current - datetime.fromisoformat(ev["ts"]).timestamp()
        except ValueError:
            continue
        once(f"blocked:{t['k']}:{ev['ts']}", age >= BLOCKED_NOTIFY_S,
             [f"{label(t)} 卡住了：{ev.get('summary', '')}", "--why", "blocked", "--blocked", "--card", kid(t),
              "--because", "小弟回報被擋超過 10 分鐘，orch 沒有接手", "--tried", "小弟已回報，orch 還沒找到不需授權的做法"])
    for a in d["asks"]:
        age = ask_age(a, current)
        due = silent and age is not None and age >= USER_SILENT_S and bool(a.get("card"))
        if a.get("k") == "要你決定" and all(a.get(x) for x in ("q", "a", "b", "rec")):
            once(f"ask:{a['h']}", due, [f"H{a['h']}：{a['q']}", "--why", "decision", "--card", a.get("card", ""),
                                        "--because", "這題要你本人決定"])
        elif a.get("k") == "要你處理":
            once(f"ask:{a['h']}", due, [f"H{a['h']}：{a.get('t', '')}", "--why", "blocked", "--blocked", "--card",
                                        a.get("card", ""), "--because", "這件事要你親手做", "--tried", "orch 不能代做"])
    in_review = [t for t in d["tasks"] if t["s"] == "rev"]
    if silent and len(in_review) >= 3 and current - d["_seen"].get("auto_review_at", 0) >= REVIEW_NOTIFY_S:
        d["_seen"]["auto_review_at"] = current
        jobs.append(["--review", "--why", "review", "--because", f"{len(in_review)} 張卡等你看"])
    d["_seen"]["auto_notified"] = [k for k in sent if k in live_keys]
    return jobs


def run_notify_jobs(board, jobs):
    script = os.path.join(HERE, "notify-user.sh")
    for job in jobs:
        r = sh("zsh", script, *job, timeout=30, env=dict(os.environ, ORCH_BOARD=os.path.abspath(board)))
        with open(wfile(board, "notify-auto.log"), "a") as f:
            f.write(f"{now()} {job[0][:40]} rc={r.returncode}\n")


def wake_content(d):
    """Only actionable content participates in board-change notifications."""
    content = {
        k: d[k] for k in ("repo", "tasks", "asks", "rules", "log", "usage", "_live",
                          "cfg", "state_note", "seen_at", "ignore", "history_status") if k in d
    }
    content["source_errors"] = {n: s.get("error") for n, s in d.get("sources", {}).items() if s.get("error")}
    content["check"] = d.get("_seen", {}).get("check", [])
    return wake_projection(content)


def wake_projection(content):
    # Reproject old saved snapshots too, so installing a quieter policy is not a change.
    content = json.loads(json.dumps(content))
    for t in content.get("tasks", []):
        for fact in (t.get("prfacts") or {}).values():
            fact.pop("checked_at", None)
    for usage in content.get("usage", []):
        # note contains derived percentages too (agy groups / Cursor Auto and API).
        for field in ("ok", "h5", "wk", "mo", "r5", "rw", "rm", "note"):
            usage.pop(field, None)
    for live in content.get("_live", {}).values():
        live.pop("st", None)
    content["check"] = sorted(set(content.get("check", [])))
    return content


def wake_signature(d):
    return wake_content_signature(wake_content(d))


def wake_content_signature(content):
    return hashlib.sha256(json.dumps(content, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def usage_window(usage, metric, reset_field):
    reset = usage.get(reset_field)
    if not isinstance(reset, str):
        return None
    reset = " ".join(reset.split())
    if reset.lower() in ("", "no active window", "n/a", "unknown", "none", "-"):
        return None  # absence of reset metadata is not a new quota window
    # usage.sh displays only HH:MM for 5h. Use the sample date to distinguish
    # tomorrow's same-clock window while keeping a window stable across midnight.
    short = metric == "h5" and re.fullmatch(r"\d{2}:\d{2}", reset)
    dated = re.fullmatch(r"\d{2}-\d{2} \d{2}:\d{2}", reset)
    if short or dated:
        try:
            current = datetime.now(TPE).replace(tzinfo=None)
            sample = (datetime.strptime(f"{current.year}-" + usage["ok"], "%Y-%m-%d %H:%M")
                      if usage.get("ok") else current)
            if short:
                hour, minute = map(int, reset.split(":"))
                end = sample.replace(hour=hour, minute=minute)
                if end < sample:
                    end += timedelta(days=1)
            else:
                end = datetime.strptime(f"{sample.year}-{reset}", "%Y-%m-%d %H:%M")
                if end - sample < -timedelta(days=180):
                    end = end.replace(year=end.year + 1)
                elif end - sample > timedelta(days=180):
                    end = end.replace(year=end.year - 1)
            return end.strftime("%Y-%m-%d %H:%M")
        except ValueError:
            pass  # imported boards may have no parseable sample date
    return reset


def usage_window_sent(usage, metric, reset_field, state):
    """Retain receipts per window, including windows that reappear in a stale reading."""
    windows = state.setdefault("windows", {})
    previous = usage_window({**usage, reset_field: state.get("reset")}, metric, reset_field)
    if previous:
        saved = windows.setdefault(previous, [])
        for threshold in state["sent"]:
            if threshold not in saved:
                saved.append(threshold)  # migrate the current receipt from the old schema
        state["reset"], state["sent"] = previous, saved
    else:
        state.pop("reset", None)
    reset = usage_window(usage, metric, reset_field)
    if reset:
        if not previous and reset not in windows:
            windows[reset] = list(state["sent"])  # first known reset inherits unscoped receipts
        state["reset"] = reset
        state["sent"] = windows.setdefault(reset, [])
    return state["sent"]


def usage_threshold_wakes(d):
    """Once per account, quota window and threshold; small fluctuations never rearm."""
    accounts = d["_seen"].setdefault("usage_alerts", {})
    wakes = []
    for usage in d["usage"]:
        if usage.get("err"):
            continue  # a failed read can leave stale numeric values on the board
        for metric, reset_field, label, thresholds in (
            ("wk", "rw", "週用量", (75, 90)),
            ("h5", "r5", "5 小時用量", (90,)),
        ):
            value = usage.get(metric)
            if not isinstance(value, (int, float)) or isinstance(value, bool):
                continue
            state = accounts.setdefault(usage["n"], {}).setdefault(metric, {"sent": []})
            sent = usage_window_sent(usage, metric, reset_field, state)
            for threshold in thresholds:
                if value > threshold and threshold not in sent:
                    sent.append(threshold)
                    wakes.append((
                        "now", f"usage-threshold {usage['n']} {label}首次超過 {threshold}%（目前 {value:g}%）",
                        {"kind": "usage-threshold", "account": usage["n"], "metric": metric,
                         "threshold": threshold, "window": state.get("reset", "")},
                    ))
    return wakes


def board_change_needs_orch(before, after):
    """Wake orch only for user decisions/asks and lgtm; check items are board tidying, so they are only logged."""
    if before.get("asks") != after.get("asks") or before.get("rules") != after.get("rules"):
        return True
    old = {t["k"]: (t.get("lgtm"), t.get("dec")) for t in before.get("tasks", [])}
    return any((t.get("lgtm"), t.get("dec")) != old.get(t["k"], (None, None)) for t in after.get("tasks", []))


def board_change_text(before, after):
    absent = object()

    def brief(value):
        if value is absent:
            return "（無）"
        text = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return text if len(text) <= 80 else text[:79] + "…"

    def changes(old, new, field):
        if type(old) is type(new) and old == new:
            return
        if isinstance(old, dict) and isinstance(new, dict):
            for key in sorted(old.keys() | new.keys()):
                yield from changes(old.get(key, absent), new.get(key, absent),
                                   f"{field}.{key}" if field else key)
        elif isinstance(old, list) and isinstance(new, list):
            for i in range(max(len(old), len(new))):
                yield from changes(old[i] if i < len(old) else absent,
                                   new[i] if i < len(new) else absent, f"{field}[{i}]")
        else:
            yield f"{field}: {brief(old)}→{brief(new)}"

    rows = []
    old_cards = {t["k"]: t for t in before.get("tasks", [])}
    new_cards = {t["k"]: t for t in after.get("tasks", [])}
    old_order, new_order = list(old_cards), list(new_cards)
    if old_cards.keys() == new_cards.keys() and old_order != new_order:
        rows.append(f"卡片順序: {brief(old_order)}→{brief(new_order)}")
    for k in sorted(old_cards.keys() | new_cards.keys()):
        old, new = old_cards.get(k, absent), new_cards.get(k, absent)
        if old is absent or new is absent:
            action = "新增" if old is absent else "刪除"
            rows.append(f"K{k} {action}: {brief(old)}→{brief(new)}")
        else:
            rows.extend(row.replace(f"K{k}.", f"K{k} ", 1)
                        for row in changes(old, new, f"K{k}"))
    rows.extend(changes({k: v for k, v in before.items() if k != "tasks"},
                        {k: v for k, v in after.items() if k != "tasks"}, ""))
    return "board-change " + ("；".join(rows) if rows else
                             "前次欄位快照尚未建立，已偵測看板內容變更；本次起保留欄位差異")


def is_orch(d):
    """True only in orch's own pane: HERDR_PANE_ID equals cfg.orch_pane (set by bp use) and there is no ORCH_AGENT,
    not even an empty one. Without a pane id, or with any other pane, it is an agent: env -u ORCH_AGENT is not enough."""
    pane = os.environ.get("HERDR_PANE_ID")
    return "ORCH_AGENT" not in os.environ and bool(pane) and pane == (d.get("cfg") or {}).get("orch_pane")


class Board:
    """Load-modify-save under a lock so the watch's sync and a one-line edit never clobber each other."""

    def __init__(self, path, write=True, orch_edit=False):
        self.path, self.write, self.notes = path, write, []
        self.orch_edit = orch_edit

    def __enter__(self):
        self.lock = open(self.path + ".lock", "w")
        try:
            fcntl.flock(self.lock, fcntl.LOCK_EX)
            with open(self.path, encoding="utf-8") as stream:
                raw = json.load(stream)
            self.data = read_rules(self.path, normalize(raw, self.notes), self.notes)
            self.old_states = {t["k"]: t["s"] for t in self.data["tasks"]}
            self.wake_input = wake_content(self.data)
            self.orch_edit = self.orch_edit and is_orch(self.data)
            # Keep the prior committed values so edits made outside Board can also be described.
            snapshot = self.data["_seen"].get("wake_content")
            self.wake_content_before = wake_projection(snapshot) if snapshot is not None else self.wake_input
            self.wake_before = (wake_content_signature(self.wake_content_before) if snapshot is not None
                                else self.data["_seen"].get("wake_signature", wake_signature(self.data)))
            return self.data
        except BaseException:
            # __exit__ is not called when __enter__ fails; release the held lock here.
            self.lock.close()
            raise

    def prepare_done(self):
        # Single invariant for add/move/set (including aliases), and future Done entries.
        fill_sprint(self.data)
        for t in self.data["tasks"]:
            if t["s"] == "done" and self.old_states.get(t["k"]) != "done":
                prepare_done(self.data, t)

    def __exit__(self, exc, _value, _traceback):
        try:
            if not exc and self.write:
                self.prepare_done()
                content = wake_content(self.data)
                signature = wake_content_signature(content)
                wakes = usage_threshold_wakes(self.data)
                self.data["_seen"]["wake_signature"] = signature
                self.data["_seen"]["wake_content"] = content
                self.data["rev"] = self.data.get("rev", 0) + 1
                write_rules(self.path, self.data)
                tmp = self.path + ".tmp"
                with open(tmp, "w") as f:
                    json.dump(self.data, f, ensure_ascii=False, indent=1)
                os.replace(tmp, self.path)
                # An orch CLI edit acknowledges its own result, not an earlier external edit.
                notify_content = self.wake_input if self.orch_edit else content
                if wake_content_signature(notify_content) != self.wake_before:
                    level = "now" if board_change_needs_orch(self.wake_content_before, notify_content) else "log"
                    wakes.insert(0, (level, board_change_text(self.wake_content_before, notify_content)))
                queue_wake(self.path, wakes)
        finally:
            fcntl.flock(self.lock, fcntl.LOCK_UN)
            self.lock.close()


def prepare_done(d, t):
    """Save the card's results before Done. When the result plan does not fit, back them up on our own first: copy
    results reported from outside the worktrees into it, write the drafted plan (the old one is kept as .bak) and save
    again. Only a save that succeeds lets Done go on; otherwise the old plan comes back and Done is refused."""
    try:
        return result_gate.prepare_done(d, t)
    except (OSError, ValueError, KeyError, TypeError) as first:
        try:
            how = result_gate.auto_backup(d, t)
        except (OSError, ValueError, KeyError, TypeError) as e:
            raise SystemExit(f"K{t['k']} 結果未保存：{first}（自動備份也沒成功：{e}）") from e
        if not how:
            raise SystemExit(f"K{t['k']} 結果未保存：{first}") from first
        warn(d, t, "結果清單對不上，已自動備份後保存", [how])
        return t["saved_results"]


def io_read_json(path):
    """Strict JSON reads close short-lived handles and propagate failure, never empty board state."""
    try:
        with open(path, encoding="utf-8") as stream:
            return json.load(stream)
    except OSError as exc:
        raise OSError(exc.errno, "看板 JSON 無法讀取：" + os.path.basename(str(path))) from exc
    except ValueError as exc:
        raise ValueError("看板 JSON 無法解析：" + os.path.basename(str(path))) from exc


def load(board, notes=None):
    notes = notes if notes is not None else []
    return read_rules(board, normalize(io_read_json(board), notes), notes)


def find(d, ref):
    ref = str(ref).strip()
    m = re.fullmatch(r"[Kk](\d+)", ref)
    if m:
        hit = next((t for t in d["tasks"] if t["k"] == int(m.group(1))), None)
        if not hit:
            sys.exit(f"沒有 {ref.upper()} 這張卡（bp ls 看全部）")
        return hit
    if re.fullmatch(r"\d+", ref):
        sys.exit(
            f"'{ref}' 是純數字：請用 K 編號（K{ref}）或 PR 號（#{ref}）。不再接受位置序號，避免移錯卡。"
        )
    m = re.fullmatch(r"#(\d+)", ref)
    if m:
        hits = [t for t in d["tasks"] if int(m.group(1)) in prs_of(t)]
        live_hits = [t for t in hits if t["s"] != "done"]
        if len(hits) == 1 or len(live_hits) == 1:
            return (live_hits or hits)[0]
        sys.exit(
            f"#{m.group(1)} 對到 {len(hits)} 張卡"
            + (
                ("：" + " / ".join(label(t) for t in hits) + "；請用 K 編號")
                if hits
                else ""
            )
        )
    hits = [t for t in d["tasks"] if ref in t.get("t", "")]
    if len(hits) == 1:
        return hits[0]
    sys.exit(
        f"'{ref}' 對到 {len(hits)} 張卡"
        + (
            "：" + " / ".join(label(t) for t in hits[:8]) + "；請用 K 編號"
            if hits
            else ""
        )
    )


def find_ask(d, ref):
    ref = str(ref).strip()
    m = re.fullmatch(r"[Hh](\d+)", ref)
    if m:
        hit = next((a for a in d["asks"] if a.get("h") == int(m.group(1))), None)
        if hit:
            return hit
        sys.exit(f"沒有 {ref.upper()}")
    if ref.isdigit():
        sys.exit(f"請用 H 編號（H{ref}），不接受位置序號")
    hits = [a for a in d["asks"] if ref in ask_text(a)]
    if len(hits) == 1:
        return hits[0]
    sys.exit(
        f"'{ref}' 對到 {len(hits)} 則注意事項"
        + ("：" + " / ".join(f"H{a['h']}" for a in hits) if hits else "")
    )


def ask_text(a):
    return " ".join(str(a.get(k, "")) for k in ("t", "q", "a", "b", "rec"))


def put_first_done(d, t):
    if t in d["tasks"]:
        d["tasks"].remove(t)
    i = next((i for i, x in enumerate(d["tasks"]) if x["s"] == "done"), len(d["tasks"]))
    d["tasks"].insert(i, t)


def add_log(d, text):
    d["log"].append([now(), text])


def is_local_result(value):
    """An index only: never open/fetch the reported path (preservation is phase 3)."""
    return bool(re.match(r"^(?:/|\./|\.\./|~/|file:|\.orch/)", str(value or "")))


def local_result(t):
    return next((str(t[k]) for k in ("res_path", "l") if is_local_result(t.get(k))), "")


def user_action_requested(t):
    return any((t.get(k) or {}).get("user_action") for k in ("review_request", "review_question"))


def has_result(t):
    return bool(
        user_action_requested(t)
        or prs_of(t)
        or re.match(r"^https?://", str(t.get("l", "")), re.I)
        or local_result(t)
    )


def result_links(t, repo=""):
    """[(kind, url)] the user can open on a phone. kind: PR / 報告 / 連結."""
    out = []
    for n in prs_of(t):
        out.append(("PR", f"https://github.com/{repo}/pull/{n}"))
    link = str(t.get("l", ""))
    if re.match(r"^https?://", link, re.I):
        out.append(
            (
                "報告"
                if re.search(
                    r"claude\.ai/(code/)?artifact|outline\.|docs\.google", link
                )
                else "連結",
                link,
            )
        )
    elif local_result(t):
        out.append(("檔案（僅筆電）", local_result(t)))
    return out


def need_result(d, t):
    if not has_result(t):
        sys.exit(
            f"{label(t)} 沒有結果（PR、網址或本機檔案），不能放 In Review：bp move {kid(t)} rev --l <url|檔案路徑>"
        )


def check_text(*texts):
    try:
        validate_text(*texts)
    except ValueError as exc:
        sys.exit(str(exc))


def pr_review_gap(d, n):
    """Local evidence only: the merge gate still checks the head. No repo_dir means this board cannot tell."""
    root = d.get("cfg", {}).get("repo_dir")
    if not root:
        return ""
    reviews = os.path.join(root, ".orch", "reviews")
    for kind, pattern in (("程式審查", f"pr-{n}-codereview-round*.md"), ("安全審查", f"pr-{n}-security*.md")):
        files = glob.glob(os.path.join(reviews, pattern))
        if not files:
            return f"#{n} 還沒有{kind}"
        with open(max(files, key=os.path.getmtime), encoding="utf-8") as f:
            if not rev_gate.pr_gate.passed(f.read()):
                return f"#{n} 最新的{kind}不是通過"
    return ""


SHELLS_OK_AFTER = ("done", "pr-open")


def shells_after_done(d, t, n):
    """Working only because shells were left open, after this agent's last report on this card said done or pr-open:
    a dev server or watch it left behind, not work. Without such a report the shells may be the work itself."""
    a = (d.get("_live") or {}).get(n) or {}
    last = d.get("_seen", {}).get("stall_reports", {}).get(kid(t), {}).get(n, {}).get("kind")
    # bg: the turn hook saw this agent's last turn end on a running background task (a build or tests it started
    # after more work came in), so the shell is work even though the last report is still the earlier done.
    return bool(a.get("shells_only")) and not a.get("bg") and last in SHELLS_OK_AFTER


def rev_findings(d, t, pr_checks=True, user_action=False):
    """(hard, soft): why this whole card is not ready for the user. Hard ones refuse the move: an agent still working,
    a PR whose state cannot be read, a draft, another repo's PR that cannot be found. Soft ones (the series not done,
    CI not green, a review missing or on an old head, a UI card nobody tried) are orch's call: the move goes ahead with
    a warning. --user-action skips the series check. pr_checks=False is tick's quick look: working agents only."""
    live = d.get("_live") or {}
    hard = [f"{n} 還在跑" for n in split_a(t)
            if (live.get(n) or {}).get("st") == "working" and not shells_after_done(d, t, n)]
    soft = []
    if not pr_checks:
        return hard, soft
    rest = str(t.get("rest") or "").strip()
    if rest != "無" and not user_action:
        soft.append(f"同系列還沒做完：{rest}" if rest else f"沒寫同系列還剩什麼（做完了 bp set {kid(t)} rest=無）")
    reviews = os.path.join(d.get("cfg", {}).get("repo_dir") or "", ".orch", "reviews")
    unreadable = bool(d.get("sources", {}).get("github", {}).get("error"))
    for n in prs_of(t):
        if pr_state(t, n) in ("merged", "closed"):
            continue
        if unreadable:
            hard.append(f"#{n} 的 GitHub 狀態讀不到，不能確認")
            continue
        fact = (t.get("prfacts") or {}).get(str(n), {})
        if fact.get("draft"):
            hard.append(f"#{n} 還是 draft")
            continue
        ci = (t.get("prci") or {}).get(str(n)) or "CI 尚未確認"
        if ci != "CI 綠":
            soft.append(f"#{n} {ci}")
        gap = pr_review_gap(d, n)
        if not gap and d.get("cfg", {}).get("repo_dir"):
            gap = rev_gate.review_gap(reviews, "", n, fact.get("head"), f"#{n}", root=d["cfg"]["repo_dir"])
        if gap:
            soft.append(gap)
    for repo, n in rev_gate.other_repo_prs(t, d.get("repo", "")):
        for gap in rev_gate.other_repo_gaps(reviews, repo, n):
            (hard if "查不到" in gap or "draft" in gap else soft).append(gap)
    ui = rev_gate.ui_gap(t)
    return hard, soft + ([ui] if ui else [])


def rev_blockers(d, t, pr_checks=True):
    """Every finding, hard and soft (bp rev-check lists them all; tick's quick look uses only the working agents)."""
    hard, soft = rev_findings(d, t, pr_checks)
    return hard + soft


def refuse_rev(t, blockers):
    sys.exit(
        f"{label(t)} 還沒好，先留進行中，全部好了一次交：" + "；".join(blockers)
        + f"。沒人在跑、只等 user 親手做時才用 bp move {kid(t)} rev --user-action \"要他做什麼\""
    )


def warn(d, t, what, items):
    """Do as orch asked, but say what it skipped: on stderr and as a board log line."""
    line = f"{label(t)} {what}：" + "；".join(items)
    print(f"⚠ {line}", file=sys.stderr)
    add_log(d, "提醒：" + line)


def gate_rev(d, t, user_action=False):
    """bp move/set … rev: hard findings refuse; soft ones are logged as a warning and the card moves. Only orch's own
    pane may overrule a soft one: anywhere else (a worker, a pane that is not cfg.orch_pane) every finding refuses."""
    hard, soft = rev_findings(d, t, user_action=user_action)
    if not is_orch(d) and soft:
        refuse_rev(t, hard + soft + ["（不是 orch 的 pane：只有 orch 能照指示略過這些）"])
    if hard:
        refuse_rev(t, hard)
    if soft:
        warn(d, t, "照指示送審，但這些還沒好", soft)
        t["_rev_warned"] = soft  # request_review carries it to the user


def series_tokens(title):
    text = str(title).lower()
    words = {w for w in re.findall(r"[a-z][a-z0-9_-]{2,}", text) if w not in SERIES_STOPWORDS}
    grams = set()
    for run in re.findall(r"[\u4e00-\u9fff]{2,}", text):
        grams |= {run[i:i + 2] for i in range(len(run) - 1)}
    return words, grams


def similar_cards(d, t, title, desc):
    """Live cards this new one probably belongs to. A cheap hint on purpose: --new-scope answers a wrong guess."""
    words, grams = series_tokens(title)
    named = {int(k) for k in re.findall(r"(?<![A-Za-z0-9])K(\d+)(?!\d)", f"{title} {desc}")}
    out = []
    for o in d["tasks"]:
        if o is t or o["s"] not in ("todo", "prog", "rev"):
            continue
        other_words, other_grams = series_tokens(o["t"])
        common = grams & other_grams
        by_grams = len(common) >= 2 and len(common) * 2 >= min(len(grams), len(other_grams))
        if words & other_words or by_grams or o["k"] in named or set(prs_of(t)) & set(prs_of(o)):
            out.append(o)
    return out


def rule_text_problems(cat, text):
    out = []
    if cat != "授權" and len(text) > RULE_CHAR_CAP:
        out.append(f"非授權類一條 {RULE_CHAR_CAP} 字內（現在 {len(text)} 字）")
    if re.search(r"(?<![\d.$])\d{1,2}[-/]\d{1,2}(?![\d-])|\d{1,2}月\d{1,2}日", text):
        out.append("不寫日期，來源記在中繼資料")
    if re.search(r"(?<![A-Za-z0-9])R\d{2,3}(?!\d)", text):
        out.append("不互引規則編號，要提別條就寫主題")
    return out


def ask_problems(kind, text, kv, card, is_pr_ask):
    """Every format problem of a bp ask at once (the PR gate's evidence checks come after, one PR at a time)."""
    out = []
    if kind not in CHIP:
        out.append(f"種類要是 {'、'.join(CHIP)} 其中一個（現在是「{kind}」）")
    if not str(text).strip():
        out.append("少了要問的那句話")
    for name, value in (("問題", text), ("--a", kv.get("a")), ("--b", kv.get("b")), ("--rec", kv.get("rec"))):
        try:
            validate_text(value)
        except ValueError as exc:
            out.append(f"{name} {str(exc).split('，')[0]}")
    purpose = kv.get("purpose", "")
    if purpose and purpose != "merge":
        out.append("--purpose 只接受 merge")
    if kind == "決定":
        if kv.get("needs-user") not in NEEDS_USER:
            out.append("決定題只給要 user 本人的事，--needs-user 要是 " + "|".join(NEEDS_USER)
                       + "（其他取捨 orch 自己決定、記在卡上）")
        missing = [f"--{k}" for k in ("a", "b", "rec") if not kv.get(k)]
        if missing:
            out.append("決定題要固定格式，少了 " + " ".join(missing))
    if is_pr_ask:
        if not card or purpose != "merge":
            out.append("PR 請求要有 --card K… 和 --purpose merge")
        elif re.fullmatch(r"[\w.-]+/[\w.-]+#\d+", str(kv.get("pr") or "")):
            repo, n = str(kv["pr"]).split("#")
            if (repo.lower(), int(n)) not in {(r.lower(), m) for r, m in rev_gate.other_repo_prs(card, "")}:
                out.append(f"{kv['pr']} 不在 {kid(card)} 上：先 bp set {kid(card)} xprs={kv['pr']}")
        elif kv.get("pr") and int(str(kv["pr"]).lstrip("#") or 0) not in prs_of(card):
            out.append(f"PR {kv['pr']} 不在 {kid(card)} 上（卡上有：{'、'.join(f'#{n}' for n in prs_of(card)) or '沒有'}）")
        elif not kv.get("pr") and not prs_of(card):
            out.append(f"{kid(card)} 上沒有 PR")
    return out


def ask_example(kind, text, kv, card, is_pr_ask):
    """One bp ask line that fixes the format: the caller's own values, <placeholders> only where something is missing."""
    q = shlex.quote
    kind = kind if kind in CHIP else ("決定" if kv.get("a") or kv.get("rec") else "確認")
    parts = ["bp", "ask", kind, q(phone_text(text).strip() or "<要問 user 的一句話>")]
    if is_pr_ask:
        parts += ["--card", kid(card) if card else "K<n>", "--purpose", "merge"]
        if kv.get("pr"):
            parts += ["--pr", str(kv["pr"])]
    elif card:
        parts += ["--card", kid(card)]
    if kind == "決定":
        for k, hint in (("a", "<選 A 會怎樣>"), ("b", "<選 B 會怎樣>"), ("rec", "<我建議>")):
            parts += [f"--{k}", q(phone_text(kv[k]) if kv.get(k) else hint)]
        parts += ["--needs-user", kv["needs-user"] if kv.get("needs-user") in NEEDS_USER
                  else q("<" + "|".join(NEEDS_USER) + " 選一個>")]
    return " ".join(parts)


RULE_SOFT = ("非授權類一條", "不寫日期")  # length and dates warn; cross references still refuse


def check_rule_text(cat, text):
    """Refuses a rule only for what it must not hold (another rule's number); length and dates come back as warnings."""
    problems = rule_text_problems(cat, text)
    hard = [p for p in problems if not p.startswith(RULE_SOFT)]
    if hard:
        sys.exit("規則不收：" + "；".join(hard))
    return [p for p in problems if p.startswith(RULE_SOFT)]


def parse_check_time(v):
    """+2h, +30m, HH:MM (next occurrence) or MM-DD HH:MM, as epoch seconds."""
    current = datetime.now(TPE)
    m = re.fullmatch(r"\+(\d+)([hm])", v)
    if m:
        return int(current.timestamp()) + int(m.group(1)) * (3600 if m.group(2) == "h" else 60)
    m = re.fullmatch(r"(\d{2}):(\d{2})", v)
    try:
        if m:
            when = current.replace(hour=int(m.group(1)), minute=int(m.group(2)), second=0, microsecond=0)
            return int((when if when > current else when + timedelta(days=1)).timestamp())
        when = datetime.strptime(f"{current.year}-{v}", "%Y-%m-%d %H:%M").replace(tzinfo=TPE)
        return int((when if when > current else when.replace(year=current.year + 1)).timestamp())
    except ValueError:
        sys.exit("next-check 要像 +2h、+30m、21:30 或 01-15 09:00")


