# ruff: noqa: D103, D415, SLF001, ARG001
"""桌面安装包竞速下载 + 启动预热回归测试 (v5.5.3)。"""
from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from zeroproxy.routes import clients as clients_route

_EXE = b"MZ" + b"9" * 4096
_DMG = b"\x00" * 2048 + b"koly" + b"\x00" * 508


def _fake_download_factory(delays: dict[str, float], payload: bytes) -> Any:  # noqa: ANN401
    def _download(url: str, dest: Path, fmt: str, timeout: int = 30, tmp_suffix: str = "") -> bool:
        time.sleep(delays.get(url, 0.0))
        dest.write_bytes(payload)
        return True

    return _download


def test_race_first_success_wins(tmp_path: Any, monkeypatch: Any) -> None:  # noqa: ANN401
    """慢候选先提交、快候选后提交: 先成功者胜出, 总耗时≈快的耗时而非串行和。"""
    monkeypatch.setattr(
        clients_route, "_download_archive_to",
        _fake_download_factory({"slow": 0.4, "fast": 0.05}, _EXE),
    )
    dest = tmp_path / "ZeroProxy-windows-x64-v9.exe"
    start = time.monotonic()
    winner = clients_route._download_archive_race(["slow", "fast"], dest, "exe", total_timeout=5)
    assert winner == "fast"  # noqa: S101
    assert time.monotonic() - start < 0.35  # noqa: PLR2004, S101  # 并行, 不是 0.45 串行
    assert dest.read_bytes() == _EXE  # noqa: S101


def test_race_all_fail_returns_none(tmp_path: Any, monkeypatch: Any) -> None:  # noqa: ANN401
    monkeypatch.setattr(clients_route, "_download_archive_to", lambda *_a, **_k: False)
    assert clients_route._download_archive_race(["a", "b"], tmp_path / "x.exe", "exe") is None  # noqa: S101
    assert clients_route._download_archive_race([], tmp_path / "x.exe", "exe") is None  # noqa: S101


def test_race_bad_magic_loser_does_not_win(tmp_path: Any, monkeypatch: Any) -> None:  # noqa: ANN401
    """先完成但魔数错的返回 False, 慢的合法者胜出。"""
    def _download(url: str, dest: Path, fmt: str, **_k: Any) -> bool:  # noqa: ANN401
        if url == "bad":
            dest.write_bytes(b"PK\x03\x04" + b"0" * 4096)
            return False
        time.sleep(0.1)
        dest.write_bytes(_EXE)
        return True

    monkeypatch.setattr(clients_route, "_download_archive_to", _download)
    assert clients_route._download_archive_race(["bad", "good"], tmp_path / "x.exe", "exe") == "good"  # noqa: S101


def test_prewarm_skips_when_disabled(monkeypatch: Any) -> None:  # noqa: ANN401
    monkeypatch.setenv("ZP_DESKTOP_PREWARM", "0")
    calls: list[str] = []
    monkeypatch.setattr(clients_route, "_resolve_windows_app_archive", lambda: calls.append("win") or Path("x"))
    monkeypatch.setattr(clients_route, "_resolve_mac_app_archive", lambda *_a: calls.append("mac") or Path("x"))
    assert clients_route.start_desktop_prewarm() is None  # noqa: S101
    clients_route._warm_desktop_archives()
    assert calls == []  # noqa: S101


def test_prewarm_skips_cached_and_retries_failed_once(monkeypatch: Any) -> None:  # noqa: ANN401
    monkeypatch.setenv("ZP_DESKTOP_PREWARM", "1")
    win_calls = 0

    def _win() -> Any:  # noqa: ANN401
        nonlocal win_calls
        win_calls += 1
        return Path("cached") if win_calls > 1 else None

    monkeypatch.setattr(clients_route, "_resolve_windows_app_archive", _win)
    monkeypatch.setattr(clients_route, "_resolve_mac_app_archive", lambda *_a: Path("cached"))
    clients_route._warm_desktop_archives()
    # Win 首次失败 → 静默重试一次成功; Mac 两轮都命中缓存, 不报错
    assert win_calls == 2  # noqa: PLR2004, S101
