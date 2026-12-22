"""在目前安裝環境以固定合成案例執行 gallery-dl，輸出去識別的正規化語意供雙版本對照。

套件案例（origin=package）經正式 GalleryDlRunner 啟動真實 gallery-dl CLI，只在 HTTP 層換成合成回應；
靜態案例（origin=fixture）僅驗證本專案正規化，不代表套件行為。遇到未準備的請求一律中止並標為
未執行，不連線任何平台。輸出不含媒體網址與 DataJob，來源只留雜湊。
由 compare_gallery_versions.py 呼叫。
"""

from __future__ import annotations

import asyncio
import hashlib
import importlib.metadata
import json
import os
import re
import shlex
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, NoReturn
from urllib.parse import urlsplit

import requests
from packaging.utils import canonicalize_name

from sns_media_list.config import Settings
from sns_media_list.errors import AppError
from sns_media_list.extractor.gallery_dl import GalleryDlRunner
from sns_media_list.extractor.normalizer import ensure_downloadable_media, normalize_gallery_output
from sns_media_list.url_validation import validate_post_url

FIXTURES = Path("tests/fixtures/gallery_dl")
CDN = "https://scontent.cdninstagram.com/v/"
USER = "example.user"
STORY_IDS = ("3000000000000000001", "3000000000000000002")
TWEET_ID = "1700000000000000001"
POST_URL = "https://www.instagram.com/p/SYNTHETIC01/"
REEL_URL = "https://www.instagram.com/reel/SYNTHETIC02/"
STORY_LIST_URL = f"https://www.instagram.com/stories/{USER}/"
TWEET_URL = f"https://x.com/example_user/status/{TWEET_ID}"
GRAPHQL_NAMES = (
    "PolarisPostActionLoadPostQueryShortcodeQuery",
    "PolarisProfilePageContentQuery",
    "PolarisStoriesV3ReelPageGalleryQuery",
)


@dataclass(frozen=True)
class Case:
    """一個套件案例；expected 為媒體數量或公開錯誤碼，用來辨認兩版同樣失效的情況。"""

    url: str
    expected: int | str
    media: tuple[str, ...] = ()
    authenticated: bool = False
    failure: str = ""


CASES: dict[str, Case] = {
    "instagram-image": Case(POST_URL, 1, ("image",), True),
    "instagram-image-anonymous": Case(POST_URL, 1, ("image",)),
    "instagram-carousel": Case(POST_URL, 3, ("image", "video", "image"), True),
    "instagram-reel-dash": Case(REEL_URL, 1, ("dash",), True),
    "instagram-story-image": Case(f"{STORY_LIST_URL}{STORY_IDS[0]}/", 1, ("image", "dash"), True),
    "instagram-story-video": Case(f"{STORY_LIST_URL}{STORY_IDS[1]}/", 1, ("image", "dash"), True),
    "instagram-story-list": Case(STORY_LIST_URL, 2, ("image", "dash"), True),
    "instagram-story-missing": Case(
        f"{STORY_LIST_URL}3999999999999999999/", "story_unavailable", ("image",), True
    ),
    "instagram-user-missing": Case(STORY_LIST_URL, "extraction_failed", (), True, "user-missing"),
    "instagram-login-redirect": Case(POST_URL, "post_unavailable", ("image",), False, "login"),
    "instagram-rate-limited": Case(POST_URL, "upstream_rate_limited", ("image",), True, "429"),
    "x-image": Case(TWEET_URL, 1, ("photo",)),
    "x-video": Case(TWEET_URL, 1, ("video",)),
    "x-gif": Case(TWEET_URL, 1, ("animated_gif",)),
    "x-mixed": Case(TWEET_URL, 3, ("photo", "video", "photo")),
    "x-mixed-authenticated": Case(TWEET_URL, 3, ("photo", "video", "photo"), True),
    "x-text-only": Case(TWEET_URL, "extraction_failed"),
    "x-protected": Case(TWEET_URL, "post_unavailable", (), False, "Protected"),
    "x-unavailable": Case(TWEET_URL, "extraction_failed", (), False, "Suspended"),
}
# 已準備的請求：平台、方法、主機、完整路徑與 GraphQL 操作都須相符；只有媒體 ID 與 X 查詢 ID 可變。
# 套件改用其他端點時列為未執行，由人工核對後再補，不以相似路徑猜測。
ROUTES: tuple[tuple[str, str, str, str, str, str], ...] = (
    ("instagram", "GET", "www.instagram.com", rf"/(?:{re.escape(USER)}/)?", "", "page"),
    ("instagram", "GET", "static.cdninstagram.com", r"/rsrc\.php/synthetic\.js", "", "script"),
    ("instagram", "GET", "www.instagram.com", r"/api/v1/media/[0-9]+/info/", "", "media"),
    ("instagram", "POST", "www.instagram.com", r"/api/graphql", GRAPHQL_NAMES[0], "shortcode"),
    ("instagram", "POST", "www.instagram.com", r"/api/graphql", GRAPHQL_NAMES[1], "profile"),
    ("instagram", "POST", "www.instagram.com", r"/graphql/query", GRAPHQL_NAMES[2], "reels"),
    ("x", "POST", "api.x.com", r"/1\.1/guest/activate\.json", "", "guest"),
    ("x", "GET", "x.com", r"/i/api/graphql/[\w-]+/TweetResultByRestId", "", "tweet"),
    ("x", "GET", "x.com", r"/i/api/graphql/[\w-]+/TweetDetail", "", "detail"),
)
FIXTURE_EXPECTATIONS: dict[str, int | str] = {
    "instagram-adaptive-only": "no_media",
    "instagram-carousel": 3,
}


