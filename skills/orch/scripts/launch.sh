#!/bin/zsh
# usage: launch.sh <repo-dir> <agent-name> <branch|--open=<worktree-path>> <label> "<prompt>" --card K12|none
#                  [--bin <account>] [--model M] [--effort high] [--ultracode]
#                  --brief /abs/brief.json [--kind claude|codex|cursor|agy] [--dry-run] [--cleanup-on-done]
# --cleanup-on-done is only for a NEW named errand + real card + newly returned exclusive workspace, never --open.
#        old form: launch.sh <repo> <agent> <branch|--open=path> <label> "<prompt>" [bin] [model] --card K12|none
# --card is required: card first (bp add prog … → K12), then launch. It must exist and not be Done; the agent joins the
# card (bp claim) so hooks and report.sh find its card by name. `--card none` says on purpose that there is no card;
# only orch's own pane may say so (bp is-orch: HERDR_PANE_ID == cfg.orch_pane, no ORCH_AGENT). The brief's optional
# "role" (dev|errand|review, default dev) is what the spec gate reads for a large card, and only from orch's pane; the
# agent's name never exempts it.
# Opens a herdr worktree (new branch from origin/main at <repo>/.worktrees/<branch-slug>, or an existing worktree), starts the CLI in it, names the agent,
# sends a one-line prompt, then writes a `started` event. bin defaults: the first Claude account in ~/.orch/accounts.json
# that usage_gate.py allows, codex, cursor-agent (--trust --yolo), agy (--dangerously-skip-permissions; its --mode auto
# still asks before every shell command). pi stays disabled.
# Every agent gets its own linked worktree: --open refuses the main checkout (only read-only errands, named errand*,
# may share it, and only with ALLOW_MAIN_CHECKOUT=1). After start it checks where the agent really is.
# Reporting: the pane gets ORCH_AGENT/ORCH_CARD/ORCH_EVENTS exported before the CLI starts. ORCH_EVENTS and the brief's
# events field are the board's events file (bp events-file) for a real card, in any repo; for --card none, the repo's own
# .orch/events.jsonl, which nothing reads unless that repo is the board's. Claude also gets
# --settings from hooks/settings-for.sh (turn hooks -> idle-unreported events; ultracode). codex needs the template in
# hooks/ installed once (hooks/README.md). pane-guard: claude via settings-for.sh; codex, cursor and agy via
# hooks/guard-for.py (codex -c hooks, cursor --plugin-dir, agy <worktree>/.agents/hooks.json).
# Delivery: it waits until the CLI is ready (codex: an "Update available" offer is skipped with escape, never "Update
# now", which runs a remote install and restarts the pane), sends the prompt by pane id (codex's agent name is gone after
# it updates itself) with herdr agent prompt --wait --until working --until blocked (launch-deliver.zsh). herdr
# agent_blocked (a dialog is up, nothing typed): it prints 「沒送」 and exits 1. Stalled or timed out: it reads the screen
# first (codex: Working; claude: the spinner; cursor: ctrl+c to stop; agy: esc to
# cancel): working -> done; the prompt still in the composer -> one Enter; neither -> one resend. Still nothing: 「沒送到」
# and exit 1, pane and card kept.
# Timings for tests: ORCH_LAUNCH_POLL (2 s), ORCH_LAUNCH_READY_WAIT (60 s), ORCH_LAUNCH_LAND_WAIT (20 s).
# --dry-run prints every herdr command, the settings JSON and the delivery steps instead of running them.
# zsh gotcha: never name a variable `path` (it clobbers PATH).
skill=${0:A:h:h}
repo=$1 name=$2 target=$3 label=$4 prompt=$5
[ -z "$prompt" ] && { sed -n '2,5p' $0; exit 2; }
shift 5
bin= model= effort=high ultra=0 card= kind=claude dry=0 npos=0 brief= cleanup_on_done=0
while (( $# )); do
  case $1 in
    --bin=*|--model=*|--effort=*|--card=*|--kind=*|--brief=*) set -- "${1%%=*}" "${1#*=}" "${@:2}"; continue ;;
    --bin) bin=$2; shift ;;
    --model) model=$2; shift ;;
    --effort) effort=$2; shift ;;
    --card) card=${(U)2}; shift ;;
    --kind) kind=$2; shift ;;
    --brief) brief=$2; shift ;;
    --ultracode) ultra=1 ;;
    --dry-run) dry=1 ;;
    --cleanup-on-done) cleanup_on_done=1 ;;
    --*) echo "launch.sh: unknown flag $1"; exit 2 ;;
    *) (( ++npos )); case $npos in 1) bin=$1 ;; 2) model=$1 ;; *) echo "launch.sh: extra arg $1"; exit 2 ;; esac ;;
  esac
  shift
