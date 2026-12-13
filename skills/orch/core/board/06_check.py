# ---------- check ----------


def autofill(d, live):
    """Fill what can be derived; returns what was filled."""
    out = []
    if live is None:
        return out
    # Never from a status file's `pr:` line: that line names old or several PRs and once moved cards to Done by mistake.
    for t in d["tasks"]:
        if t["s"] == "done" or t.get("who"):
            continue
        kinds = {live[n]["kind"] for n in split_a(t) if n in live}
        if len(kinds) == 1 and next(iter(kinds)) in KIND_WHO:
            t["who"] = KIND_WHO[next(iter(kinds))]
            out.append(f"自動補：{label(t)} who={t['who']}")
    return out


def check(d, prs, live):
    me, out = d.get("me", ""), release_problems(d)
    tasks = d["tasks"]
    by_pr = {n: t for t in tasks for n in prs_of(t) if t["s"] != "done"}
    known = {n for t in tasks for n in prs_of(t)}
    for t in tasks:
        if t.get("s") not in COLS:
            out.append(
                f"{label(t)} status={t.get('s')!r} 不合法（要 backlog/todo/prog/rev/done），頁面會出錯：bp move {kid(t)} prog"
            )
        if t.get("who") and t["who"] not in WHO:
            out.append(
                f"{label(t)} who={t['who']!r} 不是工具/帳號名（{'、'.join(WHO)}）：bp set {kid(t)} who={PRIMARY}"
            )
        if t["s"] != "done" and not t.get("who"):
            out.append(
                f"{label(t)} 沒寫 who（哪個工具/帳號）：bp set {kid(t)} who={PRIMARY}"
            )
        if t["s"] in ("todo", "prog") and spec_gate(t):
            out.append(spec_gate(t))
        odd = set(t) - CARD_KEYS
        if odd:
            out.append(
                f"{label(t)} 有看板不認得的欄位 {','.join(sorted(odd))}（不會顯示）：bp set {kid(t)} {sorted(odd)[0]}="
            )
        for k in ("t", "d", "do", "wait", "dep"):
            if t["s"] != "done" and t.get(k) and LOCAL_PATH.search(str(t[k])):
                out.append(
                    f"{label(t)} 的 {k} 有筆電路徑（手機打不開）：改成白話或附 Artifact 連結"
                )
                break
    for n, c in Counter(
        n for t in tasks if t["s"] != "done" for n in prs_of(t)
    ).items():
        if c > 1:
            out.append(
                f"#{n} 掛在 {c} 張卡（{' / '.join(label(t) for t in tasks if t['s'] != 'done' and n in prs_of(t))}）：一個 PR 只屬於一張卡，"
                f"從其他卡 bp set K… prs=… 拿掉"
            )
    working = {n for n, a in (live if live is not None else d.get("_live") or {}).items()
               if a.get("st") in ("working", "blocked")}
    for t in tasks:
        ns = prs_of(t)
        if (
            t["s"] != "done"
            and ns
            and all(pr_state(t, n) in ("merged", "closed") for n in ns)
            and not working.intersection(split_a(t))
        ):
            out.append(
                f"{label(t)} 的 PR 都已 merge 或關閉，卡還沒 Done：要不要移 Done → bp move {kid(t)} done"
            )
    if live is not None:
        claimed = {a for t in tasks if t["s"] != "done" for a in split_a(t)}
        for n, a in live.items():
            if a["st"] == "working" and n not in claimed:
                card = by_pr.get(a["pr"])
                if card:
                    out.append(
                        f"{n} 在跑（{a['stage'] or '?'}），它的進度檔提到 {label(card)} 的 #{a['pr']}：是的話 bp set {kid(card)} a={n}"
                    )
                else:
                    out.append(
                        f'{n} 在跑（{a["stage"] or "?"}）但看板沒有卡：bp add prog "<標題>" "<一句話>" --a {n} --who {PRIMARY}'
                    )
            if a["pr"] and a["pr"] not in known and prs is not None and a["pr"] in prs:
                own = active_cards(d, n)
                out.append(
                    f"{n} 的進度檔提到 #{a['pr']}，它不在任何卡上（只當提示，不會自動掛）"
                    + (f"：要掛就 bp set {kid(own[0])} pr={a['pr']}" if own else "")
                )
            if a["misplaced"]:
                out.append(
                    f"{n} 的 status 檔寫在主 checkout（{short(a['misplaced'])}），它自己在 {short(a['cwd'])}：先照讀；"
                    f"叫它改用 report.sh 或寫 {short(a['cwd'])}/.orch/status.md"
                )
        out += worktree_problems(live, tasks)
        for t in tasks:
            if t["s"] != "prog":
                continue
            names = split_a(t)
            if not names:
                if t.get("who") not in ("我（claude）", "同事") and not prs_of(t):
                    out.append(
                        f"進行中 {label(t)} 沒寫是哪個小弟：bp set {kid(t)} a=<agent>"
                    )
                continue
            ags = [live.get(n) for n in names]
            waiting = t.get("wait") or t.get("wait_auto") or t.get("flag")
            if all(a is None for a in ags):
                out.append(
                    f"進行中 {label(t)} 的 {','.join(names)} 已不在 herdr：看結果；整張卡都好才送 In Review 或 done，否則留進行中"
                )
            elif all(
                a is None or (a["st"] != "working" and a["stage"] in FINISHED)
                for a in ags
            ):
                out.append(
                    f"進行中 {label(t)} 的小弟已 {next((a['stage'] for a in ags if a), 'done')}：看結果；整張卡都好才送 In Review 或 done，否則留進行中"
                )
            elif all(a is None or a["st"] != "working" for a in ags) and not waiting:
                st = next(a for a in ags if a)
                out.append(
                    f'進行中 {label(t)} 的 {names[0]} 停著（{st["stage"] or "?"}），卡片沒寫在等什麼：查它的畫面，或 bp set {kid(t)} wait="…"'
                )
    if prs is not None:
        for n, p in sorted(prs.items()):
            if in_scope(p, me) and n not in by_pr and n not in d.get("ignore", []):
                out.append(
                    f'PR #{n}（{p["title"][:30]}）不在看板：bp add prog "#{n} <標題>" "<一句話>" --pr {n}，或 bp ignore {n}'
                )
    status = {n: t["s"] for t in tasks for n in prs_of(t)}
    for t in tasks:
        if (
            t.get("flag")
            and t["s"] != "done"
            and (t.get("ev") or {}).get("kind")
            in ("question", "blocked", "idle-unreported")
        ):
            out.append(f"{label(t)}：{card_facts(d, t)['wait']}")
        if t["s"] == "todo" and not t.get("dep") and not t.get("wait"):
            out.append(f'Todo {label(t)} 沒寫在等什麼：bp dep {kid(t)} "等…／沒有依賴"')
        if t["s"] != "rev":
            continue
        if not has_result(t):
            out.append(
                f"In Review {label(t)} 沒有結果（PR、網址或本機檔案）：bp set {kid(t)} l=<url|path>，或移回 prog"
            )
        if t.get("on") and status.get(t["on"]) not in ("rev", "done"):
            out.append(
                f"In Review {label(t)} 疊在 #{t['on']} 上，但 #{t['on']} 還沒到 In Review：先移回 prog"
            )
        for r in [x for x in str(t.get("after", "")).split(",") if x.strip()]:
            dep = after_card(d, r)
            if dep and dep["s"] != "done":
                out.append(f"In Review {label(t)} 在等 {label(dep)}：移到 todo/prog")
        if not prs_of(t):
            if not card_facts(d, t)["action"]:
                out.append(
                    f'In Review {label(t)} 的舊送審問題待 orch 核對：bp move {kid(t)} rev --do "看哪裡／決定什麼"'
                )
            if t.get("e") is None:
                out.append(
                    f"In Review {label(t)} 沒有負擔估計，排序會放最後：bp set {kid(t)} e=s|m|l"
                )
        if not t.get("d"):
            out.append(f"In Review {label(t)} 沒有一句話說明")
    done_prs = {
        n
        for t in tasks
        for n in prs_of(t)
        if t["s"] == "done" or pr_state(t, n) in ("merged", "closed")
    }
    done_k = {t["k"] for t in tasks if t["s"] == "done"}
    for a in d["asks"]:
        text = ask_text(a)
        prs_in = [int(n) for n in re.findall(r"#(\d+)", text)]
        ks = [
            int(n) for n in re.findall(r"\bK(\d+)", text + " " + str(a.get("card", "")))
        ]
        if (
            (prs_in or ks)
            and all(n in done_prs for n in prs_in)
            and all(k in done_k for k in ks)
        ):
            out.append(f"注意事項 H{a['h']} 提到的事都已完成：bp ask --rm H{a['h']}")
        if LOCAL_PATH.search(text):
            out.append(f"注意事項 H{a['h']} 有筆電路徑（手機打不開）：改寫")
        if (
            a.get("k") == "要你決定"
            and not a.get("auto")
            and not (a.get("a") and a.get("b"))
        ):
            out.append(
                f'注意事項 H{a["h"]} 是決定題，但沒有「選 A 會怎樣／選 B 會怎樣／我建議」：bp ask --rm H{a["h"]} 後用 bp ask 決定 "…" --a … --b … --rec … 重開'
            )
    for t in [t for t in tasks if t["s"] == "done"][:8]:
        if PENDING_WORDS.search(t.get("d", "")):
            out.append(
                f'Done {label(t)} 的說明還是未完成的說法：bp set {kid(t)} d="<結果>"'
            )
    out += [x for t in tasks for x in card_problems(d, t)]
    bad = [u["n"] for u in d["usage"] if u.get("err")]
    if bad and len(bad) == len(d["usage"]):
        out.append("用量全部讀取失敗：檢查 usage.sh")
    return out


