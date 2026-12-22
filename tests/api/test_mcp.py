"""MCP 正式路由、app-local factory 與 parent lifespan 的契約測試。"""

import asyncio
import json
import re
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import TYPE_CHECKING, cast

import httpx
import pytest
from mcp import Client
from starlette.applications import Starlette

from sns_media_list.api.limits import RequestLimiter
from sns_media_list.app import create_app
from sns_media_list.config import Settings
from sns_media_list.errors import AppError
from sns_media_list.network.connect_proxy import ConnectProxy
from sns_media_list.services.extraction_coordinator import ExtractionCoordinator
from tests.mcp_helpers import X_URL, FakeExtractor, make_service

if TYPE_CHECKING:
    from sns_media_list.mcp.server import McpRuntime


PROJECT_ROOT = Path(__file__).parents[2]


class FakeProxy:
    """不 bind port 的 proxy 替身，記錄 resource 清理順序。"""

    def __init__(self, events: list[str], *, fail: bool = False) -> None:
        """保存 trace 與可注入的 startup failure。"""
        self.events = events
        self.fail = fail

    async def serve(self, _host: str, _port: int) -> asyncio.Server:
        """模擬 listener 啟動，回傳最小 server lifecycle 介面。"""
        self.events.append("proxy_start")
        if self.fail:
            raise RuntimeError("synthetic proxy failure")
        return cast(asyncio.Server, self)

    def close(self) -> None:
        """記錄 listener 已被關閉。"""
        self.events.append("proxy_close")

    async def wait_closed(self) -> None:
        """記錄等待 listener 結束。"""
        self.events.append("proxy_wait_closed")

    async def close_clients(self) -> None:
        """記錄 client connections 被清理。"""
        self.events.append("proxy_close_clients")


@pytest.mark.parametrize("enabled", [False, True])
@pytest.mark.parametrize("base", ["http://192.168.50.14:8000", "https://public.example"])
async def test_public_origin_keeps_rest_and_static_contracts(enabled: bool, base: str) -> None:
    """公開 origin 不改 REST links、錯誤、UI 或純 liveness，亦不探測外部位址。"""
    settings = Settings(mcp_enabled=enabled, public_base_url=base)
    service, extractor = make_service(settings=settings)
    app = create_app(settings=settings, extraction_service=service)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://localhost:8000"
    ) as client:
        assert (await client.get("/healthz")).json() == {"status": "ok"}
        assert (await client.get("/")).status_code == 200
        assert (await client.get("/app.js")).status_code == 200
        assert (await client.get("/placeholder.svg")).status_code == 200
        assert extractor.calls == 0
        response = await client.post("/api/extractions", json={"url": X_URL})
        assert response.status_code == 200
        public = response.json()
        assert set(public) == {
            "platform",
            "post_url",
            "author",
            "description",
            "unavailable_media_count",
            "media",
        }
        item = public["media"][0]
        assert item["preview_url"].startswith("/api/media/")
        assert item["preview_url"].endswith("/preview")
        assert item["download_url"].startswith("/api/media/")
        assert item["download_url"].endswith("/download")
        assert base not in response.text
        rejected = await client.post("/api/extractions", json={"url": "https://localhost/"})
        assert rejected.status_code == 400
        assert rejected.json()["code"] == "unsupported_url"
    assert extractor.calls == 1


async def test_disabled_mcp_does_not_invoke_factory_or_hide_ui() -> None:
    """預設部署不建立 MCP，且 UI／health／REST 照常工作。"""

    def forbidden(_coordinator: ExtractionCoordinator, _settings: Settings) -> "McpRuntime":
        """若 disabled app 呼叫 MCP factory，立即使測試失敗。"""
        raise AssertionError("disabled factory must not be called")

    service, _ = make_service()
    app = create_app(settings=Settings(), extraction_service=service, mcp_factory=forbidden)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://localhost:8000"
    ) as client:
        assert (await client.post("/mcp")).status_code == 404
        assert (await client.get("/healthz")).json() == {"status": "ok"}
        assert (await client.get("/")).status_code == 200
        assert (await client.get("/app.js")).status_code == 200
        assert (await client.post("/api/extractions", json={"url": X_URL})).status_code == 200


