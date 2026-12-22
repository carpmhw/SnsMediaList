"""驗證選取下載的失敗清單只收確定失敗項目，且手動重試只處理可重試者。"""

import pytest
from playwright.sync_api import Page, Route, expect

from tests.browser import test_folder_downloads as folder
from tests.browser import test_playwright_workflow as workflow

base_url = workflow.base_url
download_request_methods = workflow.download_request_methods
page = workflow.page

RETRY = "重試失敗項目，第 1 組"


def record(requests: list[str], route: Route) -> str:
    """記錄方法與項目序號，回傳項目代號供各情境決定回應。"""
    item = route.request.url.split("/api/media/")[1].split("/")[0]
    requests.append(f"{route.request.method}:{item}")
    return item


def ok(route: Route) -> None:
    """以可辨識內容回應預檢或下載。"""
    head = route.request.method == "HEAD"
    route.fulfill(status=204 if head else 200, body=b"" if head else b"fixture-bytes")


def test_folder_retry_only_reprocesses_transfer_failure(page: Page, base_url: str) -> None:
    """第 1 項儲存、第 2 項傳輸失敗、第 3 項取消；重試重新選資料夾並只處理第 2 項。"""
    folder.install_sink(page)
    folder.prepare(page, base_url, count=3)
    requests: list[str] = []
    held: list[Route] = []
    broken = {"item-1"}

    def media(route: Route) -> None:
        """第 2 項第一次 GET 失敗；第 3 項的預檢暫留以便停止。"""
        item = record(requests, route)
        if item in broken and route.request.method == "GET":
            broken.discard(item)
            route.fulfill(status=502, json={"code": "upstream_media_invalid"})
        elif item == "item-2" and not held:
            held.append(route)
        else:
            ok(route)

    page.route("**/api/media/**/download", media)
    page.get_by_role("button", name="下載選取項目", exact=True).click()
    page.wait_for_function("() => window.files['media-0.jpg']?.closed")
    expect(page.locator(".download-summary")).to_contain_text("失敗 1")
    page.wait_for_timeout(100)
    assert len(held) == 1
    page.get_by_role("button", name="停止下載", exact=True).click()
    expect(page.get_by_role("button", name="下載選取項目", exact=True)).to_be_enabled()
    failures = page.locator(".download-failures")
    expect(failures.locator("li")).to_have_count(1)
    expect(failures).to_contain_text("項目 02")
    expect(failures).to_contain_text("media-1.jpg")
    expect(failures).to_contain_text("傳輸錯誤，可重試")
    expect(failures).not_to_contain_text("media-2.jpg")
    expect(page.locator(".media-card .download-state")).to_have_text(
        ["選取下載：已儲存", "選取下載失敗：傳輸錯誤", "選取下載：已中斷"]
    )
    requests.clear()
    page.evaluate(
        "() => { window.pickerCount = 0; const pick = window.showDirectoryPicker;"
        " window.showDirectoryPicker = (...a) => { window.pickerCount += 1;"
        " return pick(...a); }; }"
    )
    page.get_by_role("button", name=RETRY, exact=True).click()
    expect(page.locator(".download-summary")).to_contain_text("已儲存 1 / 1")
    assert page.evaluate("window.pickerCount") == 1
    assert requests == ["HEAD:item-1", "GET:item-1"]
    assert page.evaluate("window.files['media-1.jpg'].bytes") == list(b"fixture-bytes")
    expect(page.locator(".selection-summary")).to_have_text("3 / 3 已選取")
    expect(failures.locator("li")).to_have_count(0)
    expect(page.get_by_role("button", name=RETRY, exact=True)).to_have_count(0)


def test_retry_with_same_name_never_overwrites(page: Page, base_url: str) -> None:
    """同名檔案重試寫入同一資料夾時另取名稱，不覆寫已儲存的檔案。"""
    folder.install_sink(page)
    folder.prepare(page, base_url, same_name=True)
    requests: list[str] = []
    broken = {"item-1"}

    def media(route: Route) -> None:
        """第二個同名項目第一次 GET 失敗。"""
        item = record(requests, route)
        if item in broken and route.request.method == "GET":
            broken.discard(item)
            route.abort("failed")
        else:
            ok(route)

    page.route("**/api/media/**/download", media)
    page.get_by_role("button", name="下載選取項目", exact=True).click()
    expect(page.locator(".download-summary")).to_contain_text("已儲存 1 / 2，失敗 1")
    expect(page.locator(".download-failures")).to_contain_text("項目 02")
    page.get_by_role("button", name=RETRY, exact=True).click()
    expect(page.locator(".download-summary")).to_contain_text("已儲存 1 / 1")
    assert page.evaluate("Object.keys(window.files)") == ["same.jpg", "same (1).jpg"]
    assert page.evaluate("window.files['same.jpg'].bytes") == list(b"fixture-bytes")


