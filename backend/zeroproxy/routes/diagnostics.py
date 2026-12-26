"""诊断与自愈路由: 体检 / 修复 / 探测 / Reality 候选 / geodata / 流量。."""  # noqa: CPY001.
#
# 自 routes/panel.py 按业务域拆出; 历史名字仍可从 zeroproxy.routes.panel 导入
# (见 panel.py 尾部兼容再导出); routes 门面对子模块的 monkeypatch 广播
# 照常覆盖本模块 (routes/__init__.py 的 _subs)。
from typing import Any

from .common import *  # noqa: F403
from .panel import _cert_view, _dashboard_body

# ---------------------------------------------------------------- 诊断 / 自愈

def _check_tcp(hostport: str, label: str) -> tuple[bool, str]:
    host, _, port = hostport.partition(":")
    try:
        with socket.create_connection((host, int(port or 443)), timeout=5):
            return True, f"{label} 可连接"
    except Exception as exc:  # noqa: BLE001
        return False, f"{label} 连接失败: {exc}"

def _chain_diagnose_items(state: dict) -> list[dict]:
    """链式 QUIC 证书固定的自检项 (chain.diagnose_items, chain-quic 提供)。.

    统一成 /api/diagnose 现有项的样子: `name` / `ok` / `detail` / `fixable`,
    另带 `id` / `title` / `hint` (链式那两项的原始 schema)。取不到函数 (旧代码 /
    降级部署) 就返回空 —— 不能因为一个自检项不存在把整个诊断打成 500。.
    .
    """
    fn = getattr(chain, "diagnose_items", None)
    if not callable(fn):
        return []
    try:
        raw = fn(state)
    except Exception as exc:  # noqa: BLE001
        return [
            {
                "id": "chain_quic_diagnose",
                "name": "链式 QUIC 证书固定",
                "title": "链式 QUIC 证书固定",
                "ok": False,
                "detail": f"自检失败: {type(exc).__name__}: {exc}",
                "hint": "检查 state.json 的 chain 段; 这属于诊断器自身故障, 不影响代理运行",
                "fixable": False,
            },
        ]
    out: list[dict] = []
    for item in raw or []:
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or item.get("name") or "链式 QUIC")
        out.append(
            {
                "id": str(item.get("id") or ""),
                "name": title,
                "title": title,
                "ok": bool(item.get("ok")),
                "detail": str(item.get("detail") or ""),
                "hint": str(item.get("hint") or ""),
                "fixable": bool(item.get("fixable")),
            },
        )
    return out

