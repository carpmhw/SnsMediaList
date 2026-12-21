"""從標準輸入的既有 JSON 日誌離線統計擷取失敗，輸出固定分類筆數與排查方向。

只讀取無前綴的 JSON 行（例如 `docker compose logs --no-log-prefix`），只統計
`extraction_failed` 事件。輸入視為不可信：任何輸入原文、識別碼或自由文字都不會被輸出，
分類值不在既有白名單內時一律歸入未知；不連外、不寫檔。
"""

from __future__ import annotations

import json
import sys
from collections import Counter
from collections.abc import Iterator
from typing import BinaryIO, TextIO

from sns_media_list.errors import FAILURE_STAGES
from sns_media_list.logging_config import EXTRACTION_REASON_CODES

MAX_LINE_BYTES = 16384
PLATFORMS = frozenset({"instagram", "x"})
MISSING = "（未提供）"
UNKNOWN = "（未知）"

# 固定排查對照：值只會是白名單內的分類，連結指向 OPERATIONS.md 的既有段落。
GUIDANCE: dict[str, tuple[str, str]] = {
    "invalid_url": ("使用者輸入格式不符，通常不需服務端處置。", "支援範圍與-story-清單"),
    "unsupported_url": ("網址類型不受支援，通常不需服務端處置。", "支援範圍與-story-清單"),
    "post_unavailable": ("貼文不存在或目前帳號無法讀取；核對可見性與平台登入。", "故障排除"),
    "story_auth_required": ("Story 需要登入而未配置對應 Cookie。", "平台-cookie-掛載輪替與撤銷"),
    "story_unavailable": (
        "不細分過期、刪除或不可見；核對精確網址與帳號可見性。",
        "instagram-story-extraction-diagnostics",
    ),
    "platform_authentication_failed": (
        "檢查 Cookie 掛載與帳號狀態，不代表已確認 Cookie 過期。",
        "平台-cookie-掛載輪替與撤銷",
    ),
    "local_rate_limited": ("本機限流或同時處理數已滿；勿直接提高併發。", "媒體傳輸與限流"),
    "upstream_rate_limited": (
        "來源平台限流；降低請求頻率並等待解除。",
        "instagram-story-extraction-diagnostics",
    ),
    "extraction_timeout": (
        "Extractor 超過期限；查 network 與 CONNECT proxy。",
        "story-graphql-靜態資源與-connect-proxy",
    ),
    "extraction_failed": ("無法細分的失敗；依同列的 failure_stage 排查。", "failure-stage"),
    "no_media": ("內容沒有可直接串流的媒體。", "failure-stage"),
    "extraction_limit_exceeded": ("媒體數量超過上限，請改用單則連結。", "擷取與短效-token"),
    "capacity_exceeded": ("暫存 token 容量已滿；等待到期，提高容量前審查記憶體。", "故障排除"),
    "unsafe_destination": ("目的地政策拒絕；查 contract 與目的地，不繞過安全檢查。", "故障排除"),
    "extractor_start": ("程序無法啟動；查 executable 與 runtime。", "failure-stage"),
    "extractor_timeout": (
        "總期限到期；查 DNS、network 與 CONNECT proxy。",
        "story-graphql-靜態資源與-connect-proxy",
    ),
    "extractor_output_limit": ("輸出超過上限；查 DataJob 大小，不放寬限制。", "failure-stage"),
    "extractor_io": ("Pipe／communicate I/O 失敗；查程序資源與 cleanup。", "failure-stage"),
    "extractor_process_unclassified": (
        "Stderr 或 DataJob error 無法細分；依相容性流程排查。",
        "instagram-extractor-compatibility",
    ),
    "extractor_invalid_output": (
        "輸出格式無效；執行 scripts/verify_gallery_contract.py。",
        "failure-stage",
    ),
    "extractor_empty_output": ("成功退出但輸出為空清單。", "failure-stage"),
    "extractor_no_media": ("只有 directory／queue 事件，沒有媒體。", "failure-stage"),
    "extractor_platform_error": (
        "已命中驗證、可見性或限流分類；依公開原因處理。",
        "instagram-story-extraction-diagnostics",
    ),
    "unknown": ("Stage 值無效而被正規化；查 extractor 與日誌版本是否一致。", "failure-stage"),
}


