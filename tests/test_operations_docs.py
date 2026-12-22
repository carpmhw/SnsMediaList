"""Documentation contract tests for the Traditional Chinese operations guide."""

import json
import re
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from sns_media_list.api.limits import RequestLimiter
from sns_media_list.config import Settings
from sns_media_list.mcp.tools import execute_tool
from sns_media_list.services.extraction_coordinator import ExtractionCoordinator
from sns_media_list.url_validation import ValidatedExtractionTarget
from tests.mcp_helpers import X_URL, FakeExtractor, make_service

PROJECT_ROOT = Path(__file__).parents[1]


def _github_heading_anchors(markdown: str) -> set[str]:
    """依 GitHub 規則產生標題錨點；略過 code fence，避免把註解行誤當標題。"""
    anchors: set[str] = set()
    counts: dict[str, int] = {}
    in_fence = False
    for line in markdown.splitlines():
        if line.lstrip().startswith("```"):
            in_fence = not in_fence
            continue
        match = None if in_fence else re.match(r"^#{1,6}[ \t]+(.+?)[ \t]*$", line)
        if match is None:
            continue
        slug = re.sub(r"[^\w\- ]", "", match.group(1).lower()).replace(" ", "-")
        seen = counts.get(slug, 0)
        counts[slug] = seen + 1
        anchors.add(slug if seen == 0 else f"{slug}-{seen}")
    return anchors


LEGACY_OPERATIONS_ANCHORS = (
    "mcp-deployment",
    "平台-cookie-驗證",
    "reverse-proxyhostorigin-與驗證",
    "reverse-proxy-logging",
    "匿名平台限制",
    "instagram-story-extraction-diagnostics",
    "instagram-extractor-compatibility",
    "owner-controlled-manual-smoke-tests",
    "story-graphql-靜態資源與-connect-proxy",
)


def test_operations_anchor_links_resolve() -> None:
    """章節搬移或改名後，內部、README／AGENTS 連結與改名前的外部錨點都必須可解析。"""
    guide = (PROJECT_ROOT / "OPERATIONS.md").read_text(encoding="utf-8")
    anchors = _github_heading_anchors(guide) | set(re.findall(r'<a id="([^"]+)"></a>', guide))
    assert set(LEGACY_OPERATIONS_ANCHORS) <= anchors
    references = re.findall(r"\]\(#([^)]+)\)", guide)
    for name in ("README.md", "AGENTS.md"):
        text = (PROJECT_ROOT / name).read_text(encoding="utf-8")
        references += re.findall(r"OPERATIONS\.md#([^)\s]+)", text)
    assert references
    missing = sorted({anchor for anchor in references if anchor not in anchors})
    assert missing == []


def test_operations_documents_bookmarklet_limits() -> None:
    """僅檢查書籤驗收章節，確認其保留合成證據與實際部署的限制。"""
    guide = (PROJECT_ROOT / "OPERATIONS.md").read_text(encoding="utf-8")
    section = re.split(
        r"^#{1,3}[ \t]+",
        guide.partition("### 桌面書籤工具驗收")[2],
        maxsplit=1,
        flags=re.MULTILINE,
    )[0]
    for text in (
        "#source=",
        "2048",
        "noopener",
        "noreferrer",
        "Referer",
        "query",
        "歷史同步",
        "擴充套件",
        "登入",
        "反向代理",
        "手動貼上",
        "不自動重試",
        "owner-controlled",
        "未執行",
    ):
        assert text in section


@pytest.mark.parametrize(
    ("heading", "reject"), [("#", True), ("##", True), ("###", True), ("####", False)]
)
def test_bookmarklet_guidance_respects_section_boundaries(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, heading: str, reject: bool
) -> None:
    """缺少的必要說明不能由後續同層或更高層章節補足，但允許子章節。"""
    guide = (
        "### 桌面書籤工具驗收\n"
        "#source= noopener noreferrer Referer query 歷史同步 擴充套件 登入 反向代理 "
        "手動貼上 不自動重試 owner-controlled 未執行\n"
        f"{heading} 另一段說明\n2048\n"
    )
    (tmp_path / "OPERATIONS.md").write_text(guide, encoding="utf-8")
    monkeypatch.setitem(globals(), "PROJECT_ROOT", tmp_path)
    if reject:
        with pytest.raises(AssertionError):
            test_operations_documents_bookmarklet_limits()
    else:
        test_operations_documents_bookmarklet_limits()


