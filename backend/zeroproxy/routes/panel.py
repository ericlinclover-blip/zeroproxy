"""面板主路由: setup / 登录 / 仪表盘 / 节点 / 设置应用 / 分流 / 订阅 / 二维码。诊断、系统操作与备份已拆至 diagnostics / system_routes / maintenance 子模块, 历史名字仍可从本模块导入 (见文件尾)。."""  # noqa: CPY001.
from typing import Any

from .common import *  # noqa: F403


@router.post("/api/setup")
def setup(payload: SetupIn, request: Request) -> Any:  # noqa: ANN401, C901, D401, PLR0911, PLR0912, PLR0915, RUF100
    """setup。."""  # noqa: D401
    domain = payload.domain.strip().lower().rstrip(".")
    username = payload.username.strip()
    password = payload.password

    if not domain:
        # v5.1.0 无域名首通: 留空时自动回填本机公网 IP (先读缓存快照, 再同步探测一次)。
        domain = str(services.public_ip().get("ip") or "").strip()
        if not domain:
            domain = str(services.refresh_public_ip(timeout=5).get("ip") or "").strip()
        if domain and not _is_ip(domain):
            domain = ""  # 回显服务返回了不像 IP 的东西: 当探测失败处理
        if not domain:
            return _err(
                "域名留空, 且没有探测到本机公网 IP —— 请手动填写这台服务器的 IP "
                "(如 203.0.113.5) 或域名 (如 proxy.example.com); 域名之后可随时补填",
            )
    if not (_DOMAIN_RE.match(domain) or _is_ip(domain)):
        return _err("域名格式无效 (可选, 可后补; 示例: proxy.example.com, 留空则自动使用服务器 IP)")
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
                    + "), 但没有可用的引导令牌, 拒绝重新初始化。"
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
            detail = "已在内存中准备, 证书成功后再提交"
            if not services.is_domain(domain):
                # IP 直连模式 (v5.1.0): 443 WS 入口这轮不启用; 补填域名后由换域名流程自动恢复
                detail = "已在内存中准备 (IP 直连模式, 443 入口待补域名)"
                current.setdefault("nodes", {})["vless-ws"] = False
            return True, detail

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
        # 失败形态才结构化: "domain=x" 本身无中文, 成功形态保持原文即可
        setup_kw: dict = {}
        if failed_all:
            setup_kw = {"detail_code": "setup_failed",
                        "detail_params": {"domain": domain, "count": len(failed_all),
                                          "step": failed_all[0]["name"]}}
        config.audit(
            state,
            "setup",
            f"domain={domain}" + (f" · {len(failed_all)} 步失败: {failed_all[0]['name']}" if failed_all else ""),
            actor=username,
            **setup_kw,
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
        login_kw: dict = {}
        if totp_method == "recovery":
            left = totp.public_view(state)["recovery_remaining"]
            detail = f"2fa=recovery (剩余恢复码 {left} 组)"
            login_kw = {"detail_code": "login_2fa_recovery", "detail_params": {"left": left}}
        elif totp_method == "totp":
            detail = "2fa=totp"
        config.audit(state, "login", detail, actor=f"{payload.username}@{ip}", **login_kw)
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
    """Return the running configuration, or None if that cannot be confirmed."""
    try:
        return apply.subscription_state(state)
    except apply.SubscriptionUnavailableError:
        return None


def _node_view(state: dict, traffic: dict | None, states: dict | None = None) -> list[dict]:  # noqa: F811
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
        probe = entry.get("last_probe") or {}  # noqa: F811
        label = (entry.get("label") or "").strip() or entry.get("host", "")
        out.append(
            {
                "id": nid,
                "name": f"链式 · {label}",
                "protocol": "VLESS",
                "transport": (
                    "链式中转 (Reality · 内层 QUIC)"
                    if (entry.get("transport") or "reality") == "hysteria2"
                    else "链式中转 (Reality · 内层 Reality)"
                ),
                "security": f"经落地 {entry.get('host')}:{entry.get('port')}",
                "service": "xray",
                "desc": (
                    f"客户端连本机 {view['domain']}:{entry.get('local_port')}, "
                    f"出口 IP 是落地服务器 {entry.get('host')}"
                    + (" · 已设为默认出口 (客户端默认走这条链, 主力节点仍从本机出网)" if entry.get("default_out") else "")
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
        probe = entry.get("last_probe") or {}  # noqa: F811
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
    grants_view = []
    if bool(exit_cfg.get("enabled")) and bool(exit_cfg.get("uuid")):
        for grant in exit_cfg.get("grants") or []:
            if not isinstance(grant, dict) or not grant.get("id"):
                continue
            grants_view.append(
                {
                    "id": str(grant["id"]),
                    "name": str(grant.get("name") or grant["id"]),
                    "credential": str(grant.get("uuid") or "")[:8],
                    "code": chain.exit_code(state, grant=grant),
                    "created_at": int(grant.get("created_at") or 0),
                },
            )
    return {
        "exit": {
            "enabled": bool(exit_cfg.get("enabled")) and bool(exit_cfg.get("uuid")),
            "port": int(exit_cfg.get("port") or chain.DEFAULT_EXIT_PORT),
            "label": exit_cfg.get("label", ""),
            "created_at": int(exit_cfg.get("created_at") or 0),
            "cascade": bool(exit_cfg.get("cascade")),
            "code": code,
            "credential": (exit_cfg.get("uuid") or "")[:8],  # 只给前 8 位, 够用来认"是不是同一份"
            "grants": grants_view,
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
        "failover_from": str(chain_cfg.get("failover_from") or ""),
        "exit_peers": chain.exit_peers(state),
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

def _dashboard_body(state: dict, request: Request, traffic: dict | None = None) -> dict:  # noqa: F811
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
            "singbox_ios": f"{sub}?format=singbox&client=ios",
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
        "ai": {
            "enabled": bool((state.get("ai") or {}).get("enabled", True)),
            "auto_enabled": bool((state.get("ai") or {}).get("auto_enabled", False)),
            "preferred_node": str((state.get("ai") or {}).get("preferred_node") or ""),
            "subscription_rev": int((state.get("ai") or {}).get("subscription_rev") or 0),
        },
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
        "runtime": {**(state.get("runtime") or {}), "can_restore": os.path.isfile(os.path.join(paths()["data_dir"], "runtime-last-good.json"))},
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
    # 上次诊断 / 上次面板侧探测 (P4): 刷新页面后前端靠这两个字段回显诊断卡。
    body["last_diagnose"] = state.get("last_diagnose")
    body["last_panel_probe"] = state.get("last_panel_probe")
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
    # AI 小核心总开关 (Phase 0 影子模式; 数据在独立 data/ai/ai.db, 见 ai.py)
    ai_core_enabled: bool | None = None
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
        congestion_changed = payload.hysteria_congestion is not None and payload.hysteria_congestion != state["hysteria_congestion"]
        obfs_cur = bool((state.get("hysteria_obfs") or {}).get("enabled"))
        obfs_changed = payload.hysteria_obfs_enabled is not None and bool(payload.hysteria_obfs_enabled) != obfs_cur
        failover_cur = xray_config.chain_failover_mode(state)
        failover_changed = payload.chain_failover is not None and payload.chain_failover != failover_cur
        x_cur = state.get("xhttp") or {}
        xmode_changed = payload.xhttp_mode is not None and payload.xhttp_mode != str(x_cur.get("mode") or "auto")
        xxmux_changed = payload.xhttp_xmux is not None and payload.xhttp_xmux != str(x_cur.get("xmux") or "off")
        xpad_changed = payload.xhttp_padding is not None and bool(payload.xhttp_padding) != bool(x_cur.get("padding"))
        mptcp_changed = payload.mptcp is not None and bool(payload.mptcp) != bool(state.get("mptcp"))
        ai_cur = bool((state.get("ai") or {}).get("enabled", True))
        ai_changed = payload.ai_core_enabled is not None and bool(payload.ai_core_enabled) != ai_cur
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
            return _err("链式多落地高可用模式只能是 off / fallback / leastPing / leastLoad")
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
            # IP 模式下落地端 QUIC SNI 跟随 reality.server_name, 同步刷新防配对码 SNI 漂移
            if (state.get("chain") or {}).get("exit", {}).get("hy_enabled"):
                state["chain"]["exit"]["hy_sni"] = chain_quic.exit_sni(state)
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
            xcfg = state.setdefault("xhttp", {"path": config.XHTTP_PATH, "mode": "auto", "host": "", "xmux": "off", "padding": False})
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

        if ai_changed:
            # AI 小核心只是巡检旁路: 不动服务端配置, 不需要确认/重载 (见 client_rules_only)。
            ai_cfg = state.setdefault("ai", {})
            ai_cfg["enabled"] = bool(payload.ai_core_enabled)
            changed.append(f"ai={'on' if ai_cfg['enabled'] else 'off'}")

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
        # 只有模板/自定义客户端规则/AI 开关跳过应用: 三者都只影响订阅生成或巡检旁路, 不动服务端配置。
        client_rules_only = all(
            item.startswith("template=")  # noqa: PIE810
            or item.startswith("custom_rules")
            or item.startswith("ai=")
            for item in changed
        )
        client_only_steps: list[dict] | None = None
        if client_rules_only:
            steps = _steps_recorder()
            ai_only = all(item.startswith("ai=") for item in changed)
            action_title = (
                "切换分流模板"
                if any(item.startswith("template=") for item in changed)
                else "更新分流规则"
                if any(item.startswith("custom_rules") for item in changed)
                else "切换 AI 小核心"
            )
            steps.append(
                {
                    "name": action_title,
                    "ok": True,
                    "detail": f"{', '.join(changed)} ({'巡检' if ai_only else '订阅'}即刻生效, 未重载服务)",
                    "ms": 0,
                },
            )
            state["steps"] = steps
            save_state(state)
            client_only_steps = steps
        else:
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
                    ["ports", "reality", "xhttp", "mptcp", "hysteria_masquerade", "hysteria_congestion", "hysteria_obfs", "hysteria_ports", "chain", "geodata", "routing", "ai"],
                    payload.confirmation_timeout)
                def callback(steps: Any, error: Any) -> Any:  # noqa: ANN401, D401, RUF100
                    """callback。."""  # noqa: D401
                    change_guard.finish(identity, steps, error)
                    return []
            return _landing_body(state, request, after=open_moved_ports, on_result=callback)
    # PERF-4: _dashboard_body() 含多条子进程探测, 放在 config.locked() 之外执行
    body = _dashboard_body(state, request)
    body["steps"] = client_only_steps
    return body

class RuleAnalysisIn(BaseModel):
    custom_rules: dict[str, list[str]]

@router.post("/api/routing/analyze")
def analyze_routing(payload: RuleAnalysisIn, request: Request) -> Any:  # noqa: ANN401
    """analyze_routing。."""
    state = load_state()
    if not _require_auth(state, request):
        return _err("未登录", 401)
    try:
        result = rule_analysis.analyze(payload.custom_rules, share_links.custom_rules_of(state), share_links.normalize_target)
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
            expected = (pending.get("restore_target") or pending.get("target")) if pending.get("state") in {"rolling_back", "rollback_failed"} else pending.get("target")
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
                config.audit(fresh, "network_rollback_failed" if error else "network_rollback", f"{change_id}: " + (error or "已恢复并验证旧配置"))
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



# ---------------------------------------------------------------- 订阅 / 二维码

@router.get("/sub/{token}")
async def subscribe(token: str, request: Request, format: str = "base64", rules: str = "", client: str = "", exit: str = "") -> Any:  # noqa: A002, ANN401, PLR0913, PLR0917
    """subscribe。."""
    return await to_thread.run_sync(
        _subscribe, token, format, rules, client, exit, limiter=request.app.state.client_subscriptions,
    )

def _subscribe(token: str, format: str, rules: str, client: str, exit: str = "") -> Any:  # noqa: A002, ANN401
    state = load_state()
    # 先按字节比: hmac.compare_digest 对**非 ASCII 的 str** 会抛 TypeError
    # (`/sub/中文` 就是一个 500)。encode 之后长度不同也不会漏出异常。
    if not state["configured"] or not hmac.compare_digest(
        token.encode("utf-8", "replace"),
        str(state.get("subscription_token") or "").encode("utf-8", "replace"),
    ):
        return _err("无效订阅", 404)
    # rules 参数可对单个客户端覆盖分流模板 (?rules=smart|global|direct)
    if client not in ("", "android", "ios") or (client in ("android", "ios") and not share_links.is_singbox_format(format)):
        return _err("不支持的客户端配置组合", 400)
    try:
        effective = apply.subscription_state(state)
    except apply.SubscriptionUnavailableError as exc:
        return _err(str(exc), 503)
    if client in ("android", "ios"):
        body, media_type = share_links.singbox_mobile_profile(effective, rules, exit), "application/json; charset=utf-8"
    else:
        body, media_type = share_links.subscription_body(effective, format, rules, exit_mode=exit)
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
        filename = (
            "zeroproxy-android.json" if client == "android"
            else "zeroproxy-ios.json" if client == "ios"
            else "zeroproxy-singbox.json"
        )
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
def subscription_qr(request: Request, size: int = 8, format: str = "base64", img: str = "png", client: str = "", exit: str = "") -> Any:  # noqa: A002, ANN401, PLR0913, PLR0917
    """订阅二维码 (前端卡片上的「二维码」按钮; 之前误把 URL 当图片地址)。."""
    state = load_state()
    if not _require_auth(state, request):
        return _err("未登录", 401)
    if client not in ("", "android", "ios") or (client in ("android", "ios") and not share_links.is_singbox_format(format)):
        return _err("不支持的客户端配置组合", 400)
    url = share_links.subscription_url(request, state)
    if (format or "base64").lower() != "base64":
        url = f"{url}?format={format}"
    if client in ("android", "ios"):
        url += f"&client={client}"
    mode = (exit or "").strip().lower()
    if mode in share_links.EXIT_MODES:
        url += ("&" if "?" in url else "?") + f"exit={mode}"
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


# ---------------------------------------------------------------- 兼容再导出
#
# 拆分后历史名字仍可从本模块导入 (`from zeroproxy.routes.panel import X`);
# 放在文件尾 (留存名全部就位之后、__all__ 之前) 是为了打破 panel <-> 子模块
# 的循环导入: 子模块顶层 import 本模块的留存名。
from .diagnostics import _GEO_UPDATE_LOCK, _PROBE_CACHE, _PROBE_LOCK, RealityAutoDestIn, _chain_diagnose_items, _check_tcp, _diagnose, _geo_steps, _geodata_update_sync, _run_geo_job, diagnose, diagnose_bundle, geodata_check, geodata_force_check, geodata_update, probe, probe_unlock, reality_auto_dest, reality_candidates, repair, traffic  # noqa: E402, F401, I001
from .maintenance import BackupIn, _backup_decrypt, _backup_encrypt, _backup_passphrase, _backup_payload, _canonical, _raw_request_body, _restore_validate, backup, backup_get_rejected, restore  # noqa: E402, F401
from .system_routes import _DOMAIN_GATE, HANDOFF_TTL, AccountIn, CoreUpdateIn, DomainIn, HandoffIn, NodeEnabledIn, UpdateIn, _change_domain_impl, _domain_change_sync, _domain_pipeline, _domain_preflight, _issue_handoff, _normalize_domain, _panel_url_for, _rollback_domain, _run_domain_job, change_domain, core_update_start, core_update_status, logs, restore_last_good, session_handoff, set_node_enabled, toggle_hopping, toggle_node, update_account, update_start, update_status  # noqa: E402, F401

__all__ = sorted(n for n in globals() if not n.startswith("__"))  # noqa: PLE0605
