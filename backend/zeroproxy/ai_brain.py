"""ZeroProxy AI 中央大脑 · 可执行闭环 / 白名单自动动作 / 决策账本 / RouteNet 影子骨架。.

安全红线 (Eric 2026-12-26 亲批):
1. 严格白名单动作: 仅允许 `switch_node` (调整首选主力节点顺序) /
   `restart_kernel` (仅重启 xray 或 hysteria2 代理内核) /
   `refresh_subscription` (递增订阅刷新代际触发客户端同步)。
   绝不碰防火墙、端口、凭据/令牌、删设备或改管理员账号。
2. 自动动作默认关闭: AUC 未赢过规则基线前 (`qualified is False`)，
   既禁止开启 `auto_enabled`，也在运行期硬门禁拦截。
3. 置信门槛 + 冷却 + 可回滚 + 审计日志: 每次建议/执行/回滚/拦截均落 `ai.db`
   `ai_decision` 表，并在 `state.audit` 留痕；可执行动作保存前态快照支持一键回滚。
4. 模型失效回退规则基线零降级: 权重缺失/损坏时仍可基于规则与探活输出建议与决策闭环。
5. RouteNet 骨架: 只读影子分流建议，永不自动修改分流规则。
"""
from __future__ import annotations

import contextlib
import json
import time
from typing import Any

from . import ai, ai_observe, config, services, share_links
from .config import NODE_BY_ID, NODE_IDS

#: 唯一允许执行的白名单动作 (严禁扩展到防火墙/端口/凭据/删设备)
WHITELIST_ACTIONS: tuple[str, ...] = (
    "switch_node",
    "restart_kernel",
    "refresh_subscription",
)
WHITELIST_SET: frozenset[str] = frozenset(WHITELIST_ACTIONS)

#: 置信度与冷却硬下限
MIN_CONFIDENCE_FLOOR = 0.70
MAX_CONFIDENCE_CEIL = 0.99
MIN_COOLDOWN_S = 1800
MAX_DECISIONS_LIMIT = 100
ROUTENET_VERSION = "routenet-skeleton-0.1"
#: P4 自动 canary 冷却下限 (秒); 首轮仍默认关闭自动切换
AUTO_CANARY_COOLDOWN_S = 1800
AUTO_ACTION_FRESH_S = 90
AUTO_MIN_ATTEMPTS_5M = 10
AUTO_P95_IMPROVE_RATIO = 0.15
AUTO_P95_IMPROVE_MS = 30.0
AUTO_STABLE_CYCLES = 2
ROLLBACK_OBSERVE_MIN_S = 120
ROLLBACK_OBSERVE_MAX_S = 900
ROLLBACK_FAIL_RATE_DELTA = 0.10
ROLLBACK_P95_WORSEN_RATIO = 0.25


def record_decision(  # noqa: PLR0913
    *,
    kind: str,
    action: str,
    source: str,
    actor: str,
    status: str,
    detail: str,
    node_id: str | None = None,
    target_node_id: str | None = None,
    prob: float | None = None,
    confidence: float | None = None,
    snapshot: dict[str, Any] | None = None,
    outcome_label: int | None = None,
    outcome_detail: str | None = None,
    ts: int | None = None,
) -> int:
    """向 ai.db 的 ai_decision 写入一条决策记录并返回 id。."""
    now = ts if ts is not None else int(time.time())
    snap = json.dumps(snapshot, ensure_ascii=False) if snapshot is not None else None
    conn = ai._connect()  # noqa: SLF001
    try:
        cur = conn.execute(
            "INSERT INTO ai_decision"
            " (ts, kind, action, source, actor, node_id, target_node_id,"
            " prob, confidence, status, detail, snapshot_json, outcome_label, outcome_detail)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                now, kind[:32], action[:48], source[:32], actor[:64],
                node_id, target_node_id, prob, confidence,
                status[:32], detail[:240], snap, outcome_label,
                outcome_detail[:200] if outcome_detail else None,
            ),
        )
        conn.commit()
        return int(cur.lastrowid or 0)
    finally:
        conn.close()


def _decision_row_to_dict(row: tuple[Any, ...]) -> dict[str, Any]:
    """将 ai_decision 查询行转成面板可读字典。."""
    (
        did, ts, kind, action, source, actor, node_id, target_node_id,
        prob, confidence, status, detail, snap_json, outcome_label, outcome_detail,
    ) = row
    snapshot: dict[str, Any] | None = None
    if snap_json:
        with contextlib.suppress(json.JSONDecodeError, TypeError):
            snapshot = json.loads(snap_json)
    reversible = bool(
        status in ("executed", "auto_executed")
        and action in ("switch_node", "refresh_subscription")
        and isinstance(snapshot, dict),
    )
    metrics: dict[str, Any] | None = None
    if isinstance(snapshot, dict) and any(
        k in snapshot for k in ("before_rtt_ms", "after_rtt_ms", "before_retrans", "after_retrans", "zero_drop")
    ):
        b_rtt = snapshot.get("before_rtt_ms")
        a_rtt = snapshot.get("after_rtt_ms")
        d_rtt = (
            round(float(a_rtt) - float(b_rtt), 1)
            if isinstance(b_rtt, (int, float)) and isinstance(a_rtt, (int, float))
            else None
        )
        metrics = {
            "before_rtt_ms": b_rtt,
            "after_rtt_ms": a_rtt,
            "delta_rtt_ms": d_rtt,
            "before_retrans": snapshot.get("before_retrans"),
            "after_retrans": snapshot.get("after_retrans"),
            "reason": str(snapshot.get("reason") or ""),
            "zero_drop": bool(snapshot.get("zero_drop", False)),
        }
    return {
        "id": int(did),
        "ts": int(ts),
        "kind": str(kind),
        "action": str(action),
        "source": str(source),
        "actor": str(actor),
        "node_id": node_id,
        "node_name": NODE_BY_ID[node_id]["name"] if node_id in NODE_BY_ID else (node_id or ""),
        "target_node_id": target_node_id,
        "target_node_name": (
            NODE_BY_ID[target_node_id]["name"]
            if target_node_id in NODE_BY_ID
            else (target_node_id or "")
        ),
        "prob": prob,
        "confidence": confidence,
        "status": str(status),
        "detail": str(detail),
        "can_rollback": reversible,
        "outcome_label": outcome_label,
        "outcome_detail": outcome_detail or "",
        "metrics": metrics,
    }


