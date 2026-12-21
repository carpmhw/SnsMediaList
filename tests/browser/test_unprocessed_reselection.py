"""驗證資料夾批次停止後的「選取未處理項目」只重選中斷及未開始項，且不自動下載。"""

import pytest
from playwright.sync_api import Page, Route, expect

from tests.browser import test_folder_downloads as folder
from tests.browser import test_playwright_workflow as workflow

base_url = workflow.base_url
download_request_methods = workflow.download_request_methods
page = workflow.page

RESELECT = "選取未處理項目，第 1 組"


def stop_mixed_batch(page: Page, base_url: str, *, expire_second: bool = False) -> list[str]:
    """建立五項混合結果：已儲存、失敗（傳輸或過期）、寫入中停止、兩項未開始。

    第 2 項的傳輸失敗只發生一次，供重試成功；回傳之後的媒體請求紀錄。
    """
    folder.install_sink(page)
    folder.prepare(page, base_url, count=5)
    requests: list[str] = []
    held: list[Route] = []
    broken = {"item-1"}

    def media(route: Route) -> None:
        """第 2 項首次失敗；第 3 項的預檢暫留以便在其寫入時延後磁碟。"""
        method = route.request.method
        item = route.request.url.split("/api/media/")[1].split("/")[0]
        requests.append(f"{method}:{item}")
        head = method == "HEAD"
        if item == "item-1" and expire_second:
            route.fulfill(status=410, json={"code": "token_expired"})
        elif item in broken and method == "GET":
            broken.discard(item)
            route.fulfill(status=502, json={"code": "upstream_media_invalid"})
        elif item == "item-2" and head and not held:
            held.append(route)
        else:
            route.fulfill(status=204 if head else 200, body=b"" if head else b"ok")

    page.route("**/api/media/**/download", media)
    page.get_by_role("button", name="下載選取項目", exact=True).click()
    page.wait_for_function("window.files['media-0.jpg']?.closed")
    page.wait_for_timeout(100)
    assert len(held) == 1
    page.evaluate("window.sinkOptions.hold = 'write'")
    held[0].fulfill(status=204, body=b"")
    page.wait_for_function("window.diskEvents.filter(event => event === 'write').length === 2")
    page.get_by_role("button", name="停止下載", exact=True).click()
    page.evaluate("window.releaseDisk()")
    expect(page.get_by_role("button", name="下載選取項目", exact=True)).to_be_enabled()
    expect(page.locator(".download-summary")).to_contain_text("未處理 3")
    requests.clear()
    return requests


def checked(page: Page) -> list[bool]:
    """依來源順序回傳每張卡片的勾選狀態。"""
    return [box.is_checked() for box in page.locator(".media-selection").all()]


def test_reselect_checks_only_interrupted_and_pending_without_requests(
    page: Page, base_url: str
) -> None:
    """只勾選中斷與未開始項，不送請求、不開 picker，固定列與檢視器同步，公告一次。"""
    requests = stop_mixed_batch(page, base_url)
    page.evaluate(
        "() => { window.pickerCount = 0; const pick = window.showDirectoryPicker;"
        " window.showDirectoryPicker = (...a) => { window.pickerCount += 1;"
        " return pick(...a); }; }"
    )
    summary_before = page.locator(".download-summary").inner_text()
    reselect = page.get_by_role("button", name=RESELECT, exact=True)
    expect(reselect).to_have_text("選取未處理項目（3）")
    reselect.click()
    assert checked(page) == [False, False, True, True, True]
    expect(page.locator(".selection-summary")).to_have_text("3 / 5 已選取")
    expect(page.locator("#quick-actions-summary")).to_contain_text("第 1 組 · 已選 3 / 5")
    assert requests == []
    assert page.evaluate("window.pickerCount") == 0
    message = "已選取 3 個未處理項目；按「下載選取項目」並重新選擇資料夾才會開始。"
    group = page.locator(".result-group")
    expect(group.locator(".group-status")).to_have_text(message)
    expect(group.get_by_text(message, exact=True)).to_have_count(1)
    expect(page.locator(".download-summary")).to_have_text(summary_before)
    page.get_by_role("button", name="檢視項目 03，第 1 組", exact=True).click()
    expect(page.locator("#viewer-selected")).to_be_checked()
    page.keyboard.press("Escape")
    page.get_by_role("button", name="檢視項目 01，第 1 組", exact=True).click()
    expect(page.locator("#viewer-selected")).not_to_be_checked()


