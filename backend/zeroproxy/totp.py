"""管理员两步验证 (RFC 6238 TOTP + 一次性恢复码)。. # noqa: CPY001.

零外部依赖实现 (仅用标准库 + 已有 qrcode):
  - 160-bit 随机密钥, Base32 无填充编码 (兼容 Google Authenticator / 1Password / Bitwarden / Ente)
  - HMAC-SHA1, 6 位数字, 30 秒步长, 允许 ±1 步长时钟偏差
  - 防重放: 记录最近成功验证的时间步 `last_step`, 同一步长内的验证码不可复用
  - 8 组一次性恢复码 (每组 60-bit 熵, 显示一次, 服务端仅存 SHA-256 哈希)
  - 紧急兜底: 服务器终端 `z totp-reset` 可直接关闭 (与忘记密码走 `z passwd` 同一信任模型).
.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import io
import re
import secrets
import struct
import time
from urllib.parse import quote

import qrcode
import qrcode.constants
import qrcode.image.svg

TOTP_PERIOD = 30
TOTP_DIGITS = 6
TOTP_SKEW = 1
RECOVERY_COUNT = 8
ISSUER = "ZeroProxy"

_BASE32_RE = re.compile(r"^[A-Z2-7]{16,64}$")
_DIGITS_RE = re.compile(r"^\d{6}$")


def default_state() -> dict:
    """default_state。."""
    return {
        "enabled": False,
        "secret": "",
        "pending_secret": "",
        "recovery_hashes": [],
        "enabled_at": 0,
        "last_step": -1,
    }


def _bucket(state: dict) -> dict:
    admin = state.setdefault("admin", {})
    if not isinstance(admin, dict):
        admin = {}
        state["admin"] = admin
    bucket = admin.get("totp")
    if not isinstance(bucket, dict):
        bucket = default_state()
        admin["totp"] = bucket
    for key, val in default_state().items():
        if key not in bucket or type(bucket[key]) is not type(val):
            bucket[key] = list(val) if isinstance(val, list) else val
    return bucket


def enabled(state: dict) -> bool:  # noqa: D401, RUF100
    """enabled。."""  # noqa: D401
    bucket = _bucket(state)
    return bool(bucket.get("enabled")) and bool(bucket.get("secret"))


def new_secret(nbytes: int = 20) -> str:
    """生成 160-bit Base32 密钥 (无填充, 大写)。."""
    return base64.b32encode(secrets.token_bytes(nbytes)).decode("ascii").rstrip("=")


def _decode_secret(secret: str) -> bytes:
    cleaned = re.sub(r"[\s-]+", "", str(secret or "")).upper().rstrip("=")
    if not _BASE32_RE.fullmatch(cleaned):
        msg = "无效的 TOTP 密钥"
        raise ValueError(msg)
    padded = cleaned + "=" * (-len(cleaned) % 8)
    return base64.b32decode(padded, casefold=False)


def hotp(secret: str, counter: int, digits: int = TOTP_DIGITS) -> str:
    """RFC 4226 HOTP。."""
    key = _decode_secret(secret)
    msg = struct.pack(">Q", int(counter))
    digest = hmac.new(key, msg, hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    code_int = (struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF) % (10 ** digits)
    return str(code_int).zfill(digits)


def totp_code(secret: str, at: float | None = None, period: int = TOTP_PERIOD) -> str:
    """计算指定时间点的 6 位 TOTP 验证码。."""
    ts = time.time() if at is None else float(at)
    step = int(ts // period)
    return hotp(secret, step)


def verify_totp(  # noqa: PLR0913
    secret: str,
    code: str,
    *,
    at: float | None = None,
    skew: int = TOTP_SKEW,
    last_step: int = -1,
    period: int = TOTP_PERIOD,
) -> int | None:
    """校验 6 位 TOTP 验证码。成功返回命中的时间步, 失败返回 None。."""
    cleaned = re.sub(r"[\s-]+", "", str(code or ""))
    if not _DIGITS_RE.fullmatch(cleaned):
        return None
    try:
        _decode_secret(secret)
    except ValueError:
        return None
    ts = time.time() if at is None else float(at)
    current_step = int(ts // period)
    matched: int | None = None
    for delta in range(-skew, skew + 1):
        step = current_step + delta
        if step < 0 or step <= int(last_step):
            continue
        expected = hotp(secret, step)
        if hmac.compare_digest(cleaned.encode("ascii"), expected.encode("ascii")):
            matched = step
    return matched


def _normalize_recovery(code: str) -> str:
    return re.sub(r"[^A-Za-z0-9]", "", str(code or "")).upper()


def _hash_recovery(code: str) -> str:
    norm = _normalize_recovery(code)
    return hashlib.sha256(f"zeroproxy:recovery:{norm}".encode("ascii")).hexdigest()


def generate_recovery_codes(count: int = RECOVERY_COUNT) -> tuple[list[str], list[str]]:
    """生成一次性恢复码及对应哈希列表。格式: XXXX-XXXX-XXXX (约 60-bit 熵)。."""
    # 去掉易混淆字符 (0/O/1/I/L)  # noqa: ERA001
    alphabet = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"
    codes: list[str] = []
    hashes: list[str] = []
    for _ in range(count):
        raw = "".join(secrets.choice(alphabet) for _ in range(12))
        formatted = f"{raw[0:4]}-{raw[4:8]}-{raw[8:12]}"
        codes.append(formatted)
        hashes.append(_hash_recovery(formatted))
    return codes, hashes


def consume_recovery_code(state: dict, code: str) -> bool:
    """尝试消耗一条恢复码。仅在命中时移除对应哈希并返回 True。."""
    norm = _normalize_recovery(code)
    if len(norm) < 8:  # noqa: PLR2004
        return False
    target = _hash_recovery(norm)
    bucket = _bucket(state)
    stored = [str(item) for item in bucket.get("recovery_hashes") or [] if isinstance(item, str)]
    hit_idx = -1
    for idx, digest in enumerate(stored):
        if hmac.compare_digest(digest.encode("ascii", "replace"), target.encode("ascii")):
            hit_idx = idx
    if hit_idx < 0:
        return False
    stored.pop(hit_idx)
    bucket["recovery_hashes"] = stored
    return True


def provisioning_uri(secret: str, username: str, domain: str = "") -> str:
    """生成标准 otpauth://totp/... URI。."""
    account_label = f"{username}@{domain}" if domain else username
    label = quote(f"{ISSUER}:{account_label}", safe=":@")
    return (
        f"otpauth://totp/{label}"
        f"?secret={quote(secret, safe='')}"
        f"&issuer={quote(ISSUER, safe='')}"
        f"&algorithm=SHA1&digits={TOTP_DIGITS}&period={TOTP_PERIOD}"
    )


