"""以合成標準輸入驗證管理者離線擷取失敗摘要：只計固定分類，不回顯任何輸入原文。"""

import json
import re
import subprocess
import sys
from pathlib import Path

from tests.test_operations_docs import _github_heading_anchors

PROJECT_ROOT = Path(__file__).parents[1]
SCRIPT = PROJECT_ROOT / "scripts" / "summarize_extraction_failures.py"
SENTINELS = (
    "https://www.instagram.com/stories/example.user/1234567890/",
    "PRIVATE_SENTINEL",
    "sessionid=FAKE",
    "0123456789abcdef0123456789abcdef",
)


def failure(**fields: object) -> str:
    """建立一行合成的 extraction_failed 事件，可覆寫或以 None 移除欄位。"""
    event: dict[str, object] = {
        "event": "extraction_failed",
        "request_id": "0123456789abcdef0123456789abcdef",
        "platform": "instagram",
        "outcome": "failed",
        "duration_ms": 12.5,
        "reason_code": "story_unavailable",
        "failure_stage": "extractor_platform_error",
    }
    for key, value in fields.items():
        if value is None:
            event.pop(key, None)
        else:
            event[key] = value
    return json.dumps(event)


def run(data: bytes) -> subprocess.CompletedProcess[bytes]:
    """以位元組標準輸入執行工具並回傳原始輸出。"""
    return subprocess.run(
        [sys.executable, str(SCRIPT)], input=data, capture_output=True, check=False
    )


def summarize(lines: list[str] | bytes) -> tuple[str, str]:
    """執行工具、確認成功結束，回傳標準輸出與錯誤輸出。"""
    data = lines if isinstance(lines, bytes) else ("\n".join(lines) + "\n").encode()
    result = run(data)
    assert result.returncode == 0
    return result.stdout.decode(), result.stderr.decode()


def row(stdout: str, count: int, platform: str, reason: str, stage: str) -> bool:
    """判斷輸出是否包含指定分類組合與筆數的一列。"""
    pattern = rf"^\s*{count}\s+{re.escape(platform)}\s+{re.escape(reason)}\s+{re.escape(stage)}\s*$"
    return re.search(pattern, stdout, re.MULTILINE) is not None


def test_mixed_input_counts_fixed_combinations() -> None:
    """兩筆同類計二、缺少階段獨列、成功不計、格式錯誤只計跳過。"""
    stdout, stderr = summarize(
        [
            failure(),
            failure(),
            json.dumps({"event": "extraction_complete", "outcome": "success", "item_count": 2}),
            failure(platform="x", reason_code="extraction_failed", failure_stage=None),
            "{not json PRIVATE_SENTINEL",
        ]
    )
    assert "擷取失敗事件：3" in stdout
    assert "略過：格式錯誤 1、超長 0" in stdout
    assert row(stdout, 2, "instagram", "story_unavailable", "extractor_platform_error")
    assert row(stdout, 1, "x", "extraction_failed", "（未提供）")
    assert "extraction_complete" not in stdout
    assert stderr == ""


def test_unknown_values_are_bucketed_without_echo() -> None:
    """夾帶網址或敏感字串的分類值固定歸入未知，輸出與錯誤輸出都不含原字串。"""
    stdout, stderr = summarize(
        [
            failure(
                platform=SENTINELS[0],
                reason_code="PRIVATE_SENTINEL",
                failure_stage="sessionid=FAKE",
            ),
            failure(platform=None, reason_code=None),
            failure(platform=123, reason_code=["x"], failure_stage={"a": 1}),
        ]
    )
    assert row(stdout, 2, "（未知）", "（未知）", "（未知）")
    assert row(stdout, 1, "（未提供）", "（未提供）", "extractor_platform_error")
    assert "未知或缺漏值：平台 3、原因 3、階段 2" in stdout
    for sentinel in SENTINELS:
        assert sentinel not in stdout
        assert sentinel not in stderr


def test_oversized_and_corrupt_lines_are_skipped_entirely() -> None:
    """超長行完整略過（含其後半段），損壞 UTF-8 與非物件 JSON 計為格式錯誤。"""
    oversized = failure(reason_code="x" * 20000 + "PRIVATE_SENTINEL").encode()
    data = (
        b"\n".join(
            [
                oversized,
                b"\xff\xfe PRIVATE_SENTINEL",
                b"[1, 2]",
                b"42",
                b"",
                failure().encode(),
            ]
        )
        + b"\n"
    )
    stdout, stderr = summarize(data)
    assert "擷取失敗事件：1" in stdout
    assert "略過：格式錯誤 3、超長 1" in stdout
    assert "PRIVATE_SENTINEL" not in stdout + stderr


def test_last_line_without_newline_is_counted() -> None:
    """最後一行沒有換行仍正常計入。"""
    stdout, _stderr = summarize(failure().encode())
    assert "擷取失敗事件：1" in stdout


def test_zero_samples_never_claim_service_is_healthy() -> None:
    """沒有失敗事件時明確說明零樣本不代表服務正常。"""
    stdout, stderr = summarize([json.dumps({"event": "extraction_complete"})])
    assert "擷取失敗事件：0" in stdout
    assert "不代表服務正常" in stdout
    assert stderr == ""


def test_guidance_maps_present_categories_to_operations_sections() -> None:
    """只列出輸入出現的類型，每條指引都連到 OPERATIONS 中實際存在的段落。"""
    stdout, _stderr = summarize(
        [
            failure(failure_stage="extractor_start", reason_code="extraction_failed"),
            failure(failure_stage="extractor_invalid_output", reason_code="extraction_failed"),
            failure(reason_code="platform_authentication_failed"),
            failure(reason_code="upstream_rate_limited"),
        ]
    )
    guide = (PROJECT_ROOT / "OPERATIONS.md").read_text(encoding="utf-8")
    anchors = _github_heading_anchors(guide) | set(re.findall(r'<a id="([^"]+)"></a>', guide))
    links = re.findall(r"OPERATIONS\.md#(\S+)", stdout)
    assert links
    assert set(links) <= anchors
    assert "extractor_start" in stdout.partition("排查方向")[2]
    assert "extractor_timeout" not in stdout.partition("排查方向")[2]
    assert "platform_authentication_failed" in stdout.partition("排查方向")[2]


def test_every_whitelisted_value_has_guidance() -> None:
    """每個已知原因與階段都有固定排查對照，避免新增分類時漏列。"""
    from sns_media_list.errors import FAILURE_STAGES
    from sns_media_list.logging_config import EXTRACTION_REASON_CODES

    lines = [failure(reason_code=code) for code in sorted(EXTRACTION_REASON_CODES)]
    lines += [failure(failure_stage=stage) for stage in sorted(FAILURE_STAGES)]
    stdout, _stderr = summarize(lines)
    guidance = stdout.partition("排查方向")[2]
    for value in (*EXTRACTION_REASON_CODES, *FAILURE_STAGES):
        assert re.search(rf"^- {value}：", guidance, re.MULTILINE), value
