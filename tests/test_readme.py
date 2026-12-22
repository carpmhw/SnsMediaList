"""Documentation contract tests for the project README."""

import re
from pathlib import Path

PROJECT_ROOT = Path(__file__).parents[1]


def test_readme_documents_desktop_bookmarklet() -> None:
    """書籤安裝說明須保留使用者確認、重裝與隱私限制。"""
    readme = (PROJECT_ROOT / "README.md").read_text(encoding="utf-8")
    section = readme.partition("### 桌面書籤工具")[2].partition("\n## ")[0]
    for text in (
        "拖到書籤列",
        "手動安裝碼",
        "只預填",
        "重新安裝",
        "fragment",
        "手機分享",
        "擴充套件",
    ):
        assert text in section
    assert "本次不新增從來源頁快速啟動分析的書籤／分享入口" not in readme


def test_readme_documents_supported_operation_and_limits() -> None:
    """Verify the README preserves critical setup, safety, and license guidance."""
    readme = (PROJECT_ROOT / "README.md").read_text(encoding="utf-8")

    for required_text in (
        "# SNS Media List",
        "docker compose up -d --build",
        "SNS_MEDIA_HOST_PORT",
        "uv sync --extra dev",
        "uv run uvicorn sns_media_list.app:create_app --factory",
        "公開可見不代表匿名模式一定能存取",
        "不支援私人貼文",
        "OPERATIONS.md",
        "gallery-dl",
        "GPL-2.0-only",
        "MIT License",
    ):
        assert required_text in readme


def test_readme_documents_single_story_support_and_security_boundaries() -> None:
    """驗證單則與清單支援、上限及可信工作階段風險均有說明。"""
    readme = (PROJECT_ROOT / "README.md").read_text(encoding="utf-8")
    support_section = readme.partition("## 支援範圍與限制")[2].partition("\n## ")[0]
    cookie_section = readme.partition("## 平台 Cookie 驗證（可信部署）")[2].partition("\n## ")[0]
    error_section = readme.partition("## 常見錯誤")[2].partition("\n## ")[0]

    story_support_row = re.search(
        r"^\|[^|\n]*`/stories/<username>/<numeric-media-id>/`[^|\n]*"
        r"\|\s*支援[^|\n]*\|$",
        support_section,
        re.MULTILINE,
    )
    assert story_support_row is not None
    assert "匿名" in story_support_row.group()
    assert "best effort" in story_support_row.group()
    assert re.search(
        r"^\|[^|\n]*Stories tray[^|\n]*Highlights[^|\n]*\|\s*不支援\s*\|$",
        support_section,
        re.MULTILINE,
    )

    assert re.search(r"Story[^|\n]*主要圖片[^|\n]*漸進式影片", support_section)
    assert re.search(r"圖片 Story[^。\n]*音訊[^。\n]*audio", support_section)
    assert re.search(r"不提供[^。\n]*ZIP[^。\n]*轉碼", support_section)
    assert re.search(
        r"^\|[^|\n]*`/stories/<username>/`[^|\n]*\|\s*支援[^|\n]*20[^|\n]*\|$",
        support_section,
        re.MULTILINE,
    )
    assert "不截斷" in support_section
    assert "單則連結" in support_section

    assert re.search(
        r"operator[^。\n]*Story[^。\n]*私人[^。\n]*Close Friends[^。\n]*受眾限定",
        cookie_section,
    )
    assert "低權限" in cookie_section
    assert "可信內網" in cookie_section

    story_auth_row = re.search(
        r"^\|\s*`story_auth_required`\s*\|\s*403\s*\|[^|\n]*\|$",
        error_section,
        re.MULTILINE,
    )
    story_error_row = re.search(
        r"^\|\s*`story_unavailable`\s*\|\s*404\s*\|[^|\n]*\|$",
        error_section,
        re.MULTILINE,
    )
    assert story_auth_row is not None
    assert "未配置" in story_auth_row.group()
    assert story_error_row is not None
    assert "不細分" in story_error_row.group()
    assert "推斷" in story_error_row.group()


