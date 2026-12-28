"""链式代理路由: 落地端与入口条目。."""  # noqa: CPY001.
import contextlib
from typing import Any

from .common import *  # noqa: F403
from .panel import _dashboard_body, _landing_body

# ---------------------------------------------------------------- 链式代理

def _random_password(length: int = 24) -> str:
    """给专用凭据用的随机密码 (与面板密码无关, 泄露了只影响这一条链)。."""
    return secrets.token_urlsafe(length)[:length]

class ChainExitIn(BaseModel):  # noqa: D101
    action: str = "generate"      # generate | rotate | disable
    port: int | None = None
    label: str | None = None
    #: 是否额外开放「内层 QUIC」(Hysteria 2)。None = 不动这一项
    hy_enabled: bool | None = None
    hy_port: int | None = None
    #: 是否允许三跳级联转发 (来自其它入口机的流量再走本机默认出口)。None = 不动
    cascade: bool | None = None


class ChainExitGrantIn(BaseModel):  # noqa: D101
    name: str = ""


MAX_EXIT_GRANTS = 16


def _udp_occupied_ports(state: dict, *, exclude_exit_hy: bool = False) -> set[int]:
    """本机已被其它 UDP 服务占用的端口 (Hysteria 2 主节点/跳跃端口 + WireGuard)。."""
    used: set[int] = set()
    ports = state.get("ports") or {}
    if ports.get("hysteria"):
        used.add(int(ports["hysteria"]))
    if state.get("hysteria_hopping"):
        for p in state.get("hysteria_ports") or []:
            with contextlib.suppress(TypeError, ValueError):
                used.add(int(p))
    wg = state.get("wireguard") or {}
    if wg.get("enabled") and wg.get("port"):
        used.add(int(wg["port"]))
    exit_cfg = (state.get("chain") or {}).get("exit") or {}
    if not exclude_exit_hy and exit_cfg.get("hy_enabled") and exit_cfg.get("hy_port"):
        used.add(int(exit_cfg["hy_port"]))
    return used


def _find_exit_grant(exit_cfg: dict, grant_id: str) -> dict | None:
    for g in exit_cfg.get("grants") or []:
        if isinstance(g, dict) and g.get("id") == grant_id:
            return g
    return None