def list_decisions(limit: int = 20) -> list[dict[str, Any]]:
    """查询最近 N 条 AI 决策记录 (按 id 倒序, 面板可查)。."""
    safe_limit = max(1, min(int(limit or 20), MAX_DECISIONS_LIMIT))
    try:
        conn = ai._connect()  # noqa: SLF001
        try:
            rows = conn.execute(
                "SELECT id, ts, kind, action, source, actor, node_id, target_node_id,"
                " prob, confidence, status, detail, snapshot_json, outcome_label, outcome_detail"
                " FROM ai_decision ORDER BY id DESC LIMIT ?",
                (safe_limit,),
            ).fetchall()
        finally:
            conn.close()
    except Exception:  # noqa: BLE001 — 库未就绪时诚实返回空列表
        return []
    return [_decision_row_to_dict(r) for r in rows]


def _verify_node_outcome(state: dict[str, Any], node_id: str) -> tuple[int | None, str]:
    """动作执行后立即探测目标节点, 回填 outcome_label (1=通过, 0=失败, None=未观测)。."""
    try:
        probe = services.probe_node(state, node_id, timeout=3.5)
    except Exception as exc:  # noqa: BLE001
        return None, f"探测异常: {exc}"
    ok = probe.get("ok")
    detail = str(probe.get("detail") or "")
    ms = probe.get("ms")
    if ok is True:
        suffix = f" ({round(float(ms))}ms)" if isinstance(ms, (int, float)) else ""
        return 1, f"目标节点探测通过{suffix}"
    if ok is False:
        return 0, f"目标节点探测失败: {detail or '不可达'}"
    return None, f"目标节点未完成主动探测: {detail or '环境不支持'}"


def _proxy_display_name(state: dict[str, Any], node_id: str) -> str:
    """将 node_id 映射为 Clash / sing-box 策略组中对应的节点显示名。."""
    if not node_id:
        return share_links.G_AUTO
    if node_id in NODE_BY_ID:
        return share_links._node_name(node_id)  # noqa: SLF001
    for entry in (state.get("chain") or {}).get("entries") or []:
        if isinstance(entry, dict) and f"chain-{entry.get('id', '')}" == node_id:
            return share_links.chain_node_name(entry)
    return share_links.G_AUTO


def build_ai_hint(state: dict[str, Any]) -> dict[str, Any]:
    """构造 /c/report 心跳下发的 ai_hint (端侧 Clash API 零断流热切指令)。.

    纪律:
    - AI 关闭 (ai.enabled=False) 或尚无切换指令 (hint_epoch=0) 时 enabled=False, 端侧不介入。
    - 仅切换新连接目标组 (PUT /proxies/{group}), 不拉配置、不重启内核、不掐断存量长连接。
    - fallback_order 基于真实公网遥测 (优先健康且低延迟/低重传) 排序供端侧兜底。
    """
    ai_cfg = state.get("ai") or {}
    ai_on = bool(ai_cfg.get("enabled", True))
    epoch = int(ai_cfg.get("hint_epoch") or 0)
    pref = str(ai_cfg.get("preferred_node") or "")
    mode = str(ai_cfg.get("hint_mode") or "")
    reason = str(ai_cfg.get("hint_reason") or "")
    updated_ts = int(ai_cfg.get("hint_updated_ts") or 0)
    nodes_cfg = state.get("nodes") or {}

    # 备选顺序: 结合真实遥测排序, 无遥测时按启用节点顺位
    node_health: dict[str, dict[str, Any]] = {}
    with contextlib.suppress(Exception):
        conn = ai._connect()  # noqa: SLF001
        try:
            node_health = ai._shadow_node_health(conn, int(time.time()), {})  # noqa: SLF001
        finally:
            conn.close()

    def _rank_key(item: tuple[int, str]) -> tuple[int, float, int]:
        idx, nid = item
        nh = node_health.get(nid) or {}
        if nh.get("probe_ok") is False:
            return (3, 99999.0, idx)
        c_fail = nh.get("client_fail_rate")
        retrans = nh.get("tcp_retrans_rate")
        degraded = (
            (isinstance(c_fail, (int, float)) and c_fail >= ai.CLIENT_FAIL_WARN)
            or (isinstance(retrans, (int, float)) and retrans >= ai.WAN_RETRANS_WARN)
        )
        rtt = nh.get("real_rtt_ms")
        rtt_val = float(rtt) if isinstance(rtt, (int, float)) else 5000.0 + idx
        return (2 if degraded else (0 if nid == pref else 1), rtt_val, idx)

    enabled_ids = [nid for nid in NODE_IDS if bool(nodes_cfg.get(nid, True))]
    ordered_ids = [nid for _, nid in sorted(enumerate(enabled_ids), key=_rank_key)]
    fallback_order = [_proxy_display_name(state, nid) for nid in ordered_ids]

    has_chain = any(
        isinstance(e, dict) and e.get("enabled", True) and e.get("local_port")
        for e in ((state.get("chain") or {}).get("entries") or [])
    )
    # 搭建链式代理时, AI 零断流热切只作用在「🚪 入口服务器」纯入口协议池上,
    # 绝不覆盖用户主动选定的「🚀 节点选择」链式落地出口; 无链式时保持直切「🚀 节点选择」。
    target_group = share_links.G_ENTRY if has_chain else share_links.G_SELECT

    targets: dict[str, str] = {}
    active = ai_on and epoch > 0
    if active:
        if pref and pref in enabled_ids:
            targets[target_group] = _proxy_display_name(state, pref)
        elif mode == "rollback" and not pref:
            targets[target_group] = share_links.G_AUTO
        else:
            active = False

    return {
        "epoch": epoch,
        "enabled": active,
        "mode": mode,
        "node_id": pref,
        "targets": targets,
        "fallback_order": fallback_order,
        "reason": reason,
        "updated_ts": updated_ts,
        "zero_drop": True,
    }


