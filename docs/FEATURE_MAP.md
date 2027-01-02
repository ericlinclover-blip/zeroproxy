# ZeroProxy FEATURE_MAP

> **用途**: 共享词汇表 + 功能 → 代码 → 测试 → 演练的映射。改代码前先读这里；增删改功能时同一提交更新本文件。
> **基线**: 面板 v5.8.3 / 路由器客户端 1.4.73 / zpcore 1.4.5 / Mac 客户端 1.3.24 / Windows 客户端 1.0.16（2027-01-02 发布基线）。
> `install.sh` 与 CI 共用 Xray 26.11.9、Hysteria 2.14.2 钉版，显式 `latest` 选择仍保留。
> **维护规则**: 锚点写 `文件:行` 或 `文件 §符号`；行号会漂移，对不上时以符号名为准。标「未确认」的条目未经复核，引用前先验。
> 本文件由 Wave A（2026-12-24）建立，素材经 explorer 全仓实查 + 主笔复核缺口。

## 1. 共享词汇表

改任何一侧之前先确认双方说的是同一个词。

| 术语 | 权威定义 / 锚点 | 性质 |
|---|---|---|
| 节点 | `config/defaults.py:102`（节点元数据，id 与 `state["nodes"]` 的键一致）、`:237`（NODE_IDS 开关表） | 代码精确定义 |
| 订阅令牌 subscription_token | `config/defaults.py:318`；订阅 URL = `/sub/<token>`（`share_links.py:2143`）；轮换见 `security_routes.py:306` | 代码精确定义 |
| 设备 device | `devices.py:1`「客户端设备注册表 (路由器/手机/电脑)」；API `/api/devices/*`（`routes/clients.py:459+`） | 代码精确定义 |
| 设备凭据 | `device_credentials.py:1`「每设备数据面身份；兼容旧共享凭据」；路由器面 `/c/*` 用 Bearer 优先、`?k=` 仅作旧面板回退（`router_client.py:167`）；配对响应的 sub 链接不带 secret（1.4.70+，`routes/clients.py`），`agent.sh` 的 GET 亦 Bearer 优先、22 时回退 `?k=` | 代码精确定义 |
| 链式代理 chain | `chain.py:1`「链式代理 (中转 → 落地): 把两台服务器接成一条链的最短路径」；QUIC 内层 `chain_quic.py:1` | 代码精确定义 |
| 配对码 | 落地端生成、入口端粘贴即连（`views/chain.js:3`）；路由器装机用一次性配对码换设备凭据（`client/router-install.sh:9`）；`/api/devices/pair`（`routes/clients.py:165`）、`/c/pair`（`:1083`） | 代码精确定义 |
| 落地端 / 入口端 | `views/chain.js:1-4`；`routes/chain_routes.py:1`「落地端与入口条目」 | 代码精确定义 |
| WireGuard / AmneziaWG | `wireguard.py:1`「原生 UDP 节点，给官方 WireGuard 客户端直接连接」；AWG 混淆参数生成 `wireguard.py:301 generate_awg_params`（H1–H4/S1–S2/Jc/Jmin/Jmax）；兼容边界见 `docs/archive/VALIDATION.md:36-43` | 代码精确定义 |
| zpcore | `client/agent/main.go:1`「zpcore —— ZeroProxy 路由器本地控制面」；`:17-19` 明确不做的事 | 代码精确定义 |
| zpcore 制品分发链 | `client/agent/dist/`（六架构 .gz + SHA256SUMS，**有意入库**：install/upgrade 整仓 tarball 依赖）→ 面板 `agent_file()`（`router_client.py:2380`）→ `/c/agent/bin/<arch>`（`routes/clients.py:854`，可选件 404 回退固件界面）→ 路由器 `install_zpcore()`（`router-install.sh:2780`）。入库集合防增长钉：`test_dist_tracked_set_is_pinned`（test_runtime_scripts.py）。出 git 迁移方案待拍板（Wave B2 执行记录第 1 项） | 代码精确定义 |
| state 读-改-写 | `config/store.py:250` `mutate_state(fn)` —— 读-改-写的唯一入口：锁内 load → fn(state) → save，返回改后 state；fn 抛异常不落盘。常规写入点一律走它；剩下 3 个「调用方事务」helper（5 个写入点：`hysteria_config.write_hysteria_config` / `routes/common._reapply_job` ×2 / `routes/panel.setup` ×2）由 `test_state_writes_go_through_a_transaction`（test_state_robustness.py）白名单钉住 | 代码精确定义 |
| 私网 CIDR 名单（单一来源） | `cidrs.py` —— 三份名单四个消费方：`PREVIEW_LOCAL_NETS`（share_links 预览 `simulate_match`：GEOIP,LAN 展开 / ip_is_private 匹配 + `devices._UI_LAN_NETWORKS`）、`XRAY_PRIVATE_FALLBACK`（`xray_config.geo_rules` block-private 回退）、`DAE_DIP_FALLBACK`（`dae_config.render` geo=False 回退）。对账测试 `test_cidrs.py`（backend/tests）钉精确内容与集合关系 | 代码精确定义 |
| LuCI | 业界术语（OpenWrt Web 框架），仓库内无定义；使用处 `main.go:7`、`client/luci/cgi:214` | 业界用语 |
| 引导令牌 bootstrap token | `config/store.py:9-12`「优先级: 环境变量 ZP_BOOTSTRAP_TOKEN > $ZP_HOME/data/bootstrap_token」；`:37-40` 初始化成功即作废防重放；校验 `routes/panel.py:38-60` | 代码精确定义 |
| 分流模板 | `share_links.py:13`「同一 URL, `?rules=smart\|global\|direct`」；`:91` 四档 smart/precision/global/direct；优先级「设备独立模板 > 显式请求 > 面板全局模板」见 `docs/UPGRADE-2.16.0.md:8`；入口 `template_of`（`share_links.py:784`） | 代码精确定义 |
| 出口模式 exit_mode | `share_links.EXIT_MODES`：`entry` 通用与 AI 都走入口；`smart` 通用走入口、AI/流媒体走落地；`landing` 默认路径走默认链式落地。未指定时面板有默认出口则 landing，否则 smart。主力节点始终从入口出网。订阅 `?exit=`、设备 `exit_mode`、官方客户端设置共用这一套 | 代码精确定义 |
| GeoIP / GeoSite | `geodata.py:1`「数据管理与基于它的分流防护」；API `/api/geodata/*`（`routes/diagnostics.py:563-651`） | 代码精确定义 |
| 性能模式 dae | `dae_config.py:1`「性能模式 (eBPF / dae) 的数据面配置 —— dae 用的是它自己的一套配置语言」；统一代理组边界见 `README.md:5` | 代码精确定义 |
| MPTCP | `config/defaults.py:190`「Linux 6.x + Mihomo/sing-box 支持双网口/Wi-Fi+5G 并发与无感切换」；sysctl `install.sh:567` | 代码精确定义（注释级） |
| 端口跳跃 | `hysteria_config.py:4`「附录 C 方案 B: 启用时 listen 为逗号分隔的多端口字符串」；`:67`、`:125`；API `POST /api/hysteria/hopping`（`routes/system_routes.py:94`） | 代码精确定义 |
| 能力阶梯（五级） | `router_client.py:32`「1.3.0: 数据面…两级改成五级能力阶梯」；每级真做一次、结论写 `/etc/zeroproxy/caps`（`router-install.sh:1066`）；明细 tun→tproxy→REDIRECT→不接管（eBPF 只探不选）见 `docs/ROUTER-CLIENT-REDESIGN.md:201` | 代码精确定义 |
| 现场判据 live.sh | `client/runtime/live.sh:2`「数据面'现场'的唯一判据 (谁在接管/覆盖到哪)」；`:10-11`「判据一律是现场…不是 caps 里的意图——'永不撒谎'的那一半」 | 代码精确定义 |
| revert / 可证明还原 | CLI `revert`：停用 + 拆数据面 + 与装机前快照**逐条比对**（演练 `scripts/router_install_check.py:1439-1538`；对称拆除的成立条件 `client/runtime/tunfw.sh:64`） | 代码精确定义 |
| change_guard | `change_guard.py:1`「持久化、需显式确认的网络变更。状态锁下不调服务」；状态机视图 `views/change.js:6-10`；确认 API `/api/changes/{identity}/confirm`（`routes/panel.py:1202`） | 代码精确定义 |
| zp_ui cookie | `client/agent/serve.go:216`「给局域网里打开页面的浏览器种一份 zp_ui cookie —— '无感'写动作的凭据」；Set-Cookie 实现 `luci/cgi:87,164`；写动作须令牌或此 cookie（`router_client.py:189`，1.4.68 收紧）；1.4.71：代理型固件回环时信 X-Real-IP 只扩只读放行（`luci/cgi:97-111,235`），威胁模型与取舍见 `docs/ROUTER-UI-AUTH-1.4.71.md` | 代码精确定义 |
| X-ZP-Operation | 前端写请求头（`static/app/lib/api.js:24`；无此头的写无法逐项核对，`lib/jobs.js:189`）；后端消费 `routes/common.py:672`（读 `x-zp-operation` 头） | 代码精确定义 |
| 节点/服务状态 desired≠actual | 面板是唯一事实来源，期望态与实际态不一致时显示「同步中」（`views/clients.js:1-9`） | 代码精确定义 |
| AI 小核心 / HealthNet | `ai_core.py:1-3` 设计纪律（纯标准库、权重缺失/损坏静默禁用、只预测不执行）；权重 `zeroproxy/healthnet-weights.json`，`data/ai/` 运行时覆盖优先（`ai.py` `_weights_candidates`）；开关 `state["ai"]["enabled"]`（`config/defaults.py:315`，面板高级设置） | 代码精确定义 |
| ai.db | 独立 SQLite 库 `{home}/data/ai/ai.db`（WAL，`ai.py` `_connect`），不碰 state.db；表 `ai_telemetry`（19 列）+ `ai_client_telemetry` + `ai_prediction` + `ai_decision` + `ai_incident` + `ai_prediction_v2` + `ai_preference`（7 列，只记节点级采纳/拒绝）；90 天保留 + 200 万行封顶（`ai.py RETENTION_DAYS/ROW_CAP/_cleanup`） | 代码精确定义 |
| 观测状态 | `ai_observe.classify_observation`：`healthy` / `degraded` / `failed` / `unknown` / `disabled`；UDP/QUIC 无端侧样本记 `unknown`，禁止用 TCP 重传替代；缺失不填健康默认值 | 代码精确定义 |
| 影子预测 / 标签回填 | 每分钟写旧影子预测（`ai.py minute_cycle`）与 V2 预测（`ai_observe.cycle_update`）；15 分钟观察窗后回填；`GET /api/ai/shadow` 仍返回 AUC，但 `probability_calibrated=false` 且 `suggestion=null`；诊断卡 `GET /api/ai/diagnosis` | 代码精确定义 |
| Network Copilot 诊断卡 | 五要素：发生了什么 / 影响范围 / 证据 / 建议 / 结果与回滚；数据不足显示未知。用户可确认热切或暂不采纳。自动切换默认关闭，模型门要求事件级留出，当前 `model_gate_passed=false`。算法说明见 `docs/AI-ALGORITHM.md` | 代码精确定义 |

