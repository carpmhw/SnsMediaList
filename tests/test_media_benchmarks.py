"""驗證本機媒體資源基準的合成負載、取樣清理與報告比較契約，不連線任何平台。"""

import asyncio
import copy
import importlib.util
import json
import os
import sys
from collections.abc import Callable, Iterator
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
    """建立可比較報告；環境與取樣設定固定，案例由呼叫端提供。"""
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


def full_case(name: str, **metrics: float | list[float]) -> dict[str, Any]:
    """依正式負載建立完整五筆樣本的案例；單值套用到每筆，清單依序指定各筆。

    中位數欄位故意填錯，確認比較一律由原始樣本重算。
    """
    workload = load_module().WORKLOADS[name]
    defaults: dict[str, Any] = {"cpu_ms": 100, "peak_rss_bytes": 80_000_000}
    if name == "video_stream":
        defaults |= {"stream_ms": 200, "bytes": workload.download_bytes}
    elif name == "analyze_clear":
        defaults |= {
            "analyze_clear_ms": 7000,
            "post_clear_rss_max_bytes": 81_000_000,
            "unreleased_requests": 0,
            "unreleased_leases": 0,
        }
    else:
        defaults |= {"first_preview_ms": 500, "all_previews_ms": 900}
        if name == "group_switch":
            defaults["group_switch_ms"] = 2
    samples: list[dict[str, Any]] = []
    for index in range(5):
        sample = {
            key: value[index] if isinstance(value, list) else value
            for key, value in {**defaults, **metrics}.items()
        }
        if name == "analyze_clear":
            sample["rounds"] = [
                {"rss_bytes": 81_000_000, "unreleased_requests": 0, "unreleased_leases": 0}
                for _ in range(workload.rounds)
            ]
            for key in ("unreleased_requests", "unreleased_leases"):
                sample["rounds"][-1][key] = sample[key]
        samples.append(sample)
    return {"parameters": workload.parameters(), "samples": samples, "median": {"cpu_ms": -1}}


def full_report() -> dict[str, Any]:
    """建立五案俱全的正常報告。"""
    return report(**{name: full_case(name) for name in load_module().WORKLOADS})


@pytest.mark.parametrize("name", ["first_preview", "video_stream", "analyze_clear", None])
def test_complete_report_matches_itself(name: str | None) -> None:
    """單案或五案的完整報告自比皆為 0，單案不要求其餘四案。"""
    module = load_module()
    data = report(**{name: full_case(name)}) if name else full_report()
    lines, code = module.compare(data, copy.deepcopy(data))
    assert code == 0, lines
    assert "無法比較" not in "\n".join(lines)


def test_thirty_percent_regression_is_marked_for_retest() -> None:
    """首張預覽中位數 500→650 顯示 +30.0% 並標記待複測，退出碼為 1。"""
    base = report(
        first_preview=full_case("first_preview", first_preview_ms=[1, 400, 500, 900, 901])
    )
    cand = report(first_preview=full_case("first_preview", first_preview_ms=650))
    lines, code = load_module().compare(base, cand)
    line = next(item for item in lines if "first_preview_ms" in item)
    assert "500 → 650" in line and "+30.0%" in line and "待複測" in line
    assert code == 1


def test_within_threshold_and_improvement_exit_zero() -> None:
    """增加恰為 20% 或改善時不標記，退出碼為 0。"""
    module = load_module()
    base = report(first_preview=full_case("first_preview", first_preview_ms=500))
    cand = report(first_preview=full_case("first_preview", first_preview_ms=600))
    lines, code = module.compare(base, cand)
    assert code == 0 and "+20.0%" in "\n".join(lines) and "待複測" not in "\n".join(lines)
    assert module.compare(cand, base)[1] == 0


def test_zero_baseline_reports_absolute_difference_only() -> None:
    """零基準不算百分比，只列絕對差。"""
    base = report(first_preview=full_case("first_preview", cpu_ms=0))
    cand = report(first_preview=full_case("first_preview", cpu_ms=10))
    lines, code = load_module().compare(base, cand)
    line = next(item for item in lines if "cpu_ms" in item)
    assert "零基準" in line and "+10" in line and "%" not in line
    assert code == 0