def qr_svg_data_uri(uri: str) -> str:
    """把 otpauth URI 渲染为内联 SVG data URI (符合 img-src 'self' data: CSP)。."""
    qr = qrcode.QRCode(
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=6,
        border=2,
    )
    qr.add_data(uri)
    qr.make(fit=True)
    img = qr.make_image(image_factory=qrcode.image.svg.SvgPathImage)
    buf = io.BytesIO()
    img.save(buf)
    encoded = base64.b64encode(buf.getvalue()).decode("ascii")
    return f"data:image/svg+xml;base64,{encoded}"


def start_setup(state: dict) -> dict:
    """开始绑定流程: 生成临时密钥并写入 pending_secret (不立即启用)。."""
    bucket = _bucket(state)
    secret = new_secret()
    bucket["pending_secret"] = secret
    username = str((state.get("admin") or {}).get("username") or "admin")
    domain = str(state.get("domain") or "")
    uri = provisioning_uri(secret, username, domain)
    return {
        "secret": secret,
        "uri": uri,
        "qr_svg": qr_svg_data_uri(uri),
    }


def confirm_enable(state: dict, code: str, *, at: float | None = None) -> list[str]:
    """核验绑定验证码后正式启用 TOTP, 返回仅展示一次的恢复码列表。."""
    bucket = _bucket(state)
    pending = str(bucket.get("pending_secret") or "")
    if not pending:
        msg = "尚未开始两步验证绑定，请先点击「开始配置」"  # noqa: RUF001
        raise ValueError(msg)
    step = verify_totp(pending, code, at=at, last_step=-1)
    if step is None:
        msg = "验证码不正确或已过期，请核对认证器时间后重试"  # noqa: RUF001
        raise ValueError(msg)
    codes, hashes = generate_recovery_codes()
    bucket["enabled"] = True
    bucket["secret"] = pending
    bucket["pending_secret"] = ""
    bucket["recovery_hashes"] = hashes
    bucket["enabled_at"] = int(time.time() if at is None else at)
    bucket["last_step"] = step
    return codes


def verify_login(state: dict, code: str, *, at: float | None = None) -> tuple[bool, str]:
    """登录/敏感操作校验: 先验 6 位 TOTP, 不匹配再验一次性恢复码。.

    返回 (ok, method), method 为 'totp' | 'recovery' | ''。.
    .
    """
    if not enabled(state):
        return True, ""
    bucket = _bucket(state)
    step = verify_totp(
        str(bucket.get("secret") or ""),
        code,
        at=at,
        last_step=int(bucket.get("last_step", -1)),
    )
    if step is not None:
        bucket["last_step"] = step
        return True, "totp"
    if consume_recovery_code(state, code):
        return True, "recovery"
    return False, ""


def regenerate_recovery(state: dict, code: str, *, at: float | None = None) -> list[str]:
    """使用当前 TOTP 验证码重新生成 8 组恢复码 (旧恢复码全部作废)。."""
    if not enabled(state):
        msg = "两步验证尚未启用"
        raise ValueError(msg)
    bucket = _bucket(state)
    step = verify_totp(
        str(bucket.get("secret") or ""),
        code,
        at=at,
        last_step=int(bucket.get("last_step", -1)),
    )
    if step is None:
        msg = "两步验证码无效，请输入认证器当前 6 位验证码"  # noqa: RUF001
        raise ValueError(msg)
    bucket["last_step"] = step
    codes, hashes = generate_recovery_codes()
    bucket["recovery_hashes"] = hashes
    return codes


def disable(state: dict) -> bool:
    """关闭两步验证并清除密钥与恢复码。返回此前是否处于开启状态。."""
    bucket = _bucket(state)
    was_enabled = bool(bucket.get("enabled")) or bool(bucket.get("secret")) or bool(bucket.get("pending_secret"))
    state["admin"]["totp"] = default_state()
    return was_enabled


def public_view(state: dict) -> dict:
    """给前端展示的非敏感状态 (绝不包含密钥或哈希)。."""
    bucket = _bucket(state)
    is_on = enabled(state)
    return {
        "enabled": is_on,
        "enabled_at": int(bucket.get("enabled_at") or 0) if is_on else 0,
        "recovery_remaining": len(bucket.get("recovery_hashes") or []) if is_on else 0,
        "pending": bool(bucket.get("pending_secret")),
    }
