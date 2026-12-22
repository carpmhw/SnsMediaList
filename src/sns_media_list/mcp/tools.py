"""單一 MCP 媒體擷取操作與固定公開錯誤 adapter。"""

import asyncio
import json
from time import perf_counter
from uuid import uuid4

from mcp.types import CallToolResult, TextContent
from pydantic import ValidationError

from ..errors import AppError
from ..logging_config import log_mcp_event
from ..services.extraction_coordinator import ExtractionCoordinator
from ..url_validation import platform_for_url
from .models import McpExtractionInput, to_mcp_result

# 每個公開碼固定對應一則訊息與下一步，用語與網頁指引一致；Client 應依 code 判讀，不比對文案。
_PUBLIC_MESSAGES = {
    "invalid_request": "擷取參數無效；請提供一個長度 1–2048 的 URL 字串。",
    "invalid_url": "網址無效；請提供完整的 HTTPS 網址。",
    "unsupported_url": (
        "不支援此網址；請改用 Instagram 貼文、Reel、單則 Story、帳號當下 Story 清單"
        "或 X 單篇狀態的 HTTPS 網址。帳號首頁、Stories tray 與 Highlights 不支援。"
    ),
    "post_unavailable": "貼文不存在、已刪除或目前無法讀取；請確認網址可正常開啟。",
    "story_auth_required": ("此 Story 需要 Instagram 登入驗證，服務目前未設定；請聯絡服務管理者。"),
    "story_unavailable": (
        "目前無可取得的 Story，可能沒有可見內容、已過期、刪除或無權限；請確認內容仍存在。"
    ),
    "platform_authentication_failed": (
        "平台驗證工作階段無法使用；請服務管理者核對平台登入設定，本工具不需要也不接受 Cookie。"
    ),
    "local_rate_limited": "本服務的分析請求額度或同時處理數已達上限；請稍候再試。",
    "upstream_rate_limited": ("來源平台暫時限制存取；請過幾分鐘再重試，連續重試可能延長限制。"),
    "extraction_timeout": "平台回應時間過長；請稍後再試。",
    "extraction_failed": "目前無法完成擷取；請確認網址可正常開啟，稍後再試。",
    "no_media": "沒有可下載的支援媒體；請改用含圖片或影片的網址。",
    "extraction_limit_exceeded": (
        "媒體數量超過服務上限（最高 20 項，依管理者設定可能更低），不會回傳部分結果。"
        "若為帳號 Story 清單，請改用單則連結；若為單篇內容，請聯絡服務管理者確認上限。"
    ),
    "capacity_exceeded": "暫存結果容量已滿；請等先前擷取的連結到期釋放後再試。",
    "unsafe_destination": "來源連線未通過安全檢查；請聯絡服務管理者。",
}


def error_result(code: str) -> CallToolResult:
    """僅序列化白名單 code 與固定 message，不使用 exception 文字。"""
    safe_code = code if code in _PUBLIC_MESSAGES else "extraction_failed"
    return CallToolResult(
        is_error=True,
        content=[
            TextContent(
                type="text",
                text=json.dumps(
                    {"code": safe_code, "message": _PUBLIC_MESSAGES[safe_code]}, ensure_ascii=False
                ),
            )
        ],
    )


async def execute_tool(
    coordinator: ExtractionCoordinator,
    arguments: object,
    *,
    request_id: str | None = None,
    public_base_url: str | None = None,
) -> CallToolResult:
    """以共享 budget 擷取並投影明確 origin，維持安全結果與唯一 terminal。"""
    request_id = request_id or uuid4().hex
    started = perf_counter()
    platform: str | None = None
    log_mcp_event(
        "mcp_extraction_started",
        request_id=request_id,
        platform=platform,
        outcome="started",
        duration_ms=0.0,
    )
    outcome, reason = "failed", "extraction_failed"
    item_count: int | None = None
    try:
        try:
            payload = McpExtractionInput.model_validate(arguments)
        except ValidationError:
            reason = "invalid_request"
            return error_result(reason)
        platform = platform_for_url(payload.url)
        result = to_mcp_result(
            await coordinator.execute(payload.url, "mcp"), public_base_url=public_base_url
        )
        public = result.model_dump(mode="json")
        response = CallToolResult(
            content=[TextContent(type="text", text=json.dumps(public, ensure_ascii=False))],
            structured_content=public,
        )
        item_count = len(result.media)
        platform = result.platform
        outcome = "success"
        return response
    except asyncio.CancelledError:
        outcome, reason = "aborted", "cancelled"
        raise
    except AppError as error:
        reason = error.code if error.code in _PUBLIC_MESSAGES else "extraction_failed"
        return error_result(reason)
    except Exception:
        return error_result("extraction_failed")
    finally:
        event = {
            "success": "mcp_extraction_complete",
            "failed": "mcp_extraction_failed",
            "aborted": "mcp_extraction_aborted",
        }[outcome]
        log_mcp_event(
            event,
            request_id=request_id,
            platform=platform,
            outcome=outcome,
            duration_ms=(perf_counter() - started) * 1000,
            item_count=item_count,
            reason_code=reason,
        )
