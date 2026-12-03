"""存量钻孔引用迁移：把按项目名称保存的引用改写为项目编号。

做法（幂等，可重复执行）：

1. 对每条旧钻孔解析原申报名称。名称唯一命中一个项目时，写入该项目的
   “项目编号”，钻孔编号原样保留；名称命中多个项目时不猜归属，改标
   “待认领”，在记录上留下候选项目和原申报内容。
2. 迁移只补字段、不改钻孔编号，也不动下游模块对钻孔编号的引用。
3. 旧终端兼容窗口（legacy_window）默认打开一段时间；窗口内旧终端按名称
   登记/查询，窗口关闭后仍保留已受理历史记录的查询能力。
"""
from __future__ import annotations

from datetime import datetime, timezone
import time
from typing import Any

from app import project_refs
from app.store import store

MIGRATION_KEY = "borehole_project_ref_migration"
LEGACY_WINDOW_KEY = "legacy_client_window"


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def migration_was_run() -> bool:
    """迁移是否执行过（含已回滚）：回滚后重启不应自动再次改写。"""
    return store.get_meta(MIGRATION_KEY, None) is not None


def migrate_borehole_project_refs(*, force: bool = False) -> dict[str, Any]:
    """执行一次迁移并记录迁移结果（存在“迁移前快照”，可据此回滚）。"""
    meta = store.get_meta(MIGRATION_KEY, {}) or {}
    if meta.get("applied") and not force:
        return {**meta, "already_applied": True}

    with store.edit("borehole_record"):
        rows = store.rows("borehole_record")
        # 首次迁移保留切换前快照；强制重跑（如切换演练）不覆盖原始快照。
        snapshot = meta.get("snapshot") or [
            {
                "id": row.get("id"),
                "钻孔编号": row.get("钻孔编号"),
                "项目编号": row.get("项目编号"),
                "所属项目": row.get("所属项目"),
                "项目名称": row.get("项目名称"),
                "认领状态": row.get("认领状态"),
                "待认领原因": row.get("待认领原因"),
                "候选项目": row.get("候选项目"),
                "原申报内容": row.get("原申报内容"),
            }
            for row in rows
        ]
        projects = store.rows("project_register")

        resolved: list[dict[str, Any]] = []
        pending: list[dict[str, Any]] = []
        untouched: list[dict[str, Any]] = []
        claimed: list[dict[str, Any]] = []

        for row in rows:
            number = project_refs.clean(row.get("项目编号"))
            declared = project_refs.clean(
                row.get("所属项目") or row.get("项目名称")
            )
            if row.get("claim_history"):
                # 交接人员已明确认领：保留其选择与候选记录。
                claimed.append(
                    {"钻孔编号": row.get("钻孔编号"), "项目编号": number}
                )
                continue
            if number:
                # 已经是项目编号引用，核对有效性即可。
                project = project_refs.find_project_by_number(projects, number)
                if project is not None:
                    row.setdefault("项目名称", project_refs.clean(project.get("项目名称")))
                    row.setdefault("认领状态", "已认领")
                    resolved.append(
                        {"钻孔编号": row.get("钻孔编号"), "项目编号": number}
                    )
                else:
                    untouched.append(
                        {
                            "钻孔编号": row.get("钻孔编号"),
                            "项目编号": number,
                            "reason": "项目编号在项目登记中不存在",
                        }
                    )
                continue

            resolution = project_refs.resolve_project_reference(
                projects, declared_name=declared
            )
            if resolution["mode"] == "name" and resolution["project"] is not None:
                project = resolution["project"]
                row["项目编号"] = project_refs.clean(project.get("项目编号"))
                row["项目名称"] = project_refs.clean(project.get("项目名称"))
                row["认领状态"] = "已认领"
                row["待认领原因"] = ""
                row["候选项目"] = []
                if not row.get("原申报内容"):
                    row["原申报内容"] = {"所属项目": declared}
                resolved.append(
                    {
                        "钻孔编号": row.get("钻孔编号"),
                        "原申报名称": declared,
                        "项目编号": row["项目编号"],
                    }
                )
            elif resolution["mode"] == "ambiguous":
                row["项目编号"] = ""
                row["项目名称"] = declared
                row["认领状态"] = "待认领"
                row["待认领原因"] = resolution["reason"]
                row["候选项目"] = [
                    project_refs.project_summary(candidate)
                    for candidate in resolution["candidates"]
                ]
                if not row.get("原申报内容"):
                    row["原申报内容"] = {"所属项目": declared}
                pending.append(
                    {
                        "钻孔编号": row.get("钻孔编号"),
                        "原申报名称": declared,
                        "候选项目": project_refs.candidate_numbers(
                            resolution["candidates"]
                        ),
                    }
                )
            else:
                untouched.append(
                    {
                        "钻孔编号": row.get("钻孔编号"),
                        "原申报名称": declared,
                        "reason": resolution["reason"],
                    }
                )

    result = {
        "applied": True,
        "applied_at": _utc_now(),
        "resolved": resolved,
        "pending_claim": pending,
        "untouched": untouched,
        "already_claimed": claimed,
        "claimed_count": len(claimed),
        # 迁移前快照只存字段值，不复制登记来源/回执等运行期数据。
        "snapshot": snapshot,
    }
    store.set_meta(MIGRATION_KEY, result)
    return result


