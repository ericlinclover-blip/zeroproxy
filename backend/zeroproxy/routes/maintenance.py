"""备份与恢复路由: 配置快照 / 上传恢复。."""  # noqa: CPY001.
#
# 自 routes/panel.py 按业务域拆出; 历史名字仍可从 zeroproxy.routes.panel 导入
# (见 panel.py 尾部兼容再导出); routes 门面对子模块的 monkeypatch 广播
# 照常覆盖本模块 (routes/__init__.py 的 _subs)。
from typing import Any

from .common import *  # noqa: F403
from .panel import _dashboard_body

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
            detail_code="backup_encrypted" if want_encrypt else "backup_plain",
            detail_params={"domain": state["domain"]},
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

_RESTORE_CTRL_RE = re.compile(r"[\x00-\x1f\x7f]")
_RESTORE_KEY_RE = re.compile(r"^[A-Za-z0-9+/_-]{16,128}={0,2}$")
_RESTORE_SHORT_ID_RE = re.compile(r"^[0-9a-fA-F]{0,16}$")
_RESTORE_PATH_RE = re.compile(r"^/[A-Za-z0-9._~/%-]{1,128}$")


def _valid_host_token(host: str) -> bool:
    if not host or _RESTORE_CTRL_RE.search(host):
        return False
    cleaned = host.strip().lower()
    if cleaned.startswith("[") and cleaned.endswith("]"):
        cleaned = cleaned[1:-1]
    return bool(_DOMAIN_RE.match(cleaned) or _is_ip(cleaned))


def _restore_validate_reality(state: dict) -> str:  # noqa: PLR0911
    reality = state.get("reality") or {}
    if not isinstance(reality, dict):
        return "备份里的 reality 应为对象"
    sni = str(reality.get("server_name") or "").strip().lower()
    if sni and (_RESTORE_CTRL_RE.search(sni) or not _SNI_RE.match(sni)):
        return f"备份里的 reality.server_name 不合法: {sni[:60]!r}"
    dest = str(reality.get("dest") or "").strip()
    if dest:
        if _RESTORE_CTRL_RE.search(dest) or ":" not in dest:
            return f"备份里的 reality.dest 不合法: {dest[:60]!r}"
        d_host, _, d_port = dest.rpartition(":")
        if not _valid_host_token(d_host) or not d_port.isdigit() or not 1 <= int(d_port) <= 65535:  # noqa: PLR2004
            return f"备份里的 reality.dest 不合法: {dest[:60]!r}"
    short_id = str(reality.get("short_id") or "")
    if _RESTORE_CTRL_RE.search(short_id) or not _RESTORE_SHORT_ID_RE.fullmatch(short_id):
        return "备份里的 reality.short_id 不合法 (须为 0-16 位十六进制)"
    for key_field in ("private_key", "public_key"):
        val = str(reality.get(key_field) or "")
        if val and (_RESTORE_CTRL_RE.search(val) or not _RESTORE_KEY_RE.fullmatch(val)):
            return f"备份里的 reality.{key_field} 含非法字符"
    return ""


def _restore_validate_masquerade_xhttp(state: dict) -> str:  # noqa: PLR0911
    masq = state.get("hysteria_masquerade")
    if masq is not None:
        if not isinstance(masq, dict):
            return "备份里的 hysteria_masquerade 应为对象"
        url = str(masq.get("url") or "").strip()
        if url and (_RESTORE_CTRL_RE.search(url) or not _URL_RE.match(url)):
            return f"备份里的 hysteria_masquerade.url 不合法: {url[:80]!r}"

    xcfg = state.get("xhttp")
    if xcfg is not None:
        if not isinstance(xcfg, dict):
            return "备份里的 xhttp 应为对象"
        mode = str(xcfg.get("mode") or "auto").strip()
        if mode and mode not in xray_config.XHTTP_MODES:
            return f"备份里的 xhttp.mode 不合法: {mode[:40]!r}"
        xmux = str(xcfg.get("xmux") or "off").strip()
        if xmux and xmux not in xray_config.XHTTP_XMUX_PROFILES:
            return f"备份里的 xhttp.xmux 不合法: {xmux[:40]!r}"
        xpath = str(xcfg.get("path") or "").strip()
        if xpath and (_RESTORE_CTRL_RE.search(xpath) or not _RESTORE_PATH_RE.fullmatch(xpath)):
            return f"备份里的 xhttp.path 不合法: {xpath[:60]!r}"
        xhost = str(xcfg.get("host") or "").strip()
        if xhost and not _valid_host_token(xhost):
            return f"备份里的 xhttp.host 不合法: {xhost[:60]!r}"
    return ""


