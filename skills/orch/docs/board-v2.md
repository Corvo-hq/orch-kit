# 看板可靠性：第 0 步與第一階段


## 給 orch 的操作順序

1. 小弟 `pr-open` 只掛 PR、留在 prog。先確認每個 PR 的 CI、獨立審查和任務交付範圍，再 `bp move Kn rev`。這是明示送審，不是從 GitHub APPROVED 或小弟閒置推測。
2. 提早需要 user 決定一般問題：`bp move Kn rev --question --do "明確問題"`。研究也可用 `bp move Kn rev --l /absolute/report.md --do "看哪個結論"`；`file:`／回報結果路徑也可。頁面只顯示檔名文字，不自動讀檔、發表或宣稱保存。
3. user 明示 lgtm 後，**先記錄**：`bp lgtm Kn --source "本回合明示 lgtm"`；只放其中兩個用 `bp lgtm Kn 12 15 --source "本回合明示決定"` 或在完整指令中用 `--prs 12,15`。`--source`必填無預設，帶ORCH_AGENT的小弟環境拒絕執行；不帶此變數的orch正常使用。這是本機紀錄，不是權限邊界，本機程式仍能改環境或直接改檔。未列 PR 預設指當下整組，不涵蓋以後新增的 PR。PR 請寫裸數字或 --prs；不要直接寫未加引號的 #1134，shell 會把後面當註解，反而可能變成整組放行。
4. 撤回：`bp lgtm Kn --revoke [PR…] --source "user 本回合撤回"`。歷史不刪，不會自動生成另一個問題；要重新送審由 orch 明示。不同問題／卡上的其他注意事項不清掉。
5. 通常放行後原子移 prog，顯示「已放行，等 CI／審查／合併」。部分放行且另一個已送審 PR 還需要 user，則保留 rev，僅列剩下範圍。新紅燈先給 orch/dev，不自動要求再次放行。
6. 送審後 head 改變，先退回 prog 等 orch 確認並明示重新送審，不能沿用舊材料。已放行的 head 改變不抹掉 lgtm，但標「版本已更新，orch 確認中」。放行記錄的 head 是**當時快取**；沒有就明記 null，不能聲稱查過。合併當下還要現查 head/CI、獨立審查證據與原授權；本版沒有修改 merge-check 的安全條件，也沒有讓它單獨代表可合併。

`move … rev --review-prs 1134,1136` 可只送某個 PR 範圍；普通 `--prs` 仍是原有「替換卡上 PR 清單」，兩者不同。`set do=` 只更新既有送審問題文字，種類、PR範圍、head及送審時間不變；沒有請求不補建，`set s=rev`亦不補建。CI紅而暫在prog時仍可改既有文字，不改scope/head。明示set/move離開rev會同時撤下release/result與獨立question，後續sync不復活；一般問題用上面的 `--question` 明示；卡上已有release/result時另存獨立question，decide只回答它而不覆蓋原放行範圍。

## 資料與舊版相容

- board schema 仍 v4；既有指令、prs/prst/prci、事件欄位及 events.jsonl 格式保留，不需要遷移事件。
- 相容新增 `lgtm[]`（grant/revoke、scope、prs、heads、at、by、source）、`review_request`、獨立 `review_question`、`prfacts`、`note_at`；頂層 `sources.github` 與 `_seen.important_* / push_important_seq / push_snapshot_id`。
- 每個 PR 有自己的 CI／open/merged/closed／確認時間。卡片 CI 彙總不再取第一個 PR；新紅通知在整組重算後才組字。舊快照沒有確認時間就寫未知，不用 tick 時間補造。
- 舊手寫 wait/do/step/flag **留在完整本機資料**，退為摺起的補充，不是主狀態；不從自由文字或 dec 反推授權。舊 rev 沒有結構化問題時標「待 orch 核對」，不是自動放行。
- `bp decide` 的舊行為保留，它不是 lgtm。tagged ORCH_AGENT不可寫決定、改config、刪H或增改刪/匯入規則；未標記orch正常使用。決定/規則記written_by、source、recorded_at，dec仍維持舊兩欄，額外作者存dec_meta；舊未知/非orch/匯入作者在state明標不可當user同意。`--source`可明填當回合出處，沒填只記本機CLI入口，不宣稱已核對user原話。正式放行不能用 decide 的自由文字代替；不再沿用其「清整張卡問題」做法。
- 本機 board／完整歷史／路徑不刪。手機只送必要欄位、最近 20 張 Done、40 筆 log，另列歷史數量；必要時再縮可選歷史與補充。不丟任何非 Done 卡、注意事項或健康資料；若仍達 220 KiB，拒推並保留重要待送，不假稱成功。
- Artifact payload 加 `schema_version=2`、`view`、`sources`、`snapshot_*`、`projection`；保留舊頁要用的欄位，並把 wait/do/step/ci 投影為正確事實。換版通知不會凍結相容資料推送。**舊頁尚無新的自行過期警示**；需在有授權後發布新版 HTML，不能把離線驗證當作手機已換好。