def test_folder_download_guidance_preserves_browser_and_stream_boundaries() -> None:
    """確保 operator 不誤將資料夾進度、fallback 或自動化視為真機完成保證。"""
    guide = (PROJECT_ROOT / "OPERATIONS.md").read_text(encoding="utf-8")
    section = guide.partition("### 資料夾下載與手機驗收")[2].partition("\n## ")[0]
    for text in (
        "HTTPS",
        "localhost",
        "能力",
        "Firefox",
        "Edge",
        "背景",
        "鎖屏",
        "HEAD",
        "GET",
        "close",
        "空白",
        "已中斷",
        "未處理數等於已中斷加未開始",
        "不自動刪除",
        "單檔下載或檢視確認失效的項目會從重選候選排除",
        "不覆寫",
        "權限",
        "取消",
        "不保存",
        "不自動重試",
        "原生",
        "單檔百分比",
        "未執行",
        "替身",
        "真實 HTTP",
    ):
        assert text in section


def test_alpine_runtime_remediation_documents_exact_build_and_revalidation() -> None:
    """核對操作指南的 runtime 修補 pins 與新映像必須重新驗證的邊界。"""
    guide = (PROJECT_ROOT / "OPERATIONS.md").read_text(encoding="utf-8")
    dockerfile = (PROJECT_ROOT / "Dockerfile").read_text(encoding="utf-8")
    for pin in (
        "pcre2=10.49-r0",
        "brotli-libs=1.2.1-r0",
        "krb5-libs=1.22.3-r0",
        "libexpat=2.10.0-r0",
        "libx11=1.8.14-r0",
        "musl=1.2.6-r3",
        "musl-utils=1.2.6-r3",
        "zlib=1.4-r0",
    ):
        assert pin in guide
        assert pin in dockerfile
    assert "FFmpeg `8.1.3-r0`" in guide
    assert "不得沿用修補前" in guide
    section = guide.partition("### Alpine runtime 修補與版本核對")[2].partition("\n## ")[0]
    assert "](#升級與-rollback)" in section


def test_story_user_resolution_guidance_matches_production_command() -> None:
    """確認 Story 解析說明與正式命令一致、不寫死套件版本，且保留單次擷取限制。"""
    from sns_media_list.extractor.gallery_dl import build_gallery_command

    guide = (PROJECT_ROOT / "OPERATIONS.md").read_text(encoding="utf-8")
    section = guide.partition("## Instagram extractor 相容性排查")[2].partition("\n## ")[0]
    command = build_gallery_command(
        "https://www.instagram.com/stories/example.user/1234567890/",
        target_kind="story",
        proxy_url="http://127.0.0.1:8765",
    )
    assert not any("user-strategy" in arg for arg in command)
    assert "pinned `gallery-dl`" in section
    assert "`pyproject.toml`" in section
    assert re.search(r"\d+\.\d+\.\d+", section) is None
    assert "extractor.instagram.user-strategy" not in section
    assert "已由上游移除" in section
    assert "profile_id" in section
    assert "PolarisProfilePageContentQuery" in section
    assert "不是第二次擷取" in section
    assert "總期限" in section


def test_graphql_static_host_guidance_covers_authenticated_posts() -> None:
    """靜態資源說明須涵蓋登入後的貼文與 Reel，不讓維運者誤以為只影響 Story。"""
    guide = (PROJECT_ROOT / "OPERATIONS.md").read_text(encoding="utf-8")
    section = guide.partition("### Instagram GraphQL 靜態資源與 CONNECT proxy")[2]
    section = section.partition("\n## ")[0]
    for text in ("已登入", "貼文", "Reel", "匿名", "static.cdninstagram.com", "CONNECT 403"):
        assert text in section, text


def test_development_commands_use_locked_dev_environment() -> None:
    """腳本指令一律鎖定依賴，避免全新環境缺少開發套件或意外改寫鎖檔。"""
    guide = (PROJECT_ROOT / "OPERATIONS.md").read_text(encoding="utf-8")
    assert re.findall(r"uv run (?!--locked )[^\n`]*", guide) == []