## 2. 功能地图

每行: 功能 | 用户入口 | 前端 | 后端 | 测试 | 演练/验证。测试与脚本名以实查为准。

### 2.1 服务端面板（backend/static + backend/zeroproxy）

| 功能 | 前端 | 后端 | 测试 | 演练/验证 |
|---|---|---|---|---|
| 初始化与登录（引导令牌、三输入、会话） | `views/setup.js` | `routes/panel.py`（/api/setup:7、/api/login:214）、`account.py`、`crypto.py`、`config/store.py` | `test_panel.py`、`test_security_upgrades.py`、`test_frontend_behavior.py`（引导令牌 URL 清理:295） | `scripts/auth_ui_check.cjs` |
| 仪表盘与巡检条 | `views/dashboard.js`、`views/triage.js` | `GET /api/dashboard`（panel.py:739）、triage 零额外 API | `test_ui_redesign.py`（main/dashboard/triage 接线:54,125） | `scripts/browser_check.cjs` |
| KPI 卡片差分渲染（setHtml 签名守卫） | `lib/dom.js`（setHtml:19）、`views/status.js`（renderKpis:249/renderLatSpark:353） | 纯前端；`lib/api.js` markDisconnected:90 共享同一缓存 | `test_ui_redesign.py`（test_kpi_diff_render_guard） | `scripts/kpi_diff_check.cjs`（MutationObserver 零重建 + 阳性对照） |
| 节点与协议（Xray/Hysteria2/共享 443） | `views/status.js` | `xray_config.py`、`hysteria_config.py`、`nginx_config.py`、`apply.py`（生成→真校验→重载闭环） | `test_panel.py`、`test_real_kernel_policy.py`、`test_hysteria_congestion.py`、`test_hardening_v540.py`、`test_reality_compatibility.py` | `scripts/verify.py`、`scripts/real_kernel_check.py`、CI 真内核门禁（check.yml:134 下载真实二进制） |
| dae 性能模式 | `views/traffic.js`（系统卡片） | `dae_config.py` | `test_network_performance.py`、`test_audit_fixes.py` | `scripts/router_install_check.py`（四档数据面一致性矩阵） |
| 订阅与分享（三格式、三档模板、三档出口、二维码） | `views/traffic.js`、`views/clients.js`、`views/dashboard.js`（订阅出口选择 / 设备页轮换） | `share_links.py`（模板:91、`EXIT_MODES`、simulate_match:367）、`GET /sub/{token}?exit=`（panel.py）、`POST /api/routing/preview`（:1253） | `test_routing_preview.py`、`test_client_profiles.py`、`test_leak_protection.py`、`test_exit_modes.py` | `scripts/clients_check.cjs`、`client_profiles_check.cjs` |
| 流量统计 | `views/traffic.js` | Xray Stats API（仅 127.0.0.1）、Hysteria 2 统计 API（v5.4.0 接入）、`subscription-userinfo` 头 | `test_hardening_v540.py`、`test_nginx_logging.py` | — |
| 链式代理 | `views/chain.js` | `chain.py`（默认出口 / fallback / 入口来源）、`chain_quic.py`、`xray_config.py`（主力入站不再改写；cascade 只改 `chain-exit`）、`share_links.py`（`exit_mode`：entry/smart/landing；自动选择只含入口节点）、`routes/chain_routes.py`（exit:21、entries:165、pair:430、probe:527） | `test_chain.py`、`test_exit_modes.py`、`test_chain_repairs.py`、`test_network_performance.py`、`test_panel.py` | `verify.py`（两台机器真跑一条链） |
| WireGuard / AWG | `views/wireguard.js` | `wireguard.py`、`routes/wireguard.py`（settings:147、peers CRUD:290-489、`/wg/one/{token}`:516） | `test_wireguard.py`、`test_guarded_network_mutations.py` | — |
| 设备与路由器客户端 | `views/clients.js`（官方 Mac/Windows 与第三方分列；设备卡片出口模式） | `devices.py`（`exit_mode`）、`device_credentials.py`、`device_installation.py`、`router_client.py`、`routes/clients.py`（pair、`/c/sub?exit=`、`/c/report` 的 `set_exit_mode`） | `test_devices.py`、`test_device_connection.py`、`test_router_onboarding.py`、`test_exit_modes.py` | 见 2.2 |
| 诊断与自愈 | `views/diag.js` | `routes/diagnostics.py`（diagnose:241、repair:290、probe:332、geodata/update:563）、`services.py`、`device_diagnostics.py` | `test_field_probe.py`、`test_interaction_audit.py` | `scripts/browser_check.cjs`、`field_ui_check.cjs` |
| 连接场域（逐跳检查） | `views/field.js`（connectionModel 纯模型:11） | `device_diagnostics.py`（一次性有界证据，不接受命令/探测目标） | `test_field_probe.py` | `scripts/field_model_check.mjs`、`field_ui_check.cjs` |
| AI 小核心 / Network Copilot | `views/field-ai.js`、`views/diag.js`（诊断卡 `renderAiDiagnosisCards`、确认切换、暂不采纳、影子卡、RouteNet 规则排序分、决策账本）、`views/traffic.js`（AI 开关）、`views/field.js` | `ai.py`、`ai_observe.py`、`ai_core.py`、`ai_brain.py`、`routes/ai.py`（`/api/ai/shadow` `/diagnosis` `/routenet` `/preference`）、`scripts/ai/*`、`docs/AI-ALGORITHM.md` | `test_ai.py`、`test_ai_v2.py` | 诊断页走异常→解释→确认或拒绝→测量→回滚；数据不足显示未知。真机 Mac/Windows/OpenWrt 验收仍待补 |
| 网络变更确认（change_guard） | `views/change.js`（pending_change 状态机:6-10） | `change_guard.py`、`/api/changes/{identity}/confirm`（panel.py:1202） | `test_guarded_network_mutations.py`、`test_completion_repairs.py` | `scripts/guarded_network_ui_check.cjs`、`completion_ui_check.cjs` |
| GeoIP 分流防护 | `views/traffic.js`（高级设置） | `geodata.py`（guard 自愈、多镜像、真机校验、原子替换）、`rule_analysis.py`（按订阅同一 first-match 顺序比较） | `test_panel.py`（geodata 可见性:2331） | `scripts/geo_slow_check.cjs` + `geo_slow_panel.py`（150s 慢速桩） |
| 安全（TOTP/会话/令牌轮换） | `views/panel.js` | `security_routes.py`（totp:132-223、sessions:250、subscription/rotate:306）、`totp.py` | `test_security_upgrades.py` | `scripts/auth_ui_check.cjs`、`audit_ui_check.cjs` |
| 备份与恢复 | `views/panel.js` | `routes/maintenance.py`（backup:89/139、restore:200）、AES-256-GCM 可选加密 | `test_panel.py`（state 权限:1419） | — |
| 审计日志 | `views/audit.js`（id 游标分页:1-8） | `config/audit.py:7-10`（单调递增 id、游标分页） | `test_audit_fixes.py`、`test_interaction_audit.py` | `scripts/audit_ui_check.cjs` |
| 程序更新与内核更新 | `views/update.js` | `update.py`（版本检查+触发 upgrade.sh+回读进度）、`core_update.py`（两个内置内核独立版本化） | `test_core_update.py`、`test_upgrade_performance.py` | `scripts/upgrade_sim.sh`（假机器+桩二进制） |
| 面板设置/域名/交接 | `views/panel.js` | `routes/system_routes.py`（domain:507 等 12 条）、`services.py`（certbot/自签） | `test_panel.py` | `scripts/browser_check.cjs` |
| 五工作区导航 | `views/workspace.js:6-12`（network/devices/routing/diagnostics/maintenance） | — | `test_ui_redesign.py` | — |
| CLI 终端兜底 `z` | — | `cli.py`（面板进不去时的备选路；totp-reset 等） | `test_security_upgrades.py`（cli import:24） | — |

