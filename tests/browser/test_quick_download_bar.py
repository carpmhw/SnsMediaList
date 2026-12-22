"""以真實瀏覽器驗證目前群組固定下載列的可見性、焦點與下載交接。"""

import json

import pytest
from playwright.sync_api import Locator, Page, Route, expect

from tests.browser import test_folder_downloads as folder
from tests.browser import test_playwright_workflow as workflow

base_url = workflow.base_url
download_request_methods = workflow.download_request_methods
page = workflow.page

FIRST_URL = "https://x.com/creator/status/1"
SECOND_URL = "https://x.com/creator/status/2"


def payload_for(source: str, count: int) -> dict[str, object]:
    """建立指定數量、檔名與 token 皆可辨識來源的合成結果。"""
    key = source.rsplit("/", 1)[-1]
    return {
        **workflow.SUCCESS_PAYLOAD,
        "post_url": source,
        "unavailable_media_count": 0,
        "media": [
            {
                **workflow.SUCCESS_PAYLOAD["media"][0],
                "filename": f"group-{key}-{index + 1}.jpg",
                "download_url": f"/api/media/g{key}-{index}/download",
            }
            for index in range(count)
        ],
    }


def open_groups(page: Page, base_url: str, counts: dict[str, int]) -> list[str]:
    """載入真實頁面並以單筆加批次建立群組，回傳媒體 HTTP 方法紀錄；未列出的來源回傳一項。"""
    requests: list[str] = []

    def extraction(route: Route) -> None:
        """依來源 URL 回傳對應數量的合成媒體，不連外部平台。"""
        source = route.request.post_data_json["url"]
        route.fulfill(
            content_type="application/json",
            body=json.dumps(payload_for(source, counts.get(source, 1))),
        )

    def media(route: Route) -> None:
        """記錄 HEAD／GET 並回傳可辨識內容。"""
        requests.append(route.request.method)
        route.fulfill(
            status=204 if route.request.method == "HEAD" else 200,
            content_type="image/jpeg",
            body=b"" if route.request.method == "HEAD" else b"fixture-bytes",
        )

    page.route("**/api/extractions", extraction)
    page.route("**/api/media/**/download", media)
    page.goto(base_url)
    sources = list(counts)
    page.fill("#post-url", sources[0])
    page.click("#analyze-button")
    expect(page.locator(".result-group")).to_have_count(1)
    if len(sources) > 1:
        page.click("#batch-mode-button")
        page.fill("#batch-post-urls", "\n".join(sources[1:]))
        page.click("#analyze-batch-button")
        expect(page.locator(".result-group")).to_have_count(len(sources))
        expect(page.get_by_role("button", name="開始批次分析", exact=True)).to_be_enabled()
    return requests


def quick_bar(page: Page) -> Locator:
    """以可存取名稱取得唯一固定操作列。"""
    return page.get_by_role("group", name="目前群組快捷操作")


def assert_above_bar(page: Page, target: Locator) -> None:
    """確認目標完整位於視窗內且不被固定列遮住。"""
    box = target.bounding_box()
    bar = quick_bar(page).bounding_box()
    assert box and bar
    assert box["y"] >= 0
    assert box["y"] + box["height"] <= bar["y"] + 0.5


@pytest.mark.parametrize("width", [320, 390])
def test_last_card_selection_keeps_download_reachable(
    page: Page, base_url: str, width: int
) -> None:
    """勾選第 20 張後不捲回頂端即可下載，末張按鈕與焦點可捲至操作列上方。"""
    page.set_viewport_size({"width": width, "height": 780})
    requests = open_groups(page, base_url, {FIRST_URL: 20})
    bar = quick_bar(page)
    expect(bar).to_be_hidden()
    last = page.locator(".media-card").nth(19)
    checkbox = last.get_by_role("checkbox", name="選取項目 20 第 1 組", exact=True)
    checkbox.focus()
    page.keyboard.press("Space")
    expect(checkbox).to_be_checked()
    expect(bar).to_be_visible()
    expect(bar).to_be_in_viewport(ratio=1)
    expect(bar).to_contain_text("第 1 組")
    expect(bar).to_contain_text("已選 1 / 20")
    expect(page.get_by_role("button", name="下載選取項目", exact=True)).not_to_be_in_viewport()
    page.keyboard.press("Tab")
    page.keyboard.press("Tab")
    page.keyboard.press("Tab")
    expect(last.get_by_role("button", name="下載項目 20，第 1 組", exact=True)).to_be_focused()
    assert_above_bar(page, last.locator(".download-action"))
    page.evaluate("/** 捲到頁尾，確認末卡仍能完整出現在操作列上方。 */ () => scrollTo(0, 1e7)")
    assert_above_bar(page, last.locator(".media-actions"))
    scroll = page.evaluate("scrollY")
    download = bar.get_by_role("button", name="下載已選項目，第 1 組", exact=True)
    with page.expect_download():
        download.click()
    expect(bar).to_contain_text("已啟動 1 / 1")
    assert abs(page.evaluate("scrollY") - scroll) <= 48
    expect(last.locator(".media-actions")).to_be_in_viewport(ratio=1)
    assert requests.count("HEAD") == 1
    assert page.evaluate(
        "/** 固定列不得造成水平溢出。 */ () => document.documentElement.scrollWidth <= innerWidth"
    )


