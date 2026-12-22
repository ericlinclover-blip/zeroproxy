"""面板主路由: setup / 登录 / 仪表盘 / 节点 / 续期 / 诊断 / 备份 / 域名 / geodata / 订阅 / 二维码。."""  # noqa: CPY001.
from typing import Any

from .common import *  # noqa: F403


@router.post("/api/setup")
def setup(payload: SetupIn, request: Request) -> Any:  # noqa: ANN401, C901, D401, PLR0911, PLR0912, PLR0915, RUF100
    """setup。."""  # noqa: D401
    domain = payload.domain.strip().lower().rstrip(".")
    username = payload.username.strip()
    password = payload.password

    if not domain:
        return _err("请输入域名")
    if not (_DOMAIN_RE.match(domain) or _is_ip(domain)):
        return _err("域名格式无效 (示例: proxy.example.com)")
    try:   # 与「面板设置」/ 终端 z 命令共用同一份校验 (见 account.py)
        username = account.validate_username(username)
        account.validate_password(password)
    except ValueError as exc:
        return _err(str(exc))

    if not _SETUP_GATE.acquire(blocking=False):
        return _err("初始化正在进行, 请等待当前任务完成", 409)

    try:
        expected = config.bootstrap_token()
        provided = (payload.token or request.headers.get("x-zp-token", "")).strip()
        if expected and not hmac.compare_digest(provided, expected):
            return _err("引导令牌无效: 请使用安装完成时终端打印的带 ?token= 的链接打开面板", 403)

        # 只在读取初始状态时短暂持锁; 证书申请和服务重启都在锁外。
        with config.locked():
            state = load_state()
            # 已初始化 → 409 (第二次 setup 的正常拒绝路径, 先于下面的痕迹门禁)
            if state["configured"]:
                return _err("已完成配置, 请使用「重新应用」更新", 409)
            state_before = copy.deepcopy(state)

        # P2-4: 没有引导令牌时不能再无条件放行。引导令牌在初始化成功那一刻就被删除,
        # 所以"令牌为空 + 机器上已有初始化痕迹"只可能是 state.json 被删/坏之后的重放:
        # 这时放行等于让第一个打开面板的人设置新管理员。
        if not expected:
            traces = config.initialization_traces()
            if traces:
                return _err(
                    "这台面板已有初始化痕迹 ("
                    + ", ".join(traces[:3])
                    + ")，但没有可用的引导令牌，拒绝重新初始化。"
                    "请修复/恢复 data/state.json 后重启面板; 确需重新初始化请先手动清空 "
                    "ZP_HOME 下的状态与配置并重启。",
                    403,
                )

        steps = _steps_recorder()

        def abort(message: str) -> JSONResponse:
            """abort。."""
            return JSONResponse(
                {"error": message, "steps": steps, "retryable": True},
                status_code=500,
            )

        def step_keys(current: Any, t: Any=0) -> Any:  # noqa: ANN401, ARG001
            # 1. 密钥材料: VLESS UUID 派生 / Reality X25519 密钥对 / 订阅令牌
            """step_keys。."""
            reality = current["reality"]
            if not crypto.reality_key_valid(reality["private_key"], reality["public_key"]):
                reality["private_key"], reality["public_key"], reality["short_id"] = crypto.new_reality_keys()
            # 随机 UUID: 与管理员口令**无关** (口令不能进任何会发给客户端的字段,
            # 以前这里是 derive_uuid(username, password) —— UUID 会随每条订阅链接外发)
            current["uuid"] = current["uuid"] or crypto.new_vless_uuid()
            current["subscription_token"] = current["subscription_token"] or crypto.new_token()
            current["admin"] = {"username": username, "password_hash": crypto.hash_password(password)}
            return True, "UUID / Reality 密钥对 / 订阅令牌 就绪"

        def prepare_state(current: Any, t: Any=0) -> Any:  # noqa: ANN401, ARG001
            """prepare_state。."""
            current.update(
                {
                    "domain": domain,
                    "trojan_password": secrets.token_hex(16),
                    "hysteria_password": secrets.token_hex(16),
                    "created_at": current["created_at"] or int(time.time()),
                },
            )
            return True, "已在内存中准备, 证书成功后再提交"

        def commit_state(current: Any, t: Any=0) -> Any:  # noqa: ANN401, ARG001
            """commit_state。."""
            with config.locked():
                fresh = load_state()
                if fresh["configured"]:
                    msg = "初始化状态已被另一进程提交"
                    raise RuntimeError(msg)
                current["configured"] = True
                save_state(current)
            return True, "已持久化"

        request_host = request.url.hostname or ""

        if not _add_step(steps, "生成密钥材料", step_keys, state):
            return abort(f"密钥生成失败: {steps[-1]['detail']}")
        _add_step(steps, "准备面板状态", prepare_state, state)
        _add_step(
            steps,
            "生成 Hysteria 2 证书",
            lambda current, t=0: services.generate_hysteria_cert(current["domain"]),  # noqa: ARG005
            state,
        )
        _add_step(steps, "预置自签证书 (引导 nginx)", _ensure_cert, state)

        # 证书申请前只切到“初始化入口”: 80 端口继续反代面板, 同时为待签发域名
        # 提供 ACME webroot。不能提前生成需要正式证书的 443 配置。
        _add_step(
            steps,
            "生成 Nginx 初始化入口 (80 ACME + 面板)",
            lambda current, t=0: apply.gen_setup_nginx(current, [request_host], timeout=t),
            state,
            timeout=60,
        )
        _add_step(steps, "重载 Nginx", _reload_nginx, state, timeout=60)
        bootstrap_ready = all(step["ok"] for step in steps[2:6])
        if not bootstrap_ready:
            failed: dict = apply.failures(steps)[0]
            return abort(f"初始化入口未就绪: {failed['name']} — {failed['detail']}")

        _add_step(steps, "申请 SSL 证书", _install_cert, state, timeout=360)
        if not steps[-1]["ok"]:
            return abort(f"申请 SSL 证书失败: {steps[-1]['detail']}")

        _add_step(steps, "生成 Xray 配置", apply.gen_xray, state)
        if not steps[-1]["ok"]:
            return abort(f"生成 Xray 配置失败: {steps[-1]['detail']}")
        _add_step(steps, "生成 Hysteria 2 配置", apply.gen_hysteria, state)
        if not steps[-1]["ok"]:
            return abort(f"生成 Hysteria 2 配置失败: {steps[-1]['detail']}")

        _add_step(steps, "提交面板状态", commit_state, state)
        if not steps[-1]["ok"]:
            return abort(f"提交面板状态失败: {steps[-1]['detail']}")

        _add_step(steps, "生成正式 Nginx 配置", apply.gen_nginx, state)
        if not steps[-1]["ok"]:
            # 正式配置写坏了时把状态与初始化入口恢复, 保证同一令牌还能重试。
            with config.locked():
                save_state(state_before)
            recovered, recovery_detail = apply.gen_setup_nginx(state, [request_host], timeout=30)
            if recovered:
                _reload_nginx(state)
            return abort(
                f"生成正式 Nginx 配置失败: {steps[-1]['detail']}; "
                f"初始化入口恢复: {'成功' if recovered else recovery_detail}",
            )

        _add_step(steps, "启动/重载服务", apply.restart_services, state, timeout=180)
        _add_step(steps, "验证端口监听", apply.verify_listeners, state, timeout=12)

        _clean_sessions(state)
        failed_all = apply.failures(steps)
        config.audit(
            state,
            "setup",
            f"domain={domain}" + (f" · {len(failed_all)} 步失败: {failed_all[0]['name']}" if failed_all else ""),
            actor=username,
        )
        state["steps"] = steps
        apply.record_runtime(state, steps)
        save_state(state)
        body = _dashboard_body(state, request)
        body["steps"] = steps
        # 步骤结果不回吞: 前端据此显示红色告警, 而不是"全绿但节点不通"
        body["ok"] = not failed_all
        body["warning"] = (
            f"{failed_all[0]['name']}: {failed_all[0]['detail']}" if failed_all else ""
        )
        # 初始化是在 IP 页面 (自签证书) 上做的: 真证书到手且域名可达时, 前端会把
        # 用户直接送到域名面板, 而不是让他继续对着"不安全"的地址用
        body["redirect"] = _post_setup_redirect(state, request)
        response = JSONResponse(body)
        _issue_session(state, request, response)
        save_state(state)
        # 初始化完成后不再接受第二次 setup: 作废引导令牌
        config.clear_bootstrap_token()
        return response
    finally:
        _SETUP_GATE.release()



# ---------------------------------------------------------------- 认证

class LoginIn(BaseModel):
    username: str
    password: str
    totp_code: str = ""

@router.post("/api/login")
def login(payload: LoginIn, request: Request) -> Any:  # noqa: ANN401, C901
    """login。."""
    ip = _client_ip(request)
    # 限流分桶用独立的 key: 回环连接忽略 X-Real-IP, 伪造头换桶这条路就没了 (P3-12)
    bucket = _login_rate_limit_key(request)
    with config.locked():
        state = load_state()
        if not state["configured"]:
            return _err("系统尚未初始化", 409)

        wait = _login_blocked_for(state, bucket)
        if wait:
            response = _err(f"登录尝试过多, 请 {wait} 秒后重试", 429)
            response.headers["Retry-After"] = str(wait)
            return response

        # 用户名错也要跑一次 PBKDF2 (P3-12): 先短路用户名会让"正确用户名"的响应
        # 明显更慢, 成了可枚举信号。两个判断都做, 再合并结论。
        # compare_digest 对 str 只接受 ASCII; 用户名/输入可能是任意 UTF-8 (例如中文),
        # 先编码成 bytes 再比, 避免一个非 ASCII 用户名把登录打成 500。
        user_ok = hmac.compare_digest(
            payload.username.encode("utf-8", "surrogatepass"),
            str(state["admin"]["username"] or "").encode("utf-8", "surrogatepass"),
        )
        pass_ok = crypto.verify_password(
            payload.password, state["admin"]["password_hash"],
        )
        if not (user_ok and pass_ok):
            block = _login_failed(state, bucket)
            config.audit(state, "login_failed", f"user={payload.username[:32]}", actor=ip)
            save_state(state)
            response = _err("用户名或密码错误", 401)
            if block:
                response.headers["Retry-After"] = str(block)
            return response

        # 开启 TOTP 两步验证时: 账号密码验证通过后才提示需要验证码 (密码错时不泄露 2FA 状态)
        totp_method = ""
        if totp.enabled(state):
            supplied = (payload.totp_code or "").strip()
            if not supplied:
                return JSONResponse(
                    {"error": "请输入两步验证码或恢复码", "totp_required": True},
                    status_code=401,
                )
            ok_2fa, totp_method = totp.verify_login(state, supplied)
            if not ok_2fa:
                block = _login_failed(state, bucket)
                config.audit(state, "login_totp_failed", f"user={payload.username[:32]}", actor=ip)
                save_state(state)
                response = JSONResponse(
                    {"error": "两步验证码或恢复码无效", "totp_required": True},
                    status_code=401,
                )
                if block:
                    response.headers["Retry-After"] = str(block)
                return response

        # 老参数算出的密码哈希在登录成功后顺手升级到当前 PBKDF2 迭代轮数
        if crypto.password_needs_rehash(state["admin"]["password_hash"]):
            state["admin"]["password_hash"] = crypto.hash_password(payload.password)

        _login_succeeded(state, bucket)
        _clean_sessions(state)
        response = JSONResponse({"ok": True})
        _issue_session(state, request, response)
        detail = ""
        if totp_method == "recovery":
            left = totp.public_view(state)["recovery_remaining"]
            detail = f"2fa=recovery (剩余恢复码 {left} 组)"
        elif totp_method == "totp":
            detail = "2fa=totp"
        config.audit(state, "login", detail, actor=f"{payload.username}@{ip}")
        save_state(state)
    return response

@router.post("/api/logout")
def logout(request: Request) -> Any:  # noqa: ANN401
    """logout。."""
    with config.locked():
        state = load_state()
        token = _session_of(state, request)
        if token:
            state["sessions"].pop(token, None)
            config.audit(state, "logout", actor=_client_ip(request))
            save_state(state)
    response = JSONResponse({"ok": True})
    response.delete_cookie(SESSION_COOKIE)
    return response

@router.post("/api/logout-all")
def logout_all(request: Request) -> Any:  # noqa: ANN401
    """logout_all。."""
    with config.locked():
        state = load_state()
        if not _require_auth(state, request):
            return _err("未登录", 401)
        count = len(state.get("sessions", {}))
        state["sessions"] = {}
        config.audit(state, "logout_all", f"cleared={count}", actor=_client_ip(request))
        save_state(state)
    response = JSONResponse({"ok": True, "cleared": count})
    response.delete_cookie(SESSION_COOKIE)
    return response



# ---------------------------------------------------------------- 仪表盘

def _port_for(state: dict, node_id: str) -> int:
    """节点对外端口: vless-ws 固定走 nginx 443, 其余取配置端口。.

    取不到就返回 0 而不是抛 KeyError: 这个函数给仪表盘画卡片用, 一个未知的
    节点 id (前端缓存了旧 id / state.json 被外部改坏) 不该让整个
    `/api/dashboard` 变成 500 —— 面板上少一个端口号, 胜过整页打不开。.
    .
    """
    entry = share_links.chain_entry_of(state, node_id)
    if entry is not None:
        try:
            return int(entry.get("local_port") or 0)
        except (TypeError, ValueError):
            return 0
    if node_id == "vless-ws":
        return 443
    meta = NODE_BY_ID.get(node_id)
    ports = state.get("ports") or {}
    if not isinstance(meta, dict):
        return 0
    try:
        return int(ports.get(meta.get("port_key") or "", 0) or 0)
    except (TypeError, ValueError):
        return 0

def _served_state(state: dict) -> dict | None:
    """Configuration that is actually running, or None if that cannot be confirmed."""
    try:
        return apply.subscription_state(state)
    except apply.SubscriptionUnavailableError:
        return None