def _diagnose(state: dict) -> list[dict]:  # noqa: C901, PLR0912, PLR0915
    """逐项自检 (只读), 修复动作交给 /api/repair。."""
    checks: list[dict] = []

    def add(name: str, ok: bool, detail: str, fixable: bool = False) -> None:  # noqa: FBT001, FBT002
        """add。."""
        stage = "configuration" if "配置" in name or "GeoIP" in name or "入站" in name else "tls" if "证书" in name else "ingress"
        checks.append({"name": name, "ok": bool(ok), "detail": detail, "fixable": fixable,
                       "stage": stage, "next_step": ("预览修复计划，应用后重新检查" if fixable else "核对目标地址、DNS 与防火墙后重试")})  # noqa: RUF001

    prod = services.is_prod()

    # 1. 服务状态
    for service, label in (("xray", "Xray 核心"), ("hysteria2", "Hysteria 2"), ("nginx", "Nginx")):
        st = services.service_state(service)
        if not prod:
            add(label, True, f"{st} (本地开发环境, 跳过服务检查)")  # noqa: FBT003
        else:
            add(label, st in ("active", "running"), f"systemd 状态: {st}", fixable=True)

    # 2. 配置合法性
    config_file = paths()["xray_config"]
    if not os.path.exists(config_file):
        add("Xray 配置", False, "配置文件不存在", fixable=True)  # noqa: FBT003
    else:
        ok, detail = services.xray_config_test()
        add("Xray 配置", ok, "xray -test 通过" if ok else f"xray -test 失败: {detail}", fixable=True)

    # 3. 入站与节点开关一致
    cfg: dict = {}
    try:
        with open(config_file, "r", encoding="utf-8") as fh:  # noqa: PTH123, UP015
            cfg = json.load(fh)
        tags = {i.get("tag") for i in cfg.get("inbounds", [])}
        want = {
            nid
            for nid in XRAY_NODE_IDS
            if state["nodes"].get(nid) and (nid != "trojan" or xray_config.cert_usable(state))
        }
        # 链式代理两边都有自己的入站, 漏掉一个就会出现"面板绿了但链路不通"
        chain_cfg = state.get("chain") or {}
        exit_cfg = chain_cfg.get("exit") or {}
        if exit_cfg.get("enabled") and exit_cfg.get("uuid"):
            want.add("chain-exit")
        want.update(
            f"chain-{e['id']}" for e in chain_cfg.get("entries") or [] if e.get("enabled", True)
        )
        missing = want - tags
        add(
            "入站与节点开关一致",
            not missing,
            "一致" if not missing else f"缺少入站: {', '.join(sorted(missing))}",
            fixable=True,
        )
    except (OSError, json.JSONDecodeError) as exc:
        add("入站与节点开关一致", False, f"读取配置失败: {exc}", fixable=True)  # noqa: FBT003

    # 3b. GeoIP 数据与分流规则的一致性 (不一致会让 Xray 整体启动失败)
    geo = geodata.status(state)
    rules_text = json.dumps(cfg.get("routing", {}).get("rules", []), ensure_ascii=False)
    rules_use_geo = ("geoip:" in rules_text) or ("geosite:" in rules_text)
    # 上次下载为什么失败 —— 数据没到位时这是用户唯一能拿到的线索, 别让他只能反复点按钮
    geo_err = f" · 上次更新失败: {geo['last_error'][:90]}" if geo.get("last_error") else ""
    if rules_use_geo and not geodata.present():
        add(
            "GeoIP 数据",
            False,  # noqa: FBT003
            f"配置里有 geo 分流规则但数据文件缺失 — Xray 将无法启动{geo_err}",
            fixable=True,
        )
    elif not geo["enabled"]:
        add("GeoIP 数据", True, f"未启用分流 (下载数据后可开启私有地址防护/广告拦截){geo_err}")  # noqa: FBT003
    else:
        age = geo["age_days"]
        add(
            "GeoIP 数据",
            geo["active"] and (age <= 30 or age < 0),  # noqa: PLR2004
            f"{geo['source'] or '未知来源'} · {age} 天前更新 · "
            f"{'已启用分流' if geo['active'] else '数据缺失, 规则未下发'}{geo_err}",
        )

    # 4. 证书
    cert = state["cert"]
    if cert["type"] == "none":
        add("TLS 证书", False, "尚未申请证书 (Trojan / WS 节点不可用)", fixable=True)  # noqa: FBT003
    else:
        view = _cert_view(state)  # 磁盘权威: certbot.timer 续期后 state 可能过期
        days = view["days_left"]
        exists = bool(cert["cert_file"]) and os.path.exists(cert["cert_file"])
        hint = " · ≤7 天: 低于预警线, 请立即续期" if days <= services.CERT_WARN_DAYS else (
            " · ≤14 天: 后台自动续期将接管" if cert["type"] == "letsencrypt" and days <= services.CERT_AUTO_RENEW_DAYS else ""
        )
        add(
            "TLS 证书",
            exists and days > services.CERT_WARN_DAYS,
            f"{cert['type']} · 剩余 {days} 天 · {'文件存在' if exists else '文件缺失'}{hint}",
            fixable=True,
        )

    # 5. 端口占用 — 只报"被别的进程抢了"。
    # 不能只看"能不能 bind": 本机核心自己监听的端口在 Linux 上同样 bind 不上
    # (INADDR_ANY 的监听 socket 挡住所有本地地址), 只看 bind 会让健康的生产机
    # 每次都把 4 个节点端口报成冲突。所以还要看占用者是谁。
    if prod:
        busy = []
        for key, proto, node_id, service in (
            ("reality", "tcp", "vless-reality", "xray"),
            ("xhttp", "tcp", "vless-xhttp", "xray"),
            ("trojan", "tcp", "trojan", "xray"),
            ("hysteria", "udp", "hysteria2", "hysteria2"),
        ):
            port = int(state["ports"].get(key) or 0)
            if not port or services.port_available(port, proto):
                continue
            owner = services.port_owner(port, proto)
            if owner in services.OUR_PROCESSES:
                continue
            if not owner and state["nodes"].get(node_id) and services.service_state(service) in (
                "active",
                "running",
            ):
                continue  # 读不到占用者时用"服务正在跑"兜底, 不误报
            busy.append(f"{port}/{proto}" + (f" ({owner})" if owner else ""))
        add("端口占用", not busy, "无冲突" if not busy else f"被占用: {', '.join(busy)}")

    # 6. 伪装目标可达性 (Reality / Trojan fallback 依赖它)
    ok, detail = _check_tcp(state["reality"]["dest"], f"Reality dest {state['reality']['dest']}")
    add("伪装目标可达性", ok, detail)

    # 7. 链式代理: 落地端是否还在 (中转链路断了的话, 客户端那头的节点就是死的)
    entries = (state.get("chain") or {}).get("entries") or []
    if entries:
        down = []
        for entry in entries:
            if not entry.get("enabled", True):
                continue
            reachable, _, _ = services.tcp_connect_ms(entry["host"], int(entry["port"]), 3.0)
            if not reachable:
                down.append(f"{entry.get('label') or entry.get('host')} ({entry['host']}:{entry['port']})")
        add(
            "链式落地端可达性",
            not down,
            f"{len(entries)} 条链式连接全部可达 (已停用的不计)"
            if not down
            else f"连不上: {', '.join(down)} — 客户端连这些节点会失败",
            fixable=False,
        )

    # 8. 链式内层 QUIC (Hysteria 2) 的进程 —— 它们由面板托管、不在 systemd 里, 坏了不会
    #    体现在服务状态上; 而「重载服务」那一步现在只按核心服务判成败 (见 apply.py
    #    的 core_failed): 内层 QUIC 起不来不再让整次落地/升级失败, 所以它的故障必须
    #    在这里单独报出来, 否则这条链悄悄断掉没人知道。
    quic_status = chain_quic.status(state)
    if quic_status:
        down_quic = [key for key, alive in quic_status.items() if not alive]
        add(
            "链式内层 QUIC",
            not down_quic,
            "内层 QUIC 进程全部在运行"
            if not down_quic
            else f"未运行: {', '.join(down_quic)} — 用这条内层的链会不通 "
            "(日志在 data/chain-quic/*.log; 点「一键修复」会重新拉起)",
            fixable=True,
        )

    # 9. 原生 WireGuard 入站 —— 启用后单独报接口 / 端口状态。它不在 Xray 的
    #    服务状态里, 只看 xray / hysteria2 / nginx 三项会漏掉整条隧道。
    if (state.get("wireguard") or {}).get("enabled"):
        wg_ok, wg_detail = wireguard.diagnose(state)
        add("WireGuard 入站", wg_ok, wg_detail, fixable=True)

    # 10. 链式 QUIC 的证书固定 (chain-quic 提供): 旧 v2 配对码的"无对端身份校验"
    #     条目、以及落地端重签后过期的指纹, 都只能靠这里报出来 (P1-1 / P2-7)。
    checks.extend(_chain_diagnose_items(state))

    return checks

