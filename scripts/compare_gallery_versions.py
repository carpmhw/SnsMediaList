"""在兩份隔離副本比較目前與指定候選 gallery-dl 的契約測試及合成案例語意。

兩端都取自 HEAD 並各有 uv 環境；只有候選副本會改 pin、鎖檔與授權版本，主工作區不變。
報告不含媒體網址、DataJob 或原始測試輸出，也不會標記可部署：候選映像須另行驗證。
退出碼：0 離線結果相符，1 有新回歸或語意差異，2 證據不足或無法比較。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import tomllib
import xml.etree.ElementTree as ElementTree
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from packaging.version import InvalidVersion, Version

from scripts.check_gallery_release import ROOT, ReleaseCheckError, read_project_pin

PACKAGE = "gallery-dl"
RUN = ("uv", "run", "--locked", "--extra", "dev")
COMMAND_TIMEOUT_SECONDS = 900
SUITES: dict[str, tuple[str, ...]] = {
    "contract": ("python", "scripts/verify_gallery_contract.py"),
    "api": ("pytest", "-q", "tests/api"),
    "diagnostics": (
        "pytest",
        "-q",
        "tests/integration/test_extraction_diagnostics.py",
        "tests/integration/test_mcp_diagnostics.py",
        "tests/unit/test_errors.py",
        "tests/unit/test_logging.py",
    ),
}
PROBE = "scripts/gallery_case_probe.py"
PINNED_FILES = ("pyproject.toml", "uv.lock", "LICENSES/gallery-dl.txt")
PENDING = (
    "人工核對官方 release notes 與授權變更",
    "以唯一 tag 建置候選映像並記錄 image ID",
    "對同一 image ID 完成容器執行驗證（gallery-dl 版本、/healthz 與執行限制）",
    "對同一 image ID 執行 security_gate.py --image",
)
DECISIONS = {
    "offline_match": ("離線結果相符", 0),
    "incompatible": ("有新回歸或語意差異，須人工判讀，不可自動判定相容", 1),
    "incomplete": ("證據不足，無法判定相容", 2),
}


class CompareError(Exception):
    """無法完成比較；訊息只含階段與可公開的原因。"""


def isolated_environment() -> dict[str, str]:
    """建立子程序環境：排除服務設定（含 Cookie 路徑）與主工作區的 Python／uv 指向。"""
    blocked = {
        "VIRTUAL_ENV",
        "PYTHONPATH",
        "PYTHONHOME",
        "PYTEST_ADDOPTS",
        "UV_PROJECT_ENVIRONMENT",
    }
    return {
        key: value
        for key, value in os.environ.items()
        if key not in blocked and not key.startswith("SNS_MEDIA_")
    }


def run(command: Sequence[str], directory: Path, stage: str, **extra: str) -> str:
    """在指定目錄執行必要指令；失敗即中止比較。

    子程序輸出可能含憑證、媒體網址或 DataJob，因此錯誤只帶固定階段、原因與退出碼，不引用任何原文。
    """
    try:
        completed = subprocess.run(
            command,
            cwd=directory,
            env={**isolated_environment(), **extra},
            capture_output=True,
            text=True,
            check=False,
            timeout=COMMAND_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired:
        raise CompareError(f"{stage}：指令逾時") from None
    except OSError:
        raise CompareError(f"{stage}：指令無法啟動") from None
    if completed.returncode:
        raise CompareError(f"{stage}：指令失敗（退出碼 {completed.returncode}）")
    return completed.stdout


def workspace_state() -> tuple[str, ...]:
    """記錄主工作區狀態與三個版本檔雜湊，用來確認比較前後沒有變動。"""
    digests = (hashlib.sha256((ROOT / name).read_bytes()).hexdigest() for name in PINNED_FILES)
    return (run(("git", "status", "--porcelain"), ROOT, "讀取工作區狀態"), *digests)


def pin_candidate(copy: Path, current: str, candidate: str) -> None:
    """只在副本把 pin 與授權聲明換成候選版本；鎖檔由 uv 另行更新。"""
    for name, old, new in (
        ("pyproject.toml", f"{PACKAGE}=={current}", f"{PACKAGE}=={candidate}"),
        ("LICENSES/gallery-dl.txt", current, candidate),
    ):
        path = copy / name
        text = path.read_text(encoding="utf-8")
        if old not in text:
            raise CompareError(f"同步候選版本：{name} 沒有目前版本")
        path.write_text(text.replace(old, new), encoding="utf-8")


def read_lock(copy: Path) -> dict[str, str]:
    """讀取鎖檔中各套件版本；同名多版本合併，避免漏看漂移。"""
    lock = tomllib.loads((copy / "uv.lock").read_text(encoding="utf-8"))
    versions: dict[str, list[str]] = {}
    for item in lock["package"]:
        versions.setdefault(item["name"], []).append(item.get("version", ""))
    return {name: ",".join(sorted(values)) for name, values in versions.items()}


def dependency_drift(baseline: Mapping[str, str], candidate: Mapping[str, str]) -> list[str]:
    """列出 gallery-dl 以外版本不同、新增或移除的套件。"""
    names = (baseline.keys() | candidate.keys()) - {PACKAGE}
    return sorted(name for name in names if baseline.get(name) != candidate.get(name))


def read_junit(path: Path) -> dict[str, str]:
    """讀取各測試結果；參數可能含網址，只以雜湊區分同一函數的不同參數。"""
    tests: dict[str, str] = {}
    for case in ElementTree.parse(path).getroot().iter("testcase"):
        name, _, parameters = case.get("name", "").partition("[")
        if parameters:
            name += f"[{hashlib.sha256(parameters.encode()).hexdigest()[:8]}]"
        failed = case.find("failure") is not None or case.find("error") is not None
        skipped = case.find("skipped") is not None
        status = "failed" if failed else "skipped" if skipped else "passed"
        tests[f"{case.get('classname', '')}.{name}"] = status
    return tests


def run_suite(copy: Path, name: str, arguments: Sequence[str]) -> dict[str, Any]:
    """執行一組測試；退出碼 0／1 以外或缺少結果檔都視為未完成，不解讀部分結果。"""
    report = copy.parent / f"{copy.name}-{name}.xml"
    try:
        completed = subprocess.run(
            (*RUN, *arguments),
            cwd=copy,
            env={**isolated_environment(), "PYTEST_ADDOPTS": f"--junitxml={report}"},
            capture_output=True,
            check=False,
            timeout=COMMAND_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.TimeoutExpired):
        return {"completed": False, "tests": {}}
    if completed.returncode not in (0, 1) or not report.is_file():
        return {"completed": False, "tests": {}}
    try:
        tests = read_junit(report)
    except ElementTree.ParseError:
        return {"completed": False, "tests": {}}
    # 退出碼必須與逐項結果一致，否則代表測試以外的失敗。
    consistent = (completed.returncode == 1) == ("failed" in tests.values())
    return {"completed": consistent and bool(tests), "tests": tests}


def run_side(copy: Path, version: str) -> dict[str, Any]:
    """同步一端環境，執行全部測試與合成案例；探針取自該副本，與報告所列修訂一致。"""
    label = f"{copy.name}（{version}）"
    print(f"[{label}] 建立環境", file=sys.stderr)
    run(("uv", "sync", "--locked", "--extra", "dev", "--python", "3.12"), copy, f"{label} 建立環境")
    suites = {}
    for name, arguments in SUITES.items():
        print(f"[{label}] 執行 {name}", file=sys.stderr)
        suites[name] = run_suite(copy, name, arguments)
    print(f"[{label}] 執行合成案例", file=sys.stderr)
    stage = f"{label} 合成案例"
    try:
        output = json.loads(run((*RUN, "python", PROBE), copy, stage))
    except json.JSONDecodeError:
        raise CompareError(f"{stage}：輸出格式無效") from None
    return {"expected_version": version, "suites": suites, **output}


def outcome_differences(
    baseline: Mapping[str, Any], candidate: Mapping[str, Any]
) -> list[dict[str, Any]]:
    """逐欄比較正規化語意；媒體依位置比較，因此順序改變也會列出。"""

    def flatten(outcome: Mapping[str, Any]) -> dict[str, Any]:
        """將媒體清單展開為從 1 起算的欄位名稱。"""
        fields = {key: value for key, value in outcome.items() if key != "items"}
        items = outcome.get("items")
        if items is not None:
            fields["items.length"] = len(items)
            for position, item in enumerate(items, 1):
                fields.update({f"items[{position}].{key}": value for key, value in item.items()})
        return fields

    before, after = flatten(baseline), flatten(candidate)
    return [
        {"field": key, "baseline": before.get(key), "candidate": after.get(key)}
        for key in sorted(before.keys() | after.keys())
        if before.get(key) != after.get(key)
    ]


def evaluate(baseline: Mapping[str, Any], candidate: Mapping[str, Any]) -> dict[str, Any]:
    """將兩端結果分成既有失敗、新回歸、改善與未執行，並得出離線決策。

    deployable 永遠為 False：本工具沒有候選映像的證據，不能代替容器與安全驗證。
    """
    groups: dict[str, list[dict[str, Any]]] = {
        "existing_failures": [],
        "regressions": [],
        "improvements": [],
        "not_run": [],
    }
    sides = (baseline, candidate)
    for label, data in zip(("baseline", "candidate"), sides, strict=True):
        if data["packages"].get(PACKAGE) != data["expected_version"]:
            groups["not_run"].append({"check": f"version:{label}"})
    for name in SUITES:
        before, after = (data["suites"].get(name) for data in sides)
        if not (before and after and before["completed"] and after["completed"]):
            groups["not_run"].append({"check": f"suite:{name}"})
            continue
        for test in sorted(before["tests"].keys() | after["tests"].keys()):
            states = (before["tests"].get(test), after["tests"].get(test))
            if states == ("passed", "passed"):
                continue
            if not set(states) <= {"passed", "failed"}:
                group = "not_run"
            elif states == ("failed", "failed"):
                group = "existing_failures"
            else:
                group = "regressions" if states[1] == "failed" else "improvements"
            groups[group].append({"check": f"{name}:{test}"})
    for name in sorted(baseline["cases"].keys() | candidate["cases"].keys()):
        first, second = (data["cases"].get(name) for data in sides)
        check = f"case:{name}"
        if not first or not second or "not_run" in (first["status"], second["status"]):
            groups["not_run"].append({"check": check})
            continue
        entry = {
            "check": check,
            "origin": second["origin"],
            "differences": outcome_differences(first["outcome"], second["outcome"]),
        }
        if entry["differences"]:
            repaired = (first["status"], second["status"]) == ("failed", "passed")
            groups["improvements" if repaired else "regressions"].append(entry)
        elif second["status"] == "failed":
            groups["existing_failures"].append(entry)
    # 案例恢復正常仍可能伴隨畫質等變化，改善中的語意差異同樣須人工審閱。
    if groups["regressions"] or any(e.get("differences") for e in groups["improvements"]):
        decision = "incompatible"
    elif groups["not_run"] or groups["existing_failures"]:
        decision = "incomplete"
    else:
        decision = "offline_match"
    return {
        "versions": {
            label: {
                "expected": data["expected_version"],
                "installed": data["packages"].get(PACKAGE),
            }
            for label, data in zip(("baseline", "candidate"), sides, strict=True)
        },
        "counts": {
            "tests": sum(len(suite["tests"]) for suite in candidate["suites"].values()),
            "package_cases": sum(c["origin"] == "package" for c in candidate["cases"].values()),
            "fixture_cases": sum(c["origin"] == "fixture" for c in candidate["cases"].values()),
        },
        **groups,
        "decision": decision,
        "deployable": False,
        "pending": list(PENDING),
    }


def render(report: Mapping[str, Any]) -> str:
    """產生供人工審閱的 Markdown；只含檢查名稱與白名單語意欄位。"""
    versions, counts = report["versions"], report["counts"]
    lines = [
        "## gallery-dl 雙版本對照",
        "",
        f"- 比較修訂：`{report['revision']}`",
        f"- 基準：`{versions['baseline']['expected']}`"
        f"（實際安裝 `{versions['baseline']['installed']}`）",
        f"- 候選：`{versions['candidate']['expected']}`"
        f"（實際安裝 `{versions['candidate']['installed']}`）",
        f"- 範圍：測試 {counts['tests']} 項、真實套件案例 {counts['package_cases']} 項、"
        f"靜態 fixture {counts['fixture_cases']} 項",
        f"- 離線結論：{DECISIONS[report['decision']][0]}",
        "- 部署結論：不可部署，尚待下列驗證",
    ]
    if report["dirty"]:
        lines.append("- 注意：工作區有未提交變更，本次只比較已提交的 HEAD，含其中的探針。")
    for key, title in (
        ("regressions", "新回歸與語意差異"),
        ("existing_failures", "既有失敗"),
        ("improvements", "改善"),
        ("not_run", "未執行"),
    ):
        lines += ["", f"### {title}（{len(report[key])}）", ""]
        for entry in report[key]:
            review = "（含語意差異，須人工審閱）" if entry.get("differences") else ""
            lines.append(f"- `{entry['check']}`{review}")
            lines += [
                f"  - `{item['field']}`：`{item['baseline']}` → `{item['candidate']}`"
                for item in entry.get("differences", ())
            ]
        if not report[key]:
            lines.append("- 無")
    lines += ["", "### 待驗項目", "", *(f"- {item}" for item in report["pending"])]
    return "\n".join(lines) + "\n"


def compare(candidate: str) -> dict[str, Any]:
    """建立兩份副本並執行比較；無關依賴漂移時在執行測試前停止。"""
    current = read_project_pin(ROOT)
    before = workspace_state()
    revision = run(("git", "rev-parse", "HEAD"), ROOT, "讀取修訂").strip()
    with tempfile.TemporaryDirectory(prefix="sns-gallery-compare-") as directory:
        archive = Path(directory) / "source.tar"
        run(("git", "archive", "-o", str(archive), revision), ROOT, "匯出來源")
        copies = {name: Path(directory) / name for name in ("baseline", "candidate")}
        for copy in copies.values():
            shutil.unpack_archive(archive, copy, filter="data")
            if not (copy / PROBE).is_file():
                raise CompareError(f"匯出來源：HEAD 缺少合成案例探針 {PROBE}，請先提交")
        committed = read_project_pin(copies["baseline"])
        if committed != current:
            raise CompareError("工作區的 gallery-dl pin 與 HEAD 不同，請先提交或還原")
        if candidate != current:
            pin_candidate(copies["candidate"], current, candidate)
            run(("uv", "lock", "--python", "3.12"), copies["candidate"], "更新候選鎖檔")
        drift = dependency_drift(*(read_lock(copy) for copy in copies.values()))
        if drift:
            raise CompareError(f"出現無關依賴漂移，停止比較：{', '.join(drift)}")
        baseline = run_side(copies["baseline"], current)
        updated = run_side(copies["candidate"], candidate)
        drift = dependency_drift(baseline["packages"], updated["packages"])
        if drift:
            raise CompareError(f"實際安裝環境有無關差異：{', '.join(drift)}")
    if workspace_state() != before:
        raise CompareError("比較期間主工作區有變動，結果不予採用")
    return {"revision": revision, "dirty": bool(before[0]), **evaluate(baseline, updated)}


def exact_stable_version(value: str) -> str:
    """只接受標準形式的精確穩定版本，拒絕預發版、範圍與別名。"""
    try:
        version = Version(value)
    except InvalidVersion as error:
        raise argparse.ArgumentTypeError("須為精確版本") from error
    if version.is_prerelease or version.local or str(version) != value:
        raise argparse.ArgumentTypeError("須為標準形式的精確穩定版本")
    return value


def main(arguments: Sequence[str] | None = None) -> int:
    """執行對照，摘要寫到標準輸出，並可另存 JSON 報告。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--candidate", required=True, type=exact_stable_version)
    parser.add_argument("--output", type=Path, help="另存去識別 JSON 報告")
    options = parser.parse_args(arguments)
    try:
        report = compare(options.candidate)
    except (CompareError, ReleaseCheckError) as error:
        print(f"無法比較：{error}", file=sys.stderr)
        return 2
    print(render(report), end="")
    if options.output:
        options.output.parent.mkdir(parents=True, exist_ok=True)
        options.output.write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    return DECISIONS[report["decision"]][1]


if __name__ == "__main__":
    sys.exit(main())
