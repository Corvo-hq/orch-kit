#!/bin/zsh
# usage: notify-user.sh "<message>" --why decision|blocked --card K12 --because "只有 user 能做的原因" [--tried "已試替代"]
#        notify-user.sh --blocked "<message>" --why blocked --card K12 --because "…" --tried "已試過的不需授權做法"
#        notify-user.sh --review --why review [--because "…"] [--no-status] [--detail]
# Normally sent by the board updater (auto_notify_jobs in board.py); by hand only for what it cannot see. --blocked needs a live card and --tried; --review needs 3+ In Review cards.
# Pings the user on Discord (an embed card) through the webhook in ~/.config/orch/discord-webhook (mode 600; or
# $ORCH_DISCORD_WEBHOOK). Use it ONLY when the user must decide something orch cannot decide, or work cannot go on
# without them. Never for progress, lgtm queues, or "FYI". Message = the one question or what is blocked, in plain
# Traditional Chinese, short. No secrets, no customer data (it refuses obvious token patterns and webhook URLs).
#   default   amber card「需要你決定」        --blocked  red card「卡住了，需要你」
#   --review  blue card「有 N 張等你 review」: lists the cards in review (K number, short title, PR). Three or more
#             In Review cards; at most once per 2 h.
# The card also carries three board counts (in progress, waiting on the user, done today; plus what each agent is
# doing, only with --detail); --no-status leaves the counts out. The title links to the live board.
# Guards: same text / 30 min, any text / 60 s, review / 2 h. --force is refused; dry-run never reads a webhook.
# Prints "sent" / "skipped: ..." / "failed: ...". Exit 0 for sent or skipped, 1 for failed, 2 for bad use.
msg= kind=decide withstat=1 detail=0 why= card= tried= because=
while (( $# )); do
  a=$1
  case $a in
    --why|--card|--tried|--because)
      (( $# >= 2 )) || { echo "failed: $a needs a value"; exit 2; }
      case $a in --why) why=$2 ;; --card) card=$2 ;; --tried) tried=$2 ;; --because) because=$2 ;; esac
      shift ;;
    --blocked) kind=blocked ;;
    --review) kind=review ;;
    --no-status) withstat=0 ;;
    --detail) detail=1 ;;
    --force) echo "failed: --force no longer bypasses notification limits"; exit 2 ;;
    --*) echo "failed: unknown flag $a"; exit 2 ;;
    *) [ -z "$msg" ] && msg=$a ;;
  esac
  shift
done
[ -z "$msg" ] && [ $kind != review ] && { echo 'failed: message required'; exit 2; }
case $why in
  decision) [ $kind = decide ] || { echo 'failed: --why/mode mismatch'; exit 2; } ;;
  blocked) [ $kind != review ] || { echo 'failed: --why/mode mismatch'; exit 2; }; kind=blocked ;;
  review) [ $kind = review ] || { echo 'failed: use --review'; exit 2; } ;;
  *) echo 'failed: --why decision|blocked|review is required'; exit 2 ;;
