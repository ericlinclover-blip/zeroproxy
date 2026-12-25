"""发布制品上传守卫 (方案 A 第 1 步): scripts/release.py 的纯函数被测试钉住..

根因: 制品出 git 之后, 面板惰性拉取 (router_client._zpcore_fetch) 的唯一上游就是
GitHub Release 资产 —— 上传侧是 release.py 的 step_assets。它漏传或传错文件, 面板
首次装机就拉不到, 而失败形态是静默的 (候选地址全 404 → 降级走原来的界面路径)。
本文件钉三件事: 版本解析 (与 version.json 的 agent 锚点一致)、制品发现 (按当前
agent 版本过滤)、幂等上传流 (假 runner 钉 gh 调用序列: view → 缺则 create →
upload --clobber; 无制品告警不阻塞)。
"""
from __future__ import annotations

import importlib.util
import json
import subprocess
from pathlib import Path
from typing import Any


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


def test_step_assets_uploads_all_six_when_release_exists(tmp_path: Path) -> None:
    """Release 已存在: 不 create, 直接 upload --clobber, 六份一个不能少。."""
    from zeroproxy import router_client  # noqa: PLC0415

    module = _load_release_module()
    arches = list(router_client.ARCHES)
    agent = module.read_agent_version()
    _make_assets(tmp_path, arches, agent)
    original = module.AGENT_DIST
    module.AGENT_DIST = tmp_path
    try:
        gh = _FakeGh()
        ok = module.step_assets("5.4.3", runner=gh)
    finally:
        module.AGENT_DIST = original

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


def test_step_assets_creates_release_when_missing(tmp_path: Path) -> None:
    """Release 不存在 (view 失败): 先 create 再 upload —— 新建时不加 --draft。.

    实测: draft release 的资产对匿名下载 URL 是 404, 面板惰性拉取会全灭。
    """
    from zeroproxy import router_client  # noqa: PLC0415

    module = _load_release_module()
    agent = module.read_agent_version()
    _make_assets(tmp_path, list(router_client.ARCHES), agent)
    original = module.AGENT_DIST
    module.AGENT_DIST = tmp_path
    try:
        gh = _FakeGh(fail_call=("gh", "release", "view"))
        ok = module.step_assets("9.9.9", runner=gh)
    finally:
        module.AGENT_DIST = original

    assert ok is True  # noqa: S101
    assert len(gh.calls) == 3  # noqa: PLR2004, S101
    create = gh.calls[1]
    assert create[:3] == ["gh", "release", "create"]  # noqa: S101
    assert create[3] == "v9.9.9"  # noqa: S101
    assert "--draft" not in create  # noqa: S101
    assert gh.calls[2][:3] == ["gh", "release", "upload"]  # noqa: S101


def test_step_assets_no_artifacts_warns_but_passes(tmp_path: Path) -> None:
    """制品目录里没有当前版本的制品: 告警不阻塞 (发布本身仍然成立), 一个 gh 都不调。."""
    from zeroproxy import router_client  # noqa: PLC0415

    module = _load_release_module()
    _make_assets(tmp_path, list(router_client.ARCHES), "0.0.1")  # 只有旧版本
    original = module.AGENT_DIST
    module.AGENT_DIST = tmp_path
    try:
        gh = _FakeGh()
        ok = module.step_assets("5.4.3", runner=gh)
    finally:
        module.AGENT_DIST = original

    assert ok is True  # noqa: S101
    assert gh.calls == []  # noqa: S101


def test_step_assets_create_failure_blocks_the_release(tmp_path: Path) -> None:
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
    original = module.AGENT_DIST
    module.AGENT_DIST = tmp_path
    try:
        gh = _FakeGh(fail_call=(("gh", "release", "view"), ("gh", "release", "create")))
        ok = module.step_assets("9.9.9", runner=gh)
    finally:
        module.AGENT_DIST = original

    assert ok is False  # noqa: S101
    assert len(gh.calls) == 2  # noqa: PLR2004, S101
    assert gh.calls[0][:3] == ["gh", "release", "view"]  # noqa: S101
    assert gh.calls[1][:3] == ["gh", "release", "create"]  # noqa: S101
    assert gh.calls[1][3] == "v9.9.9"  # noqa: S101


def test_step_assets_upload_failure_blocks_the_release(tmp_path: Path) -> None:
    """上传失败 (网络/认证): 非零退出 —— 上传是发布的一部分, 不许静默吞掉。."""
    from zeroproxy import router_client  # noqa: PLC0415

    module = _load_release_module()
    agent = module.read_agent_version()
    _make_assets(tmp_path, list(router_client.ARCHES), agent)
    original = module.AGENT_DIST
    module.AGENT_DIST = tmp_path
    try:
        gh = _FakeGh(fail_call=("gh", "release", "upload"))
        ok = module.step_assets("5.4.3", runner=gh)
    finally:
        module.AGENT_DIST = original

    assert ok is False  # noqa: S101
    assert gh.calls[-1][:3] == ["gh", "release", "upload"]  # noqa: S101
