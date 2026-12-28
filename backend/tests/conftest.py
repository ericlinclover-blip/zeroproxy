"""测试夹具: 每个用例一个独立的 $ZP_HOME, 全程 dry-run (不碰 systemd/nginx)。. # noqa: CPY001, EXE002, INP001.

跑法:
    cd backend && python -m pytest tests -q
可选: 指定真实 Xray 二进制, 让生成的配置被真实 `xray -test` 校验
    ZP_XRAY_BIN=/path/to/xray python -m pytest tests -q.
.
"""
from __future__ import annotations  # noqa: I001
from typing import Any

import os
import sys
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

# 必须在导入 zeroproxy 之前设置: 面板端口在模块导入时读取
os.environ.setdefault("ZP_PORT", "8899")
os.environ.setdefault("ZP_BIND_PORT", "9900")

# 关闭后台 GeoIP 自动更新线程: 测试必须离线可跑, 不能偷偷发网络请求
os.environ.setdefault("ZP_GEODATA_AUTO", "0")

# 同理关掉"本机公网 IP"的回显请求 (顶部出口 IP 卡片用): 测试环境不该出网
os.environ.setdefault("ZP_PUBLIC_IP", "0")

# 桌面安装包预热同样关掉: 否则 TestClient lifespan 会真去 GitHub 拉 24MB exe。
os.environ.setdefault("ZP_DESKTOP_PREWARM", "0")

# Linux CI runner 也有 systemd, is_prod() 会误判成生产 (写 /etc/nginx + systemctl,
# 非 root 必败); 强制非生产路径, 与本文件头声明的"全程 dry-run"及 macOS 行为一致。
os.environ.setdefault("ZP_FORCE_DEV", "1")

# 内核镜像换成一个永远连不上的本地地址 —— 两个作用, 都是"测试必须离线可跑":
#   1. 测试里不会真的去下那 20 MB 内核 (开发机上到镜像站几秒就能下完);
#   2. 面板的"预取内核"后台线程 (由 /c/pair 触发) 会**活过用例**: 它的下载地址在
#      每次调用时现读, 写盘时用的又是**当时**的 $ZP_HOME —— 也就是说, 它会往下一个
#      用例的目录里写数据。真下完过一次之后, 下一条用例的前置条件 ("什么都没缓存")
#      就不成立, 断言莫名其妙地红。死地址让它立刻失败, 泄漏的线程什么都留不下。
# 需要真实镜像表的用例自己 monkeypatch 回 router_client.DEFAULT_MIRRORS。
os.environ.setdefault("ZP_CORE_MIRRORS", "http://127.0.0.1:9/{url}")
# 分流数据库的镜像表同理: 面板那条路没走通时, 客户端会去够镜像 —— 而这里说的是
# "测试一个包都不许出网"。死地址让它立刻失败 (见 router_client._geo_mirror_list)。
os.environ.setdefault("ZP_GEO_MIRRORS", "http://127.0.0.1:9/{url}")
# 内核 BTF 包的上游资产清单 (api.github.com) 同理: 测试一个包都不许出网。需要走
# "清单 → 镜像下载"那条路的用例自己 monkeypatch btf_upstream_assets。
os.environ.setdefault("ZP_BTF_API", "http://127.0.0.1:9")

# 面板侧供应链摘要校验 (router_client.SUPPLY_VERIFY): 夹具里用的都是几 KB 的假内核,
# 不可能匹配上游发布的官方 sha256。这里关掉与官方常量的比对 (体积闸门仍然生效),
# 否则"假镜像下载成功"的用例会因为摘要对不上而全红。
os.environ.setdefault("ZP_SUPPLY_VERIFY", "0")

# 改配置默认走后台任务 (v2.6.9): 接口立刻回执 + 前端轮询 /api/apply/job。
# 测试里必须同步执行 —— 后台线程活过用例就会踩到下一个用例的 $ZP_HOME
# (每个用例一个临时目录), 所以默认关掉; 专门验证后台任务的用例自己打开。
os.environ.setdefault("ZP_APPLY_ASYNC", "0")
os.environ.setdefault("ZP_CHANGE_GUARD_AUTO", "0")
os.environ.setdefault("ZP_CHAIN_FALLBACK_AUTO", "0")

DOMAIN = "proxy.example.com"
USERNAME = "admin"
PASSWORD = "s3cretpass-2026"  # noqa: S105


