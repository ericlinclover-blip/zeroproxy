"""ZeroProxy API 路由。. # noqa: CPY001.

设计要点:
  - POST /api/setup  接收 Domain/User/Pass 三要素 (+ 引导令牌) → 生成全部配置
    → 热加载 → 返回仪表盘。引导令牌来自 install.sh 打印的 URL, 防止面板在
    公网暴露时被他人抢先完成初始化。
  - 修改类接口 (节点开关 / 端口跳跃 / 高级设置 / 重新应用 / 续期) 只改状态,
    随后「重新生成配置 → reload nginx + restart xray/hysteria」。
    订阅 URL 恒定不变, 内容随节点启停变化, 客户端 App 自动拉取新内容。
  - 所有读-改-写都包在 config.locked() 事务里, 避免并发端点互相覆盖状态。.
.
"""
from __future__ import annotations  # noqa: I001
from typing import Any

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

import qrcode
import qrcode.constants
import qrcode.image.pil
import qrcode.image.svg
from anyio import to_thread
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
from fastapi import APIRouter, Depends, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel

from .. import (  # noqa: TID252
    account,
    apply,
    chain,
    chain_quic,
    change_guard,
    config,
    core_update,
    crypto,
    dae_config,
    device_credentials,
    device_diagnostics,
    devices,
    geodata,
    hysteria_config,
    router_client,
    rule_analysis,
    security_routes,
    services,
    share_links,
    totp,
    update,
    wireguard,
    xray_config,
)
from ..config import (  # noqa: TID252
    NODE_BY_ID,
    NODE_IDS,
    NODES,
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
    r"^(?=.{4,253}$)[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)*$",
)
_SNI_RE = re.compile(r"^[a-z0-9]([a-z0-9-]{0,62}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,62}[a-z0-9])?)+$")
_URL_RE = re.compile(r"^https?://[^\s\"'<>]+$")

#: 初始化只能跑一份。这个锁只覆盖请求编排, 长耗时的 certbot / systemctl / nginx
#: 绝不能持有 config.locked() —— 否则后台诊断、状态读取和重试都会被一起按住。
_SETUP_GATE = threading.Lock()


# ---------------------------------------------------------------- 基础工具


def _steps_recorder() -> list[dict]:
    return []

def _add_step(steps: list[dict], name: str, fn: Any, state: dict, timeout: int = 120) -> bool:  # noqa: ANN401
    start = time.time()
    try:
        ok, detail = fn(state, timeout)
    except Exception as exc:  # noqa: BLE001
        ok, detail = False, f"异常: {exc}"
    steps.append(
        {"name": name, "ok": ok, "detail": detail, "ms": int((time.time() - start) * 1000)},
    )
    return ok

def _err(message: str, code: int = 400) -> JSONResponse:
    return JSONResponse({"error": message}, status_code=code)

def _wg_transaction(fn: Any) -> Any:  # noqa: ANN401
    @wraps(fn)
    def wrapped(*args, **kwargs) -> Any:  # noqa: ANN002, ANN003, ANN401, D401, RUF100
        """wrapped。."""  # noqa: D401
        acquired = False
        try:
            # P1-11: 全项目统一锁序 _APPLY_RUN_LOCK -> wireguard.operation() -> config.locked(),
            # 非阻塞尝试获取 _APPLY_RUN_LOCK 保持并发 WireGuard 事务立即返回 409 的原语义。
            acquired = _APPLY_RUN_LOCK.acquire(blocking=False)
            if not acquired:
                msg = "另一个配置或 WireGuard 事务正在进行中，请稍后重试"  # noqa: RUF001
                raise wireguard.OperationBusy(msg)  # noqa: TRY301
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
        finally:
            if acquired:
                _APPLY_RUN_LOCK.release()
    return wrapped

def _client_ip(request: Request) -> str:
    """经 nginx 反代时取真实客户端地址。.

    nginx 设置 ``X-Real-IP``（自身追加在 XFF 末尾，不可伪造），优先使用；
    回退到 XFF 第一个（兼容直连）。
    """ # noqa: RUF002.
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
        return True  # noqa: TRY300
    except ValueError:
        return False