def _execute_switch_node(
    *,
    target_node_id: str,
    source_node_id: str,
    actor: str,
    is_auto: bool,
    reason: str = "",
) -> tuple[dict[str, Any], dict[str, Any], str]:
    """执行白名单动作 switch_node: 置顶首选节点 + 递增 ai_hint epoch (零断流热切) + 审计。."""
    if target_node_id not in NODE_BY_ID:
        msg = f"目标节点不存在: {target_node_id}"
        raise ValueError(msg)
    now_ts = int(time.time())
    src_metrics = ai.latest_real_node_metrics(source_node_id, now=now_ts) if source_node_id else {}
    dst_metrics = ai.latest_real_node_metrics(target_node_id, now=now_ts)
    snapshot: dict[str, Any] = {
        "zero_drop": True,
        "reason": reason[:160] if reason else "",
        "before_rtt_ms": src_metrics.get("real_rtt_ms"),
        "before_retrans": src_metrics.get("tcp_retrans_rate"),
        "before_fail_rate": src_metrics.get("client_fail_rate"),
        "before_p95_ms": src_metrics.get("client_delay_ms"),
        "after_rtt_ms": dst_metrics.get("real_rtt_ms"),
        "after_retrans": dst_metrics.get("tcp_retrans_rate"),
        "model_version": "rule-v2",
        "feature_schema_version": ai_observe.FEATURE_SCHEMA_VERSION,
    }
    target_name = NODE_BY_ID[target_node_id]["name"]
    audit_action = "ai_auto_action" if is_auto else "ai_switch_node"
    mode_tag = "auto" if is_auto else "manual"

    def _mutate(st: dict[str, Any]) -> None:
        if not bool((st.get("nodes") or {}).get(target_node_id, True)):
            msg = f"目标节点「{target_name}」已停用, 无法切换"
            raise ValueError(msg)
        ai_cfg = st.setdefault("ai", {})
        prev_pref = str(ai_cfg.get("preferred_node") or "")
        prev_epoch = int(ai_cfg.get("hint_epoch") or 0)
        snapshot["preferred_node"] = prev_pref
        snapshot["subscription_rev"] = int(ai_cfg.get("subscription_rev") or 0)
        snapshot["hint_epoch"] = prev_epoch
        ai_cfg["preferred_node"] = target_node_id
        # Phase A 零断流热切: 递增 hint_epoch 下发 ai_hint 供端侧 Clash API PUT /proxies
        # 切换新连接; 不递增 subscription_rev, 避免迫使端侧拉配置/重启内核掐断存量长连接。
        ai_cfg["hint_epoch"] = prev_epoch + 1
        ai_cfg["hint_mode"] = mode_tag
        src_name = NODE_BY_ID[source_node_id]["name"] if source_node_id in NODE_BY_ID else (prev_pref or "默认")
        hint_reason = reason.strip() or f"新连接切换至「{target_name}」(存量长连接不中断)"
        ai_cfg["hint_reason"] = hint_reason[:160]
        ai_cfg["hint_updated_ts"] = now_ts
        config.audit(
            st,
            audit_action,
            f"主力节点 {src_name} → {target_name} (零断流热切)",
            actor=actor,
            detail_code="ai_switch_node",
            detail_params={"from_node": src_name, "to_node": target_name},
        )

    state = config.mutate_state(_mutate)
    detail = f"已零断流切换新连接至「{target_name}」(不重启内核, 存量长连接不中断)"
    return state, snapshot, detail


def _execute_restart_kernel(
    *,
    target_node_id: str,
    actor: str,
    is_auto: bool,
) -> tuple[dict[str, Any], dict[str, Any], str, bool]:
    """执行白名单动作 restart_kernel: 仅重启 xray 或 hysteria2 代理内核。."""
    meta = NODE_BY_ID.get(target_node_id)
    svc = str(meta["service"]) if meta else "xray"
    if svc not in ("xray", "hysteria2"):
        msg = f"不在白名单内的内核服务: {svc}"
        raise ValueError(msg)
    ok, out = services.restart_service(svc)
    audit_action = "ai_auto_action" if is_auto else "ai_restart_kernel"

    def _mutate(st: dict[str, Any]) -> None:
        config.audit(
            st,
            audit_action,
            f"重启内核 {svc}: {out[:120]}",
            actor=actor,
            detail_code="ai_restart_kernel",
            detail_params={"service": svc, "result": "ok" if ok else "failed"},
        )

    state = config.mutate_state(_mutate)
    snapshot = {"service": svc, "target_node_id": target_node_id}
    detail = f"已重启代理内核 {svc} ({out[:80]})" if ok else f"重启代理内核 {svc} 失败: {out[:100]}"
    return state, snapshot, detail, ok


