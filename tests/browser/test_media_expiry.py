"""以瀏覽器假時鐘驗證各組連結預估期限提示，不輪詢、不禁止下載也不自動重新分析。"""

import json

import pytest
from playwright.sync_api import Dialog, Locator, Page, Route, expect

from tests.browser import test_folder_downloads as folder
from tests.browser import test_playwright_workflow as workflow

base_url = workflow.base_url
download_request_methods = workflow.download_request_methods
page = workflow.page

HEADER = "X-SNS-Media-TTL-Seconds"
NORMAL = "連結預估約剩 {} 分鐘。"
SOON = "連結預估 1 分鐘內到期，可重新分析此組取得新連結。"
EXPIRED = "連結可能已失效；若下載失敗，請重新分析此組。"
SOON_ANNOUNCE = "此組連結預估 1 分鐘內到期。"
EXPIRED_ANNOUNCE = "此組連結可能已失效。"


def open_results(page: Page, base_url: str, ttls: dict[str, str | None]) -> list[str]:
    """安裝假時鐘後依來源回傳指定標頭，回傳之後的 API 請求紀錄（預覽除外）。"""
    requests: list[str] = []
    page.clock.install()

    def extraction(route: Route) -> None:
        """依來源 URL 決定是否附上剩餘秒數標頭。"""
        source = route.request.post_data_json["url"]
        requests.append(f"extract:{source}")
        ttl = ttls.get(source)
        payload = {**workflow.SUCCESS_PAYLOAD, "post_url": source}
        route.fulfill(
            content_type="application/json",
            headers={} if ttl is None else {HEADER: ttl},
            body=json.dumps(payload),
        )

    def media(route: Route) -> None:
        """記錄下載或檢視請求，預覽不列入。"""
        requests.append(f"{route.request.method}:media")
        head = route.request.method == "HEAD"
        route.fulfill(status=204 if head else 200, body=b"" if head else b"ok")

    page.route("**/api/extractions", extraction)
    page.route("**/api/media/**/download", media)
    page.route("**/api/media/**/view", media)
    page.goto(base_url)
    sources = list(ttls)
    page.fill("#post-url", sources[0])
    page.click("#analyze-button")
    expect(page.locator(".result-group")).to_have_count(1)
    if len(sources) > 1:
        page.get_by_role("button", name="批次分析", exact=True).click()
        page.fill("#batch-post-urls", "\n".join(sources[1:]))
        page.click("#analyze-batch-button")
        expect(page.locator(".result-group")).to_have_count(len(sources))
    requests.clear()
    return requests


def note(group: Locator) -> Locator:
    """回傳群組內的期限提示。"""
    return group.locator(".expiry-note")


def test_61_seconds_counts_down_and_announces_each_threshold_once(
    page: Page, base_url: str
) -> None:
    """61 秒先顯示約剩 1 分鐘；跨入最後 60 秒及歸零時各公告一次，不發請求。"""
    requests = open_results(page, base_url, {"https://x.com/creator/status/1": "61"})
    group = page.locator(".result-group")
    expect(note(group)).to_have_text(NORMAL.format(1))
    expect(group.locator(".group-status")).to_have_text("")
    assert note(group).get_attribute("aria-live") is None
    page.clock.run_for(1000)
    expect(note(group)).to_have_text(SOON)
    expect(group.locator(".group-status")).to_have_text(SOON_ANNOUNCE)
    page.clock.run_for(30_000)
    expect(group.locator(".group-status")).to_have_text(SOON_ANNOUNCE)
    page.clock.run_for(30_000)
    expect(note(group)).to_have_text(EXPIRED)
    expect(group.locator(".group-status")).to_have_text(EXPIRED_ANNOUNCE)
    expect(group.get_by_text(EXPIRED_ANNOUNCE, exact=True)).to_have_count(1)
    page.clock.run_for(600_000)
    expect(note(group)).to_have_text(EXPIRED)
    assert requests == []
    expect(group.get_by_role("button", name="下載項目 01，第 1 組", exact=True)).to_be_enabled()


def test_long_estimate_updates_minutes_without_drift(page: Page, base_url: str) -> None:
    """長期限依截止時間重算分鐘數，而不是累加遞減。"""
    open_results(page, base_url, {"https://x.com/creator/status/1": "600"})
    group = page.locator(".result-group")
    expect(note(group)).to_have_text(NORMAL.format(10))
    page.clock.run_for(240_000)
    expect(note(group)).to_have_text(NORMAL.format(6))
    page.clock.run_for(290_000)
    expect(note(group)).to_have_text(NORMAL.format(1))
    expect(group.locator(".group-status")).to_have_text("")