#: 本机回环地址 (含 IPv4 全段与 v6 回环)。面板进程只监听回环。
_LOOPBACK_PREFIX = "127."
_LOOPBACK_HOSTS = {"127.0.0.1", "::1", "localhost"}


def _peer_is_loopback(request: Request) -> bool:
    peer = (request.client.host if request.client else "").strip()
    return peer in _LOOPBACK_HOSTS or peer.startswith(_LOOPBACK_PREFIX)

def _login_rate_limit_key(request: Request) -> str:
    """登录限流分桶用的 key。.

    面板只监听回环, 直连 ``127.0.0.1:9900`` 的人可以随手伪造 ``X-Real-IP`` 来
    让每次尝试都落进新桶 —— 限流就形同虚设 (P3-12)。所以从回环来的连接一律
    忽略 ``X-Real-IP``/``X-Forwarded-For``, 整个回环共用同一个桶: 代价是经 nginx
    失败的登录共享一条退避曲线, 收益是"本机伪造头换桶"这条路彻底没了。.
    .
    """
    if _peer_is_loopback(request):
        return "loopback"
    return _client_ip(request)

def _bearer_secret(request: Request) -> str:  # noqa: D401, RUF100
    """读取 ``Authorization: Bearer <设备 secret>``。.

    新客户端 (路由器 1.4.45+) 把设备凭据放在头里: URL 不进 nginx access log、
    不进 shell 历史。``?k=`` 作为旧面板/旧路由器兼容路径继续保留 (P2-6)。.
    .
    """
    raw = (request.headers.get("authorization") or "").strip()
    if not raw:
        return ""
    scheme, _, value = raw.partition(" ")
    if scheme.lower() != "bearer":
        return ""
    return value.strip()

def _device_secret(request: Request, k: str = "") -> str:
    """设备凭据统一读取: 优先 Bearer 头, 回退 ?k= 查询参数。."""
    return _bearer_secret(request) or (k or "").strip()

def _sha_response_header(data: bytes) -> dict:
    """下发字节的摘要响应头 (路由器端据此比对完整性, 旧端缺了就只警告)。."""
    helper = getattr(router_client, "sha256_hex", None)
    digest = helper(data) if callable(helper) else hashlib.sha256(data).hexdigest()
    return {"x-zp-sha256": digest}

def _file_sha_header(path: str) -> dict:
    """已落盘文件的摘要响应头 (FileResponse 用: 读一次算 sha256, 内核 20MB 可接受)。."""
    try:
        helper = getattr(router_client, "core_sha256", None)
        digest = helper(path) if callable(helper) else ""
        if not digest:
            with open(path, "rb") as fh:  # noqa: PTH123
                digest = hashlib.sha256(fh.read()).hexdigest()
    except OSError:
        return {}
    return {"x-zp-sha256": digest}

def _hopping_ports(base: int) -> list[int]:
    """端口跳跃的端口集合 —— 始终跟着当前主端口走 (带 1000 间隔的三个区间)。.

    主端口被改过之后必须重新对齐: 否则「节点卡显示 40001」而 Hysteria 实际
    监听的还是上一轮的 30001/31001/32001, 端口校验也会误报。.
    .
    """
    return [p for p in (base + offset for offset in HOP_OFFSETS) if 1 <= p <= 65535] or [base]  # noqa: PLR2004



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
            task = update._read_status()  # noqa: SLF001
            if task.get("core_name") and task.get("state") in {"queued", "running"} and update.is_running():
                msg = "核心升级进行中，请在任务结束后修改配置"  # noqa: RUF001
                raise change_guard.ChangeBusy(msg)
        spec = change_guard.request_keys(request.url.path, request.method)
        if spec and request.headers.get("x-zp-confirm"):
            if request.headers["x-zp-confirm"] != "90":
                msg = "不支持的确认时限，请刷新页面后重试"  # noqa: RUF001
                raise change_guard.ChangeBusy(msg)
            revision = request.headers.get("x-zp-revision")
            if revision and revision != config.configuration_revision(state):
                msg = "配置已被其他操作修改，请刷新并核对后重试"  # noqa: RUF001
                raise change_guard.ChangeBusy(msg)
            if not getattr(request.state, "network_change_id", ""):
                request.state.network_before = {key: copy.deepcopy(state.get(key)) for key in spec[1]}
                request.state.network_kind = spec[0]
    return authenticated

