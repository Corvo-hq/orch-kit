#!/bin/bash
# usage: ./install.sh              same as ./corvo-setup: pick features, install them (safe to run again)
#        ./install.sh --update     same as ./corvo-update
#        ./install.sh --uninstall  remove links, hooks and installed files (your settings in ~/.orch stay)
# More than one Claude account: run it once per account with CLAUDE_CONFIG_DIR set.
set -euo pipefail
kit=$(cd -P "$(dirname "$0")" && pwd -P)
case ${1:-} in
  --update) shift; exec "$kit/corvo-update" "$@" ;;
  --uninstall) exec python3 "$kit/setup/corvo_kit.py" uninstall ;;
  *) exec "$kit/corvo-setup" "$@" ;;
esac
