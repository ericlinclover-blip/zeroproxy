"""AI 小核心路由: 影子预测质量汇总 (GET /api/ai/shadow)。.

自 panel.py 按业务域拆出 (照 diagnostics.py 惯例); 数据实现在 zeroproxy.ai
(独立 data/ai/ai.db), 本模块只做鉴权 + 转发。端点内惰性 import ..ai:
采集模块带 sqlite3/线程依赖, 面板启动路径不必为它付 import 成本。
"""
from typing import Any

from .common import *  # noqa: F403


@router.get("/api/ai/shadow")
def ai_shadow(request: Request) -> Any:  # noqa: ANN401
    """影子预测质量汇总: 目标节点 prob/60 分钟序列 + AUC/误报/样本数 + 切换建议。.

    ?node=<id> 可选: 目标节点 (前端连接场当前查看的节点); 缺省取最近出口节点。
    AI 开关关、库缺失或模型缺失 → ai.shadow_report() 内部诚实返回零值态
    (state="攒数据中"), 不抛错; 前端连接场据此隐藏 AI 层 (零回归降级)。
    """
    with config.locked():
        state = load_state()
        if not _require_auth(state, request):
            return _err("未登录", 401)
    from .. import ai  # noqa: PLC0415, TID252 — 惰性: 见模块 docstring
    return ai.shadow_report(node=request.query_params.get("node"))