def _diagnose_result(checks: list[dict]) -> dict:
    """诊断结果载荷 (diagnose 与 repair 复检共用, 保证持久化格式一致)。."""
    return {
        "ok": all(c["ok"] for c in checks),
        "checks": checks,
        "checked_at": int(time.time()),
        "summary": f"{sum(1 for c in checks if c['ok'])}/{len(checks)} 项通过",
    }


@router.get("/api/diagnose")
def diagnose(request: Request) -> Any:  # noqa: ANN401
    """diagnose。."""
    with config.locked():
        state = load_state()
        if not _require_auth(state, request):
            return _err("未登录", 401)
    # 诊断要跑 TCP 探测 / tls 握手 / 每条链的探活 / `xray -test` / wg 状态, 秒级 ——
    # 放在 config.locked() 里会把登录、心跳、订阅全部堵住 (本文件 469-471 行自己定的规矩)。
    checks = _diagnose(state)
    result = _diagnose_result(checks)
    # 持久化上次诊断 (P4): 刷新页面后诊断卡回显上次结果与时间, 而不是空白。
    # 不拿上面读到的旧 state 直接写 —— mutate_state 锁内重读最新 state,
    # 避免覆盖诊断期间发生的并发写。
    config.mutate_state(lambda st: st.update(last_diagnose=result))
    return result

