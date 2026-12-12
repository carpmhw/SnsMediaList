"""驗證清空工作區：進行中先確認、取消不變，確認後清除並讓遲到回應失效。"""

from playwright.sync_api import Dialog, Page, Route, expect

from tests.browser import test_folder_downloads as folder
from tests.browser import test_playwright_workflow as workflow

base_url = workflow.base_url
download_request_methods = workflow.download_request_methods
page = workflow.page

CLEAR = "清空工作區"


def answer_dialogs(page: Page, answers: list[bool]) -> list[str]:
    """依序以接受或取消回應確認對話框，回傳實際顯示的訊息。"""
    messages: list[str] = []

    def handle(dialog: Dialog) -> None:
        """記錄訊息後依預定答案處理。"""
        messages.append(dialog.message)
        if answers.pop(0):
            dialog.accept()
        else:
            dialog.dismiss()

    page.on("dialog", handle)
    return messages


def test_idle_clear_removes_drafts_and_results_without_confirm(page: Page, base_url: str) -> None:
    """沒有進行中工作時直接清空兩份草稿、結果與選取，焦點回到目前輸入欄。"""
    messages = answer_dialogs(page, [])
    page.route("**/api/extractions", lambda route: route.fulfill(json=workflow.SUCCESS_PAYLOAD))
    page.goto(base_url)
    page.locator("#batch-mode-button").click()
    page.locator("#batch-post-urls").fill("https://x.com/creator/status/2")
    page.locator("#single-mode-button").click()
    page.locator("#post-url").fill("https://x.com/creator/status/1")
    page.locator("#analyze-button").click()
    page.locator(".media-selection").check()
    page.get_by_role("button", name=CLEAR, exact=True).click()
    expect(page.locator("#results")).to_be_hidden()
    expect(page.locator(".result-group")).to_have_count(0)
    expect(page.locator("#post-url")).to_have_value("")
    expect(page.locator("#post-url")).to_be_focused()
    expect(page.locator("#url-type-hint")).to_have_text("")
    page.locator("#batch-mode-button").click()
    expect(page.locator("#batch-post-urls")).to_have_value("")
    expect(page.locator("#batch-summary")).to_have_text("")
    assert messages == []


def test_running_batch_requires_confirmation_and_drops_late_results(
    page: Page, base_url: str
) -> None:
    """取消時批次照常；確認後停止待辦、清除佇列與草稿，遲到回應不恢復結果。"""
    messages = answer_dialogs(page, [False, True])
    held: list[Route] = []
    calls: list[str] = []

    def extraction(route: Route) -> None:
        """第一項立即成功，第二項暫留以模擬進行中工作。"""
        source = route.request.post_data_json["url"]
        calls.append(source)
        if len(calls) == 2:
            held.append(route)
        else:
            route.fulfill(json={**workflow.SUCCESS_PAYLOAD, "post_url": source})

    page.route("**/api/extractions", extraction)
    page.goto(base_url)
    page.locator("#post-url").fill("https://x.com/creator/status/9")
    page.locator("#batch-mode-button").click()
    urls = [f"https://x.com/creator/status/{number}" for number in range(1, 4)]
    page.locator("#batch-post-urls").fill("\n".join(urls))
    page.locator("#analyze-batch-button").click()
    expect(page.locator(".queue-item").nth(1)).to_have_attribute("data-state", "running")
    clear = page.get_by_role("button", name=CLEAR, exact=True)
    clear.click()
    expect(page.locator(".queue-item").nth(1)).to_have_attribute("data-state", "running")
    expect(page.locator(".result-group")).to_have_count(1)
    expect(page.locator("#batch-post-urls")).to_have_value("\n".join(urls))
    clear.click()
    expect(page.locator("#queue-status")).to_be_hidden()
    expect(page.locator(".result-group")).to_have_count(0)
    expect(page.locator("#batch-post-urls")).to_have_value("")
    expect(page.locator("#batch-post-urls")).to_be_focused()
    expect(page.locator("#analyze-batch-button")).to_be_disabled()
    held[0].fulfill(json={**workflow.SUCCESS_PAYLOAD, "post_url": urls[1]})
    expect(page.locator("#analyze-batch-button")).to_be_enabled()
    page.wait_for_timeout(300)
    expect(page.locator(".result-group")).to_have_count(0)
    expect(page.locator("#results")).to_be_hidden()
    expect(page.locator("#queue-status")).to_be_hidden()
    assert calls == urls[:2]
    page.locator("#single-mode-button").click()
    expect(page.locator("#post-url")).to_have_value("")
    assert len(messages) == 2
    assert all("不會被撤回" in message for message in messages)
    assert not any("撤回已" in message for message in messages)


def test_late_single_result_is_ignored_after_clear(page: Page, base_url: str) -> None:
    """單筆分析進行中確認清空後，晚到的成功回應不得重新顯示結果。"""
    answer_dialogs(page, [True])
    held: list[Route] = []
    page.route("**/api/extractions", lambda route: held.append(route))
    page.goto(base_url)
    page.locator("#post-url").fill("https://x.com/creator/status/1")
    page.locator("#analyze-button").click()
    expect(page.locator("#analyze-button")).to_be_disabled()
    page.get_by_role("button", name=CLEAR, exact=True).click()
    expect(page.locator("#post-url")).to_have_value("")
    expect(page.locator("#post-url")).to_be_focused()
    held[0].fulfill(json=workflow.SUCCESS_PAYLOAD)
    expect(page.locator("#analyze-button")).to_be_enabled()
    page.wait_for_timeout(300)
    expect(page.locator("#results")).to_be_hidden()
    expect(page.locator("#status")).not_to_contain_text("準備就緒")


def test_controlled_download_is_stopped_after_confirmation(page: Page, base_url: str) -> None:
    """資料夾下載進行中：取消時繼續，確認後中止未提交檔案並不再處理後續項目。"""
    messages = answer_dialogs(page, [False, True])
    folder.install_sink(page, hold="write")
    requests = folder.prepare(page, base_url)
    page.get_by_role("button", name="下載選取項目", exact=True).click()
    page.wait_for_function("window.diskEvents.includes('write')")
    clear = page.get_by_role("button", name=CLEAR, exact=True)
    clear.click()
    expect(page.locator(".download-summary")).to_contain_text("資料夾模式")
    clear.click()
    expect(page.locator(".result-group")).to_have_count(0)
    page.evaluate("window.releaseDisk()")
    page.wait_for_function("window.files['media-0.jpg'].aborted")
    assert page.evaluate("window.files['media-0.jpg'].closed") is False
    assert requests == ["HEAD", "GET"]
    assert len(messages) == 2