@pytest.mark.parametrize(("ttl", "text"), [("60", SOON), ("0", EXPIRED)])
def test_initial_state_is_shown_without_announcement(
    page: Page, base_url: str, ttl: str, text: str
) -> None:
    """一開始就在提醒區間或已歸零時直接顯示，不另行公告。"""
    requests = open_results(page, base_url, {"https://x.com/creator/status/1": ttl})
    group = page.locator(".result-group")
    expect(note(group)).to_have_text(text)
    expect(group.locator(".group-status")).to_have_text("")
    page.clock.run_for(120_000)
    expect(note(group)).to_have_text(EXPIRED)
    assert requests == []


@pytest.mark.parametrize("ttl", [None, "abc", "3601", "-1", "1.5", "1e2", "0060"])
def test_missing_or_invalid_header_hides_estimate(
    page: Page, base_url: str, ttl: str | None
) -> None:
    """缺漏或非 0–3600 十進位整數時不顯示估計，下載照常可用。"""
    requests = open_results(page, base_url, {"https://x.com/creator/status/1": ttl})
    group = page.locator(".result-group")
    expect(note(group)).to_be_hidden()
    page.clock.run_for(4_000_000)
    expect(note(group)).to_be_hidden()
    expect(group.locator(".group-status")).to_have_text("")
    assert requests == []
    group.get_by_role("button", name="下載項目 01，第 1 組", exact=True).click()
    expect(group.locator(".group-status")).to_have_text("已開始下載。")


def test_background_restore_recomputes_each_group(page: Page, base_url: str) -> None:
    """背景期間計時器未執行；恢復時依各組截止時間重算，缺標頭的組仍不顯示。"""
    first = "https://x.com/creator/status/1"
    second = "https://x.com/creator/status/2"
    requests = open_results(page, base_url, {first: "120", second: None})
    groups = page.locator(".result-group")
    expect(note(groups.nth(0))).to_have_text(NORMAL.format(2))
    expect(note(groups.nth(1))).to_be_hidden()
    now = page.evaluate("Date.now()")
    page.clock.set_system_time(now + 200_000)
    expect(note(groups.nth(0))).to_have_text(NORMAL.format(2))
    page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    expect(note(groups.nth(0))).to_have_text(EXPIRED)
    expect(note(groups.nth(1))).to_be_hidden()
    assert requests == []
    for index in (0, 1):
        group = groups.nth(index)
        group.get_by_role("button", name="全選", exact=True).click()
        expect(group.get_by_role("button", name="下載選取項目", exact=True)).to_be_enabled()


REANALYZE = "重新分析此項，第 1 組"
SOURCE = "https://x.com/creator/status/1"


def answer_dialogs(page: Page, accept: bool) -> list[str]:
    """記錄並回應確認對話框，回傳訊息清單。"""
    messages: list[str] = []

    def handle(dialog: Dialog) -> None:
        """保存訊息後依情境接受或取消。"""
        messages.append(dialog.message)
        if accept:
            dialog.accept()
        else:
            dialog.dismiss()

    page.on("dialog", handle)
    return messages


def reply_next_extraction(page: Page, *, ttl: str | None = None, status: int = 200) -> None:
    """讓下一次分析回傳新期限或固定錯誤。"""

    def extraction(route: Route) -> None:
        """成功時附新標頭；失敗時回傳穩定錯誤碼。"""
        if status != 200:
            route.fulfill(status=status, json={"code": "local_rate_limited"})
            return
        route.fulfill(
            content_type="application/json",
            headers={} if ttl is None else {HEADER: ttl},
            body=json.dumps({**workflow.SUCCESS_PAYLOAD, "post_url": SOURCE}),
        )

    page.route("**/api/extractions", extraction, times=1)


def test_reminder_offers_reanalysis_and_cancel_keeps_selection(page: Page, base_url: str) -> None:
    """有選取時先說明會清除選取並要求確認；取消則不送請求、保留選取與提醒。"""
    requests = open_results(page, base_url, {SOURCE: "30"})
    group = page.locator(".result-group")
    group.get_by_role("button", name="全選", exact=True).click()
    messages = answer_dialogs(page, accept=False)
    group.get_by_role("button", name=REANALYZE, exact=True).click()
    assert len(messages) == 1
    assert "清除" in messages[0]
    assert "1 個選取" in messages[0]
    expect(group.locator(".selection-summary")).to_have_text("1 / 1 已選取")
    expect(note(group)).to_have_text(SOON)
    assert requests == []


