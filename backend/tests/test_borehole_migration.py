"""存量钻孔引用迁移与会话验收：在独立空库上验证，不污染运行库。

用法（在 backend 目录）：
  .venv/bin/python -I tests/test_borehole_migration.py
退出码 0 表示全部通过。每个用例前重置到迁移前场景，再执行迁移。
"""
from __future__ import annotations

import copy
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

_tmp = tempfile.NamedTemporaryFile(suffix=".sqlite3", delete=False)
_tmp.close()
os.environ["WORKBENCH_DB"] = _tmp.name

from app import migrations  # noqa: E402
from app.legacy_scenario import LEGACY_SCENARIO_ROWS  # noqa: E402
from app.services.borehole_record import BoreholeRecordService  # noqa: E402
from app.services.project_register import ProjectRegisterService  # noqa: E402
from app.store import store  # noqa: E402


def rows_by_number():
    return {r["钻孔编号"]: r for r in store.rows("borehole_record")}


def trim_scenario_seeds() -> None:
    """去掉自动补进种子库的场景记录，改由测试自己按顺序写入。"""
    with store.edit("borehole_record"):
        rows = store.rows("borehole_record")
        rows[:] = [r for r in rows if not str(r.get("钻孔编号", "")).startswith("B")]
    with store.edit("project_register"):
        rows = store.rows("project_register")
        rows[:] = [r for r in rows if not str(r.get("项目编号", "")).startswith("PRJ-")]
    with store.edit("stratum_layer"):
        rows = store.rows("stratum_layer")
        rows[:] = [r for r in rows if not str(r.get("所属钻孔", "")).startswith("B")]


def seed_legacy_scenario() -> None:
    for name, seed_rows in LEGACY_SCENARIO_ROWS.items():
        with store.edit(name):
            store.rows(name).extend(copy.deepcopy(seed_rows))


class MigrationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        trim_scenario_seeds()

    def setUp(self):
        # 干净的迁移前存量：B16/B17/B18 只有名称，B19 已按项目编号登记。
        with store.edit("borehole_record"):
            rows = store.rows("borehole_record")
            rows[:] = []
        with store.edit("project_register"):
            rows = store.rows("project_register")
            rows[:] = []
        seed_legacy_scenario()
        store.set_meta(migrations.MIGRATION_KEY, None)
        store.set_meta(migrations.LEGACY_WINDOW_KEY, None)
        migrations.migrate_borehole_project_refs()
        migrations.set_legacy_window(enabled=True, days=30)

    def test_unique_name_keeps_borehole_number(self):
        row = rows_by_number()["B16"]
        self.assertEqual(row["项目编号"], "PRJ-NORTH-001")
        self.assertEqual(row["钻孔编号"], "B16")
        self.assertEqual(row["认领状态"], "已认领")

    def test_shared_name_goes_to_claim_queue(self):
        row = rows_by_number()["B17"]
        self.assertEqual(row["认领状态"], "待认领")
        queue = {item["钻孔编号"]: item for item in BoreholeRecordService().claim_queue()}
        self.assertEqual(queue["B17"]["候选项目编号"], ["PRJ-EAST-001", "PRJ-WEST-001"])
        self.assertEqual(queue["B17"]["原申报内容"]["所属项目"], "城东工业园工点")
        self.assertIn("无法唯一确定", queue["B17"]["待认领原因"])

    def test_claim_is_blocked_from_both_projects(self):
        svc = ProjectRegisterService()
        for pid in (101, 102):
            check = svc.completion_check(svc.get_entry(pid))
            self.assertIn("B17", check["claim_pending_boreholes"])
            self.assertFalse(check["can_archive"])
            archived, _ = svc.run_action(pid, "结题归档")
            self.assertIsNone(archived)
        # B19 不能因为同名工点被算进场地东。
        east = svc.completion_check(svc.get_entry(101))
        self.assertNotIn("B19", east["boreholes_in_scope"])
        west = svc.completion_check(svc.get_entry(102))
        self.assertIn("B19", west["boreholes_in_scope"])

    def test_new_client_by_number_never_lands_east(self):
        service = BoreholeRecordService()
        entry, missing = service.create_entry(
            {"项目编号": "PRJ-WEST-001", "钻孔编号": "B19X", "钻孔深度": "24"}
        )
        self.assertFalse(missing)
        self.assertEqual(entry["项目编号"], "PRJ-WEST-001")
        self.assertFalse(service.find_boreholes_by_project("PRJ-EAST-001"))

    def test_handover_claim_requeues_scope(self):
        service = BoreholeRecordService()
        queue = {item["钻孔编号"]: item for item in service.claim_queue()}
        entry, message = service.claim(
            queue["B17"]["id"], project_number="PRJ-WEST-001", operator="交接员"
        )
        self.assertIsNotNone(entry, message)
        self.assertEqual(entry["项目编号"], "PRJ-WEST-001")
        chain = service.validate_full_chain(entry)
        self.assertTrue(chain["valid"])
        check = ProjectRegisterService().completion_check(
            ProjectRegisterService().get_entry(102)
        )
        self.assertIn("B17", check["boreholes_in_scope"])
        self.assertNotIn("B17", check["claim_pending_boreholes"])
        # B18 仍未认领，场地西的结题请求仍被阻断，但 B17 已经计入范围。
        self.assertIn("B18", check["claim_pending_boreholes"])

    def test_rollback_keeps_claimed_and_legacy_lookup(self):
        service = BoreholeRecordService()
        queue = {item["钻孔编号"]: item for item in service.claim_queue()}
        service.claim(queue["B17"]["id"], project_number="PRJ-WEST-001")
        result = migrations.rollback_borehole_project_refs()
        self.assertTrue(result["ok"])
        # 人工认领在回滚后保留。
        self.assertEqual(rows_by_number()["B17"]["项目编号"], "PRJ-WEST-001")
        # 未认领的旧记录回到迁移前形态，但已受理记录仍能按编号查到。
        self.assertNotIn("项目编号", rows_by_number()["B18"])
        for number in ("B18", "B19"):
            legacy = service.legacy_lookup(number)
            self.assertTrue(legacy["found"])
            self.assertEqual(legacy["entry_id"] is not None, True)
        self.assertEqual(service.legacy_lookup("B19")["项目编号"], "PRJ-WEST-001")


def tearDownModule():
    Path(_tmp.name).unlink(missing_ok=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