@pytest.mark.parametrize("data", [{}, [], None, "x"])
def test_empty_or_malformed_reports_are_not_comparable(data: Any) -> None:
    """雙方皆為空或非物件時不視為相符。"""
    lines, code = load_module().compare(data, data)
    assert code == 2
    assert lines and all("無法比較" in line for line in lines)


def test_report_without_cases_names_the_missing_part() -> None:
    """環境完整但沒有案例時指出缺少案例。"""
    lines, code = load_module().compare(report(), report())
    assert code == 2 and "缺少案例" in "\n".join(lines)


def drop(sample: dict[str, Any], key: str) -> None:
    """移除樣本欄位，模擬缺測。"""
    del sample[key]


BREAKS: list[tuple[str, str, Callable[[dict[str, Any]], Any], str]] = [
    ("four-samples", "first_preview", lambda c: c["samples"].pop(), "樣本數"),
    ("no-samples", "first_preview", lambda c: c.update(samples=None), "樣本數"),
    ("sample-type", "first_preview", lambda c: c["samples"].__setitem__(0, 1), "樣本 1"),
    ("parameters", "video_stream", lambda c: c["parameters"].update(download_bytes=1), "download"),
    ("one-byte", "video_stream", lambda c: c["samples"][2].update(bytes=1), "樣本 3 傳輸量"),
    ("no-bytes", "video_stream", lambda c: drop(c["samples"][0], "bytes"), "樣本 1 傳輸量"),
    ("rounds-short", "analyze_clear", lambda c: c["samples"][1]["rounds"].pop(), "樣本 2 清空輪次"),
    (
        "round-rss",
        "analyze_clear",
        lambda c: drop(c["samples"][0]["rounds"][4], "rss_bytes"),
        "樣本 1 清空輪次",
    ),
    (
        "round-summary",
        "analyze_clear",
        lambda c: c["samples"][0]["rounds"][4].update(unreleased_leases=3),
        "樣本 1 清空摘要",
    ),
]


@pytest.mark.parametrize("both", [True, False], ids=["both", "candidate"])
@pytest.mark.parametrize(
    ("name", "mutate", "reason"),
    [item[1:] for item in BREAKS],
    ids=[item[0] for item in BREAKS],
)
def test_invalid_case_is_rejected_without_ratio(
    name: str, mutate: Callable[[dict[str, Any]], Any], reason: str, both: bool
) -> None:
    """樣本數、負載、傳輸量或清空輪次不符時整案不比較；雙方同樣缺漏也不放行，其餘案例照常。"""
    base, cand = full_report(), full_report()
    for data in (base, cand) if both else (cand,):
        mutate(data["cases"][name])
    lines, code = load_module().compare(base, cand)
    assert code == 2
    affected = [line for line in lines if line.startswith(name)]
    assert affected and all("無法比較" in line and "%" not in line for line in affected)
    assert any(reason in line for line in affected)
    assert sum("%" in line for line in lines) > 0


@pytest.mark.parametrize("both", [True, False], ids=["both", "candidate"])
@pytest.mark.parametrize("value", [None, float("nan"), float("inf"), -1, True, "5"])
@pytest.mark.parametrize(
    ("name", "metric"),
    [
        ("first_preview", "cpu_ms"),
        ("story_list", "all_previews_ms"),
        ("group_switch", "group_switch_ms"),
        ("video_stream", "stream_ms"),
        ("analyze_clear", "peak_rss_bytes"),
    ],
)
def test_missing_or_invalid_metric_is_not_comparable(
    name: str, metric: str, value: Any, both: bool
) -> None:
    """任一筆指標缺少、非有限或為負時該指標不報比例；其他指標仍可比較。"""
    base, cand = report(**{name: full_case(name)}), report(**{name: full_case(name)})
    for data in (base, cand) if both else (cand,):
        data["cases"][name]["samples"][1][metric] = value
    lines, code = load_module().compare(base, cand)
    line = next(item for item in lines if metric in item)
    assert "無法比較" in line and "%" not in line
    assert ("基準" if both else "候選") in line
    assert any("%" in item for item in lines)
    assert code == 2


