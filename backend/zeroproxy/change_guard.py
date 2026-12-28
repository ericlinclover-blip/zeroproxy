"""Durable, explicitly confirmed network changes. No service calls under state locks.."""  # noqa: CPY001.
from __future__ import annotations

import copy
import hashlib
import json
import re
import time
import uuid

from . import config

INSTANCE = uuid.uuid4().hex
ACTIVE = {"applying", "awaiting_confirmation", "rollback_pending", "rolling_back"}
DEFAULT_TIMEOUT = 90


class ChangeBusy(RuntimeError):  # noqa: D101, N818
    pass


def active(state: dict) -> bool:
    """active。."""
    return (state.get("pending_change") or {}).get("state") in ACTIVE


def authorize_write(state: dict, path: str, method: str) -> None:
    """authorize_write。."""
    if method in {"GET", "HEAD", "OPTIONS"} or not active(state):
        return
    allowed = {"/api/login", "/api/logout", "/api/logout-all", "/api/session/handoff", "/api/routing/analyze", "/api/routing/preview", "/api/backup"}
    if (
        path in allowed
        or path.startswith("/api/changes/")
        or path.endswith("/diagnose")
        or re.fullmatch(r"/api/chain/entries/[^/]+/probe", path)
    ):
        return
    msg = "有网络变更等待确认或回滚，请先保留或撤销该变更"  # noqa: RUF001
    raise ChangeBusy(msg)


def request_keys(path: str, method: str) -> tuple[str, list[str]] | None:
    """Only explicit network mutations can opt into the confirmation protocol."""
    if method not in {"POST", "DELETE"}:
        return None
    if re.fullmatch(r"/api/nodes/[^/]+/(enabled|toggle)", path):
        return "nodes", ["nodes", "chain"]
    if path == "/api/hysteria/hopping":
        return "hopping", ["hysteria_hopping", "hysteria_ports"]
    if (
        path == "/api/chain/exit"
        or re.fullmatch(r"/api/chain/exit/grants(?:/[^/]+(?:/rotate)?)?", path)
        or re.fullmatch(r"/api/chain/entries(?:/[^/]+(?:/pair)?)?", path)
    ):
        return "chain", ["chain"]
    if path == "/api/wireguard/settings" or re.fullmatch(r"/api/wireguard/peers(?:/[^/]+(?:/rotate)?)?", path):
        return "wireguard", ["wireguard"]
    return None


def _normalize_bucket(key: str, value: object) -> object:
    """Strip non-configuration probe telemetry so probing inside the confirmation window never breaks confirm/rollback."""
    if key != "chain" or not isinstance(value, dict):
        return value
    cleaned = copy.deepcopy(value)
    for entry in cleaned.get("entries") or []:
        if isinstance(entry, dict):
            for transient in ("last_probe", "last_error", "checked_at"):
                entry.pop(transient, None)
    return cleaned


def fingerprint(state: dict, keys: list[str]) -> str:
    """fingerprint。."""
    payload = {key: _normalize_bucket(key, state.get(key)) for key in keys}
    return hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()


def begin(state: dict, before: dict, kind: str, keys: list[str], timeout: int = DEFAULT_TIMEOUT) -> str:
    """begin。."""
    if active(state):
        msg = "已有网络变更在处理，请先完成确认或回滚"  # noqa: RUF001
        raise ChangeBusy(msg)
    if not 30 <= timeout <= 300:  # noqa: PLR2004
        msg = "确认时限应在 30–300 秒之间"  # noqa: RUF001
        raise ValueError(msg)
    identity = uuid.uuid4().hex
    state["pending_change"] = {"id": identity, "kind": kind, "state": "applying", "instance": INSTANCE,
                               "created_at": time.time(), "timeout": timeout, "deadline": 0,
                               "keys": keys, "before": {key: copy.deepcopy(before.get(key)) for key in keys},
                               "target": fingerprint(state, keys), "error": ""}
    return identity


def finish(identity: str, steps: list[dict], error: str = "") -> None:
    """finish。."""
    with config.locked():
        state = config.load_state()
        pending = state.get("pending_change") or {}
        if pending.get("id") != identity or pending.get("state") != "applying":
            return
        failed_step = next((item for item in steps if not item.get("ok")), None)
        failed = error or ((failed_step.get("detail") or "应用失败") if failed_step is not None else "")
        if failed:
            pending.update(state="rollback_pending", error=failed)
        else:
            pending.update(state="awaiting_confirmation", deadline=time.time() + pending["timeout"],
                           target=fingerprint(state, pending["keys"]))
        config.save_state(state)


def view(state: dict, now: float | None = None) -> dict | None:
    """view。."""
    pending = state.get("pending_change")
    if not isinstance(pending, dict):
        return None
    now = time.time() if now is None else now
    result = {key: pending.get(key) for key in ("id", "kind", "state", "deadline", "error")}
    if pending.get("operation"):
        result["operation"] = pending["operation"]
    result["remaining"] = max(0, int((pending.get("deadline") or 0) - now))
    return result


def due(state: dict, now: float | None = None) -> bool:
    """due。."""
    pending = state.get("pending_change") or {}
    if not active(state):
        return False
    now = time.time() if now is None else now
    return (pending.get("instance") != INSTANCE or pending["state"] == "rollback_pending"
            or pending["state"] == "rolling_back"
            or (pending["state"] == "awaiting_confirmation" and now >= pending.get("deadline", 0))
            or (pending["state"] == "applying" and now - pending.get("created_at", 0) > 600))  # noqa: PLR2004


def confirm(state: dict, identity: str, now: float | None = None) -> None:
    """confirm。."""
    pending = state.get("pending_change") or {}
    if pending.get("id") != identity:
        msg = "变更不存在或已被替换"
        raise ValueError(msg)
    if pending["state"] == "confirmed":
        return
    now = time.time() if now is None else now
    if pending["state"] != "awaiting_confirmation" or now >= pending.get("deadline", 0):
        msg = "变更已超时或不再等待确认，请核对回滚结果"  # noqa: RUF001
        raise ValueError(msg)
    if fingerprint(state, pending["keys"]) != pending.get("target"):
        msg = "待确认配置发生变化，不能确认旧版本"  # noqa: RUF001
        raise ValueError(msg)
    pending.update(state="confirmed", before={}, error="")
    config.audit(state, "network_confirm", f"{identity}: 已保留临时配置",
                 detail_code="network_confirm", detail_params={"identity": identity})
