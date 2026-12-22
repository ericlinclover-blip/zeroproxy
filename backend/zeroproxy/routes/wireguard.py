"""WireGuard 路由: 服务端设置 / peer / 一次性链接。."""  # noqa: CPY001.
from typing import Any

from .common import *  # noqa: F403
from .panel import _dashboard_body, _landing_body, _qr_response  # noqa: F401

# ---------------------------------------------------------------- 原生 WireGuard
#
# 与订阅是两条路径: 官方 WireGuard 客户端要的是标准 .conf / 二维码, 不是
# vless:// 链接。每台设备一条 peer (独立私钥 + PSK), 面板只保存公钥到展示层,
# 私钥只在下载配置 / 二维码 / 一次性链接时出现。


class WireGuardSettingsIn(BaseModel):  # noqa: D101
    enabled: bool | None = None
    mode: str | None = None
    port: int | None = None
    subnet: str | None = None
    mtu: int | None = None
    dns: str | None = None
    keepalive: int | None = None
    endpoint: str | None = None
    ipv6: bool | None = None
    ipv6_subnet: str | None = None
    awg_enabled: bool | None = None
    awg_jc: int | None = None
    awg_jmin: int | None = None
    awg_jmax: int | None = None
    awg_s1: int | None = None
    awg_s2: int | None = None
    awg_h1: int | None = None
    awg_h2: int | None = None
    awg_h3: int | None = None
    awg_h4: int | None = None
    awg_regenerate: bool | None = None

class WireGuardPeerIn(BaseModel):  # noqa: D101
    name: str = ""
    allowed_ips: str = ""
    expires_days: int = 0
    compat: bool = False

class WireGuardPeerPatch(BaseModel):  # noqa: D101
    name: str | None = None
    enabled: bool | None = None
    allowed_ips: str | None = None
    expires_days: int | None = None
    compat: bool | None = None

def _wg_text_response(text: str, filename: str, inline: bool = False) -> Response:  # noqa: FBT001, FBT002
    disposition = "inline" if inline else "attachment"
    return Response(
        text,
        media_type="text/plain; charset=utf-8",
        headers={
            "cache-control": "no-store",
            "content-disposition": f'{disposition}; filename="{filename}"',
        },
    )

def _wg_reply(state: dict, request: Request, steps: list[dict]) -> dict:  # noqa: ARG001
    """只保存步骤；WireGuard 事务已提交，回执不再写回旧配置。."""
    identity = getattr(request.state, "network_change_id", "")
    if identity:
        change_guard.finish(identity, steps)
    with config.locked():
        fresh = load_state()
        fresh["steps"] = steps
        save_state(fresh)
    body = _dashboard_body(fresh, request)
    body["steps"] = steps
    return body

def _wg_sync_and_persist(  # noqa: PLR0913, PLR0917
    state: dict,
    request: Request,
    before: dict,
    step_name: str,
    step_detail: str,
    action: str,
    audit_detail: str,
) -> tuple[dict, list[dict], bool]:
    """把 wireguard.sync() 移出 config 锁执行, 失败回滚 + 写审计 (P2-2)。.

    锁内只做 state 的读改写与落盘 (期望状态); `sync()` 内部会 apt install /
    systemctl 启停 / 循环等 wg0 就绪 (最长 90-180 秒), 持着全局锁跑会让登录、
    订阅、心跳、仪表盘全部排队。这里先在锁内把期望状态存好, 释放锁后同步,
    再用一次短锁把结果 (内核补齐的 server keys / active_mode) 或回滚写回去。.
    .
    """
    snapshot = copy.deepcopy(state)
    started = time.time()
    try:
        ok, sync_detail = wireguard.sync(snapshot, timeout=180)
    except Exception as exc:  # noqa: BLE001 — 异常同样走回滚路径
        ok, sync_detail = False, f"异常: {type(exc).__name__}: {exc}"
    restored = False
    rollback_detail = ""
    if not ok:
        rollback_state = copy.deepcopy(state)
        rollback_state["wireguard"] = copy.deepcopy(before)
        try:
            restored, rollback_detail = wireguard.sync(rollback_state, timeout=180)
        except Exception as exc:  # noqa: BLE001
            rollback_detail = f"{type(exc).__name__}: {exc}"
        if restored:
            before = rollback_state["wireguard"]
    steps = [
        {
            "name": step_name,
            "ok": bool(ok),
            "detail": f"{step_detail} · {sync_detail}" if step_detail else sync_detail,
            "ms": int((time.time() - started) * 1000),
        },
    ]
    if not ok:
        steps[0]["runtime_rolled_back"] = restored
        steps[0]["detail"] = str(steps[0].get("detail") or "") + (" · 运行配置已恢复" if restored else
                               f" · 运行配置恢复失败，请执行修复: {rollback_detail[:180]}")  # noqa: RUF001
    with config.locked():
        fresh = load_state()
        if ok:
            # sync() 可能补齐 server 私钥 / active_mode, 以它算出来的那份为准
            fresh["wireguard"] = copy.deepcopy(snapshot.get("wireguard") or {})
        else:
            # 回滚期望状态: 不能让面板显示"改好了"而设备面没变
            fresh["wireguard"] = copy.deepcopy(before)
            steps[0]["rolled_back"] = True
        config.audit(
            fresh,
            action,
            audit_detail[:200] + ("" if ok else " · 失败已回滚"),
            actor=_client_ip(request),
        )
        fresh["steps"] = steps
        save_state(fresh)
    return fresh, steps, ok

