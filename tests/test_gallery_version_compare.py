"""以合成結果驗證 gallery-dl 雙版本對照的分流、決策與去識別，不建立環境或連線。"""

import copy
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
import requests

from scripts import compare_gallery_versions as compare
from scripts import gallery_case_probe as probe

PROJECT_ROOT = Path(__file__).parents[1]
MEDIA = [
    {"index": 1, "type": "image", "filename": "x-a-1-01.jpg", "width": 1600, "source": "aaaa"},
    {"index": 2, "type": "video", "filename": "x-a-1-02.mp4", "width": 1280, "source": "bbbb"},
]


def side(version: str = "1.32.20") -> dict[str, Any]:
    """建立一端全部通過的合成執行結果。"""
    outcome = {"platform": "x", "count": 2, "items": copy.deepcopy(MEDIA)}
    return {
        "expected_version": version,
        "packages": {"gallery-dl": version, "requests": "2.32.0"},
        "suites": {
            name: {"completed": True, "tests": {f"{name}.test_ok": "passed"}}
            for name in compare.SUITES
        },
        "cases": {
            "x-mixed": {"origin": "package", "status": "passed", "outcome": outcome},
            "x-error": {
                "origin": "package",
                "status": "passed",
                "outcome": {"error_code": "post_unavailable"},
            },
        },
    }


def test_same_version_matches_offline_but_is_never_deployable() -> None:
    """相同版本自比沒有差異，但只確認離線結果，並列出候選映像待驗項目。"""
    result = compare.evaluate(side(), side())
    assert result["decision"] == "offline_match"
    assert result["deployable"] is False
    assert not (result["regressions"] or result["existing_failures"] or result["not_run"])
    pending = " ".join(result["pending"])
    assert "security_gate" in pending and "容器" in pending and "image ID" in pending


@pytest.mark.parametrize(
    ("mutate", "field"),
    [
        (lambda items: items.reverse(), "items[1].index"),
        (lambda items: items[1].update(width=640), "items[2].width"),
        (lambda items: items[1].update(source="cccc"), "items[2].source"),
        (lambda items: items[0].update(filename="other.jpg"), "items[1].filename"),
        (lambda items: items.pop(), "items.length"),
    ],
    ids=["order", "quality", "variant", "filename", "count"],
)
def test_media_drift_is_regression_even_when_tests_pass(mutate: Any, field: str) -> None:
    """測試全數通過但排序、品質、選用版本、檔名或數量改變時，仍列出案例與欄位並阻擋。"""
    candidate = side("1.32.21")
    mutate(candidate["cases"]["x-mixed"]["outcome"]["items"])
    result = compare.evaluate(side(), candidate)
    assert result["decision"] == "incompatible"
    assert result["deployable"] is False
    (entry,) = result["regressions"]
    assert entry["check"] == "case:x-mixed"
    assert field in {item["field"] for item in entry["differences"]}


def test_error_code_drift_is_regression() -> None:
    """公開錯誤碼改變視為新回歸。"""
    candidate = side("1.32.21")
    candidate["cases"]["x-error"]["outcome"]["error_code"] = "extraction_failed"
    result = compare.evaluate(side(), candidate)
    assert result["decision"] == "incompatible"
    assert result["regressions"][0]["differences"] == [
        {"field": "error_code", "baseline": "post_unavailable", "candidate": "extraction_failed"}
    ]


def test_failures_are_split_by_side() -> None:
    """既有失敗、新回歸與改善分開列出。"""
    baseline, candidate = side(), side("1.32.21")
    for name, before, after in (
        ("both", "failed", "failed"),
        ("worse", "passed", "failed"),
        ("better", "failed", "passed"),
    ):
        baseline["suites"]["api"]["tests"][name] = before
        candidate["suites"]["api"]["tests"][name] = after
    result = compare.evaluate(baseline, candidate)
    assert [item["check"] for item in result["existing_failures"]] == ["api:both"]
    assert [item["check"] for item in result["regressions"]] == ["api:worse"]
    assert [item["check"] for item in result["improvements"]] == ["api:better"]
    assert result["decision"] == "incompatible"