### 2.2 路由器端（backend/zeroproxy/client/）

关系一句话：**面板（`router_client.py` 渲染模板）→ 一行命令（`/c/{配对码}`）→ `router-install.sh` 装机（配对换凭据 → 装 mihomo → 落 config/init/agent/CLI → 自检，router-install.sh:2-14）→ 运行时 `agent.sh` 配置协调、`zpcore`（`agent/main.go:1`）本地控制面（起 HTTP 服务替代固件 Web 服务器、保持 cgi 契约，main.go:12-19）、`exchange.go:3-4` 有界并发心跳、`luci/cgi:2-8` 页面+JSON 接口、`live.sh:2-11` 现场唯一判据。**

| 组件 | 锚点 | 测试 |
|---|---|---|
| router-install.sh（装机） | `client/router-install.sh`（SCRIPT_VERSION 由 `router_client.py:193` 渲染 `__ZP_CLIENT_VERSION__`） | `test_runtime_scripts.py`、`test_router_onboarding.py` |
| zpcore（Go 控制面） | `client/agent/main.go`（agentVersion 构建期注入，唯一来源 `router_client.py:2359 AGENT_VERSION`）、`serve.go`（zp_ui cookie:213）、`exchange.go` | go test（CI router job）、`test_devices.py:1791`（单源守卫） |
| runtime 脚本 | `client/runtime/`（agent.sh、cli、perf.sh、live.sh、tunfw.sh 等 12 个） | `test_runtime_scripts.py`、`test_tls_log_regressions.py`、`test_upgrade_performance.py`、`test_router_proxy_contract.py` |
| LuCI 界面 | `client/luci/`（cgi、app.js 等 7 个文件） | `test_router_proxy_contract.py:77-112`、`test_router_onboarding.py` |
| 安装演练 | `scripts/router_install_check.py`（真 shell 跑安装脚本，四类机器/本机覆盖/revert 比对/zpcore 真跑/四档数据面矩阵；214 项） | CI drill job（check.yml:243-267，硬门禁） |

