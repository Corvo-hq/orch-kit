# 使用情境

v0.1 只做下面五件事。每件都寫了「會發生什麼」，方便你知道 orch 在幹嘛。

## 1. 安裝

```sh
git clone <這個 repo>
cd orch
./corvo-setup
```

- 問你要裝哪些功能，把選的裝到 `~/.orch/install`，再用連結放進 `~/.claude/skills/`（有設 `CLAUDE_CONFIG_DIR` 就放那裡）。
- 不會覆蓋你原本就有的同名檔案或資料夾，遇到會停下來告訴你。
- 最後跑一次 `doctor.sh`，告訴你缺什麼工具、怎麼裝。
- 多個 Claude 帳號：每個帳號用 `CLAUDE_CONFIG_DIR=<那個帳號的目錄> ./corvo-setup` 各跑一次。
- 拿掉：`./install.sh --uninstall`。你的個人設定 `~/.orch/` 會留著。

## 2. 第一次設定：`/orch-reset`

在 herdr 裡開 Claude Code，打 `/orch-reset`：

1. 先檢查電腦上有沒有 herdr、gh、claude、codex 等工具，缺的用白話講怎麼補。
2. 讀預設和團隊規則，已經決定的事就不問。
3. 問大約 10 題，分六塊：你是誰、小弟、repo 規則、審查流程、哪些事要先問、多常主動回報。
4. 寫到 `~/.orch/config.md`，檢查格式。
5. 唸一份摘要給你確認，每條標〔預設〕〔團隊〕〔個人〕。

只想改一塊：`/orch-reset agents`、`/orch-reset rules`（還有 `me`、`repo`、`review`、`board`）。

## 3. 日常：派工

你說「你是 orch，幫我派 #12 和 #15」：

1. orch 每張 issue 開一張卡（K1、K2…），照三層規則寫一份任務單。
2. 每個小弟開在自己的 herdr 視窗、自己的 worktree 和 branch。
3. 小弟每換一個階段就回報一行，卡片自己動：開始 → 進行中，開 PR → 等你看。
4. orch 不輪詢：它在背景等，只有小弟做完、開 PR、有問題、或停了沒回報時才醒來處理。
5. 要你決定的事會變成 H1、H2…，固定寫成「問題／選 A 會怎樣／選 B 會怎樣／我建議」，你回「A」就好。
6. 想看全貌就說「看板」，orch 會跑 `bp status` 給你看。

## 4. Merge

PR 好了，卡片在「等你看」。**你明說「merge」orch 才 merge**，而且會先確認 CI 是綠的、沒有還沒回答的問題。你的個人設定寫「我自己 merge」的話，orch 就完全不 merge。

## 5. 團隊規則

- 團隊共同的規則在 `team/rules.md`，用 PR 改，維護者 merge。
- 大家用 `/corvo-update` 拿新版。
- orch 發現你反覆糾正同一件跟流程有關的事，會問要不要寫成給團隊的提案；它只寫提案，不直接改。

細節見 [rules.md](rules.md)。
