"""ZeroProxy for Windows 客户端分发与心跳 os 分派回归测试。."""
from __future__ import annotations

from typing import Any

from conftest import PASSWORD, USERNAME

_FAKE_EXE = b"MZ" + b"9" * 4096


def _login(client: Any) -> None:  # noqa: ANN401
    res = client.post("/api/login", json={"username": USERNAME, "password": PASSWORD})
    assert res.status_code == 200, res.text  # noqa: PLR2004, S101


def _pair_windows(client: Any, os_value: str = "Windows 11") -> dict[str, Any]:  # noqa: ANN401
    """登录 + 生成配对码 + 以 desktop/Windows 身份配对, 返回注册结果。."""
    _login(client)
    pair = client.post("/api/devices/pair", json={"label": "WinPC"}).json()
    reg = client.post(
        "/c/pair",
        json={
            "code": pair["code"],
            "kind": "desktop",
            "hostname": "WinPC",
            "arch": "amd64",
            "os": os_value,
            "version": "1.0.0",
        },
    ).json()
    assert reg.get("secret"), reg  # noqa: S101
    return reg


def test_windows_heartbeat_gets_windows_app_not_mac_app(client: Any, configured: Any) -> None:  # noqa: ANN401, ARG001
    """Windows os 的 desktop 心跳拿 windows_app 更新提示, 且不再附带 mac_app。."""
    from zeroproxy import __windows_app_version__  # noqa: PLC0415

    reg = _pair_windows(client)
    headers = {"Authorization": f"Bearer {reg['secret']}"}
    hb = client.post(
        "/c/report",
        headers=headers,
        json={"device": reg["id"], "actual": False, "version": "1.0.0", "os": "Windows 11", "arch": "amd64"},
    )
    assert hb.status_code == 200, hb.text  # noqa: PLR2004, S101
    body = hb.json()
    assert body["windows_app"]["version"] == __windows_app_version__  # noqa: S101
    assert body["windows_app"]["download_path"] == "/c/windows/app/download"  # noqa: S101
    assert "mac_app" not in body  # noqa: S101


def test_mac_os_heartbeat_still_gets_mac_app(client: Any, configured: Any) -> None:  # noqa: ANN401, ARG001
    """分派不误伤: macOS 设备心跳仍拿 mac_app, 不拿 windows_app。."""
    from zeroproxy import __mac_app_version__  # noqa: PLC0415

    reg = _pair_windows(client, os_value="macOS 15")
    headers = {"Authorization": f"Bearer {reg['secret']}"}
    hb = client.post("/c/report", headers=headers, json={"device": reg["id"], "actual": False, "version": "1.3.10"})
    assert hb.status_code == 200, hb.text  # noqa: PLR2004, S101
    body = hb.json()
    assert body["mac_app"]["version"] == __mac_app_version__  # noqa: S101
    assert "windows_app" not in body  # noqa: S101


def test_windows_app_latest_and_download_enforce_device_bearer(client: Any, configured: Any, tmp_path: Any, monkeypatch: Any) -> None:  # noqa: ANN401, ARG001
    """/c/windows/app/latest 与 /download 走设备 Bearer 鉴权; 无安装包时诚实 404。."""
    from zeroproxy import __windows_app_version__  # noqa: PLC0415
    from zeroproxy.routes import clients as clients_route  # noqa: PLC0415

    reg = _pair_windows(client)
    headers = {"Authorization": f"Bearer {reg['secret']}"}

    latest = client.get(f"/c/windows/app/latest?device={reg['id']}", headers=headers)
    assert latest.status_code == 200, latest.text  # noqa: PLR2004, S101
    assert latest.json()["version"] == __windows_app_version__  # noqa: S101
    assert latest.json()["download_path"] == "/c/windows/app/download"  # noqa: S101
    assert client.get(f"/c/windows/app/latest?device={reg['id']}", headers={"Authorization": "Bearer wrong"}).status_code == 403  # noqa: PLR2004, S101

    # 未就绪 → 诚实 404 (不 500)
    monkeypatch.setattr(clients_route, "_resolve_windows_app_archive", lambda: None)
    assert client.get(f"/c/windows/app/download?device={reg['id']}", headers=headers).status_code == 404  # noqa: PLR2004, S101

    # 就绪 → 200 + PE 内容
    fake_exe = tmp_path / "ZeroProxy-windows-x64.exe"
    fake_exe.write_bytes(_FAKE_EXE)
    monkeypatch.setattr(clients_route, "_resolve_windows_app_archive", lambda: fake_exe)
    dl = client.get(f"/c/windows/app/download?device={reg['id']}", headers=headers)
    assert dl.status_code == 200, dl.text  # noqa: PLR2004, S101
    assert dl.content.startswith(b"MZ")  # noqa: S101
    assert "ZeroProxy-windows-x64.exe" in dl.headers.get("content-disposition", "")  # noqa: S101
    assert client.get(f"/c/windows/app/download?device={reg['id']}", headers={"Authorization": "Bearer wrong"}).status_code == 403  # noqa: PLR2004, S101


