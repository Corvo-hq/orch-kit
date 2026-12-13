#!/bin/sh
# Installed as ~/.codex/orch-notify.sh (codex config.toml: notify = ["sh", "~/.codex/orch-notify.sh"]).
# Runs the installed orch skill's codex-notify.sh.
# Inert unless ORCH_AGENT is set (only agents started by launch.sh have it); never fails codex.
[ -n "$ORCH_AGENT" ] || exit 0
d=${ORCH_HOME:-$HOME/.orch}/install/skills/orch
[ -f "$d/scripts/hooks/codex-notify.sh" ] && exec sh "$d/scripts/hooks/codex-notify.sh" "$@"
exit 0