def instagram_item(kind: str, index: int) -> dict[str, Any]:
    """建立單一 Instagram 媒體；影片提供高低兩種漸進式版本，dash 另附清單。"""
    item: dict[str, Any] = {
        "pk": STORY_IDS[index] if index < len(STORY_IDS) else f"300000000000000000{index + 1}",
        "taken_at": 1_700_000_000 + index,
        "original_width": 1080,
        "original_height": 1920,
        "image_versions2": {
            "candidates": [
                {"url": f"{CDN}image-{index}-1080.jpg", "width": 1080, "height": 1920},
                {"url": f"{CDN}image-{index}-320.jpg", "width": 320, "height": 568},
            ]
        },
    }
    if kind != "image":
        item["video_duration"] = 8.5
        item["video_versions"] = [
            {"url": f"{CDN}video-{index}-{width}.mp4", "width": width, "height": height}
            for width, height in ((480, 854), (720, 1280))
        ]
    if kind == "dash":
        item["video_dash_manifest"] = '<MPD><Representation frameRate="15360/512"/></MPD>'
    return item


def match_request(case: Case, method: str, url: str, data: Any) -> str | None:
    """回傳已準備端點的名稱；任何一項不符即為 None。"""
    parts = urlsplit(url)
    platform = "x" if urlsplit(case.url).netloc == "x.com" else "instagram"
    operation = data.get("fb_api_req_friendly_name", "") if isinstance(data, dict) else ""
    if parts.scheme != "https":
        return None
    for expected_platform, expected_method, host, path, expected_operation, name in ROUTES:
        if (platform, method, parts.netloc, operation) == (
            expected_platform,
            expected_method,
            host,
            expected_operation,
        ) and re.fullmatch(path, parts.path):
            return name
    return None


def instagram_body(case: Case, endpoint: str) -> str:
    """回傳 Instagram 頁面、REST 或 GraphQL 合成內容；兩種單篇端點給相同語意。"""
    user = {"id": "12345", "pk": "12345", "username": USER, "full_name": "Example"}
    items = [instagram_item(kind, index) for index, kind in enumerate(case.media)]
    if endpoint == "script":
        return "\n".join(
            f'__d("{name}_instagramRelayOperation",[],(function(a){{a.exports="1"}}),null);'
            for name in GRAPHQL_NAMES
        )
    if endpoint in ("media", "shortcode"):
        post: dict[str, Any] = {
            "pk": "3000000000000000009",
            "code": case.url.rstrip("/").rsplit("/", 1)[-1],
            "user": user,
            "taken_at": 1_700_000_000,
            "caption": {"text": "synthetic"},
        }
        if len(items) > 1:
            post["carousel_media"] = items
        else:
            post = {**items[0], **post}
        if endpoint == "shortcode":
            return json.dumps(
                {"data": {"xdt_api__v1__media__shortcode__web_info": {"items": [post]}}}
            )
        return json.dumps({"items": [post], "more_available": False})
    if endpoint == "profile":
        return json.dumps({"data": {"user": user}})
    if endpoint == "reels":
        reel = {
            "id": "12345",
            "user": user,
            "seen": 1_700_000_000,
            "latest_reel_media": 1_700_000_000,
            "items": items,
        }
        connection = {"edges": [{"node": reel}], "page_info": {"has_next_page": False}}
        return json.dumps({"data": {"xdt_api__v1__feed__reels_media__connection": connection}})
    profile = f'"profile_id":"12345","params":{{"username":"{USER}"}}'
    return (
        '<link href="https://static.cdninstagram.com/rsrc.php/synthetic.js">'
        '<script type="application/json" id="__eqmc">{"l":"lsd","f":"dtsg"}</script>'
        + ("" if case.failure == "user-missing" else profile)
    )


