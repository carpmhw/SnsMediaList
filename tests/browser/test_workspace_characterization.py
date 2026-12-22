"""前端模組拆分前後的跨工作特徵測試：以真實量測伺服器觀察請求次序、取消、清理與焦點。

這些案例刻意跨越預覽排程、資料夾寫入、選取下載與清空，拆分後須得到完全相同的結果。
"""

import dataclasses
from collections.abc import Callable, Iterator
from contextlib import ExitStack
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import Page, Route, expect, sync_playwright

from tests.test_media_benchmarks import load_module

# 第一次寫入等待測試放行，讓清空可在串流中途發生；其餘介面與量測用計數接收端相同。
HELD_SINK = """
window.__sink = {bytes: 0, closed: 0, aborted: 0, writes: 0};
window.__writeGate = new Promise(resolve => { window.releaseWrite = resolve; });
window.showDirectoryPicker = async () => ({
  async getFileHandle(name, options = {}) {
    if (!options.create) throw new DOMException('', 'NotFoundError');
    return {
      async createWritable() {
        return {
          async write(chunk) {
            window.__sink.writes += 1;
            if (window.__sink.writes === 1) await window.__writeGate;
            window.__sink.bytes += chunk.byteLength ?? chunk.size ?? 0;
          },
          async close() { window.__sink.closed += 1; },
          async abort() { window.__sink.aborted += 1; },
        };
      },
    };
  },
});
"""


@pytest.fixture
def browser_page() -> Iterator[Page]:
    """啟動隔離 Chromium 頁面，固定視窗大小。"""
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        try:
            page = browser.new_page(viewport={"width": 1280, "height": 900})
            page.set_default_timeout(15000)
            yield page
        finally:
            browser.close()


@pytest.fixture
def serve(tmp_path: Path) -> Iterator[Callable[..., tuple[Any, Any]]]:
    """提供以縮小負載啟動量測伺服器的工廠；測試結束時停止所有伺服器。"""
    module = load_module()
    with ExitStack() as stack:
        count = iter(range(100))

        def start(name: str, **changes: Any) -> tuple[Any, Any]:
            """啟動指定負載的伺服器，回傳負載與服務。"""
            workload = dataclasses.replace(module.WORKLOADS[name], **changes)
            workdir = tmp_path / f"server-{next(count)}"
            workdir.mkdir()
            return workload, stack.enter_context(module.running_service(workload, workdir))

        yield start


def media_requests(page: Page) -> list[str]:
    """依送出順序記錄媒體請求種類（method 與路徑結尾），不保存 token。"""
    seen: list[str] = []

    def record(request: Any) -> None:
        """只記錄媒體 API 請求。"""
        if "/api/media/" in request.url:
            seen.append(f"{request.method}:{request.url.rsplit('/', 1)[1]}")

    page.on("request", record)
    return seen


def analyze(page: Page, service: Any, source: str) -> None:
    """開啟服務首頁並送出單筆分析，等待結果群組出現。"""
    page.goto(service.origin)
    page.fill("#post-url", source)
    page.click("#analyze-button")
    expect(page.locator(".result-group")).to_have_count(1)


def test_previews_then_folder_batch_run_strictly_in_order(
    browser_page: Page, serve: Callable[..., tuple[Any, Any]]
) -> None:
    """預覽一次一張；資料夾批次逐項先 HEAD 再 GET，全部關閉後伺服器沒有殘留工作。"""
    page = browser_page
    workload, service = serve("first_preview", media_per_result=3, expected_previews=3)
    page.add_init_script(HELD_SINK)
    requests = media_requests(page)
    analyze(page, service, workload.sources[0])
    expect(page.locator(".media-visual[data-preview-state='loaded']")).to_have_count(3)
    page.evaluate("window.releaseWrite()")
    page.get_by_role("button", name="全選", exact=True).click()
    page.get_by_role("button", name="下載選取項目", exact=True).click()
    expect(page.locator(".download-summary")).to_have_text("已儲存 3 / 3，失敗 0，未處理 0。")
    assert requests == ["GET:preview"] * 3 + ["HEAD:download", "GET:download"] * 3
    assert page.evaluate("[window.__sink.closed, window.__sink.aborted]") == [3, 0]
    expect(page.locator(".download-state")).to_have_text(["選取下載：已儲存"] * 3)
    assert service.stats()["active"] == 0
    assert service.stats()["leases"] == 0


def test_new_single_analysis_cancels_old_preview_queue(
    browser_page: Page, serve: Callable[..., tuple[Any, Any]]
) -> None:
    """舊結果的預覽仍在途時重新分析：舊佇列不再送出，被取消的請求不抵達伺服器，也不影響新結果。"""
    page = browser_page
    workload, service = serve("first_preview", media_per_result=4, expected_previews=4)
    requests = media_requests(page)
    held: list[Route] = []
    page.route("**/api/media/**/preview", lambda route: held.append(route), times=1)
    analyze(page, service, workload.sources[0])
    page.wait_for_function("document.querySelector('.media-visual img[src]') !== null")
    assert len(held) == 1
    page.fill("#post-url", "https://www.instagram.com/p/benchsecond/")
    page.click("#analyze-button")
    expect(page.locator(".source-link")).to_have_attribute(
        "href", "https://www.instagram.com/p/benchsecond/"
    )
    expect(page.locator(".media-visual[data-preview-state='loaded']")).to_have_count(4)
    held[0].continue_()
    page.wait_for_timeout(300)
    expect(page.locator(".media-visual[data-preview-state='loaded']")).to_have_count(4)
    expect(page.locator(".media-visual[data-preview-state='failed']")).to_have_count(0)
    assert requests == ["GET:preview"] * 5
    # 舊預覽在瀏覽器端被取消，放行後也不會抵達伺服器。
    assert service.stats()["previews"] == 4


def test_clear_during_folder_write_aborts_and_releases_server(
    browser_page: Page, serve: Callable[..., tuple[Any, Any]]
) -> None:
    """寫入中清空工作區：檔案中止不關閉，伺服器請求與租約歸零，焦點回到單筆欄位。"""
    page = browser_page
    workload, service = serve("video_stream", download_bytes=4 * 1024 * 1024)
    page.add_init_script(HELD_SINK)
    page.on("dialog", lambda dialog: dialog.accept())
    analyze(page, service, workload.sources[0])
    page.get_by_role("button", name="全選", exact=True).click()
    page.get_by_role("button", name="下載選取項目", exact=True).click()
    page.wait_for_function("window.__sink.writes === 1")
    page.click("#clear-workspace")
    expect(page.locator(".result-group")).to_have_count(0)
    page.evaluate("window.releaseWrite()")
    page.wait_for_function("window.__sink.aborted === 1")
    assert page.evaluate("window.__sink.closed") == 0
    expect(page.locator("#status")).to_have_text("已清空工作區。")
    expect(page.locator("#post-url")).to_be_focused()
    page.wait_for_function(
        "async () => { const s = await (await fetch('/fixture-stats')).json();"
        " return s.active === 0 && s.leases === 0; }"
    )
