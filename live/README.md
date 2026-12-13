# live 看板

手機上看的即時看板。看板資料留在筆電：`board.py` 每次 tick 把資料原子寫成一個本機 JSON 檔，筆電上一個很小的 Node 服務讀這個檔；claude.ai 的 Artifact 透過 connector 和 Cloudflare Tunnel 讀到它。沒有推送、沒有 LLM。

```
board.py ── 每次 tick 原子寫入 ──▶ ~/.local/state/orch/board.json
                                          │ 讀
Artifact ─ connector ─ Cloudflare Tunnel ─▶ Node 服務（只綁 127.0.0.1:8793）
                       POST /mcp + Bearer key
```

筆電睡著時 connector 連不上，已開的頁面保留舊畫面，超過 5 分鐘顯示紅條。

## 服務

`src/server.mjs` 只有兩條路由，其他一律 404：

| 路由 | 給誰 | 驗證 | 內容 |
| --- | --- | --- | --- |
| `POST /mcp` | connector，經 tunnel | `Authorization: Bearer <key>`，固定時間比對 | 唯讀 MCP，一個 tool：`get_board` |
| `GET /` | 這台筆電的瀏覽器 | 只給本機 | 看板頁 |

cloudflared 也是從本機連進來，所以 `/` 不能只看來源 IP：服務要求 `Host` 是本機位址，而且不能帶 Cloudflare 標頭；tunnel 設定另外只放行 `^/mcp$`。

## 啟動

corvo-setup 已經把檔案裝到這個資料夾，`launchd/` 裡的 plist 也填好了你這台電腦的路徑。下面的事要你自己做，key 不要貼進對話或寫進 repo。`<host>` 是你自己的網域底下一個新的主機名稱。

```sh
# 1. 相依
pnpm install --prod --frozen-lockfile

# 2. API key（權限不是 600 或長度不足 32 時服務會拒絕啟動）
(umask 077; mkdir -p ~/.config/orch; openssl rand -hex 32 > ~/.config/orch/board-live-api-key)

# 3. 讓看板寫檔（在你的 repo 裡跑）
mkdir -p ~/.local/state/orch
bp config board_json=$HOME/.local/state/orch/board.json

# 4. Tunnel 和 DNS
cloudflared tunnel create orch-board
cloudflared tunnel route dns orch-board <host>
ID=$(cloudflared tunnel list --name orch-board --output json | jq -r '.[0].id')
sed -e "s/TUNNEL_ID/$ID/g" -e "s/BOARD_HOSTNAME/<host>/g" launchd/orch-board.tunnel.example.yml > ~/.cloudflared/orch-board.yml
cloudflared tunnel --config ~/.cloudflared/orch-board.yml ingress validate

# 5. launchd（登入後才啟動；紀錄在 ~/Library/Logs/orch-board-*.log）
cp launchd/io.orch.board-server.plist launchd/io.orch.board-tunnel.plist ~/Library/LaunchAgents/
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/io.orch.board-server.plist
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/io.orch.board-tunnel.plist

# 驗收：401、404、200
curl -s -o /dev/null -w '%{http_code}\n' -X POST https://<host>/mcp
curl -s -o /dev/null -w '%{http_code}\n' https://<host>/
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8793/
```

Cloudflare 那邊確認兩件事：`<host>` 不被任何 Access app 涵蓋；WAF 和 Bot Fight Mode 放行 Anthropic 的 IP（清單見 `platform.claude.com/docs/en/api/ip-addresses`）。

接著在 claude.ai 網頁版到 Customize → Connectors → Add custom connector：

- 名稱：`Orch Board`，一字不差，頁面靠這個名字找 connector
- URL：`https://<host>/mcp`
- 認證：No sign-in
- Advanced settings → Request headers：名稱 `Authorization`，值 `Bearer <key>`。`Bearer ` 要自己打

Team 或 Enterprise 方案要由 Owner 加入，header 是整個組織共用，所以組織裡連上這個 connector 的成員都讀得到你的看板。介意的話不要開這個功能。

最後把 `artifact/board.html` 發布成 Artifact，capabilities：

```json
{"mcp": {"servers": [{"server": "Orch Board", "tools": ["get_board"]}]}}
```

沒有要在手機上看，只要筆電瀏覽器的話：做到第 3 步，再只載入 `io.orch.board-server`，開 `http://127.0.0.1:8793/`。corvo-update 會繼續把這個功能列成尚未啟動，不影響使用。

## 停掉

```sh
launchctl bootout gui/$(id -u)/io.orch.board-tunnel
launchctl bootout gui/$(id -u)/io.orch.board-server
rm ~/Library/LaunchAgents/io.orch.board-*.plist
bp config board_json=
```

## 改頁面

`src/page.html` 和 `artifact/board.html` 的資料結構跟 `skills/orch/templates/kanban.html` 相同。`artifact/board.html` 由 `pnpm build:artifact` 產生，有測試檢查兩者同步。