@router.get("/api/wireguard")
def wireguard_status(request: Request) -> Any:  # noqa: ANN401
    """wireguard_status。."""
    state = load_state()
    if not _require_auth(state, request):
        return _err("未登录", 401)
    return {"wireguard": wireguard.view(state)}

@router.post("/api/wireguard/settings")
@_wg_transaction
def wireguard_settings(payload: WireGuardSettingsIn, request: Request) -> Any:  # noqa: ANN401, C901, PLR0911, PLR0912, PLR0915
    """wireguard_settings。."""
    with config.locked():
        state = load_state()
        if not _require_auth(state, request):
            return _err("未登录", 401)
        # 变更前快照: sync() 在锁外失败时按这份回滚 (P2-2)
        before_wg = copy.deepcopy(state.get("wireguard") or {})
        wg = wireguard.bucket(state)
        updates: dict = {}

        if payload.mode is not None:
            try:
                updates["mode"] = wireguard.validate_mode(payload.mode)
            except ValueError as exc:
                return _err(str(exc))

        if payload.port is not None:
            try:
                port = wireguard.validate_port(payload.port)
            except (TypeError, ValueError) as exc:
                return _err(str(exc))
            hysteria_ports = {
                int(state["ports"].get("hysteria") or 0),
                *[int(p) for p in state.get("hysteria_ports") or []],
            }
            if port in hysteria_ports:
                return _err(f"UDP {port} 已被 Hysteria 2 占用, 请换一个端口")
            updates["port"] = port

        if payload.subnet is not None:
            try:
                subnet = str(wireguard.validate_subnet(payload.subnet))
            except ValueError as exc:
                return _err(str(exc))
            if subnet != str(wg.get("subnet") or "") and wireguard.peers(state):
                return _err("已有 WireGuard 客户端时不能改隧道网段 — 客户端地址会全部失效")
            updates["subnet"] = subnet

        if payload.mtu is not None:
            try:
                updates["mtu"] = wireguard.validate_mtu(payload.mtu)
            except (TypeError, ValueError) as exc:
                return _err(str(exc))

        if payload.keepalive is not None:
            try:
                updates["keepalive"] = wireguard.validate_keepalive(payload.keepalive)
            except (TypeError, ValueError) as exc:
                return _err(str(exc))

        if payload.dns is not None:
            try:
                updates["dns"] = wireguard.normalize_dns(payload.dns)
            except ValueError as exc:
                return _err(str(exc))

        if payload.endpoint is not None:
            value = payload.endpoint.strip().lower().rstrip(".").strip("[]")
            if value and not (_DOMAIN_RE.match(value) or _is_ip(value)):
                return _err("Endpoint 需为域名或 IP (留空表示使用面板域名)")
            updates["endpoint"] = value

        if payload.ipv6 is not None:
            updates["ipv6"] = bool(payload.ipv6)
        if payload.ipv6_subnet is not None:
            try:
                updates["ipv6_subnet"] = str(wireguard.validate_ipv6_subnet(payload.ipv6_subnet))
            except ValueError as exc:
                return _err(str(exc))
        if payload.enabled is not None:
            updates["enabled"] = bool(payload.enabled)

        if payload.awg_enabled is not None:
            updates["awg_enabled"] = bool(payload.awg_enabled)
            if updates["awg_enabled"]:
                wireguard.ensure_awg_params(state)

        if payload.awg_regenerate:
            gen = wireguard.generate_awg_params()
            updates.update(gen)

        for key, name, min_v, max_v in (
            ("awg_jc", "Jc (垃圾包数)", 0, 128),
            ("awg_jmin", "Jmin (垃圾包下限)", 0, 1200),
            ("awg_jmax", "Jmax (垃圾包上限)", 0, 1200),
            ("awg_s1", "S1 (握手发起填充)", 0, 1200),
            ("awg_s2", "S2 (握手响应填充)", 0, 1200),
            ("awg_h1", "H1 (握手发起 Header)", 1, 2_147_483_647),
            ("awg_h2", "H2 (握手响应 Header)", 1, 2_147_483_647),
            ("awg_h3", "H3 (Cookie Header)", 1, 2_147_483_647),
            ("awg_h4", "H4 (数据传输 Header)", 1, 2_147_483_647),
        ):
            val = getattr(payload, key, None)
            if val is not None:
                try:
                    updates[key] = wireguard.validate_awg_int(val, name, min_v, max_v)
                except ValueError as exc:
                    return _err(str(exc))
        if updates.get("awg_jmin", wg.get("awg_jmin", 40)) > updates.get("awg_jmax", wg.get("awg_jmax", 70)):
            return _err("Jmin 不能大于 Jmax")

        changed = [f"{key}={value}" for key, value in updates.items() if wg.get(key) != value]
        if not changed:
            return _err("没有需要修改的内容")
        wg.update(updates)
        # 开关 IPv6 时把"全流量"客户端的 AllowedIPs 一起对齐: 否则新配置虽然多分了一个
        # v6 地址, 客户端仍只把 v4 塞进隧道, 看起来"启用了 IPv6 却没生效"。
        if "ipv6" in updates:
            for peer in wireguard.peers(state):
                if updates["ipv6"] and peer.get("allowed_ips") == "0.0.0.0/0":
                    peer["allowed_ips"] = "0.0.0.0/0, ::/0"
                elif not updates["ipv6"] and peer.get("allowed_ips") == "0.0.0.0/0, ::/0":
                    peer["allowed_ips"] = "0.0.0.0/0"

        wireguard.validate_settings(state)
        # 锁内只落"期望状态"; sync() (apt/systemctl/等 wg0) 放到锁外执行 (P2-2)
        _arm_request_change(state, request)
        save_state(state)
    fresh, steps, ok = _wg_sync_and_persist(
        state,
        request,
        before_wg,
        "WireGuard 配置",
        "",
        "wireguard_settings",
        ", ".join(changed),
    )
    if ok and (fresh.get("wireguard") or {}).get("enabled"):
        steps.append(
            {
                "name": "放行 WireGuard 端口",
                "ok": True,
                "detail": services.open_firewall_port(
                    int((fresh.get("wireguard") or {}).get("port") or 0), "udp",
                ),
                "ms": 0,
            },
        )
    return _wg_reply(fresh, request, steps)

