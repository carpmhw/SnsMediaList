"""以縮小規模實際串接量測伺服器、Chromium 與取樣器，驗證正常、失敗及取消都不留下程序或暫存檔。"""

import dataclasses
import os
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

import pytest

from tests.test_media_benchmarks import load_module

SMALL = {
    "first_preview": {"media_per_result": 2, "expected_previews": 2},
    "story_list": {"media_per_result": 3, "expected_previews": 3},
    "group_switch": {"media_per_result": 2, "expected_previews": 4},
    "video_stream": {"download_bytes": 2 * 1024 * 1024 + 5},
    "analyze_clear": {"rounds": 2, "expected_extractions": 2, "settle_seconds": 0.2},
}


def small(name: str) -> Any:
    """取得指定案例的縮小版負載；來源與流程不變，只降低規模。"""
    module = load_module()
    workload = module.WORKLOADS[name]
    if name == "group_switch":
        return dataclasses.replace(
            workload, sources=workload.sources[:2], expected_extractions=2, **SMALL[name]
        )
    return dataclasses.replace(workload, **SMALL[name])


@pytest.fixture
def isolated_tmp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """讓量測工具與瀏覽器的暫存檔都落在可檢查的目錄。"""
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    monkeypatch.setenv("TMPDIR", str(tmp_path))
    return tmp_path


@pytest.mark.parametrize("name", list(SMALL))
def test_case_records_samples_and_cleans_up(name: str, isolated_tmp: Path) -> None:
    """每案一輪預熱加兩輪有效樣本，數值齊全；結束後伺服器已退出且暫存目錄清空。"""
    services: list[Any] = []
    result, version = load_module().run_case(
        small(name), samples=2, warmup=1, on_started=services.append
    )
    assert version
    assert len(result["samples"]) == 2
    for sample in result["samples"]:
        assert sample["cpu_ms"] >= 0
        assert sample["peak_rss_bytes"] > 0
        assert sample["rss_samples"] >= 2
    if name == "video_stream":
        assert all(sample["bytes"] == 2 * 1024 * 1024 + 5 for sample in result["samples"])
    if name == "analyze_clear":
        rounds = result["samples"][0]["rounds"]
        assert len(rounds) == 2
        assert all(item["rss_bytes"] > 0 for item in rounds)
        assert result["median"]["unreleased_requests"] == 0
    if name == "group_switch":
        assert result["median"]["group_switch_ms"] > 0
    assert set(result["median"]) <= set(result["samples"][0])
    assert services[0].process.poll() is not None
    assert list(isolated_tmp.iterdir()) == []


def test_invalid_sample_fails_and_cleans_up(isolated_tmp: Path) -> None:
    """請求數不符即判為無效樣本並中止；伺服器與暫存檔仍被清理。"""
    module = load_module()
    services: list[Any] = []
    broken = dataclasses.replace(small("first_preview"), expected_previews=99)
    with pytest.raises(module.BenchmarkError, match="預覽"):
        module.run_case(broken, samples=1, warmup=0, on_started=services.append)
    assert services[0].process.poll() is not None
    assert list(isolated_tmp.iterdir()) == []


@pytest.mark.parametrize("sig", [signal.SIGINT, signal.SIGTERM])
def test_cancel_stops_server_and_writes_nothing(tmp_path: Path, sig: signal.Signals) -> None:
    """量測中途收到中斷或終止訊號：非零退出、不寫報告，伺服器程序與暫存檔都不殘留。"""
    work = tmp_path / "tmp"
    work.mkdir()
    output = tmp_path / "report.json"
    process = subprocess.Popen(
        [
            sys.executable,
            "scripts/benchmark_media_resources.py",
            "run",
            "--case",
            "analyze_clear",
            "--output",
            str(output),
        ],
        cwd=Path(__file__).parents[2],
        env={**os.environ, "TMPDIR": str(work)},
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    server_pid = None
    deadline = time.monotonic() + 30
    while server_pid is None and time.monotonic() < deadline:
        children = Path(f"/proc/{process.pid}/task/{process.pid}/children").read_text().split()
        for child in children:
            if b"benchmark_server" in Path(f"/proc/{child}/cmdline").read_bytes():
                server_pid = int(child)
        time.sleep(0.2)
    assert server_pid is not None
    time.sleep(3)
    process.send_signal(sig)
    _stdout, stderr = process.communicate(timeout=30)
    assert process.returncode == (130 if sig == signal.SIGINT else 143), stderr.decode()
    assert not output.exists()
    assert not Path(f"/proc/{server_pid}").exists()
    assert list(work.iterdir()) == []
