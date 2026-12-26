import hashlib  # noqa: D100, I001
import io
import json
from pathlib import Path

import pytest

from zeroproxy import config, core_update, services, update
from typing import Any


def test_check_uses_architecture_and_official_digest(monkeypatch: Any) -> Any:  # noqa: ANN401
    """test_check_uses_architecture_and_official_digest。."""
    digest = "1" * 64
    release = {"tag_name": "app/v2.14.0", "assets": [
        {"name": "hysteria-linux-amd64", "digest": "sha256:" + digest, "size": 6},
        {"name": "hysteria-linux-arm64", "digest": "", "size": 5},
    ]}
    monkeypatch.setattr(core_update.platform, "machine", lambda: "x86_64")
    requested = []

    def response(url: Any, timeout: Any) -> Any:  # noqa: ANN401, ARG001
        """response。."""
        requested.append(url)
        return io.BytesIO(json.dumps(release).encode())

    monkeypatch.setattr(core_update, "_request", response)
    result = core_update._release("hysteria2", "2.14.0")  # noqa: SLF001
    assert result["digest"] == digest  # noqa: S101
    assert result["url"].endswith("/app/v2.14.0/hysteria-linux-amd64")  # noqa: S101
    assert requested[0].endswith("/releases/tags/app/v2.14.0")  # noqa: S101
    with pytest.raises(ValueError, match="版本不一致"):
        core_update._release("hysteria2", "2.14.1")  # noqa: SLF001


def test_release_api_stays_direct_and_download_tries_mirrors_in_order(monkeypatch: Any, tmp_path: Any) -> Any:  # noqa: ANN401
    """发行 API 只直连; 包下载直连 github.com 优先, 失败再按反代顺序回退 (P0-08)。."""
    digest = "a" * 64
    release = {"tag_name": "v26.11.9", "assets": [
        {"name": "Xray-linux-64.zip", "digest": "sha256:" + digest, "size": 4},
    ]}
    monkeypatch.setattr(core_update.platform, "machine", lambda: "x86_64")
    requested: list[str] = []

    def response(url: Any, timeout: Any) -> Any:  # noqa: ANN401, ARG001
        """response。."""
        requested.append(url)
        if "api.github.com" in url:
            return io.BytesIO(json.dumps(release).encode())
        if url.startswith("https://github.com/"):
            msg = "direct down"
            raise OSError(msg)
        return io.BytesIO(b"pack")

    monkeypatch.setattr(core_update, "_request", response)
    info = core_update._release("xray", "26.11.9")  # noqa: SLF001
    assert requested == ["https://api.github.com/repos/XTLS/Xray-core/releases/tags/v26.11.9"]  # noqa: S101
    assert info["url"] == "https://github.com/XTLS/Xray-core/releases/download/v26.11.9/Xray-linux-64.zip"  # noqa: S101
    assert info["digest_source"] == "api"  # noqa: S101
    dest = tmp_path / "asset"
    payload = b"pack"
    info = {**info, "size": len(payload), "digest": hashlib.sha256(payload).hexdigest()}
    core_update._download(info, dest)  # noqa: SLF001
    assert dest.read_bytes() == payload  # noqa: S101
    assert requested[1] == info["url"]  # noqa: S101
    assert requested[2].startswith("https://github.i3.pub/https://github.com/")  # noqa: S101


