<div align="center">

<img src="src/sns_media_list/static/favicon.svg" width="72" alt="SNS Media List 圖示">

# SNS Media List

**自架式 Instagram 與 X 媒體整理、預覽及下載工具**

[![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)](pyproject.toml)
[![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![Pydantic](https://img.shields.io/badge/Pydantic-E92063?logo=pydantic&logoColor=white)](https://docs.pydantic.dev/)
[![gallery-dl](https://img.shields.io/badge/gallery--dl-extractor-4B5563)](https://github.com/mikf/gallery-dl)
[![MCP](https://img.shields.io/badge/MCP-Server-000000?logo=modelcontextprotocol&logoColor=white)](#mcp-server)
[![JavaScript](https://img.shields.io/badge/Vanilla_JS-F7DF1E?logo=javascript&logoColor=black)](src/sns_media_list/static/)
[![Docker](https://img.shields.io/badge/Docker-2496ED?logo=docker&logoColor=white)](Dockerfile)
[![Nginx](https://img.shields.io/badge/Nginx-009639?logo=nginx&logoColor=white)](deploy/nginx/sns-media-list.conf)
<br>
[![uv](https://img.shields.io/badge/uv-DE5FE9?logo=uv&logoColor=white)](https://docs.astral.sh/uv/)
[![Ruff](https://img.shields.io/badge/Ruff-D7FF64?logo=ruff&logoColor=black)](https://docs.astral.sh/ruff/)
[![mypy strict](https://img.shields.io/badge/mypy-strict-2A6DB2)](pyproject.toml)
[![pytest](https://img.shields.io/badge/pytest-0A9EDC?logo=pytest&logoColor=white)](tests/)
[![Playwright](https://img.shields.io/badge/Playwright-2EAD33)](tests/browser/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow)](LICENSE)

[功能特色](#功能特色) • [快速開始](#快速開始) • [MCP](#mcp-server) • [本機開發](#本機開發) • [操作指南](OPERATIONS.md)

</div>

SNS Media List 是一個低併發 Web 工具，可分析支援的 Instagram 貼文、Reel、精確單則 Story、帳號當下 Story 清單與 X 狀態貼文，依來源順序列出可直接下載的圖片、漸進式影片與動畫 GIF。服務可匿名運作，也可由 operator 掛載平台 Cookie，存取該帳號可見的支援內容。

後端採 FastAPI 與受限的 `gallery-dl` 子程序，前端為原生 HTML、CSS、JavaScript，另提供選用的 MCP Server。部署使用單一 process／worker，無需資料庫。

> [!IMPORTANT]
> 請只保存你有權下載的內容，並自行確認著作權、平台條款與當地法規。平台 Cookie 是 bearer credential；啟用後只應部署於本人環境或可信內網，不要將服務直接暴露於不受信任的公開網路。

## 功能特色

- 支援 Instagram 單篇貼文、Reel、精確單則 Story、帳號當下 Story 清單，以及 X 單篇狀態貼文。
- 保留 carousel 與多媒體貼文的來源順序，支援圖片、漸進式影片及 X 動畫 GIF。
- 提供媒體多選、類型篩選、檔名複製與逐項啟動下載；支援時選一次資料夾並串流儲存，不支援時保留原生下載，瀏覽器可能要求多檔下載權限。
- 媒體資訊在無 hover 能力的裝置上直接顯示，不受螢幕寬度限制；桌面滑鼠懸停或鍵盤聚焦卡片仍可查看，不必為了查看資訊先勾選媒體。
- 卡片預覽載入失敗時，只替換預覽圖片為本機提示；媒體資訊、已勾選狀態與鍵盤焦點保留，仍可選取、檢視、複製檔名及下載。
- 資料夾下載的進度條會關聯目前檔案序號、接收量與儲存階段描述；未知長度不顯示虛構百分比，傳輸 100% 仍須等儲存完成，不會將逐段 bytes 當成完成公告。
- 媒體選取保留原生 checkbox 與逐項 Tab／Space 操作；可點擊整個選取標籤，其點擊區至少 44×44 CSS 像素。標籤的可存取名稱另含群組編號（例如「選取項目 02 第 2 組」），可見文字不變。全選與依類型選取僅影響所屬結果群組，不會自動下載。
- 「複製檔名」只複製檔名；可存取名稱含項目及群組編號（例如「複製檔名，項目 02，第 2 組」），同檔名也能區分入口。成功或失敗會在卡片旁短暫顯示並公告，按鈕名稱固定且保持可重試，不影響下載。瀏覽器未提供剪貼簿或拒絕權限時會顯示一般失敗提示。
- 一般貼文、Reel 與 X 媒體使用含作者識別的智慧檔名。
- 批次分析最多 5 個 URL，透過循序前端 queue 呼叫既有單筆 API，不建立後端工作佇列。
- 使用短效、用途綁定的 opaque token 隱藏 upstream media URL。
- Instagram 與 X 漸進式影片符合條件的提前截斷可自動續傳一次；需 CDN 回傳有效的 Range response。
- 預覽優先使用可信 CDN poster；缺少 poster 時預設使用本機 placeholder，只有 operator 明確啟用後才按需生成受限 JPEG。
- 不建立使用者帳號、不保存歷史記錄，也不永久保存完整媒體檔案。
- 可透過 REST API 或選用的 MCP `extract_media` tool 取得同一套媒體清單與短效下載連結。

## 支援範圍與限制

| 項目 | 狀態 |
| --- | --- |
| Instagram `/p/` 貼文與 `/reel/` Reel | 支援，但受平台匿名存取限制 |
| Instagram `/stories/<username>/<numeric-media-id>/` 精確單則 Story | 支援；匿名擷取僅為 best effort，不保證成功 |
| Instagram `/stories/<username>/` 帳號當下 Story 清單 | 支援，最多 20 則；匿名為 best effort |
| X/Twitter `/status/` 單篇貼文 | 支援，但受平台匿名存取限制 |
| 圖片、漸進式影片、X 動畫 GIF | 支援 |
| Story 主要圖片或漸進式影片 | 支援，每則只回傳一個主要媒體 |
| Carousel 與混合媒體 | 支援，依來源順序列出 |
| 私人、Close Friends、受眾限定或登入後內容 | 匿名模式不支援；Cookie 模式限 operator 帳號可見範圍 |
| Stories tray、Highlights、歷史／過期 Story、帳號首頁或裸帳號 | 不支援 |
| 帳號頁、feed、搜尋、thread 批次、ZIP、轉碼與畫質選擇 | 不支援 |
| HLS/DASH adaptive stream 合併 | 不支援 |

公開可見不代表匿名模式一定能存取。Instagram、X 或 `gallery-dl` 可能要求登入、限制訪客 token 或套用 rate limit；未配置平台 Cookie 時，本服務不支援私人貼文，精確 Story 也只會嘗試匿名擷取。Instagram Story 通常需要 authenticated cookies；Cookie 部署與錯誤診斷請參閱[平台 Cookie 掛載、輪替與撤銷](OPERATIONS.md#平台-cookie-掛載輪替與撤銷)及 [Story 擷取診斷](OPERATIONS.md#instagram-story-擷取診斷)。

Story 清單以一次擷取當下可見內容為準，每則保留自己的檔名並可個別勾選下載；帶數字 ID 的網址仍只取單則，分享 query 不改變範圍。清單預設及最高 20 則，operator 已設定較低上限時仍生效；超量整次拒絕並提醒改貼單則連結，不截斷成前 20 則、不核發部分 token。

清單分析後預設不選取、不自動下載，可使用全選、只選圖片或只選影片，再啟動資料夾／原生下載。資料夾模式逐檔完成寫入與關閉後才顯示已儲存；原生下載仍須在瀏覽器確認檔案是否真正保存。

圖片 Story 不會另外輸出音訊或 audio；不提供 ZIP 或轉碼。選取下載不提供 ZIP、帳號 feed 批次封存或歷史保存；「已開始下載」只表示檔案已交給瀏覽器，不代表瀏覽器或 OS 已完成檔案保存。

## 快速開始

需求：[Docker Engine](https://docs.docker.com/engine/) 與 Docker Compose v2。取得專案後，在儲存庫根目錄執行：

```bash
docker compose up -d --build
docker compose ps
curl --fail http://127.0.0.1:8000/healthz
```

開啟 <http://127.0.0.1:8000>。若 port 8000 已被使用：

```bash
export SNS_MEDIA_HOST_PORT=8080
docker compose up -d --build
curl --fail http://127.0.0.1:8080/healthz
```

停止服務：

```bash
docker compose stop -t 10 app
docker compose down
```

> [!NOTE]
> Compose 預設只綁定 `127.0.0.1`，不包含 TLS、身分驗證或公開 ingress。完整部署、升級、reverse proxy 與故障排除請參閱 [OPERATIONS.md](OPERATIONS.md)。

### 使用流程

1. 在「單筆分析」貼上支援的 HTTPS 內容 URL；多個 URL 可切換「批次分析」，每行一個、最多 5 個。
2. 分析後依媒體類型篩選、預覽，並選取要下載的項目；批次結果可切換不同來源群組。卡片的「檢視」會開啟原始媒體，不只是放大縮圖。
3. 點「下載選取項目」：安全環境（HTTPS 或 localhost）且能力支援時，每批選一次資料夾，逐檔串流寫入；不支援時逐項交給瀏覽器原生下載。個別「下載」按鈕維持原生方式。連結預設有效 10 分鐘，到期或服務重啟後請重新分析。

輸入驗證失敗時，欄位旁會顯示提示並將焦點移回該欄位；修正後提示會清除，不會自動提交。單筆與批次切換會保留各自的輸入內容；批次欄位按 Enter 仍是換行。開啟頁面或書籤帶入來源不會自動聚焦輸入欄位。

「分析方式」以命名群組呈現兩個原生切換按鈕，各自關聯對應輸入面板並標示目前選取狀態。可逐項 Tab，再用 Enter／Space 切換；切換後焦點沿用移至對應輸入欄位，不會自動分析。

過期結果重新分析成功後，若鍵盤定位仍在被更新的群組，焦點會移到新結果標題，接著可用 Tab 繼續操作；等待期間已移到其他欄位時，不會搶回焦點。

群組的「重新分析此項」按鈕以群組編號區分（例如「重新分析此項，第 2 組」），只重新分析該組來源。等待及失敗期間可存取名稱保持固定，可見文字不變；單筆取代全部結果後，新的復原入口從第 1 組開始。

結果的「開啟原始內容（新分頁）」連結會開啟原始來源；可存取名稱包含結果群組編號，方便在連結清單中區分。重新分析保留群組編號，單筆取代批次結果後則從第 1 組重新開始。

個別「下載」按鈕的可存取名稱包含項目及群組編號（例如「下載項目 02，第 2 組」），即使檔名相同也能區分目標。可見文字與下載流程不變，仍可用 Enter／Space 啟動；重新分析保留群組編號，單筆取代後從第 1 組重新開始。

批次進度的「已處理」包含成功與失敗，未開始就停止的項目另計；結束時分別顯示成功、失敗、已停止數，全部失敗不會顯示下載就緒。停止批次會等待執行中項目完成，不啟動剩餘項目。進度與結果摘要由同一狀態區公告，逐項清單仍可閱讀，但不再整份重複公告。

多組結果可用「上一組／下一組」切換，只有一組時不顯示群組導覽。群組切換遵守系統「減少動態效果」偏好，啟用時立即切換，一般偏好保留平滑捲動；不影響媒體選取或逐項下載。

各組「找到的媒體」標題的可存取名稱包含群組編號（例如「找到的媒體 第 2 組」），可從標題清單區分結果，可見標題不變。重新分析後聚焦的新標題保留組號，單筆取代結果後則從第 1 組開始。

「結果群組導覽」以命名群組呈現，上一組／下一組按鈕均關聯結果軌道；可逐項 Tab 並用 Enter／Space 切換，不新增工具列方向鍵模式。

各組的全選、取消全選與類型篩選位於「媒體選取操作，第 N 組」命名群組內，方便辨認操作範圍。子按鈕文字與原生鍵盤順序不變，這些動作只更新所屬群組，不會自動下載。

資料夾模式顯示已接收大小、完成／失敗檔數，總大小已知時顯示單檔百分比；收到全部 bytes 後還需成功關閉檔案才計為已儲存，不保證 OS 實體落盤。未知大小不假造百分比。同名項目另加數字後綴、不覆寫既有檔案。取消資料夾選擇不會改用一般下載；下載中可停止，已完成檔案不撤回，失敗可能留下空白檔案。

Firefox 或手機 Edge 的實際支援取決於能力與系統版本，不依品牌保證。原生下載的預設位置、逐檔詢問及多檔權限由瀏覽器設定決定，網頁不能強制略過；網頁只回報已啟動數量，實際傳輸進度請看瀏覽器。資料夾 handle 不保存，請保持頁面開啟，手機切換背景或鎖屏可能中斷。細節及手機人工驗收見 [OPERATIONS.md](OPERATIONS.md#資料夾下載與手機驗收)。

`/healthz` 只確認服務仍在執行，不代表 Instagram／X 可用；下載完成請以瀏覽器與本機檔案為準。

### 原始媒體檢視

卡片的「檢視」按鈕以項目及群組編號命名（例如「檢視項目 02，第 2 組」），方便從按鈕清單區分不同來源。可見文字仍為「檢視」；重新分析保留群組編號，單筆取代結果後重設為第 1 組。

圖片預設「適合視窗」，可按「原始大小」查看自然尺寸並在媒體區捲動；換項目會重設尺寸與捲動。上一則／下一則只在目前群組內依來源順序切換，首尾不循環、不跨群組；檢視內的「選取此項」會同步卡片、選取數與下載按鈕，關閉後保留選取，不自動下載。

影片開啟時只顯示封面／placeholder，按「播放影片」才載入原始影片，使用原生控制播放、暫停與可用的時間軸定位，不自動接續下一則。切換、關閉或重新分析會停止舊影片並解除來源；影片控制上的方向鍵不會被拿來切換項目。

原始檢視只支援 JPEG、PNG、GIF、WebP、MP4、WebM；容器正確不代表所有裝置都能解碼。來源不支援合法 Range、超時、限流或編碼不相容時會安全失敗，不轉碼、不自動重試；關閉後仍可使用原下載途徑。參照失效時需明確按「重新分析此群組」，新結果不沿用舊選取。檢視與下載共用資源上限；檢視另受完整回應期限約束，詳見[原始媒體檢視政策](OPERATIONS.md#原始媒體檢視政策)。

可用鍵盤開啟、Tab／Shift+Tab 操作、左右鍵導覽與 Esc 關閉，手機直橫向亦可操作。Tab 使用原生模態行為，背景控制不能取得焦點；瀏覽器仍可將焦點移至自己的工具列。關閉後焦點返回有效入口，下載使用原有個別「下載」或「下載選取項目」；檢視器內不另設下載按鈕。

檢視器底部控制以「媒體檢視操作」命名群組呈現，保留逐項 Tab、原生按鈕 Enter／Space 與 checkbox 的 Space 操作，不採工具列的方向鍵焦點模式。

### 桌面書籤工具

1. 在 SNS Media List 展開「桌面書籤工具」，將「送到 SNS Media List」連結拖到書籤列，不要在服務頁直接點它。
2. 無法拖曳時，手動新增同名書籤，將「手動安裝碼」的完整內容貼到書籤的網址欄位；不是貼到瀏覽器網址列。
3. 在支援的 Instagram／X 來源頁點書籤，以新分頁開啟安裝時固定的服務地址。來源網址只預填至單筆欄位，確認後自行按「分析」；不自動擷取、選取、檢視或下載。

工具區保留原生 Enter／Space 展開與收合，展開後可用 Tab 到唯讀安裝碼並全選。展開標題與拖曳連結的點擊區至少 48px 高，安裝碼字級至少 1rem；收合時安裝內容不進入 Tab 路徑。

書籤只讀目前網址，不讀 Cookie 或頁面內容。來源以 fragment（`#source=`）帶入，服務頁讀取後立即清除，不把來源放進服務 query 或 HTTP 請求；但無法保證瀏覽器歷史同步或擴充套件從未觀察到網址。服務地址變更須重新安裝；若網站／瀏覽器政策阻擋執行或新分頁，或部署登入跳轉丟失來源，請改用手動貼上。

目前不提供手機分享入口或瀏覽器擴充套件，也不保證所有桌面瀏覽器／網站皆可執行書籤碼。部署驗收與隱私限制見 [桌面書籤工具驗收](OPERATIONS.md#桌面書籤工具驗收)。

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

配置 Instagram Cookie 後，所有服務使用者都可能間接使用 operator 帳號的 Story 可見權限，包括私人、Close Friends 或受眾限定內容。服務不提供個別使用者的權限隔離，只適合本人或可信內網。兩平台同時啟用、輪替、撤銷與回復匿名模式請參閱 [操作指南](OPERATIONS.md#平台-cookie-掛載輪替與撤銷)。既有部署須沿用原 Compose project 與完整 overlays。

## REST API

| 方法與路徑 | 用途 |
| --- | --- |
| `POST /api/extractions` | 接受單一 `{"url":"…"}`，回傳來源資訊、有序媒體清單及短效連結 |
| `GET /api/media/{token}/preview` | 取得預覽；缺少可信 poster 時，結果可改指向 `/placeholder.svg` |
| `GET /api/media/{token}/view` | 沿用有效 download token 的受限原始 inline 檢視；僅影片支援單一 Range |
| `HEAD /api/media/{token}/view` | 只驗當下下載授權，不連外；成功不代表來源可顯示／播放 |
| `HEAD /api/media/{token}/download` | 僅驗證 download token，成功回傳 204，不連線上游媒體 |
| `GET /api/media/{token}/download` | 以附件串流下載媒體 |
| `GET /healthz` | 本機存活檢查，回傳 `{"status":"ok"}` |

REST 的媒體連結一律相對於服務 origin 根路徑。Preview 與 download token 不可互換；HEAD 成功不保證後續上游下載成功。公開錯誤使用 `{code, message, request_id}`，常見分類見[常見錯誤](#常見錯誤)。

## MCP Server

MCP Server **預設關閉**，啟用後透過同一 app 的 `/mcp` 提供 **Streamable HTTP**，僅公開 `extract_media` tool，與 REST 共用擷取服務、併發額度及短效 token。

`extract_media` 同樣接受明確帳號 `/stories/<username>/` Story 清單，最多 20 則（較低 operator 上限仍有效）；超量回傳安全錯誤、不提供部分結果。每則保留自己的檔名，精確 Story 仍只取單則；工作階段可見範圍與 Web 相同，不提供個別使用者權限隔離。

使用明確的 Compose override 啟用：

```bash
docker compose -f docker-compose.yaml -f docker-compose.mcp.yaml up -d --build
```

將 MCP Client 的 Streamable HTTP endpoint 設為 `http://127.0.0.1:8000/mcp`，不需要新增 port。已有部署須沿用原 project 與全部 Cookie overlays；協定檢查、設定及回復流程見 [MCP 操作指南](OPERATIONS.md#mcp-部署)。本機 Uvicorn 可使用 `SNS_MEDIA_MCP_ENABLED=true` 環境變數；Compose 的固定 environment 必須以 override 覆寫。

Tool input（只接受一個長度 1–2048 的 URL 字串）：

```json
{"url":"https://x.com/example/status/123/"}
```

結果包含來源資訊、檔名、媒體類型、可用的尺寸／時長，以及 preview／download URL；[完整結果範例](OPERATIONS.md#工具輸入與結果)見操作指南。MCP 不傳圖片／影片二進位內容，也不回傳 upstream URL、Cookie、headers 或 raw extractor output，下載仍使用 `/api/media/{token}/download`。

### 絕對媒體連結

- 未設定 `SNS_MEDIA_PUBLIC_BASE_URL`：回傳 root-relative **相對連結**，Client 依 operator 提供的服務 origin 解析，不能將 `/mcp` 當作路徑前綴。
- 設為 `https://sns-media.example.internal`：MCP 連結變為該 origin 加 `/api/media/{token}/preview` 或 `/api/media/{token}/download`；placeholder 也變為絕對連結，null preview 保持 null。
- **REST API 無論是否設定都維持相對連結**。此值只接受 HTTP(S) origin，不支援公開 URL path prefix，也不提供驗證或自動修改 Host／Origin allowlist。

Compose 請使用自行管理的 deployment-owned override；LAN／reverse proxy 範例與完整驗證規則見[公開媒體 Origin](OPERATIONS.md#公開媒體-origin-與-lan-override)。

若外部收件者需要直接開啟連結，可使用 Cloudflare Tunnel 的 [Nginx 媒體專用入口](OPERATIONS.md#cloudflare-tunnel-媒體專用入口)，或讓 [`cloudflared` 直接依路徑代理](OPERATIONS.md#方式-2cloudflared-直接代理不使用-nginx)。專用網域只提供下載、預覽與佔位圖；首頁、擷取 API 和 `/mcp` 保留在私有入口。持有有效短效 token 的人即可存取，部署時須為 token 路徑設定 Bypass cache。

### 請求限制與存取邊界

所有 MCP Client 共用限流身分：預設同時最多一個 MCP extraction，每 60 秒最多 **10 個 POST**，其中 1 個保留給匹配的 legacy cancellation；握手與工具列表也消耗一般額度。REST／MCP 合計受 `SNS_MEDIA_MAX_EXTRACTIONS` 約束，超限不排隊。

MCP 僅適合 loopback、可信網路或有驗證的 reverse proxy，目前沒有 OAuth／個別使用者授權；啟用平台 Cookie 後，MCP 使用者也可能間接使用 operator 帳號的可見權限。Host／Origin 設定及限流細節見[操作指南](OPERATIONS.md#mcp-部署)。

## 安全設計

- 僅接受明確支援的 HTTPS URL 與平台/CDN host，拒絕不安全 scheme、port 與路徑。
- 每次連線前驗證所有 DNS A/AAAA 回應，拒絕 private、loopback、link-local 與 reserved IP。
- Extractor 經受限 loopback CONNECT proxy 執行，隔離 HOME、proxy variables、plugins 與 user config。
- Preview 與 download token 綁定用途，預設有效 10 分鐘，僅保存於單一 process 記憶體。
- Container 使用單 worker、UID 10001、read-only root filesystem 與 bounded tmpfs。
- 不掛載持久 media volume，且不應記錄 token path、Cookie、request body 或 upstream media URL。

## 關鍵設定

常用預設值包括 600 秒 token TTL、500 MB 單檔上限、10 秒連線 timeout、30 秒 read idle timeout、4 個 process-wide 與每 client 2 個下載 slot。Generated preview 預設由 `SNS_MEDIA_GENERATED_PREVIEWS_ENABLED=false` 關閉；環境變數見[設定](OPERATIONS.md#設定)，下載與預覽的期限差異見[timeout 說明](OPERATIONS.md#批次下載與-timeout)。

## 本機開發

需求：Python 3.12 與 [uv](https://docs.astral.sh/uv/)。

```bash
uv sync --extra dev
uv run uvicorn sns_media_list.app:create_app --factory --host 127.0.0.1 --port 8000 --workers 1 --no-access-log
```

應用程式啟動時會在 `127.0.0.1:8765` 建立內部 extractor CONNECT proxy；請勿同時啟動另一個使用相同 port 的 instance。

前端直接由 `src/sns_media_list/static/` 提供，沒有 Node.js 打包步驟。執行瀏覽器測試前，使用專案鎖定的 Playwright 安裝匹配的瀏覽器：

```bash
uv run playwright install chromium firefox webkit
```

只跑主要流程可僅安裝 `chromium`；跨引擎媒體測試另需 Firefox 與 WebKit。升級 Playwright 後須重新核對及安裝對應 browser revision，不以其他版本快取或 symlink 代替；共用快取且要保留其他版本時，可在安裝指令前加 `PLAYWRIGHT_SKIP_BROWSER_GC=1`。缺少主機函式庫時依 Playwright 診斷另外處理，不代表僅下載瀏覽器就可執行。

若啟用本機 generated preview，還須提供 `ffmpeg` 執行檔；Docker 映像已包含對應版本。

## 測試與品質檢查

```bash
uv run pytest -q
uv run ruff check .
uv run ruff format --check .
uv run mypy src
uv run python scripts/check_function_docstrings.py src tests scripts
```

依變更範圍追加 [gallery-dl contract、容器、Nginx 與安全檢查](OPERATIONS.md#自動化檢查)。瀏覽器測試可能因對應引擎 runtime 不可用而跳過，須逐引擎與通過結果分開記錄；Playwright WebKit 不等於實體 Safari 驗收。真實平台驗證僅使用 [owner-controlled 內容](OPERATIONS.md#人工-smoke-驗證)。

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
deploy/nginx/         有身分驗證的 reverse proxy 設定範例
docker-compose*.yaml  基本部署與 Cookie／MCP overlays
Dockerfile            非 root 執行的正式映像
OPERATIONS.md         部署、設定、診斷與驗證指南
```

## 常見錯誤

| Code | HTTP | 說明 |
| --- | ---: | --- |
| `unsupported_url` | 400 | URL host、scheme 或媒體 path 不受支援 |
| `post_unavailable` | 404 | 貼文不存在、需要登入，或匿名 extractor 無法讀取 |
| `story_auth_required` | 403 | 未配置 Instagram Cookie，或匿名 Story 擷取需要登入驗證；請聯絡服務管理者 |
| `story_unavailable` | 404 | 精確 Story 或帳號清單目前無可取得的內容；不細分或推斷已過期、刪除或不可見 |
| `local_rate_limited` | 429 | 本機請求額度用盡或 extraction/download slot 已滿，依 `Retry-After` 等待 |
| `upstream_rate_limited` | 429 | 平台暫時限制請求，請稍後再試 |
| `platform_authentication_failed` | 503 | 平台 session／驗證要求無法使用；不代表已確認 Cookie 過期 |
| `extraction_failed` | 502 | 其他擷取失敗；configured Story 僅有 HTTP 401/403 時保守歸類 |
| `extraction_timeout` | 504 | 擷取超過既有期限，請稍後再試 |
| `token_expired` | 410 | Token 已超過 TTL，請重新分析 |

API 不會回傳 upstream media URL、Cookie、credentials、raw extractor output 或 stack trace。請勿在 issue、log 或錯誤回報中貼出 media token、Cookie 或敏感 URL。管理者可依[故障排除](OPERATIONS.md#故障排除)查詢安全事件；Story 的公開錯誤與內部診斷分層見 [Story 診斷](OPERATIONS.md#instagram-story-擷取診斷)。

Story 的帳號解析可能先於 Story 清單查詢失敗。明確 `Requested user could not be found` 會回傳 `extraction_failed`／502，而非表示 Story 已失效；真正 Story 不存在或未辨明對象的 NotFound／404 仍依既有 `story_unavailable` 契約處理。同帳號在瀏覽器可見或已配置 Cookie，不能證明服務使用的 API 工作階段有效，也不能只由 `not_found` 日誌判定 Story 已過期。

本專案使用 pinned [`gallery-dl`](https://github.com/mikf/gallery-dl) 執行 extraction；其 GPL-2.0-only notice 位於 [`LICENSES/gallery-dl.txt`](LICENSES/gallery-dl.txt)。FFmpeg notice 位於 [`LICENSES/ffmpeg.txt`](LICENSES/ffmpeg.txt)，專案程式碼採 [MIT License](LICENSE)。
