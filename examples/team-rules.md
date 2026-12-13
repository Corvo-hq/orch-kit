# 第 2 層：團隊規則範本

<!-- 範本：照著改成你們團隊的樣子，再用 PR 換掉 team/rules.md 的內容。
     標 [必守] 的條目個人設定蓋不掉；沒標的是團隊建議，個人可以蓋。
     每條盡量一行、寫「做什麼」，不寫長篇理由（理由放在 PR 說明裡，git log 查得到）。 -->

維護者：<GitHub 帳號，可以多個；他們 review 並 merge 這個檔的 PR>
最後一次大改：<YYYY-MM-DD，原因一句話>

## me（你是誰、怎麼回）
- 回覆語言預設繁體中文；程式碼、commit、PR title 用英文

## agents（小弟）
- 研究類的小弟只做唯讀查詢，不開 PR
- [必守] 小弟不用團隊共用的機器帳號或 token，一律用自己的帳號

## repo（repo 規則）
- branch：`<type>/<issue>-<短名>`
- [必守] PR title 用 Conventional Commits：`<type>(<scope>): <desc>`
- PR body 用繁體中文，照 repo 的 PR template
- [必守] CI 全綠才能 merge
- push 前跑 repo AGENTS.md 寫的檢查指令

## review（審查流程）
- [必守] 至少「開發＋review」：每張 PR 至少一輪別的 reviewer 審過
- 動到登入、權限、付款、外部 API 的 PR 用「開發＋review＋security」

## rules（一定要先問的事）
- [必守] 碰 staging 的資料先問（prod 本來就在安全底線裡）
- 改 CI 設定檔先問

## board（看板與通知）
（團隊不規定，照各人設定）
