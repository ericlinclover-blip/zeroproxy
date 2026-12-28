"""ZeroProxy 面板入口。. # noqa: CPY001, EXE002.

生产: systemd 启动 (见 systemd/zeroproxy.service)。面板进程仅监听本机回环
(默认 127.0.0.1:9900), 正式入口是 nginx 443 的 /panel/, 8899 作为兼容入口
继续保留 (见 nginx_config.py)。

本地: ZP_HOME=... ZP_STATIC=... ZP_BIND_PORT=8899 python -m zeroproxy.main.
.
"""
from __future__ import annotations  # noqa: I001
from typing import Any

import base64
import contextlib
import hashlib
import os
import re
import sys
import threading
from urllib.parse import urlsplit

import uvicorn
from anyio import CapacityLimiter
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from . import __version__, ai, chain, chain_quic, change_guard, config, geodata, routes, services, wireguard

#: GeoIP 数据自动更新的检查间隔 (6 小时检查一次; 是否真的下载由 TTL 决定)
GEODATA_CHECK_INTERVAL = 6 * 3600
#: 启动后延迟多久做首次检查 (避开部署时的启动高峰)
GEODATA_FIRST_DELAY = 90
#: 设 ZP_GEODATA_AUTO=0 可关闭后台自动更新 (测试 / 无外网环境)
GEODATA_AUTO_ENV = "ZP_GEODATA_AUTO"

#: WireGuard 到期客户端的回收间隔（秒）。只处理设置了 expires_at 的 peer。  # noqa: RUF003
WIREGUARD_CHECK_INTERVAL = 60
#: 证书自动续期检查间隔: 每小时看一次, ≤14 天才真正续期 (certbot 耗时可达数分钟)。
CERT_CHECK_INTERVAL = 3600
CERT_FIRST_DELAY = 300


def _geodata_once() -> None:
    """一次自动更新: 过期才下载; 数据变化则重启 Xray 使其生效。.

    与面板上的「下载 / 更新」按钮共用 geodata.UPDATE_LOCK: 手动下载在跑时就
    不抢 (否则两条路径同时写 geo 目录); 失败原因照旧写进 state, 卡片上能看见。

    并发安全: 下载前记录 state_version, 下载结束后对比版本。若版本在下载期间
    发生变化 (说明有用户操作或另一条线程写入了 state), 则重新 load_state 后
    再用 merge_result 并回 — 此时 merge_result 内的 updated_at 时间戳比较
    会保护"下载期间用户的修改不被旧快照覆盖"。.
    .
    """
    with config.locked():
        state = config.load_state()
        if not state.get("configured") or change_guard.active(state) or not geodata.wants_update(state):
            return
    if not geodata.UPDATE_LOCK.acquire(blocking=False):
        return
    try:
        ok, detail = geodata.auto_tick(state, validate=True)
    finally:
        geodata.UPDATE_LOCK.release()
    with config.locked():
        fresh = config.load_state()
        if change_guard.active(fresh):
            return
        # 若下载期间 state 被修改过 (updated_at 变了), merge_result 会基于
        # 时间戳比较保护目标数据 — 确保下载期间的用户操作不被覆盖
        geodata.merge_result(fresh, state, ok)
        config.audit(fresh, "geodata_auto", detail[:190], actor="scheduler")
        config.save_state(fresh)
    if ok:
        services.restart_service("xray")  # geo 数据在启动时载入, 需重启才生效