done
[[ $kind == pi ]] && { echo "launch.sh: pi 已停用，改用其他 --kind"; exit 2; }
[[ $kind == (claude|codex|cursor|agy) ]] || { echo "launch.sh: --kind must be claude, codex, cursor or agy"; exit 2; }
if [[ $kind != claude && ! -f "$skill/scripts/hooks/guard-for.py" ]]; then
  echo "launch.sh: 沒裝 other-agents 功能，不能派 $kind：跑 corvo-update 勾選它"; exit 2
fi
# The terminal (term_*) and this kind's CLI (agent_*) come from adapters: a fixed table, picked in settings.json.
source "$skill/adapters/load.zsh"
adapter_load agent $kind || exit 2
adapter_load terminal || exit 2
# A CLI that pane-guard does not reach could merge or type into other panes: never dispatched, whatever the setting.
(( agent_has_guard == 1 )) || { echo "launch.sh: $kind 的 agent adapter 沒有接上 pane-guard（agent_has_guard），不能派"; exit 2; }
if [[ -z $card ]]; then
  echo "launch.sh: --card is required. Card first: bp add prog \"<標題>\" \"<一句話>\" --a $name --who <account> prints K<n>; then --card K<n>."
  echo "  Without a card the agent's events match nothing and its done can be missed. Use --card none only when there is truly no card."
  exit 2