@router.post("/api/wireguard/peers")
@_wg_transaction
def wireguard_peer_add(payload: WireGuardPeerIn, request: Request) -> Any:  # noqa: ANN401
    """wireguard_peer_add。."""
    with config.locked():
        state = load_state()
        if not _require_auth(state, request):
            return _err("未登录", 401)
        before_wg = copy.deepcopy(state.get("wireguard") or {})
        wg = wireguard.bucket(state)
        if not wg.get("enabled"):
            return _err("请先启用 WireGuard", 409)
        if not 0 <= int(payload.expires_days or 0) <= 3650:  # noqa: PLR2004
            return _err("有效期需在 0-3650 天之间 (0 = 永久)")
        try:
            peer = wireguard.add_peer(
                state, payload.name, payload.allowed_ips, int(payload.expires_days or 0),
                compat=bool(payload.compat),
            )
        except ValueError as exc:
            return _err(str(exc))
        wireguard.validate_settings(state)
        _arm_request_change(state, request)
        save_state(state)
    fresh, steps, _ok = _wg_sync_and_persist(
        state,
        request,
        before_wg,
        "添加 WireGuard 客户端",
        f"{peer['name']} · {peer['address']}",
        "wireguard_peer_add",
        f"{peer['name']} ({peer['address']})",
    )
    body = _wg_reply(fresh, request, steps)
    committed = wireguard.find_peer(fresh, peer["id"])
    if _ok and committed is not None:
        body["peer_id"] = committed["id"]
        body["config"] = wireguard.client_config(fresh, committed)
    return body

