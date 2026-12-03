"""项目引用解析：钻孔等下游记录既接受旧版的项目名称，也接受新版的项目编号。

旧版客户端只申报工点/项目名称。同一个名称可能对应多个项目（例如场地东和
场地西历史上共用同一个工点名称），此时不能猜测归属，只能登记为待认领。
新版客户端申报项目编号，编号本身即可唯一定位项目。
"""
from __future__ import annotations

from typing import Any


def clean(value: Any) -> str:
    return str(value).strip() if value is not None else ""


def project_summary(project: dict[str, Any]) -> dict[str, Any]:
    """待认领页面上给交接人员看的项目快照。"""
    return {
        "id": project.get("id"),
        "项目编号": project.get("项目编号", ""),
        "项目名称": project.get("项目名称", ""),
        "工程地点": project.get("工程地点", ""),
        "勘察阶段": project.get("勘察阶段", ""),
        "建设单位": project.get("建设单位", ""),
        "项目负责人": project.get("项目负责人", ""),
        "status": project.get("status", ""),
    }


def project_candidates(
    projects: list[dict[str, Any]], declared_name: str
) -> list[dict[str, Any]]:
    """按旧版申报的名称查找候选项目。

    先按项目名称匹配；项目名称没有命中时再按工程地点（工点名称）匹配。
    同一项目可能同时命中两个字段，按项目编号/主键去重。
    """
    name = clean(declared_name)
    if not name:
        return []

    matched: list[dict[str, Any]] = []
    seen: set[tuple[Any, str]] = set()
    for field in ("项目名称", "工程地点"):
        for project in projects:
            if clean(project.get(field)) != name:
                continue
            key = (project.get("id"), clean(project.get("项目编号")))
            if key in seen:
                continue
            seen.add(key)
            matched.append(project)
        if matched:
            # 项目名称是规范里的主引用字段，命中后不再回退到工程地点，
            # 避免同一项目因两个字段同名被重复计数。
            break
    return matched


def find_project_by_number(
    projects: list[dict[str, Any]], project_number: str
) -> dict[str, Any] | None:
    number = clean(project_number)
    if not number:
        return None
    return next(
        (project for project in projects if clean(project.get("项目编号")) == number),
        None,
    )


def resolve_project_reference(
    projects: list[dict[str, Any]],
    *,
    project_number: str | None = None,
    declared_name: str | None = None,
) -> dict[str, Any]:
    """解析一个项目引用。

    返回值：
      project      唯一命中的项目，未唯一命中时为 None
      candidates   旧名称命中的候选项目（0/1/多个）
      mode         "number" | "name" | "ambiguous" | "not_found" | "missing"
      reason       给待认领列表看的可读原因
    """
    number = clean(project_number)
    name = clean(declared_name)

    if number:
        project = find_project_by_number(projects, number)
        if project is None:
            return {
                "project": None,
                "candidates": [],
                "mode": "not_found",
                "reason": f"项目编号“{number}”不存在",
            }
        return {
            "project": project,
            "candidates": [project],
            "mode": "number",
            "reason": f"按项目编号“{number}”唯一定位",
        }

    candidates = project_candidates(projects, name)
    if len(candidates) == 1:
        return {
            "project": candidates[0],
            "candidates": candidates,
            "mode": "name",
            "reason": f"按名称“{name}”唯一匹配项目{candidates[0].get('项目编号', '')}",
        }
    if len(candidates) > 1:
        numbers = "、".join(clean(p.get("项目编号")) for p in candidates)
        return {
            "project": None,
            "candidates": candidates,
            "mode": "ambiguous",
            "reason": (
                f"原申报只提供了名称“{name}”，该名称同时匹配 {len(candidates)} 个项目"
                f"（{numbers}），无法唯一确定归属，需交接人员认领"
            ),
        }
    if name:
        return {
            "project": None,
            "candidates": [],
            "mode": "not_found",
            "reason": f"名称“{name}”未匹配到任何项目",
        }
    return {
        "project": None,
        "candidates": [],
        "mode": "missing",
        "reason": "未提供项目编号或项目名称",
    }


def candidate_numbers(candidates: list[dict[str, Any]]) -> list[str]:
    return [clean(project.get("项目编号")) for project in candidates if clean(project.get("项目编号"))]
