"""以真實圖片錯誤驗證回退只替換媒體、不移除卡片控制。"""

import pytest
from playwright.sync_api import Page, Route, expect

from tests.browser import test_media_viewer as viewer_workflow
from tests.browser import test_playwright_workflow as workflow

engine_page = viewer_workflow.engine_page
page = workflow.page
base_url = workflow.base_url
download_request_methods = workflow.download_request_methods


@pytest.mark.parametrize("engine_page", ["chromium", "firefox"], indirect=True)
@pytest.mark.parametrize("kind", ["image", "video"])
def test_failed_preview_preserves_selected_focused_control_and_advances_queue(
    engine_page: Page, base_url: str, kind: str
) -> None:
    """兩次HTTP失敗只移除img，已勾選控制、焦點與metadata節點均保持。"""
    page = engine_page
    payload = {
        **workflow.SUCCESS_PAYLOAD,
        "media": [
            {
                **workflow.SUCCESS_PAYLOAD["media"][0],
                "media_type": kind,
                "preview_url": f"/api/media/preview-{index}/preview",
            }
            for index in range(2)
        ],
    }
    pending: list[Route] = []
    attempts: list[str] = []

    def extraction(route: Route) -> None:
        """只提供合成結果，不連線來源平台。"""
        route.fulfill(json=payload)

    def preview(route: Route) -> None:
        """第一項由測試釋放真實失敗回應，第二項實際解碼圖片。"""
        attempts.append(route.request.url)
        if "/preview-0/" in route.request.url:
            if not pending:
                pending.append(route)
            else:
                route.fulfill(status=502, body="synthetic failure")
        else:
            route.fulfill(content_type="image/png", body=workflow.PREVIEW_BYTES)

    page.route("**/api/extractions", extraction)
    page.route("**/api/media/*/preview", preview)
    page.goto(base_url)
    page.locator("#post-url").fill("https://x.com/creator/status/1")
    with page.expect_request("**/api/media/preview-0/preview"):
        page.locator("#analyze-button").click()
    first = page.locator(".media-card").first
    checkbox = first.get_by_role("checkbox", name="選取項目 01 第 1 組", exact=True)
    checkbox.check()
    checkbox.focus()
    checkbox.evaluate(
        "/** 保存節點身分以捕捉重建或刪除，不替換任何焦點API。 */ "
        "el => { window.originalSelection = el; }"
    )
    with page.expect_request("**/api/media/preview-0/preview"):
        pending[0].fulfill(status=502, body="synthetic failure")
    expect(first.locator(".fallback-tile")).to_be_visible()
    expect(first.locator(".media-visual img")).to_have_count(0)
    expect(checkbox).to_be_checked()
    expect(checkbox).to_be_focused()
    assert checkbox.evaluate(
        "/** 回退不得重建原生控制或丟掉原節點狀態。 */ el => el === window.originalSelection"
    )
    expect(first.locator(".media-metadata")).to_have_count(1)
    expect(first.locator(".media-filename")).to_have_text("x-1-1.jpg")
    assert first.inner_text().count("x-1-1.jpg") == 1
    tile = first.locator(".fallback-tile").bounding_box()
    metadata = first.locator(".media-metadata").bounding_box()
    assert tile and metadata and metadata["y"] >= tile["y"] + tile["height"] - 1
    expect(page.locator(".selection-summary")).to_have_text("1 / 2 已選取")
    checkbox.press("Space")
    expect(page.locator(".selection-summary")).to_have_text("0 / 2 已選取")
    expect(first.locator(".download-action")).to_be_enabled()
    expect(first.locator(".copy-filename")).to_be_enabled()
    expect(first.locator(".media-view")).to_be_enabled()
    page.wait_for_function(
        "/** 驗證queue確實繼續下一張且可解碼，不mock load事件。 */ () => "
        "document.querySelectorAll('.media-card')[1].querySelector('img')?.naturalWidth > 0"
    )
    assert len([url for url in attempts if "/preview-0/" in url]) == 2
    assert len([url for url in attempts if "/preview-1/" in url]) == 1


@pytest.mark.parametrize("engine_page", ["chromium", "firefox"], indirect=True)
def test_late_error_after_loaded_preview_preserves_controls(
    engine_page: Page, base_url: str
) -> None:
    """已成功圖片後續真正HTTP失敗的非active路徑也不刪除控制。"""
    page = engine_page
    calls: list[str] = []

    def extraction(route: Route) -> None:
        """為成功後錯誤路徑提供單張合成預覽。"""
        media = {
            **workflow.SUCCESS_PAYLOAD["media"][0],
            "preview_url": "/api/media/late/preview",
        }
        route.fulfill(json={**workflow.SUCCESS_PAYLOAD, "media": [media]})

    def preview(route: Route) -> None:
        """首次成功，變更同一圖片src之後回傳HTTP失敗。"""
        calls.append(route.request.url)
        if len(calls) == 1:
            route.fulfill(content_type="image/png", body=workflow.PREVIEW_BYTES)
        else:
            route.fulfill(status=502, body="synthetic failure")

    page.route("**/api/extractions", extraction)
    page.route("**/api/media/late/preview*", preview)
    page.goto(base_url)
    page.locator("#post-url").fill("https://x.com/creator/status/1")
    page.locator("#analyze-button").click()
    page.wait_for_function(
        "/** 等待圖片真正成功解碼。 */ () => "
        "document.querySelector('.media-visual img')?.naturalWidth > 0"
    )
    page.locator(".media-selection").check()
    page.locator(".media-visual img").evaluate(
        "/** 只變更來源觸發真實error，不直接dispatch合成事件。 */ el => { el.src += '?late=1'; }"
    )
    expect(page.locator(".fallback-tile")).to_be_visible()
    expect(page.locator(".media-selection")).to_be_checked()
    expect(page.locator(".media-metadata")).to_have_count(1)
    assert len(calls) == 2


