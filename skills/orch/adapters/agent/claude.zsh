# Agent adapter (AgentPort, zsh side): Claude Code. launch.sh sources it through adapters/load.zsh once --kind is known.
# Every agent adapter sets the same variables and defines agent_cli; tests/test_ports_contract.py checks that.
agent_has_guard=1     # 1 only when pane-guard reaches this CLI; launch.sh refuses any adapter without it
agent_hooks=settings  # how hooks are wired: settings (hooks/settings-for.sh, --settings) or guard-for (hooks/guard-for.py)
agent_bin=            # empty: launch.sh picks the Claude account (usage_gate.py, accounts.json)
# What the CLI shows when it is up and waiting for input (ready) and when it works on a prompt (busy).
agent_ready_re='auto mode on'
agent_busy_re='[·✢✳✶✻✽] [A-Z][a-z]+…|esc to interrupt'
agent_busy_zh='工作中的 spinner'
# Dialogs: the trust question and the keys that answer yes; a self-update offer and a hook-trust question, both
# skipped with escape (empty: this CLI shows none).
agent_trust_re='Yes, I trust this folder'
agent_trust_keys=(down enter)
agent_update_re=
agent_hooks_review_re=
# Sets cli, the line typed into the pane. Uses launch.sh's bin model effort settings skill.
agent_cli() {
  start=$(PYTHONDONTWRITEBYTECODE=1 python3 "$skill/scripts/orch_home.py" start "$bin")
  cli="$start --settings ${(q)settings}${model:+ --model ${(q)model}} --effort ${(q)effort} --permission-mode auto"
}
