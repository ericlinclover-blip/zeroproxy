"""Wave 2-A P0 后端回归测试: P0-06 / P0-07 / P0-08。."""
from __future__ import annotations

import copy
import hashlib
import io
import time
from typing import Any

import pytest

from zeroproxy import config, core_update, router_client, services, update, wireguard
from zeroproxy.routes import maintenance


def _resign(payload: dict) -> dict:
    body = copy.deepcopy(payload)
    state = copy.deepcopy(body["state"])
    state.pop("sessions", None)
    state.pop("login_failures", None)
    body["checksum"] = hashlib.sha256(maintenance._canonical(state).encode("utf-8")).hexdigest()  # noqa: SLF001
    return body


def _make_valid_wg_key(seed: bytes) -> str:
    import base64  # noqa: PLC0415

    return base64.b64encode(hashlib.sha256(seed).digest()).decode("ascii")


def test_p0_06_wg_server_config_blocks_newline_injection_and_bad_keys() -> None:
    """wg0.conf 生成层拒绝含换行/非法的密钥, 并彻底剔除 peer.name 换行防 INI 注入。."""
    state = copy.deepcopy(config.DEFAULTS)
    priv = _make_valid_wg_key(b"srv-priv")
    pub = _make_valid_wg_key(b"peer-pub")
    state["wireguard"]["enabled"] = True
    state["wireguard"]["server_private_key"] = priv
    state["wireguard"]["peers"] = [
        {
            "id": "p1",
            "name": "alice\n[Interface]\nPostUp = id > /tmp/pwn",
            "public_key": pub,
            "address": "10.66.66.2",
            "enabled": True,
        },
    ]
    rendered = wireguard.server_config(state)
    non_comments = [line for line in rendered.splitlines() if not line.startswith("#")]
    assert sum(1 for line in non_comments if line.strip() == "[Interface]") == 1  # noqa: S101
    assert sum(1 for line in non_comments if line.strip().startswith("PostUp")) == 1  # noqa: S101
    assert not any("id > /tmp/pwn" in line for line in non_comments)  # noqa: S101

    bad_priv_state = copy.deepcopy(state)
    bad_priv_state["wireguard"]["server_private_key"] = priv + "\nPostUp = /bin/sh"
    with pytest.raises(ValueError, match="server_private_key"):
        wireguard.server_config(bad_priv_state)

    bad_pub_state = copy.deepcopy(state)
    bad_pub_state["wireguard"]["peers"][0]["public_key"] = "not-a-valid-32b-key"
    with pytest.raises(ValueError, match="public_key"):
        wireguard.server_config(bad_pub_state)


def test_p0_06_restore_rejects_malicious_wg0_and_extended_fields(
    client: Any, configured: Any,  # noqa: ANN401, ARG001
) -> None:
    """备份恢复必须拒绝恶意 wg0 注入备份, 以及非法 reality/hysteria_masquerade/xhttp/chain 字段。."""
    exported = client.post("/api/backup").json()

    evil_wg = copy.deepcopy(exported)
    evil_wg["state"]["wireguard"]["enabled"] = True
    evil_wg["state"]["wireguard"]["server_private_key"] = _make_valid_wg_key(b"srv1")
    evil_wg["state"]["wireguard"]["server_public_key"] = _make_valid_wg_key(b"srv2")
    evil_wg["state"]["wireguard"]["peers"] = [{
        "id": "p1",
        "name": "evil\n[Interface]\nPostUp = /tmp/exploit.sh",
        "public_key": _make_valid_wg_key(b"p1"),
        "address": "10.66.66.2",
        "enabled": True,
    }]
    res = client.post("/api/restore", json=_resign(evil_wg))
    assert res.status_code == 400 and "换行" in res.json()["error"]  # noqa: PLR2004, PT018, S101

    evil_key = copy.deepcopy(evil_wg)
    evil_key["state"]["wireguard"]["peers"][0]["name"] = "clean"
    evil_key["state"]["wireguard"]["server_private_key"] = "short_key"
    res2 = client.post("/api/restore", json=_resign(evil_key))
    assert res2.status_code == 400  # noqa: PLR2004, S101

    evil_xhttp = copy.deepcopy(exported)
    evil_xhttp["state"]["xhttp"]["path"] = "/xhttp;\n return 200;"
    res3 = client.post("/api/restore", json=_resign(evil_xhttp))
    assert res3.status_code == 400 and "xhttp.path" in res3.json()["error"]  # noqa: PLR2004, PT018, S101

    evil_masq = copy.deepcopy(exported)
    evil_masq["state"]["hysteria_masquerade"]["url"] = "javascript:alert(1)\nfoo"
    res4 = client.post("/api/restore", json=_resign(evil_masq))
    assert res4.status_code == 400 and "hysteria_masquerade" in res4.json()["error"]  # noqa: PLR2004, PT018, S101

    evil_reality = copy.deepcopy(exported)
    evil_reality["state"]["reality"]["dest"] = "bad host\n:443"
    res5 = client.post("/api/restore", json=_resign(evil_reality))
    assert res5.status_code == 400 and "reality.dest" in res5.json()["error"]  # noqa: PLR2004, PT018, S101

    evil_chain = copy.deepcopy(exported)
    evil_chain["state"]["chain"]["entries"] = [{"id": "c1", "host": "bad host;\n", "local_port": 9001}]
    res6 = client.post("/api/restore", json=_resign(evil_chain))
    assert res6.status_code == 400 and "chain.entries" in res6.json()["error"]  # noqa: PLR2004, PT018, S101


