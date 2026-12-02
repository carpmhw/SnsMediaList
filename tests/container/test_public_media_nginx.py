"""以真實 Nginx 驗證公開媒體代理，不依賴 Cloudflare 或社群平台。"""

import asyncio
import shutil
import socket
import subprocess
from collections.abc import AsyncIterator, Iterator
from contextlib import contextmanager
from pathlib import Path
from time import monotonic, sleep
from typing import cast
from urllib.parse import urlsplit

import httpx
import pytest
from fastapi import FastAPI, Request
from fastapi.responses import StreamingResponse
from mcp import Client

from sns_media_list.app import create_app
from sns_media_list.config import Settings
from sns_media_list.network.connect_proxy import ConnectProxy
from sns_media_list.network.media_client import MediaClient
from tests.api.test_mcp import FakeProxy
from tests.mcp_helpers import X_URL, FakeExtractor, FakeMediaClient, make_service, running_app

CONFIG = Path(__file__).resolve().parents[2] / "deploy/nginx/sns-media-list-public-media.conf"


@contextmanager
def public_media_nginx(tmp_path: Path, upstream: str) -> Iterator[str]:
    """只替換兩端的 loopback port，避免測試更動部署或佔用固定 port。"""
    nginx = shutil.which("nginx")
    if nginx is None:
        pytest.skip("需要本機 Nginx 執行媒體代理測試")
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        proxy_port = listener.getsockname()[1]
    assert CONFIG.is_file(), "缺少公開媒體 Nginx 設定"
    server = CONFIG.read_text().replace("127.0.0.1:8081", f"127.0.0.1:{proxy_port}")
    server = server.replace("http://127.0.0.1:8000", upstream)
    config = tmp_path / "nginx.conf"
    config.write_text(
        "daemon off;\nmaster_process off;\npid nginx.pid;\nerror_log stderr info;\n"
        "events {}\nhttp {\n"
        "access_log access.log;\n"
        "client_body_temp_path client_body;\nproxy_temp_path proxy;\n"
        "fastcgi_temp_path fastcgi;\nuwsgi_temp_path uwsgi;\nscgi_temp_path scgi;\n"
        f"{server}\n}}\n"
    )
    with (tmp_path / "stderr.log").open("wb") as stderr:
        process = subprocess.Popen(
            [nginx, "-p", str(tmp_path), "-c", str(config), "-e", "stderr"],
            stderr=stderr,
        )
        try:
            deadline = monotonic() + 5
            while monotonic() < deadline and process.poll() is None:
                with socket.socket() as probe:
                    if probe.connect_ex(("127.0.0.1", proxy_port)) == 0:
                        break
                sleep(0.01)
            else:
                pytest.fail((tmp_path / "stderr.log").read_text())
            yield f"http://127.0.0.1:{proxy_port}"
        finally:
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=5)


async def test_public_media_proxy_limits_routes_and_preserves_stream(tmp_path: Path) -> None:
    """確認只允許規格內的路徑與方法，且第一段 body 可在上游結束前送達。"""
    app = FastAPI()
    seen: list[tuple[str, str, httpx.Headers]] = []
    release = asyncio.Event()
    token_path = "/api/media/synthetic-token_123"
    download = f"{token_path}/download"
    preview = f"{token_path}/preview"

    @app.api_route("/{path:path}", methods=["GET", "HEAD", "POST", "OPTIONS"])
    async def upstream(request: Request) -> StreamingResponse:
        """回報收到的路徑與 headers，並提供可控的串流回應。"""
        seen.append((request.method, request.url.path, httpx.Headers(request.headers)))

        async def body() -> AsyncIterator[bytes]:
            """只阻擋下載 GET，讓測試能區分串流和整檔緩衝。"""
            yield b"first"
            if request.method == "GET" and request.url.path == download:
                await release.wait()
            yield b"second"

        return StreamingResponse(
            body(),
            headers={
                "Cache-Control": "no-store",
                "Referrer-Policy": "no-referrer",
                "Content-Disposition": "attachment" if request.url.path == download else "inline",
                "Set-Cookie": "upstream=synthetic",
            },
        )

    async with running_app(app) as upstream_url:
        with public_media_nginx(tmp_path, upstream_url) as proxy:
            async with httpx.AsyncClient(base_url=proxy, timeout=3) as http:
                headers = dict.fromkeys(
                    (
                        "Cookie",
                        "Authorization",
                        "Proxy-Authorization",
                        "Forwarded",
                        "X-Forwarded-For",
                        "X-Forwarded-Host",
                        "X-Real-IP",
                        "CF-Connecting-IP",
                    ),
                    "synthetic-header",
                )
                async with http.stream("GET", download, headers=headers) as response:
                    assert response.status_code == 200
                    assert response.headers["content-disposition"] == "attachment"
                    assert response.headers["cache-control"] == "no-store"
                    assert response.headers["referrer-policy"] == "no-referrer"
                    assert "set-cookie" not in response.headers
                    chunks = response.aiter_raw()
                    assert await anext(chunks) == b"first"
                    release.set()
                    assert b"".join([chunk async for chunk in chunks]) == b"second"

                assert seen[0][:2] == ("GET", download)
                received = seen[0][2]
                assert "x-forwarded-for" not in received
                assert "synthetic-header" not in received.values()
                for method, path in (
                    ("HEAD", download),
                    ("GET", preview),
                    ("GET", "/placeholder.svg"),
                    ("HEAD", "/placeholder.svg"),
                ):
                    response = await http.request(method, path)
                    assert response.status_code == 200
                    assert seen[-1][:2] == (method, path)

                for method, path in (
                    ("GET", "/"),
                    ("GET", "/mcp"),
                    ("GET", "/healthz"),
                    ("POST", "/api/extractions"),
                    ("GET", "/app.js"),
                    ("GET", f"{token_path}/view"),
                    ("GET", f"{download}/"),
                    ("GET", download.replace("/media/", "/media//")),
                    ("GET", download.replace("synthetic-", "%73ynthetic-")),
                    ("HEAD", preview),
                    ("POST", download),
                    ("OPTIONS", "/placeholder.svg"),
                ):
                    assert (await http.request(method, path)).status_code == 404, (method, path)
                assert len(seen) == 5

    assert not (tmp_path / "access.log").read_text()