def _node_view(state: dict, traffic: dict | None, states: dict | None = None) -> list[dict]:
    served = _served_state(state)
    view = served if served is not None else state
    nodes = view.get("nodes", {})
    links = share_links.share_links(view) if served is not None else {}
    if states is None:
        states = {name: services.service_state(name) for name in ("xray", "hysteria2", "nginx")}
    by_node = (traffic or {}).get("by_node", {})
    out = []
    for meta in NODES:
        nid = meta["id"]
        enabled = bool(nodes.get(nid, True))
        note = None
        if nid == "trojan" and enabled and not xray_config.cert_usable(view):
            note = "待证书: 证书未就绪, 入站未生效"
        out.append(
            {
                **meta,
                "enabled": enabled,
                "host": view["domain"],
                "port": _port_for(view, nid),
                "editable_port": nid != "vless-ws",
                "service_state": states.get(meta["service"], "unknown"),
                "share_link": links.get(nid) if enabled else None,
                "note": note,
                "qr_url": f"/api/nodes/{nid}/qr" if enabled else None,
                "traffic": by_node.get(nid, {"uplink": 0, "downlink": 0}) if traffic else None,
            },
        )
    # 链式中转节点 (客户端连本机, 出网走落地端) —— 对面板就是"多了一张普通节点卡"
    for entry in (view.get("chain") or {}).get("entries") or []:
        nid = f"chain-{entry['id']}"
        enabled = bool(entry.get("enabled", True))
        probe = entry.get("last_probe") or {}
        label = (entry.get("label") or "").strip() or entry.get("host", "")
        out.append(
            {
                "id": nid,
                "name": f"链式 · {label}",
                "protocol": "VLESS",
                "transport": "链式中转 (TCP + Vision)",
                "security": f"经落地 {entry.get('host')}:{entry.get('port')}",
                "service": "xray",
                "desc": (
                    f"客户端连本机 {view['domain']}:{entry.get('local_port')}, "
                    f"出口 IP 是落地服务器 {entry.get('host')}"
                    + (" · 已设为默认出口 (本机四类 Xray 节点改走它)" if entry.get("default_out") else "")
                ),
                "chain": True,
                "via": f"{entry.get('host')}:{entry.get('port')}",
                "default_out": bool(entry.get("default_out")),
                "last_probe": probe,
                "enabled": enabled,
                "host": view["domain"],
                "port": int(entry.get("local_port") or 0),
                "editable_port": False,
                "service_state": states.get("xray", "unknown"),
                "share_link": links.get(nid) if enabled else None,
                "note": None,
                "qr_url": f"/api/nodes/{nid}/qr" if enabled else None,
                "traffic": by_node.get(nid, {"uplink": 0, "downlink": 0}) if traffic else None,
            },
        )
    return out

