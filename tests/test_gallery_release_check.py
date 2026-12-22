"""以合成版本索引驗證 gallery-dl 穩定新版通知：選版規則、固定摘要與失敗退出碼，不連線 PyPI。"""

import json
import urllib.error
from pathlib import Path
from typing import Any

import pytest
from packaging.tags import platform_tags

from scripts import check_gallery_release as release

PROJECT_ROOT = Path(__file__).parents[1]
WORKFLOW = PROJECT_ROOT / ".github" / "workflows" / "gallery-dl-release-check.yml"


def entry(
    version: str, *, requires: str | None = ">=3.8", yanked: bool | str = False, kind: str = "whl"
) -> dict[str, Any]:
    """建立單一發行檔案的索引項目。"""
    suffix = "-py3-none-any.whl" if kind == "whl" else ".tar.gz"
    return {
        "filename": f"gallery_dl-{version}{suffix}",
        "requires-python": requires,
        "yanked": yanked,
    }


def index(*files: dict[str, Any]) -> dict[str, Any]:
    """建立符合 PyPI simple JSON 結構的最小索引。"""
    return {"meta": {"api-version": "1.4"}, "name": "gallery-dl", "files": list(files)}


@pytest.mark.parametrize(
    ("files", "expected"),
    [
        ([entry("1.32.9"), entry("1.32.20"), entry("1.32.21")], "1.32.21"),
        ([entry("1.32.20"), entry("1.33.0rc1"), entry("1.33.0.dev1"), entry("1.32.21")], "1.32.21"),
        (
            [entry("1.32.20"), entry("1.32.21", yanked="broken"), entry("1.32.22", yanked=True)],
            None,
        ),
        ([entry("1.32.20"), entry("1.33.0", requires=">=3.13"), entry("1.32.21")], "1.32.21"),
        ([entry("1.32.20"), entry("1.32.21", requires=None)], "1.32.21"),
        ([entry("1.32.20"), entry("1.32.19")], None),
        (
            [entry("1.32.20"), entry("1.32.21", yanked=True), entry("1.32.21", kind="sdist")],
            "1.32.21",
        ),
    ],
    ids=[
        "standard-order",
        "prerelease",
        "yanked",
        "python",
        "no-python",
        "current",
        "partial-yank",
    ],
)
def test_selects_latest_applicable_stable_version(
    files: list[dict[str, Any]], expected: str | None
) -> None:
    """依標準版本排序，只採未撤回且適用 Python 3.12 的穩定版；沒有更新時回傳 None。"""
    result = release.select_release(index(*files), "1.32.20")
    assert (str(result.newer) if result.newer else None) == expected
    assert result.current_available


def wheel(version: str, tags: str, *, name: str = "gallery_dl") -> dict[str, Any]:
    """建立指定名稱與標籤的 wheel 項目，不附 Python 條件。"""
    return {"filename": f"{name}-{version}-{tags}.whl", "requires-python": None, "yanked": False}


def source(version: str, *, name: str = "gallery_dl") -> dict[str, Any]:
    """建立不附 Python 條件的來源發行檔項目。"""
    return {"filename": f"{name}-{version}.tar.gz", "requires-python": None, "yanked": False}


@pytest.mark.parametrize(
    ("files", "expected"),
    [
        ([wheel("9.0", "py3-none-any", name="other")], None),
        ([source("9.0", name="gallery_dl_extra")], None),
        ([wheel("9.0", "cp313-cp313-any")], None),
        ([wheel("9.0", "cp312-cp311-any")], None),
        ([wheel("9.0", "cp312-cp312-win_arm64")], None),
        ([wheel("9.0", "py2-none-any")], None),
        ([wheel("9.0", "py2.py3-none-any")], "9.0"),
        ([wheel("9.0", f"cp312-cp312-{next(iter(platform_tags()))}")], "9.0"),
        ([wheel("9.0", "cp313-cp313-any"), wheel("9.0", "py3-none-any")], "9.0"),
        ([wheel("9.0", "cp313-cp313-any"), source("9.0")], "9.0"),
        ([wheel("9.0", "cp313-cp313-any"), {**source("9.0"), "yanked": True}], None),
        ([wheel("9.0", "cp313-cp313-any"), source("1.32.21")], "1.32.21"),
        ([source("9.0", name="Gallery.DL")], "9.0"),
    ],
    ids=[
        "other-wheel",
        "other-sdist",
        "cp313-only",
        "abi",
        "platform",
        "py2",
        "universal",
        "native",
        "mixed-wheels",
        "mixed-sdist",
        "mixed-yanked",
        "fallback",
        "normalized-name",
    ],
)
def test_files_must_match_package_and_target(
    files: list[dict[str, Any]], expected: str | None
) -> None:
    """逐檔核對套件名稱與 wheel 標籤；同版只要有一個適用檔案即可參與排序。"""
    result = release.select_release(index(entry("1.32.20"), *files), "1.32.20")
    assert (str(result.newer) if result.newer else None) == expected