@router.post("/api/chain/exit")
def chain_exit(payload: ChainExitIn, request: Request) -> Any:  # noqa: ANN401, C901, PLR0911, PLR0912, PLR0915
    """本机作为落地端: 生成 / 轮换配对码, 改端口, 或直接关闭。.

    凭据是**专用的** (独立 UUID + 独立端口), 与订阅里那份完全分开 ——
    所以把配对码给出去、或随时「重新生成」作废旧的, 都不影响自己的用户。.
    .
    """
    with config.locked():
        state = load_state()
        if not _require_auth(state, request):
            return _err("未登录", 401)
        if not state.get("configured"):
            return _err("请先完成初始化", 409)
        if not state["reality"].get("private_key"):
            return _err("本机 Reality 密钥未就绪, 请先在「高级设置 → 保存并应用」生成", 409)

        exit_cfg = state.setdefault("chain", {}).setdefault(
            "exit", {"enabled": False, "port": chain.DEFAULT_EXIT_PORT, "uuid": "", "label": "", "created_at": 0},
        )
        action = (payload.action or "generate").strip().lower()
        if action not in ("generate", "rotate", "disable"):
            return _err(f"不支持的操作: {action}")

        if action == "disable":
            if not exit_cfg.get("enabled"):
                return _err("落地端当前就是关闭的")
            exit_cfg["enabled"] = False
            # 关闭 = 连凭据一起作废: 否则重新开启后, 之前发出去的旧配对码会"复活"
            # (端口保留, 所以 _ports_that_must_be_closed 仍会盯着这个端口确认已关闭)
            exit_cfg["uuid"] = str(uuid_mod.uuid4())
            exit_cfg["hy_password"] = ""   # QUIC 内层那半截同样作废
            exit_cfg["grants"] = []        # 全部独立入口授权随关闭一并吊销
            changed = ["关闭落地端 (入站已下线, 配对码作废且不会复用)"]
        else:
            changed = []
            # 本机地址 (域名 / IPv4) 会被原样写进配对码; IPv6 装不下, 当场说清
            host_error = chain.exit_host_error(state)
            if host_error:
                return _err(host_error)
            port = int(payload.port or exit_cfg.get("port") or chain.DEFAULT_EXIT_PORT)
            if not 1 <= port <= 65535:  # noqa: PLR2004
                return _err("端口需在 1-65535 之间")
            if port != int(exit_cfg.get("port") or 0):
                occupied = chain.used_ports(state) - {int(exit_cfg.get("port") or 0)}
                if port in occupied:
                    return _err(f"端口 {port} 已被本机其它节点/链式条目占用, 换一个")
                if not services.port_available(port, "tcp"):
                    return _err(f"端口 {port}/tcp 已被系统里其它进程占用, 换一个")
                changed.append(f"落地端端口 {port}")
            if action == "rotate" or not exit_cfg.get("uuid"):
                exit_cfg["uuid"] = str(uuid_mod.uuid4())
                changed.append("生成新的专用凭据" if action != "rotate" else "轮换凭据 (旧配对码立即作废)")
            exit_cfg["port"] = port
            exit_cfg["enabled"] = True
            exit_cfg["created_at"] = int(exit_cfg.get("created_at") or time.time())

            was_hy_enabled = bool(exit_cfg.get("hy_enabled"))
            # 在改写 exit_cfg["hy_enabled"] 之前先拍下既有端口占用快照, 避免重新开启 QUIC
            # 时把自己的 hy_port 算进 used_ports(state) 导致自相冲突。
            used_before_hy = chain.used_ports(state)
            # 内层 QUIC (Hysteria 2): 独立 UDP 端口 + 独立密码 + 按 SNI 自签的证书。
            # 关掉时把密码一并作废 —— 否则重新打开后, 旧配对码里的那半截还能用。
            if payload.hy_enabled is not None:
                want_hy = bool(payload.hy_enabled)
                if want_hy != was_hy_enabled or action == "rotate":
                    changed.append("开放内层 QUIC (Hysteria 2)" if want_hy else "关闭内层 QUIC")
                exit_cfg["hy_enabled"] = want_hy
                if want_hy:
                    exit_cfg["hy_sni"] = chain_quic.exit_sni(state)
                else:
                    # 关掉 = 那半截凭据当场作废: 否则重新打开时旧配对码的 QUIC 部分
                    # 会"复活"(Reality 那半截在关闭落地端时也是这么处理的)
                    exit_cfg["hy_password"] = ""
                    for grant in exit_cfg.get("grants") or []:
                        if isinstance(grant, dict):
                            grant["hy_password"] = ""
            # 只要指定了新 QUIC 端口、或者本次把 QUIC 从关切到开 (包括复用默认 8448),
            # 都必须做冲突与可用性检查, 避免之前释放的 8448 已被其它条目或 UDP 服务占用。
            target_hy_port = int(payload.hy_port if payload.hy_port is not None else (exit_cfg.get("hy_port") or chain_quic.DEFAULT_PORT))
            hy_port_changed = payload.hy_port is not None and target_hy_port != int(exit_cfg.get("hy_port") or 0)
            hy_turning_on = bool(exit_cfg.get("hy_enabled")) and not was_hy_enabled
            if hy_port_changed or hy_turning_on:
                if not 1 <= target_hy_port <= 65535:  # noqa: PLR2004
                    return _err("QUIC 端口需在 1-65535 之间")
                occupied_udp = _udp_occupied_ports(state, exclude_exit_hy=True)
                exclude_ports = {int(exit_cfg.get("port") or 0)}
                if was_hy_enabled and exit_cfg.get("hy_port"):
                    exclude_ports.add(int(exit_cfg["hy_port"]))
                occupied_other = used_before_hy - exclude_ports
                if target_hy_port in occupied_udp or target_hy_port in occupied_other:
                    return _err(f"QUIC 端口 {target_hy_port} 已被本机其它节点/链式条目占用, 换一个")
                if not services.port_available(target_hy_port, "udp"):
                    return _err(f"端口 {target_hy_port}/udp 已被系统里其它进程占用, 换一个")
                if target_hy_port != int(exit_cfg.get("hy_port") or 0):
                    exit_cfg["hy_port"] = target_hy_port
                    changed.append(f"QUIC 端口 {target_hy_port}/udp")
            if exit_cfg.get("hy_enabled"):
                exit_cfg["hy_sni"] = chain_quic.exit_sni(state)
                if not exit_cfg.get("hy_password") or action == "rotate":
                    exit_cfg["hy_password"] = _random_password()
                    changed.append("QUIC 专用密码已生成" if action != "rotate" else "QUIC 密码已轮换")
                for grant in exit_cfg.get("grants") or []:
                    if isinstance(grant, dict) and not grant.get("hy_password"):
                        grant["hy_password"] = _random_password()
                ok_cert, cert_detail = chain_quic.ensure_exit_cert(state)
                if not ok_cert:
                    return _err(f"QUIC 内层证书生成失败: {cert_detail}")
            if payload.cascade is not None and bool(payload.cascade) != bool(exit_cfg.get("cascade")):
                exit_cfg["cascade"] = bool(payload.cascade)
                changed.append("开启级联转发 (允许经本机默认出口继续下一跳)" if exit_cfg["cascade"] else "关闭级联转发")
            if payload.label is not None:
                label = payload.label.strip()[:40]
                if label != (exit_cfg.get("label") or ""):
                    exit_cfg["label"] = label
                    changed.append(f"名称改为「{label}」")
            if not changed:
                changed.append("落地端已是最新状态")

        config.audit(state, "chain_exit", "; ".join(changed), actor=_client_ip(request))

        def open_exit_port() -> list[dict]:
            """open_exit_port。."""
            if not exit_cfg.get("enabled"):
                return []
            rows = [
                {
                    "name": "放行落地端端口",
                    "ok": True,
                    "detail": services.open_firewall_port(exit_cfg["port"], "tcp"),
                    "ms": 0,
                },
            ]
            if exit_cfg.get("hy_enabled"):
                # QUIC 内层是 UDP: 与主 Hysteria 2 节点一样, 没放行的话客户端一直超时
                rows.append(
                    {
                        "name": "放行落地端 QUIC 端口 (UDP)",
                        "ok": True,
                        "detail": services.open_firewall_port(exit_cfg["hy_port"], "udp"),
                        "ms": 0,
                    },
                )
            return rows

        return _landing_body(state, request, after=open_exit_port)


