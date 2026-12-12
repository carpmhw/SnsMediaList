"""驗證頁首品牌與狀態細線的最小整理，不改既有工作流程。"""

import pytest
from playwright.sync_api import Page, Route, expect

from tests.browser import test_folder_downloads as folder
from tests.browser import test_playwright_workflow as workflow
from tests.browser.test_media_viewer import open_results

page = workflow.page
base_url = workflow.base_url
download_request_methods = workflow.download_request_methods


def test_brand_is_a_separate_page_header(page: Page, base_url: str) -> None:
    """品牌保留一次並成為獨立頁首；頁首只多出外觀與排列兩個偏好控制，不另增其他停靠點。"""
    page.goto(base_url)
    banner = page.get_by_role("banner")
    expect(banner).to_have_count(1)
    expect(banner.locator(".brand-mark")).to_have_text("SNS / MEDIA")
    expect(page.get_by_text("SNS / MEDIA", exact=True)).to_have_count(1)
    expect(page.get_by_role("heading", level=1)).to_have_count(1)
    expect(page.get_by_role("heading", level=1)).to_have_text("把媒體來源轉成可控的下載清單。")
    assert banner.evaluate(
        """/** 檢查頁首在主內容之外，而非hero內的裝飾標籤。 */ el =>
          !el.closest('main') && Boolean(
            el.compareDocumentPosition(document.querySelector('.workspace-hero'))
              & Node.DOCUMENT_POSITION_FOLLOWING)"""
    )
    focusable = banner.locator(
        "a, button, input, textarea, select, [tabindex]:not([tabindex='-1'])"
    )
    expect(focusable).to_have_count(2)
    expect(banner.get_by_role("combobox", name="外觀", exact=True)).to_be_visible()
    expect(banner.get_by_role("combobox", name="排列", exact=True)).to_be_visible()
    brand = banner.locator(".brand-mark")
    expect(brand).to_have_css("letter-spacing", "normal")
    assert brand.evaluate(
        """/** 頁首標誌使用正文系統字型，不沿用等寬的小標樣式。 */ el =>
          getComputedStyle(el).fontFamily === getComputedStyle(document.body).fontFamily"""
    )


@pytest.mark.parametrize("width", [320, 375, 768, 1280])
def test_page_header_aligns_without_overflow(page: Page, base_url: str, width: int) -> None:
    """各版寬頁首與主內容對齊、不遮擋主標，鍵盤與分析入口仍可用。"""
    page.set_viewport_size({"width": width, "height": 900})
    page.goto(base_url)
    banner = page.get_by_role("banner")
    expect(banner).to_have_count(1)
    header = banner.bounding_box()
    main = page.locator("main").bounding_box()
    hero = page.locator(".workspace-hero").bounding_box()
    assert header and main and hero
    assert abs(header["x"] - main["x"]) <= 1
    assert abs((header["x"] + header["width"]) - (main["x"] + main["width"])) <= 1
    assert header["y"] + header["height"] <= hero["y"]
    assert page.evaluate(
        """/** 檢查整頁沒有水平溢出。 */
        () => document.documentElement.scrollWidth <= innerWidth"""
    )
    page.locator("#single-mode-button").focus()
    page.keyboard.press("Tab")
    expect(page.locator("#batch-mode-button")).to_be_focused()
    page.keyboard.press("Enter")
    expect(page.locator("#batch-mode-button")).to_have_attribute("aria-pressed", "true")
    page.locator("#single-mode-button").click()
    analyze = page.get_by_role("button", name="分析", exact=True)
    analyze.scroll_into_view_if_needed()
    expect(analyze).to_be_in_viewport()
    expect(analyze).to_be_enabled()


TEXT_BETWEEN = """
/** 收集模式切換與作用中欄位之間實際可見的文字，忽略視覺隱藏節點。 */
field => {
  const switchBottom = document.querySelector('.analysis-mode-switch')
    .getBoundingClientRect().bottom;
  const fieldTop = field.getBoundingClientRect().top;
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  const texts = [];
  for (let node = walker.nextNode(); node; node = walker.nextNode()) {
    const text = node.textContent.trim();
    if (!text || node.parentElement.closest('.visually-hidden')) continue;
    const range = document.createRange();
    range.selectNodeContents(node);
    const rect = range.getBoundingClientRect();
    if (rect.height > 0 && rect.top >= switchBottom - 1 && rect.bottom <= fieldTop + 1) {
      texts.push(text);
    }
  }
  return texts;
}
"""