def test_p0_07_agent_bin_blocks_unconfigured_and_non_release_arch(
    tmp_path: Any, monkeypatch: Any, client: Any,  # noqa: ANN401
) -> None:
    """未初始化拒绝触发拉取(409); 已初始化但非 RELEASE_ARCHES 不触上游直接 404。."""
    empty = tmp_path / "dist"
    empty.mkdir()
    monkeypatch.setattr(router_client, "agent_dir", lambda: str(empty))
    calls: list[str] = []

    def fake_dl(url: str, _dest: str) -> bool:
        calls.append(url)
        return False

    monkeypatch.setattr(router_client, "_zpcore_download", fake_dl)

    r_unconf = client.get("/c/agent/bin/arm64")
    assert r_unconf.status_code == 409  # noqa: PLR2004, S101
    assert calls == []  # noqa: S101

    with config.locked():
        st = config.load_state()
        st["configured"] = True
        config.save_state(st)
    non_release = next(a for a in router_client.ARCHES if a not in router_client.RELEASE_ARCHES)
    r_nr = client.get(f"/c/agent/bin/{non_release}")
    assert r_nr.status_code == 404  # noqa: PLR2004, S101
    assert calls == []  # noqa: S101


def test_p0_07_agent_bin_async_503_and_negative_cache_backoff(
    tmp_path: Any, monkeypatch: Any, client: Any, configured: Any,  # noqa: ANN401, ARG001
) -> None:
    """冷请求立刻 503 Retry-After (不阻塞); 失败后进入 60-300s 负缓存不再重复打上游。."""
    empty = tmp_path / "dist"
    empty.mkdir()
    monkeypatch.setattr(router_client, "agent_dir", lambda: str(empty))
    fetch_calls: list[str] = []

    def slow_fail(arch: str) -> bool:
        fetch_calls.append(arch)
        time.sleep(0.05)
        return False

    monkeypatch.setattr(router_client, "_zpcore_fetch", slow_fail)

    r1 = client.get("/c/agent/bin/arm64")
    assert r1.status_code == 503  # noqa: PLR2004, S101
    assert int(r1.headers.get("retry-after", "0")) >= 1  # noqa: S101

    deadline = time.time() + 2.0
    r_after = r1
    while time.time() < deadline and r_after.status_code == 503:  # noqa: PLR2004
        time.sleep(0.02)
        r_after = client.get("/c/agent/bin/arm64")

    assert r_after.status_code == 404  # noqa: PLR2004, S101
    retry_after = int(r_after.headers.get("retry-after", "0"))
    assert 1 <= retry_after <= router_client.AGENT_RETRY_MAX  # noqa: S101
    for _ in range(5):
        r_cached_err = client.get("/c/agent/bin/arm64")
        assert r_cached_err.status_code == 404  # noqa: PLR2004, S101
    assert len(fetch_calls) == 1  # noqa: S101