@router.post("/api/chain/exit/grants")
def chain_exit_grant_add(payload: ChainExitGrantIn, request: Request) -> Any:  # noqa: ANN401
    """为某台入口服务器签发独立的落地授权凭据 (可单独轮换/吊销, 不影响其它入口)。."""
    with config.locked():
        state = load_state()
        if not _require_auth(state, request):
            return _err("未登录", 401)
        exit_cfg = (state.get("chain") or {}).get("exit") or {}
        if not (exit_cfg.get("enabled") and exit_cfg.get("uuid")):
            return _err("请先开启本机落地端, 再为入口服务器分配独立授权", 409)
        grants = exit_cfg.setdefault("grants", [])
        if len(grants) >= MAX_EXIT_GRANTS:
            return _err(f"独立入口授权已达上限 ({MAX_EXIT_GRANTS} 个), 请先吊销不用的授权", 400)
        name = (payload.name or "").strip()[:40] or f"入口 {len(grants) + 1}"
        grant = {
            "id": chain.new_id(),
            "name": name,
            "uuid": str(uuid_mod.uuid4()),
            "hy_password": _random_password() if exit_cfg.get("hy_enabled") else "",
            "created_at": int(time.time()),
        }
        grants.append(grant)
        config.audit(state, "chain_exit_grant_add", f"签发独立入口授权 · {name}", actor=_client_ip(request))
        return _landing_body(state, request)


@router.post("/api/chain/exit/grants/{grant_id}/rotate")
def chain_exit_grant_rotate(grant_id: str, request: Request) -> Any:  # noqa: ANN401
    """仅轮换单个入口授权的凭据 (不影响其它入口服务器)。."""
    with config.locked():
        state = load_state()
        if not _require_auth(state, request):
            return _err("未登录", 401)
        exit_cfg = (state.get("chain") or {}).get("exit") or {}
        grant = _find_exit_grant(exit_cfg, grant_id)
        if grant is None:
            return _err("入口授权不存在", 404)
        grant["uuid"] = str(uuid_mod.uuid4())
        if exit_cfg.get("hy_enabled"):
            grant["hy_password"] = _random_password()
        config.audit(
            state,
            "chain_exit_grant_rotate",
            f"轮换独立入口授权 · {grant.get('name') or grant_id}",
            actor=_client_ip(request),
        )
        return _landing_body(state, request)


