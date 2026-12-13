# Agent adapter (AgentPort, zsh side): cursor-agent, run with --trust --yolo. See claude.zsh for what each variable means.
agent_has_guard=1      # pane-guard through hooks/guard-for.py (cursor --plugin-dir)
agent_hooks=guard-for
agent_bin=cursor-agent
agent_ready_re='Plan, search, build anything'
agent_busy_re='ctrl\+c to stop'
agent_busy_zh='ctrl+c to stop'
agent_trust_re='Yes, I trust this folder'
agent_trust_keys=(down enter)
agent_update_re=
agent_hooks_review_re=
# Sets cli. Uses launch.sh's bin model guard.
agent_cli() {
  cli="$bin --trust --yolo${model:+ --model ${(q)model}}"
  cli+="${guard:+ $guard}"
}