def after_card(d, ref):
    r = ref.strip()
    m = re.fullmatch(r"K(\d+)", r)
    if m:
        return next((x for x in d["tasks"] if x["k"] == int(m.group(1))), None)
    return next(
        (x for x in d["tasks"] if r.lstrip("#") in map(str, prs_of(x)) or r == x["t"]),
        None,
    )


def short(p):
    return str(p).replace(os.path.expanduser("~"), "~")


DEV_STAGES = set(STAGE_ZH) - {"done", "blocked"}


def worktree_problems(live, tasks):
    """Dev-type agents must each have their own linked worktree; read-only errands (errand*) may share the main checkout."""
    out, carded = [], {a for t in tasks if prs_of(t) for a in split_a(t)}
    by_top = {}
    for n, a in live.items():
        by_top.setdefault(a["top"], []).append(n)
        dev = not n.startswith("errand") or a["stage"] in DEV_STAGES or n in carded
        if a["co"] == "main" and dev:
            out.append(
                f"{n} 在主 checkout（{short(a['top'])}）工作，沒有自己的 worktree：等它到可交接點，"
                f"用 launch.sh 開新 worktree 接手（launch.sh <repo> {n}-wt <branch> ...），再關掉這個"
            )
    for top, names in by_top.items():
        devs = [n for n in names if not n.startswith("errand")]
        kind = live[names[0]]["co"]
        # Same-card agents may share a worktree (one lead commits); only agents of different cards sharing one is a problem.
        cards = {kid(t) for t in tasks if t["s"] != "done" and set(split_a(t)) & set(devs)}
        if kind == "linked" and len(devs) > 1 and len(cards) > 1:
            out.append(
                f"{'、'.join(devs)} 共用同一個 worktree {short(top)}，但屬於不同卡（{'、'.join(sorted(cards))}）：同一個 worktree 只給同一張卡用"
            )
        if kind == "main" and not os.environ.get("ORCH_FAKE_AGENTS"):
            br = (
                sh(
                    "git", "-C", top, "symbolic-ref", "--quiet", "--short", "HEAD"
                ).stdout.strip()
                or "detached"
            )
            dirty = len(
                [
                    l
                    for l in sh(
                        "git", "-C", top, "status", "--porcelain"
                    ).stdout.splitlines()
                    if l
                ]
            )
            if br not in ("main", "master") or dirty:
                out.append(
                    f"主 checkout 在 {br}、{dirty} 個未提交檔，而 {'、'.join(names)} 在裡面：確認不是小弟在主 checkout 改東西（不要替它還原）"
                )
    return out