def _cert_view(state: dict) -> dict:
    cert = state["cert"]
    # 磁盘是权威来源: certbot.timer 自动续期只写磁盘、不写 state["cert"]["not_after"],
    # 若只信 state, 续期后仪表盘仍显示旧到期日, 用户会以为续期没生效。
    not_after = cert.get("not_after") or 0
    cert_file = cert.get("cert_file") or ""
    if cert.get("type") == "letsencrypt" and cert_file and os.path.isfile(cert_file):
        disk_not_after = services._cert_not_after(cert_file)  # noqa: SLF001
        if disk_not_after:
            not_after = disk_not_after
    days_left = max(0, int((not_after - time.time()) // 86400)) if not_after else 0
    return {
        **cert,
        "not_after": not_after,
        "days_left": days_left,
        # ≤7 天前端红条 + 提示立即续期; ≤14 天后台自动强制续期接管。
        "warning": bool(cert.get("type") == "letsencrypt" and not_after and days_left <= services.CERT_WARN_DAYS),
        "auto_renew_days": services.CERT_AUTO_RENEW_DAYS,
    }

def _post_setup_redirect(state: dict, request: Request) -> dict:
    """初始化完成后, 要不要把用户直接送到"真证书 + 域名"的面板。.

    必须两个条件都成立才敢跳: 证书是 Let's Encrypt 签的, 并且从本机按浏览器的方式
    访问 `https://<域名>/panel/api/info` 真的能通 (DNS 已解析 + nginx 已挂真证书)。
    否则跳过去只会把用户扔到一个打不开或证书报错的页面 —— 那还不如留在 IP 页面并说清
    原因。用户是在 IP 页面上初始化的, 所以这一步是"从自签兜底切到正式入口"的唯一机会。.
    .
    """
    domain = (state.get("domain") or "").strip()
    url = share_links.panel_base_url(request, state)
    # 80 端口在配置完成后只提供 ACME 与跳转。从 IP 引导时，可以给出原 IP 的  # noqa: RUF003
    # 备用面板地址。域名受 HSTS 约束，未通过验证时不能把它当成自签备用入口。  # noqa: RUF003
    fwd_proto = request.headers.get("x-forwarded-proto", "").split(",")[0].strip().lower()
    scheme = fwd_proto or request.url.scheme
    host = request.url.hostname or ""
    secure_url = ""
    if services.is_prod() and scheme == "http" and request.url.port in (None, 80) and _is_ip(host):
        address = f"[{host}]" if ":" in host else host
        secure_url = f"https://{address}:{config.PANEL_PORT}/"
    if not services.is_domain(domain):
        return {"ready": False, "url": url, "secure_url": secure_url,
                "reason": "填写的是 IP, 没有域名面板可切"}
    if state.get("cert", {}).get("type") != "letsencrypt":
        return {"ready": False, "url": url, "secure_url": secure_url,
                "reason": "证书不是 Let's Encrypt (域名可能还没解析到本机, 或 80 端口被挡)"}
    ok, detail = services.probe_public_panel(domain, 443)
    return {"ready": ok, "url": url, "secure_url": secure_url, "reason": detail}

def _chain_exit_pin(state: dict) -> str:
    """本机作为落地端时 QUIC 证书的当前指纹 (chain-quic 提供; 没有就返回空串)。."""
    fn = getattr(chain, "current_exit_pin", None)
    if not callable(fn):
        return ""
    try:
        return str(fn(state) or "").strip().lower()
    except Exception:  # noqa: BLE001 — 自检项坏掉不能把整个仪表盘打成 500
        return ""

def _chain_view(state: dict) -> dict:
    """链式代理卡片的数据: 本机作为落地端的配对码 + 已连接的中转条目。.

    QUIC 证书固定 (P1-1 / P2-7) 的三个视图字段, 字段名是前端契约:
      * `entries[].pin_ok`      —— 这条链路有没有可用的对端证书指纹;
      * `entries[].needs_repair` —— 需要重新配对 (旧 v2 码 / 缺少有效指纹);
      * 顶层 `exit_pin`         —— 本机落地端证书当前指纹 (没开落地端 QUIC 时为空);
      * 顶层 `pin_mismatch`     —— 兼容字段，固定为 False；不使用本机证书推断远端身份。 # noqa: RUF002.
    .
    """
    exit_pin = _chain_exit_pin(state)
    chain_cfg = state.get("chain") or {}
    exit_cfg = chain_cfg.get("exit") or {}
    code = chain.exit_code(state)
    procs = chain_quic.status(state)
    entry_service = services.service_state("xray")
    entries = []
    pin_mismatch = False
    for entry in chain_cfg.get("entries") or []:
        probe = entry.get("last_probe") or {}
        transport = entry.get("transport") or "reality"
        pin = str(entry.get("hy_cert_sha256") or "").strip().lower()
        # A saved pin identifies the remote peer, not this machine's certificate.
        pin_ok = transport != "hysteria2" or bool(re.fullmatch(r"[0-9a-f]{64}", pin))
        entries.append(
            {
                "id": entry.get("id", ""),
                "node_id": f"chain-{entry.get('id', '')}",
                "service_state": entry_service,
                "label": entry.get("label", ""),
                "host": entry.get("host", ""),
                "port": entry.get("port", 0),
                "local_port": entry.get("local_port", 0),
                "sni": entry.get("sni", ""),
                "transport": transport,
                # QUIC 内层的本地客户端进程活没活 (面板据此把"链路在跑但内层没起来"
                # 这种情况显示出来, 而不是只显示"运行中")
                "hy_ready": (
                    True
                    if transport != "hysteria2"
                    else bool(procs.get(f"entry-{entry.get('id', '')}"))
                ),
                "hy_bw": int(entry.get("hy_bw") or 0),
                "hy_port": int(entry.get("hy_port") or 0),
                "hy_socks_port": int(entry.get("hy_socks_port") or 0),
                "has_quic": bool(entry.get("hy_port") and entry.get("hy_pw")),
                # 证书固定的三项 (前端按这些字段渲染, 名字不可改)  # noqa: ERA001
                "hy_cert_pin": pin,
                "pin_ok": bool(pin_ok),
                "needs_repair": not bool(pin_ok),
                "enabled": bool(entry.get("enabled", True)),
                "default_out": bool(entry.get("default_out")),
                "created_at": int(entry.get("created_at") or 0),
                "last_probe": probe,
                "probe_current": bool(probe.get("config_fingerprint")) and
                    probe.get("config_fingerprint") == chain.probe_fingerprint(entry),
            },
        )
    return {
        "exit": {
            "enabled": bool(exit_cfg.get("enabled")) and bool(exit_cfg.get("uuid")),
            "port": int(exit_cfg.get("port") or chain.DEFAULT_EXIT_PORT),
            "label": exit_cfg.get("label", ""),
            "created_at": int(exit_cfg.get("created_at") or 0),
            "code": code,
            "credential": (exit_cfg.get("uuid") or "")[:8],  # 只给前 8 位, 够用来认"是不是同一份"
            # 内层 QUIC (Hysteria 2) 可选: 给入口端用的 UDP 通道
            "hy_enabled": bool(exit_cfg.get("hy_enabled")),
            "hy_port": int(exit_cfg.get("hy_port") or chain_quic.DEFAULT_PORT),
            "hy_running": bool(procs.get("exit")),
            "hy_available": bool(chain_quic.binary()),
        },
        "entries": entries,
        "probe_revision": chain.routing_fingerprint(state),
        "default_out": next((e["id"] for e in entries if e["default_out"]), ""),
        "failover": xray_config.chain_failover_mode(state),
        # 落地端证书当前指纹 + 是否存在过期指纹 (P2-7)  # noqa: ERA001
        "exit_pin": exit_pin,
        "pin_mismatch": bool(pin_mismatch),
    }

def _system_view(state: dict) -> dict:
    return {
        "xray": {
            "state": services.service_state("xray"),
            "version": services.service_version("xray"),
        },
        "hysteria2": {
            "state": services.service_state("hysteria2"),
            "version": services.service_version("hysteria2"),
        },
        "wireguard": {
            "state": (wireguard.active_service() or "inactive")
            if wireguard.enabled(state)
            else "inactive",
            "mode": str((state.get("wireguard") or {}).get("active_mode") or ""),
        },
        "nginx": {"state": services.service_state("nginx")},
        "server": services.server_info(),
        "prod": services.is_prod(),
    }

def _dash_fingerprint(state: dict) -> str:
    """仪表盘数据的轻量指纹: 节点开关 / 服务状态 / 证书类型 / 链式状态。.
    不含流量数字和更新时间戳 (它们每次都会变, 会阻止进入安静期)。
    前端轮询时对比新旧指纹, 相同则拉长刷新间隔。.
    """
    nodes = state.get("nodes", {})
    node_states = []
    for nid in ("vless-reality", "vless-xhttp", "vless-ws", "trojan", "hysteria2"):
        node_states.append(f"{nid}:{bool(nodes.get(nid, True))}")  # noqa: PERF401

    chain_cfg = state.get("chain") or {}
    entries = chain_cfg.get("entries") or []
    chain_states = [
        f"{e.get('id', '?')}:{bool(e.get('enabled', True))}"
        for e in entries if isinstance(e, dict)
    ]

    exit_cfg = chain_cfg.get("exit") or {}
    exit_state = f"exit:{exit_cfg.get('uuid', '')}:{bool(exit_cfg.get('enabled', True))}"

    # GeoIP 数据 (P3-18): state 里真实的键是 files / updated_at / enabled, 以前读的
    # `geodata.downloaded` 根本不存在 → 恒 False, geo 数据更新后指纹不变, 前端就停在
    # "安静期"不刷新。这里用"每份数据的 sha256 前 12 位 + 更新时间 + 开关"做签名。
    geo = state.get("geodata") or {}
    _geo_files_raw = geo.get("files")
    geo_files = _geo_files_raw if isinstance(_geo_files_raw, dict) else {}
    geo_sig = ",".join(
        f"{name}:{str((geo_files.get(name) or {}).get('sha256') or '')[:12]}"
        for name in sorted(geo_files)
        if isinstance(geo_files.get(name), dict)
    )
    geo_state = f"{bool(geo.get('enabled'))}:{int(geo.get('updated_at') or 0)}:{geo_sig}"

    parts = [
        state.get("domain", ""),
        state.get("hysteria_hopping", False),
        bool((state.get("hysteria_obfs") or {}).get("enabled")),
        xray_config.chain_failover_mode(state),
        bool(state.get("mptcp")),
        str((state.get("xhttp") or {}).get("mode") or "auto"),
        str((state.get("xhttp") or {}).get("xmux") or "off"),
        bool((state.get("xhttp") or {}).get("padding")),
        geo_state,
        (state.get("cert") or {}).get("type", ""),
        totp.enabled(state),
        len(state.get("sessions") or {}),
        str(state.get("subscription_token") or "")[:8],
        *node_states,
        *chain_states,
        exit_state,
    ]
    return "|".join(str(p) for p in parts)

def _dashboard_body(state: dict, request: Request, traffic: dict | None = None) -> dict:
    if traffic is None:
        traffic = services.xray_stats(state)
    sub = share_links.subscription_url(request, state)
    base = share_links.panel_base_url(request, state)
    # 面板首屏要的只有"最近这几条 + 各分类的条数", 更早的走 /api/audit 按需拉
    audit = config.audit_query(state, limit=20)
    system = _system_view(state)
    states = {name: system[name]["state"] for name in ("xray", "hysteria2", "nginx")}
    device_view = devices.view(state)
    observations = [(d["id"], d["online"], d["actual"], d.get("applied_rev"), d.get("report"))
                    for d in device_view["items"]]
    observed_fingerprint = hashlib.sha256(json.dumps([states, observations], sort_keys=True).encode()).hexdigest()[:16]
    return {
        "configured": state["configured"],
        "domain": state["domain"],
        "admin_user": state["admin"]["username"],
        "panel_url": base,
        "subscription_url": sub,
        "subscription_formats": {
            "base64": sub,
            "clash": f"{sub}?format=clash",
            "singbox": f"{sub}?format=singbox",
            "singbox_android": f"{sub}?format=singbox&client=android",
        },
        "deep_links": share_links.deep_links(sub),
        "cert": _cert_view(state),
        "nodes": _node_view(state, traffic, states),
        "routing": {
            "template": share_links.template_of(state),
            "custom_rules": share_links.custom_rules_of(state),
            "templates": [
                {
                    "id": "smart",
                    "name": "智能分流",
                    "desc": "国内直连 (含微信/支付宝等 App) + 广告拦截 + AI/流媒体专线, 其余走代理",
                },
                {
                    "id": "precision",
                    "name": "精细分流",
                    "desc": "AI 服务、国际流媒体、落地节点、国内生态独立选路",
                },
                {"id": "global", "name": "全局代理", "desc": "除局域网外全部走代理"},
                {"id": "direct", "name": "全部直连", "desc": "不下载 geo 数据, 全部直连 (手动切组)"},
            ],
        },
        "hysteria_hopping": state.get("hysteria_hopping", False),
        "hysteria_ports": state.get("hysteria_ports", []),
        "hysteria_masquerade": state.get("hysteria_masquerade", {}),
        "hysteria_congestion": state.get("hysteria_congestion", "negotiated"),
        "hysteria_obfs": {
            "enabled": bool((state.get("hysteria_obfs") or {}).get("enabled")),
            "has_password": bool((state.get("hysteria_obfs") or {}).get("password")),
        },
        "reality": {
            "server_name": state["reality"]["server_name"],
            "dest": state["reality"]["dest"],
        },
        "geodata": geodata.status(state),
        "chain": _chain_view(state),
        # 客户端设备 (路由器/手机/电脑) + 路由器安装脚本的元信息  # noqa: ERA001
        "devices": device_view,
        # 原生 WireGuard 入站 (官方客户端 .conf / 二维码 / 一次性链接)
        "wireguard": wireguard.view(state),
        # update_command 一起带上: 面板上那条"固定的更新命令"必须与生成安装命令的
        # 那一份**同一处渲染** —— 界面里手写一份的话, 改了命令这边就会漂移。
        # `insecure` 由面板按自己的证书状态决定 (自签 / 用 IP 打开时跳过校验, 见
        # _panel_tls_skip_verify) —— 用户不必去理解"什么时候该加 -k"。
        "client": {
            **router_client.summary(),
            "update_command": _install_command(base, "", _panel_tls_skip_verify(state, base)),
        },
        "xhttp": state.get("xhttp", {}),
        "mptcp": bool(state.get("mptcp")),
        "ports": state.get("ports", {}),
        "traffic": traffic,
        "audit": audit["entries"],
        "audit_facets": audit["facets"],
        "audit_stats": audit["stats"],
        "audit_more": audit["has_more"],
        "security": security_routes.security_view(state, _session_of(state, request)),
        "system": system,
        "observed_at": int(time.time()),
        # 数据指纹: 前端据此判断"这次轮询有没有实际变化", 无变化则拉长自动刷新间隔
        "fingerprint": _dash_fingerprint(state) + ":" + observed_fingerprint,
        "configuration_revision": config.configuration_revision(state),
        "settings_revision": config.settings_revision(state),
        "pending_change": change_guard.view(state),
        "runtime": {**(state.get("runtime") or {}), "can_restore": os.path.isfile(os.path.join(paths()["data_dir"], "runtime-last-good.json"))},  # noqa: E501
        "recent_jobs": _recent_jobs(request),
    }

@router.get("/api/status")
def status(request: Request) -> Any:  # noqa: ANN401
    """status。."""
    state = load_state()
    return {
        "configured": state["configured"],
        "authenticated": _require_auth(state, request),
        # 前端据此提示「请用带 token 的链接打开」
        "token_required": bool(config.bootstrap_token()) and not state["configured"],
    }

@router.get("/api/dashboard")
def dashboard(request: Request) -> Any:  # noqa: ANN401
    """dashboard。."""
    with config.locked():
        state = load_state()
        if not _require_auth(state, request):
            return _err("未登录", 401)
        if _clean_sessions(state):
            save_state(state)
    # Collect subprocess/filesystem observations outside the configuration lock.
    body = _dashboard_body(state, request)
    body["steps"] = state.get("steps", [])
    with config.locked():
        if not _require_auth(load_state(), request):
            return _err("未登录", 401)
    return body

@router.get("/api/audit")
def audit_list(  # noqa: PLR0913, PLR0917
    request: Request,
    limit: int = 50,
    before: int = 0,
    category: str = "",
    q: str = "",
    failed: int = 0,
) -> Any:  # noqa: ANN401
    """操作记录的一页 (新的在前)。.

    为什么要有独立接口: 仪表盘每 20 秒拉一次, 把 500 条记录塞进去纯属浪费; 而
    "翻到更早的记录 / 按分类和关键字筛"只有用户真去看的时候才需要。分页用 id 游标
    而不是 offset —— 翻页期间随时会来新记录, offset 会让第二页混进已看过的条目。.
    .
    """
    state = load_state()
    if not _require_auth(state, request):
        return _err("未登录", 401)
    return config.audit_query(
        state,
        limit=limit,
        before=before or None,
        category=category.strip(),
        q=q.strip(),
        only_failed=bool(failed),
    )

@router.post("/api/audit/clear")
def audit_clear(request: Request) -> Any:  # noqa: ANN401
    """清空面板保留的操作记录。.

    只清 `state.json` 里的环形缓冲 (最近 500 条), **不动服务器上的归档文件**
    (`data/audit.log`): 那是"更早的记录"的唯一副本, 删文件是不可逆的动作, 不该由一个
    按钮顺手做掉 —— 面板上会把这一点写清楚。清空这个动作本身也会记一条, 所以清完不会
    出现"空得可疑、看不出谁动过"的状态。.
    .
    """
    with config.locked():
        state = load_state()
        if not _require_auth(state, request):
            return _err("未登录", 401)
        cleared = len(state.get("audit") or [])
        state["audit"] = []
        # 已归档计数跟着归零: 留着它会让面板显示"已归档 N 条", 而用户刚清过
        state["audit_dropped"] = 0
        config.audit(state, "audit_clear", f"cleared={cleared}", actor=_client_ip(request))
        save_state(state)
    body = config.audit_query(state, limit=30)
    body["cleared"] = cleared
    return body



# ---------------------------------------------------------------- 配置修改

class NodeEnabledIn(BaseModel):
    enabled: bool
    expected_revision: str = ""

@router.post("/api/apply/rollback")
def restore_last_good(request: Request) -> Any:  # noqa: ANN401
    """restore_last_good。."""
    with _APPLY_RUN_LOCK:
        with config.locked():
            state = load_state()
            if not _require_auth(state, request):
                return _err("未登录", 401)
            try:
                with open(os.path.join(paths()["data_dir"], "runtime-last-good.json"), encoding="utf-8") as fh:  # noqa: PTH123
                    good = json.load(fh)
            except (OSError, ValueError):
                return _err("没有可恢复的成功配置，请先运行诊断", 409)  # noqa: RUF001
            if not isinstance(good, dict):
                return _err("恢复快照无效，请通过服务器终端检查", 409)  # noqa: RUF001
            for key in config.RUNTIME_FIELDS:
                if key in good:
                    state[key] = copy.deepcopy(good[key])
            config.audit(state, "runtime_restore", "恢复最近一次成功配置，保留账号、会话和设备注册", actor=_client_ip(request))  # noqa: E501, RUF001
            save_state(state)
        steps = apply.reapply(state)
        with config.locked():
            body = _dashboard_body(load_state(), request)
        body.update(steps=steps, ok=not apply.failures(steps))
        return body

@router.post("/api/nodes/{node_id}/enabled")
def set_node_enabled(node_id: str, payload: NodeEnabledIn, request: Request) -> Any:  # noqa: ANN401
    """set_node_enabled。."""
    with config.locked():
        state = load_state()
        if not _require_auth(state, request):
            return _err("未登录", 401)
        entry = share_links.chain_entry_of(state, node_id) if node_id.startswith("chain-") else None
        if node_id not in NODE_IDS and entry is None:
            return _err("未知节点", 404)
        current = bool(entry.get("enabled", True)) if entry is not None else bool(state["nodes"].get(node_id, True))
        if current == payload.enabled:
            body = _dashboard_body(state, request)
            body["steps"] = []
            return body
        if payload.expected_revision and payload.expected_revision != config.configuration_revision(state):
            return _err("配置已被其他操作修改，请刷新并核对后重试", 409)  # noqa: RUF001
        if entry is not None:
            entry.update(enabled=payload.enabled, last_probe={})
            if not payload.enabled:
                entry["default_out"] = False
        else:
            state["nodes"][node_id] = payload.enabled
        config.audit(state, "toggle_node", f"{node_id}={'on' if payload.enabled else 'off'}", actor=_client_ip(request))
        return _landing_body(state, request)

@router.post("/api/nodes/{node_id}/toggle")
def toggle_node(node_id: str, request: Request) -> Any:  # noqa: ANN401
    """toggle_node。."""
    is_chain = node_id.startswith("chain-")
    if not is_chain and node_id not in NODE_IDS:
        return _err("未知节点", 404)
    with config.locked():
        state = load_state()
        if not _require_auth(state, request):
            return _err("未登录", 401)
        if is_chain:
            entry = share_links.chain_entry_of(state, node_id)
            if entry is None:
                return _err("未知的链式节点", 404)
            entry["enabled"] = not entry.get("enabled", True)
            entry["last_probe"] = {}
            if not entry["enabled"]:
                entry["default_out"] = False   # 停用的节点不能继续当默认出口
            label = f"{node_id}={'on' if entry['enabled'] else 'off'}"
        else:
            state["nodes"][node_id] = not state["nodes"].get(node_id, True)
            label = f"{node_id}={'on' if state['nodes'][node_id] else 'off'}"
        config.audit(state, "toggle_node", label, actor=_client_ip(request))
        return _landing_body(state, request)

@router.post("/api/hysteria/hopping")
def toggle_hopping(request: Request) -> Any:  # noqa: ANN401
    """toggle_hopping。."""
    with config.locked():
        state = load_state()
        if not _require_auth(state, request):
            return _err("未登录", 401)
        state["hysteria_hopping"] = not state.get("hysteria_hopping", False)
        if state["hysteria_hopping"]:
            # 打开跳跃时按当前主端口重排区间: 主端口被改过之后, 旧的跳跃区间
            # 会让面板显示的端口与实际监听的端口对不上
            state["hysteria_ports"] = _hopping_ports(int(state["ports"]["hysteria"]))
        config.audit(
            state,
            "toggle_hopping",
            f"enabled={state['hysteria_hopping']}"
            + (f" ports={state['hysteria_ports']}" if state["hysteria_hopping"] else ""),
            actor=_client_ip(request),
        )

        def open_hopping_ports() -> list[dict]:
            """open_hopping_ports。."""
            if not state["hysteria_hopping"]:
                return []
            return [
                {
                    "name": "放行端口跳跃区间",
                    "ok": True,
                    "detail": services.open_firewall_ports(state["hysteria_ports"], "udp"),
                    "ms": 0,
                },
            ]

        return _landing_body(state, request, after=open_hopping_ports)

class SettingsIn(BaseModel):
    expected_revision: str = ""
    expected_settings_revision: str = ""
    require_confirmation: bool = False
    confirmation_timeout: int = 90
    reality_sni: str | None = None
    masquerade_url: str | None = None
    hysteria_congestion: str | None = None
    hysteria_obfs_enabled: bool | None = None
    chain_failover: str | None = None
    xhttp_mode: str | None = None
    xhttp_xmux: str | None = None
    xhttp_padding: bool | None = None
    mptcp: bool | None = None
    ports: dict[str, int] | None = None
    # 客户端分流模板 (只影响订阅生成, 不动服务端配置)  # noqa: ERA001
    template: str | None = None
    # 用户自定义分流规则 (直连/代理/AI/流媒体/落地/拦截)  # noqa: ERA001
    custom_rules: dict[str, list[str]] | None = None
    # GeoIP 分流开关 (数据文件缺失时规则不会下发, 见 xray_config.geo_rules)
    geodata_enabled: bool | None = None
    block_private: bool | None = None
    block_ads: bool | None = None
    block_tracking: bool | None = None
    block_malicious: bool | None = None
    ad_allowlist: list[str] | None = None

class UpdateIn(BaseModel):
    """一键更新的可选项。.

    `core` 默认 False: 内核 (Xray / Hysteria 2) 升级会改变配置语义, 只由用户在
    面板上显式勾选才会执行 —— 详见 update.start 的说明。.
    .
    """

    core: bool = False

@router.post("/api/settings")
def update_settings(payload: SettingsIn, request: Request) -> Any:  # noqa: ANN401, C901, PLR0911, PLR0912, PLR0915
    """高级设置: Reality 伪装 SNI / Hysteria 伪装站点 / 节点端口。."""
    with config.locked():
        state = load_state()
        if not _require_auth(state, request):
            return _err("未登录", 401)

        if payload.expected_revision and payload.expected_revision != config.configuration_revision(state):
            return _err("配置已被其他操作修改，请刷新并核对后重试", 409)  # noqa: RUF001

        if payload.expected_settings_revision and payload.expected_settings_revision != config.settings_revision(state):
            return _err("分流或服务器配置已被其他操作修改，请重新分析后保存", 409)  # noqa: RUF001
        congestion_changed = payload.hysteria_congestion is not None and payload.hysteria_congestion != state["hysteria_congestion"]  # noqa: E501
        obfs_cur = bool((state.get("hysteria_obfs") or {}).get("enabled"))
        obfs_changed = payload.hysteria_obfs_enabled is not None and bool(payload.hysteria_obfs_enabled) != obfs_cur
        failover_cur = xray_config.chain_failover_mode(state)
        failover_changed = payload.chain_failover is not None and payload.chain_failover != failover_cur
        x_cur = state.get("xhttp") or {}
        xmode_changed = payload.xhttp_mode is not None and payload.xhttp_mode != str(x_cur.get("mode") or "auto")
        xxmux_changed = payload.xhttp_xmux is not None and payload.xhttp_xmux != str(x_cur.get("xmux") or "off")
        xpad_changed = payload.xhttp_padding is not None and bool(payload.xhttp_padding) != bool(x_cur.get("padding"))
        mptcp_changed = payload.mptcp is not None and bool(payload.mptcp) != bool(state.get("mptcp"))
        require_confirmation = (
            payload.require_confirmation
            or congestion_changed
            or obfs_changed
            or failover_changed
            or xmode_changed
            or xxmux_changed
            or xpad_changed
            or mptcp_changed
        )
        if require_confirmation and not 30 <= payload.confirmation_timeout <= 300:  # noqa: PLR2004
            return _err("确认时限应在 30–300 秒之间", 400)  # noqa: RUF001
        if congestion_changed:
            mode = payload.hysteria_congestion
            version = services.service_version("hysteria2") if mode != "negotiated" and services.is_prod() else None
            error = hysteria_config.congestion_error(str(mode or ""), version)
            if error:
                return _err(error)
        if failover_changed and payload.chain_failover not in xray_config.CHAIN_FAILOVER_MODES:
            return _err("链式多落地高可用模式只能是 off / leastPing / leastLoad")
        if xmode_changed and payload.xhttp_mode not in xray_config.XHTTP_MODES:
            return _err("XHTTP 传输模式只能是 auto / packet-up / stream-up / stream-one")
        if xxmux_changed and payload.xhttp_xmux not in xray_config.XHTTP_XMUX_PROFILES:
            return _err("XHTTP XMUX 连接池档位只能是 off / balanced / aggressive")
        before = copy.deepcopy(state)

        if payload.reality_sni is not None:  # noqa: SIM102
            if not _SNI_RE.match(payload.reality_sni.strip().lower()):
                return _err("伪装 SNI 需为合法域名 (示例: www.microsoft.com)")

        if payload.masquerade_url is not None:
            url = payload.masquerade_url.strip()
            if url and not _URL_RE.match(url):
                return _err("伪装站点需为 http(s) URL (示例: https://www.microsoft.com/)")

        new_template = ""
        if payload.template is not None:
            new_template = payload.template.strip().lower()
            if new_template not in share_links.TEMPLATES:
                return _err(f"分流模板只能是: {', '.join(share_links.TEMPLATES)}")

        new_ports: dict[str, int] = {}
        if payload.ports:
            for node_id, port in payload.ports.items():
                if node_id not in NODE_IDS or node_id == "vless-ws":
                    return _err(f"节点 {node_id} 不支持改端口")
                if not isinstance(port, int) or not (1 <= port <= 65535):  # noqa: PLR2004
                    return _err(f"端口非法: {port}")
                new_ports[NODE_BY_ID[node_id]["port_key"]] = port

        # 端口冲突检查。这里查的是"改完之后"的整份端口表, 而不是逐个探测一个端口:
        #   * 一次请求把两个节点改成同一个端口 (或挪到另一个节点正在用的端口、挪到
        #     WS 回环 / Stats API 端口) 当场拦下 —— 以前会一路放行到落地,
        #     由 `xray -test` 报端口重复, 面板上只看到一句含糊的失败;
        #   * 两个节点对调端口 (8443 ⇄ 8444) 必须允许: 它们会一起腾空, 而探测
        #     单个端口时看到的是"自己正在监听"(Linux 上必然 bind 失败), 老写法
        #     会把正常换端口也拦下来。
        proto_of = {"hysteria": "udp"}
        moving = {key for key, port in new_ports.items() if port != state["ports"].get(key)}
        freed = {int(state["ports"][key]) for key in moving if state["ports"].get(key)}
        merged = {**state["ports"], **new_ports}
        seen: dict[tuple[int, str], str] = {}
        for key in ("reality", "xhttp", "ws_internal", "api", "trojan", "hysteria"):
            port = int(merged.get(key) or 0)
            if port <= 0:
                continue
            proto = proto_of.get(key, "tcp")
            if (port, proto) in seen:
                return _err(
                    f"端口 {port}/{proto} 被 {seen[(port, proto)]} 与 {key} 同时占用, 请换一个",
                )
            seen[(port, proto)] = key
        # 原生 WireGuard 走 UDP，和 Hysteria 2 共享同一个协议号空间 —— 端口撞了  # noqa: RUF003
        # 两个服务只能起来一个, 客户端看到的是"另一个能用, 这个全超时"。
        wg_cfg = state.get("wireguard") or {}
        if wg_cfg.get("enabled") and wg_cfg.get("port"):
            wg_port = int(wg_cfg["port"])
            if (wg_port, "udp") in seen:
                return _err(
                    f"UDP {wg_port} 已被 WireGuard 占用, 请给 {seen[(wg_port, 'udp')]} 换一个端口",
                )
        # 链式代理的入站 / 落地端与 nginx 占着的端口也不允许被节点抢走
        chain_cfg = state.get("chain") or {}
        exit_cfg = chain_cfg.get("exit") or {}
        reserved_tcp = {80, 443, config.PANEL_PORT}
        if exit_cfg.get("uuid"):
            reserved_tcp.add(int(exit_cfg.get("port") or chain.DEFAULT_EXIT_PORT))
        reserved_tcp.update(
            int(entry["local_port"]) for entry in chain_cfg.get("entries") or [] if entry.get("local_port")
        )
        for key, port in new_ports.items():
            proto = proto_of.get(key, "tcp")
            if proto == "tcp" and port in reserved_tcp:
                return _err(f"端口 {port}/tcp 已被 nginx / 链式代理占用, 请换一个")
            # 本次会腾空的端口 (互换) 不算被占用; 其余真要变化的端口才做绑定探测
            if key in moving and port not in freed and not services.port_available(port, proto):
                return _err(f"端口 {port}/{proto} 已被占用, 请换一个")

        changed = []
        if payload.reality_sni is not None:
            sni = payload.reality_sni.strip().lower()
            state["reality"]["server_name"] = sni
            state["reality"]["dest"] = f"{sni}:443"
            changed.append(f"sni={sni}")

        if payload.masquerade_url is not None:
            url = payload.masquerade_url.strip()
            state["hysteria_masquerade"]["enabled"] = bool(url)
            state["hysteria_masquerade"]["url"] = url
            changed.append(f"masquerade={url or 'off'}")

        if congestion_changed:
            state["hysteria_congestion"] = payload.hysteria_congestion
            changed.append(f"hysteria_congestion={payload.hysteria_congestion}")

        if obfs_changed:
            hy_obfs = state.setdefault("hysteria_obfs", {"enabled": False, "password": ""})
            hy_obfs["enabled"] = bool(payload.hysteria_obfs_enabled)
            if hy_obfs["enabled"] and not str(hy_obfs.get("password") or "").strip():
                hy_obfs["password"] = crypto.new_token(18)
            changed.append(f"hysteria_obfs={'salamander' if hy_obfs['enabled'] else 'off'}")

        if failover_changed:
            state.setdefault("chain", {})["failover"] = payload.chain_failover
            changed.append(f"chain_failover={payload.chain_failover}")

        if xmode_changed or xxmux_changed or xpad_changed:
            xcfg = state.setdefault("xhttp", {"path": config.XHTTP_PATH, "mode": "auto", "host": "", "xmux": "off", "padding": False})  # noqa: E501
            if xmode_changed:
                xcfg["mode"] = payload.xhttp_mode
                changed.append(f"xhttp_mode={payload.xhttp_mode}")
            if xxmux_changed:
                xcfg["xmux"] = payload.xhttp_xmux
                changed.append(f"xhttp_xmux={payload.xhttp_xmux}")
            if xpad_changed:
                xcfg["padding"] = bool(payload.xhttp_padding)
                changed.append(f"xhttp_padding={'on' if xcfg['padding'] else 'off'}")

        if mptcp_changed:
            state["mptcp"] = bool(payload.mptcp)
            changed.append(f"mptcp={'on' if state['mptcp'] else 'off'}")

        if new_template and new_template != state.get("routing", {}).get("template"):
            state.setdefault("routing", {})["template"] = new_template
            changed.append(f"template={new_template}")

        if payload.custom_rules is not None:
            cleaned_rules: dict[str, list[str]] = {
                "direct": [], "proxy": [], "ai": [], "streaming": [], "landing": [], "block": [],
            }
            for k in cleaned_rules:  # noqa: PLC0206
                items = payload.custom_rules.get(k) or []
                if not isinstance(items, list):
                    return _err(f"自定义规则分类 {k} 必须为列表")
                for item in items:
                    n = share_links.normalize_target(str(item))
                    if str(item).strip() and not n:
                        return _err(f"自定义规则 {k} 包含非法域名或 IP/CIDR")
                    if n and n not in cleaned_rules[k]:
                        cleaned_rules[k].append(n)
            routing_cfg = state.setdefault("routing", {})
            old_custom = routing_cfg.get("custom_rules") or {}
            if cleaned_rules != old_custom:
                routing_cfg["custom_rules"] = cleaned_rules
                changed.append("custom_rules")

        moved_ports: list[tuple[str, int]] = []
        for key, port in new_ports.items():
            if port != state["ports"].get(key):
                state["ports"][key] = port
                moved_ports.append((key, port))
                changed.append(f"{key}={port}")
        # 端口跳跃的端口集合跟随主端口平移 (保持 3 个连续区间的间隔)
        if "hysteria" in new_ports and state.get("hysteria_hopping"):
            state["hysteria_ports"] = _hopping_ports(new_ports["hysteria"])

        # GeoIP 分流开关
        geo = state.setdefault("geodata", {})
        if payload.geodata_enabled is not None and bool(payload.geodata_enabled) != bool(
            geo.get("enabled"),
        ):
            if payload.geodata_enabled and not geodata.present():
                return _err("GeoIP 数据尚未下载, 请先点击「下载/更新 GeoIP 数据」")
            geo["enabled"] = bool(payload.geodata_enabled)
            geo["user_set"] = True
            changed.append(f"geodata={'on' if geo['enabled'] else 'off'}")
        for field, key in (
            ("block_private", "block_private"),
            ("block_ads", "block_ads"),
            ("block_tracking", "block_tracking"),
            ("block_malicious", "block_malicious"),
        ):
            value = getattr(payload, field)
            if value is not None and bool(value) != bool(geo.get(key, True)):
                geo[key] = bool(value)
                changed.append(f"{key}={'on' if value else 'off'}")

        if payload.ad_allowlist is not None:
            cleaned_allow: list[str] = []
            for item in payload.ad_allowlist:
                n = share_links.normalize_target(item)
                if item.strip() and (not n or share_links._is_ip_or_cidr(n)):  # noqa: SLF001
                    return _err("广告放行白名单只接受合法域名")
                if n and n not in cleaned_allow:
                    cleaned_allow.append(n)
            if cleaned_allow != list(geo.get("ad_allowlist") or []):
                geo["ad_allowlist"] = cleaned_allow
                changed.append(f"ad_allowlist={len(cleaned_allow)}条")

        if not changed:
            return _err("没有需要修改的内容")

        config.audit(state, "settings", ", ".join(changed), actor=_client_ip(request))
        # 只有模板/自定义客户端规则跳过应用；基础防护不再依赖 Geo 数据。  # noqa: RUF003
        client_rules_only = all(
            item.startswith("template=")  # noqa: PIE810
            or item.startswith("custom_rules")
            for item in changed
        )
        if client_rules_only:
            steps = _steps_recorder()
            action_title = (
                "切换分流模板"
                if any(item.startswith("template=") for item in changed)
                else "更新分流规则"
            )
            steps.append(
                {
                    "name": action_title,
                    "ok": True,
                    "detail": f"{', '.join(changed)} (订阅即刻生效, 未重载服务)",
                    "ms": 0,
                },
            )
            state["steps"] = steps
            save_state(state)
            body = _dashboard_body(state, request)
            body["steps"] = steps
            return body

        def open_moved_ports() -> list[dict]:
            # 改过端口就得让防火墙跟上: install.sh 只按默认端口写了那几条放行规则,
            # 换了端口而 ufw 还挡着的话, 端口在本机是听的、面板全绿, 外面却连不上。
            """open_moved_ports。."""
            out: list[dict] = []
            for key, port in moved_ports:
                if key == "hysteria" and state.get("hysteria_hopping"):
                    name, detail = (
                        "放行 Hysteria 2 端口 + 跳跃区间",
                        services.open_firewall_ports(state["hysteria_ports"], "udp"),
                    )
                else:
                    proto = "udp" if key == "hysteria" else "tcp"
                    name, detail = (
                        f"放行新端口 {port}/{proto}",
                        services.open_firewall_port(port, proto),
                    )
                out.append({"name": name, "ok": True, "detail": detail, "ms": 0})
            return out

        callback = None
        if require_confirmation:
            identity = change_guard.begin(state, before, "settings",
                ["ports", "reality", "xhttp", "mptcp", "hysteria_masquerade", "hysteria_congestion", "hysteria_obfs", "hysteria_ports", "chain", "geodata", "routing"],  # noqa: E501
                payload.confirmation_timeout)
            def callback(steps: Any, error: Any) -> Any:  # noqa: ANN401, D401, RUF100
                """callback。."""  # noqa: D401
                change_guard.finish(identity, steps, error)
                return []
        return _landing_body(state, request, after=open_moved_ports, on_result=callback)

class RuleAnalysisIn(BaseModel):
    custom_rules: dict[str, list[str]]

@router.post("/api/routing/analyze")
def analyze_routing(payload: RuleAnalysisIn, request: Request) -> Any:  # noqa: ANN401
    """analyze_routing。."""
    state = load_state()
    if not _require_auth(state, request):
        return _err("未登录", 401)
    try:
        result = rule_analysis.analyze(payload.custom_rules, share_links.custom_rules_of(state), share_links.normalize_target)  # noqa: E501
    except ValueError as exc:
        return _err(str(exc), 400)
    result["settings_revision"] = config.settings_revision(state)
    return result

def rollback_network_change(identity: str | None = None, force: bool = False) -> list[dict]:  # noqa: FBT001, FBT002
    """rollback_network_change。."""
    with _APPLY_RUN_LOCK, wireguard.operation():
        with config.locked():
            state = load_state()
            pending = state.get("pending_change") or {}
            if identity and identity != pending.get("id"):
                msg = "变更不存在或已被替换"
                raise ValueError(msg)
            if not force and not change_guard.due(state):
                return []
            if pending.get("state") in {"confirmed", "rolled_back"}:
                return []
            if pending.get("state") not in change_guard.ACTIVE | {"rollback_failed"}:
                msg = "当前没有可回滚的临时变更"
                raise ValueError(msg)
            expected = (pending.get("restore_target") or pending.get("target")) if pending.get("state") in {"rolling_back", "rollback_failed"} else pending.get("target")  # noqa: E501
            actual = change_guard.fingerprint(state, pending["keys"])
            baseline = change_guard.fingerprint(pending["before"], pending["keys"])
            if expected and actual not in {expected, baseline}:
                pending.update(state="rollback_failed", error="配置已发生其他变化，未覆盖；请通过诊断或服务器终端恢复")  # noqa: RUF001
                config.audit(state, "network_rollback_failed", f"{pending['id']}: {pending['error']}")
                save_state(state)
                return [{"name": "限时回滚", "ok": False, "detail": pending["error"]}]
            for key, value in pending["before"].items():
                state[key] = copy.deepcopy(value)
            pending.update(state="rolling_back", restore_target=change_guard.fingerprint(state, pending["keys"]))
            save_state(state)
            change_id = pending["id"]
        try:
            steps = apply.reapply(state)
            failed = apply.failures(steps)
            error = failed[0].get("detail", "回滚未完成") if failed else ""
        except Exception as exc:  # noqa: BLE001
            steps, error = [], f"回滚异常: {type(exc).__name__}: {exc}"
        with config.locked():
            fresh = load_state()
            current = fresh.get("pending_change") or {}
            if current.get("id") == change_id:
                current.update(state="rollback_failed" if error else "rolled_back", error=error)
                if not error:
                    current["before"] = {}
                config.audit(fresh, "network_rollback_failed" if error else "network_rollback", f"{change_id}: " + (error or "已恢复并验证旧配置"))  # noqa: E501
                save_state(fresh)
        return steps + [{"name": "限时回滚", "ok": not error, "detail": error or "已恢复并验证旧配置"}]  # noqa: RUF005

@router.get("/api/changes/{identity}")
def network_change_status(identity: str, request: Request) -> Any:  # noqa: ANN401
    """network_change_status。."""
    state = load_state()
    if not _require_auth(state, request):
        return _err("未登录", 401)
    view = change_guard.view(state)
    if not view or view["id"] != identity:
        return _err("变更不存在", 404)
    return view

@router.post("/api/changes/{identity}/confirm")
def confirm_network_change(identity: str, request: Request) -> Any:  # noqa: ANN401
    """confirm_network_change。."""
    with config.locked():
        state = load_state()
        if not _require_auth(state, request):
            return _err("未登录", 401)
        try:
            change_guard.confirm(state, identity)
        except ValueError as exc:
            return _err(str(exc), 409)
        save_state(state)
        body = _dashboard_body(state, request)
        body["steps"] = []
        return body

@router.post("/api/changes/{identity}/rollback")
def cancel_network_change(identity: str, request: Request) -> Any:  # noqa: ANN401
    """cancel_network_change。."""
    if not _require_auth(load_state(), request):
        return _err("未登录", 401)
    try:
        steps = rollback_network_change(identity, force=True)
    except (ValueError, wireguard.OperationBusy) as exc:
        return _err(str(exc), 409)
    body = _dashboard_body(load_state(), request)
    body.update(steps=steps, ok=not apply.failures(steps))
    return body

@router.get("/api/routing/test")
def test_routing_match(request: Request, target: str = "", tpl: str = "") -> Any:  # noqa: ANN401, PT028
    """实时测试域名或 IP 在当前分流模板与自定义规则下的命中策略。."""
    with config.locked():
        state = load_state()
        if not _require_auth(state, request):
            return _err("未登录", 401)
        t = (target or "").strip()
        if not t:
            return _err("请输入待测试的域名或 IP", 400)
        if not share_links.normalize_target(t) or "/" in share_links.normalize_target(t):
            return _err("测试目标需为单个合法域名或 IP 地址", 400)
        res = share_links.simulate_match(t, state, tpl or None,
                                         base=share_links.panel_base_url(request, state))
        return {"result": res}

class RoutingPreviewIn(BaseModel):
    targets: list[str]
    tpl: str = ""
    scope: str = "clash"
    custom_rules: dict[str, list[str]] | None = None

@router.post("/api/routing/preview")
def routing_preview(request: Request, payload: RoutingPreviewIn) -> Any:  # noqa: ANN401, C901
    """Compare rendered subscriptions locally. Keep the targets in the request body."""
    state = load_state()
    if not _require_auth(state, request):
        return _err("未登录", 401)
    targets, tpl, scope = payload.targets, payload.tpl, payload.scope
    if scope not in {"clash", "router", "router-lite", "singbox"} or (tpl and tpl not in share_links.TEMPLATES):
        return _err("未知的客户端配置或分流模板", 400)
    if not 1 <= len(targets) <= 12 or any(len(target) > 253 for target in targets):  # noqa: PLR2004
        return _err("一次最多检查 12 个目标，每个最多 253 个字符", 400)  # noqa: RUF001
    try:
        effective = apply.subscription_state(state)
    except apply.SubscriptionUnavailableError as exc:
        return _err(str(exc), 503)
    baseline = share_links.template_of(effective)
    candidate = tpl or baseline
    base = share_links.panel_base_url(request, effective) if scope.startswith("router") else ""
    profiles = {"current": (effective, baseline)}
    rules_changed = False
    if payload.custom_rules is not None:
        try:
            rules, _ = rule_analysis.parse_draft(payload.custom_rules, share_links.normalize_target)
        except ValueError as exc:
            return _err(str(exc), 400)
        rules_changed = rules != share_links.custom_rules_of(effective)
    if rules_changed:
        candidate_state = {**effective, "routing": {**(effective.get("routing") or {}), "custom_rules": rules}}
        profiles["candidate"] = (candidate_state, candidate)
    elif candidate != baseline:
        profiles["candidate"] = (effective, candidate)

    if scope == "singbox":
        compiled = {side: json.loads(share_links.singbox_profile(config_state, template))["route"]
                    for side, (config_state, template) in profiles.items()}

        def match(target: str, side: str) -> dict:
            """match。."""
            return share_links.simulate_singbox_match(target, profiles[side][1], compiled[side])
    else:
        compiled = {side: share_links.clash_rules(config_state, template, base=base, geo=scope != "router-lite")
                    for side, (config_state, template) in profiles.items()}

        def match(target: str, side: str) -> dict:
            """match。."""
            config_state, template = profiles[side]
            return share_links.simulate_match(target, config_state, template, base=base, rules=compiled[side])

    rows: list[dict] = []
    for raw in targets:
        target = share_links.normalize_target(raw)
        if not target or "/" in target:
            rows.append({"target": raw, "error": "请输入单个合法域名或 IP 地址"})
            continue
        current = match(target, "current")
        selected = match(target, "candidate") if "candidate" in profiles else current
        rows.append({"target": target, "current": current, "candidate": selected})
    return {"current": baseline, "candidate": candidate, "scope": scope, "rows": rows,
            "rules_changed": rules_changed}

@router.post("/api/apply")
def apply_endpoint(request: Request) -> Any:  # noqa: ANN401
    """apply_endpoint。."""
    with config.locked():
        state = load_state()
        if not _require_auth(state, request):
            return _err("未登录", 401)
        config.audit(state, "apply", actor=_client_ip(request))
        return _landing_body(state, request)

@router.post("/api/renew")
def renew(request: Request) -> Any:  # noqa: ANN401
    """renew。."""
    with config.locked():
        state = load_state()
        if not _require_auth(state, request):
            return _err("未登录", 401)
        before = (state.get("cert") or {}).get("cert_file", "")
    # certbot 最长 300s: 锁内跑会把登录/心跳/订阅全堵住 (与诊断同理, 见 diagnose)。
    ok, detail = services.renew_cert(state)
    renewed_cert = copy.deepcopy(state.get("cert") or {})
    with config.locked():
        # certbot 在锁外跑。结束时必须基于最新状态写回，只合并这次续期改过的证书字段。  # noqa: RUF003
        fresh = load_state()
        if (fresh.get("cert") or {}).get("cert_file", "") == before:
            fresh["cert"] = renewed_cert
        config.audit(fresh, "renew_cert", detail, actor=_client_ip(request))
        steps: list[dict] = []
        job: dict | None = None
        if ok and (fresh.get("cert") or {}).get("cert_file", "") != before:
            # 首次拿到 Let's Encrypt 证书: nginx / xray 里写的还是自签证书路径,
            # 必须重新生成配置并热重载, 否则浏览器 / 客户端仍看到自签证书。
            steps, job = _reapply_job(fresh, request)
        else:
            save_state(fresh)
    body = {"ok": ok, "detail": detail, "steps": steps}
    if job is not None:
        body["job"] = job
    return body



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
        stage = "configuration" if "配置" in name or "GeoIP" in name or "入站" in name else "tls" if "证书" in name else "ingress"  # noqa: E501
        checks.append({"name": name, "ok": bool(ok), "detail": detail, "fixable": fixable,
                       "stage": stage, "next_step": ("预览修复计划，应用后重新检查" if fixable else "核对目标地址、DNS 与防火墙后重试")})  # noqa: E501, RUF001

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
            " · ≤14 天: 后台自动续期将接管" if cert["type"] == "letsencrypt" and days <= services.CERT_AUTO_RENEW_DAYS else ""  # noqa: E501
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
    return {
        "ok": all(c["ok"] for c in checks),
        "checks": checks,
        "checked_at": int(time.time()),
        "summary": f"{sum(1 for c in checks if c['ok'])}/{len(checks)} 项通过",
    }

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
        "nodes_enabled": sorted(k for k, v in (state.get("nodes") or {}).items() if isinstance(v, dict) and v.get("enabled")),  # noqa: E501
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
    with config.locked():
        fresh = load_state()
        fresh["steps"] = steps
        save_state(fresh)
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



# ---------------------------------------------------------------- 程序更新

@router.get("/api/update")
def update_status(request: Request, force: int = 0) -> Any:  # noqa: ANN401
    """查看当前版本 / 远端最新版本 / 上次升级进度 (只读)。."""
    with config.locked():
        state = load_state()
        if not _require_auth(state, request):
            return _err("未登录", 401)
    return update.status(force=bool(force))

@router.post("/api/update")
def update_start(request: Request, payload: UpdateIn | None = None) -> Any:  # noqa: ANN401
    """一键更新: 后台拉起 upgrade.sh, 面板会随之重启。.

    这里**只在本地取值**就回执, 刻意不带 `update.status()` —— 那会顺手做一次远端版本检查
    (国内直连 GitHub 要等 4 个镜像依次超时, 最坏 ~32s), 而面板大约在 34s 后重启:
    结果就是"点了按钮, 界面卡住半分钟, 然后弹一句无法开始升级", 其实升级早在跑了。
    真正的进度由前端 2.5s 一次的 `GET /api/update` 轮询补上。

    `payload.core=true` 时**同时**升级 Xray / Hysteria 2 内核 (见 update.start)。.
    .
    """
    with config.locked():
        state = load_state()
        if not _require_auth(state, request):
            return _err("未登录", 401)
        ok, detail = update.start(trigger="panel", core=bool(payload and payload.core))
        config.audit(state, "update", detail[:190], actor=_client_ip(request))
        save_state(state)
    if not ok:
        return _err(detail, 409)
    return {"ok": True, "detail": detail}

@router.get("/api/update/cores")
def core_update_status(request: Request) -> Any:  # noqa: ANN401
    """core_update_status。."""
    if not _require_auth(load_state(), request):
        return _err("未登录", 401)
    return core_update.status()

class CoreUpdateIn(BaseModel):
    core: str
    version: str

@router.post("/api/update/cores")
def core_update_start(request: Request, payload: CoreUpdateIn) -> Any:  # noqa: ANN401
    """core_update_start。."""
    with config.locked():
        state = load_state()
        if not _require_auth(state, request):
            return _err("未登录", 401)
        if not state["configured"]:
            return _err("请先完成面板初始化", 409)
        ok, detail = core_update.start(payload.core, payload.version)
        config.audit(state, "update", detail[:190], actor=_client_ip(request))
        save_state(state)
    if not ok:
        return _err(detail, 409)
    return {"ok": True, "detail": detail}

@router.get("/api/logs/{service}")
def logs(service: str, request: Request, lines: int = 40) -> Any:  # noqa: ANN401, D401, RUF100
    """logs。."""  # noqa: D401
    if service not in ("xray", "hysteria2", "nginx", "zeroproxy"):
        return _err("未知服务", 404)
    with config.locked():
        state = load_state()
        if not _require_auth(state, request):
            return _err("未登录", 401)
    return {"service": service, "log": services.journal_tail(service, max(5, min(int(lines), 200)))}



# ---------------------------------------------------------------- 连通性探测

#: 探测缓存 (浅探测 3s / 深度探测 20s 内重复点击直接复用结果)
_PROBE_CACHE: dict = {}
_PROBE_LOCK = threading.Lock()


@router.get("/api/probe")
def probe(request: Request, force: int = 0, deep: int = 0, node: str = "") -> Any:  # noqa: ANN401, C901
    """节点体检: 对每个本地入站做一次真实握手, 并测量服务器到伪装目标的 RTT。.

    `?deep=1` 换成深度体检: 起一个临时 Xray 客户端, 真的从每个节点穿一次外网。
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
        # camouflage target separately. Unsupported deep checks remain unknown.
        try:
            result = (services.deep_probe_node(state, node) if want_deep and node != "hysteria2"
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

class RealityAutoDestIn(BaseModel):
    server_name: str | None = None
    dest: str | None = None

@router.post("/api/reality/auto-dest")
def reality_auto_dest(payload: RealityAutoDestIn, request: Request) -> Any:  # noqa: ANN401
    """自动优选或切换 Reality 伪装目标, 并自动触发配置重载与自愈。."""
    with config.locked():
        state = load_state()
        if not _require_auth(state, request):
            return _err("未登录", 401)

        if payload.server_name and payload.dest:
            server_name = payload.server_name.strip().lower()
            dest = payload.dest.strip()
        else:
            candidates = services.candidate_reality_targets()
            avail = [c for c in candidates if c.get("ok") and c.get("cert_safe")]
            if not avail:
                return _err("未能找到符合安全要求 (证书<=8KB 且连通) 的可用候选伪装目标", 502)
            best = avail[0]
            server_name = best["server_name"]
            dest = best["dest"]

        state["reality"]["server_name"] = server_name
        state["reality"]["dest"] = dest
        save_state(state)
        config.audit(state, "settings", f"优选伪装: {server_name} ({dest})", actor=_client_ip(request))

    from .. import apply  # noqa: PLC0415, TID252
    steps = apply.reapply(state)
    return {
        "ok": True,
        "server_name": server_name,
        "dest": dest,
        "steps": steps,
    }




# ---------------------------------------------------------------- 备份 / 恢复

def _canonical(state: dict) -> str:
    """规范化序列化 (排序键 + 紧凑分隔符) — 校验和必须与序列化方式无关。."""
    return json.dumps(state, sort_keys=True, ensure_ascii=False, separators=(",", ":"))

def _backup_payload(state: dict) -> dict:
    clean = copy.deepcopy(state)
    # 会话与登录限流是纯运行时数据, 备份里没有意义, 且不该被复制到别的机器
    clean.pop("sessions", None)
    clean.pop("login_failures", None)
    # P2-5: 交接票据 (10 分钟有效, 能直接换一个管理员会话) 与未使用的配对码
    # (能领设备 secret) 都是短期凭据 —— 备份里既没用, 又是个额外的泄露面。
    clean.pop("handoffs", None)
    devices_bucket = clean.get("devices")
    if isinstance(devices_bucket, dict):
        devices_bucket["pair_codes"] = []
    # WireGuard 的一次性链接 (10 分钟有效) 能直接换到一份**含私钥**的客户端配置 ——
    # 与交接票据/配对码同一类短期凭据, 备份里既没用, 又是个额外的泄露面。
    wireguard_bucket = clean.get("wireguard")
    if isinstance(wireguard_bucket, dict):
        wireguard_bucket["one_time_links"] = []
    return {
        "format": BACKUP_FORMAT,
        "backup_version": BACKUP_VERSION,
        "panel_version": __import__("zeroproxy").__version__,
        "state_version": config.STATE_VERSION,
        "exported_at": int(time.time()),
        # 只保证"文件完整、没有被截断/改坏"的完整性校验 (算法公开、无密钥);
        # 它**不是签名**, 防不了有意的篡改 —— 要防篡改/防泄露请用 encrypt=1 加密导出。
        "checksum": hashlib.sha256(_canonical(clean).encode("utf-8")).hexdigest(),
        "state": clean,
    }

class BackupIn(BaseModel):
    """POST /api/backup 的请求体 (可选)。加密标记也可以走 ?encrypt=1。."""

    encrypt: int = 0

def _backup_passphrase(request: Request) -> str:
    """加密备份的口令 (只从请求头来, 不进 URL / 日志)。."""
    return (request.headers.get("x-zp-passphrase") or "").strip()

def _backup_encrypt(plain: bytes, passphrase: str) -> bytes:
    """AES-256-GCM 封装: magic | salt(16) | nonce(12) | ciphertext+tag。.

    密钥 = PBKDF2-SHA256(口令, salt, 600k 次)。AAD 用容器魔数, 防止把一份密文
    当成另一种容器解 (改 format 标识会直接 InvalidTag)。.
    .
    """
    salt = os.urandom(16)
    nonce = os.urandom(12)
    kdf = PBKDF2HMAC(
        algorithm=hashes.SHA256(), length=32, salt=salt, iterations=BACKUP_KDF_ITERATIONS,
    )
    sealed = AESGCM(kdf.derive(passphrase.encode("utf-8"))).encrypt(
        nonce, plain, BACKUP_ENC_MAGIC,
    )
    return BACKUP_ENC_MAGIC + salt + nonce + sealed

def _backup_decrypt(blob: bytes, passphrase: str) -> bytes:
    """解密 _backup_encrypt 产出的容器; 口令错/被改坏统一抛 ValueError。."""
    body = blob[len(BACKUP_ENC_MAGIC):]
    if len(body) < 16 + 12 + 16:
        msg = "加密容器内容不完整"
        raise ValueError(msg)
    salt, nonce, sealed = body[:16], body[16:28], body[28:]
    kdf = PBKDF2HMAC(
        algorithm=hashes.SHA256(), length=32, salt=salt, iterations=BACKUP_KDF_ITERATIONS,
    )
    try:
        return AESGCM(kdf.derive(passphrase.encode("utf-8"))).decrypt(
            nonce, sealed, BACKUP_ENC_MAGIC,
        )
    except InvalidTag:
        msg = "口令错误, 或文件已被改动/损坏"
        raise ValueError(msg) from None

@router.post("/api/backup")
def backup(request: Request, payload: BackupIn | None = None, encrypt: int = 0) -> Any:  # noqa: ANN401
    """导出完整状态 (含 Reality 私钥 / 口令哈希 / 订阅令牌) — 需登录。.

    敏感度: 备份等价于"这台服务器的 root 凭据", 拿到它就能还原全部私钥与管理员
    口令哈希。所以:
      * 只接受 POST (GET 是"有副作用的 GET", 缓存/预取/爬虫都可能把它带走);
      * `encrypt=1` + `X-ZP-Passphrase` 头 → 返回 AES-GCM 加密的 .enc (口令不落
        URL / 日志); 不加密时返回明文 .json, 由调用方自行保管。.
    .
    """
    want_encrypt = bool(int(payload.encrypt if payload is not None else 0) or int(encrypt or 0))
    passphrase = _backup_passphrase(request)
    if want_encrypt and len(passphrase) < BACKUP_PASSPHRASE_MIN:
        return _err(
            f"加密备份的口令至少 {BACKUP_PASSPHRASE_MIN} 个字符 (放在 X-ZP-Passphrase 头里)",
            400,
        )
    with config.locked():
        state = load_state()
        if not _require_auth(state, request):
            return _err("未登录", 401)
        config.audit(
            state,
            "backup",
            f"domain={state['domain']} · {'加密' if want_encrypt else '明文'}",
            actor=_client_ip(request),
        )
        save_state(state)
        payload_body = _backup_payload(state)
    stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime())
    if not want_encrypt:
        return JSONResponse(
            payload_body,
            headers={
                "content-disposition": f'attachment; filename="zeroproxy-backup-{stamp}.json"',
                "cache-control": "no-store",
            },
        )
    plain = json.dumps(payload_body, ensure_ascii=False).encode("utf-8")
    blob = _backup_encrypt(plain, passphrase)
    return Response(
        blob,
        media_type="application/octet-stream",
        headers={
            "content-disposition": f'attachment; filename="zeroproxy-backup-{stamp}.json.enc"',
            "cache-control": "no-store",
        },
    )

@router.get("/api/backup")
def backup_get_rejected(request: Request) -> Any:  # noqa: ANN401, ARG001
    """旧入口 (GET) 明确拒绝: 导出必须走 POST。."""
    return _err(
        "导出备份请用 POST /api/backup (需要加密时加 encrypt=1 并在 X-ZP-Passphrase 头里给口令)",
        405,
    )

async def _raw_request_body(request: Request) -> bytes:
    """读原始请求体 (restore 用)。.

    恢复的端点是**同步 def** (FastAPI 会放进线程池, 不占事件循环 —— P2-3);
    但同步函数里不能 await, 所以请求体由一个 async 依赖先读出来。.
    .
    """
    return await request.body()

def _restore_validate(state: dict) -> str:  # noqa: C901, PLR0911
    """恢复前把会直接进生成器的字段重新校验一遍 (P2-3)。.

    备份是外部输入: "校验和过了"只能说明文件完整 (校验和算法是公开的, 不是签名)。
    这些字段会被原样拼进 nginx / Xray / Hysteria 配置, 所以恢复路径上必须和
    手工改设置走同一套门槛。.
    .
    """
    domain = str(state.get("domain") or "").strip().lower()
    if not domain or not (_DOMAIN_RE.match(domain) or _is_ip(domain)):
        return f"备份里的 domain 不合法: {domain[:60]!r}"

    ports = state.get("ports")
    if not isinstance(ports, dict):
        return "备份里的 ports 不合法 (应为对象)"
    for key in _PORT_KEYS:
        try:
            port = int(ports.get(key) or 0)
        except (TypeError, ValueError):
            return f"备份里的端口 {key} 不是整数"
        if not 1 <= port <= 65535:  # noqa: PLR2004
            return f"备份里的端口 {key}={port} 超出范围 (1-65535)"

    for key in ("hysteria_password", "trojan_password"):
        value = str(state.get(key) or "")
        if value and not _PASSWORD_RE.match(value):
            return f"备份里的 {key} 含非法字符, 或长度不在 6-128 之间"

    cert = state.get("cert") or {}
    home_prefix = os.path.abspath(config.home())
    allowed_roots = (home_prefix + os.sep, *_CERT_ROOT_OK)
    for key in ("cert_file", "key_file"):
        value = str(cert.get(key) or "")
        if not value:
            continue
        if "\n" in value or "\r" in value or not os.path.isabs(value):
            return f"备份里的证书路径 {key} 不合法: {value[:80]!r}"
        if ".." in value.split(os.sep):
            return f"备份里的证书路径 {key} 不能包含 .. : {value[:80]!r}"
        resolved = os.path.abspath(value)
        if not resolved.startswith(allowed_roots):
            return f"备份里的证书路径 {key} 不在允许目录内: {resolved[:80]!r}"
    return ""

@router.post("/api/restore")
@_wg_transaction
def restore(request: Request, raw: bytes = Depends(_raw_request_body)) -> Any:  # noqa: ANN401, C901, PLR0911, PLR0912, PLR0915
    """从备份恢复状态, 然后重新生成全部配置并热重载。.

    校验链: (可选解密) → 结构 → 完整性校验和 → 必填字段 → 状态版本 → 字段重校验。
    任一不过都保持现网不变。

    这段是**同步 def**: FastAPI 把它放进线程池, 恢复后的 _reapply (nginx -t /
    systemctl restart 级耗时) 不再卡住事件循环 (P2-3)。落盘也拆成"锁内先存 →
    锁外用副本 apply": 以前是 apply 完再把一份旧快照无条件写回去, 期间任何并发
    修改 (设备心跳 / 登录会话) 都会被覆盖。.
    .
    """
    if len(raw) > RESTORE_MAX_BYTES:
        return _err("备份文件过大", 413)

    with config.locked():
        current = load_state()
        if not _require_auth(current, request):
            return _err("未登录", 401)

    passphrase = _backup_passphrase(request)
    if raw.startswith(BACKUP_ENC_MAGIC):
        if not passphrase:
            return _err(
                "这是加密备份: 请在 X-ZP-Passphrase 头里提供导出时用的口令", 400,
            )
        try:
            raw = _backup_decrypt(raw, passphrase)
        except ValueError as exc:
            return _err(f"加密备份解密失败: {exc}", 400)

    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        return _err(f"备份文件不是合法 JSON: {exc}")
    if not isinstance(payload, dict) or payload.get("format") != BACKUP_FORMAT:
        return _err("不是 ZeroProxy 备份文件 (缺少 format 标识)")

    data = payload.get("state")
    if not isinstance(data, dict):
        return _err("备份文件缺少 state 字段")
    # 顶层结构校验: 备份是外部输入, "是合法 JSON"不代表字段类型都对。例如 reality
    # 被写成 null 时, 下面的 `restored["reality"].get(...)` 会直接抛异常变成 500;
    # 这里当场给 400, 并保持现网不变。
    for key in ("admin", "reality", "cert", "nodes", "ports", "chain"):
        if key in data and not isinstance(data[key], dict):
            return _err(f"备份结构不合法: {key} 应为对象")
    # `chain` 是对象不代表它的成员是对象: entries 里混进一个字符串/空 dict, 落盘之后
    # 仪表盘 (_dash_fingerprint 取 e['id']) 与诊断都会 500, 而那时配置已经写过盘了。
    entries = ((data.get("chain") or {}).get("entries"))
    if entries is not None:
        if not isinstance(entries, list):
            return _err("备份结构不合法: chain.entries 应为列表")
        for index, entry in enumerate(entries):
            if not isinstance(entry, dict) or not str(entry.get("id") or "").strip():
                return _err(f"备份结构不合法: chain.entries[{index}] 缺少 id")
            if not isinstance(entry.get("local_port", 0), int):
                return _err(f"备份结构不合法: chain.entries[{index}].local_port 不是整数")

    expected = payload.get("checksum", "")
    candidate = copy.deepcopy(data)
    candidate.pop("sessions", None)
    candidate.pop("login_failures", None)
    actual = hashlib.sha256(_canonical(candidate).encode("utf-8")).hexdigest()
    if not hmac.compare_digest(str(expected), actual):
        return _err(
            "备份文件校验和不匹配 (文件被截断/改坏)。注意: 校验和只用于完整性检查, "
            "不是签名 —— 需要防篡改/防泄露请用加密备份 (X-ZP-Passphrase)",
        )

    if int(payload.get("state_version", 0) or 0) > config.STATE_VERSION:
        return _err(
            f"备份来自更新的面板 (state v{payload.get('state_version')})，请先升级再恢复",  # noqa: RUF001
        )

    restored = state_from(data)
    restored.pop("pending_change", None)  # Imported backups must never resurrect a timed operation.
    if not restored.get("configured"):
        return _err("备份不是已初始化状态, 拒绝恢复")
    for key in ("uuid", "subscription_token", "domain"):
        if not restored.get(key):
            return _err(f"备份缺少必填字段: {key}")
    # 只要求密钥存在: 旧备份里的 Ed25519 密钥对会在下面的 _reapply 里被自动换成
    # 合法的 X25519 (见 apply.ensure_reality_keys)
    if not restored["reality"].get("private_key") or not restored["reality"].get("public_key"):
        return _err("备份缺少 Reality 密钥对")
    if not restored["admin"].get("username") or not restored["admin"].get("password_hash"):
        return _err("备份缺少管理员凭据")
    problem = _restore_validate(restored)
    if problem:
        return _err(problem)

    with config.locked():
        # 恢复是"覆盖"操作: 先记审计再落盘 (审计属于新状态的一部分)
        original = load_state()
        restored["sessions"] = {}
        restored["login_failures"] = {}
        config.audit(
            restored,
            "restore",
            f"from={payload.get('panel_version', '?')} exported_at={payload.get('exported_at', 0)}",
            actor=_client_ip(request),
        )
        save_state(restored)

    # 长耗时闭环在锁外跑; 用的是副本 —— 失败时把恢复前的状态原样写回。
    applied = copy.deepcopy(restored)
    try:
        steps = _reapply(applied, request)
    except Exception as exc:  # noqa: BLE001 — 恢复失败必须留一条回滚路径
        with config.locked():
            save_state(original)
        return _err(
            f"恢复后重新应用配置失败 ({type(exc).__name__}: {exc}), 已回滚到恢复前状态", 500,
        )
    # apply.reapply 内部用 add_step 把每一步的异常都吞成了"这一步 ok=False", 它自己
    # **不会抛** —— 所以上面那个 except 实际上抓不到"配置生成失败", 回滚从来没触发过。
    # 这里按步骤结果补上: 生成/校验类步骤失败 = 这份备份的配置在这台机器上起不来,  # noqa: ERA001
    # 必须回滚; "重载服务 / 验证端口"失败只如实报红 (与「重新应用」的语义一致, 免得
    # 一次端口抖动就把用户的恢复操作撤销掉)。
    hard = [
        step for step in apply.failures(steps)
        if step.get("abort") or step.get("name") in apply.STEP_NAMES[:5]
    ]
    if hard:
        detail = "; ".join(f"{s['name']}: {s['detail']}" for s in hard)[:400]
        with config.locked():
            save_state(original)
        return _err(
            f"恢复后的配置校验未通过 ({detail}), 已回滚到恢复前状态", 500,
        )

    with config.locked():
        fresh = load_state()
        fresh["steps"] = steps
        save_state(fresh)
    body = _dashboard_body(fresh, request)
    body["steps"] = steps
    response = JSONResponse(body)
    with config.locked():
        fresh = load_state()
        _issue_session(fresh, request, response)
        save_state(fresh)
    return response



# ---------------------------------------------------------------- 面板设置 (账号 / 域名)  # noqa: ERA001

#: 换域名后把浏览器带到新地址用的一次性票据: 单次有效, 10 分钟过期。
HANDOFF_TTL = 600
#: 换域名的步骤总数 (进度条用): 证书 → 配置落地 (apply.STEP_NAMES) → 验证新域名


class AccountIn(BaseModel):
    """改面板账号 / 密码 (两个都可选: 只改用户名、只改密码、或一起改)。."""

    current_password: str
    username: str | None = None
    new_password: str | None = None

class DomainIn(BaseModel):
    require_confirmation: bool = False
    confirmation_timeout: int = 90
    domain: str

class HandoffIn(BaseModel):
    token: str

def _panel_url_for(domain: str, scheme: str = "https") -> str:
    """某个域名下面板的对外地址 (端口规则与 share_links.panel_base_url 一致)。."""
    port = config.PANEL_PORT
    netloc = domain if port in (80, 443) else f"{domain}:{port}"
    return f"{scheme}://{netloc}/"

def _issue_handoff(state: dict, request: Request) -> str:
    """签一张一次性交接票据 —— 换域名后跳过去不该让用户重新登录一遍。."""
    token = "zph_" + crypto.new_token(24)
    now = int(time.time())
    live = {
        t: v for t, v in (state.get("handoffs") or {}).items() if int(v.get("expires") or 0) > now
    }
    live[token] = {"expires": now + HANDOFF_TTL, "ip": _client_ip(request)}
    state["handoffs"] = live
    return token

@router.post("/api/session/handoff")
def session_handoff(payload: HandoffIn, request: Request) -> Any:  # noqa: ANN401
    """用交接票据换一个会话 (换域名跳转的落地那一步)。.

    票据单次有效、10 分钟过期, 且只有已登录的管理员在换域名那一刻才会被签发;
    用完立刻作废, 所以它出现在地址栏里的时间只有一跳。.
    .
    """
    token = (payload.token or "").strip()
    with config.locked():
        state = load_state()
        entry = (state.get("handoffs") or {}).pop(token, None)
        if not entry or int(entry.get("expires") or 0) < time.time():
            save_state(state)
            return _err("交接票据已失效, 请在新域名上用账号密码登录", 401)
        # 票据绑定签发时的来源 IP (P3-13): 票据会出现在 URL / 日志里, 被截获后
        # 10 分钟内任意 IP 都能换一个管理员会话 —— 这里让它只对原 IP 有效。
        # 换域名时客户端 IP 不变, 所以正常路径不受影响; 没记录 IP 的老票据放行。
        bound = str(entry.get("ip") or "").strip()
        if bound and bound != _client_ip(request):
            config.audit(
                state,
                "handoff_ip_mismatch",
                f"expected={bound} actual={_client_ip(request)}",
                actor=state["admin"]["username"],
            )
            save_state(state)
            return _err(
                "交接票据与当前来源 IP 不一致 (已作废), 请在新域名上用账号密码登录", 401,
            )
        _clean_sessions(state)
        response = JSONResponse({"ok": True})
        _issue_session(state, request, response)
        config.audit(
            state, "handoff_login", f"ip={_client_ip(request)}", actor=state["admin"]["username"],
        )
        save_state(state)
    return response

@router.post("/api/account")
def update_account(payload: AccountIn, request: Request) -> Any:  # noqa: ANN401
    """改面板管理员用户名 / 密码。.

    刻意**不碰节点凭据** (VLESS UUID / Trojan / Hysteria 口令都是初始化那一刻定下
    并写进订阅的): 改这里只影响"谁能登进面板"。否则改个密码就把所有客户端踢下线,
    用户会以为是改密码改坏了。.
    .
    """
    with config.locked():
        state = load_state()
        if not _require_auth(state, request):
            return _err("未登录", 401)
        admin = state["admin"]
        if not crypto.verify_password(payload.current_password, admin["password_hash"]):
            config.audit(state, "account_update_failed", "当前密码不正确", actor=_client_ip(request))
            save_state(state)
            return _err("当前密码不正确", 401)

        # 校验与写入都在 account.py —— 终端快捷管理 (z) 走的是同一份规则, 免得两边漂
        try:
            changed, kicked = account.apply_credentials(
                state,
                username=(payload.username or "").strip() or None,
                new_password=payload.new_password or None,
                keep_session=_session_of(state, request),
            )
        except ValueError as exc:
            return _err(str(exc))

        config.audit(
            state,
            "account_update",
            "; ".join(changed) + (f" (注销其它设备 {kicked} 个)" if kicked else ""),
            actor=_client_ip(request),
        )
        save_state(state)
        body = _dashboard_body(state, request)
    body["ok"] = True
    body["detail"] = "已保存: " + "; ".join(changed)
    body["kicked"] = kicked
    return body

def _normalize_domain(raw: str) -> str:
    """把用户可能粘进来的整条地址收敛成主机名。.

    "https://proxy.example.com:8899/panel" / "proxy.example.com/" / "PROXY.example.com."
    都是人能输进来的东西 —— 直接判无效只会让人以为面板在挑刺。端口一律丢掉:
    面板对外端口由配置决定, 不随域名走。.
    .
    """
    text = (raw or "").strip().lower()
    text = re.sub(r"^[a-z][a-z0-9+.-]*://", "", text)   # 去协议 (http:// / https://)
    text = text.split("/")[0].split("?")[0].split("#")[0]
    if ":" in text:                                       # 去端口 (IPv6 不支持换域名)
        text = text.split(":")[0]
    return text.rstrip(".")

def _domain_preflight(new_domain: str, current: str) -> tuple[bool, str]:
    """换域名前的预检: 新域名是不是已经指向本机。.

    解析不到 / 指向别处就当场说清 —— 否则要白等一次最长 300 秒的 certbot, 而
    Let's Encrypt 一定失败; 失败之后要么回滚 (白折腾) 要么把证书降级成自签 (更糟)。
    只有"本机地址"这个判据本身拿不到时才放行, 让 certbot 去做最终裁决。.
    .
    """
    resolved = services.resolve_host(new_domain)
    if not resolved:
        return False, (
            f"域名 {new_domain} 解析不到 —— 先在 DNS 里加一条 A 记录指向本机 IP, 等解析生效再来换"
        )
    known: set[str] = set()
    if current:
        known |= {current} if _is_ip(current) else services.resolve_host(current)
    public = services.public_ip().get("ip") or ""
    if public:
        known.add(public)
    known |= services.local_addresses()
    if known and not (resolved & known):
        return False, (
            f"域名 {new_domain} 解析到 {', '.join(sorted(resolved))}, 这台机器不在其中 —— "
            "先把 DNS 指过来 (用 Cloudflare 的话改成 DNS only / 关掉橙云代理)。换域名要重新签发"
            "证书, 而 Let's Encrypt 必须能从新域名访问到本机的 80 端口"
        )
    return True, ""

def _domain_pipeline(new_domain: str, progress: Any=None) -> tuple[list[dict], str]:  # noqa: ANN401
    """换域名的完整闭环。返回 (步骤, 错误)；失败时分别报告部署与运行回退结果。."""
    steps: list[dict] = []
    total = 1 + len(apply.STEP_NAMES) + 1

    def record(name: str, ok: bool, detail: str) -> None:  # noqa: FBT001
        """record。."""
        steps.append({"name": name, "ok": ok, "detail": detail, "ms": 0})
        if progress is not None:
            progress(len(steps), total, detail)

    # ---- 1) 证书: 放在配置锁**外面** (certbot 最长 300 秒, 不能把整个面板按住) ----
    ok, detail, cert_state = services.install_cert(new_domain)  # noqa: RUF059
    if services.is_prod() and cert_state.get("type") != "letsencrypt":
        record("申请 TLS 证书", False, detail)  # noqa: FBT003
        return steps, (
            f"新域名没能拿到受信任证书 ({detail}) —— 面板保持原样, 未做任何改动。"
            "多半是 DNS 还没指到本机, 或者 80 端口被防火墙/安全组挡着"
        )
    record("申请 TLS 证书", True, detail)  # noqa: FBT003

    # Lock order: apply -> short configuration transaction. Keep verification and
    # compensation in the same interval so another apply cannot slip between them.
    with _APPLY_RUN_LOCK:
        with config.locked():
            state = load_state()
            old_domain = (state.get("domain") or "").strip()
            old_cert = copy.deepcopy(state.get("cert") or {})
            state["domain"] = new_domain
            state["cert"] = cert_state
            pending = state.get("pending_change") or {}
            if pending.get("kind") == "domain" and pending.get("state") == "applying":
                pending["target"] = change_guard.fingerprint(state, pending["keys"])
            save_state(state)
        landed = apply.reapply(
            state,
            progress=lambda index, _t, name: (
                progress(index + 2, total, name) if progress is not None else None
            ),
        )
        steps.extend(landed)
        failed = apply.failures(landed)
        reason = f"配置落地失败 ({failed[0]['name']}: {failed[0]['detail']})" if failed else ""
        if not reason and services.is_prod():
            reachable, why = services.probe_public_panel(new_domain, 443, timeout=15)
            if not reachable:
                reason = f"新域名访问不通 ({why})"
            else:
                record("验证新域名", True, why)  # noqa: FBT003
        elif not reason:
            record("验证新域名", True, "跳过 (非生产环境, 无 nginx / 公网入口)")  # noqa: FBT003
        if reason:
            rolled = _rollback_domain(old_domain, old_cert)
            steps.extend(rolled)
            result = (f"已回滚, 面板仍在 {old_domain}" if all(x["ok"] for x in rolled)
                      else "回滚未完成，请通过原入口或服务器终端检查诊断")  # noqa: RUF001
            return steps, f"{reason} —— {result}"
        with config.locked():
            fresh = load_state()
            fresh["steps"] = steps
            save_state(fresh)
    return steps, ""

def _rollback_domain(old_domain: str, old_cert: dict) -> list[dict]:
    """Restore the domain without holding config.locked() across service operations."""
    with _APPLY_RUN_LOCK:
        with config.locked():
            state = load_state()
            state["domain"] = old_domain
            state["cert"] = old_cert
            save_state(state)
        try:
            reverted = apply.reapply(state)
            ok = not apply.failures(reverted)
            detail = (f"域名 / 证书 / 配置已退回 {old_domain or '(IP 访问)'}" if ok else
                      f"回滚未完成，请检查诊断: {apply.failures(reverted)[0]['name']}")  # noqa: RUF001
        except Exception as exc:  # noqa: BLE001
            ok, detail = False, f"回滚异常，请通过服务器终端恢复: {type(exc).__name__}: {exc}"  # noqa: RUF001
    return [{"name": "回滚到原域名", "ok": ok, "detail": detail, "ms": 0}]

def _run_domain_job(job_id: str, new_domain: str, identity: str = "") -> None:
    steps: list[dict] = []
    error = ""
    try:
        steps, error = _domain_pipeline(
            new_domain,
            progress=lambda index, total, name: _job_update(
                job_id, index=index, total=total, current=name,
            ),
        )
        if not error:
            record = {"name": "新域名已生效", "ok": True, "detail": f"面板现在跑在 {new_domain}", "ms": 0}
            steps.append(record)
    except Exception as exc:  # noqa: BLE001 — 后台任务不能把异常吞成"静默失败"
        error = f"{type(exc).__name__}: {exc}"
    if identity:
        change_guard.finish(identity, steps, error)
    _finish_job(job_id, steps, error)

def _domain_change_sync(new_domain: str, request: Request, handoff: str) -> dict:
    """同步落地 (ZP_APPLY_ASYNC=0, 测试 / 本地排查用)。."""
    steps, error = _domain_pipeline(new_domain)
    with config.locked():
        fresh = load_state()
        body = _dashboard_body(fresh, request)
    body["steps"] = steps
    body["ok"] = not error
    body["detail"] = error or f"域名已更换为 {new_domain}"
    if not error:
        body["redirect"] = {
            "url": _panel_url_for(new_domain),
            "handoff": handoff,
            "ready": True,
        }
    return body



#: 换域名同一时刻只允许一条管道。它要**真的去签一张证书** (Let's Encrypt 有每周签发
#: 上限), 双击/重试各起一条 = 签两次 + 两条 reapply 互相回滚。
_DOMAIN_GATE = threading.Lock()


@router.post("/api/domain")
def change_domain(payload: DomainIn, request: Request) -> Any:  # noqa: ANN401
    """换域名 (门控版入口, 见 _change_domain_impl)。."""
    if not _DOMAIN_GATE.acquire(blocking=False):
        return _err("已有换域名任务在进行中, 请等它结束 (证书签发不能并发)", 409)
    try:
        return _change_domain_impl(payload, request)
    finally:
        _DOMAIN_GATE.release()

def _change_domain_impl(payload: DomainIn, request: Request) -> Any:  # noqa: ANN401, C901, PLR0911, PLR0912
    """换面板域名: 预检 DNS → 签发证书 → 重写配置 → 热重载 → 验证 → 自动跳转。.

    两件 setup 那次域名流程不需要、这里必须做的事:
      * **先预检**: 新域名解析不到本机就当场拒绝, 别让用户白等一次 certbot;
      * **会回滚**: 只有"新域名上真的能打开面板"才算成功, 否则域名 / 证书 / 配置
        整份退回原样 —— 换域名失败不该让面板彻底进不去。.
    .
    """
    new_domain = _normalize_domain(payload.domain)
    with config.locked():
        state = load_state()
        if not _require_auth(state, request):
            return _err("未登录", 401)
        if not state.get("configured"):
            return _err("请先完成初始化", 409)
        current = (state.get("domain") or "").strip()
        if not new_domain:
            return _err("请输入新域名")
        if _is_ip(new_domain) or not _DOMAIN_RE.match(new_domain):
            return _err("请输入域名 (示例: proxy.example.com) —— 换域名要的是能签证书的域名")
        if new_domain == current:
            return _err("与当前域名相同, 无需更换")
        with _APPLY_JOBS_LOCK:
            running_elsewhere = any(job.get("kind") == "domain" and job.get("state") == "running"
                                    and job.get("home") == paths()["home"]
                                    and job.get("owner") != _job_owner(request.cookies.get(SESSION_COOKIE) or "")
                                    for job in _APPLY_JOBS.values())
        if running_elsewhere:
            return _err("已有其他会话的换域名任务在进行中，请等它结束", 409)  # noqa: RUF001
        running = _running_job(request, kind="domain")
        if running is not None:
            body = _dashboard_body(state, request)
            body.update({"ok": True, "detail": "已有换域名任务在进行中", "steps": [], "job": running})
            return body

    ok, why = _domain_preflight(new_domain, current)
    if not ok:
        return _err(why, 400)

    with config.locked():
        state = load_state()
        if not _require_auth(state, request):
            return _err("未登录", 401)
        if state.get("domain") != current:
            return _err("预检期间域名已变化，请刷新后重试", 409)  # noqa: RUF001
        if payload.require_confirmation and not 30 <= payload.confirmation_timeout <= 300:  # noqa: PLR2004
            return _err("确认时限应在 30–300 秒之间", 400)  # noqa: RUF001
        identity = change_guard.begin(state, state, "domain", ["domain", "cert"], payload.confirmation_timeout) if payload.require_confirmation else ""  # noqa: E501
        handoff = _issue_handoff(state, request)
        config.audit(
            state, "domain_change", f"{current} → {new_domain}", actor=_client_ip(request),
        )
        save_state(state)

    if not _apply_async_enabled():
        body = _domain_change_sync(new_domain, request, handoff)
        if identity:
            change_guard.finish(identity, body.get("steps", []), "" if body.get("ok") else body.get("detail", "部署失败"))  # noqa: E501
            body["pending_change"] = change_guard.view(load_state())
        return body

    job_id, job = _new_job(
        request, 1 + len(apply.STEP_NAMES) + 1, "申请 TLS 证书", kind="domain",
    )
    try:
        threading.Thread(
            target=_run_domain_job,
            args=(job_id, new_domain, identity),
            name=f"zp-domain-{job_id}",
            daemon=True,
        ).start()
    except Exception:
        if identity:
            change_guard.finish(identity, [], "换域名任务启动失败")
        _finish_job(job_id, [], "换域名任务启动失败")
        raise
    with config.locked():
        body = _dashboard_body(load_state(), request)
    body.update(
        {
            "ok": True,
            "detail": f"已开始更换域名为 {new_domain}",
            "steps": [],
            "job": _job_snapshot(job),
            "redirect": {"url": _panel_url_for(new_domain), "handoff": handoff, "ready": False},
        },
    )
    return body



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
        with config.locked():
            fresh = load_state()
            # 下载在锁外跑了好一会儿, 期间用户可能改过开关 —— 只并回下载写过的字段
            geodata.merge_result(fresh, state, ok)
            config.audit(
                fresh,
                "geodata_update" if ok else "geodata_update_failed",
                detail[:190],
                actor=actor,
            )
            save_state(fresh)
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
        with config.locked():
            fresh = load_state()
            fresh["steps"] = steps
            save_state(fresh)
    except Exception as exc:  # noqa: BLE001 — 后台任务不能把异常吞成"静默失败"
        error = f"{type(exc).__name__}: {exc}"
        steps = steps or [{"name": "核对并更新 GeoIP 数据", "ok": False, "detail": error, "ms": 0}]
        # 意外异常 (不是 update 自己 return False 的那种失败) 走不到上面的存档路径,
        # 但失败原因一样要落地: 否则 toast 闪 2.4 秒之后, 卡片上只剩"数据未下载",
        # 用户完全不知道发生了什么。用户的 "OSError: [Errno 18] Invalid
        # cross-device link" 就属于这一类 —— 它没被记进 state, 所以面板上查不到。
        try:
            with config.locked():
                broken = load_state()
                geo = broken.setdefault("geodata", {})
                geo["last_attempt"] = int(time.time())
                geo["last_error"] = error[:300]
                config.audit(broken, "geodata_update_failed", error[:190], actor=actor)
                save_state(broken)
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
    except Exception:
        _GEO_UPDATE_LOCK.release()   # 线程没起来就别把锁留着 (否则再也下不了)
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

    # 直接刷新缓存
    update_status = update.status(force=True)
    geo_status = geodata.status(state)
    return {
        **update_status,
        "geo": geo_status,
    }



# ---------------------------------------------------------------- 订阅 / 二维码

@router.get("/sub/{token}")
async def subscribe(token: str, request: Request, format: str = "base64", rules: str = "", client: str = "") -> Any:  # noqa: A002, ANN401
    """subscribe。."""
    return await to_thread.run_sync(
        _subscribe, token, format, rules, client, limiter=request.app.state.client_subscriptions,
    )

def _subscribe(token: str, format: str, rules: str, client: str) -> Any:  # noqa: A002, ANN401
    state = load_state()
    # 先按字节比: hmac.compare_digest 对**非 ASCII 的 str** 会抛 TypeError
    # (`/sub/中文` 就是一个 500)。encode 之后长度不同也不会漏出异常。
    if not state["configured"] or not hmac.compare_digest(
        token.encode("utf-8", "replace"),
        str(state.get("subscription_token") or "").encode("utf-8", "replace"),
    ):
        return _err("无效订阅", 404)
    # rules 参数可对单个客户端覆盖分流模板 (?rules=smart|global|direct)
    if client not in ("", "android") or (client == "android" and not share_links.is_singbox_format(format)):
        return _err("不支持的客户端配置组合", 400)
    try:
        effective = apply.subscription_state(state)
    except apply.SubscriptionUnavailableError as exc:
        return _err(str(exc), 503)
    if client == "android":
        body, media_type = share_links.singbox_android_profile(effective, rules), "application/json; charset=utf-8"
    else:
        body, media_type = share_links.subscription_body(effective, format, rules)
    headers = {
        # 客户端按此周期自动刷新订阅 (小时), 节点启停/端口变更自动同步  # noqa: ERA001
        "profile-update-interval": "12",
        "cache-control": "no-store",
    }
    userinfo = share_links.subscription_userinfo(services.xray_stats(state, background=True))
    if userinfo:
        headers["subscription-userinfo"] = userinfo
    if format.lower() in ("clash", "mihomo", "yaml", "yml"):
        headers["content-disposition"] = 'attachment; filename="zeroproxy.yaml"'
    elif share_links.is_singbox_format(format):
        filename = "zeroproxy-android.json" if client == "android" else "zeroproxy-singbox.json"
        headers["content-disposition"] = f'attachment; filename="{filename}"'
    return Response(body, media_type=media_type, headers=headers)

class _CrispSvgPathImage(qrcode.image.svg.SvgPathImage):
    """矢量二维码: 关掉边缘抗锯齿, 放大缩小都是硬边方块 (位图缩小会糊成一片)。."""

    QR_PATH_STYLE = {**qrcode.image.svg.SvgPathImage.QR_PATH_STYLE, "shape-rendering": "crispEdges"}  # noqa: RUF012

def _qr_response(data: str, size: int = 8, img: str = "png") -> Response:
    """二维码图片。.

    `img=png` (默认) 给"保存图片"用; `img=svg` 给屏幕显示用 —— 面板里的二维码是
    矢量缩放的, 位图被 CSS 缩到卡片宽度后会糊成一团, 手机上扫码容易失败。.
    .
    """
    size = max(2, min(int(size), 20))
    qc = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_M, box_size=size, border=2)
    qc.add_data(data)
    headers = {"cache-control": "no-store"}
    if (img or "png").lower() == "svg":
        buf = io.BytesIO()
        qc.make_image(image_factory=_CrispSvgPathImage).save(buf)
        return Response(buf.getvalue(), media_type="image/svg+xml", headers=headers)
    png = qc.make_image(image_factory=qrcode.image.pil.PilImage)
    buf = io.BytesIO()
    png.save(buf, format="PNG")
    return Response(buf.getvalue(), media_type="image/png", headers=headers)

def _qr_png(data: str, size: int = 8) -> Response:
    return _qr_response(data, size, "png")

@router.get("/api/nodes/{node_id}/qr")
def qr(node_id: str, request: Request, size: int = 8, img: str = "png") -> Any:  # noqa: ANN401
    """qr。."""
    if node_id not in NODE_IDS and not node_id.startswith("chain-"):
        return _err("未知节点", 404)
    state = load_state()
    if not _require_auth(state, request):
        return _err("未登录", 401)
    served = _served_state(state)
    if served is None:
        return _err("回滚未完成，当前没有可确认的运行配置", 503)  # noqa: RUF001
    link = share_links.share_links(served).get(node_id, "")
    if not link:
        return _err("节点不可用", 409)
    return _qr_response(link, size, img)

@router.get("/api/subscription/qr")
def subscription_qr(request: Request, size: int = 8, format: str = "base64", img: str = "png", client: str = "") -> Any:  # noqa: A002, ANN401
    """订阅二维码 (前端卡片上的「二维码」按钮; 之前误把 URL 当图片地址)。."""
    state = load_state()
    if not _require_auth(state, request):
        return _err("未登录", 401)
    if client not in ("", "android") or (client == "android" and not share_links.is_singbox_format(format)):
        return _err("不支持的客户端配置组合", 400)
    url = share_links.subscription_url(request, state)
    if (format or "base64").lower() != "base64":
        url = f"{url}?format={format}"
    if client == "android":
        url += "&client=android"
    return _qr_response(url, size, img)

@router.get("/api/chain/exit/qr")
def chain_exit_qr(request: Request, size: int = 6, img: str = "png") -> Any:  # noqa: ANN401
    """落地端配对码的二维码 (另一台机器的摄像头直接扫, 省掉手抄 300 字符)。."""
    state = load_state()
    if not _require_auth(state, request):
        return _err("未登录", 401)
    code = chain.exit_code(state)
    if not code:
        return _err("本机还没有作为落地端的凭据, 请先生成配对码", 409)
    return _qr_response(code, size, img)

def _landing_body(state: dict, request: Request, after: Any=None, on_result: Any=None) -> dict:  # noqa: ANN401
    """改配置后的统一回执: 仪表盘数据 + 同步步骤 / 后台任务描述。.

    同步模式 (ZP_APPLY_ASYNC=0) 里 `steps` 是完整的七步结果; 异步模式里
    `steps` 为空数组、`job` 有值, 前端据此轮询进度 —— 两种形状前端都认。.
    .
    """
    identity = _arm_request_change(state, request)
    if identity:
        previous_result = on_result
        def on_result(steps: Any, error: Any) -> Any:  # noqa: ANN401
            """on_result。."""
            extra = []
            try:
                if previous_result is not None:
                    extra = previous_result(steps, error)
            except Exception as exc:
                change_guard.finish(identity, steps, f"补偿异常: {type(exc).__name__}: {exc}")
                raise
            change_guard.finish(identity, [*steps, *extra], error)
            return extra
    steps, job = _reapply_job(state, request, after=after, on_result=on_result)
    if on_result is not None:
        state = load_state()
    body = _dashboard_body(state, request)
    body["steps"] = steps
    if job is not None:
        body["job"] = job
    return body


__all__ = sorted(n for n in globals() if not n.startswith("__"))  # noqa: PLE0605