def _check_startup_ports() -> None:
    """启动时检查关键端口是否被占用, 避免静默失败。.

    端口硬编码在 config.py 中 (可通过环境变量覆盖), 但需要运行时验证。
    若端口冲突, 在日志中打印醒目提示, 不阻断面板启动 — 让用户看到问题,
    而不是面板"正常运行"但端口实际在监听另一份服务。.
    .
    """
    import socket  # noqa: PLC0415

    # PANEL_PORT 由 nginx 持有, 面板启动时看到它被占用是正常状态。旧检查把它也
    # 当成冲突, 每次重启都会留下一条误导性的 "Address already in use"。
    critical_ports = [
        (config.PANEL_BIND_PORT, "tcp", "面板进程绑定端口 (uvicorn)"),
    ]
    conflicts = []
    for port, proto, label in critical_ports:
        family = socket.AF_INET
        sock_type = socket.SOCK_STREAM
        with socket.socket(family, sock_type) as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                sock.bind(("127.0.0.1" if proto == "tcp" and port == config.PANEL_BIND_PORT else "0.0.0.0", port))  # noqa: S104
            except OSError as exc:
                conflicts.append(f"⚠ {label} (端口 {port}): {exc}")
    if conflicts:
        # 只打印不阻断: 可能是旧进程残留 (reload 场景), 面板自身 bind 后旧进程会释放
        for msg in conflicts:
            print(f"[zeroproxy] {msg}", file=sys.stderr)  # noqa: T201


def _run_bg_once(label: str, fn: Any) -> None:  # noqa: ANN401
    """执行单次后台周期任务, 失败时向 stderr 留痕而非静默吞异常。."""
    try:
        fn()
    except Exception as exc:  # noqa: BLE001
        print(f"[zeroproxy] {label}异常: {type(exc).__name__}: {exc}", file=sys.stderr)  # noqa: T201


def _geodata_loop(stop: threading.Event) -> None:
    if os.environ.get(GEODATA_AUTO_ENV, "1") == "0":
        return
    if stop.wait(GEODATA_FIRST_DELAY):
        return
    while not stop.is_set():
        _run_bg_once("GeoIP 自动检查", _geodata_once)
        if stop.wait(GEODATA_CHECK_INTERVAL):
            return


def _wireguard_once() -> None:
    # 与 API/apply 共用事务锁；忙时下一轮再试，不能反向等待全局状态锁。  # noqa: RUF003
    with wireguard.operation():
        with config.locked():
            state = config.load_state()
            if not state.get("configured") or change_guard.active(state) or not wireguard.enabled(state):
                return
            if not wireguard.reap_expired(state):
                return
        ok, detail = wireguard.sync(state)
        with config.locked():
            fresh = config.load_state()
            # 失败保留到期 peer 的启用标记，让下一轮继续尝试从内核移除。  # noqa: RUF003
            # 成功时只在最新状态上重做期回收，不能把 sync 期间新增的 peer 和字段盖掉。  # noqa: RUF003
            if ok:
                wireguard.reap_expired(fresh)
            config.audit(fresh, "wireguard_expire",
                         ("自动停用到期客户端 · " if ok else "到期客户端停用失败，将重试 · ")  # noqa: RUF001
                         + detail[:160], actor="scheduler",
                         detail_code="wireguard_expire_ok" if ok else "wireguard_expire_failed",
                         detail_params={"detail": detail[:160]})
            config.save_state(fresh)


def _wireguard_loop(stop: threading.Event) -> None:
    if os.environ.get("ZP_WIREGUARD_AUTO", "1") == "0":
        return
    while not stop.wait(WIREGUARD_CHECK_INTERVAL):
        _run_bg_once("WireGuard 到期检查", _wireguard_once)