async def test_enabled_mcp_has_exact_endpoint_and_keeps_other_routes() -> None:
    """正式 /mcp 無 slash redirect，錯誤 double-prefix 不匹配 SDK route。"""
    events: list[str] = []
    settings = Settings(mcp_enabled=True)
    service, _ = make_service(settings=settings)
    app = create_app(
        settings=settings,
        extraction_service=service,
        extraction_proxy=cast(ConnectProxy, FakeProxy(events)),
    )
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://localhost:8000",
            follow_redirects=False,
        ) as client:
            response = await client.post(
                "/mcp",
                headers={"Accept": "application/json, text/event-stream"},
                json={
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {
                        "protocolVersion": "2025-11-25",
                        "capabilities": {},
                        "clientInfo": {"name": "test", "version": "1"},
                    },
                },
            )
            assert response.status_code == 200, response.text
            assert '"serverInfo"' in response.text
            assert '"name":"SNS Media List"' in response.text
            assert "mcp-session-id" in response.headers
            assert response.headers["cache-control"] == "no-store"
            assert (await client.post("/mcp/mcp", json={})).status_code == 404
            assert (await client.get("/")).status_code == 200
            assert (await client.get("/healthz")).json() == {"status": "ok"}
    assert events[-3:] == ["proxy_close", "proxy_wait_closed", "proxy_close_clients"]


@pytest.mark.parametrize("failure", [None, "proxy", "manager_enter", "manager_exit", "cancel"])
async def test_parent_lifespan_owns_cleanup_even_on_failure(failure: str | None) -> None:
    """失敗或取消仍依 manager→proxy 順序清理，且 manager 不被重複使用。"""
    from sns_media_list.mcp.server import McpRuntime

    events: list[str] = []
    runtimes: list[McpRuntime] = []

    def factory(_coordinator: ExtractionCoordinator, _settings: Settings) -> McpRuntime:
        """每次 app construction 建立新 manager 替身。"""

        @asynccontextmanager
        async def run() -> AsyncIterator[None]:
            """模擬 manager context entry／exit 與明確失敗。"""
            events.append("manager_start")
            if failure == "manager_enter":
                raise RuntimeError("synthetic manager entry failure")
            try:
                yield
            finally:
                events.append("manager_stop")
                if failure == "manager_exit":
                    raise RuntimeError("synthetic manager exit failure")

        runtime = McpRuntime(http_app=Starlette(), run=run)
        runtimes.append(runtime)
        return runtime

    async def lifecycle() -> None:
        """進入 parent lifespan 並依測試條件取消 body。"""
        service, _ = make_service()
        app = create_app(
            settings=Settings(mcp_enabled=True),
            extraction_service=service,
            extraction_proxy=cast(ConnectProxy, FakeProxy(events, fail=failure == "proxy")),
            mcp_factory=factory,
        )
        async with app.router.lifespan_context(app):
            events.append("body")
            if failure == "cancel":
                raise asyncio.CancelledError()

    if failure == "cancel":
        with pytest.raises(asyncio.CancelledError):
            await lifecycle()
    elif failure:
        with pytest.raises(RuntimeError):
            await lifecycle()
    else:
        await lifecycle()
        await lifecycle()
        assert runtimes[0] is not runtimes[1]
    if failure == "proxy":
        assert "manager_start" not in events
    else:
        assert events[-3:] == ["proxy_close", "proxy_wait_closed", "proxy_close_clients"]
        if failure != "manager_enter":
            assert events.index("manager_stop") < events.index("proxy_close")


@pytest.mark.parametrize(
    ("headers", "body", "status"),
    [
        ({"Content-Type": "application/json"}, b"x" * 65537, 413),
        ({"Content-Type": "text/plain"}, b"SENSITIVE", 415),
        ({"Content-Type": "application/json", "Content-Encoding": "gzip"}, b"SENSITIVE", 415),
        ({"Content-Type": "application/json"}, b"SENSITIVE", 400),
        ({"Content-Type": "application/json"}, b'{"jsonrpc":"bad","method":"SENSITIVE"}', 400),
    ],
)
async def test_parent_mcp_boundary_rejects_before_sdk_start(
    headers: dict[str, str],
    body: bytes,
    status: int,
) -> None:
    """未啟動 lifespan 也可在 SDK parsing 前拒絕超限／無效 representation。"""
    service, extractor = make_service()
    app = create_app(settings=Settings(mcp_enabled=True), extraction_service=service)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://localhost:8000"
    ) as client:
        response = await client.post("/mcp", headers=headers, content=body)
    assert response.status_code == status
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["referrer-policy"] == "no-referrer"
    assert "SENSITIVE" not in response.text
    assert extractor.calls == 0


def make_tool_client(mode: str = "2026-07-28", error: Exception | None = None) -> Client:
    """以正式 server factory 建立 SDK client，擷取端可注入合成例外。"""
    from sns_media_list.mcp.server import create_mcp_server

    service, _ = make_service(extractor=FakeExtractor(error=error))
    limiter = RequestLimiter(max_extractions=1, max_downloads=1)
    server = create_mcp_server(
        ExtractionCoordinator(service, limiter=limiter), settings=Settings(mcp_enabled=True)
    )
    return Client(server, mode=mode, cache=None)