def test_confirmed_success_replaces_group_and_cancels_old_schedule(
    page: Page, base_url: str
) -> None:
    """確認後成功只更新本組、清除選取與舊提醒，焦點回到本組標題。"""
    open_results(page, base_url, {SOURCE: "30"})
    group = page.locator(".result-group")
    group.get_by_role("button", name="全選", exact=True).click()
    answer_dialogs(page, accept=True)
    reply_next_extraction(page, ttl="600")
    trigger = group.get_by_role("button", name=REANALYZE, exact=True)
    trigger.focus()
    trigger.press("Enter")
    expect(note(group)).to_have_text(NORMAL.format(10))
    expect(group.locator(".selection-summary")).to_have_text("0 / 1 已選取")
    expect(group.get_by_role("button", name=REANALYZE, exact=True)).to_have_count(0)
    expect(group.locator(".results-heading h2")).to_be_focused()
    page.clock.run_for(40_000)
    expect(note(group)).to_have_text(NORMAL.format(9))
    expect(group.locator(".group-status")).not_to_have_text(EXPIRED_ANNOUNCE)


def test_failed_reanalysis_keeps_old_result_and_selection(page: Page, base_url: str) -> None:
    """重新分析失敗時保留舊結果、選取與提醒，入口恢復可用。"""
    open_results(page, base_url, {SOURCE: "30"})
    group = page.locator(".result-group")
    group.get_by_role("button", name="全選", exact=True).click()
    answer_dialogs(page, accept=True)
    reply_next_extraction(page, status=503)
    group.get_by_role("button", name=REANALYZE, exact=True).click()
    expect(group.locator(".group-status")).to_have_text("重新分析失敗。")
    expect(group.locator(".selection-summary")).to_have_text("1 / 1 已選取")
    expect(note(group)).to_have_text(SOON)
    expect(group.get_by_role("button", name=REANALYZE, exact=True)).to_be_enabled()


def test_no_selection_reanalyzes_without_confirmation(page: Page, base_url: str) -> None:
    """沒有選取時不需確認即重新分析。"""
    requests = open_results(page, base_url, {SOURCE: "0"})
    group = page.locator(".result-group")
    messages = answer_dialogs(page, accept=False)
    reply_next_extraction(page, ttl="600")
    group.get_by_role("button", name=REANALYZE, exact=True).click()
    expect(note(group)).to_have_text(NORMAL.format(10))
    assert messages == []
    assert requests == []


def test_reanalysis_is_disabled_while_group_downloads(page: Page, base_url: str) -> None:
    """本組資料夾下載進行中不可提前重新分析，結束後恢復。"""
    folder.install_sink(page, hold="write")
    open_results(page, base_url, {SOURCE: "30"})
    group = page.locator(".result-group")
    group.get_by_role("button", name="全選", exact=True).click()
    group.get_by_role("button", name="下載選取項目", exact=True).click()
    page.wait_for_function("window.diskEvents.includes('write')")
    reanalyze = group.get_by_role("button", name=REANALYZE, exact=True)
    expect(reanalyze).to_be_disabled()
    group.get_by_role("button", name="停止下載", exact=True).click()
    page.evaluate("window.releaseDisk()")
    expect(group.get_by_role("button", name="下載選取項目", exact=True)).to_be_enabled()
    expect(reanalyze).to_be_enabled()


def test_reanalysis_is_disabled_while_another_analysis_runs(page: Page, base_url: str) -> None:
    """其他分析進行中不可提前重新分析，完成後恢復。"""
    open_results(page, base_url, {SOURCE: "30"})
    group = page.locator(".result-group")
    held: list[Route] = []
    page.route("**/api/extractions", lambda route: held.append(route), times=1)
    page.get_by_role("button", name="批次分析", exact=True).click()
    page.fill("#batch-post-urls", "https://x.com/creator/status/2")
    page.click("#analyze-batch-button")
    reanalyze = group.get_by_role("button", name=REANALYZE, exact=True)
    expect(reanalyze).to_be_disabled()
    page.wait_for_timeout(100)
    held[0].fulfill(content_type="application/json", body=json.dumps(workflow.SUCCESS_PAYLOAD))
    expect(page.locator(".result-group")).to_have_count(2)
    expect(reanalyze).to_be_enabled()


def count_pickers(page: Page) -> None:
    """包住資料夾挑選器以計算呼叫次數，不改變其行為。"""
    page.evaluate(
        "() => { window.pickerCount = 0; const pick = window.showDirectoryPicker;"
        " window.showDirectoryPicker = (...a) => { window.pickerCount += 1;"
        " return pick(...a); }; }"
    )