def _cert_once() -> None:
    """证书 ≤14 天时自动强制续期 (不靠用户记得点「续期」)。.

    只在锁内做只读判定; certbot (最长 300s) 在锁外跑, 不堵面板。同一
    not_after 只自动续一次 (marker 记在 state["cert"]["auto_renewed_not_after"]):
    续期成功后 days_left 回到 ~90 天, 判定本身就会跳过; marker 兜住
    「续期成功但 nginx/xray 重载失败」时不每小时重跑一遍 certbot。.
    .
    """
    with config.locked():
        state = config.load_state()
        cert = state.get("cert") or {}
        # selfsigned 也纳入自动轮换: 以前只认 letsencrypt, 纯 IP 部署 (无域名、
        # 没有 certbot 可用) 的自签证书 3650 天一次都不换。renew_cert 内部对
        # selfsigned 走 rotate_selfsigned (重签 398 天 + 重载服务)。
        if (
            not state.get("configured")
            or change_guard.active(state)
            or cert.get("type") not in ("letsencrypt", "selfsigned")
            or services.cert_days_left(state) > services.CERT_AUTO_RENEW_DAYS
            or cert.get("auto_renewed_not_after") == int(cert.get("not_after") or 0)
        ):
            return
        old_cert = dict(cert)
    ok, detail = services.renew_cert(state)
    new_cert = state.get("cert") or {}
    cert_path_changed = bool(
        ok
        and (
            new_cert.get("type") != old_cert.get("type")
            or new_cert.get("cert_file") != old_cert.get("cert_file")
            or new_cert.get("key_file") != old_cert.get("key_file")
        ),
    )
    reapply_state: dict | None = None
    with config.locked():
        fresh = config.load_state()
        fresh_cert = dict(fresh.get("cert") or {})
        if ok:
            # P1-01: 把 renew_cert 更新后的真实 cert 元数据并回 fresh,
            # 防止丢弃新证书路径或把旧 not_after 永久锁死在 auto_renewed_not_after。
            for field in ("type", "issuer", "cert_file", "key_file", "not_after"):
                if new_cert.get(field):
                    fresh_cert[field] = new_cert[field]
            services.refresh_cert_expiry({"cert": fresh_cert})
            # marker 记录「续期前的旧 not_after」或当次未推进时的 not_after,
            # 这样下个周期临近到期时新 not_after != marker, 轮换不会被锁死。
            old_na = int(old_cert.get("not_after") or 0)
            new_na = int(fresh_cert.get("not_after") or 0)
            fresh_cert["auto_renewed_not_after"] = old_na if (old_na and new_na > old_na) else new_na
            fresh["cert"] = fresh_cert
            if cert_path_changed:
                reapply_state = dict(fresh)
        config.audit(fresh, "cert_auto_renew", detail[:160], actor="scheduler")
        config.save_state(fresh)
    if reapply_state is not None:
        from . import apply  # noqa: PLC0415

        apply.reapply(reapply_state)


def _cert_loop(stop: threading.Event) -> None:
    if os.environ.get("ZP_CERT_AUTO", "1") == "0":
        return
    if stop.wait(CERT_FIRST_DELAY):
        return
    while not stop.is_set():
        _run_bg_once("证书自动续期", _cert_once)
        if stop.wait(CERT_CHECK_INTERVAL):
            return


def _state_signature() -> tuple:
    """PERF-2: state.json/state.db(+wal) 的 (mtime_ns, size) 签名, 供看门狗快路径。."""
    sig: list[tuple[int, int] | None] = []
    paths = config.paths()
    for key in ("state", "state_db"):
        for suffix in ("", "-wal"):
            try:
                st = os.stat(paths[key] + suffix)  # noqa: PTH116
                sig.append((st.st_mtime_ns, st.st_size))
            except OSError:  # noqa: PERF203
                sig.append(None)
    return tuple(sig)


def _change_guard_loop(stop: threading.Event, home: str) -> None:
    if os.environ.get("ZP_CHANGE_GUARD_AUTO", "1") == "0":
        return
    # PERF-2 快路径: 状态文件签名未变且上次确认无活跃 pending_change 时,
    # 跳过每秒全量 load_state() (抢锁+makedirs+deepcopy+审计解析+递归 merge)。
    # 有活跃变更时仍每秒加载以保证到期回滚时效 (活跃期短暂)。
    last_sig: tuple | None = None
    last_active = True
    while not stop.wait(1):
        if config.paths()["home"] != home:
            return
        try:
            sig = _state_signature()
            if sig == last_sig and not last_active:
                continue
            state = config.load_state()
            last_sig = _state_signature()
            last_active = change_guard.active(state)
            if change_guard.due(state):
                routes.rollback_network_change()  # type: ignore[attr-defined]
                last_sig = None
                last_active = True
        except Exception as exc:  # noqa: BLE001
            # 回滚函数自己会把 apply 失败写成 rollback_failed。这里接住的是它抛出来的
            # 异常: 不记下来的话状态仍停在「等待确认」, 界面看不到原因, 看门狗每秒空转。
            detail = f"{type(exc).__name__}: {exc}"[:200]
            print(f"[zeroproxy] 网络变更自动回滚失败: {detail}", file=sys.stderr)  # noqa: T201
            try:
                with config.locked():
                    state = config.load_state()
                    pending = state.get("pending_change") or {}
                    if pending.get("state") in change_guard.ACTIVE:
                        pending.update(state="rollback_failed", error=detail)
                        config.audit(state, "network_rollback_failed", f"{pending.get('id', '')}: {detail}", actor="watchdog")
                        config.save_state(state)
            except Exception as record_exc:  # noqa: BLE001
                print(f"[zeroproxy] 回滚失败原因没能写入状态: {record_exc}", file=sys.stderr)  # noqa: T201
            continue


