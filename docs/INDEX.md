# docs 索引（INDEX）

> **用途**: 找「要什么读哪篇」。41 条 = 现行/设计/发布说明 14 篇（`docs/` 顶层，不含本索引）+ 已归档历史快照 26 篇（`docs/archive/`）+ 根 `README.md` 1 篇（2026-12-26 Wave 1 清理：删除过期的根目录 `analysis.md`——git 历史可恢复，26 篇历史快照移入 `docs/archive/`）。
> **判定规则**: 以文内日期/版本号与相互引用为准，不以文件名为准。「现行」= 仍描述当下；「历史快照」= 描述某个版本时点的状态；「被取代」= 有更新文档接替。
> 功能→代码→测试的映射见 [FEATURE_MAP.md](FEATURE_MAP.md)。

## 1. 现行权威源

| 文件 | 回答什么 | 注意 |
|---|---|---|
| `README.md`（根） | 产品现状 + 安装/升级说明 | 现状权威源；头部版本横幅以它为准 |
| `docs/FEATURE_MAP.md` | 共享词汇表 + 功能地图 + 测试/演练入口 | 2026-12-24 新建；改功能须同提交更新 |
| `docs/CHANGELOG.md` | 逐版本全史 | 最后一条 `### 8.x vN` = 当前版本（有测试守卫）；:7 横幅是 v5.3.5 拆分时快照 |
| `docs/ROUTER-CLIENT-ANALYSIS-2026-12-23.md` | 路由器客户端现状分析与升级建议 | 最新一期分析（基线客户端 1.4.64） |
| `docs/ROUTER-UI-AUTH-1.4.71.md` | 路由器界面授权模型：威胁模型、X-Real-IP 信任边界、版本戳、「米黄页面」定论 | 2026-12-25 增补；1.4.71/5.4.6 授权口径的现行权威源 |

## 2. 设计依据（历史文档但仍被引用）

| 文件 | 内容 | 被谁引用 |
|---|---|---|
| `docs/ROUTER-CLIENT-REDESIGN.md` | 能力协商/五级能力阶梯设计（2026-10-08） | `router_client.py:32` 语义出处 |
| `docs/ROUTER-ARCHITECTURE-1.4.61.md` | 心跳迁入 Go 的架构改造（2026-11-19） | 路由器 Go agent 架构背景 |
| `docs/RESEARCH.md` | 竞品与技术调研（2026-09-28） | **§1b 为 2026-12-24 更新**（Mistgate/Nova-Server/ForgePanel 核实与结论修订）；主体仍是 9 月快照 |
| `docs/PROTOCOL-UPSTREAM-RESEARCH-2026-11-15.md` | 上游源码级协议兼容研究 | REALITY/XHTTP 字段语义依据 |
| `docs/UPSTREAM-REFERENCE-2026-11-17.md` | 上游机制参照与适用性 | 性能/传输参数取舍依据 |
| `docs/UPSTREAM-PROTOCOL-2026-11-25.md` | 上游协议兼容性与发布验证（基线 2.17.1/1.4.63） | 内核升级兼容判断 |
| `docs/TECHNICAL-ANALYSIS-2026-11-17.md` | 技术分析与升级建议（基线 v2.15.3/1.4.59） | 升级路线依据 |

## 3. 发布说明（state 演进边界记录）

| 文件 | 版本 | 要点 |
|---|---|---|
| `docs/SECURITY-UPGRADE-2.23.0.md` | v2.23.0，state v8 | TOTP 2FA/会话可视化/订阅令牌轮换/安装 SHA-256 校验 |
| `docs/NETWORK-PERFORMANCE-2.24.0.md` | v2.24.0，state v9 | 内核低延迟调优/Hysteria 流控/链式多落地高可用/dae landing |
| `docs/TRANSPORT-ACCELERATION-2.25.0.md` | v2.25.0，state v10 | VLESS XHTTP 传输模式/XMUX/抗 DPI 填充/MPTCP |

## 4. 验收与排查报告（已归档至 `docs/archive/`）