def test_original_view_policy_keeps_security_boundaries() -> None:
    """檢視政策改為條列後，授權、格式、Range、資源與日誌限制都必須保留。"""
    guide = (PROJECT_ROOT / "OPERATIONS.md").read_text(encoding="utf-8")
    section = guide.partition("## 原始媒體檢視政策")[2].partition("\n## ")[0]
    for text in (
        "不刷新 TTL",
        "不連外",
        "404",
        "410",
        "JPEG、PNG、GIF、WebP、MP4、WebM",
        "512 bytes",
        "signature",
        "FFmpeg",
        "128 ASCII bytes",
        "416 view_range_not_satisfiable",
        "bytes */N",
        "502 upstream_media_invalid",
        "nosniff",
        "no-store",
        "no-referrer",
        "CSP",
        "ETag",
        "caller Range",
        "不重試",
        "429",
        "--no-access-log",
        "不記為",
    ):
        assert text in section, text


def test_story_user_not_found_guidance_distinguishes_account_from_media() -> None:
    """驗證兩份操作入口均區分帳號解析與內容失效，不過度推論 Cookie 狀態。"""
    for name in ("README.md", "OPERATIONS.md"):
        guide = (PROJECT_ROOT / name).read_text(encoding="utf-8")
        assert "Requested user could not be found" in guide
        assert "帳號解析" in guide
        assert "extraction_failed" in guide
        assert "502" in guide
        assert "不能證明" in guide


def test_story_recovery_evidence_keeps_synthetic_and_live_results_separate() -> None:
    """確認 Story 恢復驗收不把合成結果、placeholder 或開始下載當成完整落盤。"""
    guide = (PROJECT_ROOT / "OPERATIONS.md").read_text(encoding="utf-8")
    assert "test_pinned_story_user_resolution_downloads_exact_media_over_real_http" in guide
    assert "實際恢復未確認" in guide
    assert "placeholder 是正常" in guide
    assert "不代表瀏覽器落盤" in guide


def test_operations_documents_mcp_settings_and_real_override_rollback() -> None:
    """所有 MCP 設定、allowlist、POST budget 與可用 rollback 都有操作說明。"""
    guide = (PROJECT_ROOT / "OPERATIONS.md").read_text()
    section = guide.partition("## MCP 部署")[2].partition("\n## ")[0]
    for text in (
        "SNS_MEDIA_MCP_ENABLED",
        "SNS_MEDIA_MCP_MAX_REQUEST_BODY_BYTES",
        "SNS_MEDIA_MCP_ALLOWED_HOSTS",
        "SNS_MEDIA_MCP_ALLOWED_ORIGINS",
        "SNS_MEDIA_PUBLIC_BASE_URL",
        "canonical external origin",
        "192.168.50.14:8000",
        "deployment-owned override",
        "公開 URL path prefix 不受支援",
        "REST API 一律保留相對連結",
        "三者不互相推導",
        "不新增 public origin、media URL 或 token 日誌",
        "32",
        "Host",
        "Origin",
        "421",
        "403",
        "10 個 MCP POST",
        "initialize",
        "scripts/mcp_smoke.py",
        "docker-compose.mcp.yaml",
        "rollback",
        "Cookie",
        "相同 project",
        "session",
        "固定",
    ):
        assert text in section


def test_operations_guide_preserves_translated_safety_and_commands() -> None:
    """Verify translated operator guidance retains critical deployment contracts."""
    guide = (PROJECT_ROOT / "OPERATIONS.md").read_text(encoding="utf-8")

    for required_text in (
        "# SNS Media List 操作指南",
        "## 部署",
        "## 升級與 rollback",
        "### 私有 reverse proxy 與日誌遮蔽",
        "### Trusted proxy",
        "## 支援範圍與 Story 清單",
        "## 故障排除",
        "## 自動化檢查",
        "## 人工 smoke 驗證",
        "docker compose build --pull",
        "127.0.0.1:${SNS_MEDIA_HOST_PORT:-8000}:8000",
        "SNS_MEDIA_EXTRACTION_BODY_LIMIT_BYTES",
        "SNS_MEDIA_RATE_LIMIT_EXTRACTION_ATTEMPTS",
        "SNS_MEDIA_GENERATED_PREVIEWS_ENABLED",
        "no-new-privileges",
        "scripts/security_gate.py",
        "vulnerability-exceptions.json",
        "generated preview",
        "access_log off",
        "SNS_MEDIA_TRUSTED_PROXY_CIDRS",
        "deploy/nginx/sns-media-list.conf",
        "uv run --locked --extra dev python scripts/container_smoke.py",
        "uv run --locked --extra dev python scripts/check_nginx_config.py",
        "--instagram-image",
        "不會接受平台 Cookie 或 credentials",
        "不得記錄 token-bearing application path",
    ):
        assert required_text in guide