@pytest.mark.parametrize("width", [390, 1440])
def test_appearing_bar_never_covers_focused_checkbox(page: Page, base_url: str, width: int) -> None:
    """在視窗底緣勾選使列出現時，焦點所在的勾選框會被捲到列上方。"""
    page.set_viewport_size({"width": width, "height": 900})
    open_groups(page, base_url, {FIRST_URL: 20})
    checkbox = page.locator(".media-selection").nth(8)
    checkbox.evaluate(
        """/** 讓勾選框貼齊視窗底緣並以不捲動方式取得焦點。 */ el => {
          scrollBy(0, el.getBoundingClientRect().bottom - innerHeight + 8);
          el.focus({preventScroll: true});
        }"""
    )
    page.keyboard.press("Space")
    expect(quick_bar(page)).to_be_visible()
    expect(checkbox).to_be_focused()
    page.wait_for_function(
        """/** 等待捲動校正完成。 */ () => {
          const box = document.activeElement.getBoundingClientRect();
          return box.bottom <= document.querySelector('#quick-actions').getBoundingClientRect().top;
        }"""
    )
    assert_above_bar(page, checkbox)


def test_bar_has_no_live_region_and_hides_outside_results(page: Page, base_url: str) -> None:
    """固定列不重複公告，離開結果區或無選取時隱藏。"""
    page.set_viewport_size({"width": 390, "height": 780})
    open_groups(page, base_url, {FIRST_URL: 4})
    bar = quick_bar(page)
    page.get_by_role("button", name="全選", exact=True).click()
    expect(bar).to_be_visible()
    expect(bar.locator("[role='status'], [aria-live]")).to_have_count(0)
    assert bar.get_attribute("aria-live") is None
    page.evaluate("scrollTo(0, 0)")
    expect(bar).to_be_hidden()
    page.locator(".media-card").last.scroll_into_view_if_needed()
    expect(bar).to_be_visible()
    bar.get_by_role("button", name="取消選取，第 1 組", exact=True).click()
    expect(bar).to_be_hidden()
    expect(page.locator(".selection-summary")).to_have_text("0 / 4 已選取")


def test_clearing_last_selection_restores_focus_to_card(page: Page, base_url: str) -> None:
    """從固定列取消最後一項後列隱藏，焦點回到最近操作的有效卡片。"""
    page.set_viewport_size({"width": 390, "height": 780})
    open_groups(page, base_url, {FIRST_URL: 6})
    card = page.locator(".media-card").nth(4)
    checkbox = card.get_by_role("checkbox", name="選取項目 05 第 1 組", exact=True)
    checkbox.check()
    clear = quick_bar(page).get_by_role("button", name="取消選取，第 1 組", exact=True)
    clear.focus()
    page.keyboard.press("Enter")
    expect(quick_bar(page)).to_be_hidden()
    expect(checkbox).not_to_be_checked()
    expect(checkbox).to_be_focused()
    checkbox.check()
    checkbox.uncheck()
    expect(quick_bar(page)).to_be_hidden()
    expect(checkbox).to_be_focused()


def test_viewer_and_replacement_hide_bar(page: Page, base_url: str) -> None:
    """原生 dialog 開啟時停用固定列，關閉後恢復；替換結果後清空並隱藏。"""
    page.set_viewport_size({"width": 390, "height": 780})
    page.route("**/api/media/*/view", lambda route: route.fulfill(status=204))
    open_groups(page, base_url, {FIRST_URL: 3})
    card = page.locator(".media-card").nth(2)
    card.locator(".media-selection").check()
    bar = quick_bar(page)
    expect(bar).to_be_visible()
    view = card.get_by_role("button", name="檢視項目 03，第 1 組", exact=True)
    view.click()
    expect(page.get_by_role("dialog", name="原始媒體檢視")).to_be_visible()
    expect(bar).to_be_hidden()
    page.keyboard.press("Escape")
    expect(view).to_be_focused()
    expect(bar).to_be_visible()
    bar.get_by_role("button", name="取消選取，第 1 組", exact=True).focus()
    page.fill("#post-url", SECOND_URL)
    page.click("#analyze-button")
    expect(page.locator(".media-card").first.locator(".media-filename")).to_have_text(
        "group-2-1.jpg"
    )
    expect(bar).to_be_hidden()


