"""Public response and private media record models."""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, Field, HttpUrl, PrivateAttr

Platform = Literal["instagram", "x"]
MediaType = Literal["image", "video"]
TokenPurpose = Literal["preview", "download"]
PreviewMode = Literal["proxy", "generated"]


class MediaItem(BaseModel):
    """Describe one downloadable media item without private source details."""

    media_type: MediaType
    filename: str
    width: int | None = Field(default=None, ge=0)
    height: int | None = Field(default=None, ge=0)
    duration: float | None = Field(default=None, ge=0)
    preview_url: str | None = None
    download_url: str


class ExtractionResponse(BaseModel):
    """Describe a normalized public-post extraction response."""

    platform: Platform
    post_url: HttpUrl
    author: str | None = None
    description: str | None = None
    unavailable_media_count: int = Field(default=0, ge=0)
    media: list[MediaItem]
    # 私有屬性不進入 JSON、OpenAPI 或 MCP；只保存 token store 單調時鐘上的最早期限。
    _media_expires_at: float | None = PrivateAttr(default=None)

    @property
    def media_expires_at(self) -> float | None:
        """回傳本組核發參照最早到期的單調時間；測試替身或舊服務未設定時為 None。"""
        return self._media_expires_at


class ErrorResponse(BaseModel):
    """Describe a stable API error response."""

    code: str
    message: str
    request_id: str


@dataclass(frozen=True, slots=True)
class PrivateMediaRecord:
    """Store upstream details that must never be serialized to the client."""

    token: str
    purpose: TokenPurpose
    source_url: str
    media_class: MediaType
    filename: str
    platform: Platform
    expires_at: float
    request_headers: Mapping[str, str]
    content_type: str | None = None
    preview_mode: PreviewMode = "proxy"