esac
board=${ORCH_BOARD:-${ORCH_STATE_DIR:-$HOME/.cache/orchestrator}/board/board.json}
gate=${0:A:h}/notify_gate.py
snapshot=$(python3 "$gate" "$board" "$why" --card "$card" --tried "$tried" --because "$because") || exit 1
[[ -n $because ]] && msg+=$'\n'"原因：$because"
[[ -n $tried ]] && msg+=$'\n'"已試：$tried"
body=$(python3 - "$msg" "$kind" "$withstat" <(print -r -- "$snapshot") "$detail" "${0:A:h}" <<'PY'
import json, sys, datetime, re
msg, kind, status, snapshot, detail, scripts = sys.argv[1], sys.argv[2], sys.argv[3] == "1", sys.argv[4], sys.argv[5] == "1", sys.argv[6]
def cut(s, n):
    s = re.sub(r"\s+", " ", str(s or "")).strip()
    return s if len(s) <= n else s[: n - 1] + "…"
now = datetime.datetime.now().astimezone()
sys.dont_write_bytecode = True
sys.path.insert(0, scripts)
import orch_home
brand = orch_home.setting("brand.notify_author") or "orch"
titles = {"decide": "需要你決定", "blocked": "卡住了，需要你", "review": "等你 review"}
colors = {"decide": 0xF5A623, "blocked": 0xE5484D, "review": 0x5865F2}
embed = {
    "author": {"name": brand},
    "title": titles[kind],
    "description": cut(msg, 1800),
    "color": colors[kind],
    "timestamp": now.astimezone(datetime.timezone.utc).isoformat(),
    "footer": {"text": "orch"},
    "fields": [],
}
if kind == "review":
    try:
        d = json.load(open(snapshot))
        rev = [t for t in d.get("tasks", []) if t.get("s") == "rev"]
        embed["title"] = f"有 {len(rev)} 張等你 review"
        rows = []
        for t in rev[:5]:
            name = re.sub(r"^(S\d+-\d+(＋\d+)?|v\d+\.\d+\.\d+)\s*", "", str(t.get("t") or ""))
            prs = "、".join("#" + str(p) for p in (t.get("prs") or [])[:2])
            rows.append(f"**K{t.get('k')}** {cut(name, 22)}" + (f"（{prs}）" if prs else ""))
        if len(rev) > 5:
            rows.append(f"…還有 {len(rev) - 5} 張")
        embed["description"] = (cut(msg, 300) + "\n" if msg else "") + "\n".join(rows)
        if (d.get("cfg") or {}).get("live_url"):
            embed["url"] = d["cfg"]["live_url"]
    except Exception as e:
        embed["description"] = "看板資料讀不到：" + cut(e, 80)
elif status:
    try:
        d = json.load(open(snapshot))
        tasks = d.get("tasks", [])
        prog = [t for t in tasks if t.get("s") == "prog"]
        rev = [t for t in tasks if t.get("s") == "rev"]
        today = now.strftime("%m-%d")
        done = [t for t in tasks if t.get("s") == "done" and t.get("w") == today]
        embed["fields"] += [
            {"name": "進行中", "value": f"{len(prog)} 張", "inline": True},
            {"name": "等你看", "value": f"{len(rev)} 張", "inline": True},
            {"name": "今天完成", "value": f"{len(done)} 張", "inline": True},
        ]
        lines = []
        for t in (prog[:6] if detail else []):
            ev = t.get("ev") or {}
            what = cut(ev.get("summary"), 30) if isinstance(ev, dict) and ev.get("summary") else "進行中"
            name = re.sub(r"^(S\d+-\d+(＋\d+)?|v\d+\.\d+\.\d+)\s*", "", str(t.get("t") or ""))
            lines.append(f"**K{t.get('k')}** {cut(name, 18)}\n└ {what}")
        if lines:
            more = f"\n…還有 {len(prog) - 6} 張" if len(prog) > 6 else ""
            embed["fields"].append({"name": "正在做", "value": "\n".join(lines)[:950] + more, "inline": False})
        live = (d.get("cfg") or {}).get("live_url")
        if live:
            embed["url"] = live
    except Exception as e:
        embed["fields"].append({"name": "現況", "value": "看板資料讀不到：" + cut(e, 80), "inline": False})
print(json.dumps({"username": "orch", "embeds": [embed], "allowed_mentions": {"parse": []}}, ensure_ascii=False))
PY
) || { echo "failed: could not build the card"; exit 1; }
if print -r -- "$body" | grep -Eiq 'discord(app)?\.com/api/webhooks|gh[pousr]_[A-Za-z0-9]{20,}|sk-[A-Za-z0-9]{20,}|AIza[0-9A-Za-z_-]{20,}|xox[abprs]-[A-Za-z0-9-]{10,}|-----BEGIN [A-Z ]*PRIVATE KEY'; then
  echo "failed: message or board text looks like it holds a secret; reword it"; exit 2
fi
[ -n "$ORCH_NOTIFY_DRY" ] && { print -r -- "$body"; exit 0; }
state=${ORCH_NOTIFY_STATE:-${ORCH_STATE_DIR:-$HOME/.cache/orchestrator}/notify}
mkdir -p "$state" || exit 1
# Serialize throttle check + send + state write. A stale lock fails closed, never kills any process.
mkdir "$state/send.lock" 2>/dev/null || { echo 'skipped: another notification holds the lock (check stale lock manually)'; exit 0; }
trap 'rmdir "$state/send.lock"' EXIT
now=$(date +%s)
queue=$(print -r -- "$snapshot" | python3 -c 'import json,sys; print(sorted(t["k"] for t in json.load(sys.stdin)["tasks"] if t["s"] == "rev"))') || exit 1
hash=$(print -rn -- "$kind$msg$board$queue" | shasum -a 256 | cut -c1-16)
[ -f $state/last-any ] && (( now - $(<$state/last-any) < 60 )) && { echo 'skipped: another message went out in the last 60 s'; exit 0; }
[ $kind = review ] && [ -f $state/last-review ] && (( now - $(<$state/last-review) < 7200 )) && { echo 'skipped: a review ping went out in the last 2 h'; exit 0; }
[ -f $state/same-$hash ] && (( now - $(<$state/same-$hash) < 1800 )) && { echo 'skipped: same text sent in the last 30 min'; exit 0; }
fresh=$(python3 "$gate" "$board" "$why" --card "$card" --tried "$tried" --because "$because") || exit 1
[[ $fresh == $snapshot ]] || { echo 'failed: board changed; retry eligibility'; exit 1; }
# Credential lookup is intentionally the last step, after eligibility, secret filter, lock and throttles.
file=${ORCH_DISCORD_WEBHOOK_FILE:-$HOME/.config/orch/discord-webhook}
url=${ORCH_DISCORD_WEBHOOK:-}
[ -z "$url" ] && [ -r "$file" ] && url=$(<$file)
[ -z "$url" ] && { echo "failed: no webhook (put it in $file, mode 600)"; exit 1; }
code=$(curl -sS --max-time 15 -o /dev/null -w '%{http_code}' -H 'Content-Type: application/json' -d "$body" "$url" 2>/dev/null)
print -r -- "$(date '+%m-%d %H:%M') $code $hash ${msg:0:60}" >> $state/log
if [ "$code" = 204 ] || [ "$code" = 200 ]; then
  [ $kind = review ] && print -r -- $now > $state/last-review
  print -r -- $now > $state/last-any; print -r -- $now > $state/same-$hash
  echo "sent"; exit 0
fi
echo "failed: http $code"; exit 1
