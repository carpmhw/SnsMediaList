"""驗證 REST 分析成功以標頭提供參照剩餘秒數，且不改變 JSON、OpenAPI 或 token 核發。"""

import json
from collections.abc import Iterable
from typing import Any

from fastapi.testclient import TestClient

from sns_media_list.app import create_app
from sns_media_list.config import Settings
from sns_media_list.mcp.models import to_mcp_result
from sns_media_list.models import ExtractionResponse, PrivateMediaRecord
from sns_media_list.security.tokens import MediaTokenDraft, TokenStore
from sns_media_list.services.extraction_service import ExtractionService
from tests.api.test_extractions import FakeExtractor, record

HEADER = "X-SNS-Media-TTL-Seconds"
URL = "https://x.com/creator/status/1"


class AdvancingTokenStore(TokenStore):
    """核發後把共用時鐘往前推，模擬核發到產生標頭之間經過的時間。"""

    def __init__(self, now: list[float], elapsed: float, ttl_seconds: int) -> None:
        """以可變時間值建立 store，elapsed 為核發後經過的秒數。"""
        super().__init__(capacity=20, ttl_seconds=ttl_seconds, clock=lambda: now[0])
        self.now = now
        self.elapsed = elapsed

    def reserve(self, drafts: Iterable[MediaTokenDraft]) -> list[PrivateMediaRecord]:
        """照常原子核發，再推進時鐘。"""
        records = super().reserve(drafts)
        self.now[0] += self.elapsed
        return records


def make_client(
    *, elapsed: float, ttl_seconds: int = 90, records: list[dict[str, Any]] | None = None
) -> tuple[TestClient, AdvancingTokenStore]:
    """建立使用假 extractor 與可控時鐘的 API client。"""
    store = AdvancingTokenStore([100.0], elapsed, ttl_seconds)
    extractor = FakeExtractor([record()] if records is None else records)
    service = ExtractionService(Settings(), extractor=extractor, token_store=store)
    return TestClient(create_app(extraction_service=service)), store


def test_success_header_floors_remaining_seconds() -> None:
    """原始期限 90 秒、已過 1.2 秒時標頭為 88，JSON 欄位不變。"""
    client, store = make_client(elapsed=1.2)
    response = client.post("/api/extractions", json={"url": URL})
    assert response.status_code == 200
    assert response.headers[HEADER] == "88"
    assert set(response.json()) == {
        "platform",
        "post_url",
        "author",
        "description",
        "unavailable_media_count",
        "media",
    }
    assert "expires" not in response.text
    assert store.size == 2


def test_success_header_never_negative() -> None:
    """產生標頭時已超過期限則為 0，不出現負數。"""
    client, _store = make_client(elapsed=95)
    response = client.post("/api/extractions", json={"url": URL})
    assert response.status_code == 200
    assert response.headers[HEADER] == "0"


def test_failure_and_media_preflight_omit_header() -> None:
    """錯誤回應與後續媒體預檢都不附此標頭，預檢也不刷新期限。"""
    client, store = make_client(elapsed=0, records=[record(url=None)])
    failed = client.post("/api/extractions", json={"url": URL})
    assert failed.status_code == 422
    assert HEADER not in failed.headers
    client, store = make_client(elapsed=0)
    ok = client.post("/api/extractions", json={"url": URL})
    expires = {item.expires_at for item in store._records.values()}
    head = client.head(ok.json()["media"][0]["download_url"])
    assert head.status_code == 204
    assert HEADER not in head.headers
    assert {item.expires_at for item in store._records.values()} == expires


def test_openapi_and_model_dump_exclude_private_expiry() -> None:
    """OpenAPI 與公開模型序列化都不含私有期限。"""
    client, _store = make_client(elapsed=0)
    schemas = json.dumps(client.get("/openapi.json").json()).lower()
    assert "expires" not in schemas
    assert "ttl" not in schemas


async def test_service_records_earliest_monotonic_expiry_privately() -> None:
    """服務只把核發的最早單調期限存為私有屬性，不進入 model_dump。"""
    store = TokenStore(capacity=20, ttl_seconds=90, clock=lambda: 100.0)
    service = ExtractionService(Settings(), extractor=FakeExtractor([record()]), token_store=store)
    result = await service.extract(URL)
    assert result.media_expires_at == 190.0
    assert "media_expires_at" not in result.model_dump()
    assert "media_expires_at" not in result.model_dump_json()


class NoExpiryService:
    """測試替身：回傳沒有期限資訊的結果，模擬舊版服務。"""

    async def extract(self, _url: str) -> ExtractionResponse:
        """回傳固定的公開結果。"""
        return ExtractionResponse.model_validate(
            {
                "platform": "x",
                "post_url": URL,
                "media": [{"media_type": "image", "filename": "a.jpg", "download_url": "/d"}],
            }
        )


def test_result_without_expiry_omits_header() -> None:
    """無期限的結果（測試替身或舊服務）不附標頭。"""
    client = TestClient(create_app(extraction_service=NoExpiryService()))  # type: ignore[arg-type]
    response = client.post("/api/extractions", json={"url": URL})
    assert response.status_code == 200
    assert HEADER not in response.headers


async def test_mcp_result_is_unchanged_by_private_expiry() -> None:
    """MCP 投影逐欄映射公開欄位，有無私有期限的輸出完全相同。"""
    store = TokenStore(capacity=20, ttl_seconds=90, clock=lambda: 100.0)
    service = ExtractionService(Settings(), extractor=FakeExtractor([record()]), token_store=store)
    result = await service.extract(URL)
    plain = ExtractionResponse.model_validate(result.model_dump())
    assert plain.media_expires_at is None
    with_expiry = to_mcp_result(result).model_dump(mode="json")
    assert with_expiry == to_mcp_result(plain).model_dump(mode="json")
    assert "expires" not in json.dumps(with_expiry)
