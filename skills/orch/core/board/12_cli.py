# ---------- CLI ----------


def opts(
    args,
    flags=(
        "quiet",
        "force",
        "close-idle",
        "events-only",
        "usage",
        "fresh",
        "pronly",
        "check",
        "keep",
        "question",
        "revoke",
        "resume",
        "replace-all",
    ),
):
    pos, kv = [], {}
    i = 0
    while i < len(args):
        a = args[i]
        if a.startswith("--"):
            k = a[2:]
            if k in flags:
                kv[k] = True
                i += 1
                continue
            kv[k] = args[i + 1]
            i += 2
            continue
        pos.append(a)
        i += 1
    return pos, kv


SPEC_PARTS = (("目標", "目標"), ("驗收條件", "驗收條件"), ("不能變", "哪些行為不能變"), ("不做", "不做什麼"))
BIG_EST_MIN = 24 * 60  # over a day
SPEC_ROLES = ("dev", "errand", "review")  # the brief's role; errand and review are not held back by a missing spec
# What decides whether a card is large: orch's to write, not an agent's. by_agent marks a card an agent opened.
SPEC_FIELDS = ("size", "e", "est", "ws", "spec", "by_agent")


def big_card_why(t):
    """Why a card counts as large: size=L (e=l), an estimate over a day, or two or more workspaces."""
    why = []
    if t.get("by_agent"):  # an agent's own new card could be the large one split off small: orch sizes it first
        why.append(f"{t['by_agent']} 開的卡")
    if isinstance(t.get("e"), (int, float)) and t["e"] >= EFFORT["l"]:
        why.append("size=L")
    est = stuck_watch.minutes(t.get("est"))
    if est and est > BIG_EST_MIN:
        why.append(f"估時 {t['est']}")
    ws = [x for x in str(t.get("ws", "")).split(",") if x.strip()]
    if len(ws) >= 2:
        why.append(f"跨 {len(ws)} 個 workspace")
    return why


def spec_file_problem(path):
    if not os.path.isabs(str(path)) or not os.path.isfile(path):
        return "spec 要是存在的檔案，寫絕對路徑"
    try:
        with open(path, encoding="utf-8") as f:
            text = f.read()
    except (OSError, UnicodeDecodeError):
        return "spec 讀不出來"
    heads = [x for x in text.splitlines() if re.match(r"\s*#", x)]
    missing = [name for key, name in SPEC_PARTS if not any(key in h for h in heads)]
    if missing:
        return "spec 缺段落：" + "、".join(missing)
    if "待填" in text:
        return "spec 還有「待填」"
    return ""