def tweet_result(case: Case) -> dict[str, Any]:
    """建立同時含新舊使用者欄位的合成推文，避免以資料格式差異誤判版本差異。"""
    if case.failure:
        return {"__typename": "TweetUnavailable", "reason": case.failure}
    media: list[dict[str, Any]] = []
    for index, kind in enumerate(case.media):
        entry: dict[str, Any] = {
            "type": kind,
            "media_url_https": f"https://pbs.twimg.com/media/SYNTHETIC{index}.jpg",
            "original_info": {"width": 1600 + index, "height": 900},
        }
        if kind != "photo":
            entry["video_info"] = {
                "duration_millis": 8500,
                "variants": [
                    {"content_type": "application/x-mpegURL", "url": "https://video.twimg.com/a"},
                    *(
                        {
                            "content_type": "video/mp4",
                            "bitrate": rate,
                            "url": f"https://video.twimg.com/{index}/{rate}.mp4",
                        }
                        for rate in (256_000, 2_176_000, 832_000)
                    ),
                ],
            }
        media.append(entry)
    created = "Tue Nov 14 22:13:20 +0000 2023"
    profile = {"screen_name": "example_user", "name": "Example", "created_at": created}
    user = {
        "rest_id": "12345",
        "core": profile,
        "legacy": {**profile, "description": "", "entities": {"description": {}}},
        "relationship_counts": {"followers": 1, "following": 1},
        "tweet_counts": {"media_tweets": 1, "tweets": 1},
        "location": {"location": ""},
        "verification": {"verified": False},
        "privacy": {"protected": False},
        "profile_bio": {"description": ""},
        "avatar": {"image_url": ""},
    }
    legacy: dict[str, Any] = {
        "id_str": TWEET_ID,
        "user_id_str": "12345",
        "conversation_id_str": TWEET_ID,
        "lang": "zh",
        "created_at": created,
        "full_text": "synthetic",
        "entities": {},
    }
    if media:
        legacy["extended_entities"] = {"media": media}
    return {
        "__typename": "Tweet",
        "rest_id": TWEET_ID,
        "core": {"user_results": {"result": user}},
        "legacy": legacy,
        "media_entities2": media,
    }


def x_body(case: Case, endpoint: str) -> str:
    """回傳 X 訪客 token、單則與登入後對話端點的合成內容。"""
    if endpoint == "guest":
        return json.dumps({"guest_token": "1"})
    if endpoint == "tweet":
        return json.dumps({"data": {"tweet_result_by_rest_id": {"result": tweet_result(case)}}})
    content = {"itemContent": {"tweet_results": {"result": tweet_result(case)}}}
    entry = {"entryId": f"tweet-{TWEET_ID}", "content": content}
    instructions = [{"type": "TimelineAddEntries", "entries": [entry]}]
    return json.dumps(
        {"data": {"threaded_conversation_with_injections_v2": {"instructions": instructions}}}
    )


def offline_response(
    case: Case, marker: Path, method: str, url: str, data: Any
) -> requests.Response:
    """先匹配請求再給合成回應；未準備的請求留下標記並視同連線失敗，登入與 429 模擬也不例外。"""
    endpoint = match_request(case, method, url, data)
    if endpoint is None:
        marker.touch()
        raise requests.exceptions.ConnectionError("synthetic endpoint not prepared")
    response = requests.Response()
    response.url = url
    response.status_code = 200
    response.reason = "OK"
    response.encoding = "utf-8"
    if case.failure == "429":
        response.status_code, response.reason, body = 429, "Too Many Requests", ""
    elif case.failure == "login":
        previous = requests.Response()
        previous.status_code = 302
        response.history = [previous]
        response.url = "https://www.instagram.com/accounts/login/"
        body = ""
    elif endpoint in ("guest", "tweet", "detail"):
        body = x_body(case, endpoint)
    else:
        body = instagram_body(case, endpoint)
    response._content = body.encode()
    return response


def run_offline_cli(name: str, marker: str) -> NoReturn:
    """在 runner 啟動的子程序中執行真實 gallery-dl CLI，僅替換 HTTP、等待與 X 交易識別碼。

    交易識別碼由平台網頁腳本推導，無法以合成資料產生，因此登入後的 X 案例不涵蓋該步驟。
    """
    import gallery_dl
    from gallery_dl.extractor import twitter

    case = CASES[name]

    def respond(
        _session: requests.Session, method: str, url: str, **kwargs: Any
    ) -> requests.Response:
        """將套件的 HTTP 呼叫導向合成回應。"""
        return offline_response(case, Path(marker), method, url, kwargs.get("data"))

    requests.Session.request = respond  # type: ignore[method-assign, assignment]
    time.sleep = lambda _seconds: None
    twitter.TwitterAPI._transaction_id = lambda *_args: None
    sys.exit(gallery_dl.main())


