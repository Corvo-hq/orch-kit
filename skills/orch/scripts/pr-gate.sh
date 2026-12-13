#!/bin/sh
# usage: pr-gate.sh N [owner/repo] [--mode review|merge] [--response]
# Same fail-closed gate is used by bp ask --purpose lgtm and bp merge-check.
exec python3 "$(dirname "$0")/pr_gate.py" "$@"
