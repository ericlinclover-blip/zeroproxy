"""管理员安全扩展路由: TOTP 两步验证 / 在线会话管理 / 订阅令牌轮换。. # noqa: CPY001.

从 routes.py 拆分出的独立子路由模块, 避免继续膨胀主路由文件, 并保持与
routes._require_auth / config.locked / audit 相同的事务与安全语义。.
.
"""
from __future__ import annotations  # noqa: I001
from typing import Any

import hashlib
import hmac
import re
import time

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from . import config, crypto, totp

router = APIRouter()

_UA_CLEAN_RE = re.compile(r"[\x00-\x1f\x7f]+")


def session_id(token: str) -> str:
    """将内部会话 Cookie 映射为可公开展示的稳定短标识 (绝不暴露原始 token)。."""
    return hashlib.sha256(f"zp-sid:{token}".encode("utf-8", "replace")).hexdigest()[:12]


def summarize_ua(raw: str) -> str:  # noqa: C901, PLR0912
    """将 User-Agent 压缩为易读的「浏览器 / 系统」短标签, 避免冗长噪声与控制字符。."""
    text = _UA_CLEAN_RE.sub(" ", str(raw or "")).strip()
    if not text:
        return "未知设备"
    low = text.lower()
    if "edg/" in low:
        browser = "Edge"
    elif "chrome/" in low and "chromium" not in low:
        browser = "Chrome"
    elif "firefox/" in low:
        browser = "Firefox"
    elif "safari/" in low and "chrome/" not in low:
        browser = "Safari"
    elif "curl/" in low:
        browser = "curl"
    elif "python" in low or "httpx" in low:
        browser = "API 客户端"
    else:
        browser = text.split(" ", 1)[0][:24]

    if "iphone" in low or "ipad" in low:
        os_name = "iOS"
    elif "android" in low:
        os_name = "Android"
    elif "mac os x" in low or "macintosh" in low:
        os_name = "macOS"
    elif "windows" in low:
        os_name = "Windows"
    elif "linux" in low:
        os_name = "Linux"
    else:
        os_name = ""
    return f"{browser} · {os_name}" if os_name else browser


def sessions_view(state: dict, current_token: str | None) -> list[dict]:
    """返回所有未过期的登录会话摘要 (按创建时间倒序, 当前会话置顶)。."""
    now = time.time()
    sessions = state.get("sessions")
    if not isinstance(sessions, dict):
        return []
    out: list[dict] = []
    for token, info in sessions.items():
        if not isinstance(token, str) or not isinstance(info, dict):
            continue
        expires = int(info.get("expires") or 0)
        if expires <= now:
            continue
        created = int(info.get("created") or 0)
        last_seen = int(info.get("last_seen") or created)
        is_current = bool(
            current_token
            and hmac.compare_digest(
                token.encode("utf-8", "replace"),
                current_token.encode("utf-8", "replace"),
            ),
        )
        out.append(
            {
                "sid": session_id(token),
                "username": str(info.get("username") or ""),
                "ip": str(info.get("ip") or "unknown"),
                "ua": str(info.get("ua") or "浏览器会话"),
                "created": created,
                "last_seen": last_seen,
                "expires": expires,
                "current": is_current,
            },
        )
    out.sort(key=lambda item: (0 if item["current"] else 1, -item["created"]))
    return out


def security_view(state: dict, current_token: str | None) -> dict:
    """仪表盘「面板设置 / 安全中心」所需的非敏感安全摘要。."""
    return {
        "totp": totp.public_view(state),
        "sessions": sessions_view(state, current_token),
        "password_needs_rehash": crypto.password_needs_rehash(
            str((state.get("admin") or {}).get("password_hash") or ""),
        ),
    }


def _routes() -> Any:  # noqa: ANN401
    # 延迟导入 routes 的公共辅助函数, 避免模块初始化循环依赖
    from . import routes  # noqa: PLC0415

    return routes


class PasswordOnlyIn(BaseModel):  # noqa: D101
    current_password: str


class TotpVerifyIn(BaseModel):  # noqa: D101
    current_password: str
    code: str


@router.get("/api/security/totp")
def totp_status(request: Request) -> Any:  # noqa: ANN401
    """totp_status。."""
    r = _routes()
    with config.locked():
        state = config.load_state()
        if not r._require_auth(state, request):  # noqa: SLF001
            return r._err("未登录", 401)  # noqa: SLF001
        return totp.public_view(state)