@router.get("/api/diagnose/bundle")
def diagnose_bundle(request: Request) -> Any:  # noqa: ANN401
    """诊断包: 诊断项 + 证书 + 关键配置摘要 (不含私钥/口令哈希, 可直接发给维护者)。."""
    with config.locked():
        state = load_state()
        if not _require_auth(state, request):
            return _err("未登录", 401)
    checks = _diagnose(state)
    payload = {
        "generated_at": int(time.time()),
        "version": __import__("zeroproxy").__version__,
        "domain": state.get("domain"),
        "configured": bool(state.get("configured")),
        "cert": _cert_view(state),
        "ports": state.get("ports") or {},
        "nodes_enabled": sorted(k for k, v in (state.get("nodes") or {}).items() if v is True or (isinstance(v, dict) and v.get("enabled"))),  # A2-1 布尔映射
        "wireguard_enabled": bool((state.get("wireguard") or {}).get("enabled")),
        "chain_entries": len((state.get("chain") or {}).get("entries") or []),
        "checks": checks,
        "summary": f"{sum(1 for c in checks if c['ok'])}/{len(checks)} 项通过",
    }
    stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime())
    return Response(
        json.dumps(payload, ensure_ascii=False, indent=2),
        media_type="application/json",
        headers={
            "content-disposition": f'attachment; filename="zeroproxy-diagnose-{stamp}.json"',
            "cache-control": "no-store",
        },
    )


@router.post("/api/repair")
def repair(request: Request) -> Any:  # noqa: ANN401
    """一键自愈: 重新生成全部配置 → 校验 → 重启服务 → 复检。."""
    with config.locked():
        state = load_state()
        if not _require_auth(state, request):
            return _err("未登录", 401)
        config.audit(state, "repair", actor=_client_ip(request))
        save_state(state)
    # 落地 + 复检都是秒级 (<2-4 秒重启 + 诊断探测): 锁内跑等于把全站按住。
    with _APPLY_RUN_LOCK:
        with config.locked():
            state = load_state()
        steps = _reapply(state, request)
        checks = _diagnose(state)
    # 复检结果也进缓存 (P4): 修复后刷新页面, 诊断卡回显的是修复后的复检,
    # 而不是修复前的旧诊断。锁内重读最新 state, 避免覆盖修复期间的并发写。
    config.mutate_state(
        lambda st: st.update(steps=steps, last_diagnose=_diagnose_result(checks)),
    )
    return {"ok": all(c["ok"] for c in checks), "steps": steps, "checks": checks}

@router.get("/api/traffic")
def traffic(request: Request) -> Any:  # noqa: ANN401
    """traffic。."""
    with config.locked():
        state = load_state()
        if not _require_auth(state, request):
            return _err("未登录", 401)
        stats = services.xray_stats(state)
    if not stats:
        return {"available": False, "detail": "统计不可用 (需要 Xray 已运行)"}
    return stats



# ---------------------------------------------------------------- 连通性探测

#: 探测缓存 (浅探测 3s / 深度探测 20s 内重复点击直接复用结果)
_PROBE_CACHE: dict = {}
_PROBE_LOCK = threading.Lock()