| 文件 | 内容 | 判定 |
|---|---|---|
| `docs/archive/VALIDATION.md` | 逐版本验收日志 + 发布流程 | **部分过时**：止于 v5.1.0（2026-12-22）；:9/:22 称 check.yml「未推送」已不实 |
| `docs/archive/BUG_REPORT.md` | v2.12.17 首轮 BUG 排查原始记录 | **被取代**：:3-5 自称以 FIX_REPORT 为准，保留作排查轨迹 |
| `docs/archive/FIX_REPORT.md` | v2.12.17 修复执行报告（476 passed） | 历史快照（BUG_REPORT 的接替者） |
| `docs/archive/SECOND_PASS_REPORT.md` | v2.12.17 二轮排查（486 passed） | 历史快照 |
| `docs/archive/IMPROVEMENTS.md` | 交互体验优化（2026-10-30） | 历史快照 |
| `docs/archive/MAINTENANCE-2026-11-15.md` | 第一轮修复记录（v2.12.36/1.4.51） | 历史快照 |
| `docs/archive/REAL-KERNEL-ACCEPTANCE-2.15.2.md` | 真实内核与现场验证记录 | 历史快照 |

## 5. 界面与交互史（已归档至 `docs/archive/`）

| 文件 | 版本/日期 | 主题 |
|---|---|---|
| `docs/archive/UI-REDESIGN-3.0.0.md` | v3.0.0 | 设计系统 v4 / Bento 合成方案重构 |
| `docs/archive/UI-UPGRADE-2.13.0.md` | v2.13.0 / 客户端 1.4.51 | 五工作区 UI 首版 |
| `docs/archive/ROUTER-UI-1.4.52.md` | v2.13.2 / 路由器 1.4.52 | 连接场域配套界面 |
| `docs/archive/CONNECTION-FIELD-2.13.2.md` | 2026-11-15 | 连接图改路线检查入口 |
| `docs/archive/FIELD-ALIGNMENT-2.15.3.md` | 2026-11-16 | 路线检测图圆心定位（SVG 几何） |
| `docs/archive/AUTH-UI-2.13.9.md` | 2026-11-15 | 登录与初始化页设计 |
| `docs/archive/INTERACTION-REPAIRS-2.14.0.md` | 2026-11-16 | 12 项交互审计处理 |
| `docs/archive/INTERACTION-REPAIRS-2.15.0.md` | 2026-11-16 | 网络变更 90s 确认机制 |
| `docs/archive/INTERACTION-REPAIRS-2.15.1.md` | 2026-11-16 | 确认保护范围扩展 |
| `docs/archive/CLIENT-PROFILES-2.16.1.md` | 2026-11-17 | 设备页客户端卡片修复 |
| `docs/archive/LEAK-PROTECTION-2.17.1.md` | 2026-11-20 / 客户端 1.4.63 | AI 登录与网络防泄漏 |

## 6. 路由器客户端史（已归档至 `docs/archive/`）

| 文件 | 版本/日期 | 主题 |
|---|---|---|
| `docs/archive/LUCI-HOST-1.4.53.md` | 2026-11-15 | LuCI 内嵌主题桥接 |
| `docs/archive/LUCI-LEGACY-1.4.54.md` | 2026-11-15 | 旧 LuCI iframe 高度适配 |
| `docs/archive/PROXY-STATE-1.4.56.md` | 2026-11-15 | 代理组状态未知修复 |
| `docs/archive/TLS-LOGGING-1.4.58.md` | 2026-11-15 | curl 35 / 日志标签修复 |
| `docs/archive/ROUTER-ONBOARDING-1.4.62.md` | 2026-11-19 | 配对事务/内核续传/组件合包 |
| `docs/archive/CHAIN-REPAIRS-2.13.1.md` | 2026-11-15 | 链式代理 6 项修复 |
| `docs/archive/UPGRADE-2.16.0.md` | 2026-11-17 | 配置确认/模板传递（分流模板优先级出处:8） |

## 7. 协议审计（已归档至 `docs/archive/`）

| 文件 | 日期 | 主题 |
|---|---|---|
| `docs/archive/PROTOCOL-AUDIT-2026-11-15.md` | 2026-11-15 | 五协议兼容性与稳定性审计（REALITY 混合握手故障） |

## 8. 仓库外（工作区级审计轨迹，不入 git）

`/Users/eric/Desktop/sbpn/outputs/` 存放历次分析与执行记录（深度分析、REA 证据包、SSH 部署流程对照、产品总结与改进、Wave 0/1/2 执行记录等）。仓库内文档以本索引所列 41 条为准（根目录原 `analysis.md` 已于 2026-12-26 Wave 1 清理删除，如需查旧快照可从 git 历史恢复）。