def test_existing_failure_alone_blocks_compatibility() -> None:
    """兩版同樣失敗代表該項沒有證據，不能視為離線相符。"""
    baseline, candidate = side(), side("1.32.21")
    for data in (baseline, candidate):
        data["cases"]["x-mixed"]["status"] = "failed"
    result = compare.evaluate(baseline, candidate)
    assert result["decision"] == "incomplete"
    assert result["existing_failures"][0]["check"] == "case:x-mixed"


def test_repaired_error_code_is_improvement_needing_review() -> None:
    """錯誤碼恢復正常時保留改善紀錄，但語意已改變，仍須人工審閱而不判定離線相符。"""
    baseline, candidate = side(), side("1.32.21")
    baseline["cases"]["x-error"].update(status="failed", outcome={"error_code": "other"})
    result = compare.evaluate(baseline, candidate)
    assert [item["check"] for item in result["improvements"]] == ["case:x-error"]
    assert result["regressions"] == []
    assert result["decision"] == "incompatible"
    assert result["deployable"] is False


def test_repaired_count_with_lower_quality_needs_review() -> None:
    """數量恢復但首圖寬度由 1600 降至 640：列為改善並列出兩項差異，不得視為相符。"""
    baseline, candidate = side(), side("1.32.21")
    before = baseline["cases"]["x-mixed"]
    before["status"] = "failed"
    before["outcome"]["items"].pop()
    before["outcome"]["count"] = 1
    candidate["cases"]["x-mixed"]["outcome"]["items"][0]["width"] = 640
    result = compare.evaluate(baseline, candidate)
    (entry,) = result["improvements"]
    changes = {
        item["field"]: (item["baseline"], item["candidate"]) for item in entry["differences"]
    }
    assert changes["count"] == (1, 2) and changes["items[1].width"] == (1600, 640)
    assert result["regressions"] == []
    assert result["decision"] == "incompatible" and result["deployable"] is False
    text = compare.render({"revision": "abc", "dirty": False, **result})
    assert "### 改善（1）" in text and "`case:x-mixed`（含語意差異，須人工審閱）" in text
    assert "`1600` → `640`" in text and "不可部署" in text