def state_payload() -> dict[str, object]:
    """四項：本機佔位、無預覽、可成功預覽、兩次都失敗的預覽。"""
    previews = ["/placeholder.svg", None, "/api/media/ok/preview", "/api/media/bad/preview"]
    return {
        **workflow.SUCCESS_PAYLOAD,
        "unavailable_media_count": 0,
        "media": [
            {
                **workflow.SUCCESS_PAYLOAD["media"][0],
                "filename": f"x-1-{index + 1}.jpg",
                "preview_url": preview,
                "download_url": f"/api/media/item-{index}/download",
            }
            for index, preview in enumerate(previews)
        ],
    }


def card_states(page: Page) -> list[str | None]:
    """讀取每張卡片縮圖區的預覽狀態。"""
    return page.locator(".media-visual").evaluate_all(
        "/** 依來源順序讀取預覽狀態。 */ els => els.map(el => el.dataset.previewState)"
    )


@pytest.mark.parametrize("motion", ["no-preference", "reduce"])
def test_preview_states_follow_queue_retry_and_failure(
    page: Page, base_url: str, motion: str
) -> None:
    """排隊與重試期間顯示骨架；佔位與無預覽標示沒有縮圖；用盡重試才標示失敗，不額外送請求。"""
    page.emulate_media(reduced_motion=motion)
    held: list[Route] = []
    attempts: list[str] = []
    other: list[str] = []

    def preview(route: Route) -> None:
        """成功項目先暫留，失敗項目每次都回 502。"""
        attempts.append(route.request.url.split("/api/media/")[1].split("/")[0])
        if "/ok/" in route.request.url:
            held.append(route)
        else:
            route.fulfill(status=502, body="synthetic failure")

    page.route("**/api/extractions", lambda route: route.fulfill(json=state_payload()))
    page.route("**/api/media/*/preview", preview)
    page.route("**/api/media/*/download", lambda route: other.append(route.request.method))
    page.route("**/api/media/*/view", lambda route: other.append(route.request.method))
    page.goto(base_url)
    page.fill("#post-url", "https://x.com/creator/status/1")
    page.click("#analyze-button")
    expect(page.locator(".media-card")).to_have_count(4)
    page.wait_for_function("() => document.querySelectorAll('.media-visual')[2]")
    assert card_states(page) == ["none", "none", "queued", "queued"]
    cards = page.locator(".media-card")
    expect(cards.nth(0).locator(".media-visual")).to_contain_text("沒有縮圖")
    expect(cards.nth(1).locator(".fallback-tile")).to_contain_text("沒有縮圖")
    skeleton = cards.nth(3).locator(".media-visual")
    animation = skeleton.evaluate(
        "/** 減少動態時骨架改為靜態。 */ el => getComputedStyle(el, '::before').animationName"
    )
    assert (animation == "none") == (motion == "reduce")
    held[0].fulfill(content_type="image/png", body=workflow.PREVIEW_BYTES)
    expect(cards.nth(2).locator(".media-visual")).to_have_attribute("data-preview-state", "loaded")
    page.wait_for_function(
        "/** 等待第二次失敗後才標示預覽失敗。 */ () => "
        "document.querySelectorAll('.media-visual')[3].dataset.previewState === 'failed'"
    )
    expect(cards.nth(3).locator(".fallback-tile")).to_contain_text("預覽載入失敗")
    assert attempts.count("bad") == 2
    assert attempts.count("ok") == 1
    for index in [0, 1, 3]:
        expect(cards.nth(index).locator(".media-view")).to_be_enabled()
        expect(cards.nth(index).locator(".download-action")).to_be_enabled()
    expect(page.locator(".media-state")).to_have_count(0)
    assert other == []


@pytest.mark.parametrize("source", ["card", "viewer"])
def test_confirmed_expiry_marks_only_that_item(page: Page, base_url: str, source: str) -> None:
    """下載或檢視明確回報過期時，只標示該項並提供群組復原，不探測其他項目。"""
    requests: list[str] = []

    def expired(route: Route) -> None:
        """記錄請求並一律回報參照過期。"""
        requests.append(f"{route.request.method}:{route.request.url.split('/api/media/')[1]}")
        route.fulfill(status=410, json={"code": "token_expired"})

    page.route("**/api/extractions", lambda route: route.fulfill(json=state_payload()))
    page.route(
        "**/api/media/*/preview",
        lambda route: route.fulfill(content_type="image/png", body=workflow.PREVIEW_BYTES),
    )
    page.route("**/api/media/*/download", expired)
    page.route("**/api/media/*/view", expired)
    page.goto(base_url)
    page.fill("#post-url", "https://x.com/creator/status/1")
    page.click("#analyze-button")
    cards = page.locator(".media-card")
    if source == "card":
        cards.nth(1).get_by_role("button", name="下載項目 02，第 1 組", exact=True).click()
        recovery = page.get_by_role("button", name="重新分析此項，第 1 組", exact=True)
    else:
        cards.nth(1).get_by_role("button", name="檢視項目 02，第 1 組", exact=True).click()
        expect(page.locator("#viewer-recovery")).to_be_visible()
        page.click("#viewer-close")
        recovery = page.get_by_role("button", name="重新分析此項，第 1 組", exact=True)
    expect(cards.nth(1).locator(".media-state")).to_have_text("下載參照已過期，請重新分析此組。")
    expect(page.locator(".media-state")).to_have_count(1)
    expect(recovery).to_be_visible()
    assert requests == ["HEAD:item-1/" + ("download" if source == "card" else "view")]