fi
[[ $card == NONE ]] && card=none
[[ $card == none || $card == K<-> ]] || { echo "launch.sh: --card must look like K12 (or none)"; exit 2; }
evcard=${card:#none}
if (( cleanup_on_done )); then
  [[ $card != none && $name == errand* && $target != --open=* ]] || { echo 'cleanup-on-done: only a new errand with a real card, not --open/none'; exit 2; }
  git -C "$repo" show-ref --verify --quiet "refs/heads/$target"
  brc=$?
  (( brc == 1 )) || { echo 'cleanup-on-done: branch must not already exist (or git lookup failed)'; exit 1; }
fi
# Usage limits and the default Claude account order live in usage_gate.py; launch only obeys, before any pane opens.
usage_answer=
if [[ -f "$skill/scripts/usage_gate.py" ]]; then
  usage_answer=$(PYTHONDONTWRITEBYTECODE=1 python3 "$skill/scripts/usage_gate.py" "$kind" "$bin")
  (( $? == 3 )) && { echo "launch.sh: $usage_answer"; exit 2; }
fi
oh() { PYTHONDONTWRITEBYTECODE=1 python3 "$skill/scripts/orch_home.py" "$@"; }
[[ $kind == claude && -z $bin ]] && bin=${usage_answer:-$(oh names | head -1)}
[[ -z $model ]] && model=$(oh model $kind)  # settings.json models: empty means the tool's own default
# ultracode is a session mode, not an effort level: run it as --settings ultracode:true at a real effort.
[[ $effort == ultracode ]] && { ultra=1; effort=high; }
if [[ -n $agent_bin ]]; then bin=${bin:-$agent_bin}; fi  # codex, cursor-agent, agy; Claude's account is picked above
# accounts.json forbid_dispatch: e.g. the account orch itself runs on, which must not run dry.
if [[ $kind == claude && -z $ALLOW_DEFAULT_ACCOUNT ]] && oh forbidden "$bin"; then
  echo "$name: plain \`$bin\` is the default account orch itself runs on; dispatch to $(oh names | paste -sd/ -) (ALLOW_DEFAULT_ACCOUNT=1 only if the user asked)"; exit 1
fi

# run: real mode runs quietly; --dry-run prints the command instead.
run() { if (( dry )); then print -r -- "[dry-run] ${(j: :)${(q-)@}}"; else "$@" >/dev/null; fi }
is_main_checkout() { [ "$(git -C "$1" rev-parse --path-format=absolute --git-dir 2>/dev/null)" = "$(git -C "$1" rev-parse --path-format=absolute --git-common-dir 2>/dev/null)" ]; }

common=$(git -C "$repo" rev-parse --path-format=absolute --git-common-dir 2>/dev/null)
[ -z "$common" ] && { echo "$name: $repo is not a git repo"; exit 1; }
events="${common:h}/.orch/events.jsonl"
# A worker on a real card reports where the board's updater reads, wherever its repo is; only that wakes orch.
if [[ -n $evcard ]]; then
  board_events=$(PYTHONDONTWRITEBYTECODE=1 python3 "$skill/scripts/board.py" events-file 2>/dev/null)
  [[ -n $board_events ]] && events=$board_events
fi
# A small explicit JSON brief, not guessed from natural-language prompts. Validate before any claim/pane writes.
role=$(python3 - "$brief" "$card" "$events" <<'PY'
import json, os, re, sys
from pathlib import Path
try:
    path = Path(sys.argv[1])
    if not path.is_absolute() or not path.is_file():
        raise ValueError("必須有 --brief /絕對路徑/brief.json")
    raw = path.read_text()
    d = json.loads(raw)
    if re.search(r"<[^>]+>|TODO|TBD|待填|PLACEHOLDER", raw, re.I):
        raise ValueError("brief 還有 placeholder")
    for key in ("task", "allowed", "forbidden", "outputs"):
        if not isinstance(d.get(key), str) or not d[key].strip():
            raise ValueError(f"brief 缺 {key}")
    # The Markdown briefs it points at must be filled in too: a template copied without its blanks filled launches an
    # agent on someone else's name, pane or scope.
    blanks = re.compile(r"<AGENT_NAME>|<ORCH_PANE>|<USER_SCOPE>|[（(]待填")
    for value in (v for v in d.values() if isinstance(v, str)):
        for ref in re.findall(r"(/[^\s\"'，、；）)]+\.md)", value):
            md = Path(ref)
            if md.is_file():
                hit = blanks.search(md.read_text(encoding="utf-8", errors="replace"))
                if hit:
                    raise ValueError(f"任務書 {md.name} 還有沒填的欄位「{hit.group(0)}」")
    if d.get("card") != sys.argv[2]:
        raise ValueError("brief 卡號不符")
    if d.get("status") != ".orch/status.md":
        raise ValueError("status 必須是自己的 worktree 相對路徑 .orch/status.md")
    stated = d.get("events")
    # realpath: a repo whose .orch/events.jsonl is a symlink to the board's file already reports to the same place.
    if not isinstance(stated, str) or not os.path.isabs(stated) or os.path.realpath(stated) != os.path.realpath(sys.argv[3]):
        raise ValueError(f"events 必須是這個絕對路徑（有卡：看板的事件檔；--card none：此 repo 的主事件檔）：{sys.argv[3]}")
    # role: what the agent is for, which the spec gate reads instead of its name; dev when left out.
    role = d.get("role", "dev")
    if role not in ("dev", "errand", "review"):
        raise ValueError("role 要是 dev、errand 或 review（不寫就是 dev）")
except (OSError, ValueError, TypeError, AttributeError) as e:
    sys.exit(f"launch.sh: brief gate: {e}")
print(role)
PY
) || exit 2
bp() { python3 "$skill/scripts/board.py" "$@"; }
# One card, one PR: every brief says so, with the card's open PR and its branch when there is one.
one_pr=$(bp one-pr ${evcard:-none} 2>/dev/null) || one_pr="這張卡只開一張 PR。"
prompt="先讀任務書 ${(q)brief}；${one_pr}$prompt"
# Only orch's own pane may launch without a card (no claim or spec check runs then); bp is-orch compares HERDR_PANE_ID
# with the board's cfg.orch_pane, so unsetting ORCH_AGENT does not make an agent orch.
if [[ $card == none ]] && ! iam=$(bp is-orch 2>&1); then
  echo "launch.sh: --card none 只有 orch 的 pane 能用（${iam##*$'\n'}）；幫手要掛在卡上（--card K<n>），沒有卡就用 report.sh question 請 orch 開"
  exit 2
fi
if [[ -n $evcard ]]; then
  ok=$(bp claim $evcard $name --check 2>&1) || { echo "$name: refused, card $evcard: ${ok##*$'\n'}"; exit 1; }
  # A large card (size=L, est over a day, 2+ workspaces) needs a user-approved spec before dev. The brief's role decides,
  # not the name; errand/review pass only from orch's own pane (board.py ignores the role anywhere else).
  ok=$(bp spec-check $evcard --role $role 2>&1) || { echo "$name: refused, card $evcard: ${ok##*$'\n'}"; exit 1; }
fi
case $kind in
  claude) who=$(oh who "$bin") ;;
  *) who=$kind ;;