def test_operations_guide_documents_story_scope_and_trusted_session_risk() -> None:
    """確認單則與清單的邊界、空結果及共用工作階段風險明確。"""
    guide = (PROJECT_ROOT / "OPERATIONS.md").read_text(encoding="utf-8")
    cookie_section = guide.partition("## 平台 Cookie 掛載、輪替與撤銷")[2].partition("\n## ")[0]
    anonymous_section = guide.partition("## 支援範圍與 Story 清單")[2].partition("\n## ")[0]

    assert "`/stories/<username>/<numeric-media-id>/`" in anonymous_section
    assert "best effort" in anonymous_section
    assert "`/stories/<username>/`" in anonymous_section
    for text in ("20", "不截斷", "單次", "media_id", "story_unavailable", "reel ID"):
        assert text in anonymous_section
    assert "Highlights" in anonymous_section

    assert re.search(r"任何.*服務使用者.*間接使用.*operator.*Instagram.*X", cookie_section)
    for audience in ("私人", "Close Friends", "受眾限定"):
        assert audience in cookie_section
    assert "可信網路" in cookie_section
    assert re.search(r"低權限.*專用帳號", cookie_section)


def test_operations_guide_documents_cookie_lifecycle_and_story_error_split() -> None:
    """驗證 Cookie lifecycle 與 Story 錯誤診斷分類文件。"""
    guide = (PROJECT_ROOT / "OPERATIONS.md").read_text(encoding="utf-8")
    cookie_section = guide.partition("## 平台 Cookie 掛載、輪替與撤銷")[2].partition("\n## ")[0]
    diagnostics = guide.partition("## Instagram Story 擷取診斷")[2].partition("\n## ")[0]
    troubleshooting = guide.partition("## 故障排除")[2].partition("\n## ")[0]

    assert re.search(r"新.*extractor process.*(?:立即|重新)讀取", cookie_section)
    assert re.search(r"短效 token.*不含 Cookie", cookie_section)
    assert "到期" in cookie_section
    assert "重新啟動" in cookie_section
    assert re.search(r"CDN.*(?:不會|不得).*Cookie", cookie_section)

    session_failure = re.search(
        r"^\| `platform_authentication_failed`[^\n]+$", diagnostics, re.MULTILINE
    )
    story_auth_required = re.search(r"^\| `story_auth_required`[^\n]+$", diagnostics, re.MULTILINE)
    story_unavailable = re.search(r"^\| `story_unavailable`[^\n]+$", diagnostics, re.MULTILINE)
    ambiguous_refusal = re.search(r"^\| `extraction_failed`[^\n]+$", diagnostics, re.MULTILINE)
    assert session_failure is not None
    assert story_auth_required is not None
    assert story_unavailable is not None
    assert ambiguous_refusal is not None

    assert "503" in session_failure.group()
    assert "明確" in session_failure.group()
    for diagnostic in ("AuthRequired", "AuthenticationError", "invalid/expired", "challenge"):
        assert diagnostic in session_failure.group()

    assert "403" in story_auth_required.group()
    assert "未配置" in story_auth_required.group()
    assert "404" in story_unavailable.group()
    assert "過期" in story_unavailable.group()
    assert "429" in diagnostics and "504" in diagnostics and "502" in diagnostics
    assert "401/403" in ambiguous_refusal.group()
    assert "系統不細分實際原因" in diagnostics
    assert "配置 Cookie 本身不表示 session 已驗證有效" in diagnostics
    for diagnostic_field in (
        "extractor_diagnostic_source",
        "extractor_error_type",
        "extractor_exit_code",
        "extractor_http_statuses",
    ):
        assert f"`{diagnostic_field}`" in diagnostics
    for error_type in (
        "auth_required",
        "authentication_error",
        "authorization_error",
        "not_found",
        "http_error",
        "challenge_error",
        "extraction_error",
        "no_extractor",
    ):
        assert f"`{error_type}`" in diagnostics
    assert "Stderr 沒有結構化 type，固定為 `unknown`" in diagnostics
    assert "最多保留最小 8 個" in diagnostics
    assert "upstream HTTP failure" in diagnostics
    assert "本服務回傳的 HTTP 502" in diagnostics
    assert '"extractor_http_statuses":[500]' in diagnostics
    assert "docker compose logs --no-log-prefix --since 10m app" in diagnostics
    assert "--no-access-log" in diagnostics
    assert "extraction_failed" in diagnostics

    for stage in (
        "extractor_start",
        "extractor_timeout",
        "extractor_output_limit",
        "extractor_io",
        "extractor_process_unclassified",
        "extractor_invalid_output",
        "extractor_empty_output",
        "extractor_no_media",
        "extractor_platform_error",
        "unknown",
    ):
        assert f"`{stage}`" in diagnostics
    for required_text in (
        "`reason_code`",
        "`failure_stage`",
        "literal `[]`",
        "零 bytes",
        "成功退出",
        "uv run --locked --extra dev python scripts/verify_gallery_contract.py",
        "CONNECT proxy",
        "raw stderr／stdout",
    ):
        assert required_text in diagnostics

    assert "anonymous retry" in troubleshooting
    assert re.search(r"不暴露.*session.*細節", troubleshooting)