def rollback_borehole_project_refs() -> dict[str, Any]:
    """回滚到迁移前快照（用于演练切换失败）。

    人工认领是迁移期间产生的业务决定，回滚时保留：已认领记录继续按项目
    编号归属，原申报名称与候选项目仍留在记录上（claim_history 可追溯）。
    """
    meta = store.get_meta(MIGRATION_KEY, {}) or {}
    if meta.get("applied") and not meta.get("snapshot"):
        return {"ok": False, "message": "迁移记录缺少快照，无法回滚"}
    snapshot = meta.get("snapshot")
    if not snapshot:
        return {"ok": False, "message": "尚未执行迁移，无可回滚的快照"}
    with store.edit("borehole_record"):
        rows = store.rows("borehole_record")
        by_id = {row.get("id"): row for row in rows}
        for item in snapshot:
            row = by_id.get(item.get("id"))
            if row is None:
                continue
            if row.get("claim_history"):
                # 交接人员已明确认领，保留其选择。
                continue
            for field in (
                "项目编号",
                "所属项目",
                "项目名称",
                "认领状态",
                "待认领原因",
                "候选项目",
                "原申报内容",
            ):
                if item.get(field):
                    row[field] = item[field]
                else:
                    row.pop(field, None)
    store.set_meta(
        MIGRATION_KEY,
        {**meta, "applied": False, "rolled_back_at": _utc_now()},
    )
    return {"ok": True, "message": "已回滚到迁移前快照（保留人工认领结果）"}


def set_legacy_window(*, enabled: bool, days: int = 30) -> dict[str, Any]:
    state = {
        "enabled": bool(enabled),
        "opened_at": _utc_now(),
        "days": days,
        "updated_at": _utc_now(),
    }
    store.set_meta(LEGACY_WINDOW_KEY, state)
    return state


def legacy_window_state() -> dict[str, Any]:
    """旧终端兼容窗口状态：按开启时间 + 天数自动到期。

    `enabled` 是运维开关；`active` 表示此刻是否真的受理旧版登记。
    到期后查询接口仍然可用（已受理的历史记录必须还能查到）。
    """
    state = store.get_meta(LEGACY_WINDOW_KEY, {"enabled": True, "days": 30}) or {}
    enabled = bool(state.get("enabled", True))
    days = state.get("days", 30)
    opened_at = state.get("opened_at") or state.get("updated_at")
    expires_at = None
    if opened_at and days is not None:
        try:
            opened = datetime.fromisoformat(opened_at)
            expires_at = (
                opened.timestamp() + float(days) * 86400
            )
        except (ValueError, TypeError):
            expires_at = None
    active = enabled
    if active:
        if float(days) <= 0:
            # 天数为 0 表示立即关闭登记受理。
            active = False
        elif expires_at is not None:
            active = time.time() <= expires_at
    return {
        "enabled": enabled,
        "active": active,
        "days": days,
        "opened_at": opened_at,
        "expires_at": (
            datetime.fromtimestamp(expires_at, timezone.utc).isoformat(timespec="seconds")
            if expires_at is not None
            else None
        ),
        "updated_at": state.get("updated_at"),
    }


def migration_state() -> dict[str, Any]:
    meta = store.get_meta(MIGRATION_KEY, {}) or {}
    return {
        "applied": bool(meta.get("applied")),
        "applied_at": meta.get("applied_at"),
        "resolved": meta.get("resolved", []),
        "pending_claim": meta.get("pending_claim", []),
        "untouched": meta.get("untouched", []),
        "claimed_count": meta.get("claimed_count", 0),
        "rolled_back_at": meta.get("rolled_back_at"),
    }
