"""本機合成媒體工作負載的資源基準：量測瀏覽器操作耗時與服務程序 CPU／常駐記憶體，並比較兩份報告。

只使用 tests/integration/benchmark_server.py 的合成 extractor 與媒體來源，不連線任何平台、
不讀取 Cookie；報告只含環境摘要、負載參數、原始數值與中位數，不含 token、網址或日誌。
僅支援 Linux（以 /proc 取樣服務程序）。用法見 OPERATIONS.md「媒體資源基準」。
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import math
import os
import platform
import signal
import socket
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
MIB = 1024 * 1024
SCHEMA = 1
RSS_INTERVAL_SECONDS = 0.1
REGRESSION_THRESHOLD = 20.0
# 這些環境欄位必須一致才可比較；修訂版與服務版本是刻意要對照的對象，不列入。
ENV_KEYS = ("os", "kernel", "machine", "python", "cpu_count", "host_id", "chromium", "playwright")
VIEWPORT = {"width": 1280, "height": 900}
PAGE_TIMEOUT_MS = 120_000
# 可比較報告必須採用的取樣設定；以其他次數試跑的報告只供除錯，不可比較。
SAMPLING = {"rss_interval_ms": int(RSS_INTERVAL_SECONDS * 1000), "warmup": 1, "samples": 5}
COMMON_METRICS = ("cpu_ms", "peak_rss_bytes")
CASE_METRICS = {
    "first_preview": ("first_preview_ms", "all_previews_ms"),
    "story_list": ("first_preview_ms", "all_previews_ms"),
    "group_switch": ("first_preview_ms", "all_previews_ms", "group_switch_ms"),
    "video_stream": ("stream_ms",),
    "analyze_clear": (
        "analyze_clear_ms",
        "post_clear_rss_max_bytes",
        "unreleased_requests",
        "unreleased_leases",
    ),
}
ROUND_KEYS = ("rss_bytes", "unreleased_requests", "unreleased_leases")


@dataclass(frozen=True)
class Workload:
    """一種固定合成負載；參數會原樣寫入報告，比較時不同即視為無法比較。"""

    name: str
    sources: tuple[str, ...]
    media_per_result: int
    expected_extractions: int
    expected_previews: int | None
    download_bytes: int = 0
    rounds: int = 1
    settle_seconds: float = 0.0

    def parameters(self) -> dict[str, Any]:
        """回傳寫入報告的負載參數（不含名稱）。"""
        values = asdict(self)
        values.pop("name")
        values["sources"] = len(self.sources)
        return values


WORKLOADS: dict[str, Workload] = {
    "first_preview": Workload(
        "first_preview",
        ("https://www.instagram.com/p/benchimages/",),
        media_per_result=10,
        expected_extractions=1,
        expected_previews=10,
    ),
    "story_list": Workload(
        "story_list",
        ("https://www.instagram.com/stories/benchstories/",),
        media_per_result=20,
        expected_extractions=1,
        expected_previews=20,
    ),
    "group_switch": Workload(
        "group_switch",
        tuple(f"https://www.instagram.com/p/benchgroup{index}/" for index in range(1, 6)),
        media_per_result=10,
        expected_extractions=5,
        expected_previews=50,
    ),
    "video_stream": Workload(
        "video_stream",
        ("https://www.instagram.com/p/benchvideo/",),
        media_per_result=1,
        expected_extractions=1,
        expected_previews=0,
        download_bytes=128 * MIB,
    ),
    "analyze_clear": Workload(
        "analyze_clear",
        ("https://www.instagram.com/p/benchclear/",),
        media_per_result=10,
        expected_extractions=30,
        expected_previews=None,
        rounds=30,
        settle_seconds=2.0,
    ),
}


class BenchmarkError(Exception):
    """樣本無效或環境不符；整個執行以非零狀態結束，不寫出部分報告。"""


def server_environment(workload: Workload) -> dict[str, str]:
    """把負載規模轉成量測伺服器讀取的環境變數。"""
    env = {"BENCH_IMAGES": "10", "BENCH_STORIES": "20", "BENCH_VIDEO_BYTES": str(128 * MIB)}
    if "/stories/" in workload.sources[0]:
        env["BENCH_STORIES"] = str(workload.media_per_result)
    elif workload.download_bytes:
        env["BENCH_VIDEO_BYTES"] = str(workload.download_bytes)
    else:
        env["BENCH_IMAGES"] = str(workload.media_per_result)
    return env


@dataclass
class Service:
    """執行中的量測伺服器：只保存 origin 與程序，供取樣與統計使用。"""

    origin: str
    process: subprocess.Popen[bytes]

    def stats(self) -> dict[str, int]:
        """讀取伺服器的測試計數。"""
        with urllib.request.urlopen(self.origin + "/fixture-stats", timeout=5) as response:
            data: dict[str, int] = json.load(response)
        return data


@contextmanager
def running_service(workload: Workload, workdir: Path) -> Iterator[Service]:
    """以單 worker Uvicorn 啟動量測伺服器；結束、取消或失敗時都終止程序並確認已退出。"""
    with socket.socket() as listener, (workdir / "server.log").open("wb") as log:
        listener.bind(("127.0.0.1", 0))
        origin = f"http://127.0.0.1:{listener.getsockname()[1]}"
        env = {
            **os.environ,
            **server_environment(workload),
            "PYTHONPATH": os.pathsep.join([str(ROOT / "src"), str(ROOT)]),
        }
        process = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "tests.integration.benchmark_server:factory",
                "--factory",
                "--fd",
                str(listener.fileno()),
                "--workers",
                "1",
                "--no-access-log",
                "--timeout-graceful-shutdown",
                "1",
            ],
            pass_fds=(listener.fileno(),),
            stdout=log,
            stderr=log,
            env=env,
            cwd=ROOT,
        )
        try:
            deadline = time.monotonic() + 20
            while True:
                if process.poll() is not None:
                    raise BenchmarkError("量測伺服器啟動失敗")
                try:
                    with urllib.request.urlopen(origin + "/healthz", timeout=1):
                        break
                except OSError:
                    if time.monotonic() > deadline:
                        raise BenchmarkError("量測伺服器未在期限內就緒") from None
                    time.sleep(0.1)
            yield Service(origin, process)
        finally:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)


def read_rss(pid: int) -> int:
    """讀取程序目前常駐記憶體（bytes）。"""
    for line in Path(f"/proc/{pid}/status").read_text().splitlines():
        if line.startswith("VmRSS:"):
            return int(line.split()[1]) * 1024
    raise BenchmarkError("無法讀取服務常駐記憶體")


def read_cpu_ms(pid: int) -> float:
    """讀取程序累計 user＋system CPU 時間（毫秒）。"""
    fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
    ticks = int(fields[11]) + int(fields[12])
    return ticks * 1000 / os.sysconf("SC_CLK_TCK")


class Sampler:
    """每 100 ms 取服務常駐記憶體峰值；CPU 以起迄累計時間差計算。起迄各補一次讀值。"""

    def __init__(self, pid: int) -> None:
        """保存服務 PID。"""
        self.pid = pid
        self.peak = 0
        self.count = 0
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._cpu_start = 0.0

    def _record(self) -> None:
        """取一次 RSS 並更新峰值。"""
        self.peak = max(self.peak, read_rss(self.pid))
        self.count += 1

    def _loop(self) -> None:
        """背景取樣直到停止；程序已消失時結束，由 stop 回報缺測。"""
        while not self._stop.wait(RSS_INTERVAL_SECONDS):
            try:
                self._record()
            except (OSError, BenchmarkError):
                return

    def __enter__(self) -> Sampler:
        """記錄起始 CPU 與 RSS 後開始背景取樣。"""
        self._cpu_start = read_cpu_ms(self.pid)
        self._record()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        """停止背景取樣並補一次結束讀值。"""
        self._stop.set()
        assert self._thread is not None
        self._thread.join(timeout=2)
        self._record()
        self.cpu_ms = read_cpu_ms(self.pid) - self._cpu_start


# 只計數不保存內容的資料夾替身；介面與正式資料夾下載使用的 File System Access 子集一致。
COUNTING_SINK = """
window.__sink = {bytes: 0, closed: 0, aborted: 0, closedAt: 0};
window.showDirectoryPicker = async () => ({
  async getFileHandle(name, options = {}) {
    if (!options.create) throw new DOMException('', 'NotFoundError');
    return {
      async createWritable() {
        return {
          async write(chunk) { window.__sink.bytes += chunk.byteLength ?? chunk.size ?? 0; },
          async close() { window.__sink.closed += 1; window.__sink.closedAt = performance.now(); },
          async abort() { window.__sink.aborted += 1; },
        };
      },
    };
  },
});
"""

# 在頁面內記錄每張預覽載入完成的時間，避免把 Playwright 往返延遲算進耗時。
INSTALL_PREVIEW_TIMER = """
() => {
  window.__loads = [];
  document.addEventListener('load', event => {
    if (event.target.closest?.('.media-visual')) window.__loads.push(performance.now());
  }, true);
}
"""

CLICK_WITH_START = """
selector => { window.__start = performance.now(); document.querySelector(selector).click(); }
"""

PREVIEWS_SETTLED = """
expected => {
  const states = [...document.querySelectorAll('.media-visual')].map(v => v.dataset.previewState);
  const done = states.filter(s => s === 'loaded' || s === 'failed').length;
  return done >= expected && !states.includes('queued');
}
"""

PREVIEW_TIMINGS = """
() => ({
  first: Math.min(...window.__loads) - window.__start,
  all: Math.max(...window.__loads) - window.__start,
  failed: document.querySelectorAll('.media-visual[data-preview-state="failed"]').length,
  loaded: document.querySelectorAll('.media-visual[data-preview-state="loaded"]').length,
})
"""

# 依偏好減少動態效果，只量測定位本身；每次切換以 rAF 等到目標組對齊軌道起點。
SWITCH_GROUPS = """
async count => {
  const track = document.querySelector('#result-groups');
  const groups = track.querySelectorAll('.result-group');
  const durations = [];
  for (let index = 1; index < count; index += 1) {
    const target = groups[index];
    const start = performance.now();
    document.querySelector('#next-result-group').click();
    const deadline = start + 5000;
    while (Math.abs(target.getBoundingClientRect().left - track.getBoundingClientRect().left) > 1) {
      if (performance.now() > deadline) return null;
      await new Promise(requestAnimationFrame);
    }
    durations.push(performance.now() - start);
  }
  return durations.reduce((sum, value) => sum + value, 0);
}
"""


def stats_delta(before: dict[str, int], after: dict[str, int]) -> dict[str, int]:
    """計算兩次統計之間的請求數差。"""
    return {
        key: after[key] - before.get(key, 0) for key in after if key not in {"active", "leases"}
    }


def check(condition: bool, message: str) -> None:
    """條件不成立即視為無效樣本。"""
    if not condition:
        raise BenchmarkError(message)


def wait_previews(page: Any, workload: Workload, expected: int) -> dict[str, float]:
    """等預覽全部結束並回傳首張與全部完成耗時；有失敗或數量不符即無效。"""
    page.wait_for_function(PREVIEWS_SETTLED, arg=expected, timeout=PAGE_TIMEOUT_MS)
    timings: dict[str, float] = page.evaluate(PREVIEW_TIMINGS)
    check(timings["failed"] == 0, f"{workload.name}：有預覽失敗")
    check(timings["loaded"] == expected, f"{workload.name}：預覽數量不符")
    return {"first_preview_ms": timings["first"], "all_previews_ms": timings["all"]}


def run_previews(page: Any, service: Service, workload: Workload) -> dict[str, Any]:
    """單筆分析至全部預覽完成（十圖或 Story 清單）。"""
    page.goto(service.origin)
    page.evaluate(INSTALL_PREVIEW_TIMER)
    page.fill("#post-url", workload.sources[0])
    page.evaluate(CLICK_WITH_START, "#analyze-button")
    return wait_previews(page, workload, workload.media_per_result)


def run_group_switch(page: Any, service: Service, workload: Workload) -> dict[str, Any]:
    """批次分析多組至全部預覽完成，再依序切換到每一組並量測定位耗時。"""
    page.emulate_media(reduced_motion="reduce")
    page.goto(service.origin)
    page.evaluate(INSTALL_PREVIEW_TIMER)
    page.click("#batch-mode-button")
    page.fill("#batch-post-urls", "\n".join(workload.sources))
    page.evaluate(CLICK_WITH_START, "#analyze-batch-button")
    expected = workload.media_per_result * len(workload.sources)
    metrics = wait_previews(page, workload, expected)
    switch = page.evaluate(SWITCH_GROUPS, len(workload.sources))
    check(switch is not None, f"{workload.name}：切組未在期限內定位")
    metrics["group_switch_ms"] = switch
    return metrics


def run_video(page: Any, service: Service, workload: Workload) -> dict[str, Any]:
    """以資料夾下載把大型影片串流到計數接收端，量測耗時與實際傳輸量。"""
    page.goto(service.origin)
    page.fill("#post-url", workload.sources[0])
    page.click("#analyze-button")
    page.locator(".result-group").wait_for(timeout=PAGE_TIMEOUT_MS)
    page.get_by_role("button", name="全選", exact=True).click()
    page.evaluate(
        "() => { window.__start = performance.now();"
        " [...document.querySelectorAll('button')]"
        ".find(b => b.textContent === '下載選取項目').click(); }"
    )
    page.wait_for_function(
        "() => window.__sink.closed + window.__sink.aborted > 0", timeout=PAGE_TIMEOUT_MS
    )
    sink: dict[str, float] = page.evaluate("() => window.__sink")
    check(sink["closed"] == 1 and sink["aborted"] == 0, f"{workload.name}：串流未完整關閉")
    check(sink["bytes"] == workload.download_bytes, f"{workload.name}：傳輸位元組數不符")
    return {"stream_ms": sink["closedAt"] - page.evaluate("window.__start"), "bytes": sink["bytes"]}


def run_analyze_clear(page: Any, service: Service, workload: Workload) -> dict[str, Any]:
    """重複分析後立即清空；每輪固定等待後記錄常駐記憶體與仍在途的請求及租約。"""
    page.on("dialog", lambda dialog: dialog.accept())
    page.goto(service.origin)
    rounds: list[dict[str, float]] = []
    total = 0.0
    for _ in range(workload.rounds):
        page.locator("#analyze-button:enabled").wait_for(timeout=PAGE_TIMEOUT_MS)
        page.fill("#post-url", workload.sources[0])
        started = time.perf_counter()
        page.click("#analyze-button")
        page.locator(".result-group").wait_for(timeout=PAGE_TIMEOUT_MS)
        page.click("#clear-workspace")
        page.locator(".result-group").wait_for(state="detached", timeout=PAGE_TIMEOUT_MS)
        total += (time.perf_counter() - started) * 1000
        time.sleep(workload.settle_seconds)
        stats = service.stats()
        rounds.append(
            {
                "rss_bytes": read_rss(service.process.pid),
                "unreleased_requests": stats["active"],
                "unreleased_leases": stats["leases"],
            }
        )
    return {
        "analyze_clear_ms": total,
        "post_clear_rss_max_bytes": max(item["rss_bytes"] for item in rounds),
        "unreleased_requests": sum(item["unreleased_requests"] for item in rounds),
        "unreleased_leases": sum(item["unreleased_leases"] for item in rounds),
        "rounds": rounds,
    }


RUNNERS: dict[str, Callable[[Any, Service, Workload], dict[str, Any]]] = {
    "first_preview": run_previews,
    "story_list": run_previews,
    "group_switch": run_group_switch,
    "video_stream": run_video,
    "analyze_clear": run_analyze_clear,
}


def run_sample(browser: Any, service: Service, workload: Workload) -> dict[str, Any]:
    """在全新 context 執行一輪並同時取樣；核對請求數後回傳該輪原始數值。"""
    context = browser.new_context(viewport=VIEWPORT)
    context.set_default_timeout(PAGE_TIMEOUT_MS)
    try:
        page = context.new_page()
        page.add_init_script(COUNTING_SINK)
        before = service.stats()
        with Sampler(service.process.pid) as sampler:
            metrics = RUNNERS[workload.name](page, service, workload)
        page.close()
    finally:
        context.close()
    delta = stats_delta(before, service.stats())
    check(sampler.count >= 2, f"{workload.name}：RSS 取樣不足")
    check(delta["extractions"] == workload.expected_extractions, f"{workload.name}：分析請求數不符")
    if workload.expected_previews is not None:
        check(delta["previews"] == workload.expected_previews, f"{workload.name}：預覽請求數不符")
    if workload.download_bytes:
        check(
            (delta["download_heads"], delta["download_gets"]) == (1, 1),
            f"{workload.name}：下載請求數不符",
        )
    return {
        **metrics,
        "cpu_ms": sampler.cpu_ms,
        "peak_rss_bytes": sampler.peak,
        "rss_samples": sampler.count,
    }


def numeric_metrics(sample: dict[str, Any]) -> dict[str, float]:
    """取出樣本中可比較的數值欄位。"""
    return {
        key: value
        for key, value in sample.items()
        if type(value) in (int, float) and key != "rss_samples"
    }


def run_case(
    workload: Workload,
    *,
    samples: int = 5,
    warmup: int = 1,
    on_started: Callable[[Service], None] | None = None,
) -> tuple[dict[str, Any], str]:
    """以獨立伺服器程序執行一個案例：預熱後取有效樣本；回傳案例結果與 Chromium 版本。"""
    from playwright.sync_api import sync_playwright

    with (
        tempfile.TemporaryDirectory(prefix="sns-bench-") as workdir,
        running_service(workload, Path(workdir)) as service,
        sync_playwright() as playwright,
    ):
        if on_started:
            on_started(service)
        browser = playwright.chromium.launch(headless=True)
        try:
            results = []
            for index in range(warmup + samples):
                sample = run_sample(browser, service, workload)
                if index >= warmup:
                    results.append(sample)
            version = str(browser.version)
        finally:
            browser.close()
    medians = {
        key: statistics.median(numeric_metrics(sample)[key] for sample in results)
        for key in numeric_metrics(results[0])
    }
    return {"parameters": workload.parameters(), "samples": results, "median": medians}, version


def revision() -> dict[str, Any]:
    """記錄目前修訂版與工作樹是否有未提交變更。"""

    def git(*args: str) -> str:
        """執行唯讀 git 指令；不可用時回傳空字串。"""
        result = subprocess.run(
            ["git", *args], cwd=ROOT, capture_output=True, text=True, check=False
        )
        return result.stdout.strip() if result.returncode == 0 else ""

    return {
        "commit": git("rev-parse", "--short", "HEAD") or None,
        "dirty": bool(git("status", "--porcelain")),
    }


def environment(chromium: str) -> dict[str, Any]:
    """收集比較所需的環境摘要；主機只記雜湊以去識別。"""
    return {
        "os": platform.system(),
        "kernel": platform.release(),
        "machine": platform.machine(),
        "python": platform.python_version(),
        "cpu_count": os.cpu_count(),
        "host_id": hashlib.sha256(socket.gethostname().encode()).hexdigest()[:12],
        "chromium": chromium,
        "playwright": importlib.metadata.version("playwright"),
        "sns_media_list": importlib.metadata.version("sns-media-list"),
    }


def run(names: list[str], output: Path, *, samples: int, warmup: int) -> None:
    """依序執行案例，全部有效才寫出報告。"""
    cases: dict[str, Any] = {}
    versions: set[str] = set()
    for name in names:
        print(f"執行 {name}（預熱 {warmup}、樣本 {samples}）…", file=sys.stderr)
        cases[name], version = run_case(WORKLOADS[name], samples=samples, warmup=warmup)
        versions.add(version)
    report = {
        "schema": SCHEMA,
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "revision": revision(),
        "environment": environment(versions.pop()),
        "sampling": {
            **SAMPLING,
            "warmup": warmup,
            "samples": samples,
        },
        "cases": cases,
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"已寫出 {output}", file=sys.stderr)


def number(value: float) -> str:
    """以易讀格式顯示數值：大數取整數並加千分位，小數保留有效位數。"""
    return f"{value:,.0f}" if abs(value) >= 10_000 else f"{value:g}"


def is_measurement(value: Any) -> bool:
    """有限且非負的數值才算有效量測；布林值與字串不算。"""
    return type(value) in (int, float) and math.isfinite(value) and value >= 0


def report_issues(report: Any) -> list[str]:
    """檢查整份報告的比較前提；雙方共同缺少的欄位也要列出，因此逐份檢查而非互相比對。"""
    if not isinstance(report, dict) or report.get("schema") != SCHEMA:
        return ["報告格式無效"]
    issues = []
    environment = report.get("environment")
    fields = environment if isinstance(environment, dict) else {}
    missing = [key for key in ENV_KEYS if fields.get(key) in (None, "")]
    if missing:
        issues.append(f"缺少環境欄位：{'、'.join(missing)}")
    if report.get("sampling") != SAMPLING:
        issues.append(f"取樣設定須為預熱 {SAMPLING['warmup']}、樣本 {SAMPLING['samples']}")
    if not isinstance(report.get("cases"), dict) or not report["cases"]:
        issues.append("缺少案例")
    return issues


def case_issue(name: str, case: Any) -> str | None:
    """檢查單一案例的負載、樣本數與專屬量測；回傳第一個使整案無法比較的原因。

    指標缺值不在此判斷，由 compare 逐項排除，讓同案其他指標仍可比較。
    """
    workload = WORKLOADS.get(name)
    if workload is None:
        return "未知案例"
    if not isinstance(case, dict) or not isinstance(case.get("parameters"), dict):
        return "案例格式無效"
    expected = workload.parameters()
    actual = case["parameters"]
    params = sorted(
        key for key in {*expected, *actual} if key not in actual or expected.get(key) != actual[key]
    )
    if params:
        return f"負載不符：{'、'.join(params)}"
    samples = case.get("samples")
    if not isinstance(samples, list) or len(samples) != SAMPLING["samples"]:
        count = len(samples) if isinstance(samples, list) else 0
        return f"樣本數 {count}，須為 {SAMPLING['samples']}"
    for index, sample in enumerate(samples, 1):
        if not isinstance(sample, dict):
            return f"樣本 {index} 格式無效"
        if workload.download_bytes and sample.get("bytes") != workload.download_bytes:
            return f"樣本 {index} 傳輸量異常"
        if name != "analyze_clear":
            continue
        rounds = sample.get("rounds")
        if (
            not isinstance(rounds, list)
            or len(rounds) != workload.rounds
            or not all(
                isinstance(item, dict) and all(is_measurement(item.get(key)) for key in ROUND_KEYS)
                for item in rounds
            )
        ):
            return f"樣本 {index} 清空輪次不完整"
        summary = {
            "post_clear_rss_max_bytes": max(item["rss_bytes"] for item in rounds),
            "unreleased_requests": sum(item["unreleased_requests"] for item in rounds),
            "unreleased_leases": sum(item["unreleased_leases"] for item in rounds),
        }
        if any(is_measurement(sample.get(k)) and sample[k] != v for k, v in summary.items()):
            return f"樣本 {index} 清空摘要與各輪不符"
    return None


def compare(baseline: Any, candidate: Any) -> tuple[list[str], int]:
    """比較兩份報告；回傳輸出行與退出碼（0 無異常、1 待複測、2 有無法比較項目）。

    先逐份核對必要資料，再由原始樣本重算中位數；缺漏只排除受影響的案例或指標，不報改善比例。
    未釋放工作只列絕對數，不以百分比表示。
    """
    sides = (("基準", baseline), ("候選", candidate))
    lines = [
        f"{side}：無法比較（{issue}）" for side, report in sides for issue in report_issues(report)
    ]
    if lines:
        return lines, 2
    incomparable = retest = False
    env_diff = [
        key for key in ENV_KEYS if baseline["environment"][key] != candidate["environment"][key]
    ]
    for name in dict.fromkeys([*baseline["cases"], *candidate["cases"]]):
        reasons = [
            f"{side}缺少此案例" if name not in report["cases"] else f"{side}{issue}"
            for side, report in sides
            if name not in report["cases"] or (issue := case_issue(name, report["cases"][name]))
        ]
        if env_diff:
            reasons.append(f"環境不符：{'、'.join(env_diff)}")
        if reasons:
            lines.append(f"{name}：無法比較（{'；'.join(reasons)}）")
            incomparable = True
            continue
        for metric in (*CASE_METRICS[name], *COMMON_METRICS):
            base_values, cand_values = (
                [sample.get(metric) for sample in report["cases"][name]["samples"]]
                for _side, report in sides
            )
            missing = [
                side
                for (side, _report), values in zip(sides, (base_values, cand_values), strict=True)
                if not all(is_measurement(value) for value in values)
            ]
            if missing:
                lines.append(f"{name} {metric}：無法比較（{'、'.join(missing)}缺少有效取樣）")
                incomparable = True
                continue
            if metric.startswith("unreleased_"):
                worst = max(cand_values)
                if worst:
                    lines.append(f"{name} {metric}：候選有未釋放工作 {worst}（絕對數）待複測")
                    retest = True
                else:
                    lines.append(f"{name} {metric}：0")
                continue
            base_median = statistics.median(base_values)
            cand_median = statistics.median(cand_values)
            diff = cand_median - base_median
            if base_median == 0:
                lines.append(
                    f"{name} {metric}：{number(base_median)} → {number(cand_median)}"
                    f"（零基準，只列絕對差 {'+' if diff >= 0 else ''}{number(diff)}）"
                )
                continue
            percent = diff / base_median * 100
            flag = ""
            if percent > REGRESSION_THRESHOLD:
                flag = " 待複測"
                retest = True
            lines.append(
                f"{name} {metric}：{number(base_median)} → {number(cand_median)}"
                f"（{percent:+.1f}%）{flag}"
            )
    code = 2 if incomparable else 1 if retest else 0
    return lines, code


def main(argv: list[str] | None = None) -> int:
    """解析子指令；run 量測並寫出報告，compare 比較兩份報告。"""
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    run_parser = sub.add_parser("run", help="執行案例並寫出 JSON 報告")
    run_parser.add_argument("--case", action="append", choices=[*WORKLOADS, "all"], required=True)
    run_parser.add_argument("--output", type=Path, required=True)
    run_parser.add_argument("--samples", type=int, default=SAMPLING["samples"])
    run_parser.add_argument("--warmup", type=int, default=SAMPLING["warmup"])
    compare_parser = sub.add_parser("compare", help="比較基準與候選報告")
    compare_parser.add_argument("baseline", type=Path)
    compare_parser.add_argument("candidate", type=Path)
    args = parser.parse_args(argv)
    if args.command == "compare":
        try:
            reports = [
                json.loads(path.read_text(encoding="utf-8"))
                for path in (args.baseline, args.candidate)
            ]
        except (OSError, ValueError):
            print("無法比較：報告檔無法讀取或不是有效的 JSON")
            return 2
        lines, code = compare(*reports)
        print("\n".join(lines))
        return code
    if sys.platform != "linux":
        print("只支援 Linux（需要 /proc 取樣）。", file=sys.stderr)
        return 2
    names = list(WORKLOADS) if "all" in args.case else list(dict.fromkeys(args.case))
    # SIGTERM 與 Ctrl-C 一樣走 finally 清理伺服器、瀏覽器與暫存目錄。
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    try:
        run(names, args.output, samples=args.samples, warmup=args.warmup)
    except BenchmarkError as error:
        print(f"量測無效：{error}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("已取消，未寫出報告。", file=sys.stderr)
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())
