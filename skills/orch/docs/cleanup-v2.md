# 清理 v2：清得掉、又不會清錯

沿用 `release_workers.py`（決定）、`cleanup_merged.py`（檢查＋動手）、`bp check` 的孤兒掃描，不另起一套。三者共用同一個「在用」判斷，放在新的小模組 `scripts/in_use.py`（只讀快照，不動任何東西）。

## 1. 什麼叫「在用」：任何一項成立就不能刪，也不能列成孤兒

每輪先拍一次快照（各一個指令，失敗就整輪「狀態未知，不清」，不當成沒人用）：

| 來源 | 指令 | 判斷 |
| --- | --- | --- |
| 程序 cwd | `lsof -n -w -Fpcfn`（全部 fd 一次拿） | cwd 在 worktree 裡 |
| 開著的檔案 | 同上 | 任何開著的檔案路徑在 worktree 裡 |
| 程序參數 | `ps -A -ww -o pid=,ppid=,etime=,command=` | 參數裡的路徑（含 `--x=路徑`，相對路徑用該程序的 cwd 補成絕對）落在 worktree 裡。**這條抓「只在別的程序 `--tool-root <worktree>` 參數裡出現」的 worktree** |
| tmux | `tmux list-panes -a -F …`（沒有 tmux server 視為空） | pane 目前路徑在 worktree 裡；程序參數命中時沿 ppid 找到所屬 tmux session，訊息寫出 session 名 |
| runner 鎖／`.running` | 讀檔，不跑指令 | worktree 裡有 `.running`、`.lock`（記的 pid 還活著，或沒記 pid）；或主 checkout `.orch/` 兩層內有 `.lock*`、`.running/*.json` 記著還活著的 pid → 同 repo 在暫存目錄（`/var/folders`、`/private/tmp`、`$TMPDIR`）的 detached worktree 都算在用（bench runner 的臨時 checkout） |
| git lock | `git worktree list --porcelain` 的 locked 原因 | 原因裡有 pid 且還活著 |

worktree 有自己的 herdr pane 時，pane 本身的 shell／agent 不算（沿用 `background_procs` 的分法），之後才開的背景程序照樣算在用。

## 2. 什麼叫「可以清」

**pane**（`release_workers.idle_panes` 決定，`bp tick` 的 `idle_pane_step` 動手；不動 worktree，只關這一個 pane，同 workspace 的其他 pane 一律不動）
- 不是 working／blocked，不是 orch 自己的 pane；最後事件是 question／blocked 的不關（orch 還欠它回覆）；關之前再看一次狀態沒變、畫面底下沒有背景 shell／monitor／subagent。
- 歸屬卡：有 name → 卡上的 `a`，或名字裡的 `k<數字>`（k13-helper-a → K13）。沒 name → 同 workspace 的具名 agent 的卡 → cwd 所在 linked worktree 是哪張卡的 → 同一個 worktree 裡的具名 agent（PM）的卡。主 checkout 不拿來認歸屬。
- 閒置多久：herdr 沒有時間，tick 自己記 `_seen.idle_panes[pane] = {since, state_change_seq}`，seq 變了或變 working 就重算。
- 可關：具名且最後事件是 done／pr-open 滿 2 小時（現行規則）；或歸屬卡已 Done／In Review／不存在、閒置滿 2 小時；或歸屬卡還在進行、閒置滿 12 小時（PM 的幫手可能還要用）。
- 只看這個看板：herdr 列的是整台機器的 pane。這個看板的卡沒點名的 pane（沒 name、或只靠名字裡的 K 號對到），cwd 要在這個看板的 repo 裡（git common dir 比對主 checkout 與它的 linked worktree）才列可關；別的 repo、user 自己開的 session 一律不列不關。
- 關之前：計畫記下 `state_change_seq`（herdr agent list 的欄位），關前比對，動過就不關；`bp cleanup` 的 token 也含 seq。讀不到 pane 畫面也不關。
- 找不到卡的 pane：只有 cwd 在 linked worktree 裡的才由 tick 自動關；在主 checkout 或其他地方的（看起來和 user 自己開的 pane 一樣）只列進 `bp check`，由 `bp cleanup` 確認後關。

