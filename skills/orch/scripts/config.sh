#!/bin/bash
# usage: config.sh show            the three rule layers in order (default, team, personal); later layers win
#        config.sh check [file]    check a personal config (default ~/.orch/config.md): all sections, no secrets
# Layers: 1 default = <skill>/defaults.md, 2 team = <kit>/team/rules.md and settings.json (or $ORCH_TEAM_RULES),
#         3 personal = ${ORCH_HOME:-~/.orch}/config.md (written by /orch-reset).
# <kit> is the installed copy (corvo-setup) or a clone: both keep skills/orch and team/ side by side.
set -uo pipefail
skill=$(cd -P "$(dirname "$0")/.." && pwd -P)
kit=$(cd -P "$skill/../.." && pwd -P)
default=$skill/defaults.md
team=${ORCH_TEAM_RULES:-$kit/team/rules.md}
personal=${ORCH_HOME:-$HOME/.orch}/config.md
SECTIONS="me agents repo review rules board"

# Where the clone is: the installed copy is not a git repo, so ask setup.json.
clone_dir() {
  [ -d "$kit/.git" ] || [ -f "$kit/.git" ] && { echo "$kit"; return; }
  python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get("kit",""))' "${ORCH_HOME:-$HOME/.orch}/setup.json" 2>/dev/null
}

# The team layer is versioned by git: say which version this is and whether a newer one is upstream.
team_version() {
  local dir behind v
  dir=$(clone_dir)
  [ -n "$dir" ] && git -C "$dir" rev-parse --git-dir >/dev/null 2>&1 || { echo "不在 git 裡，沒有版本"; return; }
  # refresh in the background for next time: this run reports what the previous fetch saw, without waiting
  (GIT_TERMINAL_PROMPT=0 git -C "$dir" fetch --quiet >/dev/null 2>&1 &)
  v=$(git -C "$dir" log -1 --format='%h %cs' -- team/rules.md 2>/dev/null)
  behind=$(git -C "$dir" rev-list --count 'HEAD..@{u}' 2>/dev/null || echo 0)
  printf '版本 %s' "${v:-（還沒 commit）}"
  [ "${behind:-0}" -gt 0 ] && printf '；上游有新版（落後 %s 個 commit）：跑 /corvo-update' "$behind"
  echo
}

show_layer() {
  echo "==== $1（$2）${3:+：$3}"
  if [ -f "$2" ]; then cat "$2"; else echo "（沒有這一層${4:+：$4}）"; fi
  echo
}

case ${1:-show} in
  show)
    show_layer "第 1 層 預設" "$default"
    show_layer "第 2 層 團隊" "$team" "$( [ -f "$team" ] && team_version)"
    [ -f "$kit/team/settings.json" ] && show_layer "第 2 層 團隊設定" "$kit/team/settings.json"
    show_layer "第 3 層 個人" "$personal" "" "跑 /orch-reset 建立" ;;
  check)
    f=${2:-$personal}
    [ -f "$f" ] || { echo "沒有 ${f}：跑 /orch-reset 建立"; exit 1; }
    bad=0
    for s in $SECTIONS; do
      grep -qE "^## $s([（( ]|$)" "$f" || { echo "缺段落：## $s"; bad=1; }
    done
    # line numbers only: echoing the line would copy the secret into the terminal and logs
    lines=$(grep -nE '(sk-[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9]{20,}|xox[abprs]-|AKIA[0-9A-Z]{16}|-----BEGIN [A-Z ]*PRIVATE KEY)' "$f" | cut -d: -f1 | paste -sd, -)
    if [ -n "$lines" ]; then
      echo "第 ${lines} 行看起來像密鑰：設定檔不放密鑰，請刪掉"; bad=1
    fi
    [ $bad = 0 ] && echo "ok：$f 六個段落都在（${SECTIONS}）"
    exit $bad ;;
  *) sed -n '2,5p' "$0"; exit 2 ;;
esac