def _execute_refresh_subscription(
    *,
    actor: str,
    is_auto: bool,
) -> tuple[dict[str, Any], dict[str, Any], str]:
    """执行白名单动作 refresh_subscription: 递增订阅代际 (绝不轮换令牌或凭据)。."""
    snapshot: dict[str, Any] = {}
    audit_action = "ai_auto_action" if is_auto else "ai_refresh_sub"

    def _mutate(st: dict[str, Any]) -> None:
        ai_cfg = st.setdefault("ai", {})
        prev_rev = int(ai_cfg.get("subscription_rev") or 0)
        snapshot["subscription_rev"] = prev_rev
        ai_cfg["subscription_rev"] = prev_rev + 1
        config.audit(
            st,
            audit_action,
            f"刷新订阅代际 v{prev_rev + 1}",
            actor=actor,
            detail_code="ai_refresh_sub",
            detail_params={"rev": str(prev_rev + 1)},
        )

    state = config.mutate_state(_mutate)
    rev = int((state.get("ai") or {}).get("subscription_rev") or 0)
    return state, snapshot, f"已刷新订阅代际 (rev {rev}), 客户端与路由器将同步最新节点顺序"


def execute_action(  # noqa: PLR0913
    action: str,
    *,
    target_node_id: str = "",
    source_node_id: str = "",
    actor: str = "admin",
    kind: str = "execute",
    source: str = "user",
    prob: float | None = None,
    confidence: float | None = None,
    reason: str = "",
) -> dict[str, Any]:
    """执行白名单动作 + 探测验证 + 结果回填 ai_decision。."""
    if action not in WHITELIST_SET:
        msg = f"拒绝执行非白名单动作: {action!r} (仅允许 {', '.join(WHITELIST_ACTIONS)})"
        raise ValueError(msg)

    is_auto = kind == "auto_execute"
    status = "auto_executed" if is_auto else "executed"
    outcome_label: int | None = None
    outcome_detail = ""
    snapshot: dict[str, Any] = {}

    if action == "switch_node":
        state, snapshot, detail = _execute_switch_node(
            target_node_id=target_node_id,
            source_node_id=source_node_id,
            actor=actor,
            is_auto=is_auto,
            reason=reason,
        )
        outcome_label, outcome_detail = _verify_node_outcome(state, target_node_id)
    elif action == "restart_kernel":
        probe_target = target_node_id if target_node_id in NODE_BY_ID else "vless-reality"
        state, snapshot, detail, ok = _execute_restart_kernel(
            target_node_id=probe_target,
            actor=actor,
            is_auto=is_auto,
        )
        if not ok:
            status = "failed"
            outcome_label = 0
            outcome_detail = detail
        else:
            outcome_label, outcome_detail = _verify_node_outcome(state, probe_target)
    else:
        _, snapshot, detail = _execute_refresh_subscription(actor=actor, is_auto=is_auto)
        outcome_label = 1
        outcome_detail = "订阅代际已递增"

    decision_id = record_decision(
        kind=kind,
        action=action,
        source=source,
        actor=actor,
        node_id=source_node_id or None,
        target_node_id=target_node_id or None,
        prob=prob,
        confidence=confidence,
        status=status,
        detail=detail,
        snapshot=snapshot,
        outcome_label=outcome_label,
        outcome_detail=outcome_detail,
    )
    if action == "switch_node" and not is_auto and status == "executed":
        with contextlib.suppress(Exception):
            record_preference(
                action="adopt",
                source_node_id=source_node_id,
                target_node_id=target_node_id,
            )
    return {
        "ok": status != "failed",
        "decision_id": decision_id,
        "action": action,
        "status": status,
        "detail": detail,
        "outcome_label": outcome_label,
        "outcome_detail": outcome_detail,
    }