@contextlib.asynccontextmanager
async def lifespan(app: FastAPI) -> Any:  # noqa: ANN401
    """后台维护任务: GeoIP/GeoSite 自动更新 + 链式内层 QUIC 进程看门。."""
    # 订阅各自排队，给心跳和面板保留默认的同步工作线程。  # noqa: RUF003
    app.state.client_subscriptions = CapacityLimiter(4)
    app.state.router_subscriptions = CapacityLimiter(4)
    stop = threading.Event()
    guard = threading.Thread(target=_change_guard_loop, args=(stop, config.paths()["home"]), daemon=True, name="zp-change-guard")
    guard.start()
    worker = threading.Thread(target=_geodata_loop, args=(stop,), daemon=True, name="zp-geodata")
    worker.start()
    # AI 小核心 (Phase 0 影子模式): 每分钟聚合遥测 + 影子预测写独立 data/ai/ai.db。
    # 开关关 / 库损坏 / 写失败都在 ai.ai_loop 内部静默兜底, 不拖垮面板主流程。
    ai_worker = threading.Thread(target=ai.ai_loop, args=(stop,), daemon=True, name="zp-ai")
    ai_worker.start()
    # 链式内层 QUIC (Hysteria 2) 的进程由面板托管: systemd 重启面板会把子进程一起
    # 收走, 这里在启动时对齐一次 (并把上次崩溃留下的孤儿清掉), 之后由看门线程兜底。
    keeper = threading.Thread(
        target=chain_quic.supervisor_loop, args=(stop,), daemon=True, name="zp-chain-quic",
    )
    keeper.start()
    threading.Thread(
        target=chain.fallback_loop, args=(stop,), daemon=True, name="zp-chain-fallback",
    ).start()
    # WireGuard 到期回收 (每 60 秒看一次; 没有启用或没有到期 peer 时什么也不做)
    threading.Thread(
        target=_wireguard_loop, args=(stop,), daemon=True, name="zp-wireguard",
    ).start()
    # 证书自动续期 (每小时检查; ≤14 天才真正跑 certbot --force-renewal)
    threading.Thread(target=_cert_loop, args=(stop,), daemon=True, name="zp-cert").start()
    # 顶部「出口 IP」卡片要显示本机公网 IP, 而云主机的公网 IP 不在网卡上 (NAT /
    # 弹性 IP), 只能问一次外部回显服务。启动时先读, 免得用户打开面板看到一片"—";
    # 之后由 services 按 TTL 在后台自己刷。ZP_PUBLIC_IP=0 可整体关闭 (测试离线跑)。
    threading.Thread(
        target=services.refresh_public_ip, daemon=True, name="zp-public-ip",
    ).start()
    # 桌面安装包后台预热: 启动即并行竞速拉 Windows exe / Mac dmg 到缓存,
    # 首次点下载不再撞 nginx 60 秒; ZP_DESKTOP_PREWARM=0 关闭 (测试离线)。
    from .routes import clients as _clients_route  # noqa: PLC0415
    _clients_route.start_desktop_prewarm()
    try:
        yield
    finally:
        stop.set()
        guard.join(timeout=2)
        # 面板托管的链式内层 QUIC (Hysteria 2) 子进程: 退出时一并收掉 ——
        # 否则开发环境 Ctrl-C / 重启面板会留下孤儿 hysteria 进程 (P3-6)。
        # stop_all 是幂等的 (第二次调用时 _PROCS 已空), systemd 场景重复调用也安全。
        with contextlib.suppress(Exception):
            chain_quic.stop_all()

