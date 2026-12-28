"""配置落地闭环: 「生成 → 真实校验 → 重载服务」, 面板与命令行共用。. # noqa: CPY001, EXE002.

为什么单独抽一层: `/api/apply`、`/api/settings`、`/api/repair`、初始化流程,
以及服务器上的 `upgrade.sh` / `install.sh`, 要做的都是同一件事 —— 按当前
`state.json` 重新生成 Xray / Nginx / Hysteria 2 配置、用真实二进制校验、再
重载服务。放在这里可以保证「面板点一下」与「服务器上跑一条命令」结果一致。

生产环境下的严格语义 (v2.3 起, 修复「全绿但节点不通」的假成功):
  * 写不进 `/etc/nginx/conf.d/zeroproxy.conf` → 该步失败, 不再回退到本地路径
    后算成功;
  * `xray -test` / `nginx -t` 不过 → 失败;
  * 服务重启失败 → 失败;
  * 重启后端口没监听 → 失败 (verify 步骤, 带短暂重试);
  * **反向同样成立**: 已经停用的节点/链路, 对应端口必须真的不再监听 ——
    「关掉节点」只改磁盘配置而不重启服务时, 端口照样开着, 面板却显示已关闭。

任何一步失败都会原样出现在返回的 steps 里, 面板据此显示红色告警。.
.
"""
from __future__ import annotations  # noqa: I001
from typing import Any

import contextlib
import copy
import hashlib
import json
import os
import stat
import sys
import threading
import time

from . import (
    chain,
    chain_quic,
    config,
    crypto,
    device_credentials,
    hysteria_config,
    nginx_config,
    services,
    wireguard,
    xray_config,
)
from .config import XRAY_NODE_IDS, load_state, paths, save_state

#: 落地闭环的六个步骤 —— 顺序即面板进度条的顺序。改这里 = 改面板显示的步骤。
STEP_NAMES = (
    "校验 Reality 密钥与伪装目标",
    "重新生成 Xray 配置",
    "重新生成 Nginx 配置",
    "重新生成 Hysteria 2 配置",
    "重新生成 WireGuard 配置",
    "重载服务 (nginx/xray/hysteria2)",
    "验证端口监听",
)

#: 端口校验的轮询间隔。重启 Xray 之后端口还要 ~0.7s 才真的 listen 上
#: (`systemctl restart` 在进程 fork 出来就返回了), 之前固定 sleep 0.6s 会让
#: 成功路径也白等一整轮 —— 这是"关闭落地端要转 1 秒"的来源之一。
_NTP_SYNCED = False
_VERIFY_POLL = 0.15
#: 单个端口的探测超时。回环上正常情况 <1ms (端口没开就是 RST), 只有真的没起来
#: 才会用满超时, 所以这里给短一点, 让"没起来"也能快速判出来。
_VERIFY_PROBE_TIMEOUT = 0.3


def _snapshot_files(names: Any) -> dict[str, tuple[str, int] | None]:  # noqa: ANN401
    """抓取一组配置文件的内容与权限快照 (用于写入/校验失败时统一回滚)。."""
    snapshot: dict[str, tuple[str, int] | None] = {}
    for name in names:
        try:
            with open(name, encoding="utf-8") as fh:  # noqa: PTH123
                snapshot[name] = (fh.read(), stat.S_IMODE(os.stat(name).st_mode))  # noqa: PTH116
        except OSError:  # noqa: PERF203
            snapshot[name] = None
    return snapshot


def _restore_files(snapshot: dict[str, Any]) -> list[str]:
    """按快照恢复一组配置文件 (支持 (text, mode) 与历史 bytes 快照), 返回失败列表。."""
    errors: list[str] = []
    for name, entry in snapshot.items():
        try:
            if entry is None:
                with contextlib.suppress(FileNotFoundError):
                    os.remove(name)  # noqa: PTH107
            elif isinstance(entry, (bytes, bytearray)):
                os.makedirs(os.path.dirname(name), exist_ok=True)  # noqa: PTH103, PTH120
                with open(name, "wb") as fh:  # noqa: PTH123
                    fh.write(entry)
            else:
                content, mode = entry
                config.atomic_write_text(name, content, mode=mode)
        except OSError as exc:  # noqa: PERF203
            errors.append(f"{name}: {exc}")
    return errors


def _snapshot_nginx_files() -> dict[str, tuple[str, int] | None]:
    p = paths()
    return _snapshot_files((p["nginx_home"], p["nginx_etc"]))


def _restore_nginx_files(snapshot: dict[str, Any]) -> str:
    """恢复上一份 nginx 配置。恢复失败时返回原因, 成功返回空串。."""
    errors = _restore_files(snapshot)
    if not errors:
        return ""
    return "恢复旧 nginx 配置失败: " + "; ".join(errors)


def add_step(steps: list[dict], name: str, fn: Any, state: dict, timeout: int = 120) -> bool:  # noqa: ANN401
    """执行一步并记录结果。fn 抛异常也算失败, 不向外扩散。."""
    start = time.time()
    try:
        ok, detail = fn(state, timeout)
    except Exception as exc:  # noqa: BLE001
        ok, detail = False, f"异常: {exc}"
    steps.append(
        {"name": name, "ok": bool(ok), "detail": detail, "ms": int((time.time() - start) * 1000)},
    )
    return bool(ok)


# ---------------------------------------------------------------- 各步实现

def gen_xray(state: dict, timeout: int = 0) -> tuple[bool, str]:  # noqa: ARG001
    """写 Xray 配置, 并在有二进制时用真实 `xray -test` 校验。."""
    xray_config.write_xray_config(state)
    count = len(xray_config.build_xray_config(state)["inbounds"])
    binary = services.bin_path("xray")
    if binary:
        ok, out = services.run(
            [binary, "-test", "-c", paths()["xray_config"]],
            timeout=60,
            env=services.xray_env(),
        )
        if not ok:
            return False, f"已生成但 xray -test 未通过: {' '.join(out.split())[:150]}"
        return True, f"已生成 ({count} 个入站, xray -test 通过)"
    return True, f"已生成 ({count} 个入站)"


