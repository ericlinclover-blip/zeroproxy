"""ZeroProxy API 路由。

设计要点:
  - POST /api/setup  接收 Domain/User/Pass 三要素 (+ 引导令牌) → 生成全部配置
    → 热加载 → 返回仪表盘。引导令牌来自 install.sh 打印的 URL, 防止面板在
    公网暴露时被他人抢先完成初始化。
  - 修改类接口 (节点开关 / 端口跳跃 / 高级设置 / 重新应用 / 续期) 只改状态,
    随后「重新生成配置 → reload nginx + restart xray/hysteria」。
    订阅 URL 恒定不变, 内容随节点启停变化, 客户端 App 自动拉取新内容。
  - 所有读-改-写都包在 config.locked() 事务里, 避免并发端点互相覆盖状态。
"""
from __future__ import annotations

import copy
import hashlib
import hmac
import io
import ipaddress
import json
import os
import re
import secrets
import socket
import threading
import time
import uuid as uuid_mod
from functools import partial, wraps

from anyio import to_thread
import qrcode
import qrcode.constants
import qrcode.image.pil  # noqa: F401  (PIL 后端需显式导入)
import qrcode.image.svg
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
from fastapi import APIRouter, Depends, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel

from . import (
    account,
    apply,
    chain,
    chain_quic,
    change_guard,
    device_diagnostics,
    rule_analysis,
    config,
    crypto,
    core_update,
    dae_config,
    devices,
    device_credentials,
    geodata,
    hysteria_config,
    router_client,
    security_routes,
    services,
    share_links,
    totp,
    update,
    wireguard,
    xray_config,
)
from .config import (
    NODES,
    NODE_BY_ID,
    NODE_IDS,
    XRAY_NODE_IDS,
    load_state,
    paths,
    save_state,
    state_from,
)

router = APIRouter()

SESSION_COOKIE = "zp_session"
SESSION_TTL = config.SESSION_TTL

#: 备份文件标识与版本
BACKUP_FORMAT = "zeroproxy-backup"
BACKUP_VERSION = 1
#: 恢复请求体上限 (state.json 只有几 KB, 4 MB 足够且能挡住内存滥用)
RESTORE_MAX_BYTES = 4 * 1024 * 1024
#: 加密备份的容器魔数 (AES-GCM, 口令派生见 _backup_encrypt)。明文 JSON 备份不带它。
BACKUP_ENC_MAGIC = b"ZPBAKENC1"
#: PBKDF2-SHA256 迭代次数 (OWASP 2023 对 PBKDF2-SHA256 的建议下限)
BACKUP_KDF_ITERATIONS = 600_000
#: 加密备份口令最短长度 —— 备份里有 Reality / WireGuard 私钥与管理员口令哈希,
#: 等价于服务器 root, 口令太短等于没加密。
BACKUP_PASSPHRASE_MIN = 8
#: 恢复时逐个复查的端口键 (与 DEFAULTS["ports"] 一致)
_PORT_KEYS = ("reality", "xhttp", "ws_internal", "trojan", "hysteria", "api")
#: hysteria / trojan 口令允许的字符集 (会原样进 YAML / Xray 配置)
_PASSWORD_RE = re.compile(r"^[A-Za-z0-9_.@%+=:,/-]{6,128}$")
#: 恢复时允许的证书路径根 (备份可能来自另一台机器: 只做"不得指向任意文件"的约束)
_CERT_ROOT_OK = ("/etc/letsencrypt/",)

#: 登录限流: 连续失败 3 次后开始封禁, 时长 2^n 秒, 上限 300s
LOGIN_FREE_TRIES = 3
LOGIN_MAX_BLOCK = 300

#: 端口跳跃的偏移量 (主端口 +0/+1000/+2000, 见 config.DEFAULTS["hysteria_ports"])
HOP_OFFSETS = (0, 1000, 2000)

_DOMAIN_RE = re.compile(
    r"^(?=.{4,253}$)[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)*$"
)
_SNI_RE = re.compile(r"^[a-z0-9]([a-z0-9-]{0,62}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,62}[a-z0-9])?)+$")
_URL_RE = re.compile(r"^https?://[^\s\"'<>]+$")

#: 初始化只能跑一份。这个锁只覆盖请求编排, 长耗时的 certbot / systemctl / nginx
#: 绝不能持有 config.locked() —— 否则后台诊断、状态读取和重试都会被一起按住。
_SETUP_GATE = threading.Lock()


# ---------------------------------------------------------------- 基础工具

def _steps_recorder() -> list[dict]:
    return []


def _add_step(steps: list[dict], name: str, fn, state: dict, timeout: int = 120) -> bool:
    start = time.time()
    try:
        ok, detail = fn(state, timeout)
    except Exception as exc:  # noqa: BLE001
        ok, detail = False, f"异常: {exc}"
    steps.append(
        {"name": name, "ok": ok, "detail": detail, "ms": int((time.time() - start) * 1000)}
    )
    return ok


def _err(message: str, code: int = 400) -> JSONResponse:
    return JSONResponse({"error": message}, status_code=code)


def _wg_transaction(fn):
    @wraps(fn)
    def wrapped(*args, **kwargs):
        try:
            with wireguard.operation():
                return fn(*args, **kwargs)
        except Exception as exc:
            request = kwargs.get("request") or next((arg for arg in args if isinstance(arg, Request)), None)
            identity = getattr(request.state, "network_change_id", "") if request is not None else ""
            if identity:
                change_guard.finish(identity, [], f"WireGuard 事务异常: {type(exc).__name__}: {exc}")
            if isinstance(exc, (wireguard.OperationBusy, ValueError)):
                return _err(str(exc), 409)
            raise
    return wrapped



def _client_ip(request: Request) -> str:
    """经 nginx 反代时取真实客户端地址。

    nginx 设置 ``X-Real-IP``（自身追加在 XFF 末尾，不可伪造），优先使用；
    回退到 XFF 第一个（兼容直连）。"""
    real = request.headers.get("x-real-ip", "")
    if real:
        return real.strip()[:64]
    fwd = request.headers.get("x-forwarded-for", "")
    if fwd:
        return fwd.split(",")[0].strip()[:64]
    return (request.client.host if request.client else "unknown")[:64]