def test_operations_guide_documents_instagram_extractor_compatibility() -> None:
    """驗證通用相容性排錯、版本來源與 candidate gate，不綁定歷史升級紀錄。"""
    guide = (PROJECT_ROOT / "OPERATIONS.md").read_text(encoding="utf-8")
    assert "## Instagram extractor 相容性排查" in guide
    compatibility = guide.partition("## Instagram extractor 相容性排查")[2].partition("\n## ")[0]

    for required_text in (
        "零退出",
        "source pin",
        "service app is not running",
        "#既有部署與停止",
        "docker inspect --format",
        "docker logs --since 10m '<container>'",
        "git rev-parse HEAD",
        "git status --short",
        "docker image inspect --format",
        "Cookie 檔案存在、同步、格式／權限檢查通過",
        "gallery-dl --version",
        "`uv run --locked --extra dev python scripts/verify_gallery_contract.py`",
        "`pyproject.toml`",
        "`uv.lock`",
        "`Dockerfile`",
        "release notes",
        "Deterministic fake-extractor／container",
        "owner-controlled live Story 重試",
        "classifier",
        "#升級與-rollback",
        "#自動化檢查",
    ):
        assert required_text in compatibility

    existing_deployment = guide.partition("### 既有部署與停止")[2].partition("\n## ")[0]
    for required_text in (
        "service app is not running",
        "com.docker.compose.project",
        "com.docker.compose.service",
        "docker ps --filter label=com.docker.compose.service=app",
    ):
        assert required_text in existing_deployment

    assert compatibility.index("gallery-dl --version") < compatibility.index(
        "verify_gallery_contract.py"
    )
    assert compatibility.index("verify_gallery_contract.py") < compatibility.index("release notes")
    assert compatibility.index("release notes") < compatibility.index("candidate image")

    upgrade = guide.partition("## 升級與 rollback")[2].partition("\n## ")[0]
    checks = guide.partition("## 自動化檢查")[2].partition("\n## ")[0]
    for required_text in ("唯一 tag", "image ID／digest", "不可變", "rollback reference"):
        assert required_text in upgrade
    assert "另一個 smoke image 通過不能代替 candidate 驗證" in upgrade
    for required_text in (
        "uv run --locked --extra dev python scripts/security_gate.py --image",
        "HIGH／CRITICAL",
        "vulnerability-exceptions.json",
        "每次專用 image tag",
    ):
        assert required_text in checks


def test_operations_guide_documents_limited_story_video_compatibility() -> None:
    """驗證 Story video mode 與同筆來源轉換不擴大既有安全邊界。"""
    guide = (PROJECT_ROOT / "OPERATIONS.md").read_text(encoding="utf-8")
    compatibility = guide.partition("## Instagram extractor 相容性排查")[2].partition("\n## ")[0]

    for required_text in (
        "目前 pinned `gallery-dl`",
        "不強制 `extractor.instagram.videos=merged`",
        "Instagram Post／Reel 繼續使用 merged",
        "同一 URL media record 的 top-level 非空 `video_url`",
        "`ytdl:` pseudo URL",
        "不是安全授權",
        "HTTPS URL 形狀檢查",
        "DNS A／AAAA",
        "fail closed",
        "不 unwrap `ytdl:`",
        "不新增 generic downloader 或 retry",
        "不表示所有 `KeyError: 'width'` 或 HTTP 403 都由相同原因造成",
    ):
        assert required_text in compatibility


