"""以合成結果驗證 gallery-dl 雙版本對照的分流、決策與去識別，不建立環境或連線。"""

import copy
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from scripts import compare_gallery_versions as compare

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


def test_case_repaired_by_candidate_is_improvement() -> None:
    """基準不符預期而候選符合時列為改善。"""
    baseline, candidate = side(), side("1.32.21")
    baseline["cases"]["x-error"].update(status="failed", outcome={"error_code": "other"})
    result = compare.evaluate(baseline, candidate)
    assert [item["check"] for item in result["improvements"]] == ["case:x-error"]
    assert result["decision"] == "offline_match"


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
