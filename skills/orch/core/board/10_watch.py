# ---------- watch: a background daemon keeps the board current; a waiter wakes orch only for judgement calls ----------
# Files in <board dir>/orch-watch/: wake.jsonl (numbered wake items, levels now|soon), cursor (last item handed to orch),
# waiter.json / daemon.json (pid, start, heartbeat, exit), waiter.lock / daemon.lock (held while each runs),
# check-told.json (check items already mentioned), daemon.log.


def watch_dir(board):
    p = os.path.join(os.path.dirname(os.path.abspath(board)), "orch-watch")
    os.makedirs(p, exist_ok=True)
    return p


def wfile(board, name):
    return os.path.join(watch_dir(board), name)


def read_json(path, default=None):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {} if default is None else default


def write_json(path, data):
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "w") as f:
        json.dump(data, f, ensure_ascii=False)
    os.replace(tmp, path)


def lock_held(path):
    """True while another process holds the lifetime flock."""
    try:
        with open(path, "a") as handle:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                return True
            fcntl.flock(handle, fcntl.LOCK_UN)
            return False
    except OSError:
        return False


def read_wake(board, after=0):
    out = []
    try:
        with open(wfile(board, "wake.jsonl")) as f:
            for line in f:
                try:
                    w = json.loads(line)
                except ValueError:
                    continue
                if w.get("n", 0) > after:
                    out.append(w)
    except OSError:
        pass
    return out


def queue_wake(board, items):
    """Append (level, text) items for the waiter. Numbered so a killed waiter loses nothing: the next one resumes."""
    if not items:
        return
    path = wfile(board, "wake.jsonl")
    with open(path + ".lock", "w") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        old = read_wake(board)
        last = (
            old[-1]["n"] if old else read_json(wfile(board, "cursor"), {}).get("n", 0)
        )
        if (
            len(old) > 2000
        ):  # keep the file small; the cursor never points below what is kept
            keep = old[-500:]
            with open(path + ".tmp", "w") as f:
                f.writelines(json.dumps(w, ensure_ascii=False) + "\n" for w in keep)
            os.replace(path + ".tmp", path)
        with open(path, "a") as f:
            for (
                lvl,
                text,
                *meta,
            ) in items:  # meta: {kind, agent, card, ev_ts} for done events (watch-health latency)
                last += 1
                f.write(
                    json.dumps(
                        {
                            "n": last,
                            "ts": time.time(),
                            "at": now("%H:%M"),
                            "lvl": lvl,
                            "t": text,
                            **(meta[0] if meta else {}),
                        },
                        ensure_ascii=False,
                    )
                    + "\n"
                )


def cursor(board):
    return read_json(wfile(board, "cursor"), {}).get("n", 0)