def test_pending_reanalysis_blocks_group_downloads_and_retry(page: Page, base_url: str) -> None:
    """提前重新分析回應前，本組工具列、固定列與失敗重試都無法啟動挑選器或媒體請求。"""
    folder.install_sink(page)
    requests = open_results(page, base_url, {SOURCE: "30"})
    group = page.locator(".result-group")
    group.get_by_role("button", name="全選", exact=True).click()
    broken = [True]

    def fail_first_get(route: Route) -> None:
        """第一次 GET 以固定錯誤回應，建立可重試的失敗項目。"""
        if route.request.method == "GET" and broken:
            broken.clear()
            route.fulfill(status=502, json={"code": "upstream_media_invalid"})
        else:
            route.fallback()

    page.route("**/api/media/**/download", fail_first_get)
    download = group.get_by_role("button", name="下載選取項目", exact=True)
    download.click()
    retry = group.get_by_role("button", name="重試失敗項目，第 1 組", exact=True)
    expect(retry).to_be_visible()
    answer_dialogs(page, accept=True)
    held: list[Route] = []
    page.route("**/api/extractions", lambda route: held.append(route), times=1)
    group.get_by_role("button", name=REANALYZE, exact=True).click()
    page.wait_for_function("document.querySelector('.group-status').textContent.includes('正在')")
    assert len(held) == 1
    requests.clear()
    count_pickers(page)
    expect(download).to_be_disabled()
    expect(retry).to_be_disabled()
    download.dispatch_event("click")
    retry.dispatch_event("click")
    quick = page.locator("#quick-download")
    expect(quick).to_have_attribute("aria-disabled", "true")
    quick.click(force=True)
    quick.focus()
    page.keyboard.press("Enter")
    page.wait_for_timeout(200)
    assert page.evaluate("window.pickerCount") == 0
    assert requests == []
    held[0].fulfill(status=503, json={"code": "local_rate_limited"})
    expect(group.locator(".group-status")).to_have_text("重新分析失敗。")
    expect(group.locator(".selection-summary")).to_have_text("1 / 1 已選取")
    expect(download).to_be_enabled()
    expect(retry).to_be_enabled()
    expect(quick).to_have_attribute("aria-disabled", "false")
    expect(group.locator(".download-failures li")).to_have_count(1)


def test_pending_picker_blocks_reanalysis_until_cancelled(page: Page, base_url: str) -> None:
    """挑選資料夾期間無法提前重新分析；取消挑選後恢復。"""
    page.add_init_script(f"({folder.PICKER_SETUP})();")
    open_results(page, base_url, {SOURCE: "30"})
    group = page.locator(".result-group")
    group.get_by_role("button", name="全選", exact=True).click()
    group.get_by_role("button", name="下載選取項目", exact=True).click()
    reanalyze = group.get_by_role("button", name=REANALYZE, exact=True)
    expect(reanalyze).to_be_disabled()
    page.evaluate("window.rejectPicker(new DOMException('cancel', 'AbortError'))")
    expect(group.get_by_role("button", name="下載選取項目", exact=True)).to_be_enabled()
    expect(reanalyze).to_be_enabled()


def test_successful_reanalysis_allows_new_download_after_reselect(
    page: Page, base_url: str
) -> None:
    """成功後依新結果重設選取，重新勾選即可下載。"""
    requests = open_results(page, base_url, {SOURCE: "30"})
    group = page.locator(".result-group")
    group.get_by_role("button", name="全選", exact=True).click()
    answer_dialogs(page, accept=True)
    reply_next_extraction(page, ttl="600")
    group.get_by_role("button", name=REANALYZE, exact=True).click()
    expect(note(group)).to_have_text(NORMAL.format(10))
    download = group.get_by_role("button", name="下載選取項目", exact=True)
    expect(download).to_be_disabled()
    group.get_by_role("button", name="全選", exact=True).click()
    expect(download).to_be_enabled()
    requests.clear()
    download.click()
    expect(group.locator(".download-summary")).to_contain_text("1 個下載已開始")
    assert requests == ["HEAD:media"]


def test_clear_during_reanalysis_does_not_block_new_results(page: Page, base_url: str) -> None:
    """更新中清空工作區後，舊回應的清理不影響之後分析的新組，新組可正常下載。"""
    requests = open_results(page, base_url, {SOURCE: "30"})
    group = page.locator(".result-group")
    held: list[Route] = []
    page.route("**/api/extractions", lambda route: held.append(route), times=1)
    group.get_by_role("button", name=REANALYZE, exact=True).click()
    page.wait_for_function("document.querySelector('.group-status').textContent.includes('正在')")
    page.once("dialog", lambda dialog: dialog.accept())
    page.get_by_role("button", name="清空工作區", exact=True).click()
    expect(page.locator(".result-group")).to_have_count(0)
    held[0].fulfill(status=503, json={"code": "local_rate_limited"})
    expect(page.locator("#analyze-button")).to_be_enabled()
    page.fill("#post-url", "https://x.com/creator/status/2")
    page.click("#analyze-button")
    fresh = page.locator(".result-group")
    expect(fresh).to_have_count(1)
    fresh.get_by_role("button", name="全選", exact=True).click()
    requests.clear()
    fresh.get_by_role("button", name="下載選取項目", exact=True).click()
    expect(fresh.locator(".download-summary")).to_contain_text("1 個下載已開始")
    assert requests == ["HEAD:media"]
