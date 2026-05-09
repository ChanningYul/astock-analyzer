from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class TokenUpdateRequest(BaseModel):
    token: str = Field(min_length=1)


class SyncRequest(BaseModel):
    days: int = 7
    top_n: int = 50
    use_llm: bool = True
    akshare_full_refresh: bool = Field(
        default=False,
        description='为 True 时忽略 AkShare 成分 TTL，对每个板块重新拉成分股（等价全量重建映射）',
    )


class GroupConfigItem(BaseModel):
    group_id: int
    name: str = ''
    group_type: str = ''
    enabled: bool = True
    weight: int = 1


class GroupConfigRequest(BaseModel):
    groups: list[GroupConfigItem]


class LoginSessionResponse(BaseModel):
    session_id: str
    login_url: str
    qr_svg: str
    qr_data_url: str
    guide_url: str
    status: str
    expires_at: str | None = None


class ApiMessage(BaseModel):
    ok: bool = True
    message: str = ''
    data: dict[str, Any] | list[Any] | None = None