def ago(ts):
    if not ts:
        return "?"
    m = int((time.time() - ts) // 60)
    return f"{m} 分鐘前" if m < 120 else f"{m // 60} 小時前"


def hm(ts):
    return datetime.fromtimestamp(ts, TPE).strftime("%H:%M") if ts else "?"


def watch_health(board):
    w, dm = (
        read_json(wfile(board, "waiter.json")),
        read_json(wfile(board, "daemon.json")),
    )
    pend = read_wake(board, cursor(board))
    return {
        "waiter": lock_held(wfile(board, "waiter.lock")),
        "w": w,
        "daemon": lock_held(wfile(board, "daemon.lock")),
        "dm": dm,
        "now": [x for x in pend if x["lvl"] == "now"],
        "soon": [x for x in pend if x["lvl"] == "soon"],
    }


def rewake_recent(board):
    """The Stop hook re-armed lately, so no waiter during a turn is normal: it re-arms when the turn ends."""
    try:
        return time.time() - os.path.getmtime(wfile(board, "rewake.json")) <= REWAKE_FRESH
    except OSError:
        return False


def watch_banner(board, always=False):
    """The 監看 line: on top of bp status always; on top of every other bp command only when something is wrong."""
    if not os.path.exists(os.path.join(HERE, "hooks", "board-watch-rewake.py")):  # no watch feature: bp wait and bp sync instead
        return ""
    try:
        h = watch_health(board)
    except OSError:
        return ""
    w, dm, warn = h["w"], h["dm"], []
    pend = len(h["now"]) + len(h["soon"])
    hook_waits = rewake_recent(board)
    if not h["waiter"] and not hook_waits:
        stopped = w.get("exit_at") or w.get("beat")
        hook = "Stop hook（board-watch-rewake.py）最近沒開過監看：確認 orch 帳號 settings.json 的 asyncRewake Stop hook 還在，再結束這個回合"
        if not w:
            warn.append(f"監看沒開過；{hook}")
        elif not w.get("exit_at") or time.time() - (stopped or 0) >= WAITER_GRACE:
            warn.append(
                f"監看已停 {int((time.time() - (stopped or time.time())) // 60)} 分鐘；{hook}"
            )
    if not h["daemon"]:
        last = dm.get("beat")
        warn.append(
            f"背景更新沒在跑{'（停了 ' + str(int((time.time() - last) // 60)) + ' 分鐘）' if last else ''}：看板不會自己更新；"
            "回合結束時 Stop hook 開監看會順便啟動"
        )
    if warn:
        return (
            "⚠ "
            + "；".join(warn)
            + (f"｜未處理事件 {pend} 件（監看開了就會交出）" if pend else "")
        )
    if not always:
        return ""
    state = (
        f"在跑（自 {hm(w.get('start'))}）"
        if h["waiter"]
        else "回合結束時 Stop hook 自動重開"
    )
    return (
        f"監看：{state}｜背景更新：在跑（上次完整更新 {hm(dm.get('last_full'))}）｜"
        f"上次喚醒 {hm(w.get('last_wake')) if w.get('last_wake') else '—'}｜未處理事件 {pend} 件"
    )


def herdr_tap_text(board, d):
    if d["cfg"].get("herdr_tap", "on" if orch_home.feature_on("herdr-watch") else "off") == "off":
        return "herdr 推播：關閉（herdr_tap=off），每 60 秒輪詢 herdr"
    h = read_json(wfile(board, "herdr-tap.json"))
    trouble = f"；這次背景更新以來斷線 {h.get('errors', 0)} 次、events_lost {h.get('lost', 0)} 次" if h.get("errors") or h.get("lost") else ""
    if herdr_tap_ok(board):
        return f"herdr 推播：連線中，訂閱 {h.get('panes', 0)} 個 agent，自 {hm(h.get('since'))}，心跳 {ago(h.get('beat'))}{trouble}"
    if not h:
        return "herdr 推播：還沒啟動（重開背景更新後才有），現在每 60 秒輪詢 herdr"
    return f"herdr 推播：斷線（{str(h.get('err') or '心跳過期')[:60]}），改用每 60 秒輪詢 herdr{trouble}"


def watch_health_text(board):
    h = watch_health(board)
    w, dm = h["w"], h["dm"]
    rows = []
    if h["waiter"]:
        rows.append(
            f"監看（等待器）：在跑，pid {w.get('pid')}，自 {hm(w.get('start'))}，心跳 {ago(w.get('beat'))}"
        )
    else:
        rows.append(
            watch_banner(board)
            or f"監看（等待器）：{hm(w.get('exit_at'))} 交出一批後停著，回合結束時 Stop hook 自動重開"
        )
    rows.append(
        f"背景更新（daemon）：{'在跑' if h['daemon'] else '沒在跑'}，pid {dm.get('pid', '—')}，自 {hm(dm.get('start'))}，"
        f"上次完整更新 {hm(dm.get('last_full'))}，心跳 {ago(dm.get('beat'))}"
    )
    d = load(board)
    s = d["_seen"]
    rows.append(herdr_tap_text(board, d))
    if s.get("board_json_err"):
        rows.append(f"看板檔寫入失敗：{s['board_json_err']}")
    rows.append(
        f"最後一次喚醒：{hm(w.get('last_wake')) + '（交出 ' + str(w.get('last_count', '?')) + ' 件）' if w.get('last_wake') else '—'}"
    )
    rows.append(done_latency(board, d, h))
    n, soon = h["now"], h["soon"]
    rows.append(
        f"未處理：{len(n) + len(soon)} 件（立即 {len(n)}、不急 {len(soon)}）"
        + ("：" + "；".join(x["t"][:50] for x in (n + soon)[:3]) if n or soon else "")
    )
    return "\n".join(rows)


def done_latency(board, d, h, last=6):
    """最近 6 個 done 事件：事件時間 → 叫醒 orch 的時間 → 延遲 (from the events file and delivered.jsonl)."""
    path = events_file(d) or ""
    evs = []
    try:
        with open(path, "rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - 1024 * 1024))
            for raw in f.read().split(b"\n"):
                try:
                    ev = json.loads(raw)
                except ValueError:
                    continue
                if isinstance(ev, dict) and ev.get("kind") == "done":
                    evs.append(ev)
    except (OSError, TypeError):
        pass
    if not evs:
        return "最近 done 事件：沒有"
    got, first = {}, None
    try:
        with open(wfile(board, "delivered.jsonl")) as f:
            for line in f:
                try:
                    x = json.loads(line)
                except ValueError:
                    continue
                got.setdefault((x.get("agent"), x.get("ev_ts")), x["at"])
                first = x["at"] if first is None else min(first, x["at"])
    except OSError:
        pass
    waiting = {(x.get("agent"), x.get("ev_ts")) for x in h["now"] + h["soon"]}
    # delivery times are recorded from the first batch a waiter with this code handed over; older dones have no
    # record, which is not the same as a done that never went through the waiter
    since = first if first is not None else time.time()
    rows = []
    for ev in evs[-last:]:
        try:
            t0 = datetime.fromisoformat(ev["ts"]).timestamp()
        except (KeyError, ValueError):
            continue
        key = (ev.get("agent"), ev.get("ts"))
        who = f"{ev.get('agent', '?')}{' ' + ev['card'] if ev.get('card') else ''}"
        if key in got:
            rows.append(f"  {hms(t0)} → {hms(got[key])} → {dur(got[key] - t0)}｜{who}")
        elif t0 < int(since):  # event times have whole seconds
            rows.append(
                f"  {hms(t0)} → 沒有紀錄（{hm(since) + ' 起才記叫醒時間' if first is not None else '還沒開始記：下一批交給 orch 後才有'}）｜{who}"
            )
        elif key in waiting:
            rows.append(
                f"  {hms(t0)} → 還沒叫醒（已等 {dur(time.time() - t0)}，監看{'在跑' if h['waiter'] else '沒在跑'}）｜{who}"
            )
        else:
            rows.append(
                f"  {hms(t0)} → 沒經過監看（orch 自己 bp sync 時看到，或還沒讀進看板）｜{who}"
            )
    return (
        f"最近 {len(rows)} 個 done 事件（事件時間 → 叫醒 orch → 延遲）：\n"
        + "\n".join(rows)
    )


def hms(ts):
    return datetime.fromtimestamp(ts, TPE).strftime("%H:%M:%S")


def dur(s):
    s = max(0, int(s))
    return (
        f"{s} 秒"
        if s < 60
        else f"{s // 60} 分 {s % 60} 秒"
        if s < 3600
        else f"{s // 3600} 小時 {s % 3600 // 60} 分"
    )


def ensure_daemon(board):
    """Start the background updater unless it runs. Double fork + setsid: it must outlive the waiter's Bash timeout."""
    if lock_held(wfile(board, "daemon.lock")):
        return False
    log = wfile(board, "daemon.log")
    pid = os.fork()
    if pid == 0:
        try:
            os.setsid()
            if os.fork() > 0:
                os._exit(0)
            fd = os.open(log, os.O_WRONLY | os.O_CREAT | os.O_APPEND)
            nul = os.open(os.devnull, os.O_RDONLY)
            os.dup2(nul, 0)
            os.dup2(fd, 1)
            os.dup2(fd, 2)
            os.execv(
                sys.executable,
                [
                    sys.executable,
                    os.path.abspath(__file__),
                    "-b",
                    board,
                    "watch-daemon",
                ],
            )
        finally:
            os._exit(1)
    os.waitpid(pid, 0)
    for _ in range(30):
        if lock_held(wfile(board, "daemon.lock")):
            break
        time.sleep(0.1)
    return True


def watch_daemon(board, herdr_tap=None):
    """herdr_tap: a start(board) -> Tap factory (the CLI passes start_herdr_tap; tests pass fakes or nothing)."""
    lock = open(wfile(board, "daemon.lock"), "a")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return 0  # another daemon runs
    stop = wfile(board, "daemon.stop")
    if os.path.exists(stop):
        os.remove(stop)
    state = {"pid": os.getpid(), "start": time.time(), "beat": time.time()}
    write_json(wfile(board, "daemon.json"), state)
    print(f"[{now()}] daemon start pid {os.getpid()}", flush=True)
    full_every = float(os.environ.get("ORCH_WATCH_FULL_EVERY", "60"))
    step = float(os.environ.get("ORCH_WATCH_STEP", "10"))
    me = [sys.executable, os.path.abspath(__file__), "-b", board]
    last_full, last_size = 0.0, None
    stopping, tap = [], None
    import signal

    signal.signal(signal.SIGTERM, lambda *_: stopping.append(1))
    while not stopping and not os.path.exists(stop):
        state["beat"] = time.time()
        try:
            d = load(board)
            if herdr_tap:
                tap = herdr_tap_step(board, d, herdr_tap, tap)
            evf = events_file(d)
            size = os.path.getsize(evf) if evf and os.path.exists(evf) else 0
            if size != last_size:
                last_size = size
                r = sh(*me, "tick", "--events-only", timeout=120)
                if r.returncode:
                    print(
                        f"[{now()}] tick --events-only rc={r.returncode} {r.stderr[-300:]}",
                        flush=True,
                    )
            if time.time() - last_full >= full_every:
                last_full = time.time()
                r = sh(*me, "tick", timeout=240)
                state["last_full"] = time.time()
                if r.returncode:
                    print(
                        f"[{now()}] tick rc={r.returncode} {r.stderr[-300:]}",
                        flush=True,
                    )
            w = read_json(wfile(board, "waiter.json"))
            last_waiter = max(
                w.get("beat", 0), w.get("exit_at", 0) or 0, state["start"]
            )
            if (
                not lock_held(wfile(board, "waiter.lock"))
                and time.time() - last_waiter > DAEMON_IDLE_EXIT
            ):
                print(
                    f"[{now()}] no waiter for {DAEMON_IDLE_EXIT // 3600} h: orch's session looks gone, stopping",
                    flush=True,
                )
                break
        except Exception:  # the daemon must survive a bad tick; the log keeps the trace
            print(f"[{now()}] error\n{traceback.format_exc()}", flush=True)
        write_json(wfile(board, "daemon.json"), state)
        end = time.time() + step
        while time.time() < end and not stopping and not os.path.exists(stop):
            time.sleep(min(1.0, step))
    if tap is not None:
        tap.stop()
    state["exit_at"] = time.time()
    write_json(wfile(board, "daemon.json"), state)
    print(f"[{now()}] daemon stop", flush=True)
    return 0


def group_check(x):
    """需要 orch / 需要 user / 雜訊 for bp status; check items never wake orch by themselves."""
    if re.match(r"主 checkout 在 ", x):
        return "user"
    if re.search(
        r"沒寫 who|不認得的欄位|不是工具/帳號名|但看板沒有卡|，它的進度檔提到|status 檔寫在主 checkout|沒寫是哪個小弟|沒寫在等什麼：bp dep|"
        r"說明還是未完成的說法|^已修正|^已遷移|^自動補|^卡片不合格",
        x,
    ):
        return "noise"
    return "orch"


def check_summary(items, limit=6):
    groups = {"orch": [], "user": [], "noise": []}
    for x in items:
        groups[group_check(x)].append(x)
    rows = []
    for g, name in (("orch", "需要 orch"), ("user", "需要 user"), ("noise", "雜訊")):
        xs = groups[g]
        if xs:
            shown = xs if g != "noise" else []
            rows.append(
                f"check {name} {len(xs)} 件"
                + (
                    "："
                    + "；".join(shown[:limit])
                    + ("…（bp check 看全部）" if len(shown) > limit else "")
                    if shown
                    else "（bp check 看）"
                )
            )
    return rows or ["check：沒有遺漏"]


def watch_wait(board, until, max_s):
    """The waiter. Run by the asyncRewake Stop hook; it also keeps the background updater alive (ensure_daemon)."""
    lock = open(wfile(board, "waiter.lock"), "a")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        w = read_json(wfile(board, "waiter.json"))
        print(f"watch: 已有監看在跑（pid {w.get('pid')}，自 {hm(w.get('start'))}），這個不開")
        return 0
    import signal

    info = read_json(wfile(board, "waiter.json"))
    info.update(pid=os.getpid(), start=time.time(), beat=time.time())
    for k in ("exit_at", "exit_reason"):
        info.pop(k, None)
    write_json(wfile(board, "waiter.json"), info)

    def finish(reason, code=0):
        info.update(exit_at=time.time(), exit_reason=reason)
        write_json(wfile(board, "waiter.json"), info)
        sys.stdout.flush()
        os._exit(code)

    # with &, disown or nohup the shell that started the waiter ends with its command (maybe before this line runs):
    # the waiter then belongs to launchd (pid 1) and nobody reads what it prints
    parent = os.getppid()
    signal.signal(signal.SIGTERM, lambda *_: finish("signal", 143))
    signal.signal(signal.SIGHUP, lambda *_: finish("signal", 129))
    ensure_daemon(board)
    if not os.path.exists(
        wfile(board, "check-told.json")
    ):  # a first waiter reports only check items that appear later
        write_json(
            wfile(board, "check-told.json"), load(board)["_seen"].get("check", [])
        )
    step = float(os.environ.get("ORCH_WATCH_STEP", "5"))
    settle = float(os.environ.get("ORCH_WATCH_SETTLE", str(SETTLE)))
    begin, last_ctx, last_daemon = time.time(), 0.0, time.time()
    try:
        while True:
            info["beat"] = time.time()
            write_json(wfile(board, "waiter.json"), info)
            if time.time() - last_daemon >= 30:
                last_daemon = time.time()
                if ensure_daemon(board):
                    print(
                        f"[{now('%H:%M')}] watch: 背景更新停了，已重新啟動", flush=True
                    )
            if not os.environ.get("ORCH_NO_CTX") and os.path.exists(os.path.join(HERE, "ctx.sh")) and time.time() - last_ctx >= 60:
                last_ctx = time.time()
                alert = sh(
                    "bash", os.path.join(HERE, "ctx.sh"), "--alert", timeout=20
                ).stdout.strip()
                if alert:
                    queue_wake(board, [("now", alert)])
            if os.getppid() == 1 or os.getppid() != parent:
                print(
                    f"[{now('%H:%M')}] watch: 開我的指令已結束，這裡印的東西沒人會讀，自己停。{WAITER_HOW}",
                    flush=True,
                )
                finish("detached", 2)
            pend = read_wake(board, cursor(board))
            # "soon" items never wake orch on their own: they come along with the next "now" batch
            nows = [x for x in pend if x["lvl"] == "now"]
            if nows and time.time() - min(x["ts"] for x in nows) >= settle:
                deliver(board, pend, info)
                if until:
                    finish("batch")
                continue
            if max_s and time.time() - begin >= max_s:
                print(
                    f"[{now('%H:%M')}] watch: 到 {int(max_s // 60)} 分鐘上限，自己結束（沒有要你判斷的事）；回合結束時 Stop hook 會重開"
                )
                finish("max")
            time.sleep(step)
    except KeyboardInterrupt:
        finish("signal", 130)


def deliver(board, pend, info):
    # "log" items stay in wake.jsonl only; the cursor still moves past them.
    nows = [x for x in pend if x["lvl"] == "now"]
    soons = [x for x in pend if x["lvl"] == "soon"]
    print(
        f"[{now('%H:%M')}] {len(nows)} 件要你判斷"
        + (f"，{len(soons)} 件不急" if soons else "")
        + "："
    )
    board_changes = [x["t"][len("board-change "):] for x in nows + soons
                     if x["t"].startswith("board-change ")]
    board_told = False
    for x in nows + soons:
        text = x["t"]
        if text.startswith("board-change "):
            if board_told:
                continue
            text = "board-change " + "；".join(board_changes)
            board_told = True
        print(f"orch: {'' if x['lvl'] == 'now' else '（不急）'}{text}")
    d = load(board)
    items = d["_seen"].get("check", [])
    told_path = wfile(board, "check-told.json")
    told = set(read_json(told_path, []))
    new = [x for x in items if x not in told]
    if new:
        orch = [x for x in new if group_check(x) == "orch"]
        print(
            f"check: 新增 {len(new)} 件（需要 orch {len(orch)}）"
            + ("：" + "；".join(orch[:3]) if orch else "")
            + "（bp status 看全部）"
        )
    write_json(told_path, items)
    with open(
        wfile(board, "delivered.jsonl"), "a"
    ) as f:  # when each done reached orch, for watch-health
        for x in pend:
            if x.get("ev_ts"):
                f.write(
                    json.dumps(
                        {k: x.get(k) for k in ("kind", "agent", "card", "ev_ts")}
                        | {"at": time.time()},
                        ensure_ascii=False,
                    )
                    + "\n"
                )
    write_json(wfile(board, "cursor"), {"n": pend[-1]["n"]})
    info.update(last_wake=time.time(), last_count=len(pend))
    write_json(wfile(board, "waiter.json"), info)
    sys.stdout.flush()


def watch_stop(board):
    open(wfile(board, "daemon.stop"), "w").close()
    pid = read_json(wfile(board, "daemon.json")).get("pid")
    if pid and lock_held(wfile(board, "daemon.lock")):
        try:
            os.kill(pid, 15)
        except OSError as exc:
            print(f"停止訊號未確認：{type(exc).__name__}", flush=True)
    for _ in range(300):  # a full tick in flight (usage.sh) can take a while to finish
        if not lock_held(wfile(board, "daemon.lock")):
            return "背景更新已停"
        time.sleep(0.1)
    return f"背景更新還沒停（pid {pid}，多半在跑一次完整更新；它跑完就會停）"


