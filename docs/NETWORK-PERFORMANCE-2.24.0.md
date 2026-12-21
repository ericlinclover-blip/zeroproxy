# ZeroProxy v2.24.0 网络速度与稳定性全栈升级说明

发布日期：2026-12-21  
版本：面板 **v2.24.0** · 状态模型 **state.json v9**

## 1. 升级背景与技术选型

围绕跨洋高 BDP（带宽延迟积）吞吐、AI/网页交互尾延迟（p99）、晚高峰运营商 UDP/QUIC QoS 限速、链式多落地高可用以及 OpenWrt eBPF 性能模式分流完整性五个真实瓶颈，v2.24.0 落地了零外部依赖、全客户端兼容的五项核心升级。

## 2. 详细改动

### 2.1 Linux 内核低延迟与抗缓冲膨胀调优（`install.sh` / `upgrade.sh` / `services.py`）
- `/etc/sysctl.d/99-zeroproxy.conf` 新增并自动生效（新装与在线升级均同步刷新）：
  - `net.ipv4.tcp_slow_start_after_idle = 0`：消除长连接空闲后被打回慢启动的延迟尖峰，显著优化 AI 流式输出与网页突发请求体感；
  - `net.ipv4.tcp_notsent_lowat = 16384`：收紧未发送发送缓冲水位，避免大文件下载挤爆队列导致 HTTP/2、XHTTP、WS 多路复用交互卡顿；
  - `net.core.rmem_default = 262144`、`net.core.wmem_default = 262144`、`net.core.netdev_max_backlog = 16384`、`net.core.somaxconn = 8192`：减少 QUIC / WireGuard / 高并发建联时的突发丢包；
  - 自动探测 `/proc/sys/net/ipv4/tcp_available_congestion_control`：内核原生提供 `bbr3` 时自动启用 `bbr3`，否则使用官方主线 `bbr`（绝不擅自替换第三方内核）。
- `services.server_info()` 在 Linux 环境下采集只读内核网络参数（`tcp_cc`、`tcp_slow_start_after_idle`、`tcp_notsent_lowat`）。

### 2.2 Hysteria 2 QUIC 大窗口调优与 Salamander 混淆（`hysteria_config.py` / `chain_quic.py` / `share_links.py`）
- **2:5 流控窗口**：主 Hysteria 2 入站与链式 QUIC 内层（服务端与本地客户端）统一显式配置 `quic` 流控窗口（`initStreamReceiveWindow: 8MB / maxStreamReceiveWindow: 25.6MB`、`initConnReceiveWindow: 20MB / maxConnReceiveWindow: 64MB`、`disablePathMTUDiscovery: false`），链式 QUIC 客户端额外启用 `fastOpen: true` 与 `keepAlivePeriod: 15s`。
- **Salamander UDP 混淆**：新增 `state.hysteria_obfs`（默认关闭，开启自动生成高强度随机混淆口令），走 90 秒受保护变更确认与自动回滚流程；同步写入服务端 YAML（`obfs.type: salamander`）、`hysteria2://` 标准 URI（`obfs=salamander&obfs-password=...`）、Clash/Mihomo YAML（`obfs` + `obfs-password`）及 sing-box JSON（`obfs: {type, password}`），并纳入 `configuration_revision` 与路由器 `config_rev`。

### 2.3 链式代理服务端多落地高可用（`xray_config.py`）
- 新增 `state.chain.failover`（`off` | `leastPing` | `leastLoad`），受 90 秒确认回滚协议保护。
- 当存在 ≥ 2 条启用中的链式落地且已设置默认出口时，Xray 配置自动注入顶层 `observatory`（每 30 秒并发探测 `chain-out-` 前缀的所有落地出站）与 `routing.balancers`（`tag: chain-balancer`、`fallbackTag` 指向默认出口），主落地抖动或宕机时服务端自动无感切流。

### 2.4 路由器 eBPF 性能模式（`dae`）多策略组精细分流（`dae_config.py`）
- 当启用节点中包含链式落地节点（`chain-*`）时，`dae` 配置自动生成独立的 `landing` 节点组（`filter: name(...)` + `policy: min_moving_avg`）。
- 自定义 `landing` / `ai` / `streaming` 规则，以及 `smart` / `precision` 模板下的内置 `AI_DOMAINS` 与 `STREAMING_DOMAINS` 均路由至 `landing` 组，不再被迫降级为单一 `proxy` 组；未接入链式落地时平滑保持统一 `proxy` 组，不产生空过滤器。

## 3. 验证记录

- 新增专项回归测试 `backend/tests/test_network_performance.py`
- 同步校验 `SHA256SUMS`、Python 3.10 语法下限、前端 JS/HTML/CSP、Go 控制面测试、`scripts/upgrade_sim.sh` 及全量 `pytest backend/tests`。