def rollback_decision(decision_id: int, *, actor: str = "admin") -> dict[str, Any]:
    """将指定的可逆 AI 决策一键回滚到执行前快照, 并写审计与回滚记录。."""
    conn = ai._connect()  # noqa: SLF001
    try:
        row = conn.execute(
            "SELECT id, action, status, node_id, target_node_id, snapshot_json"
            " FROM ai_decision WHERE id = ?",
            (int(decision_id),),
        ).fetchone()
    finally:
        conn.close()
    if not row:
        msg = f"决策记录不存在: #{decision_id}"
        raise ValueError(msg)
    did, action, status, node_id, target_node_id, snap_json = row
    if status == "rolled_back":
        msg = f"决策 #{did} 已回滚过"
        raise ValueError(msg)
    if status not in ("executed", "auto_executed") or not snap_json:
        msg = f"决策 #{did} 不支持回滚 (status={status})"
        raise ValueError(msg)
    if action not in ("switch_node", "refresh_subscription"):
        msg = f"动作 {action} 为无状态服务重启, 不支持状态回滚"
        raise ValueError(msg)

    snap = json.loads(snap_json)
    restored_pref = str(snap.get("preferred_node") or "")

    def _mutate(st: dict[str, Any]) -> None:
        ai_cfg = st.setdefault("ai", {})
        if "preferred_node" in snap:
            ai_cfg["preferred_node"] = restored_pref
        if action == "refresh_subscription":
            ai_cfg["subscription_rev"] = int(ai_cfg.get("subscription_rev") or 0) + 1
        else:
            # 零断流回滚: 递增 hint_epoch 通知端侧 Clash API 切回原目标, 不重启内核
            ai_cfg["hint_epoch"] = int(ai_cfg.get("hint_epoch") or 0) + 1
            ai_cfg["hint_mode"] = "rollback"
            restored_label = NODE_BY_ID[restored_pref]["name"] if restored_pref in NODE_BY_ID else "自动优选"
            ai_cfg["hint_reason"] = f"已回滚决策 #{did}, 恢复至「{restored_label}」(存量长连接不中断)"
            ai_cfg["hint_updated_ts"] = int(time.time())
        config.audit(
            st,
            "ai_rollback",
            f"回滚决策 #{did} ({action}) → 首选={restored_pref or '默认'}",
            actor=actor,
            detail_code="ai_rollback",
            detail_params={"decision_id": str(did), "action": str(action)},
        )

    config.mutate_state(_mutate)

    conn = ai._connect()  # noqa: SLF001
    try:
        conn.execute(
            "UPDATE ai_decision SET status = 'rolled_back', outcome_label = 0,"
            " outcome_detail = ? WHERE id = ?",
            (f"已由 {actor} 回滚", int(did)),
        )
        conn.commit()
    finally:
        conn.close()

    rb_id = record_decision(
        kind="rollback",
        action=str(action),
        source="user",
        actor=actor,
        node_id=target_node_id,
        target_node_id=restored_pref or node_id,
        status="executed",
        detail=f"已回滚决策 #{did}, 首选节点恢复为「{restored_pref or '默认顺序'}」",
        outcome_label=1,
        outcome_detail="回滚完成",
    )
    return {
        "ok": True,
        "rolled_back_id": int(did),
        "rollback_decision_id": rb_id,
        "preferred_node": restored_pref,
    }


def _validate_auto_policy(
    *,
    auto_enabled: bool | None,
    auto_actions: list[str] | None,
    auto_min_confidence: float | None,
    auto_cooldown_s: int | None,
) -> tuple[list[str] | None, float | None, int | None]:
    """校验白名单自动动作策略输入 (模型门未通过前严禁开启)。."""
    if auto_enabled is True and not ai.shadow_report().get("model_gate_passed"):
        msg = "模型门尚未通过, 白名单自动动作保持关闭 (请先继续影子评估与事件积累)"
        raise ValueError(msg)
    cleaned_actions: list[str] | None = None
    if auto_actions is not None:
        invalid = [a for a in auto_actions if a not in WHITELIST_SET]
        if invalid:
            msg = f"包含非白名单动作: {', '.join(invalid)}"
            raise ValueError(msg)
        cleaned_actions = list(dict.fromkeys(auto_actions))
    conf_val = (
        round(max(MIN_CONFIDENCE_FLOOR, min(MAX_CONFIDENCE_CEIL, float(auto_min_confidence))), 2)
        if auto_min_confidence is not None
        else None
    )
    cool_val = max(MIN_COOLDOWN_S, int(auto_cooldown_s)) if auto_cooldown_s is not None else None
    return cleaned_actions, conf_val, cool_val


def update_auto_policy(
    *,
    auto_enabled: bool | None = None,
    auto_actions: list[str] | None = None,
    auto_min_confidence: float | None = None,
    auto_cooldown_s: int | None = None,
    actor: str = "admin",
) -> dict[str, Any]:
    """更新白名单自动动作策略 (AUC 未赢过规则基线前严禁开启 auto_enabled)。."""
    cleaned_actions, conf_val, cool_val = _validate_auto_policy(
        auto_enabled=auto_enabled,
        auto_actions=auto_actions,
        auto_min_confidence=auto_min_confidence,
        auto_cooldown_s=auto_cooldown_s,
    )

    def _mutate(st: dict[str, Any]) -> None:
        ai_cfg = st.setdefault("ai", {})
        if auto_enabled is not None:
            ai_cfg["auto_enabled"] = bool(auto_enabled)
        if cleaned_actions is not None:
            ai_cfg["auto_actions"] = cleaned_actions
        if conf_val is not None:
            ai_cfg["auto_min_confidence"] = conf_val
        if cool_val is not None:
            ai_cfg["auto_cooldown_s"] = cool_val
        config.audit(
            st,
            "ai_policy",
            (
                f"auto={'on' if ai_cfg.get('auto_enabled') else 'off'}"
                f" · 门槛={ai_cfg.get('auto_min_confidence', 0.88)}"
                f" · 冷却={ai_cfg.get('auto_cooldown_s', AUTO_CANARY_COOLDOWN_S)}s"
            ),
            actor=actor,
            detail_code="ai_policy",
            detail_params={
                "state": "on" if ai_cfg.get("auto_enabled") else "off",
                "conf": str(ai_cfg.get("auto_min_confidence", 0.88)),
                "cooldown": str(ai_cfg.get("auto_cooldown_s", AUTO_CANARY_COOLDOWN_S)),
            },
        )

    state = config.mutate_state(_mutate)
    ai_cfg = state.get("ai") or {}
    return {
        "ok": True,
        "auto_enabled": bool(ai_cfg.get("auto_enabled", False)),
        "auto_actions": list(ai_cfg.get("auto_actions") or []),
        "auto_min_confidence": float(ai_cfg.get("auto_min_confidence") or 0.88),
        "auto_cooldown_s": max(AUTO_CANARY_COOLDOWN_S, int(ai_cfg.get("auto_cooldown_s") or AUTO_CANARY_COOLDOWN_S)),
        "whitelist": list(WHITELIST_ACTIONS),
    }


