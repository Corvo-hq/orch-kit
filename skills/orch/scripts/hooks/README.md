# hooks

小弟的 hook 不用裝：`launch.sh` 用 `--settings` 只替那個小弟帶進去，帳號設定不會變。orch 自己 session 的 hook 由 corvo-setup 的 `watch`、`hooks` 兩個功能接到帳號的 `settings.json`（先備份，只增減自己的項目）。

| 檔案 | 用途 |
| --- | --- |
| `orch-turn-hook.py` | Claude 小弟一輪要結束卻沒回報（沒有 done、blocked、question、pr-open 或 stage；只有 started 不算）時先擋下，告訴它該跑哪一行 `report.sh`，同一輪最多擋 2 次；只轉一句話的 sub-PM 跑一行 `report.sh stage` 就能結束。在等背景工作不擋，codex、pi 不擋。擋完或不能擋時在事件檔補一行：完全沒回報是 `idle-unreported`，只有進度是 `waiting`。任何錯誤都吞掉並 exit 0（放行）。沒有 `ORCH_AGENT` 的 session 不受影響 |
| `settings-for.sh` | 產生每個小弟的 `--settings` JSON（turn hook、pane-guard、可選的 ultracode） |
| `pane-guard.py` | 小弟的 PreToolUse guard：擋對別人的 pane 打字或關閉、擋 herdr server stop、擋 `bp lgtm`、`decide`、`rule` 寫入、擋 `gh pr merge` 和 `gh api` 的 merge（含 `env -u ORCH_AGENT`、旗標夾中間、變數當子命令）。唯讀的 `gh api`（GET，沒有 -X 非 GET、-f／-F／--input，不是 graphql）只有唯一的路徑參數剛好是 "$NAME" 或 "${NAME}" 才放行（路徑整個先放進變數；其他任何含 $ 的寫法、$(…)、xargs 照擋；merge 路徑比對不分大小寫、會併掉 // 和 ..）；因變數被擋時訊息會附上能過的寫法。盡力而為，見 README「安全邊界」 |
| `guard-for.py`、`pane-guard-adapter.py` | `other-agents` 功能：替 codex、cursor、agy 接 pane-guard，只對這個小弟生效 |
| `codex-notify.sh`、`codex-notify-shim.sh` | `other-agents` 功能：codex 的 notify 範本 |
| `board-watch-stop-guard.py` | orch 的 Stop hook（`watch`）：只為 orch 動得了的事擋（小弟問題、CI 紅、Todo 未派、回覆太早問 user），不要求 orch 開等待器。小弟只是停著、orch 已寫明在等什麼或有依賴的卡都不擋，留在 `bp check`。同一情況 6 小時內只擋一次；每次擋都記到 `orch-watch/stop-log.jsonl`，`bp metrics` 讀它 |
| `board-watch-rewake.py` | orch 的 Stop hook（`watch`，asyncRewake）：每次回合結束都在背景開一個等待器（`bp watch-wait --until-event`），有事就交出一批並叫醒 orch；背景更新沒跑時也由它啟動。這是唯一的等待器，orch 不自己開 |
| `orch-context-hook.py` | orch 的 SessionStart、UserPromptSubmit、PreToolUse（`hooks`）：開工和壓縮後帶回規則和看板，指令前提示相關規則，擋 `/bin/sleep` 和 `pkill` |

## pane-guard 已知限制

pane-guard 只讀這一行 Bash 指令的文字，盡力而為；真正擋 merge 的是 branch protection。下面這些路在它的範圍外，不靠它擋：
- 直接改 gh 的設定檔加別名（`~/.config/gh/config.yml` 的 aliases），之後跑 `gh <別名>`。guard 只擋 `gh alias set`、`gh alias import`。
- 用 `gh auth token` 拿到 token，再用 curl、python 等直接打 GitHub API。
- 把指令寫進腳本檔再執行（`bash x.sh`、`python3 x.py`、`source x`），或用 gh extension。
- 用 `GH_*` 環境變數或設定改掉 gh 的行為。
- pi 小弟沒接 guard。

`gh api` 帶變數時只放行一種寫法：唯讀 GET，唯一的路徑參數剛好是 `"$NAME"` 或 `"${NAME}"`（例：`U="repos/o/r/pulls/$N"; gh api "$U"`）。沒加引號的 `{ } ? * [`、Method-Override 標頭、以 graphql 開頭的 endpoint 讀檔或 stdin 都會擋。新規則要同時補「一定要放行」和「一定要擋」的測試。

## 大卡 spec 關卡已知限制

大卡（size=L、估時超過一天、跨 2 個以上 workspace、小弟自己開的卡）要有 user 在對話裡明示核准的 spec，launch.sh 才放行 dev。真正的關卡是 user 在對話裡核准；board.py、launch.sh、pane-guard 這些檢查都是盡力而為，防的是小弟順手繞過，擋不住刻意的繞法。

- 怎麼判斷是不是 orch：`HERDR_PANE_ID` 要等於看板的 `cfg.orch_pane`（orch 在自己的 pane 跑 `bp use` 時記下），而且環境裡完全沒有 `ORCH_AGENT`（空字串也算小弟）。所以 `env -u ORCH_AGENT` 沒用；沒有 `HERDR_PANE_ID` 或對不上，就當成小弟。
- 不是 orch 時：board.py 拒寫 size、e、est、ws、spec、by_agent；`spec-check` 不認任務書的 errand、review 角色；`launch.sh --card none` 拒絕；`bp config orch_pane=` 一律拒絕；`bp use` 只在沒有 `ORCH_AGENT` 時才記 pane。不是 orch 開的新卡會標上 `by_agent`，一律當大卡，orch 看過後用 `bp set K<n> by_agent=` 解除。
- 不修、靠 user 核准擋的繞法：
  - 小弟自己設 `HERDR_PANE_ID=<orch 的 pane>`，或在沒有 `ORCH_AGENT` 的 shell 跑 `bp use` 把 orch_pane 改成自己的 pane。pane-guard 會擋小弟的 `bp use` 和帶值的 `bp config`，但腳本檔裡的指令它看不到。
  - 複製一份 board.py、拿掉檢查再跑，或直接改 board.json。
  - 把指令寫進腳本檔再執行，pane-guard 看不到。

## codex 小弟的回報（選用）

codex 沒有 session 專用的 hook 參數，要在它的設定裡接一次。`codex-notify-shim.sh` 沒有 `ORCH_AGENT` 時什麼都不做，所以平常用 codex 不受影響。

```sh
grep '^notify' ~/.codex/config.toml   # 先確認原本沒有 notify；有的話手動合併
cp ~/.codex/config.toml ~/.codex/config.toml.bak-orch
cp <這個資料夾>/codex-notify-shim.sh ~/.codex/orch-notify.sh
printf 'notify = ["sh", "%s"]\n' ~/.codex/orch-notify.sh | cat - ~/.codex/config.toml.bak-orch > ~/.codex/config.toml
# 還原
cp ~/.codex/config.toml.bak-orch ~/.codex/config.toml
```

除錯：`ORCH_HOOK_DEBUG=1` 會把錯誤印到 stderr。測試時把 `ORCH_STATE_DIR` 設成暫存目錄，並清掉 `ORCH_EVENTS`、`ORCH_AGENT`、`ORCH_CARD`，不然事件會寫進真的看板。

等 CI 用背景的 `gh pr checks <n> --watch`，不要自己開等待器：它會搶走 hook 的鎖。