def test_cli_text_json_and_exit_code_agree(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """操作指南的改善範例與實際輸出一致，且文字、JSON 與退出碼對應同一決策。"""
    improved, existing = side("1.32.21"), side("1.32.21")
    before, failing = side(), side()
    before["cases"]["x-mixed"]["status"] = "failed"
    before["cases"]["x-mixed"]["outcome"]["items"].pop()
    before["cases"]["x-mixed"]["outcome"]["count"] = 1
    improved["cases"]["x-mixed"]["outcome"]["items"][0]["width"] = 640
    for data in (failing, existing):
        data["cases"]["x-error"]["status"] = "failed"
    guide = (PROJECT_ROOT / "OPERATIONS.md").read_text(encoding="utf-8")
    output = tmp_path / "report.json"
    for baseline, candidate, decision, code in (
        (side(), side("1.32.21"), "offline_match", 0),
        (before, improved, "incompatible", 1),
        (failing, existing, "incomplete", 2),
    ):
        result = {
            "revision": "abc",
            "dirty": False,
            **compare.evaluate(baseline, candidate),
        }
        monkeypatch.setattr(compare, "compare", lambda _version, value=result: value)
        assert compare.main(["--candidate", "1.32.21", "--output", str(output)]) == code
        text = capsys.readouterr().out
        saved = json.loads(output.read_text(encoding="utf-8"))
        assert (saved["decision"], saved["deployable"]) == (decision, False)
        assert compare.DECISIONS[decision][0] in text and "不可部署" in text
        if decision == "incompatible":
            for line in (
                "`case:x-mixed`（含語意差異，須人工審閱）",
                "`items[1].width`：`1600` → `640`",
            ):
                assert line in text and line in guide


def test_test_only_recovery_can_match_offline() -> None:
    """單純測試恢復且沒有案例語意差異時可通過，改善仍列出。"""
    baseline, candidate = side(), side("1.32.21")
    baseline["suites"]["api"]["tests"]["better"] = "failed"
    candidate["suites"]["api"]["tests"]["better"] = "passed"
    result = compare.evaluate(baseline, candidate)
    assert [item["check"] for item in result["improvements"]] == ["api:better"]
    assert result["decision"] == "offline_match" and result["deployable"] is False


def drop_suite(data: dict[str, Any]) -> None:
    """移除一個必要測試套件。"""
    del data["suites"]["contract"]


def crash_suite(data: dict[str, Any]) -> None:
    """模擬測試套件中途結束，沒有完整結果。"""
    data["suites"]["api"] = {"completed": False, "tests": {}}


def drop_test(data: dict[str, Any]) -> None:
    """模擬候選少收集到一項測試，兩端測試集合不同。"""
    data["suites"]["diagnostics"]["tests"] = {}


def skip_test(data: dict[str, Any]) -> None:
    """模擬候選略過一項測試。"""
    data["suites"]["api"]["tests"]["api.test_ok"] = "skipped"


def block_case(data: dict[str, Any]) -> None:
    """模擬候選呼叫未準備的端點。"""
    data["cases"]["x-mixed"] = {"origin": "package", "status": "not_run"}


def drop_case(data: dict[str, Any]) -> None:
    """模擬候選缺少一個案例。"""
    del data["cases"]["x-mixed"]


def wrong_version(data: dict[str, Any]) -> None:
    """模擬實際安裝版本與指定候選不同。"""
    data["packages"]["gallery-dl"] = "1.32.20"


@pytest.mark.parametrize(
    "mutate",
    [drop_suite, crash_suite, drop_test, skip_test, block_case, drop_case, wrong_version],
)
def test_missing_evidence_is_incomplete(mutate: Any) -> None:
    """候選不符或必要驗證缺漏時不得判定離線相符，也不得標記可部署。"""
    candidate = side("1.32.21")
    mutate(candidate)
    result = compare.evaluate(side(), candidate)
    assert result["decision"] == "incomplete"
    assert result["not_run"]
    assert result["deployable"] is False


def test_unrelated_dependency_drift_is_detected() -> None:
    """gallery-dl 以外的新增、移除或版本變動都視為無關漂移。"""
    baseline = {"gallery-dl": "1", "requests": "2.32.0", "gone": "1"}
    candidate = {"gallery-dl": "2", "requests": "2.33.0", "new": "1"}
    assert compare.dependency_drift(baseline, candidate) == ["gone", "new", "requests"]
    assert compare.dependency_drift(baseline, {**baseline, "gallery-dl": "2"}) == []


def test_candidate_copy_updates_only_pin_and_license(tmp_path: Path) -> None:
    """候選副本只改 pin 與授權版本，其餘依賴維持原樣。"""
    (tmp_path / "LICENSES").mkdir()
    for name in ("pyproject.toml", "LICENSES/gallery-dl.txt"):
        (tmp_path / name).write_text((PROJECT_ROOT / name).read_text("utf-8"), "utf-8")
    current = compare.read_project_pin()
    compare.pin_candidate(tmp_path, current, "9.8.7")
    project = (tmp_path / "pyproject.toml").read_text("utf-8")
    license_text = (tmp_path / "LICENSES" / "gallery-dl.txt").read_text("utf-8")
    assert project == (PROJECT_ROOT / "pyproject.toml").read_text("utf-8").replace(
        f"gallery-dl=={current}", "gallery-dl==9.8.7"
    )
    assert license_text.count("9.8.7") == 3 and current not in license_text


@pytest.mark.parametrize("version", ["1.33.0rc1", "1.33.0.dev1", ">=1.33", "latest", "1.33.*"])
def test_only_exact_stable_version_is_accepted(version: str) -> None:
    """預發版、範圍或非版本字串在建立環境前就拒絕。"""
    with pytest.raises(SystemExit) as error:
        compare.main(["--candidate", version])
    assert error.value.code == 2


def test_junit_names_drop_parameters(tmp_path: Path) -> None:
    """測試參數可能含網址，只保留函數名稱與參數雜湊；重複執行時識別一致。"""
    path = tmp_path / "junit.xml"
    path.write_text(
        '<testsuites><testsuite><testcase classname="tests.a" name="test_x[https://cdn/secret]"/>'
        '<testcase classname="tests.a" name="test_y"><failure message="https://cdn/secret"/>'
        '</testcase><testcase classname="tests.a" name="test_z"><skipped/></testcase>'
        "</testsuite></testsuites>",
        encoding="utf-8",
    )
    tests = compare.read_junit(path)
    assert "secret" not in json.dumps(tests)
    assert sorted(tests.values()) == ["failed", "passed", "skipped"]
    assert tests == compare.read_junit(path)


def test_environment_excludes_service_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    """子程序不繼承服務設定與 Cookie 路徑，也不沿用主工作區的虛擬環境。"""
    monkeypatch.setenv("SNS_MEDIA_X_COOKIE_FILE", "/private/cookie")
    monkeypatch.setenv("VIRTUAL_ENV", "/main/.venv")
    monkeypatch.setenv("PYTHONPATH", "/main/src")
    environment = compare.isolated_environment()
    assert not [key for key in environment if key.startswith("SNS_MEDIA_")]
    assert "VIRTUAL_ENV" not in environment and "PYTHONPATH" not in environment


def test_rendered_report_lists_sections_and_pending_items() -> None:
    """摘要列出兩端版本、四種分流與待驗項目，明示不可部署。"""
    candidate = side("1.32.21")
    candidate["cases"]["x-mixed"]["outcome"]["items"][1]["width"] = 640
    text = compare.render({"revision": "abc", "dirty": True, **compare.evaluate(side(), candidate)})
    for expected in ("1.32.20", "1.32.21", "新回歸", "既有失敗", "改善", "未執行", "不可部署"):
        assert expected in text
    assert "items[2].width" in text and "未提交" in text


def test_probe_runs_real_package_without_leaking_media_urls() -> None:
    """探針以目前安裝的真實套件跑完全部案例，結果符合預期且不含網址。"""
    completed = subprocess.run(
        [sys.executable, "scripts/gallery_case_probe.py"],
        cwd=PROJECT_ROOT,
        env=compare.isolated_environment(),
        capture_output=True,
        text=True,
        check=True,
        timeout=120,
    )
    report = json.loads(completed.stdout)
    assert {name: case["status"] for name, case in report["cases"].items()} == dict.fromkeys(
        report["cases"], "passed"
    )
    assert {case["origin"] for case in report["cases"].values()} == {"package", "fixture"}
    assert "://" not in completed.stdout
    assert report["packages"]["gallery-dl"] == compare.read_project_pin()


SECRETS = ("sessionid=FAKE_SECRET", "https://cdn.example/private.mp4", '[[3, "DATAJOB_RAW"')
PROBE_TEMPLATE = """import json
print(json.dumps({{"packages": {{"gallery-dl": {pin!r}}}, "cases": {{
    "x": {{"origin": "package", "status": "passed", "outcome": {{"author": {label!r}}}}}}}}}))
"""


@pytest.fixture
def repository(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """建立已提交探針的暫存儲存庫；以假 uv 直接執行 Python，不建立環境或連線。"""
    root = tmp_path / "repo"
    (root / "scripts").mkdir(parents=True)
    (root / "LICENSES").mkdir()
    for name in compare.PINNED_FILES:
        shutil.copy(PROJECT_ROOT / name, root / name)
    pin = compare.read_project_pin()
    (root / "scripts/gallery_case_probe.py").write_text(
        PROBE_TEMPLATE.format(pin=pin, label="committed"), encoding="utf-8"
    )
    binary = tmp_path / "bin"
    binary.mkdir()
    fake = binary / "uv"
    fake.write_text(
        f'#!/bin/sh\n[ "$1" = run ] || exit 0\nshift 5\nexec {sys.executable} "$@"\n',
        encoding="utf-8",
    )
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{binary}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setattr(compare, "ROOT", root)
    monkeypatch.setattr(compare, "SUITES", {})
    commit(root, "init", "-q")
    commit(root, "add", ".")
    commit(root, "commit", "-qm", "fixture")
    return root


def commit(root: Path, *arguments: str) -> None:
    """在暫存儲存庫執行 git，固定作者且不讀取使用者設定的簽章。"""
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *arguments],
        cwd=root,
        check=True,
        env={**os.environ, "GIT_CONFIG_GLOBAL": os.devnull},
    )