@router.post("/api/security/totp/setup")
def totp_setup(payload: PasswordOnlyIn, request: Request) -> Any:  # noqa: ANN401
    """生成待绑定的 TOTP 密钥与二维码 (尚未启用, 需随后调用 /enable 核验)。."""
    r = _routes()
    with config.locked():
        state = config.load_state()
        if not r._require_auth(state, request):  # noqa: SLF001
            return r._err("未登录", 401)  # noqa: SLF001
        if totp.enabled(state):
            return r._err("两步验证已开启，如需更换请先关闭再重新绑定", 409)  # noqa: RUF001, SLF001
        if not crypto.verify_password(payload.current_password, state["admin"]["password_hash"]):
            return r._err("当前密码不正确", 403)  # noqa: SLF001
        bundle = totp.start_setup(state)
        config.audit(state, "totp_setup", "生成两步验证绑定二维码", actor=r._client_ip(request),  # noqa: SLF001
                     detail_code="totp_setup")
        config.save_state(state)
    return {
        "ok": True,
        "secret": bundle["secret"],
        "uri": bundle["uri"],
        "qr_svg": bundle["qr_svg"],
    }


@router.post("/api/security/totp/enable")
def totp_enable(payload: TotpVerifyIn, request: Request) -> Any:  # noqa: ANN401
    """校验首枚 6 位 TOTP 验证码并正式启用两步验证, 一次性返回 8 组恢复码。."""
    r = _routes()
    with config.locked():
        state = config.load_state()
        if not r._require_auth(state, request):  # noqa: SLF001
            return r._err("未登录", 401)  # noqa: SLF001
        if totp.enabled(state):
            return r._err("两步验证已处于开启状态", 409)  # noqa: SLF001
        if not crypto.verify_password(payload.current_password, state["admin"]["password_hash"]):
            return r._err("当前密码不正确", 403)  # noqa: SLF001
        try:
            recovery_codes = totp.confirm_enable(state, payload.code)
        except ValueError as exc:
            return r._err(str(exc), 400)  # noqa: SLF001
        config.audit(
            state,
            "totp_enable",
            f"已启用两步验证 (生成 {len(recovery_codes)} 组恢复码)",
            actor=r._client_ip(request),  # noqa: SLF001
            detail_code="totp_enable",
            detail_params={"count": len(recovery_codes)},
        )
        config.save_state(state)
        body = r._dashboard_body(state, request)  # noqa: SLF001
    body["ok"] = True
    body["recovery_codes"] = recovery_codes
    return body


@router.post("/api/security/totp/disable")
def totp_disable(payload: TotpVerifyIn, request: Request) -> Any:  # noqa: ANN401
    """核验当前密码 + 当前验证码 (或恢复码) 后关闭两步验证。."""
    r = _routes()
    with config.locked():
        state = config.load_state()
        if not r._require_auth(state, request):  # noqa: SLF001
            return r._err("未登录", 401)  # noqa: SLF001
        if not totp.enabled(state):
            return r._err("两步验证尚未开启", 409)  # noqa: SLF001
        if not crypto.verify_password(payload.current_password, state["admin"]["password_hash"]):
            return r._err("当前密码不正确", 403)  # noqa: SLF001
        ok, method = totp.verify_login(state, payload.code)
        if not ok:
            return r._err("两步验证码或恢复码无效", 400)  # noqa: SLF001
        totp.disable(state)
        config.audit(
            state,
            "totp_disable",
            f"已关闭两步验证 (via={method})",
            actor=r._client_ip(request),  # noqa: SLF001
            detail_code="totp_disable",
            detail_params={"method": method},
        )
        config.save_state(state)
        body = r._dashboard_body(state, request)  # noqa: SLF001
    body["ok"] = True
    return body


