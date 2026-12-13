# Agent adapter for tests (settings.json {"adapters": {"agent": "fake"}}): every --kind gets this one. Its "CLI" is a
# line the fake terminal only records; ready and busy match what fake_terminal.py shows. See claude.zsh for the
# variables. ORCH_FAKE_AGENT_GUARD=0 makes it an adapter without a guard, to prove launch.sh refuses such an adapter.
agent_has_guard=${ORCH_FAKE_AGENT_GUARD:-1}
agent_hooks=settings
agent_bin=fake-agent
agent_ready_re='auto mode on'
agent_busy_re='esc to interrupt'
agent_busy_zh='esc to interrupt'
agent_trust_re='Yes, I trust this folder'
agent_trust_keys=(enter)
agent_update_re=
agent_hooks_review_re=
# Sets cli. Uses launch.sh's model settings.
agent_cli() {
  cli="$agent_bin --settings ${(q)settings}${model:+ --model ${(q)model}}"
}
