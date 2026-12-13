# ports 和 adapters

core（看板、派工、回報、關卡）不直接跑 herdr、gh 或各家 agent CLI。它只認 `ports/` 裡的介面，實作放在 `adapters/`，用一張固定的表載入。依賴只往內：adapters 依賴 ports 和 core，core 只透過 `adapters.load(...)` 拿到 adapter。`tests/test_core_lint.py` 會擋下 core 裡任何直接呼叫這些工具的程式。

## 五個 port

| port | 做什麼 | 現在的實作 | 介面在哪 |
| --- | --- | --- | --- |
| TerminalPort | 小弟跑在哪：pane、畫面、workspace | `herdr`、`fake` | `ports/__init__.py`；zsh 端見下面 |
| ForgePort | PR 在哪：PR 狀態、列表、repo、登入者，以及小弟不能 merge 的擋法 | `github`、`fake` | `ports/__init__.py` |
| AgentPort | 小弟用哪個 CLI：啟動指令、hook 怎麼接、畫面怎麼看、對話框怎麼按 | `claude`、`codex`、`cursor`、`agy`、`fake`（zsh） | `ports/__init__.py`；zsh 端見下面 |
| NotifierPort | 只有 user 能決定的事怎麼通知 | 只有介面 | `ports/__init__.py` |
| UsagePort | 各帳號用量 | 只有介面 | `ports/__init__.py` |

### Python 端怎麼呼叫

```python
import adapters
TERMINAL = adapters.load("terminal", run=lambda *a, **kw: sh(*a, **kw))
r = TERMINAL.list_agents(timeout=20)
```

每個方法只組出一個指令，交給呼叫的人給的 `run` 去跑，回傳 `run` 的結果，原封不動。所以呼叫的人照舊讀結果（`board.py` 的 `sh()` 回 `CompletedProcess`，`pr_gate.py` 的 `gh()` 回 JSON），測試照舊 patch 自己的 `sh`、`gh`，看到的 argv 和搬之前一字不差。

| port | 方法 | 對應的 herdr／gh 指令 |
| --- | --- | --- |
| TerminalPort | `list_agents()` | `herdr agent list` |
| | `read(pane, source=None)` | `herdr agent read <pane> [--source visible]` |
| | `list_workspaces()` | `herdr workspace list` |
| | `close_workspace(ws)` | `herdr workspace close <ws>`（不加 `--group`） |
| | `close_pane(pane)` | `herdr pane close <pane>`（同 workspace 的其他 pane 不動） |
| ForgePort | `pr_view(n, repo, fields)` | `gh pr view <n> --repo <repo> --json <fields>` |
| | `pr_list(repo, state, limit, fields)` | `gh pr list --repo <repo> --state <state> --limit <limit> --json <fields>` |
| | `repo_view(fields, jq=None)` | `gh repo view --json <fields> [-q <jq>]` |
| | `whoami()` | `gh api user -q .login` |
| | `merge_deny_rules()` | 回傳 pane-guard 的 `check_gh`（從 `scripts/hooks/pane-guard.py` 載入，不是複製） |
| AgentPort | `kinds`、`script(kind)`、`capabilities(kind)` | 列出 zsh 的 agent adapter，讀出它宣告的變數 |

### zsh 端（launch.sh、launch-deliver.zsh）

`adapters/load.zsh` 是同一張固定表的 zsh 版：`adapter_load terminal`、`adapter_load agent <kind>`。

TerminalPort：`adapters/terminal/herdr.zsh` 定義下面這些函式。每個 `term_<op>` 只把完整指令放進陣列 `term_argv`，所以 launch.sh 的 `run` 在 `--dry-run` 印出來的字和搬之前一樣；`term <op> …` 是馬上執行。

| 函式 | 參數 | 指令 |
| --- | --- | --- |
| `term_agent_list` | — | `herdr agent list` |
| `term_workspace_list` | — | `herdr workspace list` |
| `term_worktree_open` | repo path label | `herdr worktree open --cwd … --path … --label … --no-focus` |
| `term_worktree_create` | repo branch base path label | `herdr worktree create --cwd … --branch … --base … --path … --label … --no-focus` |
| `term_tab_create` | workspace cwd label | `herdr tab create --workspace … --cwd … --label …` |
| `term_pane_run` | pane command | `herdr pane run <pane> "<command>"` |
| `term_send_keys` | pane key | `herdr pane send-keys <pane> <key>` |
| `term_agent_keys` | pane key | `herdr agent send-keys <pane> <key>` |
| `term_rename` | pane name | `herdr agent rename <pane> <name>` |
| `term_read` | pane lines | `herdr pane read <pane> --source visible --lines <lines>` |
| `term_prompt` | pane text timeout-ms | `herdr agent prompt <pane> "<text>" --wait --until working --until blocked --timeout <ms>` |

