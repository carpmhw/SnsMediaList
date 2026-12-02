# SNS Media List 操作指南

本指南供服務管理者部署、設定與排錯使用。所有指令在儲存庫根目錄執行；範例以 Bash 為準。套件版本以 [`pyproject.toml`](pyproject.toml)／[`uv.lock`](uv.lock)、映像 pin 以 [`Dockerfile`](Dockerfile)、設定預設值以 [`config.py`](src/sns_media_list/config.py) 為準；功能範圍與本機開發見 [README](README.md)。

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

- 不得將 Cookie value、credentials、extractor config、proxy credentials、token、request body 或完整 upstream media URL 放入 environment、command line 或 log。
- 平台 Cookie 只能透過下方 read-only file mount 提供；服務仍須維持 loopback binding 或受信任 ingress。
- 維持 Uvicorn `--no-access-log`；application 與 reverse proxy 都不得記錄 token path 或 raw extractor output，也不得為排錯略過 host、DNS、MIME、redirect 或 byte-limit check。

## 部署

需求：Docker Engine、Docker Compose v2、可解析對外 HTTPS 目的地的 DNS，以及私人或可信任的 operator 環境。本服務不是公開匿名 proxy。需要執行 `uv run` 的維運腳本時，另依 [README 本機開發](README.md#本機開發)安裝 Python 3.12、uv 與開發相依套件。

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

不掛載持久 media／token volume。Token、限流、快取與 MCP session 都是 process-local；維持單一 process／worker，不能直接增加 worker 或副本來共用這些狀態。

### 既有部署與停止

操作既有部署前，先依 Compose labels 找出實際的 project、service 與容器。在目前目錄執行 `docker compose ps` 沒有結果，或出現 `service app is not running`，不代表主機上沒有運作中的服務：

```bash
docker ps --filter label=com.docker.compose.service=app --format '{{.ID}} {{.Names}} {{.Image}} {{.Label "com.docker.compose.project"}} {{.Label "com.docker.compose.service"}}'
```

後續指令沿用相同 `-p <project>`、`-f` 檔案與 Cookie overlays，避免啟動第二個 project。

| Compose 檔案 | 用途 |
| --- | --- |
| `docker-compose.yaml` | 基本服務使用匿名擷取；MCP 與 generated preview 預設關閉 |
| `docker-compose.instagram-auth.yaml` | 掛載 Instagram Cookie |
| `docker-compose.x-auth.yaml` | 掛載 X Cookie |
| `docker-compose.mcp.yaml` | 明確啟用同一 port 的 MCP endpoint |
| 自行管理的 override | 指定已驗證映像、環境變數、公開 origin 或部署入口 |

所有範例都須帶入該部署完整的 `-p`／`-f` 組合，以及原先的插值變數；以下為基本部署的停止方式：

```bash
docker compose stop -t 10 app
docker compose down
```

`stop` 停止服務，`down` 另移除該 project 的容器與網路。

**重啟的影響：** 停止、重新啟動或重新建立容器（包括套用設定、切換 overlay、升級與 rollback）都會清除所有 process-local 狀態。已發出的媒體 token、限流計數、縮圖快取與 MCP session 都無法恢復，使用者須重新連線並重新分析。其他章節提到「重新建立 app」時皆適用此說明。

## 設定

應用程式設定使用 `SNS_MEDIA_` 前綴，啟動時驗證；下表列出常用設定及預設值，完整欄位及合法範圍見 `src/sns_media_list/config.py`。本機 Uvicorn 從 process environment 讀取設定，不會自動載入 `.env`。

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

非預設 port 可在目前 shell 中保留，供後續 Compose 指令使用：

```bash
export SNS_MEDIA_HOST_PORT=8080
docker compose config --quiet
docker compose up -d
curl --fail http://127.0.0.1:8080/healthz
```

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

將 Netscape `cookies.txt` 放在受限目錄，確認 container UID 10001 可讀，再使用對應 override：

```bash
# Instagram
SNS_MEDIA_INSTAGRAM_COOKIE_HOST_FILE=/srv/secrets/instagram.cookies.txt \
  docker compose -f docker-compose.yaml -f docker-compose.instagram-auth.yaml up -d --build

# X
SNS_MEDIA_X_COOKIE_HOST_FILE=/srv/secrets/x.cookies.txt \
  docker compose -f docker-compose.yaml -f docker-compose.x-auth.yaml up -d --build
```

部署前可將 `up -d --build` 改成 `config --quiet` 驗證 Compose。Override 只掛載 read-only file，並停用 Cookie 更新；不使用 override 即為匿名模式。

同時啟用兩平台時合併兩份 overlays，並在後續指令保留相同路徑與組合；需要 MCP 時再加 `-f docker-compose.mcp.yaml`：

```bash
export SNS_MEDIA_INSTAGRAM_COOKIE_HOST_FILE=/srv/secrets/instagram.cookies.txt
export SNS_MEDIA_X_COOKIE_HOST_FILE=/srv/secrets/x.cookies.txt
docker compose -f docker-compose.yaml \
  -f docker-compose.instagram-auth.yaml -f docker-compose.x-auth.yaml config --quiet
docker compose -f docker-compose.yaml \
  -f docker-compose.instagram-auth.yaml -f docker-compose.x-auth.yaml up -d --build
```

輪替時撤銷舊 session。Application 不快取 Cookie：保留 inode 覆寫 host file 後，新的 extractor process 會重新讀取；若用 rename 更換 inode，以原部署設定重新建立 container，確保掛載新檔。進行中的 process 不會熱重載。

短效 token 不含 Cookie；Cookie 輪替不會自動撤銷已發出的 token，須等待 TTL 到期或重新啟動 service。CDN preview／download 不會攜帶 Cookie，需要 session 的 CDN 會 fail closed；兩平台共用 UID，並非 per-platform sandbox。

回復匿名模式：以原 project 和全部使用中的 overlays 執行 `docker compose down`，再以相同 project、不含 auth overlays 的設定啟動；同時撤銷平台 session。重建的影響見[既有部署與停止](#既有部署與停止)。

<a id="mcp-deployment"></a>
## MCP 部署

MCP 預設關閉，啟用時在同一 port 提供 `/mcp` **Streamable HTTP** 與單一 `extract_media`。沿用 loopback host publish、單 worker、唯讀 filesystem 與既有 CONNECT proxy／Cookie 邊界；`/healthz` 始終只表示 liveness，不建立 MCP session 或連線平台。

### 啟用與協定 smoke

```bash
docker compose -f docker-compose.yaml -f docker-compose.mcp.yaml config --quiet
docker compose -f docker-compose.yaml -f docker-compose.mcp.yaml up -d --build
uv run python scripts/mcp_smoke.py http://127.0.0.1:8000/mcp
uv run python scripts/mcp_smoke.py http://127.0.0.1:8000/mcp --mode legacy
```

已有部署先依[既有部署與停止](#既有部署與停止)確認 Compose labels，沿用**相同 project**、原 `-p` 與完整 Cookie／image overlays；啟用 overlay 只改 environment，不新增 port。Base Compose 的 `SNS_MEDIA_MCP_ENABLED` 為固定 false，單改 shell／`.env` 不會啟用 MCP。本機 Uvicorn 可用 `SNS_MEDIA_MCP_ENABLED=true`，仍須 `--workers 1 --no-access-log`。

Smoke 預設只驗證連線、SDK 所需的 initialize／version negotiation、server 名稱與唯一 tool schema，不呼叫 Instagram／X。現代協定可能沒有 session ID，不能據此判定失敗。選用 live extraction 使用 `--url-file <暫存 URL 檔>`，僅限 owner-controlled 內容；不把真實 URL 放入 repository、CI、log 或 shell command history，完成後移除暫存檔。輸出不回顯 URL、token 或結果全文，live smoke 不作為 release gate。

### 設定與 request budget

- `SNS_MEDIA_MCP_ENABLED=false`：不建立 SDK server／manager，`/mcp` 404。
- `SNS_MEDIA_MCP_MAX_REQUEST_BODY_BYTES=65536`：合法範圍 1–1048576 bytes；僅接受未壓縮 JSON。Declared 與 streamed bytes 都在 SDK parsing 前受限；超限 413，representation 不支援 415。
- `SNS_MEDIA_MCP_ALLOWED_HOSTS`／`SNS_MEDIA_MCP_ALLOWED_ORIGINS`：JSON array，各最多 **32** 筆 exact allowlist。自訂值不允許 wildcard、port glob、credentials、path、query 或 fragment；Origin 必須是完整 HTTP(S) origin。
- 兩組未自訂時保留 SDK localhost defaults；自訂 hosts 卻不提供 origins 時，所有帶 Origin 的 request 被拒絕，非瀏覽器 Client 仍須匹配 Host。
- 自訂 origins 必須同時配置 hosts；單獨 Origin allowlist 在 Settings validation 拒絕，避免啟動後全部 Host 都被 421 拒絕。
- `SNS_MEDIA_PUBLIC_BASE_URL`：optional canonical external origin，只在 MCP mapping layer 格式化 preview／download URL；預設未設定，REST API 一律保留相對連結。不能從 Request Host、X-Forwarded-Host、Forwarded、X-Forwarded-Proto、request.base_url 或 allowlist 推導。
- 所有 MCP Client 共用 `mcp` identity，預設同時最多一個 MCP extraction；REST／MCP 共用 `SNS_MEDIA_MAX_EXTRACTIONS`，不建立第二組 slot 或 queue。
- 每 60 秒最多 **10 個 MCP POST**（沿用 `SNS_MEDIA_RATE_LIMIT_EXTRACTION_ATTEMPTS`／window）：
  - 其中 9 個是一般 POST，1 個只保留給同一 session 中 active `extract_media` 的 legacy cancellation。
  - initialize、notifications、list-tools、tool calls 與 malformed POST 消耗一般額度；不匹配的 cancellation 也算一般 POST，每個 HTTP POST 只計一次。
  - 一般額度用盡時，boundary 仍讀取一個有界 body 以辨識匹配 cancellation；其他 request 回傳 HTTP 429／`local_rate_limited`／Retry-After。
  - REST／media identity churn 不會重置固定 MCP bucket；GET／DELETE 不消耗這個 POST budget。
- MCP 啟用時 extraction attempt limit 至少 2；過低的 quota 可能不足以完成 legacy handshake，建議維持預設值。固定 MCP bucket 與 client identity LRU 分離，總 retained state 上限為 identity capacity 加一個固定大小 bucket。
- SDK legacy session 固定最多 32 個，閒置期限沿用 token TTL；沒有持久 session store。Transport sessionless 不表示 token／limiters 能跨 worker，共享狀態仍只在單 process。

### 公開媒體 Origin 與 LAN override

`SNS_MEDIA_PUBLIC_BASE_URL` 的格式規則：

- 只接受 `http://host[:port]` 或 `https://host[:port]`，沿用 ASCII DNS／IP authority 政策；支援 `http://[2001:db8::10]:8000`，明確 port 須為 1–65535。
- 單一 root trailing slash 會移除，例如 `https://sns.example.com/` → `https://sns.example.com`。
- 空字串、credentials、wildcard、非 root／encoded path、query／fragment（即使只有 `?`／`#`）、whitespace、CR/LF、控制字元、反斜線、非法 authority／port／IPv6 都會在 Settings validation 被拒絕。
- 驗證時不會先修剪輸入，也不進行 DNS／HTTP 探測。

公開 URL path prefix 不受支援，部署須讓 `/api/media/` 與 `/placeholder.svg` 可在該 origin root 取得。Operator 應設定 Client 真正能存取的 canonical external origin；設定正確不代表網路一定可達。可信 LAN 可用 HTTP，正式或跨不可信網路建議 HTTPS。

以下內容放在 **deployment-owned override**，例如自己管理的 `compose.public-origin.yaml`；generic Compose 不固定 LAN IP。這個範例只配置 environment，LAN ingress 的實際 publish／proxy／ACL 沿用自己的部署設定：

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

`SNS_MEDIA_MCP_ALLOWED_HOSTS` 驗證 incoming Host，`SNS_MEDIA_MCP_ALLOWED_ORIGINS` 驗證 incoming Origin；`SNS_MEDIA_PUBLIC_BASE_URL` 則建立 outgoing media URL。三者不互相推導；公開 origin 不自動加入 allowlists、不提供 authentication，也不關閉 DNS-rebinding protection。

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

SDK DNS-rebinding protection 保持啟用；不匹配 Host 為 **421**，不匹配 Origin 為 **403**。不能以關閉防護、任意 `X-Forwarded-For` 或 wildcard 修正；檢查 proxy 真正轉送的值，不從 Host 推導 absolute media URL。

Host／Origin 防護不是身份驗證。MCP 只適合本人／可信網路或有 authentication／network ACL 的 ingress；若配置平台 Cookie，任何被允許的 MCP 使用者都可能間接使用 operator 帳號可見權限，沒有 per-user isolation。MCP 不提供 Cookie 上傳、OAuth 或憑證管理。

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

MCP `extract_media` 同樣支援 `/stories/<username>/` 帳號 Story 清單，規則與 [Web 相同](#帳號-story-清單)：

- 群組 `post_url` 為帳號 Stories canonical URL，逐則 filename／token 保持獨立。
- 最多 20 項，較低的設定仍生效；超量時回傳安全的 `isError`，不含部分 structured content，也不核發 token。
- Cookie 仍為 operator 共用工作階段，並非 Client 個別授權；不改 public origin、Host／Origin allowlist 或 REST／MCP 共用 budget。

### 結果、錯誤與排錯

Tool 成功回傳 metadata；未設定 public origin 時為 root-relative 相對 preview／download URL，Client 依明確的服務 origin 解析。設定後兩種 path 會投影為絕對連結，placeholder 亦為 `{origin}/placeholder.svg`，null preview 保持 null。文字 JSON 與 structured content 使用同一份結果；REST API、TTL／purpose／capacity、HEAD／GET、預覽與到期 410 均沿用原契約。沒有 media binary、upstream URL、headers 或 raw output，不新增 public origin、media URL 或 token 日誌。

部署後以 owner-controlled 內容呼叫 `extract_media`，核對公開 origin 並實際開啟 preview／download；另確認 `POST /api/extractions` 仍回傳相對 URL。預設 protocol smoke 只驗證協定，不證明 absolute media links 可用；人工驗收不保存真實連結／token 至 repository 或 log。

Tool failure 使用 SDK `isError=true`，文字 content 為固定 `{code,message}` JSON；沒有成功 structured content 或 internal diagnostics。Protocol／validation error 不回顯 arguments；每次 tool（包含 validation failure）都有 safe `mcp_extraction_started` 與唯一 complete／failed／aborted event，使用 server-generated request ID；既有 `mcp_server_started`／startup failure event 也僅含安全欄位。保留 `--no-access-log`，不以 debug／request dump 排錯。

上述 tool validation 指合法 RPC arguments object 內的 URL／額外欄位驗證；RPC envelope 本身無效（例如 arguments 是字串）由 SDK 回傳安全 `-32602` 等協定錯誤，未進入 tool lifecycle。取消 request ID 使用 SDK correlation 規則，數字字串與整數可相互匹配；仍須同一 session。既存 SDK logger／子 logger handlers 會被隔離，不輸出 raw SDK 訊息。

| 現象 | 檢查方向 |
| --- | --- |
| `/mcp` 404 | 確認 runtime image／有效 Compose 設定為 enabled，且不是 `/mcp/mcp`。 |
| 421／403 | 核對精確 Host／Origin 與 proxy 轉送；不放寬為 wildcard。 |
| HTTP 429 | 區分 aggregate POST window、保留 cancellation 額度與 extraction slot；handshake 也計入一般 POST budget，等待 Retry-After。 |
| 413／415 | 核對 app／proxy body limit 與未壓縮 application/json。 |
| 406 | Client Accept 必須支援 application/json 與 text/event-stream，建議使用官方 SDK Client。 |
| task-group-not-initialized | 核對 parent lifespan 是否管理 manager；不要只啟動 mounted sub-app。 |
| Client 取消後仍有工作 | 使用 SDK 預設 Streamable HTTP response 模式；legacy 必須使用同 session 的 active request ID，純 JSON 分支無現代 disconnect cancellation。 |
| 重啟後媒體／session 失效 | 見[重啟的影響](#既有部署與停止)；Client 重新連線並重新分析。 |

### 關閉與 rollback

只要恢復相對 MCP media links，可移除 deployment-owned `SNS_MEDIA_PUBLIC_BASE_URL` 並以原 project／overlays 重新建立 app；不用關閉 MCP。若回退至不含此功能的版本，沿用[升級與 rollback](#升級與-rollback) 的不可變映像流程。

移除 MCP enable override，保留相同 project、其他必要的 Cookie／image overlays，再重新建立 app。例如最小部署：

```bash
docker compose -f docker-compose.yaml up -d --no-deps app
```

或在 deployment-owned override 明確設 `SNS_MEDIA_MCP_ENABLED: "false"`。確認 `/mcp` 回到 404、health／UI／REST 正常。重建會清除 token 與 SDK session（見[重啟的影響](#既有部署與停止)）；image rollback 依[升級與 rollback](#升級與-rollback)，不把另一個 smoke image 的結果套用到實際 candidate。

## 外部入口

本服務預設只綁定 loopback。需要從其他裝置存取時，私有入口提供完整 UI／API 並配置驗證；若只需讓外部收件者開啟短效媒體連結，另建只放行媒體路徑的專用入口。

<a id="reverse-proxy-logging"></a>
### 私有 reverse proxy 與日誌遮蔽

不得記錄 token-bearing application path。請直接使用並檢查 repository 的 `deploy/nginx/sns-media-list.conf`，不要在本文件維護第二份設定：

```bash
uv run python scripts/check_nginx_config.py
```

此私有入口必須提供 authentication 或 restrictive network ACL、全站 `access_log off`、媒體路由 `proxy_buffering off`，並清除 forwarded credentials。`/api/media/` 的 `proxy_read_timeout` 必須不短於 `SNS_MEDIA_READ_TIMEOUT_SECONDS`；這是 read idle boundary，不是整檔期限。使用範例中的 Basic Auth 前須建立 deployment-owned `.htpasswd`。若只需公開短效媒體連結，另使用[媒體專用入口](#cloudflare-tunnel-媒體專用入口)。

### Trusted proxy

預設使用 socket peer address，忽略 `Forwarded` 與 `X-Forwarded-For`。只有 service 僅能經受控 proxy 存取時，才能設定：

```yaml
environment:
  SNS_MEDIA_TRUSTED_PROXY_CIDRS: '["10.0.0.0/8", "192.168.10.0/24"]'
```

Proxy 必須覆寫 forwarded client header，不可附加內容；不要信任任意 Internet client 或過大的 public CIDR。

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

媒體 hostname 只放行下列路徑：

| 公開路徑 | 方式 1 允許的方法 | 方式 2 |
| --- | --- | --- |
| `/api/media/{token}/download` | `GET`、`HEAD` | 所有方法交給 app 處理 |
| `/api/media/{token}/preview` | `GET` | 所有方法交給 app 處理 |
| `/placeholder.svg` | `GET`、`HEAD` | 所有方法交給 app 處理 |

其他路徑一律回 `404`（方式 1 由 Nginx 回應，方式 2 由 ingress 的 `http_status:404` 回應），包含首頁、`/api/extractions`、`/mcp`、`/healthz` 和原始媒體 `/view`。

不需額外登入：持有有效連結的人即可使用或轉寄，token 預設有效 600 秒。REST 與 MCP 共用 token，同用途的有效 REST token 也可在媒體入口使用。若 app 掛載平台 Cookie，只分享可交付給收件者的媒體連結。

兩種方式下，app 都以代理（方式 1 為 Nginx，方式 2 為 `cloudflared`）連入的位址作為公開訪客的 client 身分：方式 1 由 Nginx 清空 `X-Forwarded-For` 等轉送 header；方式 2 的前提是該位址不在 `SNS_MEDIA_TRUSTED_PROXY_CIDRS`（見[方式 2](#方式-2cloudflared-直接代理不使用-nginx) 的說明）。因此所有公開訪客共用同一組 per-client 配額：預設同時最多 2 個下載（`SNS_MEDIA_MAX_DOWNLOADS_PER_CLIENT`）、每 60 秒最多 120 次媒體請求（`SNS_MEDIA_RATE_LIMIT_MEDIA_ATTEMPTS`）；全域同時下載上限（`SNS_MEDIA_MAX_DOWNLOADS`，預設 4）則由所有入口共用。若私有入口與媒體入口從同一位址連入 app，且該位址未列入 `SNS_MEDIA_TRUSTED_PROXY_CIDRS`，私有入口的請求也會算在同一身分；公開訪客大量下載時，operator 可能收到 HTTP 429。

保留 app 的 `--no-access-log`；Cloudflare、Tunnel 和監控中自行配置的紀錄也不可保留或匯出完整 token URL。排錯使用 HTTP 狀態及 app 的安全結構化日誌。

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

這個做法只在 `cloudflared` 篩選 hostname 和路徑；允許路徑上的 HTTP 方法交給 app 處理，也沒有 Nginx 範例的 header 清除與代理日誌設定。需要這些控制時改用方式 1。

`cloudflared` 會將訪客的 Cookie、`CF-Connecting-IP` 與 `X-Forwarded-For` 轉送給 app。媒體路由不讀取 request Cookie，也不會轉送給上游 CDN；app 不使用 `CF-Connecting-IP`。只有在連線位址屬於 `SNS_MEDIA_TRUSTED_PROXY_CIDRS` 時，app 才會採用 `X-Forwarded-For` 的第一個值。Cloudflare 會保留訪客自帶的 `X-Forwarded-For`，再附加實際連線 IP。因此，若信任範圍涵蓋 `cloudflared` 連到 app 的位址，訪客可以自行指定限流身分。使用方式 2 時，信任範圍不可涵蓋該位址；若私有入口需要 trusted proxy，且與 `cloudflared` 從同一位址連入 app，請改用方式 1。

#### 驗收與回退

**驗收（兩種方式相同）：** 從外網請求 `http://media.example.com/placeholder.svg`，應轉址至 HTTPS，不能直接取得內容。從私有 MCP 擷取操作者有權使用的內容，確認新回傳的 URL 使用公開 HTTPS hostname；從外網檢查下載 `HEAD` 回 `204`、`GET` 可取得附件、預覽或 `/placeholder.svg` 可顯示。重複請求同一 token URL，檢查 `CF-Cache-Status` 為 `BYPASS` 或 `DYNAMIC`，再確認到期後不再交付媒體。另驗證公開 hostname 的 `/`、`/mcp`、`/api/extractions` 與 `/api/media/{token}/view` 回 `404`，私有入口仍可使用。方式 1 另確認不允許的方法（例如對 preview 送 `HEAD`）回 `404`。驗收紀錄只保留狀態與結果。

**回退：**

1. 先停止對外公開：方式 1 移除 Zero Trust 後台的公開 hostname；方式 2 移除媒體 hostname 的 DNS 路由與 ingress 規則（共用 Tunnel 的其他 hostname 不必停用）。
2. 移除 Cache Rule；方式 1 另移除專用 listener。
3. 移除公開 origin override，以原 project 與其餘 overlays 重新建立 app，MCP 會恢復原先配置的 origin 或相對連結（重建的影響見[既有部署與停止](#既有部署與停止)）。

日後若要開放首頁，另加 hostname 與獨立入口，並在該入口配置所需的驗證，媒體 hostname 不必更改。

<a id="匿名平台限制"></a>
## 支援範圍與 Story 清單

僅支援 Instagram `/p/`、`/reel/`、精確 `/stories/<username>/<numeric-media-id>/`、帳號當下 `/stories/<username>/` 清單與 X status URL。Story 匿名擷取是 best effort；Stories tray、Highlights、歷史／過期 Story、帳號首頁與裸帳號不支援。配置 Cookie 後只處理明確 URL 及帳號可見內容。本服務不會接受平台 Cookie 或 credentials 由 request 傳入，也不合併 HLS/DASH stream。

### 帳號 Story 清單

**擷取方式**

- 沿用單次受限 subprocess、相同唯讀 Instagram Cookie、CONNECT proxy、總期限與輸出上限；不逐則重新擷取，也不新增重試。
- 每則身分來自同筆 media_id，而非帳號 reel ID；依來源順序回傳每則一個主要媒體及 `instagram-<story-media-id>-1.*` 檔名。

**數量上限**

- 預設及最高 20 則，較低的 `SNS_MEDIA_MEDIA_LIMIT` 仍生效。不同 Story 候選在可用性篩選及 token 核發前計數，重複畫質只計一則。
- 超量為 422／`extraction_limit_exceeded`，整次拒絕且無新 token；不截斷、不自動拆批，請改貼單則連結。不因清單提高 timeout、輸出大小或其他資源 budget。

**空結果與錯誤**

- 合法空清單回 `story_unavailable`／404，不推斷沒有發布、已過期或不可見的唯一原因；全部不可下載維持 `no_media`。
- 第一筆 DataJob error 的分類與來源分離不變，不回傳部分成功清單；Cookie 已配置不代表 session 有效。

**選用 smoke：** 只使用 owner-controlled、當下有效且有權保存的內容，在 Web 貼上帳號 Stories URL，確認一個群組、來源順序、各自檔名與初始未選取；再勾選圖片／影片下載，並依[資料夾下載與手機驗收](#資料夾下載與手機驗收)核對實際保存結果。清單與精確 Story live smoke 都是選用項目，不作 CI／release gate；不要將真實 URL、Cookie、token 或 raw output 寫入紀錄。

## 批次、下載與 timeout

batch UI 不會改變 `SNS_MEDIA_MAX_EXTRACTIONS`；最多五個 URL 由瀏覽器循序呼叫單筆 API，不是 server job queue。媒體多選仍受現有 download limits 與 rate limit 約束，不得因 UI 批次功能任意提高 concurrency。

| 設定 | 語意 |
| --- | --- |
| `SNS_MEDIA_CONNECT_TIMEOUT_SECONDS` | 上游連線建立與 request write 的期限。 |
| `SNS_MEDIA_READ_TIMEOUT_SECONDS` | Response headers 與每次 body read 的 idle timeout；成功 read 後重新計時，不是整檔期限。 |
| `SNS_MEDIA_MEDIA_RESPONSE_TIMEOUT_SECONDS` | CDN preview 與 generated thumbnail 的完整回應期限，不套用於 attachment download。 |
| `SNS_MEDIA_MAX_DOWNLOAD_BYTES` | 單檔硬限制；先檢查可信 `Content-Length`，未知長度則串流累計，超限即中止。 |

長時間下載會持續占用 process-wide 與 per-client slot；read idle timeout、client disconnect 或取消都會關閉 upstream connection 並釋放 lease。`SNS_MEDIA_DOWNLOAD_TIMEOUT_SECONDS` 已移除，舊環境中的同名變數會被忽略，升級時應刪除。

瀏覽器可能要求多檔下載權限；「已開始下載」不代表瀏覽器或 OS 已完成檔案保存，必要時請在 client 端確認實際檔案。

### 資料夾下載與手機驗收

「下載選取項目」依必要能力判斷模式，不依品牌：HTTPS／localhost 安全環境支援資料夾 picker、檔案寫入與串流時，每批選一次資料夾；缺少能力時使用原生 fallback。手機 Edge 需核對實際版本及系統能力，Firefox 缺少能力時仍可原生下載，但儲存位置、逐檔詢問與多檔權限依瀏覽器設定，網頁不能強制預設下載位置或略過詢問。個別下載始終維持原生方式。

- 資料夾取消、拒絕權限或 picker 錯誤不會自動改用原生下載；全批不保存目錄 handle、權限或本機路徑至持久儲存／後端／日誌，每批重新選擇。
- HEAD 只驗證 token 並回 204，不連上游或預取檔案大小。每項 GET 才取得可用 Content-Length，逐段讀取、等待寫入、遵守背壓，不以 Blob 或完整 ArrayBuffer 緩衝影片。
- 顯示目前檔案及已接收 bytes；已知正整數大小才有單檔百分比，未知／零大小用不定進度。整批顯示已儲存、失敗及未處理數，不虛構總 bytes 百分比。100% 傳輸不等於成功；body 完整、長度相符（若有）且 close 成功才計為已儲存，不代表 OS 保證實體落盤。
- 同名檔案／目錄另取保留副檔名的數字後綴，例如 `media (1).jpg`，預設不覆寫；不承諾跨應用程式同時寫入時原子保留名稱。失敗／取消中止未提交寫入、不刪既有檔案，瀏覽器可能留下空白檔案，可由使用者檢查後自行移除。
- token／HTTP／傳輸單項失敗會繼續後續媒體；磁碟寫入、close、清理或目錄權限失敗停止該批。不自動重試、不新增前端 Range resume、不延長 token；過期時使用群組重新分析。後端原有 video resume 及 timeout／byte limit／rate limit 不變。
- 「停止下載」、清空或替換結果會取消受控工作，不撤回已完成檔案；原生模式已交給 browser download manager 的項目不受網頁控制。保持頁面開啟，手機切背景、鎖屏或離開頁面可能中斷；不保證背景執行或跨重載續傳，pagehide 清理屬 best effort。

人工 smoke（不屬一般 CI gate，不需真實平台 Cookie）：

1. 記錄手機系統、瀏覽器與版本、是否安全環境；在 Edge／Firefox 各檢查一遍。只使用合成 fixture 或 owner-controlled 授權內容，不記錄真實 token／URL／Cookie／本機路徑。
2. 若裝置能力支援，勾選圖片及影片，確認一次 picker 後依順序寫入；檢查進度及最後檔案可開啟、大小／內容正確。同名檔原內容應不變。
3. 分別取消 picker、拒絕權限、串流途中停止，確認沒有意外原生下載、後續項目不再開始、已完成檔案不刪除。檢查可能空檔；不要以「已開始」或 server completed 當成本機完成。
4. 能力不支援時，確認原生 HEAD／GET、瀏覽器設定的詢問及下載面板可正常使用，網頁只顯示啟動數。切換背景／鎖屏只觀察裝置實際行為，不承諾保活。
5. 證據分開列出：自動化 picker／writable **替身**、**真實 HTTP** body 與 server 清理、真機系統 picker／檔案驗收。沒有可用手機或相應能力就標「未執行」及原因，不能以 Chromium 模擬手機取代真機驗收。

## 原始媒體檢視政策

`GET /api/media/{token}/view` 與 token-only HEAD 沿用有效 download token，不核發新 token、不刷新 TTL、不改 REST／MCP extraction schema；preview token 不得取得原始媒體。HEAD 204 只表示授權當下有效，完全不連外，不能證明來源可顯示或影片可播放。未知／用途錯配為 404，仍在記憶體中的過期 token 為 410；服務重啟後原 token 不存在。

原始檢視與 attachment 下載、卡片 preview 是不同契約。檢視只允許 JPEG、PNG、GIF、WebP、MP4、WebM；MIME 必須符合 token 的媒體類型，且來源開頭最多 512 bytes 必須有相符 signature。容器 signature 不保證瀏覽器可解碼其中 codec；未支援檢視的媒體仍可使用原有 attachment 下載，不轉碼、不啟動 FFmpeg。

只有影片檢視接受單一 `Range: bytes=start-end`、`bytes=start-` 或 `bytes=-suffix`；header 上限為 128 ASCII bytes。重複 header、多段、反向、零 suffix、未知單位與圖片 Range 以 `416 view_range_not_satisfiable` 拒絕。僅已驗證來源總長度時才產生 `Content-Range: bytes */N`，不以猜測填入長度。

合法片段必須取得相符的 `206` 與已知、受大小上限約束的 total；來源忽略 Range 回 `200`、錯位或長度衝突會以 `502 upstream_media_invalid` 安全失敗，不讀完整來源後切片。Inline 回應使用安全檔名、nosniff、no-store、no-referrer 與禁止主動內容的 CSP，不轉送來源 Cookie、Location 或 ETag。既有 `/download`、`/preview` 不開放 caller Range，attachment 的單次截斷續傳條件不變。

非零或不足檔頭的片段可能額外取得一次同來源開頭，最多讀 512 bytes 後關閉。Probe 與實際片段共用一個媒體 lease、累計 `max_download_bytes` 與完整 `media_response_timeout_seconds`，不重試、不續傳、不保存完整檔案。每次檢視 GET／seek 都重新計入原有媒體 window 與全域／client 併發上限，可能與下載競爭而回 429；不因此提高設定。

`/view` 使用完整 response deadline，attachment 仍只使用 connect／read idle timeout 與大小上限。關閉或切換時應取消受控載入；伺服器觀察 disconnect 後清理來源並釋放 slot，不能宣稱瀏覽器在同一瞬間已停止所有網路 bytes。`/view` token path 必須遮蔽，維持 Uvicorn `--no-access-log` 與 Nginx `/api/media/` 的 access log／buffering 保護；檢視成功不記為 attachment 已下載或已保存。

## 預覽與縮圖

優先使用可信 CDN raster，缺少時顯示 `/placeholder.svg`。Generated preview 預設關閉；candidate 通過 decoder vulnerability policy 或具有效的 narrow risk acceptance 後，才可設定 `SNS_MEDIA_GENERATED_PREVIEWS_ENABLED=true`。

啟用後以受限 FFmpeg 按需產生 JPEG，只存於 process-local bounded cache，最長不超過 token TTL。輸入上限 32 MB、輸出 1 MB、時間 10 秒、併發 1；FFmpeg 不得自行連線、讀取 Cookie 或寫入持久媒體。

## 安全下載診斷

Application logger 預設以 INFO 將每筆事件寫成一行 JSON 至 stderr，Docker 可直接收集；不需開啟 debug 或 access log。沿用[擷取診斷的日誌查詢](#instagram-story-擷取診斷)，以 `request_id` 串接事件。

下載事件為 `media_download_started`，以及唯一的 `media_download_completed`、`media_download_failed` 或 `media_download_aborted` terminal event。X 與 Instagram 漸進式影片符合條件時另有 `media_download_resume_attempted`、`media_download_resume_succeeded` 或 `media_download_resume_failed`，`resume_attempt` 固定為 1。Instagram 範圍包含一般貼文、Reel 與精確單則 Story 的影片；瀏覽器本身可能重新發出 GET，每次 GET 都有不同 request ID。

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

帳號解析可能在 Story 清單查詢前失敗。Pinned gallery-dl 的固定 `Requested user could not be found` 診斷，在 DataJob `NotFoundError` 或等價 stderr 形式會保守回傳 `extraction_failed`／502、`extractor_process_unclassified`，而非 `story_unavailable`。同來源的帳號查詢 HTTP 404 不等於精確 Story 的 404；真正 Story 對象或未辨明對象的 NotFound／404 仍沿用既有 availability 分類，429 仍優先。第一筆合法 error 的分類不借用後續 error 或 stderr。

`extractor_error_type=not_found` 本身不能區分 user 與 Story；系統不新增 raw diagnostic、帳號或 endpoint 日誌。管理者先核對實際 runtime、pinned gallery-dl 的個人頁＋GraphQL 解析流程與 session／平台相容性；不要僅由此欄位判定內容已失效。同帳號瀏覽器可見、Cookie 檔案存在或同步均不能證明服務的 Story API session 有效；不要求使用者上傳 Cookie，也不放寬 proxy 或增加重試。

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
3. **核對 Instagram Story 相容性。** 以下說明適用目前 pinned `gallery-dl`（實際版本以 `pyproject.toml` 為準）；升級時須依 release notes 確認仍成立。精確 Story 使用套件預設 video mode，不強制 `extractor.instagram.videos=merged`；Instagram Post／Reel 繼續使用 merged。上游已移除 `user-strategy`，精確 Story 的帳號解析改為個人頁 `profile_id` 加 `PolarisProfilePageContentQuery` GraphQL。若 Story URL event 是 `ytdl:` pseudo URL，adapter 僅在 validated Instagram Story context 中，將同一 URL media record 的 top-level 非空 `video_url` 作為 source 候選，再交由既有驗證流程處理。
4. **維持來源安全邊界。** `video_url` 搬移只是候選轉換，不是安全授權：既有 HTTPS URL 形狀檢查與 downstream host／port／DNS A／AAAA／IP／redirect／MIME／byte-limit 政策都必須通過。missing／unsafe source fail closed；不 unwrap `ytdl:`、不向其他 record／directory／queue／nested metadata 借 URL，也不新增 generic downloader 或 retry。
5. **查官方 release notes。** 比對觀察到的行為與候選版本修正，再決定是否升級，不以版本更新本身宣稱修復。
6. **驗證 candidate image。** 依[升級與 rollback](#升級與-rollback)及[自動化檢查](#自動化檢查)完成隔離驗證與 gate。
7. **最後才改 classifier。** 有安全診斷與合成 fixture 才評估窄範圍規則；不以泛用 `redirect`／`failed` 字串推論驗證失敗。

此相容性處理不表示所有 `KeyError: 'width'` 或 HTTP 403 都由相同原因造成；configured Story 模糊 403 仍依既有一般錯誤契約處理。

### Story GraphQL 靜態資源與 CONNECT proxy

精確 Story 的帳號解析由 pinned gallery-dl 執行：先請求目標帳號的個人頁，從 `profile_id` 取得帳號 ID，再以 `PolarisProfilePageContentQuery` GraphQL 取得帳號資料。這是同一次受限 subprocess 內的解析，不是第二次擷取，也不加入匿名 preflight；若個人頁缺少 `profile_id` 或 GraphQL 失敗，套件回報固定 `NotFoundError("user")`，服務依 user-not-found 規則回 502。仍受既有總期限、HTTP timeout、retries=0、唯讀 Cookie 與 CONNECT proxy 政策限制。Post／Reel／X 不套用 Story 專用流程；`user-strategy` 已由上游移除，不得再加回 command。個人頁或 GraphQL 也可能受平台、session 或限流影響，不能以流程存在本身證明恢復。

Pinned gallery-dl 的 Story 流程會先取得使用者資訊與頁面，再從 `static.cdninstagram.com` 讀取靜態 JavaScript，以尋找 GraphQL `doc_id`。Extractor 的精確 host 白名單包含此單一網域；不授權整個 `*.cdninstagram.com`，仍須通過 HTTPS CONNECT、443 port、完整 DNS A／AAAA 公開 IP 檢查與目的地 pinning。此授權用於擷取期間的靜態資源，不改變 preview／download 的媒體政策或 Cookie 邊界。

若使用者查詢與頁面讀取皆為 HTTP 200，但靜態資源請求出現 `ProxyError`／CONNECT tunnel 403，應先核對執行中映像的 extractor 白名單。本機 CONNECT proxy 拒絕目的地時也會回覆 403，不能僅由此認定 Instagram 拒絕 session 或 Story GraphQL 請求。診斷只保留固定請求類別、狀態碼與是否攜帶 Cookie 的布林旗標，不記錄實際資源 URL、Cookie 值或原始例外。

原始碼白名單更新須經映像建置及部署替換才會生效；重新啟動舊映像不會取得修正。更新後以仍有效的 owner-controlled Story 確認流程可繼續到 GraphQL，再驗證分析與完整下載；解除靜態資源阻擋不代表後續平台請求必然成功。

Cookie 檔案存在、同步、格式／權限檢查通過、瀏覽器可見或一般貼文成功，都不能證明 Story API 的 session 有效。Deterministic fake-extractor／container 結果與 owner-controlled live Story 重試分開記錄；合成測試通過不代表原事件已修復。

Story 帳號解析的離線證據見 `tests/unit/test_gallery_dl_contract.py`；`tests/integration/test_download_server.py::test_pinned_story_user_resolution_downloads_exact_media_over_real_http` 將真實套件帳號解析與 DataJob 接到 runner、單則正規化、token 及本機 HTTP 完整／中斷下載，但平台回應與 CDN bytes 都是合成資料。報告須分列合成路徑、指定 candidate image 的 gate、有效授權 Story 實測；無合法有效 live 案例時記錄「實際恢復未確認」，不把 fixture 通過當成原 Story 已恢復。

Live 驗收沿用下方受保護檔案輸入與敏感資料排除規則。核對單一主要媒體、正確檔名、實際完整下載與清理；generated preview 關閉且沒有 poster 時，placeholder 是正常預覽結果，不要求新增縮圖服務。下載是否真正保存依[安全下載診斷](#安全下載診斷)與[資料夾下載與手機驗收](#資料夾下載與手機驗收)判讀。不要保存真實 URL、帳號、Story ID、Cookie、token 或 raw output 以證明成功。

## 故障排除

| 症狀 | 處置 |
| --- | --- |
| Service unhealthy／程序無法啟動 | 查實際容器日誌、`/healthz` 與 executable；先核對 image 身分再決定重建。 |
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

### Alpine runtime 修補與版本核對

目前 runtime 沿用 Dockerfile 的 Python base immutable digest 與 Alpine 3.24 repository，僅以精確 APK pins 安裝修補：`brotli-libs=1.2.1-r0`、`krb5-libs=1.22.3-r0`、`libexpat=2.10.0-r0`、`libx11=1.8.14-r0`、`musl=1.2.6-r3`、`musl-utils=1.2.6-r3`、`zlib=1.4-r0`；FFmpeg `8.1.3-r0` 與既有 PCRE2 pin 亦由 Dockerfile 控制。Python lock、UV digest 及 hardening 不因此改變；不使用一般 `apk upgrade`、edge repository、漏洞忽略或新增例外取代修復。精確版本不可取得或相依衝突時停止建置，不自動切換 release 或放寬版本。

每個修補後 candidate 均須核對實際 APK inventory、`ffmpeg -version`、gallery-dl runtime、health 與容器限制，並對其 image ID／digest 重跑 security gate、container smoke、受限縮圖與媒體交付回歸；不得沿用修補前的掃描結果或其他 smoke image 作為該 candidate 通過的證據。FFmpeg notice 與 smoke 的版本檢查須同步維護，generated preview 仍預設關閉。

正式替換沿用實際 Compose project／完整 overlays。Rollback 只指向部署紀錄中先前已驗證的不可變映像；已知安全 gate 失敗的候選不可冒充合格 rollback。一次建置成功或相容性測試通過不等於安全 gate 已通過。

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
uv run pytest -q tests/test_readme.py tests/test_operations_docs.py tests/test_manual_smoke.py tests/test_mcp_smoke.py
```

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

安裝及手動安裝碼見 [README](README.md#桌面書籤工具)。書籤入口固定於安裝當下服務頁的 origin 與 pathname，不包含服務頁 query 或 fragment；地址變更後須重新安裝，不新增後端設定或擴大 ingress allowlist。沿用既有 root-relative 靜態資源及 API，不新增 path-prefix 部署支援。

來源透過 `#source=<編碼網址>` 傳遞，上限 2048 字元；首次載入先移除自有 fragment，再解碼及驗證。只預填，不自動分析。空白、過長、解碼失敗、重複 source、混入其他參數或不支援來源均固定報錯，仍可手動貼上。普通頁內錨點不清除；載入後 hashchange 不再次預填。

書籤以 `noopener,noreferrer` 開新分頁，不保留 opener，也不帶來源 Referer。Fragment 不隨 HTTP 主文件請求送到服務，不把來源寫入 query、localStorage／sessionStorage 或後端歷史；這不代表瀏覽器歷史同步、擴充套件或驗證跳轉從未觀察到帶 fragment 的網址。書籤不讀 Cookie、登入資料或 DOM，按「分析」後才沿用原 REST body 傳送來源；operator 的平台 Cookie 權限不變。

網站 CSP、企業政策、瀏覽器的 javascript 書籤限制或新分頁阻擋皆可能使工具不可用；不要因此放寬服務 CSP、CORS 或驗證。部署登入／反向代理跳轉可能不保留 fragment，書籤也不會自動恢復來源或繞過登入；失敗時手動貼上，不自動重試。手機分享與瀏覽器擴充套件不在此功能範圍。

選用人工 smoke（僅使用 owner-controlled、本人有權存取及分析的內容）：

1. 記錄瀏覽器／版本與實際服務入口；分別驗證拖曳至書籤列及手動新增書籤，不以在服務頁直接點安裝連結取代。
2. 在 Instagram 與 X 各選一個受控來源點書籤，確認固定服務新分頁、來源預填與聚焦、地址列立即移除 fragment，按「分析」前沒有擷取／媒體請求。
3. 檢查新分頁 `window.opener === null`、`document.referrer === ''`，主文件沒有來源 Referer／source query；不記錄真實來源 URL、Cookie 或 token。
4. 對實際部署驗證已登入及需登入兩種情況，包含反向代理驗證跳轉；確認是否仍能預填。若跳轉遺失來源，記錄限制並回到手動貼上，不視為平台擷取失敗。
5. 按「分析」才沿用原流程；重新整理不再次帶入舊來源。服務地址變更後確認舊書籤仍固定原位置，重新安裝才使用新入口。

自動化只以本機服務與合成來源頁執行真正 Chromium 的新分頁、opener／Referer 隔離及只預填測試，不證明 Instagram／X 政策、實際書籤列操作或部署登入相容。未執行上述人工 smoke 時應明列「未執行／未驗證」，不宣稱所有瀏覽器皆可用；不作 CI／release gate。

### 檢視器人工驗收

`manual_smoke.py` 的首個 byte／raster preview 檢查不證明原圖尺寸或影片可播放。先以本機合成資料執行 `uv run pytest -q tests/browser/test_media_viewer.py tests/integration/test_viewing_server.py`；測試中的可解碼 VP8／WebM fixture 為本專案自產，來源與再生方式見 `tests/fixtures/viewer-video.md`。引擎 runtime 不可用時須記錄 skipped，不能稱為該引擎通過；Playwright WebKit 亦不等於真機 Safari 驗收。

部署及 owner-controlled 內容的選用人工檢查：

1. 在桌面與手機直／橫向開啟圖片檢視，確認自然尺寸／適合視窗、長檔名、前後切換、首尾停用與選取同步；不讓媒體推走關閉與操作列。
2. 開啟影片但不按播放，確認沒有原始影片 GET；按播放後確認時間確實前進、可暫停，來源支援時可定位。保留 native controls／playsinline；不自動播放下一則、不預載相鄰原始媒體。
3. 播放中切換、Esc／關閉、群組重新分析與離頁，確認舊聲音／畫面停止；檢查可控的 src 已解除，server 觀察 disconnect 後 slot 可再次使用。不要宣稱此時所有在途網路 bytes 已瞬間歸零。
4. 檢查鍵盤 Tab 不移到背景、關閉回有效入口、影片原生左右鍵不切換項目。以有效／過期參照分別確認一般安全錯誤及明確的群組重新分析；新結果清空舊選取，其他群組不變。
5. 分別記錄實際使用的 Chromium、Firefox、WebKit／Safari 與真機結果。Codec 不可解碼、CDN 拒絕正確 Range、完整 deadline 或 429 都不是 token 過期證據；保留原下載途徑，不為 smoke 放寬安全限制。

人工檢查仍不得保存來源 URL、token、Cookie、upstream URL、含敏感畫面的 screenshot 或 raw response；不因本機測試通過而宣稱原平台／所有手機已驗收。