def ensure_cert_files(state: dict) -> tuple[bool, str]:
    """落地前的证书兜底: 引用的证书文件不在时就补一张自签证书。.

    nginx 的 443 / 面板 server 与 Trojan 入站都直接引用证书**文件**; 文件不在时
    `nginx -t` 必失败, 严重时 nginx 连启动都起不来。而面板此前只在「初始化」那一步
    做过一次兜底, 于是这些场景会直接踩坑: 换机恢复备份 (备份里只有 state.json,
    没有 /etc/letsencrypt 里的私钥)、磁盘清理、手工删证书。放在生成配置之前跑,
    Trojan 入站也能一起恢复正常。.
    .
    """
    p = paths()
    cert = state.get("cert") or {}
    cert_file = str(cert.get("cert_file") or "")
    key_file = str(cert.get("key_file") or "")
    if (
        cert.get("type") in ("letsencrypt", "selfsigned")
        and cert_file
        and key_file
        and os.path.exists(cert_file)  # noqa: PTH110
        and os.path.exists(key_file)  # noqa: PTH110
    ):
        return True, "证书文件就绪"
    ok, detail = services.generate_self_signed(state["domain"], p["cert_file"], p["cert_key"])
    if not ok:
        return False, detail
    # P1-01: 从磁盘证书回读真实 not_after (398 天), 不再硬编码 3650 天误报健康
    real_not_after = services.cert_not_after(p["cert_file"]) or (int(time.time()) + 398 * 86400)
    state["cert"] = {
        "type": "selfsigned",
        "issuer": "ZeroProxy 自签",
        "cert_file": p["cert_file"],
        "key_file": p["cert_key"],
        "not_after": real_not_after,
    }
    return True, f"{detail} (原证书文件缺失, 已补自签兜底; 客户端需重新拉取订阅)"


def ensure_reality_settings(state: dict, timeout: int = 0) -> tuple[bool, str]:  # noqa: ARG001
    """落地前校验两件会让 REALITY 必然失败的东西: 密钥对 与 伪装目标。.

    1. 密钥对: v2.3.2 及更早的 `new_reality_keys()` 误用 Ed25519, 而 REALITY 只认
       X25519 → 服务端私钥与订阅下发的 `pbk` 对不上, 四个 TCP 节点全部握手失败
       (服务却一直是 active, 面板显示"运行中")。
    2. 伪装目标: 目标站点的 Certificate 握手报文必须 ≤ 8192 字节 (REALITY 服务端
       缓冲区), 旧默认值 www.microsoft.com 的证书链是 8273 字节 → 握手被放弃,
       客户端只看到连接重置。用户自己改过目标时不动。

    两处修复都只改 state, 订阅 URL 不变 (UUID / 令牌都没动), 客户端重新拉一次
    订阅即可。.
    .
    """
    reality = state["reality"]
    notes: list[str] = []

    # PERF-3: 宿主机 NTP 同步按进程只触发一次, 避免每次配置落地多起一次 timedatectl 子进程
    global _NTP_SYNCED  # noqa: PLW0603
    if services.is_prod() and not _NTP_SYNCED:
        _NTP_SYNCED = True
        with contextlib.suppress(Exception):
            services.run(["timedatectl", "set-ntp", "true"], timeout=3)

    if not crypto.reality_key_valid(reality.get("private_key", ""), reality.get("public_key", "")):
        private_key, public_key, short_id = crypto.new_reality_keys()
        reality["private_key"] = private_key
        reality["public_key"] = public_key
        reality["short_id"] = reality.get("short_id") or short_id
        notes.append("密钥对无效 (旧版 Ed25519, REALITY 需要 X25519) → 已重新生成")

    if (
        reality.get("dest") == config.LEGACY_REALITY_DEST
        and reality.get("server_name") == config.LEGACY_REALITY_SNI
    ):
        reality["dest"] = config.DEFAULT_REALITY_DEST
        reality["server_name"] = config.DEFAULT_REALITY_SNI
        notes.append(
            f"伪装目标仍是旧默认值 (证书链超过 REALITY 的 8KB 缓冲, 握手必然失败) → "
            f"已换成 {config.DEFAULT_REALITY_SNI}",
        )

    if notes:
        return True, "; ".join(notes) + " (客户端需重新拉取订阅)"
    return True, (
        f"密钥对有效 (X25519); 伪装目标 {reality.get('dest') or '(未设置)'} 非已知问题值"
    )


def gen_nginx(state: dict, timeout: int = 0) -> tuple[bool, str]:  # noqa: ARG001
    """写 Nginx 配置并 `nginx -t` 校验。.

    生产环境下写不进 `/etc/nginx` 属硬失败 —— 否则面板会显示成功, 而 nginx
    实际仍在跑旧配置 (443 不监听 / WS 节点不通)。.
    .
    """
    previous = _snapshot_nginx_files()
    ok_etc, actual = nginx_config.write_nginx_conf(state)
    prod = services.is_prod()
    if not ok_etc and prod:
        restored = _restore_nginx_files(previous)
        detail = (
            f"无法写入 {paths()['nginx_etc']} (面板进程需要 root 权限) → "
            f"仅暂存 {actual}, nginx 未生效"
        )
        return False, detail + (f"; {restored}" if restored else "")
    detail = f"已写入 {actual}" if ok_etc else f"无 /etc/nginx 权限 → 已存 {actual} (本地开发)"
    binary = services.bin_path("nginx")
    if ok_etc and binary:
        ok, out = services.run([binary, "-t"], timeout=30)
        if not ok:
            restored = _restore_nginx_files(previous)
            detail = f"nginx -t 未通过: {' '.join(out.split())[:150]}"
            return False, detail + (f"; {restored}" if restored else "")
        detail += " (nginx -t 通过)"
    return True, detail


def gen_setup_nginx(
    state: dict, hosts: list[str] | tuple[str, ...], timeout: int = 0,
) -> tuple[bool, str]:
    """写入可重试的初始化入口, 不提前生成需要正式证书的 443 配置。."""
    previous = _snapshot_nginx_files()
    ok_etc, actual = nginx_config.write_setup_nginx_conf(state, hosts)
    if services.is_prod() and not ok_etc:
        restored = _restore_nginx_files(previous)
        detail = (
            f"无法写入 {paths()['nginx_etc']} (面板进程需要 root 权限) → "
            f"仅暂存 {actual}, 初始化入口未生效"
        )
        return False, detail + (f"; {restored}" if restored else "")
    detail = f"已写入 {actual}" if ok_etc else f"无 /etc/nginx 权限 → 已存 {actual} (本地开发)"
    binary = services.bin_path("nginx")
    if ok_etc and binary:
        ok, out = services.run([binary, "-t"], timeout=min(max(timeout or 30, 5), 60))
        if not ok:
            restored = _restore_nginx_files(previous)
            detail = f"nginx -t 未通过: {' '.join(out.split())[:150]}"
            return False, detail + (f"; {restored}" if restored else "")
        detail += " (nginx -t 通过)"
    return True, detail


