"""钻孔记录领域服务：跨模块约束 — 开孔须项目已立项，终孔前地层/土样/测试须完成。

项目归属迁移（geotech-survey v3）：
  - 新记录按“项目编号”保存归属；旧记录可能只带“项目名称”。
  - 旧版客户端仍可按项目名称登记和查询，服务端通过 project_refs 做兼容解析。
  - 名称命中多个项目时不得猜测，登记为“待认领”（claim_status=ambiguous），
    列出候选项目与原申报内容；认领前该钻孔不参与任何结题检查。
"""
from __future__ import annotations

from typing import Any

from app import project_refs
from app.services.base import BaseModuleService
from app.store import store

# 钻孔归属字段
PROJECT_NUMBER_FIELD = "项目编号"
DECLARED_NAME_FIELD = "所属项目"
LEGACY_NAME_FIELD = "项目名称"
CLAIM_STATUS_FIELD = "认领状态"
CLAIM_REASON_FIELD = "待认领原因"
CANDIDATES_FIELD = "候选项目"
DECLARED_PAYLOAD_FIELD = "原申报内容"

CLAIM_PENDING = "待认领"
CLAIM_RESOLVED = "已认领"
# 未认领的钻孔不能参与结题检查，也不会被结题请求采用。
BLOCKING_CLAIM_STATUSES = {CLAIM_PENDING}


def entry_project_number(entry: dict[str, Any]) -> str:
    return project_refs.clean(entry.get(PROJECT_NUMBER_FIELD))


def entry_declared_name(entry: dict[str, Any]) -> str:
    """记录上保存的原申报名称（旧记录叫所属项目，过渡期也可写项目名称）。"""
    return project_refs.clean(
        entry.get(DECLARED_NAME_FIELD) or entry.get(LEGACY_NAME_FIELD)
    )


def entry_is_claim_pending(entry: dict[str, Any]) -> bool:
    return project_refs.clean(entry.get(CLAIM_STATUS_FIELD)) in BLOCKING_CLAIM_STATUSES


def entry_claim_blocks_archive(entry: dict[str, Any]) -> bool:
    """待认领、或同名称命中多个项目且尚未认领的钻孔，都不能参与结题。"""
    status = project_refs.clean(entry.get(CLAIM_STATUS_FIELD))
    if status in BLOCKING_CLAIM_STATUSES:
        return True
    if status == "" and not entry_project_number(entry):
        matches = project_refs.project_candidates(
            store.rows("project_register"), entry_declared_name(entry)
        )
        return len(matches) > 1
    return False


def borehole_is_usable(entry: dict[str, Any]) -> bool:
    """认领中的钻孔不能被任何一方用于结题。"""
    return not entry_is_claim_pending(entry)