def _is_ip(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        return False


#: 本机回环地址 (含 IPv4 全段与 v6 回环)。面板进程只监听回环。
_LOOPBACK_PREFIX = "127."
_LOOPBACK_HOSTS = {"127.0.0.1", "::1", "localhost"}


def _peer_is_loopback(request: Request) -> bool:
    peer = (request.client.host if request.client else "").strip()
    return peer in _LOOPBACK_HOSTS or peer.startswith(_LOOPBACK_PREFIX)


def _login_rate_limit_key(request: Request) -> str:
    """登录限流分桶用的 key。

    面板只监听回环, 直连 ``127.0.0.1:9900`` 的人可以随手伪造 ``X-Real-IP`` 来
    让每次尝试都落进新桶 —— 限流就形同虚设 (P3-12)。所以从回环来的连接一律
    忽略 ``X-Real-IP``/``X-Forwarded-For``, 整个回环共用同一个桶: 代价是经 nginx
    失败的登录共享一条退避曲线, 收益是"本机伪造头换桶"这条路彻底没了。
    """
    if _peer_is_loopback(request):
        return "loopback"
    return _client_ip(request)


def _bearer_secret(request: Request) -> str:
    """``Authorization: Bearer <设备 secret>``。

    新客户端 (路由器 1.4.45+) 把设备凭据放在头里: URL 不进 nginx access log、
    不进 shell 历史。``?k=`` 作为旧面板/旧路由器兼容路径继续保留 (P2-6)。
    """
    raw = (request.headers.get("authorization") or "").strip()
    if not raw:
        return ""
    scheme, _, value = raw.partition(" ")
    if scheme.lower() != "bearer":
        return ""
    return value.strip()


def _device_secret(request: Request, k: str = "") -> str:
    """设备凭据统一读取: 优先 Bearer 头, 回退 ?k= 查询参数。"""
    return _bearer_secret(request) or (k or "").strip()


def _sha_response_header(data: bytes) -> dict:
    """下发字节的摘要响应头 (路由器端据此比对完整性, 旧端缺了就只警告)。"""
    helper = getattr(router_client, "sha256_hex", None)
    digest = helper(data) if callable(helper) else hashlib.sha256(data).hexdigest()
    return {"x-zp-sha256": digest}


def _file_sha_header(path: str) -> dict:
    """已落盘文件的摘要响应头 (FileResponse 用: 读一次算 sha256, 内核 20MB 可接受)。"""
    try:
        helper = getattr(router_client, "core_sha256", None)
        digest = helper(path) if callable(helper) else ""
        if not digest:
            with open(path, "rb") as fh:
                digest = hashlib.sha256(fh.read()).hexdigest()
    except OSError:
        return {}
    return {"x-zp-sha256": digest}


def _hopping_ports(base: int) -> list[int]:
    """端口跳跃的端口集合 —— 始终跟着当前主端口走 (带 1000 间隔的三个区间)。

    主端口被改过之后必须重新对齐: 否则「节点卡显示 40001」而 Hysteria 实际
    监听的还是上一轮的 30001/31001/32001, 端口校验也会误报。
    """
    return [p for p in (base + offset for offset in HOP_OFFSETS) if 1 <= p <= 65535] or [base]


# ---------------------------------------------------------------- 会话

def _session_of(state: dict, request: Request) -> str | None:
    token = request.cookies.get(SESSION_COOKIE)
    if not token:
        return None
    sessions = state.get("sessions")
    if not isinstance(sessions, dict):   # state.json 被改坏时不让它变成每请求 500
        return None
    session = sessions.get(token)
    if not isinstance(session, dict):
        return None
    if float(session.get("expires") or 0) < time.time():
        sessions.pop(token, None)
        return None
    return token


def _require_auth(state: dict, request: Request) -> bool:
    authenticated = _session_of(state, request) is not None
    if authenticated:
        change_guard.authorize_write(state, request.url.path, request.method)
        if request.method in {"POST", "PUT", "PATCH", "DELETE"} and request.url.path not in {
            "/api/logout", "/api/logout-all", "/api/backup", "/api/routing/analyze", "/api/routing/preview",
            "/api/update", "/api/update/cores",
        }:
            task = update._read_status()
            if task.get("core_name") and task.get("state") in {"queued", "running"} and update.is_running():
                raise change_guard.ChangeBusy("核心升级进行中，请在任务结束后修改配置")
        spec = change_guard.request_keys(request.url.path, request.method)
        if spec and request.headers.get("x-zp-confirm"):
            if request.headers["x-zp-confirm"] != "90":
                raise change_guard.ChangeBusy("不支持的确认时限，请刷新页面后重试")
            revision = request.headers.get("x-zp-revision")
            if revision and revision != config.configuration_revision(state):
                raise change_guard.ChangeBusy("配置已被其他操作修改，请刷新并核对后重试")
            if not getattr(request.state, "network_change_id", ""):
                request.state.network_before = {key: copy.deepcopy(state.get(key)) for key in spec[1]}
                request.state.network_kind = spec[0]
    return authenticated


def _issue_session(state: dict, request: Request, response: Response) -> None:
    token = crypto.new_token(32)
    sessions = state.setdefault("sessions", {})
    now = int(time.time())
    # 会话数上限: 超出时淘汰最早到期的一个 (防止令牌无限堆积)
    if len(sessions) >= config.MAX_SESSIONS:
        oldest = min(sessions, key=lambda t: sessions[t].get("expires", 0))
        sessions.pop(oldest, None)
    sessions[token] = {
        "username": state["admin"]["username"],
        "created": now,
        "last_seen": now,
        "expires": now + SESSION_TTL,
        "ip": _client_ip(request),
        "ua": security_routes.summarize_ua(request.headers.get("user-agent", "")),
    }
    # 直连 https (含面板自签) 或经 https 反代 (X-Forwarded-Proto) 时启用 Secure 标记;
    # 若回退到明文 HTTP 访问则不启用 (否则 Cookie 会被浏览器丢弃)。
    fwd_proto = request.headers.get("x-forwarded-proto", "").split(",")[0].strip().lower()
    response.set_cookie(
        SESSION_COOKIE,
        token,
        httponly=True,
        secure=request.url.scheme == "https" or fwd_proto == "https",
        samesite="lax",
        max_age=SESSION_TTL,
        path="/",
    )


def _clean_sessions(state: dict) -> int:
    now = time.time()
    before = len(state.get("sessions", {}))
    state["sessions"] = {
        t: s for t, s in state.get("sessions", {}).items() if s.get("expires", 0) > now
    }
    return before - len(state["sessions"])


# ---------------------------------------------------------------- 登录限流

def _login_blocked_for(state: dict, ip: str) -> int:
    """返回剩余封禁秒数 (0 = 未封禁), 顺带清理过期记录。"""
    now = time.time()
    failures = state.setdefault("login_failures", {})
    for key in [k for k, v in failures.items() if now - v.get("ts", 0) > 86400]:
        failures.pop(key, None)
    record = failures.get(ip)
    if not record:
        return 0
    return max(0, int(record.get("until", 0) - now))


def _login_failed(state: dict, ip: str) -> int:
    failures = state.setdefault("login_failures", {})
    record = failures.setdefault(ip, {"n": 0, "until": 0})
    record["n"] = int(record.get("n", 0)) + 1
    record["ts"] = int(time.time())
    if record["n"] > LOGIN_FREE_TRIES:
        block = min(2 ** (record["n"] - LOGIN_FREE_TRIES), LOGIN_MAX_BLOCK)
        record["until"] = int(time.time()) + block
        return block
    return 0


def _login_succeeded(state: dict, ip: str) -> None:
    state.setdefault("login_failures", {}).pop(ip, None)


# ---------------------------------------------------------------- 部署流程

class SetupIn(BaseModel):
    domain: str
    username: str
    password: str
    token: str = ""


def _install_cert(state: dict, timeout: int = 0) -> tuple[bool, str]:
    ok, detail, cert_state = services.install_cert(state["domain"], timeout=timeout or 300)
    state["cert"] = cert_state
    if ok and services.is_prod() and services.is_domain(state["domain"]) and cert_state["type"] != "letsencrypt":
        return False, f"{detail}。域名部署需要受信任证书，请留在当前初始化页重试"
    return ok, detail


def _ensure_cert(state: dict, timeout: int = 0) -> tuple[bool, str]:
    """申请证书前的兜底: 先放一张自签证书, 让 nginx -t 一定过。

    `install_cert` 是在 nginx 80 端口 ACME 校验就绪之后才跑的, 而那份 nginx
    配置本身又引用证书文件 —— 没有这步会陷入「证书要 nginx, nginx 要证书」。

    具体实现与「重新应用配置」共用 (见 apply.ensure_cert_files), 所以证书文件
    后来被删掉时, 那条路径也能自己补回来。
    """
    return apply.ensure_cert_files(state)


def _reload_nginx(state: dict, timeout: int = 0) -> tuple[bool, str]:
    """让刚落盘的 nginx 配置生效 (80 端口 ACME 校验路径)。"""
    ok, detail = services.reload_service("nginx", timeout or 60)
    if not ok and "跳过" not in detail:
        return False, f"nginx 重载失败: {detail}"
    if not ok:  # 本地开发 (无 systemctl): 不算失败
        return True, detail
    return True, "已重载 (80 端口 ACME 校验路径已就绪)"


def _reapply(state: dict, request: Request | None = None) -> list[dict]:
    """修改配置后的热更新闭环 (实现见 zeroproxy.apply, 与 upgrade.sh 共用)。"""
    return apply.reapply(state)


# ---------------------------------------------------------------- 后台落地任务
#
# 为什么要有这一层: 「重新生成配置 → 重启内核 → 验端口」在真机上要 2~4 秒
# (xray -test 0.7s + 重启 xray 0.9s + 端口恢复 0.7s), 而重启 Xray 会掐断
# "走本机链路上网"的浏览器 —— 很多用户就是用自己的节点访问面板的, 于是同步
# 等着干的结果是: 按钮转 4 秒、请求被中断、还可能看不到结果。
#
# 改成: 接口只做"改 state + 落盘 + 立刻回执", 闭环交给后台线程; 前端用
# `GET /api/apply/job?id=` 轮询进度 (400ms 一次), 页面全程可用, 进度条让
# "在动"和"卡住"一眼可分。后台任务自己拿 `config.locked()`, 所以并发点击会
# 自动串行化, 且每次都按最新 state 落地。
#
# `ZP_APPLY_ASYNC=0` 可退回同步返回 (测试 / 本地排查用)。
_APPLY_JOBS: dict[str, dict] = {}
_APPLY_JOBS_LOCK = threading.Lock()
#: 最多留几份任务记录 (前端轮询按 id 取; 留够"刚点完那几秒"就够用了)
_APPLY_JOB_KEEP = 8


def _job_owner(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest() if token else ""


def _persist_jobs_locked(home: str) -> None:
    records = []
    for job in _APPLY_JOBS.values():
        if job.get("home") == home:
            records.append({key: value for key, value in job.items() if key not in {"token", "home"}})
    records.sort(key=lambda item: item.get("started_at", 0))
    config.atomic_write_text(os.path.join(home, "data", "apply-jobs.json"),
                             json.dumps(records[-32:], ensure_ascii=False), mode=0o600)


def _recover_jobs_locked() -> None:
    home = paths()["home"]
    try:
        with open(os.path.join(home, "data", "apply-jobs.json"), encoding="utf-8") as fh:
            records = json.load(fh)
    except (OSError, ValueError):
        return
    if not isinstance(records, list):
        return
    changed = False
    for record in records[-32:]:
        if not isinstance(record, dict) or not isinstance(record.get("id"), str):
            continue
        if record["id"] in _APPLY_JOBS:
            continue
        record.update(home=home, token="")
        if record.get("state") in {"running", "queued"}:
            record.update(state="interrupted", error="面板进程已重启，任务结果待确认；请核对实际状态，不会自动重复执行", finished_at=time.time())
            changed = True
        _APPLY_JOBS[record["id"]] = record
    if changed:
        _persist_jobs_locked(home)


def _recent_jobs(request: Request) -> list[dict]:
    owner = _job_owner(request.cookies.get(SESSION_COOKIE) or "")
    with _APPLY_JOBS_LOCK:
        _recover_jobs_locked()
        jobs = [job for job in _APPLY_JOBS.values()
                if job.get("home") == paths()["home"] and job.get("owner") == owner]
        return [_job_snapshot(job) for job in sorted(jobs, key=lambda x: x["started_at"], reverse=True)[:8]]


def _apply_async_enabled() -> bool:
    return os.environ.get("ZP_APPLY_ASYNC", "1").strip() != "0"


def _job_snapshot(job: dict) -> dict:
    """给前端看的任务快照 (不含 state, 也就不需要拿配置锁)。"""
    started = float(job.get("started_at") or 0)
    end = job.get("finished_at")
    return {
        "id": job["id"],
        "kind": job.get("kind", "apply"),      # 前端据此改文案 (下载 GeoIP / 应用配置)
        "state": job["state"],
        "index": int(job.get("index") or 0),
        "total": int(job.get("total") or len(apply.STEP_NAMES)),
        "current": job.get("current", ""),
        "steps": job.get("steps", []),
        "error": job.get("error", ""),
        "desired_revision": job.get("desired_revision", ""),
        "applied_revision": job.get("applied_revision", ""),
        "elapsed_ms": int(max(0.0, float(end or time.time()) - started) * 1000) if started else 0,
    }


def _job_update(job_id: str, **fields) -> None:
    with _APPLY_JOBS_LOCK:
        job = _APPLY_JOBS.get(job_id)
        if job is not None:
            job.update(fields)
            _persist_jobs_locked(job.get("home") or paths()["home"])


def _new_job(
    request: Request | None, total: int, current: str, kind: str = "apply"
) -> tuple[str, dict]:
    """登记一个后台任务, 返回 (id, 快照)。所有长耗时闭环共用这张表。"""
    with _APPLY_JOBS_LOCK:
        _recover_jobs_locked()
        job_id = uuid_mod.uuid4().hex
        job = {
            "id": job_id,
            "home": paths()["home"],
            "owner": _job_owner((request.cookies.get(SESSION_COOKIE) if request is not None else "") or ""),
            "kind": kind,
            "state": "running",
            "index": 0,
            "total": total,
            "current": current,
            "steps": [],
            "error": "",
            "started_at": time.time(),
            "finished_at": None,
            # 只有发起这个任务的会话能查它的进度 (会话令牌本身就是面板的凭据)
            "token": (request.cookies.get(SESSION_COOKIE) if request is not None else "") or "",
        }
        _APPLY_JOBS[job_id] = job
        _persist_jobs_locked(job["home"])
        return job_id, job


def _finish_job(job_id: str, steps: list[dict], error: str = "") -> None:
    if not error:
        failed = next((step for step in steps if not step.get("ok")), None)
        if failed:
            error = f"{failed.get('name', '配置应用')}: {failed.get('detail', '失败')}"
    with _APPLY_JOBS_LOCK:
        job = _APPLY_JOBS.get(job_id)
        if job is not None:
            job.update(
                state="failed" if error else "done",
                steps=steps,
                error=error,
                finished_at=time.time(),
                index=job.get("index") or job.get("total") or 1,
            )
        # 只裁已结束的任务 (P3-21): 按 started_at 混着 running 一起排序时, 并发任务
        # 超过上限会把**还在跑**的那条删掉, 前端轮询随即 404 / 丢进度。
        finished = [
            key
            for key, item in _APPLY_JOBS.items()
            if item.get("state") in ("done", "failed")
        ]
        stale = sorted(finished, key=lambda k: _APPLY_JOBS[k]["started_at"])[:-_APPLY_JOB_KEEP]
        for key in stale:
            _APPLY_JOBS.pop(key, None)
        if job is not None:
            _persist_jobs_locked(job.get("home") or paths()["home"])


def _running_job(request: Request | None, kind: str | None = None) -> dict | None:
    """这个会话正在跑的任务。`kind` 用来区分"改配置"与"下载 GeoIP 数据" ——
    点 GeoIP 按钮时不能把正在跑的改配置任务当成自己的 (那会变成"下载被跳过")。
    """
    token = (request.cookies.get(SESSION_COOKIE) if request is not None else "") or ""
    with _APPLY_JOBS_LOCK:
        for job in _APPLY_JOBS.values():
            if (
                job.get("state") == "running"
                and job.get("token") == token
                and (kind is None or job.get("kind", "apply") == kind)
            ):
                return _job_snapshot(job)
    return None


#: 串行化"改配置 → 重启服务"这条闭环。它以前是靠 config.locked() 全程持有的,
#: 但那样会让 2-4 秒的 systemctl 重启把登录 / 心跳 / 订阅全部堵在锁外 (P2-2)。
#: 单独一把进程内锁既保证同一时刻只有一次闭环, 又不阻塞其它 state 读写。
_APPLY_RUN_LOCK = threading.RLock()


def _run_apply_job(job_id: str, after=None, on_result=None) -> None:
    """Run a serialized apply and its optional, conflict-aware compensation."""
    steps: list[dict] = []
    error = ""
    with _APPLY_RUN_LOCK:
        try:
            with config.locked():
                state = load_state()
            _job_update(job_id, desired_revision=config.configuration_revision(state))
            steps = apply.reapply(
                state,
                progress=lambda index, total, name: _job_update(
                    job_id, index=index + 1, total=total, current=name
                ),
            )
            _job_update(job_id, applied_revision=(state.get("runtime") or {}).get("applied_revision", ""))
            if after is not None:
                steps.extend(after())
        except Exception as exc:  # noqa: BLE001
            error = f"{type(exc).__name__}: {exc}"
        if on_result is not None:
            try:
                steps.extend(on_result(steps, error))
            except Exception as exc:  # noqa: BLE001
                error = (error + "; " if error else "") + f"补偿异常: {type(exc).__name__}: {exc}"
    _finish_job(job_id, steps, error)


def _reapply_job(
    state: dict, request: Request | None = None, after=None, on_result=None
) -> tuple[list[dict], dict | None]:
    """落地闭环: 生产环境返回 ([], 任务描述) 让前端轮询; 同步模式返回 (steps, None)。

    `after` 是收尾步骤 (如"放行落地端端口"): 它跟配置落地同属一次操作, 放进
    后台一起跑 —— 既省掉一次 `ufw status`, 也不用让用户为它多等。
    """
    if not _apply_async_enabled():
        if on_result is not None:
            save_state(state)
        try:
            steps = _reapply(state, request)
            if after is not None:
                steps.extend(after())
        except Exception as exc:
            if on_result is None:
                raise
            error = f"{type(exc).__name__}: {exc}"
            steps = [{"name": "应用配对参数", "ok": False, "detail": error, "ms": 0}]
            steps.extend(on_result(steps, error))
            return steps, None
        if on_result is not None:
            steps.extend(on_result(steps, ""))
        return steps, None
    job_id, job = _new_job(request, len(apply.STEP_NAMES), apply.STEP_NAMES[0])
    # 先把这次改动落盘再放任务: 后台线程是从磁盘读最新 state 的 (load_state),
    # 不先存的话这次改的节点开关 / 链式条目就白改了。
    save_state(state)
    try:
        threading.Thread(
            target=_run_apply_job, args=(job_id, after, on_result), name=f"zp-apply-{job_id}", daemon=True
        ).start()
    except Exception:
        if on_result is not None:
            on_result([], "配置任务启动失败")
        _finish_job(job_id, [], "配置任务启动失败")
        raise
    return [], _job_snapshot(job)


@router.get("/api/apply/job")
def apply_job(id: str, request: Request):
    """后台落地任务的进度 (前端 400ms 轮询一次)。

    刻意**不读 state**: 任务正把整个闭环跑在 `config.locked()` 里, 这里再去
    `load_state()` 就会排队等它跑完, 进度条也就白做了。鉴权改为"必须是发起
    这个任务的那个会话" —— 令牌本身就是登录时发的那个。
    """
    if not _require_auth(load_state(), request):
        return _err("未登录", 401)
    with _APPLY_JOBS_LOCK:
        _recover_jobs_locked()
        job = _APPLY_JOBS.get(str(id))
        if job is None:
            return _err("任务不存在或已过期", 404)
        token = request.cookies.get(SESSION_COOKIE) or ""
        if job.get("owner") and job["owner"] != _job_owner(token):
            return _err("未登录", 401)
        return _job_snapshot(job)


def _arm_request_change(state: dict, request: Request) -> str:
    before = getattr(request.state, "network_before", None)
    identity = getattr(request.state, "network_change_id", "")
    if identity or before is None:
        return identity
    keys = [key for key in before if state.get(key) != before[key]]
    if not keys:
        return ""
    identity = change_guard.begin(state, before, request.state.network_kind, keys)
    operation = request.headers.get("x-zp-operation", "")
    if re.fullmatch(r"[0-9a-f]{32}", operation):
        state["pending_change"]["operation"] = operation
    request.state.network_change_id = identity
    return identity


def _landing_body(state: dict, request: Request, after=None, on_result=None) -> dict:
    """改配置后的统一回执: 仪表盘数据 + 同步步骤 / 后台任务描述。

    同步模式 (ZP_APPLY_ASYNC=0) 里 `steps` 是完整的七步结果; 异步模式里
    `steps` 为空数组、`job` 有值, 前端据此轮询进度 —— 两种形状前端都认。
    """
    identity = _arm_request_change(state, request)
    if identity:
        previous_result = on_result
        def on_result(steps, error):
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


@router.post("/api/setup")
def setup(payload: SetupIn, request: Request):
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
            return JSONResponse(
                {"error": message, "steps": steps, "retryable": True},
                status_code=500,
            )

        def step_keys(current, t=0):
            # 1. 密钥材料: VLESS UUID 派生 / Reality X25519 密钥对 / 订阅令牌
            reality = current["reality"]
            if not crypto.reality_key_valid(reality["private_key"], reality["public_key"]):
                reality["private_key"], reality["public_key"], reality["short_id"] = crypto.new_reality_keys()
            # 随机 UUID: 与管理员口令**无关** (口令不能进任何会发给客户端的字段,
            # 以前这里是 derive_uuid(username, password) —— UUID 会随每条订阅链接外发)
            current["uuid"] = current["uuid"] or crypto.new_vless_uuid()
            current["subscription_token"] = current["subscription_token"] or crypto.new_token()
            current["admin"] = {"username": username, "password_hash": crypto.hash_password(password)}
            return True, "UUID / Reality 密钥对 / 订阅令牌 就绪"

        def prepare_state(current, t=0):
            current.update(
                {
                    "domain": domain,
                    "trojan_password": secrets.token_hex(16),
                    "hysteria_password": secrets.token_hex(16),
                    "created_at": current["created_at"] or int(time.time()),
                }
            )
            return True, "已在内存中准备, 证书成功后再提交"

        def commit_state(current, t=0):
            with config.locked():
                fresh = load_state()
                if fresh["configured"]:
                    raise RuntimeError("初始化状态已被另一进程提交")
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
            lambda current, t=0: services.generate_hysteria_cert(current["domain"]),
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
            failed = apply.failures(steps)[0]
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
                f"初始化入口恢复: {'成功' if recovered else recovery_detail}"
            )

        _add_step(steps, "启动/重载服务", apply.restart_services, state, timeout=180)
        _add_step(steps, "验证端口监听", apply.verify_listeners, state, timeout=12)

        _clean_sessions(state)
        failed = apply.failures(steps)
        config.audit(
            state,
            "setup",
            f"domain={domain}" + (f" · {len(failed)} 步失败: {failed[0]['name']}" if failed else ""),
            actor=username,
        )
        state["steps"] = steps
        apply.record_runtime(state, steps)
        save_state(state)
        body = _dashboard_body(state, request)
        body["steps"] = steps
        # 步骤结果不回吞: 前端据此显示红色告警, 而不是"全绿但节点不通"
        body["ok"] = not failed
        body["warning"] = (
            f"{failed[0]['name']}: {failed[0]['detail']}" if failed else ""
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
def login(payload: LoginIn, request: Request):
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
            payload.password, state["admin"]["password_hash"]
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
def logout(request: Request):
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
def logout_all(request: Request):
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
    """节点对外端口: vless-ws 固定走 nginx 443, 其余取配置端口。

    取不到就返回 0 而不是抛 KeyError: 这个函数给仪表盘画卡片用, 一个未知的
    节点 id (前端缓存了旧 id / state.json 被外部改坏) 不该让整个
    `/api/dashboard` 变成 500 —— 面板上少一个端口号, 胜过整页打不开。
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


def _node_view(state: dict, traffic: dict | None, states: dict | None = None) -> dict:
    nodes = state.get("nodes", {})
    links = share_links.share_links(state)
    if states is None:
        states = {name: services.service_state(name) for name in ("xray", "hysteria2", "nginx")}
    by_node = (traffic or {}).get("by_node", {})
    out = []
    for meta in NODES:
        nid = meta["id"]
        enabled = bool(nodes.get(nid, True))
        note = None
        if nid == "trojan" and enabled and not xray_config.cert_usable(state):
            note = "待证书: 证书未就绪, 入站未生效"
        out.append(
            {
                **meta,
                "enabled": enabled,
                "host": state["domain"],
                "port": _port_for(state, nid),
                "editable_port": nid != "vless-ws",
                "service_state": states.get(meta["service"], "unknown"),
                "share_link": links.get(nid) if enabled else None,
                "note": note,
                "qr_url": f"/api/nodes/{nid}/qr" if enabled else None,
                "traffic": by_node.get(nid, {"uplink": 0, "downlink": 0}) if traffic else None,
            }
        )
    # 链式中转节点 (客户端连本机, 出网走落地端) —— 对面板就是"多了一张普通节点卡"
    for entry in (state.get("chain") or {}).get("entries") or []:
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
                    f"客户端连本机 {state['domain']}:{entry.get('local_port')}, "
                    f"出口 IP 是落地服务器 {entry.get('host')}"
                    + (" · 已设为默认出口 (本机四类 Xray 节点改走它)" if entry.get("default_out") else "")
                ),
                "chain": True,
                "via": f"{entry.get('host')}:{entry.get('port')}",
                "default_out": bool(entry.get("default_out")),
                "last_probe": probe,
                "enabled": enabled,
                "host": state["domain"],
                "port": int(entry.get("local_port") or 0),
                "editable_port": False,
                "service_state": states.get("xray", "unknown"),
                "share_link": links.get(nid) if enabled else None,
                "note": None,
                "qr_url": f"/api/nodes/{nid}/qr" if enabled else None,
                "traffic": by_node.get(nid, {"uplink": 0, "downlink": 0}) if traffic else None,
            }
        )
    return out


def _cert_view(state: dict) -> dict:
    cert = state["cert"]
    # 磁盘是权威来源: certbot.timer 自动续期只写磁盘、不写 state["cert"]["not_after"],
    # 若只信 state, 续期后仪表盘仍显示旧到期日, 用户会以为续期没生效。
    not_after = cert.get("not_after") or 0
    cert_file = cert.get("cert_file") or ""
    if cert.get("type") == "letsencrypt" and cert_file and os.path.isfile(cert_file):
        disk_not_after = services._cert_not_after(cert_file)
        if disk_not_after:
            not_after = disk_not_after
    days_left = max(0, int((not_after - time.time()) // 86400)) if not_after else 0
    return {**cert, "not_after": not_after, "days_left": days_left}


def _post_setup_redirect(state: dict, request: Request) -> dict:
    """初始化完成后, 要不要把用户直接送到"真证书 + 域名"的面板。

    必须两个条件都成立才敢跳: 证书是 Let's Encrypt 签的, 并且从本机按浏览器的方式
    访问 `https://<域名>/panel/api/info` 真的能通 (DNS 已解析 + nginx 已挂真证书)。
    否则跳过去只会把用户扔到一个打不开或证书报错的页面 —— 那还不如留在 IP 页面并说清
    原因。用户是在 IP 页面上初始化的, 所以这一步是"从自签兜底切到正式入口"的唯一机会。
    """
    domain = (state.get("domain") or "").strip()
    url = share_links.panel_base_url(request, state)
    # 80 端口在配置完成后只提供 ACME 与跳转。从 IP 引导时，可以给出原 IP 的
    # 备用面板地址。域名受 HSTS 约束，未通过验证时不能把它当成自签备用入口。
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
    """本机作为落地端时 QUIC 证书的当前指纹 (chain-quic 提供; 没有就返回空串)。"""
    fn = getattr(chain, "current_exit_pin", None)
    if not callable(fn):
        return ""
    try:
        return str(fn(state) or "").strip().lower()
    except Exception:  # noqa: BLE001 — 自检项坏掉不能把整个仪表盘打成 500
        return ""


def _chain_view(state: dict) -> dict:
    """链式代理卡片的数据: 本机作为落地端的配对码 + 已连接的中转条目。

    QUIC 证书固定 (P1-1 / P2-7) 的三个视图字段, 字段名是前端契约:
      * `entries[].pin_ok`      —— 这条链路有没有可用的对端证书指纹;
      * `entries[].needs_repair` —— 需要重新配对 (旧 v2 码 / 缺少有效指纹);
      * 顶层 `exit_pin`         —— 本机落地端证书当前指纹 (没开落地端 QUIC 时为空);
      * 顶层 `pin_mismatch`     —— 兼容字段，固定为 False；不使用本机证书推断远端身份。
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
                # 证书固定的三项 (前端按这些字段渲染, 名字不可改)
                "hy_cert_pin": pin,
                "pin_ok": bool(pin_ok),
                "needs_repair": not bool(pin_ok),
                "enabled": bool(entry.get("enabled", True)),
                "default_out": bool(entry.get("default_out")),
                "created_at": int(entry.get("created_at") or 0),
                "last_probe": probe,
                "probe_current": bool(probe.get("config_fingerprint")) and
                    probe.get("config_fingerprint") == chain.probe_fingerprint(entry),
            }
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
        # 落地端证书当前指纹 + 是否存在过期指纹 (P2-7)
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
    """仪表盘数据的轻量指纹: 节点开关 / 服务状态 / 证书类型 / 链式状态。
    不含流量数字和更新时间戳 (它们每次都会变, 会阻止进入安静期)。
    前端轮询时对比新旧指纹, 相同则拉长刷新间隔。"""
    nodes = state.get("nodes", {})
    node_states = []
    for nid in ("vless-reality", "vless-xhttp", "vless-ws", "trojan", "hysteria2"):
        node_states.append(f"{nid}:{bool(nodes.get(nid, True))}")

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
    geo_files = geo.get("files") if isinstance(geo.get("files"), dict) else {}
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
        # 客户端设备 (路由器/手机/电脑) + 路由器安装脚本的元信息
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
        "runtime": {**(state.get("runtime") or {}), "can_restore": os.path.isfile(os.path.join(paths()["data_dir"], "runtime-last-good.json"))},
        "recent_jobs": _recent_jobs(request),
    }