def gen_hysteria(state: dict, timeout: int = 0) -> tuple[bool, str]:  # noqa: ARG001
    """写 Hysteria 2 配置, 重启前先做配置校验 (P2-12)。.

    以前这一步只查证书文件在不在: 坏 YAML / 缺段会顺利写盘, 重启后 hysteria2
    永远起不来 (Restart 循环), 面板却显示"已生成"。现在把**已写出的那一份**
    读回来用 `hysteria_config.validate()` 解析校验, 有问题就让该步失败 ——
    对照 Xray 的 `xray -test` / nginx 的 `nginx -t`。.
    .
    """
    mode = state.get("hysteria_congestion") or "negotiated"
    version = services.service_version("hysteria2") if mode != "negotiated" and services.is_prod() else None
    error = hysteria_config.congestion_error(mode, version)
    if error:
        return False, error
    hysteria_config.write_hysteria_config(state)
    p = paths()
    try:
        with open(p["hysteria_config"], "r", encoding="utf-8") as fh:  # noqa: PTH123, UP015
            text = fh.read()
    except OSError as exc:
        return False, f"已生成但读不回配置, 无法校验: {exc}"
    problems = hysteria_config.validate(text)
    if problems:
        return False, "已生成但配置校验未通过: " + "; ".join(problems)
    if state["nodes"].get("hysteria2"):
        cert, key = p["hysteria_cert"], p["hysteria_key"]
        if not (os.path.exists(cert) and os.path.exists(key)):  # noqa: PTH110
            return False, "已生成且配置合法, 但证书缺失 (客户端将无法连接)"
    return True, "已生成 (配置校验通过)"


def gen_wireguard(state: dict, timeout: int = 0) -> tuple[bool, str]:  # noqa: ARG001
    """生成原生 WireGuard 的服务端配置、客户端 peer 与防火墙脚本。.

    这一步只写文件；真正把配置同步进内核在 restart_services 里做（用
    `wg syncconf` 增量同步，不会把在线 peer 全部踢掉）。 # noqa: RUF002.
    .
    """
    return wireguard.generate(state)


