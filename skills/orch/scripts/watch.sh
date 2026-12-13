#!/bin/zsh
# usage: watch.sh name=worktree-dir [name=worktree-dir ...]
# Run under Monitor. Prints a line only when an agent's herdr status, .orch/status.md stage, or .orch/questions.md changes.
# Status changes are pushed by herdr's event stream (herdr_watch.py monitor); the files are checked every 20 s, and
# while herdr's push is down it polls herdr agent list every 20 s like before.
(( $# )) || { sed -n '2,5p' $0; exit 2; }
exec python3 "${0:A:h}/herdr_watch.py" monitor "$@"
