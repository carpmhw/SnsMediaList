"""資源基準專用的真實 Uvicorn 應用：只替換外部平台與媒體來源，並加入測試計數。

負載規模由環境變數決定（見 scripts/benchmark_media_resources.py 的 server_environment）；
不修改正式 app factory、路由或預設設定，只在測試設定放寬限流時間窗與 token 容量，
讓同一程序可連續跑預熱加五輪樣本而不被 429 或容量錯誤中斷。
"""

import os
from typing import Any

from starlette.responses import JSONResponse
from starlette.routing import Route

from sns_media_list.app import create_app
from sns_media_list.config import Settings
from sns_media_list.extractor.gallery_dl import _add_post_context
from sns_media_list.network.media_client import MediaResponse
from sns_media_list.network.media_viewing import ViewRange
from sns_media_list.security.tokens import TokenStore
from sns_media_list.services.extraction_service import ExtractionService
from sns_media_list.url_validation import ValidatedExtractionTarget
from tests.media_fixtures import original_png

CDN = "https://scontent.cdninstagram.com/bench"
VIDEO_HEADER = b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom"
PATTERN = bytes(range(256)) * 256
PNG = original_png()


def benchmark_settings() -> Settings:
    """沿用正式預設，只放寬重複量測會撞到的限流時間窗與 token 容量，並停用 extractor proxy。"""
    return Settings(
        generated_previews_enabled=False,
        rate_limit_window_seconds=0.001,
        token_capacity=5000,
    ).model_copy(update={"extraction_proxy_port": 0})


class SyntheticExtractor:
    """依目標類型產生固定數量的合成 metadata，不啟動 gallery-dl 或連外。"""

    async def extract(self, target: ValidatedExtractionTarget) -> list[dict[str, Any]]:
        """Story 清單回傳 BENCH_STORIES 則；video 貼文回傳一部影片；其餘回傳 BENCH_IMAGES 張圖。"""
        if target.kind == "story_list":
            count = int(os.environ.get("BENCH_STORIES", "20"))
            return _add_post_context(
                [
                    {
                        "media_id": str(1000 + index),
                        "num": 1,
                        "type": "story",
                        "extension": "png",
                        "url": f"{CDN}/story-{index}.png",
                        "display_url": f"{CDN}/story-{index}-preview.png",
                    }
                    for index in range(count)
                ],
                target,
            )
        base = {"platform": "instagram", "post_url": target.canonical_url}
        if target.target_id == "benchvideo":
            return [
                {
                    **base,
                    "post_id": target.target_id,
                    "num": 1,
                    "type": "video",
                    "url": f"{CDN}/video.mp4",
                    "extension": "mp4",
                    "progressive": True,
                }
            ]
        count = int(os.environ.get("BENCH_IMAGES", "10"))
        return [
            {
                **base,
                "post_id": target.target_id,
                "num": index + 1,
                "type": "image",
                "url": f"{CDN}/{target.target_id}-{index}.png",
                "display_url": f"{CDN}/{target.target_id}-{index}-preview.png",
                "extension": "png",
            }
            for index in range(count)
        ]


class GeneratedReader:
    """逐段產生固定長度內容：開頭為 MP4 標頭，其後重複同一塊樣板，不配置整份影片。"""

    def __init__(self, length: int, prefix: bytes = VIDEO_HEADER) -> None:
        """保存剩餘長度與尚未送出的標頭。"""
        self.remaining = length
        self.prefix = prefix[:length]
        self.offset = 0

    async def read(self, size: int) -> bytes:
        """回傳不超過要求大小的下一段；用完回傳空位元組。"""
        if self.remaining == 0:
            return b""
        size = min(size, self.remaining)
        if self.prefix:
            chunk, self.prefix = self.prefix[:size], self.prefix[size:]
        else:
            start = self.offset % len(PATTERN)
            chunk = (PATTERN[start:] + PATTERN)[:size]
        self.offset += len(chunk)
        self.remaining -= len(chunk)
        return chunk


