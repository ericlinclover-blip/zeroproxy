"""AI 中央大脑路由: 影子评估 / 决策记录 / 白名单动作闭环 / 自动策略 / RouteNet 影子骨架。.

鉴权与安全边界: 全部端点均要求管理员登录 (_require_auth); 写端点仅放行白名单动作
(switch_node / restart_kernel / refresh_subscription), 绝不触碰防火墙、端口、凭据或删设备。
"""
from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from .common import *  # noqa: F403


class AiActionExecuteIn(BaseModel):
    """用户确认执行白名单动作请求体。."""

    action: str
    target_node_id: str = ""
    source_node_id: str = ""
    prob: float | None = None
    confidence: float | None = None
    reason: str = ""
    confirm: bool = False


class AiPreferenceIn(BaseModel):
    """用户对诊断建议的采纳或拒绝。不含域名、URL 或设备明细。."""

    action: str
    source_node_id: str = ""
    target_node_id: str = ""
    incident_id: str = ""
    obs_state: str = ""


class AiAutoPolicyIn(BaseModel):
    """白名单自动动作策略更新请求体。."""

    auto_enabled: bool | None = None
    auto_actions: list[str] | None = None
    auto_min_confidence: float | None = Field(default=None, ge=0.5, le=1.0)
    auto_cooldown_s: int | None = Field(default=None, ge=1800, le=86400)


@router.get("/api/ai/shadow")
def ai_shadow(request: Request) -> Any:  # noqa: ANN401
    """影子预测质量汇总: 目标节点 prob/60 分钟序列 + AUC/基线/资格 + 切换建议 + 可视化数据。."""
    with config.locked():
        state = load_state()
        if not _require_auth(state, request):
            return _err("未登录", 401)
    from .. import ai  # noqa: PLC0415, TID252

    return ai.shadow_report(node=request.query_params.get("node"))


@router.get("/api/ai/diagnosis")
def ai_diagnosis(request: Request) -> Any:  # noqa: ANN401
    """诊断卡: diagnosis / evidence / recommendation / confidence / freshness。."""
    with config.locked():
        state = load_state()
        if not _require_auth(state, request):
            return _err("未登录", 401)
    from .. import ai  # noqa: PLC0415, TID252

    return ai.diagnosis_report(node=request.query_params.get("node"))


@router.get("/api/ai/decisions")
def ai_decisions(request: Request, limit: int = 20) -> Any:  # noqa: ANN401
    """查询 AI 决策记录 (来自 ai.db ai_decision 表, 最新在前)。."""
    with config.locked():
        state = load_state()
        if not _require_auth(state, request):
            return _err("未登录", 401)
    from .. import ai_brain  # noqa: PLC0415, TID252

    return {"ok": True, "items": ai_brain.list_decisions(limit=limit)}


def _ai_actor(request: Request, state: dict[str, Any]) -> str:
    """管理员身份标识 (user@ip), 供审计与决策账本留痕。."""
    user = str((state.get("admin") or {}).get("username") or "admin")  # A2-9
    return f"{user}@{_client_ip(request)}"


@router.post("/api/ai/actions/execute")
def ai_action_execute(payload: AiActionExecuteIn, request: Request) -> Any:  # noqa: ANN401
    """执行用户确认的白名单 AI 动作 → 探测验证 → 回填结果标签。."""
    with config.locked():
        state = load_state()
        if not _require_auth(state, request):
            return _err("未登录", 401)
        actor = _ai_actor(request, state)
    if not payload.confirm:
        return _err("执行 AI 动作前需要用户显式确认", 400)
    from .. import ai_brain  # noqa: PLC0415, TID252

    try:
        return ai_brain.execute_action(
            payload.action,
            target_node_id=payload.target_node_id,
            source_node_id=payload.source_node_id,
            actor=actor,
            kind="execute",
            source="user",
            prob=payload.prob,
            confidence=payload.confidence,
            reason=payload.reason,
        )
    except ValueError as exc:
        return _err(str(exc), 400)


@router.post("/api/ai/decisions/{decision_id}/rollback")
def ai_decision_rollback(decision_id: int, request: Request) -> Any:  # noqa: ANN401
    """一键回滚可逆的 AI 决策记录。."""
    with config.locked():
        state = load_state()
        if not _require_auth(state, request):
            return _err("未登录", 401)
        actor = _ai_actor(request, state)
    from .. import ai_brain  # noqa: PLC0415, TID252

    try:
        return ai_brain.rollback_decision(decision_id, actor=actor)
    except ValueError as exc:
        return _err(str(exc), 400)


@router.post("/api/ai/auto-policy")
def ai_auto_policy(payload: AiAutoPolicyIn, request: Request) -> Any:  # noqa: ANN401
    """更新白名单自动动作策略 (模型门未通过前禁止开启 auto_enabled)。."""
    with config.locked():
        state = load_state()
        if not _require_auth(state, request):
            return _err("未登录", 401)
        actor = _ai_actor(request, state)
    from .. import ai_brain  # noqa: PLC0415, TID252

    try:
        return ai_brain.update_auto_policy(
            auto_enabled=payload.auto_enabled,
            auto_actions=payload.auto_actions,
            auto_min_confidence=payload.auto_min_confidence,
            auto_cooldown_s=payload.auto_cooldown_s,
            actor=actor,
        )
    except ValueError as exc:
        return _err(str(exc), 400)


@router.post("/api/ai/preference")
def ai_preference(payload: AiPreferenceIn, request: Request) -> Any:  # noqa: ANN401
    """记录用户采纳或拒绝诊断建议; 不开启 RouteNet 学习。."""
    with config.locked():
        state = load_state()
        if not _require_auth(state, request):
            return _err("未登录", 401)
    from .. import ai_brain  # noqa: PLC0415, TID252

    try:
        return ai_brain.record_preference(
            action=payload.action,
            source_node_id=payload.source_node_id,
            target_node_id=payload.target_node_id,
            incident_id=payload.incident_id,
            obs_state=payload.obs_state,
        )
    except ValueError as exc:
        return _err(str(exc), 400)


@router.get("/api/ai/routenet")
def ai_routenet(request: Request, target: str = "") -> Any:  # noqa: ANN401
    """RouteNet 分流建议接口 (只读影子骨架, 绝不改动分流规则)。."""
    with config.locked():
        state = load_state()
        if not _require_auth(state, request):
            return _err("未登录", 401)
    from .. import ai_brain  # noqa: PLC0415, TID252

    return ai_brain.routenet_shadow(state, target=target)
