"""以前端到獨立正式應用及受控來源驗證完整檢視體驗。"""

from pathlib import Path

import httpx
import pytest
from playwright.sync_api import Download, Page, Route, expect

from tests.browser import test_media_viewer as viewer_workflow
from tests.browser import test_playwright_workflow as workflow
from tests.integration.test_download_server import running_server

page = workflow.page
base_url = workflow.base_url
download_request_methods = workflow.download_request_methods

PICKER_SPY = "window.pickerCalls = 0; window.showDirectoryPicker = async () => {"
PICKER_SPY += " window.pickerCalls += 1; throw new DOMException('no', 'AbortError'); };"
VIEWER_DOWNLOAD = "下載此項（項目 01，第 1 組）"


@pytest.mark.parametrize("kind", ["image", "video"])
def test_viewer_real_app_playback_and_expiration(page: Page, tmp_path: Path, kind: str) -> None:
    """真實 API／token／Range／UI 配合可解碼媒體，失效後明確復原。"""
    with running_server(tmp_path, kind=kind, viewer_assets=True) as origin:
        page.goto(origin)
        page.fill("#post-url", "https://www.instagram.com/p/fixture/")
        page.click("#analyze-button")
        expect(page.locator(".media-card")).to_have_count(1)
        page.locator(".media-selection").check()
        page.locator(".media-view").click()
        if kind == "image":
            page.wait_for_function(
                "document.querySelector('#viewer-content img')?.naturalWidth === 1600"
            )
        else:
            expect(page.locator("#viewer-play")).to_be_enabled()
            assert httpx.get(origin + "/fixture-stats").json()["fetches"] == 0
            page.click("#viewer-play")
            page.wait_for_function(
                "document.querySelector('#viewer-content video')?.currentTime > 0.15"
            )
            page.locator("#viewer-content video").evaluate(
                "node => { node.pause(); node.currentTime = 2; }"
            )
            page.wait_for_function("!document.querySelector('#viewer-content video').seeking")
            assert (
                abs(page.locator("#viewer-content video").evaluate("node => node.currentTime") - 2)
                < 0.1
            )
        page.click("#viewer-close")
        stats = httpx.get(origin + "/fixture-stats").json()
        assert stats["active"] == 0
        assert stats["closes"] == stats["fetches"] >= 1
        if kind == "video":
            assert any(
                isinstance(value, str) and value.startswith("bytes=") for value in stats["ranges"]
            )
        assert httpx.post(origin + "/fixture-expire").status_code == 204
        page.locator(".media-view").click()
        expect(page.locator("#viewer-recovery")).to_be_visible()
        assert httpx.get(origin + "/fixture-stats").json()["fetches"] == stats["fetches"]
        page.click("#viewer-recovery")
        expect(page.locator("#media-viewer")).not_to_be_visible()
        expect(page.locator(".media-selection")).not_to_be_checked()
        page.locator(".media-view").click()
        expect(page.locator("#viewer-message")).not_to_contain_text("參照已不可用")
        page.click("#viewer-close")


def test_viewer_download_real_app_success_double_click_and_expiry(
    page: Page, tmp_path: Path
) -> None:
    """真實預檢與附件：連點只下載一次目前項目，不改勾選或選資料夾；過期時在對話框提供復原。"""
    page.add_init_script(PICKER_SPY)
    downloads: list[Download] = []
    page.on("download", lambda download: downloads.append(download))
    with running_server(tmp_path, kind="image", viewer_assets=True) as origin:
        page.goto(origin)
        page.fill("#post-url", "https://www.instagram.com/p/fixture/")
        page.click("#analyze-button")
        expect(page.locator(".media-card")).to_have_count(1)
        filename = page.locator(".media-filename").inner_text()
        page.locator(".media-view").click()
        dialog = page.get_by_role("dialog", name="原始媒體檢視")
        button = dialog.get_by_role("button", name=VIEWER_DOWNLOAD, exact=True)
        expect(button).to_have_text("下載此項")
        button.dblclick()
        expect(page.locator("#viewer-message")).to_contain_text("已開始下載項目 01")
        page.wait_for_timeout(500)
        assert len(downloads) == 1
        assert downloads[0].suggested_filename == filename
        expect(page.locator("#viewer-message")).not_to_contain_text("已儲存")
        expect(dialog).to_be_visible()
        expect(page.locator("#viewer-selected")).not_to_be_checked()
        expect(page.locator(".selection-summary")).to_have_text("0 / 1 已選取")
        expect(button).to_be_focused()

        assert httpx.post(origin + "/fixture-expire").status_code == 204
        button.click()
        expect(page.locator("#viewer-message")).to_contain_text("下載參照已過期")
        expect(page.locator("#viewer-recovery")).to_be_visible()
        page.wait_for_timeout(300)
        assert len(downloads) == 1
        assert page.evaluate("window.pickerCalls") == 0
        page.click("#viewer-recovery")
        expect(page.locator("#media-viewer")).not_to_be_visible()
        expect(page.locator(".media-card")).to_have_count(1)


@pytest.mark.parametrize("action", ["close", "next"])
def test_pending_viewer_download_is_dropped_after_close_or_page_change(
    page: Page, base_url: str, action: str
) -> None:
    """預檢等待中關閉或換頁，舊項目不得再交給瀏覽器下載，也不更新新項目的訊息。"""
    held: list[Route] = []
    page.route("**/api/media/*/download", lambda route: held.append(route))
    downloads: list[Download] = []
    page.on("download", lambda download: downloads.append(download))
    viewer_workflow.open_results(page, base_url)
    page.locator(".media-view").first.click()
    page.get_by_role("button", name=VIEWER_DOWNLOAD, exact=True).click()
    expect(page.locator("#viewer-message")).to_contain_text("正在啟動下載")
    assert len(held) == 1 and held[0].request.method == "HEAD"
    if action == "close":
        page.click("#viewer-close")
        expect(page.locator("#media-viewer")).to_be_hidden()
    else:
        page.click("#viewer-next")
        expect(page.locator("#viewer-position")).to_have_text("2 / 2")
        expect(
            page.get_by_role("button", name="下載此項（項目 02，第 1 組）", exact=True)
        ).not_to_have_attribute("aria-disabled", "true")
    held[0].fulfill(status=204)
    page.wait_for_timeout(500)
    assert downloads == []
    assert len(held) == 1
    if action == "next":
        expect(page.locator("#viewer-message")).not_to_contain_text("已開始下載")