def test_readme_documents_bounded_client_side_batch_workflow() -> None:
    """驗證 README 清楚界定選取下載與前端批次分析的範圍。"""
    readme = (PROJECT_ROOT / "README.md").read_text(encoding="utf-8")

    for required_text in (
        "媒體多選",
        "逐項啟動下載",
        "多檔下載權限",
        "智慧檔名",
        "最多 5 個 URL",
        "循序前端 queue",
        "不提供 ZIP、帳號 feed 批次封存或歷史保存",
        "不代表瀏覽器或 OS 已完成檔案保存",
        "資料夾",
        "HTTPS",
        "取消",
        "單檔百分比",
        "原生下載",
        "背景",
        "已交給瀏覽器",
        "已中斷加未開始",
        "不會自動刪除",
        "選取未處理項目",
        "之後若以單檔「下載」或檢視確認某項參照過期，該項會從候選移除",
        "連結預估約剩",
        "最後 60 秒",
        "不會自動重新分析",
        "重新分析尚未完成時，此組的「下載選取項目」、固定列下載與「重試失敗項目」都暫停",
        "此組下載進行中（含挑選資料夾）則無法提前重新分析",
    ):
        assert required_text in readme


def test_readme_uses_project_icon_and_documents_preview_default() -> None:
    """驗證 README 使用專案圖示，且正確描述預覽的預設行為。"""
    readme = (PROJECT_ROOT / "README.md").read_text(encoding="utf-8")

    assert "src/sns_media_list/static/favicon.svg" in readme
    assert "預設使用本機 placeholder" in readme
    assert "明確啟用" in readme


def test_readme_documents_explicit_mcp_activation_and_media_origins() -> None:
    """README 說明明確啟用、可選 origin、REST 相容與可信存取邊界。"""
    section = (
        (PROJECT_ROOT / "README.md").read_text().partition("## MCP Server")[2].partition("\n## ")[0]
    )
    for text in (
        "預設關閉",
        "docker-compose.mcp.yaml",
        "Streamable HTTP",
        "extract_media",
        "/api/media/",
        "相對",
        "Cookie",
        "operator",
        "10 個 POST",
        "驗證",
        "SNS_MEDIA_PUBLIC_BASE_URL",
        "絕對媒體連結",
        "REST API 無論是否設定都維持相對連結",
        "deployment-owned override",
        "path prefix",
        "帳號當下 Story 清單",
        "最高 20 則",
        "依 `code` 判讀",
        "文案可能調整",
        "重新擷取",
        "OPERATIONS.md#client-端解讀結果",
    ):
        assert text in section, text
    assert "SNS_MEDIA_MCP_ENABLED=true docker compose" not in section


def test_readme_covers_mcp_codes_with_rest_statuses() -> None:
    """避免 MCP 新增公開碼後，常見錯誤表漏列或誤用 HTTP 狀態。"""
    from sns_media_list.errors import ERROR_STATUS
    from sns_media_list.mcp.tools import _PUBLIC_MESSAGES

    readme = (PROJECT_ROOT / "README.md").read_text(encoding="utf-8")
    section = readme.partition("## 常見錯誤")[2].partition("\n## ")[0]
    rows = dict(re.findall(r"^\| `(\w+)` \| (\d+) \|", section, re.MULTILINE))
    assert not (_PUBLIC_MESSAGES.keys() - rows.keys())
    for code in _PUBLIC_MESSAGES:
        assert rows[code] == str(ERROR_STATUS[code])
    assert "REST HTTP" in section and "MCP" in section and "isError" in section


def test_readme_limit_guidance_distinguishes_posts_from_stories() -> None:
    """單篇超量時應指引聯絡管理者，避免誤導使用者改貼 Story。"""
    readme = (PROJECT_ROOT / "README.md").read_text(encoding="utf-8")
    row = readme.partition("| `extraction_limit_exceeded` |")[2].partition("\n")[0]
    assert "Story 清單" in row and "單則連結" in row
    assert "單篇" in row and "服務管理者" in row


def test_readme_error_guidance_matches_web_messages() -> None:
    """README 的分析錯誤指引與網頁固定訊息一致，並說明手動重試。"""
    readme = (PROJECT_ROOT / "README.md").read_text(encoding="utf-8")
    script = (PROJECT_ROOT / "src/sns_media_list/static/app.js").read_text(encoding="utf-8")
    section = readme.partition("## 常見錯誤")[2].partition("\n## ")[0]
    rows = {
        "local_rate_limited": "分析請求額度或同時處理數已達上限",
        "upstream_rate_limited": "過幾分鐘再重試",
        "platform_authentication_failed": "核對平台登入設定",
        "capacity_exceeded": "連結到期釋放",
        "extraction_limit_exceeded": "單則連結",
    }
    for code, phrase in rows.items():
        row = re.search(rf"^\|\s*`{code}`\s*\|[^\n]*$", section, re.MULTILINE)
        assert row is not None, code
        assert phrase in row.group(), code
        assert phrase in script, code
    for text in ("單筆、批次與重新分析", "不需要也不接受 Cookie", "不會自動重試", "手動重試"):
        assert text in section, text
