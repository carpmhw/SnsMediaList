"""驗證檢視器滑動換頁、縮放與平移只在合格操作下作用，且保留按鈕與鍵盤替代。"""

import pytest
from playwright.sync_api import Page, expect

from tests.browser import test_media_viewer as viewer_workflow
from tests.browser import test_playwright_workflow as workflow

engine_page = viewer_workflow.engine_page
base_url = workflow.base_url
download_request_methods = workflow.download_request_methods

URLS = [f"/api/media/item{index}/download" for index in range(3)]

GESTURE = """
/** 依序送出合成指標事件；每段為 [type, pointerId, x 位移, y 位移]，座標相對目標中心。 */
([selector, steps, pointerType]) => {
  const target = document.querySelector(selector);
  const box = target.getBoundingClientRect();
  const x = box.left + box.width / 2;
  const y = box.top + box.height / 2;
  for (const [type, pointerId, dx, dy] of steps) {
    target.dispatchEvent(new PointerEvent(type, {
      bubbles: true, cancelable: true, composed: true, pointerId, pointerType,
      isPrimary: pointerId === 1, clientX: x + dx, clientY: y + dy,
      button: 0, buttons: type === 'pointerup' ? 0 : 1,
    }));
  }
}
"""


def swipe(
    page: Page,
    dx: float,
    dy: float = 0,
    selector: str = "#viewer-content img",
    pointer: str = "touch",
) -> None:
    """以單指從目標中心滑動指定距離。"""
    page.evaluate(
        GESTURE,
        [
            selector,
            [
                ["pointerdown", 1, 0, 0],
                ["pointermove", 1, dx / 2, dy / 2],
                ["pointermove", 1, dx, dy],
                ["pointerup", 1, dx, dy],
            ],
            pointer,
        ],
    )


def open_middle(page: Page, base_url: str, *, video: bool = False) -> None:
    """開啟三項中的第 2 項並等待原圖或影片封面就緒。"""
    viewer_workflow.open_results(page, base_url, urls=URLS, video=video)
    page.locator(".media-view").nth(1).click()
    expect(page.locator("#viewer-position")).to_have_text("2 / 3")
    if video:
        expect(page.locator("#viewer-play")).to_be_enabled()
    else:
        page.wait_for_function(
            "document.querySelector('#viewer-content img')?.naturalWidth === 1600"
        )


def position(page: Page) -> str:
    """讀取目前位置文字。"""
    return page.locator("#viewer-position").inner_text()


@pytest.mark.parametrize("engine_page", ["chromium", "firefox"], indirect=True)
def test_only_qualified_swipe_changes_item_once(engine_page: Page, base_url: str) -> None:
    """左右滑各換一頁；短滑、偏垂直、多指、取消、滑鼠與邊界都不換頁。"""
    page = engine_page
    page.set_viewport_size({"width": 390, "height": 844})
    open_middle(page, base_url)
    swipe(page, -30)
    swipe(page, -60, 50)
    swipe(page, -90, 0, pointer="mouse")
    page.evaluate(
        GESTURE,
        [
            "#viewer-content img",
            [
                ["pointerdown", 1, 0, 0],
                ["pointerdown", 2, 40, 0],
                ["pointermove", 1, -90, 0],
                ["pointermove", 2, -50, 0],
                ["pointerup", 1, -90, 0],
                ["pointerup", 2, -50, 0],
            ],
            "touch",
        ],
    )
    page.evaluate(
        GESTURE,
        [
            "#viewer-content img",
            [["pointerdown", 1, 0, 0], ["pointermove", 1, -90, 0], ["pointercancel", 1, -90, 0]],
            "touch",
        ],
    )
    swipe(page, -90, 0, selector="#viewer-strip button")
    assert position(page) == "2 / 3"
    swipe(page, -60, 20)
    expect(page.locator("#viewer-position")).to_have_text("3 / 3")
    page.wait_for_function("document.querySelector('#viewer-content img')?.naturalWidth === 1600")
    swipe(page, -90)
    page.wait_for_timeout(100)
    assert position(page) == "3 / 3"
    swipe(page, 90)
    expect(page.locator("#viewer-position")).to_have_text("2 / 3")
    swipe(page, 90)
    expect(page.locator("#viewer-position")).to_have_text("1 / 3")
    page.wait_for_function("document.querySelector('#viewer-content img')?.naturalWidth === 1600")
    swipe(page, 90)
    page.wait_for_timeout(100)
    assert position(page) == "1 / 3"


