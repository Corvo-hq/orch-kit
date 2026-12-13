# Agent adapter (AgentPort, zsh side): agy, run with --dangerously-skip-permissions (its --mode auto still asks before
# every shell command). See claude.zsh for what each variable means.
agent_has_guard=1      # pane-guard through hooks/guard-for.py (agy <worktree>/.agents/hooks.json)
agent_hooks=guard-for
agent_bin=agy
agent_ready_re='\? for shortcuts'
agent_busy_re='esc to cancel'
agent_busy_zh='esc to cancel'
# agy lists "Yes, I trust this folder" first, so down would pick "No, exit".
agent_trust_re='Yes, I trust this folder'
agent_trust_keys=(enter)
agent_update_re=
agent_hooks_review_re=
# Sets cli. Uses launch.sh's bin model guard.
agent_cli() {
  cli="$bin --dangerously-skip-permissions${model:+ --model ${(q)model}}"
  cli+="${guard:+ $guard}"
}