@router.post("/api/wireguard/peers/{peer_id}")
@_wg_transaction
def wireguard_peer_update(peer_id: str, payload: WireGuardPeerPatch, request: Request) -> Any:  # noqa: ANN401, C901, PLR0911, PLR0912
    """wireguard_peer_update。."""
    with config.locked():
        state = load_state()
        if not _require_auth(state, request):
            return _err("未登录", 401)
        before_wg = copy.deepcopy(state.get("wireguard") or {})
        wg = wireguard.bucket(state)
        peer = wireguard.find_peer(state, peer_id)
        if peer is None:
            return _err("客户端不存在", 404)
        changed: list[str] = []
        if payload.name is not None:
            # 必须走 clean_name: 名字会进 wg0.conf 的注释行, 换行 = 注入一行配置
            # ([Interface] 段里的 PostUp 由 wg-quick 以 root 执行)
            name = wireguard.clean_name(payload.name, "设备")
            if name != peer.get("name"):
                peer["name"] = name
                changed.append(f"name={name}")
        if payload.allowed_ips is not None:
            try:
                allowed = wireguard.normalize_allowed_ips(payload.allowed_ips, bool(wg.get("ipv6")))
            except ValueError as exc:
                return _err(str(exc))
            if allowed != peer.get("allowed_ips"):
                peer["allowed_ips"] = allowed
                changed.append(f"allowed_ips={allowed}")
        if payload.expires_days is not None:
            days = int(payload.expires_days)
            if not 0 <= days <= 3650:  # noqa: PLR2004
                return _err("有效期需在 0-3650 天之间 (0 = 永久)")
            peer["expires_at"] = int(time.time()) + days * 86400 if days else 0
            peer["expired_at"] = 0
            changed.append(f"expires_days={days}")
        if payload.enabled is not None:
            if payload.enabled and not wg.get("enabled"):
                return _err("请先启用 WireGuard", 409)
            peer["enabled"] = bool(payload.enabled)
            if payload.enabled and wireguard.peer_expired(peer):
                # 重新启用一个已过期的客户端 = 明确表示要它继续用, 直接改成永久;  # noqa: ERA001
                # 想继续限时就在同一个弹窗里选一个有效期。
                peer["expires_at"] = 0
                peer["expired_at"] = 0
            changed.append(f"enabled={bool(payload.enabled)}")
        if payload.compat is not None and bool(payload.compat) != bool(peer.get("compat")):
            peer["compat"] = bool(payload.compat)
            changed.append(f"compat={bool(payload.compat)}")
        if not changed:
            return _err("没有需要修改的内容")
        wireguard.validate_settings(state)
        _arm_request_change(state, request)
        save_state(state)
    fresh, steps, _ok = _wg_sync_and_persist(
        state,
        request,
        before_wg,
        "更新 WireGuard 客户端",
        f"{peer.get('name')}",
        "wireguard_peer_update",
        f"{peer.get('name')}: {', '.join(changed)}",
    )
    body = _wg_reply(fresh, request, steps)
    committed = wireguard.find_peer(fresh, peer["id"])
    if _ok and committed is not None:
        body["peer_id"] = committed["id"]
        body["config"] = wireguard.client_config(fresh, committed)
    return body

@router.delete("/api/wireguard/peers/{peer_id}")
@_wg_transaction
def wireguard_peer_delete(peer_id: str, request: Request) -> Any:  # noqa: ANN401
    """wireguard_peer_delete。."""
    with config.locked():
        state = load_state()
        if not _require_auth(state, request):
            return _err("未登录", 401)
        before_wg = copy.deepcopy(state.get("wireguard") or {})
        peer = wireguard.remove_peer(state, peer_id)
        if peer is None:
            return _err("客户端不存在", 404)
        wireguard.validate_settings(state)
        _arm_request_change(state, request)
        save_state(state)
    fresh, steps, _ok = _wg_sync_and_persist(
        state,
        request,
        before_wg,
        "移除 WireGuard 客户端",
        f"{peer.get('name')}",
        "wireguard_peer_remove",
        f"{peer.get('name')} ({peer.get('address')})",
    )
    return _wg_reply(fresh, request, steps)