def test_reselect_is_disabled_while_running_and_hidden_after_success(
    page: Page, base_url: str
) -> None:
    """新批次執行中停用重選；全部完成後沒有未處理項，入口隱藏。"""
    stop_mixed_batch(page, base_url)
    reselect = page.get_by_role("button", name=RESELECT, exact=True)
    reselect.click()
    page.evaluate("window.sinkOptions.hold = 'write'")
    page.get_by_role("button", name="下載選取項目", exact=True).click()
    page.wait_for_function("window.diskEvents.filter(event => event === 'write').length === 3")
    expect(reselect).to_be_disabled()
    page.evaluate("window.releaseDisk()")
    expect(page.get_by_role("button", name="下載選取項目", exact=True)).to_be_enabled()
    expect(page.locator(".download-summary")).to_contain_text("已儲存 3 / 3")
    expect(reselect).to_be_hidden()


def test_reselect_absent_after_complete_batch(page: Page, base_url: str) -> None:
    """整批完成時不提供重選入口。"""
    folder.install_sink(page)
    folder.prepare(page, base_url)
    page.get_by_role("button", name="下載選取項目", exact=True).click()
    expect(page.locator(".download-summary")).to_contain_text("已儲存 2 / 2")
    expect(page.get_by_role("button", name=RESELECT, exact=True)).to_be_hidden()


def test_retry_subset_keeps_other_items_then_reselects_remaining(page: Page, base_url: str) -> None:
    """重試第 2 項成功後，其餘結果保留；重選只勾第 3 至 5 項且仍需手動啟動。"""
    requests = stop_mixed_batch(page, base_url)
    page.get_by_role("button", name="重試失敗項目，第 1 組", exact=True).click()
    expect(page.locator(".download-summary")).to_contain_text("已儲存 1 / 1")
    assert requests == ["HEAD:item-1", "GET:item-1"]
    assert folder.item_states(page) == [
        "選取下載：已儲存",
        "選取下載：已儲存",
        "選取下載：已中斷",
        "選取下載：未開始",
        "選取下載：未開始",
    ]
    requests.clear()
    page.get_by_role("button", name=RESELECT, exact=True).click()
    assert checked(page) == [False, False, True, True, True]
    assert requests == []


def test_cancelled_picker_keeps_results_and_reanalysis_clears_them(
    page: Page, base_url: str
) -> None:
    """取消挑選保留先前逐項結果與入口；成功重新分析此組後清除本組紀錄。"""
    requests = stop_mixed_batch(page, base_url, expire_second=True)
    before = folder.item_states(page)
    assert before[1] == "選取下載失敗：下載參照已過期"
    page.evaluate(
        "() => { window.showDirectoryPicker = async () => {"
        " throw new DOMException('cancel', 'AbortError'); }; }"
    )
    page.get_by_role("button", name="下載選取項目", exact=True).click()
    expect(page.get_by_role("button", name="下載選取項目", exact=True)).to_be_enabled()
    assert folder.item_states(page) == before
    expect(page.get_by_role("button", name=RESELECT, exact=True)).to_have_text(
        "選取未處理項目（3）"
    )
    assert requests == []
    page.get_by_role("button", name="重新分析此項，第 1 組", exact=True).click()
    expect(page.locator(".selection-summary")).to_have_text("0 / 5 已選取")
    expect(page.locator(".media-card .download-state:visible")).to_have_count(0)
    expect(page.get_by_role("button", name=RESELECT, exact=True)).to_have_count(0)