@router.post("/api/security/totp/recovery/regenerate")
def totp_recovery_regenerate(payload: TotpVerifyIn, request: Request) -> Any:  # noqa: ANN401
    """校验当前密码 + 当前 6 位 TOTP 验证码后重发 8 组恢复码 (旧码全部作废)。."""
    r = _routes()
    with config.locked():
        state = config.load_state()
        if not r._require_auth(state, request):  # noqa: SLF001
            return r._err("未登录", 401)  # noqa: SLF001
        if not crypto.verify_password(payload.current_password, state["admin"]["password_hash"]):
            return r._err("当前密码不正确", 403)  # noqa: SLF001
        try:
            codes = totp.regenerate_recovery(state, payload.code)
        except ValueError as exc:
            return r._err(str(exc), 400)  # noqa: SLF001
        config.audit(
            state,
            "totp_recovery_regen",
            f"已重新生成 {len(codes)} 组恢复码 (旧恢复码作废)",
            actor=r._client_ip(request),  # noqa: SLF001
            detail_code="totp_recovery_regen",
            detail_params={"count": len(codes)},
        )
        config.save_state(state)
        body = r._dashboard_body(state, request)  # noqa: SLF001
    body["ok"] = True
    body["recovery_codes"] = codes
    return body


@router.get("/api/sessions")
def list_sessions(request: Request) -> Any:  # noqa: ANN401
    """查看所有活跃登录会话 (不返回原始 Cookie 令牌)。."""
    r = _routes()
    with config.locked():
        state = config.load_state()
        if not r._require_auth(state, request):  # noqa: SLF001
            return r._err("未登录", 401)  # noqa: SLF001
        current_token = r._session_of(state, request)  # noqa: SLF001
        return {"sessions": sessions_view(state, current_token)}


@router.delete("/api/sessions/{sid}")
def revoke_session(sid: str, request: Request) -> Any:  # noqa: ANN401
    """按短标识精确吊销单台设备的登录会话。."""
    r = _routes()
    cleaned_sid = (sid or "").strip().lower()
    with config.locked():
        state = config.load_state()
        if not r._require_auth(state, request):  # noqa: SLF001
            return r._err("未登录", 401)  # noqa: SLF001
        current_token = r._session_of(state, request)  # noqa: SLF001
        sessions = state.get("sessions")
        if not isinstance(sessions, dict):
            return r._err("会话不存在或已过期", 404)  # noqa: SLF001
        target_token = None
        target_ip = ""
        for token, info in list(sessions.items()):
            if hmac.compare_digest(session_id(token), cleaned_sid):
                target_token = token
                target_ip = str((info or {}).get("ip") or "") if isinstance(info, dict) else ""
                break
        if target_token is None:
            return r._err("会话不存在或已过期", 404)  # noqa: SLF001
        revoked_self = bool(
            current_token
            and hmac.compare_digest(
                target_token.encode("utf-8", "replace"),
                current_token.encode("utf-8", "replace"),
            ),
        )
        sessions.pop(target_token, None)
        config.audit(
            state,
            "session_revoke",
            f"sid={cleaned_sid} ip={target_ip or 'unknown'}" + (" (self)" if revoked_self else ""),
            actor=r._client_ip(request),  # noqa: SLF001
        )
        config.save_state(state)
        remaining = sessions_view(state, None if revoked_self else current_token)
    response = JSONResponse({"ok": True, "revoked_self": revoked_self, "sessions": remaining})
    if revoked_self:
        response.delete_cookie(r.SESSION_COOKIE)
    return response


@router.post("/api/subscription/rotate")
def rotate_subscription_token(payload: PasswordOnlyIn, request: Request) -> Any:  # noqa: ANN401
    """一键轮换主订阅令牌 (旧订阅链接立即失效; 路由器独立设备凭据与节点服务不受影响)。."""
    r = _routes()
    with config.locked():
        state = config.load_state()
        if not r._require_auth(state, request):  # noqa: SLF001
            return r._err("未登录", 401)  # noqa: SLF001
        if not crypto.verify_password(payload.current_password, state["admin"]["password_hash"]):
            return r._err("当前密码不正确", 403)  # noqa: SLF001
        old_prefix = str(state.get("subscription_token") or "")[:6]
        new_tok = crypto.new_token(24)
        state["subscription_token"] = new_tok
        config.audit(
            state,
            "subscription_rotate",
            f"轮换主订阅令牌 (旧前缀 {old_prefix}… 已作废; 路由器设备凭据不受影响)",
            actor=r._client_ip(request),  # noqa: SLF001
            detail_code="subscription_rotate",
            detail_params={"old_prefix": old_prefix},
        )
        config.save_state(state)
        body = r._dashboard_body(state, request)  # noqa: SLF001
    body["ok"] = True
    body["detail"] = "已更换订阅地址，旧链接已立即失效；已接入的路由器不受影响"  # noqa: RUF001
    return body