class BoreholeRecordService(BaseModuleService):
    MODULE = "borehole_record"
    ENTITY = "钻孔档案"
    OPERATION_TERM = "开始钻进"
    ACTION_HOLD = {
        "action": "确认终孔",
        "match_field": "钻孔编号",
        "source": "borehole_record",
        "source_status": "待开孔",
        "message": "钻孔尚未开始钻进，请先执行\"开始钻进\"",
    }
    LIST_FIELDS = [
        "钻孔编号",
        "所属项目",
        "项目编号",
        "项目名称",
        "认领状态",
        "钻孔深度",
        "孔口标高",
        "地下水水位",
        "钻探日期",
        "钻机型号",
        "备注说明",
    ]
    REQUIRED_FIELDS = ["钻孔编号", "所属项目", "钻孔深度"]
    # 迁移记录里的 项目编号/项目名称/认领状态 只作归属证据，不随登记覆盖。
    PROTECTED_FIELDS = ("项目编号", "项目名称", "认领状态", "待认领原因", "候选项目", "原申报内容")
    STATUS_ORDER = ["待开孔", "钻进中", "已终孔", "已封孔"]
    ACTION_RULES = {"开始钻进": "钻进中", "确认终孔": "已终孔", "执行封孔": "已封孔"}
    NEGATIVE_ACTIONS = []

    # ------------ 登记：兼容新旧客户端 ------------

    def _create_entry(
        self, values: dict[str, Any]
    ) -> tuple[dict[str, Any] | None, list[str]]:
        missing = [
            field
            for field in self.REQUIRED_FIELDS
            if not project_refs.clean(values.get(field))
        ]
        # 新客户端可能只提交项目编号、不重复提交名称；名称可从项目里补。
        if "所属项目" in missing and project_refs.clean(values.get(PROJECT_NUMBER_FIELD)):
            missing.remove("所属项目")
        if missing:
            return None, ["register_missing_" + field for field in missing]

        projects = store.rows("project_register")
        resolution = project_refs.resolve_project_reference(
            projects,
            project_number=values.get(PROJECT_NUMBER_FIELD),
            declared_name=values.get(DECLARED_NAME_FIELD),
        )

        if resolution["mode"] == "not_found":
            return None, [f"cross_ref_parent_not_found_所属项目_{resolution['reason']}"]
        if resolution["mode"] == "missing":
            return None, ["cross_ref_missing_parent_所属项目"]
        if resolution["mode"] in ("number", "name"):
            parent = resolution["project"]
            if parent.get("abnormal"):
                return None, (
                    "cross_ref_parent_abnormal_所属项目_"
                    + project_refs.clean(parent.get("项目编号"))
                )
            declared = project_refs.clean(values.get(DECLARED_NAME_FIELD))
            if declared and declared not in (
                project_refs.clean(parent.get("项目名称")),
                project_refs.clean(parent.get("工程地点")),
            ):
                return None, [
                    "cross_ref_project_name_mismatch_"
                    f"项目编号_{project_refs.clean(parent.get('项目编号'))}"
                    f"_名称_{declared}"
                ]

        rows = store.rows(self.MODULE)
        entry: dict[str, Any] = {
            "id": max((int(row.get("id", 0)) for row in rows), default=0) + 1
        }
        entry.update({field: values.get(field) for field in self.LIST_FIELDS})
        # 项目归属字段由解析结果写回，登记请求里的原始值不直接落盘。
        for field in self.PROTECTED_FIELDS:
            entry.pop(field, None)
        # 原申报内容只保留客户端真正申报的字段，回显时不掺服务端补写的值。
        entry[DECLARED_PAYLOAD_FIELD] = {
            key: value
            for key, value in values.items()
            if value not in (None, "")
            and key
            not in ("client_version", "received_via", "receipt_id", "report_operator")
        }
        entry["status"] = self.STATUS_ORDER[0]
        entry["pending"] = True
        entry["abnormal"] = False

        project = resolution["project"]
        candidates = resolution["candidates"]
        entry[DECLARED_NAME_FIELD] = (
            project_refs.clean(values.get(DECLARED_NAME_FIELD))
            or project_refs.clean(values.get(LEGACY_NAME_FIELD))
        )
        if project is not None:
            entry[PROJECT_NUMBER_FIELD] = project_refs.clean(project.get("项目编号"))
            entry[LEGACY_NAME_FIELD] = project_refs.clean(project.get("项目名称"))
            entry[CLAIM_STATUS_FIELD] = CLAIM_RESOLVED
            entry[CLAIM_REASON_FIELD] = ""
            entry[CANDIDATES_FIELD] = []
        else:
            # 同名多项目：保留原申报内容，等待交接人员认领。
            entry[PROJECT_NUMBER_FIELD] = ""
            entry[LEGACY_NAME_FIELD] = entry[DECLARED_NAME_FIELD]
            entry[CLAIM_STATUS_FIELD] = CLAIM_PENDING
            entry[CLAIM_REASON_FIELD] = resolution["reason"]
            entry[CANDIDATES_FIELD] = [
                project_refs.project_summary(candidate) for candidate in candidates
            ]
            entry["pending"] = True

        # 受理回执：登记来源与客户端版本，切换/回滚后都能按钻孔编号查到。
        registry = entry.setdefault("登记来源", {})
        registry["client_version"] = project_refs.clean(values.get("client_version")) or "unknown"
        registry["received_via"] = project_refs.clean(values.get("received_via")) or "resource"
        registry["received_at"] = self._received_at()
        registry.setdefault("receipts", []).append(
            {
                "receipt_id": f"RC-{entry['钻孔编号']}-{entry['id']}",
                "client_version": registry["client_version"],
                "received_via": registry["received_via"],
                "received_at": registry["received_at"],
                "accepted": True,
            }
        )
        rows.append(entry)
        return entry, []

    @staticmethod
    def _received_at() -> str:
        from datetime import datetime, timezone

        return datetime.now(timezone.utc).isoformat(timespec="seconds")

    # ------------ 查询：旧终端按名称查，新终端按编号查 ------------

    def list_entries(
        self,
        *,
        filters: dict[str, str] | None = None,
        keyword: str | None = None,
        status: str | None = None,
        page: int = 1,
        size: int = 20,
    ) -> tuple[list[dict[str, Any]], int]:
        rows = list(store.rows(self.MODULE))
        filters = filters or {}

        # 旧终端的“所属项目=名称”查询：同时匹配项目编号、规范项目名称与历史字段。
        declared = project_refs.clean(filters.get(DECLARED_NAME_FIELD))
        if declared:
            filters = dict(filters)
            filters.pop(DECLARED_NAME_FIELD)
            rows = [
                row
                for row in rows
                if declared.casefold()
                in (
                    entry_project_number(row)
                    + " "
                    + project_refs.clean(row.get(LEGACY_NAME_FIELD))
                    + " "
                    + entry_declared_name(row)
                ).casefold()
            ]

        # 新终端的“项目编号”查询：编号必须精确命中（不做包含匹配）。
        number = project_refs.clean(filters.get(PROJECT_NUMBER_FIELD))
        if number:
            filters = dict(filters)
            filters.pop(PROJECT_NUMBER_FIELD, None)
            rows = [row for row in rows if entry_project_number(row) == number]

        for field, expected in filters.items():
            if field in self.LIST_FIELDS:
                rows = [
                    row
                    for row in rows
                    if expected.casefold() in str(row.get(field, "")).casefold()
                ]
        if keyword and self.LIST_FIELDS:
            needle = keyword.casefold()
            rows = [
                row
                for row in rows
                if needle in str(row.get(self.LIST_FIELDS[0], "")).casefold()
            ]
        if status:
            rows = [row for row in rows if row.get("status") == status]
        total = len(rows)
        start = (page - 1) * size
        return rows[start:start + size], total

    def find_boreholes_by_project(
        self, project_number: str, *, include_claim_pending: bool = False
    ) -> list[dict[str, Any]]:
        number = project_refs.clean(project_number)
        rows = store.rows(self.MODULE)
        return [
            row
            for row in rows
            if entry_project_number(row) == number
            and (include_claim_pending or borehole_is_usable(row))
        ]

    def find_legacy_name_matches(self, declared_name: str) -> list[dict[str, Any]]:
        """只有名称、没有项目编号，且名称同时匹配多个项目的存量记录。"""
        projects = store.rows("project_register")
        rows = store.rows(self.MODULE)
        result: list[dict[str, Any]] = []
        for row in rows:
            if entry_project_number(row):
                continue
            declared = entry_declared_name(row)
            if declared != project_refs.clean(declared_name):
                continue
            if len(project_refs.project_candidates(projects, declared)) <= 1:
                continue
            result.append(row)
        return result

    def find_boreholes_by_name(self, declared_name: str) -> list[dict[str, Any]]:
        name = project_refs.clean(declared_name)
        return [
            row
            for row in store.rows(self.MODULE)
            if name and name.casefold() in entry_declared_name(row).casefold()
        ]

    def effective_project_for(self, entry: dict[str, Any]) -> dict[str, Any] | None:
        """钻孔当前的有效归属项目（只认已认领且有项目编号的记录）。"""
        number = entry_project_number(entry)
        if not number or entry_claim_blocks_archive(entry):
            return None
        return project_refs.find_project_by_number(
            store.rows("project_register"), number
        )

    # ------------ 旧客户端兼容查询 ------------

    def legacy_lookup(self, borehole_number: str) -> dict[str, Any]:
        """旧终端按钻孔编号查询接口，返回实际关联的原钻孔与登记状态。"""
        number = project_refs.clean(borehole_number)
        entry = next(
            (row for row in store.rows(self.MODULE) if row.get("钻孔编号") == number),
            None,
        )
        if entry is None:
            return {"found": False, "钻孔编号": number, "error": f"钻孔 {number} 不存在"}
        project = self.effective_project_for(entry)
        registry = entry.get("登记来源") or {}
        return {
            "found": True,
            "钻孔编号": entry.get("钻孔编号"),
            "entry_id": entry.get("id"),
            "钻孔档案": entry,
            "登记状态": entry.get("status"),
            "认领状态": entry.get(CLAIM_STATUS_FIELD, ""),
            "项目编号": entry_project_number(entry) or None,
            "所属项目": entry_declared_name(entry),
            "关联项目": (
                {
                    "项目编号": project.get("项目编号"),
                    "项目名称": project.get("项目名称"),
                }
                if project
                else None
            ),
            "登记来源": {
                "client_version": registry.get("client_version"),
                "received_via": registry.get("received_via"),
                "received_at": registry.get("received_at"),
            },
            "近期回执": (registry.get("receipts") or [])[-1:] or [],
            "回执总数": len(registry.get("receipts") or []),
        }

    # ------------ 认领 ------------

    def claim(
        self,
        entry_id: int,
        *,
        project_number: str,
        operator: str = "",
        remark: str = "",
    ) -> tuple[dict[str, Any] | None, str]:
        """交接人员从待认领列表选择候选项目后，明确归属该钻孔。"""
        return self.resolve_claim(entry_id, project_number, operator=operator, remark=remark)

    def resolve_claim(
        self,
        entry_id: int,
        project_number: str,
        *,
        operator: str = "",
        remark: str = "",
    ) -> tuple[dict[str, Any] | None, str]:
        """交接人员认领：把待认领钻孔明确归属到某个候选项目。"""
        target = project_refs.clean(project_number)
        if not target:
            return None, "认领时必须提供项目编号"
        with store.edit(self.MODULE):
            entry = store.find(self.MODULE, entry_id)
            if entry is None:
                return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
            if not entry_is_claim_pending(entry):
                return None, f"{self.ENTITY} {entry_id} 不是待认领记录"
            candidates = entry.get(CANDIDATES_FIELD) or []
            numbers = project_refs.candidate_numbers(candidates)
            if target not in numbers:
                return None, (
                    f"项目编号“{target}”不在该钻孔的候选项目中："
                    + "、".join(numbers or ["无"])
                )
            project = project_refs.find_project_by_number(
                store.rows("project_register"), target
            )
            if project is None:
                return None, f"项目编号“{target}”不存在"
            entry[PROJECT_NUMBER_FIELD] = target
            entry[LEGACY_NAME_FIELD] = project_refs.clean(project.get("项目名称"))
            entry[CLAIM_STATUS_FIELD] = CLAIM_RESOLVED
            entry[CLAIM_REASON_FIELD] = ""
            entry["pending"] = False
            entry["claim_history"] = [
                {
                    "project_number": target,
                    "operator": operator,
                    "remark": remark,
                    "resolved_at": self._received_at(),
                }
            ]
            return entry, (
                f"{self.ENTITY} {entry.get('钻孔编号')} 已认领到项目 {target}"
            )

    def claim_queue(self) -> list[dict[str, Any]]:
        """待认领列表：带两个候选项目、原申报内容与待认领原因。"""
        return [
            {
                "id": row.get("id"),
                "钻孔编号": row.get("钻孔编号"),
                "登记状态": row.get("status"),
                "原申报内容": row.get(DECLARED_PAYLOAD_FIELD)
                or {DECLARED_NAME_FIELD: entry_declared_name(row)},
                "待认领原因": row.get(CLAIM_REASON_FIELD, ""),
                "候选项目": row.get(CANDIDATES_FIELD) or [],
                "候选项目编号": project_refs.candidate_numbers(
                    row.get(CANDIDATES_FIELD) or []
                ),
            }
            for row in store.rows(self.MODULE)
            if entry_is_claim_pending(row)
        ]

    # ------------ 项目归属修正 ------------

    def update_project_reference(
        self, entry_id: int, project_number: str
    ) -> tuple[dict[str, Any] | None, str]:
        """过渡期按项目编号修正归属；项目编号必须真实存在。"""
        target = project_refs.clean(project_number)
        if not target:
            return None, "项目编号不能为空"
        project = project_refs.find_project_by_number(
            store.rows("project_register"), target
        )
        if project is None:
            return None, f"项目编号“{target}”不存在"
        with store.edit(self.MODULE):
            entry = store.find(self.MODULE, entry_id)
            if entry is None:
                return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
            entry[PROJECT_NUMBER_FIELD] = target
            entry[LEGACY_NAME_FIELD] = project_refs.clean(project.get("项目名称"))
            entry[CLAIM_STATUS_FIELD] = CLAIM_RESOLVED
            entry[CLAIM_REASON_FIELD] = ""
            entry[CANDIDATES_FIELD] = []
            return entry, (
                f"{self.ENTITY} {entry.get('钻孔编号')} 归属已更新为 {target}"
            )

    # ------------ 链路 ------------

    def query_parent(self, entry: dict[str, Any]) -> dict[str, Any] | None:
        return self.effective_project_for(entry)

    def validate_full_chain(self, entry: dict[str, Any]) -> dict[str, Any]:
        """钻孔 → 项目链路：按有效项目编号核对，待认领的钻孔链路视为断裂。"""
        chain: list[dict[str, Any]] = [{"module": self.MODULE, "entry": entry}]
        if entry_claim_blocks_archive(entry):
            return {
                "valid": False,
                "chain": chain,
                "chain_depth": len(chain),
                "broken_at": "borehole_record/待认领",
            }
        project = self.effective_project_for(entry)
        if not project:
            return {
                "valid": False,
                "chain": chain,
                "chain_depth": len(chain),
                "broken_at": "project_register/项目编号=" + (entry_project_number(entry) or "空"),
            }
        chain.append({"module": "project_register", "entry": project})
        return {
            "valid": True,
            "chain": chain,
            "chain_depth": len(chain),
            "broken_at": None,
        }

    # ------------ 状态流转 ------------

    def _check_cross_constraint(
        self, entry: dict[str, Any], action: str, target: str
    ) -> str | None:
        """终孔前必须确保该钻孔的地层已完成划分、土样采集已完成、原位测试已完成。"""
        if action != "确认终孔":
            return None

        bh_id = entry.get("钻孔编号", "")

        # 检查地层是否已划分
        stratum_rows = store.rows("stratum_layer")
        bh_strata = [r for r in stratum_rows if r.get("所属钻孔") == bh_id]
        if not bh_strata:
            return f"cross_constraint_borehole_{bh_id}_no_stratum"

        # 检查土样是否已取样
        soil_rows = store.rows("soil_sample")
        bh_soil = [r for r in soil_rows if r.get("取样钻孔") == bh_id]
        if not bh_soil:
            return f"cross_constraint_borehole_{bh_id}_no_soil_sample"

        # 检查钻探日志是否已填写
        log_rows = store.rows("drilling_log")
        bh_logs = [r for r in log_rows if r.get("钻孔编号") == bh_id]
        if not bh_logs:
            return f"cross_constraint_borehole_{bh_id}_no_drilling_log"

        return None

    def query_borehole_with_chain(self, borehole_id: str) -> dict[str, Any]:
        """查询钻孔的完整数据链路（地层+土样+试验+测试）。"""
        bh = next(
            (r for r in store.rows(self.MODULE) if r.get("钻孔编号") == borehole_id), None
        )
        if not bh:
            return {"error": f"钻孔 {borehole_id} 不存在"}

        stratum_rows = store.rows("stratum_layer")
        strata = [r for r in stratum_rows if r.get("所属钻孔") == borehole_id]

        soil_rows = store.rows("soil_sample")
        soils = [r for r in soil_rows if r.get("取样钻孔") == borehole_id]

        in_situ_rows = store.rows("in_situ_test")
        tests = [r for r in in_situ_rows if r.get("测试钻孔") == borehole_id]

        log_rows = store.rows("drilling_log")
        logs = [r for r in log_rows if r.get("钻孔编号") == borehole_id]

        gw_rows = store.rows("groundwater_obs")
        gw = [r for r in gw_rows if r.get("钻孔编号") == borehole_id]

        rock_rows = store.rows("rock_sample")
        rocks = [r for r in rock_rows if r.get("取样钻孔") == borehole_id]

        project = self.effective_project_for(bh)
        registry = bh.get("登记来源") or {}
        return {
            "borehole": bh,
            "project": (
                {
                    "项目编号": project.get("项目编号"),
                    "项目名称": project.get("项目名称"),
                }
                if project
                else None
            ),
            "claim_pending": entry_claim_blocks_archive(bh),
            "认领状态": bh.get(CLAIM_STATUS_FIELD, ""),
            "登记状态": bh.get("status"),
            "登记来源": {
                "client_version": registry.get("client_version"),
                "received_via": registry.get("received_via"),
                "received_at": registry.get("received_at"),
            },
            "stratum_layers": strata,
            "soil_samples": soils,
            "in_situ_tests": tests,
            "drilling_logs": logs,
            "groundwater_obs": gw,
            "rock_samples": rocks,
            "total_children": len(strata) + len(soils) + len(tests) + len(logs) + len(gw) + len(rocks),
        }