AgentPort：`adapters/agent/<kind>.zsh` 每個都設定這些變數，並定義 `agent_cli`（設定 `cli`，也就是打進 pane 的那一行）：

| 變數 | 意思 |
| --- | --- |
| `agent_has_guard` | pane-guard 有接到這個 CLI 才是 `1`。不是 `1` 的 adapter，launch.sh 一律拒絕派工，設定放寬不了 |
| `agent_hooks` | hook 怎麼接：`settings`（`hooks/settings-for.sh` 產生 `--settings`）或 `guard-for`（`hooks/guard-for.py`） |
| `agent_bin` | 預設的指令名（Claude 是空的：帳號由 launch.sh 依 `accounts.json` 和用量挑） |
| `agent_ready_re`、`agent_busy_re`、`agent_busy_zh` | CLI 準備好、正在工作時畫面上的字 |
| `agent_trust_re`、`agent_trust_keys` | 信任資料夾的對話框，以及回答「是」要按的鍵 |
| `agent_update_re`、`agent_hooks_review_re` | 要用 escape 略過的自我更新提示、hook 信任提示（空的＝沒有） |

pi 照舊在載入任何 adapter 之前就被拒絕。

## 怎麼選 adapter

寫在個人的 `settings.json`（`${ORCH_HOME:-~/.orch}/settings.json`）：

```json
{"adapters": {"terminal": "herdr", "forge": "github", "agent": "claude-codex-cursor-agy"}}
```

沒寫就是上面這些預設值。只能選固定清單裡的名字（`adapters/__init__.py` 的 `REGISTRY`、`adapters/load.zsh`），不會掃描目錄、不會從別的路徑載入。名字打錯會直接停下來說清單裡有哪些，不會默默退回預設。`fake` 只給測試用：`terminal: fake` 讓 launch.sh 整個派工流程跑在 `adapters/terminal/fake_terminal.py` 上（狀態和每次呼叫的紀錄放在 `$ORCH_FAKE_TERMINAL`），`forge: fake` 從 `$ORCH_FAKE_FORGE` 的 JSON fixture 回答。

## 怎麼加一個 adapter

門檻照 coding standards：現在就有兩個實作，或測試需要換掉它，才開 port、才加 adapter。

1. 在 `adapters/<kind>/` 寫實作：Python 的 `Adapter(run)` 類別，方法和 `ports/__init__.py` 一樣，每個方法組出指令交給 `self.run`；terminal 和 agent 還要 zsh 那一半（`term_*` 函式、`agent_*` 變數和 `agent_cli`）。
2. 一定要有 fake：沒有外部工具也能跑。現有的 fake 是「同一組指令，換成一支照 fixture 回答的小程式」，所以 fake 也走呼叫的人自己的 runner。
3. 把名字加進固定清單：`adapters/__init__.py` 的 `REGISTRY`，zsh 有的話也加進 `adapters/load.zsh`；檔案加進 `features.json`（安裝程式只照它複製）。
4. 讓 `tests/test_ports_contract.py` 跑新的 adapter：同一組 contract 測試跑真的（用記錄用的 runner 比對 argv）和 fake。
5. 硬條件，不能用設定放寬：
   - forge adapter 一定要有 `merge_deny_rules()`，沒有的話 `adapters.load` 拒絕載入；它的「一定要擋／一定要放行」就是 `tests/test_guard_corpus.py` 的案例，contract 測試會讓整份案例走過它。
   - agent adapter 的 `agent_has_guard` 不是 `1`，launch.sh 就不派。

## 這一步還沒搬的

這一步只搬不改，下面這些維持原樣，理由寫在旁邊：

| 在哪 | 為什麼還沒搬 |
| --- | --- |
| `notify-user.sh`（Discord） | 寄送前的節流、密鑰過濾、鎖和「最後才讀 webhook」交錯在同一支 zsh 裡；拆出去會改到順序，而這個順序本身是安全條件。看板呼叫它的地方（`run_notify_jobs`）不在這一步能動的範圍。NotifierPort 先只有介面 |
| `usage.sh` | 每個工具各自的用量端點和憑證讀法，沒有測試需要換掉它；UsagePort 先只有介面 |
| 看板的 `import herdr_watch` | herdr 的事件推播只有 herdr 有；`herdr_watch.py` 已經搬到 `adapters/terminal/`，`scripts/herdr_watch.py` 留成同一個 module 的別名，看板和 `watch.sh` 不用改 |
| `doctor.sh`、`run-review.sh`、`self-compact.sh`、`ctx.sh`、`watch.sh` | 不在 core lint 的範圍：檢查安裝、跑審查、orch 自己的 pane，都直接用 herdr／gh／codex |
| `hooks/pane-guard.py` | 它就是認 herdr、gh 指令的擋法本身；ForgePort 的 `merge_deny_rules()` 直接交出它的 `check_gh`，不複製邏輯 |