#: 内联 <script> 块 (带 src 的外链脚本由 'self' 覆盖, 不参与哈希)
_INLINE_SCRIPT_RE = re.compile(r"<script\b([^>]*)>(.*?)</script>", re.DOTALL | re.IGNORECASE)


def inline_script_hashes(static_dir: str) -> list[str]:
    """index.html 里内联脚本的 sha256 CSP 白名单。.

    为什么在启动时按文件算, 而不是把哈希写死在策略里: 写死的话, 以后改一次内联脚本就得
    同步改常量, 忘了改的后果是**主题脚本被浏览器静默拦下** —— 深色模式失效、控制台之外
    看不出来。按实际文件算, 源码与策略永远一致。.
    .
    """
    try:
        with open(os.path.join(static_dir, "index.html"), encoding="utf-8") as fh:  # noqa: PTH118, PTH123
            html = fh.read()
    except OSError:
        return []
    hashes = []
    for attrs, body in _INLINE_SCRIPT_RE.findall(html):
        if "src=" in attrs.lower():
            continue
        digest = hashlib.sha256(body.encode("utf-8")).digest()
        hashes.append("'sha256-" + base64.b64encode(digest).decode("ascii") + "'")
    return hashes


#: 写接口的 CSRF 纵深: 浏览器跨源写请求必须带 Origin, 且 Origin 必须与面板同源。
#: 无 Origin 的请求 (curl / 路由器 CLI / 旧客户端) 不是浏览器跨源请求, 照旧放行。
_WRITE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
#: 只在 HTTPS 下发的 HSTS (明文响应里浏览器会忽略, 没必要出现)
HSTS_HEADER = "Strict-Transport-Security"
HSTS_VALUE = "max-age=31536000; includeSubDomains"


def _same_origin(origin: str, request: Request) -> bool:
    """Origin 头是否与本次请求同源 (主机名必须一致; 端口在 Host 明确给出时也要一致)。.

    nginx 反代时 Host 可能被改写成不带端口的形式 (``$host``), 而浏览器 Origin 里
    带着 8899 这类非默认端口 —— 所以"Host 没写端口"时只比主机名, 避免把正常的
    面板访问误判成跨源。.
    .
    """
    try:
        parsed = urlsplit(origin)
    except ValueError:
        return False
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return False
    origin_host = parsed.hostname.lower()
    host_header = (request.headers.get("host") or "").strip()
    if not host_header:
        return False
    host = host_header
    explicit_port = None
    if host.startswith("["):              # IPv6 字面量
        closing = host.find("]")
        if closing != -1:
            host = host[: closing + 1]
            rest = host_header[closing + 1:]
            if rest.startswith(":") and rest[1:].isdigit():
                explicit_port = int(rest[1:])
    else:
        name, sep, port = host_header.rpartition(":")
        if sep and port.isdigit():
            host, explicit_port = name, int(port)
    if host.strip("[]").lower() != origin_host:
        return False
    if explicit_port is not None:
        origin_port = parsed.port or (443 if parsed.scheme == "https" else 80)
        return origin_port == explicit_port
    return True


def security_headers(static_dir: str) -> dict:
    """安全响应头。.

    `script-src` **不再放 'unsafe-inline'**: JS 已经全部搬进 /static/app/ 的外部模块,
    页面上只剩 head 里那一小段"首屏前应用主题"必须内联 (deferred 的模块跑完已经画过一帧,
    深色模式会先闪一次白)。这一段用 sha256 白名单放行 —— 于是"往页面里注入一个 <script>"
    这条路彻底堵死, 而它原来是开的。
    `style-src` **也不再放 'unsafe-inline'**: 内联 style 属性原本挡着这条路 —— 进度条 /
    延迟条 / 流量条那几处宽度是运行时算的, 一直写在 innerHTML 模板里。现在模板只写
    `data-w` / `data-bg` 两个字面量属性, 插入文档后由 `lib/dom.js` 的 `applyWidths()`
    用 CSSOM 赋值 (`el.style.*` 不受 style-src 约束) —— 于是"往页面里注入一个 <style>
    或一段 style= 属性"同样执行不了, 而条子的宽度一个像素都没变。.
    .
    """
    script_src = " ".join(["'self'", *inline_script_hashes(static_dir)])
    return {
        "X-Content-Type-Options": "nosniff",
        "X-Frame-Options": "DENY",
        "Referrer-Policy": "no-referrer",
        "Permissions-Policy": "geolocation=(), microphone=(), camera=()",
        "Cross-Origin-Opener-Policy": "same-origin",
        "Content-Security-Policy": (
            "default-src 'self'; img-src 'self' data:; style-src 'self'; "
            f"script-src {script_src}; connect-src 'self'; form-action 'self'; "
            "base-uri 'none'; frame-ancestors 'none'"
        ),
    }