def test_release_falls_back_to_direct_github_pages_when_api_is_down(monkeypatch: Any) -> Any:  # noqa: ANN401
    """API 直连失败时可回退直连 github.com 获取摘要; 仅反代可达时必须 fail-closed 拒绝 (P0-08)。."""
    monkeypatch.setattr(core_update.platform, "machine", lambda: "x86_64")
    digest = "b" * 64
    seen: list[str] = []

    class _Resp(io.BytesIO):
        headers = {"Content-Length": "12"}  # noqa: RUF012

    def response(url: Any, timeout: Any) -> Any:  # noqa: ANN401, ARG001
        """response。."""
        seen.append(url)
        if "api.github.com" in url:
            msg = "api blocked"
            raise OSError(msg)
        if url.startswith("https://github.com/") and url.endswith(".dgst"):
            return io.BytesIO(f"SHA2-256= {digest}\n".encode())
        return _Resp(b"")

    monkeypatch.setattr(core_update, "_request", response)
    monkeypatch.setattr(
        core_update, "_redirect_location",
        lambda url, timeout: "https://github.com/XTLS/Xray-core/releases/tag/v26.11.9",  # noqa: ARG005
    )
    info = core_update._release("xray")  # noqa: SLF001
    assert info["version"] == "26.11.9" and info["digest"] == digest and info["size"] == 12  # noqa: PLR2004, PT018, S101
    assert info["digest_source"] == "direct"  # noqa: S101
    assert any(url.startswith("https://github.com/") and url.endswith(".dgst") for url in seen)  # noqa: S101
    assert not any(url.startswith("https://github.i3.pub/") and url.endswith(".dgst") for url in seen)  # noqa: S101


def test_checksum_rejects_wrong_payload(monkeypatch: Any, tmp_path: Any) -> Any:  # noqa: ANN401
    """test_checksum_rejects_wrong_payload。."""
    payload = b"upstream"
    monkeypatch.setattr(core_update, "_request", lambda *_: io.BytesIO(payload))
    metadata = {"url": "test", "size": len(payload), "digest": hashlib.sha256(payload).hexdigest()}
    dest = tmp_path / "asset"
    core_update._download(metadata, dest)  # noqa: SLF001
    assert dest.read_bytes() == payload  # noqa: S101
    with pytest.raises(ValueError, match="SHA-256"):
        core_update._download({**metadata, "digest": "0" * 64}, dest)  # noqa: SLF001


def test_core_routes_require_auth_and_validation(client: Any, configured: Any) -> Any:  # noqa: ANN401, ARG001
    """test_core_routes_require_auth_and_validation。."""
    assert client.post("/api/update/cores", json={"core": "nginx", "version": "1.2.3"}).status_code == 409  # noqa: PLR2004, S101
    client.post("/api/logout")
    assert client.get("/api/update/cores").status_code == 401  # noqa: PLR2004, S101
    assert client.post("/api/update/cores", json={"core": "xray", "version": "26.11.9"}).status_code == 401  # noqa: PLR2004, S101


def test_core_queue_and_panel_update_are_mutually_exclusive(client: Any, configured: Any, monkeypatch: Any, tmp_path: Any) -> Any:  # noqa: ANN401, ARG001
    """test_core_queue_and_panel_update_are_mutually_exclusive。."""
    calls = []
    monkeypatch.setattr(services, "is_prod", lambda: True)
    monkeypatch.setattr(services, "service_version", lambda _: "Xray 26.7.28 (build metadata)")
    monkeypatch.setattr(core_update, "_managed", lambda _: True)
    monkeypatch.setattr(core_update.shutil, "which", lambda _: "/bin/systemd-run")
    monkeypatch.setattr(services, "run", lambda cmd, **_: (calls.append(cmd) is None, ""))
    Path(config.paths()["upgrade_script"]).touch()
    assert client.post("/api/update/cores", json={"core": "xray", "version": "26.7.28"}).status_code == 409  # noqa: PLR2004, S101
    assert client.post("/api/update/cores", json={"core": "xray", "version": "26.11.9"}).status_code == 200  # noqa: PLR2004, S101
    job = update._read_status()  # noqa: SLF001
    assert job["core_name"] == "xray" and job["from"] == "26.7.28"  # noqa: PT018, S101
    assert calls[0][-3:] == ["xray", "26.11.9", job["job_id"]]  # noqa: S101
    assert client.post("/api/update", json={}).status_code == 409  # noqa: PLR2004, S101
    assert client.post("/api/hysteria/hopping").status_code == 409  # noqa: PLR2004, S101
    assert len(calls) == 1  # noqa: S101