@pytest.mark.parametrize("viewport", [(390, 844), (1440, 900)], ids=["phone", "desktop"])
def test_source_input_follows_mode_switch(
    page: Page, base_url: str, viewport: tuple[int, int]
) -> None:
    """兩種模式的欄位與提交緊接切換鈕，詳細限制收合，權限提醒常駐且草稿保留。"""
    width, height = viewport
    page.set_viewport_size({"width": width, "height": height})
    page.goto(base_url)
    heading = page.get_by_role("heading", level=1)
    assert heading.evaluate(
        "/** 縮小主標，避免把輸入欄推出首屏。 */ "
        "el => parseFloat(getComputedStyle(el).fontSize) <= 40"
    )
    single = page.locator("#post-url")
    expect(single).to_be_in_viewport()
    expect(page.get_by_role("button", name="分析", exact=True)).to_be_in_viewport()
    assert single.evaluate(TEXT_BETWEEN) == ["內容 URL（必填）"]
    single.fill("https://x.com/creator/status/1")

    page.get_by_role("button", name="批次分析", exact=True).click()
    batch = page.locator("#batch-post-urls")
    expect(batch).to_be_focused()
    expect(batch).to_be_in_viewport()
    expect(page.get_by_role("button", name="開始批次分析", exact=True)).to_be_in_viewport()
    assert batch.evaluate(TEXT_BETWEEN) == ["內容 URL（每行一個，最多 5 個）"]
    batch.fill("https://x.com/creator/status/2")

    help_text = page.locator("#url-help")
    expect(help_text).to_be_visible()
    expect(help_text).to_contain_text("Story 清單")
    assert len(help_text.inner_text()) <= 80
    for field in (single, batch):
        assert "url-help" in (field.get_attribute("aria-describedby") or "").split()
    guide = page.locator("#source-guide")
    expect(guide).not_to_have_attribute("open", "")
    expect(guide.locator("summary")).to_be_visible()
    expect(guide).to_contain_text("Highlights 不支援")
    expect(page.locator("#bookmarklet-tools")).not_to_have_attribute("open", "")
    reminder = page.locator("#privacy-reminder")
    expect(reminder).to_be_visible()
    expect(reminder).to_contain_text("請只下載你有權保存的內容")
    expect(reminder).to_contain_text("任何服務使用者都可能間接存取該帳號可見的私人或受眾限定 Story")
    expect(reminder).to_contain_text("僅暫時保留")

    page.get_by_role("button", name="單筆分析", exact=True).click()
    expect(single).to_be_focused()
    expect(single).to_have_value("https://x.com/creator/status/1")
    page.get_by_role("button", name="批次分析", exact=True).click()
    expect(batch).to_have_value("https://x.com/creator/status/2")
    assert page.evaluate(
        "/** 收合說明後仍不得產生水平溢出。 */ "
        "() => document.documentElement.scrollWidth <= innerWidth"
    )


def test_error_details_keep_recovery_with_thin_rules(page: Page, base_url: str) -> None:
    """單項及選取下載錯誤仍有文字與恢復操作，只縮小側線。"""
    open_results(page, base_url)

    def expired_download(route: Route) -> None:
        """以合成過期授權拒絕HEAD，不啟動真正附件下載或連外。"""
        assert route.request.method == "HEAD"
        route.fulfill(
            status=410,
            headers={"X-SNS-Error-Code": "token_expired"},
            json={"code": "token_expired"},
        )

    page.route("**/api/media/*/download", expired_download)
    page.locator(".download-action").first.click()
    status = page.locator('.group-status[data-state="error"]')
    error = page.locator(".group-error")
    expect(status).to_have_text("無法啟動下載。")
    expect(error).to_contain_text("下載參照已過期")
    expect(error).to_be_visible()
    expect(status).to_have_css("border-left-width", "1px")
    expect(error).to_have_css("border-left-width", "1px")
    recovery = page.get_by_role("button", name="重新分析此項，第 1 組", exact=True)
    expect(recovery).to_be_enabled()
    recovery.click()
    expect(error).to_be_hidden()
    expect(error).to_have_text("")
    expect(page.locator(".group-status")).not_to_have_attribute("data-state", "error")
    page.get_by_role("button", name="全選", exact=True).click()
    page.get_by_role("button", name="下載選取項目", exact=True).click()
    summary = page.locator('.download-summary[data-state="error"]')
    expect(summary).to_contain_text("無法啟動")
    expect(summary).to_have_attribute("aria-live", "polite")
    expect(summary).to_have_css("border-left-width", "1px")
    expect(recovery).to_be_enabled()
    recovery.click()
    expect(page.locator(".download-summary")).to_have_text("")
    expect(error).to_be_hidden()