def test_cancelled_retry_picker_keeps_previous_failures(page: Page, base_url: str) -> None:
    """重試時取消選資料夾不清除前次失敗清單，也不送出任何媒體請求。"""
    folder.install_sink(page)
    folder.prepare(page, base_url)
    requests: list[str] = []

    def media(route: Route) -> None:
        """第一項 GET 一律失敗。"""
        item = record(requests, route)
        if item == "item-0" and route.request.method == "GET":
            route.fulfill(status=502, json={"code": "upstream_media_invalid"})
        else:
            ok(route)

    page.route("**/api/media/**/download", media)
    page.get_by_role("button", name="下載選取項目", exact=True).click()
    expect(page.locator(".download-failures")).to_contain_text("項目 01")
    requests.clear()
    page.evaluate(
        "() => { window.showDirectoryPicker = async () => {"
        " throw new DOMException('cancel', 'AbortError'); }; }"
    )
    page.get_by_role("button", name=RETRY, exact=True).click()
    expect(page.get_by_role("button", name=RETRY, exact=True)).to_be_enabled()
    expect(page.locator(".download-failures")).to_contain_text("項目 01")
    assert requests == []


def test_native_retry_excludes_started_and_expired_items(page: Page, base_url: str) -> None:
    """原生模式只重試預檢暫時失敗項；已交給瀏覽器者不列入，過期項引導重新分析。"""
    folder.prepare(page, base_url, count=3)
    requests: list[str] = []
    flaky = {"item-1"}

    def media(route: Route) -> None:
        """第 2 項預檢暫時失敗一次，第 3 項參照過期。"""
        item = record(requests, route)
        if item in flaky:
            flaky.discard(item)
            route.fulfill(status=503, json={"code": "local_rate_limited"})
        elif item == "item-2":
            route.fulfill(status=410, json={"code": "token_expired"})
        else:
            ok(route)

    page.route("**/api/media/**/download", media)
    page.get_by_role("button", name="下載選取項目", exact=True).click()
    expect(page.locator(".download-summary")).to_contain_text("1 個下載已開始，2 個無法啟動")
    failures = page.locator(".download-failures")
    expect(failures.locator("li")).to_have_count(2)
    expect(failures.locator("li").nth(0)).to_contain_text("項目 02")
    expect(failures.locator("li").nth(1)).to_contain_text("重新分析")
    expect(failures).not_to_contain_text("media-0.jpg")
    expect(failures).not_to_contain_text("已儲存")
    expect(page.locator(".media-card .download-state")).to_have_text(
        ["選取下載：已交給瀏覽器", "選取下載失敗：傳輸錯誤", "選取下載失敗：下載參照已過期"]
    )
    retry = page.get_by_role("button", name=RETRY, exact=True)
    expect(retry).to_contain_text("（1）")
    requests.clear()
    retry.click()
    expect(page.locator(".download-summary")).to_contain_text("1 個下載已開始，0 個無法啟動")
    assert [entry for entry in requests if entry.startswith("HEAD")] == ["HEAD:item-1"]
    expect(failures.locator("li")).to_have_count(0)


@pytest.mark.parametrize("mode", ["native", "folder"])
def test_reanalysis_invalidates_old_failure_list(page: Page, base_url: str, mode: str) -> None:
    """群組重新分析後舊失敗清單與重試入口失效。"""
    if mode == "folder":
        folder.install_sink(page)
    folder.prepare(page, base_url)

    def media(route: Route) -> None:
        """第一項參照過期，第二項暫時失敗。"""
        if "item-0" in route.request.url:
            route.fulfill(status=410, json={"code": "token_expired"})
        elif route.request.method == "HEAD" or mode == "native":
            route.fulfill(status=503, json={"code": "local_rate_limited"})
        else:
            ok(route)

    page.route("**/api/media/**/download", media)
    page.get_by_role("button", name="下載選取項目", exact=True).click()
    expect(page.get_by_role("button", name=RETRY, exact=True)).to_be_visible()
    page.get_by_role("button", name="重新分析此項，第 1 組", exact=True).click()
    expect(page.locator(".selection-summary")).to_have_text("0 / 2 已選取")
    expect(page.locator(".download-failures li")).to_have_count(0)
    expect(page.get_by_role("button", name=RETRY, exact=True)).to_have_count(0)
