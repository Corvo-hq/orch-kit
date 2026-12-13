# orch

[English](../../README.md) | **繁體中文**

![orch：派工給一群 AI 小弟，你只管做決定](../../assets/banner/banner-light.png)

orch 讓一個 Claude Code 當指揮，把 GitHub 的 issue、PR 和要查資料的雜事，分給好幾個 agent 同時做。我們叫這些
agent「小弟」。每個小弟在終端多工器（[herdr](https://herdr.dev)）裡有自己的視窗、自己的 git worktree 和 branch，
做到哪會自己回報，看板跟著即時更新。orch 本身只負責派工、做決定、跟你講話；讀程式、跑長指令、動 repo 的事都交給
小弟。你只要回答問題、看 PR、決定要不要 merge。

用 `corvo-setup` 勾自己要的功能，沒勾的不會裝。

## 為什麼用

同時開三、四個 Claude 視窗，很快就記不得哪個做到哪、哪個卡住在等你、哪個其實早就停了。orch 幫你記：

- 每件事一張卡（K1、K2…），小弟換階段，卡片自己跟著動。
- orch 平常在背景等，只有小弟做完、開 PR、卡住或停了沒說話時才醒來處理。
- 要你決定的事寫成「選 A 會怎樣／選 B 會怎樣／我建議」，你回一個字母就好。
- 它照規則不會自己 merge、部署或對外發訊息，這些都先問你。規則和 hook 實際擋得到多少，看下面的[安全邊界](#安全邊界)。

## 需要什麼

目前只在 macOS 上試過。

- [Claude Code](https://claude.com/claude-code)
- [herdr](https://herdr.dev)（必要）：每個小弟開在自己的 herdr 視窗。`brew install herdr`
- `gh`（先 `gh auth login`）、`git`、`python3` 3.11 以上（規則載入用到 `tomllib`）、`jq`、`zsh`
- **你要用 orch 的 repo 都要開 branch protection**：main 要求 PR、要求 review，不准直推。小弟用的是你的 `gh`
  登入；沒有 branch protection 的話，一個被 prompt injection 帶歪、又繞過 hook 的小弟就能自己合併。
- 選配：`codex`、`cursor-agent`、`agy` 也可以當小弟（勾 `other-agents`）。

缺什麼不用自己對照，安裝最後會跑 `doctor.sh`，用白話告訴你少了哪個、怎麼裝。

## 安裝

```sh
git clone <這個 repo 的網址> orch
cd orch && ./corvo-setup
```

`corvo-setup` 列出所有功能讓你勾，把選的複製到 `~/.orch/install`，再把四個 skill（`orch`、`orch-reset`、
`corvo-setup`、`corvo-update`）用連結放進 `${CLAUDE_CONFIG_DIR:-~/.claude}/skills/`。你選了什麼記在
`~/.orch/setup.json`。

- 不想互動：`./corvo-setup --features watch,hooks,review`，全裝用 `--all`；`--list` 看目前裝了哪些。
- 想改選擇就再跑一次，沒勾的會被拿掉。
- `skills/` 裡已經有不是這個 kit 放的同名檔案或資料夾，它不會蓋掉，會停下來告訴你。
- hook 接到每個跑過它的帳號的 `settings.json`。只加或拿掉 kit 自己的 hook，別人的不動；改之前先在同一個資料夾
  備份一份（`settings.json.bak-orch-<時間>`）。
- `~/.orch/accounts.json` 還不存在的話，會用目前這個帳號寫一份。
- 另外會寫好 `~/.orch/bin/corvo-setup` 和 `~/.orch/bin/corvo-update`。

裝好後打開 herdr，在裡面開 Claude Code，打 `/orch-reset`。

`./install.sh` 等於 `./corvo-setup`，`./install.sh --update` 等於 `./corvo-update`。不要了就跑
`./install.sh --uninstall`：拿掉 skill 連結、kit 的 hook、`~/.orch/install`、`~/.orch/bin/corvo-*` 和
`setup.json`；你在 `~/.orch` 的個人設定（像 `config.md`）會留著。

### 有好幾個 Claude 帳號

每個帳號帶著 `CLAUDE_CONFIG_DIR` 各跑一次 `corvo-setup`，並把帳號列在 `~/.orch/accounts.json`，順序就是派工順序：

```json
{"claude": [{"name": "claude", "config_dir": "~/.claude"},
            {"name": "claude-work", "config_dir": "~/.claude-work"}],
 "review_account": "claude-work"}
```

## 功能

| 功能 | 預設 | 做什麼 | 裝了之後還要你做的事 |
| --- | --- | --- | --- |
| `core` | 必裝 | 看板、回報、開小弟、規則分層、`/orch-reset` | 無 |
| `watch` | 勾 | 背景同步事件、PR、小弟狀態，有事才叫醒 orch。不裝就用 `bp wait` | 無，hook 自動接好 |
| `hooks` | 勾 | 開工和壓縮後帶回規則和看板，下指令前提示相關規則，擋 `sleep`、`pkill` | 無，hook 自動接好 |
| `herdr-watch` | 勾 | 小弟一卡住或離開，herdr 就直接推給 orch。不裝就每 60 秒輪詢一次 | 裝 herdr |
| `review` | 勾 | `run-review.sh` 開獨立的程式與安全審查、審查輪數上限、merge 前的 PR 關卡 | `gh auth login` |
| `self-compact` | 勾 | context 快滿時，orch 挑安靜的時候自己壓縮 | 同意一次：`self-compact.sh --approve` |
| `cleanup` | 勾 | 卡片 Done 後清掉已合併、乾淨的 worktree 和本機分支；不確定的不動 | 無 |
| `usage` | 不勾 | 讀各帳號用量顯示在看板，超過上限 `launch.sh` 就不派。會讀本機的登入憑證去問用量，但不會印出來 | 在 `accounts.json` 列好帳號 |
| `notify` | 不勾 | 你不在、又有事只能等你時，發一張 Discord 卡片 | 把 webhook 存成檔案 |
| `other-agents` | 不勾 | codex、cursor、agy 也能當小弟，並接上 pane-guard。cursor 和 agy 會用跳過權限確認的模式跑 | 把 codex 的 notify 接好（見 `skills/orch/scripts/hooks/README.md`） |
| `live` | 不勾 | 手機上看的即時看板：筆電上的小服務，透過 Cloudflare Tunnel 和 claude.ai connector 讀 | 照 [live/README.md](../../live/README.md) 做 |

每個功能裝哪些檔案，列在 `features.json`。pi 目前停用，`launch.sh` 會拒絕。

## 更新

`git pull` 不會動到已經裝好的東西。要更新就在 Claude Code 裡打 `/corvo-update`，或跑 `~/.orch/bin/corvo-update`
（在 clone 裡就是 `./corvo-update`）。

它會先在 clone 裡跑 `git pull --ff-only`（加 `--no-pull` 跳過），再拿檔案內容跟已安裝的比，列出新增的功能、有變更的、
裝了但尚未啟動的，和當初沒勾的。你選了才會套用：`--list` 只看不動，`--apply a,b` 指定，`--all` 全套。

- 「有變更」看的是檔案雜湊，不用誰記得改版本號。
- `core` 有變更時，套用任何功能都會一併更新 `core`，因為其他腳本都依賴它。
- 你手改過的已安裝檔案，換掉前會先複製一份到 `~/.orch/archive/local-edits-<時間>/`。
- 「尚未啟動」是真的去檢查：例如 hook 被拿掉了就會出現在這裡，選它就接回去。要登入或填密鑰的步驟只會告訴你怎麼做，
  kit 不會替你動。

## 設定

個人的東西都在 `${ORCH_HOME:-~/.orch}`，不在 repo 裡。這些檔案不放密鑰。

| 檔案 | 誰寫 | 放什麼 |
| --- | --- | --- |
| `accounts.json` | `corvo-setup` 寫預設，之後你自己改 | Claude 帳號和派工順序；選配的 `review_account`、`primary`、`forbid_dispatch`、`usage_rules`、別名、退役工具 |
| `settings.json` | 你，全部選配 | `models`（launch.sh 每種小弟的預設 `--model`）、`dispatch_models`、`brand`（通知署名、看板標題）、`credential_dirs`（開工時只列檔名、不讀內容的憑證資料夾）、`archive_dir`、`adapters` |
| `rules.toml` | 你，選配 | 個人規則層（見[規則](#規則)） |
| `config.md` | `/orch-reset`，也可以手改 | `/orch-reset` 問到的答案：你是誰、你的小弟、repo 規則、審查多嚴、哪些事要先問、怎麼跟你報告 |
| `setup.json` | `corvo-setup`、`corvo-update` | 裝了哪些功能、從哪個 clone 裝的 |

每個鍵的意思寫在 `skills/orch/scripts/orch_home.py` 開頭。直接從 clone 跑、沒有 `setup.json` 時，所有功能都算有裝，
所以測試和開發的人看得到整套 kit。

團隊的值放在 `${ORCH_TEAM:-<kit>/team}/settings.json`：

| 設定 | 預設 | 意思 |
| --- | --- | --- |
| `prod_operators` | 空 | 誰可以親手做 prod。空的就每次都問 |
| `internal_paths` | 空 | 內部服務的路徑（例如 `apps/internal/`）。改動全在這底下的 PR 只審 1 輪程式、1 輪安全；其他都當客戶看得到，各最多 2 輪 |
| `auto_merge_internal` | false | 上面那種 PR 過了審查，可不可以不等 lgtm 就 merge |
| `review.rounds` | | 改上面兩個輪數上限 |
| `orphan_patterns` | | `[[name, regex], ...]`：團隊自己會留下的測試行程，加進 `bp tick` 回報的唯讀殘留清單 |

環境變數：

- `ORCH_HOME`：個人檔案和安裝的位置（預設 `~/.orch`）。
- `ORCH_TEAM`：放 `settings.json` 和 `rules.toml` 的團隊資料夾（預設是 kit 裡的 `team/`）。指到別的資料夾，
  不用 fork 就能換成另一個團隊的設定。
- `ORCH_TEAM_RULES`：`config.sh show` 印的團隊 `rules.md`（預設是 kit 裡的 `team/rules.md`）。
- `CLAUDE_CONFIG_DIR`：`corvo-setup`、`corvo-update` 要接哪個 Claude 帳號。

## 規則

orch 看三層規則，從低到高。後面的層蓋前面的層，但有兩種蓋不掉：

| 層 | 文字版（`config.sh show`） | 條目版（`orch rules resolve`） | 誰寫 |
| --- | --- | --- | --- |
| 1 預設 | `skills/orch/defaults.md` | `skills/orch/policy/defaults.toml` | 這個 kit，大家都一樣 |
| 2 團隊 | `team/rules.md` | `${ORCH_TEAM:-<kit>/team}/rules.toml` | 團隊，用 PR 改 |
| 3 個人 | `~/.orch/config.md` | `${ORCH_HOME:-~/.orch}/rules.toml` | 你自己 |

- **`lock = "floor"`**：安全底線（不 commit 密鑰、不自己 merge 或部署、對外動作先問…）。只有預設層能寫，團隊和個人
  層都改不掉、刪不掉。底線文字的指紋存在 `skills/orch/policy/floor.json`。團隊層的 `[[standing_auth]]` 可以放寬標了
  `relax = "standing-auth"` 的底線，印出來一定帶 ⚠；標 `relax = "never"` 的放寬不了。
- **`lock = "required"`**：團隊的必守條目，個人設定蓋不掉。真的衝突時 orch 照團隊規則做，並告訴你哪條個人設定沒生效。

規則正在從 Markdown 搬成有結構的 TOML 條目。目前新指令是唯讀的，只負責合併、印出、對帳；`config.sh show` 和看板的
`bp rule ls` 照舊。

```sh
./orch rules resolve                 # 每條合併後的規則、來自哪層，最後兩行對帳
./orch rules resolve --check         # 同上，有問題就以非 0 結束
./orch rules resolve --board-rules   # 照看板 `bp rule ls` 的格式印
```

`--check` 會在這些情況失敗：底線少了或文字被改、有人覆寫底線、id 重複或找不到、`standing_auth` 被拒、`enforced`
對到的測試檔不在。格式和合併順序寫在 [docs/rules.md](../rules.md)。

orch 自己不改團隊規則。你一直糾正它同一件跟流程有關的事時，它會問要不要幫你寫成提案，放在 `~/.orch/proposals/`；
PR 由你開，團隊的維護者 merge。想知道個人設定可以細到什麼程度，看 [examples/senior-config.md](../../examples/senior-config.md)；
團隊規則範本在 [examples/team-rules.md](../../examples/team-rules.md)。

## 安全邊界

**hook 是盡力而為，不是真正的邊界。** 小弟和 orch 用同一個 Unix 使用者跑，用的是同一份 `gh` 登入，能讀寫同樣的檔案。

- `pane-guard` 會擋小弟對別人的 pane 打字或關掉、跑 `bp lgtm`、`decide`、`rule`、跑 `gh pr merge` 或透過
  `gh api` merge，也看得穿 `env -u ORCH_AGENT`、`bash -c`、`H=herdr; $H …` 這類常見寫法。
- 它擋不住先寫成腳本再執行、自己連 GitHub 或 herdr socket、直接改看板檔案。cursor 和 agy 小弟還會跳過權限確認。
- 所以看板上的 lgtm、決定、規則和審查報告都只是本機紀錄。`bp merge-check` 只查證據，通過不代表可以 merge；
  授權以你本人在對話裡明說為準。
- 真正擋得住合併的是機器外的 GitHub branch protection，所以它是使用前提。

## 平常怎麼用

第一次打 `/orch-reset` 大概三分鐘、十題左右。它先檢查電腦上的工具，再分六塊問你（`me`、`agents`、`repo`、
`review`、`rules`、`board`），團隊已經定好的就跳過不問；答案寫到 `~/.orch/config.md`，最後唸一份摘要給你確認，
每條標出來自哪一層。之後只想改其中一塊，就打 `/orch-reset agents`、`/orch-reset rules` 這樣。

平常用起來大概像這樣：

```
你：你是 orch，幫我派 #12 和 #15，#15 比較急。
orch：開了兩張卡。K1（#12 修登入逾時）給 dev-12，K2（#15 匯出少欄位）給 dev-15，各自一個 worktree。
      …（你去忙別的）
orch：K2 的 PR #48 開好了，CI 是綠的，等你看。
      K1 有一題要你決定。H1 重試次數要改嗎？
        選 A：改成 3 次，比較少失敗，但慢一點
        選 B：維持 1 次
        我建議 A
你：A。#48 merge。
orch：已經回覆 dev-12。#48 merge 了，K2 完成。
```

想看全部進度就說「看板」，orch 會給你一份文字版的看板。更多情境在 [docs/use-cases.md](../use-cases.md)。

## 檔案配置

| 路徑 | 內容 |
| --- | --- |
| `skills/orch/SKILL.md`、`defaults.md` | orch skill 本體，和文字版的預設規則層 |
| `skills/orch/scripts/` | 各種腳本：`bp`／`board.py`（看板 CLI）、`report.sh`（小弟回報）、`launch.sh`（開小弟）、`config.sh`、`doctor.sh`、`rules.py`、各種關卡、`hooks/` |
| `skills/orch/core/board/` | `board.py` 的程式，照編號拆成幾段；`board.py` 只是照順序跑它們的薄殼 |
| `skills/orch/core/policy/` | `orch rules resolve` 背後的規則載入器 |
| `skills/orch/ports/`、`skills/orch/adapters/` | 五個 port（terminal、forge、agent、notifier、usage）。terminal、forge、agent 有 adapter（`herdr`、`github`、`claude`／`codex`／`cursor`／`agy`，各自還有一個測試用的 `fake`）；notifier 和 usage 目前只有介面。core 只透過它們碰 herdr、gh 和各家 agent CLI，由 `tests/test_core_lint.py` 檢查。adapter 用 `settings.json` 的 `adapters` 選。細節見 [skills/orch/ports/README.md](../../skills/orch/ports/README.md) |
| `skills/orch/policy/` | 資料化的規則：`defaults.toml` 和底線指紋 `floor.json` |
| `skills/orch/templates/` | 小弟的任務單、spec 範本、個人設定範本、看板頁面 |
| `skills/orch/tests/` | orch 自己的測試，用中性的 fixture |
| `skills/orch-reset/`、`skills/corvo-setup/`、`skills/corvo-update/` | `/orch-reset`、`/corvo-setup`、`/corvo-update` |
| `setup/corvo_kit.py`、`features.json` | `corvo-setup`、`corvo-update`、`install.sh` 背後的安裝程式，和它照著複製的功能清單 |
| `orch` | 在 clone 裡用的指令入口：`./orch rules resolve [--check] [--board-rules]` |
| `team/` | 團隊層：`rules.md`、`settings.json`、`standing-rules.json`（新看板一開始帶的常駐規則） |
| `integrations/<pack>/` | 私有的設定包（見下面） |
| `live/` | live 看板的服務、頁面、launchd 範本 |
| `examples/` | 重度使用者的個人設定、團隊規則範本 |
| `docs/` | [使用情境](../use-cases.md)、[規則分層](../rules.md)、[open questions](../open-questions.md) |
| `tools/` | 維護者工具：`board-split.py`（把 `board.py` 拼回單一檔案，並確認拆檔沒改到任何一個 byte） |
| `assets/banner/` | 上面那張圖的原始檔（HTML；它內嵌的字型子集由 `fonts/subset.sh` 重建），`npm run render` 重畫 |

### 設定包

團隊或個人可以把自己的設定放在 `integrations/<pack>/` 的私有設定包裡：要放進 `~/.orch` 的檔案（`accounts.json`、
`settings.json`、`rules.toml`）、給 `ORCH_TEAM` 指的團隊資料夾，以及只有在那套設定下才成立的檢查，由設定包自己的
`tests/run.sh` 跑。`skills/orch/` 底下的程式不會 import 或讀設定包，設定包只透過 `~/.orch` 和 `ORCH_TEAM` 進來。
設定包不公開，`tests/deid.sh` 也不掃。

## 測試

全部離線：不碰真的 herdr、Claude CLI 或 GitHub，測試腳本都在暫存的 HOME 或 `ORCH_HOME` 裡跑。CI
（`.github/workflows/test.yml`，Ubuntu）跑這些：

```sh
python3 -m unittest discover -s tests -p 'test_*.py'   # kit 層的單元測試：orch_home、rules resolve、ports contract、core lint、guard 語料
bash tests/smoke.sh                                   # setup、update、回報 → 看板 → wait、turn hook、在假 herdr 上跑 launch.sh
bash tests/deid.sh [名單檔]                            # 去識別掃描：只印檔名:行號和種類，不印比對到的字
bash skills/orch/tests/run.sh                         # orch 自己的測試，用中性 fixture
bash integrations/<pack>/tests/run.sh                 # 每個私有設定包用自己的設定跑的檢查
```

`tests/deid.sh` 可以另外給一份要找的字（只有你知道的名字）。這份名單檔要放在 repo 外面。

## 還沒驗過的

kit 還沒在真的 herdr、真的 Claude Code、真的 Cloudflare 上跑過，測試用的都是假的 herdr 和暫存目錄。Linux 也沒測過。
每一條還沒定的事都在 [docs/open-questions.md](../open-questions.md)。

## 授權

[Apache License 2.0](../../LICENSE)。
