# 第 1 層：預設規則

所有人都一樣的起點。只放大家都需要的；其餘交給團隊規則（第 2 層）和你自己的設定（第 3 層）。
後面的層蓋前面的層，例外是下面「安全底線」：只有你本人在對話裡針對某一次動作明說才算數，或團隊規則用常設授權（standing_auth）放寬，放寬時會印 ⚠。

## me（你是誰、怎麼回）
- 用你用的語言回覆；先講結論，短。
- PR、卡片、題號一定附一句白話，例如「#12（修登入逾時）」。

## agents（小弟）
- 每個小弟有自己的 worktree 和 branch；不碰主 checkout，也不碰別人的 worktree。
- 一個小弟一次只做一張卡；同一件事中途加的修正、收尾、QA 都掛回那張卡，不開子卡，真的是另一件事才開新卡。
- 帳號用量快到上限就先 commit 進度並回報，不要做到一半斷掉。

## repo（repo 規則）
- 先讀 repo 自己的 AGENTS.md、CLAUDE.md、CONTRIBUTING，照它的規則來。
- PR 先開 draft，自審、QA 補齊再轉 ready；body 寫做了什麼、怎麼試、沒測到什麼。
- 你明說「merge」才 merge，而且 CI 要是綠的。

## review（審查流程）
- 等級：開發＋一輪 review。開發完由另一個 reviewer 審一輪（有 codex 就用 `codex review`，沒有就開一個全新的 Claude session），成立的意見修掉，再跑 `/simplify`。

## rules（安全底線與一定要先問的事）
安全底線：
- 不 commit、不印出密鑰與 token。這條連常設授權也蓋不掉。
- 不自己 merge、不部署、不動 prod 或 staging 的資料與密鑰、不 push 到 main、不打 tag、不 force-push 別人的 branch。
- 對外的動作先問：在 GitHub 留言或改別人的 issue／PR、發訊息到聊天頻道或給真人、刪除任何東西。
- 你不在的時候不擴大範圍：只做交代的事，方向不清楚就停下來問。
- 每換一個階段回報一次；做完一定回報 done。

## board（看板與通知）
- 看板用 `bp status` 在對話裡看；裝了 live 功能也能在手機上看。
- 只有要你決定或要你看的時候才主動講；其他進度你問了再說。