@router.get("/api/probe")
def probe(request: Request, force: int = 0, deep: int = 0, node: str = "") -> Any:  # noqa: ANN401, C901
    """节点体检: 对每个本地入站做一次真实握手, 并测量服务器到伪装目标的 RTT。.

    `?deep=1` 换成深度体检: 起一个临时客户端, 真的从每个节点穿一次外网
    (Xray 节点走临时 Xray 客户端, Hysteria 2 走 `hysteria ping`)。
    浅探测只能证明端口在监听 —— Reality 认证失败时服务端会回落到真实伪装站点,
    裸 TLS 握手照样成功 (这就是"面板全绿但节点不通"的来源), 因此排查问题应当
    用 deep=1。.
    .
    """
    with config.locked():
        state = load_state()
        if not _require_auth(state, request):
            return _err("未登录", 401)

    if node and node not in NODE_IDS and not services.chain_entry(state, node):
        return _err("节点不存在", 404)
    probe_keys = ("nodes", "ports", "domain", "uuid", "reality", "xhttp", "cert",
                  "trojan_password", "hysteria_password", "hysteria_ports", "advanced")
    def selected_revision(snapshot: Any) -> Any:  # noqa: ANN401
        """selected_revision。."""
        shape = [snapshot.get(k) for k in probe_keys] + [chain.routing_fingerprint(snapshot)]
        return hashlib.sha256(json.dumps(shape, sort_keys=True).encode()).hexdigest()
    tested_revision = selected_revision(state) if node else ""
    want_deep = bool(deep)
    now = time.time()
    ttl = 20 if want_deep else 3
    # 缓存不能跨状态变更: 刚关掉一个节点就点测速, 命中 20s 内的旧结果会显示
    # "这个节点还在" —— 用 updated_at 当指纹, 任何写操作都会让旧结果立即作废。
    key = f"{'deep' if want_deep else 'fast'}:{int(state.get('updated_at') or 0)}:{node}:{tested_revision}"
    with _PROBE_LOCK:
        for stale in [k for k in _PROBE_CACHE if k != key]:
            _PROBE_CACHE.pop(stale, None)
        entry = _PROBE_CACHE.get(key)
        if entry and not force and now - entry["at"] < ttl:
            return entry["body"]

    if node:
        # A scoped check never starts clients for unrelated routes or probes the
        # camouflage target separately. Hysteria 2 deep checks run `hysteria ping`
        # inside deep_probe_node; genuinely unsupported nodes stay unknown.
        try:
            result = (services.deep_probe_node(state, node) if want_deep
                      else services.probe_node(state, node))
        except Exception as exc:  # A failed diagnostic must not become an opaque 500.  # noqa: BLE001
            result = {"node": node, "ok": False, "kind": "deep" if want_deep else "?",
                      "ms": None, "detail": f"探测异常: {exc}"}
        with config.locked():
            current = load_state()
            if not _require_auth(current, request):
                return _err("未登录", 401)
            if selected_revision(current) != tested_revision:
                return _err("检查期间配置已变化，结果已丢弃，请重新检查", 409)  # noqa: RUF001
        body: dict = {"checked_at": int(time.time()), "chain_revision": chain.routing_fingerprint(state),
                "nodes": [result], "deep": want_deep, "scope": node}
    else:
        body = services.probe_all(state, deep=want_deep)
    for result in body["nodes"]:
        node_id, kind = result["node"], result["kind"]
        result["scope"] = ("panel-protocol" if kind == "deep" else "server-listener"
                           if kind == "udp" else "panel-connectivity")
        result["address_family"] = (
            "IPv4" if kind in ("tcp", "tls") or
            (kind == "deep" and node_id not in ("vless-ws", "trojan"))
            else None
        )
    if not node:
        # 持久化面板侧全量探测 (P4): 刷新页面后诊断卡回显上次探测与时间。
        # 单节点复检 (node=...) 不覆盖 —— 局部复查不代表全量状态。
        # mutate_state 锁内重读最新 state, 避免覆盖并发写。
        config.mutate_state(lambda st: st.update(last_panel_probe=body))
    with _PROBE_LOCK:
        _PROBE_CACHE[key] = {"at": time.time(), "body": body}
    return body

@router.get("/api/probe/unlock")
def probe_unlock(request: Request, force: int = 0) -> Any:  # noqa: ANN401
    """AI / 流媒体解锁状态与出口 IP 纯净度检测。."""
    with config.locked():
        state = load_state()
        if not _require_auth(state, request):
            return _err("未登录", 401)
    return services.unlock_probe(force=bool(force))

@router.get("/api/reality/candidates")
def reality_candidates(request: Request) -> Any:  # noqa: ANN401
    """探测候选 Reality 伪装目标池的连通性、延迟与证书体积 (<=8KB 为安全)。."""
    with config.locked():
        state = load_state()
        if not _require_auth(state, request):
            return _err("未登录", 401)
    return {"candidates": services.candidate_reality_targets()}

class RealityAutoDestIn(BaseModel):  # noqa: D101
    server_name: str | None = None
    dest: str | None = None