### 2.3 macOS 客户端（macos/）

| 组件 | 锚点 | 测试 |
|---|---|---|
| 主程序 | `Sources/ZeroProxyMac/`（ConnectionController、SystemProxyManager、SingBoxEngine、PanelClient、UI/） | `test_mac_client.py`（版本一致守卫:263-276、心跳/最新:231-249）；`Tests/ZeroProxyMacTests/AppModelsTests.swift`（XCTest 46 例：ZPM1/deep link/配置档三路径解析、ByteFormatter 档位、遥测曲线单调性、DeviceCredential 钥匙串键名钉、wire 枚举 rawValue） |
| 构建 | `scripts/build-macos-app.sh`（swift build + codesign + dmg；版本从 Swift 源读） | CI swift job（swift test，兼守零错误编译；testTarget 不进默认 build） |
| 分发 | 面板一键下载 `.dmg`（`__mac_app_version__` = `backend/zeroproxy/__init__.py:7`） | `test_mac_client.py:244,249` |

### 2.4 原生安卓客户端（android/）

| 组件 | 锚点 | 测试 |
|---|---|---|
| 内环与骨架 | `android/FEATURE_MAP.md`、`android/check.sh`、`android/check.js`、`android/app/` | `./android/check.sh offline` / `online` / `build`；当前骨架已构建成功 |
| phone Android 分流配置 | 后端 `routes/clients.py §_client_subscription`、`share_links.py §singbox_mobile_profile` | `backend/tests/test_client_profiles.py`：phone + Android 返回 mobile TUN profile，桌面分支保留 |
| 原生 APK 与面板卡片 | `android/app/`、`backend/static/app/views/clients.js`、`backend/zeroproxy/routes/clients.py` | `test_android_panel_card.py`、`test_android_client.py`、i18n 守卫；面板截图待终验 |
| CI 与 Release asset | `.github/workflows/check.yml`、`scripts/release.py` | CI android job，待实现 |

