from .defaults import *  # noqa: D100, F403
from .store import paths

# ---------------------------------------------------------------- 审计日志
#
# 面板上的「操作记录」是运维时最有用的一块信息 (谁在什么时候改了什么)。这里做四件事:
#   1. 每条记录带**单调递增的 id** —— 面板按游标分页, 新记录不断进来也不会让翻页错位;
#   2. 动作名 → 中文名 + 分类登记在**服务端** (AUDIT_ACTIONS): 面板只负责画, 新增一个
#      动作不会留下"面板上还是一串英文代号"的尾巴;
#   3. 同一条记录在窗口内重复发生就**合并计数** —— 被扫登录失败时, 几百条一模一样的
#      login_failed 会把环形缓冲刷满, 把真正重要的操作挤出去;
#   4. 滚出缓冲区的记录落到 data/audit.log (NDJSON), 不再无声丢弃。

#: 动作 → (中文名, 分类)。分类决定面板上的筛选分组。
AUDIT_ACTIONS: dict[str, tuple[str, str]] = {
    "setup": ("初始化部署", "config"),
    "login": ("登录面板", "auth"),
    "login_failed": ("登录失败", "auth"),
    "login_totp_failed": ("两步验证失败", "auth"),
    "logout": ("退出登录", "auth"),
    "logout_all": ("吊销全部会话", "auth"),
    "session_revoke": ("注销指定会话", "auth"),
    "account_update": ("修改管理员账号", "auth"),
    "account_update_cli": ("终端修改管理员账号", "auth"),
    "account_update_failed": ("修改管理员账号失败", "auth"),
    "subscription_rotate": ("轮换订阅链接令牌", "auth"),
    "totp_setup": ("初始化两步验证", "auth"),
    "totp_enable": ("开启两步验证", "auth"),
    "totp_disable": ("关闭两步验证", "auth"),
    "totp_recovery_regen": ("重新生成恢复码", "auth"),
    "totp_reset_cli": ("终端关闭两步验证", "auth"),
    "handoff_login": ("交接票据登录", "auth"),
    "settings": ("修改设置", "config"),
    "domain_change": ("修改面板域名", "config"),
    "network_confirm": ("保留网络变更", "config"),
    "network_rollback": ("恢复网络变更", "config"),
    "network_rollback_failed": ("网络回滚失败", "config"),
    "runtime_restore": ("恢复运行配置", "config"),
    "toggle_node": ("启停节点", "config"),
    "toggle_hopping": ("端口跳跃", "config"),
    "apply": ("重新应用配置", "config"),
    "repair": ("一键修复", "config"),
    "chain_exit": ("落地端设置", "chain"),
    "chain_exit_grant_add": ("新增入口授权", "chain"),
    "chain_exit_grant_rotate": ("轮换入口授权", "chain"),
    "chain_exit_grant_delete": ("吊销入口授权", "chain"),
    "chain_add": ("接入落地端", "chain"),
    "chain_update": ("修改落地端", "chain"),
    "chain_repair_failed": ("配对更新失败", "chain"),
    "chain_repair": ("更新配对参数", "chain"),
    "chain_probe": ("落地端测速", "chain"),
    "chain_delete": ("断开落地端", "chain"),
    "chain_warmup": ("预热入口链路", "chain"),
    "chain_warmup_failed": ("链路预热失败", "chain"),
    "chain_fallback": ("默认出口故障转移", "chain"),
    "chain_transport": ("切换内层传输", "chain"),
    "chain_quic_pin_blocked": ("链路证书钉扎拦截", "chain"),
    "chain_quic_pin_warning": ("链路证书钉扎告警", "chain"),
    "device_pair": ("生成客户端配对码", "device"),
    "device_add": ("客户端接入", "device"),
    "device_credentials": ("下发客户端凭据", "device"),
    "client_core": ("切换客户端内核", "device"),
    "device_rename": ("重命名客户端", "device"),
    "device_toggle": ("客户端总开关", "device"),
    "device_template": ("客户端分流模板", "device"),
    "device_remove": ("移除客户端", "device"),
    "wireguard_settings": ("WireGuard 设置", "config"),
    "wireguard_awg_reseed": ("重置 AmneziaWG 混淆参数", "config"),
    "wireguard_peer_add": ("新增 WireGuard 客户端", "device"),
    "wireguard_peer_update": ("修改 WireGuard 客户端", "device"),
    "wireguard_peer_remove": ("移除 WireGuard 客户端", "device"),
    "wireguard_peer_rotate": ("轮换 WireGuard 密钥", "device"),
    "wireguard_one_time": ("生成 WireGuard 一次性链接", "device"),
    "wireguard_expire": ("WireGuard 客户端到期", "device"),
    "geodata_update": ("更新 GeoIP 数据", "data"),
    "geodata_update_failed": ("GeoIP 更新失败", "data"),
    "geodata_auto": ("自动更新 GeoIP", "data"),
    "backup": ("导出备份", "data"),
    "restore": ("从备份恢复", "data"),
    "handoff_ip_mismatch": ("交接票据来源 IP 不符", "auth"),
    "update": ("升级面板", "system"),
    "release_signing_mode": ("切换发布签名模式", "system"),
    "release_signing_blocked": ("发布签名验签拦截", "system"),
    "renew_cert": ("证书续期", "system"),
    "cert_auto_renew": ("自动续期证书", "system"),
    "audit_clear": ("清空操作记录", "data"),
    "ai_switch_node": ("AI 切换主力节点", "config"),
    "ai_restart_kernel": ("AI 重启代理内核", "config"),
    "ai_refresh_sub": ("AI 刷新订阅", "config"),
    "ai_auto_action": ("AI 自动执行动作", "config"),
    "ai_rollback": ("AI 决策回滚", "config"),
    "ai_policy": ("AI 自动动作策略", "config"),
}

