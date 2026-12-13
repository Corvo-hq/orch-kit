# orch 個人設定（第 3 層）：資深用戶範例

<!-- 這是範例，不是預設。一位每天派 5～10 個小弟的使用者，用了幾週累積出來的樣子（已去識別）。
     想知道可以設到多細就看這份；照抄之前先想想你第一天是不是真的需要。 -->
updated: 2026-10-22

## me（你是誰、怎麼回）
- 稱呼：<你的名字>
- 回覆語言：繁體中文；程式碼、commit、PR title 用英文
- 風格：一律白話，預設 5 行內，我要求才展開；狀態回報不要多層標題
- 我常用手機看：不要叫我打開筆電上的路徑；要我讀的長內容整理成一頁給我
- 不用代稱：PR 號、卡號、題號一定附一句白話說明是什麼
- 我常離開好幾個小時：回來時先給「這段時間發生了什麼」的短摘要
- 說錯了直接承認，說明原因，立刻更正

## agents（小弟）
| 名字 | 種類 | 啟動指令 | 型號 | 用來做 | 用量規則 |
| --- | --- | --- | --- | --- | --- |
| claude-a | claude | claude-a --permission-mode auto | 最新的 Opus | 開發 | 5 小時用量到 70% 就 commit、回報、停手 |
| claude-b | claude | claude-b --permission-mode auto | 最新的 Opus | 開發、研究 | 不設 70% 限制；每週額度重設前盡量用掉 |
| codex | codex | codex | 預設 | code review、研究 | 額度用完換下一個 |

- 派工順序：研究 codex → claude-b → claude-a；開發 claude-a → claude-b；review codex → claude
- orch 自己跑在另一個帳號上，那個帳號不派小弟（額度留給 orch）
- 很大的任務（大 PR、很多輪 review、跨很多檔案）才開多 agent 模式，它很燒額度
- 研究小弟只做唯讀，一律開自己的 worktree；只有開發小弟開 PR

## repo（repo 規則）
- branch：`<type>/<issue>-<短名>`
- PR title：Conventional Commits，`<type>(<scope>): <desc>`；body 第一行 `Resolve #<issue>`
- PR body 語言：繁體中文，照 repo 的 PR template
- 誰 merge：我說「merge」orch 才 merge；merge 前確認 CI 綠、沒有待我回答的問題、依賴的 PR 已經 merge
- CI：全綠才能 merge；self-hosted runner 掛了要找原因，不要只按重跑
- push 前要跑：`<format> && <lint> && <type check> && <test>`（照 repo 的 AGENTS.md）
- 規則一律以最新 main 為準：先 fetch，再讀 AGENTS.md 和 repo 裡的 skill
- 開 issue、開 PR、寫 release plan 前，先讀 repo 裡對應的 skill 照做

## review（審查流程）
- 等級：開發＋review＋security，而且更嚴：
  1. code review 2 輪（特別大的 PR 4 輪）
  2. `/simplify`
  3. security 自審
  4. 另一個 session 的獨立 security review
  5. 手動 QA，能 E2E 就 E2E，PR 寫清楚哪些是模擬的
  6. push 前檢查全綠，開 ready PR
- 大的 UI 改版靠上面的自動化把關；給我的是「改了什麼、怎麼在 staging 試」，不是逐行 review

## rules（一定要先問／常設授權）
- 一定要先問：照預設，再加：
  - 改專案看板（GitHub Project）的欄位只有 orch 做，小弟不碰
  - 新增 DB migration 可以做，但先說明 schema
  - 讀別的 session 的紀錄、密鑰或基礎設施主機，要我明確同意
  - 分類器擋下來的事，問我，不要繞過
- 看板和關注範圍只算三種：我指定的事、assign 給我的 PR／issue、我開的 issue；bot 開的 PR 一律忽略
- 常設授權：（還在討論，定案前一件一件問）

## board（看板與通知）
- 主動回報：只講要我決定或要我看的；要我注意的事放看板，回覆裡不重複
- 決定題固定格式：問題／選 A 會怎樣／選 B 會怎樣／我建議；我回「A」就算回答
- 等你看的卡一定附結果連結（PR 或一頁整理）
- 看板放在手機看得到的網頁上，自動更新（這個 kit 還沒有，見 docs/open-questions.md）
