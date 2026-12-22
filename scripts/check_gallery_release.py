"""唯讀檢查 PyPI 上較新的 gallery-dl 穩定版，輸出 Markdown 摘要供管理者人工審閱。

只比對版本，不安裝、不改動 pin 或鎖檔，也不執行候選。退出碼：0 已完成比對（不論有無新版），
2 無法確認（逾時、連線失敗或索引格式無效），此時不宣稱已是最新版。
"""

from __future__ import annotations

import argparse
import json
import sys
import tomllib
import urllib.request
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from packaging.specifiers import InvalidSpecifier, SpecifierSet
from packaging.tags import Tag, compatible_tags, cpython_tags
from packaging.utils import (
    InvalidSdistFilename,
    InvalidWheelFilename,
    parse_sdist_filename,
    parse_wheel_filename,
)
from packaging.version import Version

ROOT = Path(__file__).resolve().parents[1]
INDEX_URL = "https://pypi.org/simple/gallery-dl/"
INDEX_ACCEPT = "application/vnd.pypi.simple.v1+json"
RELEASE_URL = "https://codeberg.org/mikf/gallery-dl/releases/tag/v{version}"
PYPI_URL = "https://pypi.org/project/gallery-dl/{version}/"
MAX_INDEX_BYTES = 5_000_000
TIMEOUT_SECONDS = 20
# 專案與映像固定使用 Python 3.12；以最低修訂版判斷，避免高估相容範圍。
TARGET_PYTHON = "3.12.0"
PACKAGE = "gallery-dl"


class ReleaseCheckError(Exception):
    """版本來源無法確認；訊息固定，不含底層例外或回應內容。"""


@dataclass(frozen=True)
class ReleaseCheck:
    """一次比對結果；newer 為 None 表示沒有較新的適用穩定版。"""

    current: Version
    newer: Version | None
    current_available: bool


def read_project_pin(root: Path = ROOT) -> str:
    """從 pyproject.toml 讀取唯一的 gallery-dl 精確 pin。"""
    project = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    pins = [
        item.removeprefix("gallery-dl==")
        for item in project["project"]["dependencies"]
        if item.startswith("gallery-dl==")
    ]
    if len(pins) != 1:
        raise ReleaseCheckError("專案沒有唯一的 gallery-dl 精確 pin")
    return pins[0]


def fetch_index() -> Any:
    """在時間與大小上限內取得 PyPI JSON 索引；任何連線或解析失敗都轉成固定錯誤。"""
    request = urllib.request.Request(INDEX_URL, headers={"Accept": INDEX_ACCEPT})
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
            body = response.read(MAX_INDEX_BYTES + 1)
    except OSError as error:
        raise ReleaseCheckError("版本來源連線失敗或逾時") from error
    if len(body) > MAX_INDEX_BYTES:
        raise ReleaseCheckError("版本來源回應超過大小上限")
    return parse_index(body)


def parse_index(body: bytes) -> Any:
    """解析索引 JSON；格式錯誤視為無法確認。"""
    try:
        return json.loads(body)
    except ValueError as error:
        raise ReleaseCheckError("版本來源不是有效的 JSON") from error


def target_tags() -> frozenset[Tag]:
    """列出 CPython 3.12 在執行檢查的平台上可安裝的 wheel 標籤。

    直譯器與 ABI 固定為 3.12，不受執行本工具的 Python 版本影響；平台則取自本機，不代表部署映像。
    """
    return frozenset(
        (
            *cpython_tags(python_version=(3, 12), abis=["cp312"]),
            *compatible_tags(python_version=(3, 12), interpreter="cp312"),
        )
    )


def select_release(index: Any, current: str) -> ReleaseCheck:
    """從索引逐檔篩選，選出適用 Python 3.12、未撤回的最高穩定版，並與目前 pin 比較。

    檔名不合規（上游早期發行）、屬於其他套件或 wheel 標籤不符時只略過該檔；欄位結構錯誤則整體
    視為無法確認。同版只要仍有一個適用檔案就視為可取得，與安裝工具的行為一致。
    """
    if not isinstance(index, dict) or index.get("name") != "gallery-dl":
        raise ReleaseCheckError("版本來源格式無效")
    files = index.get("files")
    if not isinstance(files, list):
        raise ReleaseCheckError("版本來源格式無效")
    supported_tags = target_tags()
    versions: set[Version] = set()
    for item in files:
        if (
            not isinstance(item, dict)
            or not isinstance(item.get("filename"), str)
            or not isinstance(item.get("yanked"), bool | str)
            or not isinstance(item.get("requires-python"), str | None)
        ):
            raise ReleaseCheckError("版本來源格式無效")
        filename = item["filename"]
        try:
            if filename.endswith(".whl"):
                name, version, _build, tags = parse_wheel_filename(filename)
                installable = not tags.isdisjoint(supported_tags)
            else:
                name, version = parse_sdist_filename(filename)
                installable = True
        except (InvalidWheelFilename, InvalidSdistFilename):
            continue
        try:
            supported = SpecifierSet(item.get("requires-python") or "").contains(TARGET_PYTHON)
        except InvalidSpecifier as error:
            raise ReleaseCheckError("版本來源格式無效") from error
        if name != PACKAGE or not installable:
            continue
        if supported and item["yanked"] is False and not version.is_prerelease:
            versions.add(version)
    if not versions:
        raise ReleaseCheckError("版本來源沒有任何適用的穩定版")
    pinned = Version(current)
    latest = max(versions)
    return ReleaseCheck(pinned, latest if latest > pinned else None, pinned in versions)


def render(result: ReleaseCheck) -> str:
    """產生固定格式 Markdown；版本字串來自解析後的標準形式，不輸出索引原文。"""
    lines = ["## gallery-dl 版本檢查", "", f"- 目前版本：`{result.current}`"]
    if not result.current_available:
        lines.append("- 注意：目前版本不在適用的穩定版清單，可能已被上游撤回，請人工核對。")
    if result.newer is None:
        lines.append("- 結果：沒有較新的適用穩定版。")
    else:
        lines += [
            f"- 可評估的穩定新版：`{result.newer}`",
            f"- 官方版本說明：{RELEASE_URL.format(version=result.newer)}",
            f"- PyPI：{PYPI_URL.format(version=result.newer)}",
            "",
            "這只是通知，不會自動升級。請先人工核對版本說明，再依 OPERATIONS.md 執行雙版本對照。",
        ]
    return "\n".join(lines) + "\n"


def main(arguments: Sequence[str] | None = None) -> int:
    """執行一次檢查並把摘要寫到標準輸出。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--index-file", type=Path, help="改用離線 PyPI simple JSON 樣本，不連線")
    options = parser.parse_args(arguments)
    try:
        index = (
            parse_index(options.index_file.read_bytes()) if options.index_file else fetch_index()
        )
        result = select_release(index, read_project_pin())
    except ReleaseCheckError as error:
        print(f"## gallery-dl 版本檢查\n\n無法確認是否有新版：{error}。")
        return 2
    print(render(result), end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