PENDING_PICKER = """
/** 讓下一次 picker 保持未完成，由測試在結果替換後才交付資料夾。 */
() => {
  window.showDirectoryPicker = function () {
    return new Promise(function (resolve) { window.acceptPicker = resolve; });
  };
}
"""


def test_late_picker_after_reanalysis_never_restores_states(page: Page, base_url: str) -> None:
    """挑選中重新分析此組，遲到的資料夾授權不得寫回逐項結果或開始請求。"""
    requests = stop_mixed_batch(page, base_url, expire_second=True)
    page.evaluate(PENDING_PICKER)
    page.get_by_role("button", name=RESELECT, exact=True).click()
    page.get_by_role("button", name="下載選取項目", exact=True).click()
    page.wait_for_function("typeof window.acceptPicker === 'function'")
    page.get_by_role("button", name="重新分析此項，第 1 組", exact=True).click()
    expect(page.locator(".selection-summary")).to_have_text("0 / 5 已選取")
    page.evaluate("window.acceptPicker(window.testDirectory)")
    page.wait_for_timeout(200)
    expect(page.locator(".media-card .download-state:visible")).to_have_count(0)
    expect(page.get_by_role("button", name=RESELECT, exact=True)).to_have_count(0)
    assert requests == []


@pytest.mark.parametrize("invalidate", ["reanalyze", "clear"])
def test_late_writer_after_replacement_never_restores_states(
    page: Page, base_url: str, invalidate: str
) -> None:
    """寫入中替換或清空結果後，舊批次結算不得標示新結果的任何項目。"""
    stop_mixed_batch(page, base_url, expire_second=True)
    page.get_by_role("button", name=RESELECT, exact=True).click()
    page.evaluate("window.sinkOptions.hold = 'write'")
    page.get_by_role("button", name="下載選取項目", exact=True).click()
    page.wait_for_function("window.diskEvents.filter(event => event === 'write').length === 3")
    if invalidate == "reanalyze":
        page.get_by_role("button", name="重新分析此項，第 1 組", exact=True).click()
    else:
        page.fill("#post-url", "https://x.com/creator/status/2")
        page.click("#analyze-button")
    expect(page.locator(".selection-summary")).to_have_text("0 / 5 已選取")
    page.evaluate("window.releaseDisk()")
    page.wait_for_function("Object.values(window.files).filter(file => file.aborted).length === 2")
    page.wait_for_timeout(200)
    expect(page.locator(".media-card .download-state:visible")).to_have_count(0)
    expect(page.get_by_role("button", name=RESELECT, exact=True)).to_have_count(0)


def test_reselect_only_affects_its_own_group(page: Page, base_url: str) -> None:
    """第 1 組的逐項結果與重選不改變第 2 組的選取、標示或入口。"""
    stop_mixed_batch(page, base_url)
    page.get_by_role("button", name="批次分析", exact=True).click()
    page.fill("#batch-post-urls", "https://x.com/creator/status/2")
    page.click("#analyze-batch-button")
    groups = page.locator(".result-group")
    expect(groups).to_have_count(2)
    second = groups.nth(1)
    second.get_by_role("button", name="全選", exact=True).click()
    groups.first.get_by_role("button", name=RESELECT, exact=True).click()
    expect(groups.first.locator(".selection-summary")).to_have_text("3 / 5 已選取")
    expect(second.locator(".selection-summary")).to_have_text("5 / 5 已選取")
    expect(second.locator(".download-state:visible")).to_have_count(0)
    second_reselect = second.get_by_role("button", name="選取未處理項目，第 2 組", exact=True)
    expect(second_reselect).to_have_count(0)


