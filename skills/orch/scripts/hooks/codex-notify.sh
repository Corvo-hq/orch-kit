#!/bin/sh
# codex turn-end hook. codex calls it with one JSON argument
# ({"type":"agent-turn-complete","cwd":…,"last-assistant-message":…}). Inert unless ORCH_AGENT is set
# (launch.sh exports ORCH_AGENT/ORCH_CARD/ORCH_EVENTS in the pane before starting codex).
# Install: ~/.codex/config.toml  ->  notify = ["sh", "<abs path>/codex-notify.sh"]   (see README.md)
[ -n "$ORCH_AGENT" ] || exit 0
python3 "$(dirname "$0")/orch-turn-hook.py" "$1" </dev/null >/dev/null 2>&1
exit 0