## 3. 版本与发布锚点

**单一来源: 仓库根 `version.json`**（panel / mac_app / windows_app / android_app / client_script / agent 六键）。
同步: `python3 scripts/sync_versions.py --write`；校验: `--check`（不一致非 0 退出），
由 `backend/tests/test_version_sources.py` 纳入 CI 门禁。发布入口
`scripts/bump_version.py` 已改为「改 version.json → 同步全部锚点 → 重建 SHA256SUMS」。
单独改 Mac / 客户端 / zpcore 版本: 编辑 version.json 对应键 → `sync_versions.py --write`。

| 锚点 | 位置 | 由 version.json 同步 | 守卫 |
|---|---|---|---|
| 面板版本 `__version__` | `backend/zeroproxy/__init__.py` | ✓ panel | test_version_sources + CHANGELOG 对账（test_devices.py） |
| Mac 版本 `__mac_app_version__` | `__init__.py` | ✓ mac_app | test_version_sources + test_mac_client.py（双守卫） |
| Android 版本 `__android_app_version__` | `__init__.py` / `android/app/build.gradle.kts` | ✓ android_app | test_version_sources |
| Swift `appVersion` | `ConnectionController.swift:8` | ✓ mac_app | 同上 |
| `SCRIPT_VERSION` | `router_client.py:193` | ✓ client_script | test_version_sources（新增守卫） |
| `AGENT_VERSION` 默认值 | `router_client.py:2359`（env 可覆盖） | ✓ agent | test_version_sources + test_devices.py（main.go 必须 `var agentVersion = "dev"`、构建注入） |
| README 横幅版本号 | `README.md:3` | ✓ 仅版本号 token；**描述文案人写** | test_version_sources（新增守卫；文案脱节时 --check 不会红，靠发布清单提醒） |
| CHANGELOG 最后一条 `### 8.x` | `docs/CHANGELOG.md` | ✗ 人写 | test_devices.py（最后条目 == `__version__`，含客户端联动条款） |
| CHANGELOG 横幅 | `docs/CHANGELOG.md:7` | ✗（v5.3.5 拆分时快照，已加注明） | 无 |
| `XRAY_PINNED / HYSTERIA_PINNED` | `install.sh`（env 可覆盖，默认 Xray 26.11.9 / Hysteria 2.14.2） | ✗ 刻意 | `test_kernel_version_sources.py`；CI 从同一脚本读取，与面板版本语义解耦 |
| `PINNED_PERF/CORE_VERSION` + `PINNED_SHA256` | `router_client.py:587-588,515`（mihomo v1.19.34 / dae v2.1.1 摘要表） | ✗ 刻意 | `verify_asset` 一致性检查（router_client.py:593-599） |
| main.go `agentVersion` | `client/agent/main.go:34` | ✗ 设计为 "dev" | 构建期注入（test_devices.py 守卫） |
| SHA256SUMS | 仓库根（`scripts/gen_sha256sums.sh` 生成；范围不含 docs/） | bump 时重建 | test_second_pass + CI lint |
| 发布流程 | `scripts/bump_version.py` / `scripts/release.py`（推 main→tag→CI 绿→线上可见） | — | CI lint 覆盖三脚本 ruff（check.yml:163） |

