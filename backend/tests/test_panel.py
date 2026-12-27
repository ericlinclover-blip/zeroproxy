"""ZeroProxy 面板回归测试 (dry-run 全流程 + 订阅格式 + 安全边界)。."""  # noqa: CPY001, EXE002, INP001.
from __future__ import annotations  # noqa: I001
from typing import Any

import base64
import errno
import json
import os
import shutil
import threading
import time
from urllib.parse import urlsplit

import pytest
from conftest import DOMAIN, PASSWORD, USERNAME

from zeroproxy import config, crypto, share_links, xray_config

# ---------------------------------------------------------------- 初始化

def test_setup_requires_bootstrap_token(client: Any, token: Any) -> Any:  # noqa: ANN401
    """面板暴露在公网时, 没有引导令牌的人不能抢先完成初始化。."""
    payload = {"domain": DOMAIN, "username": USERNAME, "password": PASSWORD, "token": "wrong"}
    assert client.post("/api/setup", json=payload).status_code == 403  # noqa: PLR2004, S101

    payload["token"] = token
    assert client.post("/api/setup", json=payload).status_code == 200  # noqa: PLR2004, S101


def test_setup_pipeline_all_steps_ok(configured: Any) -> Any:  # noqa: ANN401
    """test_setup_pipeline_all_steps_ok。."""
    steps = configured["steps"]
    assert [s["name"] for s in steps][:2] == ["生成密钥材料", "准备面板状态"]  # noqa: S101
    assert all(s["ok"] for s in steps), steps  # noqa: S101
    assert len(configured["nodes"]) == 5  # noqa: PLR2004, S101
    assert configured["subscription_url"].endswith(configured["subscription_url"].split("/")[-1])  # noqa: S101


def test_setup_consumes_and_rejects_second_run(client: Any, token: Any, home: Any) -> Any:  # noqa: ANN401, ARG001
    """test_setup_consumes_and_rejects_second_run。."""
    from zeroproxy import config  # noqa: PLC0415

    payload = {"domain": DOMAIN, "username": USERNAME, "password": PASSWORD, "token": token}
    assert client.post("/api/setup", json=payload).status_code == 200  # noqa: PLR2004, S101
    assert config.bootstrap_token() == ""          # 令牌已作废  # noqa: S101
    assert client.post("/api/setup", json=payload).status_code == 409  # noqa: PLR2004, S101


def test_setup_validation(client: Any, token: Any) -> Any:  # noqa: ANN401
    """test_setup_validation。."""
    base = {"username": USERNAME, "password": PASSWORD, "token": token}
    assert client.post("/api/setup", json={**base, "domain": "not a domain"}).status_code == 400  # noqa: PLR2004, S101
    assert client.post("/api/setup", json={**base, "domain": DOMAIN, "password": "123"}).status_code == 400  # noqa: PLR2004, S101
    # v5.4.0 密码下限 6 -> 12: 11 位也要挡下来
    assert client.post("/api/setup", json={**base, "domain": DOMAIN, "password": "***"}).status_code == 400  # noqa: PLR2004, S101
    assert client.post("/api/setup", json={**base, "domain": DOMAIN, "username": "a"}).status_code == 400  # noqa: PLR2004, S101


def test_setup_empty_domain_falls_back_to_public_ip(client: Any, token: Any, home: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """v5.1.0 无域名首通: domain 留空自动回填公网 IP; 443 不开, 免域名节点照常可用."""
    from zeroproxy import apply, nginx_config, services  # noqa: PLC0415

    monkeypatch.setattr(
        services, "public_ip", lambda: {"ip": "203.0.113.5", "ok": True, "detail": "probe", "at": 1},
    )
    body = client.post(
        "/api/setup",
        json={"domain": "   ", "username": USERNAME, "password": PASSWORD, "token": token},
    ).json()
    assert body["ok"] is True, body  # noqa: S101

    state = config.load_state()
    assert state["domain"] == "203.0.113.5"  # noqa: S101
    assert state["cert"]["type"] == "selfsigned"  # noqa: S101
    assert state["nodes"]["vless-ws"] is False  # noqa: S101

    conf = nginx_config.build_nginx_conf(state)
    assert "listen 443 ssl" not in conf  # noqa: S101
    assert all(port != 443 for port, _proto, _name in apply._wanted_ports(state))  # noqa: S101, SLF001, PLR2004
    # 面板 8899 入口还在 (IP + 自签证书): 用户靠它进面板
    assert f"listen {config.PANEL_PORT} ssl http2;" in conf  # noqa: S101

    nodes = {n["id"]: n for n in body["nodes"]}
    assert nodes["vless-ws"]["enabled"] is False  # noqa: S101
    usable = [nid for nid, n in nodes.items() if n["enabled"]]
    assert len(usable) >= 3, usable  # noqa: S101, PLR2004
    for nid in ("vless-reality", "vless-xhttp", "hysteria2"):
        assert nid in usable, usable  # noqa: S101


def test_setup_empty_domain_without_public_ip_errors(client: Any, token: Any, monkeypatch: Any) -> Any:  # noqa: ANN401
    """留空域名且探测不到公网 IP: 400 + 大白话引导手动填 IP 或域名."""
    from zeroproxy import services  # noqa: PLC0415

    monkeypatch.setattr(services, "public_ip", lambda: {"ip": "", "ok": False, "detail": ""})
    monkeypatch.setattr(
        services, "refresh_public_ip", lambda timeout=5.0: {"ip": "", "ok": False, "detail": "offline"},  # noqa: ARG005
    )
    r = client.post(
        "/api/setup",
        json={"domain": "", "username": USERNAME, "password": PASSWORD, "token": token},
    )
    assert r.status_code == 400  # noqa: PLR2004, S101
    error = r.json()["error"]
    assert "手动填写" in error, error  # noqa: S101
    assert "203.0.113.5" in error, error  # noqa: S101


def test_ip_mode_domain_change_restores_443_and_ws_node(client: Any, token: Any, home: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """IP 直连后补填真实域名: 443 入口块与 vless-ws 节点自动恢复 (换域名流程闭环)."""
    from zeroproxy import nginx_config, services  # noqa: PLC0415

    monkeypatch.setattr(
        services, "public_ip", lambda: {"ip": "203.0.113.5", "ok": True, "detail": "probe", "at": 1},
    )
    body = client.post(
        "/api/setup",
        json={"domain": "", "username": USERNAME, "password": PASSWORD, "token": token},
    ).json()
    assert body["ok"] is True, body  # noqa: S101

    # 预检要求新域名解析到本机; 部署阶段没有 certbot, 非生产环境自签证书即继续
    monkeypatch.setattr(services, "resolve_host", lambda host: {"203.0.113.5"})  # noqa: ARG005
    r = client.post("/api/domain", json={"domain": "later.example.com"})
    body2 = r.json()
    assert r.status_code == 200, body2  # noqa: S101, PLR2004
    assert not body2.get("error"), body2  # noqa: S101

    state = config.load_state()
    assert state["domain"] == "later.example.com"  # noqa: S101
    assert state["nodes"]["vless-ws"] is True  # noqa: S101
    assert "listen 443 ssl" in nginx_config.build_nginx_conf(state)  # noqa: S101


def test_setup_certificate_wait_keeps_requests_and_bootstrap_entrypoint_alive(client: Any, token: Any, home: Any, monkeypatch: Any) -> Any:  # noqa: ANN401
    """证书申请期间不能持全局锁, 也不能提前把 IP 初始化入口改成 finished 配置。.

    certbot 在真实网络里可能等待数分钟。旧实现把整个 setup 包在 config.locked()
    内, 同时先写入 configured=true 和完整 nginx 配置; 结果其他请求被锁住, IP
    入口又被切到域名/8899。用户看到的就是“初始化页打不开”, 而且失败后无法重试。.
    .
    """
    from concurrent.futures import ThreadPoolExecutor  # noqa: PLC0415

    from zeroproxy import config, services  # noqa: PLC0415

    cert_started = threading.Event()
    release_cert = threading.Event()
    lock_acquired = threading.Event()
    cert_paths = config.paths()

    def slow_install_cert(host: str, timeout: int = 300) -> Any:  # noqa: ANN401, ARG001
        """slow_install_cert。."""
        cert_started.set()
        assert release_cert.wait(3), "测试没有释放证书等待"  # noqa: S101
        return True, "测试证书", {
            "type": "selfsigned",
            "issuer": "test",
            "cert_file": cert_paths["cert_file"],
            "key_file": cert_paths["cert_key"],
            "not_after": 4_000_000_000,
        }

    monkeypatch.setattr(services, "install_cert", slow_install_cert)
    payload = {"domain": DOMAIN, "username": USERNAME, "password": PASSWORD, "token": token}

    with ThreadPoolExecutor(max_workers=2) as pool:
        setup_future = pool.submit(client.post, "/api/setup", json=payload)
        assert cert_started.wait(3), "setup 没有进入证书申请步骤"  # noqa: S101

        def acquire_state_lock() -> Any:  # noqa: ANN401
            """acquire_state_lock。."""
            with config.locked():
                lock_acquired.set()

        probe = threading.Thread(target=acquire_state_lock, daemon=True)
        probe.start()
        try:
            assert lock_acquired.wait(0.5), "证书申请期间 setup 仍持有全局状态锁"  # noqa: S101
            assert config.load_state()["configured"] is False, "证书还没完成就提前提交了初始化状态"  # noqa: S101

            setup_conf = (home / "nginx" / "zeroproxy.conf").read_text(encoding="utf-8")
            assert DOMAIN in setup_conf, "初始化阶段的 nginx 配置没有接受待申请证书的域名"  # noqa: S101
            assert "listen 443" not in setup_conf, "证书还没完成就切换成了正式 nginx 配置"  # noqa: S101
        finally:
            release_cert.set()
        response = setup_future.result(timeout=10)

    assert response.status_code == 200, response.text  # noqa: PLR2004, S101
    assert config.load_state()["configured"] is True  # noqa: S101


def test_setup_rejects_untrusted_domain_certificate_in_production(client: Any, token: Any, home: Any, monkeypatch: Any) -> Any:  # noqa: ANN401
    """test_setup_rejects_untrusted_domain_certificate_in_production。."""
    from zeroproxy import apply, config, routes, services  # noqa: PLC0415

    monkeypatch.setattr(services, "is_prod", lambda: True)
    monkeypatch.setattr(services, "renew_hook_dir", lambda: str(home / "renew-hooks"))
    monkeypatch.setattr(services.shutil, "which", lambda name: name if name == "certbot" else None)
    monkeypatch.setattr(apply, "gen_setup_nginx", lambda *a, **kw: (True, "测试引导配置"))  # noqa: ARG005
    monkeypatch.setattr(apply, "gen_nginx", lambda *a, **kw: (True, "测试正式配置"))  # noqa: ARG005
    monkeypatch.setattr(apply, "restart_services", lambda *a, **kw: (True, "测试启动"))  # noqa: ARG005
    monkeypatch.setattr(apply, "verify_listeners", lambda *a, **kw: (True, "测试监听"))  # noqa: ARG005
    monkeypatch.setattr(routes, "_reload_nginx", lambda *a, **kw: (True, "测试重载"))  # noqa: ARG005
    failure = "The following error was encountered: Read-only file system: '/var/lib/letsencrypt'"

    def fail_certbot(cmd: Any, timeout: Any=120, env: Any=None) -> Any:  # noqa: ANN401
        """fail_certbot。."""
        if cmd[0] == "certbot":
            return False, failure
        return run(cmd, timeout, env)

    run = services.run
    monkeypatch.setattr(services, "run", fail_certbot)
    payload = {"domain": DOMAIN, "username": USERNAME, "password": PASSWORD, "token": token}
    response = client.post("/api/setup", json=payload, headers={"Host": "192.0.2.10"})

    assert response.status_code == 500  # noqa: PLR2004, S101
    assert response.json()["retryable"] is True  # noqa: S101
    assert "Read-only file system" in response.json()["error"]  # noqa: S101
    assert response.json()["steps"][-1]["ok"] is False  # noqa: S101
    assert config.load_state()["configured"] is False  # noqa: S101
    assert config.bootstrap_token() == token  # noqa: S101


def test_setup_certificate_failure_keeps_bootstrap_token_retryable(client: Any, token: Any, home: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """证书步骤异常时不能谎报初始化成功, 也不能消耗一次性引导令牌。."""
    from zeroproxy import config, services  # noqa: PLC0415

    def failed_install_cert(host: str, timeout: int = 300) -> Any:  # noqa: ANN401, ARG001
        """failed_install_cert。."""
        return False, "模拟 certbot 失败", {
            "type": "none", "issuer": "", "cert_file": "", "key_file": "", "not_after": 0,
        }

    monkeypatch.setattr(services, "install_cert", failed_install_cert)
    payload = {"domain": DOMAIN, "username": USERNAME, "password": PASSWORD, "token": token}
    response = client.post("/api/setup", json=payload)

    assert response.status_code == 500, response.text  # noqa: PLR2004, S101
    assert config.load_state()["configured"] is False  # noqa: S101
    assert config.bootstrap_token() == token  # noqa: S101


def test_external_command_timeout_kills_descendant_processes() -> Any:  # noqa: ANN401
    """子进程握着管道时, run() 也必须按 timeout 返回而不是永久挂住。."""
    from zeroproxy import services  # noqa: PLC0415

    started = time.monotonic()
    ok, detail = services.run(
        ["/bin/sh", "-c", "sleep 5 & wait"],
        timeout=1,
    )
    elapsed = time.monotonic() - started

    assert ok is False  # noqa: S101
    assert "超时" in detail  # noqa: S101
    assert elapsed < 3, f"命令超时没有真正终止子进程组, 耗时 {elapsed:.1f}s"  # noqa: PLR2004, S101


def test_setup_tells_frontend_when_domain_panel_is_not_ready(client: Any, token: Any, home: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """初始化是在 IP 页面 (自签证书) 上做的。.

    dry-run 拿不到真证书时, 后端必须明确说"域名面板还不可用 + 为什么", 前端才不会
    把用户跳到一个打不开、或者证书报错的地址上。.
    .
    """
    from zeroproxy import config, services  # noqa: PLC0415

    monkeypatch.setattr(
        services, "probe_public_panel",
        lambda domain, port, timeout=10.0: (True, f"https://{domain}:{port} 可达且证书受信任"),  # noqa: ARG005
    )
    payload = {"domain": DOMAIN, "username": USERNAME, "password": PASSWORD, "token": token}
    body = client.post("/api/setup", json=payload).json()
    redirect = body["redirect"]
    assert redirect["ready"] is False  # noqa: S101
    assert "Let's Encrypt" in redirect["reason"]  # noqa: S101
    assert DOMAIN in redirect["url"] and str(config.PANEL_PORT) in redirect["url"]  # noqa: PT018, S101


def test_setup_offers_handoff_when_cert_and_domain_are_ready(client: Any, token: Any, home: Any, monkeypatch: Any) -> Any:  # noqa: ANN401
    """真证书 + 域名真的能按浏览器方式访问到 → 告诉前端可以跳了 (带真实 URL)。."""
    import time as _time  # noqa: PLC0415

    from zeroproxy import services  # noqa: PLC0415

    calls = []

    def fake_install_cert(host: str, timeout: int = 300) -> Any:  # noqa: ANN401, ARG001
        """fake_install_cert。."""
        return True, "Let's Encrypt 证书已签发 (测试桩)", {
            "type": "letsencrypt",
            "issuer": "Let's Encrypt",
            "cert_file": str(home / "data" / "fullchain.pem"),
            "key_file": str(home / "data" / "privkey.pem"),
            "not_after": int(_time.time()) + 90 * 86400,
        }

    def fake_probe(domain: str, port: int, timeout: float = 10.0) -> Any:  # noqa: ANN401, ARG001
        """fake_probe。."""
        calls.append((domain, port))
        return True, f"https://{domain}:{port} 可达且证书受信任"

    monkeypatch.setattr(services, "install_cert", fake_install_cert)
    monkeypatch.setattr(services, "probe_public_panel", fake_probe)
    payload = {"domain": DOMAIN, "username": USERNAME, "password": PASSWORD, "token": token}
    body = client.post("/api/setup", json=payload).json()

    assert body["redirect"]["ready"] is True, body["redirect"]  # noqa: S101
    assert DOMAIN in body["redirect"]["url"]  # noqa: S101
    assert calls and calls[0][0] == DOMAIN          # 真的按域名探过一次, 不是无脑跳  # noqa: PT018, S101


def test_setup_offers_ip_fallback_when_the_bootstrap_page_was_plain_http(client: Any, token: Any, home: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """初始化是在 **80 端口的明文 HTTP 页**上做的 (见 install.sh), 而配置一落进 nginx,.
    那一页就不再提供面板 (80 只剩 ACME 与跳转)。.

    所以后端要告诉前端"HTTPS 入口在哪", 前端才能把人送过去 —— 否则用户会停在一个
    请求全部失效的页面上 (他看到的是伪装主页, 而不是"连接中断")。

    只在**从默认 HTTP 端口进来**时给: 本地 dev.sh / 回归脚本的面板自己就听在那个明文
    端口上 (Host 带 :8899), 不需要换地址, 也就不该被赶去没有人听的 https。.
    .
    """
    from zeroproxy import apply, routes, services  # noqa: PLC0415

    monkeypatch.setattr(services, "is_prod", lambda: True)
    monkeypatch.setattr(apply, "gen_setup_nginx", lambda *a, **kw: (True, "测试引导配置"))  # noqa: ARG005
    monkeypatch.setattr(apply, "gen_nginx", lambda *a, **kw: (True, "测试正式配置"))  # noqa: ARG005
    monkeypatch.setattr(routes, "_reload_nginx", lambda *a, **kw: (True, "测试重载"))  # noqa: ARG005
    ip = "192.0.2.10"
    payload = {"domain": ip, "username": USERNAME, "password": PASSWORD, "token": token}

    # (a) 80 端口进来 (Host 不带端口): 给 HTTPS 入口
    body = client.post("/api/setup", json=payload, headers={"host": ip}).json()
    assert body["redirect"]["ready"] is False  # noqa: S101
    assert body["redirect"]["secure_url"] == f"https://{ip}:{config.PANEL_PORT}/", body["redirect"]  # noqa: S101


def test_setup_does_not_force_https_on_the_panels_own_port(client: Any, token: Any, home: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """面板自己那个对外端口 (8899) 明文进来时**不该**被赶去 https —— 那是本地开发.
    (dev.sh / browser_check) 的形态: 它本来就一直听着这个明文端口。.
    """
    from zeroproxy import apply, routes, services  # noqa: PLC0415

    monkeypatch.setattr(services, "is_prod", lambda: True)
    monkeypatch.setattr(apply, "gen_setup_nginx", lambda *a, **kw: (True, "测试引导配置"))  # noqa: ARG005
    monkeypatch.setattr(apply, "gen_nginx", lambda *a, **kw: (True, "测试正式配置"))  # noqa: ARG005
    monkeypatch.setattr(routes, "_reload_nginx", lambda *a, **kw: (True, "测试重载"))  # noqa: ARG005
    payload = {"domain": "192.0.2.10", "username": USERNAME, "password": PASSWORD, "token": token}
    body = client.post(
        "/api/setup", json=payload, headers={"host": f"127.0.0.1:{config.PANEL_PORT}"},
    ).json()
    assert body["redirect"]["secure_url"] == "", body["redirect"]  # noqa: S101


def test_unverified_domain_is_never_the_ip_fallback(
    client: Any, token: Any, home: Any, monkeypatch: Any,  # noqa: ANN401, ARG001
) -> Any:  # noqa: ANN401
    """域名的 TLS 探测失败后，自动切换关闭，备用入口只用原 IP。."""
    from zeroproxy import apply, routes, services  # noqa: PLC0415

    monkeypatch.setattr(services, "is_prod", lambda: True)
    monkeypatch.setattr(apply, "gen_setup_nginx", lambda *a, **kw: (True, "测试引导配置"))  # noqa: ARG005
    monkeypatch.setattr(apply, "gen_nginx", lambda *a, **kw: (True, "测试正式配置"))  # noqa: ARG005
    monkeypatch.setattr(routes, "_reload_nginx", lambda *a, **kw: (True, "测试重载"))  # noqa: ARG005
    monkeypatch.setattr(
        services, "install_cert",
        lambda *a, **kw: (True, "已签发", {**config.DEFAULTS["cert"], "type": "letsencrypt"}),  # noqa: ARG005
    )
    monkeypatch.setattr(services, "probe_public_panel", lambda *a: (False, "443 TLS 验证失败"))  # noqa: ARG005
    payload = {"domain": DOMAIN, "username": USERNAME, "password": PASSWORD, "token": token}
    ip = "192.0.2.10"
    body = client.post("/api/setup", json=payload, headers={"host": ip, "x-forwarded-proto": "http"}).json()
    assert body["redirect"]["ready"] is False  # noqa: S101
    assert body["redirect"]["url"] == f"https://{DOMAIN}/panel", body["redirect"]  # noqa: S101
    assert body["redirect"]["secure_url"] == f"https://{ip}:{config.PANEL_PORT}/"  # noqa: S101


@pytest.mark.parametrize("payload, status, ready", [  # noqa: PT006
    (b'{"name":"ZeroProxy","version":"test"}', 200, True),
    (b"<html>Other service</html>", 200, False),
    (b"", 502, False),
])
def test_public_panel_probe_requires_the_panel_response(monkeypatch: Any, payload: Any, status: Any, ready: Any) -> Any:  # noqa: ANN401
    """test_public_panel_probe_requires_the_panel_response。."""
    from io import BytesIO  # noqa: PLC0415
    from urllib.error import HTTPError  # noqa: PLC0415

    from zeroproxy import services  # noqa: PLC0415

    def open_url(url: Any, timeout: Any) -> Any:  # noqa: ANN401, ARG001
        """open_url。."""
        if status != 200:  # noqa: PLR2004
            raise HTTPError(url, status, "Bad Gateway", None, None)
        response = BytesIO(payload)
        response.geturl = lambda: url
        response.status = status
        return response

    class _Opener:  # P3-3 后 probe 走禁重定向 opener
        def open(self, url: Any, timeout: Any = None) -> Any:  # noqa: ANN401
            return open_url(url, timeout)
    monkeypatch.setattr(services.urllib.request, "build_opener", lambda *a: _Opener())  # noqa: ARG005
    assert services.probe_public_panel(DOMAIN)[0] is ready  # noqa: S101


def test_panel_url_stays_https_when_the_page_itself_is_https(client: Any, token: Any, home: Any) -> Any:  # noqa: ANN401, ARG001
    """本来就是 https 进来 (域名面板 / https://<IP>:8899) 时, 基址当然还是 https。."""
    payload = {"domain": DOMAIN, "username": USERNAME, "password": PASSWORD, "token": token}
    body = client.post(
        "/api/setup",
        json=payload,
        headers={"x-forwarded-proto": "https", "host": f"{DOMAIN}:{config.PANEL_PORT}"},
    ).json()
    assert body["redirect"]["url"] == f"https://{DOMAIN}/panel", body["redirect"]  # noqa: S101


def test_panel_url_follows_the_request_when_there_is_no_nginx(client: Any, token: Any, home: Any) -> Any:  # noqa: ANN401, ARG001
    """没有 `X-Forwarded-Proto` = 没经过 nginx (本地 dev.sh / 回归脚本的面板自己就听在.
    明文端口上): 照旧跟着请求的 scheme 走 —— 别把开发验证赶去一个没有人听的 https。.
    """
    payload = {"domain": DOMAIN, "username": USERNAME, "password": PASSWORD, "token": token}
    body = client.post("/api/setup", json=payload).json()
    assert body["redirect"]["url"] == f"http://{DOMAIN}:{config.PANEL_PORT}", body["redirect"]  # noqa: S101


def test_subscription_links_are_https_on_the_panel_port_behind_nginx(client: Any, configured: Any) -> Any:  # noqa: ANN401, ARG001
    """订阅地址与"面板基址"是同一处算出来的 —— 初始化那一步修好了, 这里也要跟着对:.
    从 80 端口的明文页面打开仪表盘时给出的订阅地址也走标准 443 的
    `https://<域名>/panel/sub/…`, 与面板入口共用同一条反代路径。.
    """
    body = client.get("/api/dashboard", headers={"x-forwarded-proto": "http"}).json()
    assert body["panel_url"] == f"https://{DOMAIN}/panel", body["panel_url"]  # noqa: S101
    assert body["subscription_formats"]["base64"].startswith(  # noqa: S101
        f"https://{DOMAIN}/panel/sub/",
    ), body["subscription_formats"]


def test_finished_nginx_exposes_panel_on_standard_https_path(client: Any, configured: Any) -> Any:  # noqa: ANN401, ARG001
    """正式入口必须只用 443 `/panel/`, 不能依赖云安全组另行放行 8899。."""
    from zeroproxy import nginx_config  # noqa: PLC0415

    text = nginx_config.build_nginx_conf(config.load_state())
    assert "location = /panel" in text  # noqa: S101
    assert "location ^~ /panel/" in text  # noqa: S101
    assert "location ^~ /api/" in text  # noqa: S101
    assert "location ^~ /static/" in text  # noqa: S101
    assert f"https://{DOMAIN}/panel$request_uri" in text  # noqa: S101
    assert "keepalive 8;" in text  # noqa: S101
    assert 'proxy_set_header Connection "";' in text  # noqa: S101
    assert 'proxy_set_header Connection "upgrade";' in text  # noqa: S101


# ---------------------------------------------------------------- 鉴权

def test_dashboard_requires_auth(client: Any, configured: Any) -> Any:  # noqa: ANN401, ARG001
    """test_dashboard_requires_auth。."""
    client.post("/api/logout")
    assert client.get("/api/dashboard").status_code == 401  # noqa: PLR2004, S101


def test_login_rate_limit(client: Any, configured: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """登录限流按 2^n 秒退避, 封禁期间正确口令也不放行.

    用可控时钟代替真实时间 —— 以前这里靠真实墙钟: 第 4 次失败后封禁只有 2 秒, CI 忙时
    两次请求间隔超过 2 秒, 最后一条断言就随机拿到 200 (main 上真的红过一次)。
    """
    import zeroproxy.routes.common as routes_common  # noqa: PLC0415

    # 整数起点: 封禁时长是 int(now)+block, 带小数的时间会让"还剩多少秒"随机被截成 0。
    clock = {"now": float(int(time.time()))}
    monkeypatch.setattr(routes_common.time, "time", lambda: clock["now"])

    client.post("/api/logout")
    bad = {"username": USERNAME, "password": "nope"}
    for _ in range(3):
        assert client.post("/api/login", json=bad).status_code == 401  # noqa: PLR2004, S101
    fourth = client.post("/api/login", json=bad)
    assert fourth.status_code == 401  # noqa: PLR2004, S101
    assert int(fourth.headers["Retry-After"]) > 0      # 开始封禁  # noqa: S101
    clock["now"] += 0.5
    blocked = client.post("/api/login", json=bad)
    assert blocked.status_code == 429  # noqa: PLR2004, S101
    assert int(blocked.headers["Retry-After"]) > 0  # noqa: S101
    # 封禁期间即使密码正确也不放行
    assert client.post("/api/login", json={"username": USERNAME, "password": PASSWORD}).status_code == 429  # noqa: PLR2004, S101
    # 封禁到期 (2s) 后恢复
    clock["now"] += 10
    assert client.post("/api/login", json={"username": USERNAME, "password": PASSWORD}).status_code == 200  # noqa: PLR2004, S101


def test_login_success_and_logout_all(client: Any, configured: Any) -> Any:  # noqa: ANN401, ARG001
    """test_login_success_and_logout_all。."""
    client.post("/api/logout")
    assert client.post("/api/login", json={"username": USERNAME, "password": PASSWORD}).status_code == 200  # noqa: PLR2004, S101
    assert client.get("/api/dashboard").status_code == 200  # noqa: PLR2004, S101
    assert client.post("/api/logout-all").json()["cleared"] >= 1  # noqa: S101
    assert client.get("/api/dashboard").status_code == 401  # noqa: PLR2004, S101


def test_security_headers(client: Any) -> Any:  # noqa: ANN401
    """test_security_headers。."""
    response = client.get("/api/status")
    assert response.headers["X-Content-Type-Options"] == "nosniff"  # noqa: S101
    assert response.headers["X-Frame-Options"] == "DENY"  # noqa: S101
    assert "frame-ancestors 'none'" in response.headers["Content-Security-Policy"]  # noqa: S101


def test_csp_drops_unsafe_inline_but_whitelists_the_theme_bootstrap(client: Any) -> Any:  # noqa: ANN401
    """script-src / style-src 都不再放行 unsafe-inline, 但主题引导脚本必须仍然跑得起来。.

    前者是这次收紧的收益 (注入一个 <script> 已经执行不了); 后者是它的代价, 而且失败方式
    很安静 —— 脚本被拦下只会让深色模式退回浅色, 面板上几乎看不出来。所以哈希按 index.html
    的实际内容在启动时算, 并由这条测试盯住。

    style-src 同理: 收紧的收益是"注入 style 也执行不了", 代价是进度条 / 延迟条 / 流量条
    的宽度得改走 CSSOM —— 漏掉一处的样子是那条子永远停在 CSS 默认的 width:0, 页面上不报错。.
    .
    """
    import base64  # noqa: PLC0415
    import hashlib  # noqa: PLC0415

    from zeroproxy import main as zp_main  # noqa: PLC0415

    csp = client.get("/api/status").headers["Content-Security-Policy"]
    script_src = csp.split("script-src", 1)[1].split(";", 1)[0]
    assert "'unsafe-inline'" not in script_src, "script-src 不该再放行任意内联脚本"  # noqa: S101
    style_src = csp.split("style-src", 1)[1].split(";", 1)[0]
    assert "'unsafe-inline'" not in style_src, (  # noqa: S101
        "style-src 不该再放行内联 style —— 条状进度 / 流量宽度必须走 CSSOM (lib/dom.js 的 applyWidths)"
    )

    with open(os.path.join(zp_main._static_dir(), "index.html"), encoding="utf-8") as fh:  # noqa: PTH118, PTH123, SLF001
        html = fh.read()
    blocks = [
        body
        for attrs, body in zp_main._INLINE_SCRIPT_RE.findall(html)  # noqa: SLF001
        if "src=" not in attrs.lower()
    ]
    assert len(blocks) == 2, f"内联脚本应当只有主题引导 + 升级光幕旗标两段, 实际 {len(blocks)} 段"  # noqa: PLR2004, S101
    for body in blocks:
        digest = base64.b64encode(hashlib.sha256(body.encode("utf-8")).digest()).decode()
        assert f"'sha256-{digest}'" in script_src, "每段内联脚本的哈希都必须在白名单里, 否则对应脚本会静默失效"  # noqa: S101


def test_static_assets_are_versioned_and_never_heuristically_cached(client: Any) -> Any:  # noqa: ANN401
    """升级后"新卡片是个空壳、样式也是旧的"的根因, 以及它为什么不会再发生。.

    面板的静态资源以前由 StaticFiles 直接送出 —— 只带 Last-Modified/ETag, **没有
    Cache-Control**, 浏览器于是按启发式缓存处理 (可缓存"文件年龄的 10%")。升级后
    index.html 会立刻更新 (它自己带 no-cache), 但 /static/ 下的 JS/CSS 可能还是上一版:
    页面结构是新的、逻辑与样式是旧的 —— 用户看到的就是一个新卡片里什么都没有, 而且
    他不可能知道要强制刷新。

    两道防线: 资源地址带版本前缀 (升级后是浏览器没见过的 URL, 必然回源) + 整棵静态树
    no-cache (同 URL 的改动也拿得到, ETag 命中就是 304)。.
    .
    """
    from zeroproxy import __version__ as ver  # noqa: PLC0415

    html = client.get("/").text
    assert f"/static/v{ver}/app/main.js" in html, "模块入口必须带版本前缀"  # noqa: S101
    assert f"/static/v{ver}/app/style/components.css" in html, "样式表必须带版本前缀"  # noqa: S101
    assert 'src="/static/app/main.js"' not in html, "不该再有裸静态路径"  # noqa: S101

    versioned = client.get(f"/static/v{ver}/app/main.js")
    assert versioned.status_code == 200  # noqa: PLR2004, S101
    assert versioned.headers["cache-control"] == "no-cache"  # noqa: S101

    # 裸路径保留可用 (旧书签 / 外部引用), 但同样不许被缓存住  # noqa: ERA001
    bare = client.get("/static/app/main.js")
    assert bare.status_code == 200  # noqa: PLR2004, S101
    assert bare.headers["cache-control"] == "no-cache"  # noqa: S101


def test_index_page_revalidates_with_versioned_etag(client: Any) -> Any:  # noqa: ANN401
    """首页每次都回源校验, 但命中就只回 304 —— 升级后必须立刻换内容。."""
    first = client.get("/")
    etag = first.headers.get("etag", "")
    assert etag.startswith('W/"'), etag  # noqa: S101
    from zeroproxy import __version__ as ver  # noqa: PLC0415

    assert ver in etag, "版本号要在 ETag 里, 否则升级后可能命中旧缓存"  # noqa: S101
    again = client.get("/", headers={"If-None-Match": etag})
    assert again.status_code == 304  # noqa: PLR2004, S101
    assert again.content == b""  # noqa: S101


# ---------------------------------------------------------------- 订阅

def test_subscription_base64_contains_all_enabled_nodes(client: Any, configured: Any) -> Any:  # noqa: ANN401
    """test_subscription_base64_contains_all_enabled_nodes。."""
    body = client.get(configured["subscription_url"].replace("http://testserver", "")).text
    text = base64.b64decode(body).decode()
    links = text.splitlines()
    assert len(links) == 5  # noqa: PLR2004, S101
    assert links[0].startswith("vless://") and "security=reality" in links[0]  # noqa: PT018, S101
    assert "type=xhttp" in links[1]  # noqa: S101
    assert "type=ws" in links[2]  # noqa: S101
    assert links[3].startswith("trojan://")  # noqa: S101
    assert links[4].startswith("hysteria2://")  # noqa: S101


def test_hysteria_link_carries_password_only_and_hop_ports(client: Any, configured: Any) -> Any:  # noqa: ANN401
    """官方客户端把 `user:pass@` 整串当作 auth, 而服务端是整串比较口令。."""
    from zeroproxy import config as _config  # noqa: PLC0415

    state = _config.load_state()
    hy_password = state["hysteria_password"]
    path = configured["subscription_url"].split("testserver")[-1]
    text = base64.b64decode(client.get(path).text).decode()
    hy = [line for line in text.splitlines() if line.startswith("hysteria2://")][0]  # noqa: RUF015
    assert f"hysteria2://{hy_password}@" in hy               # 只写口令, 没有 admin:  # noqa: S101
    assert "admin:" not in hy  # noqa: S101
    assert f":{configured['ports']['hysteria']}" in hy  # noqa: S101
    assert ":30001,31001,32001" not in hy                   # authority 端口必须是单个整数  # noqa: S101
    assert "mport=30001%2C31001%2C32001" in hy              # 跳跃列表只放在 mport  # noqa: S101
    assert "insecure=1" in hy  # noqa: S101


def test_base64_subscription_uris_have_parseable_integer_ports(client: Any, configured: Any) -> Any:  # noqa: ANN401
    """订阅 URI 必须能被标准解析器读取; Shadowrocket 不接受逗号端口。."""
    path = configured["subscription_url"].split("testserver")[-1]
    text = base64.b64decode(client.get(path).text).decode()
    for line in text.splitlines():
        parsed = urlsplit(line)
        assert parsed.hostname == DOMAIN  # noqa: S101
        assert isinstance(parsed.port, int), line.split("#", 1)[0]  # noqa: S101


def test_subscription_clash_is_valid_yaml(client: Any, configured: Any) -> Any:  # noqa: ANN401
    """test_subscription_clash_is_valid_yaml。."""
    yaml = pytest.importorskip("yaml")
    path = configured["subscription_url"].split("testserver")[-1] + "?format=clash"
    response = client.get(path)
    assert response.status_code == 200  # noqa: PLR2004, S101
    assert response.headers["content-type"].startswith("text/yaml")  # noqa: S101
    profile = yaml.safe_load(response.text)
    proxies = profile["proxies"]
    types = {p["type"] for p in proxies}
    assert {"vless", "trojan", "hysteria2"} <= types  # noqa: S101
    reality = [p for p in proxies if "reality-opts" in p][0]  # noqa: RUF015
    assert reality["network"] == "tcp" and reality["flow"] == "xtls-rprx-vision"  # noqa: PT018, S101
    hy = [p for p in proxies if p["type"] == "hysteria2"][0]  # noqa: RUF015
    assert hy["ports"] == "30001,31001,32001" and hy["sni"] == DOMAIN  # noqa: PT018, S101
    assert profile["proxy-groups"] and profile["rules"][-1].startswith("MATCH")  # noqa: PT018, S101


def test_subscription_singbox_is_valid_json(client: Any, configured: Any) -> Any:  # noqa: ANN401
    """test_subscription_singbox_is_valid_json。."""
    path = configured["subscription_url"].split("testserver")[-1] + "?format=singbox"
    response = client.get(path)
    assert response.status_code == 200  # noqa: PLR2004, S101
    profile = json.loads(response.text)
    outbounds = profile["outbounds"]
    types = {o["type"] for o in outbounds}
    assert {"vless", "trojan", "hysteria2", "direct"} <= types  # noqa: S101
    reality = [o for o in outbounds if o.get("tls", {}).get("reality", {}).get("enabled")][0]  # noqa: RUF015
    assert reality["flow"] == "xtls-rprx-vision"  # noqa: S101
    hy = [o for o in outbounds if o["type"] == "hysteria2"][0]  # noqa: RUF015
    assert hy["server_ports"] == ["30001:30001", "31001:31001", "32001:32001"]  # noqa: S101


def test_subscription_headers(client: Any, configured: Any) -> Any:  # noqa: ANN401
    """test_subscription_headers。."""
    path = configured["subscription_url"].split("testserver")[-1]
    response = client.get(path)
    assert response.headers["profile-update-interval"] == "12"  # noqa: S101
    assert response.headers["cache-control"] == "no-store"  # noqa: S101


def test_invalid_token_404(client: Any, configured: Any) -> Any:  # noqa: ANN401, ARG001
    """test_invalid_token_404。."""
    assert client.get("/sub/definitely-wrong-token").status_code == 404  # noqa: PLR2004, S101


def test_subscription_survives_all_nodes_disabled(client: Any, configured: Any) -> Any:  # noqa: ANN401
    """节点全关时订阅也必须能被客户端加载。.

    策略组只能引用真实存在的组: `♻️ 自动选择` 只在有节点时才生成, 而
    `🚀 节点选择` 曾经无条件引用它 —— mihomo / sing-box 遇到不存在的组会直接
    拒绝整份订阅, 用户看到的是"把节点全关掉之后订阅就坏了"。.
    .
    """
    yaml = pytest.importorskip("yaml")

    for node_id in ("vless-reality", "vless-xhttp", "vless-ws", "trojan", "hysteria2"):
        assert client.post(f"/api/nodes/{node_id}/toggle").status_code == 200  # noqa: PLR2004, S101

    path = configured["subscription_url"].split("testserver")[-1]
    clash = yaml.safe_load(client.get(f"{path}?format=clash").text)
    assert clash["proxies"] == []  # noqa: S101
    groups = {g["name"] for g in clash["proxy-groups"]}
    for group in clash["proxy-groups"]:
        for member in group["proxies"]:
            assert member in groups or member in ("DIRECT", "REJECT", "REJECT-DROP"), (group["name"], member)  # noqa: S101

    singbox = json.loads(client.get(f"{path}?format=singbox").text)
    tags = {o["tag"] for o in singbox["outbounds"]}
    for out in singbox["outbounds"]:
        for member in out.get("outbounds", []):
            assert member in tags, (out["tag"], member)  # noqa: S101


def test_panel_index_revalidates(client: Any) -> Any:  # noqa: ANN401
    """面板首页必须每次回源校验。.

    只带 Last-Modified/ETag 而不带 Cache-Control 时浏览器会启发式缓存, 升级后
    面板可能还在跑旧版前端 —— 表现就是"明明修了按钮还是卡"。.
    .
    """
    response = client.get("/")
    assert response.status_code == 200  # noqa: PLR2004, S101
    assert response.headers["cache-control"] == "no-cache"  # noqa: S101


# ---------------------------------------------------------------- 分流模板

def _sub(client: Any, configured: Any, fmt: Any="clash", extra: Any="") -> Any:  # noqa: ANN401
    path = configured["subscription_url"].split("testserver")[-1]
    response = client.get(f"{path}?format={fmt}{extra}")
    assert response.status_code == 200, response.text  # noqa: PLR2004, S101
    return response


def test_routing_template_defaults_to_smart(client: Any, configured: Any) -> Any:  # noqa: ANN401, ARG001
    """默认即「智能分流」, 面板把三个模板都暴露给前端。."""
    from zeroproxy import share_links  # noqa: PLC0415

    dash = client.get("/api/dashboard").json()
    assert dash["routing"]["template"] == "smart"  # noqa: S101
    assert [t["id"] for t in dash["routing"]["templates"]] == list(share_links.TEMPLATES)  # noqa: S101
    state = config.load_state()
    assert state["routing"]["template"] == "smart"  # noqa: S101


def test_clash_templates(client: Any, configured: Any) -> Any:  # noqa: ANN401
    """test_clash_templates。."""
    yaml = pytest.importorskip("yaml")

    smart = yaml.safe_load(_sub(client, configured).text)
    rules = "\n".join(smart["rules"])
    assert "GEOSITE,category-ads-all" in rules and "GEOSITE,cn," in rules  # noqa: PT018, S101
    assert "GEOIP,LAN," in rules and "GEOIP,CN," in rules  # noqa: PT018, S101
    assert smart["rules"][-1] == "MATCH,🐟 漏网之鱼"  # noqa: S101
    # 策略组矩阵: 自动选择、节点选择、AI 服务、国际流媒体、落地节点、直连、广告拦截、漏网之鱼
    assert [g["name"] for g in smart["proxy-groups"]] == [  # noqa: S101
        "♻️ 自动选择",
        "🚀 节点选择",
        "🤖 AI 服务",
        "🎬 国际流媒体",
        "🌍 落地节点",
        "🎯 全球直连",
        "🛑 广告拦截",
        "🐟 漏网之鱼",
    ]
    assert smart["geox-url"]["geoip"].startswith("https://")  # noqa: S101

    # global: 只拦广告, 其余全走节点
    glob = yaml.safe_load(_sub(client, configured, extra="&rules=global").text)
    grules = "\n".join(glob["rules"])
    assert "GEOSITE,category-ads-all" in grules  # noqa: S101
    assert "GEOSITE,cn," not in grules and "GEOIP,CN," not in grules  # noqa: PT018, S101
    assert glob["rules"][-1] == "MATCH,🚀 节点选择"  # noqa: S101

    # direct: 不引用任何 geo 规则 (客户端零下载)
    direct = yaml.safe_load(_sub(client, configured, extra="&rules=direct").text)
    assert direct["rules"] == ["MATCH,🐟 漏网之鱼"]  # noqa: S101
    assert direct["proxy-groups"][-1]["proxies"][0] == "DIRECT"  # noqa: S101


def test_groups_carry_entry_health_judgement() -> Any:  # noqa: ANN401
    """策略组必须带**健康判定** —— "哪条入口能通"要由内核自己判, 不能等人去点。.

    起因是一次真机故障: 一台入口 IP 被按比例丢包 (新建连接约 37% 直接超时), 而
    `♻️ 自动选择` 是 300 秒才探一次的 url-test, 落地组还是不探速的 select ——
    面板上一切绿灯, 全屋的表现却是"网页开一半、App/视频一直转圈", 设备越多越明显。

    修法两条:
      * `♻️ 自动选择`: 周期 300 → 60 秒, 且 lazy=false (没被选中也照测);
      * 落地组: 两条以上链用 fallback，保持入口故障切换，避免测速抖动改变登录出口。 # noqa: RUF002.
    .
    """
    two = ["ZeroProxy 链式 · 美国", "ZeroProxy 链式 · 香港", "ZeroProxy VLESS Reality"]
    groups = {g["name"]: g for g in share_links._groups_for(two, "smart")}  # noqa: SLF001

    auto = groups[share_links.G_AUTO]
    assert auto["type"] == "url-test"  # noqa: S101
    assert auto["interval"] == 60, "300 秒太慢: 入口按比例丢包时五分钟里全屋都卡着"  # noqa: PLR2004, S101
    assert auto["lazy"] is False, "lazy 时不选中就不探, 等于没有健康判据"  # noqa: S101

    landing = groups[share_links.G_LANDING]
    assert landing["type"] == "fallback", "保留故障切换，不按延迟频繁更换登录出口"  # noqa: RUF001, S101
    assert landing["proxies"] == ["ZeroProxy 链式 · 美国", "ZeroProxy 链式 · 香港"]  # noqa: S101
    assert landing["interval"] == 60 and landing["lazy"] is False  # noqa: PLR2004, PT018, S101

    # 只有一条链: 没有选择余地, 保持 select, 行为与从前完全一致
    one = {g["name"]: g for g in share_links._groups_for(["ZeroProxy 链式 · 美国"], "smart")}  # noqa: SLF001
    assert one[share_links.G_LANDING]["type"] == "select"  # noqa: S101
    assert one[share_links.G_LANDING]["proxies"][-1] == share_links.G_SELECT  # noqa: S101

    # 没有任何链式节点: 兜底成员必须是"节点选择", 否则组会空掉 (mihomo 直接拒绝加载)
    none = {g["name"]: g for g in share_links._groups_for(["ZeroProxy VLESS Reality"], "smart")}  # noqa: SLF001
    assert none[share_links.G_LANDING]["type"] == "select"  # noqa: S101
    assert none[share_links.G_LANDING]["proxies"] == [share_links.G_SELECT]  # noqa: S101


def test_cn_app_direct_layer_survives_without_geo_data(client: Any, configured: Any) -> Any:  # noqa: ANN401
    """国内热门 App (微信 / 支付宝 / 银联 …) 的直连规则**不依赖分流数据库**。.

    两件事一起守:
      * 有数据库时, 它们在 geo 规则之前 —— 显式域名优先于分类匹配;
      * 没有数据库时 (路由器降级路径) 它们**必须还在**。这一条是真机踩出来的:
        降级配置以前一条国内直连规则都没有, 全屋流量 (含微信 / 支付宝 / 小程序)
        都被丢进节点, 表现成"国内网站、公众号、小程序都打不开或很慢"。.
    .
    """
    from zeroproxy import share_links  # noqa: PLC0415

    yaml = pytest.importorskip("yaml")
    must = (
        "qq.com", "servicewechat.com", "qpic.cn",
        "alipay.com", "alipayobjects.com", "cup62.cn",
    )

    smart = yaml.safe_load(_sub(client, configured).text)
    rules = "\n".join(smart["rules"])
    for d in must:
        assert f"DOMAIN-SUFFIX,{d},🎯 全球直连" in rules, d  # noqa: S101
    # 显式域名必须排在通用分类之前: geosite:cn 里没有 alipay.cn / cup62.cn 这类域名
    assert rules.index("DOMAIN-SUFFIX,alipay.com,") < rules.index("GEOSITE,cn,")  # noqa: S101
    assert rules.index("DOMAIN-SUFFIX,qq.com,") < rules.index("GEOIP,CN,")  # noqa: S101

    # 降级 (拿不到数据库) 时: 一条 geo 规则都不许有, 但国内 App 直连层必须原样保留
    degraded = share_links.clash_profile(config.load_state(), "smart", geo=False)
    assert "GEOSITE," not in degraded and "GEOIP,CN" not in degraded  # noqa: PT018, S101
    for d in must:
        assert f"DOMAIN-SUFFIX,{d},🎯 全球直连" in degraded, d  # noqa: S101
    assert degraded.rstrip().endswith("MATCH,🐟 漏网之鱼")  # noqa: S101


def test_only_known_geosite_categories_are_emitted(client: Any, configured: Any) -> Any:  # noqa: ANN401
    """配置里出现的 GEOSITE 分类必须都在白名单里。.

    这条不是形式主义: 实测 mihomo v1.19.32 遇到数据里不存在的分类, 不是"跳过这条
    规则", 而是**整份配置加载失败** (`list … not found in geosite.dat` →
    `configuration file test failed`)。分类名拼错 = 客户端直接起不来, 比"分流不准"
    严重得多, 所以在这里把它钉死。.
    .
    """
    from zeroproxy import share_links  # noqa: PLC0415

    yaml = pytest.importorskip("yaml")
    known = (
        {"category-ads-all", "private"}
        | set(share_links.CN_DIRECT_GEOSITES)
        | set(share_links.LANDING_GEOSITES)
    )
    # 白名单本身不能退化成空集合 (否则断言变成永真)  # noqa: ERA001
    assert {"cn", "tencent", "netflix"} <= known  # noqa: S101
    smart = yaml.safe_load(_sub(client, configured).text)
    used = {r.split(",")[1] for r in smart["rules"] if r.startswith("GEOSITE,")}
    assert used and used <= known, used - known  # noqa: PT018, S101


def test_singbox_templates_download_rule_set_directly(client: Any, configured: Any) -> Any:  # noqa: ANN401
    """远程 rule-set 必须直连下载 —— 否则节点不可达时 sing-box 直接起不来。.

    实测 (见 docs/RESEARCH.md): 不指定 download_detour 时 sing-box 会拿默认出站
    (也就是节点) 去下载 rule-set, 节点不通就 FATAL。.
    .
    """
    from zeroproxy import share_links  # noqa: PLC0415

    profile = json.loads(_sub(client, configured, fmt="singbox").text)
    route = profile["route"]
    assert {rs["tag"] for rs in route["rule_set"]} == {  # noqa: S101
        tag for tag, _ in share_links.smart_rule_sets()
    }
    assert {rs["tag"] for rs in route["rule_set"]} >= {"ads", "cn", "cn-ip"}  # noqa: S101
    assert all(rs["download_detour"] == "direct" for rs in route["rule_set"])  # noqa: S101
    assert all(rs["url"].startswith("https://") for rs in route["rule_set"])  # noqa: S101
    assert profile["experimental"]["cache_file"]["enabled"] is True  # noqa: S101
    # 默认格式面向 1.8~1.15 的通用写法, 不能出现 1.14 才有的字段
    assert "http_clients" not in profile and "default_http_client" not in route  # noqa: PT018, S101
    assert route["final"] == "🚀 节点选择"  # noqa: S101
    assert {o["tag"] for o in profile["outbounds"]} >= {"direct", "♻️ 自动选择", "🚀 节点选择"}  # noqa: S101

    # 与 Clash 侧同一套语义: 落地组存在且兜底到"节点选择"; 落地规则早于国内直连;
    # 国内 App 直连那批是**内联域名**, 不依赖 rule-set (拿不到数据也生效)。
    landing = [o for o in profile["outbounds"] if o["tag"] == "🌍 落地节点"]
    assert landing and landing[0]["outbounds"][-1] == "🚀 节点选择"  # noqa: PT018, S101
    order = json.dumps(route["rules"], ensure_ascii=False)
    assert order.index("chatgpt.com") < order.index("qq.com")  # noqa: S101
    cn_rule = [r for r in route["rules"] if r.get("domain_suffix") == list(share_links.CN_DIRECT_DOMAINS)]
    assert cn_rule and cn_rule[0]["outbound"] == "🎯 全球直连"  # noqa: PT018, S101
    assert any("cn-ip" in r.get("rule_set", []) for r in route["rules"])  # noqa: S101

    glob = json.loads(_sub(client, configured, fmt="singbox", extra="&rules=global").text)
    assert [rs["tag"] for rs in glob["route"]["rule_set"]] == ["ads"]  # noqa: S101
    assert glob["route"]["final"] == "🚀 节点选择"  # noqa: S101

    direct = json.loads(_sub(client, configured, fmt="singbox", extra="&rules=direct").text)
    assert "rule_set" not in direct["route"]  # noqa: S101
    assert "experimental" not in direct                # 无下载也就无需缓存  # noqa: S101
    assert direct["route"]["final"] == "🐟 漏网之鱼"  # noqa: S101
    assert direct["route"]["rules"][-1]["outbound"] == "🎯 全球直连"  # noqa: S101


def test_ip_purity_routing_and_outbound_strategy(client: Any, configured: Any) -> Any:  # noqa: ANN401
    """防 IP 纯净度检测失败与高纯净度服务断连。.

    核心保障:
      1. GEOIP,CN 必须带 no-resolve, 避免境外域名在 fake-ip 下触发国内 DNS 泄漏与污染
      2. 严格风控、高纯净度检测及人机验证域名显式走落地
      3. fake-ip-filter 移除 STUN/WebRTC, 杜绝浏览器通过 WebRTC 暴露国内真实 IP
      4. Xray freedom 出站强制 domainStrategy: UseIPv4, 避免 VPS 机房 IPv6 导致连接超时或风控拦截
      5. 多服务器模式 (skeleton) 落地组用 select 兜底, 避免 url-test 在无链式节点时测活失败.
    .
    """
    from zeroproxy import config, share_links, xray_config  # noqa: PLC0415

    yaml = pytest.importorskip("yaml")
    smart = yaml.safe_load(_sub(client, configured).text)
    rules = smart["rules"]

    # 1. GEOIP,CN 必须带 no-resolve
    assert "GEOIP,CN,🎯 全球直连,no-resolve" in rules  # noqa: S101

    # 2. 关键高纯净度与人机验证域名在 LANDING_DOMAINS 中且走落地
    purity_domains = (
        "challenges.cloudflare.com",
        "turnstile.cloudflare.com",
        "scamalytics.com",
        "iphey.com",
        "browserleaks.com",
        "whoer.net",
        "ipinfo.io",
        "stripe.com",
    )
    for d in purity_domains:
        assert d in share_links.LANDING_DOMAINS  # noqa: S101
        assert f"DOMAIN-SUFFIX,{d},🌍 落地节点" in rules  # noqa: S101

    # 3. fake-ip-filter 中不得含有 stun / webrtc 旁路
    for f in share_links.ROUTER_FAKE_IP_FILTER:
        assert "stun" not in f and "webrtc" not in f  # noqa: PT018, S101

    # 4. xray 出站 freedom 强制 UseIPv4
    state = config.load_state()
    xray_cfg = xray_config.build_xray_config(state)
    direct_out = next(o for o in xray_cfg["outbounds"] if o.get("tag") == "direct")
    assert direct_out["protocol"] == "freedom"  # noqa: S101
    assert direct_out.get("settings", {}).get("domainStrategy") == "UseIPv4"  # noqa: S101

    # 5. skeleton 模式下 G_LANDING 为 select 类型
    skel = yaml.safe_load(share_links.router_skeleton(state, "smart"))
    landing_grp = next(g for g in skel["proxy-groups"] if g["name"] == share_links.G_LANDING)
    assert landing_grp["type"] == "select"  # noqa: S101
    assert share_links.G_SELECT in landing_grp["proxies"]  # noqa: S101


def test_singbox_next_format_uses_http_client(client: Any, configured: Any) -> Any:  # noqa: ANN401
    """`?format=singbox-next` 面向 sing-box ≥1.14 (download_detour 已废弃)。."""
    from zeroproxy import share_links  # noqa: PLC0415

    profile = json.loads(_sub(client, configured, fmt="singbox-next").text)
    assert profile["http_clients"] == [{"tag": share_links.DEFAULT_HTTP_CLIENT}]  # noqa: S101
    assert profile["route"]["default_http_client"] == share_links.DEFAULT_HTTP_CLIENT  # noqa: S101
    assert "download_detour" not in json.dumps(profile)  # noqa: S101
    assert profile["experimental"]["cache_file"]["enabled"] is True  # noqa: S101


def test_singbox_next_top_level_keys_accepted_by_windows_whitelist(client: Any, configured: Any) -> Any:  # noqa: ANN401
    """回归: singbox-next 顶层键必须在 Windows 白名单内 (Win 1.0.11 真机)."""
    import re  # noqa: PLC0415
    from pathlib import Path  # noqa: PLC0415

    profile = json.loads(_sub(client, configured, fmt="singbox-next").text)
    src = (Path(__file__).parents[2] / "windows/src-tauri/src/services/service_host.rs").read_text()
    m = re.search(r"const ALLOWED_TOP_LEVEL_KEYS[^=]*= &\[([^\]]*)\]", src, re.DOTALL)
    assert m, "Windows 白名单常量未找到"  # noqa: S101
    allowed = set(re.findall(r'"([^"]+)"', m.group(1)))
    assert "http_clients" in allowed, "白名单缺 http_clients (1.14 顶层键)"  # noqa: S101
    assert set(profile) <= allowed, f"服务端顶层键 {set(profile) - allowed} 未被 Windows 白名单放行"  # noqa: S101
    assert profile["route"]["default_http_client"] == "bootstrap-direct"  # noqa: S101


def test_routing_template_setting_persists_without_service_restart(client: Any, configured: Any) -> Any:  # noqa: ANN401
    """test_routing_template_setting_persists_without_service_restart。."""
    response = client.post("/api/settings", json={"template": "global"})
    assert response.status_code == 200, response.text  # noqa: PLR2004, S101
    steps = {s["name"]: s for s in response.json()["steps"]}
    assert steps["切换分流模板"]["ok"] is True  # noqa: S101
    assert "未重载服务" in steps["切换分流模板"]["detail"]  # noqa: S101
    assert "重载服务 (nginx/xray/hysteria2)" not in steps  # noqa: S101

    assert config.load_state()["routing"]["template"] == "global"  # noqa: S101
    assert client.get("/api/dashboard").json()["routing"]["template"] == "global"  # noqa: S101
    yaml = pytest.importorskip("yaml")
    assert yaml.safe_load(_sub(client, configured).text)["rules"][-1] == "MATCH,🚀 节点选择"  # noqa: S101


def test_routing_template_validation_and_override(client: Any, configured: Any) -> Any:  # noqa: ANN401
    # 非法模板: 设置接口拒绝, URL 参数则忽略 (回落到已保存的模板)
    """test_routing_template_validation_and_override。."""
    assert client.post("/api/settings", json={"template": "turbo"}).status_code == 400  # noqa: PLR2004, S101
    yaml = pytest.importorskip("yaml")
    fallback = yaml.safe_load(_sub(client, configured, extra="&rules=turbo").text)
    assert "GEOSITE,cn," in "\n".join(fallback["rules"])   # 仍是 smart  # noqa: S101
    # URL 参数覆盖不改变面板设置
    _sub(client, configured, extra="&rules=direct")
    assert config.load_state()["routing"]["template"] == "smart"  # noqa: S101


def test_precision_template(client: Any, configured: Any) -> Any:  # noqa: ANN401
    """精细分流模板: 支持 AI 服务、国际流媒体、落地节点与国内生态独立选路。."""
    yaml = pytest.importorskip("yaml")
    res = client.post("/api/settings", json={"template": "precision"})
    assert res.status_code == 200, res.text  # noqa: PLR2004, S101
    assert config.load_state()["routing"]["template"] == "precision"  # noqa: S101

    clash = yaml.safe_load(_sub(client, configured).text)
    group_names = [g["name"] for g in clash["proxy-groups"]]
    assert "🤖 AI 服务" in group_names  # noqa: S101
    assert "🎬 国际流媒体" in group_names  # noqa: S101
    assert "🌍 落地节点" in group_names  # noqa: S101
    assert "🎯 全球直连" in group_names  # noqa: S101
    assert "🛑 广告拦截" in group_names  # noqa: S101
    rules_text = "\n".join(clash["rules"])
    assert "DOMAIN-SUFFIX,chatgpt.com,🤖 AI 服务" in rules_text  # noqa: S101
    assert "DOMAIN-SUFFIX,netflix.com,🎬 国际流媒体" in rules_text  # noqa: S101
    assert "DOMAIN-SUFFIX,qq.com,🎯 全球直连" in rules_text  # noqa: S101


def test_custom_rules_persists_and_applies(client: Any, configured: Any) -> Any:  # noqa: ANN401
    """用户自定义分流规则: 0 重载热生效、支持域名/CIDR、并在 Clash 与 sing-box 订阅中优先匹配。."""
    yaml = pytest.importorskip("yaml")
    custom_payload = {
        "custom_rules": {
            "direct": ["internal.company.com", "10.0.0.0/8", "https://*.intranet.local/path"],
            "block": ["telemetry.bad.org"],
            "ai": ["custom-llm.ai"],
            "streaming": ["custom-video.tv"],
            "landing": ["special-bank.com"],
            "proxy": ["custom-proxy.org"],
        },
    }
    res = client.post("/api/settings", json=custom_payload)
    assert res.status_code == 200, res.text  # noqa: PLR2004, S101
    steps = {s["name"]: s for s in res.json()["steps"]}
    assert "更新分流规则" in steps or "切换分流模板" in steps  # noqa: S101
    assert "重载服务 (nginx/xray/hysteria2)" not in steps  # noqa: S101

    state = config.load_state()
    rules = state["routing"]["custom_rules"]
    assert "internal.company.com" in rules["direct"]  # noqa: S101
    assert "10.0.0.0/8" in rules["direct"]  # noqa: S101
    assert "intranet.local" in rules["direct"]  # 规范化清理  # noqa: S101
    assert "telemetry.bad.org" in rules["block"]  # noqa: S101

    # Clash 订阅中的 Layer 0.5 验证
    clash = yaml.safe_load(_sub(client, configured).text)
    c_rules = "\n".join(clash["rules"])
    assert "DOMAIN-SUFFIX,internal.company.com,🎯 全球直连" in c_rules  # noqa: S101
    assert "IP-CIDR,10.0.0.0/8,🎯 全球直连,no-resolve" in c_rules  # noqa: S101
    assert "DOMAIN-SUFFIX,telemetry.bad.org,🛑 广告拦截" in c_rules  # noqa: S101
    assert "DOMAIN-SUFFIX,custom-llm.ai,🤖 AI 服务" in c_rules  # noqa: S101
    assert "DOMAIN-SUFFIX,special-bank.com,🌍 落地节点" in c_rules  # noqa: S101

    # 自定义规则必须排在通用广告与 geo 规则之前
    assert c_rules.index("telemetry.bad.org") < c_rules.index("GEOSITE,category-ads-all")  # noqa: S101

    # sing-box 订阅验证
    sb = json.loads(_sub(client, configured, fmt="singbox").text)
    sb_str = json.dumps(sb["route"]["rules"], ensure_ascii=False)
    assert "internal.company.com" in sb_str  # noqa: S101
    assert "telemetry.bad.org" in sb_str  # noqa: S101


def test_routing_simulation_endpoint(client: Any, configured: Any) -> Any:  # noqa: ANN401, ARG001
    """分流命中模拟查询接口 (GET /api/routing/test)。."""
    # 1. 常见海外 AI 核心服务
    r_ai = client.get("/api/routing/test?target=chatgpt.com").json()["result"]
    assert r_ai["group"] == "🤖 AI 服务"  # noqa: S101
    assert r_ai["action"] == "proxy"  # noqa: S101

    # 2. 国际流媒体
    r_media = client.get("/api/routing/test?target=www.netflix.com").json()["result"]
    assert r_media["group"] == "🎬 国际流媒体"  # noqa: S101
    assert r_media["action"] == "proxy"  # noqa: S101

    # 3. 国内应用生态
    r_cn = client.get("/api/routing/test?target=mp.weixin.qq.com").json()["result"]
    assert r_cn["group"] == "🎯 全球直连"  # noqa: S101
    assert r_cn["action"] == "direct"  # noqa: S101

    # 4. 私有内网 IP
    r_lan = client.get("/api/routing/test?target=192.168.1.1").json()["result"]
    assert r_lan["group"] == "🎯 全球直连"  # noqa: S101
    assert r_lan["action"] == "direct"  # noqa: S101

    # 5. 自定义规则优先命中
    client.post("/api/settings", json={
        "custom_rules": {
            "direct": ["my-special-site.xyz"],
            "block": ["ad-tracker.io"],
        },
    })
    r_custom = client.get("/api/routing/test?target=my-special-site.xyz").json()["result"]
    assert r_custom["group"] == "🎯 全球直连"  # noqa: S101
    assert "自定义强制直连白名单" in r_custom["reason"]  # noqa: S101

    r_block = client.get("/api/routing/test?target=ad-tracker.io").json()["result"]
    assert r_block["group"] == "🛑 广告拦截"  # noqa: S101
    assert r_block["action"] == "reject"  # noqa: S101


def test_ad_blocking_matrix_and_allowlist(client: Any, configured: Any) -> Any:  # noqa: ANN401, PLR0915
    """广告拦截三维防护体系 (商业广告/隐私追踪/恶意挖矿) 与防误杀白名单验证。."""
    from zeroproxy import config  # noqa: PLC0415

    yaml = pytest.importorskip("yaml")

    # 1. 默认状态: 三维全开，白名单为空  # noqa: RUF003
    st = config.load_state()
    geo = st.get("geodata", {})
    assert geo.get("block_ads") is True  # noqa: S101
    assert geo.get("block_tracking") is True  # noqa: S101
    assert geo.get("block_malicious") is True  # noqa: S101
    assert geo.get("ad_allowlist") == []  # noqa: S101

    # 2. 默认订阅规则验证: 包含商业广告、追踪与恶意挖矿规则
    sub_text = _sub(client, configured).text
    clash = yaml.safe_load(sub_text)
    rules_text = "\n".join(clash["rules"])
    assert "GEOSITE,category-ads-all,🛑 广告拦截" in rules_text  # noqa: S101
    assert "DOMAIN-SUFFIX,pangolin-sdk.com,🛑 广告拦截" in rules_text  # noqa: S101
    assert "DOMAIN-SUFFIX,umeng.com,🛑 广告拦截" in rules_text  # noqa: S101
    assert "DOMAIN-SUFFIX,telemetry.microsoft.com,🛑 广告拦截" in rules_text  # noqa: S101
    assert "DOMAIN-SUFFIX,coinhive.com,🛑 广告拦截" in rules_text  # noqa: S101

    # sing-box 默认也包含 ads rule_set 与内置追踪域名
    sb_profile = json.loads(_sub(client, configured, fmt="singbox").text)
    sb_rules_str = json.dumps(sb_profile["route"]["rules"], ensure_ascii=False)
    assert '{"rule_set": ["ads"], "action": "reject"}' in sb_rules_str  # noqa: S101
    assert "umeng.com" in sb_rules_str  # noqa: S101
    assert "coinhive.com" in sb_rules_str  # noqa: S101

    # 3. 路由模拟器测试
    r_ad = client.get("/api/routing/test?target=pangolin-sdk.com").json()["result"]
    assert r_ad["group"] == "🛑 广告拦截"  # noqa: S101
    assert r_ad["action"] == "reject"  # noqa: S101
    assert "商业广告" in r_ad["reason"]  # noqa: S101

    r_track = client.get("/api/routing/test?target=telemetry.microsoft.com").json()["result"]
    assert r_track["group"] == "🛑 广告拦截"  # noqa: S101
    assert r_track["action"] == "reject"  # noqa: S101
    assert "防追踪" in r_track["reason"]  # noqa: S101

    r_mal = client.get("/api/routing/test?target=coinhive.com").json()["result"]
    assert r_mal["group"] == "🛑 广告拦截"  # noqa: S101
    assert r_mal["action"] == "reject"  # noqa: S101
    assert "恶意软件" in r_mal["reason"]  # noqa: S101

    # 4. 配置白名单与关闭隐私防追踪
    res = client.post("/api/settings", json={
        "ad_allowlist": ["googleadservices.com", "https://*.metrics.apple.com/stat"],
        "block_tracking": False,
    })
    assert res.status_code == 200  # noqa: PLR2004, S101
    fresh_st = config.load_state()
    fresh_geo = fresh_st["geodata"]
    assert "googleadservices.com" in fresh_geo["ad_allowlist"]  # noqa: S101
    assert "metrics.apple.com" in fresh_geo["ad_allowlist"]  # noqa: S101
    assert fresh_geo["block_tracking"] is False  # noqa: S101

    # 5. 白名单放行优先权验证
    clash_allow = yaml.safe_load(_sub(client, configured).text)
    c_rules = clash_allow["rules"]
    allow_idx = c_rules.index("DOMAIN-SUFFIX,googleadservices.com,🎯 全球直连")
    ads_idx = c_rules.index("GEOSITE,category-ads-all,🛑 广告拦截")
    assert allow_idx < ads_idx, "白名单必须排在广告拦截规则之前！"  # noqa: RUF001, S101
    # 追踪规则在关闭后不再下发
    assert "DOMAIN-SUFFIX,umeng.com,🛑 广告拦截" not in c_rules  # noqa: S101

    # sing-box 白名单优先放行验证
    sb_allow = json.loads(_sub(client, configured, fmt="singbox").text)
    sb_str = json.dumps(sb_allow["route"]["rules"], ensure_ascii=False)
    assert sb_str.index("googleadservices.com") < sb_str.index('"rule_set": ["ads"]')  # noqa: S101

    # 模拟器白名单防误杀反馈验证
    r_unblock = client.get("/api/routing/test?target=googleadservices.com").json()["result"]
    assert r_unblock["group"] == "🎯 全球直连"  # noqa: S101
    assert r_unblock["action"] == "direct"  # noqa: S101
    assert "白名单" in r_unblock["reason"]  # noqa: S101


# ---------------------------------------------------------------- 节点操作

def test_toggle_node_updates_subscription(client: Any, configured: Any) -> Any:  # noqa: ANN401
    """test_toggle_node_updates_subscription。."""
    path = configured["subscription_url"].split("testserver")[-1]
    assert len(base64.b64decode(client.get(path).text).decode().splitlines()) == 5  # noqa: PLR2004, S101

    body = client.post("/api/nodes/vless-ws/toggle").json()
    assert body["nodes"][2]["enabled"] is False  # noqa: S101
    text = base64.b64decode(client.get(path).text).decode()
    assert "type=ws" not in text and len(text.splitlines()) == 4  # noqa: PLR2004, PT018, S101

    client.post("/api/nodes/vless-ws/toggle")
    assert len(base64.b64decode(client.get(path).text).decode().splitlines()) == 5  # noqa: PLR2004, S101


def test_toggle_hysteria_hopping_scales_ports(client: Any, configured: Any, home: Any) -> Any:  # noqa: ANN401
    """test_toggle_hysteria_hopping_scales_ports。."""
    yaml = pytest.importorskip("yaml")
    conf = (home / "hysteria" / "config.yaml").read_text()
    assert 'listen: "0.0.0.0:30001,31001,32001"' in conf  # noqa: S101
    assert "masquerade:" in conf and "rewriteHost: true" in conf  # noqa: PT018, S101
    parsed = yaml.safe_load(conf)
    assert parsed["listen"] == "0.0.0.0:30001,31001,32001"  # noqa: S101
    assert parsed["masquerade"]["proxy"]["url"] == "https://www.microsoft.com/"  # noqa: S101
    assert parsed["tls"]["cert"].endswith("hysteria/cert.pem")  # noqa: S101

    body = client.post("/api/hysteria/hopping").json()
    assert body["hysteria_hopping"] is False  # noqa: S101
    conf = (home / "hysteria" / "config.yaml").read_text()
    assert 'listen: "0.0.0.0:30001"' in conf  # noqa: S101
    assert yaml.safe_load(conf)["listen"] == "0.0.0.0:30001"  # noqa: S101
    path = configured["subscription_url"].split("testserver")[-1]
    text = base64.b64decode(client.get(path).text).decode()
    hy = [line for line in text.splitlines() if line.startswith("hysteria2://")][0]  # noqa: RUF015
    assert ":30001?" in hy  # noqa: S101


def test_unknown_node_404(client: Any, configured: Any) -> Any:  # noqa: ANN401, ARG001
    """test_unknown_node_404。."""
    assert client.post("/api/nodes/nope/toggle").status_code == 404  # noqa: PLR2004, S101


def test_toggle_hopping_realigns_ports_after_a_port_change(client: Any, configured: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """回归: 主端口改过之后再打开端口跳跃, 跳跃区间必须跟着主端口走 ——.
    否则面板显示 40002, Hysteria 实际监听的还是上一轮的 40001/41001/42001。.
    """
    from zeroproxy import services  # noqa: PLC0415

    monkeypatch.setattr(services, "port_available", lambda port, proto="tcp": True)  # noqa: ARG005
    # 先关掉跳跃, 趁它关着改主端口 (关着时不会重排区间)  # noqa: ERA001
    assert client.post("/api/hysteria/hopping").json()["hysteria_hopping"] is False  # noqa: S101
    assert client.post("/api/settings", json={"ports": {"hysteria2": 40001}}).status_code == 200  # noqa: PLR2004, S101
    assert client.post("/api/settings", json={"ports": {"hysteria2": 40002}}).status_code == 200  # noqa: PLR2004, S101
    assert config.load_state()["hysteria_ports"] == [30001, 31001, 32001]  # noqa: S101

    body = client.post("/api/hysteria/hopping").json()
    assert body["hysteria_hopping"] is True  # noqa: S101
    assert body["hysteria_ports"] == [40002, 41002, 42002]  # noqa: S101
    assert config.load_state()["ports"]["hysteria"] == 40002  # noqa: PLR2004, S101


def test_settings_port_change_also_opens_the_firewall(client: Any, configured: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """换了端口就要让 ufw 跟上 (install.sh 只放行默认端口), 并把这一步写进结果清单。."""
    from zeroproxy import services  # noqa: PLC0415

    opened: list[tuple[int, str]] = []
    monkeypatch.setattr(
        services,
        "open_firewall_port",
        lambda port, proto="tcp": opened.append((int(port), proto)) or f"ufw 已放行 {port}/{proto}",
    )
    body = client.post("/api/settings", json={"ports": {"trojan": 9443}}).json()
    assert opened == [(9443, "tcp")]  # noqa: S101
    step = [s for s in body["steps"] if s["name"] == "放行新端口 9443/tcp"]
    assert step and step[0]["ok"] is True, body["steps"]  # noqa: PT018, S101


def test_settings_update_sni_and_port(client: Any, configured: Any, home: Any) -> Any:  # noqa: ANN401, ARG001
    """test_settings_update_sni_and_port。."""
    response = client.post(
        "/api/settings", json={"reality_sni": "www.cloudflare.com", "ports": {"trojan": 9443}},
    )
    assert response.status_code == 200, response.text  # noqa: PLR2004, S101
    body = response.json()
    assert body["reality"]["server_name"] == "www.cloudflare.com"  # noqa: S101
    assert body["reality"]["dest"] == "www.cloudflare.com:443"  # noqa: S101
    trojan = [n for n in body["nodes"] if n["id"] == "trojan"][0]  # noqa: RUF015
    assert trojan["port"] == 9443  # noqa: PLR2004, S101

    from zeroproxy import xray_config  # noqa: PLC0415
    from zeroproxy.config import load_state  # noqa: PLC0415

    state = load_state()
    trojan_inbound = [i for i in xray_config.build_xray_config(state)["inbounds"] if i["tag"] == "trojan"][0]  # noqa: RUF015
    assert trojan_inbound["port"] == 9443  # noqa: PLR2004, S101
    # Trojan 已在 streamSettings 终结 TLS, fallbacks 必须转向明文 HTTP 80 端口
    assert trojan_inbound["settings"]["fallbacks"][0]["dest"] == "www.cloudflare.com:80"  # noqa: S101


def test_settings_rejects_bad_input(client: Any, configured: Any) -> Any:  # noqa: ANN401, ARG001
    """test_settings_rejects_bad_input。."""
    assert client.post("/api/settings", json={"reality_sni": "not a host"}).status_code == 400  # noqa: PLR2004, S101
    assert client.post("/api/settings", json={"masquerade_url": "ftp://x"}).status_code == 400  # noqa: PLR2004, S101
    assert client.post("/api/settings", json={"ports": {"trojan": 70000}}).status_code == 400  # noqa: PLR2004, S101
    assert client.post("/api/settings", json={"ports": {"vless-ws": 8443}}).status_code == 400  # noqa: PLR2004, S101
    assert client.post("/api/settings", json={"ports": {}}).status_code == 400  # noqa: PLR2004, S101


def test_settings_rejects_duplicate_ports(client: Any, configured: Any) -> Any:  # noqa: ANN401, ARG001
    """一次请求把两个节点改成同一个端口必须当场拦下。.

    以前只看"单个端口能不能 bind" —— 端口还没被任何进程占用时, 两个节点改成
    同一个端口都会通过, 直到落地时 `xray -test` 报重复端口, 面板上只剩一句
    含糊的失败。.
    .
    """
    same = client.post(
        "/api/settings", json={"ports": {"vless-reality": 9444, "vless-xhttp": 9444}},
    )
    assert same.status_code == 400, same.text  # noqa: PLR2004, S101
    assert "同时占用" in same.json()["error"]  # noqa: S101

    # 挪到别的节点正在用的端口 (对方并没有腾出来) 同样不行 —— dry-run 下没有进程
    # 在监听, 只能靠"改完之后的整张端口表"发现
    assert client.post("/api/settings", json={"ports": {"vless-reality": 8445}}).status_code == 400  # noqa: PLR2004, S101
    # 也不能抢 WS 回环 / Stats API 的端口
    assert client.post("/api/settings", json={"ports": {"vless-reality": 6000}}).status_code == 400  # noqa: PLR2004, S101
    assert client.post("/api/settings", json={"ports": {"vless-reality": 10085}}).status_code == 400  # noqa: PLR2004, S101
    # 失败不能留下半截状态
    state = config.load_state()
    assert state["ports"]["reality"] == 8443 and state["ports"]["xhttp"] == 8445  # noqa: PLR2004, PT018, S101


def test_settings_allows_swapping_two_node_ports(client: Any, configured: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """两个节点对调端口必须允许 —— 它们会一起腾空。.

    探测单个端口时看到的是"自己正在监听" (Linux 上绑在 INADDR_ANY 的监听 socket
    会挡住任何本地地址的 bind), 老写法会把这种正常换端口也拦下来。这里把
    port_available 换成"本机节点端口都算被占", 模拟生产环境。.
    .
    """
    from zeroproxy import services  # noqa: PLC0415

    listening = {int(port) for port in config.load_state()["ports"].values()}
    monkeypatch.setattr(
        services, "port_available", lambda port, proto="tcp": int(port) not in listening,  # noqa: ARG005
    )
    response = client.post("/api/settings", json={"ports": {"vless-reality": 8444, "trojan": 8443}})
    assert response.status_code == 200, response.text  # noqa: PLR2004, S101
    state = config.load_state()
    assert state["ports"]["reality"] == 8444 and state["ports"]["trojan"] == 8443  # noqa: PLR2004, PT018, S101


# ---------------------------------------------------------------- 诊断 / 二维码

def test_diagnose_reports_checks(client: Any, configured: Any) -> Any:  # noqa: ANN401, ARG001
    """test_diagnose_reports_checks。."""
    body = client.get("/api/diagnose").json()
    names = [c["name"] for c in body["checks"]]
    assert "Xray 配置" in names and "TLS 证书" in names  # noqa: PT018, S101
    assert body["summary"].endswith("项通过")  # noqa: S101
    xray = [c for c in body["checks"] if c["name"] == "Xray 配置"][0]  # noqa: RUF015
    assert xray["ok"] is True  # noqa: S101


def test_diagnose_does_not_flag_own_listening_ports(client: Any, configured: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """生产机上"端口占用"只能报别的进程, 不能把本机核心自己的监听算成冲突。.

    Linux 上绑在 INADDR_ANY 的监听 socket 会挡住任何本地地址的 bind, 所以只看
    `port_available` 的话, 健康的生产机每次诊断都会把 4 个节点端口全报成"被占用"。.
    .
    """
    from zeroproxy import services  # noqa: PLC0415

    own_ports = {int(port) for port in config.load_state()["ports"].values()}
    monkeypatch.setattr(services, "is_prod", lambda: True)
    monkeypatch.setattr(
        services, "port_available", lambda port, proto="tcp": int(port) not in own_ports,  # noqa: ARG005
    )
    monkeypatch.setattr(
        services,
        "port_owner",
        lambda port, proto="tcp": "hysteria" if proto == "udp" else "xray",  # noqa: ARG005
    )
    checks = {c["name"]: c for c in client.get("/api/diagnose").json()["checks"]}
    assert checks["端口占用"]["ok"] is True, checks["端口占用"]  # noqa: S101

    # 端口被别的进程抢走时必须报出来 (带上进程名)  # noqa: ERA001
    monkeypatch.setattr(services, "port_owner", lambda port, proto="tcp": "evilproc")  # noqa: ARG005
    checks = {c["name"]: c for c in client.get("/api/diagnose").json()["checks"]}
    assert checks["端口占用"]["ok"] is False  # noqa: S101
    assert "evilproc" in checks["端口占用"]["detail"]  # noqa: S101


def test_repair_regenerates_configs(client: Any, configured: Any) -> Any:  # noqa: ANN401, ARG001
    """test_repair_regenerates_configs。."""
    body = client.post("/api/repair").json()
    assert [s["name"] for s in body["steps"]][:2] == [  # noqa: S101
        "校验 Reality 密钥与伪装目标", "重新生成 Xray 配置"]
    assert all(s["ok"] for s in body["steps"]), body["steps"]  # noqa: S101


def test_qr_endpoints(client: Any, configured: Any) -> Any:  # noqa: ANN401, ARG001
    """test_qr_endpoints。."""
    assert client.get("/api/nodes/hysteria2/qr?size=4").headers["content-type"] == "image/png"  # noqa: S101
    assert client.get("/api/subscription/qr?size=4").headers["content-type"] == "image/png"  # noqa: S101
    assert client.get("/api/nodes/nope/qr").status_code == 404  # noqa: PLR2004, S101


def test_qr_endpoints_support_svg_for_screen(client: Any, configured: Any) -> Any:  # noqa: ANN401, ARG001
    """面板里的二维码走矢量: 位图被 CSS 缩到卡片宽度后会糊, 手机上扫码容易失败。.

    同时保留 PNG 后缀行为 (「保存图片」按钮和既有调用方要位图)。.
    .
    """
    for url in ("/api/nodes/vless-reality/qr?img=svg",
                "/api/subscription/qr?img=svg&format=clash"):
        resp = client.get(url)
        assert resp.status_code == 200, url  # noqa: PLR2004, S101
        assert resp.headers["content-type"].startswith("image/svg+xml"), url  # noqa: S101
        body = resp.content.decode()
        assert "<svg" in body and "viewBox" in body        # 有 viewBox 才能无级缩放  # noqa: PT018, S101
        assert 'shape-rendering="crispEdges"' in body      # 硬边方块, 不做抗锯齿  # noqa: S101
        assert resp.headers["cache-control"] == "no-store"  # noqa: S101
    # 未知 img 值退回 PNG (不能让"保存图片"拿到一张坏图)
    assert client.get("/api/nodes/vless-reality/qr?img=bogus").headers["content-type"] == "image/png"  # noqa: S101


def test_traffic_unavailable_without_xray(client: Any, configured: Any) -> Any:  # noqa: ANN401, ARG001
    """test_traffic_unavailable_without_xray。."""
    body = client.get("/api/traffic").json()
    assert body.get("available") is not True  # noqa: S101


# ---------------------------------------------------------------- 状态与产物

def test_state_file_permissions_and_version(configured: Any, home: Any) -> Any:  # noqa: ANN401, ARG001
    """test_state_file_permissions_and_version。."""
    from zeroproxy import config  # noqa: PLC0415

    state_path = home / "data" / "state.json"
    assert oct(state_path.stat().st_mode)[-3:] == "600"  # noqa: S101
    state = json.loads(state_path.read_text())
    assert state["version"] == config.STATE_VERSION  # noqa: S101
    assert "login_failures" in state and "audit" in state  # noqa: PT018, S101


def test_state_db_imports_legacy_json_and_survives_json_delete(home: Any) -> Any:  # noqa: ANN401
    """v4.0.0: 仅 state.json 时 load 导入并可用; 删 JSON 后仍从 state.db 读到。."""
    from zeroproxy import config  # noqa: PLC0415

    (home / "data").mkdir(parents=True, exist_ok=True)
    (home / "data" / "state.json").write_text(json.dumps({"version": 1, "configured": True, "domain": "db.example.com"}))
    state = config.load_state()
    assert state["domain"] == "db.example.com"  # noqa: S101
    config.save_state(state)  # 写入 DB + JSON 镜像
    assert (home / "data" / "state.db").exists()  # noqa: S101
    os.remove(home / "data" / "state.json")  # noqa: PTH107
    assert config.load_state()["domain"] == "db.example.com"  # noqa: S101


def test_state_migrates_v1_layout(home: Any) -> Any:  # noqa: ANN401
    """v1 的 state.json (缺少 xhttp / masquerade / 统计字段) 必须能平滑升级。."""
    from zeroproxy import config  # noqa: PLC0415

    (home / "data").mkdir(parents=True, exist_ok=True)
    (home / "data" / "state.json").write_text(
        json.dumps({"version": 1, "configured": True, "domain": "old.example.com",
                    "nodes": {"vless-reality": True, "vless-ws": True, "trojan": False,
                              "hysteria2": True}}),
    )
    state = config.load_state()
    assert state["version"] == config.STATE_VERSION  # noqa: S101
    assert state["ports"]["xhttp"] == 8445  # noqa: PLR2004, S101
    assert state["nodes"]["vless-xhttp"] is True          # 新节点自动补默认值  # noqa: S101
    assert state["hysteria_masquerade"]["enabled"] is True  # noqa: S101
    assert state["reality"]["server_name"] == "www.cloudflare.com"  # noqa: S101
    # v2 → v3 新增的 GeoIP 分流字段同样自动补齐
    assert state["geodata"]["enabled"] is False  # noqa: S101
    assert state["geodata"]["block_private"] is True  # noqa: S101
    # 分流模板是纯增量字段 (补默认值即 smart), 老状态不需要版本迁移
    assert state["routing"]["template"] == "smart"  # noqa: S101


def test_generated_xray_config_matches_enabled_nodes(client: Any, configured: Any, home: Any) -> Any:  # noqa: ANN401, ARG001
    """test_generated_xray_config_matches_enabled_nodes。."""
    from zeroproxy import config, xray_config  # noqa: PLC0415

    state = config.load_state()
    cfg = xray_config.build_xray_config(state)
    tags = [i["tag"] for i in cfg["inbounds"]]
    assert tags == ["vless-reality", "vless-xhttp", "vless-ws", "trojan", "api"]  # noqa: S101

    # 关掉一个节点后, 对应入站消失, API 入站保留 (面板靠它读流量)
    state["nodes"]["vless-xhttp"] = False
    tags = [i["tag"] for i in xray_config.build_xray_config(state)["inbounds"]]
    assert tags == ["vless-reality", "vless-ws", "trojan", "api"]  # noqa: S101

    # 全部关闭时不保留 API 入站
    for nid in state["nodes"]:
        state["nodes"][nid] = False
    assert xray_config.build_xray_config(state)["inbounds"] == []  # noqa: S101


def test_xray_config_with_real_binary(client: Any, configured: Any, home: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """指定 ZP_XRAY_BIN 时, 用真实 Xray 校验生成配置 (含 XHTTP + Stats API)。."""
    import os  # noqa: PLC0415

    binary = os.environ.get("ZP_XRAY_BIN")
    if not binary or not os.path.exists(binary):  # noqa: PTH110
        pytest.skip("未提供 ZP_XRAY_BIN")
    monkeypatch.setenv("ZP_XRAY_BIN", binary)
    from zeroproxy import config, services, xray_config  # noqa: PLC0415

    xray_config.write_xray_config(config.load_state())
    ok, detail = services.xray_config_test()
    assert ok, detail  # noqa: S101


# ---------------------------------------------------------------- Reality 密钥体系

def _legacy_ed25519_pair() -> tuple[str, str]:
    """复刻 v2.3.2 及更早版本 crypto.new_reality_keys() 的产物 (Ed25519)。."""
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: PLC0415
    from cryptography.hazmat.primitives.serialization import (  # noqa: PLC0415
        Encoding,
        NoEncryption,
        PrivateFormat,
        PublicFormat,
    )

    key = Ed25519PrivateKey.generate()
    private_key = base64.urlsafe_b64encode(
        key.private_bytes(Encoding.Raw, PrivateFormat.Raw, NoEncryption()),
    ).decode().rstrip("=")
    public_key = base64.urlsafe_b64encode(
        key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw),
    ).decode().rstrip("=")
    return private_key, public_key


def test_reality_keys_are_paired_x25519(home: Any) -> Any:  # noqa: ANN401, ARG001
    """回归: REALITY 只认 X25519, 且服务端私钥必须与下发客户端的 pbk 是同一对。.

    历史 bug: 用 Ed25519 生成密钥 → 服务端与订阅里的 pbk 对不上 → Xray 每次握手
    都失败 (客户端日志 "received real certificate", 疑似 MITM), 而服务一直是
    active、面板显示"运行中" —— 4 个 TCP 节点全不通, 只有 Hysteria 2 可达。.
    .
    """
    from zeroproxy import crypto  # noqa: PLC0415

    private_key, public_key, short_id = crypto.new_reality_keys()
    assert crypto.reality_public_from_private(private_key) == public_key  # noqa: S101
    assert crypto.reality_key_valid(private_key, public_key)  # noqa: S101
    assert len(private_key) == 43 and len(public_key) == 43   # base64url 无填充的 32B  # noqa: PLR2004, PT018, S101
    assert len(short_id) == 8  # noqa: PLR2004, S101

    legacy_private, legacy_public = _legacy_ed25519_pair()
    assert not crypto.reality_key_valid(legacy_private, legacy_public)  # noqa: S101
    assert not crypto.reality_key_valid(public_key, public_key)      # 公私钥错位  # noqa: S101
    assert not crypto.reality_key_valid("!!!not-base64!!!", public_key)  # noqa: S101
    assert not crypto.reality_key_valid("", public_key)  # noqa: S101
    assert not crypto.reality_key_valid(private_key, "")  # noqa: S101


def test_apply_migrates_legacy_reality_keys(client: Any, home: Any, configured: Any) -> Any:  # noqa: ANN401, ARG001
    """旧 state 里的 Ed25519 密钥对必须在落地时被自动换成 X25519 (升级即自愈)。."""
    from zeroproxy import apply, crypto  # noqa: PLC0415

    state = config.load_state()
    state["reality"]["private_key"], state["reality"]["public_key"] = _legacy_ed25519_pair()
    state["reality"]["short_id"] = "a1b2c3d4"
    config.save_state(state)

    steps = apply.reapply(state)

    assert steps[0]["name"] == "校验 Reality 密钥与伪装目标" and steps[0]["ok"] is True  # noqa: PT018, S101
    assert "X25519" in steps[0]["detail"] and "重新生成" in steps[0]["detail"]  # noqa: PT018, S101
    assert crypto.reality_key_valid(state["reality"]["private_key"], state["reality"]["public_key"])  # noqa: S101
    assert state["reality"]["short_id"] == "a1b2c3d4"        # sid 本身合法, 保留原值  # noqa: S101

    # 幂等: 已经是合法密钥时不动它 (否则每次落地都换 pbk, 客户端订阅白拉)
    again = apply.reapply(state)
    assert again[0]["ok"] is True and "有效" in again[0]["detail"]  # noqa: PT018, S101


def test_apply_migrates_legacy_masquerade_target(client: Any, home: Any, configured: Any) -> Any:  # noqa: ANN401, ARG001
    """旧默认伪装目标 www.microsoft.com 的证书链 8273 字节 > REALITY 的 8KB 缓冲,.
    握手必然失败 (真机实测 `REALITY: processed invalid connection ... handshake did
    not complete successfully`) → 落地时自动换成新默认值; 用户自己改过的不动。.
    """
    from zeroproxy import apply  # noqa: PLC0415

    state = config.load_state()
    state["reality"]["dest"] = config.LEGACY_REALITY_DEST
    state["reality"]["server_name"] = config.LEGACY_REALITY_SNI
    config.save_state(state)

    steps = apply.reapply(state)

    assert steps[0]["ok"] is True and "8KB" in steps[0]["detail"]  # noqa: PT018, S101
    assert state["reality"]["dest"] == config.DEFAULT_REALITY_DEST  # noqa: S101
    assert state["reality"]["server_name"] == config.DEFAULT_REALITY_SNI  # noqa: S101
    assert config.DEFAULT_REALITY_DEST == "www.cloudflare.com:443"   # 实测握手通过  # noqa: S101

    # 用户自选目标不得被改写 (哪怕它同样有问题, 用户要能看到自己选的)  # noqa: ERA001
    state["reality"]["dest"] = state["reality"]["server_name"] = "www.samsung.com"
    state["reality"]["dest"] = "www.samsung.com:443"
    config.save_state(state)
    apply.reapply(state)
    assert state["reality"]["server_name"] == "www.samsung.com"  # noqa: S101


def test_apply_reapply_leaves_valid_targets_alone(client: Any, home: Any, configured: Any) -> Any:  # noqa: ANN401, ARG001
    """test_apply_reapply_leaves_valid_targets_alone。."""
    from zeroproxy import apply  # noqa: PLC0415

    state = config.load_state()
    before = (state["reality"]["dest"], state["reality"]["server_name"])
    detail = apply.reapply(state)[0]["detail"]
    assert (state["reality"]["dest"], state["reality"]["server_name"]) == before  # noqa: S101
    assert "非已知问题值" in detail  # noqa: S101


def test_reinstall_restarts_unchanged_cores_after_configuration_checks(client: Any, configured: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """test_reinstall_restarts_unchanged_cores_after_configuration_checks。."""
    from zeroproxy import apply  # noqa: PLC0415

    calls = []
    monkeypatch.setattr(apply, "_config_digests", lambda: {"xray": "same", "hysteria": "same"})
    monkeypatch.setattr(apply, "restart_services",
                        lambda state, timeout, *, changed: (calls.append(changed) is None, "ok"))  # noqa: ARG005
    assert not apply.failures(apply.reapply(config.load_state(), restart_cores=True))  # noqa: S101
    assert calls == [{"xray", "hysteria"}]  # noqa: S101

    monkeypatch.setattr(apply, "gen_xray", lambda *args, **kwargs: (False, "bad config"))  # noqa: ARG005
    assert apply.failures(apply.reapply(config.load_state(), restart_cores=True))  # noqa: S101
    assert len(calls) == 1  # noqa: S101


def test_apply_restores_missing_cert_files(client: Any, home: Any, configured: Any) -> Any:  # noqa: ANN401, ARG001
    """证书文件丢了要能自己补回来 —— 否则 nginx -t 必失败 (换机恢复备份的典型场景)。."""
    from zeroproxy import apply  # noqa: PLC0415

    state = config.load_state()
    for key in ("cert_file", "key_file"):
        os.remove(state["cert"][key])  # noqa: PTH107
    # 备份里留着旧机器的 Let's Encrypt 路径, 但本机没有那份私钥
    state["cert"]["type"] = "letsencrypt"
    config.save_state(state)

    steps = apply.reapply(state)
    assert steps[0]["ok"] is True, steps[0]  # noqa: S101
    assert "自签" in steps[0]["detail"], steps[0]  # noqa: S101
    assert state["cert"]["type"] == "selfsigned"  # noqa: S101
    assert os.path.exists(state["cert"]["cert_file"])  # noqa: PTH110, S101
    assert os.path.exists(state["cert"]["key_file"])  # noqa: PTH110, S101


@pytest.mark.skipif(not os.environ.get("ZP_XRAY_BIN"), reason="需要真实 xray 二进制 (ZP_XRAY_BIN)")
def test_reality_keys_match_real_xray(home: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """最硬的校验: 用真实 `xray x25519 -i <私钥>` 反推公钥, 必须与 state 里的 pbk 一致。."""
    import subprocess  # noqa: PLC0415

    from zeroproxy import crypto, services  # noqa: PLC0415

    binary = services.bin_path("xray")
    private_key, public_key, _ = crypto.new_reality_keys()
    proc = subprocess.run(  # noqa: S603
        [binary, "x25519", "-i", private_key], capture_output=True, text=True, timeout=30,
    check=False)
    assert proc.returncode == 0, proc.stderr  # noqa: S101
    line = next(ln for ln in proc.stdout.splitlines() if "PublicKey" in ln)
    assert line.split(":", 1)[1].strip() == public_key  # noqa: S101


# ---------------------------------------------------------------- 节点延迟探测

def test_probe_endpoint_reports_every_node(client: Any, configured: Any) -> Any:  # noqa: ANN401, ARG001
    """测速接口: 即使内核没在跑也要给出每个节点的结论, 而不是 500。."""
    response = client.get("/api/probe?force=1")
    assert response.status_code == 200  # noqa: PLR2004, S101
    body = response.json()
    assert {n["node"] for n in body["nodes"]} == {  # noqa: S101
        "vless-reality",
        "vless-xhttp",
        "vless-ws",
        "trojan",
        "hysteria2",
    }
    # 没有真实内核监听时, 结论必须是"失败"而不是"未定义"
    for item in body["nodes"]:
        assert item["ok"] is not None  # noqa: S101
        assert item["detail"]  # noqa: S101
    assert body["dest"]["address"] == "www.cloudflare.com:443"  # noqa: S101


def test_probe_requires_auth(client: Any, configured: Any) -> Any:  # noqa: ANN401, ARG001
    """test_probe_requires_auth。."""
    client.cookies.clear()
    assert client.get("/api/probe").status_code == 401  # noqa: PLR2004, S101


def test_probe_skips_disabled_nodes(client: Any, configured: Any) -> Any:  # noqa: ANN401, ARG001
    """test_probe_skips_disabled_nodes。."""
    client.post("/api/nodes/hysteria2/toggle")
    body = client.get("/api/probe?force=1").json()
    hysteria = next(n for n in body["nodes"] if n["node"] == "hysteria2")
    assert hysteria["ok"] is None and "关闭" in hysteria["detail"]  # noqa: PT018, S101


def test_dashboard_carries_last_diagnose_and_panel_probe(client: Any, configured: Any) -> Any:  # noqa: ANN401, ARG001
    """/api/dashboard 带上上次诊断与上次全量探测, 刷新页面后诊断卡靠它回显 (P4)。."""
    first = client.get("/api/dashboard").json()
    assert first.get("last_diagnose") is None  # noqa: S101
    assert first.get("last_panel_probe") is None  # noqa: S101
    diag = client.get("/api/diagnose").json()
    body = client.get("/api/dashboard").json()
    assert body["last_diagnose"] is not None  # noqa: S101
    assert body["last_diagnose"]["checked_at"] == diag["checked_at"]  # noqa: S101
    assert [c["name"] for c in body["last_diagnose"]["checks"]] == [c["name"] for c in diag["checks"]]  # noqa: S101
    probe = client.get("/api/probe?force=1").json()
    body = client.get("/api/dashboard").json()
    assert body["last_panel_probe"] is not None  # noqa: S101
    assert body["last_panel_probe"]["checked_at"] == probe["checked_at"]  # noqa: S101
    # 单节点复检不覆盖面板侧缓存: 局部复查不代表全量状态。
    client.get("/api/probe?force=1&node=vless-reality")
    body = client.get("/api/dashboard").json()
    assert body["last_panel_probe"]["checked_at"] == probe["checked_at"]  # noqa: S101


def test_deep_probe_client_config_covers_every_tcp_node(home: Any) -> Any:  # noqa: ANN401, ARG001
    """深度体检用的客户端配置必须真的带上各节点的关键参数 (否则体检没意义)。."""
    from zeroproxy import config as cfg  # noqa: PLC0415
    from zeroproxy import services  # noqa: PLC0415

    state = cfg.load_state()
    state["reality"]["dest"] = "www.cloudflare.com:443"
    state["reality"]["server_name"] = "www.cloudflare.com"

    for node_id, network in (("vless-reality", "tcp"), ("vless-xhttp", "xhttp"),
                             ("vless-ws", "ws"), ("trojan", "tcp")):
        cfg_json = services.client_config(state, node_id, 12345)
        assert cfg_json is not None, node_id  # noqa: S101
        assert cfg_json["inbounds"][0]["port"] == 12345  # noqa: PLR2004, S101
        outbound = cfg_json["outbounds"][0]
        assert outbound["streamSettings"]["network"] == network  # noqa: S101
        if node_id != "trojan":
            assert outbound["settings"]["id"] == state["uuid"]  # noqa: S101
            assert outbound["settings"]["flow"] == ("xtls-rprx-vision" if node_id == "vless-reality" else "")  # noqa: S101
        if node_id in ("vless-reality", "vless-xhttp"):
            rs = outbound["streamSettings"]["realitySettings"]
            assert rs["publicKey"] == state["reality"]["public_key"]  # noqa: S101
            assert rs["shortId"] == state["reality"]["short_id"]  # noqa: S101
            assert rs["serverName"] == "www.cloudflare.com"  # noqa: S101

    # Hysteria 2 需要 hysteria 客户端, 深度体检不支持 → 明确返回 None 而不是瞎编
    assert services.client_config(state, "hysteria2", 12345) is None  # noqa: S101


def test_deep_probe_never_emits_removed_allowinsecure(client: Any, configured: Any, home: Any) -> Any:  # noqa: ANN401, ARG001
    """Xray 26 已移除 allowInsecure (26.3 上直接拒绝加载配置), 自签场景必须用.
    pinnedPeerCertSha256 —— 否则深度体检起不来, 而且真机上没人会去查日志。.
    """
    from zeroproxy import config as cfg  # noqa: PLC0415
    from zeroproxy import services  # noqa: PLC0415

    state = cfg.load_state()
    state["cert"]["type"] = "self-signed"
    assert os.path.exists(state["cert"]["cert_file"])            # fixture 已生成自签证书  # noqa: PTH110, S101
    for node_id in ("vless-ws", "trojan"):
        settings = services.client_config(state, node_id, 1)["outbounds"][0]["streamSettings"]["tlsSettings"]
        assert "allowInsecure" not in settings  # noqa: S101
        assert len(settings["pinnedPeerCertSha256"]) == 64      # 自签 → 固定指纹  # noqa: PLR2004, S101
        assert settings["serverName"] == state["domain"]  # noqa: S101
    assert services._cert_sha256_hex(state["cert"]["cert_file"]) == settings["pinnedPeerCertSha256"]  # noqa: S101, SLF001

    # 真实 CA 证书 (Let's Encrypt) → 正常校验, 不需要 pinning
    state["cert"]["type"] = "letsencrypt"
    settings = services.client_config(state, "trojan", 1)["outbounds"][0]["streamSettings"]["tlsSettings"]
    assert settings == {"serverName": state["domain"]}  # noqa: S101


def test_every_generated_outbound_uses_the_flat_settings_format(home: Any) -> Any:  # noqa: ANN401, ARG001
    """Xray 26.12 移除了嵌套的 settings.vnext[] / settings.servers[] 出站写法。.

    残留嵌套形式时 26.12.22 起直接报 "feature removed", 深度体检的临时客户端
    起不来, 全部节点显示「握手失败」—— 2026-12-23 核心升级后的故障模式。
    扁平形式 (address/port/id 等直接在 settings 下) 在 25.12+ 全版本实测可用。
    .
    """
    from zeroproxy import config as cfg  # noqa: PLC0415
    from zeroproxy import services, xray_config  # noqa: PLC0415

    state = cfg.load_state()
    state["chain"]["entries"] = [
        {"id": "flat-reality", "enabled": True, "transport": "reality",
         "host": "hk.example.com", "port": 8443, "uuid": state["uuid"],
         "sni": "www.microsoft.com", "sid": "", "pbk": "tB5T0AfZNaqE6ZK3MmuqvyVD9UAD2kD5JdIsuMxqkUg",
         "local_port": 39001},
        {"id": "flat-hy", "enabled": True, "transport": "hysteria2",
         "host": "hk.example.com", "port": 443, "uuid": state["uuid"],
         "sni": "www.microsoft.com", "sid": "", "pbk": "",
         "local_port": 39002, "hy_socks_port": 39003},
    ]

    server_cfg = xray_config.build_xray_config(state)
    for outbound in server_cfg["outbounds"]:
        settings = outbound.get("settings") or {}
        assert "vnext" not in settings, outbound.get("tag")  # noqa: S101
        assert "servers" not in settings, outbound.get("tag")  # noqa: S101

    for node_id in ("vless-reality", "vless-xhttp", "vless-ws", "trojan"):
        client = services.client_config(state, node_id, 38123)
        assert client is not None, node_id  # noqa: S101
        for outbound in client["outbounds"]:
            settings = outbound.get("settings") or {}
            assert "vnext" not in settings, node_id  # noqa: S101
            assert "servers" not in settings, node_id  # noqa: S101


def test_client_tls_settings_survives_missing_cert(home: Any) -> Any:  # noqa: ANN401
    """证书文件缺失时不能抛异常 (体检要给出可读结论)。."""
    from zeroproxy import config as cfg  # noqa: PLC0415
    from zeroproxy import services  # noqa: PLC0415

    state = cfg.load_state()
    state["cert"]["cert_file"] = str(home / "nope.crt")
    assert services.client_tls_settings(state) == {"serverName": state["domain"]}  # noqa: S101


def _fake_socks5_server(reply: bytes, expect_host: bytes = b"example.com") -> Any:  # noqa: ANN401
    """起一个只做一次握手的假 SOCKS5 服务端, 返回 (端口, 线程, 关闭函数)。."""
    import socket  # noqa: PLC0415
    import threading  # noqa: PLC0415

    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    seen = []

    def recv_exact(conn: Any, n: Any) -> Any:  # noqa: ANN401
        """recv_exact。."""
        buf = b""
        while len(buf) < n:
            chunk = conn.recv(n - len(buf))
            if not chunk:
                break
            buf += chunk
        return buf

    def serve() -> Any:  # noqa: ANN401
        """serve。."""
        conn, _ = server.accept()
        try:
            seen.append(recv_exact(conn, 3))
            conn.sendall(b"\x05\x00")
            seen.append(recv_exact(conn, 4 + 1 + len(expect_host) + 2))
            conn.sendall(reply)
            threading.Event().wait(0.6)   # 保持连接, 让调用方看到"缓冲区还剩什么"
        except OSError:
            pass
        finally:
            conn.close()

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    return server.getsockname()[1], thread, seen, server


def test_socks5_open_consumes_the_whole_reply(home: Any) -> Any:  # noqa: ANN401, ARG001
    """Xray 的 SOCKS5 成功回复是 10 字节 (`05 00 00 01` + BND `0.0.0.0:0`)。.

    真机踩到过: 只读 4 字节时剩下 6 个 0 会被 TLS 当成记录头 → 客户端报
    `WRONG_VERSION_NUMBER`, 面板上表现为"4 个节点全部握手失败", 而节点其实完全正常。
    这里用假服务端钉死"回复必须读干净"。.
    .
    """
    import socket  # noqa: PLC0415

    from zeroproxy import services  # noqa: PLC0415

    reply = b"\x05\x00\x00\x01" + b"\x7f\x00\x00\x01" + (0x1234).to_bytes(2, "big")
    port, _thread, seen, server = _fake_socks5_server(reply)
    try:
        sock = socket.create_connection(("127.0.0.1", port), timeout=3)
        sock.settimeout(3)
        ok, detail = services._socks5_open(sock, "example.com", 443)  # noqa: SLF001
        assert ok, detail  # noqa: S101
        assert seen[0] == b"\x05\x01\x00"  # noqa: S101
        assert seen[1][:4] == b"\x05\x01\x00\x03"        # 用域名 (ATYP=3) 寻址  # noqa: S101
        assert seen[1][5:] == b"example.com" + (443).to_bytes(2, "big")  # noqa: S101
        sock.settimeout(0.3)
        with pytest.raises(TimeoutError):                # 缓冲区必须是空的
            sock.recv(16)
        sock.close()
    finally:
        server.close()


def test_socks5_open_handles_domain_reply_and_refusal(home: Any) -> Any:  # noqa: ANN401, ARG001
    """回复的 ATYP 可能是域名 (变长), 拒绝码要如实转述而不是当成成功。."""
    import socket  # noqa: PLC0415

    from zeroproxy import services  # noqa: PLC0415

    domain_reply = b"\x05\x00\x00\x03" + bytes([5]) + b"proxy" + (8080).to_bytes(2, "big")
    port, _thread, _seen, server = _fake_socks5_server(domain_reply)
    try:
        sock = socket.create_connection(("127.0.0.1", port), timeout=3)
        sock.settimeout(0.3)
        ok, detail = services._socks5_open(sock, "example.com", 443)  # noqa: SLF001
        assert ok, detail  # noqa: S101
        with pytest.raises(TimeoutError):
            sock.recv(16)
        sock.close()
    finally:
        server.close()

    port, _thread, _seen, server = _fake_socks5_server(b"\x05\x05\x00\x01" + b"\x00\x00\x00\x00\x00\x00")
    try:
        sock = socket.create_connection(("127.0.0.1", port), timeout=3)
        sock.settimeout(3)
        ok, detail = services._socks5_open(sock, "example.com", 443)  # noqa: SLF001
        assert ok is False and "code=5" in detail  # noqa: PT018, S101
        sock.close()
    finally:
        server.close()


def test_socks5_tls_probe_reports_tunnel_failure(home: Any) -> Any:  # noqa: ANN401, ARG001
    """SOCKS5 阶段就失败时, 深度体检要给出可读原因 (而不是 TLS 层的怪错误)。."""
    from zeroproxy import services  # noqa: PLC0415

    port, _thread, _seen, server = _fake_socks5_server(b"\x05\x02\x00\x01" + b"\x00\x00\x00\x00\x00\x00")
    try:
        ok, ms, detail = services._socks5_tls_probe(port, "www.cloudflare.com", 443, timeout=3)  # noqa: SLF001
        assert ok is False and ms == -1.0 and "code=2" in detail  # noqa: PT018, S101
    finally:
        server.close()


# ---------------------------------------------------------------- 服务版本探测

#: 真机 `hysteria version` 的原始输出 (2.12.3): 先一段块字符 banner, 再才是 Version 行
HYSTERIA_VERSION_OUTPUT = (
    "\n"
    "░█░█░█░█░█▀▀░▀█▀░█▀▀░█▀▄░▀█▀░█▀█░░░▀▀▄\n"
    "░█▄█░█░█░▀▀█░░█░░█▀▀░█▀▄░░█░░█▀█░░░▄▀░\n"
    "░▀░▀░▀░▀░▀▀▀░░▀░░▀▀▀░▀░▀░░▀░░▀░▀░░░▀▀▀\n"
    "\n"
    "a powerful, lightning fast and censorship resistant proxy\n"
    "Aperture Internet Laboratory <https://github.com/apernet>\n"
    "\n"
    "Version:\tv2.12.3\n"
    "BuildDate:\t2026-09-16T03:45:59Z\n"
    "BuildType:\trelease\n"
    "Toolchain:\tgo1.26.8 linux/amd64\n"
)


def test_version_from_output_skips_hysteria_banner(home: Any) -> Any:  # noqa: ANN401, ARG001
    """Hysteria 2 会把块字符 banner 打在第一行, 面板上曾经就挂成"运行中 · ░█░█…"。."""
    from zeroproxy import services  # noqa: PLC0415

    assert services.version_from_output(HYSTERIA_VERSION_OUTPUT) == "v2.12.3"  # noqa: S101
    # 带 ANSI 颜色 / 只有 banner 时, 宁可空也不能把花屏当版本号
    assert services.version_from_output("\x1b[1;34mVersion: v2.12.3\x1b[0m\n") == "v2.12.3"  # noqa: S101
    assert services.version_from_output("░█░█░█░█░█▀▀░▀█▀\n░▀░▀░▀░▀░▀▀▀░░▀░\n") == ""  # noqa: S101
    assert services.version_from_output("") == ""  # noqa: S101


def test_version_from_output_keeps_single_line_versions(home: Any) -> Any:  # noqa: ANN401, ARG001
    """Xray / nginx 这种第一行就是版本的要原样保留 (顺便验证不误伤)。."""
    from zeroproxy import services  # noqa: PLC0415

    xray_line = "Xray 26.3.27 (Xray, Penetrates Everything.) d2758a0 (go1.26.1 linux/amd64)"
    assert services.version_from_output(xray_line + "\n") == xray_line  # noqa: S101
    assert services.version_from_output("nginx version: nginx/1.24.0 (Ubuntu)\n") == "nginx version: nginx/1.24.0 (Ubuntu)"  # noqa: S101
    # Hysteria 1 那种 "Version: v1.3.5" 也要认
    assert services.version_from_output("Hysteria 1.3.5\nVersion: v1.3.5\n") == "v1.3.5"  # noqa: S101


def test_deep_probe_is_unavailable_without_xray_binary(client: Any, configured: Any, home: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """没有 xray 二进制时给出"无法体检"而不是谎报成功/失败。."""
    from zeroproxy import services  # noqa: PLC0415

    monkeypatch.setattr(services, "bin_path", lambda name: None)  # noqa: ARG005
    result = services.deep_probe_node(config.load_state(), "vless-reality")
    assert result["ok"] is None and "无法深度体检" in result["detail"]  # noqa: PT018, S101


def test_deep_probe_reports_failure_when_node_is_dead(client: Any, configured: Any, home: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """节点端口没人监听时, 深度体检必须判失败 (而不是像裸 TLS 探测那样误报)。."""
    import socket  # noqa: PLC0415

    from zeroproxy import services  # noqa: PLC0415

    fake = os.environ.get("ZP_XRAY_BIN") or services.bin_path("xray")
    if not fake or not os.path.exists(fake):  # noqa: PTH110
        pytest.skip("需要真实 xray 二进制 (ZP_XRAY_BIN)")
    monkeypatch.setenv("ZP_XRAY_BIN", fake)

    with socket.socket() as s:                      # 占一个端口后立刻释放 → 必定无监听
        s.bind(("127.0.0.1", 0))
        dead_port = s.getsockname()[1]
    state = config.load_state()
    state["ports"]["reality"] = dead_port
    result = services.deep_probe_node(state, "vless-reality", timeout=4)
    assert result["ok"] is False  # noqa: S101
    assert "Reality 密钥/SNI/伪装目标" in result["detail"]  # noqa: S101


def test_hysteria_ping_result_parses_connected_duration(home: Any) -> Any:  # noqa: ANN401, ARG001
    """`hysteria ping` 的 connected 行第二个 time 键是时长; fatal 行给出失败原因。."""
    import subprocess  # noqa: PLC0415

    from zeroproxy import services  # noqa: PLC0415

    ok_out = (
        '{"level":"info","time":1.0,"msg":"ping mode"}\n'
        '{"level":"info","time":1.0,"msg":"connected","time":2.0,"time":"45.5ms"}\n'
    )
    proc = subprocess.CompletedProcess(args=[], returncode=0, stdout="", stderr=ok_out)
    result = services._hysteria_ping_result(proc, "www.example.com:443")  # noqa: SLF001
    assert result["ok"] is True  # noqa: S101
    assert result["ms"] == pytest.approx(45.5)  # noqa: S101
    assert "www.example.com:443" in result["detail"]  # noqa: S101

    bad_out = ('{"level":"fatal","msg":"failed to initialize client",'
               '"error":"authentication error"}\n')
    proc_bad = subprocess.CompletedProcess(args=[], returncode=1, stdout="", stderr=bad_out)
    result_bad = services._hysteria_ping_result(proc_bad, "www.example.com:443")  # noqa: SLF001
    assert result_bad["ok"] is False  # noqa: S101
    assert "authentication error" in result_bad["detail"]  # noqa: S101


def test_hysteria_duration_parsing_covers_go_units(home: Any) -> Any:  # noqa: ANN401, ARG001
    """Go duration 解析: 亚毫秒 / 复合单位 / 非法输入。."""
    from zeroproxy import services  # noqa: PLC0415

    assert services._hy_duration_ms("354.292\u00b5s") == pytest.approx(0.354292)  # noqa: S101, SLF001
    assert services._hy_duration_ms("1m3.5s") == pytest.approx(63_500.0)  # noqa: S101, SLF001
    assert services._hy_duration_ms("0s") == pytest.approx(0.0)  # noqa: S101, SLF001
    assert services._hy_duration_ms("not a duration") is None  # noqa: S101, SLF001


def test_deep_probe_hysteria2_uses_hysteria_ping(home: Any, monkeypatch: Any, tmp_path: Any) -> Any:  # noqa: ANN401, ARG001
    """Hysteria 2 深度体检走 `hysteria ping`: 桩二进制输出真实日志格式即可判通。."""
    from zeroproxy import services  # noqa: PLC0415

    stub = tmp_path / "fake-hysteria"
    stub.write_text(
        "#!/bin/sh\n"
        "echo '{\"level\":\"info\",\"msg\":\"connected\",\"time\":1.0,\"time\":\"12.5ms\"}'\n",
    )
    stub.chmod(0o755)
    monkeypatch.setenv("ZP_HYSTERIA2_BIN", str(stub))
    result = services.deep_probe_node(config.load_state(), "hysteria2")
    assert result["ok"] is True  # noqa: S101
    assert result["kind"] == "deep"  # noqa: S101
    assert result["ms"] == pytest.approx(12.5)  # noqa: S101


def test_probe_deep_flag_falls_back_to_shallow_in_dev(client: Any, configured: Any) -> Any:  # noqa: ANN401, ARG001
    """本地开发 (无 systemd / 非 Linux) 下 deep=1 也必须能返回, 而不是 500。."""
    body = client.get("/api/probe?deep=1&force=1").json()
    assert len(body["nodes"]) == 5  # noqa: PLR2004, S101
    assert body["deep"] is True  # noqa: S101
    assert all(n["kind"] in ("tcp", "tls", "udp", "off", "deep", "?") for n in body["nodes"])  # noqa: S101


def test_tcp_connect_probe_helper(home: Any) -> Any:  # noqa: ANN401, ARG001
    """本机自连: 起一个临时监听端口, 探测必须成功且给出正数毫秒。."""
    import socket  # noqa: PLC0415
    import threading  # noqa: PLC0415

    from zeroproxy import services  # noqa: PLC0415

    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(8)
    port = server.getsockname()[1]
    stop = threading.Event()

    def serve() -> Any:  # noqa: ANN401
        """serve。."""
        while not stop.is_set():
            try:
                server.settimeout(0.2)
                conn, _ = server.accept()
                conn.close()
            except OSError:  # noqa: PERF203
                pass

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    try:
        ok, ms, detail = services.tcp_connect_ms("127.0.0.1", port, timeout=2)
        assert ok and ms >= 0, detail  # noqa: PT018, S101
        ok, ms, _ = services.tcp_connect_ms("127.0.0.1", 1, timeout=1)  # 无人监听
        assert not ok and ms == -1.0  # noqa: PT018, S101
    finally:
        stop.set()
        server.close()
        thread.join(timeout=2)


def test_udp_port_listening_detects_listener(home: Any) -> Any:  # noqa: ANN401, ARG001
    """test_udp_port_listening_detects_listener。."""
    import socket  # noqa: PLC0415

    from zeroproxy import services  # noqa: PLC0415

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    try:
        result = services.udp_port_listening(port)
        # 环境不支持时返回 None (未知), 支持时必须看到监听
        assert result in (True, None), f"UDP {port} 应被判定为监听中, 实际 {result}"  # noqa: S101
    finally:
        sock.close()


# ---------------------------------------------------------------- 备份 / 恢复

def _backup_json(client: Any, **kwargs) -> dict:  # noqa: ANN003, ANN401
    """导出一次备份 (POST, 明文)。."""
    exported = client.post("/api/backup", json={"encrypt": 0}, **kwargs)
    assert exported.status_code == 200, exported.text  # noqa: PLR2004, S101
    return exported.json()


def _resign(payload: dict) -> dict:
    """按面板算法重算校验和 —— 用来构造"完整性通过但字段非法"的备份。."""
    import copy  # noqa: PLC0415
    import hashlib  # noqa: PLC0415

    clean = copy.deepcopy(payload["state"])
    clean.pop("sessions", None)
    clean.pop("login_failures", None)
    canonical = json.dumps(clean, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    payload["checksum"] = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    return payload


def test_backup_and_restore_roundtrip(client: Any, configured: Any) -> Any:  # noqa: ANN401, ARG001
    """test_backup_and_restore_roundtrip。."""
    exported = client.post("/api/backup", json={"encrypt": 0})
    assert exported.status_code == 200  # noqa: PLR2004, S101
    assert "attachment" in exported.headers["content-disposition"]  # noqa: S101
    assert exported.headers["cache-control"] == "no-store"  # noqa: S101
    payload = exported.json()
    assert payload["format"] == "zeroproxy-backup"  # noqa: S101
    assert len(payload["checksum"]) == 64  # noqa: PLR2004, S101
    # 会话与登录限流属于运行时数据, 不应进备份
    assert "sessions" not in payload["state"]  # noqa: S101
    assert "login_failures" not in payload["state"]  # noqa: S101
    # 交接票据 (能换管理员会话) 与未使用配对码 (能领设备 secret) 同样不进备份
    assert "handoffs" not in payload["state"]  # noqa: S101
    assert payload["state"]["devices"]["pair_codes"] == []  # noqa: S101
    # 私钥必须随备份一起走, 否则恢复后所有客户端都要重新导入
    assert payload["state"]["reality"]["private_key"]  # noqa: S101

    token = payload["state"]["subscription_token"]
    client.post("/api/nodes/vless-ws/toggle")
    client.post("/api/settings", json={"reality_sni": "www.bing.com"})

    restored = client.post("/api/restore", content=exported.content)
    assert restored.status_code == 200, restored.text  # noqa: PLR2004, S101
    state = config.load_state()
    assert state["nodes"]["vless-ws"] is True           # 节点开关回到备份点  # noqa: S101
    assert state["reality"]["server_name"] == "www.cloudflare.com"  # noqa: S101
    assert state["subscription_token"] == token  # noqa: S101
    assert state["geodata"]["enabled"] is False  # noqa: S101
    assert any(a["action"] == "restore" for a in state["audit"])  # noqa: S101


def test_backup_rejects_get_and_requires_auth(client: Any, configured: Any) -> Any:  # noqa: ANN401, ARG001
    """备份必须 POST: GET 是"有副作用的 GET", 缓存/预取都可能把它带走 (P2-5/P3-11)。."""
    assert client.get("/api/backup").status_code == 405  # noqa: PLR2004, S101
    client.cookies.clear()
    assert client.post("/api/backup", json={"encrypt": 0}).status_code == 401  # noqa: PLR2004, S101
    assert client.post("/api/backup").status_code == 401  # noqa: PLR2004, S101


def test_backup_encryption_roundtrip(client: Any, configured: Any) -> Any:  # noqa: ANN401, ARG001
    """encrypt=1 + X-ZP-Passphrase → AES-GCM 的 .enc; restore 自动识别并解密。."""
    passphrase = "correct-horse-battery"  # noqa: S105
    exported = client.post(
        "/api/backup",
        json={"encrypt": 1},
        headers={"x-zp-passphrase": passphrase},
    )
    assert exported.status_code == 200, exported.text  # noqa: PLR2004, S101
    assert exported.headers["content-type"] == "application/octet-stream"  # noqa: S101
    assert exported.content.startswith(b"ZPBAKENC1")  # noqa: S101
    assert exported.headers["content-disposition"].endswith('.json.enc"')  # noqa: S101
    # 明文不能泄漏在加密文件里
    assert b"private_key" not in exported.content  # noqa: S101

    # 没口令 / 口令错都必须拒绝, 且现网不变
    assert client.post("/api/restore", content=exported.content).status_code == 400  # noqa: PLR2004, S101
    wrong = client.post(
        "/api/restore", content=exported.content, headers={"x-zp-passphrase": "wrong-pass-123"},
    )
    assert wrong.status_code == 400 and "口令" in wrong.json()["error"]  # noqa: PLR2004, PT018, S101

    client.post("/api/nodes/vless-ws/toggle")
    assert config.load_state()["nodes"]["vless-ws"] is False  # noqa: S101
    restored = client.post(
        "/api/restore",
        content=exported.content,
        headers={"x-zp-passphrase": passphrase},
    )
    assert restored.status_code == 200, restored.text  # noqa: PLR2004, S101
    assert config.load_state()["nodes"]["vless-ws"] is True  # noqa: S101


def test_backup_encryption_needs_a_long_enough_passphrase(client: Any, configured: Any) -> Any:  # noqa: ANN401, ARG001
    """test_backup_encryption_needs_a_long_enough_passphrase。."""
    short = client.post(
        "/api/backup", json={"encrypt": 1}, headers={"x-zp-passphrase": "short"},
    )
    assert short.status_code == 400 and "口令" in short.json()["error"]  # noqa: PLR2004, PT018, S101
    # query 参数与 body 两种写法等价 (前端两种都带)
    ok = client.post("/api/backup?encrypt=1", headers={"x-zp-passphrase": "long-enough-pass"})
    assert ok.status_code == 200 and ok.content.startswith(b"ZPBAKENC1")  # noqa: PLR2004, PT018, S101


def test_restore_rejects_tampered_backup(client: Any, configured: Any) -> Any:  # noqa: ANN401, ARG001
    """test_restore_rejects_tampered_backup。."""
    payload = _backup_json(client)
    payload["state"]["domain"] = "evil.example.com"
    response = client.post("/api/restore", json=payload)
    assert response.status_code == 400  # noqa: PLR2004, S101
    assert "校验和" in response.json()["error"]  # noqa: S101
    assert config.load_state()["domain"] == "proxy.example.com"  # noqa: S101


def test_restore_rejects_foreign_file(client: Any, configured: Any) -> Any:  # noqa: ANN401, ARG001
    """test_restore_rejects_foreign_file。."""
    assert client.post("/api/restore", json={"hello": "world"}).status_code == 400  # noqa: PLR2004, S101
    assert client.post("/api/restore", content=b"{not json").status_code == 400  # noqa: PLR2004, S101
    assert client.post("/api/restore", content=b'{"format":"other","state":{}}').status_code == 400  # noqa: PLR2004, S101


def test_restore_rejects_malformed_structure(client: Any, configured: Any) -> Any:  # noqa: ANN401, ARG001
    """备份校验和过了也不代表结构可用 —— 坏结构必须 400, 而不是 500。."""
    payload = _backup_json(client)
    payload["state"]["reality"] = None
    response = client.post("/api/restore", json=_resign(payload))
    assert response.status_code == 400, response.text  # noqa: PLR2004, S101
    assert "结构" in response.json()["error"]  # noqa: S101
    # 现网不能被动过
    assert config.load_state()["reality"]["private_key"]  # noqa: S101


def test_restore_revalidates_fields_before_apply(client: Any, configured: Any) -> Any:  # noqa: ANN401, ARG001
    """恢复路径上的字段要和手工改设置走同一套门槛 (P2-3)。."""
    before = config.load_state()["domain"]

    bad_domain = _backup_json(client)
    bad_domain["state"]["domain"] = "not a domain"
    res = client.post("/api/restore", json=_resign(bad_domain))
    assert res.status_code == 400 and "domain" in res.json()["error"]  # noqa: PLR2004, PT018, S101

    bad_port = _backup_json(client)
    bad_port["state"]["ports"]["trojan"] = 70000
    res = client.post("/api/restore", json=_resign(bad_port))
    assert res.status_code == 400 and "端口" in res.json()["error"]  # noqa: PLR2004, PT018, S101

    bad_pass = _backup_json(client)
    bad_pass["state"]["hysteria_password"] = 'x"\nsystemctl restart evil'  # noqa: S105
    res = client.post("/api/restore", json=_resign(bad_pass))
    assert res.status_code == 400 and "hysteria_password" in res.json()["error"]  # noqa: PLR2004, PT018, S101

    bad_cert = _backup_json(client)
    bad_cert["state"]["cert"]["cert_file"] = "/etc/shadow"
    res = client.post("/api/restore", json=_resign(bad_cert))
    assert res.status_code == 400 and "证书路径" in res.json()["error"]  # noqa: PLR2004, PT018, S101

    # 全部被拒之后现网一个字都没动
    assert config.load_state()["domain"] == before  # noqa: S101


def test_restore_rolls_back_when_reapply_explodes(client: Any, configured: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """恢复后重新应用失败 → 回到恢复前的状态, 而不是把用户丢在半坏的状态里。."""
    from zeroproxy import routes  # noqa: PLC0415

    payload = _backup_json(client)
    payload["state"]["domain"] = "restored.example.com"
    payload = _resign(payload)
    before = config.load_state()["domain"]

    def boom(*_args, **_kwargs) -> Any:  # noqa: ANN002, ANN003, ANN401
        """boom。."""
        msg = "systemctl exploded"
        raise OSError(msg)

    monkeypatch.setattr(routes, "_reapply", boom)
    res = client.post("/api/restore", json=payload)
    assert res.status_code == 500, res.text  # noqa: PLR2004, S101
    assert "回滚" in res.json()["error"]  # noqa: S101
    assert config.load_state()["domain"] == before  # noqa: S101


def test_state_load_ignores_broken_nested_types(client: Any, configured: Any, home: Any) -> Any:  # noqa: ANN401, ARG001
    """state.json 里某个对象字段被改坏 (null) 时, 保留默认值而不是整块崩掉。."""
    path = config.paths()["state"]
    with open(path, encoding="utf-8") as fh:  # noqa: PTH123
        data = json.load(fh)
    data["reality"] = None
    data["admin"] = []
    with open(path, "w", encoding="utf-8") as fh:  # noqa: PTH123
        json.dump(data, fh)

    state = config.load_state()
    assert isinstance(state["reality"], dict) and state["reality"]["dest"]  # noqa: PT018, S101
    assert isinstance(state["admin"], dict)  # noqa: S101
    # 面板仍然可用 (不是 500)
    assert client.get("/api/dashboard").status_code == 200  # noqa: PLR2004, S101


# ---------------------------------------------------------------- GeoIP 分流

def test_geodata_is_opt_in_by_default(client: Any, configured: Any) -> Any:  # noqa: ANN401, ARG001
    """默认不启用: 没有数据文件就绝不能下发 geo 规则 (否则 Xray 起不来)。."""
    state = config.load_state()
    assert state["geodata"]["enabled"] is False  # noqa: S101
    cfg = xray_config.build_xray_config(state)
    rules = json.dumps(cfg["routing"]["rules"], ensure_ascii=False)
    assert "geoip:" not in rules and "geosite:" not in rules  # noqa: PT018, S101
    assert any(o.get("tag") == "block" for o in cfg["outbounds"])  # noqa: S101
    assert "127.0.0.0/8" in rules and "domain:umeng.com" in rules  # noqa: PT018, S101


def test_geodata_rules_dropped_when_files_missing(client: Any, configured: Any, home: Any) -> Any:  # noqa: ANN401, ARG001
    """开关打开但数据文件被删掉时, 必须自动退化为无 geo 规则 (硬前置)。."""
    from zeroproxy import geodata  # noqa: PLC0415

    state = config.load_state()
    state["geodata"]["enabled"] = True
    assert geodata.present() is False  # noqa: S101
    cfg = xray_config.build_xray_config(state)
    assert "geoip:" not in json.dumps(cfg["routing"]["rules"])  # noqa: S101


def test_geodata_update_from_local_source(client: Any, configured: Any, home: Any, monkeypatch: Any, tmp_path: Any) -> Any:  # noqa: ANN401, ARG001
    """用 file:// 假数据源走完下载流程 (不依赖网络)。."""
    from zeroproxy import geodata  # noqa: PLC0415

    source = tmp_path / "geo-src"
    source.mkdir()
    for name in geodata.MIN_BYTES:
        (source / name).write_bytes(b"ZP" * 600_000)  # 1.2 MB, 刚好过体积下限
    monkeypatch.setattr(
        geodata, "SOURCES", {name: [(source / name).as_uri()] for name in geodata.MIN_BYTES},
    )

    state = config.load_state()
    ok, detail, status = geodata.update(state, validate=False)
    assert ok, detail  # noqa: S101
    assert geodata.present()  # noqa: S101
    assert state["geodata"]["enabled"] is True  # noqa: S101
    assert state["geodata"]["files"]["geoip.dat"]["size"] == 1_200_000  # noqa: PLR2004, S101
    assert status["active"] is True  # noqa: S101

    # 数据齐备后, 分流规则才会进入 Xray 配置
    rules = json.dumps(xray_config.build_xray_config(state)["routing"]["rules"])
    assert "geoip:private" in rules and "geosite:category-ads-all" in rules  # noqa: PT018, S101


def test_geodata_rejects_too_small_download(client: Any, configured: Any, home: Any, monkeypatch: Any, tmp_path: Any) -> Any:  # noqa: ANN401, ARG001
    """下载到错误页面 (体积过小) 必须被拒绝, 且不破坏已有数据。."""
    from zeroproxy import geodata  # noqa: PLC0415

    bogus = tmp_path / "bogus.dat"
    bogus.write_bytes(b"<!doctype html>404")
    monkeypatch.setattr(
        geodata, "SOURCES", {name: [bogus.as_uri()] for name in geodata.MIN_BYTES},
    )
    ok, detail, _ = geodata.update(config.load_state(), validate=False)
    assert not ok and "体积异常" in detail  # noqa: PT018, S101
    assert geodata.present() is False  # noqa: S101


# ---------------------------------------------------------------- GeoIP 数据版本
#
# 用户的原始问题: "GeoIP 数据应该有个版本信息显示, 不然用户不知道究竟是否已经
# 正确更新了"。dat 文件里没有版本字符串, 所以版本 = 上游发布的 sha256sum 比对
# + release 分支最新提交的日期 / sha。下面用 file:// 假镜像覆盖三条路径:
# 一致 (跳过下载) / 上游换版 (如实报"有新版本") / 问不到上游 (三态里的 None)。

@pytest.fixture(autouse=True)
def _offline_meta_source(tmp_path: Any) -> Any:  # noqa: ANN401
    """构建信息源也走 file:// —— 本文件全程离线, 一条连接都不出。.

    META_SOURCES 原本指向真实 GitHub API: _geo_sources_with_sums 的注释说"测试不需要
    任何网络", 但 dataset_info 的真联网调用是例外。网络把响应截断时 (2026-12-24 终验
    在基线提交上复现), http.client.IncompleteRead 穿过 except 把整片 geodata 测试打红
    —— 基线绿只是网络恰好完好的运气, 不是设计。
    """
    from zeroproxy import geodata  # noqa: PLC0415

    meta = tmp_path / "meta-offline.json"
    meta.write_text(
        json.dumps({"sha": "e" * 40, "commit": {"author": {"date": "2026-12-24T08:00:00Z"}}}),
        encoding="utf-8",
    )
    original = geodata.META_SOURCES
    geodata.META_SOURCES = (meta.as_uri(),)
    yield
    geodata.META_SOURCES = original


def test_geodata_dataset_info_survives_truncated_response() -> Any:  # noqa: ANN401
    """HTTP 响应被截断不得穿透 dataset_info —— 钉住 HTTPException 的捕获。.

    2026-12-24 终验时 geodata 测试簇全红的根因: IncompleteRead 继承
    http.client.HTTPException 而不是 OSError, 穿过 dataset_info 的 except 直接炸出去。
    生产上同一条路会炸穿整个 geodata.update —— 面板「更新分流数据」只因收到少几字节
    的 JSON 就整体失败。捕获修在 geodata.py 三处 urlopen, 这条测试盯住不再漏。
    """
    import http.server  # noqa: PLC0415
    import socketserver  # noqa: PLC0415
    import threading  # noqa: PLC0415

    from zeroproxy import geodata  # noqa: PLC0415

    class Handler(http.server.BaseHTTPRequestHandler):
        """声明 1000 字节实际只写 400 —— 客户端 read() 必然撞上 IncompleteRead。."""

        def do_GET(self):  # noqa: ANN202
            """do_GET。."""
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", "1000")
            self.end_headers()
            self.wfile.write(b"x" * 400)

        def log_message(self, *args):  # pragma: no cover - 别刷屏  # noqa: ANN002, ANN202
            """log_message。."""
            pass  # noqa: PIE790

    httpd = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Handler)
    httpd.daemon_threads = True
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        geodata.META_SOURCES = (f"http://127.0.0.1:{httpd.server_address[1]}/meta.json",)
        assert geodata.dataset_info(timeout=5) == (False, {})  # noqa: S101
    finally:
        httpd.shutdown()
        httpd.server_close()


def _geo_sources_with_sums(tmp_path: Any, size: int = 1_200_000, *, sums: str = "match") -> dict:  # noqa: ANN401
    """假数据源 + 随数据集一起发布的 `<文件>.sha256sum`。.

    `_sum_urls()` 是在数据源 URL 后面接 `.sha256sum`, 所以 file:// 镜像天然可用 ——
    测试不需要任何网络, 走的却是和线上同一段代码。.
    .
    """
    import hashlib  # noqa: PLC0415

    source = tmp_path / "geo-src-sums"
    source.mkdir(exist_ok=True)
    for name in ("geoip.dat", "geosite.dat"):
        (source / name).write_bytes(b"ZP" * (size // 2))
        if sums == "absent":
            continue
        digest = (
            hashlib.sha256((source / name).read_bytes()).hexdigest()
            if sums == "match"
            else "f" * 64                      # 上游换了一版, 本地还是旧的
        )
        (source / f"{name}.sha256sum").write_text(f"{digest}  {name}\n")
    return {name: [(source / name).as_uri()] for name in ("geoip.dat", "geosite.dat")}


def test_geodata_version_visible_and_up_to_date(client: Any, configured: Any, home: Any, monkeypatch: Any, tmp_path: Any) -> Any:  # noqa: ANN401, ARG001
    """装好数据后, 面板要能说出"数据是哪一版、是不是最新的"。."""
    from zeroproxy import geodata  # noqa: PLC0415

    monkeypatch.setattr(geodata, "SOURCES", _geo_sources_with_sums(tmp_path))
    state = config.load_state()
    assert geodata.update(state, validate=False)[0] is True  # noqa: S101
    assert state["geodata"]["up_to_date"] is True  # noqa: S101

    body = client.get("/api/geodata/check").json()
    assert body["up_to_date"] is True  # noqa: S101
    # 卡片显示的是每个文件的内容指纹 (sha256 前缀), 更新前后对一眼就知道换没换
    assert body["geo"]["files"]["geoip.dat"]["sha256"]  # noqa: S101
    assert body["geo"]["checked_at"] > 0  # noqa: S101

    dash = client.get("/api/dashboard").json()["geodata"]
    for key in ("dataset_build", "dataset_sha", "checked_at", "up_to_date"):
        assert key in dash, key  # noqa: S101
    assert dash["up_to_date"] is True  # noqa: S101


def test_geodata_update_skips_download_when_content_unchanged(client: Any, configured: Any, home: Any, monkeypatch: Any, tmp_path: Any) -> Any:  # noqa: ANN401, ARG001
    """内容一致就不该再下 28 MB —— 但仍要记一次"核对时间"。."""
    from zeroproxy import geodata  # noqa: PLC0415

    monkeypatch.setattr(geodata, "SOURCES", _geo_sources_with_sums(tmp_path))
    state = config.load_state()
    assert geodata.update(state, validate=False)[0] is True  # noqa: S101
    written_at = state["geodata"]["updated_at"]
    fingerprint = state["geodata"]["files"]["geoip.dat"]["sha256"]

    ok, detail, _ = geodata.update(state, validate=False)
    assert ok and "已是最新" in detail  # noqa: PT018, S101
    assert state["geodata"]["updated_at"] == written_at          # 文件没有被重写  # noqa: S101
    assert state["geodata"]["files"]["geoip.dat"]["sha256"] == fingerprint  # noqa: S101
    assert state["geodata"]["checked_at"] >= written_at          # 但核对记录刷新了  # noqa: S101


def test_geodata_check_detects_newer_upstream(client: Any, configured: Any, home: Any, monkeypatch: Any, tmp_path: Any) -> Any:  # noqa: ANN401, ARG001
    """上游换版时要如实说"有新版本", 不能因为本地文件还在就报"已是最新"。."""
    from zeroproxy import geodata  # noqa: PLC0415

    monkeypatch.setattr(geodata, "SOURCES", _geo_sources_with_sums(tmp_path))
    state = config.load_state()
    assert geodata.update(state, validate=False)[0] is True  # noqa: S101

    monkeypatch.setattr(geodata, "SOURCES", _geo_sources_with_sums(tmp_path, sums="newer"))
    body = client.get("/api/geodata/check").json()
    assert body["up_to_date"] is False  # noqa: S101
    assert body["geo"]["up_to_date"] is False  # noqa: S101
    assert body["geo"]["files"]["geoip.dat"]["expected"][:8] == "ffffffff"  # noqa: S101


def test_geodata_check_unknown_when_mirror_unreachable(client: Any, configured: Any, home: Any, monkeypatch: Any, tmp_path: Any) -> Any:  # noqa: ANN401, ARG001
    """问不到上游是 None, 不是 False —— "不知道"和"有新版"在面板上是两句话。."""
    from zeroproxy import geodata  # noqa: PLC0415

    monkeypatch.setattr(geodata, "SOURCES", _geo_sources_with_sums(tmp_path, sums="absent"))
    state = config.load_state()
    assert geodata.update(state, validate=False)[0] is True  # noqa: S101
    assert state["geodata"]["up_to_date"] is None  # noqa: S101

    body = client.get("/api/geodata/check").json()
    assert body["up_to_date"] is None  # noqa: S101
    assert body["detail"]                     # 面板要能说出为什么核对不了  # noqa: S101


def test_geodata_ttl_counts_from_last_check(home: Any) -> Any:  # noqa: ANN401, ARG001
    """核对过 (内容没变) 之后 TTL 从"上次核对"起算, 否则每 6 小时白问一次上游。."""
    import time as _time  # noqa: PLC0415

    from zeroproxy import config as _config  # noqa: PLC0415
    from zeroproxy import geodata  # noqa: PLC0415

    geo_dir = _config.paths()["geo_dir"]
    os.makedirs(geo_dir, exist_ok=True)  # noqa: PTH103
    for name, minimum in geodata.MIN_BYTES.items():
        with open(os.path.join(geo_dir, name), "wb") as fh:  # noqa: PTH118, PTH123
            fh.write(b"ZP" * (minimum // 2 + 8))

    now = int(_time.time())
    stale = now - geodata.GEODATA_TTL - 60
    fresh_check = {"geodata": {"enabled": True, "updated_at": stale, "checked_at": now - 5}}
    assert geodata.wants_update(fresh_check, now=now) is False  # noqa: S101
    stale_check = {"geodata": {"enabled": True, "updated_at": stale, "checked_at": stale}}
    assert geodata.wants_update(stale_check, now=now) is True  # noqa: S101


# ---------------------------------------------------------------- 内核升级开关


# ---------------------------------------------------------------- 终端快捷管理 (z)  # noqa: ERA001


def test_workspace_navigation_targets_existing_sections() -> Any:  # noqa: ANN401
    """All five workspaces have real targets; every main section has one owner."""
    import re  # noqa: PLC0415
    from pathlib import Path  # noqa: PLC0415

    static = Path(__file__).resolve().parents[1] / "static"
    html = (static / "index.html").read_text(encoding="utf-8")
    nav_html = html.split('id="dash-nav"', 1)[1].split("</nav>", 1)[0]
    links = re.findall(r'<a href="#([\w-]+)"[^>]*data-workspace="([\w-]+)"', nav_html)
    assert [key for _, key in links] == ["network", "devices", "routing", "diagnostics", "maintenance"]  # noqa: S101
    sections = set(re.findall(r'<section[^>]*id="([\w-]+)"', html)) - {"view-setup", "view-login", "view-dash"}
    workspace = (static / "app" / "views" / "workspace.js").read_text(encoding="utf-8")
    owners = re.findall(r"ids: \[([^\]]+)\]", workspace)
    assigned = [id_ for owner in owners for id_ in re.findall(r'"([\w-]+)"', owner)]
    assert len(assigned) == len(set(assigned)), "A section belongs to multiple workspaces"  # noqa: S101
    assert set(assigned) == sections, "A section is unreachable from the workspace navigation"  # noqa: S101
    assert all(target in sections for target, _ in links)  # noqa: S101


def test_node_description_wraps_instead_of_being_cut_off() -> Any:  # noqa: ANN401
    """节点下面那句"这个协议是干什么的"必须能折行。.

    以前是 `white-space: nowrap` + 省略号: 窗口一窄整句就被切成 "…", 而这句恰恰是
    用户挑协议时唯一的依据 (用户反馈"文字太多会被截断, 也不美观")。这里钉住两条:
    说明允许折行 (有行数上限), 并且窄屏有一套堆叠布局把整卡宽度让给它。.
    .
    """
    import re  # noqa: PLC0415
    from pathlib import Path  # noqa: PLC0415

    css = (
        Path(__file__).resolve().parents[1] / "static" / "app" / "style" / "components.css"
    ).read_text(encoding="utf-8")
    rule = re.search(r"\.node-card \.nc-desc \{[^}]*\}", css)
    assert rule, "找不到 .nc-desc 的样式"  # noqa: S101
    body = rule.group(0)
    assert "nowrap" not in body, "说明文字又变成单行省略号了"  # noqa: S101
    assert "line-clamp" in body, "说明文字没有行数上限 (长句会撑破行高)"  # noqa: S101

    narrow = re.search(r"@media \(max-width: 980px\) \{.*?\n\}", css, re.S)  # noqa: FURB167
    assert narrow, "缺少窄屏断点 (五列塞不下时说明会被压成省略号)"  # noqa: S101
    assert "grid-template-areas" in narrow.group(0), "窄屏没有改成堆叠布局"  # noqa: S101
#
# 用户的原始诉求: "预防用户忘记密码 —— SSH 上输入 z 就能进终端管理: 1 改账号密码,
# 2 在线更新, 0 退出"。这里逐条钉住: 菜单真的列出那三件事、改密码不要求旧密码
# (忘了才用这条路) 且旧会话一起作废、更新走的是与面板同一个 upgrade.sh、
# 生成的 z 命令真的能跑起来、安装/升级/卸载脚本都认得它。

def test_cli_menu_lists_what_the_user_asked_for(home: Any, capsys: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """test_cli_menu_lists_what_the_user_asked_for。."""
    from zeroproxy import cli  # noqa: PLC0415

    monkeypatch.setattr(cli, "_ask", lambda prompt="": "0")  # noqa: ARG005
    assert cli.main([]) == 0  # noqa: S101
    text = capsys.readouterr().out
    assert "ZeroProxy 终端管理" in text  # noqa: S101
    assert "1) 修改面板账号 / 密码" in text  # noqa: S101
    assert "2) 在线更新到最新版本" in text  # noqa: S101
    assert "0) 退出" in text  # noqa: S101


def test_cli_menu_rejects_a_bogus_choice_then_exits(home: Any, capsys: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """test_cli_menu_rejects_a_bogus_choice_then_exits。."""
    from zeroproxy import cli  # noqa: PLC0415

    answers = iter(["9", "0"])
    monkeypatch.setattr(cli, "_ask", lambda prompt="": next(answers))  # noqa: ARG005
    assert cli.main([]) == 0  # noqa: S101
    assert "没有这个选项" in capsys.readouterr().out  # noqa: S101


def test_cli_changes_password_without_the_old_one_and_kills_sessions(
    client: Any, configured: Any, home: Any, capsys: Any, monkeypatch: Any,  # noqa: ANN401, ARG001
) -> Any:  # noqa: ANN401
    """忘记密码时的兜底: SSH 里直接改 (不要求旧密码), 且旧会话一起作废。."""
    from zeroproxy import cli, config, crypto  # noqa: PLC0415

    state = config.load_state()
    state["sessions"] = {
        "stale-token": {"username": "admin", "created": 0, "expires": 9999999999, "ip": "1.2.3.4"},
    }
    config.save_state(state)

    monkeypatch.setattr(cli, "_ask", lambda prompt="": "boss")  # noqa: ARG005
    answers = iter(["new-password-1", "new-password-1"])
    monkeypatch.setattr(cli, "_ask_password", lambda prompt="": next(answers))  # noqa: ARG005
    assert cli.main(["passwd"]) == 0  # noqa: S101

    state = config.load_state()
    assert state["admin"]["username"] == "boss"  # noqa: S101
    assert crypto.verify_password("new-password-1", state["admin"]["password_hash"])  # noqa: S101
    assert state["sessions"] == {}                       # 改了密码, 旧会话不该继续有效  # noqa: S101
    assert state["uuid"] == config.load_state()["uuid"]  # 节点凭据没被动过  # noqa: S101
    assert any(e["action"] == "account_update_cli" for e in state["audit"])  # noqa: S101
    out = capsys.readouterr().out
    assert "boss" in out and "注销其它 1 个登录会话" in out  # noqa: PT018, S101


def test_cli_rejects_bad_passwords_without_touching_state(
    client: Any, configured: Any, home: Any, capsys: Any, monkeypatch: Any,  # noqa: ANN401, ARG001
) -> Any:  # noqa: ANN401
    """test_cli_rejects_bad_passwords_without_touching_state。."""
    from zeroproxy import cli, config  # noqa: PLC0415

    before = config.load_state()["admin"]["password_hash"]
    monkeypatch.setattr(cli, "_ask", lambda prompt="": "")  # noqa: ARG005

    answers = iter(["123", "123"])
    monkeypatch.setattr(cli, "_ask_password", lambda prompt="": next(answers))  # noqa: ARG005
    assert cli.main(["passwd"]) == 1  # noqa: S101
    assert "密码长度" in capsys.readouterr().out  # noqa: S101

    answers = iter(["good-password-1", "good-password-2"])
    monkeypatch.setattr(cli, "_ask_password", lambda prompt="": next(answers))  # noqa: ARG005
    assert cli.main(["passwd"]) == 1  # noqa: S101
    assert "不一致" in capsys.readouterr().out  # noqa: S101

    assert config.load_state()["admin"]["password_hash"] == before  # noqa: S101


def test_cli_update_runs_the_same_script_as_the_panel(home: Any, capsys: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """终端里的"在线更新"必须与面板「一键更新」是同一条路径 (同一个 upgrade.sh)。."""
    from zeroproxy import cli, config  # noqa: PLC0415

    script = config.paths()["upgrade_script"]
    os.makedirs(os.path.dirname(script), exist_ok=True)  # noqa: PTH103, PTH120
    with open(script, "w", encoding="utf-8") as fh:  # noqa: PTH123
        fh.write("#!/usr/bin/env bash\nexit 0\n")
    monkeypatch.setattr(cli.update, "remote_version", lambda timeout=8: (True, "9.9.9", "test-mirror"))  # noqa: ARG005
    monkeypatch.setattr(cli, "_ask", lambda prompt="": "y")  # noqa: ARG005
    seen: dict = {}

    def _fake_call(cmd: Any) -> Any:  # noqa: ANN401
        seen["cmd"] = cmd
        return 0

    monkeypatch.setattr(cli.subprocess, "call", _fake_call)

    assert cli.main(["update"]) == 0  # noqa: S101
    assert seen["cmd"] == ["bash", script]  # noqa: S101
    out = capsys.readouterr().out
    assert "当前版本" in out and "9.9.9" in out  # noqa: PT018, S101


def test_cli_update_without_script_says_what_to_do(home: Any, capsys: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """test_cli_update_without_script_says_what_to_do。."""
    from zeroproxy import cli  # noqa: PLC0415

    monkeypatch.setattr(cli.update, "remote_version", lambda timeout=8: (False, "", "离线"))  # noqa: ARG005
    assert cli.main(["update"]) == 1  # noqa: S101
    out = capsys.readouterr().out
    assert "没找到升级脚本" in out and "一键升级" in out  # noqa: PT018, S101


def test_installed_z_command_actually_runs(home: Any, tmp_path: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """生成的 z 命令真能跑起来 (面板进不去时它是唯一入口, 不能只是"看起来装好了")。.

    这里用一个假的 `venv/bin/python` 来验**包装脚本本身**: ZP_HOME / PYTHONPATH 有没有
    注入、参数有没有原样传给 `-m zeroproxy.cli`。真 cli 的行为由上面几条直接调用覆盖
    —— 造真 venv 要装一遍依赖, 不值得 (而且用符号链接假造的 venv 会让解释器以为自己
    不在 venv 里, cryptography 直接 import 失败, 那条路验不出真问题)。.
    .
    """
    import subprocess  # noqa: PLC0415

    from zeroproxy import cli  # noqa: PLC0415

    fake_python = tmp_path / "venv" / "bin" / "python"
    fake_python.parent.mkdir(parents=True)
    fake_python.write_text('#!/bin/sh\necho "ARGS:$*"\necho "ZPHOME:$ZP_HOME"\necho "PY:$PYTHONPATH"\n')
    fake_python.chmod(0o755)
    bin_dir = tmp_path / "bin"
    assert cli.install_shortcut(str(bin_dir)) == 0  # noqa: S101
    for name in ("z", "zeroproxy"):
        text = (bin_dir / name).read_text(encoding="utf-8")
        assert cli.WRAPPER_MARK in text and str(home) in text  # noqa: PT018, S101
    done = subprocess.run([str(bin_dir / "z"), "status"], capture_output=True, text=True, check=False)  # noqa: S603
    assert done.returncode == 0, done.stderr  # noqa: S101
    assert "ARGS:-m zeroproxy.cli status" in done.stdout      # 参数原样透传  # noqa: S101
    assert f"ZPHOME:{home}" in done.stdout                    # ZP_HOME 已注入  # noqa: S101
    assert f"PY:{home}" in done.stdout                        # 包能被找到  # noqa: S101


def test_z_is_not_hijacked_when_taken_by_someone_else(home: Any, tmp_path: Any, capsys: Any) -> Any:  # noqa: ANN401
    """`z` 已被别的东西占用 (比如 zoxide) 时不覆盖, 只装长名字并说清楚。."""
    from zeroproxy import cli  # noqa: PLC0415

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "z").write_text("#!/bin/sh\n# zoxide\n", encoding="utf-8")
    assert cli.install_shortcut(str(bin_dir)) == 0  # noqa: S101
    assert (bin_dir / "z").read_text(encoding="utf-8") == "#!/bin/sh\n# zoxide\n"  # noqa: S101
    assert "zeroproxy" in (bin_dir / "zeroproxy").read_text(encoding="utf-8")  # noqa: S101
    # 面板目录里那份兜底一定会装上: PATH 里没有 /usr/local/bin 时靠它
    assert (home / "z").exists() and os.access(home / "z", os.X_OK)  # noqa: PT018, S101
    out = capsys.readouterr().out
    assert "已存在且不是本程序装的" in out and "zeroproxy" in out  # noqa: PT018, S101


def test_shortcut_warns_when_its_directory_is_not_in_path(home: Any, tmp_path: Any, capsys: Any) -> Any:  # noqa: ANN401
    """装到 PATH 之外的目录时要当场说清 —— 否则用户敲 z 只会看到 command not found。."""
    from zeroproxy import cli  # noqa: PLC0415

    bin_dir = tmp_path / "somewhere-not-in-path"
    assert cli.install_shortcut(str(bin_dir)) == 0  # noqa: S101
    out = capsys.readouterr().out
    assert "不在 PATH 里" in out and str(home / "z") in out  # noqa: PT018, S101


def test_shortcut_prefers_a_standard_dir_that_is_in_path(home: Any, monkeypatch: Any, tmp_path: Any) -> Any:  # noqa: ANN401, ARG001
    """标准目录优先, 但必须是 PATH 里的那个 (否则装了也敲不动)。."""
    from zeroproxy import cli  # noqa: PLC0415

    custom = f"{tmp_path}/custom-bin"
    monkeypatch.setenv("PATH", f"/usr/local/bin:/usr/bin:{custom}")
    # 可写性单独控制, 免得断言依赖"这台机器上 /usr/bin 能不能写"这种环境事实
    monkeypatch.setattr(cli, "_writable_dir", lambda path, create=False: path == "/usr/local/bin")  # noqa: ARG005
    assert cli._pick_bin_dir(None) == "/usr/local/bin"  # noqa: S101, SLF001
    monkeypatch.setattr(cli, "_writable_dir", lambda path, create=False: path == "/usr/bin")  # noqa: ARG005
    assert cli._pick_bin_dir(None) == "/usr/bin"            # 前者不可写就退到下一个  # noqa: S101, SLF001
    monkeypatch.setattr(cli, "_writable_dir", lambda path, create=False: path == custom)  # noqa: ARG005
    assert cli._pick_bin_dir(None) == custom                # 标准目录都不可写 → PATH 里第一个可写的  # noqa: S101, SLF001
    monkeypatch.setattr(cli, "_writable_dir", lambda path, create=False: True)  # noqa: ARG005
    assert cli._pick_bin_dir("/tmp/explicit") == "/tmp/explicit"   # 明确指定就用它  # noqa: S101, S108, SLF001
    monkeypatch.setenv("PATH", "/nowhere")
    monkeypatch.setattr(cli, "_writable_dir", lambda path, create=False: False)  # noqa: ARG005
    assert cli._pick_bin_dir(None) == "/usr/local/bin"      # 一个可写的都没有 → 交回默认值  # noqa: S101, SLF001


def test_installers_wire_up_the_terminal_shortcut() -> Any:  # noqa: ANN401
    """安装 / 升级 / 卸载三条路径都要认得 z (老部署升级完也得有)。."""
    from pathlib import Path  # noqa: PLC0415

    root = Path(__file__).resolve().parents[2]
    for name in ("install.sh", "upgrade.sh"):
        text = (root / name).read_text(encoding="utf-8")
        assert "install-shortcut" in text, name  # noqa: S101
    uninstall = (root / "uninstall.sh").read_text(encoding="utf-8")
    assert "/usr/local/bin/z" in uninstall and cli_wrapper_mark() in uninstall  # noqa: PT018, S101


def test_updaters_fetch_a_fresh_snapshot_not_a_cached_branch() -> Any:  # noqa: ANN401
    """按分支下载会被 CDN 缓存 —— 推送后几分钟内升级会装到**上一个版本**的代码。.

    真机上踩到过: 面板显示 "v2.6.28 → v2.6.28", 用户以为没升级。两个脚本都要先把
    分支/tag 解析成提交 SHA 并按 SHA 下载 (不可变快照)。install.sh 拿不到 SHA 时
    仍退回分支/tag 地址, 并带时间戳强制回源; upgrade.sh 拿不到 SHA 就中止, 不再
    下载可能过期的分支包。.
    .
    """
    from pathlib import Path  # noqa: PLC0415

    root = Path(__file__).resolve().parents[2]
    install = (root / "install.sh").read_text(encoding="utf-8")
    upgrade = (root / "upgrade.sh").read_text(encoding="utf-8")
    for name, text in (("install.sh", install), ("upgrade.sh", upgrade)):
        assert "repos/$ZP_REPO/commits/$" in text, f"{name}: 没有先解析提交 SHA"  # noqa: S101
        assert "archive/$sha.tar.gz" in text, f"{name}: 没有按 SHA 下载"  # noqa: S101
    assert "?t=" in install, "install.sh: 退路没有破缓存 (分支快照会被 CDN 缓存住)"  # noqa: S101
    assert "archive/refs/heads/$ZP_REF" not in upgrade, "upgrade.sh: 仍会下载可能被 CDN 缓存的分支包"  # noqa: S101
    assert "archive/refs/tags/$ZP_REF" not in upgrade, "upgrade.sh: 仍会下载可能被 CDN 缓存的 tag 包"  # noqa: S101
    assert "读不到提交 SHA" in upgrade, "upgrade.sh: 拿不到 SHA 时没有中止"  # noqa: S101


def cli_wrapper_mark() -> str:
    """cli_wrapper_mark。."""
    from zeroproxy import cli  # noqa: PLC0415

    return cli.WRAPPER_MARK


def test_account_update_requires_current_password(client: Any, configured: Any, home: Any) -> Any:  # noqa: ANN401, ARG001
    """改账号必须先验证当前密码 —— 面板 cookie 被偷走一个也改不了密码。."""
    body = client.post(
        "/api/account", json={"current_password": "wrong-pass", "username": "hacker"},
    ).json()
    assert "当前密码不正确" in body["error"]  # noqa: S101
    state = config.load_state()
    assert state["admin"]["username"] == USERNAME  # noqa: S101
    assert crypto.verify_password(PASSWORD, state["admin"]["password_hash"])  # noqa: S101


def test_account_update_changes_login_but_keeps_node_credentials(client: Any, configured: Any, home: Any) -> Any:  # noqa: ANN401, ARG001
    """改用户名 / 密码只影响"谁能登进面板", 节点凭据一律不动。."""
    uuid_before = config.load_state()["uuid"]
    body = client.post(
        "/api/account",
        json={"current_password": PASSWORD, "username": "operator", "new_password": "new-pass-2026"},
    ).json()
    assert body["ok"], body  # noqa: S101
    assert "用户名" in body["detail"] and "密码" in body["detail"]  # noqa: PT018, S101

    state = config.load_state()
    assert state["admin"]["username"] == "operator"  # noqa: S101
    assert state["uuid"] == uuid_before           # 客户端凭据不受影响  # noqa: S101

    client.post("/api/logout")
    assert client.post(  # noqa: S101
        "/api/login", json={"username": "operator", "password": PASSWORD},
    ).status_code == 401                          # 旧密码立刻失效  # noqa: PLR2004
    assert client.post(  # noqa: S101
        "/api/login", json={"username": "operator", "password": "new-pass-2026"},
    ).status_code == 200  # noqa: PLR2004


def test_account_update_validates_and_kicks_other_devices(client: Any, configured: Any, home: Any) -> Any:  # noqa: ANN401, ARG001
    """用户名 / 密码格式要校验; 改密码把别的设备踢下线, 当前这台留着。."""
    assert "用户名" in client.post("/api/account", json={  # noqa: S101
        "current_password": PASSWORD, "username": "x",
    }).json()["error"]
    assert "长度" in client.post("/api/account", json={  # noqa: S101
        "current_password": PASSWORD, "new_password": "123",
    }).json()["error"]
    assert "相同" in client.post("/api/account", json={  # noqa: S101
        "current_password": PASSWORD, "new_password": PASSWORD,
    }).json()["error"]

    client.post("/api/login", json={"username": USERNAME, "password": PASSWORD})  # 第二台设备
    assert len(config.load_state()["sessions"]) >= 2  # noqa: PLR2004, S101
    mine = client.cookies.get("zp_session")
    body = client.post(
        "/api/account", json={"current_password": PASSWORD, "new_password": "kick-everyone-else"},
    ).json()
    assert body["kicked"] >= 1  # noqa: S101
    assert list(config.load_state()["sessions"]) == [mine]  # noqa: S101
    # 当前会话仍然有效 (否则用户把自己也踢出去了)  # noqa: ERA001
    assert client.get("/api/dashboard").status_code == 200  # noqa: PLR2004, S101


def test_domain_change_rejects_before_touching_anything(client: Any, configured: Any, home: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """预检不过就当场拒绝, 而且一个字节都不改 (包括证书)。."""
    from zeroproxy import services  # noqa: PLC0415

    before = config.load_state()
    assert client.post("/api/domain", json={"domain": DOMAIN}).status_code == 400       # 同域名  # noqa: PLR2004, S101
    assert client.post("/api/domain", json={"domain": "1.2.3.4"}).status_code == 400    # IP  # noqa: PLR2004, S101
    assert client.post("/api/domain", json={"domain": "not a domain"}).status_code == 400  # noqa: PLR2004, S101

    monkeypatch.setattr(services, "resolve_host", lambda host: set())  # noqa: ARG005
    body = client.post("/api/domain", json={"domain": "new.example.com"}).json()
    assert "解析不到" in body["error"]  # noqa: S101

    # 粘整条地址进来也要认 (人不会只输主机名): 协议 / 端口 / 路径 / 大小写 / 末尾的点
    body = client.post(
        "/api/domain", json={"domain": "  HTTPS://New.Example.com:8899/panel?x=1  "},
    ).json()
    assert "new.example.com" in body["error"], body       # 已归一化后再去解析  # noqa: S101

    # 新域名解析到别人家, 本机自己的域名照常解析 —— 预检必须能分辨这两者
    monkeypatch.setattr(
        services, "resolve_host",
        lambda host: {"198.51.100.9"} if host == "new.example.com" else {"203.0.113.7"},
    )
    monkeypatch.setattr(services, "public_ip", lambda: {"ip": "203.0.113.7", "at": 1})
    body = client.post("/api/domain", json={"domain": "new.example.com"}).json()
    assert "不在其中" in body["error"]  # noqa: S101

    after = config.load_state()
    assert after["domain"] == before["domain"]  # noqa: S101
    assert after["cert"] == before["cert"]  # noqa: S101


def test_domain_change_deploys_and_hands_off_session(client: Any, configured: Any, home: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """换域名走完部署: state / nginx 配置 / 订阅地址全换, 并给一张一次性交接票据。."""
    from zeroproxy import config as _config  # noqa: PLC0415
    from zeroproxy import services  # noqa: PLC0415

    monkeypatch.setattr(services, "resolve_host", lambda host: {"203.0.113.7"})  # noqa: ARG005
    monkeypatch.setattr(services, "public_ip", lambda: {"ip": "203.0.113.7", "at": 1})

    body = client.post("/api/domain", json={"domain": "proxy2.example.com"}).json()
    assert body["ok"], body.get("detail")  # noqa: S101
    state = _config.load_state()
    assert state["domain"] == "proxy2.example.com"  # noqa: S101
    assert "proxy2.example.com" in open(_config.paths()["nginx_home"], encoding="utf-8").read()  # noqa: PTH123, S101

    redirect = body["redirect"]
    assert redirect["url"].startswith("https://proxy2.example.com")  # noqa: S101
    assert redirect["handoff"].startswith("zph_")  # noqa: S101
    assert redirect["ready"] is True  # noqa: S101

    dash = client.get("/api/dashboard").json()
    assert "proxy2.example.com" in dash["subscription_url"]  # noqa: S101
    assert "proxy2.example.com" in dash["nodes"][0]["share_link"]  # noqa: S101

    # 交接票据: 单次有效 (第二次用就失效), 伪造的当然也不行
    assert client.post("/api/session/handoff", json={"token": "zph_nope"}).status_code == 401  # noqa: PLR2004, S101
    assert client.post("/api/session/handoff", json={"token": redirect["handoff"]}).status_code == 200  # noqa: PLR2004, S101
    assert client.post("/api/session/handoff", json={"token": redirect["handoff"]}).status_code == 401  # noqa: PLR2004, S101
    assert any(e["action"] == "handoff_login" for e in _config.load_state()["audit"])  # noqa: S101


def test_domain_change_rolls_back_when_landing_fails(client: Any, configured: Any, home: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """配置落地失败必须整份退回原域名 —— 换域名失败不该让面板彻底进不去。."""
    from zeroproxy import apply, services  # noqa: PLC0415

    monkeypatch.setattr(services, "resolve_host", lambda host: {"203.0.113.7"})  # noqa: ARG005
    monkeypatch.setattr(services, "public_ip", lambda: {"ip": "203.0.113.7", "at": 1})

    real = apply.reapply
    calls = {"n": 0}

    def flaky(state: Any, timeout: Any=0, progress: Any=None) -> Any:  # noqa: ANN401
        """flaky。."""
        calls["n"] += 1
        if calls["n"] == 1:
            return [{"name": "生成 Nginx 配置", "ok": False, "detail": "写不进去", "ms": 0}]
        return real(state, timeout=timeout, progress=progress)

    monkeypatch.setattr(apply, "reapply", flaky)
    body = client.post("/api/domain", json={"domain": "broken.example.com"}).json()
    assert not body["ok"] and "回滚" in body["detail"]  # noqa: PT018, S101
    assert any(s["name"] == "回滚到原域名" for s in body["steps"])  # noqa: S101
    assert config.load_state()["domain"] == DOMAIN  # noqa: S101


def test_remote_version_takes_newest_across_mirrors(home: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """镜像之间会有一段时间的 CDN 缓存差 —— 版本检查必须取**最新**的那个。.

    以前是"第一个成功的就返回", 而第一个镜像 raw.githubusercontent 的缓存最长:
    v2.6.23 发布后实测 raw 还在吐 2.6.22, gh-proxy 已经是 2.6.23 —— 面板于是显示
    "已是最新", 用户以为没发布成功。现在四个镜像并发问一遍, 谁最新信谁。.
    .
    """
    from zeroproxy import update  # noqa: PLC0415

    class _Resp:
        def __init__(self, body: Any) -> Any:  # noqa: ANN401
            self._body = body

        def read(self, _n: Any=None) -> Any:  # noqa: ANN401
            """read。."""
            return self._body

        def __enter__(self) -> Any:  # noqa: ANN401
            return self

        def __exit__(self, *_exc) -> Any:  # noqa: ANN002, ANN401
            return False

    def _mirrors(request: Any, timeout: Any=None) -> Any:  # noqa: ANN401, ARG001
        url = request.full_url
        # 注意顺序: gh-proxy 的地址里也含 raw.githubusercontent, 先判断它
        if "gh-proxy" in url:
            return _Resp(b'__version__ = "2.6.23"\n')      # 已经拿到新版
        if "raw.githubusercontent" in url:
            return _Resp(b'__version__ = "2.6.22"\n')      # CDN 还没刷新
        msg = "blocked"
        raise OSError(msg)

    monkeypatch.setattr(update.urllib.request, "urlopen", _mirrors)
    ok, latest, source = update.remote_version()
    assert ok and latest == "2.6.23" and "gh-proxy" in source  # noqa: PT018, S101

    def _down(*_a, **_k) -> Any:  # noqa: ANN002, ANN003, ANN401
        msg = "network down"
        raise OSError(msg)

    monkeypatch.setattr(update.urllib.request, "urlopen", _down)
    ok, latest, source = update.remote_version()
    assert not ok and latest == "" and "down" in source  # noqa: PT018, S101


def test_dashboard_exposes_server_public_ip(client: Any, configured: Any, home: Any) -> Any:  # noqa: ANN401, ARG001
    """顶部「出口 IP」卡片要能同时拿到本机公网 IP。.

    链式代理下"本机 IP"和"落地出口 IP"是两个不同的地址, 而以前面板只给落地那个 ——
    用户要填进客户端的那一个反而无处可查。公网 IP 不在网卡上 (云主机是 NAT /
    弹性 IP), 只能问外部回显服务; 测试必须离线, 所以 conftest 里 ZP_PUBLIC_IP=0
    把整个读取关掉: 这时面板如实给空值 + 空时间戳, 绝不编一个地址出来。.
    .
    """
    from zeroproxy import services  # noqa: PLC0415

    srv = client.get("/api/dashboard").json()["system"]["server"]
    for key in ("public_ip", "public_ip_at"):
        assert key in srv, key  # noqa: S101
    assert srv["public_ip"] == ""  # noqa: S101
    assert services.public_ip()["ip"] == ""  # noqa: S101


def test_public_ip_reads_echo_and_retries_after_failure(home: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """读回显服务 → 落进缓存; 失败不清掉上次的好值, 但要安排重试而不是等满一小时。."""
    import time as _time  # noqa: PLC0415

    from zeroproxy import services  # noqa: PLC0415

    monkeypatch.setenv("ZP_PUBLIC_IP", "1")
    monkeypatch.setattr(services, "IP_ECHO_DIRECT", ("http://echo.invalid/",))

    class _Resp:
        def read(self, _n: Any=None) -> Any:  # noqa: ANN401
            """read。."""
            return b"203.0.113.55\n"

        def __enter__(self) -> Any:  # noqa: ANN401
            return self

        def __exit__(self, *_exc) -> Any:  # noqa: ANN002, ANN401
            return False

    monkeypatch.setattr(services.urllib.request, "urlopen", lambda *_a, **_k: _Resp())
    assert services.refresh_public_ip()["ip"] == "203.0.113.55"  # noqa: S101
    assert services.public_ip()["ip"] == "203.0.113.55"  # noqa: S101

    def _down(*_a, **_k) -> Any:  # noqa: ANN002, ANN003, ANN401
        msg = "network down"
        raise OSError(msg)

    monkeypatch.setattr(services.urllib.request, "urlopen", _down)
    assert services.refresh_public_ip()["ip"] == ""  # noqa: S101
    snap = services.public_ip()
    assert snap["ip"] == "203.0.113.55"           # 网络抖一下不该让卡片变空  # noqa: S101
    assert snap["at"] < int(_time.time())         # 时间戳被推回 → 过 PUBLIC_IP_RETRY 秒就重试  # noqa: S101


def _capture_update_start(monkeypatch: Any, tmp_path: Any) -> dict:  # noqa: ANN401
    """让 update.start() 走"没有 systemd-run"的兜底分支, 并抓下它给脚本的环境。."""
    from zeroproxy import services, update  # noqa: PLC0415

    script = tmp_path / "upgrade.sh"
    script.write_text("#!/usr/bin/env bash\nexit 0\n")
    monkeypatch.setattr(services, "is_prod", lambda: True)
    monkeypatch.setattr(update, "upgrade_script", lambda: str(script))
    monkeypatch.setattr(update.shutil, "which", lambda _name: None)
    seen: dict = {}

    class _FakePopen:
        def __init__(self, cmd: Any, **kwargs) -> Any:  # noqa: ANN003, ANN401
            seen["cmd"] = cmd
            seen["env"] = kwargs.get("env") or {}

    monkeypatch.setattr(update.subprocess, "Popen", _FakePopen)
    return seen


def test_update_start_passes_core_flag(client: Any, configured: Any, home: Any, monkeypatch: Any, tmp_path: Any) -> Any:  # noqa: ANN401, ARG001
    """"同时升级内核"必须真的把 ZP_UPDATE_CORE=1 交到 upgrade.sh 手里。.

    内核 (Xray / Hysteria 2) 升级会改变配置语义 —— 本项目为 Xray 25 的
    allowInsecure / 证书字段改名、REALITY 密钥换算法都踩过坑, 所以它默认关闭,
    只由用户显式勾选触发。整条链路 (勾选 → /api/update → update.start →
    upgrade.sh) 任何一环静默丢掉这个开关, 都会变成"我勾了却没升 / 它自己升了"。.
    .
    """
    from zeroproxy import update  # noqa: PLC0415

    seen = _capture_update_start(monkeypatch, tmp_path)
    ok, detail = update.start(trigger="panel", core=True)
    assert ok, detail  # noqa: S101
    assert seen["env"]["ZP_UPDATE_CORE"] == "1"  # noqa: S101
    assert seen["env"]["ZP_TRIGGER"] == "panel"  # noqa: S101
    assert update._read_status()["core"] is True  # noqa: S101, SLF001


def test_update_start_defaults_to_panel_only(client: Any, configured: Any, home: Any, monkeypatch: Any, tmp_path: Any) -> Any:  # noqa: ANN401, ARG001
    """不勾选时内核一律不动 (默认路径必须是"只换面板代码")。."""
    from zeroproxy import update  # noqa: PLC0415

    seen = _capture_update_start(monkeypatch, tmp_path)
    ok, detail = update.start(trigger="panel")
    assert ok, detail  # noqa: S101
    assert seen["env"]["ZP_UPDATE_CORE"] == "0"  # noqa: S101
    assert update._read_status()["core"] is False  # noqa: S101, SLF001


def _geo_local_sources(tmp_path: Any, size: int = 1_200_000) -> dict:  # noqa: ANN401
    """file:// 假数据源 (不依赖网络), 但要是**合法的** geoip/geosite 数据。.

    以前这里写的是几 MB 的随机字节 —— 不装 xray 时看不出问题, 一旦带上真实的
    `ZP_XRAY_BIN` 跑 (conftest 里那条推荐命令), `geodata._validate` 会用真 xray
    校验, 结果是"数据可被加载" 直接不成立, 5 个用例一起红。这里手工编一份最小
    的 protobuf: geoip 里带 PRIVATE、geosite 里带 CATEGORY-ADS-ALL (xray 会把
    `geoip:private` / `geosite:category-ads-all` 都转成大写再查表), 再按体积补齐
    无意义但合法的条目。.
    .
    """
    source = tmp_path / "geo-src-live"
    source.mkdir()
    (source / "geoip.dat").write_bytes(_fake_geodat(size, kind="geoip"))
    (source / "geosite.dat").write_bytes(_fake_geodat(size, kind="geosite"))
    return {name: [(source / name).as_uri()] for name in ("geoip.dat", "geosite.dat")}


def _fake_geodat(size: int, kind: str) -> bytes:  # noqa: C901
    """按 V2Ray 的 geoip/geosite protobuf 结构编一份能被真 xray 读进去的数据。."""
    import os as _os  # noqa: PLC0415

    def varint(value: int) -> bytes:
        """varint。."""
        out = bytearray()
        while True:
            chunk = value & 0x7F
            value >>= 7
            out.append(chunk | (0x80 if value else 0))
            if not value:
                return bytes(out)

    def f_bytes(field: int, payload: bytes) -> bytes:
        """f_bytes。."""
        return varint((field << 3) | 2) + varint(len(payload)) + payload

    def f_varint(field: int, value: int) -> bytes:
        """f_varint。."""
        return varint(field << 3) + varint(value)

    if kind == "geoip":
        # GeoIP: country_code + repeated CIDR{ip, prefix}
        body = f_bytes(1, b"PRIVATE")
        body += f_bytes(2, f_bytes(1, bytes([10, 0, 0, 0])) + f_varint(2, 8))
        while len(body) < size - 400:
            body += f_bytes(2, f_bytes(1, _os.urandom(4)) + f_varint(2, 24))
    else:
        # GeoSite: country_code + repeated Domain{type, value} (type=0 普通域名后缀)
        body = f_bytes(1, b"CATEGORY-ADS-ALL")
        body += f_bytes(2, f_varint(1, 0) + f_bytes(2, b"doubleclick.net"))
        while len(body) < size - 400:
            body += f_bytes(2, f_varint(1, 0) + f_bytes(2, b"x%d.example" % len(body)))
    out = f_bytes(1, body)
    # 精确补齐到目标体积: 顶层 field 1 是可重复的, 再追加一条只有 code 的条目
    # (没人引用它, 但 protobuf 完全合法), 长度按 1 字节步进调到位。
    for pad in range(400):
        filler = f_bytes(1, f_bytes(1, b"P" * pad))
        if len(out) + len(filler) == size:
            return out + filler
    msg = "补不齐体积"
    raise AssertionError(msg)


def _wait_job(client: Any, job_id: str, timeout: float = 30.0) -> dict:  # noqa: ANN401
    import time  # noqa: PLC0415

    deadline = time.time() + timeout
    snap: dict = {}
    while time.time() < deadline:
        snap = client.get(f"/api/apply/job?id={job_id}").json()
        if snap.get("state") != "running":
            return snap
        time.sleep(0.05)
    return snap


def test_geodata_update_failure_leaves_a_visible_reason(client: Any, configured: Any, home: Any, monkeypatch: Any, tmp_path: Any) -> Any:  # noqa: ANN401, ARG001
    """下载失败必须留下原因 (state + 仪表盘字段 + 审计), 不能只在 toast 里闪 2 秒。.

    以前卡片上永远只有"数据未下载", 用户完全不知道是镜像不可达、被限流,
    还是校验没过 —— 于是只能反复点按钮。.
    .
    """
    from zeroproxy import geodata  # noqa: PLC0415

    bogus = tmp_path / "bogus.dat"
    bogus.write_bytes(b"<!doctype html>404")
    monkeypatch.setattr(
        geodata, "SOURCES", {name: [bogus.as_uri()] for name in geodata.MIN_BYTES},
    )

    body = client.post("/api/geodata/update").json()
    assert body["ok"] is False  # noqa: S101
    assert "体积异常" in body["detail"]  # noqa: S101

    state = config.load_state()
    assert "体积异常" in state["geodata"]["last_error"]  # noqa: S101
    assert state["geodata"]["last_attempt"] > 0  # noqa: S101
    assert "体积异常" in client.get("/api/dashboard").json()["geodata"]["last_error"]  # noqa: S101
    assert any(e["action"] == "geodata_update_failed" for e in state["audit"])  # noqa: S101


def test_diagnose_reports_why_geodata_is_missing(client: Any, configured: Any, home: Any, monkeypatch: Any, tmp_path: Any) -> Any:  # noqa: ANN401, ARG001
    """自检也要能说出"上次为什么没下下来" —— 否则用户只能反复点按钮。."""
    from zeroproxy import geodata  # noqa: PLC0415

    bogus = tmp_path / "bogus.dat"
    bogus.write_bytes(b"<!doctype html>404")
    monkeypatch.setattr(
        geodata, "SOURCES", {name: [bogus.as_uri()] for name in geodata.MIN_BYTES},
    )
    client.post("/api/geodata/update")

    checks = {c["name"]: c for c in client.get("/api/diagnose").json()["checks"]}
    assert "上次更新失败" in checks["GeoIP 数据"]["detail"], checks["GeoIP 数据"]  # noqa: S101


def test_geodata_update_runs_as_background_job(client: Any, configured: Any, home: Any, monkeypatch: Any, tmp_path: Any) -> Any:  # noqa: ANN401, ARG001
    """下载是长任务: 接口立刻回执 + 后台任务 + 进度轮询 (和 v2.6.9 的改配置一致)。.

    以前是同步等: 慢线路上面板只有一句"下载中…", 而且成功后同一条请求还要重启
    Xray —— 走本机链路访问面板的浏览器会被掐断, 用户看到的就是"下载失败"。.
    .
    """
    from zeroproxy import apply, geodata  # noqa: PLC0415

    monkeypatch.setenv("ZP_APPLY_ASYNC", "1")
    monkeypatch.setattr(geodata, "SOURCES", _geo_local_sources(tmp_path))

    body = client.post("/api/geodata/update").json()
    job = body.get("job") or {}
    assert job.get("state") == "running" and body["steps"] == [], body  # noqa: PT018, S101
    assert job["total"] == len(geodata.SOURCES) + 1 + len(apply.STEP_NAMES), job  # noqa: S101

    snap = _wait_job(client, job["id"])
    assert snap["state"] == "done", snap  # noqa: S101
    names = [s["name"] for s in snap["steps"]]
    assert names[0] == "核对并更新 GeoIP 数据", names  # noqa: S101
    assert names[1:] == list(apply.STEP_NAMES), names  # noqa: S101
    assert all(s["ok"] for s in snap["steps"]), snap  # noqa: S101

    # 数据真的落地并生效, 且上一次的失败原因被清掉
    state = config.load_state()
    assert state["geodata"]["files"]["geoip.dat"]["size"] == 1_200_000  # noqa: PLR2004, S101
    assert state["geodata"]["last_error"] == ""  # noqa: S101
    assert client.get("/api/dashboard").json()["geodata"]["active"] is True  # noqa: S101


def test_geodata_update_reuses_running_job(client: Any, configured: Any, home: Any, monkeypatch: Any, tmp_path: Any) -> Any:  # noqa: ANN401, ARG001
    """连点两次不能撞车, 也不该弹"已有任务": 第二次接着第一个任务看同一个进度。."""
    import threading  # noqa: PLC0415

    from zeroproxy import geodata  # noqa: PLC0415

    monkeypatch.setenv("ZP_APPLY_ASYNC", "1")
    monkeypatch.setattr(geodata, "SOURCES", _geo_local_sources(tmp_path))

    started = threading.Event()
    release = threading.Event()
    real_update = geodata.update

    def slow_update(state: Any, **kwargs) -> Any:  # noqa: ANN003, ANN401
        """slow_update。."""
        started.set()
        release.wait(20)
        return real_update(state, **kwargs)

    monkeypatch.setattr(geodata, "update", slow_update)

    first = client.post("/api/geodata/update").json()
    job_id = first["job"]["id"]
    assert started.wait(10), "后台任务没起来"  # noqa: S101
    second = client.post("/api/geodata/update").json()
    assert second["job"]["id"] == job_id, second  # noqa: S101
    assert "已有更新任务" in second["detail"]  # noqa: S101

    release.set()
    snap = _wait_job(client, job_id)
    assert snap["state"] == "done", snap  # noqa: S101


def test_geodata_update_starts_own_job_while_apply_runs(client: Any, configured: Any, home: Any, monkeypatch: Any, tmp_path: Any) -> Any:  # noqa: ANN401, ARG001
    """正在跑"改配置"任务时点 GeoIP 下载, 不能把那个任务当成下载任务还给前端 ——.
    否则界面显示"下载完成", 数据其实一个字节都没下。.
    """
    import threading  # noqa: PLC0415

    from zeroproxy import apply, geodata  # noqa: PLC0415

    monkeypatch.setenv("ZP_APPLY_ASYNC", "1")
    monkeypatch.setattr(geodata, "SOURCES", _geo_local_sources(tmp_path))

    started = threading.Event()
    release = threading.Event()
    real_reapply = apply.reapply

    def slow_reapply(state: Any, timeout: Any=0, progress: Any=None) -> Any:  # noqa: ANN401
        """slow_reapply。."""
        started.set()
        release.wait(20)          # 由定时器放开: 不能让"改配置"任务一直占着配置锁
        return real_reapply(state, timeout=timeout, progress=progress)

    monkeypatch.setattr(apply, "reapply", slow_reapply)

    apply_job = client.post("/api/chain/exit", json={"action": "generate", "port": 8666}).json()["job"]
    assert started.wait(10), "改配置任务没起来"  # noqa: S101
    threading.Timer(0.5, release.set).start()

    body = client.post("/api/geodata/update").json()
    assert body["job"]["kind"] == "geodata", body["job"]  # noqa: S101
    assert body["job"]["id"] != apply_job["id"], body["job"]  # noqa: S101

    snap = _wait_job(client, body["job"]["id"])
    assert snap["state"] == "done", snap  # noqa: S101
    assert geodata.present() is True  # noqa: S101
    _wait_job(client, apply_job["id"])          # 让改配置任务也跑完, 不留给下一个用例


def test_geodata_update_has_an_overall_deadline(configured: Any, home: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """整体超时: 三个源依次 120s 等下去, 最坏能挂 12 分钟 (面板只能干等)。."""
    import time  # noqa: PLC0415

    from zeroproxy import geodata  # noqa: PLC0415

    monkeypatch.setattr(
        geodata, "SOURCES", {name: ["http://127.0.0.1:9/x"] for name in geodata.MIN_BYTES},
    )
    state = config.load_state()
    ok, detail, _ = geodata.update(state, validate=False, deadline=time.time() - 1)
    assert not ok and "总时间超限" in detail  # noqa: PT018, S101
    assert "总时间超限" in state["geodata"]["last_error"]  # noqa: S101


def test_geodata_merge_result_keeps_user_toggles(configured: Any, home: Any) -> Any:  # noqa: ANN401, ARG001
    """下载在锁外跑, 期间用户改的开关不能被这份旧快照覆盖。."""
    from zeroproxy import geodata  # noqa: PLC0415

    stale = config.load_state()
    stale["geodata"]["enabled"] = True
    stale["geodata"]["files"] = {"geoip.dat": {"size": 1234, "sha256": "x"}}

    fresh = config.load_state()
    fresh["geodata"]["enabled"] = False        # 用户在下载期间关掉了分流
    fresh["geodata"]["block_ads"] = False
    fresh["geodata"]["user_set"] = True

    geodata.merge_result(fresh, stale, True)  # noqa: FBT003
    assert fresh["geodata"]["files"]["geoip.dat"]["size"] == 1234  # noqa: PLR2004, S101
    assert fresh["geodata"]["enabled"] is False  # noqa: S101
    assert fresh["geodata"]["block_ads"] is False  # noqa: S101


def test_geodata_update_conflicts_with_auto_update(client: Any, configured: Any, home: Any, monkeypatch: Any, tmp_path: Any) -> Any:  # noqa: ANN401, ARG001
    """后台自动更新正在下载时, 手动点按钮要明确拒绝, 不能两条路径同时写 geo 目录。."""
    from zeroproxy import geodata  # noqa: PLC0415

    monkeypatch.setattr(geodata, "SOURCES", _geo_local_sources(tmp_path))
    assert geodata.UPDATE_LOCK.acquire(blocking=False)  # noqa: S101
    try:
        response = client.post("/api/geodata/update")
        assert response.status_code == 409  # noqa: PLR2004, S101
        # 提示要写成"等一下", 而不是让用户以为按钮坏了 (v2.6.14 改过措辞)
        assert "正在更新中" in response.json()["error"]  # noqa: S101
        assert "稍等" in response.json()["error"]  # noqa: S101
    finally:
        geodata.UPDATE_LOCK.release()


def test_settings_reject_enabling_geodata_without_data(client: Any, configured: Any) -> Any:  # noqa: ANN401, ARG001
    """test_settings_reject_enabling_geodata_without_data。."""
    response = client.post("/api/settings", json={"geodata_enabled": True})
    assert response.status_code == 400  # noqa: PLR2004, S101
    assert "GeoIP" in response.json()["error"]  # noqa: S101


def test_geodata_staging_stays_on_the_target_filesystem(client: Any, configured: Any, home: Any, monkeypatch: Any, tmp_path: Any) -> Any:  # noqa: ANN401, ARG001
    """下载的临时文件必须建在 geo 目录里 (同一个文件系统)。.

    用户的 "更新失败: OSError: [Errno 18] Invalid cross-device link:
    '/tmp/zp-geo-dl-xxx/geoip.dat' -> '/opt/zeroproxy/geo/geoip.dat'" 就是它 ——
    那台机器的 /tmp 是单独挂载 (tmpfs / 容器 overlay), 从那里 os.replace 到 geo
    目录跨了文件系统, 于是下载成功也一步都落不了地。.
    .
    """
    from zeroproxy import config, geodata  # noqa: PLC0415

    monkeypatch.setattr(geodata, "SOURCES", _geo_local_sources(tmp_path))
    geo = os.path.realpath(str(config.paths()["geo_dir"]))
    staging_dirs: list[str] = []
    real_fetch = geodata._fetch  # noqa: SLF001

    def spy(name: Any, dst: Any, *args, **kwargs) -> Any:  # noqa: ANN002, ANN003, ANN401
        """spy。."""
        staging_dirs.append(os.path.dirname(dst))  # noqa: PTH120
        return real_fetch(name, dst, *args, **kwargs)

    monkeypatch.setattr(geodata, "_fetch", spy)
    body = client.post("/api/geodata/update").json()
    assert body["ok"] is True, body  # noqa: S101
    assert staging_dirs, "没抓到下载路径"  # noqa: S101
    assert all(os.path.dirname(os.path.realpath(d)) == geo for d in staging_dirs), staging_dirs  # noqa: PTH120, S101
    # 收工后不留临时目录 (中断过的下载由下一次 update 开头清掉)
    left = [n for n in os.listdir(geo) if n.startswith(".zp-geo-dl-")]  # noqa: PTH208
    assert left == [], left  # noqa: S101


def test_geodata_update_prunes_stale_staging(client: Any, configured: Any, home: Any, monkeypatch: Any, tmp_path: Any) -> Any:  # noqa: ANN401, ARG001
    """中断的下载 (面板被升级/杀掉) 会留下几十 MB 的临时目录, 下一次下载顺手收掉。."""
    import time as _time  # noqa: PLC0415

    from zeroproxy import config, geodata  # noqa: PLC0415

    monkeypatch.setattr(geodata, "SOURCES", _geo_local_sources(tmp_path))
    geo = config.paths()["geo_dir"]
    stale = os.path.join(geo, ".zp-geo-dl-stale")  # noqa: PTH118
    os.makedirs(os.path.join(stale, "part"), exist_ok=True)  # noqa: PTH103, PTH118
    old = _time.time() - 7200
    os.utime(stale, (old, old))

    body = client.post("/api/geodata/update").json()
    assert body["ok"] is True, body  # noqa: S101
    assert not os.path.exists(stale)  # noqa: PTH110, S101


def test_geodata_job_records_unexpected_exception_in_state(client: Any, configured: Any, home: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """update() 抛异常 (而不是 return False) 时, 失败原因也要落到 state 和诊断里。.

    用户的 Errno 18 就属于这一类: 面板当时只弹了一句 toast, 卡片和"一键诊断"
    里都查不到 —— 回头再看只剩"数据未下载"。.
    .
    """
    from zeroproxy import geodata  # noqa: PLC0415

    monkeypatch.setenv("ZP_APPLY_ASYNC", "1")

    def boom(*_args, **_kwargs) -> Any:  # noqa: ANN002, ANN003, ANN401
        """boom。."""
        raise OSError(errno.EXDEV, "Invalid cross-device link", "/tmp/x/geoip.dat", "/opt/zeroproxy/geo/geoip.dat")  # noqa: S108

    monkeypatch.setattr(geodata, "update", boom)
    body = client.post("/api/geodata/update").json()
    snap = _wait_job(client, body["job"]["id"])
    assert snap["state"] == "failed", snap  # noqa: S101
    assert "cross-device" in snap["error"], snap  # noqa: S101

    state = config.load_state()
    assert "cross-device" in state["geodata"]["last_error"], state["geodata"]  # noqa: S101
    actions = [e["action"] for e in state.get("audit", [])]
    assert "geodata_update_failed" in actions, actions  # noqa: S101
    checks = {c["name"]: c for c in client.get("/api/diagnose").json()["checks"]}
    assert "上次更新失败" in checks["GeoIP 数据"]["detail"], checks["GeoIP 数据"]  # noqa: S101


def test_atomic_install_falls_back_when_replace_cannot_cross_devices(tmp_path: Any, monkeypatch: Any) -> Any:  # noqa: ANN401
    """兜底路径: 万一 staging 还是在别的文件系统上, 也要落地成功而不是报 Errno 18。."""
    from zeroproxy import geodata  # noqa: PLC0415

    src = tmp_path / "other-fs" / "geoip.dat"
    src.parent.mkdir()
    src.write_bytes(b"NEW" * 10)
    dst = tmp_path / "geo" / "geoip.dat"
    dst.parent.mkdir()
    dst.write_bytes(b"OLD")

    real_replace = os.replace

    def fake_replace(old: Any, new: Any, *args, **kwargs) -> Any:  # noqa: ANN002, ANN003, ANN401
        """fake_replace。."""
        if str(old).startswith(str(src.parent)):
            raise OSError(errno.EXDEV, "Invalid cross-device link", str(old), str(new))
        return real_replace(old, new, *args, **kwargs)

    monkeypatch.setattr(geodata.os, "replace", fake_replace)
    geodata.atomic_install(str(src), str(dst))
    assert dst.read_bytes() == b"NEW" * 10  # noqa: S101
    assert [p.name for p in dst.parent.iterdir()] == ["geoip.dat"]      # 不留临时名  # noqa: S101


def test_nginx_conf_never_leaves_home_outside_prod(configured: Any, home: Any, monkeypatch: Any, tmp_path: Any) -> Any:  # noqa: ANN401, ARG001
    """非生产环境 (没有 systemd) 一律只写 $ZP_HOME/nginx/, 绝不碰 /etc/nginx/conf.d/。.

    这是 v2.6.13 真机排查踩到的坑: 面板在服务器上以 root 跑, "有没有权限" 永远是
    有 —— 于是一个换 ZP_HOME 起的临时实例也会把线上 nginx 配置覆盖掉 (指向临时
    目录的证书/端口), 下次 reload nginx 就起不来。.
    .
    """
    from zeroproxy import nginx_config, services  # noqa: PLC0415

    monkeypatch.setattr(services, "is_prod", lambda: False)
    # 把 /etc 那份换成一个临时路径: 万一防呆失效, 断言能直接抓到它被写了
    fake_etc = tmp_path / "etc-nginx" / "zeroproxy.conf"
    real_paths = nginx_config.paths
    monkeypatch.setattr(
        nginx_config, "paths",
        lambda: {**real_paths(), "nginx_etc": str(fake_etc)},
    )

    wrote_etc, where = nginx_config.write_nginx_conf(config.load_state())
    assert wrote_etc is False  # noqa: S101
    assert where == str(home / "nginx" / "zeroproxy.conf")  # noqa: S101
    assert (home / "nginx" / "zeroproxy.conf").exists()  # noqa: S101
    assert not fake_etc.exists()  # noqa: S101


def test_geodata_autoupdate_respects_explicit_opt_out(home: Any, monkeypatch: Any, tmp_path: Any) -> Any:  # noqa: ANN401, ARG001
    """用户显式关掉分流后, 后台任务不该再自动下载 28MB 数据。."""
    from zeroproxy import config, geodata  # noqa: PLC0415

    state = config.load_state()
    assert geodata.wants_update(state) is True          # 默认: 数据缺失 → 需要更新  # noqa: S101
    state["geodata"]["user_set"] = True
    assert geodata.wants_update(state) is False         # 显式关闭 → 不再更新  # noqa: S101
    state["geodata"]["enabled"] = True
    assert geodata.wants_update(state) is True          # 重新打开 → 恢复更新  # noqa: S101


needs_xray = pytest.mark.skipif(
    not os.environ.get("ZP_XRAY_BIN"), reason="需要真实 xray 二进制 (ZP_XRAY_BIN)",
)


def _seed_geo_data(monkeypatch: Any, tmp_path: Any) -> Any:  # noqa: ANN401
    """用 file:// 假数据源把 geo 数据备齐 (不依赖网络)。."""
    from zeroproxy import geodata  # noqa: PLC0415

    source = tmp_path / "geo-src"
    source.mkdir()
    for name in geodata.MIN_BYTES:
        (source / name).write_bytes(b"ZP" * 600_000)
    monkeypatch.setattr(
        geodata, "SOURCES", {name: [(source / name).as_uri()] for name in geodata.MIN_BYTES},
    )
    ok, detail, _ = geodata.update(config.load_state(), validate=False)
    assert ok, detail  # noqa: S101


def test_geodata_guard_repairs_config_when_data_vanishes(client: Any, configured: Any, home: Any, monkeypatch: Any, tmp_path: Any) -> Any:  # noqa: ANN401, ARG001
    """启动期漏洞: 配置已落盘、geo 数据随后丢失 → `systemctl restart xray` 会起不来。.

    面板路径本来安全 (每次生成都查 usable()), 但磁盘上的旧配置可能失去数据文件
    (磁盘清理 / 手动删 / 恢复到新机器)。guard() 是 systemd ExecStartPre 的兜底。.
    .
    """
    from zeroproxy import geodata, xray_config  # noqa: PLC0415

    _seed_geo_data(monkeypatch, tmp_path)
    state = config.load_state()
    state["geodata"]["enabled"] = True
    xray_config.write_xray_config(state)                 # 模拟"配置已落盘"
    cfg_path = home / "xray" / "config.json"
    assert "geoip:private" in cfg_path.read_text()  # noqa: S101

    for name in geodata.MIN_BYTES:                       # 数据文件消失
        (home / "geo" / name).unlink()
    assert geodata.present() is False  # noqa: S101

    fixed, detail = geodata.guard()
    assert fixed is True, detail  # noqa: S101
    assert "geo 数据文件缺失" in detail and "已移除 geo 规则" in detail  # noqa: PT018, S101
    text = cfg_path.read_text()
    assert "geoip:" not in text and "geosite:" not in text  # noqa: PT018, S101


def test_geodata_guard_is_noop_when_config_is_fine(client: Any, configured: Any, home: Any) -> Any:  # noqa: ANN401, ARG001
    """正常部署下 guard 不该改动任何文件 (每次启动都跑, 必须是幂等的)。."""
    from zeroproxy import geodata  # noqa: PLC0415

    cfg_path = home / "xray" / "config.json"
    before = cfg_path.read_text()
    fixed, detail = geodata.guard()
    assert fixed is False, detail  # noqa: S101
    assert cfg_path.read_text() == before  # noqa: S101


def test_geodata_guard_skips_before_setup(home: Any) -> Any:  # noqa: ANN401
    """还没初始化时磁盘上只是占位配置, guard 不该擅自生成半成品配置。."""
    from zeroproxy import geodata  # noqa: PLC0415

    cfg_path = home / "xray" / "config.json"
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    cfg_path.write_text('{"routing": {"rules": [{"domain": ["geoip:private"]}]}}')
    fixed, detail = geodata.guard()
    assert fixed is False and "尚未初始化" in detail  # noqa: PT018, S101


@needs_xray
def test_geodata_guard_self_heals_missing_cert(client: Any, configured: Any, home: Any) -> Any:  # noqa: ANN401, ARG001
    """同类漏洞: 证书文件"生成后消失"同样会让 Xray 拒绝启动 —— 自检兜底。."""
    from zeroproxy import geodata, services, xray_config  # noqa: PLC0415

    state = config.load_state()
    cfg_path = home / "xray" / "config.json"
    assert xray_config.cert_usable(state) is True  # noqa: S101
    assert "trojan" in cfg_path.read_text()  # noqa: S101

    os.unlink(state["cert"]["cert_file"])                # 证书丢了  # noqa: PTH108
    xray = services.bin_path("xray")
    assert services.run([xray, "-test", "-c", str(cfg_path)])[0] is False  # noqa: S101

    fixed, detail = geodata.guard()
    assert fixed is True and "自检未通过" in detail  # noqa: PT018, S101
    assert "trojan" not in cfg_path.read_text()          # 入站被摘掉, 核心先起来  # noqa: S101
    assert services.run([xray, "-test", "-c", str(cfg_path)])[0] is True  # noqa: S101


# ---------------------------------------------------------------- 一键更新

def test_update_endpoints_require_auth(client: Any, home: Any) -> Any:  # noqa: ANN401, ARG001
    """test_update_endpoints_require_auth。."""
    assert client.get("/api/update").status_code == 401  # noqa: PLR2004, S101
    assert client.post("/api/update").status_code == 401  # noqa: PLR2004, S101


def test_update_status_reports_version(client: Any, configured: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """test_update_status_reports_version。."""
    from zeroproxy import __version__, update  # noqa: PLC0415

    monkeypatch.setattr(update, "_CACHE", {"at": 0.0, "body": None})
    monkeypatch.setattr(update, "remote_version", lambda timeout=8: (True, "9.9.9", "test-mirror"))  # noqa: ARG005
    body = client.get("/api/update").json()
    assert body["current"] == __version__  # noqa: S101
    assert body["latest"] == "9.9.9"  # noqa: S101
    assert body["check_ok"] is True  # noqa: S101
    assert body["update_available"] is True  # noqa: S101
    assert body["prod"] is False and body["can_update"] is False  # noqa: PT018, S101
    assert body["running"] is False  # noqa: S101


def test_update_status_survives_unreachable_mirrors(client: Any, configured: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """test_update_status_survives_unreachable_mirrors。."""
    from zeroproxy import update  # noqa: PLC0415

    monkeypatch.setattr(update, "_CACHE", {"at": 0.0, "body": None})
    monkeypatch.setattr(update, "remote_version", lambda timeout=8: (False, "", "离线"))  # noqa: ARG005
    body = client.get("/api/update").json()
    assert body["check_ok"] is False and body["update_available"] is False  # noqa: PT018, S101
    assert "离线" in body["check_error"]  # noqa: S101


def test_update_start_refused_outside_production(client: Any, configured: Any) -> Any:  # noqa: ANN401, ARG001
    """本地开发环境没有 systemd / 面板目录布局, 不允许在面板里触发升级。."""
    resp = client.post("/api/update")
    assert resp.status_code == 409  # noqa: PLR2004, S101
    assert "本地开发环境" in resp.json()["error"]  # noqa: S101


def test_update_start_refused_without_script(client: Any, configured: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """生产环境但 upgrade.sh 还没装机 (老版本装的): 给出可执行的下一步, 而不是报 500。."""
    from zeroproxy import services  # noqa: PLC0415

    monkeypatch.setattr(services, "is_prod", lambda: True)
    resp = client.post("/api/update")
    assert resp.status_code == 409  # noqa: PLR2004, S101
    assert "未找到升级脚本" in resp.json()["error"]  # noqa: S101


def test_update_start_writes_queued_status(client: Any, configured: Any, home: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """触发升级会先把 queued 状态落盘, 面板重启后也能读到"升级在跑"。."""
    from zeroproxy import services, update  # noqa: PLC0415

    monkeypatch.setattr(services, "is_prod", lambda: True)
    script = home / "upgrade.sh"
    script.write_text("#!/usr/bin/env bash\nexit 0\n")
    monkeypatch.setattr(update.shutil, "which", lambda name: None)  # 走 start_new_session 兜底  # noqa: ARG005
    ok, detail = update.start(trigger="panel")
    assert ok is True, detail  # noqa: S101
    status = json.loads((home / "data" / "update.json").read_text())
    assert status["state"] in ("queued", "running")  # noqa: S101
    assert status["trigger"] == "panel"  # noqa: S101
    assert status["from"] == update.current_version()  # noqa: S101


def test_update_start_reply_is_local_only(client: Any, configured: Any, home: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """回归: 触发升级的回执不许出网查远端版本。.

    之前 `/api/update` 的 POST 回执里带了 `update.status()`, 于是点一下「一键更新」要等
    4 个镜像依次超时 (国内直连最坏 ~32s) 才拿到响应, 甚至被面板重启掐断 —— 界面上表现为
    "按钮卡住半分钟, 然后弹一句无法开始升级", 其实升级早在跑了 (v2.6.2 真机复现)。.
    .
    """
    from zeroproxy import services, update  # noqa: PLC0415

    monkeypatch.setattr(services, "is_prod", lambda: True)
    (home / "upgrade.sh").write_text("#!/usr/bin/env bash\nexit 0\n")
    monkeypatch.setattr(update, "_CACHE", {"at": 0.0, "body": None})   # 缓存故意是冷的

    class _Proc:
        returncode = 0
        stdout = ""
        stderr = ""

    monkeypatch.setattr(update.subprocess, "run", lambda cmd, **kw: _Proc())  # noqa: ARG005

    def boom(timeout: Any=8) -> Any:  # noqa: ANN401, ARG001
        """boom。."""
        msg = "触发升级不该出网查远端版本"
        raise AssertionError(msg)

    monkeypatch.setattr(update, "remote_version", boom)
    body = client.post("/api/update").json()
    assert body["ok"] is True  # noqa: S101


def test_update_launch_does_not_wait_for_the_unit(client: Any, configured: Any, home: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """回归: `systemd-run` 必须带 `--no-block`。.

    默认情况下 systemd-run 会把这个 oneshot 单元**跑完**才返回 —— 而升级要 30-40 秒,
    于是 `subprocess.run(timeout=30)` 先超时, 面板回执变成 409「无法启动升级任务」,
    界面上却能看到升级真的在进行 (v2.6.3 在真机上量到: 点按钮 63 秒后才弹这句错,
    同时 update.json 里是一条 8/8 步的成功记录)。.
    .
    """
    from zeroproxy import services, update  # noqa: PLC0415

    monkeypatch.setattr(services, "is_prod", lambda: True)
    (home / "upgrade.sh").write_text("#!/usr/bin/env bash\nexit 0\n")
    captured = {}

    class _Proc:
        returncode = 0
        stdout = ""
        stderr = ""

    def fake_run(cmd: Any, **kwargs) -> Any:  # noqa: ANN003, ANN401, ARG001
        """fake_run。."""
        captured["cmd"] = cmd
        return _Proc()

    monkeypatch.setattr(update.shutil, "which", lambda name: "/usr/bin/systemd-run")  # noqa: ARG005
    monkeypatch.setattr(update.subprocess, "run", fake_run)
    ok, detail = update.start(trigger="panel")
    assert ok is True, detail  # noqa: S101
    assert captured["cmd"][0] == "/usr/bin/systemd-run"  # noqa: S101
    assert "--no-block" in captured["cmd"]  # noqa: S101


def test_update_runs_a_staged_copy(client: Any, configured: Any, home: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """回归: 面板必须跑 upgrade.sh 的**临时副本**, 不能就地执行 ZP_HOME 里那一份。.

    bash 是按文件偏移增量读取脚本的, 而 upgrade.sh 会在「安装新代码」那步把自己就地
    覆盖成新版本 —— 就地执行时 bash 从"新文件"的同一偏移继续读, 直接
    `syntax error near unexpected token` (真机 v2.3.10 → v2.3.11 就是这么炸的)。.
    .
    """
    from zeroproxy import services, update  # noqa: PLC0415

    monkeypatch.setattr(services, "is_prod", lambda: True)
    script = home / "upgrade.sh"
    script.write_text("#!/usr/bin/env bash\nexit 0\n")
    monkeypatch.setattr(update.shutil, "which", lambda name: None)  # 走无 systemd-run 的兜底  # noqa: ARG005

    captured = {}

    def fake_popen(cmd: Any, **kwargs) -> Any:  # noqa: ANN003, ANN401
        """fake_popen。."""
        captured["cmd"] = cmd
        captured["env"] = kwargs.get("env") or {}
        return None

    # 兜底路径是 Popen: 不能同步等 upgrade.sh 跑完 (30 秒超时会杀掉跑到一半的升级)
    monkeypatch.setattr(update.subprocess, "Popen", fake_popen)
    ok, detail = update.start(trigger="panel")
    assert ok is True, detail  # noqa: S101

    staged = captured["cmd"][-1]
    assert captured["cmd"][0] == "/bin/bash"  # noqa: S101
    assert staged != str(script)                       # 不是就地执行  # noqa: S101
    assert os.path.basename(staged) == "upgrade.sh"  # noqa: PTH119, S101
    assert open(staged, encoding="utf-8").read() == script.read_text()   # 内容一致  # noqa: PTH123, S101
    assert os.stat(staged).st_mode & 0o777 == 0o755  # noqa: PLR2004, PTH116, S101
    assert captured["env"]["ZP_SELF_DIR"] == os.path.dirname(staged)     # 让脚本能自删副本  # noqa: PTH120, S101
    shutil.rmtree(os.path.dirname(staged), ignore_errors=True)  # noqa: PTH120


def test_version_compare_helpers() -> Any:  # noqa: ANN401
    """test_version_compare_helpers。."""
    from zeroproxy import update  # noqa: PLC0415

    assert update.parse_version("v2.3.10-beta") == (2, 3, 10)  # noqa: S101
    assert update.parse_version("2.3") == (2, 3)  # noqa: S101
    assert update.parse_version("") == (0,)  # noqa: S101
    assert update.is_newer("2.4.0", "2.3.0") is True  # noqa: S101
    assert update.is_newer("2.3.0", "2.3.0") is False  # noqa: S101
    assert update.is_newer("v2.2", "2.3.0") is False  # noqa: S101


def test_update_mirrors_put_authoritative_sources_first() -> Any:  # noqa: ANN401
    """JsDelivr 是 CDN, 缓存未过期时会返回旧版本号 (实测发布后仍报上一版) ——.
    权威源必须排在前面, 否则面板会一直说"已是最新"。.
    """
    from zeroproxy import update  # noqa: PLC0415

    hosts = [url.split("/")[2] for url in update._MIRRORS]  # noqa: SLF001
    # 自建反代排第一 (8.72): 它透传 raw, 拿到的同样是仓库当前内容, 属于权威源 ——
    # 而且更新是用户唯一的自救通道, 运营方自己的反代最稳。
    assert hosts[0] == "github.i3.pub"  # noqa: S101
    for authoritative in ("raw.githubusercontent.com", "gh-proxy.com"):
        assert authoritative in hosts  # noqa: S101
        assert hosts.index(authoritative) < hosts.index("cdn.jsdelivr.net")  # noqa: S101
        assert hosts.index(authoritative) < hosts.index("fastly.jsdelivr.net")  # noqa: S101


# ---------------------------------------------------------------- 配置落地闭环

def test_apply_verify_listeners_skips_in_dev(client: Any, configured: Any) -> Any:  # noqa: ANN401, ARG001
    """test_apply_verify_listeners_skips_in_dev。."""
    from zeroproxy import apply  # noqa: PLC0415

    ok, detail = apply.verify_listeners(config.load_state())
    assert ok is True and "跳过" in detail  # noqa: PT018, S101


def _fake_listener_probe(monkeypatch: Any, tcp_ports: Any, udp_ports: Any=()) -> Any:  # noqa: ANN401
    """把"端口是否在监听"换成固定答案, 好离线验证端口校验的两个方向。."""
    from zeroproxy import apply, services  # noqa: PLC0415

    monkeypatch.setattr(services, "is_prod", lambda: True)
    monkeypatch.setattr(apply, "_tcp_open", lambda port, timeout=0.6: int(port) in set(tcp_ports))  # noqa: ARG005
    monkeypatch.setattr(services, "udp_port_listening", lambda port: int(port) in set(udp_ports))


def test_restart_services_restarts_even_when_all_nodes_are_off(client: Any, configured: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """回归: 「关掉节点」曾经只改磁盘上的配置 —— 旧判据是"还有没有节点开着",.
    全部停用时直接跳过重启, 于是运行中的进程照旧在旧端口上服务 (面板显示已关闭,
    端口其实还开着)。装了服务, 运行态就必须跟着新配置收敛。.
    """
    from zeroproxy import apply, services  # noqa: PLC0415

    calls: list[list[str]] = []
    monkeypatch.setattr(services, "is_prod", lambda: True)
    monkeypatch.setattr(services, "bin_path", lambda name: f"/usr/local/bin/{name}")
    monkeypatch.setattr(
        services, "run", lambda cmd, timeout=120, env=None: (calls.append(list(cmd)), (True, "ok"))[1],  # noqa: ARG005
    )

    state = config.load_state()
    for node_id in state["nodes"]:
        state["nodes"][node_id] = False

    ok, detail = apply.restart_services(state, timeout=90)
    assert ok is True, detail  # noqa: S101
    assert ["systemctl", "restart", "xray"] in calls, detail  # noqa: S101
    assert ["systemctl", "restart", "hysteria2"] in calls, detail  # noqa: S101
    assert ["systemctl", "reload", "nginx"] in calls  # noqa: S101


def test_restart_services_skips_services_that_are_not_installed(client: Any, configured: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """没装的服务不要硬重启 —— 那只会多一条无意义的失败步骤。."""
    from zeroproxy import apply, services  # noqa: PLC0415

    calls: list[list[str]] = []
    monkeypatch.setattr(services, "is_prod", lambda: True)
    monkeypatch.setattr(services, "bin_path", lambda name: None)  # noqa: ARG005
    monkeypatch.setattr(services, "service_state", lambda name: "not-installed")  # noqa: ARG005
    monkeypatch.setattr(
        services, "run", lambda cmd, timeout=120, env=None: (calls.append(list(cmd)), (True, "ok"))[1],  # noqa: ARG005
    )

    state = config.load_state()
    for node_id in state["nodes"]:
        state["nodes"][node_id] = False

    ok, detail = apply.restart_services(state, timeout=90)
    assert ok is True, detail  # noqa: S101
    assert not any(cmd[:2] == ["systemctl", "restart"] for cmd in calls), calls  # noqa: S101
    assert ["systemctl", "reload", "nginx"] in calls  # noqa: S101


def test_verify_listeners_flags_a_disabled_node_that_still_listens(client: Any, configured: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """反向校验: 已停用的节点端口必须真的关掉 —— 只查"该开的开了"抓不到.
    「面板显示已关闭、端口其实还开着」。.
    """
    from zeroproxy import apply  # noqa: PLC0415

    state = config.load_state()
    state["nodes"]["vless-reality"] = False
    # 8443 (刚停用的 Reality) 还在监听 → 必须报失败
    _fake_listener_probe(monkeypatch, {8443, 8445, 8444, 6000, 443}, {30001, 31001, 32001})

    ok, detail = apply.verify_listeners(state, timeout=0.01)
    assert ok is False, detail  # noqa: S101
    assert "8443" in detail and "已停用却仍在监听" in detail, detail  # noqa: PT018, S101


def test_verify_listeners_accepts_a_converged_state(client: Any, configured: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """test_verify_listeners_accepts_a_converged_state。."""
    from zeroproxy import apply  # noqa: PLC0415

    state = config.load_state()
    state["nodes"]["vless-reality"] = False
    state["nodes"]["hysteria2"] = False
    _fake_listener_probe(monkeypatch, {8445, 8444, 6000, 443})

    ok, detail = apply.verify_listeners(state, timeout=0.01)
    assert ok is True, detail  # noqa: S101
    assert "已停用端口已关闭" in detail, detail  # noqa: S101
    assert "8443" in detail   # 明确列出被确认关闭的端口  # noqa: S101


def test_verify_listeners_does_not_require_sockets_for_hopping_ports(client: Any, configured: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """回归 (v2.6.5 真机事故): 端口跳跃的额外端口**没有自己的 socket**。.

    Linux 上 hysteria 是把它们的 UDP 包用 nftables / iptables REDIRECT 到主端口
    (上游 app/internal/firewall.SetupUDPPortRedirect), 所以按"端口在监听"去验跳跃
    端口, 会把完全正常的跳跃配置判成失败 —— 真机升级就是这么挂在第 6 步的。.
    .
    """
    from zeroproxy import apply  # noqa: PLC0415

    state = config.load_state()
    state["hysteria_hopping"] = True
    state["hysteria_ports"] = [40001, 41001, 42001]
    state["ports"]["hysteria"] = 40001
    # 只有主端口有 socket, 跳跃端口一个都没有 → 仍然必须算通过
    _fake_listener_probe(monkeypatch, {8443, 8445, 8444, 6000, 443}, {40001})

    ok, detail = apply.verify_listeners(state, timeout=0.01)
    assert ok is True, detail  # noqa: S101


def test_hop_redirect_note_reports_kernel_forwarding(configured: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """跳跃端口只能靠内核转发规则来确认: 读得到就说明, 读不到就说读不到。."""
    from zeroproxy import apply, services  # noqa: PLC0415

    state = config.load_state()
    state["hysteria_hopping"] = True
    state["hysteria_ports"] = [30001, 31001, 32001]
    state["ports"]["hysteria"] = 30001

    rules = "udp dport 31001 redirect to :30001\nudp dport 32001 redirect to :30001"
    monkeypatch.setattr(services, "run", lambda cmd, timeout=120, env=None: (True, rules))  # noqa: ARG005
    note = apply._hop_redirect_note(state)  # noqa: SLF001
    assert "已由内核转发" in note and "30001" in note, note  # noqa: PT018, S101

    # 规则里缺了 32001 → 如实说"未见转发规则", 但这不是一个失败
    partial = "udp dport 31001 redirect to :30001"
    monkeypatch.setattr(services, "run", lambda cmd, timeout=120, env=None: (True, partial))  # noqa: ARG005
    note = apply._hop_redirect_note(state)  # noqa: SLF001
    assert "32001" in note and "未见内核转发规则" in note, note  # noqa: PT018, S101

    # 本机问不到 (非 root / 没有 nft 和 iptables) → 返回空串, 不做任何判断
    monkeypatch.setattr(services, "run", lambda cmd, timeout=120, env=None: (False, "命令不存在"))  # noqa: ARG005
    assert apply._hop_redirect_note(state) == ""  # noqa: S101, SLF001

    # 跳跃关着 → 不插话
    state["hysteria_hopping"] = False
    monkeypatch.setattr(services, "run", lambda cmd, timeout=120, env=None: (True, rules))  # noqa: ARG005
    assert apply._hop_redirect_note(state) == ""  # noqa: S101, SLF001


def test_apply_gen_nginx_is_hard_failure_without_etc_write(client: Any, configured: Any, home: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """生产环境写不进 /etc/nginx 必须算失败 —— 否则「全绿但 443 不监听」。."""
    from zeroproxy import apply, nginx_config, services  # noqa: PLC0415

    monkeypatch.setattr(services, "is_prod", lambda: True)
    monkeypatch.setattr(nginx_config, "write_nginx_conf", lambda state: (False, str(home / "nginx")))  # noqa: ARG005
    ok, detail = apply.gen_nginx(config.load_state())
    assert ok is False and "无法写入" in detail  # noqa: PT018, S101


def test_nginx_restore_failure_is_included_in_the_step_detail(home: Any, monkeypatch: Any) -> Any:  # noqa: ANN401
    """Nginx -t 失败后如果旧配置也恢复不了, 步骤说明里要写出恢复失败。."""
    from zeroproxy import apply, nginx_config, services  # noqa: PLC0415

    target = home / "nginx" / "zeroproxy.conf"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("old-config\n", encoding="utf-8")
    monkeypatch.setattr(services, "is_prod", lambda: False)
    monkeypatch.setattr(nginx_config, "write_nginx_conf", lambda state: (True, str(target)))  # noqa: ARG005
    monkeypatch.setattr(services, "bin_path", lambda name: "/usr/sbin/nginx" if name == "nginx" else None)
    monkeypatch.setattr(services, "run", lambda cmd, timeout=30, env=None: (False, "nginx: configuration broken"))  # noqa: ARG005

    def restore_boom(snapshot: Any) -> Any:  # noqa: ANN401, ARG001
        """restore_boom。."""
        return "恢复旧 nginx 配置失败: disk full"

    real_restore = apply._restore_nginx_files  # noqa: SLF001
    monkeypatch.setattr(apply, "_restore_nginx_files", restore_boom)
    ok, detail = apply.gen_nginx({"configured": True})
    assert ok is False  # noqa: S101
    assert "nginx -t 未通过" in detail and "恢复旧 nginx 配置失败" in detail  # noqa: PT018, S101

    monkeypatch.setattr(apply, "_restore_nginx_files", real_restore)
    blocked = home / "blocked-nginx-path"
    blocked.mkdir()
    err = apply._restore_nginx_files({str(blocked): b"old"})  # noqa: SLF001
    assert "恢复旧 nginx 配置失败" in err and str(blocked) in err  # noqa: PT018, S101


def test_apply_reapply_persists_steps(client: Any, configured: Any, home: Any) -> Any:  # noqa: ANN401, ARG001
    """test_apply_reapply_persists_steps。."""
    from zeroproxy import apply  # noqa: PLC0415

    state = config.load_state()
    steps = apply.reapply(state)
    assert [s["name"] for s in steps] == [  # noqa: S101
        "校验 Reality 密钥与伪装目标",
        "重新生成 Xray 配置",
        "重新生成 Nginx 配置",
        "重新生成 Hysteria 2 配置",
        "重新生成 WireGuard 配置",
        "重载服务 (nginx/xray/hysteria2)",
        "验证端口监听",
    ]
    assert all(s["ok"] for s in steps), steps  # noqa: S101
    assert config.load_state()["steps"] == steps       # 落盘 → 仪表盘顶部告警  # noqa: S101
    assert (home / "xray" / "config.json").is_file()  # noqa: S101


def test_apply_skips_services_whose_config_did_not_change(client: Any, configured: Any, home: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """配置一个字节都没变的服务不该被重启 (v2.6.9)。.

    链式代理的操作只动 Xray 的入站, nginx / hysteria 的配置一个字符都没变, 却要
    陪着重载一次; 反过来, 服务真的挂了 (不在跑) 时又要照样自愈 —— 两条都要守住。.
    .
    """
    from zeroproxy import apply, nginx_config, services  # noqa: PLC0415

    calls: list[str] = []
    running = {"nginx": True}

    monkeypatch.setattr(services, "is_prod", lambda: True)
    monkeypatch.setattr(
        services, "service_state",
        lambda name: "active" if running.get(name, True) else "inactive",
    )
    monkeypatch.setattr(
        services, "restart_service",
        lambda name, timeout=90: (calls.append(name), (True, "已重启"))[1],  # noqa: ARG005
    )
    monkeypatch.setattr(
        services, "reload_service",
        lambda name, timeout=60: (calls.append(name), (True, "已重载"))[1],  # noqa: ARG005
    )
    monkeypatch.setattr(apply, "_tcp_open", lambda port, timeout=0.3: True)  # noqa: ARG005
    monkeypatch.setattr(services, "udp_port_listening", lambda port: True)  # noqa: ARG005
    monkeypatch.setattr(apply, "_hop_redirect_note", lambda state: "")  # noqa: ARG005
    # is_prod=True 时 gen_nginx 要写 /etc/nginx; 用 mock 避免权限问题
    monkeypatch.setattr(
        nginx_config, "write_nginx_conf",
        lambda state: (True, str(home / "nginx" / "zeroproxy.conf")),  # noqa: ARG005
    )
    # CI runner 镜像自带 nginx: mock 掉写入后 `nginx -t` 仍会真跑, 读系统配置、
    # 非 root 打不开系统 error log 必失败。本用例只关心"配置没变就跳过重启",
    # 把 nginx 二进制藏掉跳过那步校验 (与 macOS / 精简容器无 nginx 时对齐)。
    _real_bin_path = services.bin_path
    monkeypatch.setattr(
        services, "bin_path",
        lambda name: "" if name == "nginx" else _real_bin_path(name),
    )

    state = config.load_state()
    wanted = {int(port) for port, _, _ in apply._wanted_ports(state)}  # noqa: SLF001
    monkeypatch.setattr(apply, "_tcp_open", lambda port, timeout=0.3: int(port) in wanted)  # noqa: ARG005

    # 1) 三份配置都变了 → 三个服务都动 (并发执行, 所以只比集合)
    ok, detail = apply.restart_services(state, changed={"xray", "nginx", "hysteria"})
    assert ok is True, detail  # noqa: S101
    assert sorted(calls) == ["hysteria2", "nginx", "xray"], calls  # noqa: S101

    # 2) 只有 Xray 变 → 只重启 Xray (链式代理操作的典型场景)
    calls.clear()
    apply.restart_services(state, changed={"xray"})
    assert calls == ["xray"], calls  # noqa: S101

    # 3) 一份都没变 → 一个服务都不动
    calls.clear()
    ok, detail = apply.restart_services(state, changed=set())
    assert ok is True and "无需重启" in detail, detail  # noqa: PT018, S101
    assert calls == [], calls  # noqa: S101

    # 4) 配置没变但服务没在跑 → 照样重启 (自愈不能被"跳过"吃掉)
    calls.clear()
    running["nginx"] = False
    apply.restart_services(state, changed=set())
    assert calls == ["nginx"], calls  # noqa: S101
    running["nginx"] = True

    # 5) 端到端: 第一次配置确实变了才重启, 第二次一模一样 → 一个都不重启
    (home / "xray" / "config.json").write_text("{}\n", encoding="utf-8")
    calls.clear()
    steps = apply.reapply(config.load_state())
    assert len(steps) > 5, [  # noqa: S101, PLR2004
        (s.get("name"), s.get("ok"), s.get("detail")) for s in steps
    ]
    assert steps[5]["ok"] is True  # noqa: S101
    assert calls == ["xray"], calls  # noqa: S101
    calls.clear()
    again = apply.reapply(config.load_state())
    assert again[5]["ok"] is True and "无需重启" in again[5]["detail"], again  # noqa: PT018, S101


def test_nginx_config_is_deterministic_for_unchanged_state(home: Any) -> Any:  # noqa: ANN401, ARG001
    """Rendering the same state twice must not create a false config change."""
    import time  # noqa: PLC0415

    from zeroproxy import config, nginx_config  # noqa: PLC0415

    state = config.load_state()

    first = nginx_config.build_nginx_conf(state)
    time.sleep(1.05)
    second = nginx_config.build_nginx_conf(state)

    assert first == second  # noqa: S101


def test_xray_stats_are_fresh_on_the_next_dashboard_sample(home: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """Cumulative traffic must advance across the normal 20-second poll."""
    from zeroproxy import config, services  # noqa: PLC0415

    state = config.load_state()
    reads = iter(
        (
            '{"stat":[{"name":"inbound>>>vless-reality>>>traffic>>>uplink","value":100}]}',
            '{"stat":[{"name":"inbound>>>vless-reality>>>traffic>>>uplink","value":200}]}',
        ),
    )
    times = iter((100.0, 120.0))
    monkeypatch.setattr(services, "bin_path", lambda name: "/usr/bin/xray")  # noqa: ARG005
    monkeypatch.setattr(services, "_tcp_reachable", lambda *args, **kwargs: True)  # noqa: ARG005
    monkeypatch.setattr(services, "run", lambda *args, **kwargs: (True, next(reads)))  # noqa: ARG005
    monkeypatch.setattr(services.time, "time", lambda: next(times))

    first = services.xray_stats(state)
    second = services.xray_stats(state)

    assert first["uplink"] == 100  # noqa: PLR2004, S101
    assert second["uplink"] == 200  # noqa: PLR2004, S101


def test_subscription_returns_while_xray_stats_refresh(client: Any, configured: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """test_subscription_returns_while_xray_stats_refresh。."""
    from threading import Event  # noqa: PLC0415

    from zeroproxy import services  # noqa: PLC0415

    state = config.load_state()
    path = f"/sub/{state['subscription_token']}"
    entered, release = Event(), Event()
    probes = []

    def read(binary: Any, api_port: Any, tags: Any) -> Any:  # noqa: ANN401, ARG001
        """read。."""
        probes.append(api_port)
        entered.set()
        assert release.wait(3)  # noqa: S101
        return {"uplink": 1, "downlink": 2}

    monkeypatch.setattr(services, "bin_path", lambda name: "/isolated/xray")  # noqa: ARG005
    monkeypatch.setattr(services, "_read_xray_stats", read)
    try:
        response = client.get(path)
        assert entered.wait(1)  # noqa: S101
        assert response.status_code == 200  # noqa: PLR2004, S101
        assert "subscription-userinfo" not in response.headers  # noqa: S101
        assert client.get(path).status_code == 200  # noqa: PLR2004, S101
        assert len(probes) == 1  # noqa: S101
    finally:
        release.set()
        assert services._stats_read_lock.acquire(timeout=3)  # noqa: S101, SLF001
        services._stats_read_lock.release()  # noqa: SLF001

    response = client.get(path)
    assert "upload=1; download=2" in response.headers["subscription-userinfo"]  # noqa: S101
    assert len(probes) == 1  # noqa: S101


def test_apply_verify_listeners_polls_quickly_instead_of_waiting_a_full_round(
    client: Any, configured: Any, monkeypatch: Any,  # noqa: ANN401, ARG001
) -> Any:  # noqa: ANN401
    """重启 Xray 后端口要 ~0.7s 才起来, 校验必须快速轮询 (v2.6.9)。.

    旧实现固定 `sleep(0.6)`: 端口 0.3 秒后才通也要白等一整轮 —— 这是"关闭落地端"
    那 1 秒的来源之一。这里让端口第 2 轮才通, 断言总耗时 < 0.5s (旧实现 ~1.2s)。.
    .
    """
    import time  # noqa: PLC0415

    from zeroproxy import apply, services  # noqa: PLC0415

    monkeypatch.setattr(services, "is_prod", lambda: True)
    monkeypatch.setattr(services, "udp_port_listening", lambda port: True)  # noqa: ARG005
    monkeypatch.setattr(apply, "_hop_redirect_note", lambda state: "")  # noqa: ARG005
    state = config.load_state()
    ports = apply._wanted_ports(state)  # noqa: SLF001
    assert ports, "这个用例需要一个有端口的配置"  # noqa: S101
    first_port = int(ports[0][0])
    rounds = {"n": 0}

    def round_aware(port: Any, timeout: Any=0.3) -> Any:  # noqa: ANN401, ARG001
        """round_aware。."""
        if int(port) == first_port:
            rounds["n"] += 1
        return rounds["n"] >= 2  # noqa: PLR2004

    monkeypatch.setattr(apply, "_tcp_open", round_aware)

    started = time.perf_counter()
    ok, detail = apply.verify_listeners(state, timeout=8)
    elapsed = time.perf_counter() - started
    assert ok is True, detail  # noqa: S101
    assert elapsed < 0.5, f"端口校验白等了 {elapsed:.2f}s"  # noqa: PLR2004, S101


def test_apply_async_job_reports_progress_and_finishes(client: Any, configured: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """链式按钮不再让请求阻塞 4 秒: 立刻回执 + 后台任务 + 进度轮询 (v2.6.9)。."""
    import time  # noqa: PLC0415

    from zeroproxy import apply  # noqa: PLC0415

    monkeypatch.setenv("ZP_APPLY_ASYNC", "1")
    body = client.post("/api/chain/exit", json={"action": "generate", "port": 8666}).json()
    job = body.get("job") or {}
    assert job.get("total") == len(apply.STEP_NAMES), body  # noqa: S101
    assert body["steps"] == []                     # 立刻回执, 步骤稍后从任务里取  # noqa: S101
    assert body["chain"]["exit"]["enabled"] is True  # noqa: S101

    deadline = time.time() + 30
    snap: dict = {}
    while time.time() < deadline:
        snap = client.get(f"/api/apply/job?id={job['id']}").json()
        if snap.get("state") != "running":
            break
        time.sleep(0.05)
    assert snap.get("state") == "done", snap  # noqa: S101
    # 六步闭环 + 这次操作自己的收尾步 (放行落地端端口), 顺序与面板显示一致  # noqa: ERA001
    assert [s["name"] for s in snap["steps"]] == list(apply.STEP_NAMES) + ["放行落地端端口"], snap  # noqa: RUF005, S101
    assert all(s["ok"] for s in snap["steps"]), snap  # noqa: S101
    assert snap["elapsed_ms"] >= 0  # noqa: S101

    # 进度接口只认发起任务的那个会话 (换一个会话就看不到)  # noqa: ERA001
    client.cookies.clear()
    assert client.get(f"/api/apply/job?id={job['id']}").status_code == 401  # noqa: PLR2004, S101


def test_apply_restart_services_uses_correct_systemctl_args(client: Any, configured: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """回归: 曾经把 timeout 当服务名传下去 (fn(t) 而不是 fn(name, t)), 生产环境必炸 ——.
    本地 dry-run 看不到, 因为非生产环境直接"跳过"。.
    """
    from zeroproxy import apply, services  # noqa: PLC0415

    calls: list[list[str]] = []

    def fake_run(cmd: Any, timeout: Any=120, env: Any=None) -> Any:  # noqa: ANN401, ARG001
        """fake_run。."""
        calls.append(list(cmd))
        return True, "ok"

    monkeypatch.setattr(services, "is_prod", lambda: True)
    monkeypatch.setattr(services, "run", fake_run)
    ok, detail = apply.restart_services(config.load_state(), timeout=90)

    assert ok is True, detail  # noqa: S101
    assert ["systemctl", "restart", "xray"] in calls  # noqa: S101
    assert ["systemctl", "restart", "hysteria2"] in calls  # noqa: S101
    assert ["systemctl", "reload", "nginx"] in calls  # noqa: S101
    # 关键: 命令里不允许出现非字符串 (即被误当成服务名传下去的 timeout)
    assert all(isinstance(arg, str) for cmd in calls for arg in cmd), calls  # noqa: S101


def test_apply_cli_reports_failure_as_nonzero(configured: Any, home: Any, monkeypatch: Any, capsys: Any) -> Any:  # noqa: ANN401, ARG001
    """test_apply_cli_reports_failure_as_nonzero。."""
    from zeroproxy import apply, nginx_config, services  # noqa: PLC0415

    assert apply._main([]) == 0  # noqa: S101, SLF001
    payload = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert payload["ok"] is True  # noqa: S101

    monkeypatch.setattr(services, "is_prod", lambda: True)
    monkeypatch.setattr(apply, "_tcp_open", lambda port, timeout=0.6: True)      # 别真等 12s 轮询  # noqa: ARG005
    monkeypatch.setattr(services, "udp_port_listening", lambda port: True)  # noqa: ARG005
    monkeypatch.setattr(nginx_config, "write_nginx_conf", lambda state: (False, str(home / "nginx")))  # noqa: ARG005
    assert apply._main(["--quiet"]) == 1  # noqa: S101, SLF001
    payload = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert payload["ok"] is False  # noqa: S101
    assert any(not s["ok"] for s in payload["steps"])  # noqa: S101
    assert any(s["name"] == "重新生成 Nginx 配置" and not s["ok"] for s in payload["steps"])  # noqa: S101


def test_apply_cli_refuses_before_setup(home: Any) -> Any:  # noqa: ANN401, ARG001
    """test_apply_cli_refuses_before_setup。."""
    from zeroproxy import apply  # noqa: PLC0415

    assert apply._main([]) == 2  # noqa: PLR2004, S101, SLF001


# ---------------------------------------------------------------- 证书申请 / 续期

def test_renew_requires_auth(client: Any, home: Any) -> Any:  # noqa: ANN401, ARG001
    """test_renew_requires_auth。."""
    assert client.post("/api/renew").status_code == 401  # noqa: PLR2004, S101


def test_renew_reports_skip_in_dev(client: Any, configured: Any) -> Any:  # noqa: ANN401, ARG001
    """非生产环境没有 systemd / certbot, 明确说"跳过", 不假装成功。."""
    body = client.post("/api/renew").json()
    assert body["ok"] is False and "跳过" in body["detail"]  # noqa: PT018, S101
    assert body["steps"] == []  # noqa: S101


def test_renew_cert_issues_letsencrypt_when_selfsigned(configured: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """自签证书的部署再点一次「申请证书」要真的去申请 —— 过去这里只会回一句"无可续期"。."""
    import time  # noqa: PLC0415

    from zeroproxy import services  # noqa: PLC0415

    state = config.load_state()
    assert state["cert"]["type"] == "selfsigned"  # noqa: S101
    monkeypatch.setattr(services, "is_prod", lambda: True)
    monkeypatch.setattr(services.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(
        services,
        "install_cert",
        lambda host: (
            True,
            "Let's Encrypt 证书已签发 (90 天, 自动续期)",
            {
                "type": "letsencrypt",
                "issuer": "Let's Encrypt",
                "cert_file": f"/etc/letsencrypt/live/{host}/fullchain.pem",
                "key_file": f"/etc/letsencrypt/live/{host}/privkey.pem",
                "not_after": int(time.time()) + 90 * 86400,
            },
        ),
    )
    ok, detail = services.renew_cert(state)
    assert ok is True, detail  # noqa: S101
    assert state["cert"]["type"] == "letsencrypt"  # noqa: S101
    assert state["cert"]["cert_file"].startswith("/etc/letsencrypt/live/")  # noqa: S101


def test_renew_endpoint_reapplies_configs_when_cert_changes(client: Any, home: Any, configured: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """拿到正式证书后必须重新生成 nginx / xray 配置, 否则线上仍是自签证书。."""
    from zeroproxy import services  # noqa: PLC0415

    # 真的造两份证书文件: 换签后的 cert_file 指向一个不存在的路径在现实里不会发生
    # (certbot 会写盘), 而且那种状态会被"证书文件兜底"正确地判为不可用。
    cert_file = home / "letsencrypt" / "fullchain.pem"
    key_file = home / "letsencrypt" / "privkey.pem"
    cert_file.parent.mkdir(parents=True, exist_ok=True)
    assert services.generate_self_signed(DOMAIN, str(cert_file), str(key_file))[0]  # noqa: S101

    def fake_renew(state: Any) -> Any:  # noqa: ANN401
        """fake_renew。."""
        state["cert"] = {
            **state["cert"],
            "type": "letsencrypt",
            "issuer": "Let's Encrypt",
            "cert_file": str(cert_file),
            "key_file": str(key_file),
        }
        return True, "Let's Encrypt 证书已签发"

    monkeypatch.setattr(services, "renew_cert", fake_renew)
    body = client.post("/api/renew").json()
    assert body["ok"] is True, body  # noqa: S101
    assert body["steps"], body  # noqa: S101
    assert all(s["ok"] for s in body["steps"]), body["steps"]  # noqa: S101
    assert config.load_state()["cert"]["type"] == "letsencrypt"  # noqa: S101


def test_renew_runs_certbot_outside_the_config_lock(client: Any, configured: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """Certbot 最长 300s: 期间 locked() 必须已释放, 否则登录/心跳全堵住。."""
    from zeroproxy import config, services  # noqa: PLC0415

    held = []
    monkeypatch.setattr(services, "renew_cert", lambda st: held.append(config.lock_held_here()) or (True, "ok"))  # noqa: ARG005
    client.post("/api/login", json={"username": USERNAME, "password": PASSWORD})
    assert client.post("/api/renew").status_code == 200  # noqa: PLR2004, S101
    assert held == [False]  # noqa: S101


def test_renew_keeps_changes_made_while_certbot_runs(client: Any, monkeypatch: Any) -> Any:  # noqa: ANN401
    """续期在锁外执行期间改掉的节点开关，不能被续期前的旧状态盖回去。."""
    from zeroproxy import services  # noqa: PLC0415

    # CI has no root, so /api/setup cannot write nginx. Renew only needs a logged-in panel.
    state = config.load_state()
    state["configured"] = True
    state["domain"] = DOMAIN
    state["admin"] = {"username": USERNAME, "password_hash": crypto.hash_password(PASSWORD)}
    config.save_state(state)

    started = threading.Event()
    release = threading.Event()

    def slow_renew(state: Any) -> Any:  # noqa: ANN401, ARG001
        """slow_renew。."""
        started.set()
        release.wait(5)
        return True, "证书已续期"

    monkeypatch.setattr(services, "renew_cert", slow_renew)
    client.post("/api/login", json={"username": USERNAME, "password": PASSWORD})
    before = config.load_state()["nodes"].get("trojan")
    worker = threading.Thread(target=lambda: client.post("/api/renew"))
    worker.start()
    assert started.wait(3)  # noqa: S101
    toggled = client.post("/api/nodes/trojan/toggle")
    assert toggled.status_code == 200  # noqa: PLR2004, S101
    during = config.load_state()["nodes"].get("trojan")
    assert during != before  # noqa: S101
    release.set()
    worker.join(5)
    assert config.load_state()["nodes"].get("trojan") == during  # noqa: S101


def test_renew_letsencrypt_refreshes_not_after_and_forces_renewal(configured: Any, home: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """LE 续期后 state.not_after 必须回读磁盘, 且 certbot 必须 --force-renewal。."""
    import time  # noqa: PLC0415

    from zeroproxy import services  # noqa: PLC0415

    state = config.load_state()
    cert_file = home / "letsencrypt" / "fullchain.pem"
    key_file = home / "letsencrypt" / "privkey.pem"
    cert_file.parent.mkdir(parents=True, exist_ok=True)
    assert services.generate_self_signed(DOMAIN, str(cert_file), str(key_file))[0]  # noqa: S101
    state["cert"] = {
        "type": "letsencrypt", "issuer": "Let's Encrypt",
        "cert_file": str(cert_file), "key_file": str(key_file),
        "not_after": int(time.time()) + 5 * 86400,  # 旧值: 5 天
    }
    monkeypatch.setattr(services, "is_prod", lambda: True)
    monkeypatch.setattr(services, "renew_hook_dir", lambda: str(home / "renew-hooks"))
    monkeypatch.setattr(services.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(services, "reload_service", lambda name, timeout=60: (True, "已重载"))  # noqa: ARG005
    monkeypatch.setattr(services, "restart_service", lambda name, timeout=90: (True, "已重启"))  # noqa: ARG005
    calls = []

    def fake_run(cmd: Any, timeout: Any=120, env: Any=None) -> Any:  # noqa: ANN401, ARG001
        """fake_run。."""
        calls.append(list(cmd))
        return True, ""

    monkeypatch.setattr(services, "run", fake_run)
    ok, detail = services.renew_cert(state)
    assert ok, detail  # noqa: S101
    certbot = [c for c in calls if c and c[0] == "certbot"][0]  # noqa: RUF015
    assert "--force-renewal" in certbot and "--cert-name" in certbot  # noqa: PT018, S101
    # generate_self_signed 的 not_after 是 now+398 天, 必须已回读覆盖旧的 5 天
    assert state["cert"]["not_after"] > int(time.time()) + 300 * 86400  # noqa: S101


def test_cert_view_reads_disk_not_after_for_letsencrypt(configured: Any, home: Any) -> Any:  # noqa: ANN401, ARG001
    """certbot.timer 自动续期只写磁盘时, 仪表盘也不能显示 state 里的旧到期日。."""
    import time  # noqa: PLC0415

    from zeroproxy import routes, services  # noqa: PLC0415

    state = config.load_state()
    cert_file = home / "letsencrypt" / "fullchain.pem"
    key_file = home / "letsencrypt" / "privkey.pem"
    cert_file.parent.mkdir(parents=True, exist_ok=True)
    assert services.generate_self_signed(DOMAIN, str(cert_file), str(key_file))[0]  # noqa: S101
    state["cert"] = {
        "type": "letsencrypt", "issuer": "Let's Encrypt",
        "cert_file": str(cert_file), "key_file": str(key_file),
        "not_after": int(time.time()) + 2 * 86400,
    }
    view = routes._cert_view(state)  # noqa: SLF001
    assert view["days_left"] > 300  # noqa: PLR2004, S101


def test_cert_view_warns_within_seven_days(configured: Any) -> Any:  # noqa: ANN401, ARG001
    """≤7 天必须 warning=True, 前端才红条 + 提示立即续期。."""
    import time  # noqa: PLC0415

    from zeroproxy import routes  # noqa: PLC0415

    state = config.load_state()
    state["cert"] = {
        "type": "letsencrypt", "cert_file": "", "key_file": "",
        "not_after": int(time.time()) + 3 * 86400,
    }
    view = routes._cert_view(state)  # noqa: SLF001
    assert 2 <= view["days_left"] <= 3 and view["warning"] is True  # noqa: PLR2004, PT018, S101
    assert view["auto_renew_days"] == 14  # noqa: PLR2004, S101


def test_cert_auto_renew_triggers_within_fourteen_days(configured: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """main._cert_once: ≤14 天自动调 renew_cert, >14 天不动。."""
    import time  # noqa: PLC0415

    from zeroproxy import main, services  # noqa: PLC0415

    calls = []
    monkeypatch.setattr(services, "renew_cert", lambda st: calls.append(1) or (True, "ok"))  # noqa: ARG005
    state = config.load_state()
    state["cert"] = {
        "type": "letsencrypt", "cert_file": "", "key_file": "",
        "not_after": int(time.time()) + 10 * 86400,
    }
    with config.locked():
        config.save_state(state)
    main._cert_once()  # noqa: SLF001
    assert calls == [1]  # noqa: S101
    state["cert"]["not_after"] = int(time.time()) + 40 * 86400
    state["cert"]["auto_renewed_not_after"] = 0
    with config.locked():
        config.save_state(state)
    main._cert_once()  # noqa: SLF001
    assert calls == [1]  # 40 天: 不续  # noqa: S101


def test_cert_auto_renew_covers_selfsigned(configured: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """v5.4.0: selfsigned 也纳入自动轮换 —— 纯 IP 部署不再十年不换证书。."""
    import time  # noqa: PLC0415

    from zeroproxy import main, services  # noqa: PLC0415

    calls = []
    monkeypatch.setattr(services, "renew_cert", lambda st: calls.append(1) or (True, "ok"))  # noqa: ARG005
    state = config.load_state()
    state["cert"] = {
        "type": "selfsigned", "cert_file": "", "key_file": "",
        "not_after": int(time.time()) + 10 * 86400,
    }
    with config.locked():
        config.save_state(state)
    main._cert_once()  # noqa: SLF001
    assert calls == [1]  # noqa: S101


def test_diagnose_bundle_excludes_secrets(client: Any, configured: Any) -> Any:  # noqa: ANN401, ARG001
    """诊断包: 有 checks + cert + 版本, 但不含管理员口令哈希 / 订阅令牌。."""
    resp = client.get("/api/diagnose/bundle")
    assert resp.status_code == 200  # noqa: PLR2004, S101
    assert "zeroproxy-diagnose-" in resp.headers["content-disposition"]  # noqa: S101
    body = resp.json()
    assert body["checks"] and "cert" in body and body["version"]  # noqa: PT018, S101
    assert "password_hash" not in resp.text and "sub_token" not in resp.text  # noqa: PT018, S101


# ---------------------------------------------------------------- 操作记录 (审计日志)  # noqa: ERA001

def test_audit_ids_are_monotonic_and_repeats_coalesce(home: Any) -> Any:  # noqa: ANN401, ARG001
    """Id 单调递增 (面板按它游标分页); 同一件事在窗口内重复只合并计数。.

    合并计数是为被扫描时准备的: 几百条一模一样的 login_failed 会把 500 条的
    环形缓冲刷满, 把真正重要的操作挤出去。.
    .
    """
    state = config.load_state()
    config.audit(state, "login", "user=admin", actor="1.2.3.4")
    assert state["audit"][-1]["id"] == 1 and state["audit"][-1]["count"] == 1  # noqa: PT018, S101

    config.audit(state, "login", "user=admin", actor="1.2.3.4")   # 立刻重复 → 合并
    assert len(state["audit"]) == 1, "窗口内的重复不应该新增条目"  # noqa: S101
    assert state["audit"][-1]["count"] == 2  # noqa: PLR2004, S101

    # 出了 60 秒窗口 → 另起一条, id 继续递增而不是复用
    state["audit"][-1]["ts"] -= config.AUDIT_COALESCE_S + 5
    config.audit(state, "login", "user=admin", actor="1.2.3.4")
    assert [e["id"] for e in state["audit"]] == [1, 2]  # noqa: S101

    # 动作/来源不同就不会互相吞掉
    config.audit(state, "login", "user=root", actor="1.2.3.4")
    config.audit(state, "backup", "domain=a.example.com", actor="9.9.9.9")
    assert [e["id"] for e in state["audit"]] == [1, 2, 3, 4]  # noqa: S101
    assert [e["action"] for e in state["audit"]] == ["login", "login", "login", "backup"]  # noqa: S101


def test_audit_query_paginates_by_cursor_without_gaps(home: Any) -> Any:  # noqa: ANN401, ARG001
    """游标分页 (before=上一页最后一条 id) 要又不重又不漏。."""
    state = config.load_state()
    for i in range(7):
        config.audit(state, "login", f"user=u{i}", actor="1.2.3.4")

    page1 = config.audit_query(state, limit=3)
    assert [e["id"] for e in page1["entries"]] == [7, 6, 5]  # noqa: S101
    assert page1["total"] == 7 and page1["has_more"] is True  # noqa: PLR2004, PT018, S101
    assert page1["next_before"] == 5  # noqa: PLR2004, S101

    page2 = config.audit_query(state, limit=3, before=page1["next_before"])
    assert [e["id"] for e in page2["entries"]] == [4, 3, 2]  # noqa: S101

    page3 = config.audit_query(state, limit=3, before=page2["next_before"])
    assert [e["id"] for e in page3["entries"]] == [1]  # noqa: S101
    assert page3["has_more"] is False  # noqa: S101

    seen = [e["id"] for page in (page1, page2, page3) for e in page["entries"]]
    assert seen == [7, 6, 5, 4, 3, 2, 1]  # noqa: S101


def test_audit_query_filters_but_facets_stay_global(home: Any) -> Any:  # noqa: ANN401, ARG001
    """筛选只影响条目列表; 分类按钮上的数字是存量统计, 不随点击跳来跳去。."""
    state = config.load_state()
    config.audit(state, "login", "user=admin", actor="1.2.3.4")
    config.audit(state, "login_failed", "user=admin", actor="9.9.9.9")
    config.audit(state, "backup", "domain=a.example.com", actor="1.2.3.4")
    config.audit(state, "chain_add", "chain-x", actor="1.2.3.4")

    auth = config.audit_query(state, category="auth")
    assert {e["action"] for e in auth["entries"]} == {"login", "login_failed"}  # noqa: S101
    counts = {f["id"]: f["count"] for f in auth["facets"]}
    assert counts["auth"] == 2 and counts["data"] == 1 and counts["chain"] == 1  # noqa: PLR2004, PT018, S101

    failed = config.audit_query(state, only_failed=True)
    assert [e["action"] for e in failed["entries"]] == ["login_failed"]  # noqa: S101

    assert [e["action"] for e in config.audit_query(state, q="domain=")["entries"]] == ["backup"]  # noqa: S101

    both = config.audit_query(state, category="auth", q="domain=")
    assert both["entries"] == [] and both["total"] == 0, "分类与关键字是叠加的"  # noqa: PT018, S101


def test_audit_overflow_archives_to_log_file(home: Any) -> Any:  # noqa: ANN401, ARG001
    """超过 AUDIT_MAX 的老记录滚进 data/audit.log, 不再无声丢弃。."""
    state = config.load_state()
    for i in range(config.AUDIT_MAX + 5):
        config.audit(state, "login", f"user=u{i}", actor="1.2.3.4")

    assert len(state["audit"]) == config.AUDIT_MAX  # noqa: S101
    assert state["audit_dropped"] == 5  # noqa: PLR2004, S101

    log = config.audit_log_path()
    assert os.path.exists(log)  # noqa: PTH110, S101
    with open(log, encoding="utf-8") as fh:  # noqa: PTH123
        archived = [json.loads(line) for line in fh]
    assert [e["id"] for e in archived] == [1, 2, 3, 4, 5], "滚出去的按原顺序进归档"  # noqa: S101

    stats = config.audit_query(state)["stats"]
    assert stats["retained"] == config.AUDIT_MAX and stats["dropped"] == 5  # noqa: PLR2004, PT018, S101
    assert stats["log"] == log  # noqa: S101


def test_load_state_backfills_ids_for_legacy_audit(home: Any) -> Any:  # noqa: ANN401, ARG001
    """v2.6.15 之前的老 state 只有 ts/action/detail, 加载时要补 id 才能游标分页。."""
    state = config.load_state()
    state["audit"] = [
        {"ts": 100, "action": "login", "detail": "user=admin", "actor": "1.2.3.4", "count": 1},
        {"ts": 200, "action": "backup", "detail": "domain=a.example.com", "actor": "1.2.3.4", "count": 1},
    ]
    state["audit_seq"] = 0
    config.save_state(state)

    fresh = config.load_state()
    assert [e["id"] for e in fresh["audit"]] == [1, 2]  # noqa: S101
    assert fresh["audit_seq"] == 2  # noqa: PLR2004, S101

    config.audit(fresh, "login", "user=admin", actor="1.2.3.4")
    assert fresh["audit"][-1]["id"] == 3, "补号之后新记录要接着往下排"  # noqa: PLR2004, S101


def test_audit_view_flags_risk_and_failure(home: Any) -> Any:  # noqa: ANN401, ARG001
    """风险动作单独标一下; 失败判定要认 `_failed` 之外那几个写法不规则的。."""
    risky = config.audit_view({"id": 1, "ts": 0, "action": "restore", "count": 1})
    assert risky["risk"] is True and risky["ok"] is True  # noqa: PT018, S101
    assert risky["label"] == "从备份恢复" and risky["category"] == "data"  # noqa: PT018, S101

    assert config.audit_view({"action": "login_failed"})["ok"] is False  # noqa: S101
    assert config.audit_view({"action": "geodata_update_failed"})["ok"] is False  # noqa: S101

    unknown = config.audit_view({"action": "brand_new_thing"})
    assert unknown["category"] == "other" and unknown["label"] == "brand_new_thing"  # noqa: PT018, S101


def test_audit_structured_detail_contract(home: Any) -> Any:  # noqa: ANN401, ARG001
    """W4 结构化详情契约: code 非空才写 detail_code/detail_params;.

    历史记录没有这两个字段, 视图层按缺失回退 detail 原文 (前端再按
    DETAIL_TEMPLATES 渲染新条目); 合并判定必须把 code+params 算进去,
    否则「同一动作、不同结构化语义」的相邻事件会被错误吞并。
    .
    """
    state = config.load_state()
    config.audit(state, "device_toggle", "r1 → 开启", actor="1.2.3.4",
                 detail_code="device_toggle_on", detail_params={"name": "r1"})
    entry = state["audit"][-1]
    assert entry["detail_code"] == "device_toggle_on"  # noqa: S101
    assert entry["detail_params"] == {"name": "r1"}  # noqa: S101

    view = config.audit_view(entry)
    assert view["detail_code"] == "device_toggle_on"  # noqa: S101
    assert view["detail_params"] == {"name": "r1"}  # noqa: S101

    # 历史条目 (无 code): 视图不发明字段
    legacy = config.audit_view({"id": 2, "ts": 0, "action": "login", "detail": "user=admin", "count": 1})
    assert "detail_code" not in legacy  # noqa: S101
    assert "detail_params" not in legacy  # noqa: S101

    # 同动作同 detail 但 code 不同 → 不合并 (与最后一条比较)
    config.audit(state, "device_toggle", "r1 → 开启", actor="1.2.3.4",
                 detail_code="device_toggle_off", detail_params={"name": "r1"})
    assert len(state["audit"]) == 2  # noqa: PLR2004, S101

    # 同 code 同 params 且相邻 → 合并计数
    config.audit(state, "device_toggle", "r1 → 开启", actor="1.2.3.4",
                 detail_code="device_toggle_on", detail_params={"name": "r1"})
    config.audit(state, "device_toggle", "r1 → 开启", actor="1.2.3.4",
                 detail_code="device_toggle_on", detail_params={"name": "r1"})
    assert len(state["audit"]) == 3  # noqa: PLR2004, S101
    assert state["audit"][-1]["count"] == 2  # noqa: PLR2004, S101

    # 有 code 与无 code 也不互相吞并
    config.audit(state, "device_toggle", "r1 → 开启", actor="1.2.3.4")
    assert len(state["audit"]) == 4  # noqa: PLR2004, S101

    # detail 为空但 code 非空: q 搜索要能命中 code 与参数值
    config.audit(state, "login", "", actor="1.2.3.4",
                 detail_code="login_2fa_recovery", detail_params={"left": 3})
    by_code = config.audit_query(state, q="2fa_recovery")
    assert any(e["action"] == "login" for e in by_code["entries"])  # noqa: S101
    by_param = config.audit_query(state, q="3")
    assert any(e["action"] == "login" for e in by_param["entries"])  # noqa: S101
    login_view = next(e for e in by_code["entries"] if e["action"] == "login")
    assert login_view["detail_params"] == {"left": "3"}  # noqa: S101


def test_audit_api_requires_auth(client: Any, configured: Any) -> Any:  # noqa: ANN401, ARG001
    """test_audit_api_requires_auth。."""
    client.post("/api/logout")
    assert client.get("/api/audit").status_code == 401  # noqa: PLR2004, S101
    assert client.get("/api/audit?category=auth&q=x&failed=1").status_code == 401  # noqa: PLR2004, S101


def test_audit_api_and_dashboard_expose_view_shape(client: Any, configured: Any) -> Any:  # noqa: ANN401, ARG001
    """仪表盘顺带下发首屏的几条 + 分类数字; 更早的走独立接口。."""
    dash = client.get("/api/dashboard").json()
    assert dash["audit"], "初始化本身就该留下一条 setup 记录"  # noqa: S101
    assert {"retained", "failed", "dropped", "max"} <= set(dash["audit_stats"])  # noqa: S101
    fields = {"id", "ts", "action", "label", "category", "detail", "actor", "count", "ok", "risk"}
    assert all(set(e) == fields for e in dash["audit"])  # noqa: S101
    assert all(set(f) == {"id", "label", "count"} for f in dash["audit_facets"])  # noqa: S101

    page = client.get("/api/audit?limit=5").json()
    assert {"entries", "total", "has_more", "next_before", "facets", "stats"} <= set(page)  # noqa: S101
    assert page["stats"]["retained"] >= 1  # noqa: S101


def test_audit_clear_wipes_buffer_but_keeps_one_record(client: Any, configured: Any, home: Any) -> Any:  # noqa: ANN401, ARG001
    """清空只清面板保留的缓冲, 且必须留下"谁清的"这一条。.

    服务器上的归档文件 (data/audit.log) 是"更早的记录"的唯一副本 —— 清空不该
    顺手删掉它, 否则一次误点就永久丢历史。.
    .
    """
    from zeroproxy import config  # noqa: PLC0415

    # 先攒几条, 再手动往归档计数器上加一个数, 验证清空会把它归零
    client.post("/api/nodes/vless-reality/toggle")
    client.post("/api/nodes/vless-reality/toggle")
    # 造一份归档文件 (真实运行时由环形缓冲溢出产生), 清空后它必须原样还在  # noqa: ERA001
    archive = os.path.join(str(home), "data", "audit.log")  # noqa: PTH118
    with open(archive, "w", encoding="utf-8") as fh:  # noqa: PTH123
        fh.write('{"id":1,"ts":0,"action":"setup","detail":"更早的记录","actor":"admin","count":1}\n')
    with config.locked():
        state = config.load_state()
        assert len(state["audit"]) >= 3  # noqa: PLR2004, S101
        state["audit_dropped"] = 42
        config.save_state(state)

    body = client.post("/api/audit/clear").json()
    assert body["cleared"] >= 3  # noqa: PLR2004, S101
    # 清完只剩"清空操作记录"本身 —— 面板不会出现"空得看不出谁动过"
    assert [e["action"] for e in body["entries"]] == ["audit_clear"]  # noqa: S101
    assert body["entries"][0]["risk"] is True          # 影响面大的操作要标出来  # noqa: S101
    assert body["entries"][0]["actor"] == "testclient"  # TestClient 报的来源  # noqa: S101
    assert body["stats"]["retained"] == 1  # noqa: S101
    assert body["stats"]["dropped"] == 0               # 归档计数跟着归零  # noqa: S101

    # 再清一次: 只剩上一条 audit_clear, 数量如实减少, 不会报错
    again = client.post("/api/audit/clear").json()
    assert again["cleared"] == 1  # noqa: S101

    # 归档文件一字未动: 它是"更早的记录"的唯一副本, 不该被一个按钮顺手删掉
    with open(archive, encoding="utf-8") as fh:  # noqa: PTH123
        assert "更早的记录" in fh.read()  # noqa: S101


def test_audit_clear_requires_auth(client: Any, configured: Any) -> Any:  # noqa: ANN401, ARG001
    """test_audit_clear_requires_auth。."""
    client.post("/api/logout")
    assert client.post("/api/audit/clear").status_code == 401  # noqa: PLR2004, S101


# ---------------------------------------------------------------- 升级脚本 / 文档

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # noqa: PTH100, PTH120


def _bash_syntax_ok(path: str) -> bool:
    import shutil  # noqa: PLC0415
    import subprocess  # noqa: PLC0415

    if not shutil.which("bash"):
        return True
    return subprocess.run(["bash", "-n", path], capture_output=True, check=False).returncode == 0  # noqa: S603, S607


def test_upgrade_script_shipped_and_valid() -> Any:  # noqa: ANN401
    """一键升级脚本必须随仓库发布, 且升级后按 state.json 重新落地配置。."""
    path = os.path.join(REPO_ROOT, "upgrade.sh")  # noqa: PTH118
    assert os.path.isfile(path)  # noqa: PTH113, S101
    text = open(path, encoding="utf-8").read()  # noqa: PTH123
    assert "python\" -m zeroproxy.apply" in text or "-m zeroproxy.apply" in text  # noqa: Q003, S101
    assert "ZP_CHECK_ONLY" in text and "rollback" in text  # noqa: PT018, S101
    assert _bash_syntax_ok(path)  # noqa: S101


def test_hysteria_core_upgrade_and_install_asset_structure() -> Any:  # noqa: ANN401
    """Hysteria 2 二进制升级与安装: 必须是单可执行文件 (非 tar.gz) 且带官方 CDN 兜底。.

    起因: Hysteria 2 官方 release 资产是 hysteria-linux-amd64 单二进制,
    如果脚本错写为 .tar.gz 会下载 404, 解压也会因不是 tar 包报错失败。
    同时升级界面不得在代码未回滚时硬编码显示「代码已自动回滚」。.
    .
    """
    upg_path = os.path.join(REPO_ROOT, "upgrade.sh")  # noqa: PTH118
    inst_path = os.path.join(REPO_ROOT, "install.sh")  # noqa: PTH118
    view_path = os.path.join(REPO_ROOT, "backend", "static", "app", "views", "update.js")  # noqa: PTH118
    upg = open(upg_path, encoding="utf-8").read()  # noqa: PTH123
    inst = open(inst_path, encoding="utf-8").read()  # noqa: PTH123
    view = open(view_path, encoding="utf-8").read()  # noqa: PTH123

    # 1. upgrade.sh 中的 Hysteria 2 资产不能是 .tar.gz
    assert 'HY_ASSET="hysteria-linux-$HY_ARCH"' in upg or 'HY_ASSET="hysteria-linux-${HY_ARCH}"' in upg  # noqa: S101
    assert "download.hysteria.network" in upg, "upgrade.sh 必须带 Hysteria 官方 CDN 兜底"  # noqa: S101
    assert "rolled_back" in upg, "upgrade.sh 必须向 update.json 报告是否真正发生了回滚"  # noqa: S101

    # 2. install.sh 中 Hysteria 2 资产同样要有官方 CDN 兜底与单二进制支持
    assert "download.hysteria.network" in inst, "install.sh 必须带 Hysteria 官方 CDN 兜底"  # noqa: S101
    assert "version" in inst and "HYSTERIA_BIN" in inst  # noqa: PT018, S101

    # 3. 前端 update.js 必须由 rolled_back 决定是否显示「代码已自动回滚」
    assert "last.rolled_back" in view, "update.js 不能无条件提示代码已回滚"  # noqa: S101
    assert _bash_syntax_ok(upg_path)  # noqa: S101
    assert _bash_syntax_ok(inst_path)  # noqa: S101


def test_deployment_scripts_use_the_self_hosted_github_mirror() -> Any:  # noqa: ANN401
    """面板**部署**与**升级**这两条路必须走自建反代, 而且它排第一。.

    起因 (8.72): `github.i3.pub` 早就接进了面板分发的内核 / 分流数据两张表, 但部署那两条路
    **一次都没用上** —— install.sh 的 Xray / Hysteria / 自己的 tarball / GeoIP 全在直连
    GitHub, upgrade.sh 的镜像表里第一个也是直连。受限网络上面板就卡在这里, 而升级恰恰是
    用户唯一的自救通道 (面板停在旧版本时, 点更新是唯一的出路)。.
    .
    """
    inst = open(os.path.join(REPO_ROOT, "install.sh"), encoding="utf-8").read()  # noqa: PTH118, PTH123
    upg = open(os.path.join(REPO_ROOT, "upgrade.sh"), encoding="utf-8").read()  # noqa: PTH118, PTH123
    # 自建反代必须在, 而且**排在公共前缀前面** (与内核 / 分流数据两张表同一套策略)  # noqa: ERA001
    assert '"https://github.i3.pub"' in inst  # noqa: S101
    assert inst.index('"https://github.i3.pub"') < inst.index('"https://gh-proxy.com"')  # noqa: S101
    assert 'GH_MIRRORS=("https://github.i3.pub/$GH"' in upg, "升级那条路的镜像表也得先走自建反代"  # noqa: S101
    # 三条下载路径都得走那个助手, 不许再留"wget 直连 GitHub"的老写法
    assert 'fetch_github_file "$XRAY_URL"' in inst  # noqa: S101
    assert 'fetch_github_file "$HY_URL"' in inst  # noqa: S101
    assert 'zp_url "$p" "$GH/$ZP_REPO/archive' in inst, "自己的 tarball 也要走反代"  # noqa: S101
    # 分流数据那张表同样 (jsdelivr 在国内时快时慢, 直连 GitHub 基本不通)
    geo = inst.index("for GEO_MIRROR in")
    assert inst.index("github.i3.pub/https://github.com/Loyalsoldier", geo) \
        < inst.index("jsdelivr", geo), "分流数据也要把自建反代排第一"  # noqa: S101
    # 面板自己「检查更新」读版本号那张表也要带上它 —— 更新是唯一的自救通道
    from zeroproxy import update as _update  # noqa: PLC0415
    assert _update._MIRRORS[0].startswith("https://github.i3.pub/"), \
        "自建反代要排在版本号检查的第一位"  # noqa: S101, SLF001


def test_install_script_never_resets_configured_deployment() -> Any:  # noqa: ANN401
    """install.sh 重跑时不能把已初始化的部署打回占位配置 (否则 5 个节点全不通)。."""
    path = os.path.join(REPO_ROOT, "install.sh")  # noqa: PTH118
    text = open(path, encoding="utf-8").read()  # noqa: PTH123
    assert "PANEL_INITIALIZED" in text  # noqa: S101
    assert 'cp "$SRC_DIR/upgrade.sh" "$ZP_HOME/upgrade.sh"' in text  # noqa: S101
    assert "-m zeroproxy.apply" in text  # noqa: S101
    assert _bash_syntax_ok(path)  # noqa: S101


def test_install_script_says_it_is_not_for_routers() -> Any:  # noqa: ANN401
    """在路由器上跑 install.sh 要说人话, 而不是 `dpkg: command not found`。.

    真机截图里就是这个: 用户在 OpenWrt 25.12 的路由器上执行了**面板**的部署命令, 脚本在
    第 78 行撞上 dpkg 后死掉 (`curl: (23) Failure writing output to destination`),
    全程没有一句话告诉他"该装的是路由器端那一行命令"。这个脚本装的是面板 (nginx /
    systemd / certbot / venv), 路由器上装不了 —— 那就明说, 并给出正确的入口。.
    .
    """
    path = os.path.join(REPO_ROOT, "install.sh")  # noqa: PTH118
    text = open(path, encoding="utf-8").read()  # noqa: PTH123
    assert "openwrt" in text and "这台机器是 OpenWrt 路由器" in text, "识别到路由器要明说"  # noqa: PT018, S101
    # 路由器端真正该用的那条命令是**面板生成的** (带一次性配对码、自带重试与证书兜底) ——
    # 这里不再手写一份: 手写的那份在改了命令之后就成了错的指路牌 (2026-10 第一跳重写)。
    assert "路由器端" in text and "生成安装命令" in text, "要指出路由器端该用面板生成的那一行"  # noqa: PT018, S101
    # dpkg 只在 apt 系存在: 命令替换失败会把 set -e 的脚本直接干掉, 于是报错变成一行
    # `dpkg: command not found` (看不出哪一步、也不知道换什么)。
    assert "dpkg --print-architecture 2>/dev/null" in text, "dpkg 不在时不许把脚本直接带走"  # noqa: S101
    assert _bash_syntax_ok(path)  # noqa: S101


def test_install_puts_the_bootstrap_page_on_plain_http_port_80() -> Any:  # noqa: ANN401
    """第一跳要"打开就是初始化页", 而不是先跟证书警告页打交道。.

    真机反馈: 装完点开终端给的链接 `https://<IP>:8899/?token=…`, 浏览器先拦一页
    「您的连接不是私密连接」(引导阶段用的是自签证书) —— "根本无法丝滑流畅地跳转到
    程序的初始化页"; 而且 8899 还得用户自己去安全组放行, 80 却是 ACME 必须开着的。

    所以引导期把初始化页同时挂在 **80 端口的明文 HTTP** 上, 终端打印的主链接也换成它;
    `https://<IP>:8899` 仍然保留 (80 被占 / 被拦时的备用)。面板完成 setup 后这份引导
    配置会被 apply 生成的那份整体覆盖 —— 那时 80 只剩 ACME 与跳转, 明文只存在于
    "还没有管理员账号"的引导期。.
    .
    """
    import re  # noqa: PLC0415

    path = os.path.join(REPO_ROOT, "install.sh")  # noqa: PTH118
    text = open(path, encoding="utf-8").read()  # noqa: PTH123
    # 80 那份引导 server: 按 IP 匹配 (不去动发行版自带的 default 站点, 免得撞上
    # nginx 的 "duplicate default server"), 双栈监听, ACME 路径仍然在
    assert "server_name $SERVER_IP;" in text  # noqa: S101
    assert re.search(r"listen 80;\n\s*listen \[::\]:80;", text), "80 端口要双栈监听"  # noqa: S101
    assert "location ^~ /.well-known/acme-challenge/" in text, "80 上的 ACME 路径不能丢"  # noqa: S101
    # 主链接是 http://<IP>/ (没有证书警告), 备用才是 https://<IP>:8899
    assert 'PANEL_URL="http://${SERVER_IP}/?token=${ZP_TOKEN}"' in text  # noqa: S101
    assert 'PANEL_URL_TLS="https://${SERVER_IP}:$PANEL_PORT/?token=${ZP_TOKEN}"' in text  # noqa: S101
    assert 'ok "  初始化页:  $PANEL_URL"' in text  # noqa: S101
    assert _bash_syntax_ok(path)  # noqa: S101


def test_install_sh_waits_for_the_panel_and_self_checks_the_first_hop() -> Any:  # noqa: ANN401
    """引导期"面板还没起来"的那一小段: 不要甩 502, 也不要让用户以为要刷新很多次。.

    真机反馈: 点开带令牌的链接, 初始化页要刷新很多次才出来。install.sh 打印链接的那一刻,
    面板可能还在 import uvicorn / fastapi / cryptography (1 核小机上要几秒), 也可能刚崩过、
    正在被 systemd 拉起来 —— 那时 nginx 回的是它自己的 502 页, 用户只会一遍遍手动刷新。
    两处补上:
      ① 引导配置里 502/503/504 落到一页**自己会重试**的话上, 并把 `?token=` 原样带回去
         (不带回去的话, 重试之后初始化页会提示"请用带 ?token= 的链接打开本页");
      ② 打印链接之前先等面板真的回话, 再**按用户那一跳** (经 nginx) 自检一次, 把结论印在
         终端上 —— 而不是让用户对着 502 去猜。.
    .
    """
    import re  # noqa: PLC0415

    path = os.path.join(REPO_ROOT, "install.sh")  # noqa: PTH118
    text = open(path, encoding="utf-8").read()  # noqa: PTH123

    # ① 启动中的重试页: 一份定义 (ZP_BOOTING_BLOCK), 两个 server 块各挂一次
    assert "error_page 502 503 504 = @zp_booting;" in text, "面板没起来时要给重试页, 不是 502"  # noqa: S101
    assert re.search(r"location @zp_booting \{", text)  # noqa: S101
    assert "location.replace(location.pathname+location.search)" in text, "重试要把 ?token= 带回去"  # noqa: S101
    assert text.count("error_page 502 503 504 = @zp_booting;") == 1, "共用一份定义"  # noqa: S101
    assert text.count("${ZP_BOOTING_BLOCK}") == 2, "80 与面板端口两个 server 块都要挂"  # noqa: PLR2004, S101

    # ② 打印链接前: 等面板回话 + 自检那两条入口
    assert "for _try in $(seq 1 30); do" in text, "要先等面板进程就绪"  # noqa: S101
    assert "$BIND_PORT/api/info" in text  # noqa: S101
    assert '-H "Host: $SERVER_IP" "http://127.0.0.1/api/info"' in text, "要按用户那一跳自检"  # noqa: S101
    assert _bash_syntax_ok(path)  # noqa: S101


def test_install_sh_hands_a_dropping_ssh_session_off_to_a_detached_run(tmp_path: Any) -> Any:  # noqa: ANN401
    """SSH 断线不该把安装掐掉 —— 而且"为什么停了"要留得住证据。.

    真机反馈: 在 SSH 里 `curl … | bash`, 走到"创建 Python 虚拟环境并安装依赖"那一步会话断
    了 (`[session closed (code 0)]`), 安装停在那儿 —— **没有报错**, 用户也不知道为什么 (而那
    一步要下几十 MB 的 wheel, 是整条安装最慢的一段)。

    改法: 只要是在 SSH 会话里、从**远程脚本**跑的, install.sh 先取一份自己的副本, 放进
    **独立会话** (setsid) 重跑, 前台只 tail 日志 —— 断线不再影响安装, 证据留在
    `$ZP_HOME/data/install.log`。

    这里把那一整段真跑一遍 (setsid 与取副本都用桩): 断言子进程真的跑了、输出真的落在日志里、
    本进程交出去之后就不再往下走; 再断言几条"不该动"的路照旧原地跑 —— tmux 里 (本来就不怕
    断线)、`ZP_DETACHED=1` (子进程自己)、**本地代码目录**里跑 (开发 / 复现, 免得把本地改动
    换成了远端那份)、以及明确要求留在前台的 `ZP_NO_DETACH=1`。.
    .
    """
    import subprocess  # noqa: PLC0415

    path = os.path.join(REPO_ROOT, "install.sh")  # noqa: PTH118
    text = open(path, encoding="utf-8").read()  # noqa: PTH123
    block = text[text.index("# --- ZP_SESSION_GUARD") : text.index("# --- /ZP_SESSION_GUARD ---")]

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    # macOS 上没有 setsid (util-linux 的); Linux 上直接用真的。这一步只验"活交给了子进程"
    stub_setsid = bin_dir / "setsid"
    stub_setsid.write_text('#!/bin/sh\nexec "$@"\n', encoding="utf-8")
    stub_setsid.chmod(0o755)

    harness = tmp_path / "guard.sh"
    harness.write_text(
        "set -Eeuo pipefail\n"
        'ZP_HOME="${H_HOME}"\n'
        'SCRIPT_DIR="${H_SRC_DIR}"\n'
        # 镜像表非空: 真实的 install.sh 里它至少有自建反代一条 (bash 3.2 下空数组 + set -u
        # 会报 unbound, 而 macOS 自带的就是 3.2)
        'GH="https://github.com"\nGH_API="http://127.0.0.1:1"\nGH_PROXIES=("https://mirror.example")\n'
        'ZP_REPO="owner/repo"\nZP_DEFAULT_REF="main"\n'
        'ZP_REF="main"\n'
        "info() { printf '[info] %s\\n' \"$*\"; }\n"
        "ok() { printf '[ok] %s\\n' \"$*\"; }\n"
        "warn() { printf '[warn] %s\\n' \"$*\"; }\n"
        "fail() { printf '[fail] %s\\n' \"$*\"; exit 1; }\n"
        'zp_url() { if [ -z "$1" ]; then printf %s "$2"; else printf %s/%s "$1" "$2"; fi; }\n'
        'sha256_file() { printf "deadbeef1234567890"; }\n'
        'fetch_zp_sums() { [ "${H_FAIL_SUMS:-0}" = "1" ] && return 1; printf "deadbeef1234567890  install.sh\\n" > "$1"; }\n'
        'manifest_hash_of() { awk \'$2=="install.sh"{print $1}\' "$1"; }\n'
        # 桩: "取回来的那份脚本" = 一个只往标准输出写一行的真脚本 (那一行注释是为了过
        # install.sh 的"内容得像一份 install.sh"这道 sanity check)
        'fetch_github_file() { printf \'#!/usr/bin/env bash\\n# ZP_DETACHED\\necho CHILD-RAN\\n\' > "$2"; }\n'
        + block
        + "echo IN-PLACE-RAN\n",
        encoding="utf-8",
    )

    def run(**extra) -> Any:  # noqa: ANN003, ANN401
        """run。."""
        env = {
            **os.environ,
            "PATH": f"{bin_dir}:{os.environ['PATH']}",
            "H_HOME": str(tmp_path / "home"),
            "H_SRC_DIR": str(tmp_path / "no-src"),
            **extra,
        }
        return subprocess.run(  # noqa: S603
            ["bash", str(harness)], env=env, capture_output=True, text=True, timeout=60,  # noqa: S607
        check=False)

    # (a) SSH 会话里 + 清单校验通过: 交给独立会话, 子进程的输出落在日志里, 本进程到此为止
    done = run(SSH_CONNECTION="1.2.3.4 5000 5.6.7.8 22")
    assert done.returncode == 0, done.stdout + done.stderr  # noqa: S101
    log = (tmp_path / "home" / "data" / "install.log").read_text(encoding="utf-8")
    assert "CHILD-RAN" in log, log  # noqa: S101
    assert "独立会话" in done.stdout, done.stdout  # noqa: S101
    assert "IN-PLACE-RAN" not in done.stdout, "已经交出去了, 不该再往下跑"  # noqa: S101

    # (a2) P1-14 fail-closed: 取不到 SHA256SUMS 时拒绝在独立会话执行未校验副本, 退回当前会话
    unverified = run(SSH_CONNECTION="1.2.3.4 5000 5.6.7.8 22", H_FAIL_SUMS="1")
    assert unverified.returncode == 0, unverified.stdout + unverified.stderr  # noqa: S101
    assert "IN-PLACE-RAN" in unverified.stdout, unverified.stdout  # noqa: S101

    # (b) tmux / screen 里 (本来就不怕断线)、(c) 子进程自己、(d) 本地代码目录、(e) 明确要求前台
    ssh = {"SSH_CONNECTION": "1.2.3.4 5000 5.6.7.8 22"}
    assert "IN-PLACE-RAN" in run(**ssh, TMUX="/tmp/tmux-0").stdout  # noqa: S101, S108
    assert "IN-PLACE-RAN" in run(**ssh, ZP_DETACHED="1").stdout  # noqa: S101
    assert "IN-PLACE-RAN" in run(**ssh, H_SRC_DIR=REPO_ROOT).stdout  # noqa: S101
    assert "IN-PLACE-RAN" in run(**ssh, ZP_NO_DETACH="1").stdout  # noqa: S101


def test_install_sh_adds_swap_on_a_tiny_box_and_never_fails_the_install() -> Any:  # noqa: ANN401
    """小内存机器上补一块 swap —— 而这一步**不许**把安装搞挂。.

    为什么要有它: OOM killer 挑进程时常常挑到 sshd (小机上它是大内存进程), 用户看到的现象
    与"断线"一模一样: 会话突然断了、安装停在装依赖那一步、一点报错都没有。so 两条路都要堵:
    一条是上一节那个"独立会话", 一条是这块 swap。

    规矩 (静态钉住): 只在"内存 < 1 GB + 本来没有 swap + 磁盘放得下"时动手; 每一步失败只 warn,
    **绝不 fail** —— 装不上 swap 是小事, 装不上面板是大事; 想不动它: `ZP_NO_SWAP=1`。.
    .
    """
    import re  # noqa: PLC0415

    text = open(os.path.join(REPO_ROOT, "install.sh"), encoding="utf-8").read()  # noqa: PTH118, PTH123
    block = text[
        text.index("# ---------------- 2a. 小内存机器补一块 swap ----------------") :
        text.index("# ---------------- 3. 依赖 ----------------")
    ]
    assert "ZP_NO_SWAP" in block, "要留一个「别动我的机器」的开关"  # noqa: S101
    assert "MemTotal" in block and "SwapTotal" in block, "判据要真读现场 (内存 / 已有的 swap)"  # noqa: PT018, S101
    assert "df -Pm /" in block, "磁盘放不下就别建"  # noqa: S101
    assert "mkswap" in block and "swapon" in block and "/etc/fstab" in block  # noqa: PT018, S101
    assert not re.search(r"\bfail\b", block), "补 swap 失败绝不能让安装停下来"  # noqa: S101
    uninstall = open(os.path.join(REPO_ROOT, "uninstall.sh"), encoding="utf-8").read()  # noqa: PTH118, PTH123
    assert "/swapfile" in uninstall, "卸载脚本要说清这块 swap 不会被它动"  # noqa: S101
    assert "vm.swappiness" in text, "有 swap 也别让内核平时就往盘上倒"  # noqa: S101


def test_first_paint_says_what_it_is_waiting_for() -> Any:  # noqa: ANN401
    """首屏到"选好视图"之间的空档要有话说。.

    面板刚重启 / 正在升级时, 页面已经到手, 但 boot() 还在等 `/api/status` —— 三个视图都带
    `.hidden`, 那一屏只剩一个 logo, 看着就像没打开 (真机反馈里的"要刷新很多次")。.
    .
    """
    import re  # noqa: PLC0415

    html = open(os.path.join(REPO_ROOT, "backend", "static", "index.html"), encoding="utf-8").read()  # noqa: PTH118, PTH123
    assert 'id="bootNote"' in html and "正在连接面板" in html  # noqa: PT018, S101
    dom = open(  # noqa: PTH123
        os.path.join(REPO_ROOT, "backend", "static", "app", "lib", "dom.js"), encoding="utf-8",  # noqa: PTH118
    ).read()
    assert re.search(r'const boot = \$\("#bootNote"\)', dom), "show() 要把它收掉"  # noqa: S101
    css = open(  # noqa: PTH123
        os.path.join(REPO_ROOT, "backend", "static", "app", "style", "base.css"), encoding="utf-8",  # noqa: PTH118
    ).read()
    assert ".boot-note" in css  # noqa: S101


def test_boot_never_routes_an_unconfigured_panel_to_the_login_page() -> Any:  # noqa: ANN401
    """第一次 /api/status 抖一下, 不能把还没初始化的用户送进登录页。.

    真机形态: 面板刚装好 (或刚重启), 用户点开链接 —— 第一个 /api/status 失败一次。
    老代码只分"已登录 / 未登录", 于是把它当成掉登录而 `show("view-login")`; 而登录页
    对一个还没初始化的面板只会回 409「系统尚未初始化」: 用户既登不进去、也回不到
    初始化页, 只能去终端重新找那条带令牌的链接 —— "点开链接进不了初始化页"。.
    .
    """
    import re  # noqa: PLC0415

    path = os.path.join(REPO_ROOT, "backend", "static", "app", "views", "dashboard.js")  # noqa: PTH118
    text = open(path, encoding="utf-8").read()  # noqa: PTH123
    assert "function routeByStatus" in text  # noqa: S101
    assert re.search(r"if \(!st\.configured\)", text), "分流要看 configured, 不能只看 authenticated"  # noqa: S101
    assert re.search(r"const st = await waitForStatus", text), "连不上时要重试并拿回 status"  # noqa: S101
    assert re.search(r"if \(st\) return routeByStatus\(st, presetUser\)", text)  # noqa: S101
    # 老写法 (只认 alive 布尔值 → 未初始化的面板也会落到登录页) 不许回来
    assert "const alive = await sessionState(8, 1500)" not in text  # noqa: S101


def test_bootstrap_token_survives_a_page_reload() -> Any:  # noqa: ANN401
    """引导页刷新一次, 令牌不能丢。.

    证书警告之后浏览器重载、用户自己按 F5, 都是这一步的常态; 而地址栏里的令牌一进
    页面就被抹掉了 (那是对的: 一次性凭据不该长期留在历史 / 截图里)。老代码于是只剩
    一句「请用带 ?token= 的链接打开本页」, 而那条链接在终端里, 多半已经滚没了 ——
    用户只能重新跑一遍安装命令才知道自己该打开哪里。.
    .
    """
    lib = os.path.join(REPO_ROOT, "backend", "static", "app", "lib", "bootstrap.js")  # noqa: PTH118
    assert os.path.isfile(lib), "令牌在本标签页的驻留要单独一层 (lib/bootstrap.js)"  # noqa: PTH113, S101
    text = open(lib, encoding="utf-8").read()  # noqa: PTH123
    assert "sessionStorage" in text and "zp-bootstrap" in text  # noqa: PT018, S101
    dash = open(  # noqa: PTH123
        os.path.join(REPO_ROOT, "backend", "static", "app", "views", "dashboard.js"),  # noqa: PTH118
        encoding="utf-8",
    ).read()
    assert "rememberToken(urlToken)" in dash, "带令牌打开时要记住它"  # noqa: S101
    assert "S.bootstrapToken = urlToken || readToken();" in dash  # noqa: S101
    setup = open(  # noqa: PTH123
        os.path.join(REPO_ROOT, "backend", "static", "app", "views", "setup.js"),  # noqa: PTH118
        encoding="utf-8",
    ).read()
    # 初始化成功 (服务端此刻已作废令牌) 之后才清 —— 403 那次走的是 catch, 不能清
    assert "forgetToken()" in setup[setup.index('await api("/api/setup"'):]  # noqa: S101


def test_upgrade_sim_harness_is_valid() -> Any:  # noqa: ANN401
    """一键升级的回归演练脚本 (macOS/Linux 都能跑, 不需要 root/systemd)。."""
    path = os.path.join(REPO_ROOT, "scripts", "upgrade_sim.sh")  # noqa: PTH118
    assert os.path.isfile(path)  # noqa: PTH113, S101
    assert _bash_syntax_ok(path)  # noqa: S101


def test_readme_documents_one_line_upgrade() -> Any:  # noqa: ANN401
    """test_readme_documents_one_line_upgrade。."""
    text = open(os.path.join(REPO_ROOT, "README.md"), encoding="utf-8").read()  # noqa: PTH118, PTH123
    assert "upgrade.sh | bash" in text  # noqa: S101
    assert "一键更新" in text  # noqa: S101
    assert "/api/update" in text  # noqa: S101


def test_xray_config_dns_and_freedom_use_ipv4(configured: Any) -> Any:  # noqa: ANN401, ARG001
    """Xray 配置验证: 顶层 DNS 与 freedom 出站 UseIPv4 联动。.

    当 freedom 出站配置 domainStrategy: UseIPv4 时, Xray 切换至内置 DNS 模块解析。
    顶层必须具备完整的 dns 配置 (servers + queryStrategy: UseIPv4),
    否则在 systemd-resolved 或受限 DNS 环境下会导致目标域名 (如 generate_204) 解析超时。.
    .
    """
    state = config.load_state()
    cfg = xray_config.build_xray_config(state)
    assert "dns" in cfg, "Xray 配置必须包含顶层 dns 段"  # noqa: S101
    assert "1.1.1.1" in cfg["dns"]["servers"]  # noqa: S101
    assert cfg["dns"]["queryStrategy"] == "UseIPv4"  # noqa: S101

    direct_out = next(o for o in cfg["outbounds"] if o["tag"] == "direct")
    assert direct_out["settings"]["domainStrategy"] == "UseIPv4"  # noqa: S101


def test_clash_reality_and_chain_flow_and_opts(configured: Any) -> Any:  # noqa: ANN401, ARG001
    """Clash / Mihomo 客户端订阅字段全面审计:.

    1. VLESS Reality: 包含 xtls-rprx-vision, packet-encoding: xudp, fingerprint
    2. 链式中转节点: 入站与客户端必须使用 flow: "" (无 Vision), 避免向二级代理出站二次 splice 导致握手冲突超时
    3. 全协议指纹与编码对齐: vless-xhttp, vless-ws, trojan, hysteria2.
    .
    """
    state = config.load_state()
    vr = share_links._clash_proxy(state, "vless-reality")  # noqa: SLF001
    assert vr["flow"] == "xtls-rprx-vision"  # noqa: S101
    assert vr["packet-encoding"] == "xudp"  # noqa: S101
    assert vr["client-fingerprint"] == "chrome"  # noqa: S101
    assert "fingerprint" not in vr, "Mihomo 中 fingerprint 是证书 Pinning 散列，浏览器指纹必须用 client-fingerprint"  # noqa: RUF001, S101
    assert "public-key" in vr["reality-opts"]  # noqa: S101
    assert "short-id" in vr["reality-opts"]  # noqa: S101

    # 链式条目测试
    entry = {
        "id": "tst1",
        "host": "198.51.100.1",
        "port": 8447,
        "uuid": state["uuid"],
        "local_port": 8446,
        "sni": "us.example.com",
        "pbk": state["reality"]["public_key"],
        "sid": state["reality"]["short_id"],
        "enabled": True,
        "label": "测试落地",
    }
    state.setdefault("chain", {}).setdefault("entries", []).append(entry)
    config.save_state(state)
    cp = share_links._clash_proxy(state, f"chain-{entry['id']}")  # noqa: SLF001
    assert cp["flow"] == "", "链式中转入站必须使用 flow: '' (无 Vision)"  # noqa: S101
    assert cp["packet-encoding"] == "xudp"  # noqa: S101
    assert cp["client-fingerprint"] == "chrome"  # noqa: S101
    assert "fingerprint" not in cp  # noqa: S101
    assert "public-key" in cp["reality-opts"]  # noqa: S101

    # 服务端链式中转入站流控必须为空, 且必须配置 sniffing
    cfg = xray_config.build_xray_config(state)
    chain_in = next(i for i in cfg["inbounds"] if i["tag"] == f"chain-{entry['id']}")
    assert chain_in["settings"]["clients"][0]["flow"] == ""  # noqa: S101
    assert chain_in["sniffing"]["enabled"] is True  # noqa: S101

    # 入站 sockopt 绝不能带 tcpFastOpen
    assert "tcpFastOpen" not in chain_in["streamSettings"]["sockopt"]  # noqa: S101
    vr_in = next(i for i in cfg["inbounds"] if i["tag"] == "vless-reality")
    assert "tcpFastOpen" not in vr_in["streamSettings"]["sockopt"]  # noqa: S101
    assert vr_in["streamSettings"]["realitySettings"]["minClientVer"] == "0.0.0"  # noqa: S101

    # 出站必须带嗅探对齐与出站 sockopt (TFO 仅保留在出站)
    chain_out = next(o for o in cfg["outbounds"] if o["tag"] == f"chain-out-{entry['id']}")
    assert chain_out["settings"]["flow"] == ""  # noqa: S101
    assert chain_out["streamSettings"]["sockopt"]["tcpFastOpen"] is True  # noqa: S101

    # 其他协议审计
    vx = share_links._clash_proxy(state, "vless-xhttp")  # noqa: SLF001
    assert vx["packet-encoding"] == "xudp"  # noqa: S101
    assert vx["client-fingerprint"] == "chrome"  # noqa: S101
    assert "fingerprint" not in vx  # noqa: S101
    assert "public-key" in vx["reality-opts"]  # noqa: S101

    ws = share_links._clash_proxy(state, "vless-ws")  # noqa: SLF001
    assert ws["packet-encoding"] == "xudp"  # noqa: S101
    assert ws["client-fingerprint"] == "chrome"  # noqa: S101
    assert "fingerprint" not in ws  # noqa: S101

    tr = share_links._clash_proxy(state, "trojan")  # noqa: SLF001
    assert tr["client-fingerprint"] == "chrome"  # noqa: S101
    assert "fingerprint" not in tr  # noqa: S101

    hy = share_links._clash_proxy(state, "hysteria2")  # noqa: SLF001
    assert hy["client-fingerprint"] == "chrome"  # noqa: S101
    assert "fingerprint" not in hy  # noqa: S101



# ---------------------------------------------------------------- 安全头 / 状态门禁 / 凭据

def test_hsts_and_no_store_only_where_they_belong(client: Any) -> Any:  # noqa: ANN401
    """/api/* 一律 no-store; HSTS 只在 https 上下发; /api/info 不再泄露 home 路径。."""
    plain = client.get("/api/info")
    assert plain.status_code == 200  # noqa: PLR2004, S101
    assert "home" not in plain.json(), plain.json()  # noqa: S101
    # 明文响应不发 HSTS (浏览器会忽略, 但也不该出现)
    assert "strict-transport-security" not in {k.lower() for k in plain.headers}  # noqa: S101
    assert plain.headers.get("cache-control") == "no-store"  # noqa: S101

    secure = client.get("/api/info", headers={"x-forwarded-proto": "https"})
    hsts = secure.headers.get("strict-transport-security", "")
    assert "max-age=31536000" in hsts and "includeSubDomains" in hsts  # noqa: PT018, S101
    assert secure.headers.get("cache-control") == "no-store"  # noqa: S101


def test_cross_origin_writes_are_rejected(client: Any, configured: Any) -> Any:  # noqa: ANN401, ARG001
    """写接口的 Origin 校验 (P3-11): 浏览器跨源写请求 403, 无 Origin 照旧放行。."""
    bad = client.post(
        "/api/nodes/trojan/toggle", headers={"origin": "https://evil.example.com"},
    )
    assert bad.status_code == 403  # noqa: PLR2004, S101
    # 同源 (TestClient 的 base_url) 放行
    good = client.post("/api/nodes/trojan/toggle", headers={"origin": "http://testserver"})
    assert good.status_code == 200  # noqa: PLR2004, S101
    # 只读接口不受影响
    assert client.get("/api/status", headers={"origin": "https://evil.example.com"}).status_code == 200  # noqa: PLR2004, S101


def test_corrupt_state_stops_the_panel_instead_of_reinitialising(client: Any, configured: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """状态损坏 → 明确 503 维护态, 不回落 DEFAULTS (P2-4)。.

    v4.0.0 双存储 (SQLite 主存 + JSON 镜像, load_state 按 mtime 取新者): 只 corrupt
    JSON 时, 若后台线程在用例窗口内 save_state, 健康的 DB 会把损坏掩盖掉, setup 走
    「已完成配置」返回 409 而不是 503 (全套实测偶发)。因此两份都 corrupt, 并中和
    save_state, 保证窗口内没有任何写入者能把健康状态写回来。
    """
    db_path = config.paths()["state_db"]
    with open(db_path, "wb") as fh:  # noqa: PTH123
        fh.write(b"zp-corrupt-not-a-sqlite-db")   # 先写 DB: 让随后的 JSON mtime 更新
    path = config.paths()["state"]
    with open(path, "w", encoding="utf-8") as fh:  # noqa: PTH123
        fh.write('{"configured": true, "domain": "proxy.exa')   # 截断的 JSON

    def _no_write(state: Any) -> None:  # noqa: ANN401
        """_no_write。."""

    monkeypatch.setattr(config, "save_state", _no_write)

    with pytest.raises(config.StateError):
        config.load_state()

    response = client.get("/api/dashboard")
    assert response.status_code == 503  # noqa: PLR2004, S101
    body = response.json()
    assert body["maintenance"] is True and "状态文件" in body["error"]  # noqa: PT018, S101
    # 也不能趁"读不出来"重新初始化
    setup = client.post(
        "/api/setup",
        json={"domain": DOMAIN, "username": USERNAME, "password": PASSWORD, "token": ""},
    )
    assert setup.status_code in (403, 503), setup.text  # noqa: S101


def test_setup_refuses_without_token_when_initialization_traces_exist(client: Any, configured: Any) -> Any:  # noqa: ANN401, ARG001
    """令牌为空 + 已有初始化痕迹 → 拒绝 (防止删掉 state.json 后抢注管理员)。."""
    os.remove(config.paths()["state"])          # 模拟"状态文件被删"  # noqa: PTH107
    os.remove(config.paths()["state_db"])       # v4.0.0: DB 主存也要删, 否则 load 读 DB  # noqa: PTH107
    response = client.post(
        "/api/setup",
        json={"domain": DOMAIN, "username": USERNAME, "password": PASSWORD, "token": ""},
    )
    assert response.status_code == 403  # noqa: PLR2004, S101
    assert "初始化痕迹" in response.json()["error"]  # noqa: S101


def test_setup_still_works_without_token_on_a_clean_machine(client: Any) -> Any:  # noqa: ANN401
    """本地开发 (dev.sh) 没有引导令牌也能初始化 —— 干净机器不该被门禁误伤。."""
    response = client.post(
        "/api/setup", json={"domain": DOMAIN, "username": USERNAME, "password": PASSWORD},
    )
    assert response.status_code == 200, response.text  # noqa: PLR2004, S101


def test_login_runs_pbkdf2_even_for_unknown_username(client: Any, configured: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """用户名错也要跑一次 PBKDF2 —— 否则响应耗时能枚举用户名 (P3-12)。."""
    from zeroproxy import crypto  # noqa: PLC0415

    calls: list[str] = []
    real = crypto.verify_password

    def counting(password: Any, stored: Any) -> Any:  # noqa: ANN401, D401, RUF100
        """counting。."""  # noqa: D401
        calls.append(password)
        return real(password, stored)

    monkeypatch.setattr(crypto, "verify_password", counting)
    response = client.post("/api/login", json={"username": "nobody", "password": PASSWORD})
    assert response.status_code == 401, response.text  # noqa: PLR2004, S101
    assert calls, "用户名错误时也必须执行一次口令校验"  # noqa: S101


def test_login_rate_limit_ignores_spoofed_real_ip_from_loopback(monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """回环连接伪造 X-Real-IP 换不到新的限流桶 (P3-12)。."""
    from starlette.requests import Request  # noqa: PLC0415

    from zeroproxy import routes  # noqa: PLC0415

    def make(peer: str) -> Request:
        """make。."""
        return Request(
            {
                "type": "http",
                "method": "POST",
                "path": "/api/login",
                "scheme": "http",
                "query_string": b"",
                "server": ("127.0.0.1", config.PANEL_BIND_PORT),
                "client": (peer, 45678),
                "headers": [(b"x-real-ip", b"9.9.9.9")],
            },
        )

    assert routes._login_rate_limit_key(make("127.0.0.1")) == "loopback"  # noqa: S101, SLF001
    assert routes._login_rate_limit_key(make("::1")) == "loopback"  # noqa: S101, SLF001
    # 非回环连接照旧按真实来源分桶
    assert routes._login_rate_limit_key(make("203.0.113.7")) == "9.9.9.9"  # noqa: S101, SLF001


def test_handoff_token_is_bound_to_the_issuing_ip(client: Any, configured: Any) -> Any:  # noqa: ANN401, ARG001
    """交接票据只对签发时的来源 IP 有效 (P3-13)。."""
    with config.locked():
        state = config.load_state()
        state["handoffs"] = {
            "zph_wrong_ip": {"expires": int(time.time()) + 600, "ip": "203.0.113.9"},
            "zph_good_ip": {"expires": int(time.time()) + 600, "ip": "testclient"},
        }
        config.save_state(state)

    bad = client.post("/api/session/handoff", json={"token": "zph_wrong_ip"})
    assert bad.status_code == 401 and "IP" in bad.json()["error"]  # noqa: PLR2004, PT018, S101

    good = client.post("/api/session/handoff", json={"token": "zph_good_ip"})
    assert good.status_code == 200, good.text  # noqa: PLR2004, S101


def test_audit_log_is_written_0600(home: Any) -> Any:  # noqa: ANN401, ARG001
    """审计日志含 actor / 失败用户名, 不能是默认 0644 (P3-8)。."""
    from zeroproxy import config as zp_config  # noqa: PLC0415

    zp_config._archive_audit([{"ts": 1, "action": "login_failed", "actor": "9.9.9.9"}])  # noqa: SLF001
    path = zp_config.audit_log_path()
    assert os.path.exists(path)  # noqa: PTH110, S101
    assert (os.stat(path).st_mode & 0o777) == 0o600  # noqa: PLR2004, PTH116, S101


def test_update_status_write_is_atomic_private_and_locked(home: Any) -> Any:  # noqa: ANN401, ARG001
    """update.json: 原子写 + flock + 0600 —— CLI 与面板并发升级不能互相覆盖 (P3-7)。."""
    import threading  # noqa: PLC0415

    from zeroproxy import update  # noqa: PLC0415

    errors: list[BaseException] = []

    def writer(n: int) -> None:
        """writer。."""
        try:
            for i in range(5):
                update._write_status({"state": "running", "trigger": f"w{n}", "i": i})  # noqa: SLF001
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=writer, args=(n,)) for n in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors, errors  # noqa: S101
    path = update.paths()["update_status"]
    with open(path, encoding="utf-8") as fh:  # noqa: PTH123
        data = json.load(fh)
    assert data["state"] == "running" and data["trigger"].startswith("w")  # noqa: PT018, S101
    assert (os.stat(path).st_mode & 0o777) == 0o600  # noqa: PLR2004, PTH116, S101
    assert os.path.exists(path + ".lock"), "并发写必须有锁文件"  # noqa: PTH110, S101


def test_renew_hook_reloads_nginx_and_restarts_xray(home: Any) -> Any:  # noqa: ANN401, ARG001
    """Certbot deploy hook: 续期后 reload nginx + restart xray (P2-1)。."""
    from zeroproxy import services  # noqa: PLC0415

    ok, path, detail = services.ensure_renew_hook()
    assert ok, detail  # noqa: S101
    assert path.startswith(config.home())  # noqa: S101
    assert "非生产" in detail  # noqa: S101
    text = open(path, encoding="utf-8").read()  # noqa: PTH123
    assert "systemctl reload nginx" in text  # noqa: S101
    assert "systemctl restart xray" in text  # noqa: S101
    assert (os.stat(path).st_mode & 0o777) == 0o755  # noqa: PLR2004, PTH116, S101


def test_install_cert_passes_the_deploy_hook_to_certbot(home: Any, monkeypatch: Any) -> Any:  # noqa: ANN401
    """install_cert 申请证书时必须把 hook 交给 certbot (否则续期没人 reload)。."""
    from zeroproxy import services  # noqa: PLC0415

    calls: list[list[str]] = []
    monkeypatch.setattr(services, "is_prod", lambda: True)
    monkeypatch.setattr(services, "renew_hook_dir", lambda: str(home / "renew-hooks"))
    monkeypatch.setattr(
        services.shutil, "which", lambda name: "/usr/bin/certbot" if name == "certbot" else None,
    )

    def fake_run(cmd: Any, timeout: Any=120, env: Any=None) -> Any:  # noqa: ANN401, ARG001
        """fake_run。."""
        calls.append(list(cmd))
        return False, ""          # certbot 没签成 → 回退自签

    monkeypatch.setattr(services, "run", fake_run)
    ok, _detail, cert_state = services.install_cert("proxy.example.com")
    assert ok and cert_state["type"] == "selfsigned"  # noqa: PT018, S101
    certbot = [cmd for cmd in calls if cmd and cmd[0] == "certbot"][0]  # noqa: RUF015
    assert "--deploy-hook" in certbot  # noqa: S101
    hook_path = certbot[certbot.index("--deploy-hook") + 1]
    assert "systemctl reload nginx" in open(hook_path, encoding="utf-8").read()  # noqa: PTH123, S101


# ---------------------------------------------------------------- 诊断 / 链式证书固定视图

def test_diagnose_merges_chain_quic_items(client: Any, configured: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """chain.diagnose_items 的项被并入 /api/diagnose (schema 与现有项一致)。."""
    from zeroproxy import chain  # noqa: PLC0415

    def fake_items(state: Any) -> Any:  # noqa: ANN401, ARG001
        """fake_items。."""
        return [
            {
                "id": "chain_quic_pin",
                "name": "链式 QUIC 证书固定",
                "title": "链式 QUIC 证书固定",
                "ok": False,
                "detail": "1 条内层 QUIC 链路来自旧配对码",
                "hint": "重新配对",
                "fixable": True,
            },
        ]

    monkeypatch.setattr(chain, "diagnose_items", fake_items, raising=False)
    body = client.get("/api/diagnose").json()
    item = {c["name"]: c for c in body["checks"]}["链式 QUIC 证书固定"]
    assert item["id"] == "chain_quic_pin"  # noqa: S101
    assert item["ok"] is False and item["fixable"] is True  # noqa: PT018, S101
    assert item["detail"] and item["hint"]  # noqa: PT018, S101
    assert body["ok"] is False, "有失败项时总览必须跟着红"  # noqa: S101


def test_diagnose_survives_a_broken_chain_diagnoser(client: Any, configured: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """test_diagnose_survives_a_broken_chain_diagnoser。."""
    from zeroproxy import chain  # noqa: PLC0415

    def boom(state: Any) -> Any:  # noqa: ANN401, ARG001
        """boom。."""
        msg = "diagnoser exploded"
        raise RuntimeError(msg)

    monkeypatch.setattr(chain, "diagnose_items", boom, raising=False)
    body = client.get("/api/diagnose")
    # 不能被一个坏掉的自检项打成 500; 它自己作为一条失败项出现在列表里
    assert body.status_code == 200  # noqa: PLR2004, S101
    item = {c["name"]: c for c in body.json()["checks"]}["链式 QUIC 证书固定"]
    assert item["ok"] is False and "diagnoser exploded" in item["detail"]  # noqa: PT018, S101


def test_chain_view_exposes_pin_fields(client: Any, configured: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """链式视图的 pin_ok / needs_repair / exit_pin / pin_mismatch (字段名是前端契约)。."""
    from zeroproxy import chain  # noqa: PLC0415

    base_entry = {
        "id": "e1",
        "label": "旧落地",
        "host": "exit.example.com",
        "port": 8447,
        "local_port": 23001,
        "sni": "exit.example.com",
        "transport": "hysteria2",
        "hy_port": 8448,
        "hy_pw": "pw",
        "hy_sni": "exit.example.com",
        "enabled": True,
        "created_at": 0,
        "last_probe": {},
    }
    with config.locked():
        state = config.load_state()
        state["chain"]["entries"] = [
            {**base_entry, "hy_cert_sha256": ""},                       # 旧 v2: 无 pin
            {**base_entry, "id": "e2", "label": "已固定",
             "hy_cert_sha256": "a" * 64},
            {**base_entry, "id": "e3", "label": "Reality 内层",
             "transport": "reality", "hy_cert_sha256": ""},
        ]
        state["chain"]["exit"] = {
            **state["chain"]["exit"], "enabled": True, "uuid": "u-1",
            "hy_enabled": True, "hy_port": 8448, "hy_password": "pw",
        }
        config.save_state(state)
    monkeypatch.setattr(chain, "current_exit_pin", lambda state: "a" * 64, raising=False)  # noqa: ARG005

    view = client.get("/api/dashboard").json()["chain"]
    assert view["exit_pin"] == "a" * 64  # noqa: S101
    assert view["pin_mismatch"] is False  # noqa: S101
    entries = {e["id"]: e for e in view["entries"]}
    assert entries["e1"]["pin_ok"] is False and entries["e1"]["needs_repair"] is True  # noqa: PT018, S101
    assert entries["e2"]["pin_ok"] is True and entries["e2"]["needs_repair"] is False  # noqa: PT018, S101
    # Reality 内层不涉及证书固定, 不产生误报
    assert entries["e3"]["pin_ok"] is True and entries["e3"]["needs_repair"] is False  # noqa: PT018, S101

    # 本机证书重签不改变另一个服务器的身份，不能误报远端 pin 失效。  # noqa: RUF003
    monkeypatch.setattr(chain, "current_exit_pin", lambda state: "b" * 64, raising=False)  # noqa: ARG005
    view = client.get("/api/dashboard").json()["chain"]
    assert view["exit_pin"] == "b" * 64  # noqa: S101
    assert view["pin_mismatch"] is False  # noqa: S101
    entries = {e["id"]: e for e in view["entries"]}
    assert entries["e2"]["pin_ok"] is True and entries["e2"]["needs_repair"] is False  # noqa: PT018, S101


def test_reenabling_an_unpinned_quic_entry_is_rejected(client: Any, configured: Any) -> Any:  # noqa: ANN401, ARG001
    """重新启用旧 v2 QUIC 条目时 API 层直接说清楚, 而不是让人点完看红灯。."""
    with config.locked():
        state = config.load_state()
        state["chain"]["entries"] = [
            {
                "id": "old", "label": "旧落地", "host": "exit.example.com",
                "port": 8447, "local_port": 23001, "sni": "exit.example.com",
                "transport": "hysteria2", "hy_port": 8448, "hy_pw": "pw",
                "hy_sni": "exit.example.com", "hy_cert_sha256": "",
                "enabled": False, "created_at": 0, "last_probe": {},
            },
        ]
        config.save_state(state)
    res = client.post("/api/chain/entries/old", json={"enabled": True})
    assert res.status_code == 400, res.text  # noqa: PLR2004, S101
    assert "证书指纹" in res.json()["error"]  # noqa: S101
    assert config.load_state()["chain"]["entries"][0]["enabled"] is False  # noqa: S101


def test_chain_view_survives_missing_chain_helpers(client: Any, configured: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """旧代码/降级部署没有 current_exit_pin/diagnose_items 时, 视图与诊断照常工作。."""
    from zeroproxy import chain  # noqa: PLC0415

    monkeypatch.setattr(chain, "current_exit_pin", None, raising=False)
    monkeypatch.setattr(chain, "diagnose_items", None, raising=False)
    view = client.get("/api/dashboard").json()["chain"]
    assert view["exit_pin"] == "" and view["pin_mismatch"] is False  # noqa: PT018, S101
    assert client.get("/api/diagnose").status_code == 200  # noqa: PLR2004, S101


# ---------------------------------------------------------------- 并发 / 任务表

def test_job_table_only_trims_finished_jobs(client: Any, configured: Any) -> Any:  # noqa: ANN401, ARG001
    """并发任务超过上限时只裁 done/failed, 不能把还在跑的记录删掉 (P3-21)。."""
    from zeroproxy import routes  # noqa: PLC0415

    routes._APPLY_JOBS.clear()  # noqa: SLF001
    try:
        running = [routes._new_job(None, 7, "x")[0] for _ in range(12)]  # noqa: SLF001
        # 结束最老的几个, 再触发一次裁剪
        for job_id in running[:4]:
            routes._finish_job(job_id, [], "")  # noqa: SLF001
        routes._finish_job(running[4], [], "")  # noqa: SLF001
        assert set(running[5:]) <= set(routes._APPLY_JOBS), "运行中的任务被裁掉了"  # noqa: S101, SLF001
    finally:
        routes._APPLY_JOBS.clear()  # noqa: SLF001


def test_background_apply_does_not_hold_the_config_lock(client: Any, configured: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """后台闭环只持锁读副本, apply 本身在锁外跑 (P2-2)。."""
    from zeroproxy import apply as zp_apply  # noqa: PLC0415
    from zeroproxy import routes  # noqa: PLC0415

    monkeypatch.setenv("ZP_APPLY_ASYNC", "1")
    seen: dict = {}

    def fake_reapply(state: Any, progress: Any=None) -> Any:  # noqa: ANN401, ARG001
        # 这里如果能拿到 config.LOCK, 说明长耗时的 apply 已经不在锁内
        # Another request may legitimately hold the short state lock. Check this
        # worker's ownership instead of racing unrelated dashboard reads.
        """fake_reapply。."""
        seen["free"] = not config.lock_held_here()
        return [{"name": "stub", "ok": True, "detail": "", "ms": 0}]

    monkeypatch.setattr(zp_apply, "reapply", fake_reapply)
    try:
        body = client.post("/api/nodes/trojan/toggle").json()
        snap = _wait_job(client, body["job"]["id"])
        assert snap["state"] == "done", snap  # noqa: S101
        assert seen.get("free") is True  # noqa: S101
    finally:
        routes._APPLY_JOBS.clear()  # noqa: SLF001


def test_dashboard_fingerprint_tracks_geodata_changes(client: Any, configured: Any) -> Any:  # noqa: ANN401, ARG001
    """指纹要读真实的 geodata 键 (P3-18): 数据/开关/更新时间变化必须让指纹变。."""
    first = client.get("/api/dashboard").json()["fingerprint"]
    assert client.get("/api/dashboard").json()["fingerprint"] == first, "无变化时指纹必须稳定"  # noqa: S101

    with config.locked():
        state = config.load_state()
        state["geodata"]["updated_at"] = int(time.time())
        state["geodata"]["files"] = {"geoip.dat": {"size": 123, "sha256": "a" * 64}}
        config.save_state(state)
    changed_data = client.get("/api/dashboard").json()["fingerprint"]
    assert changed_data != first, "geo 数据变化后指纹没变"  # noqa: S101

    with config.locked():
        state = config.load_state()
        state["geodata"]["enabled"] = True
        config.save_state(state)
    assert client.get("/api/dashboard").json()["fingerprint"] != changed_data, "geo 开关没进指纹"  # noqa: S101


def test_dashboard_exposes_deep_links(client: Any, configured: Any) -> Any:  # noqa: ANN401, ARG001
    """仪表盘返回主流客户端 Universal Deep Link 一键导入链接。."""
    dash = client.get("/api/dashboard").json()
    assert "deep_links" in dash, "缺少 deep_links"  # noqa: S101
    dl = dash["deep_links"]
    assert "clash" in dl and dl["clash"].startswith("clash://install-config?")  # noqa: PT018, S101
    assert "singbox" in dl and dl["singbox"].startswith("sing-box://import-remote-profile?")  # noqa: PT018, S101
    assert "shadowrocket" in dl and dl["shadowrocket"].startswith("shadowrocket://add/sub://")  # noqa: PT018, S101
    assert "surge" in dl and dl["surge"].startswith("surge:///install-config?")  # noqa: PT018, S101
    assert "quantumultx" in dl and dl["quantumultx"].startswith("quantumult-x:///add-resource?")  # noqa: PT018, S101


def test_unlock_probe_endpoint(client: Any, configured: Any) -> Any:  # noqa: ANN401, ARG001
    """AI 与流媒体解锁及出口纯净度探针接口在离线模式下正常返回结构化数据。."""
    res = client.get("/api/probe/unlock").json()
    assert "items" in res  # noqa: S101
    assert "summary" in res  # noqa: S101
    assert len(res["items"]) >= 5  # noqa: PLR2004, S101
    names = [item["name"] for item in res["items"]]
    assert "OpenAI API" in names  # noqa: S101
    assert "Netflix" in names  # noqa: S101


def test_reality_candidates_and_auto_dest(client: Any, configured: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """Reality 伪装目标候选池探测与智能切换。."""
    from zeroproxy import services  # noqa: PLC0415

    # 1. 查询候选池
    monkeypatch.setattr(
        services,
        "candidate_reality_targets",
        lambda timeout=3.5: [  # noqa: ARG005
            {"server_name": "gateway.icloud.com", "dest": "gateway.icloud.com:443", "ok": True, "ms": 12.5, "cert_bytes": 1420, "cert_safe": True, "detail": "test"},
            {"server_name": "www.yahoo.com", "dest": "www.yahoo.com:443", "ok": True, "ms": 25.0, "cert_bytes": 2200, "cert_safe": True, "detail": "test"},
        ],
    )
    candidates = client.get("/api/reality/candidates").json()
    assert "candidates" in candidates  # noqa: S101
    assert len(candidates["candidates"]) == 2  # noqa: PLR2004, S101
    assert candidates["candidates"][0]["server_name"] == "gateway.icloud.com"  # noqa: S101

    # 2. 自动切换到最优伪装目标
    res = client.post("/api/reality/auto-dest", json={}).json()
    assert res["ok"] is True  # noqa: S101
    assert res["server_name"] == "gateway.icloud.com"  # noqa: S101
    assert res["dest"] == "gateway.icloud.com:443"  # noqa: S101

    # 3. 指定切换伪装目标
    res2 = client.post(
        "/api/reality/auto-dest",
        json={"server_name": "www.yahoo.com", "dest": "www.yahoo.com:443"},
    ).json()
    assert res2["ok"] is True  # noqa: S101
    assert res2["server_name"] == "www.yahoo.com"  # noqa: S101
    assert res2["dest"] == "www.yahoo.com:443"  # noqa: S101