def test_video_controls_keep_priority_over_swipe(engine_page: Page, base_url: str) -> None:
    """在影片本體上的滑動保留給原生控制；只有展示留白可換頁。"""
    page = engine_page
    page.set_viewport_size({"width": 390, "height": 844})
    open_middle(page, base_url, video=True)
    swipe(page, -90, selector="#viewer-content video")
    page.wait_for_timeout(100)
    assert position(page) == "2 / 3"
    page.evaluate(
        GESTURE,
        [
            "#viewer-content",
            [
                ["pointerdown", 1, 0, -300],
                ["pointermove", 1, -90, -300],
                ["pointerup", 1, -90, -300],
            ],
            "touch",
        ],
    )
    expect(page.locator("#viewer-position")).to_have_text("3 / 3")


@pytest.mark.parametrize("engine_page", ["chromium"], indirect=True)
def test_zoom_pan_and_reset_on_page_change(engine_page: Page, base_url: str) -> None:
    """放大後拖曳只平移不換頁；平移按鈕可用鍵盤；換頁後回到適合視窗且操作仍可見。"""
    page = engine_page
    page.set_viewport_size({"width": 390, "height": 844})
    open_middle(page, base_url)
    image = page.locator("#viewer-content img")
    content = page.locator("#viewer-content")
    fit_width = image.evaluate("img => img.getBoundingClientRect().width")
    zoom_in = page.get_by_role("button", name="放大", exact=True)
    zoom_out = page.get_by_role("button", name="縮小", exact=True)
    expect(zoom_out).to_be_disabled()
    zoom_in.click()
    zoomed = image.evaluate("img => img.getBoundingClientRect().width")
    assert zoomed > fit_width * 1.4
    expect(page.locator("#viewer-size")).to_have_text("適合視窗")
    pan_right = page.get_by_role("button", name="向右平移", exact=True)
    expect(pan_right).to_be_visible()
    before = content.evaluate("el => el.scrollLeft")
    swipe(page, -40, 0)
    after_drag = content.evaluate("el => el.scrollLeft")
    assert after_drag > before
    assert position(page) == "2 / 3"
    pan_right.focus()
    page.keyboard.press("Enter")
    assert content.evaluate("el => el.scrollLeft") > after_drag
    zoom_in.click()
    assert image.evaluate("img => img.getBoundingClientRect().width") > zoomed
    zoom_out.click()
    zoom_out.click()
    expect(page.locator("#viewer-size")).to_have_text("原始大小")
    assert abs(image.evaluate("img => img.getBoundingClientRect().width") - fit_width) < 1
    expect(pan_right).to_be_hidden()
    zoom_in.click()
    content.evaluate("el => { el.scrollLeft = 120; el.scrollTop = 40; }")
    page.locator("#viewer-next").click()
    expect(page.locator("#viewer-position")).to_have_text("3 / 3")
    page.wait_for_function("document.querySelector('#viewer-content img')?.naturalWidth === 1600")
    expect(page.locator("#viewer-size")).to_have_text("原始大小")
    assert content.evaluate("el => [el.scrollLeft, el.scrollTop]") == [0, 0]
    assert abs(image.evaluate("img => img.getBoundingClientRect().width") - fit_width) < 1
    expect(pan_right).to_be_hidden()
    expect(page.locator("#viewer-close")).to_be_in_viewport()
    expect(page.locator("#viewer-previous")).to_be_in_viewport()
    page.locator("#viewer-size").click()
    assert image.evaluate("img => img.getBoundingClientRect().width") == 1600
    page.locator("#viewer-close").focus()
    page.keyboard.press("ArrowLeft")
    expect(page.locator("#viewer-position")).to_have_text("2 / 3")
    expect(page.locator("#viewer-size")).to_have_text("原始大小")


@pytest.mark.parametrize("engine_page", ["chromium"], indirect=True)
@pytest.mark.parametrize("width,height", [(390, 844), (844, 390)])
def test_video_controls_and_close_reachable_on_phone(
    engine_page: Page, base_url: str, width: int, height: int
) -> None:
    """手機直橫向下影片、關閉、前後切換與縮圖列都在視窗內可操作。"""
    page = engine_page
    page.set_viewport_size({"width": width, "height": height})
    open_middle(page, base_url, video=True)
    for selector in [
        "#viewer-close",
        "#viewer-previous",
        "#viewer-next",
        "#viewer-play",
        "#viewer-strip button[aria-current='true']",
    ]:
        expect(page.locator(selector)).to_be_in_viewport()
    video = page.locator("#viewer-content video").bounding_box()
    assert video and video["height"] > 80
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
