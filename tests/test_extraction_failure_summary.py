"""以合成標準輸入驗證管理者離線擷取失敗摘要：只計固定分類，不回顯任何輸入原文。"""

import importlib.util
import io
import json
import re
import subprocess
import sys
import tracemalloc
from pathlib import Path
from types import ModuleType
from typing import Any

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


def load_module() -> ModuleType:
    """以檔案路徑載入摘要工具模組，供同程序觀察讀取順序。"""
    spec = importlib.util.spec_from_file_location("summarize_extraction_failures", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class RecordingStream:
    """依序提供預先準備的行，並把每次讀取記入共用事件清單。"""

    def __init__(self, lines: list[bytes], events: list[str]) -> None:
        """保存待提供的行與事件紀錄。"""
        self.lines = list(lines)
        self.events = events

    def readline(self, _limit: int = -1) -> bytes:
        """記錄一次讀取並回傳下一行；讀完回傳空位元組。"""
        self.events.append("read")
        return self.lines.pop(0) if self.lines else b""


def test_each_line_is_classified_before_reading_the_next(monkeypatch: Any) -> None:
    """逐行消費：每讀一行即完成分類，不先讀完整份輸入。"""
    module = load_module()
    events: list[str] = []
    original = module.json.loads

    def recording_loads(text: str) -> object:
        """記錄解析時機後交給原本的 json.loads。"""
        events.append("parse")
        return original(text)

    monkeypatch.setattr(module.json, "loads", recording_loads)
    lines = [(failure() + "\n").encode() for _ in range(3)]
    out = io.StringIO()
    module.summarize(RecordingStream(lines, events), out)
    assert events == ["read", "parse", "read", "parse", "read", "parse", "read"]
    assert "擷取失敗事件：3" in out.getvalue()


def padded(length: int) -> bytes:
    """建立內容恰為指定位元組數（不含換行）的合法失敗事件行。"""
    base = failure().encode()
    return base + b" " * (length - len(base))


def test_line_length_boundary_and_oversized_tail() -> None:
    """恰為上限的行正常計入；超過一位元組即整行略過，看似合法的尾段不計，下一行照常統計。"""
    tail = failure(reason_code="upstream_rate_limited").encode()
    data = b"\n".join(
        [
            padded(16384),
            padded(16385),
            b"x" * 16384 + tail,
            failure(reason_code="capacity_exceeded").encode(),
            padded(16384),
        ]
    )
    stdout, stderr = summarize(data)
    assert "擷取失敗事件：3" in stdout
    assert "略過：格式錯誤 0、超長 2" in stdout
    assert "upstream_rate_limited" not in stdout
    assert row(stdout, 1, "instagram", "capacity_exceeded", "extractor_platform_error")
    assert stderr == ""


def test_oversized_last_line_without_newline_is_skipped_once() -> None:
    """沒有換行結尾的超長最後一行只計一次超長，不影響先前的統計。"""
    data = (failure() + "\n").encode() + b"y" * 40000
    stdout, _stderr = summarize(data)
    assert "擷取失敗事件：1" in stdout
    assert "略過：格式錯誤 0、超長 1" in stdout


class LazyEvents:
    """惰性逐行產生等長事件；每行都是新物件，排除預先建構輸入對量測的影響。"""

    def __init__(self, count: int) -> None:
        """設定要產生的事件行數。"""
        self.left = count
        self.line = (failure() + "\n").encode()

    def readline(self, _limit: int = -1) -> bytes:
        """每次產生一行新的位元組物件，用完回傳空位元組。"""
        if self.left == 0:
            return b""
        self.left -= 1
        return bytes(bytearray(self.line))


def test_peak_allocation_does_not_grow_with_event_count() -> None:
    """千筆與十萬筆的配置峰值相近，且計數精確。"""
    module = load_module()
    peaks: dict[int, int] = {}
    for count in (1_000, 100_000):
        out = io.StringIO()
        tracemalloc.start()
        module.summarize(LazyEvents(count), out)
        peaks[count] = tracemalloc.get_traced_memory()[1]
        tracemalloc.stop()
        assert f"擷取失敗事件：{count}" in out.getvalue()
    assert peaks[100_000] < peaks[1_000] + 64 * 1024
    assert peaks[100_000] < 256 * 1024


def test_unknown_stage_total_includes_server_normalized_value() -> None:
    """五筆階段依序為 unknown、非法值、缺漏、null、已知：未知或缺漏共四筆，明細仍可區分。"""
    lines = [
        failure(failure_stage="unknown"),
        failure(failure_stage="PRIVATE_SENTINEL"),
        failure(failure_stage=None),
        json.dumps({**json.loads(failure()), "failure_stage": None}),
        failure(failure_stage="extractor_timeout"),
    ]
    stdout, stderr = summarize(lines)
    assert "擷取失敗事件：5" in stdout
    assert "未知或缺漏值：平台 0、原因 0、階段 4" in stdout
    assert row(stdout, 1, "instagram", "story_unavailable", "unknown")
    assert row(stdout, 1, "instagram", "story_unavailable", "（未知）")
    assert row(stdout, 2, "instagram", "story_unavailable", "（未提供）")
    assert row(stdout, 1, "instagram", "story_unavailable", "extractor_timeout")
    guidance = stdout.partition("排查方向")[2]
    assert re.search(r"^- unknown：", guidance, re.MULTILINE)
    assert "PRIVATE_SENTINEL" not in stdout + stderr


def test_unresolved_totals_are_weighted_by_event_count() -> None:
    """同一分類的多筆事件依筆數加總，而非只算一種組合。"""
    stdout, _stderr = summarize([failure(failure_stage="unknown")] * 3 + [failure()])
    assert "未知或缺漏值：平台 0、原因 0、階段 3" in stdout
    assert row(stdout, 3, "instagram", "story_unavailable", "unknown")
