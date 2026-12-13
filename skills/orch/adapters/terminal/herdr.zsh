# Terminal adapter (TerminalPort, zsh side): herdr. Sourced through adapters/load.zsh by launch.sh and launch-deliver.zsh.
# Each term_<op> only sets term_argv to the full command, word for word what launch.sh ran before the move, so
# launch.sh's run prints it unchanged on --dry-run. `term <op> …` runs it now. Callers quote every argument; an
# argument shown unquoted here was unquoted in launch.sh too (an empty one is dropped, as it was).
# fake.zsh is this file with term_bin pointing at fake_terminal.py.
term_bin=(herdr)
term_agent_list() { term_argv=($term_bin agent list); }
term_workspace_list() { term_argv=($term_bin workspace list); }
term_worktree_open() { term_argv=($term_bin worktree open --cwd "$1" --path "$2" --label "$3" --no-focus); }  # repo path label
term_worktree_create() {  # repo branch base path label
  term_argv=($term_bin worktree create --cwd "$1" --branch "$2" --base $3 --path "$4" --label "$5" --no-focus)
}
term_tab_create() { term_argv=($term_bin tab create --workspace "$1" --cwd "$2" --label "$3"); }  # workspace cwd label
term_pane_run() { term_argv=($term_bin pane run $1 "$2"); }  # pane command
term_send_keys() { term_argv=($term_bin pane send-keys $1 $2); }  # pane key
term_agent_keys() { term_argv=($term_bin agent send-keys $1 $2); }  # pane key: through the agent, for the composer
term_rename() { term_argv=($term_bin agent rename $1 $2); }  # pane name
term_read() { term_argv=($term_bin pane read $1 --source visible --lines $2); }  # pane lines
term_prompt() {  # pane text timeout-ms: returns once the agent is working or at a dialog
  term_argv=($term_bin agent prompt $1 "$2" --wait --until working --until blocked --timeout $3)
}
term() { local -a term_argv; "term_$1" "${@:2}" || return 2; "${term_argv[@]}"; }