@router.get("/api/status")
def status(request: Request):
    state = load_state()
    return {
        "configured": state["configured"],
        "authenticated": _require_auth(state, request),
        # 前端据此提示「请用带 token 的链接打开」
        "token_required": bool(config.bootstrap_token()) and not state["configured"],
    }


@router.get("/api/dashboard")
def dashboard(request: Request):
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
def audit_list(
    request: Request,
    limit: int = 50,
    before: int = 0,
    category: str = "",
    q: str = "",
    failed: int = 0,
):
    """操作记录的一页 (新的在前)。

    为什么要有独立接口: 仪表盘每 20 秒拉一次, 把 500 条记录塞进去纯属浪费; 而
    "翻到更早的记录 / 按分类和关键字筛"只有用户真去看的时候才需要。分页用 id 游标
    而不是 offset —— 翻页期间随时会来新记录, offset 会让第二页混进已看过的条目。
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
def audit_clear(request: Request):
    """清空面板保留的操作记录。

    只清 `state.json` 里的环形缓冲 (最近 500 条), **不动服务器上的归档文件**
    (`data/audit.log`): 那是"更早的记录"的唯一副本, 删文件是不可逆的动作, 不该由一个
    按钮顺手做掉 —— 面板上会把这一点写清楚。清空这个动作本身也会记一条, 所以清完不会
    出现"空得可疑、看不出谁动过"的状态。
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
def restore_last_good(request: Request):
    with _APPLY_RUN_LOCK:
        with config.locked():
            state = load_state()
            if not _require_auth(state, request):
                return _err("未登录", 401)
            try:
                with open(os.path.join(paths()["data_dir"], "runtime-last-good.json"), encoding="utf-8") as fh:
                    good = json.load(fh)
            except (OSError, ValueError):
                return _err("没有可恢复的成功配置，请先运行诊断", 409)
            if not isinstance(good, dict):
                return _err("恢复快照无效，请通过服务器终端检查", 409)
            for key in config.RUNTIME_FIELDS:
                if key in good:
                    state[key] = copy.deepcopy(good[key])
            config.audit(state, "runtime_restore", "恢复最近一次成功配置，保留账号、会话和设备注册", actor=_client_ip(request))
            save_state(state)
        steps = apply.reapply(state)
        with config.locked():
            body = _dashboard_body(load_state(), request)
        body.update(steps=steps, ok=not apply.failures(steps))
        return body


@router.post("/api/nodes/{node_id}/enabled")
def set_node_enabled(node_id: str, payload: NodeEnabledIn, request: Request):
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
            return _err("配置已被其他操作修改，请刷新并核对后重试", 409)
        if entry is not None:
            entry.update(enabled=payload.enabled, last_probe={})
            if not payload.enabled:
                entry["default_out"] = False
        else:
            state["nodes"][node_id] = payload.enabled
        config.audit(state, "toggle_node", f"{node_id}={'on' if payload.enabled else 'off'}", actor=_client_ip(request))
        return _landing_body(state, request)


@router.post("/api/nodes/{node_id}/toggle")
def toggle_node(node_id: str, request: Request):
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
def toggle_hopping(request: Request):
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
            if not state["hysteria_hopping"]:
                return []
            return [
                {
                    "name": "放行端口跳跃区间",
                    "ok": True,
                    "detail": services.open_firewall_ports(state["hysteria_ports"], "udp"),
                    "ms": 0,
                }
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
    # 客户端分流模板 (只影响订阅生成, 不动服务端配置)
    template: str | None = None
    # 用户自定义分流规则 (直连/代理/AI/流媒体/落地/拦截)
    custom_rules: dict[str, list[str]] | None = None
    # GeoIP 分流开关 (数据文件缺失时规则不会下发, 见 xray_config.geo_rules)
    geodata_enabled: bool | None = None
    block_private: bool | None = None
    block_ads: bool | None = None
    block_tracking: bool | None = None
    block_malicious: bool | None = None
    ad_allowlist: list[str] | None = None


class UpdateIn(BaseModel):
    """一键更新的可选项。

    `core` 默认 False: 内核 (Xray / Hysteria 2) 升级会改变配置语义, 只由用户在
    面板上显式勾选才会执行 —— 详见 update.start 的说明。
    """

    core: bool = False


@router.post("/api/settings")
def update_settings(payload: SettingsIn, request: Request):
    """高级设置: Reality 伪装 SNI / Hysteria 伪装站点 / 节点端口。"""
    with config.locked():
        state = load_state()
        if not _require_auth(state, request):
            return _err("未登录", 401)

        if payload.expected_revision and payload.expected_revision != config.configuration_revision(state):
            return _err("配置已被其他操作修改，请刷新并核对后重试", 409)

        if payload.expected_settings_revision and payload.expected_settings_revision != config.settings_revision(state):
            return _err("分流或服务器配置已被其他操作修改，请重新分析后保存", 409)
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
        if require_confirmation and not 30 <= payload.confirmation_timeout <= 300:
            return _err("确认时限应在 30–300 秒之间", 400)
        if congestion_changed:
            mode = payload.hysteria_congestion
            version = services.service_version("hysteria2") if mode != "negotiated" and services.is_prod() else None
            error = hysteria_config.congestion_error(mode, version)
            if error:
                return _err(error)
        if failover_changed and payload.chain_failover not in xray_config.CHAIN_FAILOVER_MODES:
            return _err("链式多落地高可用模式只能是 off / leastPing / leastLoad")
        if xmode_changed and payload.xhttp_mode not in xray_config.XHTTP_MODES:
            return _err("XHTTP 传输模式只能是 auto / packet-up / stream-up / stream-one")
        if xxmux_changed and payload.xhttp_xmux not in xray_config.XHTTP_XMUX_PROFILES:
            return _err("XHTTP XMUX 连接池档位只能是 off / balanced / aggressive")
        before = copy.deepcopy(state)

        if payload.reality_sni is not None:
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
                if not isinstance(port, int) or not (1 <= port <= 65535):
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
                    f"端口 {port}/{proto} 被 {seen[(port, proto)]} 与 {key} 同时占用, 请换一个"
                )
            seen[(port, proto)] = key
        # 原生 WireGuard 走 UDP，和 Hysteria 2 共享同一个协议号空间 —— 端口撞了
        # 两个服务只能起来一个, 客户端看到的是"另一个能用, 这个全超时"。
        wg_cfg = state.get("wireguard") or {}
        if wg_cfg.get("enabled") and wg_cfg.get("port"):
            wg_port = int(wg_cfg["port"])
            if (wg_port, "udp") in seen:
                return _err(
                    f"UDP {wg_port} 已被 WireGuard 占用, 请给 {seen[(wg_port, 'udp')]} 换一个端口"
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

        if new_template and new_template != state.get("routing", {}).get("template"):
            state.setdefault("routing", {})["template"] = new_template
            changed.append(f"template={new_template}")

        if payload.custom_rules is not None:
            cleaned_rules: dict[str, list[str]] = {
                "direct": [], "proxy": [], "ai": [], "streaming": [], "landing": [], "block": [],
            }
            for k in cleaned_rules:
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
            geo.get("enabled")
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
                if item.strip() and (not n or share_links._is_ip_or_cidr(n)):
                    return _err("广告放行白名单只接受合法域名")
                if n and n not in cleaned_allow:
                    cleaned_allow.append(n)
            if cleaned_allow != list(geo.get("ad_allowlist") or []):
                geo["ad_allowlist"] = cleaned_allow
                changed.append(f"ad_allowlist={len(cleaned_allow)}条")

        if not changed:
            return _err("没有需要修改的内容")

        config.audit(state, "settings", ", ".join(changed), actor=_client_ip(request))
        # 只有模板/自定义客户端规则跳过应用；基础防护不再依赖 Geo 数据。
        client_rules_only = all(
            item.startswith("template=")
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
                }
            )
            state["steps"] = steps
            save_state(state)
            body = _dashboard_body(state, request)
            body["steps"] = steps
            return body

        def open_moved_ports() -> list[dict]:
            # 改过端口就得让防火墙跟上: install.sh 只按默认端口写了那几条放行规则,
            # 换了端口而 ufw 还挡着的话, 端口在本机是听的、面板全绿, 外面却连不上。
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
                ["ports", "reality", "xhttp", "mptcp", "hysteria_masquerade", "hysteria_congestion", "hysteria_obfs", "hysteria_ports", "chain", "geodata", "routing"],
                payload.confirmation_timeout)
            def callback(steps, error):
                change_guard.finish(identity, steps, error)
                return []
        return _landing_body(state, request, after=open_moved_ports, on_result=callback)


class RuleAnalysisIn(BaseModel):
    custom_rules: dict[str, list[str]]


@router.post("/api/routing/analyze")
def analyze_routing(payload: RuleAnalysisIn, request: Request):
    state = load_state()
    if not _require_auth(state, request):
        return _err("未登录", 401)
    try:
        result = rule_analysis.analyze(payload.custom_rules, share_links.custom_rules_of(state), share_links.normalize_target)
    except ValueError as exc:
        return _err(str(exc), 400)
    result["settings_revision"] = config.settings_revision(state)
    return result


def rollback_network_change(identity: str | None = None, force: bool = False) -> list[dict]:
    with _APPLY_RUN_LOCK, wireguard.operation():
        with config.locked():
            state = load_state()
            pending = state.get("pending_change") or {}
            if identity and identity != pending.get("id"):
                raise ValueError("变更不存在或已被替换")
            if not force and not change_guard.due(state):
                return []
            if pending.get("state") in {"confirmed", "rolled_back"}:
                return []
            if pending.get("state") not in change_guard.ACTIVE | {"rollback_failed"}:
                raise ValueError("当前没有可回滚的临时变更")
            expected = (pending.get("restore_target") or pending.get("target")) if pending.get("state") in {"rolling_back", "rollback_failed"} else pending.get("target")
            actual = change_guard.fingerprint(state, pending["keys"])
            baseline = change_guard.fingerprint(pending["before"], pending["keys"])
            if expected and actual not in {expected, baseline}:
                pending.update(state="rollback_failed", error="配置已发生其他变化，未覆盖；请通过诊断或服务器终端恢复")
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
        except Exception as exc:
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
        return steps + [{"name": "限时回滚", "ok": not error, "detail": error or "已恢复并验证旧配置"}]


@router.get("/api/changes/{identity}")
def network_change_status(identity: str, request: Request):
    state = load_state()
    if not _require_auth(state, request):
        return _err("未登录", 401)
    view = change_guard.view(state)
    if not view or view["id"] != identity:
        return _err("变更不存在", 404)
    return view


@router.post("/api/changes/{identity}/confirm")
def confirm_network_change(identity: str, request: Request):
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
def cancel_network_change(identity: str, request: Request):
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
def test_routing_match(request: Request, target: str = "", tpl: str = ""):
    """实时测试域名或 IP 在当前分流模板与自定义规则下的命中策略。"""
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
def routing_preview(request: Request, payload: RoutingPreviewIn):
    """Compare rendered subscriptions locally. Keep the targets in the request body."""
    state = load_state()
    if not _require_auth(state, request):
        return _err("未登录", 401)
    targets, tpl, scope = payload.targets, payload.tpl, payload.scope
    if scope not in {"clash", "router", "router-lite", "singbox"} or (tpl and tpl not in share_links.TEMPLATES):
        return _err("未知的客户端配置或分流模板", 400)
    if not 1 <= len(targets) <= 12 or any(len(target) > 253 for target in targets):
        return _err("一次最多检查 12 个目标，每个最多 253 个字符", 400)
    effective = apply.subscription_state(state)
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
            return share_links.simulate_singbox_match(target, profiles[side][1], compiled[side])
    else:
        compiled = {side: share_links.clash_rules(config_state, template, base=base, geo=scope != "router-lite")
                    for side, (config_state, template) in profiles.items()}

        def match(target: str, side: str) -> dict:
            config_state, template = profiles[side]
            return share_links.simulate_match(target, config_state, template, base=base, rules=compiled[side])

    rows = []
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


# ---------------------------------------------------------------- 链式代理

def _random_password(length: int = 24) -> str:
    """给专用凭据用的随机密码 (与面板密码无关, 泄露了只影响这一条链)。"""
    return secrets.token_urlsafe(length)[:length]


class ChainExitIn(BaseModel):
    action: str = "generate"      # generate | rotate | disable
    port: int | None = None
    label: str | None = None
    #: 是否额外开放「内层 QUIC」(Hysteria 2)。None = 不动这一项
    hy_enabled: bool | None = None
    hy_port: int | None = None