def test_both_sides_run_the_committed_probe(repository: Path) -> None:
    """工作區探針有未提交修改時，兩端仍執行同一提交的版本，並保留及提示本機修改。"""
    pin = compare.read_project_pin()
    local = repository / "scripts/gallery_case_probe.py"
    changed = PROBE_TEMPLATE.format(pin=pin, label="uncommitted")
    local.write_text(changed, encoding="utf-8")
    seen: list[dict[str, Any]] = []
    original = compare.evaluate

    def capture(baseline: Any, candidate: Any) -> dict[str, Any]:
        """保存兩端實際結果供核對探針來源。"""
        seen.extend((baseline, candidate))
        return original(baseline, candidate)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(compare, "evaluate", capture)
        result = compare.compare(pin)
    assert [data["cases"]["x"]["outcome"]["author"] for data in seen] == ["committed"] * 2
    assert result["decision"] == "offline_match" and result["dirty"] is True
    head = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=repository, capture_output=True, text=True, check=True
    )
    assert result["revision"] == head.stdout.strip()
    assert local.read_text(encoding="utf-8") == changed


def test_missing_committed_probe_stops_without_fallback(
    repository: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """提交內沒有探針時停止，即使工作區有同名檔案也不改用。"""
    local = repository / "scripts/gallery_case_probe.py"
    content = local.read_text(encoding="utf-8")
    commit(repository, "rm", "-q", "scripts/gallery_case_probe.py")
    commit(repository, "commit", "-qm", "remove")
    local.parent.mkdir(exist_ok=True)
    local.write_text(content, encoding="utf-8")
    assert compare.main(["--candidate", compare.read_project_pin()]) == 2
    assert "探針" in capsys.readouterr().err
    assert local.exists()


@pytest.mark.parametrize("mode", ["exit", "timeout", "start", "invalid-output"])
def test_subprocess_failure_hides_raw_output(
    repository: Path,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    mode: str,
) -> None:
    """探針失敗、逾時、無法啟動或輸出無效時，只公開固定階段與原因，不寫報告也不含敏感值。"""
    payload = "\n".join(SECRETS)
    body = (
        f"import sys, time\nprint({payload!r})\nprint({payload!r}, file=sys.stderr, flush=True)\n"
    )
    body += {"timeout": "time.sleep(30)\n", "invalid-output": ""}.get(mode, "sys.exit(3)\n")
    (repository / "scripts/gallery_case_probe.py").write_text(body, encoding="utf-8")
    commit(repository, "commit", "-qam", "break")
    if mode == "timeout":
        monkeypatch.setattr(compare, "COMMAND_TIMEOUT_SECONDS", 1)
    if mode == "start":
        monkeypatch.setattr(compare, "RUN", (f"/missing/{SECRETS[0]}",))
    output = tmp_path / "report.json"
    code = compare.main(["--candidate", compare.read_project_pin(), "--output", str(output)])
    captured = capsys.readouterr()
    assert code == 2 and not output.exists()
    reason = {"exit": "退出碼 3", "timeout": "逾時", "start": "無法啟動"}.get(mode, "輸出格式無效")
    assert "合成案例" in captured.err and reason in captured.err
    for secret in SECRETS:
        assert secret not in captured.out + captured.err


def test_truncated_junit_is_incomplete(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """測試結果檔遭截斷時視為未完成，不以例外中止或採用部分結果。"""

    def truncated(*_args: Any, **kwargs: Any) -> subprocess.CompletedProcess[bytes]:
        """寫出不完整的 JUnit 後回報成功。"""
        path = kwargs["env"]["PYTEST_ADDOPTS"].removeprefix("--junitxml=")
        Path(path).write_text("<testsuites><testcase", encoding="utf-8")
        return subprocess.CompletedProcess([], 0)

    monkeypatch.setattr(compare.subprocess, "run", truncated)
    copy_directory = tmp_path / "baseline"
    copy_directory.mkdir()
    assert compare.run_suite(copy_directory, "api", ("pytest",))["completed"] is False


GRAPHQL = "https://www.instagram.com/api/graphql"
TWEET_API = "https://x.com/i/api/graphql/any-Query_1/TweetResultByRestId"
SHORTCODE = {"fb_api_req_friendly_name": "PolarisPostActionLoadPostQueryShortcodeQuery"}


@pytest.mark.parametrize(
    ("case", "method", "url", "data"),
    [
        ("instagram-image", "GET", "https://www.instagram.com/api/v1/media/123/info/", None),
        ("instagram-image", "POST", GRAPHQL, SHORTCODE),
        ("instagram-image", "GET", "https://www.instagram.com/", None),
        ("x-image", "GET", TWEET_API, None),
        ("x-image", "POST", "https://api.x.com/1.1/guest/activate.json", None),
    ],
)
def test_prepared_requests_are_answered(
    tmp_path: Path, case: str, method: str, url: str, data: Any
) -> None:
    """已準備的主機、方法、路徑與操作取得合成回應，不留下未準備標記。"""
    marker = tmp_path / "marker"
    response = probe.offline_response(probe.CASES[case], marker, method, url, data)
    assert response.status_code == 200 and response.content
    assert not marker.exists()


@pytest.mark.parametrize(
    ("case", "method", "url", "data"),
    [
        ("instagram-image", "GET", "https://evilinstagram.com/", None),
        ("instagram-image", "GET", "https://i.instagram.com/api/v1/media/123/info/", None),
        ("instagram-image", "GET", "http://www.instagram.com/", None),
        ("instagram-image", "GET", "https://www.instagram.com:8443/", None),
        ("instagram-image", "POST", "https://www.instagram.com/api/v1/media/123/info/", None),
        ("instagram-image", "GET", "https://www.instagram.com/api/v1/media/123/likers/", None),
        ("instagram-image", "GET", "https://www.instagram.com/api/v2/media/123/info/", None),
        ("instagram-image", "GET", GRAPHQL, SHORTCODE),
        ("instagram-image", "POST", GRAPHQL, {"fb_api_req_friendly_name": "NewQuery"}),
        ("instagram-image", "POST", GRAPHQL, None),
        ("instagram-image", "POST", "https://www.instagram.com/graphql/query", SHORTCODE),
        ("instagram-image", "GET", TWEET_API, None),
        ("instagram-rate-limited", "GET", "https://www.instagram.com/new/", None),
        ("instagram-login-redirect", "GET", "https://i.instagram.com/", None),
        ("x-image", "GET", "https://example.com/i/api/graphql/a/TweetResultByRestId", None),
        ("x-image", "GET", "https://x.com/other/TweetResultByRestId", None),
        ("x-image", "POST", TWEET_API, None),
        ("x-image", "GET", "https://api.x.com/1.1/guest/activate.json", None),
        ("x-image", "GET", "https://www.instagram.com/", None),
    ],
)
def test_unprepared_requests_are_marked_and_blocked(
    tmp_path: Path, case: str, method: str, url: str, data: Any
) -> None:
    """未知主機、相似尾碼、錯誤方法、路徑或操作不套用成功、登入或 429 回應，也不連外。"""
    marker = tmp_path / "marker"
    with pytest.raises(requests.exceptions.ConnectionError):
        probe.offline_response(probe.CASES[case], marker, method, url, data)
    assert marker.exists()


def test_case_with_unprepared_request_is_not_run(tmp_path: Path) -> None:
    """真實套件發出未準備的請求時，該案列為未執行，而非套件自行處理後的錯誤碼。"""
    mismatched = probe.CASES["instagram-image"]
    outcome = probe.run_package_case("x-image", mismatched, tmp_path)
    assert outcome == {"origin": "package", "status": "not_run"}
