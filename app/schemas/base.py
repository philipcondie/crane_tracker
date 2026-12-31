import uuid
from datetime import datetime
from typing import Annotated

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    HttpUrl,
    field_validator,
)
from pydantic.alias_generators import to_camel

from app.models.base import CraneStatus

MAX_LINK_URL_LENGTH = 2048


def _reject_nul(value: str) -> str:
    if "\x00" in value:
        raise ValueError("Text must not contain NUL characters")
    return value


# Postgres text columns cannot hold NUL, so reject it before it reaches a query
DatabaseText = Annotated[str, AfterValidator(_reject_nul)]


class BaseApiSchema(BaseModel):
    model_config = ConfigDict(
        from_attributes=True, populate_by_name=True, alias_generator=to_camel
    )


class CraneInput(BaseApiSchema):
    lat: float = Field(ge=-90, le=90)
    lng: float = Field(ge=-180, le=180)
    project_name: DatabaseText | None = Field(default=None, max_length=255)


class CraneRequest(CraneInput):
    override_duplicate_warning: bool = False


class CranePhotoResponse(BaseApiSchema):
    id: uuid.UUID
    crane_id: uuid.UUID
    url: str | None
    thumbnail_url: str | None = None
    original_filename: str
    content_type: str
    added_at: datetime


class CraneLinkRequest(BaseApiSchema):
    url: HttpUrl  # only allows http(s), which keeps out javascript: and data: URLs
    title: DatabaseText | None = Field(default=None, max_length=255)

    @field_validator("url")
    @classmethod
    def limit_normalized_url_length(cls, value: HttpUrl) -> HttpUrl:
        # normalizing can lengthen a URL (percent-encoding), so check the stored form
        if len(str(value)) > MAX_LINK_URL_LENGTH:
            raise ValueError(f"URL must be {MAX_LINK_URL_LENGTH} characters or fewer")
        return value

    @field_validator("url")
    @classmethod
    def reject_url_credentials(cls, value: HttpUrl) -> HttpUrl:
        # https://good.example@evil.example/ looks like one site but opens the other
        if value.username is not None or value.password is not None:
            raise ValueError("URL must not contain a username or password")
        return value

    @field_validator("title")
    @classmethod
    def blank_title_is_none(cls, value: str | None) -> str | None:
        return (value.strip() or None) if value else None


class CraneLinkResponse(BaseApiSchema):
    id: uuid.UUID
    crane_id: uuid.UUID
    url: str
    title: str | None
    added_at: datetime


class CraneSummaryResponse(BaseApiSchema):
    id: uuid.UUID
    lat: float
    lng: float
    project_name: str | None
    status: CraneStatus
    city: str | None
    neighborhood: str | None
    photos: int = 0
    contribs: int = 0  # placeholder value until contribs is added in v1
    added_at: datetime


class CraneDetailResponse(CraneSummaryResponse):
    photo_items: list[CranePhotoResponse] = Field(default_factory=list)
    links: list[CraneLinkResponse] = Field(default_factory=list)


class CraneListResponse(BaseApiSchema):
    cranes: list[CraneSummaryResponse]
    truncated: bool


class CraneFeedItem(CraneSummaryResponse):
    thumbnail_url: str | None = None


class CraneFeedResponse(BaseApiSchema):
    cranes: list[CraneFeedItem]
    next_cursor: uuid.UUID | None


class AdminCranePhotoResponse(CranePhotoResponse):
    report_count: int


class CranePhotoListResponse(BaseApiSchema):
    photos: list[AdminCranePhotoResponse]
    end: bool


class AdminCraneLinkResponse(CraneLinkResponse):
    report_count: int


class CraneLinkListResponse(BaseApiSchema):
    links: list[AdminCraneLinkResponse]
    end: bool