def _restore_validate_chain(state: dict) -> str:  # noqa: C901, PLR0911, PLR0912
    chain_cfg = state.get("chain")
    if chain_cfg is None:
        return ""
    if not isinstance(chain_cfg, dict):
        return "备份里的 chain 应为对象"
    exit_cfg = chain_cfg.get("exit")
    if exit_cfg is not None:
        if not isinstance(exit_cfg, dict):
            return "备份里的 chain.exit 应为对象"
        for port_key in ("port", "hy_port"):
            raw_port = exit_cfg.get(port_key)
            if raw_port in (None, "", 0):
                continue
            try:
                p_val = int(raw_port)
            except (TypeError, ValueError):
                return f"备份里的 chain.exit.{port_key} 不是整数"
            if not 1 <= p_val <= 65535:  # noqa: PLR2004
                return f"备份里的 chain.exit.{port_key} 超出范围"
        for host_key in ("sni", "hy_sni"):
            val = str(exit_cfg.get(host_key) or "").strip()
            if val and not _valid_host_token(val):
                return f"备份里的 chain.exit.{host_key} 不合法"
        for sec_key in ("uuid", "hy_password", "hy_pw", "label", "private_key", "public_key", "short_id"):
            val = str(exit_cfg.get(sec_key) or "")
            if val and _RESTORE_CTRL_RE.search(val):
                return f"备份里的 chain.exit.{sec_key} 含非法控制字符"
        grants = exit_cfg.get("grants")
        if grants is not None:
            if not isinstance(grants, list):
                return "备份里的 chain.exit.grants 应为列表"
            for gidx, grant in enumerate(grants):
                if not isinstance(grant, dict):
                    return f"备份里的 chain.exit.grants[{gidx}] 应为对象"
                for gkey in ("id", "name", "uuid", "hy_password"):
                    gval = grant.get(gkey)
                    if gval is not None and (not isinstance(gval, str) or _RESTORE_CTRL_RE.search(gval)):
                        return f"备份里的 chain.exit.grants[{gidx}].{gkey} 含非法控制字符"
    entries = chain_cfg.get("entries") or []
    if not isinstance(entries, list):
        return "备份里的 chain.entries 应为列表"
    for idx, entry in enumerate(entries):
        if not isinstance(entry, dict):
            return f"备份里的 chain.entries[{idx}] 应为对象"
        host = str(entry.get("host") or "").strip()
        if host and not _valid_host_token(host):
            return f"备份里的 chain.entries[{idx}].host 不合法: {host[:60]!r}"
        for port_key in ("port", "local_port", "hy_port", "hy_socks_port"):
            raw_port = entry.get(port_key)
            if raw_port in (None, "", 0):
                continue
            try:
                p_val = int(raw_port)
            except (TypeError, ValueError):
                return f"备份里的 chain.entries[{idx}].{port_key} 不是整数"
            if not 1 <= p_val <= 65535:  # noqa: PLR2004
                return f"备份里的 chain.entries[{idx}].{port_key} 超出范围"
        for host_key in ("sni", "hy_sni", "ws_host"):
            val = str(entry.get(host_key) or "").strip()
            if val and not _valid_host_token(val):
                return f"备份里的 chain.entries[{idx}].{host_key} 不合法"
        ws_path = str(entry.get("ws_path") or "").strip()
        if ws_path and (_RESTORE_CTRL_RE.search(ws_path) or not _RESTORE_PATH_RE.fullmatch(ws_path)):
            return f"备份里的 chain.entries[{idx}].ws_path 不合法"
        for text_key in (
            "id", "label", "name", "transport", "uuid", "pbk", "sid", "flow",
            "public_key", "short_id", "hy_pw", "hy_cert_sha256",
        ):
            raw_val = entry.get(text_key)
            if raw_val is not None and (not isinstance(raw_val, str) or _RESTORE_CTRL_RE.search(raw_val)):
                return f"备份里的 chain.entries[{idx}].{text_key} 含非法控制字符"
    return ""


def _restore_validate(state: dict) -> str:  # noqa: C901, PLR0911, PLR0912
    """恢复前把会直接进生成器的字段重新校验一遍 (P2-3 / P0-06)。.

    备份是外部输入: "校验和过了"只能说明文件完整 (校验和算法是公开的, 不是签名)。
    这些字段会被原样拼进 nginx / Xray / Hysteria / WireGuard 配置, 所以恢复路径上
    必须和手工改设置走同一套门槛。.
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

    for validator in (
        wireguard.validate_state,
        _restore_validate_reality,
        _restore_validate_masquerade_xhttp,
        _restore_validate_chain,
    ):
        problem = validator(state)
        if problem:
            return problem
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

    # 长耗时闭环在锁外跑; 用的是副本 —— 失败时把恢复前的状态与磁盘配置一并还原 (P1-11)。
    def _rollback_restore() -> str:
        with config.locked():
            save_state(original)
        try:
            rb_steps = _reapply(copy.deepcopy(original), request)
            rb_fail = apply.failures(rb_steps)
            if rb_fail:
                return f" (回滚磁盘配置有告警: {rb_fail[0]['name']})"
        except Exception as rb_exc:  # noqa: BLE001
            return f" (回滚磁盘配置异常: {type(rb_exc).__name__}: {rb_exc})"
        return ""

    applied = copy.deepcopy(restored)
    try:
        steps = _reapply(applied, request)
    except Exception as exc:  # noqa: BLE001 — 恢复失败必须留一条回滚路径
        rb_note = _rollback_restore()
        return _err(
            f"恢复后重新应用配置失败 ({type(exc).__name__}: {exc}), 已回滚到恢复前状态{rb_note}", 500,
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
        rb_note = _rollback_restore()
        return _err(
            f"恢复后的配置校验未通过 ({detail}), 已回滚到恢复前状态{rb_note}", 500,
        )

    fresh = config.mutate_state(lambda st: st.update(steps=steps))
    body = _dashboard_body(fresh, request)
    body["steps"] = steps
    response = JSONResponse(body)
    config.mutate_state(lambda st: _issue_session(st, request, response))
    return response