class BytesReader:
    """依要求大小切出既有小型內容，用於合成圖片。"""

    def __init__(self, body: bytes) -> None:
        """保存待送出的內容。"""
        self.body = body

    async def read(self, size: int) -> bytes:
        """回傳下一段內容；用完回傳空位元組。"""
        chunk, self.body = self.body[:size], self.body[size:]
        return chunk


class ClosingWriter:
    """提供 MediaResponse 所需的連線關閉介面，合成來源沒有實際 socket。"""

    def close(self) -> None:
        """合成來源不需關閉任何連線。"""

    async def wait_closed(self) -> None:
        """立即完成清理。"""


class SyntheticClient:
    """以正式 MediaResponse 包裝合成圖片與分段影片，保留大小限制與讀取逾時。"""

    def __init__(self, settings: Settings) -> None:
        """保存下載大小上限。"""
        self.max_bytes = settings.max_download_bytes

    async def fetch(
        self,
        url: str,
        *,
        headers: Any,
        range_start: int | None = None,
        view_range: ViewRange | None = None,
    ) -> MediaResponse:
        """影片依 BENCH_VIDEO_BYTES 分段產生；其餘回傳可解碼 PNG。量測不使用 Range。"""
        assert range_start is None and view_range is None
        if url.endswith(".mp4"):
            length = int(os.environ.get("BENCH_VIDEO_BYTES", str(128 * 1024 * 1024)))
            reader: Any = GeneratedReader(length)
            response_headers = {"content-type": "video/mp4", "content-length": str(length)}
        else:
            reader = BytesReader(PNG)
            response_headers = {"content-type": "image/png", "content-length": str(len(PNG))}
        return MediaResponse(
            200, response_headers, reader, ClosingWriter(), max_bytes=self.max_bytes
        )


class RequestCounter:
    """在伺服器入口計數分析、預覽與下載請求，並追蹤仍在途的請求；只保存整數。"""

    def __init__(self, app: Any) -> None:
        """保存下層應用並初始化計數。"""
        self.app = app
        self.counts = {
            "extractions": 0,
            "previews": 0,
            "download_heads": 0,
            "download_gets": 0,
        }
        self.active = 0

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        """只計 API 請求；在途數在下層應用（含串流 body）結束或取消後才扣回。"""
        path = scope.get("path", "") if scope["type"] == "http" else ""
        if not path.startswith("/api/"):
            await self.app(scope, receive, send)
            return
        method = scope["method"]
        if path == "/api/extractions" and method == "POST":
            self.counts["extractions"] += 1
        elif path.endswith("/preview"):
            self.counts["previews"] += 1
        elif path.endswith("/download"):
            self.counts["download_heads" if method == "HEAD" else "download_gets"] += 1
        self.active += 1
        try:
            await self.app(scope, receive, send)
        finally:
            self.active -= 1


def factory() -> Any:
    """使用正式 app factory，只替換 extractor 與媒體來源，並加入 /fixture-stats 計數路由。"""
    settings = benchmark_settings()
    service = ExtractionService(
        settings,
        extractor=SyntheticExtractor(),
        token_store=TokenStore(
            capacity=settings.token_capacity, ttl_seconds=settings.token_ttl_seconds
        ),
    )
    app = create_app(
        settings=settings, extraction_service=service, media_client=SyntheticClient(settings)
    )
    counters: list[RequestCounter] = []

    def build_counter(inner: Any) -> RequestCounter:
        """建立計數 middleware 並保留參照供統計路由讀取。"""
        counter = RequestCounter(inner)
        counters.append(counter)
        return counter

    app.add_middleware(build_counter)

    async def stats(_request: Any) -> JSONResponse:
        """回傳在途請求、下載租約與各類請求數；不含 token、路徑或上游網址。"""
        counter = counters[-1]
        return JSONResponse(
            {
                "active": counter.active,
                "leases": app.state.limiter._active_downloads,
                **counter.counts,
            }
        )

    # 靜態 mount 前加入測試路由，不更動正式應用路由。
    app.router.routes.insert(0, Route("/fixture-stats", stats))
    return app
