# SNS Media List — Agent 工作指南

本指南適用於整個儲存庫。所有指令在儲存庫根目錄執行，維運細節見 [OPERATIONS.md](OPERATIONS.md)。

## 1. 溝通與程式規範

- 回覆、工作說明、文件及新增或修改的註解使用繁體中文；程式識別字沿用既有英文命名。
- 所有函數都須有註解。Python（含方法、非同步、巢狀函數及測試 helper）用 docstring；JavaScript 沿用 JSDoc。修改函數時將其英文註解改為繁體中文，無須翻譯未修改的函數。
- Python 使用明確的型別標註，維持 `mypy` strict 檢查；不要以大量 `Any`、忽略註解或停用規則掩蓋問題。
- Ruff 設定以 `pyproject.toml` 為準：Python 3.12、每行 100 字元，啟用 `E/F/I/UP/B`。
- 維持變更聚焦，先確認工作目錄中的既有修改，避免覆寫使用者工作。只有使用者明確要求時才 commit、push 或建立 PR。

## 2. 專案定位與功能邊界

SNS Media List 是低併發、自架式媒體整理、預覽與下載工具，後端採 FastAPI，前端為直接提供的 HTML、CSS 與原生 JavaScript。

- 支援 Instagram 單篇貼文、Reel、`/stories/<username>/<numeric-media-id>/` 單則 Story、`/stories/<username>/` 當下清單及 X/Twitter 單篇狀態。圖片、漸進式影片及 X 動畫 GIF 保留來源順序，每則 Story 只輸出一個主要媒體。
- 批次分析最多 5 個 URL，由前端循序呼叫單筆 API；不要將其改成後端批次工作佇列。
- 「下載選取項目」依能力而非品牌選擇模式：安全環境支援資料夾 picker／寫入／串流時，每批選一次資料夾並逐檔串流寫入，body 完整且 close 成功才計為已儲存；否則逐項交給瀏覽器原生下載，「已開始下載」不等於已保存。個別「下載」按鈕始終為原生方式；不保存目錄 handle、不新增前端 Range resume 或自動重試，細節見 `OPERATIONS.md` 的「資料夾下載與手機驗收」。
- 桌面書籤工具只把來源頁網址以 fragment 帶到固定服務入口並預填單筆欄位；不自動分析、選取、檢視或下載，也不讀取來源頁內容或 Cookie。
- Story 清單預設及最高 20 則，較低 operator 上限仍生效；超量整次拒絕、提醒改貼單則，不截斷或核發部分 token。逐則保留自己的 media ID／檔名，不使用帳號 reel ID。
- 不建立使用者帳號、歷史記錄或永久完整媒體儲存；目前不提供帳號 feed、跨帳號 Stories tray、歷史／過期 Stories、Highlights、ZIP、轉碼或 HLS/DASH 合併。
- 匿名存取受平台限制；operator 可透過唯讀 Cookie 檔提供對應平台的帳號可見權限。服務沒有個別使用者權限隔離。

若任務涉及擴充上述邊界，先確認需求與相關規格，再同步調整實作、測試和文件。

## 3. 先讀哪些檔案

| 路徑 | 用途 |
| --- | --- |
| `README.md` | 功能範圍、快速開始與開發入口 |
| `OPERATIONS.md` | 設定、部署、安全邊界、下載診斷與人工 smoke 流程 |
| `pyproject.toml`、`uv.lock`、`.github/workflows/python-quality.yml` | 套件版本、工具設定與 CI 檢查 |
| `openspec/specs/`、`openspec/changes/` | 正式需求、變更提案及任務；`archive/` 保存歷史變更 |
| `src/sns_media_list/config.py` | `Settings`、預設值及環境變數驗證 |
| `Dockerfile`、`docker-compose.yaml`、`docker-compose.*-auth.yaml`、`docker-compose.mcp.yaml` | 映像、執行限制、各平台 Cookie overlay 與選用 MCP overlay |
| `deploy/nginx/sns-media-list.conf` | 私有入口的驗證與串流設定 |
| `deploy/nginx/sns-media-list-public-media.conf` | Cloudflare Tunnel 專用的公開媒體入口 |

