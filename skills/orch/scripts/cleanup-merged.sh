#!/bin/sh
# usage: cleanup-merged.sh [--repo <dir>] [--close-idle] [--stray] [--scratch <worktree>]... [--release <worktree>]... [--only <worktree>]... [--json]
#                          [--keep-pane <pane>]... [--owned-card K12] [--yes <token>] [-v]
#                          [--item-timeout 30] [--command-timeout 10] [--remove-timeout 600]
# Removes local worktrees and local branches that are proven safe. Default is a dry run that removes and closes nothing
# and ends with the exact confirm command; `--yes <token>` runs that plan only if nothing changed since the dry run.
# A merged PR branch is safe when its tip is the PR head, behind it, or (after a rebase) `git cherry` against the merged
# PR's head, fetched into a temporary ref of our own, finds no extra patch. --scratch: an errand worktree with no PR must
# have no commit beyond main, unless its branch has a merged PR. --release: a worker done on a card still open, results
# saved, every commit on a remote or on main; a pushed branch keeps its local ref. Every other check (clean tree, nothing unpushed, agent not working/unfinished, no
# process inside, saved results of a Done card, workspace closed unless --close-idle) still applies.
# --stray: also worktrees nothing claims (no open card, pane or process; locked, detached, scratchpad included), after
# bundling unpushed commits and archiving ignored outputs + .orch/ with a RESTORE.md; see docs/cleanup-v2.md.
# --owned-card K12: also close the card's own workspace for a `launch.sh --cleanup-on-done` errand (see result_gate.py).
# Each item prints its result and time on stderr; a slow or failing item is kept for the next round, the rest go on.
# Never: the main checkout or its branch, main/master/develop, a branch of a card kept with `bp move … done --keep`,
# remote branches, --force. Each removed worktree's text files under .orch/ are archived to ~/.orch/archive/notes/.
# The engine is cleanup_merged.py (same directory).
PYTHONDONTWRITEBYTECODE=1 exec python3 "$(dirname "$0")/cleanup_merged.py" "$@"