def test_windows_app_download_endpoint_requires_login(client: Any, configured: Any, tmp_path: Any, monkeypatch: Any) -> None:  # noqa: ANN401, ARG001
    """GET /api/windows-app/download 未登录 401; 登录后流式返回 exe。."""
    from zeroproxy.routes import clients as clients_route  # noqa: PLC0415

    client.post("/api/logout")
    assert client.get("/api/windows-app/download").status_code == 401  # noqa: PLR2004, S101

    _login(client)
    fake_exe = tmp_path / "ZeroProxy-windows-x64.exe"
    fake_exe.write_bytes(_FAKE_EXE)
    monkeypatch.setattr(clients_route, "_resolve_windows_app_archive", lambda: fake_exe)

    res = client.get("/api/windows-app/download")
    assert res.status_code == 200, res.text  # noqa: PLR2004, S101
    assert res.headers.get("content-type", "").startswith("application/vnd.microsoft.portable-executable")  # noqa: S101
    assert "ZeroProxy-windows-x64.exe" in res.headers.get("content-disposition", "")  # noqa: S101
    assert res.content.startswith(b"MZ")  # noqa: S101


def test_valid_archive_accepts_pe_magic(tmp_path: Any) -> None:  # noqa: ANN401
    """魔数校验: exe 只认 MZ 头; 非 PE 内容与过小文件判无效。."""
    from zeroproxy.routes import clients as clients_route  # noqa: PLC0415

    good = tmp_path / "ok.exe"
    good.write_bytes(_FAKE_EXE)
    assert clients_route._valid_archive(good, "exe")  # noqa: S101, SLF001

    bad_magic = tmp_path / "bad.exe"
    bad_magic.write_bytes(b"PK\x03\x04" + b"0" * 4096)
    assert not clients_route._valid_archive(bad_magic, "exe")  # noqa: S101, SLF001

    tiny = tmp_path / "tiny.exe"
    tiny.write_bytes(b"MZ")
    assert not clients_route._valid_archive(tiny, "exe")  # noqa: S101, SLF001

    assert not clients_route._valid_archive(tmp_path / "missing.exe", "exe")  # noqa: S101, SLF001


def test_long_os_is_truncated_and_still_dispatches_windows(client: Any, configured: Any) -> None:  # noqa: ANN401, ARG001
    """审查缺口: os 超 64 字符被截断, 且前缀判据截断后仍成立 (分派不误判回 mac_app)。."""
    from zeroproxy import __windows_app_version__  # noqa: PLC0415

    long_os = "Windows 11 (build 26100.4652 " + "x" * 80  # > 64 字符
    reg = _pair_windows(client, os_value=long_os)
    headers = {"Authorization": f"Bearer {reg['secret']}"}
    hb = client.post(
        "/c/report",
        headers=headers,
        json={"device": reg["id"], "actual": False, "version": "1.0.0", "os": long_os, "arch": "amd64"},
    )
    assert hb.status_code == 200, hb.text  # noqa: PLR2004, S101
    # 截断后仍以 "Windows" 开头 → 分派照旧
    assert hb.json()["windows_app"]["version"] == __windows_app_version__  # noqa: S101

    # 落盘值被截到 64
    devices = client.get("/api/devices").json()["devices"]["items"]
    dev = next(d for d in devices if d["id"] == reg["id"])
    assert len(dev["os"]) == 64  # noqa: PLR2004, S101
    assert dev["os"].startswith("Windows")  # noqa: S101