@router.post("/api/wireguard/peers/{peer_id}/rotate")
@_wg_transaction
def wireguard_peer_rotate(peer_id: str, request: Request) -> Any:  # noqa: ANN401
    """wireguard_peer_rotate。."""
    with config.locked():
        state = load_state()
        if not _require_auth(state, request):
            return _err("未登录", 401)
        before_wg = copy.deepcopy(state.get("wireguard") or {})
        peer = wireguard.rotate_peer(state, peer_id)
        if peer is None:
            return _err("客户端不存在", 404)
        wireguard.validate_settings(state)
        _arm_request_change(state, request)
        save_state(state)
    fresh, steps, _ok = _wg_sync_and_persist(
        state,
        request,
        before_wg,
        "轮换 WireGuard 密钥",
        f"{peer.get('name')} · 旧配置已失效",
        "wireguard_peer_rotate",
        str(peer.get("name")),
    )
    body = _wg_reply(fresh, request, steps)
    committed = wireguard.find_peer(fresh, peer["id"])
    if _ok and committed is not None:
        body["peer_id"] = committed["id"]
        body["config"] = wireguard.client_config(fresh, committed)
    return body

@router.get("/api/wireguard/peers/{peer_id}/config")
@_wg_transaction
def wireguard_peer_config(peer_id: str, request: Request, inline: int = 0, awg: int | None = None) -> Any:  # noqa: ANN401
    """wireguard_peer_config。."""
    state = load_state()
    if not _require_auth(state, request):
        return _err("未登录", 401)
    peer = wireguard.find_peer(state, peer_id)
    if peer is None:
        return _err("客户端不存在", 404)
    awg_flag = None if awg is None else bool(awg)
    text = wireguard.client_config(state, peer, awg=awg_flag)
    wg = wireguard.bucket(state)
    is_awg = (bool(wg.get("awg_enabled")) if awg_flag is None else awg_flag) and not peer.get("compat")
    prefix = "zeroproxy-awg" if is_awg else "zeroproxy-wg"
    return _wg_text_response(
        text, f"{prefix}-{peer_id}.conf", inline=bool(inline),
    )

@router.get("/api/wireguard/peers/{peer_id}/qr")
@_wg_transaction
def wireguard_peer_qr(peer_id: str, request: Request, size: int = 8, img: str = "png", awg: int | None = None) -> Any:  # noqa: ANN401
    """wireguard_peer_qr。."""
    state = load_state()
    if not _require_auth(state, request):
        return _err("未登录", 401)
    peer = wireguard.find_peer(state, peer_id)
    if peer is None:
        return _err("客户端不存在", 404)
    awg_flag = None if awg is None else bool(awg)
    return _qr_response(wireguard.client_config(state, peer, awg=awg_flag), size, img)

@router.post("/api/wireguard/peers/{peer_id}/link")
@_wg_transaction
def wireguard_peer_one_time(peer_id: str, request: Request, awg: int | None = None) -> Any:  # noqa: ANN401
    """wireguard_peer_one_time。."""
    with config.locked():
        state = load_state()
        if not _require_auth(state, request):
            return _err("未登录", 401)
        peer = wireguard.find_peer(state, peer_id)
        if peer is None:
            return _err("客户端不存在", 404)
        wireguard.client_mode(state, peer, None if awg is None else bool(awg))
        token = wireguard.one_time_create(state, peer_id)
        if token is None:
            return _err("客户端不存在", 404)
        config.audit(
            state, "wireguard_one_time", str(peer.get("name")), actor=_client_ip(request),
        )
        save_state(state)
        suffix = "" if awg is None else f"?awg={int(bool(awg))}"
        url = f"{share_links.panel_base_url(request, state)}/wg/one/{token}{suffix}"
        return {
            "url": url,
            "expires_at": int(time.time()) + wireguard.ONE_TIME_TTL,
            "ttl": wireguard.ONE_TIME_TTL,
        }

@router.get("/wg/one/{token}")
@_wg_transaction
def wireguard_one_time_config(token: str, awg: int | None = None) -> Any:  # noqa: ANN401
    """一次性配置下载。链接本身就是凭据：用一次即作废，默认 10 分钟过期。."""
    with config.locked():
        state = load_state()
        awg_flag = None if awg is None else bool(awg)
        got = wireguard.one_time_consume(state, token, awg=awg_flag)
        if got is None:
            return _err("链接无效、已使用或已过期", 404)
        peer, text = got
        save_state(state)
        wg = wireguard.bucket(state)
        is_awg = (bool(wg.get("awg_enabled")) if awg_flag is None else awg_flag) and not peer.get("compat")
        filename = "zeroproxy-amneziawg.conf" if is_awg else "zeroproxy-wireguard.conf"
        return _wg_text_response(text, filename)