esac

# Duplicate names hid completions before (several `errand`s): one name, one agent.
if term agent_list 2>/dev/null | jq -e --arg n "$name" '.result.agents[]|select(.name==$n)' >/dev/null; then
  echo "$name: an agent with this name already exists in herdr agent list; pick another name"; exit 1
fi

before_wts= before_workspaces= workspace_id= created=0 workspace_snapshot_known=0
if (( ! dry )); then
  before_wts=$(git -C "$repo" worktree list --porcelain) || exit 1
  if ws_snapshot=$(term workspace_list) && print -r -- "$ws_snapshot" | jq -e '.result.workspaces | type == "array"' >/dev/null; then
    before_workspaces=$(print -r -- "$ws_snapshot" | jq -r '.result.workspaces[].workspace_id')
    workspace_snapshot_known=1
  elif (( cleanup_on_done )); then
    echo 'cleanup-on-done: cannot verify pre-existing workspaces'; exit 1
  fi
fi
if [[ $target == --open=* ]]; then
  wtp=${target#--open=}
  if is_main_checkout "$wtp"; then
    echo "$name: $wtp is the main checkout, not a worktree. Opening the main checkout reuses its existing pane (orch's own!), so never do it. Give the agent its own: launch.sh <repo> $name <new-branch> ..."; exit 1
  fi
  term_worktree_open "$repo" "$wtp" "$label"; wt_cmd=("${term_argv[@]}")
  jq_pane='.result.root_pane.pane_id // .result.workspace.active_pane_id // empty'
else
  # New worktrees live in the repo's own git-ignored .worktrees/ (herdr's worktrees.directory is one global root).
  term_worktree_create "$repo" "$target" origin/main "${common:h}/.worktrees/${target//\//-}" "$label"; wt_cmd=("${term_argv[@]}")
  jq_pane='.result.root_pane.pane_id // empty'
  (( dry )) || git -C "${common:h}" check-ignore -q .worktrees/x || print '.worktrees/' >>"$common/info/exclude" || exit 1
fi
if (( dry )); then
  run $wt_cmd; pane='<pane>'; wtp='<herdr checkout_path>'; workspace_id='<workspace>'
else
  reply=$($wt_cmd) || { echo "$name: worktree create/open failed; nothing auto-removed"; exit 1; }
  pane=$(print -r -- "$reply" | jq -er "$jq_pane") || { echo "$name: herdr returned no pane; worktree kept"; exit 1; }
  # herdr 0.9: result.worktree.path (WorktreeInfo); result.workspace.worktree.checkout_path (the workspace's checkout).
  asked=$wtp
  wtp=$(print -r -- "$reply" | jq -er '.result.worktree.path // .result.workspace.worktree.checkout_path // empty') || { echo 'missing returned worktree path; pane/card kept'; exit 1; }
  workspace_id=$(print -r -- "$reply" | jq -r '.result.workspace.workspace_id // .result.workspace_id // empty')
  wtp=${wtp:A}
  [[ $target != --open=* || ${asked:A} == $wtp ]] || { echo "herdr opened $wtp, not the requested $asked; pane/card kept"; exit 1; }
  top=$(git -C "$wtp" rev-parse --show-toplevel 2>/dev/null)
  wt_common=$(git -C "$wtp" rev-parse --path-format=absolute --git-common-dir 2>/dev/null)
  [[ -n $top && ${top:A} == $wtp && $wt_common == $common ]] && ! is_main_checkout "$wtp" || { echo 'returned path is not a linked worktree of this repo; pane/card kept'; exit 1; }
  if (( workspace_snapshot_known )) && [[ $target != --open=* && -n $workspace_id ]] && ! grep -Fxq -- "worktree $wtp" <<<"$before_wts" && ! grep -Fxq -- "$workspace_id" <<<"$before_workspaces"; then created=1; fi
  if (( cleanup_on_done )); then
    (( created )) || { echo 'cleanup-on-done: workspace/path was not proven new; kept, not dispatched'; exit 1; }
  fi
fi
[ -z "$pane" ] && { echo "$name: worktree open failed"; exit 1; }
# --open returns the workspace's active pane; when another agent already lives there, give this one its own tab in the same worktree.
if (( ! dry )) && [[ $target == --open=* ]] && term agent_list 2>/dev/null | jq -e --arg p "$pane" '.result.agents[] | select(.pane_id == $p)' >/dev/null; then
  tab_reply=$(term tab_create "$workspace_id" "$wtp" "$label") || { echo "$name: $wtp already has an agent and a new tab failed; not dispatched"; exit 1; }
  pane=$(print -r -- "$tab_reply" | jq -er '.result.root_pane.pane_id // .result.tab.active_pane_id // .result.pane.pane_id // empty') || { echo "$name: new tab returned no pane; not dispatched"; exit 1; }
fi
echo "$name pane=$pane worktree=$wtp"
# Linked worktrees miss gitignored dev env files; copy only apps/*/.env.dev (never printed) so agents can run the app.
if [[ -d $wtp && ${wtp:A} == ${repo:A}/.worktrees/* ]]; then
  for envf in ${repo:A}/apps/*/.env.dev(N); do
    rel=${envf#${repo:A}/}
    [[ -d $wtp/${rel:h} && ! -e $wtp/$rel ]] && cp -p "$envf" "$wtp/$rel"
  done
fi
reused=
if (( ! dry )); then
  reused=$(term agent_list 2>/dev/null | jq -r --arg p "$pane" '.result.agents[]|select(.pane_id==$p)|.name // "(unnamed)"' | head -1)
fi

if (( cleanup_on_done )) && [[ -n $reused ]]; then echo 'cleanup-on-done: reused agent session; kept, not dispatched'; exit 1; fi
# Hooks and report.sh look the pane up first, so a reused pane reports under the new name and card from now on.
# Registered only after a --cleanup-on-done launch has proven it did not reuse another pane/session.
run python3 "$skill/scripts/orch_events.py" register --pane "$pane" --agent "$name" --card "${evcard:-none}" --events "$events"
exports="export ORCH_AGENT=${(q)name} ORCH_CARD=${(q)evcard} ORCH_EVENTS=${(q)events}"
# The agent adapter says how its hooks are wired; the line typed into the pane is its agent_cli.
case $agent_hooks in
  settings)
    settings=$("$skill/scripts/hooks/settings-for.sh" "$name" "${evcard:--}" "$events" $ultra) || exit 1
    (( dry )) && { echo "[dry-run] settings $settings:"; cat $settings; } ;;
  guard-for)
    # A reused pane keeps its running CLI (below), so it gets no new guard config.
    guard=
    if [[ -z $reused ]]; then
      guard=$(python3 "$skill/scripts/hooks/guard-for.py" $kind "$name" "$pane" --worktree "$wtp" ${${dry:#0}:+--dry-run}) || exit 1
    fi ;;
esac
agent_cli
if [[ -n $reused ]]; then
  # Typing a new CLI into a pane that already runs one would land in that agent's prompt: keep the running session.
  echo "$name: pane $pane already runs agent $reused; not starting another CLI. Renamed and re-registered it (hooks and report.sh now use $name${evcard:+ / $evcard}); a session not started by launch.sh has no turn hook."
else
(( dry )) || sleep 2
# An account's alias still expands after `export …;` on the typed line.
term_pane_run "$pane" "$exports; $cli"; run "${term_argv[@]}"
fi
typeset -F SECONDS
poll=${ORCH_LAUNCH_POLL:-2} ready_wait=${ORCH_LAUNCH_READY_WAIT:-60} land_wait=${ORCH_LAUNCH_LAND_WAIT:-20}
# What the CLI shows when it is up and waiting for input (ready) and when it works on a prompt (busy): its adapter's.
ready_re=$agent_ready_re busy_re=$agent_busy_re busy_zh=$agent_busy_zh
source "$skill/scripts/launch-deliver.zsh"
if (( ! dry )) && [[ -z $reused ]]; then
  end=$(( SECONDS + ready_wait ))
  while (( SECONDS < end )); do
    sleep $poll
    s=$(screen)
    # The trust dialog: the adapter's keys pick "yes" (agy lists it first, so down would pick "No, exit").
    if [[ -n $agent_trust_re ]] && echo "$s" | grep -q "$agent_trust_re"; then
      for trust_key in ${agent_trust_keys[1,-2]}; do term send_keys "$pane" $trust_key >/dev/null; sleep 1; done
      term send_keys "$pane" ${agent_trust_keys[-1]} >/dev/null; continue
    fi
    skip_update "$s" && continue
    # codex asks to trust new hooks on start; trusting is the user's call (auto mode blocks it), so skip it here.
    if [[ -n $agent_hooks_review_re ]] && grep -q "$agent_hooks_review_re" <<<"$s"; then
      term send_keys "$pane" escape >/dev/null
      continue
    fi
    grep -Eq "$ready_re" <<<"$s" && break
  done
fi
term_rename "$pane" "$name"; run "${term_argv[@]}" || { echo "$name FAILED"; term read "$pane" 15; exit 1; }
if (( dry )); then
  acwd="<agent cwd>"
else
  apane=$(term agent_list | jq -r --arg n $name '.result.agents[]|select(.name==$n)|.pane_id' | head -1)
  [[ $apane == $pane ]] || { echo "$name: herdr shows this name on pane ${apane:-none}, not $pane; prompt NOT sent"; exit 1; }
  acwd=$(term agent_list | jq -r --arg p $pane '.result.agents[]|select(.pane_id==$p)|.cwd' | head -1)
  acwd_top=$(git -C "$acwd" rev-parse --show-toplevel 2>/dev/null)
  if [ -z "$acwd_top" ] || [[ ${acwd_top:A} != $wtp ]] || is_main_checkout "$acwd"; then
    echo "$name: agent is in ${acwd:-?}, not the returned worktree; prompt NOT sent"; exit 1
  fi
fi
if [[ -n $evcard ]]; then
  claim=(python3 "$skill/scripts/board.py" claim $evcard $name)
  [[ -n $who ]] && claim+=(--who "$who")
  run $claim
fi
# Record the actual checkout before sending work: a short errand can finish before the next sync.
if (( dry )); then
  echo "[dry-run] started cwd=$wtp workspace=$workspace_id pane=$pane cleanup-on-done=$cleanup_on_done (no event written)"
else
  PYTHONDONTWRITEBYTECODE=1 python3 - "$skill/scripts" "$events" "$name" "$evcard" "$wtp" "$workspace_id" "$pane" "$created" "$cleanup_on_done" "${common:h}" "$label" <<'PY' || exit 1
import os, subprocess, sys
sys.dont_write_bytecode = True
sys.path.insert(0, sys.argv[1])
import orch_events
_, scripts, events, agent, card, cwd, workspace, pane, created, explicit, main, label = sys.argv
branch = subprocess.run(['git', '-C', cwd, 'symbolic-ref', '--quiet', '--short', 'HEAD'], capture_output=True, text=True, check=True).stdout.strip()
try:
    ev = orch_events.make('started', '開始：' + label, agent=agent, card=card, src='launch', cwd=cwd)
except ValueError:  # a label the event text check refuses must not block the launch
    ev = orch_events.make('started', '開始', agent=agent, card=card, src='launch', cwd=cwd)
ev['launch'] = {'version': 1, 'cwd': cwd, 'branch': branch, 'workspace': workspace, 'pane': pane,
                'agent': agent, 'repo_dir': os.path.realpath(main), 'created': created == '1',
                'explicit': explicit == '1', 'role': 'errand' if explicit == '1' else 'agent'}
orch_events.append(events, ev)
print('started saved with actual returned worktree:', cwd)
PY
fi
# Long multi-line prompts fail through the CLI: keep the prompt to one line pointing at a task file.
line="${${prompt//$'\n'/ }//$'\r'/} （回報：$skill/scripts/report.sh <kind> \"<白話一句>\"${evcard:+ --card $evcard}；進度檔寫在你自己的 worktree：$acwd/.orch/status.md；事件檔 $events）"
# A prompt typed while the CLI is still starting is lost: send_prompt (launch-deliver.zsh) confirms the agent works on it.
needle=${brief:t}
if (( dry )); then
  term_prompt "$pane" "$line" $(( land_wait * 1000 )); run "${term_argv[@]}"
  echo "[dry-run] 確認送達：herdr 看到 working 或 blocked 才算送到；agent_blocked（確認畫面已開、沒打字）就印「沒送」exit 1；stalled／timeout 先讀畫面：在工作＝送到、輸入框還有「$needle」＝補按 Enter、都不是＝重送一次；再不行就印「沒送到」並 exit 1（pane 和卡留著）"
  if [[ -n $agent_update_re ]]; then echo "[dry-run] $kind 畫面有 $agent_update_re：先送 escape 略過，絕不選 Update now"; fi
elif ! send_prompt; then
  exit 1
fi
