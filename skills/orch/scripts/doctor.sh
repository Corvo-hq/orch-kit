#!/bin/bash
# usage: doctor.sh
# Checks what orch needs on this machine and says in plain words what is missing and how to get it.
# Exit 1 when something required is missing. corvo-setup and /orch-reset run it.
missing=0
have() { command -v "$1" >/dev/null 2>&1; }
ok() { echo "✓ $*"; }
bad() { echo "✗ $*"; missing=1; }
opt() { echo "· $*"; }

echo "必要："
have git && ok "git" || bad "沒有 git：先裝 git（macOS 跑 xcode-select --install）"
have python3 && ok "python3（看板和回報腳本用）" || bad "沒有 python3：macOS 跑 xcode-select --install，或 brew install python"
have zsh && ok "zsh（launch.sh 用）" || bad "沒有 zsh：macOS 內建，Linux 要自己裝"
have jq && ok "jq（launch.sh 和 hook 用）" || bad "沒有 jq：brew install jq"
if have herdr; then
  ok "herdr $(herdr --version 2>/dev/null | awk '{print $2}')（每個小弟開在自己的 herdr 視窗）"
  if [ -z "${HERDR_PANE_ID:-}" ]; then
    opt "你現在不在 herdr 裡：要派工時先打 herdr 開啟它，再在裡面開 Claude Code"
  fi
else
  bad "沒有 herdr：小弟要靠它開視窗。安裝：brew install herdr（說明 https://herdr.dev）"
fi
if have gh; then
  if gh auth status >/dev/null 2>&1; then ok "gh（已登入）"; else bad "gh 還沒登入：跑 gh auth login"; fi
else
  bad "沒有 gh：開 PR、看 CI 要用。安裝：brew install gh，再 gh auth login"
fi

echo "小弟可以用的工具（至少要一個）："
found=0
for t in claude codex cursor-agent agy; do
  if have "$t"; then ok "$t"; found=1; else opt "$t 沒裝（不用也沒關係）"; fi
done
[ $found = 1 ] || bad "一個小弟工具都沒有：至少要有 claude（Claude Code）"
exit $missing