def test_bar_follows_current_group_and_keeps_background_run(page: Page, base_url: str) -> None:
    """第一組下載中切到第二組取消選取，只影響第二組；切回仍可看進度並停止。"""
    page.set_viewport_size({"width": 390, "height": 780})
    folder.install_sink(page, hold="write")
    requests = open_groups(page, base_url, {FIRST_URL: 2, SECOND_URL: 2})
    groups = page.locator(".result-group")
    bar = quick_bar(page)
    groups.nth(0).get_by_role("button", name="全選", exact=True).click()
    groups.nth(0).locator(".media-card").last.scroll_into_view_if_needed()
    bar.get_by_role("button", name="下載已選項目，第 1 組", exact=True).click()
    page.wait_for_function("window.diskEvents.includes('write')")
    expect(bar).to_contain_text("已儲存 0 / 2")
    expect(bar).not_to_contain_text("%")
    expect(bar.get_by_role("button", name="停止第 1 組下載", exact=True)).to_be_visible()

    page.click("#next-result-group")
    expect(page.locator("#result-group-position")).to_have_text("第 2/2 組")
    groups.nth(1).get_by_role("button", name="全選", exact=True).click()
    groups.nth(1).locator(".media-card").last.scroll_into_view_if_needed()
    expect(bar).to_contain_text("第 2 組")
    expect(bar).to_contain_text("已選 2 / 2")
    expect(bar.get_by_role("button", name="停止第 1 組下載", exact=True)).to_have_count(0)
    bar.get_by_role("button", name="取消選取，第 2 組", exact=True).click()
    expect(bar).to_be_hidden()
    expect(groups.nth(1).locator(".selection-summary")).to_have_text("0 / 2 已選取")
    expect(groups.nth(0).locator(".selection-summary")).to_have_text("2 / 2 已選取")

    groups.nth(0).get_by_role("button", name="全選", exact=True).focus()
    expect(page.locator("#result-group-position")).to_have_text("第 1/2 組")
    groups.nth(0).locator(".media-card").last.scroll_into_view_if_needed()
    expect(bar).to_contain_text("第 1 組")
    expect(bar).to_contain_text("已儲存 0 / 2")
    bar.get_by_role("button", name="停止第 1 組下載", exact=True).click()
    page.evaluate("window.releaseDisk()")
    expect(groups.nth(0).locator(".download-summary")).to_contain_text("已停止")
    expect(bar.get_by_role("button", name="停止第 1 組下載", exact=True)).to_have_count(0)
    expect(bar).to_contain_text("已選 2 / 2")
    assert requests == ["HEAD", "GET"]


def test_native_bar_reports_started_count_only(page: Page, base_url: str) -> None:
    """原生下載只回報已啟動數，不顯示停止或已儲存，且每項只交接一次。"""
    page.set_viewport_size({"width": 390, "height": 780})
    requests = open_groups(page, base_url, {FIRST_URL: 2})
    page.get_by_role("button", name="全選", exact=True).click()
    page.locator(".media-card").last.scroll_into_view_if_needed()
    bar = quick_bar(page)
    download = bar.get_by_role("button", name="下載已選項目，第 1 組", exact=True)
    download.click()
    expect(bar).to_contain_text("已啟動 1 / 2")
    expect(download).to_have_attribute("aria-disabled", "true")
    expect(download).to_be_focused()
    expect(bar.get_by_role("button", name="停止第 1 組下載", exact=True)).to_have_count(0)
    expect(bar).not_to_contain_text("已儲存")
    expect(page.locator(".download-summary")).to_contain_text("2 個下載已開始")
    expect(bar).to_contain_text("已選 2 / 2")
    expect(download).not_to_have_attribute("aria-disabled", "true")
    assert requests.count("HEAD") == 2
    summary = page.locator(".download-summary").inner_text()
    expect(page.get_by_text(summary, exact=True)).to_have_count(1)


