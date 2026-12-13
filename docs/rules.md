# 規則怎麼分層

orch 做事時看三層規則，從低到高：

| 層 | 檔案 | 誰寫 | 放什麼 |
| --- | --- | --- | --- |
| 1 預設 | `skills/orch/defaults.md` | 這個 kit | 大家都需要的最基本規則，含「安全底線」 |
| 2 團隊 | `team/rules.md` | 團隊，透過 PR | 團隊共同的做法：PR 格式、review 多嚴、哪些事要先問 |
| 3 個人 | `~/.orch/config.md` | 你自己（`/orch-reset` 寫，也可以手改） | 你的帳號、小弟、語言、風格，以及你跟前兩層不一樣的地方 |

三層用同樣的六個段落：`me`、`agents`、`repo`、`review`、`rules`、`board`。`scripts/config.sh show` 會照順序印出三層，orch 每次開工先讀它。

## 衝突時誰贏

- **後面的層蓋前面的層**：個人蓋團隊，團隊蓋預設。
- 例外 1，**安全底線**（預設 `## rules` 那一段）：團隊和個人設定都蓋不掉、刪不掉。要放寬只有兩種方法：你在對話裡對某一次動作明說（只算那一次），或團隊規則寫常設授權（`standing_auth`，要寫清楚放寬哪一條、範圍多大），生效時印「⚠ 放寬了安全底線：…」。個人設定只能把團隊的常設授權拿掉，不能自己加。標了不能放寬的底線（例如密鑰）連常設授權也不行。
- 例外 2，**團隊標 [必守] 的條目**：個人設定蓋不掉。真的衝突時 orch 照團隊規則做，並告訴你哪條個人設定沒生效。

看得出來的方式：`/orch-reset` 最後的摘要，每條規則後面標〔預設〕〔團隊〕〔個人〕，另外列出：

- 「你的設定蓋過了團隊規則：…」
- 「團隊必守，你的設定不會生效：…」
- 「⚠ 放寬了安全底線：…」

平常 orch 講到某條規則時也會標來源。

## 團隊規則怎麼維護

### ① 放哪
放在這個 repo 的 `team/rules.md`。大家本來就要 clone 這個 repo 來安裝，所以團隊規則跟著一起到，不用多一個 repo；版本、誰改了什麼、為什麼改，git log 和 PR 都查得到。

別的團隊也想用這個 kit，可以 fork 一份改自己的 `team/rules.md`；或把團隊規則放在自己的 repo，用環境變數 `ORCH_TEAM_RULES=<檔案路徑>` 指過去。

### ② 誰能改、怎麼改
- 任何人都可以開 PR 改 `team/rules.md`，PR 說明寫「為什麼要這條」。
- 由團隊指定的維護者 review 後 merge（寫在檔案開頭的「維護者」）。建議在 GitHub 設 CODEOWNERS 和 branch protection，讓 `team/` 的 PR 一定要維護者核准（設法見 open questions）。
- **orch 不直接改團隊規則。** 它最多幫你寫好提案（見 ⑤），PR 要你自己開，或你明確叫它開；merge 一律是維護者的事。
- 每條盡量一行、寫「做什麼」。理由放 PR 說明，不要寫進檔案，檔案才不會越長越難讀。

### ③ 同事怎麼拿到更新
在 kit 的 clone 裡跑：

```sh
./corvo-update
```

它會 `git pull --ff-only`，列出 kit 哪裡變了，你選了才套用到 `~/.orch/install`。

orch 每次開工跑 `config.sh show` 時會在背景 fetch 一下（不等它，失敗就算了），所以上游有新版時，最晚下一次開工它會說一句「上游有新版，跑 /corvo-update」。

### ④ 跟個人設定衝突時
見上面「衝突時誰贏」：一般條目個人贏；[必守] 和安全底線團隊贏。`/orch-reset` 的摘要會把衝突一條條列出來。

### ⑤ 把個人規則升級成團隊規則
1. 你糾正 orch 時，orch 先問要不要記進你的個人設定（你說好才寫）。
2. 同一件事第二次出現，而且是跟 repo 或流程有關的（不是個人口味），或你直接說「這條大家都該這樣」，orch 會問一句要不要提給團隊。
3. 你說要，orch 把提案寫到 `~/.orch/proposals/<日期>-<主題>.md`：要加進 `team/rules.md` 的那幾行，加上一兩句理由。
4. 你自己開 PR（或叫 orch 開）。orch 不 merge，也不會自己去改 `team/rules.md`。
5. merge 之後大家 `./corvo-update` 就拿到了；你個人設定裡那條如果跟團隊版一樣，可以刪掉。