def _issue_session(state: dict, request: Request, response: Response) -> None:
    token = crypto.new_token(32)
    sessions = state.setdefault("sessions", {})
    now = int(time.time())
    # 会话数上限: 超出时淘汰最早到期的一个 (防止令牌无限堆积)  # noqa: ERA001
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
    """返回剩余封禁秒数 (0 = 未封禁), 顺带清理过期记录。."""
    now = time.time()
    failures = state.setdefault("login_failures", {})
    for key in [k for k, v in failures.items() if now - v.get("ts", 0) > 86400]:  # noqa: PLR2004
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

class SetupIn(BaseModel):  # noqa: D101
    domain: str
    username: str
    password: str
    token: str = ""

def _install_cert(state: dict, timeout: int = 0) -> tuple[bool, str]:
    ok, detail, cert_state = services.install_cert(state["domain"], timeout=timeout or 300)
    state["cert"] = cert_state
    if ok and services.is_prod() and services.is_domain(state["domain"]) and cert_state["type"] != "letsencrypt":
        return False, f"{detail}。域名部署需要受信任证书，请留在当前初始化页重试"  # noqa: RUF001
    return ok, detail

def _ensure_cert(state: dict, timeout: int = 0) -> tuple[bool, str]:  # noqa: ARG001
    """申请证书前的兜底: 先放一张自签证书, 让 nginx -t 一定过。.

    `install_cert` 是在 nginx 80 端口 ACME 校验就绪之后才跑的, 而那份 nginx
    配置本身又引用证书文件 —— 没有这步会陷入「证书要 nginx, nginx 要证书」。

    具体实现与「重新应用配置」共用 (见 apply.ensure_cert_files), 所以证书文件
    后来被删掉时, 那条路径也能自己补回来。.
    .
    """
    return apply.ensure_cert_files(state)

def _reload_nginx(state: dict, timeout: int = 0) -> tuple[bool, str]:  # noqa: ARG001
    """让刚落盘的 nginx 配置生效 (80 端口 ACME 校验路径)。."""
    ok, detail = services.reload_service("nginx", timeout or 60)
    if not ok and "跳过" not in detail:
        return False, f"nginx 重载失败: {detail}"
    if not ok:  # 本地开发 (无 systemctl): 不算失败
        return True, detail
    return True, "已重载 (80 端口 ACME 校验路径已就绪)"

def _reapply(state: dict, request: Request | None = None) -> list[dict]:  # noqa: ARG001
    """修改配置后的热更新闭环 (经 _APPLY_RUN_LOCK 串行化, 实现见 zeroproxy.apply)。."""
    with _APPLY_RUN_LOCK:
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
            records.append({key: value for key, value in job.items() if key not in {"token", "home"}})  # noqa: PERF401
    records.sort(key=lambda item: item.get("started_at", 0))
    config.atomic_write_text(os.path.join(home, "data", "apply-jobs.json"),  # noqa: PTH118
                             json.dumps(records[-32:], ensure_ascii=False), mode=0o600)

def _recover_jobs_locked() -> None:
    home = paths()["home"]
    try:
        with open(os.path.join(home, "data", "apply-jobs.json"), encoding="utf-8") as fh:  # noqa: PTH118, PTH123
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
            record.update(state="interrupted", error="面板进程已重启，任务结果待确认；请核对实际状态，不会自动重复执行", finished_at=time.time())  # noqa: RUF001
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
    """给前端看的任务快照 (不含 state, 也就不需要拿配置锁)。."""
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

def _job_update(job_id: str, **fields) -> None:  # noqa: ANN003
    with _APPLY_JOBS_LOCK:
        job = _APPLY_JOBS.get(job_id)
        if job is not None:
            job.update(fields)
            _persist_jobs_locked(job.get("home") or paths()["home"])