def test_p0_07_zpcore_download_enforces_32mib_cap(
    tmp_path: Any, monkeypatch: Any,  # noqa: ANN401
) -> None:
    """下载超过 AGENT_MAX_BYTES 硬上限时立即中止拒收。."""
    monkeypatch.setattr(router_client, "AGENT_MAX_BYTES", 512 * 1024)

    class _OversizeResp:
        def __init__(self) -> None:
            self._left = 1024 * 1024
            self._first = True

        def read(self, n: int = 262144) -> bytes:
            if self._left <= 0:
                return b""
            take = min(n, self._left)
            self._left -= take
            if self._first:
                self._first = False
                return b"\x1f\x8b" + b"A" * (take - 2)
            return b"A" * take

        def __enter__(self) -> _OversizeResp:  # noqa: PYI034
            return self

        def __exit__(self, *args: object) -> None:
            return None

    monkeypatch.setattr(
        router_client.urllib.request, "urlopen", lambda req, timeout=0: _OversizeResp(),  # noqa: ARG005
    )
    dest = str(tmp_path / "oversize.gz")
    assert router_client._zpcore_download("https://example.invalid/big.gz", dest) is False  # noqa: S101, SLF001


def test_p0_08_core_update_refuses_mirror_only_digest_fail_closed(monkeypatch: Any) -> None:  # noqa: ANN401
    """api.github.com 与直连 github.com 都不可达、仅第三方反代返回摘要时必须 fail-closed 拒绝。."""
    monkeypatch.setattr(core_update.platform, "machine", lambda: "x86_64")
    fake_digest = "f" * 64
    requested: list[str] = []

    class _LenResp(io.BytesIO):
        headers = {"Content-Length": "1024"}  # noqa: RUF012

    def fake_request(url: str, timeout: int) -> Any:  # noqa: ANN401, ARG001
        requested.append(url)
        if url.startswith("https://api.github.com/"):
            msg = "api blocked"
            raise OSError(msg)
        if url.startswith("https://github.com/"):
            msg = "direct github blocked"
            raise OSError(msg)
        if url.endswith(".dgst"):
            return io.BytesIO(f"SHA2-256= {fake_digest}\n".encode())
        return _LenResp(b"")

    monkeypatch.setattr(core_update, "_request", fake_request)
    monkeypatch.setattr(
        core_update,
        "_redirect_location",
        lambda url, timeout: "https://github.com/XTLS/Xray-core/releases/tag/v26.11.9",  # noqa: ARG005
    )

    with pytest.raises(ValueError, match="第三方镜像"):
        core_update._release("xray")  # noqa: SLF001
    assert not any(url.startswith("https://github.i3.pub/") and url.endswith(".dgst") for url in requested)  # noqa: S101


def test_p0_08_core_update_run_rejects_unanchored_release(
    home: Any, monkeypatch: Any,  # noqa: ANN401
) -> None:
    """core_update.run() 二次兜底: 若 release 缺少官方独立锚点标记则拒绝下载安装。."""
    binary = home / "hysteria-bin"
    binary.write_bytes(b"old")
    job = {
        "state": "queued", "core_name": "hysteria2", "from": "2.13.0", "to": "2.14.0",
        "job_id": "99", "rolled_back": False, "steps": [],
    }
    update._write_status(job)  # noqa: SLF001
    monkeypatch.setattr(core_update, "_binary", lambda _: binary)
    monkeypatch.setattr(core_update, "_release", lambda *_: {
        "version": "2.14.0", "digest": "a" * 64, "size": 10, "digest_source": "mirror", "url": "https://example.invalid/x",
    })
    dl_called = False

    def fail_if_called(*_args: Any) -> None:  # noqa: ANN401
        nonlocal dl_called
        dl_called = True

    monkeypatch.setattr(core_update, "_download", fail_if_called)
    monkeypatch.setattr(services, "is_prod", lambda: True)
    assert core_update.run("hysteria2", "2.14.0", "99") is False  # noqa: S101
    assert dl_called is False  # noqa: S101
    status = update._read_status()  # noqa: SLF001
    assert status["state"] == "failed" and "锚点" in status["message"]  # noqa: PT018, S101