@router.delete("/api/chain/exit/grants/{grant_id}")
def chain_exit_grant_delete(grant_id: str, request: Request) -> Any:  # noqa: ANN401
    """仅吊销单个入口授权 (不影响其它入口服务器)。."""
    with config.locked():
        state = load_state()
        if not _require_auth(state, request):
            return _err("未登录", 401)
        exit_cfg = (state.get("chain") or {}).get("exit") or {}
        grant = _find_exit_grant(exit_cfg, grant_id)
        if grant is None:
            return _err("入口授权不存在", 404)
        name = str(grant.get("name") or grant_id)
        exit_cfg["grants"] = [g for g in (exit_cfg.get("grants") or []) if g.get("id") != grant_id]
        config.audit(state, "chain_exit_grant_delete", f"吊销独立入口授权 · {name}", actor=_client_ip(request))
        return _landing_body(state, request)

class ChainEntryIn(BaseModel):  # noqa: D101
    code: str = ""
    label: str | None = None
    local_port: int | None = None
    default_out: bool = False
    #: 内层传输: reality (默认) | hysteria2 —— 后者要求配对码里有 QUIC 凭据
    transport: str | None = None
    #: 探测不通时是否仍然强行添加 (面板会二次确认)
    force: bool = False

def _chain_transport_error(target: dict, transport: str) -> str:
    if transport not in ("reality", "hysteria2"):
        return f"不支持的内层传输: {transport}"
    if transport == "hysteria2":
        if not target.get("hy_port") or not target.get("hy_pw"):
            return "这份配对码里没有 QUIC 凭据，请到落地端开启内层 QUIC 后复制新码"  # noqa: RUF001
        if not re.fullmatch(r"[0-9a-f]{64}", str(target.get("hy_cert_sha256") or "")):
            return "配对码缺少有效 QUIC 证书指纹，请升级落地端后复制带证书指纹的新码"  # noqa: RUF001
        if not chain_quic.binary():
            return "本机没有 hysteria 二进制，用不了 QUIC 内层"  # noqa: RUF001
    return ""

