# 接手既有 PR（補充 BRIEF.md）

這是已開 PR 的實作者任務，不是獨立 reviewer。讀 BRIEF.md 的範圍、授權、回報與收尾方式；獨立審查由 orch 派。

1. 讀 PR `<N>` 的本文、diff、review 留言與 issue，在自己的 worktree 核對 branch、head 和遠端。存在未推改動或不同版本時先釐清，不覆蓋。
2. 先處理本次 scope 的發現與自審／簡化。送審期間不反覆同步 main；等 orch 說可以合併時才 rebase 最新 main，疊 PR 的 base 依合併順序處理。
3. 舊留言逐項判斷，處理與未改理由放 PR 的 Review 回應；不在 GitHub 留言或 resolve thread。審查輪數與停止條件沿用審查上限，不因接手重開固定兩輪。
4. 若目前 head 與受審 head 不同，在 Review 回應依 SKILL §6 列出完整版本範圍、後續修改與驗證；純 rebase 說清衝突與行為是否改變。缺少受審版本或審查未通過交 orch 處理，不補造證據。
5. 做本次改動／rebase 的 QA 與 pre-push，僅對自己的 PR branch 用 force-with-lease。更新本文保留 template 與 Resolve #issue，自審完成才轉 ready，再用 report.sh 回報成果、未完範圍與下一步。

PR 以完整 scope 切，不設行數上限；混入另一個 scope 才提出拆法。CI、merge、部署與效果分開回報，別把這輪結束當成總卡完成。
