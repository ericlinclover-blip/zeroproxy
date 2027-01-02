"""发布制品上传守卫 (方案 A 第 1 步 + Wave A): scripts/release.py 的纯函数被测试钉住..。.

根因: 制品出 git 之后, 面板惰性拉取 (router_client._zpcore_fetch) 的唯一上游就是
GitHub Release 资产 —— 上传侧是 release.py 的 step_assets。它漏传或传错文件, 面板
首次装机就拉不到, 而失败形态是静默的 (候选地址全 404 → 降级走原来的界面路径)。
本文件钉: 版本解析 (与 version.json 的 agent 锚点一致)、制品发现 (按当前 agent
版本过滤; 另收 macos/dist dmg/zip + windows exe + 根 SHA256SUMS)、幂等上传流
(假 runner 钉 gh 调用序列: view → 缺则 create → upload --clobber)、Ed25519 签名
manifest.json 上传 (私钥缺失跳过签名 + 告警, 不阻断发版)、缺失资产只告警不阻塞。
"""
from __future__ import annotations

import base64
import importlib.util
import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey


def _load_release_module() -> Any:  # noqa: ANN401
    """按路径加载 scripts/release.py (scripts 不是包, 不能 import)。."""
    from zeroproxy import router_client  # noqa: PLC0415

    repo = Path(router_client.__file__).resolve().parents[2]
    script = repo / "scripts" / "release.py"
    spec = importlib.util.spec_from_file_location("release_script", str(script))
    assert spec is not None  # noqa: S101
    assert spec.loader is not None  # noqa: S101
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _FakeGh:
    """记录 gh 调用参数并返回成功; fail_call 指定的那类调用返回失败。.

    fail_call 可以是单个前缀 ("gh","release","create") 或多个前缀的元组 ——
    「view 失败且 create 也失败」这类组合注入用后者。
    """

    def __init__(self, fail_call: tuple[str, ...] | tuple[tuple[str, ...], ...] | None = None) -> None:
        self.calls: list[list[str]] = []
        if fail_call is None:
            self._fail: tuple[tuple[str, ...], ...] = ()
        elif isinstance(fail_call[0], tuple):
            self._fail = fail_call
        else:
            self._fail = (fail_call,)

    def __call__(self, args: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:  # noqa: ARG002, ANN401
        self.calls.append(list(args))
        if any(tuple(args[:3]) == f for f in self._fail):
            return subprocess.CompletedProcess(args=args, returncode=1, stdout="", stderr="boom")
        return subprocess.CompletedProcess(args=args, returncode=0, stdout="", stderr="")


def _make_assets(dist: Path, arches: list[str], agent_version: str) -> list[Path]:
    """在 dist 下造出各档的假制品 (gzip 魔数开头, 内容无所谓)。."""
    made = []
    for arch in arches:
        p = dist / f"zpcore-{arch}-{agent_version}.gz"
        p.write_bytes(b"\x1f\x8b" + arch.encode())
        made.append(p)
    return sorted(made)


def _isolate(module: Any, tmp_path: Path, monkeypatch: Any) -> None:  # noqa: ANN401
    """把 release.py 的资产/私钥路径全部指到 tmp (空目录/不存在的文件), 测试不出网不碰真私钥。."""
    empty = tmp_path / "empty"
    empty.mkdir(exist_ok=True)
    monkeypatch.setattr(module, "MAC_DIST", empty / "mac")
    monkeypatch.setattr(module, "WINDOWS_DIST", empty / "win")
    monkeypatch.setattr(module, "ANDROID_DIST", empty / "android")
    monkeypatch.setattr(module, "MANIFEST", empty / "SHA256SUMS")
    monkeypatch.setattr(module, "SIGNING_KEY", empty / "no-key.pem")


def _make_tmp_key(tmp_path: Path) -> tuple[Path, Ed25519PrivateKey]:
    """造一把临时 Ed25519 私钥 (PEM) 用于真签名测试。."""
    private = Ed25519PrivateKey.generate()
    pem = private.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    key = tmp_path / "tmp-release-key.pem"
    key.write_bytes(pem)
    key.chmod(0o600)
    return key, private


def _pubkey_b64(private: Ed25519PrivateKey) -> str:
    return base64.b64encode(private.public_key().public_bytes(
        serialization.Encoding.Raw, serialization.PublicFormat.Raw)).decode()


def test_read_agent_version_matches_version_json_anchor() -> None:
    """read_agent_version() 必须与 version.json 的 agent 锚点一致 (漂移当场红)。."""
    module = _load_release_module()
    agent = module.read_agent_version()
    versions = json.loads(module.VERSION_JSON.read_text(encoding="utf-8"))
    assert agent == versions["agent"]  # noqa: S101


def test_find_agent_assets_filters_out_other_versions(tmp_path: Path) -> None:
    """制品发现: 只认当前 agent 版本的六档, 旧版本制品与杂项不进上传清单。."""
    from zeroproxy import router_client  # noqa: PLC0415

    module = _load_release_module()
    arches = list(router_client.ARCHES)
    made = _make_assets(tmp_path, arches, "9.9.9")
    (tmp_path / "zpcore-arm64-1.0.0.gz").write_bytes(b"\x1f\x8b stale")  # 旧版本
    (tmp_path / "SHA256SUMS").write_text("x  y\n", encoding="utf-8")  # 清单不是制品
    (tmp_path / "notes.txt").write_text("x", encoding="utf-8")

    found = module.find_agent_assets("9.9.9", dist=tmp_path)
    assert found == made  # noqa: S101
    assert len(found) == len(arches)  # noqa: S101
    assert module.find_agent_assets("8.8.8", dist=tmp_path) == []  # noqa: S101


def test_find_mac_assets_picks_only_dmg_and_zip(tmp_path: Path) -> None:
    """macos/dist 只认 ZeroProxy-macOS-*.dmg/.zip; 目录不存在/杂项不算。."""
    module = _load_release_module()
    assert module.find_mac_assets(tmp_path / "missing") == []  # noqa: S101
    (tmp_path / "ZeroProxy-macOS-arm64.dmg").write_bytes(b"koly")
    (tmp_path / "ZeroProxy-macOS-arm64.zip").write_bytes(b"PK\x03\x04")
    (tmp_path / "ZeroProxy.app").mkdir()
    (tmp_path / "notes.txt").write_text("x", encoding="utf-8")
    names = [p.name for p in module.find_mac_assets(tmp_path)]
    assert names == ["ZeroProxy-macOS-arm64.dmg", "ZeroProxy-macOS-arm64.zip"]  # noqa: S101


def test_collect_release_assets_includes_mac_windows_android_and_sha256sums(tmp_path: Path) -> None:
    """资产收集: zpcore + mac dmg/zip + windows exe + android APK + 根 SHA256SUMS 一并进清单。."""
    module = _load_release_module()
    agent = module.read_agent_version()
    agent_dist = tmp_path / "agent"
    agent_dist.mkdir()
    _make_assets(agent_dist, ["arm64", "amd64"], agent)
    mac_dist = tmp_path / "mac"
    mac_dist.mkdir()
    (mac_dist / "ZeroProxy-macOS-arm64.dmg").write_bytes(b"dmg")
    (mac_dist / "ZeroProxy-macOS-arm64.zip").write_bytes(b"zip")
    win_dist = tmp_path / "win"
    win_dist.mkdir()
    (win_dist / module.WINDOWS_APP_NAME).write_bytes(b"MZ")
    android_dist = tmp_path / "android"
    android_dist.mkdir()
    (android_dist / module.ANDROID_APP_NAME).write_bytes(b"PK\x03\x04" + b"apk")
    sums = tmp_path / "SHA256SUMS"
    sums.write_text("abc  x\n", encoding="utf-8")

    assets, warnings = module.collect_release_assets(
        agent, agent_dist=agent_dist, mac_dist=mac_dist, windows_dist=win_dist,
        android_dist=android_dist, sha256sums=sums)
    names = {p.name for p in assets}
    assert {"ZeroProxy-macOS-arm64.dmg", "ZeroProxy-macOS-arm64.zip",  # noqa: S101
            module.WINDOWS_APP_NAME, module.ANDROID_APP_NAME, "SHA256SUMS"} <= names
    assert warnings == []  # noqa: S101

    empty_assets, warns = module.collect_release_assets(
        agent, agent_dist=tmp_path / "none", mac_dist=tmp_path / "none",
        windows_dist=tmp_path / "none", android_dist=tmp_path / "none",
        sha256sums=tmp_path / "none-sums")
    assert empty_assets == []  # noqa: S101
    joined = " ".join(warns)
    assert "zpcore" in joined and "Windows" in joined  # noqa: PT018, S101


def test_step_assets_uploads_all_six_when_release_exists(tmp_path: Path, monkeypatch: Any) -> None:  # noqa: ANN401
    """Release 已存在: 不 create, 直接 upload --clobber, 六份一个不能少 (无钥匙不签名)。."""
    from zeroproxy import router_client  # noqa: PLC0415

    module = _load_release_module()
    arches = list(router_client.ARCHES)
    agent = module.read_agent_version()
    _make_assets(tmp_path, arches, agent)
    monkeypatch.setattr(module, "AGENT_DIST", tmp_path)
    _isolate(module, tmp_path, monkeypatch)
    gh = _FakeGh()
    ok = module.step_assets("5.4.3", runner=gh)

    assert ok is True  # noqa: S101
    assert len(gh.calls) == 2  # noqa: PLR2004, S101
    view, upload = gh.calls
    assert view == ["gh", "release", "view", "v5.4.3"]  # noqa: S101
    assert upload[:3] == ["gh", "release", "upload"]  # noqa: S101
    assert upload[3] == "v5.4.3"  # noqa: S101
    assert upload[-1] == "--clobber"  # noqa: S101
    assert sorted(Path(a).name for a in upload[4:-1]) == sorted(  # noqa: S101
        f"zpcore-{a}-{agent}.gz" for a in arches
    )


def test_step_assets_creates_release_when_missing(tmp_path: Path, monkeypatch: Any) -> None:  # noqa: ANN401
    """Release 不存在 (view 失败): 先 create 再 upload —— 新建时不加 --draft。.

    实测: draft release 的资产对匿名下载 URL 是 404, 面板惰性拉取会全灭。
    """
    from zeroproxy import router_client  # noqa: PLC0415

    module = _load_release_module()
    agent = module.read_agent_version()
    _make_assets(tmp_path, list(router_client.ARCHES), agent)
    monkeypatch.setattr(module, "AGENT_DIST", tmp_path)
    _isolate(module, tmp_path, monkeypatch)
    gh = _FakeGh(fail_call=("gh", "release", "view"))
    ok = module.step_assets("9.9.9", runner=gh)

    assert ok is True  # noqa: S101
    assert len(gh.calls) == 3  # noqa: PLR2004, S101
    create = gh.calls[1]
    assert create[:3] == ["gh", "release", "create"]  # noqa: S101
    assert create[3] == "v9.9.9"  # noqa: S101
    assert "--draft" not in create  # noqa: S101
    assert gh.calls[2][:3] == ["gh", "release", "upload"]  # noqa: S101


def test_step_assets_no_artifacts_warns_but_passes(tmp_path: Path, monkeypatch: Any) -> None:  # noqa: ANN401
    """制品目录里没有当前版本的制品: 告警不阻塞 (发布本身仍然成立), 一个 gh 都不调。."""
    from zeroproxy import router_client  # noqa: PLC0415

    module = _load_release_module()
    _make_assets(tmp_path, list(router_client.ARCHES), "0.0.1")  # 只有旧版本
    monkeypatch.setattr(module, "AGENT_DIST", tmp_path)
    _isolate(module, tmp_path, monkeypatch)
    gh = _FakeGh()
    ok = module.step_assets("5.4.3", runner=gh)

    assert ok is True  # noqa: S101
    assert gh.calls == []  # noqa: S101


def test_step_assets_create_failure_blocks_the_release(tmp_path: Path, monkeypatch: Any) -> None:  # noqa: ANN401
    """Release 不存在且 create 也失败 (网络/认证): 非零退出, 不去 upload。.

    reviewer P3-1: view 失败后 create 失败的分支此前无测试 —— 瞬时故障下
    create 报 "already exists" 或网络错, 都必须阻塞发布而不是静默跳过。
    view 与 create 必须同时失败: 只 fail create 的话 view 成功会被当成
    「release 已存在」, 根本走不到 create。
    """
    from zeroproxy import router_client  # noqa: PLC0415

    module = _load_release_module()
    agent = module.read_agent_version()
    _make_assets(tmp_path, list(router_client.ARCHES), agent)
    monkeypatch.setattr(module, "AGENT_DIST", tmp_path)
    _isolate(module, tmp_path, monkeypatch)
    gh = _FakeGh(fail_call=(("gh", "release", "view"), ("gh", "release", "create")))
    ok = module.step_assets("9.9.9", runner=gh)

    assert ok is False  # noqa: S101
    assert len(gh.calls) == 2  # noqa: PLR2004, S101
    assert gh.calls[0][:3] == ["gh", "release", "view"]  # noqa: S101
    assert gh.calls[1][:3] == ["gh", "release", "create"]  # noqa: S101
    assert gh.calls[1][3] == "v9.9.9"  # noqa: S101


def test_step_assets_upload_failure_blocks_the_release(tmp_path: Path, monkeypatch: Any) -> None:  # noqa: ANN401
    """上传失败 (网络/认证): 非零退出 —— 上传是发布的一部分, 不许静默吞掉。."""
    from zeroproxy import router_client  # noqa: PLC0415

    module = _load_release_module()
    agent = module.read_agent_version()
    _make_assets(tmp_path, list(router_client.ARCHES), agent)
    monkeypatch.setattr(module, "AGENT_DIST", tmp_path)
    _isolate(module, tmp_path, monkeypatch)
    gh = _FakeGh(fail_call=("gh", "release", "upload"))
    ok = module.step_assets("5.4.3", runner=gh)

    assert ok is False  # noqa: S101
    assert gh.calls[-1][:3] == ["gh", "release", "upload"]  # noqa: S101


def test_step_assets_uploads_signed_manifest_with_all_assets(tmp_path: Path, monkeypatch: Any) -> None:  # noqa: ANN401
    """资产齐全 + 有私钥: 一次上传全部资产, 再上传 Ed25519 签名 manifest.json (可验签)。."""
    from zeroproxy import release_signing  # noqa: PLC0415

    module = _load_release_module()
    agent = module.read_agent_version()
    agent_dist = tmp_path / "agent"
    agent_dist.mkdir()
    _make_assets(agent_dist, ["arm64", "amd64"], agent)
    mac_dist = tmp_path / "mac"
    mac_dist.mkdir()
    (mac_dist / "ZeroProxy-macOS-arm64.dmg").write_bytes(b"dmg-bytes")
    (mac_dist / "ZeroProxy-macOS-arm64.zip").write_bytes(b"zip-bytes")
    win_dist = tmp_path / "win"
    win_dist.mkdir()
    (win_dist / module.WINDOWS_APP_NAME).write_bytes(b"MZ-exe-bytes")
    android_dist = tmp_path / "android"
    android_dist.mkdir()
    (android_dist / module.ANDROID_APP_NAME).write_bytes(b"PK\x03\x04apk-bytes")
    sums = tmp_path / "SHA256SUMS"
    sums.write_text("abc  x\n", encoding="utf-8")
    key, private = _make_tmp_key(tmp_path)
    monkeypatch.setattr(module, "AGENT_DIST", agent_dist)
    monkeypatch.setattr(module, "MAC_DIST", mac_dist)
    monkeypatch.setattr(module, "WINDOWS_DIST", win_dist)
    monkeypatch.setattr(module, "ANDROID_DIST", android_dist)
    monkeypatch.setattr(module, "MANIFEST", sums)
    monkeypatch.setattr(module, "SIGNING_KEY", key)
    monkeypatch.setattr(module, "SIGNING_KEY_ID", "test-shadow-key")

    gh = _FakeGh()
    captured: dict[str, Path] = {}

    def runner(args: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:  # noqa: ANN401
        if args[:1] == ["gh"]:
            if args[:3] == ["gh", "release", "upload"] and str(args[4]).endswith("manifest.json"):
                captured["manifest"] = Path(args[4])
                shutil.copyfile(args[4], tmp_path / "manifest.captured.json")
            return gh(args, **kwargs)
        # 其余 = 真跑 scripts/sign_release.py sign (用临时私钥)
        return module.run(args, **kwargs)

    ok = module.step_assets("5.5.2", runner=runner)
    assert ok is True  # noqa: S101
    uploads = [c for c in gh.calls if c[:3] == ["gh", "release", "upload"]]
    assert len(uploads) == 2  # noqa: PLR2004, S101
    first_names = {Path(a).name for a in uploads[0][4:-1]}
    assert {"ZeroProxy-macOS-arm64.dmg", "ZeroProxy-macOS-arm64.zip",  # noqa: S101
            module.WINDOWS_APP_NAME, module.ANDROID_APP_NAME, "SHA256SUMS"} <= first_names
    assert uploads[1][4].endswith("manifest.json")  # noqa: S101
    assert captured["manifest"].name == "manifest.json"  # noqa: S101

    manifest = json.loads((tmp_path / "manifest.captured.json").read_text(encoding="utf-8"))
    assert manifest["key_id"] == "test-shadow-key"  # noqa: S101
    assert manifest["version"] == "5.5.2"  # noqa: S101
    assert manifest["tag"] == "v5.5.2"  # noqa: S101
    assert set(manifest["assets"]) == first_names  # noqa: S101
    trusted = {"test-shadow-key": {"public_key_b64": _pubkey_b64(private), "valid_from": 0}}
    assert release_signing.verify_manifest(manifest, trusted=trusted) is True  # noqa: S101


def test_step_assets_missing_key_skips_signing_without_blocking(
    tmp_path: Path, monkeypatch: Any, capsys: Any,  # noqa: ANN401
) -> None:
    """私钥不存在: 跳过 manifest 签名 + 明确告警, 上传照做, 不阻断发版。."""
    module = _load_release_module()
    agent = module.read_agent_version()
    _make_assets(tmp_path, ["arm64"], agent)
    monkeypatch.setattr(module, "AGENT_DIST", tmp_path)
    _isolate(module, tmp_path, monkeypatch)  # SIGNING_KEY 指向不存在的文件
    gh = _FakeGh()
    ok = module.step_assets("5.5.2", runner=gh)
    out = capsys.readouterr().out

    assert ok is True  # noqa: S101
    assert "跳过 manifest.json 签名" in out  # noqa: S101
    uploads = [c for c in gh.calls if c[:3] == ["gh", "release", "upload"]]
    assert len(uploads) == 1  # noqa: S101
    assert all(not a.endswith("manifest.json") for a in uploads[0])  # noqa: S101


def test_step_assets_missing_windows_warns_but_uploads_rest(
    tmp_path: Path, monkeypatch: Any, capsys: Any,  # noqa: ANN401
) -> None:
    """Windows exe 本地缺失: 告警跳过 (不硬凑), 其余资产照传, 发布不阻塞。."""
    module = _load_release_module()
    agent = module.read_agent_version()
    _make_assets(tmp_path, ["arm64"], agent)
    mac_dist = tmp_path / "mac"
    mac_dist.mkdir()
    (mac_dist / "ZeroProxy-macOS-arm64.dmg").write_bytes(b"dmg")
    monkeypatch.setattr(module, "AGENT_DIST", tmp_path)
    _isolate(module, tmp_path, monkeypatch)
    monkeypatch.setattr(module, "MAC_DIST", mac_dist)
    gh = _FakeGh()
    ok = module.step_assets("5.5.2", runner=gh)
    out = capsys.readouterr().out

    assert ok is True  # noqa: S101
    assert module.WINDOWS_APP_NAME in out and "跳过 Windows 安装包" in out  # noqa: PT018, S101
    uploads = [c for c in gh.calls if c[:3] == ["gh", "release", "upload"]]
    names = {Path(a).name for a in uploads[0][4:-1]}
    assert "ZeroProxy-macOS-arm64.dmg" in names  # noqa: S101
    assert module.WINDOWS_APP_NAME not in names  # noqa: S101
