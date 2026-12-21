"""驗證單筆、批次及重新分析共用同一份擷取錯誤指引，且不原樣呈現回應或例外內容。"""

import json
from collections.abc import Callable

import pytest
from playwright.sync_api import Locator, Page, Route, expect

from tests.browser import test_playwright_workflow as workflow

base_url = workflow.base_url
download_request_methods = workflow.download_request_methods
page = workflow.page

SOURCE = "https://x.com/creator/status/1"
RAW = "RAW_SENTINEL sessionid=PRIVATE https://cdn.example/private.jpg"
GENERIC = "目前無法分析此內容。請確認網址可正常開啟，稍後再重試。"

GUIDANCE = {
    "local_rate_limited": (
        429,
        "本服務目前同時處理的分析已達上限，請等候進行中的分析完成後再重試。",
    ),
    "upstream_rate_limited": (
        429,
        "來源平台暫時限制存取，請過幾分鐘再重試；連續重試可能延長限制。",
    ),
    "platform_authentication_failed": (
        503,
        "平台驗證工作階段無法使用，請服務管理者核對平台登入設定；本頁不需要也不接受 Cookie。",
    ),
    "story_auth_required": (
        403,
        "此 Instagram Story 需要登入驗證，服務目前未設定 Instagram 工作階段。請聯絡服務管理者。",
    ),
    "story_unavailable": (
        404,
        "目前無可取得的 Instagram Story，可能沒有可見內容、已過期、刪除或無權限存取。",
    ),
    "extraction_limit_exceeded": (
        422,
        "此內容的媒體數量超過服務上限（最高 20 項，依管理者設定可能更低），"
        "不會截取部分結果。Story 請改貼單則連結。",
    ),
    "capacity_exceeded": (503, "暫存結果容量已滿，請等先前分析的連結到期釋放後再重新分析。"),
    "extraction_timeout": (504, "平台回應時間過長，請稍後再試。"),
    "extraction_failed": (502, GENERIC),
    "made_up_code": (500, GENERIC),
}


def fail_with(code: str) -> Callable[[Route], None]:
    """建立以指定錯誤碼與敏感原文回應的分析路由處理器。"""
    status, _text = GUIDANCE[code]

    def handler(route: Route) -> None:
        """回傳含假敏感訊息的錯誤 body 與標頭。"""
        route.fulfill(
            status=status,
            content_type="application/json",
            headers={"X-SNS-Error-Code": code},
            body=json.dumps({"code": code, "message": RAW, "request_id": "test"}),
        )

    return handler


def assert_no_raw(page: Page) -> None:
    """頁面任何位置都不得出現回應原文或瀏覽器例外訊息。"""
    expect(page.locator("body")).not_to_contain_text("RAW_SENTINEL")
    expect(page.locator("body")).not_to_contain_text("Failed to fetch")
    expect(page.locator("body")).not_to_contain_text("NetworkError")


@pytest.mark.parametrize("code", list(GUIDANCE))
def test_single_analysis_uses_fixed_guidance(page: Page, base_url: str, code: str) -> None:
    """單筆分析依錯誤碼顯示固定指引，分析按鈕仍可手動重試。"""
    page.route("**/api/extractions", fail_with(code))
    page.goto(base_url)
    page.fill("#post-url", SOURCE)
    page.click("#analyze-button")
    expect(page.locator("#status")).to_have_text(GUIDANCE[code][1])
    expect(page.locator("#analyze-button")).to_be_enabled()
    assert_no_raw(page)


@pytest.mark.parametrize("code", list(GUIDANCE))
def test_batch_row_uses_same_guidance_and_keeps_retry(page: Page, base_url: str, code: str) -> None:
    """批次失敗列使用同一份指引，並保留該列的手動重試。"""
    page.route("**/api/extractions", fail_with(code))
    page.goto(base_url)
    page.get_by_role("button", name="批次分析", exact=True).click()
    page.fill("#batch-post-urls", SOURCE)
    page.click("#analyze-batch-button")
    row: Locator = page.locator(".queue-item").first
    expect(row.locator(".queue-item-error")).to_have_text(GUIDANCE[code][1])
    expect(page.get_by_role("button", name="重試佇列第 1 項", exact=True)).to_be_enabled()
    assert_no_raw(page)


@pytest.mark.parametrize(
    "code", ["local_rate_limited", "platform_authentication_failed", "made_up_code"]
)
def test_reanalysis_failure_uses_same_guidance(page: Page, base_url: str, code: str) -> None:
    """重新分析失敗沿用同一份指引，保留原結果與重新分析入口。"""
    page.route(
        "**/api/extractions",
        lambda route: route.fulfill(
            content_type="application/json",
            headers={"X-SNS-Media-TTL-Seconds": "0"},
            body=json.dumps(workflow.SUCCESS_PAYLOAD),
        ),
        times=1,
    )
    page.goto(base_url)
    page.fill("#post-url", SOURCE)
    page.click("#analyze-button")
    group = page.locator(".result-group")
    reanalyze = group.get_by_role("button", name="重新分析此項，第 1 組", exact=True)
    expect(reanalyze).to_be_visible()
    page.route("**/api/extractions", fail_with(code))
    reanalyze.click()
    expect(group.locator(".group-error")).to_have_text(GUIDANCE[code][1])
    expect(page.locator("#status")).to_have_text(GUIDANCE[code][1])
    expect(reanalyze).to_be_enabled()
    expect(group.locator(".media-card")).to_have_count(1)
    assert_no_raw(page)


@pytest.mark.parametrize("flow", ["single", "batch"])
def test_network_failure_never_shows_browser_exception(
    page: Page, base_url: str, flow: str
) -> None:
    """連線失敗沒有錯誤碼時使用通用建議，不顯示瀏覽器例外文字。"""
    page.route("**/api/extractions", lambda route: route.abort("failed"))
    page.goto(base_url)
    if flow == "single":
        page.fill("#post-url", SOURCE)
        page.click("#analyze-button")
        expect(page.locator("#status")).to_have_text(GENERIC)
    else:
        page.get_by_role("button", name="批次分析", exact=True).click()
        page.fill("#batch-post-urls", SOURCE)
        page.click("#analyze-batch-button")
        expect(page.locator(".queue-item-error")).to_have_text(GENERIC)
    assert_no_raw(page)
