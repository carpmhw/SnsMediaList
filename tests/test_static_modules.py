"""驗證前端同源 ES module 的相依方向與可提供性：子模組不反向匯入入口，匯入目標都由服務提供。"""

import re
from pathlib import Path

from fastapi.testclient import TestClient

from sns_media_list.app import create_app

STATIC = Path(__file__).parents[1] / "src" / "sns_media_list" / "static"
IMPORT = re.compile(r"^import\s+[^;]+?\s+from\s+'(?P<path>[^']+)';$", re.MULTILINE)


def imports(name: str) -> list[str]:
    """列出單一模組的靜態匯入路徑。"""
    return IMPORT.findall((STATIC / name).read_text(encoding="utf-8"))


def test_only_relative_same_origin_imports_and_no_reverse_entry_import() -> None:
    """所有匯入都是同目錄相對路徑且檔案存在；除 index.html 外沒有模組匯入 app.js。"""
    for module in sorted(STATIC.glob("*.js")):
        for path in imports(module.name):
            assert path.startswith("./") and "/" not in path[2:], (module.name, path)
            assert (STATIC / path[2:]).is_file(), (module.name, path)
            assert path != "./app.js", module.name


def test_module_graph_is_acyclic() -> None:
    """模組相依不成環，入口可依序載入。"""
    graph = {
        module.name: [path[2:] for path in imports(module.name)] for module in STATIC.glob("*.js")
    }
    visiting: set[str] = set()
    done: set[str] = set()

    def visit(name: str) -> None:
        """深度優先檢查環。"""
        assert name not in visiting, f"循環相依：{name}"
        if name in done:
            return
        visiting.add(name)
        for child in graph[name]:
            visit(child)
        visiting.discard(name)
        done.add(name)

    for name in graph:
        visit(name)


def test_entry_and_every_reachable_module_is_served_as_javascript() -> None:
    """index.html 以 module 載入 app.js，入口可達的每個模組都以 JavaScript 類型同源提供。"""
    client = TestClient(create_app())
    html = client.get("/").text
    assert re.search(r'<script type="module" src="/?app\.js"', html)
    pending = ["app.js"]
    seen: set[str] = set()
    while pending:
        name = pending.pop()
        if name in seen:
            continue
        seen.add(name)
        response = client.get(f"/{name}")
        assert response.status_code == 200, name
        assert "javascript" in response.headers["content-type"], name
        pending += [path[2:] for path in imports(name)]
    assert {
        "app.js",
        "viewer.js",
        "bookmarklet.js",
        "downloads.js",
        "folder-writer.js",
        "preview.js",
        "analysis-queue.js",
    } <= seen


def test_package_data_ships_every_static_file() -> None:
    """安裝包須包含全部靜態檔（含各 ES module），否則以 wheel 安裝時前端無法載入。"""
    import tomllib
    from fnmatch import fnmatch

    config = tomllib.loads((STATIC.parents[2] / "pyproject.toml").read_text(encoding="utf-8"))
    patterns = config["tool"]["setuptools"].get("package-data", {}).get("sns_media_list", [])
    for path in STATIC.iterdir():
        relative = f"static/{path.name}"
        assert any(fnmatch(relative, pattern) for pattern in patterns), relative