#: 分类 → 中文名。字典顺序就是面板上筛选按钮的顺序。
AUDIT_CATEGORIES: dict[str, str] = {
    "auth": "安全",
    "config": "配置",
    "chain": "链路",
    "device": "客户端",
    "data": "数据",
    "system": "程序",
    "other": "其它",
}

#: 失败的动作: 除了 `*_failed` 这个约定, 还有这几个写法不规则的。
AUDIT_FAILING = {"login_failed", "geodata_update_failed", "chain_quic_pin_blocked", "release_signing_blocked"}

#: 不可逆 / 影响面大的动作: 面板上单独标一下, 方便回看"谁动过这一下"。
#: 设备被移除 = 那台机器上的代理立刻失效 (不能靠"再装一次"恢复), 值得单独标出来。
AUDIT_RISK = {
    "setup", "restore", "update", "release_signing_mode", "logout_all", "session_revoke",
    "account_update", "account_update_cli", "domain_change", "subscription_rotate",
    "totp_disable", "totp_recovery_regen", "totp_reset_cli",
    "chain_delete", "audit_clear", "device_remove",
    "wireguard_peer_remove", "wireguard_peer_rotate",
}

AUDIT_MAX = 500             # state.json 里保留的条数 (再老的滚进 audit.log)
AUDIT_COALESCE_S = 60       # 同一条记录在这个窗口内重复出现就合并计数
AUDIT_LOG_MAX = 1_000_000   # data/audit.log 超过 1 MB 时轮转一次 (audit.log.1)


def audit_log_path() -> str:
    """audit_log_path。."""
    return os.path.join(paths()["data_dir"], "audit.log")

def _archive_audit(entries: list[dict]) -> None:
    """把滚出环形的记录追加到 data/audit.log (每行一条 JSON)。.

    只写不读: 面板里查的是最近 500 条, 更早的用这个文件查 (grep / 直接下载)。
    任何写失败都不能影响主流程 —— 审计是"尽量留痕", 不该让一次登录失败因为它报 500。.
    .
    """
    path = audit_log_path()
    try:
        # data 目录在正常启动时已存在; 这里补一次是为了"审计先于任何写盘"的路径
        # (例如迁移脚本 / 首次登录失败) 也能落下一条记录。
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if os.path.exists(path) and os.path.getsize(path) > AUDIT_LOG_MAX:
            os.replace(path, path + ".1")
        # 审计记录里有 actor (IP / 用户名) 与失败登录的用户名: 默认 umask 下会是 0644,
        # 同机其它用户就能读到。用 os.open 明确 0600 创建 (已有文件也顺手收紧)。
        fd = os.open(path, os.O_CREAT | os.O_WRONLY | os.O_APPEND, 0o600)
        with os.fdopen(fd, "a", encoding="utf-8") as fh:
            fh.writelines(json.dumps(e, ensure_ascii=False) + "\n" for e in entries)
        with contextlib.suppress(OSError):
            os.chmod(path, 0o600)
    except (OSError, TypeError, ValueError):
        pass