def describe(records: list[Any], url: str | None) -> dict[str, Any]:
    """將擷取紀錄轉成可比較的語意；來源與預覽網址只留雜湊，用來辨認選用版本是否改變。"""
    target = validate_post_url(url) if url else None
    result = ensure_downloadable_media(normalize_gallery_output(records, target=target))
    return {
        "platform": result.platform,
        "post_id": result.post_id,
        "author": result.author,
        "unavailable": result.unavailable_media_count,
        "count": len(result.items),
        "items": [
            {
                "index": item.index,
                "type": item.media_type,
                "filename": item.filename,
                "width": item.width,
                "height": item.height,
                "duration": item.duration,
                "source": hashlib.sha256(item.source_url.encode()).hexdigest()[:12],
                "preview": hashlib.sha256((item.preview_source_url or "").encode()).hexdigest()[
                    :12
                ],
            }
            for item in result.items
        ],
    }


def run_package_case(name: str, case: Case, work: Path) -> dict[str, Any]:
    """透過正式 runner 執行一個套件案例；出現未準備的請求時回報未執行。"""
    directory = work / name
    directory.mkdir()
    marker = directory / "unmatched"
    launcher = directory / "launch.py"
    launcher.write_text(
        f"import sys\nsys.path.insert(0, {str(Path(__file__).parent)!r})\n"
        f"import gallery_case_probe\n"
        f"gallery_case_probe.run_offline_cli({name!r}, {str(marker)!r})\n",
        encoding="utf-8",
    )
    executable = directory / "gallery-dl"
    executable.write_text(
        f'#!/bin/sh\nexec {shlex.quote(sys.executable)} {shlex.quote(str(launcher))} "$@"\n',
        encoding="utf-8",
    )
    executable.chmod(0o755)
    cookies: dict[str, Any] = {}
    if case.authenticated:
        is_x = "x.com" in case.url
        cookie_file = directory / "cookies.txt"
        domain, key = (".x.com", "auth_token") if is_x else (".instagram.com", "sessionid")
        cookie_file.write_text(
            f"# Netscape HTTP Cookie File\n{domain}\tTRUE\t/\tTRUE\t4102444800\t{key}\tsynthetic\n",
            encoding="utf-8",
        )
        cookies["x_cookie_file" if is_x else "instagram_cookie_file"] = str(cookie_file)
    original_path = os.environ.get("PATH", "")
    os.environ["PATH"] = os.pathsep.join((str(directory), original_path))
    outcome: dict[str, Any]
    try:
        runner = GalleryDlRunner(Settings(**cookies), proxy_url="http://127.0.0.1:9")
        outcome = describe(asyncio.run(runner.extract(validate_post_url(case.url))), case.url)
    except AppError as error:
        outcome = {"error_code": error.code, "failure_stage": error.failure_stage}
    finally:
        os.environ["PATH"] = original_path
    if marker.exists():
        return {"origin": "package", "status": "not_run"}
    return evaluate_case("package", case.expected, outcome)


def evaluate_case(origin: str, expected: int | str, outcome: dict[str, Any]) -> dict[str, Any]:
    """附上是否符合預期，避免兩版同樣失效時被視為相容。"""
    actual = outcome.get("error_code", outcome.get("count"))
    status = "passed" if actual == expected else "failed"
    return {"origin": origin, "status": status, "outcome": outcome}


def main() -> int:
    """執行全部案例並將 JSON 寫到標準輸出。"""
    cases: dict[str, Any] = {}
    with tempfile.TemporaryDirectory(prefix="sns-gallery-probe-") as directory:
        for name, case in CASES.items():
            cases[name] = run_package_case(name, case, Path(directory))
    for path in sorted(FIXTURES.glob("*.jsonl")):
        try:
            outcome = describe(path.read_text(encoding="utf-8").splitlines(), None)
        except AppError as error:
            outcome = {"error_code": error.code, "failure_stage": error.failure_stage}
        expected = FIXTURE_EXPECTATIONS.get(path.stem, 1)
        cases[f"fixture-{path.stem}"] = evaluate_case("fixture", expected, outcome)
    packages = {
        canonicalize_name(item.metadata["Name"]): item.version
        for item in importlib.metadata.distributions()
    }
    print(json.dumps({"packages": packages, "cases": cases}, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