def _new_job(
    request: Request | None, total: int, current: str, kind: str = "apply",
) -> tuple[str, dict]:
    """登记一个后台任务, 返回 (id, 快照)。所有长耗时闭环共用这张表。."""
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
            # 只有发起这个任务的会话能查它的进度 (会话令牌本身就是面板的凭据)  # noqa: ERA001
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
    """这个会话正在跑的任务。`kind` 用来区分"改配置"与"下载 GeoIP 数据" ——.
    点 GeoIP 按钮时不能把正在跑的改配置任务当成自己的 (那会变成"下载被跳过")。.
    .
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


def _run_apply_job(job_id: str, after: Any=None, on_result: Any=None) -> None:  # noqa: ANN401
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
                    job_id, index=index + 1, total=total, current=name,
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
    state: dict, request: Request | None = None, after: Any=None, on_result: Any=None,  # noqa: ANN401
) -> tuple[list[dict], dict | None]:
    """落地闭环: 生产环境返回 ([], 任务描述) 让前端轮询; 同步模式返回 (steps, None)。.

    `after` 是收尾步骤 (如"放行落地端端口"): 它跟配置落地同属一次操作, 放进
    后台一起跑 —— 既省掉一次 `ufw status`, 也不用让用户为它多等。.
    .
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
            target=_run_apply_job, args=(job_id, after, on_result), name=f"zp-apply-{job_id}", daemon=True,
        ).start()
    except Exception:
        if on_result is not None:
            on_result([], "配置任务启动失败")
        _finish_job(job_id, [], "配置任务启动失败")
        raise
    return [], _job_snapshot(job)

