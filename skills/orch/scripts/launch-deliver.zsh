# Sourced by launch.sh : pane helpers and prompt delivery for one pane.
# Needs: pane kind line name acwd poll land_wait busy_re busy_zh; needle = a short piece of $line that shows in the
# composer while the prompt sits unsent (launch.sh: the brief's file name).
# Delivery: herdr agent prompt --wait --until working --until blocked returns once herdr sees the agent working or at a
# dialog. agent_blocked: a dialog was already up and herdr typed nothing. agent_prompt_stalled or timeout: no reaction,
# which does not prove the text was lost (herdr's ok is a queue ack, and text left in the composer is glued to the next
# prompt). So after a failure it reads the screen before anything else: working -> done; the prompt still in the
# composer -> press Enter, never send it again; neither -> send once more.
# The pane commands are the terminal adapter's (term, adapters/terminal/*.zsh); launch.sh has loaded it already,
# sourced alone (tests) this loads the one settings.json picks. The dialogs to skip are the agent adapter's.
if (( ! $+functions[term] )); then
  source "${${(%):-%x}:A:h:h}/adapters/load.zsh" && adapter_load terminal || return 1
fi

screen() { term read "$pane" 40 2>/dev/null; }
pane_status() { term agent_list 2>/dev/null | jq -r --arg p $pane '.result.agents[]|select(.pane_id==$p)|.agent_status' | head -1; }
# codex offers to update itself on start: escape skips it; enter would pick "Update now" (remote install, pane restarts).
skip_update() { [[ -n $agent_update_re ]] && grep -q "$agent_update_re" <<<"$1" && term send_keys "$pane" escape >/dev/null; }

submit() {
  local out
  skip_update "$(screen)" && sleep $poll
  if out=$(term prompt "$pane" "$line" $(( land_wait * 1000 )) 2>&1); then
    prompt_err=
    return 0
  fi
  prompt_err=$(print -r -- "$out" | jq -r '.error.code // empty' 2>/dev/null | head -1)
  [[ -n $prompt_err ]] || prompt_err=${${out//$'\n'/ }[1,80]:-unknown}
  return 1
}

busy_now() {
  local s
  s=$(screen)
  skip_update "$s" && return 1
  grep -Eq "$busy_re" <<<"$s" || [[ $(pane_status) == (working|blocked) ]]
}

landed() {
  local end=$(( SECONDS + ${1:-3} * poll ))
  while :; do
    busy_now && return 0
    (( SECONDS < end )) || return 1
    sleep $poll
  done
}

in_composer() { [[ -n $needle ]] && grep -Fq -- "$needle" <<<"$(screen)"; }

# 0: the agent works on the prompt; 1: not delivered (pane and card are kept). Prints what happened.
send_prompt() {
  if submit; then
    echo "$name prompted (pane $pane, $acwd)"
    return 0
  fi
  if [[ $prompt_err == agent_blocked ]]; then
    echo "$name 沒送：pane 停在確認畫面（herdr agent_blocked），一個字都沒打。先看 herdr agent read $pane，放行要問 user，再手動 herdr agent prompt $pane \"<prompt>\""
    screen | grep -v '^[[:space:]]*$' | tail -12
    return 1
  fi
  if landed; then
    echo "$name prompted (herdr 回 $prompt_err，但畫面已在工作；pane $pane, $acwd)"
    return 0
  fi
  if in_composer; then
    echo "$name: herdr 回 $prompt_err，提示還在輸入框：補按 Enter，不重送"
    term agent_keys "$pane" enter >/dev/null 2>&1
    if landed 5; then
      echo "$name prompted after Enter (pane $pane, $acwd)"
      return 0
    fi
  else
    echo "$name: herdr 回 $prompt_err，畫面沒在工作也沒看到提示，重送一次"
    if submit || landed; then
      echo "$name prompted on the second try (pane $pane, $acwd)"
      return 0
    fi
  fi
  echo "$name 沒送到（herdr ${prompt_err:-?}，畫面沒出現「$busy_zh」）。pane $pane 和卡都留著；看畫面 herdr pane read $pane --source visible --lines 30，再手動 herdr agent prompt $pane \"<prompt>\""
  screen | grep -v '^[[:space:]]*$' | tail -12
  return 1
}