def restart_services(  # noqa: C901, PLR0912, PLR0915
    state: dict, timeout: int = 0, changed: set[str] | None = None,
) -> tuple[bool, str]:
    """按新配置收敛服务; 三个服务并发重启。.

    `changed` 是本次真正被改写的配置文件集合 (`xray` / `nginx` / `hysteria`):

      * `None` (命令行 `python -m zeroproxy.apply`、旧调用方) → 一律重启, 与
        以前的行为完全一致;
      * 传集合 → **配置没变且服务正在跑的服务直接跳过**。多数链式操作只动
        Xray; 一旦开关默认出口, Hysteria 2 配置会改出站, 摘要变化后会一起重启。
        nginx 仍按摘要决定是否重载。服务本身没在跑时照样重启 (顺手自愈)。

    并发重启: 三个 systemctl 之间没有依赖, 串行要 ~1.1s, 并发只要最慢那个
    (xray ~0.9s)。结果按 xray / hysteria2 / nginx 的固定顺序拼回去, 面板上的
    文案与以前一致。.
    .
    """
    nodes = state.get("nodes", {})

    def installed(name: str) -> bool:
        """该服务是否"在本机存在" (装了二进制, 或 systemd 里已经跑着)。.

        存在就必须按新配置收敛 —— 哪怕节点已经全部停用; 不存在就没必要去重启
        一个不存在的单元 (那只会多一条无意义的失败步骤)。.
        .
        """
        if services.bin_path(name) is not None:
            return True
        return services.service_state(name) in ("active", "running")

    def needed(name: str, config_key: str, wanted: bool) -> bool:  # noqa: FBT001
        """needed。."""
        if not wanted:
            return False
        if changed is None or config_key in changed:
            return True
        # 配置没变: 只有当这个服务其实没在跑时才需要动它 (崩溃 / 被手工停掉)  # noqa: ERA001
        return services.service_state(name) != "active"

    # 关键: 判据不能是"还有没有节点开着"。全部停用时也要重启一次, 否则变更只落在
    # 磁盘上 (config.json 里入站没了), 运行中的进程照旧在旧端口上服务 ——
    # 面板显示"已停用", 端口其实还开着。重启到"零入站配置"是安全的 (xray -test
    # 与真实启动都验证过), Hysteria 2 同理 (停用时 listen 收敛到 127.0.0.1)。
    jobs: list[tuple[str, object, int]] = []
    if needed("xray", "xray", any(nodes.get(n) for n in XRAY_NODE_IDS) or installed("xray")):
        jobs.append(("xray", services.restart_service, timeout or 90))
    if needed("hysteria2", "hysteria", nodes.get("hysteria2") or installed("hysteria2")):
        jobs.append(("hysteria2", services.restart_service, timeout or 90))
    if needed("nginx", "nginx", True):  # noqa: FBT003
        jobs.append(("nginx", services.reload_service, timeout or 60))

    # 链式内层的 QUIC 进程 (Hysteria 2) 由面板自己托管, 必须**在 Xray 之前**对齐:
    # 那条链的出站指向它的本地 SOCKS 端口, 端口还没开就重启 Xray, 起来后的头几批
    # 连接会直接失败。这一步在有 QUIC 内层时才说话, 不用它的机器看不到任何变化。
    #
    # P1-1: 旧 v2 配对码落地的条目没有证书指纹 —— 这样的 hysteria 客户端完全不校验
    # 对端身份。**不调用 chain_quic.sync**: 宁可这条链暂时不通 (fail-closed), 也不能
    # 静默生成一份 insecure 客户端。但这一步**不判红**: `python -m zeroproxy.apply`
    # 退出码 1 会让 upgrade.sh 回滚整次升级, 老部署就永远升不上来 —— 诊断里
    # `chain_quic_pin` 仍是红项、面板链式卡片也有 needs_repair 红条, 用户会被明确
    # 告知重新配对。已停用的条目只提示 (重新启用后由下一次 apply 兜住)。
    quic_note = ""
    entries = (state.get("chain") or {}).get("entries") or []
    enabled_ids = {
        str(e.get("id") or "")
        for e in entries
        if isinstance(e, dict) and e.get("enabled", True)
    }
    unpinned = chain.unpinned_quic_entries(state)
    blocked = [e for e in unpinned if e["id"] in enabled_ids]
    if blocked:
        rows = ", ".join(f"{e['label']} ({e['host']}:{e['port']})" for e in blocked)
        quic_note = f"⚠ 旧配对码缺少证书指纹，已跳过该链路的 QUIC 客户端，请重新配对: {rows}"  # noqa: RUF001
        config.audit(state, "chain_quic_pin_blocked", quic_note, actor="system",
                     detail_code="chain_quic_pin_blocked", detail_params={"rows": rows})
    else:
        try:
            quic_ok, quic_note = chain_quic.sync(state)
            if quic_note and not quic_ok:
                quic_note = "✗ " + quic_note
            elif quic_note:
                quic_note = "✓ " + quic_note
        except Exception as exc:  # noqa: BLE001 - 内层 QUIC 不能拖垮整次落地
            quic_note = f"✗ 内层 QUIC 同步异常: {exc}"
    if unpinned and not blocked:
        quic_note = (quic_note + "; " if quic_note else "") + (
            "⚠ 已停用的旧 QUIC 条目缺少证书指纹, 重新启用前需要重新配对: "
            + ", ".join(e["label"] for e in unpinned)
        )
    # P2-7: 落地端证书重签后, 入口条目里的指纹过期 —— 只警告 + 留痕, **不阻断**
    # 升级 apply (回滚一次升级的代价远大于一条链路暂时连不上)。
    for item in chain.diagnose_items(state):
        if item["id"] == "chain_quic_pin_mismatch" and not item["ok"]:
            quic_note = (quic_note + "; " if quic_note else "") + "⚠ " + item["detail"]
            config.audit(state, "chain_quic_pin_warning", item["detail"], actor="system")

    # 原生 WireGuard 不进上面的 systemctl 并发列表: 它要的是 syncconf 而不是
    # restart (restart 会把整条隧道拆掉重来)。只在"确实在用它"时才动它 ——
    # 从没启用过的机器不该因为升级多出一行 "wireguard 未运行" 的噪声。
    wg_note = ""
    wg_failed = False
    wg_in_use = (
        wireguard.enabled(state)
        or bool(wireguard.active_service())
    )
    if wg_in_use:
        try:
            wg_ok, wg_detail = wireguard.sync(state, timeout=timeout or 90)
        except Exception as exc:  # noqa: BLE001 - 不能让 WireGuard 拖垮其它服务
            wg_ok, wg_detail = False, f"同步异常: {exc}"
        wg_failed = not wg_ok
        wg_note = f"wireguard {'✓' if wg_ok else '✗'} {wg_detail}"

    if not jobs:
        # 同样只看核心服务: 配置都没变、服务都在跑, 这一步就是成功的 ——
        # 内层 QUIC 起不来 (含"旧条目缺少证书指纹、已跳过") 只是把它写进说明,
        # 不改变结论 (理由见下面 core_failed 那段; 诊断/UI 另有红条)。
        detail = "配置都没有变化, 无需重启 (服务都在正常运行)"
        if quic_note:
            detail += f"; {quic_note}"
        if wg_note:
            detail += f"; {wg_note}"
        return (not wg_failed), detail

    results: dict[str, str] = {}

    def run_one(name: str, fn: Any, t: int) -> None:  # noqa: ANN401
        # 注意参数顺序: restart_service(name, timeout) / reload_service(name, timeout)。
        # 曾经的写法是 fn(t) —— 把 timeout 当服务名传下去, 生产环境下 systemctl 直接抛
        # "expected str, bytes or os.PathLike object, not int", 而面板当时把失败吞掉了。
        """run_one。."""
        ok, detail = fn(name, t)
        mark = "✓" if ok else ("↷" if "跳过" in detail else "✗")
        results[name] = f"{name} {mark} {detail}"

    # 默认出口开启且 Xray 与 Hysteria 2 同时需要重启时: Hysteria 2 依赖 Xray 提供的
    # 127.0.0.1:39880 回环桥接 SOCKS5, 必须先让 Xray 完成重启再启动 Hysteria 2。
    job_names = {name for name, _, _ in jobs}
    ordered_bridge = (
        xray_config.default_chain_entry(state) is not None
        and {"xray", "hysteria2"} <= job_names
    )
    if ordered_bridge:
        xray_job = next(j for j in jobs if j[0] == "xray")
        other_jobs = [j for j in jobs if j[0] != "xray"]
        run_one(*xray_job)
        threads = [
            threading.Thread(target=run_one, args=job, name=f"zp-restart-{job[0]}", daemon=True)
            for job in other_jobs
        ]
    else:
        threads = [
            threading.Thread(target=run_one, args=job, name=f"zp-restart-{job[0]}", daemon=True)
            for job in jobs
        ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    # Xray 重启后第一次握手要 ~5 秒 (Reality 冷启动, 真机实测连回环都复现)。以前
    # 这 5 秒算在用户头上 —— 刚改完配置, 第一条连接就是"卡住不动"。这里在后台
    # 先自己穿一遍把冷启动吃掉; 不 join, 所以"重载服务"这一步不会为此多转 5 秒。
    xray_row = results.get("xray", "")
    if xray_row and "✗" not in xray_row:
        # 预热是锦上添花, 绝不能影响落地结果 (chain.warmup_in_background 自己也保证不抛)。
        with contextlib.suppress(Exception):
            chain.warmup_in_background(state)

    # 尽力同步放行所有预期监听的端口 (在生产环境 UFW 启用时生效, 避免节点/链路开了解析对却被防火墙阻断)
    if services.is_prod():
        with contextlib.suppress(Exception):
            want = _wanted_ports(state)
            tcp_p = [p for p, proto, _ in want if proto == "tcp"]
            udp_p = [p for p, proto, _ in want if proto == "udp"]
            if tcp_p:
                services.open_firewall_ports(tcp_p, "tcp")
            if udp_p:
                services.open_firewall_ports(udp_p, "udp")

    ordered = [results.get(name, f"{name} ✗ 没有结果") for name, _, _ in jobs]
    # 这一步的成败只看核心服务 (nginx / xray / hysteria2) 与 WireGuard —— 内层 QUIC
    # 进程起不来 (含"旧 v2 条目缺证书指纹、已跳过") 不该把整步判红。判红的代价很重:
    # `python -m zeroproxy.apply` 以退出码 1 结束, upgrade.sh 会判定第 6 步失败并
    # **回滚整次升级** —— 那台机器就再也升不了级 (真机踩到过: 落地端 8448/udp 被
    # 面板自己起的进程占着)。QUIC 的实际状态另有出处: 面板链式卡片有
    # needs_repair 红条, 「一键诊断」里 chain_quic_pin 是红项。
    core_failed = any("✗" in row for row in ordered) or wg_failed
    if quic_note:
        # 挂在 Xray 那一行 (QUIC 进程就是给它当出站用的); 这一轮没重启 Xray 时
        # (比如只改了落地端的 QUIC 开关) 就单独占一行, 免得状态被吞掉。
        if "xray" in results:
            ordered = [
                (row + "; " + quic_note) if row == results["xray"] else row for row in ordered
            ]
        else:
            ordered.append(quic_note)
    if wg_note:
        ordered.append(wg_note)
    return (not core_failed), "; ".join(ordered)


def _tcp_open(port: int, timeout: float = 0.6) -> bool:
    return services._tcp_reachable("127.0.0.1", int(port), timeout)  # noqa: SLF001


def _wanted_ports(state: dict) -> list[tuple[int, str, str]]:  # noqa: C901
    """落地后应当处于监听状态的 (端口, 协议, 名称)。."""
    ports = state.get("ports", {})
    nodes = state.get("nodes", {})
    want: list[tuple[int, str, str]] = []
    if nodes.get("vless-reality") and ports.get("reality"):
        want.append((int(ports["reality"]), "tcp", "VLESS Reality"))
    if nodes.get("vless-xhttp") and ports.get("xhttp"):
        want.append((int(ports["xhttp"]), "tcp", "VLESS XHTTP"))
    if nodes.get("trojan") and ports.get("trojan") and xray_config.cert_usable(state):
        want.append((int(ports["trojan"]), "tcp", "Trojan"))
    if nodes.get("vless-ws") and ports.get("ws_internal"):
        want.append((int(ports["ws_internal"]), "tcp", "VLESS WebSocket (回环)"))
    if nodes.get("hysteria2") and ports.get("hysteria"):
        # 只验主端口。端口跳跃的另外几个端口**没有自己的 socket**: Linux 上
        # hysteria 是把它们的 UDP 包用 nftables / iptables REDIRECT 到主端口
        # (上游 app/internal/firewall.SetupUDPPortRedirect), 所以拿"端口在不在监听"
        # 去验跳跃端口, 会把正常的跳跃配置判成失败 —— v2.6.5 真机升级就是这么挂在
        # 第 6 步的。转发规则另用 `_hop_redirect_note` 尽力确认, 只作说明不影响成败。
        want.append((int(ports["hysteria"]), "udp", "Hysteria 2"))
    wg = state.get("wireguard") or {}
    if wg.get("enabled") and wg.get("port"):
        want.append((int(wg["port"]), "udp", "WireGuard"))
    # 链式代理的两端都是真实对外端口, 同样要验证真的起来了
    chain_cfg = state.get("chain") or {}
    exit_cfg = chain_cfg.get("exit") or {}
    if exit_cfg.get("enabled") and exit_cfg.get("uuid") and exit_cfg.get("port"):
        want.append((int(exit_cfg["port"]), "tcp", "链式落地端入站"))
    for entry in chain_cfg.get("entries") or []:
        if entry.get("enabled", True) and entry.get("local_port"):
            want.append((int(entry["local_port"]), "tcp", f"链式中转入站 ({entry.get('label') or entry.get('id')})"))  # noqa: PERF401
    # IP 直连模式 (v5.1.0): 443 只在真实域名时开启 (IP 模式不生成域名入口块)
    if state.get("domain") and services.is_domain(state["domain"]):
        want.append((443, "tcp", "Nginx 443 (WS 入口)"))
    return want


def _ports_that_must_be_closed(state: dict) -> list[tuple[int, str, str]]:
    """落地后应当**不再**监听的对外 TCP 端口 (节点停用 / 证书缺失 / 链路断开)。.

    和 `_wanted_ports` 是同一枚硬币的两面: 只检查"该开的开了", 就发现不了
    「面板显示已关闭、端口其实还开着」—— 那正是"停用不生效"的表现。

    只检查 TCP: Hysteria 2 停用后仍会绑定 127.0.0.1 (平滑重启的中间态),
    UDP 端口有没有在监听无法区分回环与公网, 因此不在这里判。.
    .
    """
    ports = state.get("ports", {})
    nodes = state.get("nodes", {})
    out: list[tuple[int, str, str]] = []
    if not nodes.get("vless-reality") and ports.get("reality"):
        out.append((int(ports["reality"]), "tcp", "VLESS Reality"))
    if not nodes.get("vless-xhttp") and ports.get("xhttp"):
        out.append((int(ports["xhttp"]), "tcp", "VLESS XHTTP"))
    if ports.get("trojan") and not (nodes.get("trojan") and xray_config.cert_usable(state)):
        out.append((int(ports["trojan"]), "tcp", "Trojan"))
    if not nodes.get("vless-ws") and ports.get("ws_internal"):
        out.append((int(ports["ws_internal"]), "tcp", "VLESS WebSocket (回环)"))
    chain_cfg = state.get("chain") or {}
    exit_cfg = chain_cfg.get("exit") or {}
    # 只在"确实开过落地端"时才要求它关闭: 从没生成过凭据时这个端口本来就没被用过,
    # 别人占着也不该算到我们头上
    if exit_cfg.get("uuid") and not exit_cfg.get("enabled"):
        out.append((int(exit_cfg["port"]), "tcp", "链式落地端入站"))
    for entry in chain_cfg.get("entries") or []:
        if entry.get("local_port") and not entry.get("enabled", True):
            out.append(  # noqa: PERF401
                (
                    int(entry["local_port"]),
                    "tcp",
                    f"链式中转入站 ({entry.get('label') or entry.get('id')})",
                ),
            )
    return out


def _hop_redirect_note(state: dict) -> str:
    """尽力确认「端口跳跃」的额外 UDP 端口有没有被内核转发到主端口。.

    为什么不能按端口监听来验: Linux 上 hysteria 端口跳跃是把额外端口的 UDP 包
    用 nftables (优先) 或 iptables REDIRECT 到首个端口 (上游
    `app/internal/firewall.SetupUDPPortRedirect`), 内核里根本没有这些端口的
    socket —— 只有主端口在 listen。

    这里读一下本机 NAT 规则, 能读到就给出结论; 读不到 (非 root / 没有 nft 与
    iptables) 就返回空串 —— 只作说明, 绝不因此判失败。.
    .
    """
    ports = [int(p) for p in state.get("hysteria_ports") or []]
    base = int((state.get("ports") or {}).get("hysteria") or 0)
    hops = [p for p in ports if p != base]
    if not state.get("hysteria_hopping") or not hops or not base:
        return ""
    dump = ""
    for cmd in (
        ["nft", "list", "ruleset"],
        ["iptables", "-t", "nat", "-S"],
        ["ip6tables", "-t", "nat", "-S"],
    ):
        ok, out = services.run(cmd, timeout=10)
        if ok:
            dump += out + "\n"
    if not dump:
        return ""
    missing = [p for p in hops if str(p) not in dump]
    if missing:
        return (
            "跳跃端口 " + "/".join(str(p) for p in missing) + " 未见内核转发规则"
            "(不影响配置落地, 但请用客户端实测跳跃是否生效)"
        )
    return f"跳跃端口 {'/'.join(str(p) for p in hops)} 已由内核转发到 {base}"


def verify_listeners(state: dict, timeout: int = 0) -> tuple[bool, str]:  # noqa: C901, PLR0912
    """重启后确认端口状态真的和新配置一致 —— 「服务活着但节点不通」的照妖镜。.

    两个方向都要查: 该监听的端口必须真的在监听; 已停用的节点/链路对应的端口
    必须真的关掉了 (否则"关闭节点"只是改了文件, 端口还开着)。.
    .
    """
    if not services.is_prod():
        return True, "跳过 (本地开发)"
    want = _wanted_ports(state)
    want_ports = {port for port, _, _ in want}
    # 同一个端口既在"该开"里就不算"该关" (例如 Reality 与已停用的 Trojan 换了端口)
    closed = [item for item in _ports_that_must_be_closed(state) if item[0] not in want_ports]
    if not want and not closed:
        return True, "没有启用的节点"
    deadline = time.time() + (timeout or 8)
    while True:
        missing = []
        for port, proto, label in want:
            if proto == "tcp":
                alive = _tcp_open(port, timeout=_VERIFY_PROBE_TIMEOUT)
            else:
                alive = services.udp_port_listening(port) is True
            if not alive:
                missing.append(f"{label} {port}/{proto}")
        still_open = [
            f"{label} {port}/tcp"
            for port, _, label in closed
            if _tcp_open(port, timeout=_VERIFY_PROBE_TIMEOUT)
        ]
        if (not missing and not still_open) or time.time() >= deadline:
            break
        # 重启 Xray 之后端口还要 ~0.7s 才 listen 上, 这段时间要来回探几次 ——
        # 间隔 0.15s 既能第一时间发现"起来了", 又不会把 CPU 打满。
        time.sleep(min(_VERIFY_POLL, max(0.0, deadline - time.time())))
    problems: list[str] = []
    if missing:
        problems.append("以下端口未监听: " + ", ".join(missing))
        # 服务显示 active 但端口不在, 通常意味着核心进程启动后立刻退出 (能力/配置/
        # 端口冲突)。把排查入口直接写进结论, 免得用户只看到"端口未监听"。
        units = []
        if any("Hysteria" in item for item in missing):
            units.append("hysteria2")
        if any("Hysteria" not in item for item in missing):
            units.append("xray")
        if units:
            problems.append("排查: journalctl -u " + " -u ".join(units) + " -n 30")
    if still_open:
        problems.append(
            "以下端口已停用却仍在监听 (内核没按新配置重启, 或被其它进程占用): "
            + ", ".join(still_open),
        )
    # WireGuard 的接口本身也要在: 端口是内核 UDP socket, 接口没建起来时端口可能
    # 还被一个半启动的进程占着, 只看端口会误判成"已生效"。
    wg = state.get("wireguard") or {}
    if wg.get("enabled"):
        if not wireguard.interface_exists():
            problems.append("WireGuard 已启用但 wg0 接口不存在")
        elif not wireguard.nat_rule_present():
            problems.append("WireGuard 的 NAT/MASQUERADE 规则不存在 (客户端会连上但上不了网)")
    elif wireguard.active_service():
        problems.append("WireGuard 已停用但服务仍在运行")
    if problems:
        return False, "; ".join(problems)
    detail = f"{len(want)} 个端口全部在监听"
    if closed:
        detail += "; 已停用端口已关闭: " + ", ".join(
            f"{port}/{proto}" for port, proto, _ in closed
        )
    note = _hop_redirect_note(state)
    if note:
        detail += "; " + note
    return True, detail


# ---------------------------------------------------------------- 对外入口

def _digest(path: str) -> str | None:
    """文件内容的 sha256; 读不到 (不存在 / 没权限) 返回 None。."""
    try:
        with open(path, "rb") as fh:  # noqa: PTH123
            return hashlib.sha256(fh.read()).hexdigest()
    except OSError:
        return None


def _config_digests() -> dict[str, str | None]:
    """三份生成出来的配置各自的落盘指纹 (用于判断"这次到底改没改")。.

    每次都重新解析路径: nginx 配置在 `install.sh` 部署后位于 `/etc/nginx/conf.d/`,
    非 root 的本地开发则落在 `$ZP_HOME/nginx/` —— 第一次落地时以"实际写出来的
    那一份"为准, 所以 before/after 各自现算一次。.
    .
    """
    p = paths()
    nginx = p["nginx_etc"] if os.path.exists(p["nginx_etc"]) else p["nginx_home"]  # noqa: PTH110
    return {
        "xray": _digest(p["xray_config"]),
        "nginx": _digest(nginx),
        "hysteria": _digest(p["hysteria_config"]),
        "wireguard": _digest(p["wireguard_config"]),
    }


def _snapshot_generated_files() -> dict[str, tuple[str, int] | None]:
    p = paths()
    names = {p[key] for key in ("xray_config", "hysteria_config", "nginx_home", "nginx_etc")}
    names.update(value for key, value in p.items() if key.startswith("wireguard_") and key != "wireguard_dir")
    names.update(os.path.join(p["hysteria_dir"], name) for name in ("auth.py", "auth.json"))  # noqa: PTH118
    return _snapshot_files(names)


def _restore_generated_files(snapshot: dict) -> list[str]:
    return _restore_files(snapshot)


_MISSING = object()


def _merge_audit(fresh: list, mine: list) -> list:
    """审计记录按 id 求并集 (两边都可能在这几秒里追加过记录)。.

    直接拿自己那份整列覆盖, 会把并发的设备心跳 / 登录记录抹掉 —— 操作记录是
    事后追责用的, 少一条就说不清了。.
    .
    """
    seen = {e.get("id") for e in fresh if isinstance(e, dict)}
    merged = list(fresh)
    for entry in mine:
        if isinstance(entry, dict) and entry.get("id") not in seen:
            merged.append(entry)  # noqa: PERF401
    merged.sort(key=lambda e: (e.get("id") if isinstance(e, dict) else 0) or 0)
    return merged


def _apply_changes(target: dict, baseline: dict, current: dict) -> None:
    """把 `current` 相对 `baseline` 的变化**逐层**覆盖到 `target` 上。.

    只覆盖真正变化的叶子, 是为了守住粒度: 用户先后点了两张节点卡片的开关,
    改的都是 `state["nodes"]` 这**一个**字典里不同的键 —— 按顶层整块覆盖的话,
    后落盘的那一次会把另一次一并抹掉。`audit` 单独按 id 合并 (见 _merge_audit)。.
    .
    """
    for key, value in current.items():
        if key in ("version", "updated_at"):
            continue
        base = baseline.get(key, _MISSING)
        if key in target:
            slot = target[key]
            if isinstance(slot, dict) and isinstance(value, dict) and isinstance(base, dict):
                _apply_changes(slot, base, value)
                continue
        if base is _MISSING or base != value:
            if key == "audit" and isinstance(target.get(key), list) and isinstance(value, list):
                target[key] = _merge_audit(target[key], value)
            else:
                target[key] = value


def _save_merged(state: dict, baseline: dict) -> None:
    """把这次闭环的结果落盘, 但不覆盖这期间别人写进去的改动。.

    两条路径的语义不一样:

    * **同步路径** (面板同步落地 / `apply.py` 命令行): 调用方从头到尾持有配置锁,
      期间不可能有别的写入者 —— 此刻内存里的 state 就是权威的, 整份写回。注意
      调用方在调用 reapply **之前**就可能改过 state (例如「生成配对码」先改
      chain.exit 再触发落地), 所以不能只写回 reapply 自己改的那几个字段。
    * **后台任务路径** (`_run_apply_job`): 闭环在锁外跑 2-4 秒 (systemctl restart +
      端口验证), 这段时间用户在面板上点别的开关是正常的, 那些请求各自持锁落了盘。
      收尾时若整份写回几秒前的旧快照, 就把它们**静默覆盖**了 (lost update) ——
      所以这里只把 reapply 对比前后快照真正改过的叶子字段盖上去。.
    .
    """
    authoritative = config.lock_held_here()
    with config.locked():
        fresh = load_state()
        if authoritative:
            _apply_changes(fresh, {}, state)
        else:
            _apply_changes(fresh, baseline, state)
        save_state(fresh)


def reapply(state: dict, timeout: int = 0, progress: Any=None, *, restart_cores: bool = False) -> list[dict]:  # noqa: ANN401
    """reapply。."""
    try:
        with wireguard.operation():
            # 后台任务的快照可能早于一次已完成的 peer 修改。
            if not config.lock_held_here():
                with config.locked():
                    state["wireguard"] = copy.deepcopy(load_state().get("wireguard") or {})
            return _reapply_locked(state, timeout, progress, restart_cores=restart_cores)
    except wireguard.OperationBusy as exc:
        return [{"name": "等待 WireGuard 配置事务", "ok": False,
                 "detail": str(exc), "ms": 0}]


def _reapply_locked(state: dict, timeout: int = 0, progress: Any=None, *, restart_cores: bool = False) -> list[dict]:  # noqa: ANN401, ARG001, C901, PLR0915
    """完整闭环: 重新生成配置 → 校验 → 重载服务 → 验证端口。.

    `progress` 可选, 形如 `fn(index, total, name)`: 每进入一步回调一次 ——
    面板把整条闭环放到后台跑, 就靠它给用户画实时进度。.
    .
    """
    steps: list[dict] = []
    # 收尾落盘要跟这份快照对比才知道"这次改了什么" (见 _save_merged)
    baseline = copy.deepcopy(state)
    previous_files = _snapshot_generated_files()
    before = _config_digests()
    # 证书文件兜底要放在生成 Xray / Nginx 之前: 证书不可用时 Trojan 入站会被直接
    # 跳过, nginx 配置也会指向一个不存在的文件 (见 ensure_cert_files)。
    _cert_ok, cert_detail = ensure_cert_files(state)

    def restart_step(current: dict, t: int = 0) -> tuple[bool, str]:
        """restart_step。."""
        after = _config_digests()
        changed = {key for key, digest in after.items() if before.get(key) != digest}
        if restart_cores:
            # Reinstall can replace binaries without changing either config file.
            changed.update(("xray", "hysteria"))
        return restart_services(current, t, changed=changed)

    plan = (
        (STEP_NAMES[0], ensure_reality_settings, 0),
        (STEP_NAMES[1], gen_xray, 0),
        (STEP_NAMES[2], gen_nginx, 0),
        (STEP_NAMES[3], gen_hysteria, 0),
        (STEP_NAMES[4], gen_wireguard, 0),
        (STEP_NAMES[5], restart_step, 180),
        (STEP_NAMES[6], verify_listeners, 12),
    )
    # 配置生成/校验步骤 (索引 1-4): 任一步失败立即 abort, 不再进入 restart
    validation_steps = {0, 1, 2, 3, 4}
    for index, (name, fn, t) in enumerate(plan):
        if progress is not None:
            progress(index, len(plan), name)
        add_step(steps, name, fn, state, timeout=t)
        if index == 0 and not _cert_ok:
            steps[-1]["ok"] = False
        if index == 0 and cert_detail != "证书文件就绪":
            # 证书是兜底补回来的话, 让这一步的说明里能看见 —— 否则用户只会注意到
            # "证书怎么变成自签了", 找不到原因
            steps[-1]["detail"] = f"{steps[-1]['detail']}; {cert_detail}"
        if index in validation_steps and not steps[-1]["ok"]:
            # F07: 配置校验失败 → 立即 abort, 不进入 restart_services / verify
            steps[-1]["abort"] = True
            restore_errors = _restore_generated_files(previous_files)
            steps[-1]["files_restored"] = not restore_errors
            steps[-1]["detail"] += ("; 已恢复上次配置文件" if not restore_errors else
                                     "; 配置文件恢复失败: " + "; ".join(restore_errors))
            # 保留调用前的期望配置，撤销生成步骤临时补齐的密钥/证书元数据。  # noqa: RUF003
            state.clear()
            state.update(copy.deepcopy(baseline))
            break
    rollback_state = "not-needed"
    if (failures(steps) and any(step.get("abort") and step.get("files_restored") for step in steps)
            and (baseline.get("runtime") or {}).get("status") == "applied"):
        rollback_state = "unchanged"
    if failures(steps) and not any(step.get("abort") for step in steps):
        # P1-05: 无论是否存在 runtime-last-good.json, 均先无条件恢复先前配置文件,
        # 防止首次落地失败时因缺少 last-good 提前抛 FileNotFoundError 而残留坏配置。
        rollback_state = "unavailable"
        good_path = os.path.join(paths()["data_dir"], "runtime-last-good.json")  # noqa: PTH118
        try:
            errors = _restore_generated_files(previous_files)
            if errors:
                raise RuntimeError("; ".join(errors))  # noqa: TRY301
            with open(good_path, encoding="utf-8") as fh:  # noqa: PTH123
                good = json.load(fh)
            recovery = config.state_from({**state, **good})
            ok, detail = restart_services(recovery, 180, changed=set(before))
            if ok:
                ok, detail = verify_listeners(recovery, 12)
            rollback_state = "restored" if ok else "failed"
            steps.append({"name": "恢复上次运行配置", "ok": ok, "detail": detail, "ms": 0})
        except (OSError, ValueError, RuntimeError) as exc:
            steps.append({"name": "恢复上次运行配置", "ok": False,
                          "detail": f"未能确认运行回退，请通过服务器终端检查: {exc}", "ms": 0})  # noqa: RUF001
            rollback_state = "failed"
    state["steps"] = steps
    record_runtime(state, steps, rollback_state)
    _save_merged(state, baseline)
    return steps


def record_runtime(state: dict, steps: list[dict], rollback_state: str = "not-needed") -> None:
    """Record successful configuration independently from telemetry and drafts."""
    revision = config.configuration_revision(state)
    runtime = copy.deepcopy(state.get("runtime") or {})
    if not failures(steps):
        runtime.update(applied_revision=revision, credentials_revision=device_credentials.revision(state), status="applied", rollback_state="not-needed", error="", checked_at=int(time.time()))
        # This snapshot is intentionally separate from desired state and contains
        # credentials. It is local-only, atomic and mode 0600.
        good = {key: copy.deepcopy(state.get(key)) for key in config.RUNTIME_FIELDS}
        config.atomic_write_text(os.path.join(paths()["data_dir"], "runtime-last-good.json"),  # noqa: PTH118
                                 json.dumps(good, ensure_ascii=False), mode=0o600)
    else:
        runtime.update(status="failed", rollback_state=rollback_state, error=failures(steps)[0].get("detail", "应用失败"),
                       checked_at=int(time.time()))
    runtime["verification"] = "server" if services.is_prod() else "dry-run"
    state["runtime"] = runtime

class SubscriptionUnavailableError(RuntimeError):
    """应用失败后，当前没有可确认的运行配置。."""


def subscription_state(state: dict) -> dict:
    """订阅和面板连接信息应使用的配置。.

    应用失败时 state 里仍保留用户的期望草稿。订阅必须跟随上次真正落地成功的配置，
    回滚失败时也一样。把未确认的期望配置发出去，客户端会连到服务器可能没在听的端口。.
    .
    """
    runtime = state.get("runtime") or {}
    if runtime.get("status") != "failed":
        return state
    rollback = runtime.get("rollback_state")
    if rollback not in {"restored", "unchanged", "failed", "unavailable"}:
        return state
    try:
        with open(os.path.join(paths()["data_dir"], "runtime-last-good.json"), encoding="utf-8") as fh:  # noqa: PTH118, PTH123
            good = json.load(fh)
        return config.state_from({**state, **good})
    except (OSError, ValueError):
        if rollback in {"failed", "unavailable"}:
            msg = "回滚未完成，当前没有可确认的运行配置"  # noqa: RUF001
            raise SubscriptionUnavailableError(msg) from None
        return state


def failures(steps: list[dict]) -> list[dict]:
    """failures。."""
    return [s for s in steps if not s.get("ok")]


def _main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    quiet = "--quiet" in argv
    # P1-05: 遵守统一锁序 (wireguard.operation() -> config.locked()):
    # 读完 state 立刻释放 config.locked() 再调 reapply(), 并在撞上后台 wg 事务时短重试。
    with config.locked():
        state = load_state()
        if not state.get("configured"):
            print("[zeroproxy-apply] 面板尚未初始化, 没有可落地的配置", file=sys.stderr)  # noqa: T201
            return 2
    restart_cores = "--restart-cores" in argv
    steps: list[dict] = []
    for attempt in range(30):
        steps = reapply(state, restart_cores=restart_cores)
        if (
            len(steps) == 1
            and steps[0].get("name") == "等待 WireGuard 配置事务"
            and not steps[0].get("ok")
            and attempt < 29  # noqa: PLR2004
        ):
            time.sleep(0.5)
            continue
        break
    failed = failures(steps)
    if not quiet:
        for step in steps:
            print(f"  {'OK  ' if step['ok'] else 'FAIL'} {step['name']} | {step['detail']}")  # noqa: T201
    print(json.dumps({"ok": not failed, "steps": steps}, ensure_ascii=False))  # noqa: T201
    return 0 if not failed else 1


if __name__ == "__main__":  # pragma: no cover - CLI 入口
    raise SystemExit(_main())
