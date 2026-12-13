#!/bin/bash
# usage: self-compact.sh "<what the summary must keep>" [--min-pct 65] [--state .orch/orch-state.md]
#        self-compact.sh --approve | --revoke      record / withdraw the user's OK for self-compaction
# Queues `/compact <keep>` into this session's own herdr pane. Claude Code runs a slash command typed during a turn only
# after the whole turn ends (tested: single and multi-tool turns), so call it as the LAST action of a turn and end the turn.
# Refuses unless: the user approved; running inside herdr in a Claude pane; the state file was written in the last
# 10 minutes; context >= min-pct; the input box is empty (text there would be glued in front of /compact and sent as
# a normal prompt, user's draft included); no /compact is already queued.
set -u
here=$(cd "$(dirname "$0")" && pwd)
ok_file=${SELF_COMPACT_OK_FILE:-${ORCH_STATE_DIR:-$HOME/.cache/orchestrator}/self-compact-approved}  # override only for tests
case "${1:-}" in
  --approve) mkdir -p "$(dirname "$ok_file")"; date > "$ok_file"; echo "self-compact approved"; exit 0;;
  --revoke) rm -f "$ok_file"; echo "self-compact revoked"; exit 0;;
esac
keep=${1:-}; shift || true
min=65 state=.orch/orch-state.md
while [ $# -gt 0 ]; do
  case $1 in --min-pct) min=$2; shift 2;; --state) state=$2; shift 2;; *) echo "unknown option $1"; exit 2;; esac
done
no() { echo "self-compact: not sent — $*"; exit 1; }
[ -f "$ok_file" ] || no "the user hasn't approved self-compaction (self-compact.sh --approve after they say yes)"
[ -n "${HERDR_PANE_ID:-}" ] || no "not inside a herdr pane"
pane=$(herdr pane current 2>/dev/null | jq -r 'select(.result.pane.agent=="claude")|.result.pane.pane_id')
[ "$pane" = "$HERDR_PANE_ID" ] || no "this pane is not a Claude session"
[ -f "$state" ] || no "$state is missing; write it first"
age=$(( $(date +%s) - $(stat -f %m "$state") ))
[ "$age" -le 600 ] || no "$state is ${age}s old; update it first"
pct=$(bash "$here/ctx.sh" --pct 2>&1) || { sleep 2; pct=$(bash "$here/ctx.sh" --pct 2>&1); } || no "can't read context usage ($pct)"
[ "$pct" -ge "$min" ] || no "context is ${pct}%, below ${min}%"
screen=$(herdr pane read "$pane" --source visible --lines 60)
input=$(printf '%s\n' "$screen" | grep '^❯' | tail -1 | sed 's/^❯ *//')
case "$input" in
  ""|"Press up to edit queued messages") ;;
  *) no "the input box has text (the user may be typing); try again at the next turn";;
esac
printf '%s\n' "$screen" | grep -q '^❯ /compact' && no "a /compact is already queued"
herdr pane send-text "$pane" "/compact ${keep}" >/dev/null && herdr pane send-keys "$pane" enter >/dev/null || no "herdr send failed"
echo "self-compact: queued /compact (context ${pct}%). End this turn now; after compaction read $state first."