def _in_auto_cooldown(now: int, cooldown_s: int) -> bool:
    """冷却期内不重复自动动作 (防止抖动来回切换)。."""
    conn = ai._connect()  # noqa: SLF001
    try:
        row = conn.execute(
            "SELECT MAX(ts) FROM ai_decision WHERE kind = 'auto_execute'",
        ).fetchone()
    finally:
        conn.close()
    last_ts = int(row[0]) if row and row[0] is not None else 0
    return bool(last_ts and now - last_ts < cooldown_s)


def _node_obs(node_id: str, *, now: int, enabled: bool = True) -> dict[str, Any]:
    conn = ai._connect()  # noqa: SLF001
    try:
        return ai_observe.classify_observation(
            conn, node_id=node_id, now=now, enabled=enabled,
        )
    finally:
        conn.close()


def auto_canary_ready(source_id: str, target_id: str, *, now: int) -> dict[str, Any]:  # noqa: PLR0911
    """P4 自动 canary 硬条件: 新鲜度、样本量、双轮稳定与迟滞。模型门未过时不会走到这里。."""
    src = _node_obs(source_id, now=now)
    dst = _node_obs(target_id, now=now)
    src_age = None if not src.get("updated_ts") else now - int(src["updated_ts"])
    dst_age = None if not dst.get("updated_ts") else now - int(dst["updated_ts"])
    if not src.get("client_fresh") or src_age is None or src_age > AUTO_ACTION_FRESH_S:
        return {"ok": False, "reason": "源节点端侧数据不新鲜"}
    if not dst.get("client_fresh") or dst_age is None or dst_age > AUTO_ACTION_FRESH_S:
        return {"ok": False, "reason": "候选节点端侧数据不新鲜"}
    if int(src.get("client_attempts_5m") or 0) < AUTO_MIN_ATTEMPTS_5M:
        return {"ok": False, "reason": "源节点近 5 分钟有效连接尝试不足"}
    if int(dst.get("client_attempts_5m") or 0) < AUTO_MIN_ATTEMPTS_5M:
        return {"ok": False, "reason": "候选节点近 5 分钟有效连接尝试不足"}
    src_p95 = src.get("client_p95_5m")
    dst_p95 = dst.get("client_p95_5m")
    if not isinstance(src_p95, (int, float)) or not isinstance(dst_p95, (int, float)):
        return {"ok": False, "reason": "缺少可比较的端侧 P95"}
    improve_ms = float(src_p95) - float(dst_p95)
    improve_ratio = improve_ms / max(float(src_p95), 1.0)
    if improve_ratio < AUTO_P95_IMPROVE_RATIO or improve_ms < AUTO_P95_IMPROVE_MS:
        return {"ok": False, "reason": "预测收益未超过迟滞线"}
    conn = ai._connect()  # noqa: SLF001
    try:
        rows = conn.execute(
            "SELECT ts, obs_state FROM ai_prediction_v2 WHERE node_id = ?"
            " ORDER BY ts DESC LIMIT 2",
            (source_id,),
        ).fetchall()
    finally:
        conn.close()
    if len(rows) < AUTO_STABLE_CYCLES or any(r[1] not in ("degraded", "failed") for r in rows):
        return {"ok": False, "reason": "连续两个评估周期尚未同时达到切换条件"}
    return {"ok": True, "reason": "canary_ready"}


def maybe_auto_rollback(state: dict[str, Any], *, now: int) -> dict[str, Any] | None:  # noqa: ARG001
    """切换后两个观察窗: 目标节点明显恶化且原节点仍健康时回滚; 证据不足则停手。."""
    conn = ai._connect()  # noqa: SLF001
    try:
        row = conn.execute(
            "SELECT id, ts, node_id, target_node_id, snapshot_json FROM ai_decision"
            " WHERE kind = 'auto_execute' AND action = 'switch_node'"
            " AND status = 'auto_executed' ORDER BY id DESC LIMIT 1",
        ).fetchone()
    finally:
        conn.close()
    if not row:
        return None
    did, ts, source_id, target_id, snap_json = row
    if now - int(ts) < ROLLBACK_OBSERVE_MIN_S:
        return None
    if now - int(ts) > ROLLBACK_OBSERVE_MAX_S:
        return None
    target = _node_obs(str(target_id or ""), now=now)
    source = _node_obs(str(source_id or ""), now=now)
    snap: dict[str, Any] = {}
    if snap_json:
        with contextlib.suppress(json.JSONDecodeError, TypeError):
            parsed = json.loads(snap_json)
            if isinstance(parsed, dict):
                snap = parsed
    before_fail = snap.get("before_fail_rate")
    before_p95 = snap.get("before_p95_ms")
    after_fail = target.get("client_fail_rate_5m")
    after_p95 = target.get("client_p95_5m")
    worsened = False
    if (
        isinstance(before_fail, (int, float))
        and isinstance(after_fail, (int, float))
        and float(after_fail) - float(before_fail) >= ROLLBACK_FAIL_RATE_DELTA
    ):
        worsened = True
    if (
        isinstance(before_p95, (int, float))
        and isinstance(after_p95, (int, float))
        and float(before_p95) > 0
        and (float(after_p95) - float(before_p95)) / float(before_p95) >= ROLLBACK_P95_WORSEN_RATIO
    ):
        worsened = True
    if not worsened:
        return None
    if source.get("obs_state") != "healthy" or not source.get("client_fresh"):
        record_decision(
            kind="auto_execute",
            action="switch_node",
            source="rule-v2",
            actor="ai-auto",
            node_id=str(target_id or ""),
            status="blocked",
            detail="切换后质量恶化, 但原节点缺少新鲜健康证据, 停止自动动作",
            ts=now,
        )
        return {"blocked": True, "reason": "insufficient_rollback_evidence"}
    return rollback_decision(int(did), actor="ai-auto")


