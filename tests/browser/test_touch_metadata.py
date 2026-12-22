"""以真實輸入能力媒體查詢驗證卡片資訊的無 hover 可見性。"""

from collections.abc import Iterator

import pytest
from playwright.sync_api import Locator, Page, expect

from tests.browser import test_media_viewer as viewer_workflow
from tests.browser import test_playwright_workflow as workflow

engine_page = viewer_workflow.engine_page
base_url = workflow.base_url
download_request_methods = workflow.download_request_methods


def assert_card_layout(card: Locator, filename: str) -> None:
    """卡片資訊不覆蓋縮圖、檔名只出現一次，且各操作點擊區至少 44×44。"""
    visual = card.locator(".media-visual").bounding_box()
    metadata = card.locator(".media-metadata").bounding_box()
    assert visual and metadata
    assert metadata["y"] >= visual["y"] + visual["height"] - 1
    assert card.inner_text().count(filename) == 1
    expect(card.locator(".media-filename")).to_have_text(filename)
    for control in (
        card.locator(".media-selection-label"),
        card.locator(".media-view"),
        card.locator(".download-action"),
        card.locator(".copy-filename"),
    ):
        box = control.bounding_box()
        assert box and box["width"] >= 44 and box["height"] >= 44


@pytest.fixture
def touch_engine_page(engine_page: Page) -> Iterator[Page]:
    """沿用匹配的引擎建立真正觸控context，結束時只清理本測試資源。"""
    browser = engine_page.context.browser
    assert browser is not None
    context = browser.new_context(has_touch=True)
    try:
        yield context.new_page()
    finally:
        context.close()


@pytest.mark.parametrize("engine_page", ["chromium", "firefox"], indirect=True)
@pytest.mark.parametrize("width", [320, 768, 1280])
def test_non_hover_metadata_is_visible_before_any_card_interaction(
    touch_engine_page: Page, base_url: str, width: int
) -> None:
    """寬窄觸控頁面都不需先選取卡片才能查看metadata，tap仍只執行選取。"""
    page = touch_engine_page
    page.set_viewport_size({"width": width, "height": 900})
    viewer_workflow.open_results(page, base_url)
    assert page.evaluate(
        "/** 核對真正瀏覽器媒體查詢，而非替換matchMedia。 */ () => "
        "matchMedia('(hover: none)').matches && matchMedia('(pointer: coarse)').matches"
    )
    card = page.locator(".media-card").first
    assert card.evaluate(
        "/** 在尚未hover或focus卡片時驗證預設資訊可見。 */ el => "
        "!el.matches(':hover') && !el.matches(':focus-within')"
    )
    metadata = card.locator(".media-metadata")
    expect(metadata).not_to_have_css("position", "absolute")
    expect(metadata).to_have_css("opacity", "1")
    expect(metadata).to_contain_text("1200 × 800")
    assert_card_layout(card, "image-1.png")
    checkbox = card.get_by_role("checkbox", name="選取項目 01 第 1 組", exact=True)
    checkbox.tap()
    expect(checkbox).to_be_checked()
    expect(page.locator(".selection-summary")).to_have_text("1 / 2 已選取")
    expect(page.locator("#media-viewer")).to_be_hidden()
    assert page.evaluate(
        "/** 常駐資訊不能撐寬頁面。 */ () => document.documentElement.scrollWidth <= innerWidth"
    )


@pytest.mark.parametrize("engine_page", ["chromium", "firefox"], indirect=True)
def test_hover_and_keyboard_metadata_reveal_stays_unchanged(
    engine_page: Page, base_url: str
) -> None:
    """桌面以滑鼠停留或鍵盤導覽顯示明細，離開卡片後恢復隱藏。"""
    page = engine_page
    page.set_viewport_size({"width": 1280, "height": 900})
    viewer_workflow.open_results(page, base_url)
    assert page.evaluate(
        "/** 確認此案例使用有hover能力的普通context。 */ () => matchMedia('(hover: hover)').matches"
    )
    card = page.locator(".media-card").first
    metadata = card.locator(".media-metadata")
    expect(metadata).to_have_css("opacity", "0")
    assert_card_layout(card, "image-1.png")
    card.hover()
    expect(metadata).to_have_css("opacity", "1")
    page.mouse.move(0, 0)
    expect(metadata).to_have_css("opacity", "0")
    selection = card.locator(".media-selection")
    selection.focus()
    page.keyboard.press("Shift+Tab")
    page.keyboard.press("Tab")
    expect(selection).to_be_focused()
    expect(metadata).to_have_css("opacity", "1")
    page.locator("#post-url").focus()
    expect(metadata).to_have_css("opacity", "0")


@pytest.mark.parametrize("engine_page", ["chromium", "firefox"], indirect=True)
def test_metadata_after_viewer_close(engine_page: Page, base_url: str) -> None:
    """關閉後保留檢視按鈕焦點，滑鼠移出收起明細，鍵盤返回則繼續顯示。"""
    page = engine_page
    viewer_workflow.open_results(page, base_url)
    card = page.locator(".media-card").first
    view = card.get_by_role("button", name="檢視項目 01，第 1 組")
    metadata = card.locator(".media-metadata")
    view.hover()
    expect(metadata).to_have_css("opacity", "1")
    view.click()
    page.locator("#viewer-close").click()
    page.mouse.move(0, 0)
    expect(view).to_be_focused()
    expect(metadata).to_have_css("opacity", "0")

    page.keyboard.press("Enter")
    expect(page.get_by_role("dialog")).to_be_visible()
    page.keyboard.press("Escape")
    expect(view).to_be_focused()
    expect(metadata).to_have_css("opacity", "1")
