"""业务路由汇总：所有模块共用一套资源路由，由领域服务完成分派。"""
from __future__ import annotations

from app.routers import migration, resource

# 固定路径（迁移/认领/旧终端）必须先注册，避免被 /api/{module} 抢先匹配。
ROUTERS = [migration, resource]