@pytest.mark.parametrize("mode", ["legacy", "2026-07-28"])
async def test_tool_list_keeps_the_published_contract(mode: str) -> None:
    """只列一個工具，名稱與輸入／輸出 schema 和既有固定樣本完全相同。"""
    contract = json.loads(
        (PROJECT_ROOT / "tests/fixtures/mcp/extract-media-contract.json").read_text("utf-8")
    )
    async with make_tool_client(mode) as client:
        (tool,) = (await client.list_tools()).tools
    assert {
        "name": tool.name,
        "input_schema": tool.input_schema,
        "output_schema": tool.output_schema,
    } == contract


async def test_tool_description_states_scope_and_link_conditions() -> None:
    """描述交代支援目標、單一網址、清單上限、短效連結與相對路徑條件，不承諾固定期限。"""
    async with make_tool_client() as client:
        (tool,) = (await client.list_tools()).tools
    description = tool.description or ""
    for text in (
        "一個網址",
        "Instagram 貼文",
        "Reel",
        "單則 Story",
        "帳號當下 Story 清單",
        "X 單篇狀態",
        "最多 20 則",
        "依管理者設定可能更低",
        "不回傳部分結果",
        "短效",
        "重新擷取",
        "可信的服務入口",
    ):
        assert text in description, text
    assert re.search(r"\d+\s*(?:秒|分鐘|小時)", description) is None


ERROR_GUIDANCE = {
    "invalid_url": ("HTTPS",),
    "unsupported_url": ("Reel", "單則 Story", "帳號當下 Story 清單", "X 單篇狀態"),
    "post_unavailable": ("確認網址",),
    "story_auth_required": ("聯絡服務管理者",),
    "story_unavailable": ("確認",),
    "platform_authentication_failed": ("服務管理者", "核對平台登入設定", "不接受 Cookie"),
    "local_rate_limited": ("分析請求額度或同時處理數已達上限", "稍候"),
    "upstream_rate_limited": ("來源平台", "過幾分鐘再重試"),
    "extraction_timeout": ("稍後再試",),
    "extraction_failed": ("確認網址", "稍後再試"),
    "no_media": ("請改用",),
    "extraction_limit_exceeded": ("最高 20 項", "Story 清單", "單則連結", "單篇", "服務管理者"),
    "capacity_exceeded": ("連結到期釋放",),
    "unsafe_destination": ("聯絡服務管理者",),
}


@pytest.mark.parametrize("code", ERROR_GUIDANCE)
async def test_error_messages_give_a_next_step_within_the_same_contract(code: str) -> None:
    """每個公開碼都有對應下一步；錯誤仍只有文字 JSON 的 code、message，沒有成功結果。"""
    error = AppError(code, "SENSITIVE", failure_stage="extractor_io")
    async with make_tool_client(error=error) as client:
        result = await client.call_tool("extract_media", {"url": X_URL})
    assert result.is_error is True
    assert result.structured_content is None
    (content,) = result.content
    payload = json.loads(content.text)
    assert set(payload) == {"code", "message"}
    assert payload["code"] == code
    for text in ERROR_GUIDANCE[code]:
        assert text in payload["message"], text
    assert "SENSITIVE" not in result.model_dump_json()


@pytest.mark.parametrize(
    ("arguments", "error", "code"),
    [
        ({"url": ""}, None, "invalid_request"),
        ({"url": X_URL}, RuntimeError("SENSITIVE"), "extraction_failed"),
        ({"url": X_URL}, AppError("SENSITIVE_CODE", "SENSITIVE"), "extraction_failed"),
    ],
    ids=["invalid-input", "unknown-exception", "unknown-code"],
)
async def test_unmapped_failures_keep_code_and_fields(
    arguments: dict[str, object], error: Exception | None, code: str
) -> None:
    """無效輸入、未知例外與未知公開碼維持原分類、isError 與欄位集合。"""
    async with make_tool_client(error=error) as client:
        result = await client.call_tool("extract_media", arguments)
    payload = json.loads(result.content[0].text)
    assert result.is_error is True and result.structured_content is None
    assert set(payload) == {"code", "message"} and payload["code"] == code
    assert "SENSITIVE" not in result.model_dump_json()


def test_shared_guidance_matches_web_messages() -> None:
    """限流、認證、容量與超量的關鍵用語和網頁固定指引一致，避免兩個入口給不同建議。"""
    from sns_media_list.mcp.tools import _PUBLIC_MESSAGES

    script = (PROJECT_ROOT / "src/sns_media_list/static/app.js").read_text(encoding="utf-8")
    for code, phrase in {
        "local_rate_limited": "分析請求額度或同時處理數已達上限",
        "upstream_rate_limited": "過幾分鐘再重試",
        "platform_authentication_failed": "核對平台登入設定",
        "capacity_exceeded": "連結到期釋放",
        "extraction_limit_exceeded": "單則連結",
    }.items():
        assert phrase in _PUBLIC_MESSAGES[code] and phrase in script, code