只提案，不自動改：團隊規則影響每個人，要經過人看過。

## 規則條目與 `orch rules resolve`

規則正在從 Markdown 搬成有結構的條目（TOML）。這一步只多了一個唯讀指令：`config.sh show` 和看板的 `bp rule ls` 照舊，`orch rules resolve` 只負責合併、印出、對帳。

### 三層放哪

| 層 | 檔案 |
| --- | --- |
| 預設 | `skills/orch/policy/defaults.toml`（底線文字的指紋在同一個資料夾的 `floor.json`） |
| 團隊 | `${ORCH_TEAM:-<kit>/team}/rules.toml` |
| 個人 | `${ORCH_HOME:-~/.orch}/rules.toml` |

層由檔案放在哪決定，條目裡不能寫 `layer`。團隊和個人的檔不在，就當那層是空的。

### 條目長什麼樣

```toml
[[rule]]
id       = "ask-first"            # 跨層穩定的 id；覆寫要指名 id
section  = "rules"                # me agents repo review rules board
lock     = "floor"                # floor（底線，只能寫在預設層）| required（必守）| none
relax    = "standing-auth"        # 只有底線有：never | standing-auth
enforced = ["pane-guard"]         # 由哪支 hook 或檢查執行；每個名字都對到一個測試檔
text     = "先問清單。……"

[[override]]                      # 團隊、個人層才能寫
id   = "decide-yourself"
text = "……"                       # 或 delete = true

[[standing_auth]]                 # 只有團隊層能寫：放寬一條 relax = "standing-auth" 的底線
id      = "merge-internal"
relaxes = "merge"
scope   = "internal_paths"
text    = "……"
```

合併順序是預設 → 團隊 → 個人：

- 覆寫 `none` 的條目：生效，印「蓋過了〔預設〕：…」。
- 個人層覆寫 `required`：不生效，印「團隊必守，你的設定不會生效：…」。
- 任何層覆寫或刪除底線：不生效，印「⚠ 想改底線，已忽略：…」，`--check` 失敗。
- 團隊的 `standing_auth`：生效，印「⚠ 放寬了安全底線：…」；放寬 `relax = "never"` 的底線會被拒絕，`--check` 失敗。個人層只能把常設授權拿掉（`delete = true`），改寫不生效。
- id 重複、覆寫找不到的 id、底線少了或文字和 `floor.json` 對不上、`enforced` 對到的測試檔不在：`--check` 失敗。
- 常駐規則（團隊加個人層的 `none` 條目和常設授權）超過 15 條會警告。

### 指令

```sh
./orch rules resolve            # 每條合併後的規則、來自哪層，最後兩行對帳
./orch rules resolve --check    # 同上，有問題就以非 0 結束
./orch rules resolve --board-rules   # 照看板 `bp rule ls` 的格式印：R163 [授權] …
```

### 跟舊看板編號對得起來

舊看板的每一條（例如 R163）都拆成幾段，分在預設和團隊層，條目上用 `board`、`cat`、`part` 記它在那一行的第幾段。`--board-rules` 把同一個編號的段照 `part` 順序直接接起來，不加任何分隔字，所以拆的時候每一段都是原文一字不改的一段。

預設層要通用，原文又要拼得回來，拆法是這樣：

- 通用的句子留在預設層。團隊專屬的名字、服務、金額和流程切出來放團隊層，就算它夾在句子中間，也只把那幾個字切出去（例如「不用 Turso 或直連 DB」切成預設的「不用」、團隊的「 Turso 或」、預設的「直連 DB。」），預設層讀起來是「不用直連 DB。」。
- 所以一個條目可以佔同一行的好幾段：`text` 和 `part` 都寫成清單，長度一樣。預設層的 `text` 接起來就是它通用的那一版，底線指紋算的也是這一版。
- 規則本身改了、看板還沒跟著改時，團隊條目可以加 `board_text` 寫看板上的舊字；只有 `--board-rules` 用它，`resolve` 會提醒兩邊不一樣。看板更新後就拿掉。
