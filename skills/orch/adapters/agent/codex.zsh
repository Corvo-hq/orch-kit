# Agent adapter (AgentPort, zsh side): codex. See claude.zsh for what each variable means.
agent_has_guard=1      # pane-guard through hooks/guard-for.py (codex -c hooks)
agent_hooks=guard-for
agent_bin=codex
agent_ready_re='· Ready ·'
agent_busy_re='Working \(|· Working ·|esc to interrupt'
agent_busy_zh='Working'
agent_trust_re='Yes, I trust this folder'
agent_trust_keys=(down enter)
# codex offers to update itself on start: escape skips it; enter would pick "Update now" (remote install, pane restarts).
agent_update_re='Update available'
# codex asks to trust new hooks on start; trusting is the user's call (auto mode blocks it), so it is skipped.
agent_hooks_review_re='review required\|t trust all'
# Sets cli. Uses launch.sh's bin model guard.
agent_cli() {
  cli="$bin${model:+ --model ${(q)model}}"
  cli+="${guard:+ $guard}"
}
