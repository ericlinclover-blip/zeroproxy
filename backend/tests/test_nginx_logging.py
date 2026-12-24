"""Nginx 访问日志脱敏与 HSTS 的回归测试。. # noqa: CPY001, INP001.

背景: 设备 secret / 订阅 token / 一次性链接会出现在 URI 或 query 里。发行版 nginx
默认用 `$request` 记日志, query 会原样落盘; 因此生成的配置必须:
  1. 使用不含 query 的 `$uri` 作为请求行字段;
  2. 对 /c/、/sub/、/wg/one/ (含 /panel/ 前缀) 整条不记录;
  3. 对 HTTPS 入口下发 HSTS。.
.
"""
from __future__ import annotations  # noqa: I001
from typing import Any

import re


def _conf(home: Any) -> Any:  # noqa: ANN401
    from zeroproxy import config, nginx_config  # noqa: PLC0415

    state = config.load_state()
    # 已配置域名才生成 443 域名入口与 HSTS 块 —— 没有域名时那整块**必须**不生成
    # (否则会拼出 `server_name ;` 这种语法非法的配置, 见 nginx_config._redirect_plan)。
    state["domain"] = "proxy.example.com"
    state["cert"] = {
        "type": "selfsigned",
        "issuer": "test",
        "cert_file": str(home / "certs" / "cert.pem"),
        "key_file": str(home / "certs" / "key.pem"),
        "not_after": 0,
    }
    return nginx_config.build_nginx_conf(state)


def test_conf_without_domain_stays_syntactically_valid(home: Any) -> Any:  # noqa: ANN401, ARG001
    """没有域名的引导阶段: 不能有 `server_name ;` / `https:///`, 也不能有 443 块。."""
    from zeroproxy import config, nginx_config  # noqa: PLC0415

    state = config.load_state()
    state["domain"] = ""
    conf = nginx_config.build_nginx_conf(state)
    # 只看**指令行**: 注释里本来就会提到这些坑 (注释不是配置)
    directives = [ln.strip() for ln in conf.splitlines() if not ln.strip().startswith("#")]
    assert "server_name ;" not in directives  # noqa: S101
    assert not [ln for ln in directives if "https:///" in ln]  # noqa: S101
    assert "listen 443 ssl" not in directives  # noqa: S101


def test_finished_conf_redacts_query_strings_and_sensitive_paths(home: Any) -> Any:  # noqa: ANN401
    """test_finished_conf_redacts_query_strings_and_sensitive_paths。."""
    conf = _conf(home)
    # 自定义日志格式: 只记 $uri, 不记 query
    assert "log_format zeroproxy_safe" in conf  # noqa: S101
    start = conf.index("log_format zeroproxy_safe")
    format_block = conf[start : conf.index(";", start)]
    assert "$uri" in format_block  # noqa: S101
    assert '"$request"' not in format_block  # noqa: S101
    # 敏感路径不记录
    assert "map $uri $zeroproxy_loggable" in conf  # noqa: S101
    assert re.search(r"~\^/\(\?:panel/\)\?c/ 0;", conf)  # noqa: S101
    assert re.search(r"~\^/\(\?:panel/\)\?sub/ 0;", conf)  # noqa: S101
    assert re.search(r"~\^/\(\?:panel/\)\?wg/one/ 0;", conf)  # noqa: S101
    # 每个 server 块都显式套用带条件的日志
    assert conf.count("if=$zeroproxy_loggable") >= 3  # noqa: PLR2004, S101
    assert "/var/log/nginx/zeroproxy.access.log" in conf  # noqa: S101


def test_finished_conf_sends_hsts_on_https_entries(home: Any) -> Any:  # noqa: ANN401
    """test_finished_conf_sends_hsts_on_https_entries。."""
    conf = _conf(home)
    assert conf.count('add_header Strict-Transport-Security "max-age=31536000" always;') >= 2  # noqa: PLR2004, S101


def test_domain_tls_block_does_not_emit_a_literal_backslash(home: Any) -> Any:  # noqa: ANN401
    """域名 443 块前面不能留下单独的反斜杠, 否则 nginx -t 会把下一行 server 判成未知指令。."""
    conf = _conf(home)
    lines = conf.splitlines()
    assert "\\" not in lines  # noqa: S101
    assert "listen 443 ssl http2;" in conf  # noqa: S101
    tls_at = next(i for i, line in enumerate(lines) if line.strip() == "listen 443 ssl http2;")
    assert lines[tls_at - 1].strip() == "server {"  # noqa: S101


def test_setup_conf_is_also_redacted(home: Any) -> Any:  # noqa: ANN401, ARG001
    """test_setup_conf_is_also_redacted。."""
    from zeroproxy import config, nginx_config  # noqa: PLC0415

    state = config.load_state()
    conf = nginx_config.build_setup_nginx_conf(state, ["203.0.113.10"])
    assert "log_format zeroproxy_safe" in conf  # noqa: S101
    assert "if=$zeroproxy_loggable" in conf  # noqa: S101
    assert 'Strict-Transport-Security "max-age=31536000"' in conf  # noqa: S101
    assert "$request\"" not in conf  # noqa: Q003, S101