def maybe_auto_act(state: dict[str, Any], *, now: int | None = None) -> dict[str, Any] | None:  # noqa: PLR0911
    """分钟循环自动动作评估器: 模型门 + 白名单 + 新鲜度 + 迟滞 + 冷却。默认关闭。."""
    ai_cfg = state.get("ai") or {}
    if not bool(ai_cfg.get("auto_enabled", False)):
        return None
    ts = now if now is not None else int(time.time())
    cooldown_s = max(AUTO_CANARY_COOLDOWN_S, int(ai_cfg.get("auto_cooldown_s") or AUTO_CANARY_COOLDOWN_S))
    if _in_auto_cooldown(ts, cooldown_s):
        return None

    rollback = maybe_auto_rollback(state, now=ts)
    if rollback is not None:
        return rollback

    rep = ai.shadow_report()
    if not rep.get("model_gate_passed"):
        record_decision(
            kind="auto_execute",
            action="switch_node",
            source="healthnet",
            actor="ai-auto",
            node_id=rep.get("prob_node"),
            prob=rep.get("prob"),
            status="blocked",
            detail="模型门未通过, 自动动作被门禁拦截",
            ts=ts,
        )
        return {"blocked": True, "reason": "model_gate"}

    allowed = set(ai_cfg.get("auto_actions") or []) & WHITELIST_SET
    source_id = str(rep.get("prob_node") or ai_cfg.get("preferred_node") or "")
    diag = ai.diagnosis_report(node=source_id or None)
    cards = diag.get("cards") or []
    card = next((c for c in cards if c.get("node_id") == source_id), cards[0] if cards else None)
    rec = (card or {}).get("recommendation") or {}
    target_id = str(rec.get("target_node_id") or "")
    if "switch_node" not in allowed or rec.get("action") != "switch_node" or not target_id:
        return None
    if str(ai_cfg.get("preferred_node") or "") == target_id:
        return None
    gate = auto_canary_ready(source_id, target_id, now=ts)
    if not gate.get("ok"):
        record_decision(
            kind="auto_execute",
            action="switch_node",
            source="rule-v2",
            actor="ai-auto",
            node_id=source_id,
            target_node_id=target_id,
            status="blocked",
            detail=str(gate.get("reason") or "自动 canary 门槛未满足"),
            ts=ts,
        )
        return {"blocked": True, "reason": gate.get("reason")}
    return execute_action(
        "switch_node",
        target_node_id=target_id,
        source_node_id=source_id,
        actor="ai-auto",
        kind="auto_execute",
        source="rule-v2",
        reason=str(rec.get("text") or ""),
    )


def _rank_nodes_for_routenet(
    state: dict[str, Any],
    node_health: dict[str, dict[str, Any]],
) -> list[tuple[str, float, str]]:
    """基于真实遥测对启用节点排序 -> [(node_id, score, reason)] (高分优先)。."""
    nodes_cfg = state.get("nodes") or {}
    ranked: list[tuple[str, float, str]] = []
    for idx, nid in enumerate(NODE_IDS):
        if not bool(nodes_cfg.get(nid, True)):
            continue
        nh = node_health.get(nid) or {}
        pok = nh.get("probe_ok")
        lat = nh.get("lat_ms")
        hs = nh.get("hs_ok_rate_1h")
        if pok is False:
            ranked.append((nid, 0.05, "最近探测失败, 建议避让"))
            continue
        score = 0.55 - idx * 0.02
        parts: list[str] = []
        if pok is True:
            score += 0.25
        if isinstance(hs, (int, float)):
            score += 0.15 * float(hs)
            parts.append(f"1h 握手 {round(float(hs) * 100)}%")
        if isinstance(lat, (int, float)) and lat > 0:
            score += max(0.0, 0.15 * (1.0 - min(float(lat), 500.0) / 500.0))
            parts.append(f"延迟 {round(float(lat))}ms")
        reason = " · ".join(parts) if parts else "规则默认顺位 (待遥测补齐)"
        ranked.append((nid, round(min(0.99, score), 3), reason))
    ranked.sort(key=lambda item: item[1], reverse=True)
    return ranked