@pytest.fixture()  # noqa: PT001
def home(tmp_path: Any, monkeypatch: Any) -> Path:  # noqa: ANN401
    """home。."""
    monkeypatch.setenv("ZP_HOME", str(tmp_path))
    monkeypatch.setenv("ZP_STATIC", str(BACKEND / "static"))
    return tmp_path


@pytest.fixture(autouse=True)
def _fast_pbkdf2(monkeypatch: Any) -> Any:  # noqa: ANN401
    """PERF-6: 测试态降低 PBKDF2 轮数 (生产常量不变, 有独立断言测试钉死)。.

    ZP_TEST_PBKDF2_ITERATIONS=0 可关闭降轮, 跑真实轮数。
    """
    rounds = int(os.environ.get("ZP_TEST_PBKDF2_ITERATIONS", "1000"))
    if rounds > 0:
        from zeroproxy import crypto  # noqa: PLC0415
        from zeroproxy.routes import maintenance  # noqa: PLC0415

        monkeypatch.setattr(crypto, "PBKDF2_ITERATIONS", rounds)
        monkeypatch.setattr(maintenance, "BACKUP_KDF_ITERATIONS", rounds)
    yield  # noqa: PT022


@pytest.fixture(autouse=True)
def _clean_router_core_state() -> Any:  # noqa: ANN401
    """`router_client.CORE_STATE` 是**模块级全局**, 用例之间必须清。.

    面板的"预取内核"后台线程会往它里面写状态; 线程活过用例是常态 (它在下一个用例里
    才收尾)。一个残留的 `error` 加退避时间, 会让下一条用例的 `/prepare` 直接跳过下载,
    于是它看到的状态永远不是它期待的那个 —— 断言莫名其妙地红。.
    .
    """
    from zeroproxy import router_client, services  # noqa: PLC0415

    router_client.CORE_STATE.clear()
    with router_client.GEO_LOCK_ASYNC:
        router_client.GEO_STATE.clear()
    # 版本采样有 5 秒 TTL 缓存: 跨用例残留会让"换了假二进制"的用例读到上一轮的版本
    services._VERSION_CACHE.clear()  # noqa: SLF001
    yield  # noqa: PT022


@pytest.fixture(autouse=True)
def _drain_chain_warmups(monkeypatch: Any) -> Any:  # noqa: ANN401
    """后台预热线程必须在每条用例结束后排空。.

    与 `_clean_router_core_state` 同一类问题: `chain.warmup_in_background` 的线程
    fire-and-forget, 真内核解锁后 (CI 设 ZP_XRAY_BIN) 线程真的开始跑 —— 它会活过
    发起它的用例, 然后踩进下一条用例的 monkeypatch (预热的 Popen 被间谍捕获, 往
    别人的 observed 里塞一条默认节点的配置)。这里等它收尾, 把竞态变确定。

    预热预算在测试里封顶 1 秒: 生产一条线程跑满 20 秒没问题, 但每条触发预热的
    用例都等 10 秒+, 全量套件会被拖慢一个数量级 —— 测试只需要代码路径被走到。
    .
    """
    from zeroproxy import chain as chain_mod  # noqa: PLC0415

    monkeypatch.setattr(chain_mod, "WARMUP_BUDGET", 1.0)
    yield

    chain_mod.drain_background_warmups()


@pytest.fixture()  # noqa: PT001
def token(home: Any) -> str:  # noqa: ANN401, ARG001
    """token。."""
    from zeroproxy import config  # noqa: PLC0415

    value = "bootstrap-token-for-tests"
    config.write_bootstrap_token(value)
    return value


@pytest.fixture()  # noqa: PT001
def client(home: Any) -> Any:  # noqa: ANN401, ARG001
    """client。."""
    from fastapi.testclient import TestClient  # noqa: PLC0415

    from zeroproxy.main import create_app  # noqa: PLC0415

    with TestClient(create_app()) as test_client:
        yield test_client


@pytest.fixture()  # noqa: PT001
def configured(client: Any, token: Any) -> dict:  # noqa: ANN401
    """完成一次初始化, 返回 setup 响应体。."""
    response = client.post(
        "/api/setup",
        json={"domain": DOMAIN, "username": USERNAME, "password": PASSWORD, "token": token},
    )
    assert response.status_code == 200, response.text  # noqa: PLR2004, S101
    return response.json()
