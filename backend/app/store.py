"""Durable module records; a write transaction holds its snapshot through validation."""

from contextlib import closing, contextmanager
from contextvars import ContextVar
import json
import os
from pathlib import Path
import sqlite3

from app.seed import SEED_ROWS
from app.legacy_scenario import LEGACY_SCENARIO_ROWS


class Store:
    def __init__(self):
        self.path = Path(os.environ.get("WORKBENCH_DB", "runtime/workbench.sqlite3"))
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.active = ContextVar("workbench_transaction", default=None)
        with closing(self.connect()) as db, db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS modules (name TEXT PRIMARY KEY, records TEXT NOT NULL)"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)"
            )
            db.executemany(
                "INSERT OR IGNORE INTO modules VALUES (?,?)",
                [
                    (name, json.dumps(rows, ensure_ascii=False))
                    for name, rows in SEED_ROWS.items()
                ],
            )
            # 历史场景数据只补一次：已有数据库里若已有同编号记录则不重复写入。
            seeded = db.execute(
                "SELECT value FROM meta WHERE key='legacy_scenario_seeded'"
            ).fetchone()
            if seeded is None:
                for name, rows in LEGACY_SCENARIO_ROWS.items():
                    current = self.read(db, name)
                    keys = {str(row.get("钻孔编号") or row.get("id")) for row in current}
                    for row in rows:
                        key = str(row.get("钻孔编号") or row.get("id"))
                        if key not in keys:
                            current.append(row)
                            keys.add(key)
                    db.execute(
                        "UPDATE modules SET records=? WHERE name=?",
                        (json.dumps(current, ensure_ascii=False), name),
                    )
                db.execute(
                    "INSERT OR REPLACE INTO meta VALUES ('legacy_scenario_seeded', 'true')"
                )

    def connect(self):
        return sqlite3.connect(self.path, timeout=10)

    @contextmanager
    def edit(self, module):
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            records = self.read(db, module)
            token = self.active.set((db, module, records))
            try:
                yield
                db.execute(
                    "UPDATE modules SET records=? WHERE name=?",
                    (json.dumps(records, ensure_ascii=False), module),
                )
            finally:
                self.active.reset(token)

    @staticmethod
    def read(db, module):
        row = db.execute(
            "SELECT records FROM modules WHERE name=?", (module,)
        ).fetchone()
        return json.loads(row[0]) if row else []

    def module_names(self):
        # 运行期可能出现迁移临时记录以外的模块（仍由种子模块清单约束）。
        with closing(self.connect()) as db:
            names = [
                row[0]
                for row in db.execute("SELECT name FROM modules ORDER BY name").fetchall()
            ]
        return names or sorted(SEED_ROWS)

    # ---- 运行期开关（例如旧客户端兼容窗口） ----

    def get_meta(self, key: str, default=None):
        with closing(self.connect()) as db:
            row = db.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        if row is None:
            return default
        return json.loads(row[0])

    def set_meta(self, key: str, value) -> None:
        with closing(self.connect()) as db, db:
            db.execute(
                "INSERT INTO meta(key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, json.dumps(value, ensure_ascii=False)),
            )

    def rows(self, module):
        active = self.active.get()
        if active:
            db, current, records = active
            return records if module == current else self.read(db, module)
        with closing(self.connect()) as db:
            return self.read(db, module)

    def find(self, module, entry_id):
        return next((row for row in self.rows(module) if row["id"] == entry_id), None)

    def overview(self):
        with closing(self.connect()) as db:
            modules = []
            for key, encoded in db.execute(
                "SELECT name, records FROM modules ORDER BY name"
            ):
                rows = json.loads(encoded)
                modules.append(
                    dict(
                        name=key,
                        created=len(rows),
                        pending=sum(bool(r.get("pending")) for r in rows),
                        abnormal=sum(bool(r.get("abnormal")) for r in rows),
                    )
                )
        cards = [{"label": "业务模块", "value": len(modules)}]
        for field, label in [
            ("created", "记录总数"),
            ("pending", "待处理"),
            ("abnormal", "异常量"),
        ]:
            cards.append({"label": label, "value": sum(row[field] for row in modules)})
        return {"cards": cards, "modules": modules}


store = Store()