def _valid_reality_manual_target(server_name: str, dest: str) -> str:  # noqa: PLR0911
    """P1-07: 校验手工传入的 Reality server_name 与 dest (host:port), 拒绝内网与非法格式。."""
    if not server_name or not _DOMAIN_RE.match(server_name) or server_name == "localhost":
        return "server_name 必须是合法公网域名"
    if ":" not in dest or any(ch.isspace() for ch in dest):
        return "dest 必须是 host:port 格式"
    host_raw, port_raw = dest.rsplit(":", 1)
    host = host_raw.strip().strip("[]").lower()
    if not host or host == "localhost":
        return "dest 主机名不合法"
    try:
        port = int(port_raw)
    except ValueError:
        return "dest 端口必须是整数"
    if not 1 <= port <= 65535:  # noqa: PLR2004
        return "dest 端口超出范围 (1-65535)"
    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        addr = None
    if addr is not None:
        if (
            addr.is_private
            or addr.is_loopback
            or addr.is_link_local
            or addr.is_multicast
            or addr.is_reserved
            or addr.is_unspecified
        ):
            return "dest 禁止指向内网或保留地址"
    elif not _DOMAIN_RE.match(host):
        return "dest 主机名必须是合法域名或公网 IP"
    return ""


@router.post("/api/reality/auto-dest")
def reality_auto_dest(payload: RealityAutoDestIn, request: Request) -> Any:  # noqa: ANN401
    """自动优选或切换 Reality 伪装目标, 并自动触发配置重载与自愈。."""
    with config.locked():
        state = load_state()
        if not _require_auth(state, request):
            return _err("未登录", 401)

    if payload.server_name is not None or payload.dest is not None:
        server_name = str(payload.server_name or "").strip().lower()
        dest = str(payload.dest or "").strip()
        err_msg = _valid_reality_manual_target(server_name, dest)
        if err_msg:
            return _err(err_msg, 400)
    else:
        # P1-07: 公网探针在 config.locked() 之外执行, 避免阻塞全站 API
        candidates = services.candidate_reality_targets()
        avail = [c for c in candidates if c.get("ok") and c.get("cert_safe")]
        if not avail:
            return _err("未能找到符合安全要求 (证书<=8KB 且连通) 的可用候选伪装目标", 502)
        best = avail[0]
        server_name = best["server_name"]
        dest = best["dest"]

    with config.locked():
        state = load_state()
        if not _require_auth(state, request):
            return _err("未登录", 401)
        state["reality"]["server_name"] = server_name
        state["reality"]["dest"] = dest
        # P1-07: 审计记录必须在 save_state() 之前写入, 否则落盘后丢失
        config.audit(state, "settings", f"优选伪装: {server_name} ({dest})", actor=_client_ip(request),
                     detail_code="masking_prefer",
                     detail_params={"server_name": server_name, "dest": dest})
        save_state(state)

    # P1-07: 经 _reapply() 走 _APPLY_RUN_LOCK 串行化, 防止并发配置踩踏
    steps = _reapply(state, request)
    return {
        "ok": True,
        "server_name": server_name,
        "dest": dest,
        "steps": steps,
    }



# ---------------------------------------------------------------- GeoIP 数据

#: 同一时间只允许一个下载任务 (几十 MB, 不做并发); 与后台自动更新线程共用
#: 同一把锁 (定义在 geodata, 避免两条路径同时改写 geo 目录与 state 快照)
_GEO_UPDATE_LOCK = geodata.UPDATE_LOCK


def _geo_steps(detail: str) -> list[dict]:
    """GeoIP 下载这一步本身, 塞进落地步骤列表里 (和改配置共用同一套展示)。."""
    return [{"name": "核对并更新 GeoIP 数据", "ok": True, "detail": detail, "ms": 0}]