内核钉版与 main.go 不并入 version.json 的原因: 它们语义是「跟踪上游发布」与「构建期注入」，
与面板自身版本号不同类，且各自已有独立一致性守卫；并入反而让 shell/Go 侧多一个 JSON 解析依赖。

## 4. 目录职责速查

```
zeroproxy/
├── install.sh / upgrade.sh / uninstall.sh / dev.sh   # 装机/升级/卸载/开发（9,452 行 shell 的主体）
├── README.md                # 产品现状 + 安装/升级说明（现状权威源）
├── version.json             # 版本锚点单一来源（Wave A 第 3 项新增）
├── docs/                    # 41 篇：INDEX.md 为索引，FEATURE_MAP.md 为本文件
├── backend/
│   ├── zeroproxy/           # FastAPI 面板（24,752 行）：main/config/routes/apply/services/
│   │                        #   xray_config/hysteria_config/dae_config/nginx_config/wireguard/
│   │                        #   geodata/share_links/chain/chain_quic/router_client/devices/...
│   │   └── client/          # 路由器端：router-install.sh、agent/(Go zpcore)、runtime/、luci/
│   ├── static/              # 零构建前端（JS 17,286 行 / CSS 3,144 行）：app/{lib,views,style}
│   ├── tests/               # pytest（1119 passed + 17 skipped，2027-01-02 实测）
│   └── requirements*.lock   # 运行时/开发依赖锁（CI 有漂移检查）
├── macos/                   # Swift 客户端（Sources 5,564 行 + Tests 481 行 XCTest）+ dist/ 制品
├── android/                 # Kotlin + VpnService + libbox；内环检查与最小构建骨架已落地
├── scripts/                 # 27 个：发布(bump/release/gen_sha256sums)、演练(router_install_check/
│                            #   upgrade_sim/verify/real_kernel_check)、浏览器验收(*.cjs)、构建(build-*)
├── systemd/                 # 服务单元（zeroproxy/hysteria2/xray/wg-userspace）
└── .github/workflows/check.yml  # CI：changes 分区门控 + python(3.10/3.12+真内核)/lint/router/shell/drill/swift/windows-test/windows-package
```