def test_operations_guide_documents_ephemeral_story_smoke_safety() -> None:
    """Verify live Story smoke input and output remain ephemeral and secret-safe."""
    guide = (PROJECT_ROOT / "OPERATIONS.md").read_text(encoding="utf-8")
    smoke_section = guide.partition("## 人工 smoke 驗證")[2].partition("\n## ")[0]

    assert re.search(r"owner-controlled.*Story URL.*當下有效", smoke_section)
    for destination in ("repository", "CI", "log", "shell command history"):
        assert destination in smoke_section
    assert "24 小時" in smoke_section
    assert "release gate" in smoke_section
    assert re.search(r"case label.*status.*item count.*outcome", smoke_section)
    for secret in ("URL", "token", "Cookie"):
        assert re.search(rf"不得記錄[^。\n]*{secret}", smoke_section)


def test_operations_guide_documents_optional_story_file_workflow() -> None:
    """Verify the optional Story smoke file is private, ephemeral, and non-CI."""
    guide = (PROJECT_ROOT / "OPERATIONS.md").read_text(encoding="utf-8")
    smoke_section = guide.partition("## 人工 smoke 驗證")[2].partition("\n## ")[0]

    for required_text in (
        "mktemp /tmp/",
        "chmod 600",
        "read -r",
        "trap",
        "rm -f",
        "--instagram-story-file",
        "選用",
        "CI",
        "release gate",
    ):
        assert required_text in smoke_section
    assert re.search(r"repository.*(?:外|之外)", smoke_section)
    assert "尚未提供 Story 參數" not in smoke_section
    assert re.search(r"--instagram-story(?:[ =]|$)", smoke_section) is None


def test_operations_guide_keeps_batch_ui_within_existing_limits() -> None:
    """驗證操作文件不把前端批次功能誤導為提高伺服器併發的理由。"""
    guide = (PROJECT_ROOT / "OPERATIONS.md").read_text(encoding="utf-8")

    for required_text in (
        "batch UI 不會改變 `SNS_MEDIA_MAX_EXTRACTIONS`",
        "不是 server job queue",
        "現有 download limits 與 rate limit",
        "不得因 UI 批次功能任意提高 concurrency",
        "已開始下載",
        "不代表瀏覽器或 OS 已完成檔案保存",
    ):
        assert required_text in guide


def test_operations_documents_media_ttl_header_estimate_and_proxy() -> None:
    """操作指南說明剩餘秒數標頭的單位、估算限制與代理相容性。"""
    guide = (PROJECT_ROOT / "OPERATIONS.md").read_text(encoding="utf-8")
    section = guide.partition("### 擷取與短效 token")[2].partition("\n### ")[0]
    for text in (
        "X-SNS-Media-TTL-Seconds",
        "整秒",
        "向下取整",
        "0–3600",
        "預估",
        "重啟",
        "CDN",
        "移除",
        "不刷新",
        "MCP",
    ):
        assert text in section, text


def test_offline_failure_summary_example_reproduces_documented_output() -> None:
    """操作指南的合成輸入範例實際執行後，輸出須與文件中的預期結果完全一致。"""
    import subprocess
    import sys

    guide = (PROJECT_ROOT / "OPERATIONS.md").read_text(encoding="utf-8")
    section = guide.partition("### 離線擷取失敗摘要")[2].partition("\n## ")[0]
    assert "docker compose logs --no-log-prefix" in section
    assert "scripts/summarize_extraction_failures.py" in section
    assert "不代表服務正常" in section
    for text in (
        "逐行",
        "不保留原始行",
        "不隨輸入筆數增加",
        "不含換行",
        "服務已正規化的 `unknown`",
        "`mcp_extraction_failed`",
    ):
        assert text in section, text
    command = re.search(r"```bash\n(printf .*?)\n```", section, re.DOTALL)
    expected = re.search(r"```text\n(.*?)```", section, re.DOTALL)
    assert command is not None and expected is not None
    lines = re.findall(r"^\s*'([^']*)'", command.group(1), re.MULTILINE)
    assert len(lines) == 5
    result = subprocess.run(
        [sys.executable, str(PROJECT_ROOT / "scripts/summarize_extraction_failures.py")],
        input=("\n".join(lines) + "\n").encode(),
        capture_output=True,
        check=True,
    )
    assert result.stdout.decode() == expected.group(1)
    assert result.stderr == b""