@router.post("/api/chain/exit")
def chain_exit(payload: ChainExitIn, request: Request):
    """本机作为落地端: 生成 / 轮换配对码, 改端口, 或直接关闭。

    凭据是**专用的** (独立 UUID + 独立端口), 与订阅里那份完全分开 ——
    所以把配对码给出去、或随时「重新生成」作废旧的, 都不影响自己的用户。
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
            "exit", {"enabled": False, "port": chain.DEFAULT_EXIT_PORT, "uuid": "", "label": "", "created_at": 0}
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
            changed = ["关闭落地端 (入站已下线, 配对码作废且不会复用)"]
        else:
            changed = []
            # 本机地址 (域名 / IPv4) 会被原样写进配对码; IPv6 装不下, 当场说清
            host_error = chain.exit_host_error(state)
            if host_error:
                return _err(host_error)
            port = int(payload.port or exit_cfg.get("port") or chain.DEFAULT_EXIT_PORT)
            if not 1 <= port <= 65535:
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

            # 内层 QUIC (Hysteria 2): 独立 UDP 端口 + 独立密码 + 按 SNI 自签的证书。
            # 关掉时把密码一并作废 —— 否则重新打开后, 旧配对码里的那半截还能用。
            if payload.hy_enabled is not None:
                want_hy = bool(payload.hy_enabled)
                if want_hy != bool(exit_cfg.get("hy_enabled")) or action == "rotate":
                    changed.append("开放内层 QUIC (Hysteria 2)" if want_hy else "关闭内层 QUIC")
                exit_cfg["hy_enabled"] = want_hy
                if want_hy:
                    exit_cfg["hy_sni"] = chain_quic.exit_sni(state)
                else:
                    # 关掉 = 那半截凭据当场作废: 否则重新打开时旧配对码的 QUIC 部分
                    # 会"复活"(Reality 那半截在关闭落地端时也是这么处理的)
                    exit_cfg["hy_password"] = ""
            if payload.hy_port is not None and int(payload.hy_port) != int(exit_cfg.get("hy_port") or 0):
                hy_port = int(payload.hy_port)
                if not 1 <= hy_port <= 65535:
                    return _err("QUIC 端口需在 1-65535 之间")
                if hy_port != int(exit_cfg.get("port") or 0) and hy_port in chain.used_ports(state):
                    return _err(f"QUIC 端口 {hy_port} 已被本机其它节点/链式条目占用, 换一个")
                if not services.port_available(hy_port, "udp"):
                    return _err(f"端口 {hy_port}/udp 已被系统里其它进程占用, 换一个")
                exit_cfg["hy_port"] = hy_port
                changed.append(f"QUIC 端口 {hy_port}/udp")
            if exit_cfg.get("hy_enabled"):
                if not exit_cfg.get("hy_password") or action == "rotate":
                    exit_cfg["hy_password"] = _random_password()
                    changed.append("QUIC 专用密码已生成" if action != "rotate" else "QUIC 密码已轮换")
                ok_cert, cert_detail = chain_quic.ensure_exit_cert(state)
                if not ok_cert:
                    return _err(f"QUIC 内层证书生成失败: {cert_detail}")
            if payload.label is not None:
                label = payload.label.strip()[:40]
                if label != (exit_cfg.get("label") or ""):
                    exit_cfg["label"] = label
                    changed.append(f"名称改为「{label}」")
            if not changed:
                changed.append("落地端已是最新状态")

        config.audit(state, "chain_exit", "; ".join(changed), actor=_client_ip(request))

        def open_exit_port() -> list[dict]:
            if not exit_cfg.get("enabled"):
                return []
            rows = [
                {
                    "name": "放行落地端端口",
                    "ok": True,
                    "detail": services.open_firewall_port(exit_cfg["port"], "tcp"),
                    "ms": 0,
                }
            ]
            if exit_cfg.get("hy_enabled"):
                # QUIC 内层是 UDP: 与主 Hysteria 2 节点一样, 没放行的话客户端一直超时
                rows.append(
                    {
                        "name": "放行落地端 QUIC 端口 (UDP)",
                        "ok": True,
                        "detail": services.open_firewall_port(exit_cfg["hy_port"], "udp"),
                        "ms": 0,
                    }
                )
            return rows

        return _landing_body(state, request, after=open_exit_port)


class ChainEntryIn(BaseModel):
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
            return "这份配对码里没有 QUIC 凭据，请到落地端开启内层 QUIC 后复制新码"
        if not re.fullmatch(r"[0-9a-f]{64}", str(target.get("hy_cert_sha256") or "")):
            return "配对码缺少有效 QUIC 证书指纹，请升级落地端后复制带证书指纹的新码"
        if not chain_quic.binary():
            return "本机没有 hysteria 二进制，用不了 QUIC 内层"
    return ""


@router.post("/api/chain/entries")
def chain_entry_add(payload: ChainEntryIn, request: Request):
    """中转端: 粘贴落地端的配对码 → 校验 → 真实握手 → 落地成新节点。"""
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
                    "要换凭据请使用该条目的「更新配对码」"
                )
        if target["host"] in (state["domain"], "127.0.0.1", "localhost") and target["port"] in (
            chain.used_ports(state)
        ):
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
            return _err("这个落地端已被另一项操作添加，请刷新列表后使用现有条目", 409)
        # 探测是在锁外跑的 (起临时客户端 + 真实出网, 好几秒), 期间本机状态可能已经
        # 变了。落地这一瞬间必须重新确认当初挑的端口还空着, 否则两条链会撞到同一个
        # 端口, 落地时 `xray -test` 直接失败。
        if int(local_port) in chain.used_ports(state) or not services.port_available(
            int(local_port), "tcp"
        ):
            if payload.local_port is not None:
                return _err("指定的本机端口在探测期间已被占用，请选择其它端口", 409)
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
            entries, payload.label or target["label"] or target["host"], target["host"]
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
        )

        def after_landing() -> list[dict]:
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


class ChainEntryPatch(BaseModel):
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
def chain_entry_update(entry_id: str, payload: ChainEntryPatch, request: Request):
    """启用/停用某条链式连接、设为默认出口、改名。"""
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
                    "请让落地端升级后重新生成配对码, 删掉这条再按新码接一次"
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
            changed.append(
                f"{label} 设为默认出口 (本机四类 Xray 节点改走它)" if entry["default_out"]
                else f"{label} 取消默认出口"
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
                            "请让落地端打开后用新配对码重新接一次"
                        )
                    if not entry.get("hy_cert_sha256"):
                        return _err(
                            "这条链来自旧版 QUIC 配对码, 缺少证书指纹; "
                            "请让落地端升级并重新生成配对码后再接一次"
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
                    "内层改为 QUIC (Hysteria 2)" if want == "hysteria2" else "内层改回 Reality"
                )
        if payload.hy_bw is not None:
            bw = max(0, min(int(payload.hy_bw), 10000))
            if bw != int(entry.get("hy_bw") or 0):
                entry["hy_bw"] = bw
                entry["last_probe"] = {}
                changed.append(
                    f"Brutal 带宽 {bw} Mbps (重启内核生效)" if bw else "Brutal 已关闭 (回到 BBR)"
                )
        if not changed:
            return _err("没有需要修改的内容")

        action = "chain_update" if payload.transport is None else "chain_transport"
        config.audit(state, action, "; ".join(changed), actor=_client_ip(request))
        return _landing_body(state, request)


class ChainPairIn(BaseModel):
    code: str


@router.post("/api/chain/entries/{entry_id}/pair")
def chain_entry_pair(entry_id: str, payload: ChainPairIn, request: Request):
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
        transport = entry.get("transport") or "reality"
        error = _chain_transport_error(target, transport)
        if error:
            return _err(error)
        if target["host"] in (state["domain"], "127.0.0.1", "localhost") and target["port"] in chain.used_ports(state):
            return _err("配对码指向本机自己的端口，落地端应为另一台服务器")
        if any(e is not entry and chain.same_target(e, target) for e in state["chain"]["entries"]):
            return _err("这个落地端已经由其它条目使用", 409)
        previous = chain.probe_fingerprint(entry)
        target.update(transport=transport, hy_bw=int(entry.get("hy_bw") or 0))

    probe = chain.probe_target(target, state=state)
    if not probe.get("ok") and probe.get("probe_ok", True):
        return _err("新配对码验证失败，原条目保留: " + str(probe.get("detail") or "链路不通"))

    with config.locked():
        state = load_state()
        if not _require_auth(state, request):
            return _err("未登录", 401)
        entry = _find_chain_entry(state, entry_id)
        if entry is None:
            return _err("链式条目已被删除", 409)
        if chain.probe_fingerprint(entry) != previous:
            return _err("验证期间条目配置已变化，请刷新后重新配对", 409)
        if any(e is not entry and chain.same_target(e, target) for e in state["chain"]["entries"]):
            return _err("这个落地端已被其它操作添加，原条目保留", 409)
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
        entry["last_probe"] = {
            "config_fingerprint": chain.probe_fingerprint(entry),
            "ts": int(time.time()), "ok": bool(probe.get("ok")),
            "probe_ok": bool(probe.get("probe_ok", True)),
            "ms": probe.get("ms"), "tcp_ms": probe.get("tcp_ms"),
            "exit_ip": probe.get("exit_ip") or "", "detail": probe.get("detail") or "",
        }
        config.audit(state, "chain_repair", f"更新配对参数 · {entry.get('label') or entry['host']}", actor=_client_ip(request))
        submitted = chain.probe_fingerprint(entry)

        def compensate(steps: list[dict], error: str) -> list[dict]:
            if not error and all(step.get("ok") for step in steps):
                return []
            with config.locked():
                fresh = load_state()
                current = _find_chain_entry(fresh, entry_id)
                if current is None or chain.probe_fingerprint(current) != submitted:
                    return [{"name": "恢复原配对参数", "ok": False, "detail": "条目已被其它操作修改，未覆盖并发更改，请核对实际配置", "ms": 0}]
                if any(e is not current and chain.same_target(e, original_pair) for e in fresh["chain"]["entries"]):
                    return [{"name": "恢复原配对参数", "ok": False, "detail": "原落地已被其它条目使用，请核对实际配置", "ms": 0}]
                for key in ("host", "port", "uuid", "pbk", "sid", "sni", "flow", "hy_port", "hy_pw",
                            "hy_sni", "hy_cert_sha256", "hy_socks_port", "last_probe"):
                    if key in original_pair:
                        current[key] = copy.deepcopy(original_pair[key])
                    else:
                        current.pop(key, None)
                config.audit(fresh, "chain_repair_failed", "配对应用失败，恢复原凭据", actor="system")
                save_state(fresh)
            try:
                recovered = apply.reapply(fresh)
                ok = all(step.get("ok") for step in recovered)
                detail = "已恢复原配对参数并重新应用" if ok else "原配对参数已恢复，但服务恢复失败，请查看诊断"
            except Exception as exc:  # noqa: BLE001
                ok, detail = False, f"原配对参数已恢复，但服务恢复异常: {exc}"
            result = {"name": "恢复原配对参数", "ok": ok, "detail": detail, "ms": 0}
            with config.locked():
                final = load_state()
                final["steps"] = [*steps, result]
                save_state(final)
            return [result]

        return _landing_body(state, request, on_result=compensate)


@router.post("/api/chain/entries/{entry_id}/probe")
def chain_entry_probe(entry_id: str, request: Request):
    """单条链式连接的测速: 真的穿过落地端出网一次, 读回落地出口 IP。"""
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
            return _err("探测期间链路配置已变化，结果已丢弃，请重新验证", 409)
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
            }
        ]
        return body


@router.delete("/api/chain/entries/{entry_id}")
def chain_entry_delete(entry_id: str, request: Request):
    """断开并删除一条链式连接 (落地端的凭据不受影响)。"""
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
        config.audit(state, "chain_delete", label, actor=_client_ip(request))
        return _landing_body(state, request)


@router.post("/api/apply")
def apply_endpoint(request: Request):
    with config.locked():
        state = load_state()
        if not _require_auth(state, request):
            return _err("未登录", 401)
        config.audit(state, "apply", actor=_client_ip(request))
        return _landing_body(state, request)


@router.post("/api/renew")
def renew(request: Request):
    with config.locked():
        state = load_state()
        if not _require_auth(state, request):
            return _err("未登录", 401)
        before = (state.get("cert") or {}).get("cert_file", "")
        ok, detail = services.renew_cert(state)
        config.audit(state, "renew_cert", detail, actor=_client_ip(request))
        steps: list[dict] = []
        job: dict | None = None
        if ok and (state.get("cert") or {}).get("cert_file", "") != before:
            # 首次拿到 Let's Encrypt 证书: nginx / xray 里写的还是自签证书路径,
            # 必须重新生成配置并热重载, 否则浏览器 / 客户端仍看到自签证书。
            steps, job = _reapply_job(state, request)
        else:
            save_state(state)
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
    """链式 QUIC 证书固定的自检项 (chain.diagnose_items, chain-quic 提供)。

    统一成 /api/diagnose 现有项的样子: `name` / `ok` / `detail` / `fixable`,
    另带 `id` / `title` / `hint` (链式那两项的原始 schema)。取不到函数 (旧代码 /
    降级部署) 就返回空 —— 不能因为一个自检项不存在把整个诊断打成 500。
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
            }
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
            }
        )
    return out