## 5. 测试与演练入口（怎么验）

```bash
# 内环（本地全绿基线：1119 passed + 17 skipped，2027-01-02 实测）
.venv/bin/pytest backend/tests -q
.venv/bin/ruff check backend/zeroproxy backend/tests scripts/bump_version.py scripts/release.py scripts/sync_versions.py
.venv/bin/mypy backend/zeroproxy/
(cd backend/zeroproxy/client/agent && go test ./...)
shellcheck -S warning install.sh upgrade.sh uninstall.sh dev.sh \
  backend/zeroproxy/client/luci/cgi backend/zeroproxy/client/router-install.sh \
  backend/zeroproxy/client/runtime/*.sh

# 演练/二线验收（手工，CI 只跑 drill）
python3 scripts/router_install_check.py     # 路由器安装端到端演练（214 项）
bash scripts/upgrade_sim.sh                 # 升级模拟（假机器+桩二进制）
python3 scripts/verify.py                   # 真实内核端到端（需 ZP_XRAY_BIN/ZP_HYSTERIA2_BIN）
python3 scripts/real_kernel_check.py        # 真实内核验收（缺二进制拒绝跳过）
node scripts/browser_check.cjs              # 真 Chromium 全流程 + 截图留证（其余 *.cjs 同理）

# 发布（唯一入口）
python3 scripts/bump_version.py patch       # 升面板版本 + 同步全部锚点 + 重建 SHA256SUMS
python3 scripts/release.py                  # 体检→推 main→tag→等 CI 绿→等线上可见
```