def test_media_benchmark_section_documents_prerequisites_and_command() -> None:
    """媒體資源基準段落須列出前置條件、五個案例與可直接執行的單案指令。"""
    guide = (PROJECT_ROOT / "OPERATIONS.md").read_text(encoding="utf-8")
    section = guide.partition("## 媒體資源基準")[2].partition("\n## ")[0]
    for text in (
        "Linux",
        "playwright install chromium",
        "同一主機",
        "先預熱一輪，再取五輪有效樣本",
        "不寫出報告",
        "不含 token",
        "不調整正式服務參數",
    ):
        assert text in section, text
    for case in ("first_preview", "story_list", "group_switch", "video_stream", "analyze_clear"):
        assert f"`{case}`" in section, case
    assert "scripts/benchmark_media_resources.py run" in section
    assert "--case first_preview --output" in section


def test_media_benchmark_comparison_documents_retest_and_limits() -> None:
    """比較段落須說明退出碼、無法比較條件、20% 待複測門檻、同機複測與量測限制。"""
    guide = (PROJECT_ROOT / "OPERATIONS.md").read_text(encoding="utf-8")
    section = guide.partition("### 比較與複測")[2].partition("\n## ")[0]
    for text in (
        "scripts/benchmark_media_resources.py compare",
        "`0`",
        "`1`",
        "`2`",
        "無法比較",
        "超過 20%",
        "+30.0%",
        "只列絕對差",
        "同一主機重跑",
        "預熱 1 輪、樣本 5 筆",
        "不要補填數值",
        "不要求其餘四案",
        "不會自動修改正式併發",
        "10 ms",
        "100 ms",
    ):
        assert text in section, text


def test_operations_guide_documents_gallery_upgrade_validation() -> None:
    """升級說明涵蓋查詢、對照、候選映像與回退，且所列指令與工具實際介面一致。"""
    guide = (PROJECT_ROOT / "OPERATIONS.md").read_text(encoding="utf-8")
    section = guide.partition("### gallery-dl 新版檢查與雙版本對照")[2].partition("\n### ")[0]
    for required_text in (
        "scripts/check_gallery_release.py",
        "--index-file",
        "無法確認",
        "scripts.compare_gallery_versions",
        "--candidate",
        "release notes",
        "LICENSES/gallery-dl.txt",
        "image ID",
        "scripts/security_gate.py --image",
        "回退",
        "不可部署",
        "ABI 與平台標籤",
        "須先提交才會生效",
        "未執行",
        "改善仍須審閱",
        '"decision": "incompatible"',
        "退出碼",
        "不要貼到議題",
    ):
        assert required_text in section
    for script, options in (
        ("check_gallery_release.py", ("--index-file",)),
        ("compare_gallery_versions.py", ("--candidate", "--output")),
        ("security_gate.py", ("--image",)),
    ):
        source = (PROJECT_ROOT / "scripts" / script).read_text(encoding="utf-8")
        assert all(f'"{option}"' in source for option in options)


def load_client_example() -> tuple[dict[str, Any], dict[str, Any]]:
    """取出操作指南的 Client 範例程式與合成結果，確保文件內容可直接執行。"""
    guide = (PROJECT_ROOT / "OPERATIONS.md").read_text(encoding="utf-8")
    section = guide.partition("### Client 端解讀結果")[2].partition("\n### ")[0]
    code = re.search(r"```python\n(.*?)```", section, re.DOTALL)
    sample = re.search(r"```json\n(.*?)```", section, re.DOTALL)
    assert code is not None and sample is not None
    namespace: dict[str, Any] = {}
    exec(compile(code.group(1), "OPERATIONS.md", "exec"), namespace)
    return namespace, json.loads(sample.group(1))


