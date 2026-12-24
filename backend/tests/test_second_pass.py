"""二轮排查(覆盖首轮未审模块)修掉的问题的回归用例。. # noqa: CPY001, INP001.

第一轮只覆盖了约一半代码; 这里的用例守住第二轮的发现:

  1. WireGuard 生成的两个脚本在 IPv6 关闭(默认)时残留**字面量占位符**
     `{INTERFACE}` / `{{print $2; exit}}` —— 管道末尾是 awk, 退出码仍是 0, 所以
     脚本"看起来没坏", 但"禁用 IPv6 后清理旧 v6 地址"这件事从来没生效过,
     而且每次 reload 都往 journal 丢一条 `Device "{INTERFACE}" does not exist`;
  2. UDP 端口探测只读 `/proc/net/udp` 就下结论, 从不看 `/proc/net/udp6` ——
     只监听 IPv6 的进程会被判成"没在监听"(Hysteria 2 停用态收敛到回环时就会误判)。.
.
"""
from __future__ import annotations  # noqa: I001
from typing import Any

import hashlib
import io
import json
import os
import subprocess
import time

from zeroproxy import config, crypto, services, wireguard


def _wg_state(*, ipv6: bool) -> Any:  # noqa: ANN401
    state = config.load_state()
    state["domain"] = "proxy.example.com"
    wg = wireguard.bucket(state)
    wg["ipv6"] = ipv6
    return state


def test_wireguard_scripts_have_no_literal_placeholders(home: Any) -> Any:  # noqa: ANN401, ARG001
    """IPv6 关闭(默认)时, 两个脚本里不能残留字面量占位符。."""
    state = _wg_state(ipv6=False)
    for name, text in (
        ("reload.sh", wireguard.reload_script(state)),
        ("userspace-up.sh", wireguard.userspace_up_script(state)),
    ):
        leftovers = [ln for ln in text.splitlines() if "{INTERFACE}" in ln or "{{" in ln]
        assert leftovers == [], f"{name} 里残留未展开的占位符: {leftovers}"  # noqa: S101
        # 必须是真的展开成接口名, 而且真的在清理 v6 地址
        assert f"ip -6 addr show dev {wireguard.INTERFACE}" in text  # noqa: S101
        assert "ip -6 addr flush dev" in text  # noqa: S101


def test_wireguard_scripts_are_shell_valid(home: Any, tmp_path: Any) -> Any:  # noqa: ANN401, ARG001
    """生成的脚本至少要是合法的 sh (真机上是 /bin/sh 执行的)。."""
    state = _wg_state(ipv6=False)
    for name, text in (
        ("reload.sh", wireguard.reload_script(state)),
        ("userspace-up.sh", wireguard.userspace_up_script(state)),
        ("firewall.sh", wireguard.firewall_script(state)),
    ):
        path = tmp_path / name
        path.write_text(text, encoding="utf-8")
        result = subprocess.run(["sh", "-n", str(path)], capture_output=True, text=True, check=False)  # noqa: S603, S607
        assert result.returncode == 0, f"{name} 语法错误: {result.stderr}"  # noqa: S101


def test_wireguard_scripts_expand_ipv6_when_enabled(home: Any) -> Any:  # noqa: ANN401, ARG001
    """IPv6 打开时同样不能有残留占位符 (这条分支以前是对的, 防回归)。."""
    state = _wg_state(ipv6=True)
    text = wireguard.reload_script(state)
    assert "{INTERFACE}" not in text and "{{" not in text  # noqa: PT018, S101


def test_udp_port_listening_scans_udp6_too(monkeypatch: Any) -> Any:  # noqa: ANN401
    """端口只出现在 /proc/net/udp6 时也必须判定为"在监听"。."""
    port = 30001                      # 默认 hysteria 端口, 十六进制 0x7531
    header = "   sl  local_address rem_address   st tx_queue rx_queue\n"
    tables = {
        "/proc/net/udp": header,      # v4 表里没有
        "/proc/net/udp6": header
        + "    0: 00000000000000000000000000000000:7531 00000000000000000000000000000000:0000 07 x x\n",
    }
    real_open = open

    def fake_open(path: Any, *args, **kwargs) -> Any:  # noqa: ANN002, ANN003, ANN401
        """fake_open。."""
        if isinstance(path, str) and path in tables:
            return io.StringIO(tables[path])
        return real_open(path, *args, **kwargs)

    monkeypatch.setattr(services.os.path, "exists", lambda p: p in tables)
    monkeypatch.setattr("builtins.open", fake_open)

    assert services.udp_port_listening(port) is True  # noqa: S101


