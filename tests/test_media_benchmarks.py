"""驗證本機媒體資源基準的合成負載、取樣清理與報告比較契約，不連線任何平台。"""

import asyncio
import importlib.util
import json
import os
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from fastapi.testclient import TestClient

from sns_media_list.url_validation import validate_post_url

PROJECT_ROOT = Path(__file__).parents[1]
SCRIPT = PROJECT_ROOT / "scripts" / "benchmark_media_resources.py"
MIB = 1024 * 1024


def load_module() -> ModuleType:
    """以檔案路徑載入量測工具，與 CLI 使用同一份定義；dataclass 需要模組已登記。"""
    if "benchmark_media_resources" in sys.modules:
        return sys.modules["benchmark_media_resources"]
    spec = importlib.util.spec_from_file_location("benchmark_media_resources", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["benchmark_media_resources"] = module
    spec.loader.exec_module(module)
    return module


@contextmanager
def server_environment(values: dict[str, str]) -> Iterator[None]:
    """暫時套用量測伺服器環境變數，結束後還原，避免影響其他測試。"""
    saved = {key: os.environ.get(key) for key in values}
    os.environ.update(values)
    try:
        yield
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def test_workloads_match_the_fixed_contract() -> None:
    """五種負載的來源數、媒體數、請求數與影片大小固定，參數變更須明示。"""
    workloads = load_module().WORKLOADS
    assert list(workloads) == [
        "first_preview",
        "story_list",
        "group_switch",
        "video_stream",
        "analyze_clear",
    ]
    expected = {
        "first_preview": (1, 1, 10, 10, 0),
        "story_list": (1, 1, 20, 20, 0),
        "group_switch": (5, 5, 10, 50, 0),
        "video_stream": (1, 1, 1, 0, 128 * MIB),
        "analyze_clear": (1, 30, 10, None, 0),
    }
    for name, workload in workloads.items():
        assert (
            len(workload.sources),
            workload.expected_extractions,
            workload.media_per_result,
            workload.expected_previews,
            workload.download_bytes,
        ) == expected[name], name
    assert workloads["analyze_clear"].rounds == 30
    assert workloads["analyze_clear"].settle_seconds == 2.0


def test_sources_are_synthetic_and_valid() -> None:
    """來源只用本機合成帳號，仍須通過正式網址驗證以走真實流程。"""
    for workload in load_module().WORKLOADS.values():
        for source in workload.sources:
            target = validate_post_url(source)
            assert "bench" in source
            assert target.platform == "instagram"
    story = load_module().WORKLOADS["story_list"].sources[0]
    assert validate_post_url(story).kind == "story_list"


@pytest.mark.parametrize("name", ["first_preview", "story_list", "group_switch", "video_stream"])
def test_server_returns_declared_media_and_preview_requests(name: str) -> None:
    """量測伺服器依負載回傳宣告的媒體數；影像走 token 預覽，影片使用本機佔位圖。"""
    module = load_module()
    workload = module.WORKLOADS[name]
    with server_environment(module.server_environment(workload)):
        from tests.integration import benchmark_server

        client = TestClient(benchmark_server.factory())
        previews: list[str] = []
        for source in workload.sources:
            response = client.post("/api/extractions", json={"url": source})
            assert response.status_code == 200, response.text
            media = response.json()["media"]
            assert len(media) == workload.media_per_result
            previews += [item["preview_url"] for item in media if "/api/" in item["preview_url"]]
        assert len(previews) == workload.expected_previews
        for url in previews:
            assert client.get(url).headers["content-type"] == "image/png"
        stats = client.get("/fixture-stats").json()
    assert stats["extractions"] == workload.expected_extractions
    assert stats["previews"] == workload.expected_previews
    assert stats["active"] == 0
    assert stats["leases"] == 0


def test_server_streams_exact_video_bytes() -> None:
    """縮小影片仍經正式下載路徑串流，位元組數與宣告一致並以 MP4 標頭開始。"""
    module = load_module()
    workload = module.WORKLOADS["video_stream"]
    env = module.server_environment(workload) | {"BENCH_VIDEO_BYTES": str(3 * MIB + 7)}
    with server_environment(env):
        from tests.integration import benchmark_server

        client = TestClient(benchmark_server.factory())
        media = client.post("/api/extractions", json={"url": workload.sources[0]}).json()["media"]
        assert client.head(media[0]["download_url"]).status_code == 204
        total = 0
        with client.stream("GET", media[0]["download_url"]) as response:
            assert response.status_code == 200
            for index, chunk in enumerate(response.iter_bytes()):
                if index == 0:
                    assert chunk[4:8] == b"ftyp"
                total += len(chunk)
        stats = client.get("/fixture-stats").json()
    assert total == 3 * MIB + 7
    assert stats["download_heads"] == 1
    assert stats["download_gets"] == 1
    assert stats["active"] == 0


def test_video_reader_generates_segments_without_full_body() -> None:
    """128 MiB 影片逐段產生：每段不超過要求大小，總量精確，不預先配置整份內容。"""
    from tests.integration.benchmark_server import GeneratedReader

    reader = GeneratedReader(128 * MIB)

    async def drain() -> tuple[int, int]:
        """以正式讀取大小逐段取完，回傳總量與最大段長。"""
        total = largest = 0
        while chunk := await reader.read(64 * 1024):
            total += len(chunk)
            largest = max(largest, len(chunk))
        return total, largest

    total, largest = asyncio.run(drain())
    assert (total, largest) == (128 * MIB, 64 * 1024)
    assert not any(isinstance(value, bytes) and len(value) > MIB for value in vars(reader).values())


def test_stats_expose_only_counters() -> None:
    """測試統計只含計數欄位，不含 token、路徑或上游網址。"""
    module = load_module()
    with server_environment(module.server_environment(module.WORKLOADS["first_preview"])):
        from tests.integration import benchmark_server

        client = TestClient(benchmark_server.factory())
        stats = client.get("/fixture-stats").json()
    assert set(stats) == {
        "active",
        "leases",
        "extractions",
        "previews",
        "download_heads",
        "download_gets",
    }
    assert all(type(value) is int for value in stats.values())


def report(**cases: dict[str, Any]) -> dict[str, Any]:
    """建立最小可比較報告；環境與取樣設定固定，案例由呼叫端提供。"""
    return {
        "schema": 1,
        "revision": {"commit": "abc", "dirty": False},
        "environment": {
            "os": "Linux",
            "kernel": "7.0",
            "machine": "x86_64",
            "python": "3.12.0",
            "cpu_count": 8,
            "host_id": "h",
            "chromium": "160",
            "playwright": "1.65.2",
            "sns_media_list": "0.1.0",
        },
        "sampling": {"rss_interval_ms": 100, "warmup": 1, "samples": 5},
        "cases": cases,
    }


def case(values: list[dict[str, float]], **parameters: Any) -> dict[str, Any]:
    """以原始樣本建立案例；中位數欄位故意填錯，確認比較一律由原始樣本重算。"""
    return {
        "parameters": {"media_per_result": 10, "download_bytes": 0, **parameters},
        "samples": values,
        "median": {"first_preview_ms": -1},
    }


def samples(metric: str, *values: float, **extra: float) -> list[dict[str, float]]:
    """以單一指標數列建立樣本，每輪另附固定欄位。"""
    return [{"cpu_ms": 100, **extra, metric: value} for value in values]


def test_thirty_percent_regression_is_marked_for_retest() -> None:
    """首張預覽中位數 500→650 顯示 +30.0% 並標記待複測，退出碼為 1。"""
    module = load_module()
    base = report(first_preview=case(samples("first_preview_ms", 400, 500, 900)))
    cand = report(first_preview=case(samples("first_preview_ms", 640, 650, 660)))
    lines, code = module.compare(base, cand)
    line = next(item for item in lines if "first_preview_ms" in item)
    assert "500 → 650" in line and "+30.0%" in line and "待複測" in line
    assert code == 1


def test_within_threshold_and_improvement_exit_zero() -> None:
    """增加未逾 20% 或改善時不標記，退出碼為 0。"""
    module = load_module()
    base = report(first_preview=case(samples("first_preview_ms", 500, 500, 500)))
    cand = report(first_preview=case(samples("first_preview_ms", 600, 600, 600)))
    lines, code = module.compare(base, cand)
    assert code == 0 and "+20.0%" in "\n".join(lines) and "待複測" not in "\n".join(lines)
    _lines, code = module.compare(cand, base)
    assert code == 0


def test_zero_baseline_reports_absolute_difference_only() -> None:
    """零基準不算百分比，只列絕對差。"""
    module = load_module()
    base = report(first_preview=case(samples("cpu_ms", 0, 0, 0)))
    cand = report(first_preview=case(samples("cpu_ms", 10, 10, 10)))
    lines, code = module.compare(base, cand)
    line = next(item for item in lines if "cpu_ms" in item)
    assert "零基準" in line and "+10" in line and "%" not in line
    assert code == 0


def test_missing_cpu_sample_is_not_comparable() -> None:
    """候選任一輪缺少 CPU 取樣：該指標不報比例、指出缺項，退出碼為 2。"""
    module = load_module()
    base = report(first_preview=case(samples("first_preview_ms", 500, 500)))
    broken = samples("first_preview_ms", 100, 100)
    del broken[1]["cpu_ms"]
    lines, code = module.compare(base, report(first_preview=case(broken)))
    line = next(item for item in lines if "cpu_ms" in item)
    assert "無法比較" in line and "候選缺少取樣" in line and "%" not in line
    assert code == 2


def test_different_video_size_is_not_comparable() -> None:
    """影片大小不同即整案無法比較，不輸出任何改善比例。"""
    module = load_module()
    base = report(video_stream=case(samples("stream_ms", 900), download_bytes=128 * MIB))
    cand = report(video_stream=case(samples("stream_ms", 100), download_bytes=64 * MIB))
    lines, code = module.compare(base, cand)
    assert lines == ["video_stream：無法比較（負載不符：download_bytes）"]
    assert code == 2


def test_environment_or_sampling_mismatch_is_not_comparable() -> None:
    """主機或取樣設定不同時全部案例無法比較；只有修訂版與服務版本可不同。"""
    module = load_module()
    base = report(first_preview=case(samples("first_preview_ms", 500)))
    cand = report(first_preview=case(samples("first_preview_ms", 500)))
    cand["revision"] = {"commit": "def", "dirty": True}
    cand["environment"]["sns_media_list"] = "0.2.0"
    assert module.compare(base, cand)[1] == 0
    cand["environment"]["host_id"] = "other"
    cand["sampling"] = {**cand["sampling"], "samples": 3}
    lines, code = module.compare(base, cand)
    assert lines == ["first_preview：無法比較（環境不符：host_id、sampling）"]
    assert code == 2


def test_missing_case_and_unreleased_work_are_listed_separately() -> None:
    """缺少案例列為無法比較；未釋放工作只列絕對數並標記待複測。"""
    module = load_module()
    base = report(
        first_preview=case(samples("first_preview_ms", 500)),
        analyze_clear=case(samples("unreleased_requests", 0, 0)),
    )
    cand = report(analyze_clear=case(samples("unreleased_requests", 0, 2)))
    lines, code = module.compare(base, cand)
    assert "first_preview：無法比較（候選缺少此案例）" in lines
    line = next(item for item in lines if "unreleased_requests" in item)
    assert "未釋放工作 2" in line and "%" not in line and "待複測" in line
    assert code == 2


def test_compare_cli_exit_code(tmp_path: Path) -> None:
    """CLI compare 輸出比較行並以比較結果作為退出碼。"""
    module = load_module()
    base = tmp_path / "base.json"
    cand = tmp_path / "cand.json"
    base.write_text(json.dumps(report(first_preview=case(samples("first_preview_ms", 500)))))
    cand.write_text(json.dumps(report(first_preview=case(samples("first_preview_ms", 650)))))
    assert module.main(["compare", str(base), str(cand)]) == 1
    assert module.main(["compare", str(base), str(base)]) == 0