def tool_result(payload: dict[str, Any], *, is_error: bool = False) -> SimpleNamespace:
    """建立與 SDK 結果相同介面的最小物件。"""
    text = json.dumps(payload, ensure_ascii=False)
    return SimpleNamespace(is_error=is_error, content=[SimpleNamespace(text=text)])


def test_client_example_summarizes_mixed_media_without_links() -> None:
    """混合媒體範例得到圖片一、影片一、可下載二、不可用一，保留原序且不含連結。"""
    namespace, sample = load_client_example()
    summary = namespace["summarize"](tool_result(sample))
    assert summary == {
        "image": 1,
        "video": 1,
        "downloadable": 2,
        "unavailable": 1,
        "without_preview": 2,
        "order": ["image", "video"],
    }
    assert "/api/media/" not in json.dumps(summary)
    guide = (PROJECT_ROOT / "OPERATIONS.md").read_text(encoding="utf-8")
    assert json.dumps(summary) in guide
    error = tool_result({"code": "extraction_limit_exceeded", "message": "x"}, is_error=True)
    assert namespace["summarize"](error) == {"error": "extraction_limit_exceeded"}


def test_client_example_resolves_only_trusted_links() -> None:
    """相對連結須明確提供服務入口，絕對連結原樣沿用，不從其他來源推導主機。"""
    resolve = load_client_example()[0]["resolve_link"]
    path = "/api/media/example/download"
    assert resolve(path, "http://127.0.0.1:8000") == f"http://127.0.0.1:8000{path}"
    assert resolve(path, "http://127.0.0.1:8000/") == f"http://127.0.0.1:8000{path}"
    absolute = f"https://media.example.com{path}"
    assert resolve(absolute, None) == absolute
    assert resolve(None, "http://127.0.0.1:8000") is None
    for link, origin in ((path, None), ("//evil.example/x", "http://127.0.0.1:8000")):
        with pytest.raises(ValueError):
            resolve(link, origin)


@pytest.mark.parametrize("base", [None, "https://public.example"])
async def test_client_example_reads_real_tool_results(base: str | None) -> None:
    """文件範例可直接處理正式工具結果，X 動畫計為影片，不可用項目分列。"""

    class MixedExtractor(FakeExtractor):
        """在圖片與動畫之後附上一個無法直接下載的項目。"""

        async def extract(self, target: ValidatedExtractionTarget) -> list[dict[str, object]]:
            """將最後一項標為非漸進式，沿用正式正規化判定。"""
            records = await super().extract(target)
            records[-1]["progressive"] = False
            return records

    settings = Settings(public_base_url=base)
    service, _ = make_service(
        settings=settings,
        extractor=MixedExtractor(media_types=("image", "animated_gif", "video"), preview=False),
    )
    limiter = RequestLimiter(max_extractions=1, max_downloads=1)
    result = await execute_tool(
        ExtractionCoordinator(service, limiter=limiter),
        {"url": X_URL},
        public_base_url=base,
    )
    namespace, _ = load_client_example()
    summary = namespace["summarize"](result)
    assert (summary["image"], summary["video"]) == (1, 1)
    assert (summary["downloadable"], summary["unavailable"]) == (2, 1)
    assert summary["order"] == ["image", "video"]
    assert json.loads(result.content[0].text) == result.structured_content
    link = result.structured_content["media"][0]["download_url"]
    resolved = namespace["resolve_link"](link, "http://127.0.0.1:8000")
    assert resolved.startswith(f"{base or 'http://127.0.0.1:8000'}/api/media/")


def test_operations_client_section_covers_expiry_and_codes() -> None:
    """說明失效後由使用者決定重新擷取、不假定期限，並建議依 code 分流。"""
    guide = (PROJECT_ROOT / "OPERATIONS.md").read_text(encoding="utf-8")
    section = guide.partition("### Client 端解讀結果")[2].partition("\n### ")[0]
    for text in ("404", "410", "重新擷取", "使用者決定", "依 `code`", "不代表下載失敗", "不要記錄"):
        assert text in section, text
    limit = section.partition("`extraction_limit_exceeded`")[2].partition("。")[0]
    assert "Story 清單" in limit and "單則連結" in limit
    assert "單篇" in limit and "服務管理者" in limit
    assert re.search(r"\d+\s*(?:秒|分鐘|小時)", section) is None