def routenet_shadow(state: dict[str, Any], *, target: str = "") -> dict[str, Any]:
    """RouteNet 骨架: 只读影子分流建议接口 (永不自动改动分流规则)。."""
    rep = ai.shadow_report()
    node_health = rep.get("node_health") or {}
    ranked = _rank_nodes_for_routenet(state, node_health)
    primary = ranked[0] if ranked else None
    nodes_cfg = state.get("nodes") or {}

    # 流媒体/弱网优先看 Hysteria 2 是否健康, 否则回退最优 TCP 节点
    hy_ok = bool(nodes_cfg.get("hysteria2", True)) and (node_health.get("hysteria2") or {}).get("probe_ok") is not False
    stream_node = ("hysteria2", 0.78, "QUIC 弱网与大流媒体吞吐优先") if hy_ok else primary

    # 落地组看是否存在已启用的链式落地端, 优先取默认出口以与面板订阅保持一致
    chain_entries = [
        e for e in ((state.get("chain") or {}).get("entries") or [])
        if isinstance(e, dict) and e.get("enabled", True)
    ]
    preferred_chain = next((e for e in chain_entries if e.get("default_out")), None) or (
        chain_entries[0] if chain_entries else None
    )
    landing_hint = (
        {
            "group": "landing",
            "group_label": "落地出口",
            "recommended_node": f"chain-{preferred_chain.get('id', '')}",
            "node_name": str(preferred_chain.get("label") or preferred_chain.get("host") or "链式落地"),
            "rule_score": 0.80,
            "confidence": None,
            "score_kind": "rule_rank",
            "reason": "已启用链式落地, 适合高风控与固定出口业务",
        }
        if preferred_chain is not None
        else {
            "group": "landing",
            "group_label": "落地出口",
            "recommended_node": primary[0] if primary else "",
            "node_name": NODE_BY_ID[primary[0]]["name"] if primary and primary[0] in NODE_BY_ID else "本机直出",
            "rule_score": primary[1] if primary else 0.0,
            "confidence": None,
            "score_kind": "rule_rank",
            "reason": "未配置链式落地, 回退当前最稳主力节点",
        }
    )

    group_hints: list[dict[str, Any]] = []
    for gid, glabel, pick in (
        ("proxy", "主代理", primary),
        ("ai", "AI 专线", primary),
        ("streaming", "国际流媒体", stream_node),
    ):
        nid = pick[0] if pick else ""
        group_hints.append({
            "group": gid,
            "group_label": glabel,
            "recommended_node": nid,
            "node_name": NODE_BY_ID[nid]["name"] if nid in NODE_BY_ID else "无可用节点",
            "rule_score": pick[1] if pick else 0.0,
            "confidence": None,
            "score_kind": "rule_rank",
            "reason": pick[2] if pick else "无启用节点",
        })
    group_hints.append(landing_hint)

    target_preview: dict[str, Any] | None = None
    clean_target = target.strip()
    if clean_target:
        with contextlib.suppress(Exception):
            sim = share_links.simulate_match(clean_target, state)
            target_preview = {
                "target": clean_target,
                "matched_group": sim.get("group") or sim.get("action") or "",
                "matched_rule": sim.get("rule") or "",
                "recommended_node": primary[0] if primary else "",
                "node_name": NODE_BY_ID[primary[0]]["name"] if primary and primary[0] in NODE_BY_ID else "",
            }

    return {
        "ok": True,
        "mode": "shadow",
        "model_version": ROUTENET_VERSION,
        "current_template": str((state.get("routing") or {}).get("template") or "smart"),
        "preferred_node": str((state.get("ai") or {}).get("preferred_node") or ""),
        "recommended_primary": (
            {
                "node_id": primary[0],
                "name": NODE_BY_ID[primary[0]]["name"],
                "rule_score": primary[1],
                "confidence": None,
                "score_kind": "rule_rank",
                "reason": primary[2],
            }
            if primary and primary[0] in NODE_BY_ID
            else None
        ),
        "group_hints": group_hints,
        "target_preview": target_preview,
        "disclaimer": "RouteNet 规则骨架: 分数是规则排序分, 不是 AI 置信度; 仅提供分流参考, 绝不自动改动分流规则。",
        "learning_enabled": False,
        "preference_signals": preference_summary(),
    }


def record_preference(  # noqa: PLR0913
    *,
    action: str,
    source_node_id: str = "",
    target_node_id: str = "",
    incident_id: str = "",
    obs_state: str = "",
    ts: int | None = None,
) -> dict[str, Any]:
    """记录用户采纳或拒绝诊断建议。只存节点级信号, 不含域名。学习开关保持关闭。."""
    if action not in ("adopt", "reject"):
        msg = "偏好信号只接受 adopt 或 reject"
        raise ValueError(msg)
    now = ts if ts is not None else int(time.time())
    conn = ai._connect()  # noqa: SLF001
    try:
        conn.execute(
            "INSERT INTO ai_preference (ts, action, source_node_id, target_node_id, incident_id, obs_state)"
            " VALUES (?,?,?,?,?,?)",
            (
                now,
                action,
                source_node_id or None,
                target_node_id or None,
                incident_id or None,
                obs_state or None,
            ),
        )
        conn.commit()
    finally:
        conn.close()
    return {"ok": True, "action": action, "learning_enabled": False}


def preference_summary() -> dict[str, Any]:
    """偏好账本汇总: 只读, 不改变 RouteNet 规则排序。."""
    try:
        conn = ai._connect()  # noqa: SLF001
        try:
            rows = conn.execute(
                "SELECT action, COUNT(*) FROM ai_preference GROUP BY action",
            ).fetchall()
        finally:
            conn.close()
    except Exception:  # noqa: BLE001
        return {"adopt": 0, "reject": 0, "learning_enabled": False}
    counts = {str(action): int(n) for action, n in rows}
    return {
        "adopt": int(counts.get("adopt") or 0),
        "reject": int(counts.get("reject") or 0),
        "learning_enabled": False,
    }
