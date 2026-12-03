"""项目登记领域服务：跨模块链路起点，承载下游钻孔/报告/测点的项目来源约束。

结题检查按“项目编号”取所属钻孔：旧存量中已唯一核对的钻孔沿用原钻孔编号，
待认领或归属不明的钻孔不参与结题，直到交接人员完成认领。
"""
from __future__ import annotations

from typing import Any

from app import project_refs
from app.services.base import BaseModuleService
from app.store import store


class ProjectRegisterService(BaseModuleService):
    MODULE = "project_register"
    ENTITY = "勘察项目"
    OPERATION_TERM = "确认立项"
    ACTION_HOLD = None
    LIST_FIELDS = ["项目编号", "项目名称", "工程地点", "勘察阶段", "建设单位", "项目负责人", "登记日期", "备注说明"]
    REQUIRED_FIELDS = ["项目编号", "项目名称", "工程地点"]
    STATUS_ORDER = ["待立项", "已立项", "勘察中", "已结题"]
    ACTION_RULES = {"确认立项": "已立项", "启动勘察": "勘察中", "结题归档": "已结题"}
    NEGATIVE_ACTIONS = []

    def _propagate_status_change(
        self, entry: dict[str, Any], action: str, target: str
    ) -> None:
        """结题归档后把本次结题请求采用的钻孔范围落档，便于事后核对。"""
        if action != "结题归档":
            return
        entry["完成检查"] = self.completion_check(entry)

    def _run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        """结题归档前先做范围核对，与 _propagate_status_change 的检查口径一致。"""
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        target = self.ACTION_RULES.get(action)
        if target is None:
            return None, f"动作「{action}」不属于{self.MODULE}可执行范围"
        if action == "结题归档":
            check = self.completion_check(entry)
            if check["blocked_by_claims"]:
                blocking = "、".join(check["claim_pending_boreholes"])
                return None, (
                    f"项目 {check['项目编号']} 仍有待认领钻孔（{blocking}），"
                    "认领前不能用于结题"
                )
            entry["完成检查"] = check
        return super()._run_action(entry_id, action)

    # ------------ 结题前检查（供动作与验收复用） ------------

    def completion_check(self, entry: dict[str, Any]) -> dict[str, Any]:
        """按实际项目编号列出所属钻孔，并给出结题阻断原因。

        新终端用于验收“结题请求采用范围”：
          - 按项目编号归属且已认领的钻孔才计入范围；
          - 只有名称、且名称同时匹配多个项目的旧钻孔列为待认领，
            在双方确认前不归入任何一个项目，也不计入结题；
          - 只要还有与本项目相关的待认领钻孔，就阻断结题归档。
        """
        project_number = project_refs.clean(entry.get("项目编号"))
        project_name = project_refs.clean(entry.get("项目名称"))
        projects = store.rows("project_register")
        borehole_rows = store.rows("borehole_record")

        in_scope: list[dict[str, Any]] = []
        pending_claim: list[dict[str, Any]] = []
        name_only_matches: list[dict[str, Any]] = []
        for row in borehole_rows:
            row_number = project_refs.clean(row.get("项目编号"))
            declared = project_refs.clean(
                row.get("所属项目") or row.get("项目名称")
            )
            if row_number and row_number == project_number:
                if project_refs.clean(row.get("认领状态")) in {"待认领"}:
                    pending_claim.append(row)
                else:
                    in_scope.append(row)
                continue
            if row_number:
                continue
            # 没有项目编号的旧记录：只有名称。名称命中本项目、且同时命中
            # 其它项目时，不能直接算入本项目。
            matched = project_refs.project_candidates(projects, declared)
            matched_numbers = project_refs.candidate_numbers(matched)
            if not matched_numbers:
                continue
            if project_number in matched_numbers:
                if len(matched_numbers) > 1:
                    # 同名多项目且尚未认领：与待认领同级，阻断结题。
                    pending_claim.append(row)
                elif not declared == project_name:
                    name_only_matches.append(row)
            else:
                name_only_matches.append(row)

        return {
            "项目编号": project_number,
            "项目名称": project_name,
            "scope_source": "项目编号",
            "boreholes_in_scope": [r.get("钻孔编号") for r in in_scope],
            "claim_pending_boreholes": [r.get("钻孔编号") for r in pending_claim],
            "name_only_boreholes": [r.get("钻孔编号") for r in name_only_matches],
            "excluded": [r.get("钻孔编号") for r in pending_claim + name_only_matches],
            "blocked_by_claims": bool(pending_claim),
            "can_archive": not pending_claim,
        }