def _run_geo_job(job_id: str, actor: str, force: bool = False) -> None:  # noqa: FBT001, FBT002
    """后台线程: 下载 → 校验 → 重新落地配置, 全程把进度写进任务表。.

    为什么不能同步等: 28 MB 从镜像拉下来, 国内线路可能几十秒到几分钟; 而且
    数据变了要重启 Xray —— 走本机链路访问面板的浏览器会把这条请求掐断, 用户
    看到的就是"点了半天没反应, 然后好像失败了"。改成立刻回执 + 轮询后, 进度
    是一直可见的, 请求也早就返回了 (和 v2.6.9 改配置那条闭环同一个理由)。.
    .
    """
    steps: list[dict] = []
    error = ""
    dl_total = len(geodata.SOURCES) + 1               # 两个文件 + 一次校验
    total = dl_total + len(apply.STEP_NAMES)
    try:
        with config.locked():
            state = load_state()
        ok, detail, _info = geodata.update(
            state,
            progress=lambda index, _total, name: _job_update(
                job_id, index=index, total=total, current=name,
            ),
            force=force,
        )
        def _merge(fresh: dict) -> None:
            # 下载在锁外跑了好一会儿, 期间用户可能改过开关 —— 只并回下载写过的字段
            geodata.merge_result(fresh, state, ok)
            config.audit(
                fresh,
                "geodata_update" if ok else "geodata_update_failed",
                detail[:190],
                actor=actor,
            )

        config.mutate_state(_merge)
        if ok:
            with _APPLY_RUN_LOCK:
                with config.locked():
                    fresh = load_state()
                steps = _geo_steps(detail) + apply.reapply(
                    fresh,
                    progress=lambda index, _total, name: _job_update(
                        job_id, index=dl_total + index + 1, total=total, current=name,
                    ),
                )
        else:
            steps = _geo_steps(detail)
            steps[0]["ok"] = False
            error = detail
        config.mutate_state(lambda st: st.update(steps=steps))
    except Exception as exc:  # noqa: BLE001 — 后台任务不能把异常吞成"静默失败"
        error = f"{type(exc).__name__}: {exc}"
        steps = steps or [{"name": "核对并更新 GeoIP 数据", "ok": False, "detail": error, "ms": 0}]
        # 意外异常 (不是 update 自己 return False 的那种失败) 走不到上面的存档路径,
        # 但失败原因一样要落地: 否则 toast 闪 2.4 秒之后, 卡片上只剩"数据未下载",
        # 用户完全不知道发生了什么。用户的 "OSError: [Errno 18] Invalid
        # cross-device link" 就属于这一类 —— 它没被记进 state, 所以面板上查不到。
        try:
            def _record(broken: dict) -> None:
                geo = broken.setdefault("geodata", {})
                geo["last_attempt"] = int(time.time())
                geo["last_error"] = error[:300]
                config.audit(broken, "geodata_update_failed", error[:190], actor=actor)

            config.mutate_state(_record)
        except Exception:  # noqa: BLE001, S110 — 连原因都存不下来时, 也不能再炸一次
            pass
    finally:
        _GEO_UPDATE_LOCK.release()
    _finish_job(job_id, steps, error)

def _geodata_update_sync(state: dict, request: Request, force: bool = False) -> dict:  # noqa: FBT001, FBT002
    """同步落地 (ZP_APPLY_ASYNC=0, 测试 / 本地排查用) —— 行为与以前一致。."""
    ok, detail, _info = geodata.update(state, force=force)
    with config.locked():
        fresh = load_state()
        geodata.merge_result(fresh, state, ok)
        config.audit(
            fresh,
            "geodata_update" if ok else "geodata_update_failed",
            detail[:190],
            actor=_client_ip(request),
        )
        save_state(fresh)
        body = _dashboard_body(fresh, request)
        if ok:
            body["steps"] = _reapply(fresh, request)
    body["ok"] = ok
    body["detail"] = detail
    return body