def test_inserted_retry_group_keeps_bar_on_same_group(page: Page, base_url: str) -> None:
    """重試補回的群組插在前面時，固定列、進度與停止仍指向原本那一組。"""
    page.set_viewport_size({"width": 390, "height": 780})
    folder.install_sink(page, hold="write")
    sources = [FIRST_URL, SECOND_URL, "https://x.com/creator/status/3"]
    failed: set[str] = set()

    def extraction(route: Route) -> None:
        """第二個來源第一次失敗，其餘回傳兩項合成媒體。"""
        source = route.request.post_data_json["url"]
        if source == SECOND_URL and source not in failed:
            failed.add(source)
            route.fulfill(status=504, json={"code": "extraction_timeout"})
        else:
            route.fulfill(json=payload_for(source, 2))

    def media(route: Route) -> None:
        """提供下載預檢與內容。"""
        route.fulfill(
            status=204 if route.request.method == "HEAD" else 200,
            body=b"" if route.request.method == "HEAD" else b"fixture-bytes",
        )

    page.route("**/api/extractions", extraction)
    page.route("**/api/media/**/download", media)
    page.goto(base_url)
    page.click("#batch-mode-button")
    page.fill("#batch-post-urls", "\n".join(sources))
    page.click("#analyze-batch-button")
    expect(page.locator(".result-group")).to_have_count(2)
    expect(page.get_by_role("button", name="重試所有失敗項目", exact=True)).to_be_visible()
    page.click("#next-result-group")
    third = page.locator(".result-group").filter(has_text="group-3-1.jpg")
    third.get_by_role("button", name="全選", exact=True).click()
    third.locator(".media-card").last.scroll_into_view_if_needed()
    bar = quick_bar(page)
    bar.get_by_role("button", name="下載已選項目，第 2 組", exact=True).click()
    page.wait_for_function("window.diskEvents.includes('write')")
    expect(bar).to_contain_text("第 2 組 · 已儲存 0 / 2")

    page.get_by_role("button", name="重試所有失敗項目", exact=True).click()
    expect(page.locator(".result-group")).to_have_count(3)
    expect(page.locator("#result-group-position")).to_have_text("第 3/3 組")
    third.locator(".media-card").last.scroll_into_view_if_needed()
    expect(bar).to_contain_text("第 3 組 · 已儲存 0 / 2")
    expect(page.locator(".result-group").nth(2)).to_contain_text("group-3-1.jpg")
    bar.get_by_role("button", name="停止第 3 組下載", exact=True).click()
    page.evaluate("window.releaseDisk()")
    expect(third.locator(".download-summary")).to_contain_text("已停止")
    bar.get_by_role("button", name="取消選取，第 3 組", exact=True).click()
    expect(third.locator(".selection-summary")).to_have_text("0 / 2 已選取")
    expect(page.locator(".result-group").nth(1).locator(".selection-summary")).to_have_text(
        "0 / 2 已選取"
    )


def test_pending_reanalysis_blocks_only_its_quick_bar_group(page: Page, base_url: str) -> None:
    """第一組提前重新分析未回應時，固定列點擊與鍵盤都不啟動下載；第二組仍可下載。"""
    from tests.browser import test_media_expiry as expiry

    requests = expiry.open_results(page, base_url, {FIRST_URL: "30", SECOND_URL: None})
    groups = page.locator(".result-group")
    first = groups.nth(0)
    first.get_by_role("button", name="全選", exact=True).click()
    expiry.answer_dialogs(page, accept=True)
    held: list[Route] = []
    page.route("**/api/extractions", lambda route: held.append(route), times=1)
    first.get_by_role("button", name="重新分析此項，第 1 組", exact=True).click()
    page.wait_for_function("document.querySelector('.group-status').textContent.includes('正在')")
    bar = quick_bar(page)
    expect(bar).to_contain_text("第 1 組")
    download = bar.get_by_role("button", name="下載已選項目，第 1 組", exact=True)
    expect(download).to_have_attribute("aria-disabled", "true")
    download.click(force=True)
    download.focus()
    page.keyboard.press("Enter")
    page.wait_for_timeout(200)
    assert requests == []
    second = groups.nth(1)
    second.scroll_into_view_if_needed()
    second.get_by_role("button", name="全選", exact=True).click()
    second.get_by_role("button", name="下載選取項目", exact=True).click()
    expect(second.locator(".download-summary")).to_contain_text("1 個下載已開始")
    assert requests == ["HEAD:media"]
    held[0].fulfill(status=503, json={"code": "local_rate_limited"})
    expect(first.get_by_role("button", name="下載選取項目", exact=True)).to_be_enabled()