def audit(  # noqa: PLR0913
    state: dict,
    action: str,
    detail: str = "",
    actor: str = "",
    *,
    detail_code: str = "",
    detail_params: dict | None = None,
) -> None:
    """追加一条审计记录 (仅改内存态, 由调用方决定何时 save_state)。.

    `detail_code` / `detail_params` 是结构化详情: 前端按当前语言用模板渲染
    (i18n-dict.js 的 DETAIL_TEMPLATES), `detail` 退为中文回退与搜索素材。
    只在 detail_code 非空时写入这两个字段 —— 历史记录没有它们, 视图层按
    缺失处理 (回退 detail 原文)。
    .
    """
    entries = state.setdefault("audit", [])
    now = int(time.time())
    detail = detail[:200]
    actor = actor[:64]
    # 与 params 同类降级: **kwargs 展开路径不受 mypy 约束, 非 str detail_code
    # (如 None) 同样不可信 —— 结构化信息存疑时整体走 detail 中文回退。
    code = detail_code[:48] if isinstance(detail_code, str) else ""
    params: dict[str, str] = {}
    if code:
        if isinstance(detail_params, dict):
            params = {str(k): str(v)[:120] for k, v in detail_params.items()}
        else:
            # **kwargs 展开路径 (panel.py 的 setup_kw/login_kw) 不受 mypy 约束:
            # params 非 dict 时结构化信息不可信 —— 整体降级为 detail 中文回退。
            # 审计是"尽量留痕", 不该让一次主流程因为它报 500 (非 dict 的
            # .items() 会直接 AttributeError)。
            code = ""

    last = entries[-1] if entries else None
    if (
        isinstance(last, dict)
        and last.get("action") == action
        and last.get("detail") == detail
        and last.get("actor") == actor
        and (last.get("detail_code") or "") == code
        and (last.get("detail_params") or {}) == params
        and now - int(last.get("ts") or 0) <= AUDIT_COALESCE_S
    ):
        # 同一件事在窗口内又发生了一次 (最典型的是被扫登录失败): 只加计数, 不再
        # 追加新条目 —— 否则几百条重复记录会把 500 条的缓冲刷满, 把真正的操作挤出去
        last["ts"] = now
        last["count"] = int(last.get("count") or 1) + 1
        return

    # 只在真正追加时推进 id —— 被合并掉的那次不占号, 面板上的 id 才是连续的
    seq = int(state.get("audit_seq") or 0) + 1
    state["audit_seq"] = seq
    entry: dict = {
        "id": seq,
        "ts": now,
        "action": action[:48],
        "detail": detail,
        "actor": actor,
        "count": 1,
    }
    if code:
        entry["detail_code"] = code
        entry["detail_params"] = params
    entries.append(entry)
    overflow = len(entries) - AUDIT_MAX
    if overflow > 0:
        state["audit_dropped"] = int(state.get("audit_dropped") or 0) + overflow
        _archive_audit(entries[:overflow])
        del entries[:overflow]

def audit_view(entry: dict) -> dict:
    """把一条原始记录补成面板要的形态 (中文名 / 分类 / 成功与否 / 是否敏感)。.

    结构化详情 (detail_code / detail_params) 仅在存在时透传: 历史记录没有
    这两个字段, 前端按缺失回退 detail 原文。
    .
    """
    action = str(entry.get("action") or "")
    label, category = AUDIT_ACTIONS.get(action, (action or "未知操作", "other"))
    view = {
        "id": int(entry.get("id") or 0),
        "ts": int(entry.get("ts") or 0),
        "action": action,
        "label": label,
        "category": category,
        "detail": str(entry.get("detail") or ""),
        "actor": str(entry.get("actor") or ""),
        "count": max(1, int(entry.get("count") or 1)),
        "ok": not (action.endswith("_failed") or action in AUDIT_FAILING),
        "risk": action in AUDIT_RISK,
    }
    code = str(entry.get("detail_code") or "")
    if code:
        view["detail_code"] = code
        raw_params = entry.get("detail_params")
        view["detail_params"] = (
            {str(k): str(v) for k, v in raw_params.items()}
            if isinstance(raw_params, dict)
            else {}
        )
    return view