@router.get("/api/apply/job")
def apply_job(id: str, request: Request) -> Any:  # noqa: A002, ANN401
    """后台落地任务的进度 (前端 400ms 轮询一次)。.

    刻意**不读 state**: 任务正把整个闭环跑在 `config.locked()` 里, 这里再去
    `load_state()` 就会排队等它跑完, 进度条也就白做了。鉴权改为"必须是发起
    这个任务的那个会话" —— 令牌本身就是登录时发的那个。.
    .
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

INSTALL_CMD_RETRIES = 5
_INSTALL_CMD = (
    "(echo 'ZeroProxy 连接面板…';f=$(mktemp)||exit 1;for i in __ZP_SEQ__;do "
    'wget -T 20 __ZP_TLS__-O "$f" __ZP_URL__&&exec sh "$f";'
    "sleep 2;done;exit 1)"
)

def _panel_tls_skip_verify(state: dict, base: str) -> bool:
    """这一行要不要带 `--no-check-certificate`。.

    只有"**域名**面板 + **Let's Encrypt** 证书"才放心让路由器校验证书:
      * 面板还在自签阶段 (引导期, 证书没签下来) —— 校验必然失败;
      * 用 IP 打开的面板 —— nginx 那个 8899 的 default_server 是自签证书, 校验也必然失败。
    这两种都是**面板自己知道**的事实, 让面板判断, 用户就不用去理解"什么时候该加 -k"。.
    .
    """
    host = base.split("://", 1)[-1].split("/", 1)[0].split(":", 1)[0].strip().lower()
    domain = (state.get("domain") or "").strip().lower()
    if not host or not domain or host != domain:
        return True
    return state.get("cert", {}).get("type") != "letsencrypt"

def _install_command(base: str, code: str, insecure: bool = False) -> str:  # noqa: FBT001, FBT002
    """面板生成的那一行安装命令 (路由器终端里粘贴的就是它)。.

    `code` 为空 = 固定地址的更新命令 (`/c/install.sh`, 不带配对码)。

    **为什么不是 `wget -qO- <url> | sh`** —— 真机反馈: 在 OpenWrt 25.12 的路由器上执行
    面板生成的链接, "没有任何反馈, 执行失败": `-q` 把**所有**失败都吞掉, 而它只试一次;
    `| sh` 又把退出码变成 sh 的 (空输入时是 0)。见 `_INSTALL_CMD` 的注释。

    长度也是要求: 这一行会原样出现在面板的代码框里 (用户要读、要复制), 500 多字符的
    "全家桶"在界面上就是一堵墙 —— 那不是这个位置该背的信息量。.
    .
    """
    url = f"{base}/c/{code}" if code else f"{base}/c/install.sh"
    # 与 render_script 同一条规矩: 命令会被粘进 shell, 出现这些字符就直接拒绝渲染。
    if any(ch in url for ch in '"`$\n\\'):
        msg = "安装命令里不能出现引号 / 反引号 / 美元 / 换行"
        raise ValueError(msg)
    return (
        _INSTALL_CMD
        .replace("__ZP_URL__", f'"{url}"')
        .replace("__ZP_SEQ__", " ".join(str(n) for n in range(1, INSTALL_CMD_RETRIES + 1)))
        .replace("__ZP_TLS__", "--no-check-certificate " if insecure else "")
    )

__all__ = [  # noqa: RUF022
    "annotations",
    "copy",
    "hashlib",
    "hmac",
    "io",
    "ipaddress",
    "json",
    "os",
    "re",
    "secrets",
    "socket",
    "threading",
    "time",
    "uuid_mod",
    "partial",
    "wraps",
    "qrcode",
    "to_thread",
    "InvalidTag",
    "hashes",
    "AESGCM",
    "PBKDF2HMAC",
    "APIRouter",
    "Depends",
    "Request",
    "FileResponse",
    "JSONResponse",
    "Response",
    "BaseModel",
    "account",
    "apply",
    "chain",
    "chain_quic",
    "change_guard",
    "config",
    "core_update",
    "crypto",
    "dae_config",
    "device_credentials",
    "device_diagnostics",
    "devices",
    "geodata",
    "hysteria_config",
    "router_client",
    "rule_analysis",
    "security_routes",
    "services",
    "share_links",
    "totp",
    "update",
    "wireguard",
    "xray_config",
    "NODE_BY_ID",
    "NODE_IDS",
    "NODES",
    "XRAY_NODE_IDS",
    "load_state",
    "paths",
    "save_state",
    "state_from",
    "router",
    "SESSION_COOKIE",
    "SESSION_TTL",
    "BACKUP_FORMAT",
    "BACKUP_VERSION",
    "RESTORE_MAX_BYTES",
    "BACKUP_ENC_MAGIC",
    "BACKUP_KDF_ITERATIONS",
    "BACKUP_PASSPHRASE_MIN",
    "_PORT_KEYS",
    "_PASSWORD_RE",
    "_CERT_ROOT_OK",
    "LOGIN_FREE_TRIES",
    "LOGIN_MAX_BLOCK",
    "HOP_OFFSETS",
    "_DOMAIN_RE",
    "_SNI_RE",
    "_URL_RE",
    "_SETUP_GATE",
    "_steps_recorder",
    "_add_step",
    "_err",
    "_wg_transaction",
    "_client_ip",
    "_is_ip",
    "_LOOPBACK_PREFIX",
    "_LOOPBACK_HOSTS",
    "_peer_is_loopback",
    "_login_rate_limit_key",
    "_bearer_secret",
    "_device_secret",
    "_sha_response_header",
    "_file_sha_header",
    "_hopping_ports",
    "_session_of",
    "_require_auth",
    "_issue_session",
    "_clean_sessions",
    "_login_blocked_for",
    "_login_failed",
    "_login_succeeded",
    "SetupIn",
    "_install_cert",
    "_ensure_cert",
    "_reload_nginx",
    "_reapply",
    "_APPLY_JOBS",
    "_APPLY_JOBS_LOCK",
    "_APPLY_JOB_KEEP",
    "_job_owner",
    "_persist_jobs_locked",
    "_recover_jobs_locked",
    "_recent_jobs",
    "_apply_async_enabled",
    "_job_snapshot",
    "_job_update",
    "_new_job",
    "_finish_job",
    "_running_job",
    "_APPLY_RUN_LOCK",
    "_run_apply_job",
    "_reapply_job",
    "apply_job",
    "_arm_request_change",
    "INSTALL_CMD_RETRIES",
    "_INSTALL_CMD",
    "_panel_tls_skip_verify",
    "_install_command",
]