@router.post("/api/chain/entries")
def chain_entry_add(payload: ChainEntryIn, request: Request) -> Any:  # noqa: ANN401, C901, PLR0911, PLR0912
    """中转端: 粘贴落地端的配对码 → 校验 → 真实握手 → 落地成新节点。."""
    with config.locked():
        state = load_state()
        if not _require_auth(state, request):
            return _err("未登录", 401)
        if not state.get("configured"):
            return _err("请先完成初始化", 409)

        try:
            target = chain.parse_code(payload.code)
        except chain.CodeError as exc:
            return _err(str(exc))

        # 内层传输: 默认 Reality; 选 QUIC 时必须真的有 QUIC 凭据 + 本机有 hysteria
        transport = (payload.transport or "reality").strip().lower()
        error = _chain_transport_error(target, transport)
        if error:
            return _err(error)
        target["transport"] = transport

        entries = state.setdefault("chain", {}).setdefault("entries", [])
        for entry in entries:
            if chain.same_target(entry, target):
                return _err(
                    f"这个落地端已经连过了 ({target['host']}:{target['port']}); "
                    "要换凭据请使用该条目的「更新配对码」",
                )
        if chain.points_at_self(state, target):
            return _err("配对码指向的是本机自己的端口, 落地端应当是另一台服务器")

        try:
            local_port = chain.pick_port(state, payload.local_port)
        except ValueError as exc:
            return _err(str(exc))
        try:
            hy_socks_port = chain_quic.pick_socks_port(state, reserved={local_port}) if transport == "hysteria2" else 0
        except ValueError as exc:
            return _err(f"本机找不到空闲的回环端口给 QUIC 客户端: {exc}")

    # 探测放在锁外面: 起临时客户端 + 真实出网要好几秒, 不该把整个面板卡住
    probe = chain.probe_target(target, state=state)
    # probe_ok=False 表示"本机环境没法做这个测试"(没有 xray 二进制), 与"配错了连不通"不是一回事
    probe_ran = bool(probe.get("probe_ok", True))
    if not probe.get("ok") and probe.get("probe_ok", True) and not payload.force:
        return JSONResponse(
            {"error": probe.get("detail") or "链路测试没通过", "probe": probe, "needs_force": True},
            status_code=400,
        )

    with config.locked():
        state = load_state()
        if not _require_auth(state, request):
            return _err("未登录", 401)
        entries = state.setdefault("chain", {}).setdefault("entries", [])
        if any(chain.same_target(entry, target) for entry in entries):
            return _err("这个落地端已被另一项操作添加，请刷新列表后使用现有条目", 409)  # noqa: RUF001
        # 探测是在锁外跑的 (起临时客户端 + 真实出网, 好几秒), 期间本机状态可能已经  # noqa: ERA001
        # 变了。落地这一瞬间必须重新确认当初挑的端口还空着, 否则两条链会撞到同一个
        # 端口, 落地时 `xray -test` 直接失败。
        if int(local_port) in chain.used_ports(state) or not services.port_available(
            int(local_port), "tcp",
        ):
            if payload.local_port is not None:
                return _err("指定的本机端口在探测期间已被占用，请选择其它端口", 409)  # noqa: RUF001
            try:
                local_port = chain.pick_port(state)
            except ValueError as exc:
                return _err(str(exc))
        if transport == "hysteria2" and (
            not hy_socks_port or hy_socks_port in chain.used_ports(state) or
            hy_socks_port == local_port or not services.port_available(int(hy_socks_port), "tcp")
        ):
            try:
                hy_socks_port = chain_quic.pick_socks_port(state, reserved={local_port})
            except ValueError as exc:
                return _err(str(exc))
        label = chain.unique_label(
            entries, payload.label or target["label"] or target["host"], target["host"],
        )
        entry = {
            "id": chain.new_id(),
            "label": label,
            "host": target["host"],
            "port": target["port"],
            "uuid": target["uuid"],
            "pbk": target["pbk"],
            "sid": target["sid"],
            "sni": target["sni"],
            "flow": target["flow"],
            "transport": transport,
            # QUIC 内层用到的参数 (Reality 内层时为 0/空)
            "hy_port": int(target.get("hy_port") or 0),
            "hy_pw": target.get("hy_pw") or "",
            "hy_sni": target.get("hy_sni") or "",
            "hy_cert_sha256": target.get("hy_cert_sha256") or "",
            "hy_socks_port": int(hy_socks_port or 0),
            "hy_bw": 0,
            "local_port": local_port,
            "enabled": True,
            "default_out": bool(payload.default_out),
            "created_at": int(time.time()),
            "last_probe": {
                "ts": int(time.time()),
                "ok": bool(probe.get("ok")),
                "probe_ok": bool(probe.get("probe_ok", True)),
                "ms": probe.get("ms"),
                "tcp_ms": probe.get("tcp_ms"),
                "exit_ip": probe.get("exit_ip") or "",
                "detail": probe.get("detail") or "",
            },
        }
        entry["last_probe"]["config_fingerprint"] = chain.probe_fingerprint(entry)
        if entry["default_out"]:
            for other in entries:
                other["default_out"] = False
        entries.append(entry)
        config.audit(
            state,
            "chain_add",
            f"{label} ({'内层 QUIC' if transport == 'hysteria2' else '内层 Reality'}) "
            f"→ {entry['host']}:{entry['port']}",
            actor=_client_ip(request),
            detail_code="chain_add_quic" if transport == "hysteria2" else "chain_add_reality",
            detail_params={"label": label, "host": entry["host"], "port": entry["port"]},
        )

        def after_landing() -> list[dict]:
            """after_landing。."""
            return [
                {
                    "name": "强制添加链路 (出网未验证)" if payload.force and probe_ran and not probe.get("ok") else "链路测试 (真实出口往返)",
                    # An explicitly accepted probe failure is a warning, not a service-apply failure.
                    "ok": bool(probe.get("ok")) or not probe_ran or bool(payload.force),
                    "probe_observation": True,
                    "probe_ok": bool(probe.get("ok")),
                    "warning": bool(payload.force and probe_ran and not probe.get("ok")),
                    "detail": probe.get("detail") or "",
                    "ms": int(probe.get("ms") or 0),
                    "skipped": not probe_ran,
                },
                {
                    "name": "放行中转入站端口",
                    "ok": True,
                    "detail": services.open_firewall_port(local_port, "tcp"),
                    "ms": 0,
                },
            ]

        return _landing_body(state, request, after=after_landing)

class ChainEntryPatch(BaseModel):  # noqa: D101
    enabled: bool | None = None
    default_out: bool | None = None
    label: str | None = None
    #: 切换内层传输 (reality / hysteria2); 需要配对码里有 QUIC 凭据
    transport: str | None = None
    #: Brutal 拥塞控制的声明带宽 (Mbps); 0 = 回到 QUIC + BBR 默认
    hy_bw: int | None = None

def _find_chain_entry(state: dict, entry_id: str) -> dict | None:
    for entry in (state.get("chain") or {}).get("entries") or []:
        if entry.get("id") == entry_id:
            return entry
    return None