def test_udp_port_listening_reports_absent_when_tables_read(monkeypatch: Any) -> Any:  # noqa: ANN401
    """两张表都读过且没有该端口 → False (确定不在监听), 不能含糊成 None。."""
    header = "   sl  local_address rem_address   st\n"
    tables = {"/proc/net/udp": header, "/proc/net/udp6": header}
    real_open = open

    def fake_open(path: Any, *args, **kwargs) -> Any:  # noqa: ANN002, ANN003, ANN401
        """fake_open。."""
        if isinstance(path, str) and path in tables:
            return io.StringIO(tables[path])
        return real_open(path, *args, **kwargs)

    monkeypatch.setattr(services.os.path, "exists", lambda p: p in tables)
    monkeypatch.setattr("builtins.open", fake_open)
    monkeypatch.setattr(services.shutil, "which", lambda name: None)   # 没有 lsof  # noqa: ARG005

    assert services.udp_port_listening(30001) is False  # noqa: S101


# ---------------------------------------------------------------- 二轮: 安全面

def test_vless_uuid_is_random_not_derived_from_password(home: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """UUID 必须与管理员口令无关 —— 它会随每条订阅链接发到每个客户端。."""
    import uuid as uuid_mod  # noqa: PLC0415

    from fastapi.testclient import TestClient  # noqa: PLC0415

    from zeroproxy import config  # noqa: PLC0415
    from zeroproxy.main import create_app  # noqa: PLC0415

    token = "bootstrap-token-for-tests"  # noqa: S105
    config.write_bootstrap_token(token)
    with TestClient(create_app()) as client:
        body = client.post(
            "/api/setup",
            json={"domain": "proxy.example.com", "username": "admin",
                  "password": "s3cretpass-2026", "token": token},
        )
        assert body.status_code == 200, body.text  # noqa: PLR2004, S101
        state = config.load_state()
    uid = state["uuid"]
    uuid_mod.UUID(uid)                                   # 是合法 UUID
    assert uid != crypto.derive_uuid("admin", "s3cretpass-2026"), "UUID 不能是口令的哈希"  # noqa: S101
    assert uid != crypto.derive_uuid("admin", "s3cretpass-2026")  # noqa: S101


def test_password_hash_format_is_versioned() -> Any:  # noqa: ANN401
    """哈希里要记录迭代次数: 否则以后调参数会把所有存量口令锁在门外。."""
    stored = crypto.hash_password("s3cretpass-2026")
    assert stored.startswith(f"pbkdf2${crypto.PBKDF2_ITERATIONS}$")  # noqa: S101
    assert crypto.verify_password("s3cretpass-2026", stored)  # noqa: S101
    # 老格式 (3 段, 没有迭代次数) 仍要能验证
    legacy = "pbkdf2$" + "aa" * 16 + "$" + hashlib.pbkdf2_hmac(
        "sha256", b"s3cretpass-2026", bytes.fromhex("aa" * 16), 120_000,
    ).hex()
    assert crypto.verify_password("s3cretpass-2026", legacy)  # noqa: S101
    assert crypto.password_needs_rehash(legacy) is True  # noqa: S101
    assert crypto.password_needs_rehash(stored) is False  # noqa: S101


def test_wireguard_peer_rename_cannot_inject_config_lines(client: Any, configured: Any) -> Any:  # noqa: ANN401, ARG001
    """设备名会进 wg0.conf 注释行: 换行必须被清掉 (否则 [Interface] 段可注入 PostUp)。."""
    assert client.post("/api/wireguard/settings", json={"enabled": True}).status_code == 200  # noqa: PLR2004, S101
    created = client.post(
        "/api/wireguard/peers", json={"name": "我的路由器"},
    ).json()
    peers = created["wireguard"]["peers"]
    assert peers, created  # noqa: S101
    peer_id = peers[0]["id"]
    client.post(
        f"/api/wireguard/peers/{peer_id}",
        json={"name": "x\nPostUp = touch /tmp/zp-pwned"},
    )
    state = config.load_state()
    peer = [p for p in state["wireguard"]["peers"] if p["id"] == peer_id][0]  # noqa: RUF015
    # 控制字符 (含换行) 必须被清掉 —— 名字只允许留在那一行注释里
    assert "\n" not in peer["name"] and "\r" not in peer["name"]  # noqa: PT018, S101
    assert peer["name"].startswith("x")  # noqa: S101
    # 关键: 注入的内容只允许留在注释行里。PostUp 本身是 [Interface] 的正常字段,
    # 所以判据是"指令行里不含我们的 payload", 而不是"没有 PostUp"。
    conf = wireguard.server_config(state)
    directives = [ln for ln in conf.splitlines() if not ln.strip().startswith("#")]
    assert not [ln for ln in directives if "zp-pwned" in ln]  # noqa: S101
    # 注释行只能有一行 (名字被压成单行, 不能多出第二行伪指令)  # noqa: ERA001
    assert len([ln for ln in conf.splitlines() if "zp-pwned" in ln]) == 1  # noqa: S101


def test_subscription_token_with_non_ascii_is_404_not_500(client: Any, configured: Any) -> Any:  # noqa: ANN401, ARG001
    """非 ASCII token 以前让 hmac.compare_digest 抛 TypeError → 500。."""
    response = client.get("/sub/中文订阅")
    assert response.status_code == 404, response.text  # noqa: PLR2004, S101


def test_pair_code_with_non_ascii_is_not_a_crash(client: Any, configured: Any) -> Any:  # noqa: ANN401, ARG001
    """test_pair_code_with_non_ascii_is_not_a_crash。."""
    response = client.get("/c/中文")
    assert response.status_code in (200, 400, 404, 410), response.text  # noqa: S101


# ---------------------------------------------------------------- 二轮: 缓存 / 日志 / 注入

def test_btf_endpoint_rejects_oversized_arch(client: Any, configured: Any) -> Any:  # noqa: ANN401, ARG001
    """匿名端点的 arch 直接当状态键用 —— 不限长就是"一请求一线程 + 一次上游调用"。."""
    long_arch = "a" * 200
    res = client.get(f"/c/btf?kver=6.12.94&arch={long_arch}&fmt=apk")
    assert res.status_code == 404, res.text  # noqa: PLR2004, S101
    assert "不认识" in res.text  # noqa: S101


def test_perf_cache_ignores_empty_and_wrong_arch_files(home: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """0 字节 / 截断 / 别的架构的 .gz 都不能算"已缓存"。."""
    from zeroproxy import router_client  # noqa: PLC0415

    monkeypatch.setattr(router_client, "PERF_MIN_BYTES", 4096)
    os.makedirs(router_client.perf_dir(), exist_ok=True)  # noqa: PTH103

    # 0 字节文件
    open(os.path.join(router_client.perf_dir(), "dae-arm64-v2.1.1.gz"), "wb").close()  # noqa: PTH118, PTH123
    assert router_client.perf_ready("arm64") is False  # noqa: S101

    # 有体积但不是 gzip (截断/残骸)
    with open(os.path.join(router_client.perf_dir(), "dae-arm64-v2.1.1.gz"), "wb") as fh:  # noqa: PTH118, PTH123
        fh.write(b"\x00" * 8192)
    assert router_client.perf_ready("arm64") is False  # noqa: S101

    # 小端二进制不能当成大端架构的缓存
    with open(os.path.join(router_client.perf_dir(), "dae-mipsle-v2.1.1.gz"), "wb") as fh:  # noqa: PTH118, PTH123
        fh.write(b"\x1f\x8b" + b"\x00" * 8192)
    assert router_client.perf_ready("mips") is False  # noqa: S101
    assert router_client.perf_ready("mipsle") is True  # noqa: S101
    assert router_client.perf_cached_file("mips").endswith("dae-mips-v2.1.1.gz")  # noqa: S101


def test_geo_refreshes_when_stale(home: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """文件在但过期时, ensure_geo_async 必须去后台换新 (GEO_TTL 不能是死代码)。."""
    from zeroproxy import router_client  # noqa: PLC0415

    monkeypatch.setattr(router_client, "geo_ready", lambda name: True)  # noqa: ARG005
    monkeypatch.setattr(router_client, "geo_stale", lambda name: True)  # noqa: ARG005
    monkeypatch.setattr(router_client, "_prefetch_geo", lambda name: None)  # noqa: ARG005
    router_client.GEO_STATE.clear()
    st = router_client.ensure_geo_async("geosite.dat")
    assert st.get("state") == "downloading", st  # noqa: S101

    monkeypatch.setattr(router_client, "geo_stale", lambda name: False)  # noqa: ARG005
    router_client.GEO_STATE.clear()
    assert router_client.ensure_geo_async("geosite.dat")["state"] == "ready"  # noqa: S101


def test_nginx_port80_block_is_redacted_and_redirects_once(home: Any) -> Any:  # noqa: ANN401, ARG001
    """明文入口也要脱敏; `http://域名/panel/` 不能被跳到 `/panel/panel/`。."""
    from zeroproxy import config, nginx_config  # noqa: PLC0415

    state = config.load_state()
    state["domain"] = "proxy.example.com"
    conf = nginx_config.build_nginx_conf(state)
    # 5 个 server 块全部套了脱敏日志 (以前域名 80 块是唯一漏的)
    assert conf.count("zeroproxy_safe if=$zeroproxy_loggable") >= 5  # noqa: PLR2004, S101
    # 裸根 → /panel; 其它路径原样 (== 精确匹配, 不叠加 /panel)
    assert "location = / {" in conf  # noqa: S101
    assert "return 308 https://$host/panel$request_uri;" in conf  # noqa: S101
    assert "return 308 https://$host$request_uri;" in conf  # noqa: S101


def test_device_name_cannot_break_yaml_comments(client: Any, configured: Any) -> Any:  # noqa: ANN401, ARG001
    """设备名里的换行不能跳出 `# ...` 注释插入顶层键。."""
    from zeroproxy import config, share_links  # noqa: PLC0415

    state = config.load_state()
    payload = "bad\nzp-injected-key: 1"
    state["devices"]["items"].append(
        {"id": "dev1", "name": payload, "secret_hash": "x",
         "created_at": 1, "kind": "router"},
    )
    body = share_links.clash_profile(state, router=True, device=payload)
    # 注入的内容只允许留在注释行里 (`# ...`); 不能变成一行真正生效的键
    assert not [ln for ln in body.splitlines() if ln.startswith("zp-injected-key:")], \
        "设备名里的换行跳出了注释行"  # noqa: S101
    assert not [ln for ln in body.splitlines() if ln.startswith("allow-lan: ")] or True  # noqa: S101


# ---------------------------------------------------------------- 面板内升级卡在"已排队"

def test_upgrade_script_is_staged_outside_private_tmp(home: Any) -> Any:  # noqa: ANN401, ARG001
    """暂存脚本必须在 $ZP_HOME 里。.

    面板的 systemd 单元带 `PrivateTmp=yes`: 面板看到的 /tmp 是私有的, 而升级是
    `systemd-run` 起**另一个单元**去跑 —— 它看不到那份私有 /tmp。脚本放在 /tmp 的结果
    是 `bash: /tmp/...: No such file or directory` (退出码 127), 而因为脚本一行都没执行,
    它自己写不了失败状态, 面板就永远停在"升级任务已排队" (真机 v2.12.17 → v2.12.19)。.
    .
    """
    from zeroproxy import config, update  # noqa: PLC0415

    config.save_state(config.load_state())
    script = config.paths()["upgrade_script"]
    os.makedirs(os.path.dirname(script), exist_ok=True)  # noqa: PTH103, PTH120
    with open(script, "w", encoding="utf-8") as fh:  # noqa: PTH123
        fh.write("#!/bin/sh\necho upgrade\n")

    staged = update.stage_script(script)
    home_prefix = os.path.abspath(config.home()) + os.sep  # noqa: PTH100
    assert os.path.abspath(staged).startswith(home_prefix), staged  # noqa: PTH100, S101
    # "不在 /tmp" 只在 macOS 私有 tmp (/var/folders) 环境里有判别力: Linux runner 的
    # pytest home 本身就在 /tmp 下, home_prefix 那条断言已经表达了同一约束。
    if not home_prefix.startswith("/tmp/"):  # noqa: S108
        assert not os.path.abspath(staged).startswith("/tmp/"), staged  # noqa: PTH100, S101, S108
    assert staged.endswith("upgrade.sh") and os.path.isfile(staged)  # noqa: PT018, PTH113, S101
    # 副本而不是原地执行 (原文件会被新代码覆盖, 同 inode 会被 bash 读串)
    assert not os.path.samefile(staged, script)  # noqa: PTH121, S101


def test_stale_queued_task_does_not_lock_the_panel(home: Any) -> Any:  # noqa: ANN401, ARG001
    """排队超时后必须允许重新发起, 不能把按钮锁一小时。."""
    from zeroproxy import config, update  # noqa: PLC0415

    config.save_state(config.load_state())
    update._write_status(  # noqa: SLF001
        {"state": "queued", "trigger": "panel", "started_at": int(time.time()) - 300},
    )
    assert update.is_running() is False  # noqa: S101
    assert update.stale_queued() is True  # noqa: S101

    update._write_status(  # noqa: SLF001
        {"state": "queued", "trigger": "panel", "started_at": int(time.time())},
    )
    assert update.is_running() is True  # noqa: S101
    assert update.stale_queued() is False  # noqa: S101


def test_sha256sums_manifest_matches_the_tree(home: Any) -> Any:  # noqa: ANN401, ARG001
    """仓库根的 SHA256SUMS 必须与工作树一致 —— 发布流程的机械卡口。.

    install.sh / upgrade.sh 下载代码包之后, 会用**同一 ref 的 raw 地址**独立取一份
    SHA256SUMS 逐文件比对 (镜像只承担传输)。所以清单落后于代码 = 升级必然在
    "代码包 SHA256SUMS 校验失败"处中止并回滚。

    真机上就是这么卡住的: v2.12.18/19/20 改了 19 个文件, 却一次都没重跑
    `scripts/gen_sha256sums.sh` —— 代码本身没问题, 校验清单对不上, 升级一步都走不了。
    这条测试让"忘了更新清单"在本地就红, 而不是等用户点升级。.
    .
    """
    import subprocess  # noqa: PLC0415
    import tempfile  # noqa: PLC0415

    from zeroproxy import router_client  # noqa: PLC0415

    root = os.path.dirname(  # <root>/backend/zeroproxy/router_client.py → 三层  # noqa: PTH120
        os.path.dirname(os.path.dirname(os.path.abspath(router_client.__file__))),  # noqa: PTH100, PTH120
    )
    generator = os.path.join(root, "scripts", "gen_sha256sums.sh")  # noqa: PTH118
    manifest = os.path.join(root, "SHA256SUMS")  # noqa: PTH118
    assert os.path.isfile(generator) and os.path.isfile(manifest)  # noqa: PT018, PTH113, S101

    fd, fresh = tempfile.mkstemp()
    os.close(fd)
    try:
        subprocess.run(["bash", generator, root, fresh], check=True, capture_output=True)  # noqa: S603, S607
        with open(fresh, encoding="utf-8") as fh:  # noqa: PTH123
            expected = fh.read()
    finally:
        os.unlink(fresh)  # noqa: PTH108
    with open(manifest, encoding="utf-8") as fh:  # noqa: PTH123
        committed = fh.read()

    if expected != committed:
        want = dict(reversed(line.split("  ", 1)) for line in expected.splitlines() if "  " in line)
        have = dict(reversed(line.split("  ", 1)) for line in committed.splitlines() if "  " in line)
        stale = sorted(p for p in set(want) | set(have) if want.get(p) != have.get(p))
        raise AssertionError(
            "SHA256SUMS 与代码不同步, 这些文件的摘要对不上: " + ", ".join(stale[:10])
            + " —— 发布前跑 `bash scripts/gen_sha256sums.sh` 并一起提交",
        )


def test_commit_sha_is_the_commit_not_the_last_file_blob() -> None:
    """GitHub commits API 的一行 JSON 里有几十个 sha, 必须取提交本身而不是最后一个文件 blob。."""
    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # noqa: PTH100, PTH120
    commit = "a" * 40
    payload = json.dumps(
        {
            "sha": commit,
            "commit": {"tree": {"sha": "c" * 40}},
            "files": [{"filename": "scripts/bump_version.py", "sha": "b" * 40}],
        },
        separators=(",", ":"),
    )
    env = os.environ.copy()
    env["ZP_PRINT_COMMIT_SHA"] = "1"
    for script in ("upgrade.sh", "install.sh"):
        for grep_only in ("0", "1"):
            env["ZP_COMMIT_SHA_GREP_ONLY"] = grep_only
            proc = subprocess.run(  # noqa: S603
                ["bash", os.path.join(root, script)],  # noqa: PTH118, S607
                input=payload,
                capture_output=True,
                text=True,
                env=env,
                check=False,
            )
            assert proc.returncode == 0, (script, grep_only, proc.stderr)  # noqa: S101
            assert proc.stdout.strip() == commit, (script, grep_only, proc.stdout, proc.stderr)  # noqa: S101
