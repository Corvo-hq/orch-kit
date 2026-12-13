# orch 個人設定（第 3 層）

<!-- /orch-reset 寫的，也可以直接手改。六個「## 英文代號」標題要留著，orch 和 /orch-reset <代號> 靠它找段落。
     這裡只寫你跟預設、團隊規則不一樣的地方；沒寫的就照前兩層。不要放密鑰。 -->
updated: <YYYY-MM-DD>

## me（你是誰、怎麼回）
- 稱呼：<名字>
- 回覆語言：<繁體中文｜English｜…>
- 風格：<短、白話、先講結論｜詳細｜…>

## agents（小弟）
| 名字 | 種類 | 啟動指令 | 型號 | 用來做 | 用量規則 |
| --- | --- | --- | --- | --- | --- |
| <claude> | claude | <claude --permission-mode auto> | <預設> | <開發、review> | <5 小時用量到 80% 就停手回報> |

- 派工順序：<開發先給誰、review 先給誰；額度用完換下一個>

## repo（repo 規則）
- branch：<feat/<issue>-<短名>｜照 repo 規則>
- PR title：<照 repo 規則｜Conventional Commits>
- PR body 語言：<繁體中文｜English>
- 誰 merge：<我說 merge，orch 才 merge｜我自己 merge>
- CI：<要全綠才能 merge>
- push 前要跑：<照 repo 的 AGENTS.md｜指令>

## review（審查流程）
- 等級：<只開發｜開發＋review｜開發＋review＋security>

## rules（一定要先問／常設授權）
- 一定要先問：<照預設｜再加：…>
- 常設授權：（無）

## board（看板與通知）
- 主動回報：<只講要我決定或要我看的｜每換一個階段都講>
