#!/bin/bash
# usage: settings-for.sh <agent> <card|-> <events-path> [ultracode=0|1]
# Writes the per-agent Claude Code settings that launch.sh passes with --settings (UserPromptSubmit + Stop +
# PostToolUseFailure Bash -> orch-turn-hook.py, the last one counts repeated identical failures; PreToolUse Bash -> pane-guard.py, which refuses typing into or closing other panes and stopping
# herdr; plus "ultracode": true when asked; --settings can be given only once, so all of it lives here).
# Prints the file path: ${ORCH_STATE_DIR:-~/.cache/orchestrator}/agent-settings/<agent>.json
set -euo pipefail
agent=${1:?agent} card=${2:--} events=${3:?events-path} ultra=${4:-0}
[[ $agent =~ ^[A-Za-z0-9_.-]+$ ]] || { echo "settings-for: bad agent name '$agent'" >&2; exit 2; }
[ "$card" = - ] && card=
[[ -z $card || $card =~ ^[Kk][0-9]+$ ]] || { echo "settings-for: card must look like K12" >&2; exit 2; }
[[ $events = /* ]] || { echo "settings-for: events path must be absolute" >&2; exit 2; }
here="$(cd "$(dirname "$0")" && pwd)"
hook="$here/orch-turn-hook.py"
dir="${ORCH_STATE_DIR:-$HOME/.cache/orchestrator}/agent-settings"
mkdir -p "$dir"
q() { printf "'%s'" "${1//\'/\'\\\'\'}"; }
cmd="ORCH_AGENT=$(q "$agent") ORCH_CARD=$(q "$card") ORCH_EVENTS=$(q "$events")"
[ -n "${ORCH_STATE_DIR:-}" ] && cmd+=" ORCH_STATE_DIR=$(q "$ORCH_STATE_DIR")"
cmd+=" python3 $(q "$hook")"
# A missing guard file must not make python3 exit 2, which would block every Bash call (skill restored to a backup).
guard="f=$(q "$here/pane-guard.py"); [ -f \"\$f\" ] || exit 0; ORCH_AGENT=$(q "$agent") python3 \"\$f\""
out="$dir/$agent.json"
jq -n --arg cmd "$cmd" --arg guard "$guard" --argjson ultra "$([ "$ultra" = 1 ] && echo true || echo false)" '
  {hooks: {UserPromptSubmit: [{hooks: [{type: "command", command: $cmd, timeout: 5}]}],
           Stop:             [{hooks: [{type: "command", command: $cmd, timeout: 5}]}],
           PreToolUse:       [{matcher: "Bash", hooks: [{type: "command", command: $guard, timeout: 5}]}],
           PostToolUseFailure: [{matcher: "Bash", hooks: [{type: "command", command: $cmd, timeout: 5}]}]}}
  + (if $ultra then {ultracode: true} else {} end)' > "$out"
echo "$out"