def test_no_applicable_file_exits_unconfirmed(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """只有不適用的檔案時回傳 2，不宣稱已是最新版。"""
    payload = index(wheel("9.0", "cp313-cp313-any"), source("9.0", name="other"))
    code, out = run_offline(tmp_path, json.dumps(payload), capsys)
    assert code == 2
    assert "無法確認" in out and "9.0" not in out and "沒有較新" not in out


def test_unparseable_legacy_filename_is_ignored() -> None:
    """個別舊檔名不合規時略過，不影響其餘版本判斷。"""
    legacy = {"filename": "gallery_dl-0.6.3_py3-none-any.whl", "yanked": False}
    result = release.select_release(index(legacy, entry("1.32.20"), entry("1.32.21")), "1.32.20")
    assert str(result.newer) == "1.32.21"


@pytest.mark.parametrize(
    "payload",
    [
        [],
        {},
        {"name": "gallery-dl", "files": []},
        {"name": "other", "files": [entry("1.32.21")]},
        {"name": "gallery-dl", "files": ["x"]},
        {"name": "gallery-dl", "files": [{"filename": "gallery_dl-1.32.21.tar.gz"}]},
        {"name": "gallery-dl", "files": [{**entry("1.32.21"), "requires-python": "bad"}]},
        {"name": "gallery-dl", "files": [entry("1.33.0rc1")]},
    ],
)
def test_invalid_index_is_unconfirmed(payload: Any) -> None:
    """結構無效或沒有任何適用穩定版時視為無法確認，不當成已是最新版。"""
    with pytest.raises(release.ReleaseCheckError):
        release.select_release(payload, "1.32.20")


def run_offline(
    tmp_path: Path, content: str, capsys: pytest.CaptureFixture[str]
) -> tuple[int, str]:
    """以離線索引檔執行 CLI，回傳退出碼與摘要。"""
    path = tmp_path / "index.json"
    path.write_text(content, encoding="utf-8")
    return release.main(["--index-file", str(path)]), capsys.readouterr().out


def test_cli_reports_exact_version_and_official_links(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """有新版時摘要含目前與候選精確版本及官方連結，並說明不會自動升級。"""
    monkeypatch.setattr(release, "read_project_pin", lambda: "1.32.20")
    payload = index(entry("1.32.20"), entry("1.32.21"), entry("1.33.0rc1"))
    code, out = run_offline(tmp_path, json.dumps(payload), capsys)
    assert code == 0
    assert "1.32.20" in out and "1.32.21" in out and "1.33.0" not in out
    assert "https://codeberg.org/mikf/gallery-dl/releases/tag/v1.32.21" in out
    assert "https://pypi.org/project/gallery-dl/1.32.21/" in out
    assert "不會自動升級" in out


def test_cli_reports_no_newer_version(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """已是最新適用穩定版時退出碼為 0。"""
    monkeypatch.setattr(release, "read_project_pin", lambda: "1.32.20")
    code, out = run_offline(tmp_path, json.dumps(index(entry("1.32.20"))), capsys)
    assert code == 0
    assert "沒有較新的適用穩定版" in out


def test_withdrawn_current_version_is_flagged(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """目前 pin 已撤回時明確提醒，不只顯示沒有新版。"""
    monkeypatch.setattr(release, "read_project_pin", lambda: "1.32.20")
    payload = index(entry("1.32.19"), entry("1.32.20", yanked=True))
    code, out = run_offline(tmp_path, json.dumps(payload), capsys)
    assert code == 0
    assert "目前版本不在適用的穩定版清單" in out


def test_cli_malformed_file_is_nonzero(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """格式錯誤時顯示無法確認並回傳非零，不宣稱已是最新版。"""
    code, out = run_offline(tmp_path, "{", capsys)
    assert code == 2
    assert "無法確認" in out and "沒有較新" not in out


@pytest.mark.parametrize("error", [TimeoutError("private"), urllib.error.URLError("private")])
def test_cli_network_failure_is_nonzero(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], error: Exception
) -> None:
    """查詢逾時或連線失敗時回傳非零，訊息不含底層例外內容。"""

    def fail(*_args: object, **_kwargs: object) -> None:
        """模擬連線失敗。"""
        raise error

    monkeypatch.setattr(release.urllib.request, "urlopen", fail)
    assert release.main([]) == 2
    out = capsys.readouterr().out
    assert "無法確認" in out and "private" not in out


def test_oversized_response_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    """回應超過上限即停止，不解析被截斷的內容。"""
    import io

    monkeypatch.setattr(release, "MAX_INDEX_BYTES", 10)
    monkeypatch.setattr(release.urllib.request, "urlopen", lambda *_a, **_k: io.BytesIO(b"x" * 11))
    with pytest.raises(release.ReleaseCheckError):
        release.fetch_index()


def test_workflow_is_scheduled_manual_and_read_only() -> None:
    """工作流程只有每週與手動觸發、唯讀權限，僅寫 Actions 摘要，不安裝候選或建立議題。"""
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "schedule:" in text and "workflow_dispatch:" in text
    assert "pull_request" not in text and "push:" not in text
    assert "permissions:\n  contents: read\n" in text
    assert "write" not in text
    assert "persist-credentials: false" in text
    assert "scripts/check_gallery_release.py" in text and "GITHUB_STEP_SUMMARY" in text
    # 以 tee 寫摘要時須保留檢查本身的非零退出碼；明示 bash 才會啟用 pipefail。
    assert "shell: bash" in text
    for forbidden in ("uv lock", "compare_gallery_versions", "gh ", "git push", "secrets."):
        assert forbidden not in text