處理有對應 OpenSpec change 的任務時，先閱讀其 proposal、design、specs 與 tasks（若存在），依任務更新完成狀態。不要把歷史 archive 當成目前待辦，也不要因一般小修擅自建立或封存 change。若規格與實作不一致，明確指出差異，不以猜測擴大修改。

目前 `.gitignore` 忽略 `openspec/`、`docs/`、`.opencode/`、`.superpowers/` 與 `.agents/`；它們可能只存在於本機，新 checkout 不保證有這些資料。`.gitignore` 雖也列出 `AGENTS.md`，但本檔已被 Git 追蹤，修改仍會出現在 diff 中。先確認檔案存在與 Git 追蹤狀態；修改被忽略的文件時需在交付中註明，不能把它當成已納入版本控制，也不要自行 force-add 或修改 ignore 規則。

## 4. 架構與責任分工（`src/sns_media_list/`）

| 路徑 | 責任 |
| --- | --- |
| `app.py` | `create_app` 工廠、依賴組裝、lifespan、例外處理與靜態檔案掛載 |
| `api/` | `routes.py` 管理分析、下載、預覽、檢視與串流生命週期；`limits.py`、`middleware.py` 管理限流與入口安全 |
| `url_validation.py` | 支援的平台 URL 與精確目標驗證 |
| `services/extraction_service.py`、`services/extraction_coordinator.py` | 前者協調擷取、正規化與 token 核發，後者管理 REST／MCP 共享擷取配額 |
| `mcp/` | 可選 MCP：`server.py` SDK server factory、`tools.py` 唯一 `extract_media` tool 與公開錯誤、`models.py` 公開結果模型、`middleware.py` ASGI 前置限流與回應隱私邊界 |
| `extractor/` | `gallery_dl.py` 管理受限子程序、Cookie、DataJob 與錯誤分類；`normalizer.py` 處理媒體順序、檔名與 metadata |
| `network/dns.py`、`network/connect_proxy.py` | DNS/IP 政策與 extractor CONNECT proxy |
| `network/media_client.py` | 受限 upstream 媒體連線與讀取 |
| `network/media_viewing.py`、`services/media_viewing.py` | 原始檢視的 typed Range、被動 inline headers，以及有界檔頭探測協調 |
| `security/tokens.py` | 有容量、TTL 與用途限制的記憶體 token store |
| `services/thumbnail.py`、`services/thumbnail_cache.py` | 受限縮圖生成、快取與併發協調 |
| `models.py`、`errors.py`、`logging_config.py` | 公開／私有資料模型、錯誤契約與安全日誌 |
| `static/` | `app.js` 為唯一入口，負責事件註冊、群組建立與替換、共享選取、期限提示及各模組組裝；`analysis-queue.js` 管理批次循序、停止、失敗插回與分析世代；`downloads.js` 管理預檢、原生交接、選取批次、重選與停止；`folder-writer.js` 管理資料夾避名、逐段寫入與 close；`preview.js` 管理全頁單一預覽排程與重試；`viewer.js` 管理檢視器、共享選取與可取消預檢；`bookmarklet.js` 產生書籤碼並解析 `#source=` |

主要流程：`POST /api/extractions` → URL 驗證 → extractor → 正規化 → token 核發 → 前端透過 `/api/media/{token}/preview` 或 `/api/media/{token}/download` 取得媒體，檢視器以同一 download token 呼叫 `/api/media/{token}/view`。下載與檢視另有 `HEAD` 預檢；`GET /healthz` 不應存取外部平台。

`ExtractionService` 的媒體連結維持 root-relative，REST 不因公開 origin 設定改變。MCP transport adapter 可只依明確且經驗證的 `SNS_MEDIA_PUBLIC_BASE_URL` 投影為絕對 preview／download URL；設定從 app-local Settings 傳遞，不從 Request Host／Forwarded headers 或 allowlists 推導，也不反向修改 ingress allowlists。不新增 public origin、media URL 或 token 日誌。

## 5. 必須維持的執行與資料邊界

