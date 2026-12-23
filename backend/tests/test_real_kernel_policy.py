"""Live regression for the private-network fallback rejected by real Xray.."""  # noqa: CPY001, INP001.
import http.server  # noqa: I001
import json
import os
import socket
import subprocess
import threading
import time

import pytest

from zeroproxy import config, services, xray_config
from typing import Any


def test_xray_error_reports_the_cause_after_a_long_banner(home: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """test_xray_error_reports_the_cause_after_a_long_banner。."""
    monkeypatch.setattr(services,"bin_path",lambda name:"/isolated/xray")  # noqa: ARG005
    reason="CIDR prefix length 96 exceeds max 32"
    monkeypatch.setattr(services,"run",lambda *a,**kw:(False,"version banner " * 50 + "Failed to start: "+reason))  # noqa: ARG005
    ok,detail=services.xray_config_test()
    assert not ok and reason in detail[:180]  # noqa: PT018, S101
    assert len(detail)<=600  # noqa: PLR2004, S101


@pytest.mark.skipif(not os.environ.get("ZP_XRAY_BIN"),reason="需要真实 xray 二进制 (ZP_XRAY_BIN)")
def test_real_xray_accepts_every_generated_config(configured: Any, tmp_path: Any) -> Any:  # noqa: ANN401, ARG001
    """服务端配置与深度体检客户端配置必须通过真实二进制的 `xray -test`。.

    26.12.22 起嵌套 vnext/servers 出站形式被直接拒绝, 面板全部节点「握手失败」。
    本测试用已安装的二进制对生成配置跑同款检查 —— 核心升级后它必须保持绿。
    """
    binary = services.bin_path("xray")
    state = config.load_state()  # configured fixture 已完成 setup, uuid/密钥/证书齐备
    state["chain"]["entries"] = [
        {"id": "kernel-reality", "enabled": True, "transport": "reality",
         "host": "hk.example.com", "port": 8443, "uuid": state["uuid"],
         "sni": "www.microsoft.com", "sid": "", "pbk": "tB5T0AfZNaqE6ZK3MmuqvyVD9UAD2kD5JdIsuMxqkUg",
         "local_port": 39001},
    ]
    documents = {"server": xray_config.build_xray_config(state)}
    for node_id in ("vless-reality", "vless-xhttp", "vless-ws", "trojan"):
        documents[f"client-{node_id}"] = services.client_config(state, node_id, 38123)
    for name, document in documents.items():
        path = tmp_path / f"{name}.json"
        path.write_text(json.dumps(document), encoding="utf-8")
        proc = subprocess.run([binary, "-test", "-c", str(path)],  # noqa: S603
                              capture_output=True, text=True, timeout=60, check=False)
        assert proc.returncode == 0, f"{name}: {(proc.stdout + proc.stderr)[-300:]}"  # noqa: S101


@pytest.mark.skipif(not os.environ.get("ZP_XRAY_BIN"),reason="需要真实 xray 二进制 (ZP_XRAY_BIN)")
def test_real_xray_private_policy_blocks_mapped_ipv4_without_blocking_control(home: Any, tmp_path: Any) -> Any:  # noqa: ANN401, ARG001
    """test_real_xray_private_policy_blocks_mapped_ipv4_without_blocking_control。."""
    binary=services.bin_path("xray")
    hits=[]
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> Any:  # noqa: ANN401
            """do_GET。."""
            hits.append(self.path)
            body=b"isolated-real-kernel-control"
            self.send_response(200)
            self.send_header("Content-Length",str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        """log_message。"""
        def log_message(self,*args): pass  # noqa: ANN002, ANN202
    target=http.server.ThreadingHTTPServer(("127.0.0.1",0),Handler)
    worker=threading.Thread(target=target.serve_forever,daemon=True)
    worker.start()
    try:
        for block_private in (False,True):
            with socket.socket() as reserve:
                reserve.bind(("127.0.0.1",0))
                port=reserve.getsockname()[1]
            state=config.load_state()
            state.setdefault("geodata",{})["enabled"]=False
            state["geodata"]["block_private"]=block_private
            document={"log":{"loglevel":"error"},"inbounds":[{"listen":"127.0.0.1","port":port,"protocol":"http","settings":{}}],
                      "outbounds":[{"tag":"direct","protocol":"freedom"},{"tag":"block","protocol":"blackhole"}],
                      "routing":{"domainStrategy":"IPOnDemand","rules":xray_config.geo_rules(state)}}
            path=tmp_path/"mapped-policy.json"
            path.write_text(json.dumps(document))
            process=subprocess.Popen([binary,"run","-c",str(path)],stdout=subprocess.PIPE,stderr=subprocess.STDOUT)  # noqa: S603
            try:
                deadline=time.monotonic()+5
                while time.monotonic()<deadline:
                    assert process.poll() is None, "isolated Xray exited before listening"  # noqa: S101
                    try:
                        with socket.create_connection(("127.0.0.1",port),timeout=.2):
                            break
                    except OSError:
                        time.sleep(.03)
                else:
                    pytest.fail("isolated Xray did not listen")
                before=len(hits)
                result=subprocess.run(["curl","--silent","--show-error","--noproxy","","--proxy",f"http://127.0.0.1:{port}",  # noqa: S603, S607
                                       "--max-time","3",f"http://[::ffff:127.0.0.1]:{target.server_port}/control"],capture_output=True,timeout=5, check=False)
                if block_private:
                    assert b"isolated-real-kernel-control" not in result.stdout  # noqa: S101
                    assert len(hits)==before, "mapped IPv4 bypassed private-network policy"  # noqa: S101
                else:
                    assert result.returncode==0,result.stderr  # noqa: S101
                    assert result.stdout==b"isolated-real-kernel-control" and len(hits)==before+1  # noqa: PT018, S101
            finally:
                process.terminate()
                try:
                    process.communicate(timeout=3)
                except subprocess.TimeoutExpired:
                    process.kill()
                process.communicate(timeout=3)
    finally:
        target.shutdown()
        target.server_close()
        worker.join(2)