@router.post("/api/chain/entries/{entry_id}")
def chain_entry_update(entry_id: str, payload: ChainEntryPatch, request: Request) -> Any:  # noqa: ANN401, C901, PLR0911, PLR0912, PLR0915
    """启用/停用某条链式连接、设为默认出口、改名。."""
    with config.locked():
        state = load_state()
        if not _require_auth(state, request):
            return _err("未登录", 401)
        entry = _find_chain_entry(state, entry_id)
        if entry is None:
            return _err("链式条目不存在", 404)

        changed: list[str] = []
        label = entry.get("label") or entry.get("host")
        if payload.enabled is not None and bool(payload.enabled) != bool(entry.get("enabled", True)):
            # 重新启用一条"旧 v2 QUIC 配对码"的条目要在 API 层就说清楚 (P1-1):
            # 它没有 hy_cert_sha256, 以 insecure 方式连落地端 —— apply 会判红、
            # 看门线程也不托管它, 与其让用户点完看到红灯, 不如当场拒绝并给动作。
            if (
                payload.enabled
                and (entry.get("transport") or "reality") == "hysteria2"
                and not str(entry.get("hy_cert_sha256") or "").strip()
            ):
                return _err(
                    "这条链来自旧版 QUIC 配对码, 没有落地端证书指纹 (无法校验对端身份); "
                    "请让落地端升级后重新生成配对码, 删掉这条再按新码接一次",
                )
            entry["enabled"] = bool(payload.enabled)
            entry["last_probe"] = {}
            if not entry["enabled"]:
                entry["default_out"] = False
            changed.append(f"{label} {'启用' if entry['enabled'] else '停用'}")
        if payload.default_out is not None and bool(payload.default_out) != bool(entry.get("default_out")):
            if payload.default_out and not entry.get("enabled", True):
                return _err("该链式节点已停用, 先启用再设为默认出口")
            entry["default_out"] = bool(payload.default_out)
            for other in (state.get("chain") or {}).get("entries") or []:
                if other is not entry:
                    other["default_out"] = False
            # 用户手动指定/取消默认出口后, 清除先前的自动故障转移记录
            state.setdefault("chain", {})["failover_from"] = ""
            changed.append(
                f"{label} 设为默认出口 (本机 Xray 节点与 Hysteria 2 改走它)" if entry["default_out"]
                else f"{label} 取消默认出口",
            )
        if payload.label is not None:
            new_label = chain.unique_label(
                (state.get("chain") or {}).get("entries") or [],
                payload.label,
                str(entry.get("host") or ""),
                keep_id=str(entry.get("id") or ""),
            )
            if new_label and new_label != (entry.get("label") or ""):
                entry["label"] = new_label
                changed.append(f"名称改为「{new_label}」")
        if payload.transport is not None:
            want = payload.transport.strip().lower()
            if want not in ("reality", "hysteria2"):
                return _err(f"不支持的内层传输: {want}")
            if want != (entry.get("transport") or "reality"):
                if want == "hysteria2":
                    if not entry.get("hy_port") or not entry.get("hy_pw"):
                        return _err(
                            "这条链的配对码里没有 QUIC 凭据 (落地端当时没开内层 QUIC); "
                            "请让落地端打开后用新配对码重新接一次",
                        )
                    if not entry.get("hy_cert_sha256"):
                        return _err(
                            "这条链来自旧版 QUIC 配对码, 缺少证书指纹; "
                            "请让落地端升级并重新生成配对码后再接一次",
                        )
                    if not chain_quic.binary():
                        return _err("本机没有 hysteria 二进制, 用不了 QUIC 内层")
                    if not entry.get("hy_socks_port"):
                        try:
                            entry["hy_socks_port"] = chain_quic.pick_socks_port(state)
                        except ValueError as exc:
                            return _err(str(exc))
                entry["transport"] = want
                entry["last_probe"] = {}
                changed.append(
                    "内层改为 QUIC (Hysteria 2)" if want == "hysteria2" else "内层改回 Reality",
                )
        if payload.hy_bw is not None:
            bw = max(0, min(int(payload.hy_bw), 10000))
            if bw != int(entry.get("hy_bw") or 0):
                entry["hy_bw"] = bw
                entry["last_probe"] = {}
                changed.append(
                    f"Brutal 带宽 {bw} Mbps (重启内核生效)" if bw else "Brutal 已关闭 (回到 BBR)",
                )
        if not changed:
            return _err("没有需要修改的内容")

        action = "chain_update" if payload.transport is None else "chain_transport"
        config.audit(state, action, "; ".join(changed), actor=_client_ip(request))
        return _landing_body(state, request)