@pytest.mark.parametrize("fail_new", [False, True])
def test_upgrade_replaces_selected_binary_and_restores_old_service_on_failure(home: Any, monkeypatch: Any, fail_new: Any) -> Any:  # noqa: ANN401
    """test_upgrade_replaces_selected_binary_and_restores_old_service_on_failure。."""
    binary = home / "hysteria-bin"
    binary.write_bytes(b"old")
    other = home / "xray"
    other.write_bytes(b"untouched")
    core = "hysteria2"
    version = "2.14.0"
    job = {"state": "queued", "core_name": core, "from": "2.13.0", "to": version,
           "job_id": "11", "rolled_back": False, "steps": []}
    update._write_status(job)  # noqa: SLF001
    monkeypatch.setattr(core_update, "_binary", lambda _: binary)
    monkeypatch.setattr(core_update, "_managed", lambda _: True)
    monkeypatch.setattr(core_update, "_running_binary", lambda *args: True)  # noqa: ARG005
    monkeypatch.setattr(core_update, "_release", lambda *_: {"digest": "a" * 64, "digest_source": "api"})
    monkeypatch.setattr(core_update, "_download", lambda _, dest: dest.write_bytes(b"new"))
    monkeypatch.setattr(services, "run", lambda cmd, **_: (
        True, "Version: v2.13.0" if Path(cmd[0]).read_bytes() == b"old" else "Version: v2.14.0",
    ))
    monkeypatch.setattr(core_update.shutil, "which", lambda name: f"/usr/bin/{name}")
    listen_config = Path(config.paths()["hysteria_config"])
    listen_config.parent.mkdir(parents=True, exist_ok=True)
    listen_config.write_text('listen: "0.0.0.0:30001,31001,32001"')
    restarted = []

    def restart(key: Any, target: Any, expected: Any) -> Any:  # noqa: ANN401
        """restart。."""
        assert key == core  # noqa: S101
        assert expected == {("udp", 30001)}  # noqa: S101
        restarted.append(target.read_bytes())
        if restarted[-1] == b"new" and fail_new:
            msg = "new binary missing 30001/udp"
            raise RuntimeError(msg)
        return "已核对目标进程和 1 个配置监听"

    monkeypatch.setattr(core_update, "_restart_and_verify", restart)
    assert not core_update.run(core, version, "stale-job")  # noqa: S101
    assert core_update.run(core, version, "11") is not fail_new  # noqa: S101
    result = update._read_status()  # noqa: SLF001
    assert result["state"] == ("failed" if fail_new else "success")  # noqa: S101
    assert result["rolled_back"] is fail_new  # noqa: S101
    assert any(step["name"] == "回滚验收" and step["ok"] for step in result["steps"]) is fail_new  # noqa: S101
    assert restarted == ([b"new", b"old"] if fail_new else [b"new"])  # noqa: S101
    assert binary.read_bytes() == (b"old" if fail_new else b"new")  # noqa: S101
    assert other.read_bytes() == b"untouched"  # noqa: S101

def test_listener_verification_requires_right_protocol_and_service_pid(monkeypatch: Any) -> Any:  # noqa: ANN401
    """test_listener_verification_requires_right_protocol_and_service_pid。."""
    output = ('udp UNCONN 0 0 [::]:30001 [::]:* users:(("hysteria",pid=712,fd=3))\n'
              'tcp LISTEN 0 128 0.0.0.0:8443 0.0.0.0:* users:(("other",pid=7120,fd=4))')
    monkeypatch.setattr(services, "run", lambda cmd, **_: (True, "712" if cmd[0] == "systemctl" else output))
    assert core_update._missing_listeners("hysteria2", {("udp", 30001), ("tcp", 30001), ("tcp", 8443)}) == {  # noqa: S101, SLF001
        ("tcp", 30001), ("tcp", 8443),
    }