def _static_dir() -> str:
    candidates = [
        os.environ.get("ZP_STATIC", ""),
        os.path.join(config.home(), "static"),  # noqa: PTH118
        os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "static"),  # noqa: PTH100, PTH118, PTH120
    ]
    for path in candidates:
        if path and os.path.isdir(path):  # noqa: PTH112
            return path
    return candidates[2]


def create_app() -> FastAPI:  # noqa: C901
    """create_app。."""
    static_dir = _static_dir()
    headers = security_headers(static_dir)
    #: 静态资源的版本前缀。资源 URL 里带版本号 = 升级后浏览器面对的是**新地址**,
    #: 不可能命中上一版的缓存 (下面的 index() 会把 index.html 里的 /static/ 改写掉)。
    static_prefix = f"/static/v{__version__}"
    app = FastAPI(
        title="ZeroProxy", version=__version__, docs_url=None, redoc_url=None, lifespan=lifespan,
    )

    @app.middleware("http")
    async def add_security_headers(request: Any, call_next: Any) -> Any:  # noqa: ANN401
        """统一附加安全响应头 (面板是同源单页应用, 不需要开放 CORS)。.

        顺带做一层 CSRF 纵深 (P3-11): 写接口 (POST/PUT/PATCH/DELETE) 带 Origin 时
        必须与面板同源, 否则 403。无 Origin 的请求放行 —— curl、路由器 CLI、
        同源导航都不发 Origin, 而依赖 SameSite=Lax 之外再加这一道是纯收益。.
        .
        """
        if request.method in _WRITE_METHODS and request.url.path.startswith("/api/"):
            origin = (request.headers.get("origin") or "").strip()
            if origin and not _same_origin(origin, request):
                return JSONResponse(
                    {"error": "跨源写请求被拒绝 (Origin 与面板地址不一致)"}, status_code=403,
                )
        response = await call_next(request)
        for key, value in headers.items():
            response.headers.setdefault(key, value)
        # HSTS: 只在 https (直连或经 nginx 的 X-Forwarded-Proto) 下发
        fwd_proto = request.headers.get("x-forwarded-proto", "").split(",")[0].strip().lower()
        if request.url.scheme == "https" or fwd_proto == "https":
            response.headers.setdefault(HSTS_HEADER, HSTS_VALUE)
        # 认证 JSON 里含订阅地址 / 配对码 / 审计等, 不允许任何中间层缓存 (P3-9)
        if request.url.path.startswith("/api/"):
            response.headers.setdefault("cache-control", "no-store")
        # 静态资源必须每次回源校验。
        #
        # FastAPI 的 StaticFiles 只发 Last-Modified/ETag, 不发 Cache-Control —— 浏览器
        # 于是按"启发式缓存"处理 (可缓存文件年龄的 10%)。升级后 index.html 会立刻更新
        # (它自己带 no-cache), 但 /static/ 下的 JS/CSS 可能还在用上一版: 表现就是
        # **新加的功能卡片在页面上是空壳, 样式也是旧的**, 而用户完全不知道要强制刷新。
        # 这里给整棵静态树补上 no-cache (命中 ETag 就是 304, 代价极小)。
        if request.url.path.startswith("/static/"):
            response.headers.setdefault("cache-control", "no-cache")
        return response

    app.include_router(routes.router)

    @app.get("/", include_in_schema=False)
    def index(request: Request) -> Any:  # noqa: ANN401
        """index。."""
        target = os.path.join(static_dir, "index.html")  # noqa: PTH118
        if not os.path.exists(target):  # noqa: PTH110
            return JSONResponse(
                {"name": "ZeroProxy", "version": __version__, "hint": "static/index.html 缺失"},
                status_code=200,
            )
        # index.html 每次都由这里渲染, 顺便把静态资源地址改写成带版本前缀的形式。
        # 只改 `"/static/` 这种带引号的引用 (样式表与模块入口), 注释里的路径不动。
        try:
            with open(target, encoding="utf-8") as fh:  # noqa: PTH123
                html = fh.read().replace('"/static/', f'"{static_prefix}/')
        except OSError:
            return FileResponse(target, headers={"cache-control": "no-cache"})
        # 前端必须跟随后端一起升级: 只带 Last-Modified/ETag 而没有 Cache-Control 时,
        # 浏览器会做"启发式缓存" (最长可到文件年龄的 10%), 升级后面板可能还在跑几天
        # 前那份 index.html —— 界面是旧的, 于是"明明修了按钮还是卡"。这里强制每次
        # 都用 ETag 回源校验 (命中就是 304, 代价极小); 版本号进 ETag, 升级必然失效。
        etag = f'W/"{__version__}-{int(os.path.getmtime(target))}"'  # noqa: PTH204
        if request.headers.get("if-none-match") == etag:
            return Response(status_code=304, headers={"etag": etag, "cache-control": "no-cache"})
        return Response(
            html,
            media_type="text/html; charset=utf-8",
            headers={"etag": etag, "cache-control": "no-cache"},
        )

    if os.path.isdir(static_dir):  # noqa: PTH112
        # 先挂带版本号的, 再挂裸 /static: Starlette 按注册顺序匹配, 顺序反了的话
        # /static/v2.7.1/app/main.js 会先命中裸挂载点, 然后去磁盘上找 v2.7.1 目录 → 404。
        app.mount(static_prefix, StaticFiles(directory=static_dir), name="static-versioned")
        app.mount("/static", StaticFiles(directory=static_dir), name="static")

    @app.get("/api/info", include_in_schema=False)
    def info() -> Any:  # noqa: ANN401
        # 未认证端点不返回 home 绝对路径 (P3-10); 面板设置卡片用的路径由
        # 已认证的仪表盘数据里给。
        """info。."""
        return {"name": "ZeroProxy", "version": __version__}

    @app.exception_handler(change_guard.ChangeBusy)
    async def change_busy_handler(request: Request, exc: change_guard.ChangeBusy) -> Any:  # noqa: ANN401, ARG001
        """change_busy_handler。."""
        return JSONResponse({"error": str(exc)}, status_code=409)

    @app.exception_handler(config.StateError)
    async def state_error_handler(request: Request, exc: config.StateError) -> Any:  # noqa: ANN401, ARG001
        """state.json 损坏 → 503 维护态 (而不是回落默认值后让面板"像没初始化过")。."""
        return JSONResponse(
            {"error": str(exc), "maintenance": True, "state_error": True},
            status_code=503,
        )

    @app.exception_handler(Exception)
    async def unhandled_error_handler(request: Request, exc: Exception) -> Any:  # noqa: ANN401
        """兜底 500: 不向客户端暴露堆栈或内部实现细节, 服务端仅记路径与异常类型。."""
        sys.stderr.write(
            f"[zeroproxy] unhandled {type(exc).__name__} on {request.method} {request.url.path}\n",
        )
        return JSONResponse({"error": "服务器内部错误, 请稍后重试"}, status_code=500)

    return app


app = create_app()

# 启动时端口探测 (非阻塞, 仅打印告警)  # noqa: ERA001
_check_startup_ports()

if __name__ == "__main__":
    uvicorn.run(
        app,
        host=config.PANEL_BIND_HOST,
        port=config.PANEL_BIND_PORT,
        log_level="warning",
        proxy_headers=True,               # 信任 nginx 传来的 X-Forwarded-Proto/For
        forwarded_allow_ips="127.0.0.1",
    )