class ChainPairIn(BaseModel):  # noqa: D101
    code: str
    #: 可选: 随新配对码一并切换内层传输 (reality / hysteria2), 避免升级 QUIC 跑两轮确认
    transport: str | None = None

@router.post("/api/chain/entries/{entry_id}/pair")
def chain_entry_pair(entry_id: str, payload: ChainPairIn, request: Request) -> Any:  # noqa: ANN401, C901, PLR0911, PLR0912, PLR0915
    """Preflight new credentials, then replace them without changing node identity."""
    with config.locked():
        state = load_state()
        if not _require_auth(state, request):
            return _err("未登录", 401)
        entry = _find_chain_entry(state, entry_id)
        if entry is None:
            return _err("链式条目不存在", 404)
        try:
            target = chain.parse_code(payload.code)
        except chain.CodeError as exc:
            return _err(str(exc))
        original_pair = copy.deepcopy(entry)
        transport = (payload.transport or entry.get("transport") or "reality").strip().lower()
        error = _chain_transport_error(target, transport)
        if error:
            return _err(error)
        if chain.points_at_self(state, target):
            return _err("配对码指向本机自己的端口，落地端应为另一台服务器")  # noqa: RUF001
        if any(e is not entry and chain.same_target(e, target) for e in state["chain"]["entries"]):
            return _err("这个落地端已经由其它条目使用", 409)
        previous = chain.probe_fingerprint(entry)
        target.update(transport=transport, hy_bw=int(entry.get("hy_bw") or 0))

    probe = chain.probe_target(target, state=state)
    if not probe.get("ok") and probe.get("probe_ok", True):
        return _err("新配对码验证失败，原条目保留: " + str(probe.get("detail") or "链路不通"))  # noqa: RUF001

    with config.locked():
        state = load_state()
        if not _require_auth(state, request):
            return _err("未登录", 401)
        entry = _find_chain_entry(state, entry_id)
        if entry is None:
            return _err("链式条目已被删除", 409)
        if chain.probe_fingerprint(entry) != previous:
            return _err("验证期间条目配置已变化，请刷新后重新配对", 409)  # noqa: RUF001
        if any(e is not entry and chain.same_target(e, target) for e in state["chain"]["entries"]):
            return _err("这个落地端已被其它操作添加，原条目保留", 409)  # noqa: RUF001
        if transport == "hysteria2":
            others = {**state, "chain": {**state["chain"], "entries": [e for e in state["chain"]["entries"] if e is not entry]}}
            socks_port = int(entry.get("hy_socks_port") or 0)
            if not socks_port or socks_port in chain.used_ports(others) or socks_port == entry["local_port"]:
                try:
                    entry["hy_socks_port"] = chain_quic.pick_socks_port(state)
                except ValueError as exc:
                    return _err(str(exc))
        # Keep id, local_port, label, enabled/default_out and creation time.
        for key in ("host", "port", "uuid", "pbk", "sid", "sni", "flow",
                    "hy_port", "hy_pw", "hy_sni", "hy_cert_sha256"):
            entry[key] = target[key]
        entry["transport"] = transport
        entry["last_probe"] = {
            "config_fingerprint": chain.probe_fingerprint(entry),
            "ts": int(time.time()), "ok": bool(probe.get("ok")),
            "probe_ok": bool(probe.get("probe_ok", True)),
            "ms": probe.get("ms"), "tcp_ms": probe.get("tcp_ms"),
            "exit_ip": probe.get("exit_ip") or "", "detail": probe.get("detail") or "",
        }
        config.audit(state, "chain_repair", f"更新配对参数 · {entry.get('label') or entry['host']}",
                     actor=_client_ip(request), detail_code="chain_repair",
                     detail_params={"target": entry.get("label") or entry["host"]})
        submitted = chain.probe_fingerprint(entry)

        def compensate(steps: list[dict], error: str) -> list[dict]:
            """compensate。."""
            if not error and all(step.get("ok") for step in steps):
                return []
            with config.locked():
                fresh = load_state()
                current = _find_chain_entry(fresh, entry_id)
                if current is None or chain.probe_fingerprint(current) != submitted:
                    return [{"name": "恢复原配对参数", "ok": False, "detail": "条目已被其它操作修改，未覆盖并发更改，请核对实际配置", "ms": 0}]  # noqa: RUF001
                if any(e is not current and chain.same_target(e, original_pair) for e in fresh["chain"]["entries"]):
                    return [{"name": "恢复原配对参数", "ok": False, "detail": "原落地已被其它条目使用，请核对实际配置", "ms": 0}]  # noqa: RUF001
                for key in ("host", "port", "uuid", "pbk", "sid", "sni", "flow", "transport", "hy_port", "hy_pw",
                            "hy_sni", "hy_cert_sha256", "hy_socks_port", "last_probe"):
                    if key in original_pair:
                        current[key] = copy.deepcopy(original_pair[key])
                    else:
                        current.pop(key, None)
                config.audit(fresh, "chain_repair_failed", "配对应用失败，恢复原凭据", actor="system",  # noqa: RUF001
                             detail_code="chain_repair_failed")
                save_state(fresh)
            try:
                recovered = apply.reapply(fresh)
                ok = all(step.get("ok") for step in recovered)
                detail = "已恢复原配对参数并重新应用" if ok else "原配对参数已恢复，但服务恢复失败，请查看诊断"  # noqa: RUF001
            except Exception as exc:  # noqa: BLE001
                ok, detail = False, f"原配对参数已恢复，但服务恢复异常: {exc}"  # noqa: RUF001
            result = {"name": "恢复原配对参数", "ok": ok, "detail": detail, "ms": 0}
            config.mutate_state(lambda st: st.update(steps=[*steps, result]))
            return [result]

        return _landing_body(state, request, on_result=compensate)