- **單 process／單 worker：** token、限流與快取是 process-local；部署維持 `--workers 1`，不可直接增加 worker 或副本假設狀態共享。
- **受控對外連線：** 保留 HTTPS、host、port、DNS A/AAAA 與 IP 檢查，以及重新導向限制；不能為了通過某個 URL 放寬為任意網域或繞過 CONNECT proxy。
- **Extractor 隔離：** 保留 HOME、環境變數、proxy、plugins、使用者設定與 subprocess 資源限制。
- **公開／私有模型分離：** upstream URL、request headers 與憑證留在私有資料；不要序列化 `PrivateMediaRecord` 給前端。Preview/download token 必須維持用途綁定與期限。
- **Cookie 僅用於擷取：** 僅從 operator 掛載的對應平台唯讀檔讀取；不新增 UI/API Cookie 上傳，不把 Cookie 傳給 preview/download CDN。
- **日誌不洩漏敏感資料：** 不記錄完整 token 路徑、Cookie、request body、upstream media URL 或 raw extractor output。維持 Uvicorn `--no-access-log`，reverse proxy 的對應 access log 也須停用或遮蔽。錯誤使用既有 `AppError` 與 `ErrorResponse` 契約。
- **串流：** 限制讀取量，斷線、逾時或取消時釋放上游連線與併發名額。下載設連線與讀取閒置逾時，不套用預覽的整檔期限。僅符合[續傳條件](OPERATIONS.md#安全下載診斷)的漸進式影片提前 EOF 可嘗試一次經驗證的 Range 續傳。
- **完成判定：** 已送 headers 後中斷使用 `StreamAborted`，不補送回應。只記一次終止事件，最後 body 與清理均成功才記 `completed`；`bytes_streamed` 不代表落盤量。
- **預覽有界限：** 優先使用可信 CDN poster，缺少時預設使用 `/placeholder.svg`。Generated preview 預設關閉；啟用時保留輸入／輸出大小、時間、併發及快取上限。
- **原始檢視獨立：** `/api/media/{token}/view` 沿用有效 download token，不新增 purpose／token、不刷新 TTL 或改 extraction schema；HEAD 204 不連外，不證明可顯示或播放。僅 view 影片接受 typed single Range，不能放寬 download／preview 的 caller Range。檢視受 MIME／signature 白名單、單一 lease、完整 response deadline 與 byte budget 約束，不重試、續傳、轉碼或快取完整來源；保留 passive inline headers 與 token 日誌遮蔽，檢視不算 attachment completed。格式清單、probe 大小與錯誤碼見 `OPERATIONS.md` 的「原始媒體檢視政策」。
- **部署限制：** 維持 UID/GID 10001、唯讀 root filesystem、bounded tmpfs、loopback port 與無永久媒體 volume 的設計。

`secrets/` 與真實 Cookie 檔不是一般探索資料；不要將其內容加入程式、測試 fixture、文件或建置 context。平台實測依 `OPERATIONS.md` 使用 owner-controlled 內容。

### [Cloudflare Tunnel 媒體專用入口](OPERATIONS.md#cloudflare-tunnel-媒體專用入口)

- 僅公開 `/api/media/{token}/download`、`/api/media/{token}/preview` 和 `/placeholder.svg`。其他路徑（含首頁、`/api/extractions`、`/mcp`、`/healthz`、原始媒體 `/view`）一律回 `404`。沿用短效 token，`/api/media/` 必須略過快取，日誌不得包含 token。
- Nginx 專用入口只允許 GET，下載與佔位圖另允許 HEAD。保留憑證與來源 IP 標頭清除規則，停用存取日誌並避免錯誤日誌洩漏 URI。
- `cloudflared` 直接代理由 app 判斷 HTTP 方法。`SNS_MEDIA_TRUSTED_PROXY_CIDRS` 不得涵蓋其連入位址，以免訪客透過 `X-Forwarded-For` 指定限流身分。

### [擷取失敗診斷](OPERATIONS.md#extractor-diagnostic-欄位)

`failure_stage`、`extractor_diagnostics` 僅供伺服器診斷，保留日誌白名單與公開錯誤契約。即使退出碼為 `0` 也要檢查 DataJob；只採第一筆 error 的證據，不混入 stderr、後續錯誤或 URL 中的數字。用合成資料驗證分類、去識別與反例，勿保存真實 Story URL、Cookie 或原始輸出。

## 6. 本機開發

使用 Python 3.12 與 `uv`。日常同步與驗證加上 `--locked`，鎖檔不符時先查明原因，僅在有意調整相依套件時更新 `uv.lock`。

```bash
uv sync --locked --extra dev
uv run --locked --extra dev uvicorn sns_media_list.app:create_app --factory --host 127.0.0.1 --port 8000 --no-access-log
```

內部 extractor proxy 使用 `127.0.0.1:8765`，避免連接埠衝突。後端沿用依賴注入與分層，網路政策放 `network/`，格式相容性放 `extractor/`。前端直接修改 `src/sns_media_list/static/`，無需打包；保留繁體中文、鍵盤操作、請求取消與過期結果防護。子模組以同目錄相對路徑匯入，不反向匯入 `app.js`，入口所需的畫面更新以工廠函式回呼注入；新增靜態檔會由 `pyproject.toml` 的 package-data 一併打包，發佈或回退時入口與相依模組須成套替換。

- **可區分的可存取名稱：** 批次結果中重複出現的控制項（檢視、下載、複製檔名、重新分析、來源連結、選取操作區等）在 `aria-label` 帶入項目序號與群組編號，例如 `下載項目 01，第 2 組`；新增同類控制項時沿用相同格式。
- **焦點管理：** 驗證失敗時把焦點移回錯誤欄位，並以 `aria-describedby` 關聯提示；重新分析、預覽失敗與替換結果後保留或恢復合理的鍵盤定位。開頁或書籤帶入來源時不自動聚焦。
- **檢視器：** 使用原生 `dialog` 的 `showModal()` 處理焦點隔離與捲動鎖定，不自行實作 focus trap；關閉時回到觸發元素或指定的 fallback。
- **狀態公告：** 進度與結果以既有 `role="status"`／`aria-live="polite"` 區域公告，不把逐段 bytes 或已開始下載公告成完成；未知長度不顯示虛構百分比。
- **視覺與輸入：** 文字對比至少 4.5:1；觸控目標至少 44px；`hover: none` 裝置直接顯示原本需 hover 的資訊；動畫遵守 `prefers-reduced-motion`。
- **測試：** 互動語意以 `tests/browser/` 的 Playwright 測試驗證，優先用 `get_by_role` 與可存取名稱定位；命名沿用 `test_*_action_names.py`、`test_*_semantics.py` 等既有分類。

瀏覽器測試只用專案鎖定的 CLI 安裝 Chromium：`uv run --locked --extra dev playwright install chromium`。

檢查既有 Docker 部署時，先依 Compose labels 確認實際 project／service／container，再使用對應 `-p`、`-f` 與 Cookie overlays。當前目錄的 `docker compose ps` 沒有結果，不代表主機沒有運作中的服務。比對 source pin、容器內 runtime 版本與 image ID／digest；原始碼修改不會自動更新已建置映像，依使用者要求的部署範圍操作並回報實際生效版本。

## 7. 測試與驗證

先執行與變更相關的測試，再依影響範圍執行必要的整體檢查。以既有 fixture、fake extractor、注入式 client 和本機測試 server 驗證；不要讓一般測試依賴真實平台或 Cookie。

| 變更範圍 | 對應測試 |
| --- | --- |
| URL、模型、設定、token、extractor、網路與縮圖 | `tests/unit/` |
| API、錯誤、限流、串流生命週期與原始檢視 | `tests/api/` |
| 本機真實 HTTP 串流、下載、檢視、連線中斷與獨立 Uvicorn 日誌 | `tests/integration/` |
| MCP transport、限流、公開結果與日誌 | `tests/api/test_mcp.py`、`tests/integration/test_mcp.py`、`tests/integration/test_mcp_diagnostics.py` |
| 前端互動、選取／資料夾下載、檢視器、書籤工具與批次 queue | `tests/browser/`；模組相依方向與打包見 `tests/test_static_modules.py` |
| Docker／Compose／Nginx 契約 | `tests/container/` |
| README、操作指南與人工／MCP smoke 工具 | `tests/test_readme.py`、`tests/test_operations_docs.py`、`tests/test_manual_smoke.py`、`tests/test_mcp_smoke.py` |

依影響範圍選用。CI 的 pytest 範圍見 [python-quality.yml](.github/workflows/python-quality.yml)，不含瀏覽器與容器測試；下列 `pytest -q` 執行完整套件。

```bash
uv run --locked --extra dev pip-audit --local
uv run --locked --extra dev pytest -q
uv run --locked --extra dev ruff check .
uv run --locked --extra dev ruff format --check .
uv run --locked --extra dev mypy src
uv run --locked --extra dev python scripts/check_function_docstrings.py src tests scripts
```

純文件修改通常只需核對路徑、指令與相關文件測試。Docstring checker 只檢查 Python docstring 是否存在；繁體中文內容與 JavaScript 註解須人工核對。

```bash
# gallery-dl 升級或 adapter／診斷／正規化／egress 變更
uv run --locked --extra dev python scripts/verify_gallery_contract.py
# 部署變更（smoke 需要 Docker daemon）
docker compose config --quiet
uv run --locked --extra dev python scripts/container_smoke.py
# Nginx：預設只檢查私有入口，公開入口需指定設定檔並執行代理測試
uv run --locked --extra dev python scripts/check_nginx_config.py
uv run --locked --extra dev python scripts/check_nginx_config.py deploy/nginx/sns-media-list-public-media.conf
uv run --locked --extra dev pytest -q tests/container/test_public_media_nginx.py
# MCP：先以 SNS_MEDIA_MCP_ENABLED=true 啟動服務
uv run --locked --extra dev python scripts/mcp_smoke.py http://127.0.0.1:8000/mcp
```

Extractor 診斷變更另驗證 `tests/unit/test_errors.py`、`tests/unit/test_logging.py`、`tests/api/test_extractions.py` 與 `tests/integration/test_extraction_diagnostics.py`，確認既有 API 契約及實際 JSON 日誌。`verify_gallery_contract.py` 會執行 contract、normalizer、quality、process 與 egress 測試，不包含上述全部日誌與 API 測試。

- **容器驗證：** 保留獨立 Compose project、動態連接埠與專用映像標籤，不替換現有服務。測試映像通過不能代替候選映像驗證。
- **相依套件或映像升級：** 保留精確 pin、映像 digest 與授權聲明。依[升級與 rollback](OPERATIONS.md#升級與-rollback)對候選映像執行 `uv run --locked --extra dev python scripts/security_gate.py --image <candidate-image>`。
- **gallery-dl：** 同步 `pyproject.toml`、`uv lock` 產生的 `uv.lock`、`LICENSES/gallery-dl.txt` 的版本與 release 連結。依官方 release notes 核對 Story／Post／Reel 相容性，維運說明不寫死版本，先依 `OPERATIONS.md`「gallery-dl 新版檢查與雙版本對照」執行 `compare_gallery_versions`，升級後再執行 `verify_gallery_contract.py`。
- **Dockerfile APK 修補：** 同步 `OPERATIONS.md`「Alpine runtime 修補與版本核對」、`tests/container/test_container.py` 與 `tests/test_operations_docs.py` 的 pin 清單。
- **真實平台：** 依 `OPERATIONS.md` 人工驗收；短效的精確 Story 為選用案例，不作為 CI 或發佈門檻。

## 8. 完成交付

- 行為變更同步檢視相關測試與 `openspec/specs/`；使用者可見功能更新 `README.md`，設定與部署行為更新 `OPERATIONS.md`。
- 新增或修改環境變數時，同步確認 `config.py`、相關 Compose 設定、文件與測試；應用程式設定沿用 `SNS_MEDIA_` 前綴。
- 檢查 diff 是否只有本次任務所需內容，沒有憑證、暫存媒體、瀏覽器產物或無關 lockfile 變動。
- 最終回覆說明修改檔案、主要效果、實際執行的驗證及結果；若有未執行、跳過或失敗的檢查，清楚交代原因，不宣稱未驗證項目已通過。涉及容器時區分原始碼修正、映像建置與部署生效；合成測試通過不代表原平台事件已修復。
