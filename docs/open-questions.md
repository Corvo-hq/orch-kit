# Open questions

還沒定、或刻意先不做的事。每條：問題／我的建議／為什麼。

### 1. herdr 是不是必要的？
- 建議：必要（`brew install herdr`）。沒有 herdr 的做法等有人真的需要再說。
- 為什麼：開視窗、送 prompt、看小弟是不是停了，全靠 herdr。同時維護兩套等於兩倍的坑。

### 2. 看板跟著誰走
- 現況：`bp use` 不帶參數時用這個 repo 的 `.orch/board.json`，小弟不管在哪個 repo，有卡就回報到這張看板的事件檔。PR 只追看板自己的 repo。
- 建議：先這樣。同時做兩個 repo 就各開一個 orch。

### 3. 團隊規則放這個 repo，還是另外開一個？
- 做法：放這個 repo 的 `team/`；別的團隊要用就 fork，或用 `ORCH_TEAM_RULES` 指到自己的檔案。
- 為什麼：大家本來就要 clone 這個 repo，`/corvo-update` 一次就同時更新 kit 和團隊規則。

### 4. 誰是團隊規則的維護者？
- 建議：指定 1～2 個人，在 `.github/CODEOWNERS` 加一行 `/team/ @<帳號>`，再開 branch protection。
- 為什麼：要有人決定 `team/settings.json` 的 `prod_operators`，空的就是每次問。

### 5. `auto_merge_internal` 預設關
- 做法：`team/settings.json` 預設 false，內部服務也要 lgtm。打開才可以過審查後直接 merge，等於團隊替大家放寬安全底線的一條。
- 建議：先填 `internal_paths` 讓內部服務少審一輪，merge 維持要 lgtm，用順了再開。

### 6. Claude 小弟的權限模式
- launch.sh 用 `--permission-mode auto`。不確定每個帳號方案都能用；不能用的話小弟會停在權限詢問上等人。

### 7. Linux
- `self-compact.sh`、`with-test-lock.sh` 用 macOS 的 `stat -f`，`usage.sh` 讀 Keychain，live 用 launchd。只在 macOS 上跑過。

### 8. 跟個人版 skill 同時存在
- 新 skill 叫 `orch`，觸發的說法跟其他 orchestrator skill 很像。同一個 Claude 帳號兩個都裝可能觸發到不對的那個，選一個。

## 已知限制：pane-guard 和本機紀錄

hook 本來就是盡力而為，真正的邊界是 GitHub branch protection（見 [README「安全邊界」](zh-TW/README.md#安全邊界)）。下面這些沒有擋，也不打算逐條追。

擋不到的寫法：
- 寫成腳本或程式再執行，例如 `python3 -c`、自己連 herdr socket 或 GitHub。
- 用 curl 打 GitHub API，或 `gh api --input <檔案>`、`-f query=@<檔案>` 把 merge 藏在檔案裡。
- `gh alias set` 先定義別名再執行。
- 指令本身放在不是同一行賦值的變數裡，例如環境裡已有的 `$G pr merge 12`。
- 直接改 `board.json`、`orch-rules.json` 或手寫 `.orch/reviews/` 的審查報告。同一個 Unix 使用者下，本機紀錄做不成邊界，所以它們都不算授權。
- `git push` 到 main 不在 pane-guard 範圍，靠 branch protection。

會誤擋的：
- guard 看指令文字，heredoc 內文也算。內文提到這些指令就寫成檔案，不要放在 heredoc。
- `gh api` 的路徑或內容含 `$` 一律擋，連唯讀查詢也是。把值寫開就過。

沒確認的：
- herdr 是否真的接受 `--current` 再帶一個 pane。修法照「可能接受」從嚴處理。

## 已知限制：安全審查列為低、這次沒修的

- `settings.json` 是 symlink 時會被換成一般檔案，權限也可能從 600 放寬成 644。
- `ORCH_HOME` 含空格時，功能的啟動檢查會誤判。
- `corvo-update --list` 拉新版後會執行新 `features.json` 的 `check`，只有能推 kit 的人打得到。
- 移除功能或解除安裝時，不會留下手改過的已安裝檔案。
- `launch.sh` 複製 `apps/*/.env.dev` 進小弟的 worktree，沒先確認它有被 git 忽略。
- `pr_gate.py` 的審查 head 過期時可用 PR 本文一段說明帶過；CI 紅燈可用 PR 本文一行「無關」帶過。

## 驗證沒做到的

- **真的開一個小弟跑一輪**：`tests/smoke.sh` 用假的 herdr 跑完整流程。真的 herdr 和真的 Claude 啟動畫面沒有在 kit 版跑過。
- **hook 在真實 session**：`watch`、`hooks` 的設定檔內容有測，但沒有在真的 Claude Code 裡觸發過。建議第一位同事派一張小卡試。
- **live 對真的 Cloudflare 和 claude.ai**：服務和頁面有單元測試，tunnel 和 connector 沒有在 kit 版走過。
- **`/orch-reset`、`/corvo-setup`、`/corvo-update` 的對話流程**：互動問答沒辦法全自動測；底下的指令有測。
