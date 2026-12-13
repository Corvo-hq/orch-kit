#!/bin/zsh
# usage: with-test-lock.sh <command...>      e.g.  with-test-lock.sh pnpm test
# Runs a heavy command (whole-repo tests, pre-push, builds) only when one of ORCH_TEST_SLOTS (default 2) slots is free,
# so the many agents on this Mac do not all run vitest at once. Waits and prints a line every 30 s. A slot whose owner pid is gone is reclaimed.
# Only the command's exit code is passed on. Day-to-day iteration should run just the package you changed, without this.
[ $# -eq 0 ] && { sed -n '2,7p' $0; exit 2; }
slots=${ORCH_TEST_SLOTS:-2}
dir=${ORCH_TEST_LOCK_DIR:-${ORCH_STATE_DIR:-$HOME/.cache/orchestrator}/testlock}
mkdir -p $dir
mine=
waited=0
while [ -z "$mine" ]; do
  for i in {1..$slots}; do
    s=$dir/slot$i
    if mkdir $s 2>/dev/null; then mine=$s; break; fi
    pid=$(<$s/pid 2>/dev/null)
    if [ -z "$pid" ] || ! kill -0 $pid 2>/dev/null; then
      # stale: the owner is gone (or never wrote its pid within a few seconds); take it over
      if [ -z "$pid" ] && [ $(( $(date +%s) - $(stat -f %m $s) )) -lt 5 ]; then continue; fi
      rm -rf $s && mkdir $s 2>/dev/null && { mine=$s; break; }
    fi
  done
  [ -n "$mine" ] && break
  (( waited % 30 == 0 )) && print -r -- "with-test-lock: all $slots test slots busy, waiting (${waited}s)..." >&2
  sleep 5; waited=$((waited + 5))
done
print -r -- $$ > $mine/pid
print -r -- "$(date +%H:%M) $*" > $mine/cmd
trap 'rm -rf $mine' EXIT INT TERM
"$@"
