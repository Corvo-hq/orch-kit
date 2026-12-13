#!/bin/bash
# usage: skills/orch/tests/run.sh [unittest args, e.g. -k usage]
# orch's own tests, run against skills/orch with the neutral settings in fixtures/: a throwaway ORCH_HOME holding
# fixtures/orch-home/*.json, and ORCH_TEAM=fixtures/team. Needs nothing outside skills/orch (no settings pack), and
# nothing reaches the real ~/.orch or board.
set -uo pipefail
here=$(cd -P "$(dirname "$0")" && pwd -P)
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
real_home=$HOME
real_orch_home=${ORCH_HOME:-$HOME/.orch}
real_state=${ORCH_STATE_DIR:-$HOME/.cache/orchestrator}
for v in $(compgen -e | grep "^ORCH_"); do unset "$v"; done
unset HERDR_PANE_ID HERDR_TAB_ID CLAUDE_CONFIG_DIR
mkdir -p "$tmp/orch-home"
cp "$here"/fixtures/orch-home/*.json "$tmp/orch-home/"
# Released worktrees' notes go to settings.json archive_dir, under the real home by default: keep them in $tmp.
python3 - "$tmp/orch-home/settings.json" "$tmp/archive" <<'PY'
import json, sys
path, archive = sys.argv[1:]
data = json.load(open(path, encoding="utf-8"))
data["archive_dir"] = archive
json.dump(data, open(path, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
PY
export ORCH_HOME=$tmp/orch-home ORCH_TEAM=$here/fixtures/team PYTHONDONTWRITEBYTECODE=1
# The real home must not gain anything (home_guard.py says where it looks): snapshot it now, compare after the run.
REAL_HOME=$real_home REAL_ORCH_HOME=$real_orch_home REAL_STATE_DIR=$real_state python3 "$here/home_guard.py" snapshot "$tmp/home-before.json" || exit 1
# Everything keyed to the home goes to $tmp: the home itself (git still reads the real global identity),
# the state dir (~/.cache/orchestrator: board-path, panes, locks) and, above, ORCH_HOME and archive_dir.
mkdir -p "$tmp/home" "$tmp/state"
[ -z "${GIT_CONFIG_GLOBAL:-}" ] && [ -f "$real_home/.gitconfig" ] && export GIT_CONFIG_GLOBAL="$real_home/.gitconfig"
export HOME=$tmp/home ORCH_STATE_DIR=$tmp/state
# Real CLIs stay out of the tests: agy without a login opens a browser sign-in page, and codex, cursor-agent,
# claude and security reach real accounts and the keychain. Fakes first in PATH log the call and fail; any call fails
# the run below.
mkdir -p "$tmp/fake-cli"
for cli in agy cursor-agent codex claude security; do
  printf '#!/bin/sh\nprintf "%%s %%s\\n" "%s" "$*" >> "%s"\nexit 97\n' "$cli" "$tmp/real-cli-calls.log" > "$tmp/fake-cli/$cli"
  chmod +x "$tmp/fake-cli/$cli"
done
export PATH="$tmp/fake-cli:$PATH"
# No exec: the EXIT trap must still run to remove $tmp.
(cd "$here" && python3 -m unittest discover -s . -p 'test_*.py' "$@")
rc=$?
if [ -s "$tmp/real-cli-calls.log" ]; then
  echo "the tests ran a CLI that must stay fake (agy, cursor-agent, codex, claude, security):" >&2
  sed 's/^/  /' "$tmp/real-cli-calls.log" >&2
  rc=1
fi
HOME=$real_home REAL_HOME=$real_home REAL_ORCH_HOME=$real_orch_home REAL_STATE_DIR=$real_state python3 "$here/home_guard.py" compare "$tmp/home-before.json" || rc=1
exit $rc