## 新鮮度與 A 案

GitHub 只有列表與本次必要 PR 都成功才更新 `ok_at`；失敗只記 error/attempt_at，不洗新上次成功時間。Done 的歷史快取不冒稱新查過。

頁面每 30 秒、回到分頁及 pageshow 時自行算年齡：來源或快照超過五分鐘提醒、七分鐘明顯紅；GitHub 已報讀取失敗立即紅；缺時間則未知。連上 Artifact、收到離線快取、tick 有跑，不代表來源剛確認，也不代表 waiter 正常。

單一 push lock／版本衝突重試保留：放行、需要 user、CI 新紅／衝突、合併與來源失敗等標為重要，最短一分鐘；普通變動三分鐘，沒變動也三分鐘補送。成功才記 push_at 與已送重要序號，推送途中新增的重要變動不被舊回條吃掉。**兩分鐘是目標，不是本版離線測試能保證的手機延遲**；同步 push 仍可能阻塞，第二階段再拆 worker。

## 安裝與回退

安裝包根目錄的 `install-board-v2.sh` 預設只檢查；只有 user 同意後由 orch 加 `--apply`。先核對鎖定的原有核心檔案雜湊，核心漂移就拒絕覆蓋，須重新合併打包，沒有 force 捷徑。準備副本時先完整複製當時的現行 skill，再只套本包修改的檔案；後來新增、未與本包撞名的功能原樣保留，不讀取內容來分析、不執行，也不收入安裝包。新增檔名撞到本包的新檔時同樣拒絕覆蓋。準備好後，整個舊 skill 移到 `orchestrator.bak-<時間>`，再換入；印出完整回退指令。

`rollback-board-v2.sh <完整備份路徑>` 也預設只檢查，加 `--apply` 才換回；換回前把當時的新版（含後續人工修改）完整保留。兩支都不碰 board/events、不倒灌舊 board、不改登入/hook、不啟停程序。

目錄交換的兩次 rename 之間有很短的空窗。普通錯誤會恢復原目錄；若恰好被強制 kill／斷電，舊版仍在印出的完整備份，可用 rollback 恢復缺失的 skill 路徑。此腳本不假稱已修好長駐監看：daemon 可能仍有舊版已載入的函式，等 orch 授權的切換時點才確認新版真的接管。

## 離線重跑

在安裝包根目錄跑 `./run-offline-tests.sh`；只用 Python/Node，寫入臨時假 HOME，不連 GitHub／Artifact。可另傳複製的研究證據目錄來重放 115 份快照，結果寫到新的臨時目錄，原證據不改。私有 board/events/Artifact 快照刻意不放入包。

真瀏覽器測試另外設 `BOARD_V2_PLAYWRIGHT=<已安裝的 playwright 模組路徑>`，可選 `BOARD_V2_CHROMIUM=<瀏覽器執行檔>`；沒有模組時會明寫 SKIP，不冒充測過手機。此測試的網路全擋，DB 訂閱是假資料，不代表真正手機或推送延遲。

## 新增容量事故：第二階段必做，不是選配

12:12 起原本的單文件超過 256 KiB 而推送失敗，orch 暫移 130 張 Done 才恢復。第一階段的小投影與 220 KiB 硬閘不是多文件根治；**多文件分片、完成歷史分頁、每份八成預警、獨立 health 文件與推送失敗頁頂顯示，明確排第二階段，這輪還沒實作**。頁頂已標「資料新鮮度」並有自計年齡警示，但 producer 推不出資料時，要靠獨立 health 文件才能送出確切失敗原因。

安裝包根的 `CAPACITY-PHASE2.md` 有能力查證、方案與驗收：隨 CLI 提供的 db 契約 0.2.90 明寫單文件 256 KiB，另有整庫總量配額但沒寫數字，所以 100 MB 尚未確認，不能與公開 Help 的另一段 20 MB 說明混為一談。不因此自動升級 live contract。多文件不再放在「量到需要才做」的第四階段。

## 不在本輪

session-bound hook／等待器補起、事件與喚醒同交易、已交出/已處理回條、push worker 隔離與退避（第二階段）；多結果保存驗證、交付輪次、merge 腳本回寫、CI 不穩名單及清理祖先判斷（第三階段）。不自動收舊自由文字為授權，不改原有自動 Done 條件。
