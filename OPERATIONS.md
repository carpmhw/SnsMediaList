# SNS Media List 操作指南

在儲存庫根目錄以 Bash 執行範例，先將 `<…>` 換成實際值。功能與開發環境見 [README](README.md)，版本見 [`pyproject.toml`](pyproject.toml)、[`uv.lock`](uv.lock) 和 [`Dockerfile`](Dockerfile)。

| 工作 | 入口 |
| --- | --- |
| 首次啟動、調整環境變數 | [安全不變條件](#安全不變條件)、[部署](#部署)、[設定](#設定) |
| 以平台帳號擷取 | [平台 Cookie 掛載、輪替與撤銷](#平台-cookie-掛載輪替與撤銷) |
| 啟用 MCP 或設定絕對媒體連結 | [MCP 部署](#mcp-部署) |
| 設定外部入口 | [私有 reverse proxy](#私有-reverse-proxy-與日誌遮蔽)、[Trusted proxy](#trusted-proxy) |
| 讓外部收件者開啟短效媒體連結 | [Cloudflare Tunnel 媒體專用入口](#cloudflare-tunnel-媒體專用入口) |
| 確認支援的網址與 Story 清單上限 | [支援範圍與 Story 清單](#支援範圍與-story-清單) |
| 更新與回復版本 | [升級與 rollback](#升級與-rollback) |
| 分析、下載或預覽異常 | [故障排除](#故障排除)、[下載診斷](#安全下載診斷)、[Story 診斷](#instagram-story-擷取診斷)、[extractor 相容性](#instagram-extractor-相容性排查)、[縮圖](#預覽與縮圖) |
| 資料夾下載與原始媒體檢視 | [資料夾下載與手機驗收](#資料夾下載與手機驗收)、[原始媒體檢視政策](#原始媒體檢視政策) |
| 驗證修改與部署 | [自動化檢查](#自動化檢查)、[人工 smoke 驗證](#人工-smoke-驗證)、[檢視器人工驗收](#檢視器人工驗收) |
| 從來源頁帶入網址 | [桌面書籤工具驗收](#桌面書籤工具驗收) |

## 安全不變條件

- 平台 Cookie 只用唯讀檔案掛載。環境變數、命令列及日誌不得包含 Cookie 值、憑證、擷取器設定、token、請求內容或上游媒體網址。
- 維持 Uvicorn `--no-access-log`；服務與代理都不得記錄含 token 的路徑或擷取器原始輸出。
- 排錯時仍須檢查主機、DNS、MIME、重新導向及大小上限。

## 部署

準備 Docker Engine、Docker Compose v2、DNS 與對外 HTTPS 連線。完整服務限可信環境使用。執行維運腳本前，依[本機開發](README.md#本機開發)安裝 Python 3.12、uv 與開發相依套件。

### 首次啟動

```bash
docker compose build --pull
docker compose config --quiet
docker compose up -d
docker compose ps
curl --fail http://127.0.0.1:8000/healthz
```

`/healthz` 回傳 `{"status":"ok"}` 只表示服務存活，不驗證平台 session、媒體下載或 MCP 協定。首次啟動後開啟 <http://127.0.0.1:8000>；若改用其他 host port，後續檢查位址也須同步調整。

Compose 的執行限制如下：

| 項目 | 基本部署設定 |
| --- | --- |
| 程序與權限 | 單一 worker、UID/GID 10001、唯讀 root filesystem、`no-new-privileges`、移除所有 capabilities |
| 資源 | 記憶體 768 MiB、CPU 1.0、PID 上限 128 |
| 暫存空間 | `/tmp` 64 MiB、`/app/.cache` 32 MiB，皆為 bounded tmpfs |
| 對外入口 | `127.0.0.1:${SNS_MEDIA_HOST_PORT:-8000}:8000`；遠端存取須配置驗證或 network ACL |
| 日誌與停止 | 停用 Uvicorn access log、10 秒 graceful stop |
| 存活檢查 | 每 60 秒探測容器內 `/healthz`，見[容器存活檢查](#容器存活檢查) |

不掛載永久媒體或 token 儲存空間。各程序無法共享記憶體狀態，請維持單一 worker、單一副本。

### 既有部署與停止

操作既有部署前，先依 Compose labels 找出實際的 project、service 與容器。在目前目錄執行 `docker compose ps` 沒有結果，或出現 `service app is not running`，不代表主機上沒有運作中的服務：

```bash
docker ps --filter label=com.docker.compose.service=app --format '{{.ID}} {{.Names}} {{.Image}} {{.Label "com.docker.compose.project"}} {{.Label "com.docker.compose.service"}}'
```

**後續所有 Compose 範例**都要沿用原 `-p <project>`、完整 `-f` 檔案組合與插值變數，避免啟動另一套服務或漏掛 Cookie。

| Compose 檔案 | 用途 |
| --- | --- |
| `docker-compose.yaml` | 基本服務使用匿名擷取；MCP 與 generated preview 預設關閉 |
| `docker-compose.instagram-auth.yaml` | 掛載 Instagram Cookie |
| `docker-compose.x-auth.yaml` | 掛載 X Cookie |
| `docker-compose.mcp.yaml` | 明確啟用同一 port 的 MCP endpoint |
| 自行管理的 override | 指定已驗證映像、環境變數、公開 origin 或部署入口 |

`docker compose stop -t 10 app` 停止服務；`docker compose down` 另移除該 project 的容器與網路。

**重啟的影響：** 停止、重啟或重建都會清除媒體 token、限流計數、縮圖快取與 MCP session。使用者須重新連線並重新分析。

### 容器存活檢查

Compose 每 60 秒在容器內以 BusyBox wget GET `http://127.0.0.1:8000/healthz`（參數以 `docker-compose.yaml` 為準）：請求逾時 3 秒、Docker 逾時 5 秒、啟動寬限期 10 秒，連續 3 次失敗轉為 `unhealthy`。探測固定使用容器內 8000 port，不受 `SNS_MEDIA_HOST_PORT` 影響，並以 `-Y off` 略過 proxy；判定範圍同[首次啟動](#首次啟動)的 liveness。

- **延遲：** 較舊的 Docker Engine 可能在啟動約 60 秒後才首次回報 `healthy`。服務異常後最長約 3 分鐘才轉為 `unhealthy`，下一次探測成功即恢復。
- **不會自動重啟：** `restart: unless-stopped` 只在程序結束時重啟；`unhealthy` 須依[故障排除](#故障排除)人工處理。
- **套用與回退：** 健康檢查屬容器設定，須依[設定生效方式](#設定生效方式)重新建立容器才會生效，並適用[重啟的影響](#既有部署與停止)；回退時還原 Compose 設定後同樣重建。

不等下一次探測，可直接檢查：

```bash
docker inspect --format '{{.State.Health.Status}} {{.State.Health.FailingStreak}}' '<container>'
docker exec '<container>' busybox wget -Y off -q -T 3 -O /dev/null http://127.0.0.1:8000/healthz
echo "exit=$?"
```

## 設定

應用程式啟動時驗證 `SNS_MEDIA_` 設定。下表列常用預設值，完整範圍見 [`config.py`](src/sns_media_list/config.py)。本機 Uvicorn 只讀程序環境變數，不自動載入 `.env`。

### 設定生效方式

- **Compose 插值：** `${…}` 由 shell／`.env` 提供，包含下表的 host port、image tag 與 Cookie 主機檔案路徑。
- **容器環境變數：** Compose 中明列的固定 `environment` 請用 deployment-owned override 覆寫；單改 shell／`.env` 不會取代這些固定值，也不會自動把其他應用設定傳入容器。
- **套用設定：** 先以完整 overlays 執行 `docker compose config --quiet`，再以相同組合 `up -d --no-deps app` 重新建立服務；單純 `restart` 不會套用新的容器環境設定。原始碼變更另須建置映像，見[升級流程](#升級與-rollback)。

| Compose 插值變數 | 預設／用途 |
| --- | --- |
| `SNS_MEDIA_HOST_PORT` | `8000`，只改主機 port，不改容器內的 8000 |
| `SNS_MEDIA_IMAGE_TAG` | `local`，基本映像名稱為 `sns-media-list:<tag>` |
| `SNS_MEDIA_INSTAGRAM_COOKIE_HOST_FILE` | 無預設；使用 Instagram overlay 時必填主機檔案路徑 |
| `SNS_MEDIA_X_COOKIE_HOST_FILE` | 無預設；使用 X overlay 時必填主機檔案路徑 |

例如先執行 `export SNS_MEDIA_HOST_PORT=8082`，再依[首次啟動](#首次啟動)部署，改查 `http://127.0.0.1:8082/healthz`。

### 擷取與短效 token

| 設定 | 預設值 |
| --- | ---: |
| `SNS_MEDIA_MEDIA_LIMIT` | 20 項媒體 |
| `SNS_MEDIA_TOKEN_TTL_SECONDS` | 600 seconds |
| `SNS_MEDIA_TOKEN_CAPACITY` | 200 |
| `SNS_MEDIA_EXTRACTION_TIMEOUT_SECONDS` | 45 seconds |
| `SNS_MEDIA_EXTRACTION_OUTPUT_LIMIT` | 2000000 bytes |
| `SNS_MEDIA_EXTRACTION_BODY_LIMIT_BYTES` | 4096 bytes |
| `SNS_MEDIA_MAX_EXTRACTIONS` | 1，REST／MCP 共用 |

**剩餘時間標頭：** REST 分析成功時回應 `X-SNS-Media-TTL-Seconds`，值為本組參照最早到期前的剩餘整秒，以服務的單調時鐘換算、向下取整且不小於 0。錯誤回應、媒體預檢與下載都不附此標頭，也不刷新 token；JSON、OpenAPI 與 MCP 結果不變。網頁只接受 0–3600 的十進位整數，依收到當下的本機時間顯示預估剩餘時間；值缺漏或不合法時不顯示估計，其他操作照常。

這只是預估：服務重啟會讓參照全部失效，來源 CDN 或 Story 本身也可能提前不可用；是否真的過期仍以下載或檢視回報的錯誤為準。Reverse proxy 若移除未知回應標頭，網頁只會隱藏估計，不影響分析或下載；需要提示時請確認入口原樣轉送此標頭。

### 媒體傳輸與限流

| 設定 | 預設值 |
| --- | ---: |
| `SNS_MEDIA_MAX_DOWNLOAD_BYTES` | 500000000 bytes |
| `SNS_MEDIA_CONNECT_TIMEOUT_SECONDS` | 10 seconds |
| `SNS_MEDIA_READ_TIMEOUT_SECONDS` | 30 seconds |
| `SNS_MEDIA_MEDIA_RESPONSE_TIMEOUT_SECONDS` | 120 seconds |
| `SNS_MEDIA_MAX_REDIRECTS` | 3 |
| `SNS_MEDIA_MAX_DOWNLOADS` | 4 |
| `SNS_MEDIA_MAX_DOWNLOADS_PER_CLIENT` | 2 |
| `SNS_MEDIA_RATE_LIMIT_WINDOW_SECONDS` | 60 seconds |
| `SNS_MEDIA_RATE_LIMIT_EXTRACTION_ATTEMPTS` | 10 |
| `SNS_MEDIA_RATE_LIMIT_MEDIA_ATTEMPTS` | 120 |
| `SNS_MEDIA_RATE_LIMIT_IDENTITY_CAPACITY` | 2048 |

Timeout 不全是整檔期限，詳見[批次、下載與 timeout](#批次下載與-timeout)。MCP 的固定共用身分與取消保留額度見[request budget](#設定與-request-budget)。

### 縮圖資源設定

| 設定 | 預設值 |
| --- | ---: |
| `SNS_MEDIA_GENERATED_PREVIEWS_ENABLED` | false |
| `SNS_MEDIA_THUMBNAIL_INPUT_BYTES` | 32000000 bytes |
| `SNS_MEDIA_THUMBNAIL_OUTPUT_BYTES` | 1000000 bytes |
| `SNS_MEDIA_THUMBNAIL_TIMEOUT_SECONDS` | 10 seconds |
| `SNS_MEDIA_THUMBNAIL_CONCURRENCY` | 1 |
| `SNS_MEDIA_THUMBNAIL_CACHE_BYTES` | 32000000 bytes |
| `SNS_MEDIA_THUMBNAIL_MAX_EDGE` | 640 pixels |

啟用條件與快取行為見[預覽與縮圖](#預覽與縮圖)。

### MCP 與公開連結

| 設定 | 預設值 |
| --- | --- |
| `SNS_MEDIA_MCP_ENABLED` | false |
| `SNS_MEDIA_MCP_MAX_REQUEST_BODY_BYTES` | 65536 bytes |
| `SNS_MEDIA_MCP_ALLOWED_HOSTS` | `[]`，使用 SDK localhost defaults |
| `SNS_MEDIA_MCP_ALLOWED_ORIGINS` | `[]`，使用 SDK localhost defaults |
| `SNS_MEDIA_PUBLIC_BASE_URL` | 未設定，MCP 使用相對媒體連結 |

### Proxy 與平台 Cookie

| 設定 | 預設／用途 |
| --- | --- |
| `SNS_MEDIA_TRUSTED_PROXY_CIDRS` | `[]`，預設只採 socket peer 作為 client 身分 |
| `SNS_MEDIA_EXTRACTION_PROXY_HOST` | `127.0.0.1`，內部 extractor CONNECT proxy |
| `SNS_MEDIA_EXTRACTION_PROXY_PORT` | `8765`，不要與其他 instance 衝突 |
| `SNS_MEDIA_INSTAGRAM_COOKIE_FILE` | 未設定；Instagram overlay 設為 `/run/secrets/instagram.cookies.txt` |
| `SNS_MEDIA_X_COOKIE_FILE` | 未設定；X overlay 設為 `/run/secrets/x-cookies.txt` |

Cookie 設定值是**容器內檔案路徑**，不是 Cookie 內容或主機掛載來源；本機 Uvicorn 則使用該 process 可讀的絕對路徑。檔案須為可讀、非空的一般檔案，生命週期見[平台 Cookie 掛載、輪替與撤銷](#平台-cookie-掛載輪替與撤銷)。

<a id="平台-cookie-驗證"></a>
## 平台 Cookie 掛載、輪替與撤銷

平台 Cookie 是 bearer credential。任何服務使用者都可能間接使用 operator 的 Instagram 或 X 帳號，讀取該帳號可見的私人、Close Friends 或受眾限定 Story，以及受保護或限定受眾的 X 貼文；服務沒有 per-user authorization，只適合可信網路與低權限專用帳號。

將 Netscape `cookies.txt` 放在受限目錄，確認容器 UID 10001 可讀。以下同時掛載兩平台的唯讀檔案；只用一個平台時，移除另一平台的 `export` 與兩處 `-f`（見[單平台範例](README.md#平台-cookie-驗證可信部署)）。啟用 MCP 時兩條命令都加 `-f docker-compose.mcp.yaml`。

```bash
export SNS_MEDIA_INSTAGRAM_COOKIE_HOST_FILE=/srv/secrets/instagram.cookies.txt
export SNS_MEDIA_X_COOKIE_HOST_FILE=/srv/secrets/x.cookies.txt
docker compose -f docker-compose.yaml \
  -f docker-compose.instagram-auth.yaml -f docker-compose.x-auth.yaml config --quiet
docker compose -f docker-compose.yaml \
  -f docker-compose.instagram-auth.yaml -f docker-compose.x-auth.yaml up -d --build
```

- **輪替：** 撤銷舊 session。原檔覆寫且 inode 不變時，新的 extractor process 會重新讀取，進行中的擷取不受影響。若以 rename 換檔，沿用原部署執行 `docker compose up -d --no-deps --force-recreate app` 才能掛載新檔。
- **撤銷：** 短效 token 不含 Cookie，單換 Cookie 後仍可用到 TTL 到期；要立即清除所有 token，須重新啟動服務。兩平台共用 UID，CDN 預覽、檢視與下載不會攜帶平台 Cookie。
- **回復匿名：** 用完整 overlays 執行 `docker compose down`，移除 auth overlays 後以原 project 啟動，並撤銷平台 session。

<a id="mcp-deployment"></a>
## MCP 部署

MCP 預設關閉（`/mcp` 回 404）。啟用後在同一連接埠以 Streamable HTTP 提供唯一工具 `extract_media`。

### 啟用與協定 smoke

```bash
docker compose -f docker-compose.yaml -f docker-compose.mcp.yaml config --quiet
docker compose -f docker-compose.yaml -f docker-compose.mcp.yaml up -d --build
uv run python scripts/mcp_smoke.py http://127.0.0.1:8000/mcp
uv run python scripts/mcp_smoke.py http://127.0.0.1:8000/mcp --mode legacy
```

基本 Compose 固定 `SNS_MEDIA_MCP_ENABLED=false`，須加 overlay，單改 `.env` 無效。本機 Uvicorn 可設 `SNS_MEDIA_MCP_ENABLED=true`，保留 `--workers 1 --no-access-log`。

預設只驗證連線、協定協商、服務名稱與工具 schema；新版協定可無 session ID。要實測平台擷取，加 `--url-file <暫存 URL 檔>`，依[人工驗收](#人工-smoke-驗證)保護並刪除檔案。

### 設定與 request budget

- **請求大小：** `SNS_MEDIA_MCP_MAX_REQUEST_BODY_BYTES` 可設 1–1048576 bytes。只收未壓縮 JSON；宣告與實收大小都在 SDK 解析前檢查。
- **入口：** `SNS_MEDIA_MCP_ALLOWED_HOSTS`、`SNS_MEDIA_MCP_ALLOWED_ORIGINS` 各為最多 32 筆的 JSON 陣列，精確比對，不接受萬用字元、憑證、路徑、查詢或 fragment。Origin 須含 HTTP(S) scheme。兩者留空採 SDK localhost 預設；只設 Host 會拒絕帶 Origin 的請求，只設 Origin 則無法啟動。
- **擷取：** REST／MCP 共用 `SNS_MEDIA_MAX_EXTRACTIONS`（預設 1）。所有 MCP 用戶共用固定限流身分。Legacy session 最多 32 個，閒置期限沿用 token TTL。
- **限流：** 預設每 60 秒最多 **10 個 MCP POST**，其中 9 個一般請求，1 個保留給同一 legacy session 取消執行中的 `extract_media`。initialize、通知、列出工具、呼叫、格式錯誤及不匹配的取消都算一般 POST；GET／DELETE 不計。`SNS_MEDIA_RATE_LIMIT_EXTRACTION_ATTEMPTS` 至少為 2，過低可能無法完成交握。

### 公開媒體 Origin 與 LAN override

`SNS_MEDIA_PUBLIC_BASE_URL` 指定收件者可連線的 canonical external origin。未設定時 MCP 回傳相對連結；設定後僅 MCP 的預覽、下載和佔位圖改用絕對網址。REST API 一律保留相對連結。

只接受 `http://host[:port]` 或 `https://host[:port]`（含括號 IPv6，連接埠 1–65535）。可省略結尾 `/`，不可留空、帶空白、憑證、萬用字元、查詢或 fragment。公開 URL path prefix 不受支援，`/api/media/` 與 `/placeholder.svg` 須從根路徑存取。啟動時不測連通性。

可信 LAN 範例（**deployment-owned override** `compose.public-origin.yaml`）只設環境變數，仍須另設網路入口與 ACL。跨不可信網路請用 HTTPS。

```yaml
services:
  app:
    environment:
      SNS_MEDIA_MCP_ENABLED: "true"
      SNS_MEDIA_MCP_ALLOWED_HOSTS: '["192.168.50.14:8000"]'
      SNS_MEDIA_PUBLIC_BASE_URL: "http://192.168.50.14:8000"
```

使用原 project、Cookie／image overlays 再加自己的 override；最小命令範例（先建立上述檔案）：

```bash
docker compose -f docker-compose.yaml -f docker-compose.mcp.yaml -f compose.public-origin.yaml config --quiet
docker compose -f docker-compose.yaml -f docker-compose.mcp.yaml -f compose.public-origin.yaml up -d --build
```

Host、Origin 白名單驗證傳入請求，公開網址只用於產生連結。三者不互相推導，也不從轉送標頭產生網址。

<a id="reverse-proxyhostorigin-與驗證"></a>
### 經 reverse proxy 存取 MCP

私有入口的一般要求見[私有 reverse proxy 與日誌遮蔽](#私有-reverse-proxy-與日誌遮蔽)。`deploy/nginx/sns-media-list.conf` 的 exact `/mcp` location 繼承原 authentication、停用 access log、移除 credentials，並提供 64 KiB body、無 buffering 的 Streamable HTTP 與 300 秒 read timeout；REST 的 4 KiB body 與媒體串流設定維持獨立。調整 app body limit／extraction timeout 時須同步 proxy 的 body／timeout 邊界。

範例 proxy 以 `$host` 轉送 Host（不含 port），必須為該精確值配置 app allowlist；Origin 使用 Client 實際發送的 scheme／host／port。以下是示意 deployment override，替換成自己的 ingress 值並沿用原部署 overlays：

```yaml
services:
  app:
    environment:
      SNS_MEDIA_MCP_ENABLED: "true"
      SNS_MEDIA_MCP_ALLOWED_HOSTS: '["sns-media.example.internal"]'
      SNS_MEDIA_MCP_ALLOWED_ORIGINS: '["https://sns-media.example.internal"]'
      SNS_MEDIA_PUBLIC_BASE_URL: "https://sns-media.example.internal"
```

保留 SDK 的 DNS rebinding 防護。Host／Origin 檢查無法替代身分驗證；MCP 使用者同樣共享[平台 Cookie 權限](#平台-cookie-掛載輪替與撤銷)。

### 工具輸入與結果

`extract_media` 只接受一個長度 1–2048 的 URL 字串，不接受額外欄位：

```json
{"url":"https://x.com/example/status/123/"}
```

成功結果同時提供文字 JSON 與 structured content。以下為未設定 public origin 的合成範例，token 僅供示意：

```json
{
  "platform": "x",
  "post_url": "https://x.com/example/status/123/",
  "author": "example",
  "description": null,
  "unavailable_media_count": 0,
  "media": [
    {
      "media_type": "image",
      "filename": "x-example-123-01.jpg",
      "width": 1200,
      "height": 800,
      "duration": null,
      "preview_url": "/placeholder.svg",
      "download_url": "/api/media/example-download-token/download"
    }
  ]
}
```

`media_type` 為 `image` 或 `video`，X 動畫 GIF 以 `video` 表示；缺少的作者、描述、尺寸或時長可為 null。媒體維持來源順序、最多 20 項，精確 Story 只輸出一個主要媒體。

[帳號 Story 清單](#帳號-story-清單)的 `post_url` 為帳號 Stories 標準網址，各則有獨立檔名與 token；超量回 `isError`，不回傳部分結果。

### Client 端解讀結果

工具只回傳逐項資料，沒有摘要或到期欄位；數量由 Client 自行計算。以下為合成結果：一張圖片、一個以影片表示的 X 動畫，另有一個不可用項目。

```json
{
  "platform": "x",
  "post_url": "https://x.com/example/status/123/",
  "author": "example",
  "description": null,
  "unavailable_media_count": 1,
  "media": [
    {
      "media_type": "image",
      "filename": "x-example-123-01.jpg",
      "width": 1200,
      "height": 800,
      "duration": null,
      "preview_url": "/placeholder.svg",
      "download_url": "/api/media/example-image-token/download"
    },
    {
      "media_type": "video",
      "filename": "x-example-123-02.mp4",
      "width": 640,
      "height": 360,
      "duration": 3.2,
      "preview_url": null,
      "download_url": "/api/media/example-video-token/download"
    }
  ]
}
```

`call_result` 為官方 Python SDK `call_tool()` 的回傳值：

```python
import json


def summarize(call_result):
    """成功時只回傳統計，失敗時只回傳公開錯誤碼；兩者都不含短效連結。"""
    payload = json.loads(call_result.content[0].text)
    if call_result.is_error:
        return {"error": payload["code"]}
    kinds = [item["media_type"] for item in payload["media"]]
    previews = [item["preview_url"] for item in payload["media"]]
    return {
        "image": kinds.count("image"),
        "video": kinds.count("video"),
        "downloadable": len(kinds),
        "unavailable": payload["unavailable_media_count"],
        "without_preview": sum(
            url is None or url.endswith("/placeholder.svg") for url in previews
        ),
        "order": kinds,
    }


def resolve_link(link, service_origin):
    """相對連結只接到已知且可信的服務入口；絕對連結與空預覽原樣回傳。"""
    if link is None or link.startswith("https://") or link.startswith("http://"):
        return link
    if service_origin is None or not link.startswith("/") or link.startswith("//"):
        raise ValueError("需要可信的服務入口")
    return service_origin.rstrip("/") + link
```

合成結果的摘要：

```json
{"image": 1, "video": 1, "downloadable": 2, "unavailable": 1, "without_preview": 2, "order": ["image", "video"]}
```

- **數量：** `media` 只含可下載項目並維持來源順序，不可用項目只計入 `unavailable_media_count`，兩者分開呈現。
- **空預覽：** `preview_url` 為 null 或 `/placeholder.svg` 只表示沒有縮圖，不代表下載失敗。
- **相對連結：** 服務入口由使用者或管理者提供，例如 `http://127.0.0.1:8000`；不要從回應標頭或貼文網址推導，也不要接在 `/mcp` 之後。已設定 `SNS_MEDIA_PUBLIC_BASE_URL` 時，直接使用回傳的絕對連結。私有服務不需要為此公開。
- **連結失效：** 媒體連結回 404 或 410 時已無法使用，也不會自動更新。告知使用者，由使用者決定是否重新擷取；結果沒有期限欄位，不要猜測剩餘時間。
- **錯誤：** 依 `code` 分流，不比對 `message` 文案。完整說明見 [README 常見錯誤](README.md#常見錯誤)。
  - `extraction_limit_exceeded`：帳號 Story 清單超量時，請改用單則連結；單篇貼文或狀態超量時，請聯絡服務管理者確認上限。
  - `platform_authentication_failed`、`story_auth_required`：請服務管理者核對平台登入設定。
  - `local_rate_limited`、`upstream_rate_limited`：稍候再由使用者重試。
- **隱私：** 持有短效連結的人即可存取媒體。只輸出摘要，不要記錄完整連結或 token。

### 結果、錯誤與排錯

部署後用 owner-controlled 內容呼叫 `extract_media`，實際開啟預覽與下載，並確認 `POST /api/extractions` 仍回相對網址。結果不含媒體本體、上游網址、標頭或擷取器原始輸出；不新增 public origin、media URL 或 token 日誌。

工具失敗回 `isError=true` 與 `{code,message}` JSON，無結構化成功結果或內部診斷。依伺服器的 request ID 查 `mcp_extraction_started` 與終止事件。RPC 格式錯誤（如 `-32602`）可能在進入工具前就被 SDK 拒絕。

| 現象 | 檢查方向 |
| --- | --- |
| `/mcp` 404 | 確認 runtime image／有效 Compose 設定為 enabled，且不是 `/mcp/mcp`。 |
| 421／403 | 421 檢查代理實際送出的 Host，403 檢查 Origin；勿放寬為萬用字元。 |
| HTTP 429 | 區分 aggregate POST window、保留 cancellation 額度與 extraction slot；handshake 也計入一般 POST budget，等待 Retry-After。 |
| 413／415 | 核對 app／proxy body limit 與未壓縮 application/json。 |
| 406 | Client Accept 必須支援 application/json 與 text/event-stream，建議使用官方 SDK Client。 |
| task-group-not-initialized | 核對 parent lifespan 是否管理 manager；不要只啟動 mounted sub-app。 |
| Client 取消後仍有工作 | 使用 SDK 預設 Streamable HTTP response 模式；legacy 必須使用同 session 的 active request ID，純 JSON 分支無現代 disconnect cancellation。 |
| 重啟後媒體／session 失效 | 見[重啟的影響](#既有部署與停止)；Client 重新連線並重新分析。 |

### 關閉與 rollback

恢復相對連結只需移除 `SNS_MEDIA_PUBLIC_BASE_URL` 並重建 app。要關閉 MCP，移除所有啟用設定或明設 `SNS_MEDIA_MCP_ENABLED: "false"`，保留相同 project 與其他 Cookie／映像 overlays。最小部署範例：

```bash
docker compose -f docker-compose.yaml up -d --no-deps app
```

確認 `/mcp` 回 404、`/healthz`、UI 與 REST 正常。映像回退見[升級與 rollback](#升級與-rollback)。

## 外部入口

本服務預設只綁定 loopback。需要從其他裝置存取時，私有入口提供完整 UI／API 並配置驗證；若只需讓外部收件者開啟短效媒體連結，另建只放行媒體路徑的專用入口。

<a id="reverse-proxy-logging"></a>
### 私有 reverse proxy 與日誌遮蔽

[`deploy/nginx/sns-media-list.conf`](deploy/nginx/sns-media-list.conf) 監聽 `127.0.0.1:8080`，轉送到 `127.0.0.1:8000`。先建立 `/etc/nginx/.htpasswd`，再依[自動化檢查](#自動化檢查)驗證設定。自訂入口須保留驗證或嚴格的網路 ACL。

- 不得記錄 token-bearing application path。全站 `access_log off`，另檢查錯誤日誌與監控是否會記錄 URI；轉送前清除憑證。
- `/api/media/` 設 `proxy_buffering off`，`proxy_read_timeout` 不短於 `SNS_MEDIA_READ_TIMEOUT_SECONDS`（讀取閒置期限）。

### Trusted proxy

預設使用 socket peer address，忽略 `Forwarded` 與 `X-Forwarded-For`。只有 service 僅能經受控 proxy 存取時，才能設定：

```yaml
environment:
  SNS_MEDIA_TRUSTED_PROXY_CIDRS: '["192.168.10.5/32"]'
```

將範例換成服務實際看到的代理位址。代理必須覆寫 `X-Forwarded-For`，不可附加到訪客送來的值之後。

### Cloudflare Tunnel 媒體專用入口

若要讓外部收件者直接開啟 MCP 產生的下載或預覽連結，可另建一個公開 hostname（以下以 `media.example.com` 為例），透過 Cloudflare Named Tunnel 只放行媒體路徑。首頁、擷取 API 和 `/mcp` 繼續走既有私有入口；兩個入口連到同一個 app，才能共用記憶體中的短效 token。

轉送方式有兩種，擇一使用：

| 項目 | 方式 1：Nginx 專用 listener | 方式 2：cloudflared 直接代理 |
| --- | --- | --- |
| 路徑篩選 | Nginx 依 HTTP 方法與原始 request URI | `cloudflared` 依 hostname 與路徑 |
| 不允許的 HTTP 方法 | Nginx 回 `404` | 交給 app 處理，狀態碼可能不同 |
| 訪客 Cookie、驗證與轉送 header | Nginx 清除後再轉送 | 原樣轉送給 app |
| 代理日誌 | 範例已停用 access log 並捨棄 error log | 依 Tunnel／Cloudflare 自身設定 |
| Tunnel 管理方式 | Cloudflare Zero Trust 後台 | 本機 `config.yml` |
| 額外元件 | 需要 Nginx | 不需要 |

需要上述 Nginx 控制，或私有入口已設定 [Trusted proxy](#trusted-proxy) 時，建議使用方式 1。

#### 兩種方式共用的設定

1. 在 Cloudflare 為媒體 hostname 啟用 HTTPS 轉址；Tunnel 到本機服務的 HTTP 連線只走 loopback。
2. 在 [Cloudflare Cache Rules](https://developers.cloudflare.com/cache/how-to/cache-rules/settings/#cache-eligibility) 對此 hostname 的 `/api/media/` 設為 **Bypass cache**（Cache eligibility），並確認其他規則不會覆寫此設定。可用下列表達式：

   ```text
   (http.host eq "media.example.com" and starts_with(http.request.uri.path, "/api/media/"))
   ```

3. 在自行管理的 `compose.public-origin.yaml` 設定公開 origin（格式規則見[公開媒體 Origin 與 LAN override](#公開媒體-origin-與-lan-override)），沿用原 Compose project、`docker-compose.mcp.yaml` 與既有 Cookie／image overlays 重新建立 app。`SNS_MEDIA_MCP_ALLOWED_HOSTS` 和 `SNS_MEDIA_MCP_ALLOWED_ORIGINS` 繼續依私有 MCP 入口配置。

   ```yaml
   services:
     app:
       environment:
         SNS_MEDIA_PUBLIC_BASE_URL: "https://media.example.com"
   ```

**公開範圍：** 只放行 `/api/media/{token}/download`、`/api/media/{token}/preview`、`/placeholder.svg`。方式 1 只接受 GET，下載與佔位圖另接受 HEAD；方式 2 由 app 判斷方法。其餘路徑（含首頁、`/api/extractions`、`/mcp`、`/healthz`、原始媒體 `/view`）一律回 `404`。

**分享風險：** 任何人持有有效連結即可存取或轉寄，包含同用途的 REST token（預設 600 秒）。只分享收件者有權取得的內容。Cloudflare、Tunnel 與監控均不得保存或匯出完整 token URL。

**限流：** 同一代理位址的公開訪客共用額度，預設同時 2 個下載、每 60 秒 120 次媒體請求；全站同時 4 個下載。私有入口若從同一位址連入且未設為可信代理，也會共用額度，可能收到 429。設定見[媒體傳輸與限流](#媒體傳輸與限流)。

#### 方式 1：Nginx 專用 listener

1. 在 app 主機的 Nginx `http` 區塊內載入 [`deploy/nginx/sns-media-list-public-media.conf`](deploy/nginx/sns-media-list-public-media.conf)。範例使用 `127.0.0.1:8081`，代理到 `127.0.0.1:8000`；若 `SNS_MEDIA_HOST_PORT` 有覆寫，請同步調整 upstream。先檢查範例，再以 `nginx -t` 驗證實際載入的配置後 reload。

   ```bash
   uv run python scripts/check_nginx_config.py deploy/nginx/sns-media-list-public-media.conf
   ```

2. 在同一主機執行 `cloudflared`，於 Cloudflare Zero Trust 的 Named Tunnel 新增公開 hostname `media.example.com`，Service URL 設為 `http://127.0.0.1:8081`。`127.0.0.1` 必須與 Nginx 位於同一網路命名空間；只將這個 hostname 指向專用 listener，避免指到 app port 或原私有 Nginx 入口。
3. 完成[共用設定](#兩種方式共用的設定)。

這個 listener 只放行上表的方法與路徑，其餘回 `404`；轉送前清除訪客的 Cookie、Authorization、Cloudflare Access 與各種轉送 header，並隱藏 app 回應的 `Set-Cookie`。它停用 access log，並捨棄可能含 token 路徑的 Nginx error log。

#### 方式 2：cloudflared 直接代理（不使用 Nginx）

使用[本機管理的 Named Tunnel](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/do-more-with-tunnels/local-management/create-local-tunnel/)，由 `cloudflared` 的 `ingress` 依 hostname 和完整路徑決定是否轉送。此例假設 `cloudflared` 與 app 的 published port 共用主機網路，能連到 `127.0.0.1:8000`。app port 維持 loopback，或只允許既有可信網段直連；Tunnel 規則不限制直接連到 app port 的流量。

若還沒有本機管理的 Tunnel，先執行 `cloudflared tunnel login` 和 `cloudflared tunnel create sns-media`。建立 `~/.cloudflared/config.yml`，將 UUID、憑證路徑與網域換成實際值：

```yaml
tunnel: <TUNNEL-UUID>
credentials-file: /absolute/path/<TUNNEL-UUID>.json
ingress:
  - hostname: media.example.com
    path: '^/api/media/[A-Za-z0-9_-]+/(download|preview)$'
    service: http://127.0.0.1:8000
  - hostname: media.example.com
    path: '^/placeholder[.]svg$'
    service: http://127.0.0.1:8000
  - hostname: media.example.com
    service: http_status:404
  - service: http_status:404
```

合併到已有其他 hostname 的設定時，把上述三條專用 hostname 規則放在任何可能匹配該網域的 wildcard 或通用規則前；保留原設定的全域兜底規則在最後。不要為媒體網域建立轉發所有路徑到 app 的規則。

先驗證規則與匹配結果，再設定 DNS 並啟動 Tunnel。前兩條媒體測試 URL 應匹配 app，`/`、`/mcp` 與原始媒體 `/view` 應匹配該 hostname 的 `http_status:404`。`cloudflared tunnel ingress rule` 只驗證匹配，不會發出實際請求：

```bash
cloudflared tunnel ingress validate
cloudflared tunnel ingress rule https://media.example.com/api/media/example-token/download
cloudflared tunnel ingress rule https://media.example.com/placeholder.svg
cloudflared tunnel ingress rule https://media.example.com/
cloudflared tunnel ingress rule https://media.example.com/mcp
cloudflared tunnel ingress rule https://media.example.com/api/media/example-token/view
cloudflared tunnel route dns sns-media media.example.com
cloudflared tunnel run sns-media
```

最後完成[共用設定](#兩種方式共用的設定)。

**`SNS_MEDIA_TRUSTED_PROXY_CIDRS` 不得包含 `cloudflared` 連入 app 的位址。** Cloudflare 可能保留訪客自帶的 `X-Forwarded-For`，而 app 對可信代理採用第一個值，訪客便可自行指定限流身分。私有代理也需要信任同一位址時，請改用方式 1。媒體路由不使用 `CF-Connecting-IP`，也不把訪客 Cookie 轉送給 CDN。

#### 驗收與回退

**驗收（兩種方式相同）：** 從外網請求 `http://media.example.com/placeholder.svg`，應轉址至 HTTPS，不能直接取得內容。從私有 MCP 擷取操作者有權使用的內容，確認新回傳的 URL 使用公開 HTTPS hostname；從外網檢查下載 `HEAD` 回 `204`、`GET` 可取得附件、預覽或 `/placeholder.svg` 可顯示。重複請求同一 token URL，檢查 `CF-Cache-Status` 為 `BYPASS` 或 `DYNAMIC`，再確認到期後不再交付媒體。另驗證公開 hostname 的 `/`、`/mcp`、`/api/extractions` 與 `/api/media/{token}/view` 回 `404`，私有入口仍可使用。方式 1 另確認不允許的方法（例如對 preview 送 `HEAD`）回 `404`。驗收紀錄只保留狀態與結果。

**回退：**

1. 先停止對外公開：方式 1 移除 Zero Trust 後台的公開 hostname；方式 2 移除媒體 hostname 的 DNS 路由與 ingress 規則（共用 Tunnel 的其他 hostname 不必停用）。
2. 移除 Cache Rule；方式 1 另移除專用 listener。
3. 移除公開 origin override，以原 project 與其餘 overlays 重新建立 app，MCP 會恢復原先配置的 origin 或相對連結（重建的影響見[既有部署與停止](#既有部署與停止)）。

<a id="匿名平台限制"></a>
## 支援範圍與 Story 清單

使用 HTTPS 單篇網址：Instagram 貼文、Reel、單則 `/stories/<username>/<numeric-media-id>/`、帳號當下 `/stories/<username>/` 清單或 X/Twitter 狀態。[網址驗證](src/sns_media_list/url_validation.py)也接受 Instagram `/tv/` 與 X `/i/web/<數字 ID>`，通過驗證不保證平台可擷取。

Story 匿名擷取為 best effort；不支援 Stories tray、Highlights、過期 Story、帳號首頁或裸帳號。服務不會接受平台 Cookie 或 credentials 由請求傳入，也不合併 HLS/DASH。

### 帳號 Story 清單

- **順序與檔名：** 單次受限擷取，沿用 Cookie、CONNECT proxy、期限與輸出上限。每則按來源順序回傳一個主要媒體，以該則 `media_id` 命名 `instagram-<story-media-id>-1.*`，不用帳號 reel ID。
- **上限：** 預設及最高 20 則，可用 `SNS_MEDIA_MEDIA_LIMIT` 調低。篩選可用性前計數，同則不同畫質只算一次。超量回 422／`extraction_limit_exceeded`，不截斷、不拆批、不發 token，請改貼單則網址。
- **失敗：** 空清單回 404／`story_unavailable`，全部不可下載回 `no_media`。有 DataJob 錯誤時依[首筆錯誤](#extractor-diagnostic-欄位)分類，不回傳部分清單。
- **選用驗收：** 依[人工 smoke 驗證](#人工-smoke-驗證)選擇授權內容，在 Web 確認單一群組、順序、檔名與初始未選取，再勾選圖片／影片下載並核對檔案。

## 批次、下載與 timeout

batch UI 不會改變 `SNS_MEDIA_MAX_EXTRACTIONS`；最多五個 URL 由瀏覽器循序呼叫單筆 API，不是 server job queue。媒體多選仍受現有 download limits 與 rate limit 約束，不得因 UI 批次功能任意提高 concurrency。

| 設定 | 語意 |
| --- | --- |
| `SNS_MEDIA_CONNECT_TIMEOUT_SECONDS` | 上游連線建立與 request write 的期限。 |
| `SNS_MEDIA_READ_TIMEOUT_SECONDS` | Response headers 與每次 body read 的 idle timeout；成功 read 後重新計時，不是整檔期限。 |
| `SNS_MEDIA_MEDIA_RESPONSE_TIMEOUT_SECONDS` | CDN 預覽、產生縮圖及原始檢視（含檔頭探測）的完整回應期限；附件下載不套用。 |
| `SNS_MEDIA_MAX_DOWNLOAD_BYTES` | 單檔硬限制；先檢查可信 `Content-Length`，未知長度則串流累計，超限即中止。 |

長時間下載會持續占用 process-wide 與 per-client slot；read idle timeout、client disconnect 或取消都會關閉 upstream connection 並釋放 lease。`SNS_MEDIA_DOWNLOAD_TIMEOUT_SECONDS` 已移除，舊環境中的同名變數會被忽略，升級時應刪除。

瀏覽器可能要求多檔下載權限；「已開始下載」不代表瀏覽器或 OS 已完成檔案保存，必要時請在 client 端確認實際檔案。

### 資料夾下載與手機驗收

「下載選取項目」依裝置能力選擇模式。HTTPS／localhost 支援資料夾選擇、寫入與串流時，每批選一次資料夾，不保存目錄 handle、權限或路徑。能力不足或個別下載一律交給瀏覽器原生處理，儲存位置與詢問方式由瀏覽器決定。

| 資料夾模式 | 預期行為 |
| --- | --- |
| 進度 | HEAD 204 只驗證 token。GET 逐段讀寫，顯示已接收大小；只有已知正整數長度才顯示單檔百分比。 |
| 完成 | 收齊內容、長度相符（若有）且 close 成功才算已儲存。整批按已儲存、失敗與未處理檔數統計。 |
| 同名 | 檔案或目錄同名時加數字後綴，如 `media (1).jpg`，不覆寫；無法保證其他程式同時寫入時仍能保留名稱。 |
| 失敗 | token、HTTP 或傳輸失敗會繼續下一項；寫入、close、清理或目錄權限失敗則停止整批。前端不自動重試或續傳；可手動「重試失敗項目」，過期須先重新分析。 |
| 取消 | 取消選擇或拒絕權限不改走原生下載。停止、清空或替換結果不撤回已完成或已交給瀏覽器的檔案；未完成時可能留下空白檔案。 |
| 逐項結果 | 卡片標示本組各項最近一次結果：未開始、進行中、已儲存、已中斷或失敗原因；原生模式只標「已交給瀏覽器」。失敗原因只分參照過期、傳輸錯誤、權限不足與寫入失敗，無法判斷時顯示通用訊息，不顯示路徑或底層錯誤。停止時等已開始的 close 結算，成功即算已儲存；未處理數等於已中斷加未開始。已中斷項目可能留下空白檔案，前端不自動刪除。「選取未處理項目」只改本組勾選，須手動啟動新批次並重新選資料夾。單檔下載或檢視確認失效的項目會從重選候選排除並更新數量，原批次摘要不改寫；預估到期或預覽失敗不影響候選，重新分析成功後清除失效標記。 |

**手機驗收：** 在 Edge、Firefox 分別記錄系統、版本及安全環境。使用合成或授權內容，不記錄真實網址、憑證或本機路徑。

1. 勾選圖片和影片，確認依序寫入、大小及內容正確、同名舊檔未變。分別測試取消、拒絕權限和中途停止，確認後續項目未啟動。
2. 能力不足時檢查原生下載提示與下載面板。保持頁面開啟，切到背景、鎖屏或離頁可能中斷。
3. 分列自動化檔案選擇／寫入替身、真實 HTTP 串流與清理、真機檔案驗收結果。缺少裝置或能力時註明「未執行」及原因。

## 原始媒體檢視政策

`GET /api/media/{token}/view` 與 token-only HEAD 沿用有效 download token，不核發新 token、不刷新 TTL、不改 REST／MCP extraction schema；preview token 不得取得原始媒體。HEAD 204 只表示授權當下有效，完全不連外，不能證明來源可顯示或影片可播放。未知／用途錯配為 404，仍在記憶體中的過期 token 為 410；服務重啟後原 token 不存在。

原始檢視與 attachment 下載、卡片 preview 是不同契約。檢視只允許 JPEG、PNG、GIF、WebP、MP4、WebM；MIME 必須符合 token 的媒體類型，且來源開頭最多 512 bytes 必須有相符 signature。容器 signature 不保證瀏覽器可解碼其中 codec；未支援檢視的媒體仍可使用原有 attachment 下載，不轉碼、不啟動 FFmpeg。

只有影片檢視接受單一 `Range: bytes=start-end`、`bytes=start-` 或 `bytes=-suffix`；header 上限為 128 ASCII bytes。重複 header、多段、反向、零 suffix、未知單位與圖片 Range 以 `416 view_range_not_satisfiable` 拒絕。僅已驗證來源總長度時才產生 `Content-Range: bytes */N`，不以猜測填入長度。

合法片段必須取得相符的 `206` 與已知、受大小上限約束的 total；來源忽略 Range 回 `200`、錯位或長度衝突會以 `502 upstream_media_invalid` 安全失敗，不讀完整來源後切片。Inline 回應使用安全檔名、nosniff、no-store、no-referrer 與禁止主動內容的 CSP，不轉送來源 Cookie、Location 或 ETag。既有 `/download`、`/preview` 不開放 caller Range，attachment 的單次截斷續傳條件不變。

非零或不足檔頭的片段可能額外取得一次同來源開頭，最多讀 512 bytes 後關閉。Probe 與實際片段共用一個媒體 lease、累計 `max_download_bytes` 與完整 `media_response_timeout_seconds`，不重試、不續傳、不保存完整檔案。每次檢視 GET／seek 都重新計入原有媒體 window 與全域／client 併發上限，可能與下載競爭而回 429；不因此提高設定。

`/view` 使用完整 response deadline，attachment 仍只使用 connect／read idle timeout 與大小上限。關閉或切換時應取消受控載入；伺服器觀察 disconnect 後清理來源並釋放 slot，不能宣稱瀏覽器在同一瞬間已停止所有網路 bytes。`/view` token path 必須遮蔽，維持 Uvicorn `--no-access-log` 與 Nginx `/api/media/` 的 access log／buffering 保護；檢視成功不記為 attachment 已下載或已保存。

## 預覽與縮圖

優先使用可信 CDN 縮圖。缺少縮圖時，API 可回傳 `/placeholder.svg`，網頁顯示「沒有縮圖」；「預覽載入失敗」也不代表原檔過期，仍可嘗試檢視或下載。Generated preview 預設關閉，候選映像通過解碼器安全檢查或有有效的特定風險例外後，才可設 `SNS_MEDIA_GENERATED_PREVIEWS_ENABLED=true`。

啟用後以受限 FFmpeg 按需產生 JPEG，只存於 process-local bounded cache，最長不超過 token TTL。輸入上限 32 MB、輸出 1 MB、時間 10 秒、併發 1；FFmpeg 不得自行連線、讀取 Cookie 或寫入持久媒體。

## 安全下載診斷

Application logger 預設以 INFO 將每筆事件寫成一行 JSON 至 stderr，Docker 可直接收集；不需開啟 debug 或 access log。沿用[擷取診斷的日誌查詢](#instagram-story-擷取診斷)，以 `request_id` 串接事件。

每次 GET 有獨立的 `request_id`。`media_download_started` 後只記一次終止事件：`media_download_completed`、`media_download_failed` 或 `media_download_aborted`。X 與 Instagram 漸進式影片（含單則與清單中的 Story）符合下列條件時另記 `media_download_resume_attempted` 及 `media_download_resume_succeeded` 或 `media_download_resume_failed`，`resume_attempt` 固定為 1。

單次續傳只用於 attachment video：initial response 為 `200`、具有合法非 chunked `Content-Length`、已交付大於零且小於原始總長度的 bytes，並明確遭遇提前 EOF。系統向同一媒體 URL 發出一次 `Range: bytes=<offset>-`，只有 `206`、`Content-Range` 起點／終點／總長度、MIME 與 optional `Content-Length` 全部符合原始回應才接續串流。CDN 忽略 Range 回傳 `200`、response 驗證失敗或再次截斷時直接失敗，不從頭重播或重新擷取 URL。圖片、preview、未知／chunked 長度、timeout、大小超限及 client disconnect／取消不觸發續傳。

分享時只保留事件的安全欄位：`event`、`request_id`、`platform`、`media_class`、`outcome`、`duration_ms`、`bytes_streamed`、`reason_code`。不附 URL、token、Cookie、headers、raw ETag 或原始 exception。

| Reason Code | 意義與檢查方向 |
| --- | --- |
| `idle_timeout` | 上游讀取或下游 send 閒置期限到期；需比對 client 與 ingress，不能僅由此判定 CDN 根因。 |
| `size_limit` | 超過既有 byte limit；不得為重現直接放寬限制。 |
| `client_disconnect` | Client disconnect 或取消，terminal outcome 為 `aborted`。 |
| `upstream_truncation` | 媒體提前結束且未恢復；可能是不符合單次續傳條件，或唯一一次續傳仍截斷。 |
| `upstream_validation` | 狀態、MIME、媒體內容或 resume response 等驗證失敗。 |
| `unexpected_upstream_failure` | 未落入上述分類的讀取、送出或 cleanup 錯誤；不輸出 raw exception。 |

`started` 不保證 headers 已送出；`completed` 與 `bytes_streamed` 都不代表瀏覽器落盤，UI 的「已開始下載」也不等於完成保存。`completed` 僅在最後 body 與 cleanup 均成功後記錄；cleanup 失敗仍記為 failed，但不能撤回已送出的資料。

Headers 已送出但 body 未完成時，`StreamAborted: Media stream aborted.` 會中止連線，不補送成功結尾或第二份 error response。這類安全 traceback 表示傳輸中止，根因仍須看 terminal event。

### Operator 診斷清單

1. 確認執行版本、帳號可見性及內容仍有效，再由 UI 重新分析並下載；部署重啟後舊 token 已失效。
2. 記錄測試時間、瀏覽器版本、直連／proxy 與安全事件；瀏覽器重試的每次 GET 分別核對。不要匯出含敏感資料的 HAR 或 request dump。
3. 成功時核對本機檔名、大小與可讀性；失敗時比對 `reason_code` 與瀏覽器結果。缺少 terminal event 時查程序終止或日誌收集，不假定成功。
4. 若直連正常而 ingress 失敗，檢查 `proxy_buffering off`、idle timeout 與連線中止；內容失效則記錄「無法重現」。

<a id="instagram-story-extraction-diagnostics"></a>
## Instagram Story 擷取診斷

進入 extraction route 的失敗以唯一 `extraction_failed` 事件記錄。`reason_code` 對應公開錯誤，`failure_stage` 與下列 diagnostic 欄位僅供 server-side 排錯，不加入 API body、headers、OpenAPI 或前端。配置 Cookie 本身不表示 session 已驗證有效。

檢視最近十分鐘的 application structured events：

```bash
docker compose logs --no-log-prefix --since 10m app
```

排錯只分享安全 structured event，保留 `--no-access-log`；不傾印 raw stderr／stdout、Story URL、Cookie 或 exception chain。

| `reason_code` | HTTP | 說明與處置 |
| --- | ---: | --- |
| `story_auth_required` | 403 | 未配置 Cookie 的 Story 要求登入或回報 HTTP 401/403；依[Cookie 設定](#平台-cookie-掛載輪替與撤銷)提供唯讀 session。 |
| `platform_authentication_failed` | 503 | configured Story 回報 `AuthRequired`／`AuthenticationError` 或明確 `invalid/expired` session、login、challenge；檢查掛載及帳號狀態，不保證 Cookie 已過期。 |
| `story_unavailable` | 404 | `NotFoundError`／HTTP 404 或過期、刪除、private／不可見證據；系統不細分實際原因，請核對精確 URL 與帳號可見性。 |
| `upstream_rate_limited` | 429 | 降低請求頻率並等待平台解除限制。 |
| `extraction_timeout` | 504 | extractor 超過期限；查 network／CONNECT proxy，不直接提高 timeout。 |
| `extraction_failed` | 502 | 無法細分的失敗，包含僅有 5xx 或 configured Story 僅有 HTTP 401/403；不能據此判定 Cookie 或 Story 狀態。 |

**先區分帳號解析與 Story 查詢。** DataJob `NotFoundError` 或等價 stderr 出現 `Requested user could not be found` 時，即使同來源有 404，仍回 `extraction_failed`／502、`extractor_process_unclassified`。Story 或對象不明的 NotFound／404 仍按 `story_unavailable` 處理，429 優先。單看 `extractor_error_type=not_found` 不能證明 Story 失效，請查[帳號解析流程](#instagram-graphql-靜態資源與-connect-proxy)。

### Failure stage

Stage 不改變公開錯誤；未提供時省略，無效值正規化為 `unknown`。

| `failure_stage` | 發生條件與排錯方向 |
| --- | --- |
| `extractor_start` | 程序無法啟動；查 executable 與 runtime。 |
| `extractor_timeout` | 總期限到期；查 DNS、network 與 CONNECT proxy。 |
| `extractor_output_limit` | stdout 超限；查 DataJob 大小，不放寬限制。 |
| `extractor_io` | Pipe／communicate I/O failure；查程序資源與 cleanup。 |
| `extractor_process_unclassified` | Stderr 或 DataJob error 無法細分；可包含零退出的 `HttpError`，依[相容性流程](#instagram-extractor-相容性排查)排查。 |
| `extractor_invalid_output` | UTF-8／JSON／schema 無效，含零 bytes／純空白；執行 `uv run python scripts/verify_gallery_contract.py`。 |
| `extractor_empty_output` | 成功退出且為 literal `[]`；Story 回傳 `story_unavailable`，其他目標回傳 `extraction_failed`。 |
| `extractor_no_media` | 只有 directory／queue events；與 normalizer 過濾後、不帶 stage 的 `no_media` 不同。 |
| `extractor_platform_error` | 已命中驗證、可見性或限流分類；依上表處理。 |

### Extractor diagnostic 欄位

以下欄位只來自實際 extractor 證據；缺少時省略，未知 enum 為 `unknown`。非零退出取 stderr；零退出取第一筆合法 DataJob error，不混入後續 error 或 stderr。

| 欄位 | 值域與解讀 |
| --- | --- |
| `extractor_diagnostic_source` | `stderr`、`datajob_error` 或 `unknown`，表示證據來源。 |
| `extractor_error_type` | `auth_required`、`authentication_error`、`authorization_error`、`not_found`、`http_error`、`challenge_error`、`extraction_error`、`no_extractor` 或 `unknown`。Stderr 沒有結構化 type，固定為 `unknown`。 |
| `extractor_exit_code` | 自然完成程序的整數 `-255..255`；`0` 不代表擷取成功，負值表示 signal。零退出 invalid／empty／non-media 結果只附此欄位。 |
| `extractor_http_statuses` | 移除 URL 後從明確 HTTP／status 前綴或下列原因片語取得；100..599、升冪、去重，最多保留最小 8 個，JSON 為 array。 |

- Start、timeout、output limit、I/O、取消不記錄退出碼，避免誤用 cleanup 的 terminate／kill signal。
- 無前綴仍可辨識：`401 Unauthorized`、`403 Forbidden`、`404 Not Found`、`429 Too Many Requests`、`500 Internal Server Error`、`502 Bad Gateway`、`503 Service Unavailable`、`504 Gateway Timeout`；不區分大小寫，數字與片語須配對。
- 裸數字、Story ID、URL／query 不形成狀態證據；沒有狀態不代表沒有 upstream HTTP failure。上游 500 不等於本服務回傳的 HTTP 502，也不能證明 Cookie 狀態。
- HTTP 429 優先映射限流、HTTP 404 映射 Story availability；僅有 5xx 保留一般失敗分類，不推測平台內部原因。

合成事件範例：

```json
{"event":"extraction_failed","request_id":"0123456789abcdef0123456789abcdef","platform":"instagram","outcome":"failed","duration_ms":12.5,"reason_code":"extraction_failed","failure_stage":"extractor_process_unclassified","extractor_diagnostic_source":"datajob_error","extractor_error_type":"http_error","extractor_exit_code":0,"extractor_http_statuses":[500]}
```

### 離線擷取失敗摘要

`scripts/summarize_extraction_failures.py` 從標準輸入讀取既有的無前綴 JSON 日誌，只統計 `extraction_failed` 事件，依 `platform`、`reason_code` 與 `failure_stage` 的固定白名單計數，並列出對應本指南段落的排查方向。它不連外、不寫檔，也不輸出任何輸入原文、request ID 或自由文字；白名單外的值一律歸入「（未知）」，缺漏或 null 為「（未提供）」。「未知或缺漏值」的階段合計另含服務已正規化的 `unknown`；明細仍分列 `unknown`、「（未知）」與「（未提供）」，每筆只計一次，`unknown` 也保留固定排查方向。格式錯誤的行只計入略過數；單行內容（不含換行）超過 16384 bytes 即整行略過，其後看似合法的尾段也不計。工具逐行讀取、分類後即丟棄，不保留原始行，只累加固定分類計數，因此記憶體用量不隨輸入筆數增加，可直接串接長時間範圍的日誌。

```bash
docker compose logs --no-log-prefix --since 1h app \
  | uv run --locked python scripts/summarize_extraction_failures.py
```

零筆失敗不代表服務正常：日誌可能缺漏、已輪替或時間範圍不足，請同時核對「其他事件」與略過數。以下合成輸入可重跑，用來確認工具版本與輸出格式：

```bash
printf '%s\n' \
  '{"event":"extraction_failed","platform":"instagram","outcome":"failed","duration_ms":12.5,"reason_code":"story_unavailable","failure_stage":"extractor_platform_error"}' \
  '{"event":"extraction_failed","platform":"instagram","outcome":"failed","duration_ms":9.0,"reason_code":"story_unavailable","failure_stage":"extractor_platform_error"}' \
  '{"event":"extraction_complete","platform":"x","outcome":"success","duration_ms":8.0,"item_count":2}' \
  '{"event":"extraction_failed","platform":"x","outcome":"failed","duration_ms":4.0,"reason_code":"extraction_failed"}' \
  'not-json' \
  | uv run --locked python scripts/summarize_extraction_failures.py
```

預期輸出：

```text
擷取失敗摘要（只統計 extraction_failed 事件）
擷取失敗事件：3
其他事件：1
略過：格式錯誤 1、超長 0
未知或缺漏值：平台 0、原因 0、階段 1

筆數  平台          原因                              階段
   2  instagram     story_unavailable                 extractor_platform_error
   1  x             extraction_failed                 （未提供）

排查方向：
- extraction_failed：無法細分的失敗；依同列的 failure_stage 排查。見 OPERATIONS.md#failure-stage
- extractor_platform_error：已命中驗證、可見性或限流分類；依公開原因處理。見 OPERATIONS.md#instagram-story-extraction-diagnostics
- story_unavailable：不細分過期、刪除或不可見；核對精確網址與帳號可見性。見 OPERATIONS.md#instagram-story-extraction-diagnostics
- 未知或未提供的原因／階段沒有固定對照，請核對日誌來源與服務版本。
```

<a id="instagram-extractor-compatibility"></a>
## Instagram extractor 相容性排查

零退出的 DataJob error 仍可能是擷取失敗。依序排查，不先重建運作中的服務：

1. **核對 source pin 與 runtime。** 版本以 `pyproject.toml`／`uv.lock`、映像 pin 以 `Dockerfile` 為準。遇到 `service app is not running`，先依[既有部署與停止](#既有部署與停止)用 Compose labels 找到真正的 project／service 與容器，再查 source 與映像身分；以下 `<…>` 須換成實際值：

   ```bash
   git rev-parse HEAD
   git status --short
   docker inspect --format '{{.Id}} {{.Image}} {{.Config.Image}}' '<container>'
   docker image inspect --format '{{.Id}} {{json .RepoDigests}}' '<image-id>'
   docker exec '<container>' gallery-dl --version
   docker logs --since 10m '<container>'
   ```

2. **驗證 contract。** 執行 `uv run python scripts/verify_gallery_contract.py`，核對已安裝套件、`--resolve-json`、離線 DataJob 格式及 adapter；不使用真實 Cookie 作 fixture。
3. **核對影片來源。** 目前 pinned `gallery-dl` 對單則與清單 Story 採預設模式，不強制 `extractor.instagram.videos=merged`；Instagram Post／Reel 繼續使用 merged。已驗證的 Story 出現 `ytdl:` pseudo URL 時，只取同一 URL media record 的 top-level 非空 `video_url` 作候選。
4. **維持來源安全邊界。** `video_url` 搬移只是候選轉換，不是安全授權：既有 HTTPS URL 形狀檢查與 downstream host／port／DNS A／AAAA／IP／redirect／MIME／byte-limit 政策都必須通過。missing／unsafe source fail closed；不 unwrap `ytdl:`、不向其他 record／directory／queue／nested metadata 借 URL，也不新增 generic downloader 或 retry。
5. **查官方 release notes。** 比對觀察到的行為與候選版本修正，再決定是否升級，不以版本更新本身宣稱修復。
6. **驗證 candidate image。** 依[升級與 rollback](#升級與-rollback)及[自動化檢查](#自動化檢查)完成隔離驗證與 gate。
7. **最後才改 classifier。** 有安全診斷與合成 fixture 才評估窄範圍規則；不以泛用 `redirect`／`failed` 字串推論驗證失敗。

此相容性處理不表示所有 `KeyError: 'width'` 或 HTTP 403 都由相同原因造成；configured Story 模糊 403 仍依既有一般錯誤契約處理。

<a id="story-graphql-靜態資源與-connect-proxy"></a>
### Instagram GraphQL 靜態資源與 CONNECT proxy

**適用範圍：** Story 的帳號與內容查詢，以及擷取器已登入（配置 Cookie）時的貼文與 Reel。匿名貼文與 Reel 使用另一個端點，不需要下述靜態資源。

Story 帳號解析從個人頁讀取 `profile_id`，再查詢 `PolarisProfilePageContentQuery`。這是同一受限子程序內的操作，不是第二次擷取；共用總期限、唯讀 Cookie 與 CONNECT proxy，不重試。`user-strategy` 已由上游移除。

尋找 GraphQL `doc_id` 時，擷取器會從 `static.cdninstagram.com` 讀取 JavaScript。只允許此精確主機，仍須驗證 HTTPS CONNECT、443、DNS A／AAAA 公開 IP 並固定連線目的地。若頁面回 200、靜態資源卻出現 `ProxyError`／CONNECT 403，先查執行中映像的白名單；本機代理也可能回 403。白名單更新須建置並替換映像，重啟舊映像無效。

Cookie 檔案存在、同步、格式／權限檢查通過、瀏覽器可見或一般貼文成功，都不能證明 Story session 有效。驗收分列：

- **Deterministic fake-extractor／container：** `tests/unit/test_gallery_dl_contract.py` 與 `tests/integration/test_download_server.py::test_pinned_story_user_resolution_downloads_exact_media_over_real_http` 使用合成平台回應與媒體，後者透過本機 HTTP 驗證完整及中斷下載。
- **候選映像：** 記錄該映像的安全檢查結果。
- **owner-controlled live Story 重試：** 依[人工驗收](#人工-smoke-驗證)核對單一主要媒體、檔名、完整下載與清理。關閉 generated preview 且無封面時，placeholder 是正常結果。無有效授權案例時記「實際恢復未確認」。

## 故障排除

| 症狀 | 處置 |
| --- | --- |
| Service unhealthy／程序無法啟動 | 依[容器存活檢查](#容器存活檢查)手動探測，並查容器日誌與 executable；先核對 image 身分再決定重建。 |
| 擷取失敗／`post_unavailable` | 核對 URL 與平台可見性；Story 依[診斷表](#instagram-story-擷取診斷)。 |
| `local_rate_limited` | 依 `Retry-After` 等待 slot／限流窗口；勿直接提高併發。 |
| `token_not_found`／`token_expired` | 重新分析；token 可能到期或隨程序重啟清除。 |
| `capacity_exceeded` | 等待 token 到期；提高容量前審查 memory limit。 |
| `unsafe_destination`／`upstream_media_invalid` | 查 contract、目的地與媒體驗證，不繞過安全檢查。 |
| 預覽 fallback | 查 CDN poster、generated preview 設定及 FFmpeg；見[預覽與縮圖](#預覽與縮圖)。 |

每次 extraction 只嘗試一次，不會 anonymous retry；公開 response 不暴露 operator session 細節。

## 升級與 rollback

1. 核對 source、lockfile 與目前 image 身分，保存可回復的 image ID／digest；可變 tag 不是不可變版本。
2. 依[自動化檢查](#自動化檢查)執行 contract 與隔離 smoke。使用唯一 tag 建置 candidate image，對該 candidate 核對 gallery-dl／FFmpeg runtime、`/healthz`、container limits 及 security gate；另一個 smoke image 通過不能代替 candidate 驗證。
3. Gate 通過後，在 deployment override 將 `image:` 指向已驗證的不可變映像 reference，再以原 project 與完整 overlays 執行 `docker compose up -d --no-deps app`。Live 平台檢查依[人工 smoke 驗證](#人工-smoke-驗證)，不作為 CI／release gate。
4. Rollback：將 `image:` 恢復為先前的不可變 reference，再執行相同啟動命令。若需從 source 重建，須連同 lockfile 與映像 pin 核對，不能假設重建等同原 image。

替換映像同樣適用[重啟的影響](#既有部署與停止)。部署紀錄保存 source、image ID／digest、gate 結果與 rollback reference，不把單次版本紀錄寫入通用指南。

### gallery-dl 新版檢查與雙版本對照

新版通知、離線對照與部署分成三段，各自需要人工決定；前兩段都不會改動 pin、鎖檔、映像或執行中的服務。

**1. 查詢新版。** `gallery-dl release check` 工作流程每週一及手動觸發時查詢 PyPI，把目前版本、適用且未撤回的最高穩定版與官方連結寫入 Actions 摘要。它只有讀取權限，不安裝候選，也不建立議題；GitHub 只在預設分支執行排程。本機可執行同一檢查，或用已下載的 PyPI simple JSON 離線核對：

```bash
uv run --locked --extra dev python scripts/check_gallery_release.py
uv run --locked --extra dev python scripts/check_gallery_release.py --index-file '<index.json>'
```

每版至少要有一個適用檔案才會列入：套件名稱須為 gallery-dl、未撤回、允許 Python 3.12；wheel 還須符合 CPython 3.12 的直譯器、ABI 與平台標籤，來源發行檔則不看標籤。平台以執行檢查的主機為準，因此通知只代表該環境有可安裝的檔案，候選映像仍須另行驗證。

退出碼 `0` 表示已完成比對（不論有無新版），`2` 表示逾時、連線失敗、格式無效或沒有任何適用版本。看到「無法確認」時應重試或直接查看官方頁面，不能當成已是最新版。摘要若提示目前版本不在適用清單，先確認是否已被上游撤回。

**2. 離線對照。** 先閱讀目前版本與候選之間每一版的官方 release notes，留意 Instagram Post／Reel／Story、X 與授權變更，再指定精確穩定版本：

```bash
uv run --locked --extra dev python -m scripts.compare_gallery_versions \
  --candidate '<version>' --output "${TMPDIR:-/tmp}/gallery-compare.json"
```

工具從 `HEAD` 匯出兩份暫存副本並各建 uv 環境，只在候選副本更新 pin、鎖檔與授權版本，結束後刪除；未提交的變更不列入比較。兩端執行的合成案例探針也取自報告所列的同一提交；修改 `scripts/gallery_case_probe.py` 後須先提交才會生效，提交內缺少探針時會直接停止。需要能連線 PyPI 下載套件，測試本身不連線平台、不讀 Cookie。兩端各執行 `verify_gallery_contract.py`、API 與診斷測試，再比較合成案例的平台、數量、順序、尺寸、檔名、選用來源及公開錯誤碼。

| 退出碼 | 意義 | 處理 |
| --- | --- | --- |
| `0` | 離線結果相符 | 繼續第 3 段；仍不可直接部署 |
| `1` | 有新回歸或語意差異 | 逐項判讀欄位差異；即使看似改善（例如新增影片長度）也須確認前端與契約可接受 |
| `2` | 證據不足或無法比較 | 處理既有失敗、未執行項目、版本不符或無關依賴漂移後重跑 |

- **改善仍須審閱。** 基準失敗而候選恢復的案例列在「改善」，但只要欄位有差異就回傳 `1`。例如基準只取得一張圖、候選取得預期的兩張，首圖寬度卻從 1600 降至 640：

  ```text
  ### 改善（1）

  - `case:x-mixed`（含語意差異，須人工審閱）
    - `count`：`1` → `2`
    - `items[1].width`：`1600` → `640`
  ```

  JSON 報告同時記錄 `"decision": "incompatible"` 與 `"deployable": false`。只有測試由失敗轉為通過、案例語意完全相同時，才可能得到 `0`。
- **未執行的案例。** 合成回應只接受 `ROUTES` 列出的 HTTPS 主機、方法、路徑與 GraphQL 操作。套件發出其他請求時不會連外，該案例列為「未執行」；登入與 429 案例也一樣。先核對上游端點變更，再補上路由與合成內容並提交，不可放寬成萬用比對。
- **排查子程序失敗。** 錯誤只顯示階段、固定原因（逾時、無法啟動、失敗與退出碼、輸出格式無效），不引用原始輸出。需要細節時，在另外的暫存 worktree 手動執行該階段的指令；輸出可能含憑證、媒體網址或 DataJob，只在本機檢視，不要貼到議題、日誌或報告。
- 真實套件案例只替換 HTTP 回應；靜態 fixture 只驗證本專案正規化。X 登入後的交易識別碼由平台網頁腳本推導，不在涵蓋範圍，也無法證明真實平台可用。
- 報告只含檢查名稱與正規化欄位，來源網址以雜湊表示。工具沒有候選映像的證據，因此部署結論固定為「不可部署」。

**3. 升級與候選映像。** 取得升級授權後才修改工作區，並完成下列清單：

- [ ] 同步 `pyproject.toml`、`uv lock` 產生的 `uv.lock`、`LICENSES/gallery-dl.txt` 的版本與 release 連結；確認授權條款未變。
- [ ] 以唯一 tag 建置候選映像，記錄 image ID；在該映像核對 `gallery-dl --version`、`/healthz` 與執行限制。
- [ ] 對同一 image ID 執行 `uv run --locked --extra dev python scripts/security_gate.py --image '<candidate-image>'`，退出碼須為 `0`。
- [ ] 視需要由擁有者以自有內容執行[人工 smoke 驗證](#人工-smoke-驗證)。
- [ ] 記錄回退點：先前的 pin、`uv.lock`、授權檔與已驗證映像的 image ID／digest。回退時四者一併還原，並依上節步驟 4 重新啟動。

### Alpine runtime 修補與版本核對

Dockerfile 固定 Python 基底映像 digest、Alpine 3.24、FFmpeg `8.1.3-r0`、PCRE2 及以下 APK 版本：

`brotli-libs=1.2.1-r0`、`krb5-libs=1.22.3-r0`、`libexpat=2.10.0-r0`、`libx11=1.8.14-r0`、`musl=1.2.6-r3`、`musl-utils=1.2.6-r3`、`zlib=1.4-r0`。

缺少指定版本或相依衝突時停止建置，勿改用 `apk upgrade`、edge 或漏洞例外。修補後核對 APK 清單、`ffmpeg -version`、授權聲明與 smoke 版本檢查。依上節重新驗證候選映像、縮圖和媒體交付，不得沿用修補前的掃描結果。只回退至已驗證的映像。

## 自動化檢查

依變更範圍執行；`<candidate-image>` 替換為已建置的唯一 candidate tag 或 image ID：

```bash
uv run python scripts/verify_gallery_contract.py
docker compose config --quiet
uv run python scripts/container_smoke.py
uv run python scripts/check_nginx_config.py
uv run python scripts/security_gate.py --image '<candidate-image>'
```

- `verify_gallery_contract.py` 為離線套件／adapter 驗證，不代表真實平台可用。
- `container_smoke.py` 需要 Docker daemon，使用獨立 project、動態 port、每次專用 image tag，驗證 health、執行限制、tmpfs、10 秒 graceful stop，並以假 Cookie／fake extractor 驗證 Story 日誌。不重標記共享映像或替換既有服務。
- `check_nginx_config.py` 使用本機 Nginx 或固定 digest 的 Docker 映像驗證語法。
- `security_gate.py` 使用 `pip-audit` 稽核鎖定的正式相依套件，並以本機 Trivy 或固定 digest 的 Trivy 容器掃描指定 candidate；需可用的 Docker 與掃描資料來源。HIGH／CRITICAL finding 依 gate policy 阻擋。例外只接受 `security/vulnerability-exceptions.json` 中精確 CVE/package、版本、artifact digest、owner、理由、mitigation、expiry；不匹配、wildcard 或過期均失敗。Decoder policy 未通過時 generated preview 保持停用。

程式品質與各層測試入口見 [README](README.md#測試與品質檢查)及 [AGENTS.md](AGENTS.md#7-測試與驗證)。只調整操作文件時，可先執行文件與 smoke 工具契約測試，不需連線真實平台：

```bash
uv run --locked --extra dev pytest -q tests/test_readme.py tests/test_operations_docs.py tests/test_manual_smoke.py tests/test_mcp_smoke.py
```

## 媒體資源基準

`scripts/benchmark_media_resources.py` 在本機以合成負載量測前端操作耗時與服務程序成本，用於重構前後同機對照。它只啟動 `tests/integration/benchmark_server.py`（正式 app factory 加合成 extractor 與媒體來源），不連線任何平台、不讀 Cookie，也不調整正式服務參數或新增常駐監控。量測伺服器只放寬限流時間窗與 token 容量，讓同一程序可連續跑完所有樣本。

前置條件：

- Linux（以 `/proc` 取樣服務程序），可用的 repository checkout 與 dev 相依套件。
- 以專案鎖定的 CLI 安裝 Chromium：`uv run --locked --extra dev playwright install chromium`。
- 量測期間避免其他高負載工作；基準與候選須在同一主機、同一執行環境下執行。

| 案例 | 負載 | 主要數值 |
| --- | --- | --- |
| `first_preview` | 單篇十張圖 | 送出至首張預覽可見、全部預覽完成 |
| `story_list` | 二十則 Story 清單 | 同上 |
| `group_switch` | 批次五組、各十張圖 | 全部預覽完成、依序切到每組的定位耗時（減少動態效果） |
| `video_stream` | 128 MiB 分段產生的影片 | 資料夾下載串流到只計數的接收端，耗時與實際位元組數 |
| `analyze_clear` | 分析後立即清空，三十輪 | 每輪清空後固定等待兩秒的常駐記憶體、仍在途的請求與下載租約 |

每個案例使用獨立伺服器程序，先預熱一輪，再取五輪有效樣本。每輪另記服務 CPU 時間（起迄累計差）與每 100 ms 取樣的峰值常駐記憶體。執行單一案例：

```bash
uv run --locked --extra dev python scripts/benchmark_media_resources.py run \
  --case first_preview --output "${TMPDIR:-/tmp}/sns-media-benchmarks/baseline.json"
```

`--case` 可重複指定，或用 `--case all` 依序執行五案（`analyze_clear` 單案約需七分鐘）。報告只含環境摘要（主機名稱只記雜湊）、修訂版、負載參數、各輪原始數值與中位數，不含 token、網址或伺服器日誌。請求數、預覽數、傳輸位元組數不符，或取樣不足，都視為無效樣本：工具以非零狀態結束且不寫出報告。中途按 Ctrl-C 或收到終止訊號時，會停止伺服器與瀏覽器並刪除暫存目錄，同樣不寫出報告。

### 比較與複測

```bash
uv run --locked --extra dev python scripts/benchmark_media_resources.py compare \
  "${TMPDIR:-/tmp}/sns-media-benchmarks/baseline.json" \
  "${TMPDIR:-/tmp}/sns-media-benchmarks/candidate.json"
```

比較前會逐份核對報告，雙方共同缺漏也不算相符。可比較的報告須具備：

- 至少一個已知案例、下列環境欄位，以及預熱 1 輪、樣本 5 筆的取樣設定。以 `--samples` 或 `--warmup` 改變次數的報告只供除錯，不能比較。
- 每案負載參數與目前工具一致，並有五筆樣本；每筆都有 CPU 時間、峰值常駐記憶體與該案耗時，數值須有限且非負。
- `video_stream` 每筆實際傳輸量等於宣告的影片大小；`analyze_clear` 每筆有完整三十輪的常駐記憶體、未釋放請求與租約，且摘要與各輪相符。

只含單一案例的兩份報告可以互相比較，不要求其餘四案。

比較一律由各輪原始數值重算中位數，逐項列出「基準 → 候選（差異百分比）」。退出碼：`0` 全部可比較且無待複測項，`1` 有待複測項，`2` 有無法比較的項目或報告檔無法讀取（與待複測並存時為 `2`）。

- **無法比較**：環境欄位（作業系統、核心、架構、Python、CPU 數、主機雜湊、Chromium、Playwright）或取樣設定缺少或不符時，全部案例都不比較；負載參數、樣本數、傳輸量或清空輪次不符時該案例不比較；任一輪缺少某指標時該指標不比較。輸出會指出是基準或候選、第幾筆樣本與原因，請重新量測，不要補填數值。這些情況都不輸出改善比例。只有修訂版與服務版本允許不同，因為它們是要對照的對象。
- **待複測**：耗時、CPU 時間或峰值常駐記憶體的中位數增加超過 20% 時標記「待複測」，例如首張預覽從 500 增為 650 毫秒會顯示 `+30.0%`。基準為零時只列絕對差。
- **未釋放工作**：`analyze_clear` 的未釋放請求與租約只列絕對數，候選任一輪大於零即標記待複測，不以百分比表示。

標記待複測時，先在同一主機重跑基準與候選各一次（建議交錯執行），兩次都超過門檻才視為回歸。比較結果只作為後續調整依據，工具不會自動修改正式併發、預覽或限流設定。

量測限制：

- CPU 時間來自 `/proc` 的累計 tick，解析度通常為 10 ms；短案例（如 `first_preview`）的 CPU 差異容易落在雜訊內，應搭配多輪原始數值判讀。
- 常駐記憶體每 100 ms 取樣一次，短於取樣間隔的峰值可能漏記；每輪起迄另補一次讀值。
- 瀏覽器耗時在頁面內以 `performance.now()` 計時，切組以 `requestAnimationFrame` 輪詢定位，解析度約一個畫面更新週期。
- `analyze_clear` 的服務程序在各輪之間保留尚未過期的 token，後段樣本的常駐記憶體可能略高；比較時兩邊條件相同。
- 合成負載不含真實平台延遲與網路變化，不代表實際使用速度。

<a id="owner-controlled-manual-smoke-tests"></a>
## 人工 smoke 驗證

只使用 owner-controlled 公開貼文，或配置帳號可見且有權測試的內容；這是部署特定人工檢查，不是 CI／release gate。工具要求六種一般貼文案例；Story 為選用。

owner-controlled Story URL 須當下有效，通常約 24 小時內失效。不得寫入 repository、CI、artifact、log 或 shell command history。下例使用 Bash，先替換六個一般貼文 placeholder；Story 由隱藏輸入取得，在 repository 之外建立 owner-only 暫存檔並自動清除，直接 Enter 可略過：

```bash
(
  set +x
  story_args=()
  IFS= read -r -s -p '選用精確 Story URL（Enter 略過）：' story_url || exit 1
  printf '\n'
  if [ -n "$story_url" ]; then
    story_url_file="$(mktemp /tmp/sns-media-list-story.XXXXXX)" || exit 1
    trap 'rm -f -- "$story_url_file"' EXIT
    trap 'exit 130' HUP INT TERM
    chmod 600 "$story_url_file" || exit 1
    printf '%s\n' "$story_url" >"$story_url_file" || exit 1
    story_args=(--instagram-story-file "$story_url_file")
  fi
  unset story_url
  uv run python scripts/manual_smoke.py \
    --instagram-image 'https://www.instagram.com/p/OWNER_CONTROLLED_IMAGE/' \
    --instagram-reel 'https://www.instagram.com/reel/OWNER_CONTROLLED_REEL/' \
    --instagram-mixed 'https://www.instagram.com/p/OWNER_CONTROLLED_MIXED/' \
    --x-image 'https://x.com/owner/status/OWNER_CONTROLLED_IMAGE' \
    --x-video 'https://x.com/owner/status/OWNER_CONTROLLED_VIDEO' \
    --x-gif 'https://x.com/owner/status/OWNER_CONTROLLED_GIF' \
    "${story_args[@]}"
)
```

工具預設驗證 extraction 與下載首個 byte；加 `--verify-previews` 可檢查 raster preview，預設 placeholder 不符合此檢查。這不等於整檔下載驗證，完整保存仍須依[下載診斷](#安全下載診斷)核對。非預設服務位址用 `--base-url` 指定。

輸出只保留 case label、status、item count 與 outcome，不得記錄 URL、token、Cookie 或 upstream media URL。Cookie 輪替後先確認新的 extractor process 已讀取新檔，再做人工檢查；preview／download 仍不得攜帶 Cookie。

### 桌面書籤工具驗收

依 [README](README.md#桌面書籤工具)分別測試拖曳與手動安裝。書籤固定使用安裝時的服務 origin 與 pathname，不含 query 或 fragment；入口變更須重裝。

1. 在 Instagram、X 各選一個 owner-controlled 來源點書籤。新分頁應只預填單筆網址，不自動聚焦；按「分析」前不發出擷取或媒體請求。
2. 確認 `#source=` 首次載入即移除，重新整理不再帶入。解碼後上限 2048 字元；無效、重複或混入其他參數時應報錯。
3. 確認 `noopener,noreferrer` 生效：`window.opener === null`、`document.referrer === ''`，主文件無來源 Referer 或 query。書籤不讀 Cookie 或頁面內容，但瀏覽器歷史同步、擴充套件仍可能看到來源網址。
4. 分別驗證已登入與需登入的反向代理入口。跳轉丟失 fragment、網站政策或瀏覽器阻擋書籤時，改用手動貼上，不自動重試，也不放寬 CSP、CORS 或驗證。

本機 Chromium 合成測試只驗證分頁隔離與預填。實際書籤列、來源網站及登入跳轉未實測時，記錄「未執行」。

### 檢視器人工驗收

先執行 `uv run --locked --extra dev pytest -q tests/browser/test_media_viewer.py tests/browser/test_viewer_gestures.py tests/integration/test_viewing_server.py`。合成影片見[測試素材說明](tests/fixtures/viewer-video.md)。引擎不可用時記錄 skipped；Playwright WebKit 無法代替真機 Safari。

部署及 owner-controlled 內容的選用人工檢查：

1. 桌面與手機直／橫向測試圖片縮放、平移、長檔名及操作列。用按鈕、滑動與縮圖切換同組項目，確認首尾不循環、選取與卡片同步。
2. 開啟影片但不按播放，確認沒有原始影片 GET；按播放後確認時間確實前進、可暫停，來源支援時可定位。保留 native controls／playsinline；不自動播放下一則、不預載相鄰原始媒體。
3. 播放中切換、Esc／關閉、群組重新分析與離頁，確認舊聲音／畫面停止；檢查可控的 src 已解除，server 觀察 disconnect 後 slot 可再次使用。不要宣稱此時所有在途網路 bytes 已瞬間歸零。
4. 檢查鍵盤 Tab 不移到背景、關閉回有效入口、影片原生左右鍵不切換項目。以有效／過期參照分別確認一般安全錯誤及明確的群組重新分析；新結果清空舊選取，其他群組不變。
5. 分別記錄實際使用的 Chromium、Firefox、WebKit／Safari 與真機結果。Codec 不可解碼、CDN 拒絕正確 Range、完整 deadline 或 429 都不是 token 過期證據；保留原下載途徑，不為 smoke 放寬安全限制。

人工檢查仍不得保存來源 URL、token、Cookie、upstream URL、含敏感畫面的 screenshot 或 raw response；不因本機測試通過而宣稱原平台／所有手機已驗收。
