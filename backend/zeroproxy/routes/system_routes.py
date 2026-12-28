"""系统操作路由: 节点开关 / 程序与内核更新 / 日志 / 账号 / 域名 / 交接。."""  # noqa: CPY001.
#
# 自 routes/panel.py 按业务域拆出; 历史名字仍可从 zeroproxy.routes.panel 导入
# (见 panel.py 尾部兼容再导出); routes 门面对子模块的 monkeypatch 广播
# 照常覆盖本模块 (routes/__init__.py 的 _subs)。
from typing import Any

from .common import *  # noqa: F403
from .panel import _dashboard_body, _landing_body

# ---------------------------------------------------------------- 配置修改

class NodeEnabledIn(BaseModel):  # noqa: D101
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
            config.audit(state, "runtime_restore", "恢复最近一次成功配置，保留账号、会话和设备注册", actor=_client_ip(request))  # noqa: RUF001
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
            if (
                payload.enabled
                and (entry.get("transport") or "reality") == "hysteria2"
                and not str(entry.get("hy_cert_sha256") or "").strip()
            ):
                return _err(
                    "这条链来自旧版 QUIC 配对码, 没有落地端证书指纹 (无法校验对端身份); "
                    "请让落地端升级后重新生成配对码, 删掉这条再按新码接一次",
                )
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
            next_enabled = not entry.get("enabled", True)
            if (
                next_enabled
                and (entry.get("transport") or "reality") == "hysteria2"
                and not str(entry.get("hy_cert_sha256") or "").strip()
            ):
                return _err(
                    "这条链来自旧版 QUIC 配对码, 没有落地端证书指纹 (无法校验对端身份); "
                    "请让落地端升级后重新生成配对码, 删掉这条再按新码接一次",
                )
            entry["enabled"] = next_enabled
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

class UpdateIn(BaseModel):
    """一键更新的可选项。.

    `core` 默认 False: 内核 (Xray / Hysteria 2) 升级会改变配置语义, 只由用户在
    面板上显式勾选才会执行 —— 详见 update.start 的说明。.
    .
    """

    core: bool = False


class SigningModeIn(BaseModel):
    """切换发布签名验证模式 (默认 enforce 强制; 紧急逃生可临时切 shadow)。."""

    mode: str


# ---------------------------------------------------------------- 程序更新

@router.get("/api/update")
def update_status(request: Request, force: int = 0) -> Any:  # noqa: ANN401
    """查看当前版本 / 远端最新版本 / 上次升级进度 (只读)。."""
    with config.locked():
        state = load_state()
        if not _require_auth(state, request):
            return _err("未登录", 401)
        signing_mode = update.signing_mode(state)
    body = update.status(force=bool(force))
    body["signing_mode"] = signing_mode
    return body


@router.post("/api/update/signing-mode")
def set_signing_mode(payload: SigningModeIn, request: Request) -> Any:  # noqa: ANN401
    """紧急逃生开关: 在 enforce(默认强制) 与 shadow(仅记录不拦截) 间切换并写审计日志。."""
    from zeroproxy import release_signing  # noqa: PLC0415

    target = (payload.mode or "").strip().lower()
    if target not in release_signing.VALID_MODES:
        return _err("无效的签名模式, 仅支持 enforce 或 shadow", 400)
    with config.locked():
        state = load_state()
        if not _require_auth(state, request):
            return _err("未登录", 401)
        prev = release_signing.effective_mode(state)
        state["release_signing"] = {"mode": target}
        if prev != target:
            detail = (
                f"{prev} → {target} (已降级为影子模式, 仅记录不拦截)"
                if target == release_signing.MODE_SHADOW
                else f"{prev} → {target} (已恢复 Ed25519 强制验签)"
            )
            config.audit(state, "release_signing_mode", detail, actor=_client_ip(request))
            save_state(state)
    return {"ok": True, "mode": target, "previous": prev}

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

class CoreUpdateIn(BaseModel):  # noqa: D101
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



# ---------------------------------------------------------------- 面板设置 (账号 / 域名)  # noqa: ERA001

#: 换域名后把浏览器带到新地址用的一次性票据: 单次有效, 10 分钟过期。
HANDOFF_TTL = 600
#: 换域名的步骤总数 (进度条用): 证书 → 配置落地 (apply.STEP_NAMES) → 验证新域名


class AccountIn(BaseModel):
    """改面板账号 / 密码 (两个都可选: 只改用户名、只改密码、或一起改)。."""

    current_password: str
    username: str | None = None
    new_password: str | None = None

class DomainIn(BaseModel):  # noqa: D101
    require_confirmation: bool = False
    confirmation_timeout: int = 90
    domain: str

class HandoffIn(BaseModel):  # noqa: D101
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
            if entry:  # A2-5: 仅真清理了过期票据才落盘, 无效令牌不写盘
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
            config.audit(state, "account_update_failed", "当前密码不正确", actor=_client_ip(request),
                         detail_code="account_wrong_password")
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

def _domain_pipeline(new_domain: str, progress: Any=None) -> tuple[list[dict], str]:  # noqa: ANN401, C901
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
            # 落地端开启 QUIC 时同步更新 hy_sni, 避免换域名后证书 SAN 变了而配对码仍带旧 SNI
            if (state.get("chain") or {}).get("exit", {}).get("hy_enabled"):
                state["chain"]["exit"]["hy_sni"] = chain_quic.exit_sni(state)
            # IP 直连 → 真实域名 (v5.1.0): 自动恢复 setup 时停用的 443 WS 入口节点
            if services.is_domain(new_domain) and not services.is_domain(old_domain):
                flags = state.get("nodes")
                if isinstance(flags, dict) and flags.get("vless-ws") is False:
                    flags["vless-ws"] = True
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
        config.mutate_state(lambda st: st.update(steps=steps))
    return steps, ""

def _rollback_domain(old_domain: str, old_cert: dict) -> list[dict]:
    """Restore the domain without holding config.locked() across service operations."""
    with _APPLY_RUN_LOCK:
        state = config.mutate_state(lambda st: st.update(domain=old_domain, cert=old_cert))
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
        identity = change_guard.begin(state, state, "domain", ["domain", "cert"], payload.confirmation_timeout) if payload.require_confirmation else ""
        handoff = _issue_handoff(state, request)
        config.audit(
            state, "domain_change", f"{current} → {new_domain}", actor=_client_ip(request),
        )
        save_state(state)

    if not _apply_async_enabled():
        body = _domain_change_sync(new_domain, request, handoff)
        if identity:
            change_guard.finish(identity, body.get("steps", []), "" if body.get("ok") else body.get("detail", "部署失败"))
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