@router.post("/api/geodata/update")
def geodata_update(request: Request, force: int = 0) -> Any:  # noqa: ANN401
    """核对上游 → 有变化才下载 GeoIP + GeoSite 数据, 然后重新生成配置并热重载。.

    `?force=1` 跳过"内容一致就不下"的短路, 强制重新下载 (数据被怀疑损坏时的兜底)。.
    .
    """
    want_force = bool(force)
    with config.locked():
        state = load_state()
        if not _require_auth(state, request):
            return _err("未登录", 401)
        if _apply_async_enabled():
            running = _running_job(request, kind="geodata")
            if running is not None:
                # 已经在跑就直接把那个任务还给前端, 让它接着轮询同一个进度条,
                # 而不是弹一句"已有任务在进行中"让用户再猜一次
                body = _dashboard_body(state, request)
                body["ok"] = True
                body["detail"] = "已有更新任务在进行中"
                body["steps"] = []
                body["job"] = running
                return body

    if not _GEO_UPDATE_LOCK.acquire(blocking=False):
        # 两条路径会撞上这把锁: 后台自动更新线程 (面板启动 90s 后按 6 小时检查一次,
        # 数据过期时下载), 以及上一次还没跑完的手动任务。但"上一次手动任务"前面已经
        # 被 _running_job 接管了, 所以走到这里基本是自动更新 —— 这不是失败, 等它跑完
        # 再点就行, 提示要写成"等一下", 别让用户以为按钮坏了。
        return _err("GeoIP 数据正在更新中 (后台自动更新或上一次任务还没结束), 请稍等再点", 409)
    if not _apply_async_enabled():
        try:
            return _geodata_update_sync(state, request, force=want_force)
        finally:
            _GEO_UPDATE_LOCK.release()

    total = len(geodata.SOURCES) + 1 + len(apply.STEP_NAMES)
    job_id, job = _new_job(request, total, "准备下载", kind="geodata")
    # 任务线程负责在结束时释放 _GEO_UPDATE_LOCK (下载不能占着配置锁)
    try:
        threading.Thread(
            target=_run_geo_job,
            args=(job_id, _client_ip(request), want_force),
            name=f"zp-geo-{job_id}",
            daemon=True,
        ).start()
    except Exception as exc:
        _GEO_UPDATE_LOCK.release()   # 线程没起来就别把锁留着 (否则再也下不了)
        _finish_job(job_id, [], f"任务启动失败: {exc}")  # A2-3 不留永久 running
        raise
    body = _dashboard_body(state, request)
    body["ok"] = True
    body["detail"] = "已开始下载"
    body["steps"] = []
    body["job"] = _job_snapshot(job)
    return body

@router.get("/api/geodata/check")
def geodata_check(request: Request) -> Any:  # noqa: ANN401
    """核对本地 Geo 数据与上游当前版本 (只下两个几十字节的校验值)。.

    「我这份数据到底是不是最新的」以前答不上来: dat 文件里没有版本号, 一天一版
    的更新在体积上也看不出来。这里拿仓库随数据集发布的 `<文件>.sha256sum` 和本地
    文件的 sha256 比一次, 外加 release 分支最新提交的日期 / sha 作为人类可读版本,
    结果落进 state, 面板卡片直接显示。

    刻意**不加下载锁**: 一次核对只读几个 KB, 没理由让用户在一个跑着的下载后面排队。
    数据文件是原子替换的, 读到的要么是旧的完整文件, 要么是新的完整文件。.
    .
    """
    with config.locked():
        state = load_state()
        if not _require_auth(state, request):
            return _err("未登录", 401)
    report = geodata.check_remote()
    _ok, build_info = geodata.dataset_info()
    with config.locked():
        fresh = load_state()
        # 下载期间用户可能动过开关 —— record_check 只写版本相关的字段, 不碰用户设置
        geodata.record_check(fresh, report, build_info or None)
        save_state(fresh)
        geo = geodata.status(fresh)
    return {
        "ok": True,
        "geo": geo,
        "up_to_date": geo.get("up_to_date"),
        "detail": report.get("error", ""),
    }

@router.post("/api/geodata/force-check")
def geodata_force_check(request: Request) -> Any:  # noqa: ANN401
    """强制刷新 Geo 数据版本检查 (绕过 CDN 缓存 TTL)。.

    国内 jsdelivr CDN 对 @release 分支缓存极长, 面板 `status()` 的 600s TTL
    可能拉到的还是旧版本号 —— 用户会看到"已是最新"但实际数据已过期。这个接口
    直接调用 `remote_version()` 绕过缓存, 返回最新版号和来源, 供面板"检查更新"
    按钮使用。

    同时也会更新 `update` 模块的缓存, 所以下一次 `status()` 调用不会再出网。.
    .
    """
    with config.locked():
        state = load_state()
        if not _require_auth(state, request):
            return _err("未登录", 401)

    # A2-2: 真正强制核对 Geo 上游 (此前误调面板版本 update.status)
    report = geodata.check_remote()
    _ok, build_info = geodata.dataset_info()
    with config.locked():
        fresh = load_state()
        geodata.record_check(fresh, report, build_info or None)
        save_state(fresh)
        geo_status = geodata.status(fresh)
    update_status = update.status(force=True)
    return {
        **update_status,
        "geo": geo_status,
    }