def _diagnose(state: dict) -> list[dict]:
    """逐项自检 (只读), 修复动作交给 /api/repair。"""
    checks: list[dict] = []

    def add(name: str, ok: bool, detail: str, fixable: bool = False) -> None:
        stage = "configuration" if "配置" in name or "GeoIP" in name or "入站" in name else "tls" if "证书" in name else "ingress"
        checks.append({"name": name, "ok": bool(ok), "detail": detail, "fixable": fixable,
                       "stage": stage, "next_step": ("预览修复计划，应用后重新检查" if fixable else "核对目标地址、DNS 与防火墙后重试")})

    prod = services.is_prod()

    # 1. 服务状态
    for service, label in (("xray", "Xray 核心"), ("hysteria2", "Hysteria 2"), ("nginx", "Nginx")):
        st = services.service_state(service)
        if not prod:
            add(label, True, f"{st} (本地开发环境, 跳过服务检查)")
        else:
            add(label, st in ("active", "running"), f"systemd 状态: {st}", fixable=True)

    # 2. 配置合法性
    config_file = paths()["xray_config"]
    if not os.path.exists(config_file):
        add("Xray 配置", False, "配置文件不存在", fixable=True)
    else:
        ok, detail = services.xray_config_test()
        add("Xray 配置", ok, "xray -test 通过" if ok else f"xray -test 失败: {detail}", fixable=True)

    # 3. 入站与节点开关一致
    cfg: dict = {}
    try:
        with open(config_file, "r", encoding="utf-8") as fh:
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
        add("入站与节点开关一致", False, f"读取配置失败: {exc}", fixable=True)

    # 3b. GeoIP 数据与分流规则的一致性 (不一致会让 Xray 整体启动失败)
    geo = geodata.status(state)
    rules_text = json.dumps(cfg.get("routing", {}).get("rules", []), ensure_ascii=False)
    rules_use_geo = ("geoip:" in rules_text) or ("geosite:" in rules_text)
    # 上次下载为什么失败 —— 数据没到位时这是用户唯一能拿到的线索, 别让他只能反复点按钮
    geo_err = f" · 上次更新失败: {geo['last_error'][:90]}" if geo.get("last_error") else ""
    if rules_use_geo and not geodata.present():
        add(
            "GeoIP 数据",
            False,
            f"配置里有 geo 分流规则但数据文件缺失 — Xray 将无法启动{geo_err}",
            fixable=True,
        )
    elif not geo["enabled"]:
        add("GeoIP 数据", True, f"未启用分流 (下载数据后可开启私有地址防护/广告拦截){geo_err}")
    else:
        age = geo["age_days"]
        add(
            "GeoIP 数据",
            geo["active"] and (age <= 30 or age < 0),
            f"{geo['source'] or '未知来源'} · {age} 天前更新 · "
            f"{'已启用分流' if geo['active'] else '数据缺失, 规则未下发'}{geo_err}",
        )

    # 4. 证书
    cert = state["cert"]
    if cert["type"] == "none":
        add("TLS 证书", False, "尚未申请证书 (Trojan / WS 节点不可用)", fixable=True)
    else:
        days = max(0, int((cert["not_after"] - time.time()) // 86400)) if cert["not_after"] else 0
        exists = bool(cert["cert_file"]) and os.path.exists(cert["cert_file"])
        add(
            "TLS 证书",
            exists and days > 7,
            f"{cert['type']} · 剩余 {days} 天 · {'文件存在' if exists else '文件缺失'}",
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
def diagnose(request: Request):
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


@router.post("/api/repair")
def repair(request: Request):
    """一键自愈: 重新生成全部配置 → 校验 → 重启服务 → 复检。"""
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
def traffic(request: Request):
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
def update_status(request: Request, force: int = 0):
    """查看当前版本 / 远端最新版本 / 上次升级进度 (只读)。"""
    with config.locked():
        state = load_state()
        if not _require_auth(state, request):
            return _err("未登录", 401)
    return update.status(force=bool(force))


@router.post("/api/update")
def update_start(request: Request, payload: UpdateIn | None = None):
    """一键更新: 后台拉起 upgrade.sh, 面板会随之重启。

    这里**只在本地取值**就回执, 刻意不带 `update.status()` —— 那会顺手做一次远端版本检查
    (国内直连 GitHub 要等 4 个镜像依次超时, 最坏 ~32s), 而面板大约在 34s 后重启:
    结果就是"点了按钮, 界面卡住半分钟, 然后弹一句无法开始升级", 其实升级早在跑了。
    真正的进度由前端 2.5s 一次的 `GET /api/update` 轮询补上。

    `payload.core=true` 时**同时**升级 Xray / Hysteria 2 内核 (见 update.start)。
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
def core_update_status(request: Request):
    if not _require_auth(load_state(), request):
        return _err("未登录", 401)
    return core_update.status()


class CoreUpdateIn(BaseModel):
    core: str
    version: str


@router.post("/api/update/cores")
def core_update_start(request: Request, payload: CoreUpdateIn):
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
def logs(service: str, request: Request, lines: int = 40):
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
def probe(request: Request, force: int = 0, deep: int = 0, node: str = ""):
    """节点体检: 对每个本地入站做一次真实握手, 并测量服务器到伪装目标的 RTT。

    `?deep=1` 换成深度体检: 起一个临时 Xray 客户端, 真的从每个节点穿一次外网。
    浅探测只能证明端口在监听 —— Reality 认证失败时服务端会回落到真实伪装站点,
    裸 TLS 握手照样成功 (这就是"面板全绿但节点不通"的来源), 因此排查问题应当
    用 deep=1。
    """
    with config.locked():
        state = load_state()
        if not _require_auth(state, request):
            return _err("未登录", 401)

    if node and node not in NODE_IDS and not services.chain_entry(state, node):
        return _err("节点不存在", 404)
    probe_keys = ("nodes", "ports", "domain", "uuid", "reality", "xhttp", "cert",
                  "trojan_password", "hysteria_password", "hysteria_ports", "advanced")
    def selected_revision(snapshot):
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
        except Exception as exc:  # A failed diagnostic must not become an opaque 500.
            result = {"node": node, "ok": False, "kind": "deep" if want_deep else "?",
                      "ms": None, "detail": f"探测异常: {exc}"}
        with config.locked():
            current = load_state()
            if not _require_auth(current, request):
                return _err("未登录", 401)
            if selected_revision(current) != tested_revision:
                return _err("检查期间配置已变化，结果已丢弃，请重新检查", 409)
        body = {"checked_at": int(time.time()), "chain_revision": chain.routing_fingerprint(state),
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
def probe_unlock(request: Request, force: int = 0):
    """AI / 流媒体解锁状态与出口 IP 纯净度检测。"""
    with config.locked():
        state = load_state()
        if not _require_auth(state, request):
            return _err("未登录", 401)
    return services.unlock_probe(force=bool(force))


@router.get("/api/reality/candidates")
def reality_candidates(request: Request):
    """探测候选 Reality 伪装目标池的连通性、延迟与证书体积 (<=8KB 为安全)。"""
    with config.locked():
        state = load_state()
        if not _require_auth(state, request):
            return _err("未登录", 401)
    return {"candidates": services.candidate_reality_targets()}


class RealityAutoDestIn(BaseModel):
    server_name: str | None = None
    dest: str | None = None


@router.post("/api/reality/auto-dest")
def reality_auto_dest(payload: RealityAutoDestIn, request: Request):
    """自动优选或切换 Reality 伪装目标, 并自动触发配置重载与自愈。"""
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

    from . import apply
    steps = apply.reapply(state)
    return {
        "ok": True,
        "server_name": server_name,
        "dest": dest,
        "steps": steps,
    }



# ---------------------------------------------------------------- 备份 / 恢复

def _canonical(state: dict) -> str:
    """规范化序列化 (排序键 + 紧凑分隔符) — 校验和必须与序列化方式无关。"""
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
    """POST /api/backup 的请求体 (可选)。加密标记也可以走 ?encrypt=1。"""

    encrypt: int = 0


def _backup_passphrase(request: Request) -> str:
    """加密备份的口令 (只从请求头来, 不进 URL / 日志)。"""
    return (request.headers.get("x-zp-passphrase") or "").strip()


def _backup_encrypt(plain: bytes, passphrase: str) -> bytes:
    """AES-256-GCM 封装: magic | salt(16) | nonce(12) | ciphertext+tag。

    密钥 = PBKDF2-SHA256(口令, salt, 600k 次)。AAD 用容器魔数, 防止把一份密文
    当成另一种容器解 (改 format 标识会直接 InvalidTag)。
    """
    salt = os.urandom(16)
    nonce = os.urandom(12)
    kdf = PBKDF2HMAC(
        algorithm=hashes.SHA256(), length=32, salt=salt, iterations=BACKUP_KDF_ITERATIONS
    )
    sealed = AESGCM(kdf.derive(passphrase.encode("utf-8"))).encrypt(
        nonce, plain, BACKUP_ENC_MAGIC
    )
    return BACKUP_ENC_MAGIC + salt + nonce + sealed


def _backup_decrypt(blob: bytes, passphrase: str) -> bytes:
    """解密 _backup_encrypt 产出的容器; 口令错/被改坏统一抛 ValueError。"""
    body = blob[len(BACKUP_ENC_MAGIC):]
    if len(body) < 16 + 12 + 16:
        raise ValueError("加密容器内容不完整")
    salt, nonce, sealed = body[:16], body[16:28], body[28:]
    kdf = PBKDF2HMAC(
        algorithm=hashes.SHA256(), length=32, salt=salt, iterations=BACKUP_KDF_ITERATIONS
    )
    try:
        return AESGCM(kdf.derive(passphrase.encode("utf-8"))).decrypt(
            nonce, sealed, BACKUP_ENC_MAGIC
        )
    except InvalidTag:
        raise ValueError("口令错误, 或文件已被改动/损坏") from None


@router.post("/api/backup")
def backup(request: Request, payload: BackupIn | None = None, encrypt: int = 0):
    """导出完整状态 (含 Reality 私钥 / 口令哈希 / 订阅令牌) — 需登录。

    敏感度: 备份等价于"这台服务器的 root 凭据", 拿到它就能还原全部私钥与管理员
    口令哈希。所以:
      * 只接受 POST (GET 是"有副作用的 GET", 缓存/预取/爬虫都可能把它带走);
      * `encrypt=1` + `X-ZP-Passphrase` 头 → 返回 AES-GCM 加密的 .enc (口令不落
        URL / 日志); 不加密时返回明文 .json, 由调用方自行保管。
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
def backup_get_rejected(request: Request):
    """旧入口 (GET) 明确拒绝: 导出必须走 POST。"""
    return _err(
        "导出备份请用 POST /api/backup (需要加密时加 encrypt=1 并在 X-ZP-Passphrase 头里给口令)",
        405,
    )


async def _raw_request_body(request: Request) -> bytes:
    """读原始请求体 (restore 用)。

    恢复的端点是**同步 def** (FastAPI 会放进线程池, 不占事件循环 —— P2-3);
    但同步函数里不能 await, 所以请求体由一个 async 依赖先读出来。
    """
    return await request.body()


def _restore_validate(state: dict) -> str:
    """恢复前把会直接进生成器的字段重新校验一遍 (P2-3)。

    备份是外部输入: "校验和过了"只能说明文件完整 (校验和算法是公开的, 不是签名)。
    这些字段会被原样拼进 nginx / Xray / Hysteria 配置, 所以恢复路径上必须和
    手工改设置走同一套门槛。
    """
    domain = str(state.get("domain") or "").strip().lower()
    if not domain or not (_DOMAIN_RE.match(domain) or _is_ip(domain)):
        return f"备份里的 domain 不合法: {domain[:60]!r}"

    ports = state.get("ports")
    if not isinstance(ports, dict):
        return "备份里的 ports 不合法 (应为对象)"
    for key in _PORT_KEYS:
        try:
            port = int(ports.get(key))
        except (TypeError, ValueError):
            return f"备份里的端口 {key} 不是整数"
        if not 1 <= port <= 65535:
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
def restore(request: Request, raw: bytes = Depends(_raw_request_body)):
    """从备份恢复状态, 然后重新生成全部配置并热重载。

    校验链: (可选解密) → 结构 → 完整性校验和 → 必填字段 → 状态版本 → 字段重校验。
    任一不过都保持现网不变。

    这段是**同步 def**: FastAPI 把它放进线程池, 恢复后的 _reapply (nginx -t /
    systemctl restart 级耗时) 不再卡住事件循环 (P2-3)。落盘也拆成"锁内先存 →
    锁外用副本 apply": 以前是 apply 完再把一份旧快照无条件写回去, 期间任何并发
    修改 (设备心跳 / 登录会话) 都会被覆盖。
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
                "这是加密备份: 请在 X-ZP-Passphrase 头里提供导出时用的口令", 400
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
            "不是签名 —— 需要防篡改/防泄露请用加密备份 (X-ZP-Passphrase)"
        )

    if int(payload.get("state_version", 0) or 0) > config.STATE_VERSION:
        return _err(
            f"备份来自更新的面板 (state v{payload.get('state_version')})，请先升级再恢复"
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
            f"恢复后重新应用配置失败 ({type(exc).__name__}: {exc}), 已回滚到恢复前状态", 500
        )
    # apply.reapply 内部用 add_step 把每一步的异常都吞成了"这一步 ok=False", 它自己
    # **不会抛** —— 所以上面那个 except 实际上抓不到"配置生成失败", 回滚从来没触发过。
    # 这里按步骤结果补上: 生成/校验类步骤失败 = 这份备份的配置在这台机器上起不来,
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
            f"恢复后的配置校验未通过 ({detail}), 已回滚到恢复前状态", 500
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


# ---------------------------------------------------------------- 面板设置 (账号 / 域名)

#: 换域名后把浏览器带到新地址用的一次性票据: 单次有效, 10 分钟过期。
HANDOFF_TTL = 600
#: 换域名的步骤总数 (进度条用): 证书 → 配置落地 (apply.STEP_NAMES) → 验证新域名


class AccountIn(BaseModel):
    """改面板账号 / 密码 (两个都可选: 只改用户名、只改密码、或一起改)。"""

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
    """某个域名下面板的对外地址 (端口规则与 share_links.panel_base_url 一致)。"""
    port = config.PANEL_PORT
    netloc = domain if port in (80, 443) else f"{domain}:{port}"
    return f"{scheme}://{netloc}/"


def _issue_handoff(state: dict, request: Request) -> str:
    """签一张一次性交接票据 —— 换域名后跳过去不该让用户重新登录一遍。"""
    token = "zph_" + crypto.new_token(24)
    now = int(time.time())
    live = {
        t: v for t, v in (state.get("handoffs") or {}).items() if int(v.get("expires") or 0) > now
    }
    live[token] = {"expires": now + HANDOFF_TTL, "ip": _client_ip(request)}
    state["handoffs"] = live
    return token


@router.post("/api/session/handoff")
def session_handoff(payload: HandoffIn, request: Request):
    """用交接票据换一个会话 (换域名跳转的落地那一步)。

    票据单次有效、10 分钟过期, 且只有已登录的管理员在换域名那一刻才会被签发;
    用完立刻作废, 所以它出现在地址栏里的时间只有一跳。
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
                "交接票据与当前来源 IP 不一致 (已作废), 请在新域名上用账号密码登录", 401
            )
        _clean_sessions(state)
        response = JSONResponse({"ok": True})
        _issue_session(state, request, response)
        config.audit(
            state, "handoff_login", f"ip={_client_ip(request)}", actor=state["admin"]["username"]
        )
        save_state(state)
    return response


@router.post("/api/account")
def update_account(payload: AccountIn, request: Request):
    """改面板管理员用户名 / 密码。

    刻意**不碰节点凭据** (VLESS UUID / Trojan / Hysteria 口令都是初始化那一刻定下
    并写进订阅的): 改这里只影响"谁能登进面板"。否则改个密码就把所有客户端踢下线,
    用户会以为是改密码改坏了。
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
    """把用户可能粘进来的整条地址收敛成主机名。

    "https://proxy.example.com:8899/panel" / "proxy.example.com/" / "PROXY.example.com."
    都是人能输进来的东西 —— 直接判无效只会让人以为面板在挑刺。端口一律丢掉:
    面板对外端口由配置决定, 不随域名走。
    """
    text = (raw or "").strip().lower()
    text = re.sub(r"^[a-z][a-z0-9+.-]*://", "", text)   # 去协议 (http:// / https://)
    text = text.split("/")[0].split("?")[0].split("#")[0]
    if ":" in text:                                       # 去端口 (IPv6 不支持换域名)
        text = text.split(":")[0]
    return text.rstrip(".")


def _domain_preflight(new_domain: str, current: str) -> tuple[bool, str]:
    """换域名前的预检: 新域名是不是已经指向本机。

    解析不到 / 指向别处就当场说清 —— 否则要白等一次最长 300 秒的 certbot, 而
    Let's Encrypt 一定失败; 失败之后要么回滚 (白折腾) 要么把证书降级成自签 (更糟)。
    只有"本机地址"这个判据本身拿不到时才放行, 让 certbot 去做最终裁决。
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


def _domain_pipeline(new_domain: str, progress=None) -> tuple[list[dict], str]:
    """换域名的完整闭环。返回 (步骤, 错误)；失败时分别报告部署与运行回退结果。"""
    steps: list[dict] = []
    total = 1 + len(apply.STEP_NAMES) + 1

    def record(name: str, ok: bool, detail: str) -> None:
        steps.append({"name": name, "ok": ok, "detail": detail, "ms": 0})
        if progress is not None:
            progress(len(steps), total, detail)

    # ---- 1) 证书: 放在配置锁**外面** (certbot 最长 300 秒, 不能把整个面板按住) ----
    ok, detail, cert_state = services.install_cert(new_domain)
    if services.is_prod() and cert_state.get("type") != "letsencrypt":
        record("申请 TLS 证书", False, detail)
        return steps, (
            f"新域名没能拿到受信任证书 ({detail}) —— 面板保持原样, 未做任何改动。"
            "多半是 DNS 还没指到本机, 或者 80 端口被防火墙/安全组挡着"
        )
    record("申请 TLS 证书", True, detail)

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
                record("验证新域名", True, why)
        elif not reason:
            record("验证新域名", True, "跳过 (非生产环境, 无 nginx / 公网入口)")
        if reason:
            rolled = _rollback_domain(old_domain, old_cert)
            steps.extend(rolled)
            result = (f"已回滚, 面板仍在 {old_domain}" if all(x["ok"] for x in rolled)
                      else "回滚未完成，请通过原入口或服务器终端检查诊断")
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
                      f"回滚未完成，请检查诊断: {apply.failures(reverted)[0]['name']}")
        except Exception as exc:
            ok, detail = False, f"回滚异常，请通过服务器终端恢复: {type(exc).__name__}: {exc}"
    return [{"name": "回滚到原域名", "ok": ok, "detail": detail, "ms": 0}]


def _run_domain_job(job_id: str, new_domain: str, identity: str = "") -> None:
    steps: list[dict] = []
    error = ""
    try:
        steps, error = _domain_pipeline(
            new_domain,
            progress=lambda index, total, name: _job_update(
                job_id, index=index, total=total, current=name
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
    """同步落地 (ZP_APPLY_ASYNC=0, 测试 / 本地排查用)。"""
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
def change_domain(payload: DomainIn, request: Request):
    """换域名 (门控版入口, 见 _change_domain_impl)。"""
    if not _DOMAIN_GATE.acquire(blocking=False):
        return _err("已有换域名任务在进行中, 请等它结束 (证书签发不能并发)", 409)
    try:
        return _change_domain_impl(payload, request)
    finally:
        _DOMAIN_GATE.release()


def _change_domain_impl(payload: DomainIn, request: Request):
    """换面板域名: 预检 DNS → 签发证书 → 重写配置 → 热重载 → 验证 → 自动跳转。

    两件 setup 那次域名流程不需要、这里必须做的事:
      * **先预检**: 新域名解析不到本机就当场拒绝, 别让用户白等一次 certbot;
      * **会回滚**: 只有"新域名上真的能打开面板"才算成功, 否则域名 / 证书 / 配置
        整份退回原样 —— 换域名失败不该让面板彻底进不去。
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
            return _err("已有其他会话的换域名任务在进行中，请等它结束", 409)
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
            return _err("预检期间域名已变化，请刷新后重试", 409)
        if payload.require_confirmation and not 30 <= payload.confirmation_timeout <= 300:
            return _err("确认时限应在 30–300 秒之间", 400)
        identity = change_guard.begin(state, state, "domain", ["domain", "cert"], payload.confirmation_timeout) if payload.require_confirmation else ""
        handoff = _issue_handoff(state, request)
        config.audit(
            state, "domain_change", f"{current} → {new_domain}", actor=_client_ip(request)
        )
        save_state(state)

    if not _apply_async_enabled():
        body = _domain_change_sync(new_domain, request, handoff)
        if identity:
            change_guard.finish(identity, body.get("steps", []), "" if body.get("ok") else body.get("detail", "部署失败"))
            body["pending_change"] = change_guard.view(load_state())
        return body

    job_id, job = _new_job(
        request, 1 + len(apply.STEP_NAMES) + 1, "申请 TLS 证书", kind="domain"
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
        }
    )
    return body


# ---------------------------------------------------------------- GeoIP 数据

#: 同一时间只允许一个下载任务 (几十 MB, 不做并发); 与后台自动更新线程共用
#: 同一把锁 (定义在 geodata, 避免两条路径同时改写 geo 目录与 state 快照)
_GEO_UPDATE_LOCK = geodata.UPDATE_LOCK


def _geo_steps(detail: str) -> list[dict]:
    """GeoIP 下载这一步本身, 塞进落地步骤列表里 (和改配置共用同一套展示)。"""
    return [{"name": "核对并更新 GeoIP 数据", "ok": True, "detail": detail, "ms": 0}]


def _run_geo_job(job_id: str, actor: str, force: bool = False) -> None:
    """后台线程: 下载 → 校验 → 重新落地配置, 全程把进度写进任务表。

    为什么不能同步等: 28 MB 从镜像拉下来, 国内线路可能几十秒到几分钟; 而且
    数据变了要重启 Xray —— 走本机链路访问面板的浏览器会把这条请求掐断, 用户
    看到的就是"点了半天没反应, 然后好像失败了"。改成立刻回执 + 轮询后, 进度
    是一直可见的, 请求也早就返回了 (和 v2.6.9 改配置那条闭环同一个理由)。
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
                job_id, index=index, total=total, current=name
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
                        job_id, index=dl_total + index + 1, total=total, current=name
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
        except Exception:  # noqa: BLE001 — 连原因都存不下来时, 也不能再炸一次
            pass
    finally:
        _GEO_UPDATE_LOCK.release()
    _finish_job(job_id, steps, error)


def _geodata_update_sync(state: dict, request: Request, force: bool = False) -> dict:
    """同步落地 (ZP_APPLY_ASYNC=0, 测试 / 本地排查用) —— 行为与以前一致。"""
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
def geodata_update(request: Request, force: int = 0):
    """核对上游 → 有变化才下载 GeoIP + GeoSite 数据, 然后重新生成配置并热重载。

    `?force=1` 跳过"内容一致就不下"的短路, 强制重新下载 (数据被怀疑损坏时的兜底)。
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
def geodata_check(request: Request):
    """核对本地 Geo 数据与上游当前版本 (只下两个几十字节的校验值)。

    「我这份数据到底是不是最新的」以前答不上来: dat 文件里没有版本号, 一天一版
    的更新在体积上也看不出来。这里拿仓库随数据集发布的 `<文件>.sha256sum` 和本地
    文件的 sha256 比一次, 外加 release 分支最新提交的日期 / sha 作为人类可读版本,
    结果落进 state, 面板卡片直接显示。

    刻意**不加下载锁**: 一次核对只读几个 KB, 没理由让用户在一个跑着的下载后面排队。
    数据文件是原子替换的, 读到的要么是旧的完整文件, 要么是新的完整文件。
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
def geodata_force_check(request: Request):
    """强制刷新 Geo 数据版本检查 (绕过 CDN 缓存 TTL)。

    国内 jsdelivr CDN 对 @release 分支缓存极长, 面板 `status()` 的 600s TTL
    可能拉到的还是旧版本号 —— 用户会看到"已是最新"但实际数据已过期。这个接口
    直接调用 `remote_version()` 绕过缓存, 返回最新版号和来源, 供面板"检查更新"
    按钮使用。

    同时也会更新 `update` 模块的缓存, 所以下一次 `status()` 调用不会再出网。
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
async def subscribe(token: str, request: Request, format: str = "base64", rules: str = "", client: str = ""):
    return await to_thread.run_sync(
        _subscribe, token, format, rules, client, limiter=request.app.state.client_subscriptions
    )


def _subscribe(token: str, format: str, rules: str, client: str):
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
    effective = apply.subscription_state(state)
    if client == "android":
        body, media_type = share_links.singbox_android_profile(effective, rules), "application/json; charset=utf-8"
    else:
        body, media_type = share_links.subscription_body(effective, format, rules)
    headers = {
        # 客户端按此周期自动刷新订阅 (小时), 节点启停/端口变更自动同步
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
    """矢量二维码: 关掉边缘抗锯齿, 放大缩小都是硬边方块 (位图缩小会糊成一片)。"""

    QR_PATH_STYLE = {**qrcode.image.svg.SvgPathImage.QR_PATH_STYLE, "shape-rendering": "crispEdges"}


def _qr_response(data: str, size: int = 8, img: str = "png") -> Response:
    """二维码图片。

    `img=png` (默认) 给"保存图片"用; `img=svg` 给屏幕显示用 —— 面板里的二维码是
    矢量缩放的, 位图被 CSS 缩到卡片宽度后会糊成一团, 手机上扫码容易失败。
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
def qr(node_id: str, request: Request, size: int = 8, img: str = "png"):
    if node_id not in NODE_IDS and not node_id.startswith("chain-"):
        return _err("未知节点", 404)
    state = load_state()
    if not _require_auth(state, request):
        return _err("未登录", 401)
    link = share_links.share_links(state).get(node_id, "")
    if not link:
        return _err("节点不可用", 409)
    return _qr_response(link, size, img)


@router.get("/api/subscription/qr")
def subscription_qr(request: Request, size: int = 8, format: str = "base64", img: str = "png", client: str = ""):
    """订阅二维码 (前端卡片上的「二维码」按钮; 之前误把 URL 当图片地址)。"""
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
def chain_exit_qr(request: Request, size: int = 6, img: str = "png"):
    """落地端配对码的二维码 (另一台机器的摄像头直接扫, 省掉手抄 300 字符)。"""
    state = load_state()
    if not _require_auth(state, request):
        return _err("未登录", 401)
    code = chain.exit_code(state)
    if not code:
        return _err("本机还没有作为落地端的凭据, 请先生成配对码", 409)
    return _qr_response(code, size, img)


# ---------------------------------------------------------------- 原生 WireGuard
#
# 与订阅是两条路径: 官方 WireGuard 客户端要的是标准 .conf / 二维码, 不是
# vless:// 链接。每台设备一条 peer (独立私钥 + PSK), 面板只保存公钥到展示层,
# 私钥只在下载配置 / 二维码 / 一次性链接时出现。


class WireGuardSettingsIn(BaseModel):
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


class WireGuardPeerIn(BaseModel):
    name: str = ""
    allowed_ips: str = ""
    expires_days: int = 0
    compat: bool = False


class WireGuardPeerPatch(BaseModel):
    name: str | None = None
    enabled: bool | None = None
    allowed_ips: str | None = None
    expires_days: int | None = None
    compat: bool | None = None


def _wg_text_response(text: str, filename: str, inline: bool = False) -> Response:
    disposition = "inline" if inline else "attachment"
    return Response(
        text,
        media_type="text/plain; charset=utf-8",
        headers={
            "cache-control": "no-store",
            "content-disposition": f'{disposition}; filename="{filename}"',
        },
    )


def _wg_reply(state: dict, request: Request, steps: list[dict]) -> dict:
    """只保存步骤；WireGuard 事务已提交，回执不再写回旧配置。"""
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



def _wg_sync_and_persist(
    state: dict,
    request: Request,
    before: dict,
    step_name: str,
    step_detail: str,
    action: str,
    audit_detail: str,
) -> tuple[dict, list[dict], bool]:
    """把 wireguard.sync() 移出 config 锁执行, 失败回滚 + 写审计 (P2-2)。

    锁内只做 state 的读改写与落盘 (期望状态); `sync()` 内部会 apt install /
    systemctl 启停 / 循环等 wg0 就绪 (最长 90-180 秒), 持着全局锁跑会让登录、
    订阅、心跳、仪表盘全部排队。这里先在锁内把期望状态存好, 释放锁后同步,
    再用一次短锁把结果 (内核补齐的 server keys / active_mode) 或回滚写回去。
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
        except Exception as exc:
            rollback_detail = f"{type(exc).__name__}: {exc}"
        if restored:
            before = rollback_state["wireguard"]
    steps = [
        {
            "name": step_name,
            "ok": bool(ok),
            "detail": f"{step_detail} · {sync_detail}" if step_detail else sync_detail,
            "ms": int((time.time() - started) * 1000),
        }
    ]
    if not ok:
        steps[0]["runtime_rolled_back"] = restored
        steps[0]["detail"] += (" · 运行配置已恢复" if restored else
                               f" · 运行配置恢复失败，请执行修复: {rollback_detail[:180]}")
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
def wireguard_status(request: Request):
    state = load_state()
    if not _require_auth(state, request):
        return _err("未登录", 401)
    return {"wireguard": wireguard.view(state)}


@router.post("/api/wireguard/settings")
@_wg_transaction
def wireguard_settings(payload: WireGuardSettingsIn, request: Request):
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
                    int((fresh.get("wireguard") or {}).get("port") or 0), "udp"
                ),
                "ms": 0,
            }
        )
    return _wg_reply(fresh, request, steps)


@router.post("/api/wireguard/peers")
@_wg_transaction
def wireguard_peer_add(payload: WireGuardPeerIn, request: Request):
    with config.locked():
        state = load_state()
        if not _require_auth(state, request):
            return _err("未登录", 401)
        before_wg = copy.deepcopy(state.get("wireguard") or {})
        wg = wireguard.bucket(state)
        if not wg.get("enabled"):
            return _err("请先启用 WireGuard", 409)
        if not 0 <= int(payload.expires_days or 0) <= 3650:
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
def wireguard_peer_update(peer_id: str, payload: WireGuardPeerPatch, request: Request):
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
            if not 0 <= days <= 3650:
                return _err("有效期需在 0-3650 天之间 (0 = 永久)")
            peer["expires_at"] = int(time.time()) + days * 86400 if days else 0
            peer["expired_at"] = 0
            changed.append(f"expires_days={days}")
        if payload.enabled is not None:
            if payload.enabled and not wg.get("enabled"):
                return _err("请先启用 WireGuard", 409)
            peer["enabled"] = bool(payload.enabled)
            if payload.enabled and wireguard.peer_expired(peer):
                # 重新启用一个已过期的客户端 = 明确表示要它继续用, 直接改成永久;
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
def wireguard_peer_delete(peer_id: str, request: Request):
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
def wireguard_peer_rotate(peer_id: str, request: Request):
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
def wireguard_peer_config(peer_id: str, request: Request, inline: int = 0, awg: int | None = None):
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
        text, f"{prefix}-{peer_id}.conf", inline=bool(inline)
    )


@router.get("/api/wireguard/peers/{peer_id}/qr")
@_wg_transaction
def wireguard_peer_qr(peer_id: str, request: Request, size: int = 8, img: str = "png", awg: int | None = None):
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
def wireguard_peer_one_time(peer_id: str, request: Request, awg: int | None = None):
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
            state, "wireguard_one_time", str(peer.get("name")), actor=_client_ip(request)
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
def wireguard_one_time_config(token: str, awg: int | None = None):
    """一次性配置下载。链接本身就是凭据：用一次即作废，默认 10 分钟过期。"""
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


# ---------------------------------------------------------------- 客户端设备
#
# 两条入口刻意分开:
#   /api/devices*  面板用 (登录会话) —— 生成配对码 / 看设备 / 总开关 / 移除
#   /c/*           设备用 (设备 secret) —— 取安装脚本 / 下内核 / 拉配置 / 报状态
#
# 设备侧不能依赖面板会话: 路由器上没有浏览器也没有 Cookie。它们的身份是配对时
# 换来的 device_id + secret (见 devices.py 顶部)。


class DevicePairIn(BaseModel):
    label: str = ""


class DevicePatchIn(BaseModel):
    name: str | None = None
    template: str | None = None
    desired: bool | None = None


class DeviceProxyIn(BaseModel):
    on: bool = True


class DeviceRegisterIn(BaseModel):
    """设备侧配对请求 (安装脚本构造)。"""

    code: str = ""
    request_id: str = ""
    kind: str = "router"
    hostname: str = ""
    model: str = ""
    arch: str = ""
    os: str = ""
    version: str = ""


class DeviceReportIn(BaseModel):
    """设备心跳 + 状态上报。`set_desired` 让路由器本机的 CLI 也能改总开关。"""

    device: str = ""
    k: str = ""
    actual: bool | None = None
    rev: str = ""
    #: 设备显式上报"这份配置我已应用(校验 + 重载)成功"的版本 (P2-9)
    applied_rev: str = ""
    staged_rev: str = ""
    #: 设备明确回报数据面健康时, 它当前生效的 `rev` 才视为已应用
    healthy: bool | None = None
    version: str = ""
    arch: str = ""
    os: str = ""
    model: str = ""
    # 路由器端管理界面的地址 (带界面令牌) —— 面板拿它给用户一个"点一下就能进"的入口
    ui: str = ""
    report: dict | None = None
    diagnostic: dict | None = None
    installation: dict | None = None
    set_desired: bool | None = None


#: 第一跳取脚本的重试次数。与脚本内部的 http_get 一致 (5 次) —— "一次丢包不该变成
#: 一个很贵的结论" 这条规矩对第一跳同样成立, 而它以前是唯一没被这条规矩覆盖的一跳。
INSTALL_CMD_RETRIES = 5

#: 第一跳命令的模板。
#:
#: **它必须是一行, 而且必须短** —— 这块面板是给人看、给人复制的: 上一版把它写成
#: 570 字符的"重试 + 证书兜底 + 正文校验"全家桶, 结果用户在界面上看到一堵 shell 墙
#: (那张截图就是反馈)。所以这里只留两件真正常用的事, 其余交给别处:
#:
#:   * **重试 __ZP_RETRIES__ 次**: 这条链路实测约四成 SYN 会被丢 (README 8.63), 只试一次
#:     等于四分之一的安装会失败; `&& exec sh` 只在**取到了**才执行, 所以不会把空正文 /
#:     面板的 4xx 正文喂给 shell (那正是旧写法 `| sh` 的毛病)。
#:   * **不打 `-q`**: 少了它, 下载工具自己会把失败原话说出来 ("Connection error /
#:     SSL error / Download failed") —— 旧写法把**所有**失败都吞成一片空白, 那才是
#:     真机反馈里"执行后没有任何反馈"的根子。
#:   * **取不到就以非 0 结束**: `wget … | sh` 的退出码是 sh 的, 空输入时是 0 ——
#:     连自动化都看不出这次没成。
#:   * **证书校验按面板的实际状态来** (__ZP_TLS__): 面板还在自签阶段 (用 IP 打开 /
#:     Let's Encrypt 没签下来) 时, 校验证书的请求必然失败, 那就直接带
#:     `--no-check-certificate`; 有真证书时不带。这段判断在服务端做 (面板知道自己的
#:     证书状态), 命令里就不必再写一遍 —— 界面上的长度就是这么省下来的。
_INSTALL_CMD = (
    "(echo 'ZeroProxy 连接面板…';f=$(mktemp)||exit 1;for i in __ZP_SEQ__;do "
    "wget -T 20 __ZP_TLS__-O \"$f\" __ZP_URL__&&exec sh \"$f\";"
    "sleep 2;done;exit 1)"
)


def _panel_tls_skip_verify(state: dict, base: str) -> bool:
    """这一行要不要带 `--no-check-certificate`。

    只有"**域名**面板 + **Let's Encrypt** 证书"才放心让路由器校验证书:
      * 面板还在自签阶段 (引导期, 证书没签下来) —— 校验必然失败;
      * 用 IP 打开的面板 —— nginx 那个 8899 的 default_server 是自签证书, 校验也必然失败。
    这两种都是**面板自己知道**的事实, 让面板判断, 用户就不用去理解"什么时候该加 -k"。
    """
    host = base.split("://", 1)[-1].split("/", 1)[0].split(":", 1)[0].strip().lower()
    domain = (state.get("domain") or "").strip().lower()
    if not host or not domain or host != domain:
        return True
    return state.get("cert", {}).get("type") != "letsencrypt"


def _install_command(base: str, code: str, insecure: bool = False) -> str:
    """面板生成的那一行安装命令 (路由器终端里粘贴的就是它)。

    `code` 为空 = 固定地址的更新命令 (`/c/install.sh`, 不带配对码)。

    **为什么不是 `wget -qO- <url> | sh`** —— 真机反馈: 在 OpenWrt 25.12 的路由器上执行
    面板生成的链接, "没有任何反馈, 执行失败": `-q` 把**所有**失败都吞掉, 而它只试一次;
    `| sh` 又把退出码变成 sh 的 (空输入时是 0)。见 `_INSTALL_CMD` 的注释。

    长度也是要求: 这一行会原样出现在面板的代码框里 (用户要读、要复制), 500 多字符的
    "全家桶"在界面上就是一堵墙 —— 那不是这个位置该背的信息量。
    """
    url = f"{base}/c/{code}" if code else f"{base}/c/install.sh"
    # 与 render_script 同一条规矩: 命令会被粘进 shell, 出现这些字符就直接拒绝渲染。
    if any(ch in url for ch in '"`$\n\\'):
        raise ValueError("安装命令里不能出现引号 / 反引号 / 美元 / 换行")
    return (
        _INSTALL_CMD
        .replace("__ZP_URL__", f'"{url}"')
        .replace("__ZP_SEQ__", " ".join(str(n) for n in range(1, INSTALL_CMD_RETRIES + 1)))
        .replace("__ZP_TLS__", "--no-check-certificate " if insecure else "")
    )


def _client_script(body: str) -> Response:
    """把一份正文当成"给 shell 看的脚本"下发 (安装脚本与说明都是这个形态)。

    带 `X-ZP-Install-Sha256`: 路由器端 (1.4.45+) 落盘前比对, 不符就拒绝执行 ——
    第一跳是整条安装链上唯一没有摘要锚点的一环 (缺失时旧客户端只警告并继续)。
    """
    data = body.encode("utf-8")
    helper = getattr(router_client, "sha256_hex", None)
    digest = helper(data) if callable(helper) else hashlib.sha256(data).hexdigest()
    return Response(
        body,
        media_type="text/x-shellscript; charset=utf-8",
        headers={"cache-control": "no-store", "x-zp-install-sha256": digest},
    )


def _client_error_script(reason: str, hint: str) -> str:
    """取不到安装脚本时下发的**可执行**说明 (而不是一段纯文本)。

    为什么不是 404 + 一句话: 第一跳的下载工具不保证会把 4xx 的正文写出来 (uclient-fetch
    就常常只回一句"失败"), 于是用户看到的**又是**"什么都没有发生" —— 这正是真机反馈的
    那个形状。所以这里当"面板给的仍然是脚本": 它把原因打在终端上, 再以非 0 退出。
    老的 `wget -qO- <url> | sh` 也照样看得见这句话。

    文案会被单引号包住塞进 printf, 所以里面不许出现单引号 / 反引号 / 美元符。
    """
    for text in (reason, hint):
        if any(ch in text for ch in "'`$\n\\"):
            raise ValueError("说明文案里不能出现引号 / 反引号 / 美元 / 换行")
    return (
        "#!/bin/sh\n"
        "# ZeroProxy: 面板没有给出安装脚本, 这里是一份能读懂的说明 (由面板下发)\n"
        f"printf '%s\\n' 'ZeroProxy: {reason}' >&2\n"
        f"printf '%s\\n' '  {hint}' >&2\n"
        "exit 2\n"
    )


@router.post("/api/devices/pair")
def device_pair(payload: DevicePairIn, request: Request):
    """生成一次性配对码 + 可直接粘贴的安装命令。"""
    with config.locked():
        state = load_state()
        if not _require_auth(state, request):
            return _err("未登录", 401)
        if not state["configured"]:
            return _err("面板尚未初始化", 409)
        entry = devices.create_pair_code(state, payload.label)
        base = share_links.panel_base_url(request, state)
        config.audit(state, "device_pair", f"配对码 {entry['code'][:8]}… (30 分钟内有效)")
        save_state(state)
        return {
            "code": entry["code"],
            "expires_at": entry["expires_at"],
            "url": f"{base}/c/{entry['code']}",
            "command": _install_command(
                base, entry["code"], _panel_tls_skip_verify(state, base)
            ),
            "ttl": devices.PAIR_TTL,
        }


@router.get("/api/devices")
def device_list(request: Request):
    state = load_state()
    if not _require_auth(state, request):
        return _err("未登录", 401)
    base = share_links.panel_base_url(request, state)
    return {
        "devices": devices.view(state),
        "client": {
            **router_client.summary(),
            "update_command": _install_command(base, "", _panel_tls_skip_verify(state, base)),
        },
    }


@router.get("/api/devices/cores")
def device_core_states(request: Request):
    """内核缓存状态 (面板 UI 用: 发安装命令之前先看它准备好没有)。"""
    state = load_state()
    if not _require_auth(state, request):
        return _err("未登录", 401)
    return {"cores": router_client.core_states(), "version": router_client.CORE_VERSION}


@router.post("/api/devices/cores/{arch}/prepare")
def device_core_prepare(arch: str, request: Request):
    """让面板现在就去把某一档内核取回来。

    这是给"我马上要装一台 arm64 路由器"的人准备的一步: 面板先把 20 MB 从上游取好,
    安装命令跑起来的时候就是纯局域网传输, 不会在"下载代理内核"那一行上等。
    """
    with config.locked():
        state = load_state()
        if not _require_auth(state, request):
            return _err("未登录", 401)
        if not state["configured"]:
            return _err("面板尚未初始化", 409)
        if arch not in router_client.ARCHES:
            return _err("不支持的架构", 404)
        before = router_client.core_state(arch)["state"]
        st = router_client.ensure_core_async(arch)
        if before != "downloading" and st.get("state") == "downloading":
            config.audit(state, "client_core", f"开始缓存内核 {arch}")
        save_state(state)
        return {"core": st, "cores": router_client.core_states()}


@router.post("/api/devices/{device_id}/proxy")
def device_proxy(device_id: str, payload: DeviceProxyIn, request: Request):
    """全屋代理总开关。

    只改"期望状态"并立刻落盘: 设备下一轮心跳（稳定时最长 30 秒，另加网络请求耗时）会拿到它并执行。
    面板显示的开关颜色取自设备回报的 actual, 所以这里不假装已经生效 ——
    前端会把 desired != actual 的那段时间显示成"同步中"。
    """
    with config.locked():
        state = load_state()
        if not _require_auth(state, request):
            return _err("未登录", 401)
        device = devices.find(state, device_id)
        if device is None:
            return _err("设备不存在 (可能已被移除)", 404)
        device["desired"] = bool(payload.on)
        config.audit(
            state, "device_toggle", f"{device['name']} → {'开启' if payload.on else '关闭'}"
        )
        save_state(state)
        return {"device": devices.device_view(device)}


@router.post("/api/devices/{device_id}")
def device_update(device_id: str, payload: DevicePatchIn, request: Request):
    """改名 / 覆盖分流模板 / 直接设定期望开关。"""
    with config.locked():
        state = load_state()
        if not _require_auth(state, request):
            return _err("未登录", 401)
        device = devices.find(state, device_id)
        if device is None:
            return _err("设备不存在 (可能已被移除)", 404)
        notes: list[str] = []
        if payload.name is not None:
            name = payload.name.strip()[:40]
            if not name:
                return _err("设备名不能为空", 400)
            device["name"] = name
            notes.append(f"改名 {name}")
        if payload.template is not None:
            tpl = payload.template.strip().lower()
            if tpl and tpl not in share_links.TEMPLATES:
                return _err("未知分流模板", 400)
            device["template"] = tpl
            notes.append(f"分流 {tpl or '跟随面板'}")
        if payload.desired is not None:
            device["desired"] = bool(payload.desired)
            notes.append("开启" if payload.desired else "关闭")
        if notes:
            action = "device_template" if payload.template is not None else "device_rename"
            config.audit(state, action, f"{device['name']}: {' / '.join(notes)}")
        save_state(state)
        return {"device": devices.device_view(device)}


@router.post("/api/devices/{device_id}/credentials")
def device_enable_credentials(device_id: str, request: Request):
    with config.locked():
        state = load_state()
        if not _require_auth(state, request):
            return _err("未登录", 401)
        device = devices.find(state, device_id)
        if device is None:
            return _err("设备不存在", 404)
        if device.get("dataplane") and (state.get("runtime") or {}).get("credentials_revision") == device_credentials.revision(state):
            return _dashboard_body(state, request)
        device_credentials.enable(device)
        config.audit(state, "device_credentials", f"{device_id}: 启用独立数据面凭据", actor=_client_ip(request))
        return _landing_body(state, request)


@router.delete("/api/devices/{device_id}")
def device_delete(device_id: str, request: Request):
    """移除设备 = 立刻吊销它手里的 secret (那台机器无法再同步配置与心跳)。"""
    with config.locked():
        state = load_state()
        if not _require_auth(state, request):
            return _err("未登录", 401)
        device = devices.find(state, device_id)
        if device is None:
            return _err("设备不存在", 404)
        independent = bool(device.get("dataplane"))
        name = device.get("name", "")
        devices.remove(state, device_id)
        config.audit(state, "device_remove", f"{name} ({device_id})")
        save_state(state)
        body = _landing_body(state, request) if independent else {}
        body.update({
            "removed": device_id,
            "devices": devices.view(state),
            "notice": ("独立数据面授权已移除，请核对配置应用结果；已有连接可能在内核重载时断开。曾持有共享凭据的设备仍需轮换共享凭据。" if independent else
                       "设备管理凭据已吊销；缓存的共享代理配置仍可能可用，需要重置节点密码/UUID（轮换共享凭据）以撤销访问。"),
        })
        return body


# ---------------------------------------------------------------- 设备侧接口
# 下面四个接口走设备凭据, 不校验面板会话 —— 但要求面板已初始化。


@router.get("/c/install.sh")
def client_install_script_pinned(request: Request):
    """更新用的安装脚本: **不带配对码**。

    已经装过的机器重跑它即可升级客户端 (界面、agent、配置生成逻辑), 不会重新配对、
    不会在面板上多出一台设备 —— 配对码是一次性的, 拿它去更新等于每次都要清一遍设备,
    那是把用户拖进循环。这个地址是固定的, 可以写进笔记里长期用。
    """
    state = load_state()
    if not state["configured"]:
        return _client_script(
            _client_error_script(
                "这台面板还没有完成初始化 (还没有管理员账号)。",
                "先在服务器上跑完 install.sh, 用终端给出的链接打开面板完成初始化, 再重新生成安装命令。",
            )
        )
    try:
        body = router_client.render_script(share_links.panel_base_url(request, state), "")
    except (OSError, ValueError) as exc:
        return _err(f"安装脚本不可用: {exc}", 500)
    return _client_script(body)


@router.get("/c/perf/config")
def client_perf_config(request: Request, id: str = "", k: str = "", lan: str = "",
                       tpl: str = "", geo: int = 1):
    """设备专属的 **dae 配置** (性能模式的数据面)。

    为什么由面板渲染: dae 的配置语言与 mihomo 的 YAML 没有对应关系 (见 dae_config), 而
    节点集合、分流模板、面板直连这些事实都在面板手里 —— 设备只负责把它落盘。

    `lan` 是设备报上来的局域网接口: dae 不会自己猜局域网口 (只有 wan 能 auto), 猜错就等于
    没接管。`geo=0` 是设备侧"我还没拿到分流数据": 那时不给任何引用 geoip/geosite 的规则
    (dae 读不到数据文件不是"跳过规则", 而是起不来)。
    """
    with config.locked():
        state = load_state()
        if not state["configured"]:
            return _err("面板尚未初始化", 409)
        device = devices.find(state, id)
        if not devices.check_secret(device, _device_secret(request, k)):
            return _err("设备凭据无效", 403)
        if device.get("dataplane") and (state.get("runtime") or {}).get("credentials_revision") != device_credentials.revision(state):
            return _err("独立代理授权尚未确认应用，请等待服务器任务完成后重试", 503)
        # 接口名只允许 [A-Za-z0-9._-]: 它会原样进配置文件, 不接受任何别的字符。
        ifaces = ",".join(
            part for part in (chunk.strip() for chunk in (lan or "").split(","))
            if part and all(ch.isalnum() or ch in "._-" for ch in part)
        )[:120]
        # `?tpl=` 会原样进配置头部那行注释; 以前直接拼用户输入, 换行就能注入配置行
        # (P3-16)。这里走 share_links 的白名单 (template_of), 未知值回退面板默认。
        template = share_links.template_of(state, (device.get("template") or tpl or "").strip().lower())
        try:
            body, skipped = dae_config.render(
                device_credentials.subscription_state(apply.subscription_state(state), device),
                share_links.panel_base_url(request, state),
                lan_interface=ifaces or "br-lan",
                template=template,
                geo=bool(geo),
            )
        except ValueError as exc:
            # 没有 dae 能用的节点: 给设备一句人话并让它**留在 mihomo 上**,
            # 而不是下发一份一跑就 "no dialer in this group" 的配置。
            return _err(str(exc), 409)
        if devices.touch(
            state,
            device,
            {"ip": _client_ip(request), "downloaded_rev": devices.config_rev(state)},
            heartbeat=False,
        ):
            save_state(state)
    if skipped:
        # 如实写进配置头部 (dae 忽略注释, 但人看得见) —— 少一个节点这件事不该只活在代码里
        body = "\n".join(f"# 跳过: {name}" for name in skipped) + "\n" + body
    return Response(
        body,
        media_type="text/plain; charset=utf-8",
        headers={"cache-control": "no-store"},
    )


@router.get("/c/perf/geo/{name}")
def client_perf_geo(name: str, request: Request):
    """性能模式 (dae) 要的分流数据: v2ray 格式的 geoip.dat / geosite.dat。

    面板本来就为 Xray 下好了这两份 (同一份格式), 这里直接复用 —— 路由器不必再去 GitHub,
    与内核 / 分流数据库同一条分发思路。名字走白名单 (只有这两个), 内容不含任何凭据。
    """
    state = load_state()
    if not state["configured"]:
        return _err("面板尚未初始化", 409)
    if name not in geodata.MIN_BYTES:
        return _err("没有这个数据文件", 404)
    if not geodata.present():
        return _err(
            f"面板还没有准备好分流数据 ({name})。面板后台会自己更新, 也可以到面板上点一次"
            "「更新分流数据」后重试 —— 在此之前这台设备会拿到一份不含 geo 规则的降级配置。",
            503,
        )
    path = geodata.file_path(name)
    return FileResponse(
        path,
        media_type="application/octet-stream",
        headers={"cache-control": "no-store", **_file_sha_header(path)},
        filename=name,
    )


@router.get("/c/perf/{arch}")
def client_perf_binary(arch: str, request: Request):
    """性能模式内核 (dae, .gz)。匿名可达 —— 与 /c/bin 同性质: 一个代理内核, 不含任何凭据。

    与内核那条完全同一个协议: 没缓存就**立刻**回 503 + Retry-After + 一句人话, 同时后台
    开取 —— 客户端据此打印真实进度, 而不是挂在这里等 (8.41 的规矩)。

    **注册顺序**: 这条只有一个通配段, 必须排在 `/c/perf/config` 与 `/c/perf/geo/{name}`
    后面 —— 否则 "config" 会被当成架构名 (真跑一次就报"不支持的架构")。
    """
    state = load_state()
    if not state["configured"]:
        return _err("面板尚未初始化", 409)
    if arch not in router_client.PERF_ASSET:
        return _err("不支持的架构", 404)
    if router_client.perf_ready(arch):
        path = router_client.perf_cached_file(arch)
        return FileResponse(
            path,
            media_type="application/gzip",
            headers={"cache-control": "no-store", **_file_sha_header(path)},
            filename=os.path.basename(path),
        )
    router_client.ensure_perf_async(arch)
    return Response(
        router_client.perf_pending_text(arch) + "\n",
        status_code=503,
        media_type="text/plain; charset=utf-8",
        headers={"retry-after": "5", "cache-control": "no-store"},
    )


@router.get("/c/btf")
def client_btf_package(request: Request, kver: str = "", arch: str = "", fmt: str = "apk"):
    """内核 BTF 包 (CO-RE 类型信息)。匿名可达 —— 与 /c/bin 同性质, 不含任何凭据。

    为什么由面板发: 不带 CONFIG_DEBUG_INFO_BTF 编译的固件没有 /sys/kernel/btf/vmlinux,
    于是 CO-RE eBPF (dae / daed 那一类, 也是"性能档"的候选) 加载不起来; 补它的办法是
    装一个**匹配内核**的 detached BTF 包, 而那个包在 GitHub 上 —— 装机时这台路由器还
    没有任何代理可用。与内核二进制 / 分流数据库同一条思路: 面板去取、缓存好, 路由器
    只访问面板一个地址。

    参数: `kver` = uname -r (只要 major.minor 对得上), `arch` = DISTRIB_ARCH
    (`aarch64_cortex-a53` 这类目标名), `fmt` = `apk|ipk` (按本机包管理器来)。

    **注册顺序有讲究**: 它只有一个路径段, 必须排在 `/c/{code}` 前面 —— 否则会被那条
    "配对码" 路由吃掉 (表现是 404 "配对码无效或已过期", 与 /c/install.sh 同一个坑)。

    **有硬上限**: 取不到就回一句人话 —— 404 = 这一档上游本来就没有 (永久), 502 = 这次
    没取到 (可以再试)。不让路由器挂在这里等, 是 8.41 那次真机事故定下来的规矩。
    """
    state = load_state()
    if not state["configured"]:
        return _err("面板尚未初始化", 409)
    # **绝不在请求线程里同步取**: 这一跳最长 ~110 秒 (下载 90 秒 + 摘要清单查询),
    # 而这是**匿名可达**的端点 —— 40 个并发就能把 40 线程的同步端点池占满, 面板的
    # /c/report、/sub、/api/* 全部排队排死。改成与 /c/bin、/c/geo、/c/perf 同一个协议:
    # 立刻回一句人话 + 后台去取。
    permanent, detail, path = router_client.btf_prepare(kver, arch, fmt)
    if path:
        return FileResponse(
            path,
            media_type="application/octet-stream",
            headers={"cache-control": "no-store", **_file_sha_header(path)},
            filename=os.path.basename(path),
        )
    headers = {"cache-control": "no-store"}
    if not permanent:
        headers["retry-after"] = "5"
    return Response(
        detail + "\n",
        status_code=404 if permanent else 503,
        media_type="text/plain; charset=utf-8",
        headers=headers,
    )


@router.get("/c/{code}")
def client_install_script(code: str, request: Request):
    """安装脚本本体 (`wget -qO- <面板>/c/<配对码> | sh` 拉的就是它)。"""
    state = load_state()
    if not state["configured"]:
        return _client_script(
            _client_error_script(
                "这台面板还没有完成初始化 (还没有管理员账号)。",
                "先按 install.sh 结尾打印的链接打开面板完成初始化, 再重新生成安装命令。",
            )
        )
    if not (devices.pair_code_live(state, code) or devices.recoverable_pair(state, code)):
        # 注意这里回的是 **200 + 一份脚本**, 不是 404 + 一句话: 路由器那一跳的下载工具
        # 不保证会把 4xx 的正文写出来, 而"取不到脚本"的失败必须是能读懂的 (见
        # _client_error_script)。正文里的原因照样是"配对码无效或已过期"。
        return _client_script(
            _client_error_script(
                "这个配对码无效, 或者已经过期 / 用过了 (配对码 30 分钟内有效, 用过即废)。",
                "回面板「客户端」页点一次「生成安装命令」, 复制新的那一条再跑 (旧的那条不会复活)。",
            )
        )
    try:
        body = router_client.render_script(share_links.panel_base_url(request, state), code)
    except (OSError, ValueError) as exc:
        return _err(f"安装脚本不可用: {exc}", 500)
    return _client_script(body)


@router.get("/c/bin/{arch}")
def client_core_binary(arch: str, request: Request):
    """内核二进制。面板侧缓存 —— 路由器只访问面板, 不用自己翻墙去 GitHub。

    没缓存时**不能把请求挂在这里等** (以前就是这样: 面板同步去上游拉, 最长几分钟,
    路由器端看到的是"下载代理内核"这一行不动 —— 装机的用户分不清是慢还是死)。
    现在立刻回一句能读懂的话 + 503, 同时后台开始取; 路由器端按 Retry-After 重试,
    并可以把真实进度打出来 (见 /c/core/status)。
    """
    state = load_state()
    if not state["configured"]:
        return _err("面板尚未初始化", 409)
    if arch not in router_client.ARCHES:
        return _err("不支持的架构", 404)
    if router_client.core_ready(arch):
        path = router_client.core_file(arch)
        return FileResponse(
            path,
            media_type="application/gzip",
            headers={"cache-control": "no-store", **_file_sha_header(path)},
            filename=os.path.basename(path),
        )
    router_client.ensure_core_async(arch)
    return Response(
        router_client.core_pending_text(arch) + "\n",
        status_code=503,
        media_type="text/plain; charset=utf-8",
        headers={"retry-after": "5", "cache-control": "no-store"},
    )


@router.get("/c/agent/bin/{arch}")
def client_agent_binary(arch: str, request: Request):
    """本地控制面二进制 (zpcore, .gz)。匿名可达 —— 与内核同一条路。

    装机时路由器还没有任何凭据可用, 而这份东西里不含任何机密 (一个 HTTP 服务 + 一层
    令牌校验), 泄露它拿不到任何东西 —— 与 /c/bin 的内核完全是同一类东西。

    它是**可选件**: 面板没准备某一档时回 404 + 一句人话, 路由器据此走原来的界面路径
    (固件 Web 服务 / busybox httpd), 装机不会因此失败。产物由 scripts/build-agent.sh
    生成到仓库的 client/agent/dist/ (不是 data/ 缓存 —— 它没有上游可下载)。
    """
    arch = (arch or "").strip().lower()
    if arch not in router_client.ARCHES:
        return _err(f"不支持的架构: {arch}", 404)
    if not router_client.agent_ready(arch):
        return _err(
            f"这台面板没有准备 {arch} 这一档本地控制面 (zpcore, 可选件)。"
            "在面板上跑一次 scripts/build-agent.sh 并把 client/agent/dist/ 一起部署即可; "
            "没有它不影响代理 —— 路由器会用原来的界面路径。",
            404,
        )
    path = router_client.agent_file(arch)
    return FileResponse(
        path,
        media_type="application/gzip",
        headers={"cache-control": "no-store", **_file_sha_header(path)},
        filename=os.path.basename(path),
    )


#: `zeroproxy bench` 的靶子数据。**必须是随机字节**: 面板前面可能有 nginx、链路上还有
#: 运营商, 对可压缩的内容它们都可能压一把 —— 那样量出来的不是链路速度。生成一次复用。
_BENCH_MB = os.urandom(1 << 20)

#: 单次最多给多少 MB。这是个匿名端点, 而面板自己也在那条链路上 —— 不能变成放大器。
BENCH_MAX_MB = int(os.environ.get("ZP_BENCH_MAX_MB", "8"))


@router.get("/c/bench/{mb}")
def client_bench(mb: int, request: Request, id: str = "", k: str = ""):
    """给路由器 `zeroproxy bench` 用的定长数据 (测"直连"与"经代理"两条路的吞吐)。

    为什么靶子是面板自己: 它是这台路由器**一定能访问到**的那个地址 (装机时唯一可达的),
    而且两条路跑的是同一段路 —— 一比就知道代理本身吃掉了多少。

    必须带调用设备的凭据。早期版本把它做成匿名端点, 但单次最多 8 MB 的下载量足以被
    公网滥用; 设备配对后本来就有独立 secret, 不需要再开一个匿名放大器。
    """
    with config.locked():
        state = load_state()
        if not state["configured"]:
            return _err("面板尚未初始化", 409)
        device = devices.find(state, id)
        if not devices.check_secret(device, _device_secret(request, k)):
            return _err("设备凭据无效", 403)
    # 注意不是 `mb or 4`: 那个写法会把 0 当成"没给"(Python 里 0 是假值), 于是
    # /c/bench/0 返回 4 MB —— 一个看起来"很小"的请求反而拿到最多的数据。钳到 [1, 上限]。
    size = min(max(int(mb), 1), BENCH_MAX_MB)
    return Response(
        _BENCH_MB * size,
        media_type="application/octet-stream",
        headers={"cache-control": "no-store"},
    )


@router.get("/c/core/status")
def client_core_status(request: Request):
    """内核缓存状态 (`?arch=arm64` 只看一档)。

    路由器端在等内核时轮询它, 于是那句 "正在下载" 后面能跟上真实进度; 内容不含
    任何凭据, 所以和 /c/bin 一样匿名可达。
    """
    state = load_state()
    if not state["configured"]:
        return _err("面板尚未初始化", 409)
    want = (request.query_params.get("arch") or "").strip()
    payload = {
        "core_version": router_client.CORE_VERSION,
        "agent_version": router_client.AGENT_VERSION,
        "asset": router_client.asset_name(want) if want in router_client.ARCHES else "",
        "cores": router_client.core_states(),
        # 路由器端只在"面板直传太慢"时才会用这些 (见 router-install.sh):
        #   direct       —— 上游官方地址 (日志/排查用)
        #   mirror_urls  —— 面板同款镜像的**完整地址**, 逗号分隔 (客户端不拼模板)
        #   prefer       —— 面板建议先走哪条: panel / mirror (ZP_ROUTER_SOURCE 可改)
        "prefer": router_client.ROUTER_SOURCE,
        # 分流数据库: 与内核同一个病 (面板这条路慢 → "卡在准备分流数据库不动"), 同一副药 ——
        # 把每一份的**体积下限**与**全部可用地址**一起给过去。格式刻意做成浅层可解析的
        # (客户端没有 jq, 只有 sed):
        #   geo_sizes    "geoip.metadb=204800;geosite.dat=2097152"
        #   geo_mirrors  "geoip.metadb <url> <url>|geosite.dat <url> <url>"
        # URL 里既没有空格也没有 `|`, 所以这两个分隔符不会歧义。
        "geo_sizes": ";".join(
            f"{name}={router_client.geo_min_bytes(name)}" for name in router_client.GEO_FILES
        ),
        "geo_mirrors": "|".join(
            name + " " + " ".join(router_client.geo_mirror_urls(name))
            for name in router_client.GEO_FILES
        ),
    }
    # 指定了架构时再把这一档的字段摊平在顶层: 路由器端只做浅层解析 (没有 jq),
    # 嵌套在数组里的 bytes/state 它取不到。
    if want in router_client.ARCHES:
        st = router_client.core_state(want)
        payload.update({
            "state": st["state"],
            "bytes": st["bytes"],
            "detail": st["detail"],
            "ready": st["state"] == "ready",
            "direct": router_client.release_url(want),
            "mirror_urls": ",".join(router_client.mirror_urls(want)),
        })
        if st["state"] == "ready":
            path = router_client.core_file(want)
            payload["size"] = st["bytes"]
            payload["sha256"] = router_client.core_sha256(path)
    return payload


@router.get("/c/geo/{name}")
def client_geo_file(name: str, request: Request):
    """路由器端的分流数据库 (mihomo 的 GeoIP / GeoSite)。

    为什么由面板发: mihomo 缺这两份文件时不是"跳过 geo 规则"而是**整份配置加载失败**,
    而它默认会当场去 GitHub 拉 —— 真机 (GL-MT3000) 上那一步是
    `can't download MMDB: context deadline exceeded`, 装机直接卡死在这里。
    所以和内核二进制同一条思路: 面板下好、缓存好, 路由器只访问面板。

    名字走白名单 (只有 geoip.metadb / geosite.dat), 内容不含任何凭据。

    **不在这里等上游**: 以前是同步去取 (最长 200 秒), 而路由器正挂着等这个响应 ——
    真机上就是"点更新, 卡在「准备分流数据库」不动"。现在手上有数据就立刻给 (哪怕已经
    过期: 分流数据不是越新越好, 陈旧的那份交给后台刷新), 一份都没有才回 503 + 一句人话
    (与 /c/bin 完全同一个协议), 路由器据此先用自己那份, 不会卡住。
    """
    state = load_state()
    if not state["configured"]:
        return _err("面板尚未初始化", 409)
    if name not in router_client.GEO_FILES:
        return _err("没有这个数据文件", 404)
    if router_client.geo_ready(name):
        if router_client.geo_stale(name):
            router_client.ensure_geo_async(name)   # 后台换新的, 这一次先把手上这份给出去
        path = router_client.geo_file(name)
        return FileResponse(
            path,
            media_type="application/octet-stream",
            headers={"cache-control": "no-store", **_file_sha_header(path)},
            filename=name,
        )
    router_client.ensure_geo_async(name)
    return Response(
        router_client.geo_pending_text(name) + "\n",
        status_code=503,
        media_type="text/plain; charset=utf-8",
        headers={"retry-after": "10", "cache-control": "no-store"},
    )


@router.get("/c/ui/{name}")
def client_ui_file(name: str, request: Request):
    """路由器管理界面的文件 (index.html / app.js / cgi / 菜单 JSON)。

    名字走白名单, 不接受路径 —— 这个端点是匿名可达的 (安装时来取), 不能变成面板上的
    任意文件读取。内容本身不含任何密钥, 是公开的界面代码。
    """
    state = load_state()
    if not state["configured"]:
        return _err("面板尚未初始化", 409)
    got = router_client.ui_file(name)
    if got is None:
        return _err("没有这个界面文件", 404)
    body, media, _filename = got
    raw = body.encode("utf-8") if isinstance(body, str) else body
    return Response(
        body,
        media_type=media,
        headers={"cache-control": "no-store", **_sha_response_header(raw)},
    )


@router.get("/c/rt/bundle")
def client_runtime_bundle(request: Request, ui: int = 0):
    """整套运行时装机件打成一个 tar.gz。

    **注册顺序**: 它必须在 `/c/rt/{name}` **前面** —— 否则 "bundle" 会被当成一个装机件的
    名字 (与 `/c/perf/config` 排在 `/c/perf/{arch}` 前面同一个坑)。

    为什么要有它: 十几次往返在丢包的线路上就是十几次失败机会 (真机上卡在
    `落运行时装机件` 那一行好几分钟)。一次取回把这个数压成一次。
    """
    state = load_state()
    if not state["configured"]:
        return _err("面板尚未初始化", 409)
    blob = router_client.runtime_bundle(include_ui=True) if ui else router_client.runtime_bundle()
    if blob is None:
        return _err("面板这一侧没有准备完整的装机件", 500)
    return Response(
        blob,
        media_type="application/gzip",
        headers={"cache-control": "no-store", **_sha_response_header(blob)},
    )


@router.get("/c/rt/{name}")
def client_runtime_file(name: str, request: Request):
    """运行时装机件 (live.sh / 数据面脚本 / agent / CLI / init 脚本 / nft 规则)。

    与 /c/ui/{name}、/c/bin、/c/geo 同一性质: 匿名可达, 名字走白名单, 内容不含任何凭据 ——
    装机时路由器还没有凭据, 而这些正是它要落盘的东西。以前它们是安装脚本用 heredoc 现场
    生成的 (每个文件都改不动、也测不了); 现在它们是仓库里版本化的文件 (client/runtime/),
    安装脚本只负责取回来 + 替换本机占位符 + 落盘。
    """
    state = load_state()
    if not state["configured"]:
        return _err("面板尚未初始化", 409)
    got = router_client.runtime_file(name)
    if got is None:
        return _err("没有这个装机件", 404)
    body, _filename = got
    raw = body.encode("utf-8") if isinstance(body, str) else body
    return Response(
        body,
        media_type="text/plain; charset=utf-8",
        headers={"cache-control": "no-store", **_sha_response_header(raw)},
    )


@router.post("/c/pair")
def client_pair(payload: DeviceRegisterIn, request: Request):
    """一次性配对码 → 设备凭据 (只在这次响应里出现, 服务端只存 hash)。"""
    with config.locked():
        state = load_state()
        if not state["configured"]:
            return _err("面板尚未初始化", 409)
        info = {
            "code": payload.code,
            "request_id": payload.request_id,
            "kind": payload.kind,
            "hostname": payload.hostname,
            "model": payload.model,
            "arch": payload.arch,
            "os": payload.os,
            "version": payload.version,
            "ip": _client_ip(request),
        }
        before_count = len(devices.items(state))
        device, secret, error = devices.register(state, info)
        if device is None:
            return _err(error, 403)
        base = share_links.panel_base_url(request, state)
        # 这台设备马上就会来取内核。面板现在就开始取 —— 等它来的时候多半已经好了,
        # 于是"首次安装卡在下载代理内核"这件事在装机前就消掉了 (取不到也不影响这次
        # 配对: 路由器端会看到 503 + 一句人话, 并按进度重试)。
        router_client.ensure_core_async(str(payload.arch or "").strip())
        for name in router_client.GEO_FILES:
            router_client.ensure_geo_async(name)
        if len(devices.items(state)) != before_count:
            config.audit(state, "device_add", f"{device['name']} · {device['arch']} · {device['os']}")
        save_state(state)
        return {
            "id": device["id"],
            "secret": secret,
            "name": device["name"],
            "desired": bool(device["desired"]),
            "rev": devices.config_rev(state),
            # 能力位: 客户端据此判断"这台面板给不给分流数据库"。旧面板没有 /c/geo,
            # 拿到的配置却带 geo 规则 —— 路由器只能去 GitHub 拉并超时, 所以客户端
            # 需要在装机时就发现这一点并当场说清楚 (见 router-install.sh 的 install_geo)。
            "geo": True,
            # 配对这一刻面板上这一档内核是否已经就绪 (信息位, 便于事后核对;
            # 路由器端真正依据的是 /c/bin 回 200 还是 503)。
            "core_ready": router_client.core_ready(device["arch"]),
            "sub": f"{base}/c/sub/{device['id']}?k={secret}&format=clash&rules=smart",
            "report": f"{base}/c/report",
        }


@router.get("/c/sub/{device_id}")
async def client_subscription(
    device_id: str,
    request: Request,
    k: str = "",
    format: str = "clash",
    rules: str = "",
    prefix: str = "",
    geo: int = 1,
    tproxy: int = 1,
    datapath: str = "",
    ipv6: int = 0,
    mtu: int = 1500,
    expected_rev: str = "",
):
    """设备专属订阅。设备不该拿到主订阅令牌, 所以它走自己的凭据。

    单个设备可以用 `?rules=` 覆盖分流模板 (面板上那台设备的设置优先)。
    `?geo=0` 表示这台设备现在拿不到分流数据库 (面板暂时取不到, 或路由器上还没有):
    这时不给它任何 geo 规则 —— mihomo 缺数据库不是"跳过规则"而是整份配置加载失败。
    `?tproxy=0` 是设备侧的 nft / tproxy 能力 (路由器装机时自己探出来的): 面板据此
    不写 `auto-redirect` —— 那一项在不支持它固件上会让整个 tun 建不起来 (见
    share_links.router_tun)。默认 1, 老客户端行为不变。
    `?datapath=` 是设备探测出来的数据面 (tun / tproxy / redirect / none): 只有 tun
    才给 `tun` 段 —— 建不出 TUN 设备的机器带着它, mihomo 连启动都起不来 (README 8.45)。
    空值按 tun 处理, 老客户端行为不变。
    `?ipv6=1` 是设备侧探出来的"这一档数据面能一并接管 IPv6"。不能接管时保持 v4-only
    (默认 0, 老客户端行为不变) —— 那时设备的 v6 会直接出去, 这件事由设备如实上报,
    面板上写"IPv6 未接管", 而不是假装接管了。
    `?mtu=` 是设备按自己 WAN 的实际 MTU 算出来的 tun MTU (面板不知道外面是 PPPoE 还是
    以太网; PPPoE 1492 时 tun 仍收 1500 的包, 封装后就是超包)。越界值一律退回 1500。
    三种输出:
      format=clash     整份路由器配置 (单服务器模式, 内联节点)
      format=skeleton  骨架 (多服务器模式: providers 与组的 use 留空, 由路由器填)
      format=provider  只有节点 (给 mihomo 的 proxy-provider 用, 名字带前缀)
    """
    return await to_thread.run_sync(
        partial(_client_subscription, device_id, request, k, format, rules, prefix,
                geo, tproxy, datapath, ipv6, mtu, expected_rev),
        limiter=request.app.state.router_subscriptions,
    )


def _router_subscription_snapshot(state: dict, device_id: str, secret: str, expected_rev: str):
    if not state["configured"]:
        return _err("面板尚未初始化", 409)
    device = devices.find(state, device_id)
    if not devices.check_secret(device, secret):
        return _err("设备凭据无效", 403)
    if expected_rev and expected_rev != devices.config_rev(state):
        return _err("配置版本已变化，请等待下一轮同步", 409)
    effective = apply.subscription_state(state)
    served_revision = devices.config_rev(effective)
    if expected_rev and expected_rev != served_revision:
        return _err("服务器仍在使用上次成功配置，请等待修复完成", 503)
    if device.get("dataplane") and (state.get("runtime") or {}).get("credentials_revision") != device_credentials.revision(state):
        return _err("独立代理授权尚未确认应用，请等待服务器任务完成后重试", 503)
    return device, effective, served_revision


def _client_subscription(device_id, request, k, format, rules, prefix, geo, tproxy, datapath, ipv6, mtu, expected_rev):
    secret = _device_secret(request, k)
    with config.locked():
        snapshot = _router_subscription_snapshot(load_state(), device_id, secret, expected_rev)
        if isinstance(snapshot, Response):
            return snapshot
        device, effective, served_revision = snapshot

    # 设备自己的模板覆盖优先于全局设置
    tpl = (device or {}).get("template") or ""
    fmt = (format or "clash").strip().lower()
    if fmt not in (
        "clash", "mihomo", "yaml", "yml",
        "provider", "nodes", "skeleton", "router-skeleton",
    ):
        fmt = "clash"
    body, media_type = share_links.subscription_body(
        device_credentials.subscription_state(effective, device),
        fmt,
        tpl or rules,
        router=True,
        device=str(device.get("name") or ""),
        prefix=(prefix or "").strip()[:40],
        geo=bool(geo),
        tproxy=bool(tproxy),
        datapath=(datapath or "").strip().lower(),
        ipv6=bool(ipv6),
        mtu=int(mtu),
        # 分流数据库的下载地址指向面板自己 (路由器只需要能访问面板)
        base=share_links.panel_base_url(request, effective),
    )

    # 生成配置期间心跳和面板可继续写入。记录下载时使用最新状态，并重新核对授权。
    with config.locked():
        current = load_state()
        snapshot = _router_subscription_snapshot(current, device_id, secret, expected_rev)
        if isinstance(snapshot, Response):
            return snapshot
        current_device, _, current_revision = snapshot
        if current_device.get("dataplane") != device.get("dataplane"):
            return _err("设备授权已变化，请等待下一轮同步", 409)
        if current_revision != served_revision:
            return _err("配置版本已变化，请等待下一轮同步", 409)
        # 下载只刷新可达时间；控制通道在线必须由 /c/report 的心跳证明。
        # 只记 `downloaded_rev` (面板发出去的是哪一版), **不**记 applied_rev ——
        # 下载成功不等于设备已经校验/重载/数据面健康 (P2-9)。
        if devices.touch(
            current, current_device, {"ip": _client_ip(request), "downloaded_rev": served_revision}, heartbeat=False
        ):
            save_state(current)
    return Response(
        body,
        media_type=media_type,
        headers={"cache-control": "no-store", "profile-update-interval": "12"},
    )


@router.post("/api/devices/{device_id}/diagnose")
def diagnose_device(device_id: str, request: Request):
    with config.locked():
        state = load_state()
        if not _require_auth(state, request):
            return _err("未登录", 401)
        device = devices.find(state, device_id)
        if device is None:
            return _err("设备不存在", 404)
        try:
            result = device_diagnostics.start(device)
        except ValueError as exc:
            return _err(str(exc), 409)
        save_state(state)
        return result


class DeviceInstallIn(BaseModel):
    device: str = ""
    k: str = ""
    id: str = ""
    seq: int = 0
    stage: str = ""
    status: str = "running"
    error: str = ""


@router.post("/c/install/report")
def client_install_report(payload: DeviceInstallIn, request: Request):
    from . import device_installation
    with config.locked():
        state = load_state()
        device = devices.find(state, payload.device)
        if not devices.check_secret(device, _device_secret(request, payload.k)):
            return _err("设备凭据无效", 403)
        try:
            changed = device_installation.accept(device, {key: getattr(payload, key) for key in ("id", "seq", "stage", "status", "error")})
        except ValueError as exc:
            return _err(str(exc), 400)
        if changed:
            save_state(state)
        return {"ok": True, "installation": device_installation.view(device)}


@router.post("/c/report")
def client_report(payload: DeviceReportIn, request: Request):
    """设备心跳: 上报实际状态, 取回期望开关与配置版本。"""
    with config.locked():
        state = load_state()
        if not state["configured"]:
            return _err("面板尚未初始化", 409)
        device = devices.find(state, payload.device)
        if not devices.check_secret(device, _device_secret(request, payload.k)):
            return _err("设备凭据无效", 403)
        assert device is not None  # check_secret 已保证
        changed = False
        if payload.set_desired is not None and bool(device.get("desired")) != payload.set_desired:
            # 路由器本机的 `zeroproxy on|off` 走这里 —— 仍然以面板为唯一事实来源
            device["desired"] = bool(payload.set_desired)
            config.audit(
                state,
                "device_toggle",
                f"{device['name']} → {'开启' if payload.set_desired else '关闭'} (设备端操作)",
                actor="device",
            )
            changed = True
        info = {
            "ip": _client_ip(request),
            "version": payload.version,
            "arch": payload.arch,
            "os": payload.os,
            "model": payload.model,
            "ui": payload.ui,
        }
        if payload.actual is not None:
            info["actual"] = payload.actual
        if payload.report:
            info["report"] = payload.report
        # 设备显式上报的"已应用版本" / "数据面健康" —— 只有它们才推进 applied_rev
        # (P2-9: 面板从"下载了"推断"应用了"是错的)。旧客户端没有这两个字段时
        # applied_rev 保持原样, 不会被心跳悄悄刷新。
        if payload.rev:
            info["rev"] = payload.rev
        if payload.applied_rev:
            info["applied_rev"] = payload.applied_rev
        if payload.staged_rev:
            info["staged_rev"] = payload.staged_rev
        if payload.healthy is not None:
            info["healthy"] = payload.healthy
        changed = devices.touch(state, device, info) or changed
        changed = device_diagnostics.accept(device, payload.diagnostic) or changed
        installation_ack = ""
        if payload.installation:
            from . import device_installation
            try:
                changed = device_installation.accept(device, payload.installation) or changed
                installation_ack = str(payload.installation.get("id") or "")
            except ValueError:
                pass  # Malformed optional telemetry must never break the heartbeat.
        if changed:
            save_state(state)
        return {
            "diagnostic_request": device_diagnostics.request_id(device),
            "installation_ack": installation_ack,
            "desired": bool(device["desired"]),
            "rev": devices.config_rev(state),
            "downloaded_rev": device.get("downloaded_rev", ""),
            "applied_rev": device.get("applied_rev", ""),
            "name": device["name"],
            "template": (device.get("template") or share_links.template_of(state)),
            # 面板看到的这台设备的公网地址。设备端拿它做一件事: 判断"性能模式的出口探针
            # 是不是其实从本机直连出去的" —— 那条心跳是直连 (分流规则里面板域名走 direct),
            # 所以这个值就是本机 WAN 的出口地址。相等 = 探针没走代理 (见 README 8.86)。
            "ip": _client_ip(request),
        }


router.include_router(security_routes.router)