def audit_query(  # noqa: PLR0913
    state: dict,
    *,
    limit: int = 50,
    before: int | None = None,
    category: str = "",
    q: str = "",
    only_failed: bool = False,
) -> dict:
    """按条件取一页审计记录 (新的在前)。.

    `before` 是上一页最后一条的 id (游标): 用 id 而不是 offset, 是因为分页期间
    随时可能来新记录 —— 用 offset 会让第二页里混进已看过的条目。
    `facets` 统计的是**未经筛选**的存量, 这样筛选按钮上的数字不会随着点击跳来跳去。.
    .
    """
    limit = max(1, min(int(limit or 50), 200))
    views = [
        audit_view(e) for e in state.get("audit", []) if isinstance(e, dict)
    ][::-1]

    facets: list[dict] = []
    for cid, cname in AUDIT_CATEGORIES.items():
        n = sum(1 for v in views if v["category"] == cid)
        if n:
            facets.append({"id": cid, "label": cname, "count": n})

    failed = sum(1 for v in views if not v["ok"])
    rows = views
    if category:
        rows = [v for v in rows if v["category"] == category]
    if only_failed:
        rows = [v for v in rows if not v["ok"]]
    if q:
        needle = q.lower()

        def _haystack(v: dict) -> str:
            parts = [v["action"], v["label"], v["detail"], v["actor"], v["category"]]
            # 结构化条目可能 detail 为空 —— code 与参数值也要可被搜到
            if v.get("detail_code"):
                parts.append(v["detail_code"])
                parts.extend(str(x) for x in (v.get("detail_params") or {}).values())
            return " ".join(parts).lower()

        rows = [v for v in rows if needle in _haystack(v)]
    if before:
        rows = [v for v in rows if v["id"] < int(before)]

    page = rows[:limit]
    return {
        "entries": page,
        "total": len(rows),
        "has_more": len(rows) > len(page),
        "next_before": page[-1]["id"] if page else 0,
        "facets": facets,
        "stats": {
            "retained": len(views),
            "failed": failed,
            "dropped": int(state.get("audit_dropped") or 0),
            "max": AUDIT_MAX,
            "log": audit_log_path() if int(state.get("audit_dropped") or 0) else "",
        },
    }



RUNTIME_FIELDS = ("domain", "uuid", "ports", "reality", "xhttp", "mptcp", "nodes", "chain",
                  "trojan_password", "hysteria_password", "hysteria_hopping", "hysteria_ports",
                  "hysteria_masquerade", "hysteria_congestion", "hysteria_obfs", "geodata", "wireguard", "cert")


def configuration_revision(state: dict) -> str:
    """Stable desired configuration identity, not a telemetry/dashboard fingerprint."""
    payload = copy.deepcopy({key: state.get(key) for key in RUNTIME_FIELDS})
    geo = payload.get("geodata")
    if isinstance(geo, dict):
        for key in ("updated_at", "last_attempt", "last_error", "last_check"):
            geo.pop(key, None)
    chain = payload.get("chain") or {}
    for entry in chain.get("entries") or []:
        if isinstance(entry, dict):
            for key in ("last_probe", "last_error", "checked_at"):
                entry.pop(key, None)
    payload["device_credentials"] = sorted(
        [(d.get("id"), d.get("dataplane")) for d in (state.get("devices") or {}).get("items", [])
         if isinstance(d, dict) and not d.get("deleted") and d.get("dataplane")], key=lambda item: str(item[0]))
    blob = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(blob.encode()).hexdigest()[:24]

def settings_revision(state: dict) -> str:
    """settings_revision。."""
    ai_cfg = state.get("ai") or {}
    ai_sub = {
        "preferred_node": str(ai_cfg.get("preferred_node") or ""),
        "subscription_rev": int(ai_cfg.get("subscription_rev") or 0),
    }
    payload = [configuration_revision(state), state.get("routing") or {}, ai_sub]
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()[:24]