def spec_sha(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def spec_gate(t, role="dev", orch=False):
    """'' when an agent with this brief role may start on t; otherwise what is missing and the command that fixes it.
    Only orch's own launches (orch=is_orch(d)) honour an errand/review role: from anywhere else a large card needs the spec."""
    why = big_card_why(t)
    if not why or (role in ("errand", "review") and orch):
        return ""
    head = f"{label(t)} 是大卡（{'、'.join(why)}），還沒有核准的 spec"
    if t.get("by_agent"):
        head += f"（orch 看過確定不大就 bp set {kid(t)} by_agent=，大小照 size/est/ws 判斷）"
    spec = t.get("spec")
    if not spec:
        return (head + "：先寫產品層 spec（templates/SPEC.md：目標、驗收條件、哪些行為不能變、不做什麼；可以派 errand 寫），"
                f"bp set {kid(t)} spec=<絕對路徑>，user 在對話明示核准後 bp decide {kid(t)} \"spec 核准：…\" --spec")
    problem = spec_file_problem(spec)
    if problem:
        return f"{head}：{problem}"
    if (t.get("spec_ok") or {}).get("sha") != spec_sha(spec):
        again = "（核准後檔案又改過）" if t.get("spec_ok") else ""
        return f"{head}{again}：user 在對話明示核准後 bp decide {kid(t)} \"spec 核准：…\" --spec"
    return ""


def result_plan(d, t, write=False):
    """Print a result plan drafted from the card's result_sources as a diff against the current one, and whether Done
    would accept it; --write (orch's pane only) saves it once it passes. Never moves the card."""
    try:
        root = result_gate.main_root(d)
        path = root / f".orch/result-plans/K{t['k']}.json"
        current = json.loads(result_gate.regular(path)) if path.exists() else None
        plan, notes = result_gate.draft_plan(d, t, current)
    except (result_gate.ResultError, OSError, ValueError) as e:
        sys.exit(f"{label(t)} 的結果清單草稿做不出來：{e}")
    before = json.dumps(current, ensure_ascii=False, indent=2) + "\n" if current is not None else ""
    after = json.dumps(plan, ensure_ascii=False, indent=2) + "\n"
    import difflib
    diff = "".join(difflib.unified_diff(before.splitlines(True), after.splitlines(True),
                                        f"K{t['k']}.json（現在）", f"K{t['k']}.json（草稿）"))
    print(diff or f"K{t['k']}.json：草稿和現在的清單一樣")
    for note in notes:
        print(f"要先處理：{note}")
    try:
        result_gate.inventory(d, t, plan=plan)
        problem = ""
    except (result_gate.ResultError, OSError) as e:
        problem = str(e)
    print(f"草稿還過不了保存檢查：{problem}" if problem else "草稿能過保存檢查（還沒移卡）")
    if not write:
        if problem or notes:
            sys.exit(1)
        if diff:
            print(f"確認後寫入：bp result-plan {kid(t)} --write")
        return
    if not is_orch(d):
        sys.exit("只有 orch 的 pane 能寫入結果清單")
    if problem or notes:
        sys.exit("草稿還過不了，沒有寫入")
    if any(x.is_symlink() for x in [path, *path.parents]):
        sys.exit(f"結果清單路徑不能是 symlink：{path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".K{t['k']}.", suffix=".json")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(after)
    os.replace(tmp, path)
    print(f"已寫入 {path}")


def coerce(k, v):
    if k == "e":
        return EFFORT.get(v) if v in EFFORT else int(v)
    if k == "s":
        v = ALIAS.get(v, v)
        if v not in COLS:
            sys.exit(f"column must be one of {COLS}")
    if k == "who" and v not in WHO and v.lower() in WHO_ALIAS:
        return WHO_ALIAS[v.lower()]
    if k == "k":
        sys.exit("K 編號是永久的，不能改")
    if k == "sp" and not re.fullmatch(r"s\d+", v):
        sys.exit("sprint 標籤要像 s4（清掉用 sp=）")
    return v


def set_prs(d, t, ns):
    for n in ns:
        attach_pr(d, t, n)
    t["prs"] = list(dict.fromkeys(ns))
    for k in ("prst", "prci", "prfacts"):
        if t.get(k):
            t[k] = {n: v for n, v in t[k].items() if int(n) in ns}
    if not ns:
        for k in ("prs", "prst", "prci", "ci", "sz", "gen", "on", "draft", "do_auto"):
            t.pop(k, None)


def open_pr_names(t):
    """This card's open PRs, its own repo's and other repos' (one card, one PR)."""
    names = [f"#{n}" for n in prs_of(t) if pr_state(t, n) not in ("merged", "closed")]
    return names + [k for k, f in (t.get("xprfacts") or {}).items() if isinstance(f, dict) and f.get("st") == "open"]


def rule_warn(d, name, soft):
    """A rule over the length cap or with a date is recorded as asked, with a warning and a board log line."""
    if soft:
        line = f"{name} 照記了，但" + "；".join(soft)
        print(f"⚠ {line}", file=sys.stderr)
        add_log(d, "提醒：" + line)


def pr_branch(board, repo, n, own_repo):
    """The head branch of an open PR from the updater's PR cache ('' when it is not there)."""
    name = "pr-cache.json" if repo == own_repo else "pr-cache-" + re.sub(r"[^A-Za-z0-9_.-]", "_", repo.lower()) + ".json"
    try:
        return str(read_json(wfile(board, name))["prs"][str(n)].get("headRefName") or "")
    except (KeyError, TypeError, AttributeError):
        return ""


def one_pr_line(board, d, t):
    """One card, one PR, said in the brief: with the card's open PR and its branch when it has one."""
    line = "這張卡只開一張 PR"
    if t is None:
        return line + "。"
    if str(t.get("split") or "").strip():
        return line + f"（orch 已允許拆：{t['split']}）。"
    opened = open_pr_names(t)
    if not opened:
        return line + "：開好後之後的修改都推到同一個分支。"
    first = opened[0]
    repo, _, n = first.rpartition("#")
    branch = pr_branch(board, repo or d.get("repo", ""), n, d.get("repo", ""))
    return line + f"：已有 {first}" + (f"（分支 {branch}）" if branch else "") + "，修改推到它的分支，不要開新的 PR。"


def apply_fields(d, t, kv):
    agent_sized = [k for k in kv if k in SPEC_FIELDS]
    if agent_sized and not is_orch(d):
        sys.exit(f"不是 orch 的 pane（HERDR_PANE_ID 不等於 cfg.orch_pane）不可改 {'、'.join(agent_sized)}：大卡判定與 spec "
                 "由 orch 設；小弟要改就用 report.sh question 請 orch 改")
    if "split" in kv and not is_orch(d):
        sys.exit("不是 orch 的 pane 不可設 split：一張卡只開一張 PR，要拆成兩張由 orch 寫理由（bp set Kn split=\"<理由>\"）")
    for k, v in kv.items():
        if k in ("quiet", "force", "keep", "question", "review-prs", "resume"):
            continue
        if k in ("lgtm", "review_request", "review_question", "review_suspended", "prfacts", "dec", "dec_meta",
                 "spec_ok"):
            sys.exit(
                f"{k} 是結構化事實，不能用 set 改文字；放行請用 bp lgtm，送審請用 bp move … rev"
            )
        if k == "s" and coerce(k, v) != "rev":
            withdraw_review(t)
        if k in ("wait", "do") and v != "":
            problems = line_problems(v, t)
            hard = [p for p in problems if not line_soft(p)]
            if hard:
                fixed = fix_line(v, t)
                sys.exit(
                    f"{label(t)} 的 {k} 沒寫入：{'；'.join(problems)}。卡片只放一句話（{LINE_MAX} 個全形字內），細節放 PR 或報告"
                    + (f"\n改成這樣就會過：bp set {kid(t)} {shlex.quote(f'{k}={fixed}')}" if fixed else "")
                )
            if problems:  # only too long or a laptop path: written as asked (the page hides paths), with a warning
                fixed = fix_line(v, t)
                warn(d, t, f"的 {k} 照寫了", problems + ([f"建議改成：{fixed}"] if fixed else []))
        if k in ("wait", "do", "step", "flag"):
            t["note_at"] = orch_events.now_iso()
        if k == "pr":  # pr=N attaches one more PR; pr= clears them all
            before = open_pr_names(t)
            set_prs(d, t, prs_of(t) + [int(str(v).lstrip("#"))] if v != "" else [])
            added = f"#{str(v).lstrip('#')}"
            if v != "" and before and added not in before and not str(t.get("split") or "").strip():
                line = (f"{label(t)} 已有 {'、'.join(before)} 還開著，又掛上 {added}：一張卡應該只有一張 PR"
                        f"（真的要拆，bp set {kid(t)} split=\"<理由>\"）")
                print(f"⚠ {line}", file=sys.stderr)
                add_log(d, "第二張 PR：" + line)
            continue
        if k == "prs":  # prs=881,882 replaces the list
            set_prs(
                d,
                t,
                [int(x.strip().lstrip("#")) for x in str(v).split(",") if x.strip()],
            )
            continue
        if k == "size":  # size=S|M|L is the effort estimate e=s|m|l; L makes a card large (spec first)
            if v == "":
                t.pop("e", None)
            elif str(v).lower() in EFFORT:
                t["e"] = EFFORT[str(v).lower()]
            else:
                sys.exit("size 要是 S、M 或 L")
            continue
        if k == "est" and v != "" and stuck_watch.minutes(v) is None:
            sys.exit("est 要像 90m、3h、2d（分鐘、小時、天）")
        if k == "spec":
            if v != "":
                problem = spec_file_problem(v)
                if problem:
                    sys.exit(f"{label(t)} 的 spec 沒寫入：{problem}（範本 templates/SPEC.md）")
            if v != t.get("spec"):
                t.pop("spec_ok", None)  # a different file needs its own approval
        if k == "next-check":
            t.pop("next_check_ts", None)
            if v != "":
                t["next_check_ts"] = parse_check_time(v)
            continue
        if k == "pronly":
            if v in ("", "0", "no", "false"):
                t.pop("pronly", None)
            else:
                t["pronly"] = True
            continue
        if v == "":
            t.pop(k, None)
        else:
            t[k] = coerce(k, v)


def pr_gate(d, t, n, mode="review", repo=None):
    if not os.path.exists(os.path.join(HERE, "pr-gate.sh")):
        return "沒裝審查流程（review 功能）：跑 corvo-update 裝上，或請 user 親自確認審查和 CI", None
    if not n or not d.get("cfg", {}).get("repo_dir"):
        return "缺 PR 或 cfg.repo_dir，不能查證審查", None
    # Evidence only. A board record cannot grant permission: anything on this machine can write it.
    env = dict(os.environ, ORCH_ROOT=d["cfg"]["repo_dir"])
    r = sh(
        "sh",
        os.path.join(HERE, "pr-gate.sh"),
        str(n),
        repo or d["repo"],
        "--mode",
        "review",
        env=env,
        timeout=120,
    )
    if r.returncode:
        return (r.stdout + r.stderr).strip(), None
    match = re.fullmatch(
        r"READY \(review\) #" + str(n) + r" head=([0-9a-f]{40}) base=[0-9a-f]{40}",
        r.stdout.strip(),
    )
    if match is None:
        return "gate 沒回傳可核對的目前 head", None
    head = match.group(1)
    if mode == "merge":
        grant = user_lgtm(t).get(str(n), {})
        if (
            grant.get("by") != "user"
            or not grant.get("source")
            or not grant.get("at")
            or (grant.get("heads") or {}).get(str(n)) != head
        ):
            return (
                f"#{n} 缺目前 head 的正式 user lgtm（未知／舊 head／撤回都不算）",
                None,
            )
    return "", head


XPR_REF = re.compile(r"([\w.-]+/[\w.-]+)#(\d+)")


def find_xpr(d, repo, n):
    hits = [t for t in d["tasks"] if (repo.lower(), n) in {(r.lower(), m) for r, m in other_repo_prs_of(d, t)}]
    live = [t for t in hits if t["s"] != "done"]
    if not (live or hits):
        sys.exit(f"{repo}#{n} 不在任何卡上：先 bp set Kn xprs={repo}#{n}")
    return (live or hits)[0]


def merge_check_xpr(d, t, repo, n):
    """merge_check for a PR in another repo: the board's last facts for it, open questions naming it, the card's
    blockers, then the same evidence gate (reviews kept under <repo>-pr-N-*.md in this board's .orch/reviews)."""
    key = f"{repo}#{n}"
    f = (t.get("xprfacts") or {}).get(key) or next(
        (v for k, v in (t.get("xprfacts") or {}).items() if k.lower() == key.lower()), None)
    why = []
    if not f:
        why.append(f"{key} 看板還沒確認過（等下一輪更新）")
    elif f.get("error"):
        why.append(f"{key} 上次讀取失敗，資料是舊的")
    elif f.get("st") in ("merged", "closed"):
        why.append(f"{key} 已經{'merge' if f['st'] == 'merged' else '關閉'}")
    elif f.get("st") != "open":
        why.append(f"{key} 查不到")
    else:
        if f.get("ci") != "CI 綠":
            why.append(f"{key} CI 不是綠的（{f.get('ci') or '未知'}）")
        if f.get("merge") == "DIRTY":
            why.append("有衝突")
        if f.get("draft"):
            why.append("還是 draft")
    for a in d["asks"]:
        if re.search(re.escape(key) + r"(?!\d)", ask_text(a), re.I):
            why.append(f"H{a['h']} 還沒回答：{(a.get('q') or a['t'])[:50]}")
    if t.get("flag"):
        why.append(t["flag"])
    if t.get("review_suspended"):
        why.append("新阻塞尚未由 orch 明示恢復送審")
    error, _ = pr_gate(d, t, n, repo=repo)
    if error:
        why.append(error)
    return why


def clear_lgtm_asks(d, t, granted_prs):
    approved = user_lgtm(t)
    scope = set(granted_prs)
    for a in list(d["asks"]):
        if a.get("purpose") != "lgtm" or a.get("card") != kid(t) or not a.get("prs"):
            continue  # generic/legacy H, merge requests and other cards are never inferred from prose
        pending = []
        for n in a["prs"]:
            head = (a.get("heads") or {}).get(str(n))
            grant = approved.get(str(n), {})
            if not (
                n in scope
                and head
                and grant.get("by") == "user"
                and grant.get("source")
                and grant.get("at")
                and (grant.get("heads") or {}).get(str(n)) == head
            ):
                pending.append(n)
        if pending == a["prs"]:
            continue
        if not pending:
            d["asks"].remove(a)
        else:
            a.setdefault("request_text", a.get("q") or a.get("t", ""))
            a["prs"] = pending
            a["heads"] = {str(n): a["heads"][str(n)] for n in pending}
            a["t"] = (
                "尚待 lgtm："
                + "、".join(f"#{n}" for n in pending)
                + "｜"
                + a["request_text"]
            )
            if "q" in a:
                a["q"] = a["t"]


def merge_check(d, t, n=None):
    why = []
    n = n or primary_pr(t)
    ci = (t.get("prci") or {}).get(
        str(n), t.get("ci", "") if n == primary_pr(t) else ""
    )
    if n and pr_state(t, n) in ("merged", "closed"):
        why.append(f"#{n} 已經{'merge' if pr_state(t, n) == 'merged' else '關閉'}")
    elif n and "CI 綠" not in str(ci):
        why.append(f"#{n} CI 不是綠的（{ci or '未知'}）")
    if "有衝突" in str(ci):
        why.append("有衝突")
    if t.get("draft"):
        why.append("還是 draft")
    if t.get("on"):
        base = card_of_pr(d, t["on"])
        if not base or (base["s"] != "done" and pr_state(base, t["on"]) != "merged"):
            why.append(f"疊在 #{t['on']} 上，#{t['on']} 還沒 merge")
    for r in [x for x in str(t.get("after", "")).split(",") if x.strip()]:
        dep = after_card(d, r)
        if dep and dep["s"] != "done":
            why.append(f"在等 {label(dep)}")
    refs = {kid(t)} | {f"#{x}" for x in prs_of(t)}
    for a in d["asks"]:
        if (
            a.get("purpose") == "lgtm"
            and a.get("card") == kid(t)
            and a.get("prs")
            and n not in a["prs"]
        ):
            continue  # another PR's remaining lgtm scope must not block this one
        text = ask_text(a) + " " + str(a.get("card", ""))
        if any(re.search(re.escape(r) + r"(?!\d)", text) for r in refs):
            view = purpose_ask_view(d, a)
            if view.get("_scope_state") in ("stale", "unknown"):
                why.append(
                    f"H{a['h']} 版本待 orch 核對／明示移除，仍保留合併擋因：{view['t'][:80]}"
                )
            else:
                why.append(f"H{a['h']} 還沒回答：{(a.get('q') or a['t'])[:50]}")
    if t.get("flag"):
        why.append(t["flag"])
    if t.get("review_suspended"):
        why.append("新阻塞尚未由 orch 明示恢復送審")
    error, _ = pr_gate(d, t, n)  # evidence only: a board record cannot grant permission, anything on this machine can write it
    if error:
        why.append(error)
    return why


def main():
    args = sys.argv[1:]
    if not args or args[0] in ("-h", "--help", "help"):
        print(__doc__)
        return
    if args[0] == "use":
        target = os.path.abspath(args[1]) if len(args) > 1 else repo_board()
        if not target:
            sys.exit("不在 git repo 裡：bp use <board.json> 指定一個位置")
        if not os.path.exists(target):
            init_board(target)
        point_at(target, os.path.abspath(args[2]) if len(args) > 2 else "")
        # remember orch's own pane so the watch never reports it; it is also how board.py tells orch from an agent
        if os.environ.get("HERDR_PANE_ID") and "ORCH_AGENT" not in os.environ:
            with Board(target, orch_edit=True) as d:
                d["cfg"]["orch_pane"] = os.environ["HERDR_PANE_ID"]
        print("board ->", target)
        return
    if args[0] == "event":
        rest = args[1:]
        try:
            board, _ = board_paths(["event"])
            p = events_file(load(board))
        except SystemExit:
            p = None
        if p and "--events" not in rest:
            rest += ["--events", p]
        rest += [] if "--src" in rest else ["--src", "bp"]
        rest += [] if "--agent" in rest else ["--agent", "orch"]
        sys.exit(orch_events.cli(rest))
    brief = "--brief" in args
    if brief:
        args.remove("--brief")
    board, out = board_paths(args)
    cmd, rest = args[0], args[1:]

    if cmd == "wait":
        _, kv = opts(rest)
        plain_wait(board, float(kv.get("max", 6900)), float(kv.get("batch", 15)))
        return
    if cmd == "watch-daemon":
        sys.exit(watch_daemon(board, herdr_tap=start_herdr_tap))
    if cmd == "watch-wait":
        pos, kv = opts(rest, flags=("until-event",))
        sys.exit(watch_wait(board, bool(kv.get("until-event")), float(kv.get("max", 0))))
    if cmd == "watch-health":
        print(watch_health_text(board))
        return
    if cmd == "watch-stop":
        print(watch_stop(board))
        return
    if cmd == "events-file":  # before the banners: launch.sh reads this output as a path
        print(events_file(load(board)) or "")
        return
    if cmd == "downgrade":
        if not rest:
            sys.exit(
                "bp downgrade <out.json>：把看板轉成 v3（舊版 skill 讀得懂的格式）寫到 out.json，不改現在的看板"
            )
        exported = downgrade(load(board))
        with open(rest[0], "w", encoding="utf-8") as output:
            json.dump(exported, output, ensure_ascii=False, indent=1)
        print(f"已寫 v3 看板到 {rest[0]}（每張卡只留主要 PR）")
        return
    if cmd != "tick":
        for banner in (
            watch_banner(board, always=(cmd == "status")),
            state_banner(board),
        ):
            if banner:
                print(banner)

    if (
        cmd in ("check", "ls", "status", "away", "state", "merge-check", "rev-check", "spec-check", "is-orch", "result-plan", "one-pr")
        or (cmd == "rule" and rest[:1] == ["ls"])
        or (cmd == "claim" and "--check" in rest)
    ):
        notes = []
        d = load(board, notes)
        if cmd == "claim":
            t = find(d, rest[0])
            if t["s"] == "done":
                sys.exit(
                    f'{label(t)} 已經 Done：新工作先 bp add prog "<標題>" "<一句話>"，用新的 K 號開'
                )
            print(f"{label(t)} 可以用")
            return
        if cmd == "ls":
            for t in d["tasks"]:
                if not rest or t["s"] == ALIAS.get(rest[0], rest[0]):
                    print(
                        f"{kid(t):>4} {t['s']:<4} {','.join('#' + str(n) for n in prs_of(t)):<5} {t['t']} | {t.get('who', '')}{' | a=' + t['a'] if t.get('a') else ''}"
                    )
            for a in d["asks"]:
                print(f"H{a['h']} {a['k']} {(a.get('q') or a['t'])[:60]}")
            return
        if cmd == "status":
            if "--fresh" in rest:
                subprocess.run(
                    [
                        sys.executable,
                        os.path.abspath(__file__),
                        "-b",
                        board,
                        "sync",
                        "--brief",
                    ],
                    capture_output=True,
                )
                d = load(board, notes)
            items = notes + check(d, None, None)
            items += [
                x for x in d["_seen"].get("check", []) if x not in items
            ]  # the daemon's last full check (agents, PRs)
            print(status(d, items, wide="--wide" in rest))
            return
        if cmd == "away":
            print(away(d, rest[0] if rest else None))
            return
        if cmd == "state":
            pos, kv = opts(rest, flags=("write",))
            if "note" in kv:
                with Board(board, orch_edit=True) as d2:
                    if kv["note"]:
                        d2["state_note"] = kv["note"]
                    else:
                        d2.pop("state_note", None)
                d = load(board, notes)
            print(
                write_state(d, board) if kv.get("write") else state_md(d, board),
                end="" if not kv.get("write") else "\n",
            )
            return
        if cmd == "rule":
            for r in d["rules"]:
                print(f"R{r['r']} [{r['cat']}] {r['t']}")
            return
        if cmd == "result-plan":  # bp result-plan K12 [--draft] [--write]
            pos, kv = opts(rest, flags=("draft", "write"))
            result_plan(d, find(d, pos[0]), write=bool(kv.get("write")))
            return
        if cmd == "is-orch":  # launch.sh: exit 0 only in orch's own pane
            if not is_orch(d):
                sys.exit("不是 orch 的 pane（沒有 HERDR_PANE_ID、不等於 cfg.orch_pane，或有 ORCH_AGENT）")
            print("orch")
            return
        if cmd == "one-pr":  # launch.sh: the line every brief gets, with the card's open PR and its branch
            print(one_pr_line(board, d, find(d, rest[0]) if rest and rest[0] != "none" else None))
            return
        if cmd == "spec-check":  # launch.sh: bp spec-check K12 --role <the brief's role>
            pos, kv = opts(rest)
            t, role = find(d, pos[0]), kv.get("role", "dev")
            if role not in SPEC_ROLES:
                sys.exit(f"role 要是 {'、'.join(SPEC_ROLES)} 其中一個")
            gate = spec_gate(t, role, is_orch(d))
            if gate:
                sys.exit(gate)
            print(f"{label(t)} 可以派")
            return
        if cmd == "rev-check":
            t = find(d, rest[0])
            hard, soft = rev_findings(d, t)
            for b in hard:
                print(b)
            for b in soft:
                print(f"（提醒，不擋）{b}")
            sys.exit(1 if hard else 0)
        if cmd == "merge-check" and XPR_REF.fullmatch(rest[0]):
            repo, n = XPR_REF.fullmatch(rest[0]).groups()
            t = find_xpr(d, repo, int(n))
            why = merge_check_xpr(d, t, repo, int(n))
            if why:
                print(f"證據不齊，不要 merge {repo}#{n}（{label(t)}）：" + "；".join(why))
                sys.exit(1)
            print(f"{repo}#{n}（{label(t)}）證據齊全（CI 綠、可合併、審查過、沒有未答的注意事項）。"
                  "這不是 merge 授權：授權以 user 明示為準，看板的 lgtm 紀錄只是紀錄")
            return
        if cmd == "merge-check":
            t = find(d, rest[0])
            why = merge_check(
                d, t, int(rest[0][1:]) if re.fullmatch(r"#\d+", rest[0]) else None
            )
            if why:
                print(f"證據不齊，不要 merge {label(t)}：" + "；".join(why))
                sys.exit(1)
            print(f"{label(t)} 證據齊全（CI 綠、審查過、沒有未答的注意事項、依賴都完成）。"
                  "這不是 merge 授權：授權以 user 明示為準，看板的 lgtm 紀錄只是紀錄")
            return
        prs = None if os.environ.get("ORCH_FAKE_PRS") else recent_prs(d["repo"], pr_cache(board))
        items = notes + check(d, prs if prs is not None else open_prs(d["repo"], cache=pr_cache(board)), agents(d))
        print_check(items)
        return

    if cmd == "metrics":
        pos, kv = opts(rest)
        path = os.path.join(os.path.dirname(os.path.abspath(board)), "orch-watch", "stop-log.jsonl")
        print(stop_metrics.report(path, float(kv.get("hours", 24)), time.time()))
        return

    if cmd == "cleanup":
        pos, kv = opts(rest)
        rc, text = cleanup(
            load(board),
            yes=kv.get("yes"),
            close_idle=bool(kv.get("close-idle")),
            board=board,
            stray=True,
        )
        print(text)
        if kv.get("yes") and rc == 0:
            with Board(board, orch_edit=True) as d2:
                d2["_seen"]["cleanup"] = ""
                add_log(d2, "清理完成：" + (text.splitlines() or [""])[0])
        sys.exit(rc)

    items, wake, post_clean = [], [], []
    projection_failed = ""
    if cmd in ("sync", "tick") and "--events-only" not in rest:
        try:
            retried = retry_cleanup_pending(board)  # outside the board lock: git, gh, herdr
            release_step(board)
            idle_pane_step(board)
            orphan_step(board)
        except Exception as e:  # a cleanup bug must never stop the sync itself
            retried = [f"補收出錯，已略過：{type(e).__name__}"]
        if retried:
            with Board(board) as current:
                for text in retried:
                    add_log(current, "補收：" + text)
    # Only explicit edits from the recorded orch terminal are self-acknowledged.
    # sync/tick must still report external changes even if they inherit that terminal.
    notify_jobs = []
    bd = Board(board, orch_edit=cmd not in ("sync", "tick"))
    with bd as d:
        msg, notes = "", bd.notes
        important_before = important_signature(d)
        if cmd in ("sync", "tick"):
            pos, kv = opts(rest)
            ev_only = bool(kv.get("events-only"))
            if ev_only:
                prs = live = xlisted = None
            else:
                # GitHub (this repo, other repos' PRs on cards) and the agents' panes are independent reads: at once.
                from concurrent.futures import ThreadPoolExecutor

                with ThreadPoolExecutor(max_workers=3) as pool:
                    f_prs = pool.submit(open_prs, d["repo"], cache=pr_cache(board))
                    f_x = pool.submit(other_repo_lists, d, board)
                    f_live = pool.submit(agents, d)
                    prs, xlisted, live = f_prs.result(), f_x.result(), f_live.result()
            if not ev_only and prs is None:
                source = d.setdefault("sources", {}).setdefault("github", {})
                source.update(
                    attempt_at=int(time.time() * 1000),
                    error="GitHub 讀取失敗；保留上次確認資料",
                )
            xlogs = [] if ev_only else other_repo_sync(d, board, wake, xlisted)  # before sync: its recompute shows them
            events = sync(d, prs, live, wake, herdr_poll=live is not None and not herdr_tap_ok(board),
                          machine=is_primary_board(board))
            events += xlogs
            filled = autofill(d, live)
            if live is not None:
                rev_agent_sync(d, wake)
            due_checks(d, wake)
            idle_wake(d, board, live, wake)
            if live is not None:
                stranded_wake(d, live, wake)
            if not ev_only:
                notify_jobs = auto_notify_jobs(d, board)
                wake += orphan_reminder(d)
            names, errs = [], []
            due = (
                datetime.now(TPE).timestamp() - d["_seen"].get("usage_at", 0)
                > USAGE_EVERY
            )
            if not ev_only and (cmd == "sync" or kv.get("usage") or due):
                names, errs = sync_usage(d)
            d["updated"] = now() + " (UTC+8)"
            d["updated_ts"] = int(datetime.now(TPE).timestamp() * 1000)
            items = filled + check(d, prs, live)
            reported = set(d["_seen"].get("check", []))
            d["_seen"]["check"] = (
                items if not ev_only else sorted(reported | set(items))
            )
            fresh = [x for x in items if x not in reported]
            post_clean = d["_seen"].pop(
                "clean_cards", []
            )  # cards the PR rule moved to Done in this sync
            if d["_seen"].pop("cleanup_due", False) and not post_clean:
                cl = auto_cleanup(
                    d, board=board
                )  # keep the selected board through destructive cleanup
                if cl.startswith("清理 dry-run 沒跑成"):
                    wake.append(("soon", cl))
            if brief or cmd == "tick":
                old = len(items) - len(fresh)
                items = fresh + (
                    [f"（另有 {old} 件之前報過，bp check 看全部）"]
                    if old and fresh and cmd != "tick"
                    else []
                )
            msg = f"events: {'; '.join(events) or '-'} | usage ok: {','.join(names) or '-'}{' failed: ' + ','.join(errs) if errs else ''}"
            if prs is None and not ev_only:
                msg += " | gh failed"
            if live is None and not ev_only:
                msg += " | herdr failed"
        elif cmd == "build":
            pass
        elif cmd == "seen":
            d["seen_at"] = now()
            msg = f"記下 user 看過的時間 {d['seen_at']}"
        elif cmd == "config":
            if rest:
                require_orch_write("修改看板設定")
            for kv in rest:
                k, v = kv.split("=", 1)
                if k == "orch_pane":
                    sys.exit("orch_pane 只由 orch 在自己的 pane 跑 bp use 記下，不能用 config 改")
                if k == "auto_cleanup" and v not in ("", "off", "safe", "full"):
                    sys.exit("auto_cleanup 要是 off、safe 或 full")
                if k == "herdr_tap" and v not in ("", "on", "off"):
                    sys.exit("herdr_tap 要是 on 或 off")
                if v == "":
                    d["cfg"].pop(k, None)
                else:
                    d["cfg"][k] = (
                        os.path.expanduser(v) if k in ("events", "repo_dir", "board_json") else v
                    )
            msg = "config: " + json.dumps(d["cfg"], ensure_ascii=False)
        elif cmd == "add":
            pos, kv = opts(rest)
            col, title, desc = (
                str(coerce("s", pos[0])),
                pos[1],
                pos[2] if len(pos) > 2 else "",
            )
            new_scope = kv.pop("new-scope", None)
            check_text(title, desc, kv.get("do"), kv.get("wait"), kv.get("dep"), new_scope)
            t = {"k": d["next_k"], "s": col, "t": title, "d": desc, "at": now()}
            apply_fields(d, t, kv)
            if not is_orch(d):
                t["by_agent"] = os.environ.get("ORCH_AGENT") or "不是 orch 的 pane"
            t.setdefault("who", PRIMARY if t.get("a") else "我（claude）")
            if col != "done" and not new_scope:
                similar = similar_cards(d, t, title, desc)
                if similar:
                    sys.exit(
                        "看起來和進行中的卡同系列，修正、收尾、QA 都掛回總卡，不開子卡："
                        + "、".join(label(o) for o in similar)
                        + '。真的是新範圍才加 --new-scope "為什麼不是同系列"'
                    )
            if new_scope:
                t["new_scope"] = new_scope
            if col == "rev":
                gate_rev(d, t)
                need_result(d, t)
                request_review(d, t, kv)
                recompute_card(d, t)
            d["next_k"] += 1
            if col == "done":
                t["w"] = now("%m-%d")
                put_first_done(d, t)
            else:
                d["tasks"].insert(
                    next(
                        (i for i, x in enumerate(d["tasks"]) if x["s"] == "done"),
                        len(d["tasks"]),
                    ),
                    t,
                )
            if not kv.get("quiet") and col == "prog":
                add_log(d, f"派 {t.get('a') or t['who']}：{label(t)}")
            msg = f"added {kid(t)} [{col}] {title}"
            gate = spec_gate(t) if col in ("backlog", "todo", "prog") else ""
            if gate:
                msg += f"\n{gate}；之前 launch.sh 不放行 dev（orch 派的 errand/review 任務書不擋）"
        elif cmd == "move":
            pos, kv = opts(rest)
            t, col = find(d, pos[0]), str(coerce("s", pos[1]))
            action = kv.pop("user-action", None)
            if action:
                if col != "rev":
                    sys.exit("--user-action 只用在移到 rev")
                kv.update(question=True, do=action)
            check_text(kv.get("d"))
            if col == "rev":
                gate_rev(d, t, user_action=bool(action))
            apply_fields(d, t, kv)
            if col == "rev":
                if not action:
                    need_result(d, t)
                request_review(d, t, kv)
                if action:
                    (t.get("review_question") or t["review_request"])["user_action"] = True
            else:
                withdraw_review(t)
            if t["s"] == "done" and col in ("todo", "prog"):
                t.pop("odone", None)  # reopened series card: an old owner 'done' must not auto-close it again
            t["s"] = col
            if col == "rev":
                recompute_card(d, t)
            if col == "done":
                t["w"] = t.get("w") or now("%m-%d")
                for k in ("wait_auto", "do_auto", "flag"):
                    t.pop(k, None)
                put_first_done(d, t)
                d["_seen"]["cleanup_due"] = True
                t.pop("cleanup_pending", None)  # an explicit move starts a fresh attempt, or pauses it
                if kv.get("keep"):
                    t["keep"] = True  # persists: no retry, no cleanup of this card's worktree/branch
                else:
                    t.pop("keep", None)
                    queue_cleanup_intent(t)
                    post_clean = [t["k"]]
            else:
                t.pop("keep", None)
                t.pop("cleanup_pending", None)
            if not kv.get("quiet"):
                add_log(
                    d,
                    {
                        "done": "完成",
                        "rev": "等你看",
                        "prog": "開始",
                        "todo": "排入 Todo",
                        "backlog": "排入 Backlog",
                    }[t["s"]]
                    + f"：{label(t)}",
                )
            msg = f"moved {label(t)} -> {t['s']}"
            if col == "rev" and t["s"] != "rev":
                msg += (f"（沒有要 user 做的事，留在進行中；只等 user 親手做時用 bp move {kid(t)} rev "
                        '--user-action "要他做什麼"）')
        elif cmd == "set":
            t = find(d, rest[0])
            kv = dict(x.split("=", 1) for x in rest[1:])
            check_text(  # wait and do: apply_fields lists every problem at once and suggests a line that passes
                *(v for k, v in kv.items() if k in ("t", "d", "dep"))
            )
            if kv.get("s") and coerce("s", kv["s"]) == "rev":
                gate_rev(d, t)
            apply_fields(d, t, kv)
            if "do" in kv:
                update_review_text(t, kv["do"])
            if t["s"] == "rev":
                need_result(d, t)
                recompute_card(d, t)
            if kv.get("s") == "done":
                put_first_done(d, t)
                t["w"] = t.get("w") or now("%m-%d")
                d["_seen"]["cleanup_due"] = True
            msg = f"set {label(t)}: {', '.join(kv)}"
        elif cmd == "claim":
            # launch.sh: the card must exist and not be Done before an agent starts on it; the agent joins the card
            pos, kv = opts(rest)
            t = find(d, pos[0])
            if t["s"] == "done":
                sys.exit(
                    f'{label(t)} 已經 Done：新工作先 bp add prog "<標題>" "<一句話>"，用新的 K 號開'
                )
            name = pos[1]
            if name not in split_a(t):
                t["a"] = ",".join(split_a(t) + [name])
            if kv.get("who") and (not t.get("who") or t["who"] == "我（claude）"):
                t["who"] = coerce("who", kv["who"])
            if kv.get("who") in TOOLS:  # launch.sh's own record of what it started, from its bin and kind
                t["tools"] = dict(t.get("tools") or {}, **{name: kv["who"]})
            if t["s"] in ("todo", "backlog"):
                t["s"] = "prog"
            msg = f"claimed {label(t)} a={t['a']}（負責人 {owner(t)}）"
        elif cmd == "lgtm":
            pos, kv = opts(rest)
            if not pos:
                sys.exit(
                    "bp lgtm Kn [PR…] [--prs 12,15] [--revoke] --source 明示決定"
                )
            t = find(d, pos[0])
            scope = pos[1:] + ([kv["prs"]] if kv.get("prs") else [])
            ns = parse_pr_numbers(scope)
            msg = record_lgtm(
                d,
                t,
                ns if scope else None,
                revoke=bool(kv.get("revoke")),
                by=kv.get("by", "user"),
                source=kv.get("source", ""),
            )
        elif cmd == "decide":
            require_orch_write("記錄 user 決定")
            if len(rest) < 2:
                sys.exit('bp decide K12 "<決定一句話>"')
            pos, kv = opts(rest, flags=("spec",))
            t, text = find(d, pos[0]), pos[1]
            source = kv.get("source", "bp decide 本機CLI明示記錄")
            check_text(text, source)
            if kv.get("spec"):
                problem = "卡上沒有 spec（先 bp set spec=<絕對路徑>）" if not t.get("spec") else spec_file_problem(t["spec"])
                if problem:
                    sys.exit(f"{label(t)} 不能記 spec 核准：{problem}")
            entry = provenance(source)
            t.setdefault("dec", []).append([now(), text])
            t.setdefault("dec_meta", {})[str(len(t["dec"]) - 1)] = entry
            if kv.get("spec"):
                # The approval holds for these exact bytes: an edited spec needs the user again.
                t["spec_ok"] = {"sha": spec_sha(t["spec"]), "dec": len(t["dec"]) - 1}
            gone = forget_user_wait(d, t)
            add_log(d, f"user 決定：{label(t)}：{text}")
            msg = f"decided {label(t)}（記在卡上）" + (
                f"；清掉 {'、'.join(gone)}" if gone else ""
            )
        elif cmd == "dep":
            t = find(d, rest[0])
            check_text(rest[1])
            t["dep"] = rest[1]
            msg = f"dep {label(t)}"
        elif cmd == "rm":
            t = find(d, rest[0])
            prepare_done(d, t)
            d["tasks"].remove(t)
            msg = f"removed {label(t)}（{kid(t)} 不會再用）"
        elif cmd == "ask":
            if rest[0] == "--rm":
                require_orch_write("刪除注意事項")
                hit = find_ask(d, rest[1])
                d["asks"].remove(hit)
                msg = f"ask removed: H{hit['h']} {(hit.get('q') or hit['t'])[:40]}"
            else:
                pos, kv = opts(rest)
                kind, text = (pos + ["", ""])[:2]
                card = find(d, kv["card"]) if kv.get("card") else None
                purpose = kv.get("purpose", "")
                if purpose == "lgtm" or re.search(r"(?<![a-z])(lgtm|review)(?![a-z])", text, re.IGNORECASE):
                    sys.exit(
                        "請 review／lgtm 不開 H：整張卡好了 bp move Kn rev，回覆列一行「等你 review」；"
                        "H 只放要 user 本人決定或動手的事"
                    )
                is_pr_ask = purpose == "merge" or (kind != "決定" and bool(re.search(r"merge|合併", text, re.IGNORECASE)))
                problems = ask_problems(kind, text, kv, card, is_pr_ask)
                if problems:
                    sys.exit("注意事項沒加：" + "；".join(problems) + "\n照這樣寫：" + ask_example(kind, text, kv, card, is_pr_ask))
                heads, targets = {}, []
                xref = XPR_REF.fullmatch(str(kv.get("pr") or ""))
                if is_pr_ask and xref:
                    error, head = pr_gate(d, card, int(xref.group(2)), "merge", repo=xref.group(1))
                    if error:
                        sys.exit(error)
                    targets, heads = [kv["pr"]], {kv["pr"]: head}
                elif is_pr_ask:
                    targets = (
                        [int(str(kv["pr"]).lstrip("#"))]
                        if kv.get("pr")
                        else prs_of(card)
                    )
                    for n in targets:
                        error, head = pr_gate(d, card, n, "merge")
                        if error:
                            sys.exit(error)
                        heads[str(n)] = head
                if kind == "看" and card and card["s"] == "rev":
                    sys.exit(
                        f"{label(card)} 已在 In Review，卡片就會提醒 user 看；不用再加注意事項"
                    )
                a = {"h": d["next_h"], "k": CHIP[kind], "t": text, "at": now(), "at_ts": int(time.time())}
                if is_pr_ask:
                    a.update(
                        purpose=purpose,
                        prs=targets,
                        heads=heads,
                        purpose_checked_at=int(time.time() * 1000),
                    )
                if kind == "決定":
                    a.update(q=text, a=kv["a"], b=kv["b"], rec=kv["rec"], needs_user=kv["needs-user"])
                if card:
                    a["card"] = kid(card)
                d["asks"].append(a)
                d["next_h"] += 1
                msg = f"ask added H{a['h']}"
        elif cmd == "rule":
            require_orch_write("修改規則或授權")
            sub = rest[0]
            positions, metadata = opts(rest[1:])
            source = metadata.get("source", f"bp rule {sub} 本機CLI明示記錄")
            check_text(source)
            entry = provenance(source)
            rest = [sub, *positions]
            if sub == "add":
                check_text(rest[1], rest[2])
                soft = check_rule_text(rest[1], rest[2])
                if not str(metadata.get("why-not-tool", "")).strip():
                    sys.exit('違規先想工具或 hook 能不能擋：加 --why-not-tool "<為什麼工具擋不了>"')
                if len(d["rules"]) >= RULE_CAP:
                    sys.exit(f"規則已滿 {RULE_CAP} 條：先改舊條（bp rule set）或刪掉再加")
                d["rules"].append(
                    {"r": d["next_r"], "cat": rest[1], "t": rest[2], "at": now(), **entry}
                )
                d["next_r"] += 1
                msg = f"rule added R{d['next_r'] - 1}"
                rule_warn(d, f"R{d['next_r'] - 1}", soft)
            elif sub in ("rm", "set"):
                m = re.fullmatch(r"[Rr](\d+)", rest[1])
                r = next(
                    (x for x in d["rules"] if m and x["r"] == int(m.group(1))), None
                )
                if not r:
                    sys.exit(f"沒有規則 {rest[1]}（用 R 編號，bp rule ls）")
                if sub == "rm":
                    d["rules"].remove(r)
                    add_log(d, f"{entry['written_by']} 刪除 R{r['r']}；來源：{entry['source']}")
                    msg = f"rule removed R{r['r']}"
                else:
                    check_text(rest[2])
                    soft = check_rule_text(r["cat"], rest[2])
                    r["t"] = rest[2]
                    r["at"] = now()
                    r.update(entry)
                    msg = f"rule set R{r['r']}"
                    rule_warn(d, f"R{r['r']}", soft)
            elif sub == "import":
                added = 0
                replace = bool(metadata.get("replace-all"))
                if replace and "source" not in metadata:
                    sys.exit('--replace-all 要 --source "<誰決定的>"，授權規則不能沒有來源')
                incoming = io_read_json(rest[1])
                for r in incoming:
                    check_text(r["cat"], r["t"])
                    check_rule_text(r["cat"], r["t"])
                have = {r["t"] for r in d["rules"]} if not replace else set()
                fresh = [r for r in incoming if r["t"] not in have]
                total = len(fresh) + (0 if replace else len(d["rules"]))
                if total > RULE_CAP:
                    sys.exit(f"匯入後有 {total} 條，超過 {RULE_CAP} 條上限")
                old = list(d["rules"]) if replace else []
                for r in fresh:
                    d["rules"].append(
                        {
                            "r": d["next_r"],
                            "cat": r["cat"],
                            "t": r["t"],
                            "at": now(),
                            "written_by": entry["written_by"] if replace else "匯入資料（未驗證原作者）",
                            "source": source if replace else f"bp rule import；{source}",
                            "imported_by": entry["written_by"],
                        }
                    )
                    d["next_r"] += 1
                    added += 1
                for r in old:
                    d["rules"].remove(r)
                if replace:
                    add_log(d, f"{entry['written_by']} 換成新規則 {added} 條，移除舊規則 {len(old)} 條；來源：{source}")
                msg = f"rules imported {added}" + (f"，移除舊規則 {len(old)} 條" if replace else "")
            else:
                sys.exit("bp rule add|rm|set|ls|import")
        elif cmd == "log":
            check_text(rest[0])
            add_log(d, rest[0])
            msg = "logged"
        elif cmd == "ignore":
            d.setdefault("ignore", []).append(int(rest[0].lstrip("#")))
            msg = f"ignoring #{rest[0]}"
        else:
            sys.exit(f"unknown command {cmd}; see bp --help")
        bd.prepare_done()  # save/verify before projection and before any board state commits
        if important_signature(d) != important_before:
            mark_important(d, cmd)
        try:
            rendered = build(d, out)
            changed = visible_hash(d) != d.get("_built")
            d["_built"] = visible_hash(d)
            d["_seen"].pop("projection_err", None)
        except PayloadTooLarge as exc:
            # The decision and prog transition still commit atomically; capacity cannot erase explicit consent.
            projection_failed = str(exc)
            d["_seen"]["projection_err"] = projection_failed
            rendered, changed = "畫面未產生", False
        live_mode = bool(d["cfg"].get("board_json"))
    if projection_failed:
        queue_wake(board, wake)
        print(f"{msg}；狀態與決定已保存，但{projection_failed}", file=sys.stderr)
        sys.exit(1)
    cleaned = [
        x for x in (clean_card(board, k, orch_edit=cmd not in ("sync", "tick")) for k in post_clean) if x
    ]  # outside the board lock: git, gh, herdr
    if cleaned:
        with Board(board, orch_edit=cmd not in ("sync", "tick")) as d2:
            for x in cleaned:
                add_log(d2, "收尾：" + x)
    for x in cleaned:
        if cmd != "tick":
            print("收尾：" + x)
    queue_wake(board, wake)  # sync consumes events too; its events must also reach the waiter.
    run_notify_jobs(board, notify_jobs)  # outside the board lock: it may wait on Discord
    if cmd == "tick":
        # Content changes and every event reach the same waiter's SETTLE batch.
        for lvl, w, *_ in wake:
            print(f"orch({lvl}):", w)
        for x in items:
            print("check:", x)
        return
    if live_mode:
        tail = (
            "畫面有變，已寫入看板檔（不用 publish）"
            if changed
            else "畫面沒變"
        )
    else:
        tail = orch_home.setting("brand.page_changed", "畫面有變") if changed else "畫面沒變"
    print(msg, "|", rendered.split(" chars")[0], "|", tail)
    for n in notes:
        print("-", n)
    if any(lvl != "log" for lvl, *_ in wake):
        print("要你判斷：")
        for lvl, w, *_ in wake:
            if lvl != "log":
                print("-", w if lvl == "now" else "（不急）" + w)
    if cmd == "sync":
        print("\n".join(check_summary(items, limit=50)))


def print_check(items):
    if not items:
        print("check：沒有遺漏")
        return
    for g, name in (
        ("orch", "需要 orch"),
        ("user", "需要 user"),
        ("noise", "雜訊（不急，有空再清）"),
    ):
        xs = [x for x in items if group_check(x) == g]
        if xs:
            print(f"check {name} {len(xs)} 件")
            for x in xs:
                print("-", x)


