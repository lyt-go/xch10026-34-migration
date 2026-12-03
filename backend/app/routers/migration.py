"""项目引用迁移与旧终端兼容路由。

这些固定路径必须先于通用资源路由注册，否则 `/api/borehole-claims` 会被
`/api/{module}` 抢先匹配。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query

from app import migrations
from app.schemas import ActionResult, ArchiveReviewPayload, ClaimActionPayload, EntryPayload
from app.services.borehole_record import BoreholeRecordService
from app.services.project_register import ProjectRegisterService

router = APIRouter(prefix="/api", tags=["项目引用迁移"])


@router.get("/borehole-claims")
def borehole_claims() -> dict[str, Any]:
    """待认领钻孔：交接人员在此看到候选项目和原申报内容。"""
    service = BoreholeRecordService()
    items = service.claim_queue()
    return {"items": items, "total": len(items)}


@router.post("/borehole-claims/{entry_id}", response_model=ActionResult)
def claim_borehole(entry_id: int, payload: ClaimActionPayload) -> ActionResult:
    service = BoreholeRecordService()
    entry, message = service.claim(
        entry_id,
        project_number=payload.project_number,
        operator=payload.operator or "",
        remark=payload.remark or "",
    )
    return ActionResult(ok=entry is not None, message=message, entry=entry)


@router.post("/legacy/borehole_record", response_model=ActionResult)
def legacy_create_borehole(payload: EntryPayload) -> ActionResult:
    """旧终端登记接口：兼容窗口内继续按名称受理钻孔。

    窗口关闭后不再受理新的旧版登记，但已受理的历史记录仍可用
    `/api/borehole/{编号}/legacy` 查询。
    """
    window = migrations.legacy_window_state()
    if not window["active"]:
        return ActionResult(
            ok=False,
            message="旧终端登记兼容窗口已到期或关闭，请使用新版客户端按项目编号登记",
        )
    service = BoreholeRecordService()
    values = dict(payload.values)
    values.setdefault("client_version", "legacy")
    values.setdefault("received_via", "legacy_endpoint")
    entry, missing = service.create_entry(values)
    if missing:
        return ActionResult(
            ok=False,
            message=f"缺少必填字段：{'、'.join(missing)}",
        )
    return ActionResult(ok=True, message=f"{service.ENTITY}已受理", entry=entry)


@router.get("/borehole/{borehole_id}/legacy")
def legacy_borehole_lookup(borehole_id: str) -> dict[str, Any]:
    """旧客户端按钻孔编号查询：确认切换/回滚后已受理钻孔仍能查一次。"""
    state = migrations.legacy_window_state()
    result = BoreholeRecordService().legacy_lookup(borehole_id)
    result["legacy_window"] = state
    return result


@router.get("/projects/{entry_id}/completion")
def project_completion(entry_id: int) -> dict[str, Any]:
    """结题前检查：按实际项目编号核对所属钻孔与采用范围。"""
    service = ProjectRegisterService()
    entry = service.get_entry(entry_id)
    if entry is None:
        raise HTTPException(status_code=404, detail=f"勘察项目 {entry_id} 不存在")
    return {"project": entry, **service.completion_check(entry)}


@router.post("/projects/{entry_id}/archive-review", response_model=ActionResult)
def archive_review(entry_id: int, payload: ArchiveReviewPayload) -> ActionResult:
    """重新打开西侧/任意项目的结题请求，验收结题请求采用的钻孔范围。

    只有按项目编号归属、且完成认领的钻孔会被采用；验收结果随请求返回，
    真正归档仍需走项目的“结题归档”动作。
    """
    service = ProjectRegisterService()
    entry = service.get_entry(entry_id)
    if entry is None:
        raise HTTPException(status_code=404, detail=f"勘察项目 {entry_id} 不存在")
    number = (payload.project_number or "").strip()
    if number and number != str(entry.get("项目编号", "")).strip():
        return ActionResult(
            ok=False,
            message=(
                f"验收请求的项目编号 {number} 与项目 {entry_id} 的实际编号 "
                f"{entry.get('项目编号')} 不一致"
            ),
        )
    check = service.completion_check(entry)
    if check["blocked_by_claims"]:
        return ActionResult(
            ok=False,
            message=(
                "结题请求暂不能采用：仍有待认领钻孔（"
                + "、".join(check["claim_pending_boreholes"])
                + "），认领后才能执行结题归档"
            ),
            entry=check,
        )
    if payload.action == "结题归档":
        archived, message = service.run_action(entry_id, "结题归档")
        return ActionResult(ok=archived is not None, message=message, entry=check)
    return ActionResult(ok=True, message="结题请求采用范围核对通过", entry=check)


# ---- 迁移控制（切换、回滚与兼容窗口） ----

@router.get("/migration/borehole-project-refs")
def migration_status() -> dict[str, Any]:
    return {
        **migrations.migration_state(),
        "legacy_window": migrations.legacy_window_state(),
    }


@router.post("/migration/borehole-project-refs/apply")
def migration_apply(force: bool = Query(default=False)) -> dict[str, Any]:
    result = migrations.migrate_borehole_project_refs(force=force)
    result.pop("snapshot", None)
    return {**result, "legacy_window": migrations.legacy_window_state()}


@router.post("/migration/borehole-project-refs/rollback")
def migration_rollback() -> dict[str, Any]:
    return migrations.rollback_borehole_project_refs()


@router.post("/migration/legacy-window")
def migration_legacy_window(
    enabled: bool = Query(default=True), days: int = Query(default=30, ge=0)
) -> dict[str, Any]:
    return migrations.set_legacy_window(enabled=enabled, days=days)