CI job 对照（`.github/workflows/check.yml`，2026-12-26 发版链路加速批起）：push/PR 下由 `changes` job（dorny/paths-filter）按路径分区门控——python（pytest，py3.10/3.12，真实 xray/hysteria 二进制）、lint（ruff+mypy+lock 漂移）、router（go test + node --check 全部前端 JS）、shell（shellcheck）、drill（router_install_check.py，**硬门禁**）、swift（macos-latest swift test，兼编译主程序）、windows-test/windows-package（Tauri cargo test / 未签名 NSIS，两 job 并行）。workflow 自改动命中 ci 锚 → 全 job 跑；workflow_dispatch = Windows 迭代通道（只跑两 windows job）不变。缓存：python/lint/drill pip、router/drill GOCACHE、shell apt、swift SPM .build、windows rust-cache + tauri-cli 二进制。swift 排队降级规则（macOS runner 容量，0 step cancelled）留痕于 check.yml 文件头。

## 6. 已知文档陈旧点（引用前先看这里）

| 位置 | 陈旧内容 | 现状 |
|---|---|---|
| `docs/archive/VALIDATION.md` | 验收日志止于 v5.1.0（2026-12-22）；:9/:22 称 check.yml「未推送」 | 历史快照；现行验证入口见本文件 §5 |
| `docs/CHANGELOG.md:7` | 横幅 v5.3.5 | 拆分时快照；**原文已注明**（Wave A 第 3 项）；现行版本以 README 横幅与 `__version__` 为准 |
| `README.md:3` | 横幅 v5.4.0（漂移） | **已修**（现为 v5.8.2；版本号由 version.json 单源 + test_version_sources 守卫） |
| `README.md:106`（原 :97） | 「887 通过 + 16 skip (2026-12-22)」 | **已修**（1119 通过 + 17 skip，2027-01-02 全量实测；用例数仍以脚本自身输出为准） |
| `README.md:103,331`（原 :94/:322） | PBKDF2「12 万轮」 | **已修**（60 万轮 + 存量 rehash / 3 段旧格式钉死 12 万历史的准确说明；依据 `crypto.py:104/108`） |
| `docs/RESEARCH.md` 主体 | 2026-09-28 竞品快照 | §1b（2026-12-24）已修订结论先行 |
| 仓库外 `../outputs/` | 深度分析、REA 证据包、产品总结与改进、Wave A 执行记录 | 工作区级审计轨迹，不入 git 仓库 |