def classify(value: object, allowed: frozenset[str]) -> str:
    """把欄位值限制為白名單；缺漏或 null 為未提供，其他任何值固定歸入未知。"""
    if value is None:
        return MISSING
    if type(value) is str and value in allowed:
        return value
    return UNKNOWN


def bounded_lines(stream: BinaryIO) -> Iterator[bytes | None]:
    """逐行有界讀取並立即交出，不累積原始行；超長行連同其餘部分完整略過並交出 None。

    內容（不含換行）恰為上限仍屬合法；超過一位元組即為超長。
    """
    while True:
        chunk = stream.readline(MAX_LINE_BYTES + 1)
        if not chunk:
            return
        if len(chunk) > MAX_LINE_BYTES and not chunk.endswith(b"\n"):
            # 丟棄同一行剩餘內容，避免把後半段誤當成新的一行。
            while chunk and not chunk.endswith(b"\n"):
                chunk = stream.readline(MAX_LINE_BYTES + 1)
            yield None
            continue
        yield chunk


def summarize(stream: BinaryIO, out: TextIO) -> None:
    """逐行統計擷取失敗並輸出固定格式摘要；只保留固定分類計數，不輸出任何輸入原文。"""
    oversized = 0
    malformed = 0
    other_events = 0
    combos: Counter[tuple[str, str, str]] = Counter()
    for raw in bounded_lines(stream):
        if raw is None:
            oversized += 1
            continue
        if not raw.strip():
            continue
        try:
            event = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            malformed += 1
            continue
        if type(event) is not dict:
            malformed += 1
            continue
        if event.get("event") != "extraction_failed":
            other_events += 1
            continue
        combos[
            (
                classify(event.get("platform"), PLATFORMS),
                classify(event.get("reason_code"), EXTRACTION_REASON_CODES),
                classify(event.get("failure_stage"), FAILURE_STAGES),
            )
        ] += 1

    total = sum(combos.values())
    # 階段合計另含服務已正規化的字面值 unknown；每筆只歸入一個明細，不會重複計數。
    unresolved_values = (
        (MISSING, UNKNOWN),
        (MISSING, UNKNOWN),
        (MISSING, UNKNOWN, "unknown"),
    )
    unresolved = [
        sum(count for combo, count in combos.items() if combo[field] in unresolved_values[field])
        for field in range(3)
    ]
    out.write("擷取失敗摘要（只統計 extraction_failed 事件）\n")
    out.write(f"擷取失敗事件：{total}\n")
    out.write(f"其他事件：{other_events}\n")
    out.write(f"略過：格式錯誤 {malformed}、超長 {oversized}\n")
    out.write(f"未知或缺漏值：平台 {unresolved[0]}、原因 {unresolved[1]}、階段 {unresolved[2]}\n")
    if total == 0:
        out.write("沒有找到擷取失敗事件；這不代表服務正常，日誌可能缺漏、已輪替或時間範圍不足。\n")
        return
    out.write("\n筆數  平台          原因                              階段\n")
    for (platform, reason, stage), count in sorted(
        combos.items(), key=lambda item: (-item[1], item[0])
    ):
        out.write(f"{count:>4}  {platform:<12}  {reason:<32}  {stage}\n")
    present = sorted(
        {value for combo in combos for value in combo[1:] if value in GUIDANCE},
    )
    out.write("\n排查方向：\n")
    for value in present:
        text, anchor = GUIDANCE[value]
        out.write(f"- {value}：{text}見 OPERATIONS.md#{anchor}\n")
    # 字面值 unknown 已有固定指引，只有白名單外或缺漏的值才需要提示核對來源。
    if any(value in (MISSING, UNKNOWN) for combo in combos for value in combo[1:]):
        out.write("- 未知或未提供的原因／階段沒有固定對照，請核對日誌來源與服務版本。\n")


if __name__ == "__main__":
    # 摘要含繁體中文，固定以 UTF-8 輸出，不依賴執行環境的 locale。
    sys.stdout.reconfigure(encoding="utf-8")
    summarize(sys.stdin.buffer, sys.stdout)
