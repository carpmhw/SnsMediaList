<div align="center">

<img src="src/sns_media_list/static/favicon.svg" width="72" alt="SNS Media List 圖示">

# SNS Media List

**自架式 Instagram 與 X 媒體整理、預覽及下載工具**

[![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)](pyproject.toml)
[![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![gallery-dl](https://img.shields.io/badge/gallery--dl-extractor-4B5563)](https://github.com/mikf/gallery-dl)
[![MCP](https://img.shields.io/badge/MCP-Server-000000?logo=modelcontextprotocol&logoColor=white)](#mcp-server)
[![Docker](https://img.shields.io/badge/Docker-2496ED?logo=docker&logoColor=white)](Dockerfile)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow)](LICENSE)

[功能特色](#功能特色) • [快速開始](#快速開始) • [MCP](#mcp-server) • [本機開發](#本機開發) • [操作指南](OPERATIONS.md)

</div>

SNS Media List 是一個低併發 Web 工具，可分析支援的 Instagram 貼文、Reel、精確單則 Story、帳號當下 Story 清單與 X 狀態貼文，依來源順序列出可直接下載的圖片、漸進式影片與動畫 GIF。服務可匿名運作，也可由 operator 掛載平台 Cookie，存取該帳號可見的支援內容。

後端採 FastAPI 與受限的 `gallery-dl` 子程序，前端為原生 HTML、CSS、JavaScript，另提供選用的 MCP Server。部署使用單一 process／worker，無需資料庫。

> [!IMPORTANT]
> 請只保存你有權下載的內容，並自行確認著作權、平台條款與當地法規。平台 Cookie 是 bearer credential；啟用後只應部署於本人環境或可信內網，不要將服務直接暴露於不受信任的公開網路。

## 功能特色

- 保留 carousel 與多媒體貼文的來源順序，支援圖片、漸進式影片及 X 動畫 GIF；一般貼文、Reel 與 X 媒體使用含作者識別的智慧檔名。
- 批次分析最多 5 個 URL，透過循序前端 queue 呼叫既有單筆 API，不建立後端工作佇列；失敗項目可手動重試。
- 媒體多選、類型篩選、檔名複製與逐項啟動下載；支援時選一次資料夾並串流儲存，不支援時使用原生下載，瀏覽器可能要求多檔下載權限。
- 「檢視」開啟原始圖片或影片，支援同組縮圖跳轉、滑動換頁、縮放與單檔下載。
- 桌面書籤工具可從來源頁帶入網址；介面提供淺色／深色外觀與緊湊排列。
- 使用短效、用途綁定的 opaque token 隱藏 upstream media URL；Instagram 與 X 漸進式影片符合條件的提前截斷可自動續傳一次。
- 預覽優先使用可信 CDN poster；缺少時預設使用本機 placeholder，只有 operator 明確啟用後才按需生成受限 JPEG。
- 可透過 REST API 或選用的 MCP `extract_media` tool 取得同一套媒體清單與短效下載連結。
- 不建立使用者帳號、不保存歷史記錄，也不永久保存完整媒體檔案。

## 支援範圍與限制

| 項目 | 狀態 |
| --- | --- |
| Instagram `/p/` 貼文與 `/reel/` Reel | 支援，但受平台匿名存取限制 |
| Instagram `/stories/<username>/<numeric-media-id>/` 精確單則 Story | 支援；匿名擷取僅為 best effort，不保證成功 |
| Instagram `/stories/<username>/` 帳號當下 Story 清單 | 支援，最多 20 則；匿名為 best effort |
| X/Twitter `/status/` 單篇貼文 | 支援，但受平台匿名存取限制 |
| Story 主要圖片或漸進式影片 | 支援，每則只回傳一個主要媒體 |
| 私人、Close Friends、受眾限定或登入後內容 | 匿名模式不支援；Cookie 模式限 operator 帳號可見範圍 |
| Stories tray、Highlights、歷史／過期 Story、帳號首頁或裸帳號 | 不支援 |
| 帳號頁、feed、搜尋、thread 批次、ZIP、轉碼、畫質選擇與 HLS/DASH 合併 | 不支援 |

公開可見不代表匿名模式一定能存取。Instagram、X 或 `gallery-dl` 可能要求登入、限制訪客 token 或套用 rate limit；未配置平台 Cookie 時，本服務不支援私人貼文，精確 Story 也只會嘗試匿名擷取。Instagram Story 通常需要 authenticated cookies，見[平台 Cookie 驗證](#平台-cookie-驗證可信部署)。

Story 清單以一次擷取當下可見內容為準，每則保留自己的檔名，預設不選取、不自動下載。清單最多 20 則（operator 設定較低上限時仍生效）；超量整次拒絕並提醒改貼單則連結，不截斷、不核發部分 token。帶數字 ID 的網址只取單則。

圖片 Story 不會另外輸出音訊或 audio，也不提供 ZIP 或轉碼。選取下載不提供 ZIP、帳號 feed 批次封存或歷史保存。

## 快速開始

需求：[Docker Engine](https://docs.docker.com/engine/) 與 Docker Compose v2。在儲存庫根目錄執行：

```bash
docker compose up -d --build
docker compose ps
curl --fail http://127.0.0.1:8000/healthz
```

開啟 <http://127.0.0.1:8000>。若 port 8000 已被使用，先 `export SNS_MEDIA_HOST_PORT=8080` 再執行相同指令，並改用 8080 檢查。停止服務：

```bash
docker compose stop -t 10 app
docker compose down
```

> [!NOTE]
> Compose 預設只綁定 `127.0.0.1`，不包含 TLS、身分驗證或公開 ingress。`/healthz` 只確認服務仍在執行，不代表 Instagram／X 可用。完整部署、升級、reverse proxy 與故障排除請參閱 [OPERATIONS.md](OPERATIONS.md)。

### 使用流程

1. 在「單筆分析」貼上支援的 HTTPS 內容 URL；多個 URL 改用「批次分析」，每行一個、最多 5 個。「貼上」只在按下時讀取剪貼簿；單筆欄貼入多行會詢問是否轉入批次；「整理網址」移除空白行與重複網址；批次欄按 Ctrl／Cmd＋Enter 即開始分析。格式範例與限制收在「格式範例與限制」。
2. 批次可隨時停止，已開始的項目會完成。結束後成功列可「前往結果」，失敗列可單獨或全部「重試」；補回的結果依原佇列順序插入，成功與已停止的列不會重送。
3. 依類型篩選、預覽並勾選項目；多組結果用「上一組／下一組」切換，選取只影響所屬群組。目前這組有勾選或下載中時，畫面底部的固定列提供取消選取、下載與進度。
4. 點「下載選取項目」：安全環境（HTTPS 或 localhost）且瀏覽器支援時，每批選一次資料夾並逐檔串流寫入；否則逐項交給瀏覽器原生下載。個別「下載」一律使用原生方式。
5. 連結預設有效 10 分鐘，到期或服務重啟後按「重新分析此項」。每組會依服務回傳的剩餘秒數顯示預估期限，例如「連結預估約剩 3 分鐘。」；剩最後 60 秒時提醒一次並提供「重新分析此項」，歸零後只提示連結可能已失效。這只是預估，不會禁止下載、不會自動重新分析，個別項目是否過期仍以下載或檢視回報為準；此組有勾選時會先確認，重新分析成功才清除選取，取消或失敗則保留原結果。重新分析尚未完成時，此組的「下載選取項目」、固定列下載與「重試失敗項目」都暫停，其他組不受影響；此組下載進行中（含挑選資料夾）則無法提前重新分析。成功後需重新勾選，取消或失敗會恢復原本的操作。缺少剩餘秒數時不顯示預估。「清空工作區」清除草稿、佇列與結果；有工作進行中會先確認，已交給瀏覽器的下載不會撤回。

**下載結果的判讀：** 資料夾模式顯示已接收大小與完成／失敗檔數，大小已知時才有單檔百分比；收到全部 bytes 後還須成功關閉檔案才算已儲存。同名檔案另加數字後綴，不覆寫既有檔案。取消資料夾選擇不會改用原生下載；中途停止不撤回已完成的檔案，失敗可能留下空白檔案。原生下載的「已開始下載」只表示已交給瀏覽器，不代表瀏覽器或 OS 已完成檔案保存，請在瀏覽器確認。確定失敗的項目會列在群組內，按「重試失敗項目」才會重試，參照過期者需先重新分析。

每張卡片會標示該項最近一次選取下載的結果：未開始、進行中、已儲存（僅資料夾模式）、已交給瀏覽器（原生模式）、已中斷，或附原因的失敗（參照過期、傳輸錯誤、沒有資料夾或檔案權限、無法寫入檔案；無法判斷時只顯示無法完成）。停止後摘要中的「未處理」即為已中斷加未開始的項目；已中斷的項目可能在資料夾留下空白檔案，服務不會自動刪除。

停止或因寫入失敗結束後，若仍有已中斷或未開始的項目，群組會出現「選取未處理項目（N）」。它只把這些項目設為本組勾選，不包含確定失敗或過期的項目，也不會自動下載。例如五項中第 1 項已儲存、第 2 項傳輸錯誤、第 3 項寫入中被停止：可先按「重試失敗項目」補第 2 項，再按「選取未處理項目（3）」勾選第 3 至 5 項，最後自行按「下載選取項目」並重新選擇資料夾；同名檔案會另取名稱，不覆寫先前的空白檔。之後若以單檔「下載」或檢視確認某項參照過期，該項會從候選移除，數量隨即更新（例如從 3 變 2）；原批次摘要的未處理數與你目前的勾選都不會被改寫。只有預估到期或預覽失敗不算失效證據。

Firefox 或手機 Edge 是否支援資料夾模式取決於瀏覽器能力與系統版本。請保持頁面開啟，手機切換背景或鎖屏可能中斷。細節見[資料夾下載與手機驗收](OPERATIONS.md#資料夾下載與手機驗收)。

**預覽與顯示：** 預覽載入中顯示骨架；「沒有縮圖」「預覽載入失敗」只代表縮圖不可用，仍可檢視或下載，只有下載或檢視明確回報過期時才標示該項參照過期。頁首可切換外觀（跟隨系統／淺色／深色）與排列（一般／緊湊，640 CSS 像素以下一律單欄），切換不會中斷工作；偏好只以兩個列舉值存在瀏覽器本機儲存，不含網址、媒體或授權。

**鍵盤與輔助技術：** 所有操作可用 Tab、Enter／Space 完成，觸控目標至少 44×44 CSS 像素。同類按鈕的可存取名稱含項目與群組編號，例如「下載項目 02，第 2 組」。進度與結果由狀態區公告，不把逐段 bytes 當成完成；動畫遵守「減少動態效果」偏好。

### 原始媒體檢視

- 點卡片縮圖或「檢視」開啟。圖片預設「適合視窗」，可切換「原始大小」，或放大、縮小後拖曳／用按鈕平移。
- 上一則／下一則、左右鍵、單指左右滑動，或底部「同組項目」縮圖列，都只在目前群組內依來源順序切換，首尾不循環；縮圖列沿用已載入的預覽，不預載其他原始檔，影片上的拖曳保留給原生控制。
- 影片開啟時只顯示封面，按「播放影片」才載入，不自動接續下一則；切換或關閉會停止播放。
- 「選取此項」與卡片同步；「下載此項」以原生方式只下載目前項目，不改勾選。參照過期時顯示「重新分析此群組」。Esc 關閉後焦點回到原入口。
- 只支援 JPEG、PNG、GIF、WebP、MP4、WebM，且不保證所有裝置都能解碼。來源不支援 Range、超時、限流或編碼不相容時安全失敗，不轉碼、不自動重試，仍可改用下載。詳見[原始媒體檢視政策](OPERATIONS.md#原始媒體檢視政策)。

### 桌面書籤工具

1. 在 SNS Media List 展開「桌面書籤工具」，將「送到 SNS Media List」連結拖到書籤列，不要在服務頁直接點它。
2. 無法拖曳時，手動新增同名書籤，將「手動安裝碼」的完整內容貼到書籤的網址欄位，而不是瀏覽器網址列。
3. 在支援的 Instagram／X 來源頁點書籤，會以新分頁開啟安裝時固定的服務地址。來源網址只預填至單筆欄位，確認後自行按「分析」。

書籤只讀目前網址，不讀 Cookie 或頁面內容。來源以 fragment（`#source=`）帶入，服務頁讀取後立即清除，不送進服務的 HTTP 請求。服務地址變更須重新安裝；若網站政策阻擋執行或部署登入跳轉丟失來源，請改用手動貼上。目前不提供手機分享入口或瀏覽器擴充套件，部署驗收見[桌面書籤工具驗收](OPERATIONS.md#桌面書籤工具驗收)。

## 平台 Cookie 驗證（可信部署）

Cookie 不經 Web UI 或 API 傳入，只以唯讀檔案掛載提供給對應平台的 extractor。請使用專用、低權限帳號，並確認 Netscape `cookies.txt` 可由容器 UID 10001 讀取。

```bash
# Instagram
SNS_MEDIA_INSTAGRAM_COOKIE_HOST_FILE=/srv/secrets/instagram.cookies.txt \
  docker compose -f docker-compose.yaml -f docker-compose.instagram-auth.yaml up -d --build

# X
SNS_MEDIA_X_COOKIE_HOST_FILE=/srv/secrets/x.cookies.txt \
  docker compose -f docker-compose.yaml -f docker-compose.x-auth.yaml up -d --build
```

配置 Cookie 後，所有服務使用者都可能間接使用 operator 帳號的可見權限，包括 Instagram Story 中的私人、Close Friends 或受眾限定內容，以及受保護的 X 貼文。服務不提供個別使用者的權限隔離，只適合本人或可信內網。兩平台同時啟用、輪替、撤銷與回復匿名模式請參閱[操作指南](OPERATIONS.md#平台-cookie-掛載輪替與撤銷)。

## REST API

| 方法與路徑 | 用途 |
| --- | --- |
| `POST /api/extractions` | 接受單一 `{"url":"…"}`，回傳來源資訊、有序媒體清單及短效連結 |
| `GET /api/media/{token}/preview` | 取得預覽；缺少可信 poster 時，結果可改指向 `/placeholder.svg` |
| `GET`／`HEAD /api/media/{token}/download` | 以附件串流下載；HEAD 只驗證 token 並回 204，不連線上游 |
| `GET`／`HEAD /api/media/{token}/view` | 以 download token 進行受限的原始 inline 檢視；僅影片支援單一 Range |
| `GET /healthz` | 本機存活檢查，回傳 `{"status":"ok"}` |

媒體連結一律相對於服務 origin 根路徑；preview 與 download token 不可互換，HEAD 成功不保證後續下載成功。公開錯誤使用 `{code, message, request_id}`，見[常見錯誤](#常見錯誤)。

## MCP Server

MCP Server **預設關閉**，以明確的 Compose override 啟用後，透過同一 app 的 `/mcp` 提供 **Streamable HTTP**，僅公開 `extract_media` tool，與 REST 共用擷取服務、併發額度及短效 token：

```bash
docker compose -f docker-compose.yaml -f docker-compose.mcp.yaml up -d --build
```

MCP Client 的 endpoint 設為 `http://127.0.0.1:8000/mcp`。既有部署須沿用原 project 與全部 Cookie overlays；本機 Uvicorn 可用 `SNS_MEDIA_MCP_ENABLED=true` 環境變數。協定檢查、設定及回復流程見 [MCP 部署](OPERATIONS.md#mcp-部署)。

Tool 只接受一個長度 1–2048 的 URL 字串，例如 `{"url":"https://x.com/example/status/123/"}`；支援 Instagram 貼文、Reel、單則 Story、帳號當下 Story 清單與 X 單篇狀態。Story 清單最高 20 則，依管理者設定可能更低；超量時整次失敗，請改用單則連結。結果包含來源資訊、檔名、媒體類型、尺寸／時長與 preview／download URL（[完整範例](OPERATIONS.md#工具輸入與結果)），不含媒體二進位、upstream URL、Cookie 或 raw extractor output，下載仍使用 `/api/media/{token}/download`。

失敗時回傳 `isError` 與只含 `code`、`message` 的文字 JSON。請**依 `code` 判讀**，不要比對 `message` 全文：訊息用來說明下一步，文案可能調整，錯誤碼與欄位則維持不變。各碼的意義見[常見錯誤](#常見錯誤)。媒體連結為短效，失效後須重新擷取；數量統計、空預覽與連結的處理範例見 [Client 端解讀結果](OPERATIONS.md#client-端解讀結果)。

### 絕對媒體連結

- 未設定 `SNS_MEDIA_PUBLIC_BASE_URL`：回傳 root-relative **相對連結**，Client 依服務 origin 解析，不能將 `/mcp` 當作路徑前綴。
- 設為例如 `https://sns-media.example.internal`：MCP 的 preview／download 與 placeholder 連結變為該 origin 的絕對連結。
- **REST API 無論是否設定都維持相對連結**。此值只接受 HTTP(S) origin，不支援公開 URL path prefix，也不會自動修改 Host／Origin allowlist 或提供驗證。

Compose 請使用自行管理的 deployment-owned override，範例見[公開媒體 Origin](OPERATIONS.md#公開媒體-origin-與-lan-override)。若外部收件者需要直接開啟連結，可透過 Cloudflare Tunnel 建立只放行下載、預覽與佔位圖的[媒體專用入口](OPERATIONS.md#cloudflare-tunnel-媒體專用入口)；持有有效短效 token 的人即可存取。

### 請求限制與存取邊界

所有 MCP Client 共用限流身分：預設同時最多一個 MCP extraction，每 60 秒最多 **10 個 POST**（握手與工具列表也計入）。REST／MCP 合計受 `SNS_MEDIA_MAX_EXTRACTIONS` 約束，超限不排隊。

MCP 僅適合 loopback、可信網路或有驗證的 reverse proxy，目前沒有 OAuth／個別使用者授權；啟用平台 Cookie 後，MCP 使用者也可能間接使用 operator 帳號的可見權限。

## 安全設計

- 僅接受明確支援的 HTTPS URL 與平台／CDN host；每次連線前驗證所有 DNS A/AAAA 回應，拒絕 private、loopback、link-local 與 reserved IP。
- Extractor 經受限 loopback CONNECT proxy 執行，隔離 HOME、proxy variables、plugins 與 user config。
- Preview 與 download token 綁定用途，預設有效 10 分鐘，僅保存於單一 process 記憶體。
- Container 使用單 worker、UID 10001、read-only root filesystem 與 bounded tmpfs，不掛載持久 media volume，也不記錄 token path、Cookie、request body 或 upstream media URL。

## 關鍵設定

常用預設值包括 600 秒 token TTL、500 MB 單檔上限、10 秒連線 timeout、30 秒 read idle timeout、4 個 process-wide 與每 client 2 個下載 slot。Generated preview 預設由 `SNS_MEDIA_GENERATED_PREVIEWS_ENABLED=false` 關閉。完整環境變數見[設定](OPERATIONS.md#設定)，期限差異見[timeout 說明](OPERATIONS.md#批次下載與-timeout)。

## 本機開發

需求：Python 3.12 與 [uv](https://docs.astral.sh/uv/)。

```bash
uv sync --extra dev
uv run uvicorn sns_media_list.app:create_app --factory --host 127.0.0.1 --port 8000 --workers 1 --no-access-log
```

應用程式啟動時會在 `127.0.0.1:8765` 建立內部 extractor CONNECT proxy，請勿同時啟動另一個使用相同 port 的 instance。前端直接由 `src/sns_media_list/static/` 提供，沒有 Node.js 打包步驟；本機啟用 generated preview 時另需 `ffmpeg`。

瀏覽器測試使用專案鎖定的 Playwright 安裝瀏覽器。主要流程只需 `chromium`，跨引擎媒體測試另需 Firefox 與 WebKit：

```bash
uv run playwright install chromium firefox webkit
```

## 測試與品質檢查

```bash
uv run pytest -q
uv run ruff check .
uv run ruff format --check .
uv run mypy src
uv run python scripts/check_function_docstrings.py src tests scripts
```

依變更範圍追加 [gallery-dl contract、容器、Nginx 與安全檢查](OPERATIONS.md#自動化檢查)。瀏覽器測試可能因引擎不可用而跳過，請分開記錄通過與跳過；Playwright WebKit 不等於實體 Safari 驗收。真實平台驗證只使用 [owner-controlled 內容](OPERATIONS.md#人工-smoke-驗證)。

## 專案結構

```text
src/sns_media_list/
  app.py              FastAPI 工廠與服務生命週期
  api/、mcp/          REST／MCP 入口與請求邊界
  services/           共用擷取協調、縮圖與快取
  extractor/          gallery-dl 子程序、格式轉換與正規化
  network/、security/ 目的地政策、CONNECT proxy、媒體串流與 token
  static/             原生 HTML、CSS、JavaScript 介面
tests/                單元、API、整合、瀏覽器、容器與文件測試
scripts/              協定、contract、品質、容器與安全檢查工具
deploy/nginx/         私有入口（含身分驗證）與公開媒體入口的 Nginx 範例
docker-compose*.yaml  基本部署與 Cookie／MCP overlays
Dockerfile            非 root 執行的正式映像
OPERATIONS.md         部署、設定、診斷與驗證指南
```

## 常見錯誤

下表的 HTTP 狀態碼適用於 REST API。MCP 的 `extract_media` 執行失敗時，請檢查 `isError=true`，再依文字 JSON 中的 `code` 處理。`token_not_found` 和 `token_expired` 是開啟媒體連結時的錯誤。

| Code | REST HTTP | 說明 |
| --- | ---: | --- |
| `invalid_request` | 422 | 擷取參數無效；請只提供 `url` 欄位，值為長度 1–2048 的字串 |
| `invalid_url` | 400 | 網址格式無效；請確認已貼上完整的 HTTPS 網址 |
| `unsupported_url` | 400 | URL host、scheme 或媒體 path 不受支援 |
| `post_unavailable` | 404 | 貼文不存在、需要登入，或匿名 extractor 無法讀取 |
| `story_auth_required` | 403 | 未配置 Instagram Cookie，或匿名 Story 擷取需要登入驗證；請聯絡服務管理者 |
| `story_unavailable` | 404 | 精確 Story 或帳號清單目前無可取得的內容；不細分或推斷已過期、刪除或不可見 |
| `no_media` | 422 | 內容中沒有可下載的媒體 |
| `extraction_limit_exceeded` | 422 | 媒體數量超過上限，整次擷取失敗。帳號 Story 清單請改貼單則連結；單篇貼文或狀態請聯絡服務管理者確認上限 |
| `local_rate_limited` | 429 | 本服務的分析請求額度或同時處理數已達上限；請稍候（可依 `Retry-After`）再手動重試 |
| `upstream_rate_limited` | 429 | 來源平台暫時限制請求；請過幾分鐘再重試，連續重試可能延長限制 |
| `platform_authentication_failed` | 503 | 平台 session／驗證要求無法使用；請服務管理者核對平台登入設定，不代表已確認 Cookie 過期 |
| `capacity_exceeded` | 503 | 暫存結果容量已滿；請等先前分析的連結到期釋放後再重新分析 |
| `extraction_failed` | 502 | 其他擷取失敗；configured Story 僅有 HTTP 401/403 時保守歸類 |
| `unsafe_destination` | 502 | 來源連線未通過安全檢查；請聯絡服務管理者 |
| `extraction_timeout` | 504 | 擷取超過既有期限，請稍後再試 |
| `token_not_found`／`token_expired` | 404／410 | 連結不存在、已過期或服務已重啟，請重新分析 |

網頁在單筆、批次與重新分析使用同一份固定指引：依錯誤碼說明下一步，不顯示回應原文或瀏覽器例外；連線失敗或未知錯誤碼只給通用建議。驗證類錯誤只請管理者處理，網頁不需要也不接受 Cookie。服務不會自動重試，可按「分析」、佇列列的「重試」或「重新分析此項」手動重試。

Story 的帳號解析可能先於 Story 查詢失敗：`Requested user could not be found` 會回傳 `extraction_failed`／502，不表示 Story 已失效。瀏覽器可見或已配置 Cookie，都不能證明服務使用的工作階段有效。

API 不會回傳 upstream media URL、Cookie、credentials、raw extractor output 或 stack trace；回報問題時請勿貼出 media token、Cookie 或敏感 URL。管理者可依[故障排除](OPERATIONS.md#故障排除)與 [Story 擷取診斷](OPERATIONS.md#instagram-story-擷取診斷)查詢安全事件。

本專案使用 pinned [`gallery-dl`](https://github.com/mikf/gallery-dl) 執行 extraction，其 GPL-2.0-only notice 位於 [`LICENSES/gallery-dl.txt`](LICENSES/gallery-dl.txt)；FFmpeg notice 位於 [`LICENSES/ffmpeg.txt`](LICENSES/ffmpeg.txt)。專案程式碼採 [MIT License](LICENSE)。