@pytest.mark.parametrize("width", [320, 375])
def test_reselect_fits_narrow_touch_screens(page: Page, base_url: str, width: int) -> None:
    """窄螢幕上重選入口、逐項標示不溢出，入口觸控高度至少 44px 且可用鍵盤操作。"""
    page.set_viewport_size({"width": width, "height": 900})
    stop_mixed_batch(page, base_url)
    reselect = page.get_by_role("button", name=RESELECT, exact=True)
    box = reselect.bounding_box()
    assert box is not None
    assert box["height"] >= 44
    assert box["width"] >= 44
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    reselect.focus()
    page.keyboard.press("Enter")
    assert checked(page) == [False, False, True, True, True]


def expire_item(page: Page, item: str, via: str) -> None:
    """以單檔下載預檢或檢視回報指定項目參照過期。"""
    number = int(item.rsplit("-", 1)[1]) + 1
    if via == "download":
        page.route(
            f"**/api/media/{item}/download",
            lambda route: route.fulfill(status=410, json={"code": "token_expired"}),
        )
        page.get_by_role("button", name=f"下載項目 {number:02d}，第 1 組", exact=True).click()
        expect(page.locator(".media-card").nth(number - 1)).to_have_attribute(
            "data-reference", "expired"
        )
    else:
        page.route(
            f"**/api/media/{item}/view",
            lambda route: route.fulfill(
                status=404, headers={"X-SNS-Error-Code": "token_not_found"}, body=b""
            ),
        )
        page.get_by_role("button", name=f"檢視項目 {number:02d}，第 1 組", exact=True).click()
        expect(page.locator("#viewer-recovery")).to_be_visible()
        page.keyboard.press("Escape")
        expect(page.locator("#media-viewer")).to_be_hidden()


@pytest.mark.parametrize("via", ["download", "view"])
def test_confirmed_expiry_removes_item_from_reselection(
    page: Page, base_url: str, via: str
) -> None:
    """第四項後來確認過期：數量由三變二，只選第三與第五項，摘要與手動選取不被改寫。"""
    requests = stop_mixed_batch(page, base_url)
    summary = page.locator(".download-summary").inner_text()
    expire_item(page, "item-3", via)
    reselect = page.get_by_role("button", name=RESELECT, exact=True)
    expect(reselect).to_have_text("選取未處理項目（2）")
    assert checked(page) == [True, True, True, True, True]
    expect(page.locator(".download-summary")).to_have_text(summary)
    requests.clear()
    reselect.click()
    assert checked(page) == [False, False, True, False, True]
    expect(page.locator("#quick-actions-summary")).to_contain_text("已選 2 / 5")
    page.get_by_role("button", name="檢視項目 05，第 1 組", exact=True).click()
    expect(page.locator("#viewer-selected")).to_be_checked()
    page.keyboard.press("Escape")
    assert [entry for entry in requests if "download" in entry or "GET" in entry] == []


def test_all_candidates_expired_hides_reselect_and_reanalysis_resets(
    page: Page, base_url: str
) -> None:
    """候選全部確認過期即隱藏入口；重新分析成功後新結果不繼承失效標記。"""
    stop_mixed_batch(page, base_url)
    for item in ("item-2", "item-3", "item-4"):
        expire_item(page, item, "download")
    expect(page.get_by_role("button", name=RESELECT, exact=True)).to_be_hidden()
    page.get_by_role("button", name="重新分析此項，第 1 組", exact=True).click()
    expect(page.locator(".selection-summary")).to_have_text("0 / 5 已選取")
    expect(page.locator(".media-card[data-reference='expired']")).to_have_count(0)
    expect(page.get_by_role("button", name=RESELECT, exact=True)).to_have_count(0)


def test_preview_failure_or_estimate_does_not_change_candidates(page: Page, base_url: str) -> None:
    """只有預估到期或預覽失敗而沒有下載／檢視失效證據時，重選數量不變。"""
    stop_mixed_batch(page, base_url)
    page.evaluate(
        "() => document.querySelectorAll('.media-card .media-visual img')"
        ".forEach(img => img.dispatchEvent(new Event('error')))"
    )
    page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    expect(page.get_by_role("button", name=RESELECT, exact=True)).to_have_text(
        "選取未處理項目（3）"
    )
