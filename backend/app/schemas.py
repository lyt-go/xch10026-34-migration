"""通用接口契约；模块字段由领域服务持有，不再为每个模块复制一份模型类。"""
from __future__ import annotations

from typing import Any, Generic, TypeVar

from pydantic import BaseModel, Field

T = TypeVar("T")


class ClaimActionPayload(BaseModel):
    """交接人员认领采用范围：明确选择候选项目，并可附说明。"""

    project_number: str
    operator: str | None = None
    remark: str | None = None


class PageResult(BaseModel, Generic[T]):
    items: list[T]
    total: int
    page: int = 1
    size: int = 20


class ActionResult(BaseModel):
    ok: bool
    message: str
    entry: dict[str, Any] | None = None


class EntryPayload(BaseModel):
    values: dict[str, Any] = Field(default_factory=dict)
    remark: str | None = None


class ActionPayload(BaseModel):
    action: str
    remark: str | None = None
    project_number: str | None = None


class ArchiveReviewPayload(BaseModel):
    """结题请求验收：按项目编号查看采用范围。"""

    project_number: str | None = None
    include_claim_pending: bool = False
    action: str | None = None
