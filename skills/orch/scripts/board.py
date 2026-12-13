#!/usr/bin/env python3
"""Kanban board helper for the orchestrator skill. State lives in board.json; the page is built from templates/kanban.html.

Pick the board once:   bp use [board.json] [out.html]      (no argument: this repo's .orch/board.json; or -b <board.json>, or ORCH_BOARD)
Wait without the watch feature: bp wait [--max s] [--batch s]   prints the next batch of events that need orch
Read (no network):     bp status            everything orch needs in one screen: watch health, cards, agents, PR/CI, asks,
                                            check grouped as 需要 orch / 需要 user / 雜訊, usage; one short line
                                            per card (bp card Kn has the rest), bp status --wide the full lines
                       bp watch-health      waiter + background updater running? last wake, unhandled wake items,
                                            last 6 done events: event time -> orch woken -> delay
                       bp watch-stop        stop the background updater (the Stop hook's waiter starts it)
                       bp events-file       the events file this board reads; every worker on a real card reports there
                       bp ls [col]          one line per card        bp away     what happened since a time (read-only; not on the page)
                       bp rule ls           調度規則
                       bp state [--write] [--note "<text>"]   orch-state.md from the board and rules (--write overwrites
                                            it, the old one goes to <main checkout>/.orch/archive/; --note replaces the
                                            備註 section, "" clears it). Every bp command warns while it is over 60 lines
Mechanical:            bp sync              events + PRs + herdr agents + usage, auto-moves cards, then check + build
                       bp tick [--events-only] [--usage]   what the background updater runs: sync, queue wake items
                       bp check             what the board is missing (no writes)        bp build    rebuild the page only
                       bp downgrade <out.json>   write this board in the previous skill's v3 shape (rollback)
                       bp cleanup [--yes <token>] [--close-idle]   clean worktrees/panes of Done cards in every repo on the board (dry run first),
                                            plus idle panes and worktrees nothing uses (locked/detached/scratchpad: unpushed
                                            commits bundled, ignored outputs + .orch archived first; docs/cleanup-v2.md)
                       tick also gives back the pane and worktree of a worker done for 2 hours on a card not Done (results saved
                       first, nothing unpushed); what stays is listed in bp check with its reason, and so is a worktree idle 3 days.
                       tick also closes one idle herdr pane per round under auto_cleanup=full, named or not (12 h idle while its
                       card is open, 2 h when Done/In Review or done reported; never one orch owes an answer).
                       bp merge-check <ref> evidence only (CI, reviews, asks, deps). Never permission: that is the user saying so
                       Done/rm requires <main>/.orch/result-plans/K<n>.json and verified saved_results.
One-line edits (each saves + rebuilds):
  add <col> "<title>" "<desc>" [--who W] [--a agent] [--pr N] [--pronly] [--l URL] [--dep T] [--wait T] [--do T] [--e N|s|m|l] [--after REF] [--sp s5]
                       [--size S|M|L] [--est 90m|3h|2d] [--ws apps/web,apps/api]   (size=L is e=l)
  set <ref> spec=/abs/spec.md   a large card (size=L, est over a day, or 2+ ws) needs a spec (templates/SPEC.md: 目標,
                       驗收條件, 哪些行為不能變, 不做什麼) the user approved in conversation (decide … --spec) before
                       launch.sh lets a dev agent start; a brief with "role": "errand"|"review" launched by orch is never held
                       back (from any other pane every large card needs it). size/e/est/ws/spec/by_agent are orch's:
                       refused outside orch's pane, and a card opened there is large (by_agent). bp check lists them.
  spec-check <ref> [--role dev|errand|review]   read-only: exit 1 with what is missing when that role may not start yet
  is-orch    read-only: exit 0 only in orch's own pane (HERDR_PANE_ID == cfg.orch_pane from bp use, no ORCH_AGENT)
  result-plan <ref> [--draft|--write]   draft main .orch/result-plans/K<n>.json from the card's result_sources (cwds as
                       their git toplevel, single files in the main checkout, no_local_results / lost with a reason
                       where nothing is left, extras of the current plan kept), print the diff and whether Done accepts
                       it; --write saves it (orch's pane only, only when it passes). Never moves the card.
  move <ref> <col> [--d T] [--do T] [--l URL] [--quiet] [--keep] [--resume] [--user-action "要 user 親手做什麼"]      set <ref> key=value ...      rm <ref>      dep <ref> "<text>"
                       move … rev refuses a card with a working agent, a red/draft PR or a PR without a passing security review of
                       its head, in any repo (l=<PR url> or xprs=owner/repo#N), and a UI card without tested="做了什麼". --user-action
                       is for when nobody is running and only the user's own step is left; the same checks apply.
  rev-check <ref>      read-only: lists what still stops this whole card going to In Review; exit 1 when something does
  set <ref> next-check=+2h|HH:MM|"MM-DD HH:MM"   wakes orch once at that time for a follow-up it promised
                       move … done also closes the card's idle agents' workspaces and removes their merged, clean,
                       pushed worktrees + local branches (cleanup-merged.sh --only); a blocked one is retried by tick.
                       --keep skips that and stays on the card (no retry, no cleanup of its worktree/branch) until a
                       later move without --keep
  set <ref> pr=N (attach one more PR) | prs=881,882 (replace) | pr= (clear) | pronly=1 (Done as soon as its PRs merge)
  claim <ref> <agent> [--who W] [--check]   launch.sh: card must exist and not be Done; the agent joins it
  lgtm <ref> [PR…] [--prs 12,15] [--revoke] [--by user] --source "明示決定／規則"
                       record only the named/current PRs (and cached heads); no merge, no implied approval of future PRs
  metrics [--hours 24]     how often the Stop hook blocked orch, and how often orch then acted
  decide <ref> "<決定一句話>"   the user's decision: kept on the card only (no rule); answers general questions, preserves lgtm/merge asks and scopes; its 等 user
                       text (wait/flag/do, orch-state.md lines) are removed, so nobody asks again
                       --spec: it approves the card's current spec file (by content: an edited spec needs approving again)
  ask 決定 "<問題>" --a "<選 A 會怎樣>" --b "<選 B 會怎樣>" --rec "<我建議>" --needs-user prod|secret|delete|money|blocked|customer [--card K12]
  ask 看|確認|處理 "<text>" [--card K12] [--purpose merge] [--pr N]       ask --rm H2       log "<text>"       ignore <pr>       seen
  event <kind> "<白話一句>" --card K12 [--result URL] [--pr N] [--needs 決定|看|無] [--agent A]
  rule add <派工|用量|授權|溝通> "<text>" --why-not-tool "<為什麼工具擋不了>"     rule rm R3     rule set R3 "<text>"
  rule import <rules.json> [--replace-all --source "<誰決定的>"]   adds, or swaps the whole list in one write
                       At most 15 rules; non-授權 at most 200 characters; no dates and no rule numbers in the text.
                       (rules live in orch-rules.json beside board.json; hand edits show up on the next bp command)
  config [key=value ...]   keys: events repo_dir board_json(file the local board server reads) auto_cleanup(off|safe|full)
                       herdr_tap(on|off): herdr's event push wakes orch on blocked/exited/cursor-agy idle (default on);
                       off stops it within 10 s and tick polls herdr every 60 s with the same rules instead
<ref> = K12 (the card's permanent number), #12 (PR), or a unique piece of the title. Plain numbers are refused.
<col> = backlog | todo | prog | rev | done. rev needs a PR, URL or local result (--l /path/report.md; shown as text).
  todo = this sprint, scope clear, known how to do, waits on no user answer: orch may pull it into prog right away.
  backlog = scope unclear or waits on a user decision; untagged backlog also gets the current sprint. Folded under the
  sprint bar, not as a column. sp=s4 (set K12 sp=s5, sp= clears) is the sprint tag; a card in todo/prog/rev
  without one gets the current sprint (highest <main>/.orch/sprint<N>.md). The sprint bar counts only cards
  tagged with the current sprint: Done / all of them, recounted on every bp change.
wait= and do= are the one line a card shows: at most 30 full-width characters, no agent names; longer text is refused
  when it is written (add, move, set). A card's state and its agents' tags (tool + herdr state) are computed, never written. bp check lists
  the cards that do not fit.
`pr-open` stays prog until orch explicitly runs move … rev. move … rev --question --do "…" asks an unrelated question.
A card goes to Done by itself only when every attached PR is merged and its owner (first in a=) reported done, or it is
pronly. `done` events never move cards; status files and branches never attach PRs.
The updater also wakes orch once per 30 minutes per thing (stuck_watch.py) for: `loop` (an agent's turn hook saw the
same command fail with the same error 3 times), `overtime` (past twice the card's est=, 108 minutes without one) and
`load` (load average over 1.5 × CPUs for 5 minutes, with the hungriest processes and their agents).
Exit code != 0 from build/sync means the page would be blank or broken: do NOT publish.
"""

import os

# The code lives in ../core/board/, one file per section of what used to be this one file. It runs here, in this
# module's own namespace, so board.<name> is what it always was (tests patch board.sh and friends) and `bp` is unchanged.
# Rebuild the old single file: tools/board-split.py join.
PARTS = (
    "00_setup",
    "01_board_file",
    "02_mechanical_sources",
    "03_events",
    "04_sync",
    "05_facts",
    "06_check",
    "07_status",
    "08_build",
    "09_card_view",
    "10_watch",
    "11_cleanup",
    "12_cli",
)
for _part in PARTS:
    _path = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "core", "board", _part + ".py"))
    with open(_path, encoding="utf-8") as _f:
        exec(compile(_f.read(), _path, "exec"))
del _part, _path, _f


if __name__ == "__main__":
    main()