def test_batch_queue_keeps_textual_states_with_thin_rules(page: Page, base_url: str) -> None:
    """真實queue保留等待／執行中／成功／失敗文字，長URL不破壞窄版。"""
    page.set_viewport_size({"width": 375, "height": 900})
    urls = [
        "https://x.com/creator/status/1",
        "https://x.com/creator/status/2",
        "https://x.com/creator/status/3?note=" + "a" * 600,
    ]
    held: list[Route] = []
    submitted: list[str] = []

    def extraction(route: Route) -> None:
        """暫留第一項以呈現等待狀態，再合成一失敗及一成功結果。"""
        source = route.request.post_data_json["url"]
        submitted.append(source)
        if source == urls[0]:
            held.append(route)
        elif source == urls[1]:
            route.fulfill(status=400, json={"code": "unsupported_url"})
        else:
            assert source == urls[2]
            route.fulfill(json={**workflow.SUCCESS_PAYLOAD, "post_url": source})

    page.route("**/api/extractions", extraction)
    page.goto(base_url)
    page.get_by_role("button", name="批次分析", exact=True).click()
    page.locator("#batch-post-urls").fill("\n".join(urls))
    with page.expect_request("**/api/extractions"):
        page.get_by_role("button", name="開始批次分析", exact=True).click()
    items = page.locator(".queue-item")
    expect(items).to_have_count(3)
    expect(items.nth(0).locator(".queue-item-state")).to_have_text("執行中")
    expect(items.nth(1).locator(".queue-item-state")).to_have_text("等待中")
    expect(items.nth(2).locator(".queue-item-state")).to_have_text("等待中")
    for item in items.all():
        expect(item).to_have_css("border-left-width", "1px")
    assert len(held) == 1
    held[0].fulfill(json=workflow.SUCCESS_PAYLOAD)
    expect(page.locator("#queue-progress")).to_contain_text("已處理 3 / 3")
    expect(page.locator("#queue-progress")).to_contain_text("成功 2、失敗 1")
    expect(items.nth(0).locator(".queue-item-state")).to_have_text("成功")
    expect(items.nth(1).locator(".queue-item-state")).to_have_text("失敗")
    expect(items.nth(2).locator(".queue-item-state")).to_have_text("成功")
    assert submitted == urls
    expect(items.nth(1).locator(".queue-item-error")).to_be_visible()
    expect(page.locator("#status")).to_have_attribute("aria-live", "polite")
    expect(page.get_by_role("button", name="開始批次分析", exact=True)).to_be_enabled()
    expect(page.get_by_role("button", name="停止批次分析", exact=True)).to_be_hidden()
    assert page.evaluate(
        """/** 檢查完成queue與長URL仍無整頁水平溢出。 */
        () => document.documentElement.scrollWidth <= innerWidth"""
    )


def mixed_payload(count: int) -> dict[str, object]:
    """建立指定數量的媒體，每三項含一部影片，並帶一項不可用媒體。"""
    return {
        **workflow.SUCCESS_PAYLOAD,
        "unavailable_media_count": 1,
        "media": [
            {
                **workflow.SUCCESS_PAYLOAD["media"][0],
                "filename": f"x-1-{index + 1}.jpg",
                "media_type": "video" if index % 3 == 2 else "image",
                "download_url": f"/api/media/item-{index}/download",
            }
            for index in range(count)
        ],
    }


def show_payload(page: Page, base_url: str, count: int) -> None:
    """以合成結果完成單筆分析。"""
    page.route("**/api/extractions", lambda route: route.fulfill(json=mixed_payload(count)))
    page.goto(base_url)
    page.fill("#post-url", "https://x.com/creator/status/1")
    page.click("#analyze-button")
    expect(page.locator(".media-card")).to_have_count(count)