def test_cpu_missing_from_every_sample_is_reported() -> None:
    """雙方所有樣本都沒有 CPU 欄位時仍列出缺項，不會因欄位消失而通過。"""
    data = report(first_preview=full_case("first_preview"))
    for sample in data["cases"]["first_preview"]["samples"]:
        drop(sample, "cpu_ms")
    lines, code = load_module().compare(data, copy.deepcopy(data))
    assert code == 2 and any("cpu_ms" in line and "無法比較" in line for line in lines)


@pytest.mark.parametrize("key", ["os", "host_id", "chromium", "playwright"])
def test_environment_missing_on_both_sides_is_rejected(key: str) -> None:
    """雙方共同缺少必要環境欄位時不視為環境相同。"""
    data = report(first_preview=full_case("first_preview"))
    del data["environment"][key]
    lines, code = load_module().compare(data, copy.deepcopy(data))
    assert code == 2 and key in "\n".join(lines) and "%" not in "\n".join(lines)


def test_declared_sampling_must_match_the_contract() -> None:
    """雙方都宣告並只提供四筆樣本仍不可比較。"""
    data = report(first_preview=full_case("first_preview"))
    data["sampling"]["samples"] = 4
    data["cases"]["first_preview"]["samples"].pop()
    lines, code = load_module().compare(data, copy.deepcopy(data))
    assert code == 2 and "取樣設定" in "\n".join(lines)


def test_environment_mismatch_is_not_comparable() -> None:
    """主機不同時全部案例無法比較；只有修訂版與服務版本可不同。"""
    module = load_module()
    base = report(first_preview=full_case("first_preview"))
    cand = copy.deepcopy(base)
    cand["revision"] = {"commit": "def", "dirty": True}
    cand["environment"]["sns_media_list"] = "0.2.0"
    assert module.compare(base, cand)[1] == 0
    cand["environment"]["host_id"] = "other"
    lines, code = module.compare(base, cand)
    assert lines == ["first_preview：無法比較（環境不符：host_id）"]
    assert code == 2


def test_missing_case_takes_priority_over_retest() -> None:
    """缺少案例列為無法比較；未釋放工作只列絕對數並標記待複測，退出碼仍以 2 優先。"""
    base = report(
        first_preview=full_case("first_preview"), analyze_clear=full_case("analyze_clear")
    )
    cand = report(analyze_clear=full_case("analyze_clear", unreleased_requests=[0, 0, 2, 0, 0]))
    lines, code = load_module().compare(base, cand)
    assert "first_preview：無法比較（候選缺少此案例）" in lines
    line = next(item for item in lines if "unreleased_requests" in item)
    assert "未釋放工作 2" in line and "%" not in line and "待複測" in line
    assert code == 2


def test_unknown_case_is_rejected() -> None:
    """未知案例名稱沒有可核對的負載契約，不可比較。"""
    data = report(other=full_case("first_preview"))
    lines, code = load_module().compare(data, copy.deepcopy(data))
    assert code == 2 and "未知案例" in "\n".join(lines)


def test_compare_cli_exit_code(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """CLI compare 以比較結果作為退出碼；檔案缺少或不是 JSON 時回傳 2。"""
    module = load_module()
    base, cand, bad = (tmp_path / name for name in ("base.json", "cand.json", "bad.json"))
    base.write_text(json.dumps(report(first_preview=full_case("first_preview"))))
    cand.write_text(
        json.dumps(report(first_preview=full_case("first_preview", first_preview_ms=650)))
    )
    bad.write_text("{")
    assert module.main(["compare", str(base), str(cand)]) == 1
    assert module.main(["compare", str(base), str(base)]) == 0
    capsys.readouterr()
    for other in (bad, tmp_path / "missing.json"):
        assert module.main(["compare", str(base), str(other)]) == 2
        assert "無法比較" in capsys.readouterr().out
