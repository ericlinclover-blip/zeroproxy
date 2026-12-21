# ZeroProxy v2.25.0 传输层与全端加速升级说明

发布日期：2026-12-21  
版本：面板 **v2.25.0** · 状态模型 **state.json v10**

## 1. 核心目标

继 v2.24.0 完成 VPS 内核协议栈、Hysteria 2 QUIC/Salamander、链式多落地高可用与路由器 `dae` 多策略组改造后，v2.25.0 重点打通 **XHTTP 连接池与抗包长指纹**、**桌面/手机 Clash 与 sing-box 客户端订阅加速**、**可选多路径 TCP (MPTCP)** 以及 **内核调优实时可视化**。

## 2. 详细改动

### 2.1 XHTTP 传输模式 + XMUX 连接池 + 抗 DPI 随机填充
- 状态模型 `state.xhttp` 扩展 `xmux`（`off` | `balanced` | `aggressive`，默认 `off` 保证老客户端零兼容风险）与 `padding`（布尔值，默认 `False`）。
- **Xray 服务端（`xray_config.py`）**：`xhttpSettings.mode` 支持 `auto` / `packet-up` / `stream-up` / `stream-one`；开启 `padding` 后自动下发 `xPaddingBytes: "100-1000"`。
- **全格式客户端订阅（`share_links.py`）**：
  - `vless://` 链接按 XTLS 规范拼装 `&extra=<url-encoded JSON>`（含 `xPaddingBytes` 与 `xmux` 预设，兼容 Xray / v2rayN / Shadowrocket / Hiddify）；
  - Clash/Mihomo `xhttp-opts` 自动输出 `x-padding-bytes` 与 `reuse-settings`（`max-concurrency`、`c-max-reuse-times`、`h-max-request-times`、`h-max-reusable-secs`），在降低短连接握手开销的同时定期平滑轮换底层 HTTP 连接，防止单连接被限速。

### 2.2 桌面/手机 Clash 与 sing-box 订阅全面提速
- **桌面/手机 Clash (Mihomo)**：补齐此前仅在路由器配置中开启的关键优化项——`tcp-concurrent: true`（并发建连）、`unified-delay: true`（真实握手延迟测速）、`global-client-fingerprint: chrome`、`keep-alive-interval: 30`、`keep-alive-idle: 15`、`profile.store-selected/store-fake-ip` 及 HTTP/TLS/QUIC `sniffer`（保留 Apple Push / Mijia Cloud 豁免）。
- **sing-box**：将 `urltest` 自动选路组的探测间隔从 `5m` 提速至 `1m`，并补充 `tolerance: 50` 与 `idle_timeout: 30m`，故障切节点速度提升 5 倍且不因微抖动反复跳变。

### 2.3 多路径 TCP (MPTCP) 全栈开关与内核调优可见性
- 新增全局 `state.mptcp`（默认 `False`），经 90 秒确认回滚保护；开启后同步写入：
  - Xray 服务端入站/出站 `sockopt.tcpMptcp: true`；
  - Clash/Mihomo 所有 TCP 类代理节点 `mptcp: true`（不污染 UDP Hysteria 2）；
  - sing-box 所有 TCP 类出站 `tcp_multi_path: true`；
  - `install.sh` 与 `upgrade.sh` 在 Linux 内核支持 `/proc/sys/net/mptcp/enabled` 时自动开启 `net.mptcp.enabled=1`。
- 面板「系统」卡片直接展示 VPS 实时拥塞控制算法（`BBR` / `BBR3`）及低延迟防膨胀参数是否已生效。

## 3. 验证记录

- 专项测试 `backend/tests/test_network_performance.py` 扩展覆盖 XHTTP mode/XMUX/padding、Clash 桌面/手机加速项、sing-box 1m/50ms urltest、MPTCP 三端生成与 90s 回滚、`state.json` v9→v10 迁移。
- 全量 `pytest backend/tests`、`go test ./...`、前端 JS/HTML/CSP 检查、`scripts/upgrade_sim.sh` 与 `SHA256SUMS` 同步通过。