def grid_columns(page: Page) -> int:
    """讀取媒體網格實際解析的欄數。"""
    return page.locator(".media-grid").evaluate(
        "/** 以解析後的欄寬清單計算欄數。 */ "
        "el => getComputedStyle(el).gridTemplateColumns.split(' ').length"
    )


def test_mixed_summary_counts_types_and_unavailable(page: Page, base_url: str) -> None:
    """兩張圖片、一部影片與一項不可用：摘要列出共三項與各類型數，另提示不可用。"""
    show_payload(page, base_url, 3)
    expect(page.locator(".results-summary")).to_have_text("3 個媒體項目已準備就緒：圖片 2、影片 1")
    expect(page.locator(".warning")).to_contain_text("1 個媒體項目無法轉換")


@pytest.mark.parametrize("density", ["一般", "緊湊"])
def test_density_respects_mobile_single_column_and_single_card_cap(
    page: Page, base_url: str, density: str
) -> None:
    """640px 以下兩種排列都單欄；641px 起緊湊可多欄；單項桌面置中且不超過 480px。"""
    page.set_viewport_size({"width": 640, "height": 900})
    show_payload(page, base_url, 6)
    page.get_by_role("combobox", name="排列", exact=True).select_option(label=density)
    assert grid_columns(page) == 1
    page.set_viewport_size({"width": 641, "height": 900})
    assert grid_columns(page) >= (2 if density == "緊湊" else 1)
    page.set_viewport_size({"width": 1440, "height": 900})
    wide = grid_columns(page)
    for control in page.locator(
        ".media-card:first-child :is(.media-view, .download-action, .copy-filename, "
        ".media-selection-label)"
    ).all():
        box = control.bounding_box()
        assert box and box["width"] >= 44 and box["height"] >= 44
    page.get_by_role("combobox", name="排列", exact=True).select_option(label="一般")
    if density == "緊湊":
        assert wide > grid_columns(page)
    page.unroute("**/api/extractions")
    page.route("**/api/extractions", lambda route: route.fulfill(json=mixed_payload(1)))
    page.get_by_role("combobox", name="排列", exact=True).select_option(label=density)
    page.click("#analyze-button")
    expect(page.locator(".media-card")).to_have_count(1)
    card = page.locator(".media-card").bounding_box()
    grid = page.locator(".media-grid").bounding_box()
    assert card and grid and card["width"] <= 480.5
    assert abs((card["x"] + card["width"] / 2) - (grid["x"] + grid["width"] / 2)) <= 1


@pytest.mark.parametrize("width", [320, 1440])
def test_density_switch_during_folder_download_keeps_state(
    page: Page, base_url: str, width: int
) -> None:
    """資料夾下載中切換密度不重建卡片、不重送請求，選取、進度與焦點都保留。"""
    page.set_viewport_size({"width": width, "height": 900})
    folder.install_sink(page, hold="write")
    requests = folder.prepare(page, base_url, count=3)
    page.locator(".media-card").evaluate_all(
        "/** 標記原卡片節點以確認切換後仍是同一批。 */ "
        "cards => cards.forEach((card, index) => { card.dataset.marker = String(index); })"
    )
    page.get_by_role("button", name="下載選取項目", exact=True).click()
    page.wait_for_function("window.diskEvents.includes('write')")
    detail = page.locator(".download-detail").inner_text()
    density = page.get_by_role("combobox", name="排列", exact=True)
    density.focus()
    density.select_option(label="緊湊")
    expect(density).to_be_focused()
    expect(page.locator("html")).to_have_attribute("data-density", "compact")
    assert page.locator(".media-card").evaluate_all(
        "/** 卡片仍是原節點且維持來源順序。 */ cards => cards.map(card => card.dataset.marker)"
    ) == ["0", "1", "2"]
    expect(page.locator(".selection-summary")).to_have_text("3 / 3 已選取")
    assert page.locator(".download-detail").inner_text() == detail
    assert requests == ["HEAD", "GET"]
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    page.evaluate("window.releaseDisk()")
    expect(page.locator(".download-summary")).to_contain_text("已儲存 3 / 3")