@router.post("/api/chain/entries/{entry_id}/probe")
def chain_entry_probe(entry_id: str, request: Request) -> Any:  # noqa: ANN401
    """单条链式连接的测速: 真的穿过落地端出网一次, 读回落地出口 IP。."""
    with config.locked():
        state = load_state()
        if not _require_auth(state, request):
            return _err("未登录", 401)
        entry = _find_chain_entry(state, entry_id)
        if entry is None:
            return _err("链式条目不存在", 404)
        label = entry.get("label") or entry.get("host")
        target = chain.as_target(entry, state=state)
        tested_fingerprint = chain.probe_fingerprint(entry)

    probe = chain.probe_target(target, state=state)
    with config.locked():
        state = load_state()
        if not _require_auth(state, request):
            return _err("未登录", 401)
        entry = _find_chain_entry(state, entry_id)
        if entry is None:
            return _err("链式条目不存在", 404)
        if chain.probe_fingerprint(entry) != tested_fingerprint:
            return _err("探测期间链路配置已变化，结果已丢弃，请重新验证", 409)  # noqa: RUF001
        entry["last_probe"] = {
            "config_fingerprint": tested_fingerprint,
            "ts": int(time.time()),
            "ok": bool(probe.get("ok")),
            "probe_ok": bool(probe.get("probe_ok", True)),
            "ms": probe.get("ms"),
            "tcp_ms": probe.get("tcp_ms"),
            "exit_ip": probe.get("exit_ip") or "",
            "detail": probe.get("detail") or "",
        }
        config.audit(state, "chain_probe", f"{label}: {'ok' if probe.get('ok') else 'failed'}", actor=_client_ip(request))
        save_state(state)
        body = _dashboard_body(state, request)
        probe_ran = bool(probe.get("probe_ok", True))
        body["steps"] = [
            {
                "name": f"链路测速 · {label}",
                # 没有 xray 二进制时这一步只是"没测成", 不该在面板上标红
                "ok": bool(probe.get("ok")) or not probe_ran,
                "detail": probe.get("detail") or "",
                "ms": int(probe.get("ms") or 0),
                "skipped": not probe_ran,
            },
        ]
        return body

@router.delete("/api/chain/entries/{entry_id}")
def chain_entry_delete(entry_id: str, request: Request) -> Any:  # noqa: ANN401
    """断开并删除一条链式连接 (落地端的凭据不受影响)。."""
    with config.locked():
        state = load_state()
        if not _require_auth(state, request):
            return _err("未登录", 401)
        entry = _find_chain_entry(state, entry_id)
        if entry is None:
            return _err("链式条目不存在", 404)
        label = entry.get("label") or entry.get("host")
        state["chain"]["entries"] = [
            e for e in state["chain"]["entries"] if e.get("id") != entry_id
        ]
        config.audit(state, "chain_delete", str(label or ""), actor=_client_ip(request))
        return _landing_body(state, request)