**worktree**（`cleanup_merged.py` 新增 `--stray`，`bp cleanup` 預設帶上）
- 現行 merged／scratch／release 三種照舊。
- 新增 stray：沒有未完成的卡指到它、沒有活著的 pane、不在用、最後動靜（reflog）超過 3 天；暫存目錄（scratchpad、`/var/folders`）裡的超過 1 天。
- locked（有沒有鎖看布林，沒寫原因的 lock 也算）：原因裡的 pid 已死或沒有 pid 才收，收前 `git worktree unlock`；Done 後的自動清理一律不碰 locked。
- ignored 目錄底下有巢狀 `.git`（另一份 clone）：`git worktree remove` 會連它一起刪，所以不收、回報。detached：用 HEAD 的 sha 判斷，沒有分支可刪。
- `bp check` 的孤兒行改用同一個判斷：在用的不列；看板 repo 的孤兒行附上「或 bp cleanup 一次做完（先 bundle／封存，再收）」。程序表讀不到時寫「這輪沒掃」，不當成 0 個。

## 3. 刪之前怎麼保住資料（都可照著還原）

- 有未提交／未追蹤的變更：不刪，回報。
- 有不在任何遠端或 main 上的 commit：先寫 `refs/orch-keep/<名字>`，再 `git bundle create commits.bundle refs/orch-keep/<名字> --not --remotes <main>`，`git bundle verify` 過了才往下；分支本身留著。
- ignored 裡的產出（扣掉可重建的，沿用 `REBUILDABLE`）和 `.orch/` 筆記：打成 `outputs.tar.gz`，打完重讀一次清單比對。超過 200MB、或其他檔名像密鑰（`SECRET_NAME`）→ 不刪，回報給人處理。
- ignored 的 `.env*`（orch 補）：和主 checkout 同路徑的檔案雜湊相同（只比雜湊、不讀出內容）＝ launch 複製進去的，可重建，不封存也不擋；不同或主 checkout 沒有 → 不刪，回報。封存檔裡永遠沒有 `.env*`。這條也套用到現有的 merged／release 檢查和孤兒行。
- 都放在 `<archive_dir>/<repo>/stray-<名字>-<sha>-<時間>/`，旁邊一份 `RESTORE.md`（原路徑、分支、sha，以及照著跑就能還原的指令：從 bundle `git fetch`、`git worktree add`、`tar -xzf`）。`archive_dir` 沿用 settings.json（預設 `~/.orch/archive/notes`）。

## 4. 誰觸發

- `bp tick`（每輪最多一項，同現行 `release_step`）：閒置 pane 在 `auto_cleanup=full` 時自動關；safe 時只列進 `bp check`。
- worktree 的 stray／locked／detached：要打 bundle 或封存的不自動做，`bp check` 只說「N 項可清：bp cleanup」，orch 跑 `bp cleanup` 看 dry run，`bp cleanup --yes <token>` 執行；token 涵蓋 pane 與 worktree，計畫一變就作廢重來（沿用 `cleanup-merged.sh`）。
- 動手前每一項重新驗一次「在用」與 token，任何一步失敗留到下輪，不 `--force`。

## 5. 測試（假的 ps／lsof／tmux／herdr，放在 PATH 最前面，不碰真的 pane 和 worktree）

1. 沒 name 的幫手 pane 歸到 PM 的卡、閒置滿時間會關；具名 done 在 In Review 的也會關；同 workspace 的 PM 還在跑時只關幫手（orch 補）；orch 欠回覆的、orch 自己的、主 checkout 裡無主的都不自動關。
2. 只出現在程序參數（例如 `--tool-root .worktrees/example-worktree` 這種相對路徑）的 worktree：不列孤兒、不清，訊息寫出 tmux session；程序表讀不到時兩邊都不動。
3. locked／detached、乾淨沒程序：先 bundle／封存再收，照 RESTORE.md 真的還原一次；lock 的 pid 還活著、`.env*` 和主 checkout 不同、有未提交變更的都不收。
4. scratchpad 裡開的 worktree：沒有卡也會被 stray 找到並收掉。
5. runner `.running` 記著活 pid 時，暫存目錄裡的 detached checkout 不清；pid 死了才清。