def test_public_media_proxy_error_log_omits_token(tmp_path: Path) -> None:
    """上游不可用時，代理錯誤仍不得把 token URI 留在一般日誌。"""
    with socket.socket() as upstream:
        upstream.bind(("127.0.0.1", 0))
        upstream_port = upstream.getsockname()[1]
        with public_media_nginx(tmp_path, f"http://127.0.0.1:{upstream_port}") as proxy:
            response = httpx.get(f"{proxy}/api/media/synthetic-error-token/download")
            assert response.status_code == 502
    assert "synthetic-error-token" not in (tmp_path / "stderr.log").read_text()
    assert not (tmp_path / "access.log").read_text()


@pytest.mark.parametrize("has_poster", [True, False])
async def test_private_mcp_links_work_through_public_media_proxy(
    tmp_path: Path, has_poster: bool
) -> None:
    """從實際私有 MCP 取得公開 URL，驗證代理回到同一 app 的授權與媒體。"""
    now = 0.0

    def clock() -> float:
        """讓同一個 token 可在測試內即時到期，無須等待真實 TTL。"""
        return now

    public_origin = "https://media.example.test"
    settings = Settings(mcp_enabled=True, public_base_url=public_origin)
    extractor = FakeExtractor(media_types=("image" if has_poster else "video",), preview=has_poster)
    service, _ = make_service(settings=settings, extractor=extractor, clock=clock)
    media = FakeMediaClient()
    app = create_app(
        settings=settings,
        extraction_service=service,
        extraction_proxy=cast(ConnectProxy, FakeProxy([])),
        media_client=cast(MediaClient, media),
    )
    async with running_app(app) as private_origin:
        async with Client(f"{private_origin}/mcp", cache=None) as mcp:
            result = await mcp.call_tool("extract_media", {"url": X_URL})
        assert not result.is_error
        item = result.structured_content["media"][0]
        assert item["download_url"].startswith(f"{public_origin}/api/media/")
        assert item["preview_url"].startswith(f"{public_origin}/")
        download_path = urlsplit(item["download_url"]).path
        preview_path = urlsplit(item["preview_url"]).path

        async with httpx.AsyncClient(base_url=private_origin) as private:
            assert (await private.get("/")).status_code == 200
            response = await private.post("/api/extractions", json={"url": X_URL})
            assert response.status_code == 200
            rest_item = response.json()["media"][0]
            assert rest_item["download_url"].startswith("/api/media/")
            assert rest_item["preview_url"].startswith("/")

        # 模擬 Tunnel 已終止 TLS，以 loopback 存取同一 hostname 的 Nginx origin。
        with public_media_nginx(tmp_path, private_origin) as proxy:
            async with httpx.AsyncClient(
                base_url=proxy, headers={"Host": "media.example.test"}
            ) as public:
                assert (await public.head(download_path)).status_code == 204
                preview = await public.get(preview_path)
                assert preview.status_code == 200
                if has_poster:
                    assert preview.content == media.body
                    assert preview.headers["content-disposition"].startswith("inline")
                    assert preview.headers["cache-control"] == "no-store"
                    download = await public.get(download_path)
                    assert download.status_code == 200
                    assert download.content == media.body
                    assert download.headers["content-disposition"].startswith("attachment")
                    assert download.headers["cache-control"] == "no-store"
                    wrong_purpose = preview_path.removesuffix("/preview") + "/download"
                    denied = await public.get(wrong_purpose)
                    assert denied.status_code == 404
                    assert denied.json()["code"] == "token_not_found"
                else:
                    assert preview_path == "/placeholder.svg"
                    assert preview.headers["content-type"].startswith("image/svg+xml")
                    assert b"<svg" in preview.content

                now = settings.token_ttl_seconds + 1
                expired = await public.get(download_path)
                assert expired.status_code == 410
                assert expired.headers["cache-control"] == "no-store"
