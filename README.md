# ZeroProxy

当前面板版本：**v5.0.0**。**官方级 Liquid Glass WebGL2 DOM 折射畸变光波 + 顶栏操作区交互层级重构**：完整移植 `liquidglass.onemorethink.dev` 官方同源 **WebGL2 Distortion Waves (`sweepPage`)** 引擎（零外部构建/React 依赖，严格兼容零 `unsafe-inline` CSP）——切换昼夜主题时实时捕捉双主题真实页面纹理，通过 WebGL2 光学透镜着色器实现**真实 DOM 弯曲吸入、三通道棱镜色散、OKLab 光谱波前与星点粒子微光**，彻底消除旧版视口缩放露边问题；同步全面重构顶部操作区布局与交互层级，将原先平铺无层次的一体胶囊拆分为**「快捷指令 `⌘K`」→「蓝色主按钮 · 节点测速」→「次级磨砂图标组 · 诊断 / 应用配置 / 更新」→「物理隔离危险操作 · 退出」**，误触率清零且桌面/移动端一目了然。

上一版（v3.4.0 / v3.3.0 / v3.2.0）：受 Apple Liquid Glass 启发打造悬浮液态玻璃胶囊导航舱（居中 5-Tab 弹簧滑行拉伸玻璃透镜）、`1460px` 建筑感细线舞台框架、原生交互物理引擎 [`glass.js`](backend/static/app/lib/glass.js)（3D 玻璃微倾与镜面焦散高光、磁吸回弹、液滴形变开关、点击液态涟漪、KPI 光学滚动跳字、工作区景深拉焦入场）、对称 2×2 面板设置与 6+6 等高诊断 Bento 布局、iOS 26 悬浮液态玻璃底部导航栏。详见 [控制台重构说明](docs/UI-REDESIGN-3.0.0.md)。

上一版（v2.25.0）：全面解放 **VLESS XHTTP** 的传输模式切换（`auto` / `packet-up` / `stream-up` / `stream-one`）、**XMUX 智能连接池**（`balanced` / `aggressive`，同步输出 XTLS `extra.xmux` 与 Mihomo `xhttp-opts.reuse-settings`）及 **100–1000B 抗 DPI 随机填充**；为桌面/手机 **Clash (Mihomo)** 订阅补齐并发建连（`tcp-concurrent`）、真实握手测速（`unified-delay`）、`keep-alive-idle` 与 SNI 嗅探，并将 **sing-box** 节点健康探测周期从 5 分钟提速 5 倍至 1 分钟（带 50ms 防抖阈值）；新增可选 **多路径 TCP (MPTCP)** 全栈开关，并在「系统」卡片直接展示 VPS 内核实时拥塞控制与低延迟调优状态。详见 [传输层与全端加速升级](docs/TRANSPORT-ACCELERATION-2.25.0.md)。

上一版（v2.24.0）：VPS 内核补齐低延迟防缓冲膨胀参数（`tcp_slow_start_after_idle=0`、`tcp_notsent_lowat=16384`、`netdev_max_backlog=16384`、`somaxconn=8192`、256KB UDP 默认缓冲与 BBRv3 自动探测）；Hysteria 2 与链式 QUIC 内层全面开启 2:5 大流控窗口、PMTU 探测与可选 **Salamander UDP 混淆**；链式代理新增服务端多落地高可用（Xray `observatory` + `balancer`）；路由器 eBPF 性能模式（`dae`）启用独立 `landing` 策略组。详见 [网络速度与稳定性升级](docs/NETWORK-PERFORMANCE-2.24.0.md)。

上一版（v2.23.0）：新增管理员 RFC 6238 **TOTP 两步验证（2FA）与 8 组一次性恢复码**（支持服务器终端 `z totp-reset` 紧急恢复）、**在线登录会话可视化与单会话精确踢出**、**主订阅令牌一键轮换**（不中断已接入路由器），并升级 `install.sh` 首次安装 Xray / Hysteria 2 的**官方 GitHub Release API SHA-256 自动校验**与 `HyNetworks/hysteria` 仓库迁移（支持 `ZP_DIRECT=1` 优先直连）。

上一版修复（v2.22.1）：修复新 VPS 首次申请证书时 Certbot 工作目录和日志目录缺失的问题。路由器架构改造（v2.17.0）：**客户端 v1.4.62 / zpcore v1.4.0**，新增有界并发心跳、逐面板控制意图缓存和独立状态时效；新增安装接入可恢复配对、内核续传、组件合包和安装进度确认。详见 [安装接入改造](docs/ROUTER-ONBOARDING-1.4.62.md) 与 [架构审查、实现与迁移边界](docs/ROUTER-ARCHITECTURE-1.4.61.md)。

上一版客户端交互修复：修复设备页手机／电脑卡片操作溢出，完善键盘切换、复制和下载反馈，并为 Android sing-box 提供独立 VPN 配置。此次升级面板即可，详见 [客户端交互修复与验收](docs/CLIENT-PROFILES-2.16.1.md)。

AWG 混淆开启时，同一接口使用 AWG 客户端配置；标准 WireGuard/GL.iNet 兼容设备需先关闭服务端混淆。dae 性能模式使用统一代理组，独立 AI/流媒体/落地选组请使用标准模式。测试入口与真实环境验证边界见 [验证与发布](docs/VALIDATION.md)。

> **0 配置, 1 行部署** 的智能科学上网代理面板。
> 不需要懂 Linux, 不写配置文件, 不手动申请 SSL, 不需要客户端折腾。

一条命令从空服务器到可用节点:

```bash
curl -fsSL https://raw.githubusercontent.com/ericlinclover-blip/zeroproxy/main/install.sh | bash
```

部署前可在服务器上运行只读预检：

```bash
sudo bash install.sh --preflight
```

预检列出各端口的协议、用途、回环或公网范围、监听进程和主机防火墙状态。云安全组需在云平台单独确认。

网络受限时可用镜像源 (内容相同), 或指定分支 / 版本:

```bash
# 自建反代 (运营方自己的, 国内最稳; 把原始地址整个拼在后面)
curl -fsSL https://github.i3.pub/https://raw.githubusercontent.com/ericlinclover-blip/zeroproxy/main/install.sh | bash

# jsDelivr 镜像 (备用)
curl -fsSL https://cdn.jsdelivr.net/gh/ericlinclover-blip/zeroproxy@main/install.sh | bash

# 指定版本或分支, 或改用 fork / 自建镜像
ZP_REF=v2.2 bash -c "$(curl -fsSL https://raw.githubusercontent.com/ericlinclover-blip/zeroproxy/main/install.sh)"
ZP_REPO=your-name/zeroproxy ZP_REF=main bash -c "$(curl -fsSL https://raw.githubusercontent.com/your-name/zeroproxy/main/install.sh)"
```

已经 clone 了仓库的话, 直接跑本地脚本即可 (会自动走「本地代码目录」路径, 不再下载仓库):

```bash
sudo bash install.sh
```

终端会输出形如 `http://<服务器IP>/?token=xxxx` 的初始化页地址 (80 端口明文 HTTP ——
打开就是初始化页, **没有证书警告**, 也不需要额外放行端口; 面板同时挂在
`https://<服务器IP>:8899` 上, 那是自签证书, 80 被占/被拦时用它, 浏览器会提示一次
"不安全") → 填 **域名 / 用户名 / 密码** 三个信息 → 点「一键生成」→ 得到 5 个节点、
三种格式的订阅链接与二维码。之后改用 `https://<你的域名>/panel/`, 走标准 443 与
**Let's Encrypt 真实可信证书**, 不需要额外放行 8899 (见 8.108)。

### 升级 (已经部署过)

面板右上角有「程序更新 → 一键更新」(先弹确认框列出会做什么, 升级中逐步显示进度与已用时间,
结束给出成功 / 失败结论并提示重新加载面板, 见 8.2); 命令行等价的一条命令:

```bash
curl -fsSL https://raw.githubusercontent.com/ericlinclover-blip/zeroproxy/main/upgrade.sh | bash
# 受限网络 (国内面板) 上换成自建反代:
curl -fsSL https://github.i3.pub/https://raw.githubusercontent.com/ericlinclover-blip/zeroproxy/main/upgrade.sh | bash
```

升级只替换程序代码, `data/state.json`(密钥 / 口令 / 订阅令牌 / 节点开关) 原样保留,
订阅地址不变, 客户端不用重新导入。

---

## 1. 能力总览

| 能力 | 说明 |
|---|---|
| **一条命令部署** | `install.sh` 自动完成 BBR、依赖、Xray/Hysteria 2 二进制、venv、nginx 引导配置、systemd、防火墙 |
| **一键更新** | 面板「程序更新」按钮, 或服务器上 `upgrade.sh` 一条命令: 自动备份代码与 `state.json` → 替换 → 按现有 `state.json` 重新落地配置 → 失败自动回滚; 面板内更新由 systemd 瞬时单元托管, 面板自身重启不会打断升级 |
| **配置落地可验证** | 每次应用配置都用真实二进制校验 (`xray -test` / `nginx -t`) 并**复查端口是否真的在监听**; 任一步失败会在面板顶部标红, 不再出现「服务全绿但节点全不通」 |
| **5 个订阅节点 + 原生 WireGuard** | VLESS Reality (TCP+Vision)、VLESS XHTTP Reality、VLESS WebSocket、Trojan TLS、Hysteria 2 (QUIC+端口跳跃); 另有一个独立的 WireGuard `wg0` 入站 (官方客户端 `.conf` / 二维码) |
| **原生 WireGuard** | 官方 iOS / Android / Windows / macOS 客户端直接连接: 面板生成标准 `.conf` 与二维码, 每台设备独立密钥 + PSK, 支持启用/停用/改名/轮换/删除、到期自动回收、一次性下载链接、握手与上下行实时统计、可选 IPv6 隧道。配置变更走 `wg syncconf` 增量同步, 不会踢掉在线设备; 独立 `wg0` 接口 + nftables/iptables NAT, 与 Xray / Hysteria 2 互不影响。内核不可用时自动回退到 `wireguard-go` 用户态 (容器需 `/dev/net/tun`), 也支持强制指定运行方式 |
| **链式代理 (中转 → 落地)** | 两台机器各装一份本面板, 在面板里用一行**配对码**把它们接成一条链: 近的机器做入口 (延迟低), 远的机器做落地 (出口 IP 换成它)。对客户端只是「订阅里多了一个普通节点」——不用手写 Clash relay / sing-box detour, 手机也能用; 落地凭据是**独立 UUID + 独立端口**, 可单独轮换 / 吊销, 不影响自己的订阅 |
| **客户端 (路由器全自动)** | 面板「客户端」页生成一行命令, 在路由器终端粘一次: 自动配对 → 装 mihomo 静态内核 → **按能力阶梯探测并落地数据面** → 自检。此后这台路由器下的**所有设备** (手机/电脑/电视) 自动走分流代理, 不用每台各装客户端; 面板上一个总开关控制全屋, 开关颜色取自**设备回报的真实状态** (不是前端点一下就变绿), 并标出**真的接管到哪** (TUN / tproxy / 仅局域网 TCP / 未接管)。每台设备独立凭据, 可单独改名 / 换分流模板 / 吊销。**内核与分流数据库 (GeoIP/GeoSite) 都由面板分发** —— 装机时路由器还没有代理可用, 整条链路只访问面板一个地址, 不需要它能连 GitHub |
| **五级数据面阶梯** | `tun` → `tproxy` → **`iptables REDIRECT`** → 不接管 (另有 eBPF 只探不选)。每一级都**真做一次**再判 (建一个设备再删、加一条规则再撤), 结论连同"为什么不行"的内核原话写进 `caps`; 起不来的那一级自动往下让位。**21.02 / 内核 5.4 / 原厂精简固件**那一代机器因此第一次有了可用的路 (局域网 TCP), 而不是只能报"未生效" |
| **自带本地控制面 (可选)** | `zpcore`: 一个静态二进制, 在路由器上自己起 HTTP 服务发管理界面、自己校验令牌、只绑局域网地址 —— **不再依赖固件的 Web 服务器** (uhttpd / nginx+fcgiwrap / 原厂没有 cgi / busybox 缺 httpd applet, 这四种情况各踩过一次真机)。接口契约与原来的 cgi 完全一致, 所以那个页面一个字节没改。面板没有准备某一档时自动退回原路径, **装机不会因此失败**; 构建: `scripts/build-agent.sh` |
| **本机自治 (面板挂了也能开关)** | 面板不可达时, 路由器上的 `zeroproxy on\|off` 会写一份**本机覆盖**并**立即生效** —— 家里网出问题时恰恰是面板最容易联系不上的时候, 那时连"关掉代理"都做不到是最糟的结果。覆盖一直有效 (面板恢复也不会被悄悄改回去), 想交回面板执行 `zeroproxy local-auto`; 面板设备卡上会写「本机覆盖」而不是「同步中」 |
| **IPv6 一并接管** | 局域网设备从运营商拿到的是原生 v6 地址, 而只接管 v4 的透明代理对 v6 等于不存在 —— 那些流量直接出去, 目标网站看到的是真实地址 (mihomo 自己的 `ipv6: false` 也挡不住, 上游 issue #2254)。设备装机时探一次"这一档数据面能不能覆盖 v6", 能就给**双栈配置** (顶层 `ipv6` + `dns.ipv6` + nft/ip6tables 的 v6 规则), 接不了就如实上报, 面板与路由器界面都写「IPv6 未接管」 |
| **可证明的还原** | 装机时先拍一份**防火墙 / 策略路由快照**; `zeroproxy revert` 停用代理、拆掉数据面之后, 与那份快照**逐条比对**并给结论 (一致 / 还有残留 + 具体差在哪一项)。"停掉内核即完全恢复原状"这句话不再靠我们相信自己的拆卸代码 |
| **真机体检 `zeroproxy doctor`** | 数据面规则带 `counter` —— **规则存在 ≠ 有流量经过** (接口名写错时规则照样装得上, 却一个包都不命中)。doctor 一次回答八件事: 内核在跑? 现场与 caps 一致? 规则上真有多少包? 局域网 DNS 有没有进内核? IPv6 接管了吗? 经代理端口能出网? 每台面板可达? 本机覆盖生效中? 末尾"把这一整段发回面板即可定位" |
| **路由器聚合多台面板** | 同一台路由器可以接多台服务器: 在第二台面板「客户端」页生成一条链接, 在路由器上 `zeroproxy add <链接>` 即可接入 (**不用重跑安装**)。节点由 mihomo 以 `proxy-providers` 聚合, 一台挂了自动走另一台; 各面板互不认识 (凭据不跨服务器流转), 节点名自动带面板域名前缀以免同名冲突 |
| **3 种订阅格式** | 同一订阅地址 `?format=` 切换: Base64 通用 / Clash(mihomo) YAML / sing-box JSON |
| **3 档分流模板** | 智能分流 (国内 App/域名/IP 直连 + 广告拦截, 含微信/支付宝/公众号/小程序) / 全局代理 / 全部直连; 面板一键切换或 `?rules=` 单客户端覆盖, 切换不重启服务; 国内 App 那一层是**不依赖分流数据库**的显式域名规则, 降级时也生效 |
| **引导令牌保护** | 初始化必须带 `?token=`, 公网暴露时别人抢不走你的面板; 初始化成功即作废 |
| **一键自检自愈** | `/api/diagnose` 检查 8 项基础项 (服务、配置、入站一致性、GeoIP 一致性、证书、端口、伪装目标可达性) + 启用后的 WireGuard 接口/UDP 专项 + `/api/repair` 重新生成并重启 |
| **节点测速** | `/api/probe` 对每个节点做**真实握手** (Reality / Trojan 走完整 TLS, 失败即说明配置不对), 并测服务器到伪装目标的出口延迟 |
| **GeoIP 分流防护** | 私有地址防护 (阻止客户端借道访问服务器内网) + 广告域名拦截; 数据每周自动更新, 缺失时自动不下发规则 |
| **备份 / 恢复** | 一键导出含全部密钥与令牌的备份, 换机或重装后一键还原 (校验和校验, 篡改即拒绝) |
| **流量统计** | 内置 Xray Stats API (仅 127.0.0.1), 仪表盘按节点展示上下行, 并写入订阅的 `subscription-userinfo` 头 |
| **订阅恒定, 内容动态** | 订阅 URL 永不变; 节点启停 / 端口变更 / 伪装设置都会自动同步到客户端 |
| **安全默认值** | 登录限流、会话管理与单设备踢出、可选 TOTP 两步验证 + 8 组一次性恢复码（`z totp-reset` 终端兜底）、主订阅令牌一键轮换、PBKDF2-SHA256(12 万轮)、`state.json` 0600 原子写、CSP/HSTS/no-store 等安全响应头、Origin 校验、无 CORS 通配；nginx 访问日志不记 query、订阅/设备/一次性链接路径不记录；备份可选口令加密 (AES-256-GCM) |
| **一键卸载** | `uninstall.sh`, 与安装对称 (可保留数据或证书) |
| **启动期自愈** | systemd `ExecStartPre` 跑 `geodata guard`: geo 数据丢失或配置自检不过时, 按当前状态重新生成配置, 保证 Xray 一定能起来 (证书丢失同一路径兜底) |
| **可回归验证** | `pytest` **466 通过 + 6 skip** (带 `ZP_XRAY_BIN` + `ZP_HYSTERIA2_BIN` 时全通过); `scripts/verify.py` (缺内核二进制时默认非 0 退出, `--allow-skip` 放行; 含**两台机器真跑一条链**与四档数据面路由配置过真 mihomo); `scripts/router_install_check.py` (真的用 shell 跑一遍路由器安装脚本, 含四类机器 / 本机覆盖 / revert 比对 / zpcore 真跑 / 四档数据面四个现场入口一致性矩阵); `scripts/upgrade_sim.sh` (**43 项全绿**, 含坏清单回滚与证书 hook 断言); 另有真 Chromium 的 `browser_check.cjs` / `clients_check.cjs` / `router_ui_check.cjs` 与 `geo_slow_check.cjs` (150 s 慢速桩)。**用例数以脚本自身输出为准** |
| **看得见的升级** | 面板内升级是一条完整闭环: 版本对比 → 确认弹窗 (逐条列出会做什么 / 不动什么) → 逐步进度 (待执行 ○ / 进行中 ⟳ / 已完成 ✓ + 进度条 + 已用时间) → 完成或失败结论卡 (失败标出断在第几步 + 日志 + 自动回滚说明) → 一键重新加载面板; 步骤清单由 `upgrade.sh` 自己写进 `update.json`, 前端不猜 |
| **看得懂的界面 (v2.6.0)** | 控制台布局: 左侧锚点导航 (带计数角标 + 滚动高亮) + 顶部指标条 (健康节点 / 落地出口 IP / 平均延迟 + 迷你折线 / 运行时长) + 节点密集表格 (名称 / 地址状态 / **握手延迟条** / **上下行双轨** / 开关与复制) + **流量卡 (双弧圆环 + 实时速率曲线 + 逐节点双色流量条)** + 链式链路拓扑 (你的设备 → 本机入口 → 落地端) + 程序更新闭环; 动效全部走 `transform`/自绘 rAF 并受 `prefers-reduced-motion` 约束 |

竞品与技术调研见 `docs/RESEARCH.md`。

---

## 2. 项目结构

```
zeroproxy/
├── install.sh                     # 一键部署 (BBR / 依赖 / 二进制 / venv / nginx 引导 / systemd / ufw / 引导令牌)
├── upgrade.sh                     # 一键升级 (备份 → 换代码 → 按 state.json 重新落地配置 → 失败回滚)
├── uninstall.sh                   # 一键卸载 (停服务 / 清单元 / 删 nginx 配置 / 回收 ufw / 可选保留数据)
├── dev.sh                         # 本地开发启动 (macOS 可跑, 无 systemd 自动 dry-run)
├── backend/
│   ├── requirements.txt           # fastapi / uvicorn / qrcode / cryptography / pyyaml
│   ├── requirements-dev.txt       # + pytest / httpx
│   ├── tests/                     # pytest 回归测试 (dry-run 全流程 + 安全边界 + 状态迁移)
│   ├── static/
│   │   ├── index.html             # 页面标记 (纯结构; 样式与逻辑都在 app/ 下)
│   │   └── app/
│   │       ├── main.js            # 装配层 (43 行): import 各模块 + 挂回归脚本的全局入口 + boot()
│   │       ├── lib/               # 无视图逻辑的底座
│   │       │   ├── dom.js         #   $ / esc / escAttr (模板转义) / toast / copyText / show
│   │       │   ├── format.js      #   字节 / 时长 / 时间 / 状态文案 (纯函数)
│   │       │   ├── api.js         #   fetch 封装 + "连接中断 ≠ 业务失败" 的 e.dropped 语义
│   │       │   ├── state.js       #   跨模块共享状态 S + 重画钩子 (打断循环依赖)
│   │       │   ├── jobs.js        #   后台落地闭环 (轮询进度) + applyAction
│   │       │   ├── drafts.js      #   重渲染时的输入草稿保护
│   │       │   ├── dialog.js      #   确认框 / 二维码 (原生 <dialog>)
│   │       │   ├── render.js      #   告警横幅 + 步骤清单
│   │       │   └── theme.js       #   主题按钮 (首屏应用主题在 index.html 的 <head>)
│   │       ├── views/             # 每个文件一个区块, 只依赖 lib (dashboard 是唯一编排者)
│   │       │   ├── dashboard.js   #   拉取 / 重画 / 侧栏滚动高亮 / boot
│   │       │   ├── status.js      #   节点表 + 指标条 + 顶部横幅
│   │       │   ├── traffic.js     #   流量可视化 + 高级设置 + 系统卡片
│   │       │   ├── chain.js       #   链式代理 (配对码 / 探测 / 内层传输 / 默认出口)
│   │       │   ├── clients.js     #   客户端 (路由器一键接入 / 全屋总开关 / 手机电脑订阅)
│   │       │   ├── wireguard.js   #   WireGuard (原生 .conf / 二维码 / 一次性链接 / 到期)
│   │       │   ├── update.js      #   程序更新 (版本对比 → 确认 → 进度 → 结果)
│   │       │   ├── diag.js        #   一键诊断 / 修复 / 重新应用
│   │       │   ├── audit.js       #   操作记录 (筛选 / 搜索 / id 游标分页)
│   │       │   └── setup.js       #   初始化 + 登录
│   │       └── style/             # tokens.css → base.css → components.css
│   └── zeroproxy/
│       ├── main.py                # FastAPI 入口 + 安全响应头中间件
│       ├── config.py              # 状态模型 (state.json v10) / 文件锁 / 引导令牌 / 审计日志 / 备份还原
│       ├── totp.py                # RFC 6238 TOTP 两步验证 / 一次性恢复码 / 防重放 / 二维码
│       ├── security_routes.py     # 安全子路由: TOTP 生命周期 / 在线会话管理 / 主订阅令牌轮换
│       ├── crypto.py              # VLESS UUID 派生 / Reality X25519 密钥对 / PBKDF2
│       ├── xray_config.py         # Xray 配置生成 (Reality / XHTTP / WS / Trojan + Stats API)
│       ├── chain.py               # 链式代理 (配对码打包 / 解析 / 落地端口分配 / 真实出口 IP 探测)
│       ├── devices.py             # 客户端设备注册表 (配对码 / 设备凭据 / 状态与配置版本)
│       ├── router_client.py       # 路由器安装脚本渲染 + mihomo 内核二进制缓存与镜像分发
│       ├── client/router-install.sh  # 路由器端安装脚本 (架构探测 / 配对 / 落文件 / 自检)
│       ├── client/agent/          # zpcore: 路由器本地控制面 (Go, 自带 HTTP 服务 + CLI 透传)
│       │   ├── *.go               #   源码; scripts/build-agent.sh 构建到下面的 dist/
│       │   └── dist/              #   面板分发的制品 (zpcore-<架构>-<版本>.gz, 跟着仓库走)
│       ├── client/luci/           # 路由器管理界面 (页面 + cgi; zpcore 复用同一套页面)
│       ├── geodata.py             # GeoIP/GeoSite 下载与校验 + 分流规则 (硬前置: 数据缺失不下发) + 启动前自愈 CLI
│       ├── nginx_config.py        # Nginx 生成 (ACME + 443 面板/WS + 伪装主页 + 8899 兼容 TLS)
│       ├── hysteria_config.py     # Hysteria 2 配置生成 (端口跳跃 + masquerade 伪装)
│       ├── wireguard.py           # 原生 WireGuard: 密钥 / 地址池 / wg0 配置 / NAT / 测速
│       ├── apply.py               # 配置落地闭环 (生成 → xray -test / nginx -t → 重载 → 复查端口监听), 面板与 upgrade.sh 共用
│       ├── update.py              # 面板自更新 (远端版本检查 + 触发 upgrade.sh + 回读升级进度)
│       ├── services.py            # systemctl / certbot / 自签证书 / 流量统计 / 节点握手探测 / 诊断
│       ├── share_links.py         # 单节点链接 + Base64 / Clash / sing-box 订阅 + 三档分流模板
│       └── routes.py              # API: setup / login / dashboard / settings / diagnose / probe / backup / sub / qr / update / chain
├── docs/
│   └── RESEARCH.md                # 竞品与技术调研 (含上游源码一手证据)
├── scripts/
│   ├── verify.py                  # 端到端验证: 真实二进制跑通配置生成 / 订阅解析 / 探测 / 备份 / GeoIP
│   ├── browser_check.cjs          # 真实浏览器 (Playwright) UI 验证与截图
│   └── upgrade_sim.sh             # 一键升级演练: 真跑 upgrade.sh (桩掉 root/systemd), 覆盖成功与回滚两条路径
└── systemd/
    ├── zeroproxy.service          # 面板 (仅监听 127.0.0.1:9900, nginx 在 443/8899 终结 TLS)
    ├── xray.service
    ├── hysteria2.service
    ├── zeroproxy-wg.service       # 原生 WireGuard 内核模式 (wg0; reload 走 syncconf)
    └── zeroproxy-wg-userspace.service  # 容器/无内核模块时的 wireguard-go 回退
```

运行时布局 (服务器):

```
/opt/zeroproxy/
├── zeroproxy/ static/ venv/       # 面板代码与虚拟环境
├── data/state.json                # 全部可变状态 (0600)
├── data/bootstrap_token           # 引导令牌 (0600, 初始化成功后自动删除)
├── geo/geoip.dat geosite.dat      # GeoIP/GeoSite 分流数据 (由 XRAY_LOCATION_ASSET 指向)
├── panel/cert.pem key.pem         # 面板 HTTPS 引导自签证书
├── xray/config.json               # 由面板生成
├── hysteria/config.yaml + cert.pem/key.pem
├── wireguard/wg0.conf             # 原生 WireGuard 服务端配置 (0600)
├── wireguard/wg0.runtime.conf     # wg syncconf 用的运行时配置
├── wireguard/firewall.sh          # 幂等 NAT / FORWARD 脚本 (iptables 优先, nft 兜底)
├── wireguard/userspace-up.sh      # wireguard-go 拉起后的配置 / 地址 / NAT
├── wireguard/userspace-down.sh    # 用户态停止后的清理
├── certs/                         # 自签兜底证书
├── www/                           # ACME webroot + 443 伪装主页
└── nginx/zeroproxy.conf           # 配置副本 (同一份也会写入 /etc/nginx/conf.d/)
```

---

## 3. 协议组合

一键生成 5 个节点, 覆盖《vless-trojan-hysteria2-technical-principles.md》中的全部协议组合:

| 节点 | 组合 | 端口 | 原理 (文档章节) | 定位 |
|------|------|------|------------------|------|
| VLESS Reality | VLESS + TCP + XTLS-Reality + `xtls-rprx-vision` | 8443/tcp | §7 | 主力, 反封锁最强, 免证书 |
| VLESS XHTTP Reality | VLESS + XHTTP + XTLS-Reality | 8445/tcp | §9 | 流量形态最接近普通 HTTP, 免证书 |
| VLESS WebSocket | VLESS + WS, TLS 由 nginx 443 终结 | 443/tcp | §2.3 | 全平台/浏览器兼容, 可挂 CDN |
| Trojan | Trojan + TLS 1.3, fallback 伪装 | 8444/tcp | §3 | 经典 HTTPS 伪装 |
| Hysteria 2 | QUIC/UDP + ChaCha20-Poly1305 | 30001/udp (+31001/32001 跳跃) | §4 + 附录 C | 弱网最优, 端口跳跃抗封锁 |

设计决策:

- **凭据隔离与稳定**: 用户只输入一次面板登录密码 — VLESS UUID 采用独立随机 `UUIDv4`（与管理员口令完全解耦，避免从订阅链接离线爆破面板密码）并持久化在 `state.json` 中，重新生成配置时保持恒定，客户端无需重新导入；主订阅令牌支持一键轮换，不影响已配对路由器。
- **Reality 免证书**: 部署时生成 X25519 密钥对 (REALITY 只认 X25519, 用 Ed25519 生成的
  密钥对会让每一次握手都失败 —— 服务端 active、面板全绿、节点却不通), `pbk`/`sid` 随订阅
  分发; 面板可随时改伪装目标 (自动改成 `sni:443`)。
- **伪装目标的硬约束 (实测 + `xtls/reality` 源码)**: 目标站点发回的 Certificate 握手报文
  必须 ≤ **8192 字节** (REALITY 服务端缓冲上限), 超了服务端直接放弃握手、客户端只看到连接
  被重置。默认值因此从 `www.microsoft.com` (证书链 **8273** 字节, 必定失败) 换成
  `www.cloudflare.com` (ECDSA 链 4KB 出头, 实测通过); 换目标后请点「节点测速」验证 ——
  它现在用真实客户端穿一次外网, 而不是只看端口是否监听。
- **XHTTP**: Vision flow 只能用于 TCP, 因此 XHTTP 入站 `flow` 为空; 与 Reality 叠加后同样免证书。
- **端口跳跃默认开启**: 主端口 `30001/udp` 真的 listen, 另两个端口由 Hysteria 2 自己装进
  nftables / iptables 的 REDIRECT 规则转到主端口 (Linux 独有, 见 8.4), 封锁单端口不影响服务;
  订阅链接 authority 只写主端口, 跳跃列表放在 `mport`, 兼顾 Shadowrocket 与官方客户端。
- **Hysteria masquerade**: 非代理流量反代到一个真实网站 (`type=proxy` + `rewriteHost`),
  复用 QUIC 端口, 不额外占用 TCP 端口。
- **443 伪装主页**: nginx 对非代理路径返回中性网页。
- **面板走标准 443 / 真实可信证书**: 面板进程只监听 `127.0.0.1:9900`; 正式入口是
  `https://<域名>/panel/`, 由 nginx 用 Let's Encrypt 证书反代。8899 保留为兼容 / 自签备用入口。
- **流量统计**: Xray 配置内置 `stats`/`policy`/`api`, API 入站只监听 `127.0.0.1:10085`,
  路由规则把 API 入站交给 `tag=api` 处理器 (写成 `direct` 时 `xray api statsquery` 连不上)。
- **GeoIP 分流是"硬前置"的**: Xray 在配置构建阶段就要求 `geoip.dat` / `geosite.dat` 存在,
  缺文件时不是跳过规则而是**整份配置加载失败**。因此本项目把"数据齐备"作为下发 geo 规则的前提
  (`geodata.usable()`), 数据被删也只会退化成"没有这两条规则", 不会让核心起不来。
- **WireGuard 是独立入站, 不进 Xray 节点表**: 官方 WireGuard App 只认标准 `.conf` / 二维码,
  不认 vless://; 而 sing-box 1.11 起把 WireGuard 出站标记为废弃、1.13 移除 (改成 endpoint),
  塞进统一订阅会让新版客户端拒绝整份配置。所以面板单独维护 `wg0` + 每台设备一条 peer:
  服务端只存公钥, 私钥/PSK 只在下载配置、二维码、一次性链接时出现; 改 peer 用
  `wg syncconf` 增量同步, 不会把所有在线设备一起踢下线。标准 WireGuard 的握手特征比较
  明显, 在强干扰网络下可能被识别/阻断 —— 这种情况继续用 Reality / Hysteria 2 节点即可,
  两种入站互不影响。

---

## 4. 订阅: 一个地址, 三种格式, 三档分流

```
GET /sub/{token}                   → Base64 (通用: Shadowrocket / v2box / NekoBox / Streisand ...)
GET /sub/{token}?format=clash      → mihomo / Clash.Meta 完整 YAML (含 proxy-groups 与 rules)
GET /sub/{token}?format=singbox    → sing-box 完整 JSON (mixed 入站 + 嗅探 + 自动选择出口)
GET /sub/{token}?format=singbox-next  → 同上, 但用 1.14+ 的 http_clients 写法 (无废弃警告)
任意格式可叠加 ?rules=smart|global|direct  → 只为这一个客户端覆盖分流模板
```

**设备专属订阅 (路由器用)** —— 与上面的主订阅是两套凭据, 主令牌永不下发到设备:

```
POST /api/devices/pair            → 面板侧生成一次性配对码 + 可直接粘贴的安装命令
GET  /c/{配对码}                   → 安装脚本本身 (面板把地址与配对码烘进去)
GET  /c/bin/{arch}                 → mihomo 内核 (面板缓存, 多镜像重试后分发)
POST /c/pair                       → 配对码换设备凭据 (id + secret, 服务端只存 sha256)
GET  /c/sub/{id}?k=…&format=clash  → 该设备的配置 (带 tun / dns / 嗅探的路由器版)
POST /c/report                     → 心跳: 上报实际状态, 取回期望开关与配置版本
```

`/c/report` 一个接口同时承担两条职责, 是因为它们本来就是同一件事的两个方向:
设备每 15 秒说一次"我现在是什么状态", 面板回一句"我希望你是什么状态" —— 不需要
长连接, 也不需要设备监听端口。

**分流模板** (面板「高级设置 → 分流模板」切换, 或在 URL 上加 `?rules=`):

| 模板 | 规则 | 适用 |
|---|---|---|
| `smart` (默认) | 广告拦截 + **国内 App 直连层** (微信/支付宝/银联/抖音/淘宝…, 纯域名规则, 不依赖 geo 数据) + 国内域名/IP 直连 + 私有地址直连, 其余走节点 | 日常: 国内网站与 App 直连, 国外走代理 |
| `global` | 只拦广告, 其余全部走节点 | 需要全部流量走代理 |
| `direct` | 全部直连 (策略组手动选节点) | 排障 / 不需要分流, **零 geo 下载** |

两端的策略组是一套语义: `♻️ 自动选择` / `🚀 节点选择` / `🎯 全球直连` / `🛑 广告拦截` / `🐟 漏网之鱼`。
切换模板只影响订阅输出, **不重载任何服务** (前端即时生效)。

**为什么单有一层"国内 App 直连"**: 微信 / 支付宝 / 公众号 / 小程序 这类流量一旦走节点就会
"能连上但用不了"(公众号空白、小程序报网络错误、支付转圈)。两层原因导致它必须独立存在 ——
①**降级路径**: 路由器拿不到分流数据库时, 面板给的是不含任何 geo 规则的配置, 那一份以前
**一条国内直连规则都没有**, 全屋流量全部走节点; ②**覆盖缺口**: `geosite:cn`(实测 11.1 万条)
并不包含 `alipay.cn` / `alipay.com.cn` / `cup62.cn` / `alipaylog.com` / `baidu.cn` 这些国内域名。
所以这一层是**显式域名规则, 不依赖任何数据库**, 降级时也照发; 另有
`geosite:geolocation-cn` + `tencent`/`alibaba`/`aliyun`/`bytedance`/`baidu`/`unionpay` 六个分类
在有数据时补齐覆盖面。分类名拼错会让整份配置加载失败 (实测), 因此只在白名单里挑选,
并有回归测试钉死。

- 三种格式**内容一致、地址恒定**; 客户端按 `profile-update-interval: 12` 自动刷新, 节点启停 /
  端口变更 / 伪装设置变化自动同步, 用户侧零操作。
- 响应带 `subscription-userinfo` 头 (有统计数据时), 客户端可直接显示已用流量。
- **sing-box 分流的关键细节** (双版本实测, 见 `docs/RESEARCH.md` §3.2):
  sing-box 不指定下载出口时会**拿节点去下载 rule-set**, 节点没通就 `FATAL` 起不来 —— 因此订阅
  统一写 `download_detour: "direct"` 让 geo 数据走直连, 并默认开启 `experimental.cache_file`
  (第二次启动零下载, 断网也能用上次数据)。1.14 起该字段标记废弃, 所以另给
  `?format=singbox-next` 走新的 `http_clients` 写法 (1.13 及更早**不支持**, 会报 unknown field)。
- **凭据格式经过源码级核对**: Hysteria 2 官方客户端把 `hysteria2://user:pass@host` 整串 `user:pass`
  当作 auth 发送, 而服务端 `extras/auth/password.go` 是整串比较口令 —— 因此本面板只写
  `hysteria2://<password>@host`; authority 只能写单个主端口, 跳跃列表放 `mport`。把逗号端口
  写进 authority 会让标准 URI 解析器直接报错, 小火箭会因此拒绝整份订阅。
- XHTTP 支持情况已用真实客户端验证: mihomo v1.19.31 (`network: xhttp` + `xhttp-opts`) 与
  sing-box 1.14.2 (`transport.type: http`) 都能通过配置校验。

---

## 5. 安全模型

| 面 | 措施 |
|---|---|
| 初始化抢注 | `install.sh` 生成一次性引导令牌 (`data/bootstrap_token`, 0600), 打印带 `?token=` 的链接; `/api/setup` 常量时间比对, 成功后立即删除令牌 |
| 面板暴露面 | 面板进程只监听 `127.0.0.1:9900`; 对外只有 nginx 的 8899, 可由安全组限制来源 IP |
| 登录爆破 | 连续失败 3 次起按 2^n 秒封禁 (上限 300s), 返回 `429` + `Retry-After`; 封禁状态持久化, 重启不重置 |
| 会话 | HttpOnly + SameSite=Lax, HTTPS 下自动加 Secure, 72h 过期, 最多 8 个会话 (超出淘汰最旧), 支持「全部登出」 |
| 口令存储 | PBKDF2-SHA256, 16 字节随机盐, 12 万轮, 常量时间比较 |
| 文件 | `state.json` / 私钥 / 令牌均 0600; 状态写盘走「临时文件 + fsync + rename」原子替换 |
| 并发 | `config.locked()` = 进程内 RLock + `fcntl.flock`, 读-改-写事务化 |
| HTTP 头 | CSP: `script-src 'self' '<内联脚本的 sha256>'` —— **不放行 `unsafe-inline`**, 注入的 `<script>` 执行不了; 页面上只剩 head 里那段"首屏前应用主题"必须内联, 它的哈希在面板启动时按 `index.html` 实际内容算出来 (不是写死的, 改了脚本不会静默失效)。`style-src` 仍保留 `unsafe-inline` (进度条/流量条还有 7 处宽度是运行时算的)。另有 `X-Content-Type-Options`、`X-Frame-Options: DENY`、`Referrer-Policy`、`Permissions-Policy`; 不开放 CORS 通配 |
| 操作记录 (审计) | 最近 500 条 (更老的滚进 `data/audit.log` 归档); 每条带单调递增 id 供游标分页, 动作名与分类在服务端登记 (面板显示中文名), 同一件事 60 秒内重复只合并计数 |

---

## 6. 智能自检与自愈

`GET /api/diagnose` (仪表盘「一键诊断」) 逐项检查:

1. Xray / Hysteria 2 / Nginx systemd 状态
2. `xray -test` 配置合法性
3. 入站与节点开关是否一致 (改完设置忘记重启会被抓到)
4. TLS 证书类型、剩余天数、文件是否存在
5. GeoIP 数据与分流规则是否一致 (配置里有 geo 规则但数据缺失 = Xray 必然起不来)
6. 对外端口是否被其他进程占用
7. Reality 伪装目标 (dest) 是否真的可连接
8. 本地开发环境自动跳过系统级检查

`POST /api/repair` 一键自愈: 重新生成 Xray + Nginx + Hysteria 配置 → 重载服务 → 复检并回传结果。

### 6.1 启动期自愈 (systemd `ExecStartPre`)

「面板生成配置时检查过数据」并不等于「磁盘上的配置永远可启动」: 数据文件或证书可能在之后
消失 (磁盘清理、手动删除、恢复到新机器)。此时 `systemctl restart xray` / 重启机器会让
**整个 Xray 起不来** —— geo 数据和证书都在配置构建阶段就要读。

所以 `systemd/xray.service` 在 `ExecStart` 之前跑一次:

```bash
/opt/zeroproxy/venv/bin/python -m zeroproxy.geodata guard    # ExecStartPre, 前缀 '-' 不阻塞启动
```

逻辑: ① 配置里有 geo 规则但数据文件不在 → 按当前状态重新生成 (自动不下发 geo 规则);
② 否则用真实 `xray -test` 自检, 不过同样重新生成 (证书丢失走的就是这条路)。修完还会**再自检一次**
并把结论写进日志 (只是"先保证能用", 面板会继续提示数据/证书需要修复)。

### 6.2 节点测速 (真实握手, 不是 ICMP ping)

`GET /api/probe` (仪表盘「节点测速」, 进入仪表盘时自动跑一次):

| 节点 | 探测方式 | 说明 |
|---|---|---|
| VLESS Reality / XHTTP | **完整 TLS 握手** | Reality 会代答握手并转发目标站点证书; 密钥 / SNI / dest 任一不匹配都会失败 |
| Trojan | **完整 TLS 握手** | 同时验证证书文件与 8444 入站 |
| VLESS WebSocket | TCP 握手 | TLS 由 nginx 终结, 这里验证回环入站存活 |
| Hysteria 2 | UDP 监听检测 | QUIC 无法用 TCP 探测; Linux 读 `/proc/net/udp`, macOS 走 `lsof` |

同时测量**服务器到伪装目标的出口 RTT** (真实网络往返)。注意: 客户端到服务器的 RTT
只能由客户端测量, 服务端自测的数字没有意义 —— 所以这里给的是「握手是否真的成功 + 出口质量」,
这恰好是判断「节点到底能不能用」最直接的证据。

---

## 7. 自动化逻辑 (配置变更 → 订阅同步)

```
用户操作 (开关节点 / 改端口 / 改伪装 / 续期证书)
        │  POST /api/...   (config.locked() 事务)
        ▼
state.json (唯一事实来源, schema v6, 旧版本自动升级)
        │
        ├──► 重新生成 xray/config.json + hysteria/config.yaml + nginx conf
        │            │
        │            ▼
        │     systemctl reload nginx; systemctl restart xray/hysteria2
        │
        └──► 订阅内容 = f(state) 重新计算 (URL 不变)
                     ▼
        GET /sub/{token}[?format=clash|singbox]
```

- 节点关闭 = 订阅中移除该行 + 入站从 Xray 配置移除 + Hysteria 监听收敛回 `127.0.0.1`。
- 证书续期只换文件 + `reload nginx`; 重复 `/api/apply` 使用 `--keep-until-expiring --expand`, 不会重复签发。
- state.json 结构升级: 新增字段在读取时由 `_merge` 自动补齐 (v1 → v2 → v3 → v4 已覆盖测试)。
- 链式代理的落地链路同样走「改 state → 重新生成配置 → 热重载 → 复查端口监听」这条闭环:
  中转端多一个入站 (客户端连它) + 一个出站 (连落地端) + 一条路由规则, 订阅里随即多一个节点。
- GeoIP 数据每 7 天自动更新: 面板后台线程每 6 小时检查一次, 只在数据真的变化时重启 Xray;
  下载先落到临时目录并通过真实 `xray -test` 校验后才原子替换, 所以不会出现"半个数据集"。

---

## 8. 前端 UI

`backend/static/index.html` 只留页面标记, 其余在 `backend/static/app/` 下: **原生 ES 模块 +
分层 CSS, 仍然是零构建零 CDN 离线可用** (浏览器直接加载 `/static/app/main.js`, 目标机上
不需要 Node)。设计系统见 17:

- **三层样式**: `tokens.css` (设计令牌: 颜色 / **字号 5 档** / **间距 5 档** / 圆角 / 阴影) →
  `base.css` (元素默认 + 尺度工具类) → `components.css` (组件)。改主题只动 tokens.css;
  模板里不再写内联 `font-size`/`margin`, 只剩数据驱动的宽度 (进度条 / 流量条)。
- **模块划分**: `lib/dom.js` (含唯一的转义出口 `esc`/`escAttr`)、`lib/format.js`、
  `lib/api.js` (含"连接中断 ≠ 业务失败"的 `e.dropped` 语义)、`lib/drafts.js` (草稿保护)、
  `lib/dialog.js` (确认框 / 二维码, 走原生 `<dialog>`)、`views/*.js`; 首屏主题在
  `index.html` 的 `<head>` 里同步应用, 避免深色模式闪白。
- **弹窗用原生 `<dialog>`**: 焦点陷阱 / Esc / 背景 inert / 关闭后焦点回归由浏览器负责,
  项目自己只剩"同步 `.hidden` 状态 + 清二维码"两件事。
- **吸顶品牌栏带毛玻璃**, SF 字体栈 + 等宽数字, 深浅色自动跟系统 + 手动切换。
- **三步交互**: 初始化 (三输入框 + 部署进度逐步打钩) → 登录 → 仪表盘, 每 20s 静默轮询。
- **控制台骨架 (v2.6.0)**: 左侧锚点导航 (节点 / 订阅 / 流量 / 链式代理 / 高级 / 诊断 / 系统 /
  程序更新) + 右侧主列; 导航带**计数角标** (启用节点数、已接落地端数、诊断结果、有新版本)
  与**滚动高亮** (IntersectionObserver), 点击平滑滚动到对应区块, 底部常驻
  管理员 / 主机 / 在线 / 版本; ≤1180px 自动落成顶部横滚导航, 主列吃满宽度。
- **顶部指标条**: 健康节点 (带逐节点状态点) / 落地出口 IP / 平均握手延迟 (**附各节点延迟迷你折线**) /
  运行时长 —— 四张一眼看完, 数据全部来自已拉到的 `/api/dashboard` + `/api/probe`, 不额外发请求。
- **节点密集表格**: 五列 —— 节点 (协议徽标 / 名称 / 传输 / 说明 / 链式落地出口 IP) ·
  地址 / 状态 · **握手** (结果徽标 + 按快慢映射的延迟条, 颜色阈值 120 / 250ms) ·
  **流量** (↑↓ 数值 + 上下行双轨条, 按全节点峰值归一化) · 操作 (复制 / 二维码 / 启停开关)。
  悬停整行高亮并在左侧浮出渐变竖条; 测速期间每行呼吸闪烁。一屏能看完 5–6 个节点。
- **流量卡 (v2.6.0 重做)**: 双弧圆环 (上行蓝 / 下行青, `stroke-dasharray` 驱动, 数值变化时
  CSS 自动补间) + 总上行 / 总下行 / 计费节点 + **实时速率曲线** (本页每 20s 采一点, 内存留
  24 点 ≈ 8 分钟, 带渐变面积、末端游标与峰值提示) + **逐节点双色流量条** (蓝=上行 青=下行
  灰=剩余, 归一化到最忙节点, 带流光扫过)。
- 其余区块: 订阅三格式 → 高级设置 (Reality SNI / Hysteria 伪装站点 / 各节点端口 /
  **GeoIP 分流开关与数据更新**) → **链式代理 (带三段式链路拓扑: 你的设备 → 本机入口 → 落地端;
  落地端生成配对码 / 入口端粘贴配对码 → 真实握手测试 → 一键落地; 链式节点带 "链式" 徽标与
  落地出口 IP, 支持设为默认出口 / 单条测速 / 断开, 见 16)** → 诊断 → 系统
  (**含证书申请 / 续期, 备份下载与恢复**) → **程序更新 (完整升级闭环, 见 8.2)**。
- **动效 (可关)**: 状态点呼吸、开关回弹、按钮上浮、卡片悬停抬升、导航竖条、链路虚线流动、
  流量条流光、升级进度条斜纹跑马、区块入场 stagger (40ms 递增)。全部只走 `transform` /
  `opacity` / 自绘 SVG, 并整体受 `prefers-reduced-motion: reduce` 约束 (系统关了动效就全静态)。
- **失败不装成功**: 「一键生成」「保存并应用」「一键修复」的每一步失败都会顶到仪表盘顶部标红
  (含具体原因), 而不是只弹一句「完成」。

### 8.1 初始化 → 域名面板 的交接

初始化是在 **IP 页面**上做的 (`http://<IP>/?token=...`, 80 明文引导页),
而正式入口是 `https://<域名>/panel/`。这一步过去只把域名当文字显示在副标题里, 用户初始化完就
一直留在那个"不安全"的 IP 页面上 —— 所以现在把它做成交接:

- 后端在 `/api/setup` 的响应里带上 `redirect`: 只有**证书是 Let's Encrypt 签发的**,
  并且**从服务器本机按浏览器的方式访问 `https://<域名>:8899/api/info` 真的能通**
  (证书链按系统 CA 校验) 时, `ready` 才是 `true`。真实服务器上这一步实测通过。
- `ready` 为真 → 前端显示「部署完成 · 正在跳转到 `https://<域名>/panel/?user=<用户名>` · 3 秒」,
  3 秒后自动跳转, 也可以点「立即前往」; 域名面板的登录页会**预填用户名、聚焦密码框**并提示
  「已切换到域名面板」。会话 Cookie 是按 host 存的, 所以跨到域名必须重新登录一次 ——
  密码不会进 URL, 用户名用完即从地址栏去掉 (`history.replaceState`)。
- `ready` 为假 → **不跳**, 留在 IP 页面并说清原因 (「证书不是 Let's Encrypt (域名可能还没解析到
  本机, 或 80 端口被挡)」), 引导用户去「高级设置 → 重新应用」重试; 避免把人送到一个打不开的地址。
- 事后用 IP 打开面板也一样: 仪表盘顶部会有一条蓝色提示「你正在用 IP 地址访问面板 (证书不受
  浏览器信任)」, 并附「切到域名面板」按钮。

### 8.2 面板内一键升级的交互闭环

早期版本点「一键更新」只弹一个浏览器原生 `confirm`, 点完之后卡片上没有任何反馈: 不知道有没有
真的开始、现在做到哪一步、还剩几步、失败了没有 —— 因为 `upgrade.sh` 只在脚本结束那一刻写一次
`update.json`, 面板根本拿不到中间状态。现在把这条链路补成五段:

1. **版本对比**: 卡片顶部显示「当前 vX · 最新 vY · 检查时间」, 有新版才出现「一键更新 vY」按钮。
2. **确认**: 弹窗逐条列出这次会做的 6 件事 (备份 → 下载 → 替换代码 → 同步依赖 → 重新落地配置 →
   重启面板), 并明确「不会动的部分: 节点密钥 / 订阅令牌 / 管理员账号 / 节点开关与端口设置」;
   确认按钮上再写一遍版本跨度 (`开始升级 v2.3.10 → v2.3.11`)。Esc / 点遮罩 / 取消都能退出且不会开始。
3. **进度**: 面板每 2.5s 回读一次 `update.json`, 卡片上是一条逐步清单 —— 待执行 `○`、
   进行中 `⟳` (转圈动画)、已完成 `✓`, 右侧带每步的真实结果 (备份目录名、版本跨度、`完成`),
   下面是进度条与「已完成 n/N 步 · 已用 X 秒」。
4. **结论**: 成功给绿色横幅 (版本跨度 + 用时 + 触发方式), 步骤详情折叠收起, 卡片不臃肿;
   失败给红色横幅, 直接点出**断在第几步**、失败原因、「代码已自动回滚到升级前版本」,
   进度条转红, 并展开升级日志 —— 按钮回到「一键更新 vY」, 可以原地重试。
5. **收尾**: 面板进程在最后一步会重启, 前端的轮询能容忍请求失败; 重启完成后前端 JS 与服务器
   版本可能已经不一致, 卡片会提示「服务器已是 vY, 本页还是 vX 的界面」并露出「重新加载面板」
   按钮, 同时自动重载一次。

进度数据完全来自脚本自己: `upgrade.sh` 会先算出这次的步骤清单 (`plan`), 每进入一步写
`current`, 每完成一步追加到 `steps` —— 面板只负责把这些字段渲染出来, 不猜步骤、不造进度
(踩过的坑: 前端自己 `setTimeout` 假装进度, 一旦脚本卡住就变成骗人)。

**v2.6.3 / v2.6.4: 面板内升级其实一直是"报错但成功"** —— 这一条只有真机才会暴露
(本地 `pytest` 里 `systemd` 不存在, 走的永远是另一条分支):

1. `POST /api/update` 的回执里带了 `update.status()`, 那会顺手做一次远端版本检查。
   国内直连 GitHub 要等 4 个镜像依次超时 (最坏 ~32s), 而升级任务大约 34s 后就重启面板 ——
   于是响应要么被掐断、要么赶在重启前一刻回来。**修法**: 回执只走本地
   (`{"ok": true, "detail": ...}`), 真正的进度交给前端 2.5s 一次的 `GET /api/update` 轮询
   (那条路径有 600s 缓存, 不会反复出网)。
2. 真正的大坑是 `systemd-run`: 不加 `--no-block` 时它会把这个 `Type=oneshot` 单元
   **跑完**才返回, 而 `subprocess.run` 的超时是 30 秒 —— 结果面板每点一次「一键更新」
   都会在 ~30-60 秒后回一句 409「无法启动升级任务: ... timed out after 30 seconds」,
   而 `update.json` 里明明是一条 8/8 步的成功记录 (真机上量到: 点按钮 63.5 秒后弹错,
   升级早已完成)。**修法**: `systemd-run --no-block` 入队即返回; 没有
   `systemd-run` 的老系统改用 `Popen` 脱离进程组起跑 —— 原来的兜底也同样会
   30 秒超时, 而且超时会**杀掉跑到一半的升级**。
   两条都补了回归断言 (`test_update_start_reply_is_local_only` /
   `test_update_launch_does_not_wait_for_the_unit`), 一旦有人把远端检查或同步等待塞回去, 测试立刻炸。

### 8.3 v2.6.5: 「关闭节点」真正关端口 + 端口一处改、处处跟

这一轮过了一遍"点下去之后, 服务真的按面板显示的样子在跑吗?"。发现几个"面板说的"和"内核
实际做的"对不上的地方:

1. **「关闭节点」只改了磁盘上的配置, 端口还开着 (真 bug)。** `apply.restart_services()`
   原来的判据是"还有没有节点开着" —— 全是 `False` 时直接跳过重启。于是把 Reality 关掉、
   或把 xray 节点全关掉时, 运行中的进程照旧在旧端口上服务: 面板显示"已停用", 端口其实还
   开着。现在判据换成"这台机器上**装了**这个服务就按新配置收敛"(装了二进制或 systemd 里
   已经跑着), 停用到"零入站"也会真重启一次 (xray 接受零入站配置, 已实测)。
2. **端口校验只会往一个方向看。** 以前只查"该监听的起来了", 查不出"该关的没关"。现在
   `verify_listeners()` 反向也查: 已停用的 Reality / XHTTP / Trojan / WS 以及已断开的链路
   端口必须真的不再监听, 否则报红并写清楚是哪个端口 (只查 TCP —— Hysteria 2 停用后会绑定
   回环, UDP 分不出回环与公网, 不在此判)。
3. **端口跳跃区间会跟着主端口漂移。** 改过 Hysteria 主端口后再打开跳跃, 区间还停在上一轮
   的 `+0/+1000/+2000`, 面板显示的端口和实际监听的对不上。现在开关与端口变更都会按当前主
   端口重排区间。(当时顺带加了一条"逐个跳跃端口也要验"的检查 —— 那一条在真机上是错的,
   见 8.4。)
4. **面板里没有端口跳跃开关。** 高级设置补上"Hysteria 2 端口跳跃"复选框, 并显示当前 3 个
   UDP 端口; 打开时顺带 `ufw allow` 这三个端口 (逐个放行, 不会把中间 2000 个端口一起打开)。
5. **改端口后防火墙没跟上。** `install.sh` 只按默认端口写了放行规则, 换了端口而 ufw 还挡着
   的话, 本机在听、面板全绿, 外面却连不上。现在 `/api/settings` 改端口后会追加一条"放行新
   端口"步骤 (Hysteria 开跳跃时放行主端口 + 区间)。
6. **20 秒自动刷新会吞掉正在填的内容。** 仪表盘整块重画 DOM, 用户填到一半的 SNI / 端口 /
   配对码会在下一次刷新被服务器值覆盖。现在重渲染前先快照"正在编辑的输入"(含光标位置),
   重渲染后原样放回, 直到提交为止; 端口那一格还改成只在节点集合变化时才重建 DOM。
7. **探测结果缓存会跨状态变更。** 刚关掉一个节点就点测速, 3~20 秒内的旧缓存会显示"这个节点
   还在"。缓存键现在带上 `updated_at`, 任何写操作都会让旧探测结果立即作废。

每一条都补了回归断言 (`tests/test_panel.py` 的 `test_restart_services_restarts_even_when_all_nodes_are_off` /
`test_verify_listeners_flags_a_disabled_node_that_still_listens` /
`test_toggle_hopping_realigns_ports_after_a_port_change` / `test_settings_port_change_also_opens_the_firewall`
等, `scripts/verify.py` 里"停用后端口真的关闭", `scripts/browser_check.cjs` 里草稿保护与跳跃开关)。

### 8.4 v2.6.6: 端口跳跃的额外端口是内核转发, 不是 socket (v2.6.5 的真机事故)

v2.6.5 推上去之后, 线上服务器点「一键更新」在第 6 步 (按 state.json 重新生成配置并热重载)
挂了 —— 更糟的是面板只给了一句"命令执行失败, 详见日志", 真正的原因藏在日志那一行 JSON 的中间。

**根因**: v2.6.5 给端口校验加了一条"跳跃端口也必须处于监听"。但 Hysteria 2 的端口跳跃在
Linux 上走的是**内核转发**: 只有主端口真的 listen, 其余端口是它装进 nftables (优先) 或
iptables 的 REDIRECT 规则转到主端口 (上游 `app/internal/firewall.SetupUDPPortRedirect`)。
换句话说那三个端口里只有第一个有 socket —— 按"端口在不在监听"去验, 在**任何**开了跳跃的
Linux 机器上都必然判失败 (本地 macOS 测不出来: 多端口监听在 macOS 直接报错, 走不到这一步)。

**修法**:

1. 跳跃端口不再按 socket 验 (只验主端口); 转发规则改成**尽力确认**: 读得到
   `nft list ruleset` / `iptables -t nat -S` 就说"N 个跳跃端口已由内核转发到 <主端口>",
   读不到 (非 root / 没装这两个命令) 就什么都不说 —— 绝不因此判失败。
2. 补上这次真正缺的东西: **失败原因要能看见**。`upgrade.sh` 的每一步现在会把命令输出里
   第一条 `FAIL ...` 行 (如 `重新生成 Hysteria 2 配置 | 异常: ...`) 写进 `update.json` 的
   步骤详情, 面板的失败横幅直接引用它 —— 不用再去翻日志里那行 JSON。
3. 面板的"已完成 n/N 步"原来把失败步骤也算成"已完成"(第 6 步失败却显示 7/9); 现在只数
   成功的步骤, 并额外标出没成功的步数。

回归: `tests/test_panel.py` 的 `test_verify_listeners_does_not_require_sockets_for_hopping_ports` /
`test_hop_redirect_note_reports_kernel_forwarding`, 以及 `scripts/upgrade_sim.sh` 新增的
「apply 内部失败时把失败原因写进 update.json」场景 (造一个坏 state 真跑一遍 upgrade.sh)。

### 8.5 v2.6.7: 链式代理板块逐项排查 (9 类细节问题)

把「链式代理」从头到尾过了一遍 (配对码 → 落地端凭据 → 入口端落地 → 订阅输出 → 拓扑/KPI → 诊断),
修掉 9 类会真实坑到用户的问题:

1. **两条链同名 → 整个订阅导不进来**: 客户端把节点名当代理名 / 出站 tag, 同名时 Clash(mihomo)
   丢掉重复项、sing-box 直接 `FATAL: duplicate tag`。落地 / 改名时现在自动加序号后缀
   (`chain.unique_label`), 三种订阅格式都验证过无重名。
2. **奇数长度 `shortId` 会让整份 Xray 配置构建失败** (不是单条链不通): `parse_code` 现在要求
   `shortId` 是**偶数长度**的十六进制 (`xray -test` 返回码 23 的根因), 粘贴时就挡下。
3. **关闭落地端后重开, 旧配对码"复活"**: 与面板「配对码作废」的文案矛盾。现在「关闭」= 轮换
   凭据 (端口 / 名称沿用), 旧码永久失效。
4. **本机是 IPv6 时生成的配对码对方一律解析失败**: 配对码装不下 IPv6 地址, 现在生成时当场
   提示改用域名 / IPv4 (`chain.exit_host_error`)。
5. **本机没有 xray 二进制时探测步骤被误标成红色失败**: 那其实是"没测成"。现在标灰
   「未测得 / 已跳过」, 不拦用户也不假红 (加入 / 测速两个入口都改了)。
6. **20 秒自动刷新冲掉按钮的"进行中"状态 → 同一条链被落地两次**: 长耗时操作期间 (连接落地端 /
   热更新 / 测速) 暂停自动刷新 (`opBusy` 计数)。
7. **链路拓扑只画第一条 entry (停用的也画成通的)**: 现在优先默认出口、其次第一条启用中的; 全停用时
   明确说明「已连接的 N 条链都处于停用状态」。拓扑里的「N 个主力节点」也不再把链式节点算进去。
8. **KPI「落地出口 IP」可能取已停用链的旧结果**: 现在只看启用中的链, 并优先默认出口。
9. **关闭后重开时名称输入框没回填**: 现在回填名称 (配合第 3 条, 重开时端口 / 名称原样带回)。

回归: `tests/test_chain.py` 扩到 25 项 (同名去重解析三种订阅 / 奇数 `shortId` / IPv6 拒码 /
关闭不复活 / 探测跳过不标红), `scripts/verify.py` 的 [10] 仍真跑一条链, `scripts/browser_check.cjs`
链式那一段全绿。

### 8.6 v2.6.8: "点一下链式按钮就跳登录" 的真凶 —— 重启内核掐断了自己那条隧道

在服务器上实测 v2.6.7 时暴露: 点「关闭落地端」弹错误信息, 点「生成配对码」直接跳登录页。

**排查过程** (结论来自生产环境的真实日志, 不是猜的):

1. 后端两个动作在服务器上实测都是 `HTTP 200`, 每一步都 `OK` —— 逻辑本身没问题;
2. nginx 访问日志里, 浏览器发的 `POST /api/chain/exit` 全是 **499** (连接被中断),
   而审计日志显示请求**其实被正确处理了**;
3. 关键线索: **来源 IP = 服务器自己 (`91.213.189.4`) 的浏览器请求全军覆没 (499),
   而 120.229.x / Cloudflare 来源的同类请求全部 200**。

**根因**: 浏览器正**走本机这条链路**上网 (装完就用自己的节点, 再正常不过)。面板每次改配置
都会 `restart xray / hysteria2` —— 这一下把自己那条隧道也掐断了, 进行中的请求随之断开;
更糟的是前端把**任何** `/api/dashboard` 失败都当成"登录失效", 于是下一次自动刷新一失败
就跳登录页。

**修法** (前端, 不动后端逻辑):

1. `api()` 现在区分两类失败: **业务失败** (有 HTTP 状态码 + 中文 error, 照实报) 与
   **连接中断** (fetch 抛错 / 502 / 504)。
2. `loadDash` / `boot` 只在**面板明确回 401** 时才回登录页; 连接中断改成"轮询
   `/api/status` → 在线就自动重连", 期间顶部状态药丸显示「连接中断, 正在重连…」,
   不整页重画 (草稿与按钮状态都保住)。
3. 改动类操作 (`applyAction` / 连接落地端) 遇到连接中断时, 等连接回来后用
   `/api/dashboard` 对齐真实状态, 据此告诉用户「已应用 (重启内核时连接短暂中断, 已自动恢复)」
   还是「界面没变化, 请再点一次」—— 不再甩一句 "操作失败: Failed to fetch"。

回归: `scripts/browser_check.cjs` 新增 [3g] 四条断言 (连接中断不跳登录 / 断线期间给提示 /
重连后自动恢复 / 真正的 401 才回登录页), 88 → **92 项全绿**。

### 8.7 v2.6.9: 链式按钮的"卡顿" —— 同步等着干 + 每次都重启全部服务

v2.6.8 修掉了"跳登录", 但用户紧接着反馈: **生成配对码 / 重新生成 / 关闭落地端都很卡**。

**先把时间量出来** (服务器上逐段计时, 1 vCPU):

| 环节 | 耗时 | 说明 |
| --- | --- | --- |
| `xray -test` (真实配置) | 0.74s | 加载 16.6MB geoip.dat + 11.1MB geosite.dat, 无法省 |
| `systemctl restart xray` | 0.90s | 命令返回 ≠ 端口就绪 |
| ↳ xray 端口真的 listen | +0.76s | 上面那条命令 fork 完就返回了 |
| `systemctl restart hysteria2` | 0.09s | 链式操作**根本没动**它的配置 |
| `nginx -t` + `systemctl reload nginx` | 0.12s | 链式操作**根本没动**它的配置 |
| `verify_listeners` (成功路径) | 1.22s | 固定 `sleep(0.6)` × 2 轮 |
| **合计** | **~4.1s** | 每点一次按钮就等这么久, 期间整个面板被配置锁挡住 |

**三个真问题**:

1. **只改了 Xray 的入站, 却要把 nginx / hysteria2 也重启一遍** —— 配置一个字节都没变;
2. **端口校验固定 0.6s 一轮**, 而端口其实 0.76s 就起来了, 成功路径也要白等两轮;
3. **接口是同步阻塞的**: 请求占着配置锁 4 秒, 而且重启 Xray 会把"走本机链路上网"的
   浏览器请求一起掐断 —— 用户就在这条链路上访问面板, 于是看到的是"按钮转半天, 还可能丢结果"。

**改法**:

1. **配置没变的服务不重启**: 落地前先给三份配置算指纹, 只有内容真的变了的服务才动
   (服务本身没在跑时照样重启, 自愈不被跳过); 三个服务的重启**并发**执行 —— 串行 1.1s 变 0.9s。
2. **端口校验改成快速轮询** (0.15s 一轮, 单端口 0.3s 超时): 成功路径从 1.22s 降到 ~0.6s
   (剩下的就是 xray 真实的启动时间)。
3. **改配置改成后台任务**: 接口只做"改 state + 落盘"就立刻回执 (实测 **2.6ms**), 闭环交给
   后台线程 (它自己拿配置锁, 所以并发点击自动串行); 前端拿 `job.id` 轮询
   `GET /api/apply/job`, 顶部画一条实时进度条 —— **第 n/6 步 + 当前步骤名 + 已用秒数**。
   重启内核时浏览器那条隧道断一下也不影响结果 (轮询自带重试), 页面全程可用。
   连续点两个按钮不再是"第二次被丢掉", 而是排在前一个任务后面依次落地。
   `ZP_APPLY_ASYNC=0` 可退回同步 (本地排查用)。

**改完的实测** (同一台服务器, `POST /api/chain/exit`, 三个动作各跑一遍):

| 动作 | 接口返回 | 后台闭环 | 闭环里真正干了什么 |
| --- | --- | --- | --- |
| `generate` (配置没变) | 89ms | **1.01s** | 只跑了 `xray -test` 0.79s, **一个服务都没重启** |
| `rotate` | 92ms | **2.87s** | `xray -test` 0.75s + 重启 xray 1.02s + 端口就绪 0.93s (nginx/hysteria 直接跳过) |
| `disable` | 155ms | **2.57s** | 同上, 并复查 `8447/tcp` 真的不再监听 |

对比改前: 每个动作的接口都要**同步等满 ~4.1s**, 而且**每一次都会重启 xray + hysteria2 + nginx**
(链式操作只动了 Xray 的入站)。现在:

* 接口 **89~155ms** 回执 (剩下的时间是拼仪表盘数据: 流量统计 + 服务状态), 期间面板照常可用;
* 后台闭环 2.6~2.9s —— 就是 xray 自身的物理下限 (校验 0.75 + 重启 1.0 + 端口就绪 0.9);
* 配置没变的空操作 1.0s 且**不重启任何服务** (不会掐断自家隧道, 实测面板全程不掉线);
* 重启内核掐断自家浏览器时, 结果不受影响 (POST 早就返回了, 进度靠轮询, v2.6.8 的重连是兜底)。

回归: `pytest` 124 → **127 passed** (新增"配置没变不重启 / 端口校验不再白等一整轮 /
后台任务进度接口"三条), 带 `ZP_XRAY_BIN` 时 129 → **132 passed**;
`scripts/verify.py` **77/77** (脚本里每个改动类请求都改成"等后台任务跑完再断言");
`scripts/browser_check.cjs` 92 → **95/95** (新增 [3h]: 点改配置立刻出现实时进度 /
任务跑完给结论 / 结论自动收起)。

### 8.8 v2.6.11: 一轮代码复核 —— 9 类问题 (端口校验 / 坏数据 / 自愈缺口)

这一版不引入新功能, 是把整套逻辑从头过一遍之后修掉确认有问题的 9 处。按后果分三组:

**一、在真机上会直接踩到的 (3 处)**

| 现象 | 根因 | 改法 |
| --- | --- | --- |
| 健康的生产机上点「一键诊断」, 4 个节点端口**永远报"被占用"** | 判断端口占用用的是"能不能 bind"。Linux 上绑在 `INADDR_ANY` 的监听 socket 会挡住任何本地地址的 bind (`socket(7)`), 于是自己正在监听的端口也算"占用" | 新增 `port_owner()` (先 `ss` 后 `lsof`) 看占用者是谁, 自家核心 (`xray` / `hysteria` / `nginx` / 面板) 不算冲突; 读不到占用者时用"服务正在跑"兜底 |
| 「把节点全关」之后**整份订阅都导不进来** | 策略组只能引用真实存在的组: 节点全关时 `♻️ 自动选择` 不再生成, 而 `🚀 节点选择` 仍无条件引用它 —— mihomo 与 sing-box 都会直接拒载整份订阅 | 选择组的候选列表跟着节点数一起退化 (Clash 与 sing-box 两处) |
| 换机恢复备份 / 手工删证书之后, `nginx -t` 必失败, Trojan 入站被静默跳过 | 证书只在「初始化」那一步兜底过一次; 恢复备份 (备份里只有 `state.json`, 没有 `/etc/letsencrypt` 里的私钥) 这类路径没人管 | 新增 `apply.ensure_cert_files()`, 在生成 Xray / Nginx **之前**跑: 证书不可用就补自签, 并把原因写进落地步骤的 detail |

**二、外部坏数据会把面板打挂 (2 处)**

* `state.json` 里某个对象字段被改坏 (例如 `"reality": null`) → 之后每一处 `.get()` 都变 500。
  `config._merge` 现在只允许"对象字段接对象": 坏数据退化成"字段缺失", 由各接口给 400 或自愈, 而不是整块崩。
* `/api/restore` 只校验 JSON 与校验和, 没校验顶层类型 —— 坏结构会一路走到 500 (而且现网状态可能已被覆盖)。
  现在 `admin` / `reality` / `cert` / `nodes` / `ports` / `chain` 必须是对象, 否则当场 400 且不碰现网。

**三、端口校验两个方向都错了 (3 处)**

改端口以前是"逐个探测这个端口能不能 bind", 于是同时错在两个方向上:

* **该拦的没拦**: 一次请求把两个节点改成同一个端口 (或挪到别的节点正在用的端口、挪到 WS 回环 / Stats API 端口)
  会被放行, 一路拖到落地时才由 `xray -test` 报一句含糊的端口重复;
* **不该拦的拦了**: 两个节点**对调**端口 (8443 ⇄ 8444) 是正常操作, 但逐个探测时看到的是"自己正在监听"
  (同样源于上面那条 bind 语义), 会被直接拒掉。

现在改成在"改完之后的整张端口表"上查重, 并额外守着
`{80, 443, 面板端口, 链式落地端口, 各链式入站端口}`; 只有"这次真的变化且不会腾空"的端口才做绑定探测
(对调时两个端口会一起腾空, 所以放行)。

第三处: 链式入口的**握手探测跑在配置锁外** (起临时客户端 + 真实出网要好几秒), 期间端口可能被别的操作抢走
—— 落地那一瞬间现在会重新确认端口还空着, 被占就重新挑一个。

**验证**: `pytest` 128 → **136 passed** (5 skipped 仍是需要真实 `ZP_XRAY_BIN` 的用例), 新增的 8 条回归分别钉住
上面每一处 (节点全关时订阅可加载 / 重复端口被拦 + 对调端口放行 / 诊断只报别的进程 / 证书丢失自愈 /
坏备份 400 / `state.json` 坏嵌套不崩 / 链式入口探测期间端口被抢走会重挑)。

**已知但这一版没动** (值得单独一轮): `/api/repair`、`/api/restore`、`/api/geodata/update` 仍是**同步**跑
数秒的落地闭环, 与 v2.6.9 给其他改写类接口做的"立刻回执 + 后台任务"不一致 —— 走本机链路访问面板的用户点
这三个按钮, 同样会撞上"重启内核掐断隧道"那个老问题。没一起改是因为它牵扯前端 (repair 的前端要用落地后重跑的
诊断结果) 与会话签发时序 (restore 若处理不好会把刚发出的会话冲掉), 需要配套回归。

### 8.9 v2.6.12: GeoIP 下载不再"点了没反应"

用户反馈:「下载按钮无法正常下载更新所要的数据, 而且也没有对应的交互反馈」。真机上排查后确认问题不在下载
本身 (镜像可达时 1.8s 就下完了), 而在**这条闭环的反馈与时限**:

1. **接口是同步等的**: "下载 28 MB → 校验 → 重新生成配置 → 重启 Xray" 全程压在一个 POST 里。慢线路上
   面板只有一句"下载中… (约 28 MB)", 页面干等; 而成功后重启 Xray 又会掐断"走本机链路访问面板"的浏览器,
   于是那条请求直接失败 —— 用户看到的就是"下载失败", 其实数据已经落好了。
2. **没有时限**: 每个镜像的 socket 超时是 120s, 三个镜像 × 两个文件 = 最坏 **12 分钟**; 真机上更常见的是
   "连得上但不发数据", 那就一直等到超时。这期间用户没有任何可看的东西。
3. **失败原因只在 toast 里闪 2.4 秒**: 回头再看卡片, 只剩"数据未下载"四个字, 完全不知道是镜像不可达、
   被限流, 还是 `xray -test` 校验没过, 只能反复点按钮。
4. **后台自动更新与手动按钮没有互斥**: 两条路径可能同时往 `geo/` 里写, 各自还拿着旧的 state 快照。

改法 (与 v2.6.9 的改配置闭环对齐):

* **改成长任务**: 接口立刻回执 + 后台线程跑"下载 → 校验 → 落地", 前端轮询 `/api/apply/job` 画实时进度条
  —— **第 2/9 步 · 下载 geosite.dat 4.0 MB · 已用 4.5s**, 文案也跟着任务类型变成"正在下载 GeoIP 数据";
* **加时限**: 单源 30s (`geodata.SOURCE_TIMEOUT`), 整体 180s (`geodata.UPDATE_DEADLINE`), 超时如实报
  "总时间超限"并保留现有数据, 不再无限等;
* **失败原因落到状态里**: `geodata.last_error` / `last_attempt` 写进 `state.json` 并随仪表盘下发, 卡片下方
  常驻一行"上次更新失败: …"; 「一键诊断」的 GeoIP 那一项同样带上原因; 审计日志留 `geodata_update_failed`;
* **互斥**: 手动下载与后台自动更新共用 `geodata.UPDATE_LOCK`; 已有任务在跑时, 再点按钮直接接管那个任务的
  进度 (而不是弹一句"已有任务在进行中");
* **不覆盖用户操作**: 下载在配置锁外跑, 结果只并回本次真的写过的字段 (`merge_result`), 用户在下载期间改的
  开关不会被旧快照冲掉。

回归: `pytest` 141 → **144 passed** (新增 8 条: 失败原因可见 / 自检带原因 / 后台任务与进度 / 连点接管同一任务 /
整体超时 / `merge_result` 不覆盖开关 / 与自动更新互斥)。真实浏览器复跑三种线路 (正常 / 拒绝连接 / 只连不发):
正常路径 4.8s 走完 9 步并提示成功; 后两种都能在几秒内给出结论, 且原因留在卡片上。

### 8.10 v2.6.13: 「已连接的落地端」那张卡排版错乱 (借了节点表的列宽)

用户用香港机器做入口、美国机器做落地, 截图上「已连接的落地端」那张卡是一团乱: 绿色的
**出口 IP 192.220.64.127 · 1129.4ms** 药丸折成三行、顶在卡片上, 右边「测速」按钮又压在那句
**链路通, 落地出口 IP …** 的结果文字上; 卡里还有一大片空白。

真机复现后确认不是数据问题, 是**这张卡套错了模板**: `chainEntryCard` 复用了节点表那一行的
`.node-card` 类, 而那个类是给「名称 / 说明 / 地址 / 延迟 / 按钮」五列固定列宽的表行用的:

* 第 4 列只有固定 **116px**, 却要塞下 `出口 IP 192.220.64.127 · 1129.4ms` 这种药丸 ——
  flex 药丸没有 `nowrap`, 在窄列里就折成三行 (55px 高), 于是整行被撑高、药丸像"浮"在卡上;
* 第 5 列只有固定 **176px**, 三个按钮 (测速 / 设为默认出口 / 断开) 实际要 ~207px,
  `justify-content: flex-end` 让它们**往左溢出**到上一列的探测结果文字上 (截图上的「IP测速」就是这么来的);
* 同一套列宽还会把 `经落地 us.i3.pub:8447 · SNI www.…` 和 `hk.i3.pub:8…` 截成省略号;
* `.node-card` 自带 `background: none; border: 0` —— 这张卡连边框都没有, 加上被撑高的行,
  看起来就是"一大片空白里飘着几块字"。

改法:

* 新增 `.chain-entry`: 这张卡自己竖排 (名称 + 开关 / 经落地 / 本机地址 / 探测结果 + 按钮),
  最后一行用 flex 让结果在左、按钮靠右, 窄屏自动换行; 卡面沿用区块内其它卡的扁平样式;
* 名称加 `.nm` 容器, 长名字走省略号 (跟节点表一致);
* `.ping` 药丸加 `white-space: nowrap` —— 任何地方都不许折行成三行绿块 (窄列宁可溢出也不折);
* `scripts/browser_check.cjs` 的三处 `#chain-entries .node-card` 选择器跟着改成 `.chain-entry`,
  并新增 3 条断言钉住这次的问题: **卡片是自己竖排 (display: flex, 没套 5 列网格)** /
  **出口 IP 药丸单行** / **按钮与探测结果不重叠且不越出卡片**。

回归: `scripts/browser_check.cjs` 95 → **98/98 项通过**; 990px 与 420px 两个宽度下实测截图,
药丸都是单行、按钮与结果各占一块, 420px 时按钮换行到下一排 (不再压字); `pytest` 149 项不变。

### 8.11 v2.6.14: GeoIP 按钮"还是有出错"的两个真凶 (前端 2 分钟就放弃 / 撞上自动更新被报成失败)

v2.6.12 把下载改成后台任务之后, 用户反馈"点击下载/更新 GeoIP 数据按钮, 还是有出错"。在真机上把这条闭环
重新量了一遍: **下载本身没问题** —— 镜像全通, 直跑 `geodata.update()` 1.76s 走完, 校验走的是真实
`xray -test` (结论"数据可被 xray 加载"); 面板级 `POST /api/geodata/update` 也是 200 + `{"ok":true}`,
9 步全绿。问题全在**前端怎么读这个结果**:

1. **轮询 2 分钟就放弃, 而且不区分"还在跑"**: `watchApply()` 的上限是 `300 × 400ms` ≈ 2 分钟 (当初是按
   改配置的 2~4 秒定的)。GeoIP 在慢线路上"下载 → 校验 → 落地"完全可能超过 2 分钟, 超时那一轮拿到的
   任务状态是 `running` —— 既不是成功也不是失败, 但旧代码照样报成功、按钮复位。用户回头看卡片还是旧数据,
   只能说"出错了"。现在按任务类型给预算 (**GeoIP 8 分钟 / 改配置 2 分钟**), 并且**还在跑就不收起进度条**
   (以前 4 秒后无条件收起, 等于告诉用户"没了")。
2. **撞上后台自动更新被当成"下载失败"**: 手动按钮与后台自动更新线程共用 `geodata.UPDATE_LOCK`
   (面板起来 90s 后首次检查, 之后每 6 小时一次)。后台正在下的时候点按钮, 后端按约定回 409 —— 这是
   "稍等一下", 不是故障, 但前端无条件 `toast("更新失败: " + e.message)`。现在 409 单独走一条文案
   (**"先等一下: GeoIP 数据正在更新中, 请稍等再点"**), 后端那句提示也一起改写得更像人话。
3. **"重启内核掐断隧道"没在这条路径上兜住**: 下载完要热重载 Xray, 走本机链路访问面板的浏览器会被掐断
   (`e.dropped`)。改配置那条路径从 v2.6.7 起就有 `syncAfterDrop()` 兜底, GeoIP 这条一直没有 —— 断线直接
   报"更新失败"。现在与改配置对齐: 断线后等连接回来, 用 `updated_at` 比对判断"到底更新了没", 再给结论。

顺带修掉一个**与用户问题无关、但会造成线上事故**的缺陷 (就是这轮排查里真踩到的): `nginx_config.write_nginx_conf()`
以前只判断"有没有权限写 `/etc/nginx/conf.d/`"。面板在服务器上是 root 跑的, 权限永远有 —— 于是一个换
`ZP_HOME` 起在别的端口上的**临时实例** (做验证/排查用) 也会顺手把**线上**的
`/etc/nginx/conf.d/zeroproxy.conf` 覆盖成它自己那份 (指向临时目录的证书和端口), 下次 reload 就让 nginx
起不来。现在先过一道 `services.is_prod()`: 非生产环境一律只写 `$ZP_HOME/nginx/`。

另外把下载源从 3 个扩到 5 个: 同一个 jsdelivr 挂在不同 CDN 边缘后面 (Fastly / Gcore / Cloudflare),
走的是完全不同的网络路径, 某一条被限速时另外几条往往还通 (真机实测 `gcore` / `testingcf` 均返回 206)。

回归: `scripts/browser_check.cjs` 98 → **100/100 项通过** (新增 [3b] 两条: 撞上后台自动更新时提示
「等一下」而不是「更新失败」/ 这之后按钮自己恢复可用); `pytest` 149 → **150 项通过** (145 passed + 5 skipped,
新增一条: 非生产环境绝不写 `/etc/nginx/conf.d/` 的 nginx 配置)。

另外新增 `scripts/geo_slow_check.cjs` (+ `scripts/geo_slow_panel.py`): 起一个"GeoIP 下载要 150 秒"的
本地面板, 用真实浏览器在**第 135 秒**采样 —— 这条线才是这次真正要钉住的东西 (旧版此时早已收工并报过
成功)。实测 150s 场景 **6/6 项通过** (t=135s 进度条仍在 `第 2/9 步 · 下载 geosite.dat · 已用 135.3s` /
全程没有提前报成功 / 按钮保持"下载中…" / 跑完给的是「GeoIP 数据已更新并生效」/ 卡片刷成
`0 天前更新 · 分流已启用` / 结论留 4 秒后进度条收起、按钮复位), 短跑 `ZP_SLOW_SECS=5` 为 3/3。

### 8.12 v2.6.15: 终于抓到那句报错了 —— `OSError: [Errno 18] Invalid cross-device link`

用户贴出了 toast 原文:

```
更新失败: OSError: [Errno 18] Invalid cross-device link:
  '/tmp/zp-geo-dl-16xolgmr/geoip.dat' -> '/opt/zeroproxy/geo/geoip.dat'
```

**根因**: 下载是"先落到临时目录, 校验收全后再 rename 到位"的, 而临时目录建在 `tempfile` 的默认位置
(`/tmp`)。`rename(2)` **不能跨文件系统** —— 有些机器的 `/tmp` 是单独挂载 (tmpfs, 或容器里的
overlay 层), 于是 `os.replace()` 直接从 `/tmp` 搬到 `/opt/zeroproxy/geo` 就报 `Errno 18`:
**下载全程成功, 最后一步一步都落不了地**。这也解释了为什么之前的排查在面板那台机器上"怎么试都正常"
(`/tmp` 与 `/opt` 在同一个文件系统上, 复现不出来), 而用户每次点都失败。

复现与验证 (用一块 ramdisk 充当"另一个文件系统", 同一份数据跑两版代码):

| | 代码 | `TMPDIR` | 结果 |
|---|---|---|---|
| A | v2.6.14 (线上跑的) | ramdisk | `OSError: [Errno 18] Cross-device link: '/Volumes/ZPEXDEV/zp-geo-dl-814c84uh/geoip.dat' -> '…/geo/geoip.dat'` |
| B | 本次修复 | ramdisk | `update ok: True` — `geoip.dat 1171 KiB; geosite.dat 1171 KiB`, 两个文件都到位 |

**改法** (两处):

1. **staging 目录建在目标目录里** (`tempfile.TemporaryDirectory(dir=geo_dir())`), 于是
   `os.replace` 永远是同盘 rename —— 既保留了"要么旧文件要么新文件"的原子性, 也不再需要把 28 MB
   抄来抄去;
2. **兜底 `atomic_install()`**: 万一 staging 还是在别的文件系统上 (有人改了 `TMPDIR`、挂载点变了),
   捕获 `errno.EXDEV` 后退化成"先拷到目标同目录的临时名, 再 rename", 而不是把 `Errno 18` 甩给用户。

顺带修掉两个让这条报错"查不出原因"的缺陷:

* **意外异常没落进 state**: `update()` 自己 `return False` 的失败会被写进 `geodata.last_error`,
  但**抛异常**的失败 (Errno 18 就是) 走的是 `_run_geo_job` 的兜底分支, 那条路径以前只把错误交给
  任务表 —— toast 闪 2.4 秒之后, 卡片上只剩"数据未下载", 诊断里也查不到。现在抛异常同样写
  `last_error` + `geodata_update_failed` 审计;
* **中断的下载会留垃圾**: 面板在下载途中被升级/重启时 `TemporaryDirectory` 的清理不执行, 一个
  几十 MB 的临时目录就留在 `geo/` 里。下一次下载开始时会顺手收掉超过 1 小时的残留。

回归: `pytest` 150 → **154 项** (149 passed + 5 skipped, 新增 4 条: staging 必须在 geo 目录里 +
中断残留会被清掉 + `atomic_install` 的 EXDEV 兜底 + 抛异常也要落进 state 与诊断); 同一条
`scripts/geo_slow_check.cjs` 复跑不变。

### 8.13 v2.6.16: 「操作记录」板块 —— 中文动作名 / 分类筛选 / 游标分页 / 合并计数 / 归档

原来的「操作记录」只是仪表盘上跟在系统卡后面的一行文本: 一长串英文代号 (setup / apply /
login_failed …), 混在一起不分类, 看不出哪条失败、哪条影响面大, 条数一多也没有翻页 —— 更早的
还直接从 200 条的环形缓冲里被挤掉, 无声无息。这一版把这块做成一个独立的、能查的板块。

**技术逻辑 (服务端)**

* **id 游标分页**: 每条记录带一个单调递增的 `id` (`state.audit_seq`)。面板翻页用
  `GET /api/audit?before=<上一页最后一条 id>`, 而不是 offset —— 翻页期间随时会来新记录, offset 会
  让第二页里混进已看过的条目 / 漏掉新条目; 老的 `state.json` 里没有 id 的记录在 `load_state()`
  时由 `ensure_audit_ids()` 按原顺序补齐 (补号只推进缺口, 新记录接着往下排)。
* **动作登记在服务端** (`config.AUDIT_ACTIONS`): 22 个动作 → `(中文名, 分类)`。面板只负责画, 以后
  新增动作不会在界面上留一串看不懂的英文代号。
* **合并计数**: 同一条记录 (同一 action + detail + actor) 在 60 秒窗口内重复只累加 `count`, 不再
  追加新条目 —— 被扫描时几百条一模一样的 `login_failed` 会把 500 条的缓冲刷满, 把真正重要的操作
  挤出去。被合并掉的那次不占 id, 面板上的序号才是连续的。
* **溢出归档**: 超过 500 条的老记录不再无声丢弃, 按原顺序逐行写进 `data/audit.log` (NDJSON; 超过
  1 MB 轮转成 `.1`), `audit_dropped` 如实计数, 面板提示"更早的记录滚动保存在服务器 <路径>"。写归档
  失败不影响主流程 —— 审计是"尽量留痕", 不该让一次登录失败因为它报 500。
* **分类 / 关键字 / 只看失败**: `facets` (各分类条数) 统计的是**未筛选**的存量, 所以筛选按钮上的
  数字不会随点击跳来跳去; 分类与关键字是叠加的。失败判定认 `*_failed` 之外那几个写法不规则的
  (`login_failed` / `geodata_update_failed`); `setup` / `restore` / `update` / `logout_all` /
  `chain_delete` 这些不可逆动作单独标 `risk`。

**显示 (前端)**

* 独立的「操作记录」卡片 (侧栏导航带角标: 有失败就显示失败数, 否则显示保留条数): 分类 chip (带条数) +
  关键字搜索框 + 「只看失败」勾选 + 刷新 / 回到最近 + 分页「加载更早」。
* 列表按**天**分组 (今天 / 昨天 / 具体日期, 日期条 sticky), 每行 5 列: 成败点 · 时间 · 「**中文名** ◆风险 ×N `英文代号`」· 详情 · 来源。
* 默认视图直接用仪表盘顺带下发的 20 条 + 条数 (零额外请求, 跟着 20 秒自动刷新走); 一旦筛选 / 搜索 /
  翻页就切成自己按 id 游标拉 `/api/audit`, 并且**不被自动刷新覆盖** (点「回到最近」清掉筛选回默认)。

**回归**: `pytest` 154 → **162 项** (157 passed + 5 skipped, 新增 8 条: id 单调递增且窗口内重复
合并计数 / 游标分页不重不漏 / 筛选只影响条目而 facets 保持存量 / 溢出滚进 `audit.log` 且计数正确 /
老 state 加载补 id / 风险与失败标记 / `/api/audit` 未登录 401 / 仪表盘与独立接口的视图字段);
`scripts/browser_check.cjs` 100 → **109 项** (新增 [3i] 操作记录: 中文名 + 代号 / 按天分组 /
×2 合并计数 / 只看失败 / 分类筛选 / 关键字穿透详情 / 回到最近)。

### 8.14 v2.6.17: 链式代理提速 —— 内层换 UDP (QUIC), 顺手拆开被误读的延迟

用户反馈「链式代理两台机之间的连接速度有点慢, 是程序的技术逻辑问题吗」。把这条链拆开量过之后,
**结论是: 不是转发代码的问题, 是"多了一跳"这件事本身的代价, 加上默认内层走 TCP over TCP**。

* **转发本身不慢**: 在本机回环上用面板自己的配置生成器摆了「客户端 → 入口 → 落地」(三个真实 Xray 进程)
  拉同一个大文件 (`work/zp_chain_throughput.py`): 直连一个节点 **807 MB/s**, 两层链式 **795 MB/s**
  (只差约 1.5%), 内层换 QUIC 是 **832 MB/s** —— 面板生成的入站/出站/路由规则几乎没有额外开销,
  **慢的不是这段代码**。而真机上那条跨洋链**单流只有 ~62 Mbps (≈7.7 MB/s), 4 并发才 147 Mbps**,
  差了两个数量级 —— 瓶颈在网络路径, 不在 CPU, 也不在转发代码。
* **多一跳 = RTT 变成两段之和**, 跨洋那一跳 (实测 170-200ms) 直接叠在体感上; 这部分是物理距离, 改代码改不掉。
* **真正能治的那个瓶颈是"内层也是 TCP"**: 默认的 Reality 内层把一条 TCP 隧道装进另一条 TCP 里,
  外层看不到内层的分段边界, 两层各自重传、各自做拥塞控制, 互相拖累 (TCP-over-TCP meltdown)。
  回环上无所谓 (RTT ≈ 0), 一到长肥管道就现原形 —— 单流吞吐被压在地板上。
  **顺带说清一件反直觉的事: 这种链上加多路复用 (mux) 只会更糟**, 所有流挤进同一条 TCP,
  丢一个包全场一起等。本项目因此**刻意不加 mux**。

**这一版做的事**

* **内层可换 QUIC (Hysteria 2) —— 治本的那条**。落地端可以额外开放一条 UDP 入站, 入口端用面板托管的
  hysteria 客户端把「入口 → 落地」这一跳的承载换成 QUIC: UDP 承载 + 自己的拥塞控制, 没有双层 TCP
  重传互相等待, 跨洋长肥管道上单流吞吐明显好转 (带宽充足时还能开 Brutal 固定速率)。
  * 配对码升到 **v2**: Reality 那组参数挪进 `r`, QUIC 凭据放进 `y` (`hy_port` / `hy_password` / `hy_sni`)。
    **老码 (v1) 照样认**, 只是选不了 QUIC —— 面板在前端就能解出配对码版本, 没 QUIC 凭据时下拉框直接置灰并说明原因。
  * 落地端的 QUIC 服务端 / 入口端的 QUIC 客户端**都由面板托管** (子进程 + 20 秒一轮的看门线程),
    不加 systemd 单元: 本地开发与生产走同一条代码路径, 老部署升级完即可用, 崩了由看门线程拉起。
  * 证书按 SNI 自签 (hysteria 服务端**按 SNI 选证书**, SNI 与 SAN 不匹配会直接 `tls: internal error`),
    SAN 变了自动重签; 客户端 `insecure: true` (自签场景, 与 Xray 那侧同理)。
  * 切换是**逐条**的: 卡片上「改用 QUIC 内层 / 改回 Reality 内层」, 不必删了重建。
* **把被误读的延迟拆开**。原来卡片上只有「出口 IP …· 3.1s」这一种数字, 那是**整段探测耗时**
  (起临时客户端 + 经链问一次回显服务), 天然是秒级数字, 用户会当成延迟。现在分开:
  **「链路 xxx ms」= 入口→落地这一次 TCP 握手**, 才是用户体感的那一跳; 探测总耗时挪进说明文字。
  (QUIC 内层是 UDP, 没有"TCP 握手 RTT"可量, 该位置显示传输方式。)
* **TCP sockopt**: 各主力入站与链式入口出站补上 `tcpFastOpen` / `tcpNoDelay` / `tcpKeepAliveInterval: 15` ——
  去掉 Nagle 攒包、缩短半开连接的察觉时间、重连时省掉一次握手 RTT。
* **重启后自动预热**: 实测第一次经链出网有约 5 秒冷启动 (已排除 DNS / 伪装目标可达 / MTU / 裸端口探测,
  判定为 Xray Reality 首次建路的内部行为)。现在重启内核后**后台**把主力入站 + 每条启用中的链式入站
  各探一次 (全走 `127.0.0.1`, 20 秒预算, 永不抛异常), 把这段冷启动吃掉; 写回前还校验 `ZP_HOME`
  没变过, 免得污染另一份状态的测试实例。
* **落地机怎么选 (代码改不掉的那一半)**: 链式代理的延迟 ≈ 客户端→入口 + 入口→落地, 所以**落地机的
  位置比带宽重要**; 优先选与入口同大洲 / 同骨干的机房, 别为了"落地在美国"而横跨两个大洋。
  跨洋不可避免时, 这条链的内层请开 QUIC。

**怎么用 (内层 QUIC)**

1. 落地端: 填好内层 QUIC 端口 → 勾「同时开放内层 QUIC (Hysteria 2)」→ 生成配对码;
   **别忘了在云安全组放行这个 UDP 端口** (面板的提示语里会写清是哪个端口)。
2. 入口端: 粘贴配对码 → 「内层传输」下拉里的 QUIC 变成可选 → 「连接并测试」。已经建好的链,
   在卡片上点「改用 QUIC 内层」逐条切。
3. 依赖: 需要本机有 `hysteria` 二进制 (面板自带检测, 没有就把 QUIC 选项置灰并说明), 版本 ≥ v2.12。
   QUIC 默认关闭 —— 老部署升级完行为不变, 要提速才去开。

**回归**: `pytest` 162 → **175 项** (169 passed + 6 skipped, 新增 13 条: 入站/出站都带上 TCP sockopt /
探测改用一整段总预算而不是每步各等一次 (原来最坏 18 秒) / 预热覆盖面 (主力入站 + 每条启用中的链) /
预热结果落进审计 / v2 配对码带 QUIC 凭据且坏字段被逐一拒绝 (参数化) / 关闭落地端时 QUIC 开关与
`hy_password` 一起作废 / 入口端传输切换的接线 / 缺 QUIC 凭据或没有 hysteria 二进制时必须拒绝 /
两个 QUIC 进程起了能停);
`scripts/browser_check.cjs` 109 → **116 项** (新增: 落地端的「内层 QUIC」端口 + 开关 /
入口端的「内层传输」下拉 / v1 码下 QUIC 置灰并说清原因 / 前端能解出配对码版本 (v1 / v2 / 非码返回 null) /
v2 码下 QUIC 可选 / 卡片 meta 标出内层传输且 v1 码不给 QUIC 切换按钮 /
**「链路 187ms」与「探测用时 3.1s」分开显示**)。

### 8.15 v2.6.22: GeoIP 数据"版本"可见 + 内核升级交回用户勾选

用户提的两件事: 「GeoIP 数据应该有个版本信息显示, 不然用户不知道究竟是否已经正确更新了」,
以及「Xray 核心、Hysteria 2 版本是否也需要智能自动化更新」。第二件是个**判断题**, 结论写在下面。

**问题一: 数据版本为什么以前说不出来**

`geoip.dat` / `geosite.dat` 里**没有任何版本字符串** —— 只有体积和修改时间, 而数据集**一天一版**,
日常更新在体积上完全看不出来 (几十字节的差异)。所以"更新成功了吗"以前只能回答"我下载了",
回答不了"我这份是最新的"。

现在版本从两处上游信息拼出来, 都写进 state、由 `GET /api/geodata/check` 刷新:

* **人类可读**: 仓库 `release` 分支最新提交的日期 + 短 sha (`api.github.com/repos/.../commits/release`,
  拿不到时走 gh-proxy 兜底) → 面板显示 `数据集 2026-09-29 (ef3bc79)`。**这才是"哪天的数据"**。
* **内容指纹**: 仓库随数据集一起发布的 `<文件>.sha256sum` (几十字节), 与本地文件实际 sha256 比对 ——
  面板显示 `geoip.dat 3cf2236c · geosite.dat 51211fde`, 更新前后对一眼就知道有没有换过。

结论是**三态**而不是两态: 「已是最新」/「⚠ 上游有新版本」/「未能核对上游」。三态是刻意的 ——
镜像不可达时说"已是最新"是撒谎, 说"有新版本"是误报; `up_to_date=None` 与 `False` 在后端就分开
(`check_remote()` 的返回值), 面板也分开显示。卡片上任何时刻还留着"上次更新失败的原因"。

**问题二: 顺便治掉"每 7 天白下 28 MB"**

以前每 7 天无条件重下 geoip + geosite (约 28 MB), 而**绝大多数日子里上游内容根本没变** ——
用户付出流量和时间, 换到一句无从验证的"已更新"。现在 `update()` 的第 0 步是**核对**:
先取那两个几十字节的校验值, 一致就直接返回「数据已是最新 (与上游校验值一致, 未重新下载)」,
只有内容真的变了才下载。`POST /api/geodata/update?force=1` 保留强制重下的兜底。
下载完成后还会再对一次账: 若 CDN 边缘仍在吐缓存版本 (jsDelivr 对 `@release` 的 s-maxage 是 12 小时),
`up_to_date` 如实置 False 并在结论里提示 —— 不再出现"点了更新、显示已是最新、其实拿的是旧数据"。

TTL 也随之改成从**最后一次核对**起算 (`max(updated_at, checked_at)`): 内容没变时我们不会重写文件,
若只看"写文件的时间", 数据明明核对过也会被反复判为过期。

**问题三: 内核 (Xray / Hysteria 2) 要不要自动升级 —— 不, 但给出口**

**默认不自动升, 理由是配置语义会变**: 这个代码库已经为此踩过好几次 —— Xray 25 移除
`allowInsecure`、证书字段从 `certificate` 改名 `certificateFile`、REALITY 密钥从 Ed25519 换成 X25519、
geo 数据加载策略收紧 (缺文件直接构建失败)。这些都是**内核版本一换、面板生成的配置就变味**的类型,
而面板没有能力替用户判断"换了之后你那些客户端还认不认"。这种风险不该由「程序更新」按钮顺手承担。

但也**不该不给出口**, 所以做成了一个显式开关:

* 面板「程序更新」卡片多一行「同时升级 Xray / Hysteria 2 内核」勾选框,**默认不勾**, 只在能升级时显示;
  旁边直接显示**当前内核版本** (取仪表盘的 `system.xray.version` / `system.hysteria2.version`) ——
  要判断"要不要升", 至少得先看得见自己在跑什么。
* 勾上之后: 确认弹窗会把「升级 Xray / Hysteria 2 内核」作为**独立一步**列进计划, 并说明失败会保留现有版本;
  `POST /api/update` 收 `{"core": true}` → `update.start(core=True)` → 透传 `ZP_UPDATE_CORE=1` 给 `upgrade.sh`
  (走 systemd 时用 `--setenv`, 兜底走 `Popen(env=...)`)。这条链路任何一环静默丢掉开关,
  都会变成"我勾了却没升 / 它自己升了", 所以回归里专门钉住了它。

**顺手修掉的一个真 bug (它正是"更新完要手动点重新加载"的元凶)**

v2.6.21 修了自动重载的**判据**, 但 `doUpdate()` 里另有一个更早的错: `S.updateInfo = { ...updateInfo, ... }`
引用了**不存在的变量** `updateInfo`。于是每次点「一键更新」: POST 已经成功、升级已经在跑, 赋值却抛
`ReferenceError` → 被同一个 `try` 的 `catch` 吞成一句"无法开始升级: updateInfo is not defined",
**轮询根本没启动** —— 用户看到的是报错, 升级在后台照跑, 页面再也不会自己刷新, 只能手动点按钮。
现在改成 `...(S.updateInfo || {})`, 并把这段来龙去脉写在代码注释里。

**回归**: `pytest` 175 → **182 项** (182 passed + 6 skipped, 新增 7 条: 数据版本进入 `/api/geodata/check`
与仪表盘 payload / 内容一致时**跳过下载**但仍刷新核对时间 / 上游换版时如实报"有新版本" /
校验值取不到时是 `None` 而不是 `False` / TTL 从最后一次核对起算 / 内核开关的传参断言
(勾选 → `ZP_UPDATE_CORE=1`, 不勾 → `0`));
`scripts/browser_check.cjs` 131 → **135 项** (新增: GeoIP 数据版本行存在 / 核对结论进 toast /
版本行显示「数据集 2026-09-29 (ef3bc79)」与文件指纹 / 内核开关存在且在不能升级时收起)。

### 8.16 v2.6.24: 三处"界面说的和实际不一样" (+ 堵掉镜像缓存那个老坑)

用户报的三个问题都属于同一类:**界面在说一件不是真实情况的事**。

* **顶部「健康节点」的灯不跟着节点开关走**。那排小灯的颜色直接取 `service_state`,
  而 Xray 是一直在跑的 —— 所以把某个协议的节点开关关掉之后, 那个端口已经没有东西在监听,
  灯还是绿的 (节点卡里那列状态文字也一样写着"运行中")。现在灯看的是**节点自己的状态**:
  关掉的节点 = 灰灯且不呼吸 (新增 `.dot.off`, 而不是复用"警告"的黄色), 启用中的才按服务状态
  给绿 / 红 / 黄, 状态文字跟着变成「已停用」。灯亮着就必须代表"这个协议现在真的能用"。
* **顶部 IP 卡片只有落地 IP, 且不能复制**。原来标题是「落地出口 IP」, 只有链式落地那一个地址,
  而"本机公网 IP"(用户要填进客户端的那个) 面板里无处可查。现在标题是「出口 IP」: 大号数字是
  **当前实际的出口**(没挂链就是本机), 下面一行同时给出 `本机 <公网 IP>` 与链式信息,
  **两个地址都能点击复制** (虚线 + hover 高亮; CSP 禁止内联事件, 所以走 data 属性 + 渲染后绑定)。

  * 本机公网 IP 从哪来: 云主机的公网 IP **不在网卡上** (NAT / 弹性 IP, 网卡上只有 10.x 内网地址),
    所以只能直连一个回显服务问一次 (`api.ipify.org` → `ip.3322.net` → `ifconfig.me`) ——
    读回来的正是"客户端连过来时看到的那个 IP"。缓存 1 小时、在后台线程里读 (启动时先读一次,
    不让用户打开面板先看到一片"—"), 失败时**保留上一次的好值**并把重试安排在 5 分钟后
    (不是等满一小时)。读不到就显示"— / 读取失败", 绝不编一个地址出来。
    `ZP_PUBLIC_IP=0` 可整体关掉这个出网请求 (回归测试就是关着的)。
* **链式代理「内层传输」下拉里的 QUIC 点不动**。先说结论: 那个置灰**不是 bug** ——
  QUIC 能不能选由**配对码**决定 (落地端勾了「同时开放内层 QUIC」才会把 QUIC 凭据写进码里,
  见 8.14)。真正的毛病是**它一个字都不说**: 配对码还没粘贴时那行提示是**空白**的,
  用户点开下拉只看到一个灰选项, 只能判断"下拉坏了"。现在:
  * 选项文字自己带原因 —— `QUIC / Hysteria 2 (UDP) —— 需要落地端开启内层 QUIC` /
    `—— 本机缺少 hysteria 二进制`;
  * 下面的提示在**四种**情况下都有话说 (没粘码 / 码里没凭据 / 有凭据但本机没装 hysteria / 可以选),
    并且每次都给出**下一步怎么做** ("在落地端勾上它并重新生成配对码, 再回来粘贴");
  * 落地端卡片在本机没有 hysteria 时直接标注「勾了也起不来」, 免得用户对着一个空端口排查。

**顺手堵掉一个老坑: 刚发完版面板却说"已是最新"**。版本检查原来是"第一个镜像成功就返回",
而第一个镜像 `raw.githubusercontent` 的缓存最长 —— v2.6.23 发布后实测它还在吐 2.6.22,
而同一次检查里 `gh-proxy` 已经是 2.6.23 (README §8.2 早就记过这个现象)。现在四个镜像
**并发**问一遍, 取其中**版本号最高**的那个 (仍然全部失败才算失败); 并发是为了让总耗时
≈最慢的那个镜像, 而不是四个之和。实测: 同样的时刻, 旧逻辑给 2.6.22, 新逻辑给 2.6.23。

**回归**: `pytest` 182 → **185 项** (185 passed + 6 skipped, 新增: 仪表盘下发
`system.server.public_ip` 且离线环境如实给空值 / 回显读取与失败重试的缓存语义 /
版本检查在镜像缓存不一致时取最新的那个);
`scripts/browser_check.cjs` 135 → **141 项** (新增: 关掉节点后顶部那排灯熄灭成灰且其余不受影响 /
节点卡状态文字变「已停用」/ 没粘配对码时就写清 QUIC 为什么点不了 /
落地端说清本机有没有 hysteria / 出口 IP 卡片同时给出落地 IP 与本机 IP 且都能点复制)。

### 8.17 v2.6.25: 面板设置页 —— 改账号 / 换域名 (带自动化部署与平滑跳转)

用户报的缺口: **面板没有一处能改管理员账号密码、也没有换域名的地方** —— 域名只在
初始化时填一次, 之后想换就只能重装。

新增「面板设置」板块 (侧栏一个新锚点, 两张卡), 两件事都做成了正经的闭环。

**管理员账号**

* 用户名 / 当前密码 / 新密码 / 确认新密码, 保存时后端**先验当前密码** (面板 cookie
  被偷走一个也改不了密码), 用户名与密码格式沿用初始化那套校验。
* 改密码会把**其它设备**踢下线, 当前这台保持登录 —— 否则用户自己也会掉出去。
  「退出其他设备」是单独一个按钮, 想全踢就点它。
* **刻意不动节点凭据** (VLESS UUID / Trojan 与 Hysteria 口令都是初始化那一刻定下、
  并写进订阅里的): 改这里只影响"谁能登进面板"。否则改个密码就把所有客户端踢下线,
  用户只会以为是改密码改坏了。

**面板域名 (换域名 = 一次带跳转的自动化部署)**

输入新域名 → 确认弹窗逐条列出会做什么 → 后台跑完整闭环:

1. **预检**: 新域名解析到本机了吗 (解析不到 / 指向别处**当场拒绝**, 一个字节都不改);
2. **签发证书**: certbot webroot 签 Let's Encrypt (最长 300 秒, 跑在配置锁**外面**,
   不把整个面板按住); 生产环境拿不到受信任证书就直接中止 —— 绝不把证书降级成自签;
3. **重写配置并热重载**: 域名 / 证书 / nginx / xray / hysteria 一起换 (复用
   `apply.reapply` 那条 6 步闭环);
4. **验证**: 从本机按浏览器的方式访问 `https://新域名:端口/api/info` (DNS + 证书 +
   端口一次验完)。**任何一步失败都整份回滚** (域名 / 证书 / 配置退回原样并重新落地),
   面板绝不该因为一次换域名而彻底进不去;
5. **平滑跳转**: 前端盯后台进度, 老地址一断 (nginx 换过去了) 就转而探测新地址,
   通了就 `location.replace` 过去 —— 不再让用户自己拼地址。

跳转的"丝滑"靠一张**一次性交接票据**: 换域名时后端签一张 `zph_…` (单次有效,
10 分钟过期), 跳转 URL 带 `?handoff=`; 新域名上的页面开机第一件事就是拿它换会话
(`POST /api/session/handoff`), 所以**不用重新登录**。票据用完即焚, 而且进页面就
从地址栏抹掉; 万一过期, URL 里还带 `?user=` 把用户名预填好 (密码绝不会进 URL)。

输入容错: `https://Proxy.example.com:8899/panel` 这种整条粘进来也能认 (去协议 /
去端口 / 去路径 / 转小写 / 去末尾的点), 前后端同一套规则。

两处诚实的提示 (都在卡片上写着): 换完之后**订阅地址与节点地址都变成新域名**
(客户端要重新导入订阅), **已经发出去的链式配对码里写的是旧域名**(需要重新生成)。
另外本地开发环境没有 nginx / 公网入口, 部署照常落盘但**不跳转** —— 跳到
`https://新域名:端口` 只会把人扔到一个打不开的地址。

**回归**: `pytest` 185 → **191 项** (新增 6 条: 改账号必须先验当前密码 / 改完旧密码
失效而节点凭据不变 / 用户名密码校验 + 踢其它设备 / 换域名预检不过就一个字节都不改
(含整条 URL 粘进来的归一化) / 部署成功且订阅地址与节点地址一起换、交接票据单次有效 /
落地失败整份回滚到原域名);
`scripts/browser_check.cjs` 141 → **151 项** (新增 [3j]: 侧栏入口与两张卡 / 用户名预填 /
错误当前密码被拒 / 改用户名侧栏同步 (改回) / 域名框拒收 IP / 确认弹窗列出步骤与回滚 /
取消不改动 / 本地开发环境不跳转到打不开的地址)。

### 8.18 v2.6.26: 终端快捷管理 `z` —— 忘记面板密码时的兜底入口

用户提的缺口: **面板密码只能在面板里改, 忘了就彻底进不去**; 而"在线更新"那颗按钮
也在面板里。所以装一个 SSH 就能用的快捷命令:

```
$ z

==============================================================
 ZeroProxy 终端管理
 面板   https://proxy.example.com:8899
 账号   admin
 版本   v2.6.26
 服务   zeroproxy 运行中
--------------------------------------------------------------
 1) 修改面板账号 / 密码
 2) 在线更新到最新版本  (与面板「一键更新」同一条路径)
 0) 退出
==============================================================
请选择 [0-2]:
```

设计上守三条:

* **走与面板同一条代码路径**, 不另起一套: 改密码用同一份
  `account.apply_credentials` (同一套用户名 / 密码校验、同一份
  `crypto.hash_password`、同一个 state.json), 更新用的是面板那颗按钮调的**同一个
  `upgrade.sh`**。逻辑写两遍迟早会漂 —— 于是把凭据相关的规则抽成了 `account.py`,
  面板的 `POST /api/account` 与终端 `z` 都调它 (面板那次改动的行为不变, 回归全绿)。
* **这条路不要求旧密码**: 它本来就是为"忘了密码"准备的, 而 SSH 里的 root 已经握着
  state.json 的完全控制权, 再要一次旧密码纯属自找麻烦。所以改完密码会把**所有**
  登录会话作废 (面板那条路只踢其它设备, 留着当前这台), 并写一条
  `account_update_cli` 审计 —— 事后能看出这次是"从终端改的"。
* **不碰节点凭据**: VLESS UUID / Trojan 与 Hysteria 口令一个都不动, 客户端不受影响。

装法: `install.sh` 与 `upgrade.sh` 都会调 `python -m zeroproxy.cli install-shortcut`
生成 `/usr/local/bin/z` (内容里写死 `ZP_HOME`, 并注入 `PYTHONPATH`, 所以从任何目录敲
都能用)。**`z` 已被别人的东西占用时不覆盖** (比如 zoxide), 只装长名字 `zeroproxy`
并打印说明 —— 免得踩掉用户环境里别的东西。`uninstall.sh` 也只删我们自己装的那两个。
命令还带子命令, 方便脚本化: `z passwd` / `z update` / `z status`。

面板「面板设置 → 管理员账号」卡片上也写了这条路 (忘了密码的人根本不知道有它)。

**回归**: `pytest` 191 → **200 项** (新增 9 条: 菜单列出用户要的三项 / 非法选项会被拒 /
改密码不要求旧密码且旧会话全作废、节点凭据不变 + 审计 / 密码太短与两次不一致都不落盘 /
更新走的是同一个 upgrade.sh / 没有 upgrade.sh 时说清怎么补 / 生成的 z 命令真能跑
(ZP_HOME 与 PYTHONPATH 注入、参数原样透传) / `z` 被占用时不覆盖 / 安装·升级·卸载三条
路径都认得它);
`scripts/browser_check.cjs` 151 → **152 项** (账号卡片上写明这条兜底路)。

### 8.19 v2.6.27: `z` 在真机上 command not found —— 把安装路径挑对, 并留一条一定敲得动的

2.6.26 上线后用户在服务器上敲 `z` 得到 `command not found`。这一版把"装不上/敲不动"
的所有已知成因一次堵掉:

* **不再只认 `/usr/local/bin`**。真机上见过 root 的 `PATH` 里没有它 (极简镜像 / 自定义
  PATH), 那样文件装好了、敲 `z` 依然是 command not found —— 用户看到的就是"没装上"。
  现在按 **`ZP_BIN_DIR` → `/usr/local/bin` → `/usr/bin` → PATH 里第一个可写的** 依次挑,
  而且标准目录必须是**已经在 PATH 里的那个**才会被选中。
* **面板目录里永远放一份 `$ZP_HOME/z`**: 上面几条都没命中时, 这一份一定敲得动。
* **装完自己检查一遍 PATH**, 不在就当场说清 (而不是等用户敲完来猜):
  `! /usr/local/bin 不在 PATH 里 —— 敲 z 可能报 command not found`, 并给出两个现成用法。
* 「面板设置 → 管理员账号」卡片上的提示也带上了兜底路径: 敲 `z` 提示 command not found
  时用 `<面板目录>/z` (同一支命令, 路径由仪表盘下发)。

**回归**: `pytest` 200 → **202 项** (新增: 装到 PATH 之外的目录时必须给出提示与兜底路径 /
选目录的优先级 —— 标准目录优先但必须在 PATH 里、都不行时退到 PATH 里第一个可写的);
`upgrade_sim` 全部通过 (演练里那条"升级过程中把 z 装好"的断言一并覆盖)。

### 8.20 v2.6.28: 侧栏「链式代理」与「高级 / 分流」点下去跑错板块

用户报的: 侧栏这两个按钮对应的**页面顺序是反的**。

原因很直白 —— 两份顺序表各改了一处: 侧栏写的是 `链式代理 → 高级 / 分流`,
而 DOM 里 `#sec-adv`(高级 / 分流) 排在 `#chain-intro`(链式代理) 前面。于是:

* 点「链式代理」会越过「高级 / 分流」才到目标 (中间的板块顺序与菜单对不上);
* 滚动高亮更明显 —— 顺着往下滚时先亮「高级 / 分流」再亮「链式代理」, **往回跳**。

这一版把板块顺序调成与菜单一致 (链式代理在前, 高级 / 分流在后), 并给这类"两份顺序表"
的错位加了两道锁:

* `pytest`: 解析 `index.html`, 断言侧栏锚点顺序与对应板块在 DOM 里的先后完全一致
  (顺带检查锚点都能找到、没有两个锚点指向同一个板块);
* `browser_check.cjs`: 在真实页面上量每个锚点的文档坐标, 断言它们单调递增 ——
  这条能抓住"菜单对、页面错"以及将来任何一次板块搬家。

**回归**: `pytest` 202 → **203 项**; `scripts/browser_check.cjs` 152 → **153 项**。

### 8.21 v2.6.29: 按分支下载的代码快照会被 CDN 缓存 —— 刚发完版就升级会装到旧版本

查侧栏那个问题的时候发现的: `https://github.com/<repo>/archive/refs/heads/main.tar.gz`
在推送之后**仍有一小段时间返回上一个提交的内容** (实测: 刚推完 2.6.28, 从那个地址拉
下来的还是 2.6.27)。而 `install.sh` / `upgrade.sh` 正是从它下载代码的 ——
于是"我刚说已推送 → 你去升级"这条路可能装到**上一版**, 面板上显示成
`v2.6.28 → v2.6.28`, 用户以为升级没生效。两处一起改:

* 先 `GET /repos/<repo>/commits/<ref>` 拿到**提交 SHA**, 再下
  `archive/<sha>.tar.gz` —— 不可变快照, 不存在"是不是最新的"这个问题;
* 拿不到 SHA (GitHub API 被挡 / 触发限流, 本机实测就撞到过 403) 时退回原来的
  tag → 分支 → API 三级兜底, 但给分支 / tag 的地址带上 `?t=<时间戳>` **强制回源**
  (query 进了 CDN 缓存键, 于是拿到的是最新提交)。

**回归**: `pytest` 203 → **204 项** (新增一条: 两个脚本都必须先解析 SHA 再下载,
且退路带破缓存参数)。

### 8.22 v2.6.30: 节点卡下面那句说明被省略号截断 (窄屏尤其明显)

用户反馈: 每个节点下面解释"这个协议是干什么的"那句话, 文字一多就被截断, 也不美观。

两个原因叠在一起:

* 那句话是 `white-space: nowrap` + 省略号 —— 一行放不下就直接切掉 (整句在 `title`
  里, 但手机上没有 hover 可看);
* 节点卡是**五列固定网格** (名称 / 地址 / 握手 / 流量 / 按钮), 窗口一窄各列一起被压,
  名称列只剩几十像素, 于是本来能折行的空间也没了 —— 用户截图里那句
  「新一代 HTTP 形态传输, 特征最接近普通网站 (…」正是这么来的。

改法:

* 说明文字**允许折行**, 上限两行 (`-webkit-line-clamp: 2`) —— 既不截断, 也不会因为
  一句超长文本把整行撑开; `title` 里的全文照旧;
* 新增 `max-width: 980px` 断点: 五列塞不下时节点卡改成**堆叠式**
  (信息块 (含说明) 占满整行 → 地址 / 握手 / 流量 / 按钮排到下面), 说明拿到整卡宽度,
  行数上限放宽到三行。

**回归**: `pytest` 204 → **205 项** (新增一条 CSS 结构断言: `.nc-desc` 不许再出现
`nowrap`、必须有行数上限、窄屏断点必须把网格改成堆叠 —— 我把 `nowrap` 放回去验证过
它会判红); `scripts/browser_check.cjs` 153 → **155 项** (新增 [3k]: 宽屏下量每张卡
`scrollHeight` 确认**没有被切**、把视口缩到 719px 再量一次并确认说明块占满整卡宽度)。

---

## 9. API

| 方法 | 路径 | 鉴权 | 说明 |
|---|---|---|---|
| GET | `/api/status` | 无 | `{configured, authenticated, token_required}` 视图路由 |
| POST | `/api/setup` | 引导令牌 | `{domain, username, password, token}` → 完整部署流水线 |
| POST | `/api/login` / `/api/logout` / `/api/logout-all` | — / 会话 | 会话 Cookie (72h, 登录限流) |
| POST | `/api/session/handoff` | — (一次性票据) | 换域名跳转时用票据换会话: 单次有效、10 分钟过期。见 8.17 |
| POST | `/api/account` | 会话 | 改管理员用户名 / 密码: `{current_password, username?, new_password?}`。先验当前密码; 改密码会把其它设备踢下线 (当前会话保留); **不动节点凭据** |
| POST | `/api/domain` | 会话 | 换面板域名并自动化部署: 预检 DNS → 签发证书 → 重写 nginx/xray 配置 → 热重载 → 验证新域名 (失败整份回滚)。返回 `{steps, job, redirect:{url, handoff, ready}}`, 前端据此平滑跳转 |
| GET | `/api/dashboard` | 会话 | 节点 / 证书 / 系统 / 订阅 / 流量 / 审计 全量视图 |
| GET | `/api/audit` | 会话 | 操作记录分页 (`?limit=&before=&category=&q=&failed=`) → `{entries, total, has_more, next_before, facets, stats}`。`before` 是上一页最后一条的 id (游标分页, 翻页期间来新记录也不会错位 / 漏项); `facets` 是**未筛选**的分类存量, 按钮上的数字不随点击跳动; 仪表盘只顺带下发最近 20 条 + facets, 更早的按需拉这里 |
| POST | `/api/nodes/{id}/toggle` | 会话 | 节点启停 → 热重载 |
| POST | `/api/hysteria/hopping` | 会话 | 端口跳跃开关 → 热重载 |
| POST | `/api/settings` | 会话 | 改 Reality SNI / Hysteria 伪装站点 / 节点端口 / 分流模板 (含端口占用校验; 只改模板时不重载服务) |
| GET | `/api/probe` | 会话 | 节点探测 + 服务器出口 RTT (`?deep=1` 用临时 Xray 客户端真的从每个节点穿一次外网, 生产环境面板默认走它; 3s / 20s 缓存) |
| POST | `/api/geodata/update` | 会话 | 核对上游 → **内容变了才下载** GeoIP + GeoSite 数据并热重载 (从 v2.6.22 起; 一致时直接返回「数据已是最新」, 省掉 28 MB)。`?force=1` 跳过核对强制重下。从 v2.6.12 起和改配置一样**立刻回执 + 带 `job`** (前端轮询 `/api/apply/job` 看"下载 geoip.dat 4.0 MB"这样的实时进度), 下载与校验跑在后台; 已有任务在跑时返回同一个任务 (与后台自动更新共用一把锁, 真正冲突才 409) |
| GET | `/api/geodata/check` | 会话 | 核对本地 Geo 数据与上游当前版本 (只下两个几十字节的 `.sha256sum`): 返回 `{up_to_date, detail, geo}`。`up_to_date` 是三态 —— `true` 一致 / `false` 上游有新内容 / `null` 问不到上游; `geo` 里带 `dataset_build`(如 `2026-09-29`)、`dataset_sha`、`checked_at` 与每个文件的 sha256 指纹。见 8.15 |
| GET | `/api/backup` | 会话 | 导出备份 JSON (含密钥与令牌, 带 SHA-256 校验和, 不含会话) |
| POST | `/api/restore` | 会话 | 从备份恢复并热重载 (校验和/必填字段/版本三重校验) |
| POST | `/api/apply` | 会话 | 重新生成全部配置并热重载 |
| GET | `/api/apply/job?id=` | 会话 (发起任务的那个) | 后台落地任务的进度: `{state, index, total, current, steps, error, elapsed_ms}`。改配置的接口 (节点开关 / 端口跳跃 / 设置 / 链式 / 重新应用) 从 v2.6.9 起一律**立刻回执 + 带 `job`**, 前端每 400ms 轮询这里画进度条 (见 8.7); `ZP_APPLY_ASYNC=0` 时接口直接返回 `steps`、不带 `job` |
| POST | `/api/renew` | 会话 | `certbot renew` + reload nginx |
| GET | `/api/update` | 会话 | 当前版本 / 远端最新版本 (600s 缓存, `?force=1` 强刷) / 上次升级进度与日志尾部; `last` 里含 `plan` (这次要做哪几步) 与 `current` (正在做哪一步), 面板据此渲染实时清单 |
| POST | `/api/update` | 会话 | 一键更新: 后台拉起 `upgrade.sh` (systemd 瞬时单元, 面板重启不打断); 已有任务或本地开发环境返回 409。可选 body `{"core": true}` —— 只由用户在「程序更新」卡片显式勾选, 会同时升级 Xray / Hysteria 2 二进制 (等价 `ZP_UPDATE_CORE=1`, 见 8.15) |
| GET | `/api/diagnose` / POST `/api/repair` | 会话 | 自检 / 一键自愈 |
| GET | `/api/traffic` | 会话 | 流量统计 (Stats API) |
| GET | `/api/logs/{service}` | 会话 | 服务日志尾部 (journalctl) |
| GET | `/sub/{token}?format=&rules=` | 订阅令牌 | Base64 / Clash / sing-box / sing-box-next 订阅内容, `rules=smart\|global\|direct` 单客户端覆盖分流模板 |
| GET | `/api/nodes/{id}/qr` / `/api/subscription/qr` | 会话 | 节点 / 订阅二维码 PNG |
| POST | `/api/chain/exit` | 会话 | 本机作为**落地端**: `action=generate\|rotate\|disable`, 可带 `port` / `label`; 生成的是独立 UUID + 独立端口的专用凭据 |
| GET | `/api/chain/exit/qr` | 会话 | 配对码二维码 (另一台机器扫码即得, 不用手抄) |
| POST | `/api/chain/entries` | 会话 | 本机作为**入口端**: `{code, label, local_port, default_out, force}` → 解析配对码 → **真实握手探测** → 落地成入站/出站/路由; 探测不通时返回 400 + `{probe, needs_force}`, 由前端二次确认后带 `force=1` 重试 |
| POST | `/api/chain/entries/{id}` | 会话 | 启用 / 停用某条链式连接、设为默认出口 (同时只允许一条)、改名 |
| POST | `/api/chain/entries/{id}/probe` | 会话 | 单条链式连接的测速: 真的穿过落地端出一次网并读回落地出口 IP |
| DELETE | `/api/chain/entries/{id}` | 会话 | 断开并删除 (落地端的凭据不受影响) |

---

## 10. 上游兼容性 (实测)

| 组件 | 实测版本 | 兼容要点 |
|---|---|---|
| Xray Core | **26.3.27** (macOS arm64) | 含 XHTTP + Reality + Stats API 的生成配置通过 `xray -test`, 真实启动后监听 8443 / 8445 / 8444 / 10085 |
| Xray TLS 字段 | — | 25+ 的 `tlsSettings.certificates[]` 只接受 `certificateFile` / `keyFile`; 旧写法 `certificate` / `key` 会导致启动失败 |
| Xray sniffing | — | `destOverride` 合法值只有 `http` / `tls` / `quic` / `fakedns`, 写 `dns` 会被拒绝启动 |
| Xray Stats API | — | 路由必须把 api 入站的 `outboundTag` 指向 `api`; 指向 `direct` 时 `xray api statsquery` 连不上 |
| Xray GeoIP/GeoSite | — | geo 数据在**配置构建阶段**就要读: 写了 `geoip:`/`geosite:` 规则而 `geoip.dat` 缺失时, Xray 不是"跳过规则"而是**整份配置加载失败**。查找路径为可执行文件所在目录或 `XRAY_LOCATION_ASSET` (本项目在 systemd 单元里指向 `/opt/zeroproxy/geo`) |
| Hysteria 2 | **v2.12.3** | 生成的配置 (含 `masquerade.proxy.url` / `rewriteHost`) 能被真实二进制启动; 多端口 `listen` 仅 Linux 支持 (macOS 会明确报错) |
| mihomo | **v1.19.31** | Clash 订阅 (含 `network: xhttp` + `xhttp-opts`、hysteria2 `ports` / `hop-interval`) 通过 `mihomo -t` |
| mihomo geox | — | 订阅里的 `GEOIP` 规则会让 mihomo 首次加载时下载 `geoip.metadb`; 默认指向 GitHub, 受限网络下会超时**导致订阅加载失败**。订阅已内置 `geox-url` 指向可用镜像 |
| sing-box | **1.14.2 / 1.13.21** | 订阅 JSON 双版本通过 `check` 且能被真实 `run` 起来; 1.13 起 legacy inbound 字段 (`sniff: true`) 被移除, 已改用 `route.rules[].action: sniff` |
| sing-box 分流 | — | 1.12 起内置 `geoip`/`geosite` 字段被移除, 只能用远程 rule-set; 不指定下载出口时会**借节点下载** (节点不通即 FATAL), 因此订阅写 `download_detour: "direct"`。1.14 起该字段废弃 (1.16 移除), 另提供 `?format=singbox-next` 用 `http_clients` 写法 —— 它只适用于 1.14+, 1.13 会报 unknown field |
| sing-box 缓存 | — | 订阅默认带 `experimental.cache_file`, 实测第二次启动零下载 |
| certbot | 系统包 | webroot 签发, `--keep-until-expiring --expand` 保证重复应用不重复签发; 失败自动回退自签 (10 年) |

---

## 11. 本地开发 / 验证

> **发版须知 (踩过两次)**: 面板判断"有没有新版"只比一个数 ——
> `backend/zeroproxy/__init__.py` 里的 `__version__`。所以**任何要能被「程序更新」取到的改动
> 都必须 +1 它**; 忘了加, 已经跑在当前版本上的机器就会一直显示「已是最新」, 永远拉不到你的
> 提交 —— v2.6.18 那次, 以及随后的整个前端重构都踩到过。命令行 `upgrade.sh` 不受影响
> (它直接拉代码), 但面板里那颗「一键更新」按钮是按版本号判断的。

```bash
# 启动面板 (本地无 nginx, 直接明文 HTTP; 无 systemctl 自动 dry-run)
cd zeroproxy && ZP_PORT=8899 ./dev.sh           # → http://127.0.0.1:8899

# 回归测试 (dry-run, 不碰系统)
cd backend && python -m pytest tests -q

# 回归测试 + 用真实 Xray 校验生成的配置
ZP_XRAY_BIN=/path/to/xray python -m pytest tests -q

# 端到端验证: 真实启动 Xray / Hysteria, 并用真实客户端解析订阅
ZP_XRAY_BIN=/path/to/xray ZP_HYSTERIA_BIN=/path/to/hysteria \
ZP_MIHOMO_BIN=/path/to/mihomo ZP_SINGBOX_BIN=/path/to/sing-box \
python3 scripts/verify.py

# 真实浏览器 UI 验证 (Playwright; 需 node + playwright)
# ZP_CHROME_PATH 可选: 指定 Chromium 可执行文件 (Playwright 自带的浏览器版本对不上缓存时用)
ZP_NODE_PATH=/path/to/node_modules \
ZP_CHROME_PATH="/path/to/Chromium" node scripts/browser_check.cjs

# 长任务前端验证: 起一个"GeoIP 下载要 150 秒"的面板, 钉住"前端 2 分钟就放弃"那类缺陷
# (默认约 3 分钟; ZP_SLOW_SECS=5 只看收尾, 约 15 秒)
ZP_NODE_PATH=/path/to/node_modules ZP_PYTHON=/path/to/python \
ZP_CHROME_PATH="/path/to/Chromium" node scripts/geo_slow_check.cjs

# 一键升级演练: 造一台"已部署的假机器", 用桩二进制真跑 upgrade.sh
# (不需要 root / systemd; 覆盖正常升级 + 下载失败自动回滚两条路径)
ZP_PYTHON=$PWD/.venv/bin/python bash scripts/upgrade_sim.sh
```

开发环境可用 `ZP_XRAY_BIN` / `ZP_HYSTERIA_BIN` / `ZP_NGINX_BIN` 指定二进制绝对路径
(自定义安装位置, 或在 macOS 上做真实二进制验证)。

测试全程离线 (`conftest.py` 里关掉了后台 GeoIP 自动更新与公网 IP 回显请求):
`ZP_GEODATA_AUTO=0` / `ZP_PUBLIC_IP=0`。生产上 `ZP_PUBLIC_IP=0` 可以关掉顶部
「出口 IP」卡片读本机公网 IP 的那次出网请求 (关掉后那张卡只显示落地出口 IP)。

---

## 12. 开发验证记录

在 macOS (Apple Silicon, Python 3.14) 上实测通过:

- `python -m pytest tests -q` → **205 passed, 6 skipped** (带 `ZP_XRAY_BIN` + `ZP_HYSTERIA2_BIN` 时再补上跳过的那几项, 约 45 秒);
  含 `/api/update` 鉴权与版本比较、`apply` 的"写不进 /etc/nginx 即失败"语义、CLI 退出码、以及
  `install.sh` 重跑不覆盖已初始化配置 / `upgrade.sh` 随包发布 / 自签证书可补签 Let's Encrypt /
  `systemctl` 参数顺序的回归断言 / Reality 密钥必须是成对的 X25519 (Ed25519 必须判无效) /
  旧默认伪装目标 (证书链超 8KB) 自动迁移 / 深度体检客户端配置真的带齐各节点参数 /
  深度体检客户端在自签场景下不发已被 Xray 26 移除的 `allowInsecure` (改用 `pinnedPeerCertSha256`) /
  深度体检必须把 SOCKS5 回复读满 (只读 4 字节会让 TLS 报 `WRONG_VERSION_NUMBER`) /
  服务版本探测要跳过 Hysteria 2 的块字符 banner (否则面板挂一串花屏方块)。
  端口一致性另有 8 项 (v2.6.5 / v2.6.6): 节点全关也要重启服务 / 没装的服务不硬重启 / 已停用
  却仍在监听的端口要报红 / 改主端口后再开跳跃区间跟着走 / 改端口自动放行 ufw /
  **端口跳跃的额外端口是内核转发而非 socket, 不能按端口监听去验 (v2.6.5 的真机事故)** /
  跳跃转发规则读得到就说、读不到不判失败。
  落地闭环另有 3 项 (v2.6.9): 配置没变的服务不重启 (但没在跑的服务照样自愈) /
  端口校验不再固定白等一整轮 (端口第 2 轮才通时总耗时 < 0.5s) /
  后台落地任务立刻回执 `job` + 进度轮询拿得到六步结果 + 进度接口只认发起任务的那个会话。
  链式代理另有 39 项 (`tests/test_chain.py`): 配对码往返与坏码的中文报错 (含**奇数长度 `shortId` 会让整份 Xray 配置构建失败**、**本机是 IPv6 时拒绝生成配对码**) /
  落地端生成-轮换-关闭与端口冲突 / **探测不通必须拦一下 (400 + needs_force), 只有 `force=1` 才硬加** /
  环境不支持探测 (无 xray 二进制) 时不该拦住用户 / 拒绝"配对码指向本机自己"与重复添加 /
  入站与出站/路由规则落在生成配置里、**重名落地端在三种订阅里自动区分 (否则 Clash 丢项 / sing-box 报 duplicate tag)**、
  默认出口会把 4 个主力入站整体改道、停用即从订阅与配置里消失、删除后 `share_links` 里也没有 /
  **关闭落地端 = 凭据轮换 (旧配对码永久失效, 重开不会复活)** / 链路诊断与流量标签。
  **升级脚本必须从临时副本启动** (脚本会在运行中覆盖自己, 就地执行会被 bash 读出语法错)。
  v2.6.11 一轮代码复核另补 8 项 (见 8.8): 节点全关时订阅里不再引用不存在的策略组 (mihomo / sing-box 都会拒载整份订阅) /
  一次请求把两个节点改成同一端口、抢占 WS 回环 / Stats API / nginx / 链式端口都被当场拦下,
  **两个节点对调端口不再被误拦** / 诊断的"端口占用"只报别的进程, 不再把本机核心自己的监听算成冲突 /
  证书文件丢失时重新应用配置会补回自签 (换机恢复备份的典型场景) / 备份结构被改坏返回 400 而不是 500 /
  `state.json` 嵌套字段被改坏时退化为"字段缺失"而不是把面板打挂 / 链式入口在锁外探测期间端口被抢走会重新挑一个。
  v2.6.12 又补 8 项 (见 8.9): GeoIP 下载改成后台任务 (进度可轮询) / 单源 30s + 整体 180s 两块超时 /
  失败原因写进 `state` + 仪表盘 + 诊断 + 审计 / 连点接管同一个任务 / 与后台自动更新互斥 / `merge_result` 不覆盖用户在下载期间改的开关 /
  跑着"改配置"任务时点下载会起自己的任务而不是接管别人。
  v2.6.13 补 3 项浏览器断言 (见 8.10): 「已连接的落地端」那张卡是自己竖排而不是套节点表的 5 列网格 /
  出口 IP 药丸单行不折成三行 / 测速等按钮不压到探测结果上且不越出卡片。
  v2.6.14 再补 2 项 (见 8.11): 下载撞上后台自动更新时给的是「先等一下 … 请稍等再点」而不是「更新失败」 /
  这之后按钮自己恢复可用 (不再卡在"下载中…")。
  v2.6.15 再补 4 项 (见 8.12): 下载的 staging 必须建在 geo 目录里 (跨文件系统 rename 会 Errno 18) /
  中断的下载残留会被下一次下载清掉 / `atomic_install` 跨盘时的拷贝兜底 / `update()` 抛异常时失败原因
  也要落进 state 与「一键诊断」。
  v2.6.16 再补 8 项 (见 8.13, 操作记录): 审计 id 单调递增且 60 秒窗口内重复只合并计数 (被合并的那次
  不占号) / `before` 游标分页不重不漏 / 分类与关键字只筛条目而 facets 保持**未筛选**存量 /
  超 500 条滚进 `data/audit.log` 且 `audit_dropped` 计数正确 / 老 state 加载时补 id /
  风险动作标 `risk`、失败动作 (`_failed` 与写法不规则的) 标 `ok=False` / `/api/audit` 未登录 401 /
  仪表盘与独立接口下发的视图字段齐全。
  v2.6.17 再补 13 项 (见 8.14, 链式代理提速): 主力入站与链式入口出站都带上
  `tcpFastOpen` / `tcpNoDelay` / `tcpKeepAliveInterval` / `read_exit_ip` 改用**一整段总预算**
  (原来每步各等一次, 最坏 18 秒) / 预热覆盖面 (主力入站 + 每条启用中的链) 且结果落进审计 /
  v2 配对码带 QUIC 凭据、坏字段 (端口 / 密码 / SNI) 被逐一拒绝 (参数化) / 关闭落地端时
  内层 QUIC 开关与 `hy_password` 一起作废 / 入口端传输切换的接线 / 缺 QUIC 凭据或本机没有
  hysteria 二进制时必须拒绝 (而不是给出一条连不上的链) / 两个 QUIC 进程 (落地的 UDP 监听 +
  入口的客户端) 起了能停。
- `scripts/verify.py` (Xray 26.3.27 + Hysteria 2.12.3 + mihomo 1.19.31 + sing-box 1.14.2) → **77/77 项通过**:
  setup 8 步全绿 / 三种订阅格式可被真实客户端解析 / 三档分流模板分别被 `mihomo -t` 与
  `sing-box check` 通过 / **用真实 sing-box 实跑** 5 份订阅 (通用 + 1.14+ 写法 × 智能/全局/直连) 全部启动成功,
  并留下反例: 去掉 `download_detour` 即 `FATAL` / Xray 真实监听 8443, 8445, 8444, 10085 /
  面板成功读取 Stats API / Hysteria 真实启动并监听 UDP 30001 / 8 项自检全过 / 一键修复 4 步完成 /
  GeoIP 分流规则被真实 Xray 接受 / 反向证明缺数据或缺 `XRAY_LOCATION_ASSET` 时 Xray 拒绝启动 /
  **停用 Reality 后配置仍通过 `xray -test`、重启内核后 8443 真的关闭、仍在用的 8445 照常监听** /
  **启动期自愈闭环**: 配置带 geo 规则 + 数据文件消失 → 原样启动被 Xray 拒绝 (复现) → `geodata guard`
  重新生成 (已移除 geo 规则) → 再自检通过 / 备份-恢复往返一致且篡改被拒 /
  5 个节点握手探测全部成功 (Reality TLS 136ms, 出口 RTT 54ms)。
  **[10] 链式代理: 两台「机器」真跑一条链** —— 用两份独立 state + 三个真实 Xray 进程扮演
  「客户端 → 中转端 → 落地端」: 落地端生成专用凭据后, 中转端配置只含 `chain-<id>` 入站 + Stats API,
  出站指向落地端 `127.0.0.1:8666`; 客户端拿中转端凭据连进去, **真的从落地端出网并读回出口 IP**;
  反向用例: 把落地端的专用 UUID 换掉 (等价于配对码被轮换) 后同一条链立刻读不到 IP —— 证明确实是
  链路上的每一跳在起作用, 而不是"随便走哪条路都能出网"。
- `scripts/browser_check.cjs` → **155/155 项通过**: 初始化→仪表盘全流程、5 张节点卡、三种订阅、
  诊断 8/8、节点测速结果落到卡片、GeoIP 开关与状态、**分流模板选择器 (切换 → 订阅内容
  真的变化 → 切回)**、备份下载、**程序更新卡片 (版本行 / 检查更新 / 非生产环境隐藏一键更新)**、
  **自动刷新不吞草稿 (正在编辑的 SNI / 端口在重渲染后原样保留、光标不丢、放弃后回到服务器值) /
  Hysteria 2 端口跳跃开关 (在位、关掉写入状态、重开后区间跟着主端口)**、
  **二维码弹窗 (走 SVG 缩放不糊 / 图案完整落在卡片内 / 长链接省略号截断而不顶破卡片 /
  复制·保存·关闭三个按钮 / 节点卡片副标题是人话不是长链接 / Esc 可关闭)**、
  **初始化→域名面板交接 (跳转卡片 / 立即前往 / 留在本页回到仪表盘 / 登录页预填用户名并聚焦密码框 /
  用户名不留在地址栏 / 用刚设置的凭据可登录 / 用 IP 访问时的「切到域名面板」横幅, 且证书不是真证书时
  自动改成功告警语气)**、
  **升级交互闭环 (确认弹窗逐条列出会做什么与不动什么 / 取消不开始 / 升级中 ✓○⟳ 清单与正在执行的
  那一步 / 进度条按已完成步数推进 / 「已完成 n/N 步 · 已用 X 秒」/ 完成态版本跨度与用时并折叠步骤 /
  本页 JS 落后时给出「重新加载面板」/ 失败态标出断在第几步 + 进度条转红 + 日志尾巴)**;
  **链式代理 (落地端生成配对码 + 说明端口/凭据隔离/泄露风险 / 配对码二维码出图 /
  粘贴配对码后"探测不通先拦一下"的二次确认 / 落地成链式卡片 + 节点网格变 6 张 + 订阅里看得见 /
  **落地端卡片自成一格 (display: flex, 没套节点表的 5 列网格 / 出口 IP 药丸单行不折成三行 /
  测速等三个按钮不压到探测结果上、不越出卡片)** / 设为默认出口的确认与标记 /
  测速失败如实标红 / 断开后卡片与订阅节点一起消失)**;
  **连接中断不跳登录 (v2.6.8 的真机事故: 改配置重启内核会掐断走本机链路的浏览器) ——
  连接中断时留在仪表盘并给「正在重连」提示 / 重连后自动恢复 / 面板明确回 401 时才回登录页**;
  **后台落地任务的实时进度 (v2.6.9) —— 点「重新应用配置」立刻出现进度条 (第 n/6 步 + 步骤名 +
 已用秒数, 接口不再阻塞) / 任务跑完给出结论 / 结论留几秒后自动收起**;
  **操作记录 (v2.6.16) —— 动作显示成「中文名 + 代号」而不是一串英文 / 按天分组 / 短时间内重复的
  记录合并成 ×N 而不是刷满列表 / 「只看失败」只剩失败项且标红 / 按分类筛选 / 关键字搜索能穿透到
  详情 (如 `domain=`) / 「回到最近」清掉筛选恢复默认视图**;
  **链式代理的内层传输 (v2.6.17) —— 落地端卡片的「内层 QUIC」端口与开关 / 入口端的「内层传输」下拉 /
  v1 配对码下 QUIC 选项置灰并说清是落地端没开 / 前端能解出配对码版本 (v1 / v2 / 非配对码返回 null) /
  v2 码下 QUIC 可选 / 卡片 meta 标出内层传输且 v1 码不给「改用 QUIC 内层」按钮 /
  「链路 187ms」与「探测用时 3.1s」分开显示**;
  无 console 错误、无失败请求。
  **v2.5.0 → v2.6.0 的两次界面改版 (Bento → 控制台侧栏 + 密集表格 + 流量可视化) 都只动布局与样式,
  这 81 条断言 (当时总数) 一条没改**: 节点表格从磁贴换成五列 grid 行、延迟与流量改成条形/双轨、
  流量卡整块重写成圆环 + 速率曲线之后, 仍然 81/81 全绿 —— 改版守住的是 id / class 契约。
- `scripts/upgrade_sim.sh` → **23/23 项通过**: 在模拟的"已部署机器"上真跑 `upgrade.sh` ——
  备份 → 换代码 → 按 `state.json` 重新落地配置 (把占位配置修回真实配置) → 写 `update.json` /
  `update.log`; 并覆盖失败路径: 下载失败时非 0 退出、代码自动回滚到升级前版本、状态记为 failed、
  现有部署与 `state.json` 的密钥 / 订阅令牌一字未动。
  另有一条 v2.6.6 补的断言: 造一个坏 `state.json` 让 apply 内部某一步失败, 断言 `update.json`
  里那一步的 `detail` 是**内部失败步骤** (如 `重新生成 Hysteria 2 配置 | 异常: ...`), 而不是
  一句 "命令执行失败, 详见日志" —— 面板的失败横幅就靠它说清卡在哪。
  还专门断言**进度是边跑边写的** (50ms 采样 `update.json`: 观察到 12 种中间快照、17 次
  `running` 态, 完成步数从 1 一路涨到 8), 以及 `plan` 与 `steps` 同序对齐、收尾 `current` 为空 ——
  面板的逐步清单就靠这两条。
  另外演练现在**从 `ZP_HOME` 里那份脚本启动** (原来跑的是工作区里的副本, 于是漏掉了"脚本把自己
   覆盖掉"这条真机才炸的路径), 并分三种起法各跑一遍: 面板起法 (从私有临时副本启动 → 连旧脚本也不炸)、
  就地起法 (脚本先整份读进内存再跑)、新脚本再走一次面板起法 (断言临时副本会自己清掉)。
- API 边界: 无令牌 setup 403、重复 setup 409、非法域名 / 弱密码 / 非法用户名 400、
  无 Cookie dashboard 401、错密码 401 且第 4 次起 429、错误订阅令牌 404、未知节点 404、
  备份/探测/GeoIP 接口未登录一律 401、备份校验和不匹配 400。
- 前端: 三视图渲染、节点开关热更新、订阅三种格式复制与二维码、诊断面板、高级设置保存、测速与备份。

### 12.1 真实服务器验证 (2026-09-28, Ubuntu 24.04 / 1 vCPU / 1GB, Xray 26.3.27 + Hysteria 2.12.3)

这一轮把"只能在 Linux 上验证"的部分全部跑通, 也把四个**只在真机上才会暴露**的根因抓了出来
(本地 `pytest` / `verify.py` 全绿却救不了它们 —— 见下面第 3、4、6、11 条):

1. **部署链路**: `install.sh` → 面板初始化 → certbot 签发 `hkk.i3.pub` 的 Let's Encrypt 证书
   (有效期至 2026-12-27, `certbot.timer` enabled, 证书出现后 `/api/renew` 会自动重新生成
   nginx/xray 配置并热重载) → nginx 监听 80/443/8899、xray 监听 8443/8445/8444 +
   127.0.0.1:6000、hysteria2 监听 30001/udp (31001/32001 由它自己装的内核转发规则转过来,
   即端口跳跃 —— 见 8.4: 这两个端口没有自己的 socket)。
2. **一键升级真机实测**: `upgrade.sh` 连升 v2.3.2 → … → v2.3.7, 每次 6 步全绿
   (备份 → 换代码 → 按 `state.json` 重新落地三份配置 → 重载服务 → 复查端口监听),
   `data/update.json` 记 success, 旧代码 + `state.json` 备份保留最近 5 份;
   面板「程序更新 → 一键更新」走 systemd 瞬时单元, 面板自身重启不打断升级。
   v2.3.11 又连升一次 (v2.3.10 → v2.3.11): 8 步全绿 (备份 → 下载 → 装代码 → 同步依赖 →
   重载 systemd 单元 → 按 `state.json` 重新落地 xray/nginx/hysteria 配置 → 重启面板 →
   面板就绪), `update.json` 里 `plan` / `current` / `steps` 三个字段齐全;
   升级后 4 个 TCP 节点用真实 Xray 客户端实测 `http=200`、出口 IP = 服务器 IP,
   hysteria2 同样出口一致 (这一轮踩到的"脚本覆盖自己"见第 11 条)。
3. **根因一: Reality 密钥用错曲线**。`crypto.new_reality_keys()` 从第一版起用 Ed25519 生成,
   而 REALITY 只认 X25519 → 服务端私钥与订阅下发的 `pbk` 对不上, 每次握手都被判为
   "收到真证书 (疑似 MITM)", 客户端回落到伪装站点。证据链: `xray x25519 -i <服务器私钥>`
   反推的公钥与 `state.json` 里的 `public_key` 不一致 (前者 `1DJGvr…`, 后者 `J0k9Dm…`)。
   修复: X25519 + `reality_key_valid()` 逐对校验, 落地时自动迁移。
4. **根因二: 伪装目标的证书链超过 REALITY 的 8KB 缓冲**。`xtls/reality` 的服务端握手把目标
   站点的握手报文读进固定 8192 字节缓冲 (`tls.go: size = 8192`, `if handshakeLen > size { break f }`),
   而旧默认目标 `www.microsoft.com` 的 Certificate 报文是 **8273** 字节 → 服务端直接放弃握手,
   客户端只看到 `Connection reset by peer`。真机 `show: true` 实拍: 读到 `Certificate: 8273`
   后 `isHandshakeComplete: false`; 服务端日志 `REALITY: processed invalid connection from …:
   handshake did not complete successfully`。筛选实测 (本机 + 服务器各跑一遍):
   `www.microsoft.com` 8273 ✗ / `www.bing.com` ServerHello 9876 ✗ / `www.cloudflare.com` ✓ /
   `dl.google.com` ✓ / `www.python.org` 4352 ✓ / `www.samsung.com` 4700 ✓ / `cdn.jsdelivr.net` ✓。
   修复: 默认目标换成 `www.cloudflare.com` + 落地时自动迁移旧默认值。
5. **端到端 (真实客户端, 不是面板自测)**: 用本机 Xray 26.3.27 客户端拉面板订阅, 4 个 TCP 节点
   全部 `http 200`, 出口 IP = 服务器 IP (8443 Reality / 8445 XHTTP Reality / 443 WS+TLS /
   8444 Trojan TLS); hysteria2 用官方 hysteria 2.12.3 客户端 (订阅里的端口跳跃写法) 同样出口 IP 一致。
6. **根因三: 深度体检只读了 SOCKS5 回复的前 4 字节**。Xray 的 SOCKS 入站成功回复是 10 字节
   (`05 00 00 01` + BND.ADDR `0.0.0.0` + BND.PORT `0`), 而探测代码 `recv(4)` 只取头部,
   剩下 6 个 `00` 留在接收缓冲区 → 紧接着 TLS 客户端把它们当成记录头, 报
   `SSLError: WRONG_VERSION_NUMBER`。这个 bug 只在**生产环境**生效 (`?deep=1` 仅在 Linux
   生产路径启用, 本地 `pytest` / `verify.py` 走的是浅探测), 真机上的表现就是
   "面板 4 个节点全部握手失败" —— 于是没人再敢信面板的结论。
   修复: `_socks5_open()` 按 ATYP 把回复**读满** (IPv4 / IPv6 / 域名三种都覆盖) 再进 TLS;
   回归测试用一个只回 10 字节的假 SOCKS5 服务端钉死"缓冲区必须是空的"。
7. **面板自测能力补强**: 旧 `/api/probe` 只做裸 TLS 握手 —— Reality 认证失败时服务端会**回落到
   真实伪装站点**, 裸握手照样成功, 这正是"面板 1/5 通、服务全绿"的来源。现在 `?deep=1` 会用临时
   Xray 客户端经 SOCKS5 隧道对伪装目标做一次真实 TLS 往返 (生产环境面板默认走它), 并把
   `allowInsecure` 换成 Xray 26 要求的 `pinnedPeerCertSha256` (Xray 25 起 `allowInsecure` 已移除,
   26.3 上直接拒绝加载配置 —— 这一点也是真机联调时才踩到的)。
8. **杂项 (真机才看得到)**: 面板「系统」卡片读的是各服务的 `xxx version`, 而 Hysteria 2 会在
   第一行先打一段块字符 banner (`░█░█░█░█░█▀▀░▀█▀…`) → 面板上显示成"Hysteria 2 运行中 · ░█░█…"
   一串花屏方块。修复: 剥掉 ANSI / 块字符后优先认 `Version: v2.12.3` 这类带标签的行, banner-only
   的输出宁可显示为空也不当版本号。
9. **二维码弹窗 (界面)**: 旧版把整条 `vless://…` 当副标题铺在卡片里 —— 长链接不换行, 直接把
   文字顶出卡片右侧被裁掉; 位图二维码被 CSS 缩到 260px 后又糊成一团, 手机上难扫。
  修复: 副标题改成 `XHTTP · hkk.i3.pub:8445` 这种人话摘要, 二维码改走 `?img=svg`
  (矢量 + `shape-rendering="crispEdges"`, 缩放到任何尺寸都是硬边方块), 完整链接单独一行
  省略号截断 + 一键复制, 并补上"保存图片"(PNG) 与 Esc 关闭。
10. **一键升级的交互 (体验)**: 真机上点完「一键更新」后卡片只剩一个跳动的徽标 —— 不知道有没有
    真的开始、做到哪一步、还要多久, 失败时也只多一句红字。根因不在前端: `upgrade.sh` 的
    `write_status()` 只在脚本**结束那一刻**调用一次, `update.json` 里从头到尾只有"最后写的那个
    状态", 面板即使想显示进度也无从读起 (前端一度用 `setTimeout` 假装进度条, 脚本卡住就成了骗人)。
    修复: 脚本先算 `plan`、每进入一步写 `current`、每完成一步就落盘, 前端把这几个字段渲染成
    ✓/⟳/○ 清单 + 进度条 + 已用时间; 确认弹窗、完成/失败结论卡与"重新加载面板"补成完整闭环
    (详见 8.2)。回归上同时钉住两件事: `browser_check.cjs` 断言各状态的渲染, `upgrade_sim.sh`
    用 50ms 采样证明进度确实是边跑边写的。
11. **根因四: 升级脚本在运行中把自己覆盖掉**。`upgrade.sh` 的「安装新代码」那步会把新版本的
    `upgrade.sh` 拷到 `$ZP_HOME/upgrade.sh` —— 也就是**正在执行的那个文件**。bash 是**按文件偏移
    增量读取**脚本的: 覆盖之后它继续从"新文件"的同一偏移往下读, 读到的是另一段代码, 于是
    `upgrade.sh: line 233: syntax error near unexpected token 'then'` 直接把整次升级打断
    (v2.3.10 → v2.3.11 真机就是这样, 靠自动回滚保住了部署)。这个坑在本机永远复现不了 ——
    演练脚本跑的是工作区里的副本, 线上跑的是 `$ZP_HOME` 里那份。修复分两层: 面板改成先把脚本
    复制到私有临时目录 (`stage_script()`) 再执行, 于是**连没打补丁的旧脚本也能被面板安全升级**;
    新脚本自己再兜一层 (开头把整份脚本读进内存, 命令行就地执行时也炸不了)。回归: `pytest` 断言
    面板跑的是副本, `upgrade_sim.sh` 直接从 `$ZP_HOME` 起脚本、三种起法各跑一遍并检查日志里
    没有 `syntax error` / `unexpected token` (注: `bash -s < 原文件` 不算修好, 那个 fd 指向的
    仍是会被覆盖的同一个 inode)。

macOS 上仍无法覆盖的只有: ufw/云安全组规则、systemd 单元里的 `XRAY_LOCATION_ASSET` 生效细节
(单元文件已写入该变量, 真机 `xray -test` 与启动均通过) 与不同客户端 App 的导入行为。

### 12.2 v2.6.9 真机复测 (2026-09-28, 同一台服务器)

升级路径先跑通: 服务器上 `bash upgrade.sh` → v2.6.8 → v2.6.9 (备份 → 下载 → 装代码 →
按 `state.json` 重新落地 → 等面板就绪), 升级后 `xray` / `hysteria2` / `nginx` / `zeroproxy`
四个单元全 `active`, `https://127.0.0.1:8899/api/status` 200。

然后是卡顿本身 —— 在服务器上用一个临时会话直接调真实路由 (`POST /api/chain/exit`),
三个动作各跑一遍 (数据见 8.7 的表):

* 改配置接口的返回耗时 **4.1s → 89~155ms**;
* 后台闭环 **2.57~2.87s** (rotate / disable), 配置没变时 **1.01s 且零重启**;
* 逐步耗时证明"只重启真正变了的服务"生效: `重载服务` 那步的 detail 只有 `xray ✓ 已重启; nginx ✓ 已重载`
  —— hysteria2 压根没动 (链式操作与它无关), 而 nginx 是因为这次 Xray 配置真的变了才顺手重载;
* `disable` 之后复查: 配置里没有 `chain-exit` 入站、`8447/tcp` 不再监听、`443` 照常在听
  —— "关闭落地端"确实把端口关了, 不是只改了文件;
* 全程面板不掉线 (POST 早返回, 进度靠 `/api/apply/job` 轮询)。

### 12.3 v2.6.10 面板前端不再被浏览器缓存

v2.6.9 的改动一半在前端 (`static/index.html`: 进度条 + 轮询)。但面板首页是从
`GET /` 直接吐静态文件的, 只带 `Last-Modified` / `ETag`, **没有 `Cache-Control`** ——
浏览器此时会做"启发式缓存" (可缓存到文件年龄的 10%, 老文件能有好几小时不回源),
于是升级完、界面却可能还是几天前那份: 用户看到的现象就是"明明修了按钮还是卡"。

现在 `GET /` 明确返回 `cache-control: no-cache`, 每次都用 `ETag` 回源校验
(内容是新的就 200, 没变就 304, 代价极小)。回归里加了
`test_panel_index_revalidates` 守住这条。

---

## 13. 运维

```bash
# 终端快捷管理 (SSH 上直接敲 z; 忘记面板密码就走这条路)
z                      # 菜单: 1 改账号密码 / 2 在线更新 / 0 退出
z passwd               # 直接改账号密码 (不要求旧密码, 改完旧会话全部作废)
z update               # 直接在线更新 (面板那颗按钮调的是同一个 upgrade.sh)
z status               # 看当前域名 / 账号 / 版本 / 服务状态

# 查看服务日志
journalctl -u xray -n 50 --no-pager         # 也可用面板 GET /api/logs/xray

# 一键升级 (推荐; 面板「程序更新 → 一键更新」等价)
#   只换程序代码, state.json / 密钥 / 订阅令牌 / 节点开关原样保留, 订阅地址不变
#   升级前自动备份代码与 state.json, 任一步失败自动回滚
curl -fsSL https://raw.githubusercontent.com/ericlinclover-blip/zeroproxy/main/upgrade.sh | bash

# 指定分支 / tag, 或改用 fork / 镜像仓库 (默认 main)
ZP_REPO=your-name/zeroproxy ZP_REF=main bash -c "$(curl -fsSL https://raw.githubusercontent.com/ericlinclover-blip/zeroproxy/main/upgrade.sh)"

# 顺带把 Xray / Hysteria 2 二进制升到最新版 (默认不动)
#   面板上等价于「程序更新」卡片里勾选「同时升级 Xray / Hysteria 2 内核」
ZP_UPDATE_CORE=1 bash /opt/zeroproxy/upgrade.sh

# 只看 Geo 数据版本 (本地指纹 vs 上游校验值, 不下数据本体)
/opt/zeroproxy/venv/bin/python -m zeroproxy.geodata check

# 只看版本, 不做任何改动
ZP_CHECK_ONLY=1 bash /opt/zeroproxy/upgrade.sh

# 已经 clone 了仓库: 直接跑本地脚本
sudo bash upgrade.sh

# 升级后的进度与日志 (面板「程序更新」卡片读同一份文件)
cat /opt/zeroproxy/data/update.json
tail -n 40 /opt/zeroproxy/data/update.log

# 重装 / 修复整机环境 (install.sh 可重复执行: 已初始化时不会再动 data/ 里的配置,
# 而是按 state.json 重新落地一次配置; 首次部署才写占位配置)
curl -fsSL https://raw.githubusercontent.com/ericlinclover-blip/zeroproxy/main/install.sh | bash

# 指定 Xray 版本 (回退), 或指定面板分支 / tag
XRAY_VERSION=24.11.30 ZP_REF=main bash -c "$(curl -fsSL https://raw.githubusercontent.com/ericlinclover-blip/zeroproxy/main/install.sh)"

# 万一升级后有问题: 手动回滚到上一份代码与 state.json
# (备份目录保留最近 5 份 —— 成功与失败各留一份回滚点; 步骤失败时脚本还会自动回滚一次)
BK="$(ls -1dt /opt/zeroproxy/data/backups/code-* 2>/dev/null | head -1)"
rm -rf /opt/zeroproxy/zeroproxy /opt/zeroproxy/static
cp -r "$BK/zeroproxy" /opt/zeroproxy/zeroproxy && cp -r "$BK/static" /opt/zeroproxy/static
cp -f "$BK/state.json" /opt/zeroproxy/data/state.json
systemctl restart xray hysteria2 nginx zeroproxy

# 备份 / 恢复 (两种方式任选)
#   1) 面板「系统 → 下载备份」得到 JSON (带校验和, 换机可一键还原)
#   2) 命令行: 备份整个数据目录即可 (含全部密钥与订阅令牌)
tar czf zp-backup.tgz -C /opt/zeroproxy data

# GeoIP 数据手动刷新 (面板也会每 7 天自动做)
#   面板「高级设置 → 下载/更新 GeoIP 数据」, 或直接调用:
curl -X POST --cookie 'zp_session=...' https://<域名>:8899/api/geodata/update
ls -la /opt/zeroproxy/geo/            # geoip.dat / geosite.dat

# 卸载 (保留数据: ZP_KEEP_DATA=1; 保留证书: ZP_KEEP_CERT=1)
bash /opt/zeroproxy/uninstall.sh            # 安装时已随面板一起放到 $ZP_HOME
curl -fsSL https://raw.githubusercontent.com/ericlinclover-blip/zeroproxy/main/uninstall.sh | bash
```

---

## 14. FAQ

- **支持哪些系统?** 面板 (服务器端) 支持 **Debian 12+ / Ubuntu 22.04+** —— 判据是系统自带的
  Python: 面板要求 **Python ≥ 3.10** (Debian 12 = 3.11, Debian 13 = 3.13, Ubuntu 22.04 = 3.10,
  Ubuntu 24.04 = 3.12)。Debian 11 与 Ubuntu 20.04 自带 3.9, 装不了 —— `install.sh` 会当场停下
  并说明原因 (不是装到一半才崩)。另外还需要: 公网 IP 或已解析的域名, 放行 80 / 443;
  8899 只是兼容备用入口。
  路由器那一端是**另一个客户端**: 面板生成的安装命令面向 OpenWrt 系固件 (非 OpenWrt 上会明确
  停下说明), 拿一台 x86 Debian 软路由当客户端用**目前还没有做** (见
  `docs/ROUTER-CLIENT-REDESIGN.md` 的兼容性矩阵)。
- **打不开面板 / 提示不安全?** 初始化页的**主链接**是 `http://<IP>/?token=…` (80 端口明文),
  打开就是初始化页, 没有证书警告 —— 先用它。终端上另给的 `https://<IP>:8899` 是自签证书的
  备用入口, 浏览器会提示一次, 点「继续访问」即可; 80 端口被占 / 被运营商拦时用它。
  完成 setup 且 certbot 签发成功后, 面板会自动跳到 `https://<域名>/panel/` (登录页已预填用户名);
  也可以手动用它访问, 那时就是可信证书。用 IP 访问时仪表盘顶部也会给一条「切到域名面板」的提示。
- **提示「引导令牌无效」?** 必须用安装完成时终端打印的、带 `?token=` 的链接打开面板。令牌文件在
  `/opt/zeroproxy/data/bootstrap_token`, 初始化成功后自动删除。
- **Certbot 申请失败？** 新安装的域名部署会留在初始化页，显示 Certbot 错误并保留引导令牌。
  按提示修正 DNS 或公网 TCP 80 后，可以在同一页重试。服务器证书日志位于
  `/var/log/letsencrypt/letsencrypt.log`。已经使用自签证书完成初始化的旧部署可先执行
  `z update`，再用服务器 IP 的 8899 备用面板进入「系统 → TLS 证书」，点击「申请证书」。
  签发后面板会重新生成并热重载 Nginx 和 Xray 配置。
- **Hysteria 2 连不上?** 检查 UDP 30001-32001 是否放行; 部分网络封 UDP, 改用前四个 TCP 节点。
- **XHTTP 节点连不上?** 需要客户端支持 (mihomo 1.19+ / sing-box 1.11+ / 较新 v2rayN 系列);
  老客户端可用其他节点, 或在面板里关掉该节点。
- **换了域名?** 删除 `/opt/zeroproxy/data/state.json` 后重新运行 `install.sh`, 再走一遍 setup。
- **想改端口 / 伪装站点?** 仪表盘「高级设置」直接改, 保存后自动重新生成配置并热重载。
- **「广告域名拦截」打开了但没效果?** 先确认 GeoIP 数据已下载 (高级设置里显示「数据未下载」时,
  分流规则不会下发); 点「下载 / 更新 GeoIP 数据」即可。
- **GeoIP 数据下载不下来 / 点了没反应?** 从 v2.6.12 起, 点按钮后顶部会有一条实时进度条
  (第几步 / 正在下的文件名与已下多少 MB / 已用多少秒), 失败原因会**常驻**在高级设置卡片下方
  (例如 `上次更新失败: geoip.dat 下载失败: ... timed out; 总时间超限`), 「一键诊断」的 GeoIP
  那一项也会带上同一句话。想在服务器上直接看原因:
  `cd /opt/zeroproxy && ./venv/bin/python -m zeroproxy.geodata update` 会打印 `OK` / `FAIL` 与具体原因。
  常见的失败是到 jsDelivr / GitHub 的线路不通 (单源 30s、整体 180s 就会如实报超时, 不再无限等);
  数据拉不到时分流规则不会下发, 节点本身照常可用。
- **打开 google.com 跳到 google.com.hk (或其他国家域名)?** 这是 **Google 按出口 IP 的归属地做跳转**,
  与面板无关: 面板只负责把流量转发出去, 不会改写 HTTP 响应。判定方法是在服务器上直接请求一次
  —— `curl -sI https://www.google.com/ | head -3`, 如果 `location:` 指向 `google.com.hk`, 说明这台机器的
  **出口 IP 被 Google 判成香港** (常见于"美国"套餐但 IP 段注册在 HK 的服务商; 用
  `curl -s https://ipinfo.io/json` 能看到 `country`)。想让 Google 给 `google.com`, 只能换一个归属地确实是
  美国的落地出口 (本面板的**链式代理**就是干这个: 入口不变, 把落地端换成美国机器即可);
  临时绕过可以在浏览器访问一次 `https://www.google.com/ncr` (写入"不再跳转"的 cookie)。
- **想换分流策略 (国内直连 / 全局 / 直连)?** 高级设置「分流模板」一键切换, 订阅立刻生效且不重启服务;
  只想给某一个客户端用别的策略, 就在它的订阅地址后加 `?rules=global` (或 `smart` / `direct`)。
- **sing-box 报 `unknown field "http_clients"`?** 说明用了 `?format=singbox-next`, 而客户端低于 1.14;
  换回默认 `?format=singbox` 即可 (它同时兼容 1.13 与 1.14)。
- **sing-box 启动报 `lookup ... : empty result` / 卡在下载?** 那是 rule-set 下载走了节点而节点不通;
  本项目生成的订阅已固定走直连下载, 若是自己改过配置, 请保留 `download_detour: "direct"`。
- **节点测速显示「握手失败」?** 说明该入站真的不可用 (Reality 密钥/SNI/dest 不匹配, 或内核没在跑);
  点「一键诊断」看具体哪一项不过, 再点「一键修复」。
- **换服务器怎么迁移?** 新机跑 `install.sh` → 打开面板 → 「系统 → 从备份恢复」→ 选旧机的备份
  JSON, 密钥、订阅令牌、节点开关全部原样回来。
- **面板加了新功能, 怎么升级?** 面板「程序更新 → 一键更新」, 或服务器上
  `curl -fsSL .../upgrade.sh | bash`。升级只换程序代码, 配置与订阅地址不变, 客户端不用重新导入;
  升级前自动备份代码与 `state.json`, 失败自动回滚, 进度与日志写进 `data/update.json` / `data/update.log`。
- **为什么升级完节点还是不通?** 升级只负责「把新代码装上去, 再按 `state.json` 重新落地配置」。
  如果 `state.json` 本身是错的 (比如域名没解析), 升级不会替你修好 —— 点「一键诊断」看是哪一项,
  或直接看升级卡片里的失败步骤; 必要时重新走一次「一键生成」。
- **面板卡片一直显示「有步骤失败」?** 那是配置落地真的没成功 (写不进 `/etc/nginx`、`xray -test`
  不过、端口没起来都会这样报)。展开卡片或看 `data/update.log` 的具体原因, 修掉后点「重新应用配置」。
- **路由器上粘了安装命令, 屏幕上什么都没有?** 从 v2.11.31 起这不该再发生: 面板给的那一行
  自带**重试 5 次**, 失败时下载工具会把自己的原话打在终端上 (连不上 / 证书 / 域名解析),
  取不到还会以非 0 退出; 配对码过期会读到一句中文说明。旧的命令 (笔记里抄的、截图里的)
  没有这些 —— 回面板「客户端」页重新生成一条即可。想先自查:
  `wget -O /tmp/zp.sh https://<面板>:8899/c/<配对码>; echo "exit=$?"; head -3 /tmp/zp.sh`
  —— `exit=0` 且有 `#!/bin/sh` 才说明这一跳是通的。

---

## 15. 已知限制与后续方向

- 单用户设计: 没有多用户 / 配额 / 到期时间 (那是 Marzban、3x-ui 的战场); 若要多人共享,
  建议保留本面板做「节点与订阅的自动化底座」, 由上游面板做用户管理。
- 流量统计依赖 Xray Stats API; Hysteria 2 的流量暂未计入 (上游无同等查询接口)。
- Hysteria 2 端口跳跃仅 Linux 生效 (上游限制): 只有主端口 listen, 其余端口靠 Hysteria 自己
  装的 nftables / iptables REDIRECT 规则转过来 (见 8.4), 非 Linux 环境自动退化为单端口。
  面板对这几个转发端口只能"尽力确认"(读得到 nft/iptables 就说, 读不到不判失败) —— 跳跃
  到底可不可用, 最终要用客户端实测。
- 订阅文件由面板实时生成, 未做 CDN 缓存与 ETag 协商 (单用户场景无影响)。
- 节点测速给的是「入站握手是否成功 + 出口 RTT」; 客户端到服务器的 RTT 服务端无法自测。
- Hysteria 2 无法用 TCP 探测, 只能检测 UDP 端口是否被监听 (Windows 上可能显示「无法主动探测」)。
- GeoIP 数据自动更新依赖 jsdelivr / GitHub 至少一个可达; 全部不可达时保留旧数据并记录审计,
  面板上的数据版本行会如实显示「未能核对上游」(而不是谎称已是最新 —— 见 8.15)。
- 分流模板是三档预设 (智能/全局/直连), 暂不支持用户自定义规则集; `?rules=` 只能选这三档。
- 面向 sing-box ≥1.14 的 `?format=singbox-next` 是**手选格式**: 面板无法识别客户端版本,
  默认格式 (`download_detour`) 才能同时兼容 1.13 与 1.14。等 1.16 发布 (该字段移除) 后默认值会切到新版写法。
- 尚未内置: 用户自定义分流规则、多域名与多证书、多用户与配额。内核二进制升级是**显式可选**:
  面板「程序更新」默认只换面板代码, 要连 Xray / Hysteria 2 一起升级就在那张卡片上勾
  「同时升级 Xray / Hysteria 2 内核」(命令行等价于 `ZP_UPDATE_CORE=1`)。**刻意不做自动升级** ——
  内核大版本会改变配置语义 (Xray 25 移除 `allowInsecure`、证书字段改名、REALITY 换密钥算法), 见 8.15。
- 面板内「一键更新」依赖 `systemd-run` 把升级脚本放到独立单元里跑; 极老系统没有它时会退化为
  直接后台执行 (面板重启可能打断升级), 这种情况下建议改用命令行 `upgrade.sh`。
- 升级脚本按 `ZP_HOME`(默认 `/opt/zeroproxy`) 布局工作, 只覆盖 `zeroproxy/` `static/`
  `requirements.txt` `systemd/*.service` 与 `upgrade.sh`, 不碰 `data/`、`certs/`、`geo/`。

---

## 16. 链式代理 (两台机器接成一条链)

**要解决的问题**: 你有一台香港机器和一台美国机器 —— 香港离你近 (延迟低)、美国出口才是你要的 IP。
想让客户端连香港、出口走美国。

Clash 的 `relay` / sing-box 的 `detour` 都能做这件事, 但都要**在客户端手写配置** (手机上尤其难受),
而且每加一台机器就要改一次客户端。本面板把链式做在**服务端**: 对你手机 / 电脑上的客户端来说,
它只是订阅里多出来的一个普通节点。

### 16.1 三步接完

1. **落地端** (美国机器): 面板「链式代理 → 落地端」→ 填端口 (默认 8447) 与名称 → 「生成配对码」。
   本机随即多一个**专用入站** (`chain-exit`), 与订阅里那份凭据完全分开。
2. **入口端** (香港机器): 面板「链式代理 → 入口端」→ 粘贴配对码 (可扫码) → 需要的话勾「设为默认出口」
   → 「连接并测试」。面板会起一个**临时 Xray 客户端真的穿过落地端出一次网**, 读回落地出口 IP:
   - 通 → 一键落地: 新增入站 (`chain-<短id>`, 客户端连它) + 出站 (`chain-out-<短id>`, 连落地端) +
     一条路由规则, **订阅里立刻多出这个节点**;
   - 不通 → 弹确认框说明原因 (安全组没放行? 配对码轮换过?) —— 你可以选择仍然添加, 稍后修好再测速。
3. 客户端重新拉一次订阅 (或等它自动刷新), 直接选这个节点即可。**不用改任何客户端配置**。

### 16.2 落地凭据是专用的

配对码里装的是落地端**专门生成**的一份凭据: 独立 UUID + 独立端口 (默认 8447, 走 VLESS + TCP +
Reality + Vision, 复用本机 Reality 密钥与伪装目标, 免证书)。

| 操作 | 效果 |
|---|---|
| 「重新生成」 | 旧配对码**立即作废**, 已经连上的入口端会断链 (拿新码重连即可); 你自己的订阅、节点、客户端**完全不受影响** |
| 「关闭落地端」 | 入站下线 + 配对码作废; 重新开启时**端口与名称沿用、凭据重新生成** (旧配对码永久失效, 不会复活) |
| 「断开」(入口端) | 删掉本机的入站 / 出站 / 路由规则, 订阅里该节点消失; 落地端那边毫发无损 |

> 配对码等同凭据: 谁拿到都能把你的机器当出口用。别公开发布; 万一泄露点「重新生成」即可
> (配对码末尾的 6 位校验和只用来挡"复制粘贴被截断", 不是签名)。

### 16.3 「设为默认出口」: 真正的链式加速

某条链可以设为**默认出口**: 本机 4 个主力节点 (Reality / XHTTP / WS / Trojan) 的流量整体改道到那条链 ——
客户端**不用换节点**, 但出口 IP 变成落地服务器。同时只允许一条默认出口; 停用某条链会自动摘掉它的默认标记。
GeoIP 分流 (广告拦截 / 私有地址防护) 的优先级高于默认出口, 该拦的照拦。

### 16.4 端口与安全组 (最容易卡住的地方)

链式要用到两个**主力节点之外**的新端口, `install.sh` 里那几条放行规则覆盖不到:

| 端口 | 在哪台机器 | 干什么 |
|---|---|---|
| 配对码里的端口 (默认 `8447/tcp`) | 落地端 | 给别的中转服务器接入 |
| 自动分配的入站端口 (从 `8446/tcp` 往后找) | 入口端 | 客户端连它 (也可以在面板里手动指定) |

面板在启用时会尽力 `ufw allow` 并把这个动作作为一步写进结果清单; **云厂商的安全组要你自己去控制台放行**
(面板管不到)。对方连不上, 九成是这里没放行。

### 16.5 实现要点 (排障时有用)

- 配对码是 `ZPC1~<base64url(JSON)>~<sha256 前 6 位>` 一行, 可复制可扫码; 解析阶段就把
  "地址 / 端口 / UUID / SNI / shortId (含**长度必须为偶数** —— 奇数长度会让 Xray 整份配置构建失败) /
  Reality 公钥长度 / flow" 逐项校验, 坏码当场给出中文原因, 不会等落地后才握手失败
  (`backend/zeroproxy/chain.py: parse_code`)。
- 本机地址必须是**域名或 IPv4** 才能当落地地址 (配对码里放不下 IPv6): 本机用 IPv6 初始化时,
  生成配对码会当场被拦下并说明, 而不是发出去一条对方解析不了的码。
- 多个入口端连到同一个落地地址没关系, 但**条目名不能重** —— 重名会让 Clash 丢掉重复项、
  sing-box 直接报 `duplicate tag`; 面板在落地/改名时自动加序号后缀 (如 `美国落地 (2)`) 保证唯一。
- 探测用的是**真实数据面**: 起一个最小 Xray 客户端 + 本地 SOCKS5, 经隧道发一次 HTTP GET 读回出口 IP
  (回显服务按"国内也能直连"的顺序试: `ip.3322.net` → `ifconfig.me/ip` → `api.ipify.org`)。
  因此"探测通过"= 整条链真的能出网, 而不是"端口开着"。
- 环境不允许探测时 (比如没有 xray 二进制) 面板会明确说明并**不拦**用户 —— 把差异留给「测速」按钮去补。
- 进 `state.json` 的 `chain` 段 (schema v4), 随备份 / 恢复一起走; 流量统计按节点展开到链式入站。

---

## 17. 界面改版 (v2.5.0 → v2.6.0)

### 17.1 怎么挑的 (v2.5.0)

改版前先在**同一路由上做了三套结构完全不同的方案** (`backend/static/proto-dashboard.html`,
一次性原型, 数据写死, `?variant=A|B|C` + 底部悬浮条切换, 键盘 `←` `→` 也能翻), 而不是
直接改颜色 —— 三套之间的差别是**信息层级**, 不是配色:

| 方案 | 结构 | 适合什么 | 结论 |
|---|---|---|---|
| **A · Ops Console** | 固定左侧导航 + 密集表格 + 右侧信息栏 | 天天盯指标、节点几十个 | 单机面板只有 5–6 个节点, 侧栏 7 个锚点显得空 |
| **B · Bento** | 无侧栏, 12 列非对称磁贴 | 模块少而"重"、每个模块内容都不一样 | **采用** —— 正好是这台面板的样子 |
| **C · Topology** | 链路拓扑当主角, 深色控制台风 | 链式 / 多跳是核心卖点 | 拓扑本身很好, 但整页 1400px 太高, 左右栏容易失衡 |

最终落地的是**合成方案**: B 的 Bento 骨架 + C 的链路拓扑 (放进链式磁贴) + A 的顶部指标条。
三套原型留在分支 `proto/dashboard-ui`, 不进 main —— 变体代码从写下来那天就在腐坏,
留在主干只会让下一个读代码的人困惑。

### 17.2 v2.5.0 落地后的结构

```
吸顶品牌栏 (logo + 深浅色)
仪表盘头部 (域名 + 状态药丸 + 5 个动作按钮)
告警横幅 (失败步骤 / IP 访问提示, 有才出现)
指标条    健康节点 · 落地出口 IP · 平均握手延迟 · 运行时长
────────────────────────────────────────────────
节点      全宽 · 密集行 (5–6 个节点一屏看完)
订阅 s5 | 流量 s7
高级设置  全宽 (SNI / 伪装站点 / 端口 / 分流模板 / GeoIP)
链式代理  全宽 (三段式拓扑 + 落地端卡 + 入口端卡 + 已连接列表)
诊断 s6 | 系统 s6
程序更新  全宽
```

窄屏 (≤940px) 所有磁贴自动落成单列; 拓扑 (≤840px) 也会从横排变竖排。

### 17.3 改版时守住的三条

1. **不改 id / class 契约**: `#node-grid .node-card`、`.switch`、`.ping`、`#diag-list .check`、
   `#diag-list .muted`、`#update-body .ustep`、`#update-body .bar + .muted`、`#chain-*` …
   这些都是 `scripts/browser_check.cjs` 的断言锚点。改版只动布局与样式, 当时的 81 项断言一条没改。
2. **不新增网络请求**: 指标条的四个数字全部由已拉到的 `/api/dashboard` + `/api/probe` 算出来。
3. **开发环境不误报**: 指标条右上角的状态药丸把 `dry-run` (本地开发) 显示成黄色提示,
   只有 `failed` / `inactive` 才算"服务异常" —— 免得开发机上满屏红色。

### 17.4 复现

```bash
ZP_PORT=8899 ./dev.sh                       # 起面板
# 三套原型 (仅分支 proto/dashboard-ui 上有这个文件):
open http://127.0.0.1:8899/static/proto-dashboard.html?variant=B
```

### 17.5 v2.6.0: 为什么又从 Bento 回到 A

v2.5.0 的 Bento 磁贴解决了"信息层级", 但用下来暴露了三个具体问题:

1. **一眼看不到"快慢"**: 延迟只是一个徽标文字 (`136ms`), 5 个节点之间谁比谁快要靠读数字,
   没有可比较的形状。
2. **流量没有美感**: 整块流量区就是一个数字加一条 `i` 宽度条, 上下行混在一起, 也看不到"现在多快";
   面板自己又没有历史数据 (Xray Stats 只给累计值), 所以速率一直是空白。
3. **页面太长**: 磁贴两列铺开要滚很久, 想看"系统"要先越过链式代理和诊断;
   没有导航锚点, 全靠手滚。

于是这一版做了**三件事**, 而不是换一套配色:

1. **回到 A 方案的骨架**: 左侧锚点导航(带计数角标与滚动高亮) + 主列堆叠; 节点区从磁贴改成
   **五列密集表格**, 一屏吃完 5–6 个节点的名称 / 地址状态 / 握手 / 流量 / 操作。
   当初不选 A 是因为"单机只有 5–6 个节点, 侧栏 7 个锚点显得空" —— 现在侧栏承担了
   角标与状态汇总 (启用节点数 / 落地端数 / 诊断结果 / 有新版本 / 管理员 / 主机 / 在线 / 版本),
   本身成了信息位, 不再是空壳。
2. **把"快慢"画出来**: 每个节点一条延迟条, 宽度按「最快 = 满格, 最慢 = 40%」映射,
   颜色阈值 120ms 绿 / 250ms 橙 / 以上红; 顶部指标条的"平均握手延迟"下面补一条各节点
   延迟迷你折线 (峰值肉眼可读)。
3. **重做流量可视化**: 双弧圆环 (上行蓝 / 下行青) + 逐节点双色条 + **实时速率曲线**。
   速率曲线是这版唯一"自己造数据"的地方, 而且刻意做成**只在本页内存里采样**
   (每次 `/api/dashboard` 刷新记一个 `{t, total}`, 留 24 点), 刷新页面就重新开始 ——
   面板不落盘、不假装有历史, 折线旁边直接写「N 点 · 峰值合计 X/s」, 有几笔数据就说几笔。
   计数器被重置 (Xray 重启) 时会把采样窗口清空重来, 不画出一条假的负速率。
   (v2.6.1 / v2.6.2 补: 只有一个采样点时画成一条平线表示"当前速率", 采样点不足时留空 ——
   不画假的趋势线, 游标与端点也要真的隐藏 (CSS 的 opacity 会盖掉 SVG 的 opacity 属性, 得用 inline style);
   版本行不再写"最新 vX" —— `raw.githubusercontent` 有约 5 分钟 CDN 缓存, 刚发完版会拿到旧号,
   「当前 v2.6.1 · 最新 v2.6.0」这种自相矛盾的写法比不写更糟, 远端版本只由徽标表达。)

另外给"升级中"的进度条加了斜纹跑马 (`bar.live`), 只表示"在动", 不谎报百分比;
初始化页那条长请求 (证书签发 30–60s) 也补了同样的不定量进度条。

**动效清单** (全部可被 `prefers-reduced-motion: reduce` 一次性关掉):
状态点呼吸 · 开关回弹 (`cubic-bezier(0.34,1.56,0.64,1)`) · 按钮/卡片 hover 上浮 ·
导航左侧竖条展开 · 链路拓扑虚线流动 · 流量条流光扫过 · 升级进度条斜纹 ·
KPI 顶部渐变线 · 区块入场 stagger (40ms 递增) · 弹窗 `zp-pop`。

### 17.6 v2.6.0 的结构

```
吸顶品牌栏 (logo + 深浅色)
┌ 侧栏 (sticky) ────────┬ 主列 ──────────────────────────────┐
│ 节点        6/6        │ 仪表盘头部 (域名 + 状态药丸 + 5 按钮) │
│ 订阅                   │ 告警横幅 (失败步骤 / IP 访问提示)      │
│ 流量                   │ 指标条 ×4 (节点 / 出口 IP / 延迟+折线 / 运行时长) │
│ 链式代理    1          │ 节点   全宽 · 五列密集表格            │
│ 客户端      1/1        │ 客户端 路由器卡片 + 全屋总开关 + 手机电脑订阅 │
│ 高级 / 分流            │ 订阅   三格式同源                    │
│ 诊断        ✓          │ 流量   圆环 + 实时速率曲线 + 逐节点双色条 │
│ 系统                   │ 高级设置 (SNI / 伪装 / 端口 / 分流 / GeoIP) │
│ 程序更新    新          │ 链式代理 (拓扑 + 落地端 + 入口端 + 列表) │
│ ─────────────          │ 诊断   服务 / 配置 / 证书 / 端口 / 落地端 │
│ 管理员 / 主机           │ 系统   证书 / 服务 / 备份恢复           │
│ 在线 / 版本             │ 程序更新 版本对比 → 确认 → 进度 → 结果   │
└───────────────────────┴────────────────────────────────────┘
```

≤1180px: 侧栏落成顶部横滚导航 (锚点变成胶囊), 主列吃满宽度;
≤620px: 流量卡的圆环与数字改成上下堆叠。

### 8.23 v2.7.0: 路由器客户端 (面板上点开关, 全屋生效)

用户问的是「能不能像智能家居那样, 点一下开关就全自动连上」。能, 但**装这一步逃不掉** ——
路由器不刷机就必须有 root 装一次包。所以设计目标定成: **装的时候只粘一行命令, 装完之后
再也不用登录路由器**。

#### 三块拼起来

| 位置 | 文件 | 做什么 |
|---|---|---|
| 面板 | `views/clients.js` | 「客户端」卡片: 生成安装命令 / 设备卡与总开关 / 手机电脑订阅 |
| 服务端 | `devices.py` + `/c/*` 路由 | 配对码、设备凭据、状态与配置版本 |
| 路由器 | `client/router-install.sh` | 架构探测 → 配对 → 装内核 → 落配置 → 自检 |

#### 几个"不这么做就会出事"的决定

**安装命令里带的是配对码, 不是订阅令牌。** 那行命令会进 shell 历史、会留在终端回滚、
会被截图。用 master token 等于把整个账号交出去, 而且泄露之后你无法只吊销那一台设备。
配对码 30 分钟有效、用掉即废, 换来的是设备专属凭据 (服务端只存 sha256)。

**开关的颜色由设备回报决定。** 点开关只写服务器上的期望状态 (`desired`), 设备下一轮
心跳取走并执行, 再回报 `actual`。面板显示"已连接"的条件是 `desired && actual` ——
否则会出现"界面绿的、路由器其实没连"这种最伤信任的状态。`desired ≠ actual` 的那段
时间显示「同步中…」, 前端再点也不会重复下发。

**控制 agent 与内核是两个独立的 procd 服务。** 第一版把它们放进同一个 init 脚本的
两个实例里, 写下去才意识到: 关代理 = 停那个服务 = 把 agent 一起停掉, 于是面板再也
开不回来。拆成 `zeroproxy` (内核) 与 `zeroproxy-agent` (常驻控制回路) 之后, 开关只
动内核, agent 永远活着。

**"内核在不在跑"不能用 init 脚本的 running 判断。** 同上: 那个状态会把"只有 agent
活着"也算成内核在跑。现在看两件事 —— 我们的开关意图 (core.up 标记) 加上进程真的在
(`pgrep -f $ZP_DIR/mihomo`)。

**配置版本用内容哈希, 不用计数器。** `devices.config_rev()` 把影响订阅内容的字段
(节点启停 / 端口 / 分流模板 / 链路 / 域名的) 哈希一次。计数器要在每个改动点手动 +1,
迟早漏一处; 而心跳写盘如果进了哈希输入, 每 15 秒就会让所有路由器重载一次配置。
顺带把心跳落盘节流到 30 秒 —— 一台设备一天省下 5700 多次 `fsync + rename`, 那是闪存寿命。

**内核二进制由面板分发。** 路由器自己从 GitHub 拉 20 MB 的 mihomo 是国内宽带下最脆弱
的一环。改成面板先缓存 (五个镜像挨个试), 路由器只访问面板一个地址 —— 一条防火墙规则、
一张证书。arm64 上内核约 57 MB, 所以安装脚本会在下载前检查剩余空间, 不够就直接说清楚,
而不是装到一半 ENOSPC。

#### 路由器端的配置为什么长那样

`?profile=router` 走的是一份**整机接管**的配置, 不是"导入一个订阅":

* `tun` + `auto-route`: 全屋透明代理, 而且**可逆** —— 内核一停, 网络立刻回到原样,
  dnsmasq 与防火墙一个字节都没改过;
* `dns` + fake-ip + `dns-hijack`: 域名在连接前就有可路由的假 IP, 分流按域名判定,
  不用改 `/etc/config/dhcp`; 家里设备拿到的 DNS 也一并进内核, 不是只代理 TCP;
* `nameserver-policy`: 国内域名走国内 DNS (拿到就近 CDN), 国外走 DoH 且经代理 ——
  这是"全屋走代理"却不拖慢国内站点的关键; `proxy-server-nameserver` 单独直连,
  避免"要先连上代理才能解析代理地址"的引导死锁;
* `sniffer`: 手机 App 常常直接连 IP, 开了 SNI 嗅探才能按域名正确分流;
* `fake-ip-filter`: 局域网发现 (mDNS/SSDP)、NTP、微信本地回环这些域名必须给真实 IP,
  否则表现是"打印机找不到""智能音箱配不上网";
* `find-process-mode: off` + `log-level: warning`: 路由器上没有进程匹配能力,
  闪存也经不起刷日志。

没装 `kmod-tun` 的机器会自动退到 tproxy 方案 (nft 规则随内核启停增删, 同样不留残留),
只是路由器自身的流量不在覆盖范围内 —— 这一点在终端输出里明说, 不假装一致。

#### 回归与验证

* `pytest` 205 → **221 项**: 新增 `tests/test_devices.py` 16 项 (配对码一次性、安装脚本
  渲染与占位符替换、设备凭据校验、路由器配置带 tun/dns 而手机端不带、开关语义
  (`desired`/`actual`/`connected` 三态)、配置版本只在真变化时改变、移除即吊销)。
* 新增 `scripts/clients_check.cjs` **20 项** (真实浏览器): 空状态 → 生成命令 → 模拟配对
  → 卡片变绿 → 点开关进入「同步中」→ 设备回报后落到「已关闭」→ 手机/电脑 tab → 深色模式,
  并按 `clients-install/connected/dark.png` 三张截图留证。
* 安装脚本除了 `sh -n` / `dash -n`, 还写了一个**本机端到端演练**: 真起面板 → 真拉安装
  脚本 → 真配对 → 真生成 config.yaml (YAML 可解析) → 真跑控制 agent 并观察面板状态
  在 `desired/actual` 之间正确翻转。这个演练当场抓到一个真 bug: `set -e` 下
  `OS_NAME="OpenWrt $(sed … /etc/openwrt_release)"` 会因为 sed 读不到文件而**静默**
  结束整个脚本 (一行输出都没有), 已加 `|| true` 并注明原因。

⚠️ 尚未在真实路由器上跑过 (本机没有 OpenWrt 环境)。第一次真机验证的口径:
`wget -qO- <面板>/c/<配对码> | sh` 跑完后看终端最后三行, 以及在路由器上执行
`zeroproxy status` / 面板上点一次开关看卡片是否在一轮心跳内变绿。

### 8.24 v2.7.1: 升级后新卡片是"空壳"—— 静态资源被浏览器缓存住了

上线 2.7.0 后用户截图反馈: 「客户端」卡片**只有标题和三个 tab, 下面什么都没有**,
而且那三个 tab 是浏览器默认样式的方块。

这不是 JS 报错, 是**缓存**: 页面结构 (index.html) 更新了, 但它的 JS/CSS 没有。

为什么只更新了一半 —— 两边的缓存策略不一样:

* `index.html` 由面板自己的路由送出, 早就带了 `cache-control: no-cache` (这是
  v2.6.29 修过的一个同类问题), 所以它每次都回源 → 用户拿到的是新版页面;
* `/static/` 下的资源由 FastAPI 的 `StaticFiles` 直接送, **只带 Last-Modified/ETag,
  不带 Cache-Control**。浏览器于是按 RFC 的启发式缓存处理 (可缓存"文件年龄的 10%",
  面版这种装了几天没动的文件就是几个小时), 期间连回源校验都不做 → 模块图与样式表
  还是上一版。

于是浏览器跑的是旧的 `dashboard.js` (它根本不知道有 clients 这个视图), 也不去请求
新的 `views/clients.js`; 旧的 `components.css` 里没有 `.tabs` 规则, tab 就退回浏览器
默认样式。用户看到的就是"新卡片是空壳", 而且他不该被要求知道要按 Ctrl+Shift+R。

修法两道防线, 都不需要用户做任何事:

* **资源地址带版本前缀**: `index.html` 由面板渲染时, 把 `"/static/` 改写成
  `"/static/v<版本>/`; 同时把静态目录挂到 `/static/v<版本>` 与 `/static` 两处
  (带版本的先注册, 否则 Starlette 会先命中裸挂载点然后去磁盘找 `v2.7.1/` 目录 → 404)。
  升级后浏览器面对的是**从没见过的 URL**, 必然回源 —— 旧缓存里那些 URL 再也不会被用到;
* **整棵静态树 `cache-control: no-cache`**: 同一个 URL 下的改动 (例如没涨版本号的热修)
  也拿得到; 命中 ETag 就是 304, 代价是每次加载多十来个条件请求。

首页仍然是 `no-cache` + 版本号进 ETag (命中 304), 保留原来的意图。

**回归**: `pytest` 221 → **223 项** (新增: 模块入口与样式表必须带版本前缀、裸路径不许
再出现、两处静态响应都必须 no-cache、首页 ETag 必须含版本号且命中回 304)。
`browser_check` 155 项与 `clients_check` 20 项在改造后的静态服务下重跑仍全过。

### 8.25 v2.7.2: 第一次真机安装: `od: not found` —— 拿 OpenWrt 没有的工具做饭

2.7.1 上线后第一次在真路由器 (GL-MT3000 / OpenWrt 24.10.4) 上跑安装命令,
停在下载内核之后:

```
==> 下载代理内核 (mihomo · arm64)
sh: od: not found
安装失败: 内核无法执行 (架构不匹配?), 请把上面这一行反馈给面板
```

三处问题叠在一起, 一处都不能留:

* **用了路由器上没有的工具**。判断"下载到的是不是 gzip"我写的是
  `head -c 2 | od -An -tx1` 读魔数, 而 OpenWrt 的 busybox 默认**不带 od**;
  命令不存在 → 命令替换得到空字符串 → 代码判定"不是压缩包" → 把 20 MB 的 gz
  原样 `chmod +x` 当内核执行。改用 `gzip -t` (busybox 一定有)。
* **错误信息把人往错误方向引**。"内核无法执行 (架构不匹配?)" —— 真正的失败是
  "文件根本不是 ELF"。现在报字节数, 并列出可能原因 (架构/下载不完整/空间/动态库),
  同时给出一条可复制的反馈内容。
* **失败会自己粘住**。`install_core` 原来只看 `-x $ZP_BIN` 就跳过下载, 于是上一次
  留下的坏文件会让每一次重跑都死在同一个地方, 看起来像"修了没用"。现在复用前先
  真的跑一次 `-v`。

顺带把 `core_up` 改回用 `/etc/init.d/zeroproxy running` 判断内核状态 —— 这在
8.23 里不能用 (内核与 agent 挤在一个服务里, `running` 会把"只有 agent 活着"也算成
内核在跑), 拆成两个服务之后它就是最准的判据; 保留一行 `pgrep` 兜底, 且命令不存在
时只返回非 0, 不会因为 `set -e` 把 agent 打死。

**回归**: `pytest` 223 → **224 项** (新增一条静态审计: 安装脚本的**命令行**里不许
出现 od / hexdump / xxd / readelf / jq / python3 / perl —— 注释里解释"为什么不能用"
不受影响; 并盯住 gzip -t 与复用前先跑 -v 这两点)。同时把端到端演练改成用面板侧的
**压缩假内核**走完整条链路 (下载 → gzip -t 判定 → 解压 → 可执行校验), 而不是预置一个
能跑的文件把这段跳过去 —— 2.7.0 的坑正好在这段里, 演练必须覆盖它
(`ZP_CORE_MIN_BYTES` 就是为这个加的开关)。

### 8.26 v2.7.3: 第二次真机安装: 403 —— 本地看不出凭据已经作废

内核这次下载解压都对了 (gzip 的坑修好了), 停在最后一步:

```
==> 接入账号
  ✓ 已接入过 (设备 dv056b52958542564a), 沿用原有凭据
==> 写入运行文件
curl: (22) The requested URL returned error: 403
安装失败: 拉取/校验配置失败, 请回面板确认已有可用节点
```

`403` 的含义是**面板不认这台设备的凭据** (被移除过, 或者这份凭据本来就是另一台面板
发的)。问题出在安装脚本的判断上: 它只看本地 `device.json` 里"有没有 id 和 secret",
就宣布"已接入过, 沿用原有凭据" —— 而凭据是否还有效只有服务器知道, 本地永远看不出来。
于是用户在面板上什么都没做错, 却拿到一句"请回面板确认已有可用节点", 无从下手。

改成**凭据自愈**:

* 拉配置失败 (403 / 连不上) 时不再直接死: 用**本次命令里的配对码**重新配对一次再试 ——
  那行命令本来就是用户刚在面板上生成的, 码是新的、还没用过;
* 重接也失败 (配对码过期) 才报错, 并且明确告诉他"回面板重新生成一条安装命令" ——
  这是唯一可执行的下一步;
* 顺带识别"换了面板": `device.json` 里记的 base 与本次命令的 base 不一致时直接重接并发一句
  警告, 而不是拿旧凭据去撞 403。

另外把"安装脚本的端到端演练"从临时脚本提成了仓库里的
`scripts/router_install_check.py` —— 两天里它坏了两次, 而两次都只有真跑才看得见
(pytest 只能做静态审计)。这个演练真的起面板、真的用 shell 跑安装脚本 (本机模拟
OpenWrt + 面板侧的压缩假内核), 覆盖 15 项: 安装跑通、内核经过 gzip 判定与解压后
可执行、生成的路由器配置 (tun + fake-ip) 可解析、控制 agent 与面板对话并上报状态、
**以及凭据失效后自动重接**。

**回归**: `pytest` 224 → **225 项** (新增一条静态审计: 配对逻辑必须可复用、
凭据被拒必须自动重接、重接失败必须给出"重新生成安装命令"、换面板必须被识别);
`scripts/router_install_check.py` **15 项**全过。

### 8.27 v2.7.4: 路由器接多台面板 —— 一台内核聚合多个订阅源

"我有多台服务器, 怎么让同一台路由器都用上" —— 答案是:**一台路由器可以接多台面板,
节点在路由器上聚合, 由 mihomo 自己合并与健康检查**。

为什么这么做 (而不是让面板 A 去拉面板 B 的订阅再下发):

* 面板之间**不需要互相认识** —— B 的设备凭据不会经过 A, 少一层凭据泄露面, 也少一处耦合;
* A 挂了不影响 B 上的节点 —— 面板侧聚合会把可用性绑死在 A 这一台上, 正好抵消多服务器的意义;
* 节点聚合、健康检查、故障转移全是 mihomo 的原生能力 (`proxy-providers` + `url-test`),
  不需要我们写合并逻辑。

**同名节点会让 mihomo 拒绝加载整份配置** (旧版 README 里"两条链同名导不进来"是这个原因),
所以每个面板输出的节点名自动带**自己域名的前缀** (`hkk.i3.pub · 东京-01`) —— 域名本来就是
每台面板唯一的, 不需要路由器传任何参数。

协议上两端各做一件简单的事, 都不碰 YAML 解析:

* 面板侧新增两种输出 (设备凭据鉴权): `?format=provider` 只出节点 (供 proxy-provider 拉),
  `?format=skeleton` 出骨架 (端口/DNS/tun/嗅探/规则齐全, `proxy-providers` 是空 map、
  组的 `use` 是空列表)。骨架用"空结构"而不是自定义标记, 是为了让它本身就是一份合法配置 ——
  出问题时能直接拿去跑;
* 路由器侧按行替换这两个空结构 (填进它自己那几台服务器的 provider 定义)。**单服务器时仍走
  原来那条已验证的路径** (面板给整份配置, 内联节点), 只有两台及以上才进 provider 模式。

路由器上与它配套的命令:

```
zeroproxy add https://面板:8899/c/<配对码>   # 从面板复制一行链接, 粘进来即可接入
zeroproxy servers                           # 列出已接入的面板
zeroproxy drop <键>                          # 摘掉一台 (重建失败会自动回滚)
zeroproxy refresh                            # 重新拉取全部节点
```

`zeroproxy add` 用面板「客户端」页生成的那条安装命令里的链接, **不需要重跑安装、也不需要 SSH
改配置**; 接入后配置自动重建并重载, 失败时旧配置继续跑。

**回归**: `pytest` 225 → **227 项** (新增: provider 格式只能有 proxies 且节点名带域名前缀;
骨架必须留空 providers 与 use、且其余部分与单服务器配置一致);
`scripts/router_install_check.py` 15 → **22 项** —— 演练里真的起了**两台面板**, 用路由器 CLI
把第二台接进去, 断言配置变成两个 provider、组的 `use` 填上了两个键、节点不再内联; 再 `drop`
回去, 断言退回单服务器路径。

这个演练当场抓出三个只有跑起来才会暴露的坑 (三个都会在真机上变成"莫名其妙不能用"):

* `sed 's#^https\?://##'` —— `\?` 是 GNU 扩展, BSD sed 不认, 于是面板地址被截成 `http`,
  两台服务器的键撞成一个, 第二台直接把第一台覆盖掉。改成 POSIX 的 `https*://`;
* 键里丢掉了端口 —— 同一台服务器上的两个面板 (不同端口) 会撞名。端口现在保留;
* `awk -v block="<多行>"` —— 值里带换行时 BSD awk 直接报 "newline in string"。改成把
  provider 段写进临时文件, 用 POSIX 的 `getline < file` 读。

### 8.28 v2.7.5: 路由器端管理界面 (LuCI 页面)

用户要的"在路由器面板上粘一个配对码就完成管理" —— 做在 LuCI 里了。

**形态**: `/www/zeroproxy/` 下一个静态页面 + `/cgi-bin/zeroproxy` 数据接口, LuCI 菜单加一项
「服务 → ZeroProxy」。为什么不自己起一个监听端口: 路由器上每一个监听端口都是可能被扫的
入口; 这里复用 uhttpd, 并且 cgi **逐次校验 LuCI 会话** (`ubus -S <sid> call session get`) ——
只有已登录 LuCI 的浏览器拿得到数据, 也不用再发明一套登录。菜单那一项是 LuCI JS 的承载页
(iframe), 所以"能不能打开这个管理面"由 root 登录决定。

页面做四件事: 状态与模式 (TUN/tproxy)、全屋总开关、服务器列表 (可移除)、粘贴链接添加服务器,
外加一个日志折叠区。加服务器走的是 CLI 同一条链路 (`zeroproxy add`), 不是第二套实现。

**分发方式**: 界面文件由面板提供 (`/c/ui/{name}`, 白名单, 匿名可达但不含任何密钥),
路由器安装时落盘。于是界面更新只要重跑一次安装命令, 不用给客户端做版本管理。
面板版本较旧时脚本会跳过界面并保留命令行 (不阻塞安装)。

**回归**: `pytest` 227 → **234 项** (6 个界面文件都能取到 + 名字白名单拒绝路径穿越 +
界面代码里不许出现任何凭据 + cgi 必须真的校验会话); 新增
`scripts/router_ui_check.cjs` **13 项** —— 用模拟路由器 (按 cgi 同样的 JSON 契约应答) 在真实
浏览器里验: 未登录时明确提示而不是空白页、状态渲染、开关、添加合法/非法链接、移除、日志,
截图 `work/browser-check/router-ui.png`。

### 8.29 v2.7.6: 真机三连: TUN 没建起来 / LuCI 菜单不出现 / 界面 403

MT3000 上重跑安装命令后的三个现象, 各自的原因都不在"安装流程"上:

* **`TUN 可用` 但还是没建出 tun 设备** —— `/dev/net/tun` 这个节点是 kmod 包**装的时候**
  创建的, 内核模块要 `modprobe tun` 才真正进内核。只检查节点存在是不够的 (现在两件事都做);
* **LuCI 菜单里没有 ZeroProxy** —— 菜单是 LuCI 自己缓存的索引 (`/tmp/luci-indexcache*`),
  只 `reload rpcd` 不够。装了菜单文件必须清这个缓存 (现在清);
* **`http://192.168.8.1/zeroproxy/` 403 (nginx/1.26.1)** —— GL.iNet 固件的 80 端口是
  **nginx**, 不是 OpenWrt 默认的 uhttpd; 界面文件按"uhttpd 的 /www 就是文档根"设计,
  在这类固件上不一定成立。安装脚本现在会**本机自检**这个页面, 不通过就当场打印排查命令
  (问 nginx 的 root 在哪、/www 长什么样、谁在听 80), 而不是让用户看到 403 再猜。

顺带修掉一处自相矛盾: 结尾摘要原来只看 `/dev/net/tun` 存在就写"模式 TUN", 与上面那句
"TUN 未出现, 改用 tproxy"打架。现在按实际生效的模式报 (verify 里记下来)。

### 8.30 v2.7.8: 界面改从 /cgi-bin/ 发出 —— GL.iNet 是 nginx + fcgiwrap

真机排查结果: 80 端口是 **nginx (1.26.1)**, 而它的 `/cgi-bin/` 走 **fcgiwrap**
(`fastcgi_pass unix:/var/run/fcgiwrap.socket`) —— LuCI 自己就走这条路, 所以
`/cgi-bin/` 一定通; 相反 `/www/zeroproxy/` 这种静态目录在这套固件上返回 403
(nginx 的文档根/规则是厂商私有的, 不该去猜)。

于是界面**由 cgi 脚本自己发出**: 无参数 = 返回页面, `?file=app.js` = 返回脚本,
两者都不需要登录 (页面代码不含任何机密); 数据接口 (`?a=status|add|drop|toggle|refresh|log`)
仍然逐次校验 LuCI 会话。接口从 `PATH_INFO` 改成 **query 参数** (`?a=…`) —— fcgiwrap
不保证把 PATH_INFO 交给脚本, 而 query 一定会到。安装脚本的自检与打印的地址也跟着改成
`http://<路由器>/cgi-bin/zeroproxy`; LuCI 菜单那一项指向同一地址。

静态文件仍然写到 /www/zeroproxy/ (uhttpd 系的固件本来就能直接用), 只是不再依赖它。
`scripts/router_ui_check.cjs` 的模拟路由器同步改成同一套契约, 13 项仍全过。

### 8.31 v2.7.9: 重跑安装不该需要配对码 (也不该把路由器塞满)

用户反馈: "重跑命令我就要先把原来的移除, 然后再生成一个新的, 重复后就把路由器的空间给跑没了"。

根因是我给的流程: 安装命令里带的是**一次性**配对码, 拿它当日常更新入口, 就必然变成
"每次更新 → 新配对码 → 面板上多一台设备 → 手动移除旧的 → 路由器的凭据又指向被移除的设备
→ 下次还得重新配对"。这个循环是我造成的。

修法: 新增**固定地址的更新命令** `wget -qO- <面板>/c/install.sh | sh` —— 不带配对码。
已装好的机器重跑它只做三件事: 更新界面与 agent、重建配置、重启; **不配对、不在面板上多出设备**。
脚本在"没有配对码"时会明确拒绝自作主张重新配对 (那正是多出设备的原因), 并告诉用户什么时候
才需要那条带码的命令。

顺带: 每次运行前清掉上次中断留下的半截内核下载 (路由器闪存小, 20 MB 的临时文件不该躺着);
面板的「客户端」卡片上也写明了这条更新命令, 免得下次还要问。

### 8.32 v2.7.11: 界面卡在"未登录 LuCI" —— GL.iNet 的后台不是 LuCI

真机截图: 页面能打开了 (v2.7.8 的 /cgi-bin/ 改对了), 但一直显示"未登录 LuCI"。

原因是我把前提搞错了: **GL.iNet 的管理后台是它自己的 Vue 界面, 不是 LuCI** —— 登录它
不会产生 LuCI 会话 (LuCI 在 /cgi-bin/luci, 是另一个入口、另一套会话)。而我的 cgi 只认
LuCI 会话, 于是这台设备上永远是"未登录"。

改成**三种凭据任一即可**:
  ① URL 里带一次性令牌 (`?k=…`) —— `zeroproxy ui` 打印的就是它, 并顺手种成 cookie;
  ② 已种下的令牌 cookie (之后同一浏览器不用再带);
  ③ 有效的 LuCI 会话 (走 LuCI 菜单进来的人, 保持原样)。

令牌在安装时生成 (16 字节, `0600`), 界面里也给出 `zeroproxy ui` 这条命令。
"不新增一套登录"的初衷没变: 令牌只是为了让**登录了路由器后台的人**能拿到界面,
而路由器后台本身 (不管哪一套) 都在 LAN 内、都要密码。

### 8.33 v2.8.0: 首屏慢、播放快 —— 国外域名别再"DoH 经代理"

真机反馈: 浏览器打开 YouTube 页面非常慢, 4K 视频页载入也慢, **但视频一开始播就满速**。

这个组合(首屏慢 + 播放快)说明慢在**域名解析**上, 与带宽无关: 一个页面首屏要碰几十个
域名 (googlevideo / ytimg / gstatic / googleusercontent…), 而我给国外域名配的是
**DoH 经代理出去** —— 每解析一个新域名都是 路由器 → 内核 → 节点 → Cloudflare 两个来回,
几十个串起来就是十几秒。播放快是因为那条长连接的域名早就解析完了。

而被代理的域名**本来就不需要在本地解析**: fake-ip 把域名映射留在 mihomo 手里, 转发给
节点时带的是**域名**, 由落地节点在当地解析 —— 又快又不怕污染。所以 `nameserver-policy`
现在只留一条"国内/私有域名走国内 DNS", 国外域名的 DoH 策略整个去掉。

**回归**: `pytest` 235 → **236 项** (断言路由器配置的 nameserver-policy 只剩国内那条,
且配置里不出现任何 DoH 服务器 —— 把 DoH 策略加回去会判红)。

### 8.34 v2.8.1: 多服务器时只有第一台收到心跳 (第二台永远显示离线)

真机反馈: 在第一台面板关掉总开关, 再在路由器界面加第二台服务器 —— 第二台面板一直
"同步中", 最后变离线。

根因: agent 的心跳**只发给第一台服务器** (`first_server`), 而且开关也只从它那台读。
于是第二台除了配对那一刻以外再也没收到过上报, 90 秒后自然判离线; 面板上那个"同步中"
是"期望开了但设备没回应"的显示。

改成: **每一台都发心跳**(各自用自己的设备凭据), 总开关取 **任一为关则关** ——
任一面板关掉, 全屋就断; 在那台上重新打开即恢复。新设备默认是"开", 所以没被碰过的
面板不会干扰这个规则。

顺带: `zeroproxy add` 之前把型号写死成 `router` 上报, 面板上那台设备就叫 "router"
(真机截图里就是这个)。现在上报真实型号 (`/tmp/sysinfo/model`) 与主机名。

**回归**: `scripts/router_install_check.py` 22 → **24 项** (演练里两台面板都要收到心跳,
只喂第一台会判红 —— 这正是真机踩的坑)。`pytest` 236 项全过。

### 8.35 v2.9.0: 必须走落地的站点 (OpenAI / Netflix / Disney+ / Gemini / Claude …)

用户情况: 香港服务器 + 一个"香港→美国"的落地节点。能上网, 但 ChatGPT 这类打不开 ——
因为**链式节点的延迟永远高于直连节点**, 所以"自动选择"永远选香港, 而那些服务只认
落地地区的 IP。

这不是故障, 是策略缺失: "哪些站点必须走落地"以前没有地方表达。现在它是配置的一部分,
三端 (路由器/手机/电脑) 同时生效:

* 新增策略组 `🌍 落地节点`, 成员是**链式节点**(名字里带"链式"); 没有链式节点时它的
  兜底成员就是 `🚀 节点选择` —— **没配落地的用户行为完全不变**;
* 规则**放在国内直连之前**(不然会被 cn 规则抢先放行):
  - AI: OpenAI / ChatGPT / Claude / Gemini / Perplexity / Grok / Midjourney / Poe … (显式域名)
  - 流媒体: Netflix / Disney+ / HBO / Prime Video / Hulu / Spotify / YouTube … (分类 + 显式域名)
* 写法上两类规则并用: `GEOSITE` 覆盖广(一个分类几百域名), `DOMAIN-SUFFIX` 不依赖 geo
  数据库收录 —— 对"必须能通"的 AI 服务用后者兜底。路由器端还要等 provider 拉完节点才能
  建组, 所以多服务器模式用 `filter: (?i)链式` 从 provider 里筛。

**回归**: `pytest` 236 → **238 项** (落地规则在两种订阅里都存在、在国内直连之前、
组里的兜底成员正确; 多服务器骨架的落地组必须是空 use + filter + 兜底成员)。
路由器演练 25 项全过。

### 8.36 v2.9.2: 真机第三次: 分流数据库下载超时 —— GeoIP / GeoSite 也由面板分发

MT3000 上第三次跑安装命令, 这次停在"写入运行文件"的下一行:

```
==> 写入运行文件
time=... level=error msg="can't initial GeoIP: can't download MMDB: context deadline exceeded"
time=... level=error msg="rules[38] [GEOIP,CN,🎯 全球直连] error: ... context deadline exceeded"
configuration file /etc/zeroproxy/config.yaml.new test failed
安装失败: 拉取/校验配置失败, 请回面板确认已有可用节点
```

**这不是配置写错了, 是数据拿不到。** mihomo 加载 `GEOSITE` / `GEOIP` 规则时必须有分流
数据库, 而**缺数据不是"跳过那几条规则", 是整份配置加载失败**(上游 `component/geodata/init.go`:
`InitGeoIP` 找不到文件就去 `geox-url` 下载, 失败即返回错误; `NewGEOIP` 把它冒泡成
`rules[N] ... error`)。它自己的默认下载地址是 GitHub Release —— 而路由器装机时**还没有
任何代理可用**, 那一步在国内宽带上就是 90 秒超时。

写成"给配置加个超时/重试"都治不了本: 路由器需要的是一个**它一定能连上的地址**。这个项目
早就有一条这样的路 —— 内核二进制就是面板去下、缓存、再分发的 (`/c/bin/{arch}`), 于是
分流数据库照同一套做:

* 面板: `/c/geo/{name}` —— 只有两个名字 (`geoip.metadb` / `geosite.dat`, 白名单), 面板侧
  按内核那套多镜像顺序下载并缓存 (`data/client/geo/`, `ZP_GEO_MIN_BYTES` 可调下限,
  一周过期重取)。体积是挑过的: 上游给路由器准备的 `geoip-lite.metadb` 只含 CN/私有地址
  (0.4 MB), 配一份完整 `geosite.dat` (4 MB) 一共 4.4 MB —— 是面板自己那两份 Loyalsoldier
  (28 MB) 的六分之一, 路由器闪存吃得下;
* 路由器: 安装时从面板把这两份文件取到 `/etc/zeroproxy/` (mihomo 在 `-d` 目录里按名字
  找, 大小写不敏感), 之后**整个装机链路不再需要外网**; 配置里的 `geox-url` 也一并指向
  面板 —— 万一文件被删, 它补的也是面板, 不是 GitHub;
* 拿不到数据时不装死: 面板会给一份**降级配置**(只去掉 geo 规则, 保留 tun / DNS / 分组 /
  MATCH), 先让它能上网, `agent` 每轮重建配置前都会再试一次取数据, 面板恢复后自动换回
  完整分流 —— 用户不用再登录路由器做任何事;
* **旧面板要在装机当场被认出来**: `/c/pair` 现在带回一个能力位 `geo`, 没有它 + 本地没有
  数据, 安装直接停下并说明"先在面板上点「程序更新」" —— 而不是让人对着"拉取/校验配置失败,
  请回面板确认已有可用节点"发呆 (旧面板给的配置一定带 geo 规则, 而它没有 `/c/geo`)。

顺带修掉同一段代码里的两处: 路由器配置里那个 `global-client-fingerprint` 在 v1.19.32 已经
被移除 (每条 proxy 自己都有 `client-fingerprint`), 每次启动都往日志里写一条 error; 以及
agent 上报的客户端版本号一直硬编码 `1.0.0`, 现在跟着 `SCRIPT_VERSION` 走。

**回归**: `pytest` 244 → **251 项** (分流数据库必须由面板发、文件名必须是 mihomo 认的那两个、
本地已有数据时不许联网、路由器配置的 geox-url 指向面板而手机端仍走公共镜像、降级配置里
一条 geo 规则都不许留、安装脚本里不许出现 github/jsdelivr/MetaCubeX)。`scripts/router_install_check.py`
24 → **37 项** —— 演练里真的从面板取一遍数据、真的删掉数据看它降级、再让 agent 自己取回来。
另外用**真的 mihomo v1.19.32 + 真的上游分流数据**在本地跑通了整条链路 (下载 → 落盘 →
`mihomo -t` 通过), 对照实验: 同样一份配置在空目录里就是真机那条
`can't download MMDB` / `test failed`。

### 8.37 v2.9.3: 真机第四次: 只剩 89 MB —— 预检把"已经有内核"的机器也按首次安装卡

上一版推送后, 用户在路由器上重跑更新命令, 这次停在环境检查:

```
==> 检查环境
  ✓ 设备: GL.iNet GL-MT3000 · arm64 · OpenWrt 24.10.4 (内核 6.6.110)
安装失败: 可用空间不足: 需要约 90 MB, 当前只有 89 MB。
```

那 89 MB 正是**上一次失败的安装**留下的: 内核 (解压后约 57 MB) 已经在 `/etc/zeroproxy/`
里躺着了, 这一轮它本来会被原样复用, 根本不需要再下 20 MB —— 可预检只认一个写死的
"90 MB" (那是"要下内核"时的峰值: 20 MB 压缩包 + 解压后 57 MB), 于是把一台什么都不缺的
机器挡在门外, 而且差得只有 1 MB, 看上去特别像"路由器真的满了"。

修法: 预检按**这一轮到底要不要装内核**算门槛 ——

* 内核已经在且真的能跑 (复用判据与 `install_core` 完全一致, 见 `core_reusable()`) →
  本轮只多写几 MB 的分流数据库, 要求 20 MB;
* 要重新下载 (首次安装, 或上次留下的是个跑不起来的坏文件) → 仍然要求 90 MB, 并说清
  这 90 MB 花在哪儿 (20 MB 压缩包 + 解压后 57 MB);
* 两种情况各自的报错文案不同: 前者告诉用户"内核已在位, 清一下 /tmp 就行", 后者才是
  "释放空间或换设备"。

顺带把面板上的说明改成同一件事: 首次安装 ≥ 90 MB, **已经装过内核的机器**重跑安装命令
只要十几 MB。

**回归**: `scripts/router_install_check.py` 37 → **39 项** —— 演练里伪造一个 `df`
(剩 89 MB, 就是真机那个数), 空目录里必须被挡下并说明要多少, 放进一个可执行的内核之后
同样的剩余空间必须放行。`pytest` 251 项全过。

### 8.38 v2.9.4: 升级脚本自己也能走反代 —— 更新通道不该是唯一没有镜像的那条路

真机现象: 面板停在旧版本, 用户点完「程序更新」, 路由器那边拿到的脚本还是 `v1.0.0`
(面板代码根本没换)。从外部探一下就能确认: 面板首页还是 `v2.9.1`, `/c/geo/geosite.dat`
是 404 —— 也就是升级那一步没成功。

根因: 这个项目里几乎每条出网的路都有镜像 —— 内核二进制、分流数据库、版本号检查
(并发问 raw / gh-proxy / jsDelivr 取最高版本)。**唯独 `upgrade.sh` 下载代码那一句只认
`https://github.com` 直连**, 拿不到就只有一句"无法访问 GitHub"。而升级通道恰恰是用户唯一
的自救手段: 装机时就已经卡在旧版本的人, 没有第二条路把自己修好。

修法: `GH_MIRRORS` = 直连 → `gh-proxy` → `hk.gh-proxy`, 每个前缀依次试 SHA 快照与带
时间戳的分支 / tag; GitHub API 拿不到 SHA 时照旧退回分支地址 (`?t=` 绕开 CDN 缓存)。
面板里那个「一键更新」按钮走的是同一份脚本 (`update.py` 先复制到临时目录再执行), 所以
按钮和命令行一起变好。

已验证 (真网络): 在**直连 github.com 不通**的本机,
`https://gh-proxy.com/https://github.com/<repo>/archive/refs/heads/main.tar.gz?t=…`
真的下到了当前代码 (解出来的 `__version__` 就是这一版)。

**回归**: `scripts/upgrade_sim.sh` 23 项全过 —— 包括"下载失败"那条路径 (所有镜像都失败时
仍然正确地回滚, 现有部署不被破坏)。

### 8.39 v2.9.5: 路由器界面那半个开关 —— 未授权时它只是"读不到", 不是在关着

真机反馈: "路由器的网络已经连上面板了, 但路由器后台那个全屋代理开关是关的, 而且点不开,
是 bug 吗?" —— 截图里的页面正是**未授权态**: 顶部一行红字"未授权 — 在路由器上执行
`zeroproxy ui` 拿到带令牌的地址", 开关停在初始位置、服务器卡在"正在读取…"。

代理本身没问题: 那个页面只认两样东西 —— 地址里的 `?k=…` 令牌, 或者一个有效的 LuCI 会话
(GL.iNet 的后台不是 LuCI, 登录它什么都没有), 拿不到任何一个时 `status` 接口就拒答,
`render()` 根本不会执行。问题在于它**看起来像坏了**: 一个真的能点、点了没反应的开关,
比一句"未授权"更容易被理解成故障。

两处一起改:

* 页面 (`client/luci/app.js` + `index.html`): 读不到状态时进入明确的只读说明态 ——
  开关与按钮全部禁用 (灰掉, 不再是"看起来能点"), 并把下一步直接写出来:
  `zeroproxy ui` → 用它打印的带 `?k=` 的地址打开一次, 之后同一浏览器用普通地址也认;
  不想开浏览器就用 `zeroproxy status | on | off`;
* 安装脚本: 令牌的生成原来挂在"有没有 LuCI"分支里面 —— 没装 LuCI 的固件上
  `zeroproxy ui` 会打印一条**没有令牌**的死地址 (页面永远未授权)。现在无条件生成;
  安装摘要里打印的也改成**带令牌**的那条 (`http://<路由器>/cgi-bin/zeroproxy?k=…`),
  并提示"打开一次即可"。

**回归**: `scripts/router_ui_check.cjs` 13 → **16 项** (未授权时: 开关禁用 / 按钮禁用 /
页面里必须出现 `zeroproxy ui` 这条可执行的下一步); `pytest` 251 → **252 项** (安装脚本的
令牌必须在 LuCI 分支之前无条件生成, 且摘要里打印的地址必须带 `?k=`)。界面截图见
`work/browser-check/router-ui.png`。

### 8.40 v2.9.6: 把"打开路由器控制台"这最后一步手动操作也去掉

上一版把未授权页面改好了 (禁用控件 + 写明命令), 但那仍然要求用户回终端抄一条带令牌的长
地址 —— 对一个"装完就想用"的东西来说, 这一步是多余的。三处一起改:

* **面板上直接点开**: agent 每 15 秒的心跳里带上这台路由器的管理界面地址 (含界面令牌),
  面板「客户端」那张设备卡因此多一个「打开路由器管理界面」按钮 —— 刚装完的人在同一局域网
  点一下就进去, 全程不用回终端。地址只在路由器所在的局域网内可用; 面板只存不解释, 并且
  只接受 http(s) 且路径里带 zeroproxy 的值 (它会进前端 HTML, 不能变成注入面);
* **打开一次, 记住一年**: 那条地址种下的 cookie 从会话级改成 `Max-Age` 一年。以前关掉
  浏览器就忘, 第二天用普通地址进来又是"未授权" —— 看起来像时好时坏;
* **令牌改到 `write_files` 里生成**: 它属于客户端凭据 (agent 要拿它上报), 与"这台固件有没有
  网页界面"无关; 挂在 `install_ui` 的 LuCI 分支里是上一版留下的最后一处依赖。

为什么不干脆放开局域网: 家里有访客设备 / 摄像头 / 租户的网段时, 谁都能把全屋代理关掉、
看到你的面板地址。这道令牌只守住**控制台页面**, 代理本身不受影响 —— "装完即通"一点没变。

**回归**: `scripts/router_install_check.py` 39 → **40 项** (断言 agent 上报的管理界面地址真的
进了面板); `scripts/clients_check.cjs` 21 → **23 项** (设备卡上有入口 + 新窗口打开, 不把面板
顶掉); `pytest` 252 → **253 项** (上报地址的校验: `javascript:` / 不相关路径一律丢掉)。

### 8.41 v2.9.7: 真机第五次: 装到"下载代理内核"就不动了 —— 那一步在面板侧没有总时限

现场: **GL.iNet GL-MT3600BE · arm64 · OpenWrt 25.12.5 (内核 6.12.94)**。安装命令跑到

```
==> 下载代理内核 (mihomo · arm64)
```

就停在那里。没有报错, 也没有进度; 等十分钟左右被路由器自己的 `curl -m 600` 掐断,
留下一句"下载内核失败 (面板上该架构的二进制没有缓存成功, 请稍后重试)"。重跑一次, 还是
停在同一行 —— 于是它看起来像"路由器有问题", 而三个真凶一个都不在路由器上。

**一、面板在请求里同步取 20 MB, 而且没有总时限。** `/c/bin/{arch}` 直接调用
`fetch_core()`, 那个函数顺着镜像表一个个试, 每个镜像 `timeout=180`。问题在于 urllib 的
`timeout` 是**单次 socket 操作**的上限, 不是整段传输的上限: 一个"能连上、每秒滴几 KB"
的镜像可以让这个循环永远不返回。GEO 那边早就为此加过总时限 (`GEO_DEADLINE`), 内核这条
路径当初漏了 —— 5 个镜像 × 180 秒只是纸面上的上限, 实际是"没有上限"。

**二、面板从不预热**, 第一次安装必然现取。面板到 GitHub 的线路好不好, 和用户家里那台
路由器一点关系都没有, 但表现出来的却是路由器那边"卡住"。而且取失败之后没有任何地方
能看到原因 —— 路由器终端里只有那行不动的输出。

**三、OpenWrt 25.12 起包管理器从 opkg 换成了 apk** (Alpine 那套, 安装包是 `.apk` 不是
`.ipk`)。客户端的依赖安装只认 `opkg`, 在这类固件上就是**静默跳过**: `kmod-tun` 与
`kmod-nft-tproxy` 一个都没装, 整个安装过程全绿, 而 TUN 建不出来、tproxy 回退也没有
nft 规则 —— 全屋代理名存实亡。这个错误比"卡在下载"更安静, 也更贵。

三处一起改:

* **面板侧: 取内核有总时限, 而且请求不再挂在那里等。** `/c/bin/{arch}` 没缓存时立刻回
  `503` + `Retry-After: 5` + 一句人话("面板正在准备 arm64 内核…这不是错误"), 同时后台
  开取 (`ensure_core_async`)。取的过程有三个闸门: 每个镜像有自己的连接/读取超时;
  官方直连只给 `ZP_CORE_DIRECT_BUDGET`(25 秒), 被黑洞时不会吃掉整个预算 (GEO 那边
  的教训"直连排第一会白吃掉整个时间预算"在这里同样成立); 读循环里检查**墙钟**
  `ZP_CORE_DEADLINE`(240 秒) —— 只有墙钟管得住"一直有数据但极慢"的连接。
* **面板侧: 能"先把内核准备好"。** 新增 `/c/core/status` (匿名, 只有版本号 / 资产名 /
  进度, 不含任何凭据)、`POST /api/devices/cores/{arch}/prepare`, 以及 `/c/pair` 时顺手
  预热该架构 —— 配对成功的那一刻面板就开始取, 等路由器真的来拿时多半已经好了。
  面板「客户端」卡片上多了一行状态和一个「准备内核」按钮 (取的过程中显示真实字节数),
  于是"内核准备好了没有"这件事在**发安装命令之前**就能看见。
* **路由器侧: 等也要等得明白。** 客户端把内核下载拆成"带进度的下载 + 有上限的等待":
  后台小循环每 5 秒报一次已下载多少 KB (以前这一段时间一行输出都没有 —— 用户分不出
  是慢还是死); 面板回 503 时按 `Retry-After` 重试, 并把面板的**真实进度**念出来
  (`面板正在取内核… 已取 12 MB`); 等满 `ZP_CORE_WAIT`(360 秒, 比面板那 240 秒长, 免得
  两边一起超时) 或看到面板自己失败, 就停下并给出**可执行的下一步**(去面板点「准备内核」/
  手动把压缩包放进 `data/client/cores/`)。刻意**没有**做"路由器自己直连 GitHub 兜底":
  装机时这台机器还没有代理可用, 那只会变成第二次超时 —— 2.9.2 的教训。
* **依赖安装认两代包管理器**: `apk add` (25.12+) 与 `opkg install` (24.10 及更早) 都试,
  失败时把"手动补哪一条"原样打出来。
* **架构表补两个洞**: `armv6` 有独立构建 (`mihomo-linux-armv6-*`) —— 以前把它兜到 armv7
  上, 结果是"下载、解压、校验全过, 一执行 Illegal instruction"; `mips64`(大端) 补上。
  `uname -m` 认不出来时用 OpenWrt 自己的 `DISTRIB_ARCH` 兜底 (`aarch64_cortex-a53` /
  `mipsel_24kc` / `arm_cortex-a7_neon-vfpv4` 这些就是目标名)。
* **顺手抓到一个只会在"真的连不上面板"时触发的坑**: `die "连不上面板 $ZP_BASE。"` ——
  变量名后面紧跟中文字符时, bash / 某些 ash 会把高字节也算进变量名, 于是这句本该告诉
  用户"面板不可达"的话, 在 `set -u` 下变成 `ZP_BASE?: unbound variable`。花括号一加就好
  (`${ZP_BASE}`), 断言也进了 pytest。

运维旋钮 (面板侧, 都在 `ZP_HOME` 的环境里):

| 变量 | 默认 | 作用 |
|---|---|---|
| `ZP_CORE_MIRRORS` | 官方 + 4 个公共反代 | 整体替换镜像表 (`https://自己的镜像/{url}`, 逗号分隔) —— 面板自己取不到上游时最有用的一条 |
| `ZP_CORE_DEADLINE` | 240 | 一次取内核的总时限 (路由器端的等待比它长) |
| `ZP_CORE_SOURCE_TIMEOUT` / `ZP_CORE_DIRECT_BUDGET` | 60 / 25 | 单个镜像 / 官方直连那一档的超时 |
| `ZP_CORE_VERSION` | v1.19.32 | 固定的 mihomo 版本 (路由器端配置是按这一版的行为写的) |

面板实在取不到时还有一条兜底: 把 `mihomo-linux-arm64-<版本>.gz` 手动放进
`data/client/cores/`, 面板立刻就会把它当"已缓存"分发 (面板 UI 上写着确切的文件名)。

**回归**: `pytest` 253 → **258 项** (新增: 内核没缓存时 `/c/bin` 必须**立刻**回话而不是把
请求挂住 —— 用一个"只握手、每秒滴一点"的本地黑洞服务器复现那一刻; 取内核必须按总时限
放弃; 状态接口要给出资产名; 「准备内核」幂等且不会重复下第二遍; 安装脚本必须同时认
`apk` 与 `opkg`、必须有进度 / 上限 / 下一步、`$VAR` 后面紧跟非 ASCII 必须加花括号)。
`scripts/router_install_check.py` 40 → **48 项** (新增一节: 面板取不到上游时, 安装命令
**有界地失败**并说出下一步, 而不是一行不动地等; 面板把内核准备好之后, 同一条命令一次
装完)。`scripts/clients_check.cjs` 23 → **26 项** (真实浏览器里点「准备内核」→ 卡片显示
"正在取内核", 且不假装已就绪)。`scripts/clients_check.cjs` 与演练里的"面板上游"都是
本地假服务器, 所以这几条断言离线可跑、也不会真的去下 20 MB。

### 8.42 v2.9.8: 装是装上了, 但"下载那一段"还是慢 —— 两段路要分开治, 自建镜像进来

v2.9.7 之后用户在新装时的新反馈: 不再卡死, 但**下载阶段非常缓慢** (国内线路 + 被墙)。
这次给了两个自建加速站 (GitHub 反代 / Docker 镜像站), 让程序按实际情况取用。

先把"慢"拆成两段 —— 它们的治法完全不同, 而以前的输出看不出是哪一段慢:

* **① 面板 → 上游** (GitHub): 20 MB 走公共反代。公共前缀会被大量用户挤, 一个
  "能连上但只有几十 KB/s"的镜像能把整个 CORE_DEADLINE 吃掉却什么也给不了。
* **② 路由器 → 面板**: 家宽到海外面板同样可能只有几十 KB/s —— 这条路上以前没有任何
  出口, 只能干等。

两处一起改:

* **自建镜像进默认表, 而且排第一**: `github.i3.pub` 是运营方自建的 GitHub 反代 (写法同
  gh-proxy: 把原始地址整个拼在后面)。实测它对 release 资产与 meta-rules-dat 都返回
  `206` (支持 Range), 于是它同时服务**内核二进制**与**分流数据库**两张表, 都排第一;
  公共前缀随后, GitHub 直连排最后 (受限线路上直连是"卡满超时再失败", 排前面只会白吃
  预算)。`docker.i3.pub` 这次没接 —— 它是 Docker registry 镜像, 而本项目的安装链路
  全程不拉容器镜像 (面板是 systemd + 静态二进制, 路由器端也是静态二进制); 哪天真做成
  容器分发再回来接它。
* **镜像速率闸门**: 取内核 / 分流数据时, 每 1 MB (分流数据每 256 KB) 回头看一次速率 ——
  慢到**按当前速率跑不完这份文件**就立刻换下一个镜像, 并把实测速率记进错误里
  ("`gh-proxy.com 太慢: 34 KB/s (换下一个镜像)`")。判据是"还要多快才来得及", 不是拍出来
  的固定值 —— 慢但能在时限内跑完的镜像不该被踢掉。以前一个慢镜像 = 整个预算报废。
* **路由器端也能直连镜像**: 面板在 `/c/core/status` 里把**自己的镜像表 (完整 URL, 已按
  架构拼好) + 官方直链 + 期望大小 + sha256 + 建议顺序**一起给出来。安装时默认还是面板
  直传 (只访问一个地址), 但它有一个观察窗口 `ZP_CORE_PANEL_BUDGET` (默认 90 秒): 90 秒
  没下完就说清原因 ("面板直传没能在 90 秒内完成 (已下 3184 KB, 35 KB/s)") 并改走直连
  镜像。客户端**不拼模板** —— 镜像表只有面板那一份实现, 换表时两边不会走偏。
  自建镜像的人可以 `ZP_ROUTER_SOURCE=mirror` 把顺序反过来 (哪条快就固定哪条)。
* **下到的东西要验证**: 直连镜像是第三方, 中间任何一跳都可能给你别的东西。面板给
  期望大小与 sha256, 客户端落盘前比一遍 (没有 `sha256sum` 的 busybox 至少比大小),
  对不上就丢弃重来。
* **进度里有速率**: 每 5 秒一行 `… 已下载 3584 KB (286 KB/s)`。以前只有"已下载多少"——
  用户分不出"慢"和"死", 我们也无从判断是哪一段慢。

写这几条时又抓出两个真 bug (都由演练抓到, 都在"看起来正常工作"的路径上):

* **curl 的退出码被丢了**: `-m` 到点掐断时 curl **照样会打出 `200`** (响应头早收到了),
  而代码只看状态码 —— 于是"下了一半"被判成"下完了", 接着拿半个文件去比 sha256,
  报出来是"镜像这一跳不干净", 指错了方向。现在两个都认: 状态码 + 退出码。
* **进度循环里 `wc -c < 不存在的文件`**: 那是**重定向**失败, 那句 "No such file or
  directory" 由 shell 自己打到 stderr, `2>/dev/null` 挡不住 —— 安装输出里会莫名多出
  几行噪音。先判断存在性再读。

顺带: 客户端下载统一加 `-L` (GitHub 直链会 302 到 objects.githubusercontent.com,
有的反代也会跳; 不跟随就只能拿到几十字节的跳转页)。

**回归**: `pytest` 258 → **260 项** (新增: 慢镜像必须被换掉 —— 本地起一个 200 KB/s 的
假镜像和一个"一次给完"的假镜像, 断言拿到的是后者那份完整文件; 状态接口给出的镜像表必须
是**可用的完整地址**、自建镜像排第一、缓存后带上 size 与 sha256)。`router_install_check.py`
48 → **53 项** (新增一节: 面板前面挂一根慢管子 (4 KB/0.3 秒), 断言安装脚本自己发现
"直传太慢"、说清速率、改走直连镜像并装完)。两个假镜像 / 慢管子都是本机假服务器, 这几条
断言离线可跑, 也不会真去下 20 MB。`clients_check.cjs` 26 项、`browser_check.cjs` 155 项
重跑仍全过。

### 8.43 v2.10.0: 微信 / 支付宝 / 公众号 / 小程序 —— 国内直连不该依赖分流数据库

用户反馈: "分流规则对国内一些热门软件的兼容还是缺失, 比如微信和支付宝, 国内的网站、
公众号、小程序都没法准确走国内直链, 导致访问有问题。"

先把问题拆成两半, 一半是缺规则, 一半是**规则在降级时整个消失** —— 后者才是真凶:

* **真凶 (可复现)**: 路由器拿不到分流数据库时, 面板给的是"降级配置"。那一份里
  `GEOSITE` / `GEOIP` 全被去掉 (这是对的 —— 缺数据不是跳过规则而是**整份配置加载失败**,
  见 8.36), 但它**连一条国内直连规则都没留**: 规则只剩 `GEOIP,LAN → 直连` 与
  `MATCH → 漏网之鱼(节点)`。也就是说数据一取不到, **全屋流量 (含微信 / 支付宝 / 小程序)
  就全部走节点** —— 正是用户描述的现象。用真 mihomo 复现过: 降级配置里
  `mp.weixin.qq.com` 命中 `MATCH → 🐟 漏网之鱼`。
* **覆盖缺口 (实测)**: 把 MetaCubeX 的实际 `geosite.dat` 逐条比对后确认, `geosite:cn`
  (11.1 万条) **不是全部** —— `alipay.cn` / `alipay.com.cn` / `alipaylog.com` / `aliapp.org`
  / `cup62.cn` / `chinaunionpay.com.cn` / `baidu.cn` / `duapp.com` / `mmstat.com` /
  `snssdk.com` 这些确定的国内域名都不在 `cn` 分类里 (它们大多落在公司分类
  `tencent` / `alibaba` / `bytedance` / `baidu` / `unionpay` 里)。
* **上游硬约束 (这次实测出来的)**: mihomo v1.19.32 遇到数据里不存在的分类, 不是
  "跳过这条规则", 而是 `list … not found in geosite.dat` → `configuration file test failed`
  —— **整份订阅加载失败**。所以补分类不是"多加几条"那么随意: 只能从两份上游数据里都
  核对过的分类里挑, 并且要有测试钉死白名单。

改法 (三端同时生效, 顺序即优先级):

1. 新增**国内 App 直连层** `CN_DIRECT_DOMAINS` —— 约 200 条显式 `DOMAIN-SUFFIX`, 按生态
   分组: 微信 (含公众号 `qq.com` 之下、小程序运行环境 `servicewechat.com`、图片 CDN
   `qpic.cn`/`qlogo.cn`/`gtimg.cn`、支付 `tenpay.com`)、支付宝 (含 `alipayobjects.com`
   与上面那些不在 `cn` 里的自有域名)、银联 (`cup62.cn` 云闪付)、阿里 / 字节 / 百度 /
   腾讯 / 美团 / 滴滴 / 携程 / 京东 / 拼多多 / B站 / 网易 / 小红书 / 小米 / 华为 /
   三家运营商 / 银行 / 快递 / 教育 / 政务…
   它是**纯域名规则, 不需要数据库** —— 所以降级配置里原样保留。
2. 有数据时再加分类: `geosite:geolocation-cn` (补 `cn` 漏掉的那 1300 多条) +
   `tencent` / `alibaba` / `aliyun` / `bytedance` / `baidu` / `unionpay`。
   Clash 侧走 `GEOSITE,`, sing-box 侧走对应的 `sing-geosite` rule-set。
3. **顺序**: 广告拦截 → 落地 (AI/流媒体) → 国内 App 直连 → geo 通用直连 → 漏网之鱼。
   显式域名早于分类匹配; 落地必须早于国内直连 (否则 ChatGPT 会被 `cn` 规则抢先放行)。
4. **顺手补上一个"三端一致"的缺口**: sing-box 侧以前**完全没有落地组与落地规则**
   (只有 Clash 有), 同一个订阅在手机上打开 ChatGPT 会走最快的直连节点而不是落地节点。
   现在 sing-box 也有 `🌍 落地节点` 选择组 + 内联落地域名 + `netflix/disney/hbo/…`
   rule-set, 顺序与 Clash 一致。

顺带修掉测试套件里一个**只在"网络快"的机器上才发作的假红**: 面板"预取内核"的后台线程
由 `/c/pair` 触发, 而 `paths()` 每次调用都读当前 `$ZP_HOME` —— 线程活过用例时, 它把
20 MB 内核写进了**下一条用例**的目录, 于是那条"什么都还没缓存"的断言莫名其妙地红
(开发机上到镜像站几秒就下完)。修法: `conftest` 里把镜像表默认换成本地死地址
(测试不再真的下 20 MB), 并在每个用例前清掉模块级的 `CORE_STATE`。

**回归**: `pytest` 254 → **256 项** 全过 (新增: 国内 App 直连层在**有/无** geo 数据时都在、
且排在通用分类之前; 配置里出现的 `GEOSITE` 分类必须在白名单里 —— 拼错会让客户端
起不来)。`scripts/verify.py` 95 → **97 项** 全过 (真实 Xray / Hysteria 2 / mihomo /
sing-box 1.14.2): 新增"国内 App 直连那几条确实在订阅里""分类都在白名单内""降级配置
保留国内 App 直连且不含任何 geo 规则", 并让 sing-box 实跑按**配置里实际引用的
rule-set** 生成测试数据 (以前写死三个, 加了分类就会把"配置没问题"误报成"实跑失败")。
`router_install_check.py` 53 → **54 项** (演练里断言降级后的路由器配置仍带
`DOMAIN-SUFFIX,qq.com` / `alipay.com` 直连)。

真机语义也用真实 mihomo v1.19.32 验过: 同一份 `smart` 订阅下,
`mp.weixin.qq.com` → `DomainSuffix(qq.com)` → `🎯 全球直连[DIRECT]`,
`servicewechat.com` / `mmbiz.qpic.cn` / `alipay.com` / `alipayobjects.com` 同理;
`www.google.com` → `MATCH` → `🐟 漏网之鱼`。**降级配置**下同样如此 (这正是本版的重点)。

### 8.44 v2.10.1 (客户端 v1.2.2): 真机第六次 —— GL.iNet 原厂固件 (21.02-SNAPSHOT)

现场换了固件栈: 同一台 **GL-MT3600BE · arm64**, 这次是**原厂固件** —— OpenWrt
21.02-SNAPSHOT / 内核 5.4.281 (之前那几次真机是 25.12 / 24.10)。装完代理是通的
(TUN 建立、出口正常), 但输出里有三处让人以为"装坏了": 两条是话说得太重, 一条是真的。

**一、`! 内核模块安装未全部成功 (kmod-nft-tproxy)` (虚惊)**

原厂软件源里的 kmod 和它自己那个 5.4.281 内核**对不上**, `opkg install kmod-nft-tproxy`
必然失败。但这台机器有 TUN, tproxy 只是"没有 TUN 时"的回退 —— 装不上的是一条用不到的
路。以前那句警告的判据是"安装命令成没成功", 现在换成"**能力到底在不在**": 直接往内核里
加一条 tproxy 规则试 (探针用完撤掉, 不改任何东西), 两个 kmod 都只是"试着装"。
有 TUN 就只说一句说明 (不是警告); 真的两样都没有才是问题, 那时才给出补救命令。

**二、`! 面板直传没能在 90 秒内完成 (已下 5743 KB, 63 KB/s)` (白等了 90 秒)**

63 KB/s 下面板那份 20 MB 要五分钟 —— 那 90 秒的观察窗口纯属白等, 而这台机器直连镜像
是 931 KB/s。现在下载多了一道**速率闸门** (curl 的 `--speed-limit` / `--speed-time`):
阈值 = 文件大小 / 这条路的预算, 也就是"按这个速度**数学上跑不完**"。跑不完的路 20 秒
就认清、让位给镜像, 而不是把预算耗光。面板直传与每一条直连镜像都按各自的预算算。

**三、`! 本机自检没通过 —— 可能看到 403/404` (这条是真的)**

原厂 nginx 的文档根是 `/www` (静态文件照发), 但它**没有把 `/cgi-bin/` 交给脚本**
—— 这台固件上根本没有 LuCI, 那条 location 是 LuCI 带进来的。于是
`/www/cgi-bin/zeroproxy` 被当作**文本文件**发了出去: 浏览器打开是一坨 shell 源码,
数据接口全废 (v2.7.8 那条"改从 /cgi-bin/ 发出"的前提在这类固件上不成立)。

改法是"落盘 → 验证 → 兜底", 两条路都要**当场验过**才算数:

1. 先走固件自己的 Web 服务 (80 端口, 不开新端口); 判据是**页面内容** —— 页面里有
   `<title>`, cgi 脚本里没有, 所以"脚本被当静态文件发出来"不会被误判成成功;
2. 发不出来就起**自带的 busybox httpd**: 它的约定只有一条 "url 以 `/cgi-bin/` 开头
   就当 cgi 执行", 与固件自己那套 nginx/uhttpd 无关, 所以在哪台机器上都一样。
   两条硬约束: **只绑局域网地址** (找不到 LAN 地址就干脆不启动, 绝不退化成 `0.0.0.0`
   —— 那等于把管理界面挂到 WAN 上), 授权照旧**只认界面令牌** (与走固件 Web 服务时
   完全同一条路, 不新增第二套登录);
3. 两条都不通就把兜底服务**收拾干净** (不留一个跑不起来的开机服务), 并打印这台固件
   需要的四行诊断 (谁在听 80 / nginx 的 root 在哪 / busybox 有没有 httpd)。

界面地址不再写死成"80 端口 + /cgi-bin/zeroproxy": 端口写进 `/etc/zeroproxy/ui.port`
(空 = 固件 Web 服务, 有值 = 自带 httpd), agent 上报、`zeroproxy ui`、安装摘要都由它
算出来 —— **LAN 地址换了也算得对**。端口可用 `ZP_UI_PORT` 覆盖 (默认 8399)。

顺带: 那个 cgi 现在**自己找页面文件** (SCRIPT_FILENAME 能推就推, 推不出来按
`/www/zeroproxy` → `/etc/zeroproxy/www/zeroproxy` 顺序找) —— 因为它现在有两个可能的家。

**回归**: `pytest` 256 → **260 项**, 四件都是"真的跑一遍"而不是看字符串:
① 自检**确实看内容** —— 起两个本地服务器, 一个按原厂那条路发**脚本源码** (HTTP 200),
一个发页面, 抠出 `ui_probe` 原样跑一遍, 前者必须判失败 (这条测试第一次跑就抓出"标记变量
忘了带上时, 空标记会匹配一切"的假通过); ② 把那份 cgi **当 cgi 跑一次** (用
`SCRIPT_FILENAME` 推出的目录里放页面, 断言返回的是页面而不是源码); ③ 把兜底 httpd 的
**init 脚本**装上几个 procd 桩函数跑一遍, 断言它拼出来的是
`httpd -f -p 192.168.8.1:8399 -h <文档根>` —— 绑错地址、指错文档根这两个错在这里拦下;
④ 找不到 LAN 地址时它不许启动。
`scripts/router_install_check.py` **54/54** (换路那句文案跟着改成"太慢"而不是"没能在
N 秒内完成")。`busybox httpd` 的两条语义 (以 `/cgi-bin/` 开头即执行、`HTTP_COOKIE` /
POST 正文照常传给脚本) 是核对 1.36 源码确认的 —— 本机没有 Linux, 跑不了它; 真机上由
安装时那次自检兜底 (能起来才写进 `ui.port`, 起不来就收掉并报诊断)。

### 8.45 v2.10.2 (客户端 v1.2.3): 真机第七次 —— "全屋代理已开启", 但一台设备都没被接管

同一台 **GL-MT3600BE · arm64 · 原厂 OpenWrt 21.02-SNAPSHOT (内核 5.4.281)** 上跑 8.44 那
一版: 界面那条已经通了, 但装完是这样 ——

```
==> 启动并自检
  ✓ 内核已启动
  ! 等了 30 秒 TUN 设备仍未出现 (内核模块/权限问题), 改用 tproxy 模式
  ...
  ✓ 全屋代理已开启 —— 手机 / 电脑 / 电视连上这台路由器即可用
    模式     tproxy 全屋透明代理 (本机自身流量除外)
```

而那台机器的 tproxy **在同一个输出里刚被判定为不可用** (`tproxy 回退不可用 … 内核里没有
nf_tables`) —— 也就是 `nft -f tproxy.nft` 什么都没装上, 局域网里一台设备都没被接管, 结尾
却写着"已开启"。三处各有一个错:

**一、`TUN 可用` 是假阳性 —— 节点在 ≠ 内核能建设备。** `/dev/net/tun` 是**装包时**创建的
节点, 模块可能没编进这个内核、或者加载失败; 老代码只看节点在不在, 于是报"TUN 可用", 接着
mihomo 建 tun 失败、脚本再退回 tproxy。现在三项能力都**真做一次**: tun 用
`ip tuntap add dev zp0probe mode tun` 建出来再删 (没有 `ip tuntap` 子命令的固件退化成
"模块在不在"); nft 真 add 一张表 (有 `nft` 命令 ≠ 内核里有 nf_tables); tproxy 真加一条
tproxy 规则。结论写进 `/etc/zeroproxy/caps`, agent、init 脚本、CLI 状态三处共用同一份。

**二、失败时没说原因。** 只有一句"未出现", 只能靠用户截图猜。现在把**内核自己说的话**
打出来 (`logread -e zeroproxy` 里与 tun/nft/权限有关的几行) —— 一台设备一种原因。

**三、没生效却报成功。** tproxy 回退现在真的验一下规则装上没有 (`nft list table inet
zp_router`); 两样都不行就明说 **"透明代理未生效"**, 给出两条下一步 (补 `kmod-tun` +
`kmod-nft-tproxy` 后重跑 / 换带 TUN 支持的固件), 并说明本机代理端口一直可用、只是没接管
局域网。

**自愈 (只在真的失败之后才做, 能跑的机器一个字节都不动)**: tun 起不来时, 让面板给一份
**不带 `auto-redirect`** 的配置再试一次。`auto-redirect` 是 sing-tun 往内核里写 nftables
规则的开关 (OpenWrt 上还要往 `/etc/nftables.d/` 写文件再 `fw4 reload`), 某些固件上那一步
会失败 —— 而它是**致命**的: 整个 tun 都起不来, 现象正是"`zp-tun` 一直不出现"。全屋的本体
是 `auto-route` (ip rule + 独立路由表, 含局域网转发 —— 已核对 sing-tun `tun_linux.go` 的
规则生成: 那条规则不带 `iifname`/mark, 转发流量一样命中), 少了它功能不受影响。跑通就把
结论记进 caps (`autoredirect=0`), 跑不通把配置与 caps **一起回滚**。

配套的面板侧: `/c/sub` 多一个 `?tproxy=0` 设备能力位, 只影响 tun 段里那一项, 默认 1 ——
老客户端、老面板行为都不变。

**回归**: `pytest` 260 → **262 项** (新增: `?tproxy=0` 时**只**少 `auto-redirect` 一项、
`auto-route` 必须还在, 骨架同理; 安装脚本必须真建设备 / 真下规则 / 把失败原因打出来 /
没生效不许报成功, 且自愈只能出现在失败分支里)。`scripts/router_install_check.py` **54/54**。

### 8.46 v2.11.0 (客户端 v1.3.0): 数据面从"二选一"改成"五级阶梯" —— 让老固件也有路

8.45 那台机器上, TUN 与 tproxy 双双不可用, 客户端只能写"透明代理未生效"。问题不在那一句
话, 而在**我们只有两级**: 老代码把"这台机器支持什么"当成一对布尔值, 于是每遇到一种新固件
就补一个分支, 补到第七次真机时客户端已经是一个 2045 行的 shell, 而**能用的数据面仍然只有
两种**。这次不再补分支, 改成一张**能力阶梯**, 并把"探到"与"生效"彻底分开。

#### 阶梯 (从优到劣)

| 级 | 名字 | 条件 | 覆盖 | 说明 |
|---|---|---|---|---|
| L0 | `ebpf` | 内核 ≥5.17 + BTF | 全屋 + 本机, 直连真旁路 | **只探不选**: 性能模式留给后续版本, 现在只把结论记进 caps |
| L1 | `tun` | kmod-tun + `ip tuntap` 真能建设备 | 全屋 + 本机 | 首选, 默认行为不变 |
| L2 | `tproxy` | `nft` 命令 + 内核里真有 `nf_tables` + `nft_tproxy` | 全屋 (路由器自身除外) | 现代 OpenWrt 的默认回退 |
| L3 | `redirect` | `iptables` + nat + `REDIRECT` | **局域网 TCP** | **新增**: 21.02 / fw3 / 原厂精简固件唯一走得通的路 |
| L4 | `none` | — | 未接管 | 功能可用、状态**照实说** |

#### 四个决定, 每个都对应一次真机教训

**一、探测只做可撤销的动作, 结论要带"为什么"。**
每一级都真做一次: `ip tuntap add` 再删、`nft add rule ... tproxy` 再撤、
`iptables -t nat -N zp_probe` 再删。结论写进 `/etc/zeroproxy/caps` (schema 2):
`tun/nft/tproxy/redirect/ebpf` 五个能力位、`chosen` (选中哪一级)、`covered`
(这一级覆盖到哪)、以及 `why.tun` / `why.tproxy` / `why.redirect` —— **内核或程序的原话**,
不是转述。8.45 的现场就是只有一句"未出现", 最后靠用户截图才拼出原因; 现在安装输出、
`zeroproxy status`、路由器界面、面板设备卡读的都是同一份。

**二、"探到"不等于"起得来", 所以 verify 按现场再验一次。**
判据是设备/表真的在不在 (`datapath_live`), 不是命令退出码: tun 看 `ip link show zp-tun`,
tproxy 看 `nft list table inet zp_router`, redirect 看 `iptables -t nat -L zp_router`。
哪一级没起来就**顺着阶梯往下试** (`downgrade_datapath`), 每换一级都真的重建配置
(`apply_datapath`: 改 caps → 面板按新能力重发配置 → `mihomo -t` 校验 → 替换 → 重启),
失败就把配置与 caps **一起**回滚 —— 两件事必须一起回, 否则下一轮重建配置又会拿一份
不一致的配置去覆盖。探测本来就没过的级直接跳过 (`rung_usable`)。

**三、数据面决定面板给不给 `tun` 段。**
这台固件建不出 TUN 设备, 面板却照旧给一份 `tun: enable: true` —— mihomo 启动时去建 tun
失败, **整份配置起不来**。现在设备把探出来的数据面随配置请求带过去 (`?datapath=`, 与
`?tproxy=` 并存, 老面板 / 老客户端行为不变), 只有 `tun` 才给那一段; tproxy / redirect
都用 `redir-port` + `dns.listen` 那条路, 配置本身一样, 差别在防火墙侧。设备侧也把这一位
带给面板 (provider 与骨架两条路都带), 于是"这台机器能不能用 TUN"全链路只有一处定义。

**四、L3 只接管从局域网接口进来的流量。**
`redirect.sh` 的跳转规则是 `iptables -t nat -I PREROUTING -i <lan> -j zp_router` —— 接口名
从 uci 的 `lan.device`/`lan.ifname` 取, 取不到就拿 `lan_ip` 反查, 再兜底 `br-lan`。
**绝不用"所有接口"兜底**: 那会把 WAN 侧入站也接管, 比不接管更糟。跳转规则加不上 (接口名
不对) 时**撤掉刚建的链并如实返回失败**, 让 verify 判它没生效, 而不是留下一条指向空气的
规则还报成功。代价是这一级管不了 UDP (REDIRECT 不适用于 UDP), 所以 `covered=lan_tcp`:
覆盖到哪就说到哪。

#### 界面上"接管到哪"第一次可见

设备每轮心跳带上 `report: {mode, covered, why}` (`covered` 由 `actual_covered()` 现算 ——
内核停着 / 规则被外力清了就是 `none`, 不看 caps 里的意图)。三处显示据此收敛:

* **面板设备卡**: 内核在跑但一级都没接管时, 状态标签写 **未接管** (红), 只接管 TCP 时写
  **已连接 (仅 TCP)** (黄), 不再一律显示绿的"已连接"; 多一枚 `TUN · 全屋 (含路由器自身)`
  这样的标签, 悬停给原因;
* **路由器网页界面** (`/cgi-bin/zeroproxy`): 状态行按现场说 (TUN / tproxy /
  iptables REDIRECT / 未接管 + 原因), 并把老代码那句 `[ -c /dev/net/tun ] && mode=tun`
  (节点存在就报 TUN —— 原厂 5.4 上就是这么骗人的) 换成真实检测;
* **安装摘要**: 按真实验证过的模式说, 并在未能接管时把**每一级失败的原因**逐行打出来。

#### 回归

* `pytest` 262 → **267 项**: 新增 `?datapath=` 决定 tun 段 (tun 保留 / tproxy·redirect·none
  去掉 tun 但保留 `redir-port`、`dns`、`geox-url`, 骨架同理)、L3 只绑局域网接口且加不上要
  返回失败、阶梯两个纯函数 (`ladder_below` / `rung_usable`) 在真实 `sh` 里跑一遍、心跳把
  `mode/covered/why` 原样带进面板视图。旧的那条"探得起 / 说得出 / 失败别报成功"按新实现
  重写 (断言 `datapath_live` 看现场、阶梯降级、以及 `&datapath=$_dp` 两条路都带)。
  还有一条**专门盯这类漏网**的: 阶梯那条链上被调用的函数必须都在这份脚本里定义 —— 这次
  就是这么发现 `set_datapath` 只被调用、没被定义的 (`verify()` 那一链在自动化里跑不到,
  演练停在 `write_files`, 真机上才会以 `set_datapath: not found` 爆在降级分支里)。
* `scripts/router_install_check.py` 54 → **71 项**。这个演练原来的机器是"什么都没有"
  (macOS 上既没有 tun 也没有 nft/iptables), 现在把它变成一个小矩阵:
  * 默认机器 → 阶梯落到 **不接管**, 配置里**没有** `tun` 段, 但分流 / DNS / 策略组照旧齐全;
  * 新增 **[8] 只有 iptables 的机器** (假 `nft` 必失败 + 假 `ip` 建不出设备) → 选中
    **redirect**, `caps` 里 `chosen=redirect` / `covered=lan_tcp`, `redirect.sh` 只从
    局域网接口跳, 且**面板给的配置里没有 `tun` 段** (这条断言是这次改动最关键的耦合);
  * 新增 **[9] 健康机器** (假 nft / ip / iptables 全成功 + `ZP_TUN_DEV` 指向一个真字符
    设备) → 仍然选中 **tun**, 配置里 `auto-route` 与 `fake-ip` 都在, 证明默认路径没变;
  * 生成的 `agent.sh` / `redirect.sh` / `initd` / `initd-agent` / `cli` 全部过 `sh -n`
    —— heredoc 里写出来的脚本, 外层脚本的 `sh -n` 看不到它们。
* `scripts/router_ui_check.cjs` 16 → **18 项**: 模拟"内核在跑但一级都没接管", 断言界面写
  **未接管**而不是"全屋透明代理", 并把探测到的原因显示出来。

#### 没变的

默认路径 (有 TUN 的机器) **一个字节都没变**: 探测到 tun 就选 tun, 配置里 `auto-route` /
`auto-redirect` / `fake-ip` / 嗅探全都照旧; `?tproxy=0` 那条自愈路径 (某些固件上
`auto-redirect` 会让 tun 起不来) 保留在失败分支里; 老面板 (没有 `datapath` 参数) 与老
客户端 (v1.2.x) 的行为也不变 —— 新参数缺省即老语义。

### 8.47 v2.11.0 (客户端 v1.3.0): zpcore —— 管理界面不再看固件脸色

界面这件事, 前后踩过**四种不同的坏法**, 而且用户一种都改不了:

| 固件 | 现象 | README |
|---|---|---|
| uhttpd (OpenWrt 默认) | 正常 (文档根 /www + /cgi-bin/ 执行脚本) | — |
| nginx + fcgiwrap (GL.iNet 部分固件) | 正常 | 8.30 |
| 原厂 nginx 没有 cgi location | 脚本被当**文本文件**发出去, 浏览器打开是一坨 shell | 8.44 |
| busybox 没编 httpd applet | 兜底也起不来, 只能打印四行诊断让用户去问固件 | 8.44 |

共同点是"界面能不能打开"取决于**别人的固件**。zpcore 把这一段收回来: 一个静态二进制,
自己起 HTTP 服务、自己校验令牌、自己只绑局域网地址。

#### 为什么它薄得可以审

它**不做**解析 YAML、不重建配置、不动数据面 —— 那些是 agent.sh 与安装脚本的活, 已经过了
七次真机。zpcore 只做三件事:

1. 发页面 (两个静态文件, 白名单, 没有可穿越的路径);
2. 读状态 (`caps` + 现场检测, 与安装脚本的 `datapath_live`、agent 的 `actual_covered`
   是同一条判据 —— 三处必须一致, 否则面板 / 路由界面 / CLI 会各说各话);
3. 把手动动作**转给 CLI 执行** (on/off / add / drop / refresh) —— 一处实现、两个入口
   (SSH 与网页), 不会出现"界面能做的和命令行能做的不是一回事"。

接口契约与原来的 cgi **逐字段一致** (`/cgi-bin/zeroproxy` +
`?a=status|add|drop|toggle|refresh|log` + `?file=app.js`), 所以 `index.html` / `app.js`
一个字节都没改。多出来的 `covered` 与 `why` 是给"接管到哪"用的 (见 8.46)。

#### 分发: 与内核同一种形态, 同一条路

面板直传一个 `.gz` → 路由器 `gzip -t` 判定 → 解压 → 跑一次 `version` 确认能执行 → 落盘。
这段代码刚在内核那条路上跑过七次真机, 直接复用, 不写第二套。

与内核唯一的区别: **zpcore 是我们自己的东西, 没有上游可以下载**, 所以产物跟着仓库走
(`scripts/build-agent.sh` 构建到 `client/agent/dist/`), 不是 `data/` 缓存。默认构建六个
常用架构 (arm64 / armv7 / armv6 / amd64 / mips / mipsle), 每个约 2.7 MB (压缩后)。
**它是可选件**: 面板没准备某一档时, 那台路由器自动退回原来的路径, 装机不会失败。

#### 三个"不许" (都来自这次实现里真实踩到的坑)

**一、可选件不许让装机失败。** `install_zpcore` 第一版在"面板没准备这一档"时 `return 1`,
而 `main` 里只是一句普通的 `install_zpcore` —— `set -e` 下那等于**装到一半静默停下**:
演练里 `[1]` 之后每一步都没跑, 而终端上只有一句看起来很像正常降级的"面板没有准备这一档
本地控制面 (可选件)"。现在它一路 `return 0`, 调用方要看结果就查文件在不在。

**二、不许把"端点坏了"说成"没准备"。** 第一版用 `curl -f`, 404 与"线路不通"是同一句
提示。改用内核那条下载器 (`http_fetch_to`), 它带 HTTP 状态码 —— 404 才说"面板没有这一档",
其它状态如实报出来。

**三、绝不绑 0.0.0.0。** 找不到局域网地址时**拒绝启动** (除非显式 `--allow-wan`), 而不是
退化成"所有接口"—— 那等于把全屋代理开关挂到 WAN 上。这条在 CLI 与 init 脚本里都成立
(agent 的 `lan_ip()` 找不到就不启动, 同一套理由)。

#### 回归

* `pytest` 267 → **270 项**: 分发端点 (有制品原样发 / 没有就 404 + 一句能照着做的说明 /
  架构白名单)、摘要里带上制品清单、`install_zpcore` 必须一路 `return 0` (可选件不许掐断
  安装)、源码与构建脚本必须随仓库走且覆盖全部架构。
* `scripts/router_install_check.py` 71 → **83 项**, 新增 `[0]` 与 `[10]` 两节:
  * `[0]` **真的构建** zpcore —— 交叉编译出真机用的 `linux/arm64` (证明发到路由器的那一份
    构建得出来), 再用本机平台构建一份来跑 (演练里的"路由器"是本机模拟的);
  * `[10]` **真的起一次服务**并逐条验契约: 起得来、匿名能读页面、不带令牌一律 403、
    令牌不对也 403、`status` 契约与原 cgi 一致且带服务器清单、手动动作转发给 CLI 执行、
    非法链接在进 CLI 之前就被挡下、`--bind 0.0.0.0` 被拒绝。
  * 本机没有 Go 时这一节**跳过**并说明原因 —— 那正是"面板发不出这一档"的降级路径,
    不是失败。

#### 没变的

原来的三条界面路径**一条都没删**: zpcore 存在且起得来时优先用它; 否则仍试固件自己的 Web
服务; 再不行退回 busybox httpd。所以不部署 zpcore 的机器行为与之前完全一致, 而部署了的
机器就彻底不依赖固件了 —— 这是一个可以按机器逐步打开的开关, 不是一次大迁移。

### 8.48 v2.11.0 (客户端 v1.4.0): 面板挂了也能关掉, 还原能被证明, IPv6 不再漏

Phase 1/2 收尾的三件事, 共同点是**都是"不能只靠一句承诺"的事**。

#### 一、本机覆盖: 面板不可达时也能开关

原来的 `zeroproxy on|off` 是"请求面板改期望状态" —— 面板是唯一事实来源, 这个设计本身是
对的。但它有一个致命的盲区: **家里网出问题的时候, 恰恰是面板最容易联系不上的时候**,
而那时用户最需要能立刻把代理关掉。老代码在这种情况下只能干等 (agent 的策略是"面板不可达
就保持现状")。

现在: `on|off` 先照旧请求面板; 面板答不上来 (连接被拒/超时) 才退回**本机覆盖** ——
写 `/etc/zeroproxy/local.override` 并**立刻**生效, 同时把这件事随心跳报给面板。

三个刻意的决定:

* **覆盖优先于面板**, 而且在"一台面板都联系不上"那条分支上也要执行 —— 老代码在那里是
  直接 `continue` (保持现状), 覆盖永远不会生效, 等于没有这个功能 (演练当场抓到);
* **不静默恢复**: 面板回来之后不会自动把代理改回去 —— "用户以为关了、结果又被打开"是这
  类功能最危险的语义。想交回面板就 `zeroproxy local-auto`;
* **面板上看得见**: 设备卡显示「本机覆盖 (关)」而不是「同步中…」—— 后者会让人以为再等等
  就好, 而其实面板改不动它。

#### 二、`revert`: 把"完全恢复原状"变成可证明的事

装机时先拍一份快照 (`nft list ruleset` / `iptables-save` / `ip6tables-save` /
`ip rule` / `ip -6 rule`) 存进 `$ZP_DIR/baseline/`。快照**只拍一次** (重跑安装时我们自己的
规则可能正生效, 那时候拍等于把残渣当原状)。

`zeroproxy revert` 停用服务、拆掉数据面, 然后与那份快照**逐条比对**, 给出"完全回到装机前"
或"还有残留 + 差在哪一项"。判据是 `taken_at` 而不是某个文件的大小 —— 没有 nftables 的机器
上 `nft.txt` 本来就是空的, 用大小判会把"拍过了而且现在也对得上"误报成"没有快照"。

它**保留配置与凭据** (那是 `uninstall` 的事): 想恢复只要再跑一次面板上的更新命令。

#### 三、IPv6: 要么接管, 要么说出来

这一条是修一个**缺陷**, 不是加一个功能。局域网设备从运营商那里拿到原生 v6 地址, 而只接管
v4 的透明代理对 v6 等于不存在 —— 那些流量直接出去, 目标网站看到的是用户的真实 v6 地址。
**看起来一切正常, 代理却等于没装。** 而 mihomo 自己的 `ipv6: false` 也挡不住它
(上游 issue #2254: "TUN interface does not disable IPv6 protocol stack")。

所以:

* 数据面补上 v6 那一半: tproxy 的 nft 表加 `local6` 私有地址集与 `ip6 daddr @local6 return`;
  redirect 那一档用 `ip6tables` 镜像同一套规则 (没有 `ip6tables` 的老固件就不做);
* 设备装机时探一次**这一档数据面能不能覆盖 v6** (`compute_ipv6_cap`, tproxy 那一档还要真下
  一条 `ip6 daddr ::1/128 tproxy` 规则问内核), 结论写进 `caps.ipv6` + `why.ipv6`;
* 能覆盖才给双栈配置 (顶层 `ipv6` **与** `dns.ipv6` 同时开 —— 只开一处是半吊子), 覆盖不到
  就保持 v4-only, 并在面板与路由器界面上写「**IPv6 未接管**」。

最后一条是重点: **我们不给用户一个"看起来接管了、实际漏出去"的假象**。接不了就说接不了。

#### 回归

* `pytest` 270 → **273 项**: 本机覆盖的三条语义 (优先于面板 / 在"全不可达"分支也要执行 /
  只由 `local-auto` 交回)、`?ipv6=` 决定双栈且两处同时开、v6 规则与探测确实存在。
  另外把 `revert` 的比对逻辑抠出来在真实 `sh` 里跑了三种情形 (一致 / 有差异 / 没有快照)。
* `scripts/router_install_check.py` 83 → **94 项**, 新增 `[11]`:
  * 面板可达时 `on` 仍然只走面板, 并清掉本机覆盖;
  * 面板不可达 (`base` 指向**端口 1**: 立刻被拒, 不像黑洞 IP 那样把 curl 的超时挂满) 时
    `off` 落到覆盖并立即生效;
  * 一台面板都联系不上时 agent 仍然执行本机覆盖;
  * 面板回来后心跳把 `override` 如实报上去 (卡片上会写「本机覆盖」);
  * `revert` 给出比对结论, 且保留配置与凭据;
  * IPv6: 没有 `ip6tables` 的机器 `caps.ipv6=0` 且**带原因**, 配置里不给双栈;
    有 tun 的机器 `caps.ipv6=1` 且配置是双栈。
* 顺带修掉一个演练自身的坑: 面板上会留下**多台**设备 (每节演练各配一次), 而原来的断言取的是
  `items[0]` (最新创建的那台) —— 于是"本机覆盖有没有到面板"一直在看错设备。现在按
  `servers/*.json` 里的设备 id 精确取。

### 8.49 v2.11.0: 路由器端配置终于也过真内核 (以及 Phase 4 的实情)

#### 一个被漏掉的验证缺口

`scripts/verify.py` 一直用**真实 mihomo** 校验客户端订阅 —— 但**没有校验路由器端那份整机
配置**。路由器那份只在 `router_install_check.py` 里被**桩内核** `-t` 放行, 而桩对任何输入
都返回 0。于是 8.46 之后加的 `chosen`/`covered`/`datapath`/`ipv6` 这些字段**从来没被真内核
看过一眼**: "字段支持不支持、组合对不对"这类问题只会在用户家里以"内核起不来"的形式出现。

现在 verify.py 多了一节 `[2c]`: 四档数据面 (`tun` / `tproxy` / `redirect` / `none`) × 是否
接管 IPv6, 八份配置逐一过真 mihomo。同时先断言"这份配置本身自洽" (该有 tun 段的才有、
`ipv6` 与 `dns.ipv6` 同开同关), 于是真内核失败时能立刻分清是配置生成错了还是内核不认这个
字段。

在 mihomo **v1.19.32 (darwin/arm64)** 上实测: **8/8 全部 `test is successful`**。
连同客户端订阅那三条, 一次 `ZP_MIHOMO_BIN=… python3 scripts/verify.py` 就能把"面板下发的
每一种配置都被真内核吃下去"这件事重新证明一遍。

#### Phase 4 的实情: 能透传的已经透传了, 剩下的不适用

设计文档里 Phase 4 列了四项。逐项对账 (都是核对代码得出的, 不是推测):

| 项 | 实情 |
|---|---|
| uTLS 指纹 | **已做**: 每种节点都带 `client-fingerprint: chrome` (Reality / XHTTP / WS / Trojan), Hysteria2 走自己的 QUIC 无需指纹 |
| UDP 承载 | **已做**: 所有 TV 类节点 `udp: true`; Hysteria2 的 QUIC 是原生 UDP |
| 端口跳跃 | **已做**: 分享链接把端口写进 host 位 (官方客户端据此 `udphop`), mihomo 侧写 `ports` + `hop-interval` |
| AnyTLS / Finalmask / ECH | **不适用**: 本项目面板只生成 VLESS Reality / XHTTP / WS / Trojan / Hysteria2 五种节点, 不生成 AnyTLS / Finalmask / ECH 节点。"透传"没有可透传的来源 —— 真要做是**新增节点类型** (服务端入站 + 分享链接 + 客户端支持 + 回归), 那是另一个特性, 不是透传 |
| 订阅 spec 化 + 本地重渲染 | **不做**: 路由器上没有 Python, "本地重渲染"要么再塞一个渲染器, 要么用 shell 拼 YAML —— 后者正是这两年一直在被删掉的那类代码。面板不可达时**保持最后一份可用配置**已经解决实际问题 (agent 的既有行为) |
| 本地 mixin (覆盖层) | **不做**: 同样的理由 —— shell 侧合并 YAML 不可测且易错。想要自定义规则, 面板上的三档分流模板 + 设备级 `?rules=` 已经够了; 真需要的用户可以手改 `config.yaml` (agent 不会覆盖它, 只会原子替换) |

所以 Phase 4 的结论是: **要么已经做完, 要么做不了/不该做**。剩下真正没做的只有 Phase 5 的
真机矩阵 (需要硬件)。

### 8.50 v2.11.0 (客户端 v1.4.1): 规则在 ≠ 有流量 —— `zeroproxy doctor`

#### 一个一直没被回答的问题

数据面那几档里, L3 (`iptables REDIRECT`) 只接管**从局域网接口进来**的流量。接口名写错时
(`br-lan` 猜错、固件叫别的名字) 规则**照样"装得上"** —— `datapath_live` 检查的是"链在不在",
而链确实在; 但从那个接口进来的包一个都不会命中, 全屋等于没接管。这类问题以前只有用户的
"好像没生效"这一句话可用。

现在 nft 的代理规则与 DNS 规则都带 `counter`, `zeroproxy doctor` 直接读计数器回答:

```
数据面
  选择：redirect（覆盖 lan_tcp）
  ✓ 现场一致：数据面真的在（redirect）
  ✓ 规则上真的有流量：55 个包经过
DNS
  ✓ 局域网 DNS 已进内核：3 个查询被劫持
```

0 包时它说的是 **"规则在，但还没有流量经过 — 刚刚开机/刚重启就是这样；如果局域网设备已经
在用网还是 0，多半是接口名不对"**, 而不是谎报"已接管并正常工作"。

#### `doctor` 回答的八件事

内核在不在跑 → 数据面现场与 `caps` 是否一致 (不一致就说明该重跑安装命令) → 规则上有没有流量
→ 局域网 DNS 有没有真的进内核 (`dnsmasq` 我们一个字节都没改, 所以这件事**必须验, 不能假设**)
→ IPv6 接管情况 → 经本机代理端口能不能出网 → 每台面板可不可达 → 本机覆盖是否生效。

结尾一句"以上有 ✗ 或 ! 时，把这一整段发回面板即可定位" —— 这就是真机出问题时该跑的第一条
命令 (面板侧 `/api/diagnose` 管的是服务器, 这是它在路由器端的对应物)。

#### 顺带堵掉一个版本漂移

`scripts/build-agent.sh` 原来自己写着一个默认版本号 `1.0.0`, 而面板代码里的 `AGENT_VERSION`
是另一处。两边一旦漂移, 面板会去找一个**从来没产出过**的文件名 —— 症状是"某一天开始所有
路由器都装不上本地控制面", 而且只在装机时才暴露。现在构建脚本直接从 `router_client.py` 读,
读不到就报错退出。

#### 回归

* `pytest` 273 → **274 项**: `doctor` 的定义与派发、两种数据面的计数器判据、nft 规则必须带
  `counter`、没有流量时的措辞、以及"构建脚本的版本号必须来自面板代码"。
* `scripts/router_install_check.py` 94 → **97 项**: 给"只有 iptables 的机器"那份假 iptables
  装上一张**真实的计数器表**, 断言 `doctor` 从里面算出 55 个包 / DNS 3 个查询; 在 tun 机器上
  断言它说"还没有流量经过", 不谎报。

### 8.51 v2.11.0: 改了面板代码却没动版本号 —— 用户点多少次都升不上来

上面 8.46~8.50 那一整批改动推上去了, 但用户在面板上点「检查更新」看到的是 **"已是全新"**,
按钮也不去拉代码。

原因很低级: 面板版本是 `backend/zeroproxy/__init__.py` 里的 `__version__`, 而升级检查
(`update.remote_version`) 就是**去远端仓库读这一行**再和本地比。我把路由器客户端从 v1.2.3
一路升到 v1.4.1, 面板那一行却一直是 `2.10.2` —— 远端 2.10.2、本地 2.10.2, 不更大, 于是
"已是最新"。

这个失败**只有用户会碰到**: 开发机上代码是新的, 跑什么都是对的; 而用户手里的面板认为
自己没有新版。凡是"改了代码但没改版本号"的改动, 都会以这个形式卡住 —— 而且看起来像是
发布出了问题, 不是代码出了问题。

两道处理:

* 版本号提到 **2.11.0** (这一批改动本来就是同一次发布; README 里那几段落的 `v2.11.x`
  标签一并改成 `v2.11.0`, 免得读者以为中间发过五个版本);
* 加一条回归: **README 最后一段标着的版本号必须等于 `__version__`** —— 写完变更记录却忘了
  改版本号, `pytest` 直接红。它挡不住"什么都没写就改代码", 但挡得住最常见的那条路径。

### 8.52 v2.11.1 (客户端 v1.4.2): 真机第八次 —— 内核起不来时, 降级那条路根本没跑到

面板升到 2.11.0、路由器客户端升到 v1.4.1 之后, 设备卡上是这么一行:

```
GL.iNet GL-MT3600BE   ● 未接管
OpenWrt 21.02-SNAPSHOT · arm64 · 183.17.56.173 · 20 秒前同步
分流·跟随面板 | 内核运行中 | TUN·未接管 | 客户端 v1.4.1
```

内核在跑、`caps` 里 `chosen=tun`, 但一级都没接管。这台机器 (原厂 21.02 / 内核 5.4) 正是
8.45 那台 —— **它本该落到 L3 `iptables REDIRECT`**, 那正是为它准备的路。三个问题:

**一、我的设计漏洞: 内核起不来时, `verify()` 直接 `die`, 降级压根没机会跑。**
tun 段在这台固件上建不出设备时, mihomo **会直接退出** (内核日志里就是建 tun 失败),
procd 不停重启它, 控制口永远不响应。而旧版 `verify()` 的顺序是"先等控制口 →
等不到就 `die`", "顺着阶梯往下试"排在**后面** —— 于是整条降级链路一次都没执行,
`caps` 停在 `chosen=tun`, 表现就是"内核在跑、却什么都没接管"。

改法: 把"内核起不来"当成**数据面起不来的一种**。顺序变成 —— 等控制口 → 等不到就先
`downgrade_datapath` (它会换一级数据面并重建配置、重启内核) → 换完还是起不来才 `die`。
顺带把等控制口抽成 `wait_core_api()`, 降级前后各用一次。

**二、`iptables` 的 nat 表可能只是模块没加载。** 老固件上它是唯一的出路, 不该探一次就判死。
探测失败时先 `modprobe iptable_nat / nf_nat / nf_conntrack` 再试一次。

**三、报错被揉成了一行。** 面板与路由器界面上显示的是:

```
... No such file or directoryadd rule inet zp_probe c meta l4proto tcp tproxy to :1^^^^^...
```

nft 的报错是**多行**的: 第一行才是内核说的话, 第二行起是命令回显加 `^^^` 标记。整段塞进
界面就成了一坨看不懂的东西。现在五个探测的报错都过 `err_line()` (只留第一行, 去掉回车,
截到 120 字)。

**四、`TUN · 未接管` 自相矛盾。** 覆盖范围是 `none` 时还挂着模式标签, 正是这一整套改动要
消灭的那种"看起来接管了"。现在 `covered=none` 只写「未接管」, 不带模式名。

**五、一级都没接管时只报了"选中的那一级"的原因。** 这台机器选的是 tun, 而屏幕上只有
tproxy 的原因 —— 于是没人知道 iptables 那条路到底为什么也没用上, 而那正是它唯一的出路。
现在把三级的 `why.*` 一起报上去 (面板卡片悬停、路由器界面、`zeroproxy doctor` 都能看到)。

#### 回归

* `pytest` **275 项** (这三条断言加进了既有的那条阶梯测试里): 顺序断言 (`等控制口` →
  `降级重试` → `die` 的代码位置必须依次靠后, 反了就是这次的真机故障)、五个探测的报错都要过
  `err_line`、redirect 探测必须先试 `modprobe`。
* `scripts/router_install_check.py` 97 → **98 项**: 一级都没接管的机器, 心跳里的 `why`
  必须同时带上 `tun:` / `tproxy:` / `redirect:` 三段原因 (这台模拟机正好一级都不可用)。

### 8.53 v2.11.2 (客户端 v1.4.3): 去真机上排了一次 —— 三个"版本号"的病

装好之后我在同一台机器上查了它的控制面 (面板打印的那条带令牌地址就是入口), 拿到的状态是:

```json
{"core":"running","mode":"tun","covered":"full","why":"","ipv6":"1",
 "packets":212755,"servers":[{"key":"hk_i3_pub_8899",...}]}
```

**代理本身是好的**: 全屋接管 (`covered=full`)、IPv6 一并接管、`packets` 是 TUN 设备的接收
计数 —— 212755 个包真的经过了, 这是"真的接管了"而不是"规则装上了"的硬证据。但顺着安装输出
与日志看下去, 发现三个版本号相关的毛病, 全是我这边的:

**一、zpcore 自报的版本是错的。** 安装输出写着 `本地控制面已就位: zpcore 1.0.0`, 可那个
二进制里明明有 1.1.x 才有的 `packets` 字段 —— 面板发的是 1.1.1, 而 **Go 源码里还写死着
一个 `1.0.0`**, 我只改了面板那侧的 `AGENT_VERSION`。排查时只能靠"响应里有没有某个新字段"
去反推装的是哪一版。

改法: 源码里不再有第二个数字 —— `var agentVersion = "dev"`, 构建时用
`-ldflags "-X main.agentVersion=$VERSION"` 注入, 唯一来源就是面板代码里的 `AGENT_VERSION`
(它同时决定分发的文件名)。本机裸 `go build` 出来的会自报 `dev`, 一眼能看出它不是发布版。

**二、内核与 zpcore 的"复用"都不看版本 —— 面板抬版本号, 已装好的机器永远换不了。**

`install_core` 的判据是 `core_reusable` (能不能跑), `install_zpcore` 是"有二进制就跳过"。
于是面板把 `CORE_VERSION` / `AGENT_VERSION` 抬上去之后, 已装好的设备会**一直用着老的那一份**:
它跑得起来, 所以复用的判据永远是"通过"。内核这条尤其讽刺 —— 固定版本本来是为了防"内核升级
导致字段废弃、全屋断网", 结果变成了"永远不升级"。

改法: 内核除了"能跑"还要和面板要的那一版一致 (`/c/core/status` 的 `core_version`; 老面板
没这个字段时按一致处理, 行为不变); zpcore 改成**每次都试着取面板当前那一版**, 先落到
`.new`、跑通 `version` 才替换 —— 取不到就沿用本机已有的, 坏下载毁不掉正在用的那一份。

**三、`/etc/zeroproxy/version` 从来没人写**, 于是本地界面上"客户端 v…"那一格永远是空的
(面板上的版本号来自心跳, 所以只在本地界面看得见这个洞)。

**另外**: zpcore 的日志原来走 stderr, procd 把它记成 `daemon.err` —— 每次重启日志里都躺着
一条像错误的东西, 时间长了会对真正的错误麻木。现在走 stdout (记成 `user.notice`)。

#### 回归

* `pytest` 275 → **277 项**: 内核与 zpcore 的复用都必须对版本 (含"老面板没这个字段时行为
  不变")、zpcore 的版本号只有一个来源 (源码里不能有字面量、构建脚本必须真的传 `-X`)、
  客户端版本要落盘。
* `scripts/router_install_check.py` 98 → **99 项**: 演练构建 zpcore 时也走 `-X` 注入, 然后
  断言**装上去的那一份自报的版本 == 面板要的那一版** —— 就是这次真机上错的那一条。

### 8.54 v2.11.3 (客户端 v1.4.4): doctor 的 DNS 那一行, 方向是反的

真机上第一次跑 `zeroproxy doctor`, 七项全绿, 只有 DNS 那一行打着 `!`:

```
DNS
  ! 还没有 DNS 查询被劫持 — 设备可能没把路由器当 DNS（或还没开始用网）
```

而同一台机器上网一切正常。**这句话是错的, 而且方向正好反过来。**

局域网设备查的是**路由器自己的 dnsmasq** —— 那是本机服务: 它既不进 tun (去本机的流量走
local 表, 不会被 auto-route 的规则抓走), 也不会命中 nft/iptables 里那条「53 重定向」
(那条只拦**发往外部 DNS** 的查询, 而且链开头的 `ip daddr @local4 return` 明确放行了去本机
的流量)。所以 **DNS 计数为 0 是正常状态**, 恰恰说明设备在好好用路由器自己的 DNS。

顺带发现 tun 模式下我根本没实现 DNS 计数 (硬编码 0), 于是这条 `!` 在任何 tun 机器上都会出现。

**真正该证明的是什么**: 按域名分流这条链通不通。在这套配置里路由判定靠**嗅探**
(`sniffer` 从连接里恢复 SNI / Host), 而不是靠 fake-ip —— 因为设备的 DNS 被 dnsmasq 回答了,
压根没进内核的 fake-ip。所以判据改成 **mihomo 连接表里"被嗅探出域名"的连接数**
(`/connections` 的 `metadata.host`), 三种数据面都适用。

新的一行:

```
DNS 与按域名分流
  ✓ 按域名分流在工作：N 条连接被嗅探出域名
    局域网设备通常查路由器自己的 dnsmasq —— 那是本机服务，不进 tun 也不命中 53 重定向，
    所以"DNS 计数为 0"是正常的；要证明的是上面那条（按域名分流）。
```

> 这里也顺带说明一件事: 这套设计**不改 dnsmasq** (改了就没法"停掉内核即完全恢复原状"),
> 代价是局域网 DNS 由 dnsmasq 直接向上游解析、fake-ip 对局域网设备不生效, 分流完全依赖嗅探。
> 对 TLS / HTTP / QUIC 域名有效; 那些"连 IP 且不发送 SNI"的流量只能按 IP 规则走 ——
> 这是这个取舍的已知边界, 现在 `doctor` 至少能把它显示出来而不是假装 DNS 被接管了。

#### 回归

* `pytest` **277 项**: DNS 那一行必须按"嗅探出域名的连接数"判断, 且**不许**再出现
  "设备可能没把路由器当 DNS" 那句错的。
* `scripts/router_install_check.py` **99 项**: 那条断言改成"不许把计数为 0 当成故障"。

### 8.55 v2.11.4 (客户端 v1.4.5): 同一句提示, 第二次静默失灵 —— 跨文件的作用域

8.54 修完之后, 真机上那一行变成了:

```
DNS 与按域名分流
  · 暂时没有"被嗅探出域名"的连接（设备还没开始用网?）
```

而同一份输出里"规则上真的有流量: 14059 个包经过"。**它仍然没在工作** —— 只是这次连"可疑"
都没报出来。

原因: 那条检查查的是 `$ZP_API/connections`, 而 **`ZP_API` 只定义在安装脚本里**。CLI 是
`/usr/bin/zeroproxy` 这个**独立文件**, 与安装脚本不共享作用域 —— 它里面 `$ZP_API` 是空串,
URL 变成 `http:///connections`, curl 必然失败, 于是**在任何机器上**都显示"没有连接"。
(`doctor` 的出口测试用的是 `ZP_MIXED`, 那个我当时记得加进 CLI, `ZP_API` 忘了。)

这一类的坑在这个项目里出现过好几次, 所以这次不只是补一个赋值:

**加了一条静态回归, 把整个 heredoc 的变量作用域盯死** —— 对 `CLIEOF` 与 `AGENTEOF` 两段,
列出它用到的每个 `$ZP_*` 变量, 与它自己赋值过的比对, 少一个就红。写完这条测试, 它当场
指出 `CLIEOF 里用了但没定义的变量: ['ZP_API']` —— 就是真机上那个。

顺带把判据本身收紧: **有流量经过却一条域名都没嗅探出来**才是真可疑 (分流会退化成按 IP
判断, 国内/国外那套规则基本失效), 这时报 `!` 并提示去看 `sniffer.enable`; 只有"这一刻
刚好空闲"才是 `·`。

#### 回归

* `pytest` 277 → **278 项**: 新增 `CLIEOF` / `AGENTEOF` 的变量作用域检查 (少一个定义就红)。

### 8.56 v2.11.5 (客户端 v1.4.6): 用真内核把那条判据验一遍, 顺手纠正我自己的一个说法

8.55 改完之前, 我并不知道 `/connections` 里到底有没有域名 —— 那只是推理。这次用真 mihomo
起了一个最小配置, 经它的 mixed-port 发一个慢请求, 然后读它的连接表:

```json
{"metadata":{"type":"HTTP","destinationIP":"192.168.8.161","host":"","sniffHost":"",...}}
```

两个发现:

1. 客户端用 **IP** 请求时, `host` 与 `sniffHost` **都是空的** —— 那是应该的, mihomo 确实不
   知道域名。判据本身成立 (它数的是"已知域名"的连接)。
2. 但字段有**两个**: `host` (来自 fake-ip 映射 / HTTP 代理请求行) 与 `sniffHost` (来自嗅探)。
   只数 `host` 会漏掉纯嗅探的那一半。改成 `host` **或** `sniffHost` 任一非空。

**顺带纠正我自己上一条里的说法。** 8.54 我写"fake-ip 对局域网设备不生效、分流完全依赖嗅探"
—— 这只对了一半, 而且是照着"设备查路由器 dnsmasq"那个假设推的。真机上的证据是: 这台 Mac
的 DNS 是 `240e:…::1`(**运营商的 IPv6 DNS**)优先, `192.168.8.1` 只是备选。而 v6 现在被接管
了 —— 那个查询会进内核、被 `dns-hijack` 接住、返回 `198.18.0.253`(**fake-ip 段**)。

所以真实情况是两条路并存: 查路由器 dnsmasq 的设备靠**嗅探**认出域名; 查运营商 DNS 的设备
(IPv6 家庭网络里很常见) 走 **fake-ip**。`doctor` 的说明按这个改了, 判据也按"两条路都算"来数。

### 8.57 v2.11.6 (客户端 v1.4.7): 性能那一半 —— MTU 按 WAN 算、卸载探测、内建基准

设计文档 Phase 3 里除 eBPF 之外的三项, 这一轮做完了。

#### 一、tun 的 MTU 跟着 WAN 走 (PPPoE 上不再出超包)

tun 里出去的包还要再被封装一层 (TCP + TLS + 协议头 ≈ 60 字节)。WAN 是 PPPoE (1492) 时,
tun 仍按 1500 收包的后果是**封装后超包** —— 表现很有欺骗性: 小页面能开、一下载就卡住。

现在装机时按 WAN 的实际 MTU 算: 1500 的以太网保持 1500 (今天跑得好的机器不去动它);
小于 1500 就收 `WAN - 60` (PPPoE 1492 → 1432, 下界 1280)。值随 `?mtu=` 带给面板, 面板只
做一件事 —— 把越界值挡回去。

取 WAN 的 MTU 有个坑: **必须看 `table main` 的默认路由**。tun 的 auto-route 会把默认路由
挪进它自己那张表, 重跑安装时按"默认路由"取会取到 `zp-tun` (1500) —— 那就成了"拿代理自己
的 MTU 去算代理的 MTU"。

#### 二、转发卸载探测 (它会让代理静默失效)

软件 flow offloading 与硬件 HNAT 会把**已建立连接的转发绕开 netfilter** —— 而
`tproxy` / `redirect` 那两档的代理规则就在 netfilter 里。后果是"局域网设备上网一切正常,
但流量根本没走代理"。`tun` 那一档走的是路由, 不受影响。

装机时探一次并如实报出来 (只探测, **不去改用户的防火墙设置** —— 那是他自己的选择)。

#### 三、`zeroproxy bench`: 这台机器自己到底能跑多快

同一个节点在手机上能跑 200 Mbps, 在这台双核 A53 上可能只有 40 —— 这个数字决定了"换协议 /
换节点还有没有意义"。

做法: **拿面板当靶子**, 量"直连"与"经代理"两条路的吞吐。为什么是面板 —— 它是这台路由器
一定能访问到的地址 (装机时唯一可达的), 而且两条路跑的是同一段路, 一比就知道代理本身吃掉
多少。靶子数据是**随机字节** (前面有 nginx、链路上有运营商, 可压缩的内容会被压一把, 那量
出来就不是链路速度了)。

实测(演练机上的本机回路) 直连 630 MB/s; 而"经代理"那一趟在代理端口没监听时**如实报失败**。

这条看着多余, 其实是最容易骗人的一处: curl **默认遵守 `NO_PROXY`**, 而那个变量常常含
`127.0.0.1` —— 于是 `-x` 被忽略、"经代理"这一趟变成直连, 量出一个和直连一样漂亮的数字。
演练里就这么骗过一次 (7890 上什么都没有, 却报了 921 MB/s)。现在经代理那一趟加
`--noproxy ""` 强制走代理, 直连那一趟加 `--noproxy '*'` 保证真的直连。

结果落盘并随心跳上到面板, 设备卡上多一枚「实测 N MB/s」的标签; `doctor` 里也会显示上次
实测的两个数字。

#### 回归

* `pytest` 278 → **281 项**: `?mtu=` 的采纳与越界回退 (含 0 / 负数 / 超界)、bench 端点
  (定长、随机、有上限; `/c/bench/0` 不会因为"0 是假值"而返回 4 MB)、以及安装脚本必须
  从 `table main` 取 WAN MTU、只探测不改防火墙、两条路都带 MTU。
* `scripts/router_install_check.py` 100 → **103 项**: caps 里要有 WAN MTU / tun MTU / 卸载
  状态; `bench` 要真的从面板量到直连吞吐并落盘; **代理端口没监听时那一趟必须报失败**。

#### 还没做的: eBPF (dae) 性能模式

这一项**刻意没做**, 原因具体: dae 是另一套内核 (自己的配置语言、自己的 geo 数据格式、
自己的守护进程), 换过去等于把数据面整个换掉。它要求内核 ≥5.17 且带 BTF, 而 OpenWrt 官方
内核默认不编 `CONFIG_DEBUG_INFO_BTF` —— 这条前提现在**已经不再是拦路虎**: 缺 BTF 时安装脚本
会自动补上 (8.77), 于是 `doctor` 报出来的就是"这一档的前提到底有没有"。
剩下的理由只有一条: 换内核 = 换一整套配置语言与分流数据格式, 且要再加一个面板分发的二进制 ——
等有真机验证条件时再做, 而不是先塞一段没人验过的代码进去。

### 8.58 v2.11.7 (客户端 v1.4.8): 第二台真机 (OpenWrt 24.10 / 内核 6.6) —— 探针的形状是错的

拿 GL-MT3000 (OpenWrt 24.10.4 / 内核 6.6.110 / aarch64) 做了第二类真机的验证 —— 这一类
与已经跑通的原厂 21.02 完全不是一回事: opkg 还在、firewall4/nftables 齐全、内核 6.6。

#### 先体检 (这些数字是这台机器上的实测)

| 项 | 实测 | 含义 |
|---|---|---|
| 内核 | 6.6.110 | 比 21.02 那台 (5.4) 新两个大版本 |
| `/sys/kernel/btf/vmlinux` | **不存在** | 当时判 eBPF (dae) 挡位**实锤不可用** —— 官方 OpenWrt 内核不编 BTF。8.77 起这条不再成立: 安装脚本会自动补上 detached BTF (`/usr/lib/debug/boot/vmlinux-<内核版本>`) |
| tun / nft_tproxy / nf_tables | 三个模块都在 | 这一档应该落在 L1 (tun) |
| WAN | `eth0` MTU **1500** | 以太网上行, tun 保持默认 1500 |
| 转发卸载 | `flow_offloading=1` **且** `flow_offloading_hw=1` | 硬件+软件卸载**都开着** —— 8.57 刚加的探测在这台机器上真的会咬人 |
| 闪存 | 121 MB 可用 | 宽裕 |

#### 然后抓到一个我自己的 bug (只有真机看得见)

把安装脚本里那几条探测原样拿到机器上跑, 探针在这一行炸了:

```
=== tproxy 探针 ===
  OK v4 tproxy 规则下得去
Error: Transparent proxy support requires transport protocol match
add rule inet zp_probe6 c ip6 daddr ::1/128 tproxy to :1
                                           ^^^^^^^^^^^^
  v6 失败
```

原因: `tproxy` 语句前面**必须有传输层匹配** (`meta l4proto tcp`)。v4 那条我写了, v6 那条漏了。
后果不是"探测不准"这么轻 —— 任何**回退到 tproxy** 的机器 (有 nftables 但没有 tun 模块, 原厂
固件里很常见) 都会因此判定 `NET_IPV6=0`, 于是面板下发 **v4-only 配置**: 局域网设备的 v6
直接出去。**我为防泄漏加的东西, 反倒成了泄漏的原因。**

顺着又发现第二层: 在 `inet` 表里, 一旦规则里出现 `ip6` 限定, `tproxy` 就**必须写明家族** ——
省掉会报

```
Error: conflicting protocols specified: ip6 vs. unknown.
You must specify ip or ip6 family in tproxy statement
```

而我生成的生产规则 `meta l4proto tcp … tproxy to :7893` 正是**省了家族**的那种写法。它现在能
落地 (加了 `ip6 daddr` 限定才会报错), 但"未指定家族在 inet 表里到底管不管 v6"我在这台机器上
没法实测 (这台 Mac 只有链路本地 v6, 当不了 v6 客户端)。

**测不了就不推断**: 生产规则改成显式两个家族 (代价是各多一条规则), 探针改成与生产规则同一个
形状。真机上 `nft -c -f` 校验与落地都通过, 落地后也是原样存下来的:

```
meta nfproto ipv4 meta l4proto tcp counter meta mark set 0x1ff tproxy ip  to :7893 accept
meta nfproto ipv4 meta l4proto udp counter meta mark set 0x1ff tproxy ip  to :7893 accept
meta nfproto ipv6 meta l4proto tcp counter meta mark set 0x1ff tproxy ip6 to :7893 accept
meta nfproto ipv6 meta l4proto udp counter meta mark set 0x1ff tproxy ip6 to :7893 accept
```

教训写在这里: **探针必须与真正下发的东西同一个形状**。探一条自己拼的规则、下发另一条, 中间
那点差异就是"探测说有、实际没有"的来源。

#### 回归

* `pytest` **281 项**: 探针必须写成 `meta l4proto tcp tproxy ip6 to :1` (漏了家族的旧写法
  不许再出现), 生产规则必须是显式的 `tproxy ip` / `tproxy ip6` 两条。
* 真机验证: 新版 ruleset 在 GL-MT3000 上 `nft -c -f` 语法通过、`nft -f` 落地通过。

### 8.59 v2.11.8 (客户端 v1.4.9): 第二台真机装上了 —— 又抓到两个自己的错

在 GL-MT3000 (OpenWrt 24.10.4 / 内核 6.6.110) 上用面板生成的安装命令跑了一遍完整装机,
然后逐项核对。判定全对: TUN、IPv6 一并接管、**eBPF 如实报"内核没有 BTF"**、转发卸载
"tun 这一档不受影响"。抓到的两个错都是我这边:

**一、`caps` 里 `wan_mtu` 是空的、`offload=0`, 而安装输出明明说"转发卸载开着"。**

值算出来了, 却**没落盘**: `choose_datapath` → `set_datapath` → `write_caps` 会把 caps 写死,
而我把 `compute_tun_mtu` 与 `offload_state` 放在它**后面**算 —— 算完没人再写一次。
这与 8.48 里 `compute_ipv6_cap` 那次是同一个错 (顺序), 只是换了两个字段。

改法两道: 把两个计算挪到 `choose_datapath` 之前; 并在 `install_deps` 结尾**无条件再写
一次 caps** —— 以后再有人在后面加探测, 也不会静默丢值。另外加了一条顺序断言 (只看真正的
命令行, 免得被解释性注释绊住)。

**二、装机最后那句"出口测试未通过"是冷启动误报, 两台真机都出现。**

provider 是内核启动后异步拉的, 第一次连接常常赶在节点健康检查之前。装完立刻测就是"未通过",
一分钟后再手动测是好的 (GL-MT3000 上实测: 装时报未通过, 手动 `curl -x` 一次 `http=204`、
75 毫秒)。用户看到的是"装完报错"。现在改成**连续试 3 次** (间隔 3 秒), 三次都失败才警告。

#### 这台机器上的真实数字

```
直连   … 7.7 MB/s
经代理 … 8.6 MB/s
经代理比直连快 11%（节点到面板的线路比直连好, 不是异常）
```

顺带把"代理开销 -10%"这种写法改了 —— 负的开销读起来像 bug, 其实是两条线走向不同
(经代理那趟是"到节点再到面板", 面板与节点都在香港)。现在按快/慢两种说法分开写。

同一台机器上还验证了 8.53 加的两条复用: `内核已存在且可执行 (版本 v1.19.32), 跳过下载`
与 `本地控制面已是最新: zpcore 1.2.0` —— 版本一致的判断真的在工作; 更新模式 (不带配对码)
也没有在面板上多出设备。

#### 回归

* `pytest` **281 项**: `install_deps` 里两个计算必须排在 `choose_datapath` 之前、
  结尾必须有一次兜底落盘。
* 真机: 重跑安装后 `caps` 是 `wan_mtu=1500` / `offload=1` / `chosen=tun` / `covered=full` /
  `ipv6=1`; `doctor` 八项全绿; `bench` 量出上面那三个数。

### 8.60 v2.11.9 (客户端 v1.4.10): "从 LuCI 菜单点进来"一直是未授权 —— 那条判定从写下来就是错的

用户在路由器后台 (LuCI 的 服务 → ZeroProxy) 打开管理页, 看到的是**未授权**。

#### 根因: 用错了 ubus 的选项

LuCI 菜单那一页是个 iframe, 指向 `/cgi-bin/zeroproxy` —— 它**带不上令牌**, 靠的是"你已登录
路由器后台"这件事本身。cgi 里那条判定写的是:

```sh
ubus -S "$sid" call session get '{}' | grep -q '"ubus_rpc_session"' && ok=1
```

在新版 ubus 上 `-S` 是 **"简化输出 (给脚本用)"**, 它**不接受参数** —— 于是这条命令只是打印
一屏用法, `grep` 永远不中, 判定永远失败。真机上造一个会话实测:

```
ubus -S "$SID" call session get     → Usage: ubus [<options>] <command> [arguments...]
```

**为什么一直没暴露**: 上一台真机 (GL.iNet 21.02 原厂固件) **没有 LuCI**, 这条代码路径从来
没被走到过; 而 21.02 上用的一直是令牌那条路。

正确的判据 (真机实测出来的):

```
ubus call session get '{"ubus_rpc_session":"<有效会话>"}'   → {"values":{}}   (JSON)
ubus call session get '{"ubus_rpc_session":"<假会话>"}'     → Command failed … (Not found)
```

注意**两种情况退出码都是 0** —— 只能看文本里有没有 `Command failed`。

#### 顺带两件

**zpcore 也要认 LuCI 会话。** 从 LuCI 菜单点进来的 iframe 带不上令牌, 用户能做的只有"先登录
路由器后台"。只认令牌的话, 将来界面由 zpcore 发时这一页照样是未授权。现在两边同一套语义。

**cgi 里单值字段的尾巴上多了一个换行。** 这是真机调试时看到的:

```
"base":"https://hk.i3.pub:8899\n", "client":"1.4.9\n"
```

`jstr()` 是给**多行的 CLI 输出**准备的 (它把每行结尾变成字面的 `\n`, JSON 解出来是真换行,
前端再按换行切分)。用在 `base` / `version` / 服务器键这种单值上, 值尾巴就多一个换行 ——
界面看不出来, 但值是错的, 排障时对不上。加了 `jval_s()` (只转义, 不补换行) 给单值用。

#### 新功能: 路由器端的一键更新

以前更新要在路由器上粘一条命令, 现在管理页的「服务器」卡上多了一个 **「更新客户端」** 按钮
(LuCI 页面与 zpcore 页面同一份前端, 两边都有)。

背后是 `zeroproxy update`: 从面板拉 `/c/install.sh` 重跑一遍 (走**更新模式**, 不带配对码,
所以**不会在面板上多出设备**)。三个刻意的决定:

* **后台跑** —— 这个脚本会替换 `/usr/bin/zeroproxy` 这个正在运行的文件, 而且它要下载
  20 MB 内核; 与其让界面转一分钟, 不如"提交后立刻回话、稍后刷新看版本号";
* **过程留痕** —— 写 `$ZP_DIR/update.log`, 结束时往 syslog 丢一句结论 (页面上的「最近日志」
  读的就是 syslog), 另有 `zeroproxy update-log` 直接看全量输出;
* **按钮上写清代价** —— 确认框里明说"过程中代理会短暂重启; 配置、凭据、订阅都不受影响"。

#### 回归

* `pytest` 281 → **283 项**: cgi 里不许再出现 `ubus -S` (只看真正的命令行)、必须是
  `session get` + 看 `Command failed`、zpcore 也要认 `sysauth` 会话、单值不许用 `jstr`、
  以及一键更新在 CLI / 页面 / zpcore 三处都接通。
* 真机验证: 用一个**真的 ubus 会话**跑 cgi, 拿到 `{"ok":true,...}`; 假会话与不带凭据仍然
  被拒; 单值字段不再带尾随换行。

### 8.61 v2.11.10 (客户端 v1.4.11): 一键更新按钮点了报"未知操作: update"

面板升到 2.11.9、路由器升到 1.4.10 之后, 用户在路由器后台点了那个新按钮, 页面回:

```
未知操作: update
```

**原因**: 页面上按的每一个动作, 三处后端都得认识它 —— 而我只加在了 **CLI** 与 **zpcore**
上, **漏了 cgi**。LuCI 菜单里那个页面是用 **cgi** 发的 (80 端口), 所以点下去落在 cgi 的
`*) fail "未知操作: $action"` 上。按钮明明在页面上, 后端却装作不认识它。

改法: cgi 的 `case` 里补上 `update|update-log` (走同一个 `run_cli`, 不另写一套)。

#### 加了一条结构性回归, 专门盯这一类

**页面上调用的每个动作, 每一处能发出这个页面的服务都必须认识它** —— 从 `app.js` 里抠出
`call('…')` 的动作名, 分别与 cgi 的 `case` 标签、zpcore 的动作表比对, 少一个就红。
这条测试在修之前会当场失败 (缺的就是 `update`)。

真机验证: 推一份**把 CLI 换成本地桩**的 cgi 上去 (避免真的触发一次更新, 把刚修好的 cgi
覆盖回面板那一版), 用真会话调 `a=update` → `{"ok":true,"message":"CLI 收到: update"}`;
`update-log` / `status` / `refresh` 同样正常转发。

#### 顺带提醒一个顺序

按钮触发的更新会把路由器上的**全部客户端文件**换成面板那一版 (包括这个 cgi)。所以面板
必须**先**升到 2.11.10, 再点按钮 —— 否则那次更新会把修好的 cgi 覆盖回没有 `update` 分支的
旧版, 按钮又变成"未知操作"。

### 8.62 v2.11.11 (客户端 v1.4.12): 把"顺序"从文档里的一句话变成一道闸门

上一节结尾那句提醒 —— "面板必须先更新, 再点按钮" —— 是**靠人记住**的。这类要求迟早会被
忘掉一次, 而代价是"点一下按钮, 功能反而坏了"。所以改成代码挡住:

`zeroproxy update` 现在**先把面板那份脚本取下来、看一眼它的版本**, 比本机旧就停下:

```
面板上是 v1.4.10，这台机器已经是 v1.4.11 —— 那不是升级。
  面板那边可能还没更新完: 先在面板点「检查更新 → 一键更新」, 再回来点这个按钮。
```

顺带一个好处: 取下来的那份**直接跑**, 不再下第二次 (版本也已经核对过了)。

版本比较是**按数字**比的 (不是按字符串): `2.0` 比 `1.9.9` 新, `1.4.9` 比 `1.4.10` 旧。
同版本仍然放行 —— 那是一次"重跑修复", 是合理的用法。

真机验证 (GL-MT3000): 面板停在 1.4.10、路由器手动推到 1.4.11, 点按钮 → 上面那段话,
**没有被降级**。

### 8.63 v2.11.12 (客户端 v1.4.13): 一键更新有了进度条 —— 以及它顺手挖出来的那个死锁

路由器后台那个「更新客户端」按钮, 从加上那天起只有两句话: 点一下弹个确认框, 提交完把提示
改成"已提交, 正在后台更新…"。之后**没人知道它在干什么** —— 是卡在下载内核, 还是压根没开始,
只有盯着版本号等一分钟、再手动刷新页面。

面板上那张"升级进度"卡片早就回答了这个问题, 而且答案不在前端: **步骤清单来自安装脚本自己
打印的 `==>` 小节**。路由器这份页面照抄同一个思路 ——

* 进度**不猜**: 脚本走到第几段, 清单上第几段就是 `⟳`, 前面的打 `✓`, 后面的还是 `○`;
  百分比 = 已完成段数 / 总段数。没有"先假装走到 90%"这类编造。
* 状态**从日志读**, 不从"这一次请求"读 —— 所以**刷新页面、换一台设备打开, 进度还在**:
  页面加载时自己看一眼 `update-log`, 没出现 `EXIT=` 就接着显示。
* 「重试」和「看完整日志」**只在失败时出现**。跑得好好的时候摆一个"重试", 只会让人手痒。
* 被降级闸门 (8.62) 拦下的那一次**不画进度条**: 那不是"更新开始了", 页面如实把 CLI 的原话
  显示出来。

完成之后那一跳: 进度条走到 100% 并**变成实心绿**, 停 1.5 秒让人看清"更新完成 · 正在加载
新版本…", 再整页淡出 (0.38 s)、新页面淡入。原来是 `location.reload()` 直接闪一下。
`prefers-reduced-motion` 下这两段动画全关 —— 那是系统级的"别动", 不是审美偏好。

顺手修掉一个真 bug: **`hidden` 藏不住东西**。`hidden` 属性靠的是浏览器默认样式里的
`display:none`, 而任何一条类规则 —— 比如这个页面上的 `.row{display:flex}` —— 优先级都能盖过
它。于是"代码里明明写了 `hidden = true`, 肉眼还是看见那个按钮"。一条
`[hidden]{display:none!important}` 了事。

#### 真机验证顺手挖出来的死锁: 面板自己也走了代理

在真机 (GL-MT3000 / OpenWrt 24.10 / 内核 6.6) 上点那个按钮, 回的是:

```
取不到面板的安装脚本 (面板不可达?) —— 稍后再试, 或看 zeroproxy update-log
```

面板没挂 (浏览器能开)。路由器自己的日志说明了全貌:

```
[TCP] dial 🐟 漏网之鱼 (match Match/) 198.18.0.1:60490 --> hk.i3.pub:8899
      error: hk.i3.pub:8444 connect error: context deadline exceeded
```

面板域名跟着规则走了最后那条 `MATCH` → 🐟 漏网之鱼 → 从**代理节点**出去, 而代理节点就在
面板那台机器上。节点一挂 (或那条隧道不通), 路由器连面板都连不上:

* 面板上这台设备显示离线 (`zeroproxy-agent: 面板不可达`);
* 点「更新客户端」→ "取不到面板的安装脚本";
* 而这**恰恰是最需要把面板连上的时候** —— 拉一份配置把自己救回来的唯一通路, 被它自己堵死了。

面板直连可达其实一直是**装机的前提**: 用户拿到的那行命令, 就是在还没有任何代理的路由器上
`wget 面板地址` 执行的。所以现在把管理面单独拎出来, 放在规则表的**第一条**:

```
- DOMAIN-SUFFIX,<面板域名>,DIRECT
```

写死 `DIRECT` 而不走 🎯 全球直连 那个可切换的组: 管理面不该跟着"把国内流量也代理掉"的偏好走
—— 那条路被切到节点上, 又会绕回同一个死锁。面板地址只取**主机名**, 换 IP、挂 CDN 都不用改
规则; `base` 是裸 IP 的 bootstrap 阶段换成 `IP-CIDR,<ip>/32,DIRECT,no-resolve`。
手机 / 电脑那份订阅不带面板地址, 也就不加这条 (它们能自己关掉代理去更新, 路由器没有第二条
路可走)。

真机实测 (手动把这条规则插到 `/etc/zeroproxy/config.yaml` 顶部, 走 :9090 的
`PUT /configs?force=true` 热重载):

```
rule[0] DOMAIN-SUFFIX,hk.i3.pub,payload=hk.i3.pub → DIRECT   hitCount 6 → 12 (确实在匹配)
curl 面板 /c/install.sh → 200, 172 KB, 0.15 秒
```

#### 同一个地址还有四成 SYN 收不到 —— 但这个不在配置里

查那条死锁时量到另一件事, 一并记下来, 因为它和"更新按钮时好时坏"是同一个观感: 从路由器
直连面板 IP 的 8899, **大约四成的连接在 TCP 握手那一步就石沉大海** (连 6 次: 3 次通、3 次挂到
超时; 通了的那几次是 0.15 秒 —— 不是慢, 是没回)。所以闸门那次取脚本从"拉一次"改成**最多拉
三次**: 按一下按钮, 不该因为丢了一个包就得到一句"面板不可达"。

剩下那部分 (为什么那个 SYN 会丢) 不在路由器这一侧, 值得在面板那边看一眼: nftables 的 SYN
限速 / `synproxy` / `recent` 一类的防护, 或者链路本身的丢包。

#### 验证

* `scripts/router_ui_check.cjs`: 18 → **31** 项, 全过 (真 Chrome)。新增的 [8][9] 两节用一个
  "每问一次就长一段"的模拟日志把进度从 0 推到 `EXIT=0`, 断言进度真的在推进、清单三种状态
  同时存在、完成后自动换页、被闸门拦下时不出现进度条。截图:
  `work/browser-check/router-update-progress.png` (33%, 第 4 段进行中)、
  `router-update-done.png` (100% 实心绿, 九段全 `✓`)。
* `pytest`: 286 通过 / 6 跳过。
* `scripts/router_install_check.py`: 103/103。
* `scripts/verify.py`: **66/71**, 未通过的 5 条都是要 Xray / Hysteria 二进制的探针。其中 11 条
  真 mihomo 解析 (3 份订阅 + 4 档数据面 × IPv6) 全绿 —— 那是**加进管理面规则之后**的配置,
  说明真内核认这条规则。顺带修了一个让这 11 条时红时绿的原因: 以前让 mihomo 自己去 GitHub
  拉 geosite.dat / geoip.metadb, 拉不到就整片变红 (看着像配置坏了, 其实一条都没被校验)。
  现在 `ZP_MIHOMO_GEO_DIR` 指到本地那份 —— 与真机安装脚本做的事一致 —— 铺进 `-d` 目录,
  校验结果才只反映配置本身。
* 真机 (GL-MT3000): 新页面推上去正常渲染、无 JS 报错、更新面板按预期收在收起状态。

#### 升级顺序 (还是那句)

按钮触发的更新会把路由器上的**全部客户端文件**换成面板那一版。所以顺序不变: **面板先升到
2.11.12, 再点路由器上的按钮** —— 那时按钮拉到的就是带进度条的 v1.4.13。

### 8.64 v2.11.13 (客户端 v1.4.14): "一直卡在这" —— 面板在替你去上游下东西

8.63 上线后, 用户在路由器上点「更新客户端」: 进度条一路走到 **56%**, 停在

```
⟳ 分流数据库     准备分流数据库 (GeoIP / GeoSite)        56%
```

一直不动, 最后更新失败 (退出码 1)。这是一次很有价值的现场 —— 它把两件本来藏得很深的事
一起拽出来了。

#### 一、面板的 `/c/geo` 会**同步**去上游取, 最长 200 秒

量出来的东西很清楚:

```
从路由器取 /c/geo/geoip.metadb  → 200, 397 KB, 0.17 秒   (面板上有缓存)
从路由器取 /c/geo/geosite.dat   → 40 秒没响应 (我给的超时)
稍后从本机再取一次             → 200, 4.25 MB, 9.4 秒
```

`geosite.dat` 那份面板手上没有 → `fetch_geo` 就**在请求里**去上游下 (镜像列表一路试,
总预算 `GEO_DEADLINE` 200 秒)。而路由器正挂着等这个 HTTP 响应: 客户端那一行不动, 用户
看到的就是"卡在 56%"。第二次再取就快了 —— 但那是因为第一次已经把数据下回来了, 所以
**这个坑只在"面板刚重装 / 缓存过期 / 多台设备同时首次装机"时踩到**, 平时完全看不出来。

同一个坑内核二进制早就填过了 (`/c/bin` 没缓存时回 **503 + Retry-After**, 后台线程去取,
见 8.x 那一段)。分流数据当时没跟着改, 于是它成了最后一块"把请求挂住等上游"的地方。

改法与前缀完全一致:

* 手上有数据 → **立刻给**, 哪怕已经过期 (分流数据不是越新越好; 陈旧的那份交给后台去刷);
* 一份都没有 → **503 + Retry-After** 加一句人话, 后台开始取 —— 路由器据此继续用它自己
  那份 (它本来就有), 不会被卡住。

#### 二、四成的 SYN 是丢掉的 —— 一次丢包被写成了"凭据可能被拒"

第一次更新失败在下一步: `agent.sh config` 拉配置。更新模式 (没有配对码) 下那句话是

```
拉取配置失败 —— 面板拒绝了这台设备的凭据, 或面板暂时不可达。
  请到面板「客户端」重新生成一条带配对码的安装命令来完成重新接入。
```

那一次并不是凭据问题 (凭据一直有效; 第二次点更新就成功了)。真身是丢包: 从路由器直连面板,
**六次里三次 SYN 石沉大海** (通的那几次 0.15 秒)。这条路上每一个只发一次的请求都有四成
概率失败, 而它们失败时给出的结论一个比一个吓人:

* `zeroproxy-agent: 面板不可达 (第 1 次), 保持当前状态` —— 每隔一轮就来一条 (心跳);
* `拉取配置失败 —— 面板拒绝了这台设备的凭据` —— 让人去重新配对, 方向全错。

所以客户端这一侧: **幂等的取数重试两次** (1 秒间隔)。`http_get`(配置/订阅/状态) 与 agent
的 `http_post`(心跳) 都重试; **`/c/pair` 那个 POST 故意不重试** —— 它要用掉一个一次性
配对码, 重放等于赌第一次没生效。HTTP 层面的失败 (curl `-f` 的退出码 22: 403/404/502)
一律不重试: 面板已经明确答复了。

顺带两处:

* 刷新一份**本机已经有**的分流数据只给面板 2 分钟 (原来是 600 秒)。那件事的失败后果只是
  "这次不刷了", 不是"装不上" —— 本机那份还在用; 没有本地副本时才值得等满。
* 更新模式下拉不到配置时的话换成先说事实: 面板暂时联系不上, **本机仍在使用原来的配置**,
  现有代理不受影响, 稍后再点一次即可; 反复失败再去重新配对。

#### 真机对照

同一台机器、同一个按钮, 面板把 `geosite.dat` 缓存好之后的第二次:

```
==> 准备分流数据库 (GeoIP / GeoSite)
  ✓ 分流数据库就绪 (397455 + 4254934 字节)
  ✓ 配置已写入 /etc/zeroproxy/config.yaml
...
EXIT=0
```

`/etc/zeroproxy/update.log` 里的 `EXIT=0`, syslog 里 `客户端更新完成`, 版本落到 1.4.13。

新增的回归 (三条): `/c/geo` 有过期数据时**当场给**并顺手踢一次后台刷新; 一份都没有时
**503 + Retry-After** 且后台真的开始取; 后台取数拿到文件之后不再重复下载。加上 pytest
288 通过 / 6 跳过、装机演练 103/103。

### 8.65 v2.11.14 (客户端 v1.4.15): "国内正常、国外不行" —— 入口在按比例丢包, 而体检七项全绿

用户报的现象一句话: 手机连这台路由器, 国内网站正常、国外就是打不开; 而**同一份订阅**在
手机蜂窝上直连完全正常。设备侧看着也一切正常 —— `zeroproxy doctor` 七项全绿, 唯一的问号是
`! hk_i3_pub_8899 不可达`, 一句读起来像"面板的小毛病"的话。

#### 真身: 一个入口 IP 按比例丢**新建**连接

在路由器上实测 (同一台机器、同一条线):

| 目的地 | 新建连接失败 |
|---|---|
| 当前入口 `hk.i3.pub` (103.192.178.100) | **37% (慢速) / 53% (突发)** |
| 美国落地 `us.i3.pub` | 0% |
| 另一台自建面板 `91.213.189.4` | 0% |
| `www.baidu.com`（国内） | 0% |

口径很关键: 用 `--interface eth0` **绕开 mihomo 与透明代理、走纯 NAT** 直发也是这个结果 ——
所以丢包在"路由器 → 那个 IP"这一跳, 不在代理软件里; 3 秒一次的低速照样丢 37%, 所以也不是
限速。它一次性解释了全部现象:

* 丢的是**新建**连接 —— 已建好的长连接照跑 (PC 上挂着 YouTube 流与 ChatGPT, 看着"能用"),
  而手机每开一个页面 / App 都要新建一大批连接, 撞上 37% 就是"整片打不开";
* 国内走直连, 一点不受影响 → "国内正常、国外不行";
* 面板与节点在同一台机器上 → 连面板也一起丢, 而那一行提示把根因指到了面板身上。

#### 一、`doctor` 多一项"入口连通性"

面板与内核都只看"这一条连接成没成", **看不到比例** —— 这是整件事被漏掉的原因。新的一项是
唯一量得出比例的地方: 照着配置里每个节点的 `机器:端口`, 连续探 N 次 TCP 新建连接 (默认 5
次), 把"成几次 / 超时几次 / 被拒几次"如实打出来。判据用 curl 的 `time_connect` —— 连不上时
它是 `0.000000`, 连上了 (那怕随后 TLS / 协议不合而失败) 才是正数, 所以它干净地区分"通了"
与"没通", 不依赖任何协议。同一个 `host:port` 只探一次; `hysteria2` 那一档只有 UDP 端口,
拿 TCP 去连必然"连不上", 会假报故障, 所以跳过。

真机上它现在长这样 (同一台机器, 那一刻):

```
入口连通性
  ✗ hk.i3.pub:8443 连续 6 次新建连接只成了 2 次（4 次超时）
  ✗ hk.i3.pub:8445 连续 6 次新建连接只成了 3 次（3 次超时）
  ✗ hk.i3.pub:443 连续 6 次新建连接只成了 3 次（3 次超时）
      这一跳在**按比例丢包** —— 内核和面板都只看"这条连接成没成", 看不到比例, …
面板
  ! hk_i3_pub_8899 时通时不通（4/6 次）—— 面板和节点常在同一台机器上, …
```

"面板可达"那一行也改成**连探几次**: 单次探测在 37% 丢包下大概率照样成功, 报出来的"可达"
就是个假绿。

#### 二、分组带上健康判定: 坏入口要能被绕开

同一件事的另一半是内核侧的判据也太钝:

* `♻️ 自动选择` 是 **300 秒**才探一次的 url-test, 而且默认 `lazy: true` (没被选中就不探);
* 落地组 (`🌍 落地节点`) 是 **select**, 也就是**没有健康判定** —— YouTube / OpenAI 这类走
  落地节点的流量, 选到坏入口就一直用它。

现在: 自动选择 300 → **60 秒** + `lazy: false` + `tolerance: 50` (别为一点延迟抖动来回换);
**有两条以上链时落地组改成 url-test** —— 多入口冗余的意义就在这一步 (同一个落地的两台入口,
一台被丢包时自动切到能通的那条)。只有一条链时没有选择余地, 保持 select; 没有链式节点时
兜底成员仍是"节点选择", 没配落地的用户行为一个字节都不变。

多服务器 (provider) 模式同样改。组里套组 mihomo 是接受的 —— 这一点先用真内核 `-t` 验过
(`url-test` 里放另一个组、`use: []` + `filter` + 兜底组, 两种形状都通过才敢写)。

#### 边界 (它治不了什么)

**程序改不了"被丢包的 IP 很快"。** 入口被按比例丢包时, 这里能做的是**让客户端自己绕开它**:
换入口 IP、加一台备用入口、或把入口前面挂 CDN。这一节的两处改动做的是"看得见"与"自动换";
换 IP 这件事仍然要人 (或面板侧) 去做 —— 面板按健康度自动轮换入口 IP 是下一步。

#### 回归

* `pytest` 288 → **289 项** (新增: 策略组的健康判定 —— 自动选择的周期与 `lazy`; 有两条以上
  链时落地组必须是 url-test 且成员正是那几条链; 一条链 / 没有链时保持 select 与兜底成员)。
* `scripts/router_install_check.py` 103 → **104 项** (新增: `doctor` 必须逐条报出入口的新建
  连接成功率, 且连不上的入口如实判 ✗, 不许因为"探测不出来"就当正常)。
* 一条静态回归顺带抓到了我自己: `entry_endpoints` 用了 `$ZP_CONF`, 那是安装脚本作用域里的
  变量, 而 CLI 是**独立文件** —— 与 8.55 那次 `$ZP_API` 是同一个坑, 这次它当场就红了。

### 8.66 v2.11.15 (客户端 v1.4.16): 点「更新客户端」之后什么都没发生 —— 反馈不该等后端

用户报的是一句话: **点「更新客户端」→ 确认 → 之后一点动静都没有, 得自己刷新浏览器才看到
进度**。看着像"按钮坏了", 其实是两件事叠在一起。

#### 为什么"没动静"

1. **前端把"要不要显示进度面板"押在后端的回话上。** 点确认之后它 `await call('update')`,
   而路由器那一侧的 `update` 动作**先去面板取安装脚本、而且会重试三次** (丢包的链路上真机
   实测六次里三次 SYN 石沉大海, 最坏几十秒)。那几十秒里界面上什么都不显示 —— 用户看到的
   正是"点了没反应"。
2. **日志里还躺着上一次更新的"更新完成"。** 进度面板是照 `update.log` 画的, 而那份日志在
   上一次跑完之后一直留着 `EXIT=0`; 不管它, 刚点下去就会假报"更新完成"并自动刷新。

#### 一、先给反馈, 再等后端

按下确认之后**立刻**把进度面板亮出来, 用不确定态说明"在启动"(一段来回跑的进度条 + 一个
`…`, 不编百分比), 之后由 `update.log` 驱动成真实进度。日志那一侧也补了一行: CLI 一动手就
先落 `==> 正在取面板的安装脚本` —— 取脚本那几十秒从此也有东西可显示, 刷新页面还能接着显示。

配套三条防线:

* **不认上一次的日志**: 在看见本次的输出之前, 带终态的那份日志一律不当结果 (否则就是
  假完成 + 自动刷新);
* **更新中把按钮锁住**: 进度条转着而按钮还能点, 点第二下就是第二次更新 —— 两次抢同一个
  日志、抢同一份文件替换, 结果是哪一次的都说不清;
* **不把"没开始"说成"失败"**: 闸门 (面板比本机旧) / 取不到面板的脚本都会在日志里落一个
  `SKIP=1` 终态, 界面写"这次没有开始更新"并说明是哪一种。没有这个终态, 日志会停在一行
  `==>` 上, 刷新之后进度面板**永远转不完** —— 那是另一种"卡住", 而且比原来那个更难看出病因。

#### 二、后端超时不等于失败

agent 的动作超时是 90 秒, 而取脚本最坏就要几十秒 —— 于是真机上出现过"界面报错, 更新其实
在跑"。现在前端遇到这种情况**不收起进度面板、也不说失败**, 只多写一行提示, 继续按路由器
自己的日志显示。**日志是唯一的事实来源**, 不是那一次请求的返回值。

#### 回归

`scripts/router_ui_check.cjs` **39 项全过** (真实浏览器; 本次新增 9 项): 确认之后**在后端
回话之前**进度面板就必须出现 (演练把后端压慢到 1.2 秒来复现)、启动态不许编百分比、不许把
上一次的"更新完成"当成本次结果、更新中按钮必须锁住、闸门拦下与"没开始"两条路都不显示假
进度、以及**刷新之后不会恢复成一个转不完的假进度**。截图见 `work/browser-check/` 下的
`router-update-starting.png`。加上 `pytest` 289 通过 / 6 跳过。

### 8.67 v2.11.16 (客户端 v1.4.17): 更新"非常慢"而且会失败 —— 每次丢包都白等 30 秒

用户报的是两件事: 路由器端的更新**非常慢**、得很有耐心地等, 而且**会失败** —— 截图里是
"更新失败 (退出码 1)", 十步里九步打着勾, 进度停在 56%。

#### 真机日志把两件事连成了一件事

`/etc/zeroproxy/update.log` 里那一次看得最清楚:

```
==> 下载代理内核 (mihomo · arm64)
  ✓ 内核已存在且可执行 (版本 v1.19.32), 跳过下载
==> 写入运行文件
==> 准备分流数据库 (GeoIP / GeoSite)
  ✓ 分流数据库就绪 (397455 + 4254934 字节)
安装失败: 拉取配置失败 —— 面板暂时联系不上 (网络抖动 / 面板正忙), 或它拒绝了这台设备的凭据。
EXIT=1
```

内核跳过了、分流数据也就绪 —— 卡在**拉取配置**。而这一步连的正是那台"一半的包会丢"的面板
(8.65 那件事的同一台机器), 于是:

* **慢** = 每次丢包, curl 都要**等满超时**才算一次尝试 (而这份正文只有十几 KB);
* **失败** = 只重试 3 次: 五成丢包率下单次失败 12.5%, 而一次更新要拉好几个接口, 乘起来
  "这次又失败"接近一半。

#### 一、把"等"和"试"的比例调对

* **每次超时 30 秒 → 10 秒**。这些接口的正文都很小 (配置 ~17 KB / 脚本 ~19 KB / 界面文件
  ~10-24 KB), 面板实测 63 KB/s 也就 0.4 秒 —— 10 秒留了二十倍余量, 而丢包时白等的时间
  直接砍掉三分之二。
* **重试 3 次 → 5 次**, 退避 1/2/3/4 秒。单次失败率 12.5% → 3%。
* **重试要让用户看得见**: 每次重试往 stderr 写一句"面板第 N 次没回话 (链路丢包), 正在
  重试…" —— 界面上那行"实时行"显示的就是它。以前这里一片安静, 看起来就像卡死。
* 取安装脚本那一跳 (更新模式的第一步) 同样处理: `-m 25` → `-m 10`, 3 次 → 4 次。

#### 二、失败时要说清"卡在哪一步"

截图那一幕还有第二个问题: **进度清单里根本没有"拉取配置"这一步** —— 它原来没有 `==>`,
于是失败时表现为"十步全绿 (其实是把没做的也打了勾) + 56%", 谁看都对不上。现在:

* 安装脚本给这一步一个自己的 `==>` 小节, 清单里也就有了它;
* **失败时不再把后面的步骤也打勾** —— 停在哪个已知小节就标成 ✕, 后面的老实显示"还没做"
  (原来的判据是"没在跑就等于全做完了", 纯属自欺);
* 提示点名"卡在「拉取配置」", 并说清"点「重试」通常就过了; 这次没有动到现有配置";
* 失败信息**最后一行**留成能立刻做的事 —— 界面上"实时行"显示的就是最后一行, 所以不能把
  "回面板重新生成安装命令"放在末尾 (真机上那句话就是把人吓去重新配对的元凶, 而真正的原因
  只是掉了一个包)。

#### 顺带: 一个会在手机上"左右拖"的排版问题

本轮加了"整页不许横向滚动"的断言, 它当场抓到: 手机宽度 (460) 下有一张卡片被顶宽到 608 ——
因为网格项默认 `min-width:auto`, 而"实时行"是 `white-space:nowrap` + 省略号, 一行长提示
就把整页撑开。改法: 卡片 `min-width:0` (地基), 并让"实时行"**换行**而不是省略 —— 那一行
常常是唯一告诉用户"现在在等什么 / 该做什么"的地方, 把尾巴省略掉等于把最有用的一句藏起来。

#### 回归

* `scripts/router_ui_check.cjs` 39 → **45 项** (真实浏览器): 新增"失败时说清卡在哪一步"
  (卡住的那步单独标 ✕ / 前面 ✓ / 后面不打勾 / 提示点名 / 实时行落在能立刻做的那一句 /
  给出重试), 以及"失败态不把页面撑出横向滚动"。
* `pytest` 289 通过 / 6 跳过; 装机演练 `router_install_check.py` **104/104**。

### 8.68 v2.11.17 (客户端 v1.4.18): 四次超时被判成"面板拒绝了凭据" —— 于是白白重新配对了一次

用户报的是: 在另一台路由器 (GL-MT3600BE · 原厂 21.02-SNAPSHOT · 内核 5.4.281) 上装客户端,
老是"配对过期"、装不上。真机日志一眼就能看出病灶:

```
==> 拉取配置
  · 面板第 1..4 次没回话 (链路丢包), 正在重试…
  ! 面板拒绝了这台设备的凭据 (可能已在面板上移除, 或凭据来自另一台面板)
==> 用本次配对码重新接入
  ✓ 已重新接入: GL.iNet GL-3600BE (dv4284ad5f26dfbaa9)
  · 面板第 1..4 次没回话 (链路丢包), 正在重试…
安装失败: 重新接入后仍然拉不到配置, 请回面板确认已有可用节点
```

**这一段里有三个错, 全是程序自己的。**

#### 一、把"没问到"当成"被拒绝" (最贵的那个)

拉配置失败有两种完全不同的原因, 而老代码只按"这次命令里有没有配对码"分叉 —— 有配对码
(也就是每一次全新安装) 就一律判成"凭据被拒", 于是**拿同一个配对码又配了一次**。真机上的
后果: 面板上平白**多出一台设备**, 新凭据随后又被同一个丢包卡住, 最后给用户一句"请回面板
确认已有可用节点" (方向全错)。

判据其实一直都在: agent 把 curl 的退出码带了出来 —— **22 = HTTP 层面失败** (403 / 404…,
面板答了、而且说不行), **7 / 28 = 连不上 / 超时** (根本没问到)。现在只有 22 才重新配对,
其余按"链路问题"处理, 并明确写"这次没有改动机器上的任何东西, 面板上也没有多出设备"。

#### 二、"拿到的不是一份配置"也算没拿到

丢包把正文**截断成空**的时候, 请求本身是成功的 (HTTP 200) —— 只看退出码会漏掉这一种, 然后
掉进 `config_failure` 那句"请回面板确认已有可用节点", 又拿一次丢包去说"面板上没有节点"。
现在"空的 / 没有 `proxy-groups`"与"请求失败"走同一条路。

#### 三、丢包时的建议要能立刻做

三处收尾话都重写了: 失败信息的**最后一行**必须是能立刻做的事 (界面上"实时行"显示的就是
最后一行), 而"回面板重新生成安装命令"只在**反复**失败之后才提。

#### 顺带四处

* **降级配置那句警告在撒谎**: 它写"不含国内直连与广告拦截", 而实际上内联的域名层 (国内常用
  域名 / 落地域名) **永远在** —— 少的是靠数据库的那两段。真机上用户完全没法判断自己现在
  是什么状态, 只会以为"国内站点也要绕节点"。
* **`config_failure` 的话也改了**: 从"请回面板确认已有可用节点"改成如实说出两种可能
  (正文被截断 / 面板上确实没有节点) + 能立刻做的那一件事。
* **拉配置整轮再试两次**: 这一份正文只有十几 KB, 与其失败让人回面板重生成命令, 不如当场
  多试 (每一轮内部本来就有 5 次重试, 外层再补两轮、中间 5 秒)。健康链路上一次就过, 不受影响。
* **这次也是"入口连通性"那个新工具的现场**: 同一时刻从这台机器直连面板端口, 12 次只成 7 次。

#### 回归

* `scripts/router_install_check.py` 104 → **109 项**: 新增 [4b] "只是丢包时不许判成凭据被拒"
  —— 用一个"只有 `/c/sub` 会把回复断在半路、其余接口都正常"的管子包住面板 (正是真机那次的
  样子), 断言: 如实失败 / 说的是"面板暂时联系不上" / **输出里不出现"重新接入"** / 面板上的
  设备数 **1 → 1** (不会平白多出一台)。
* `pytest` 289 → **290 项**: 新增静态回归 —— 重新配对只挂在 `"$_cfg_rc" = "22"` 上、退出码
  必须先接住 (`if ! cmd` 里的 `$?` 永远是 0)、丢包那条分支不许出现"重新接入"、降级提示不许
  再说"不含国内直连"。

### 8.69 v2.11.18 (客户端 v1.4.19): "链路丢包"这句话把真话盖住了

8.68 修完, 用户在同一台 21.02 的路由器上重跑, 表现**完全符合预期** —— 不再假装凭据问题、
不再重新配对、面板上也没多出设备, 失败信息也换成了"面板暂时联系不上 (…) + 再跑一次"。
但它仍然装不上, 而且日志里透出两条**互相矛盾**的事实:

```
==> 准备分流数据库 (GeoIP / GeoSite)
  ✓ 分流数据库就绪 (400413 + 4254514 字节)      ← 从同一台面板下了 4 MB
==> 拉取配置
  · 面板第 1..4 次没回话 (链路丢包), 正在重试…   ← 同一台面板, 几 KB 的配置全超时
```

**同一个面板、同一条线路、同一个进程**: 4 MB 下得下来, 几 KB 拿不到 —— 那"链路丢包"这个
说法就站不住了。而这句话是**我 8.67 自己写进去的**: 重试的提示与失败信息一律写"链路丢包",
于是超时 / DNS 解析不了 / TLS 挂了 / 面板明确拒绝 这些完全不同的原因长得一模一样, 排查只能
靠猜 (8.67、8.68 两轮就是这么猜过来的)。

#### 改法: curl 退出码 → 人话

新增 `http_why()` (安装脚本) 与 agent 里的同一张表, 把 curl 的退出码翻成一句能查的话 ——
`6` 域名解析不了 · `7` 连不上 (被拒/不可达) · `18` 收到不完整的数据 (被截断) · `22` 面板明确
拒绝 · `28` 超时 (多半是链路在丢包) · `35/60` TLS/证书 · `52/56` 连接被中断 · 其它带上原始码。

重试的实时行与三处失败信息都改成带上它, 例如:

```
  · 面板第 2 次没回话 (超时 —— 多半是链路在丢包), 正在重试…
安装失败: 拉取配置失败 —— 面板暂时联系不上 (收到不完整的数据 (被截断))。
```

**这不是措辞问题**: 下一次真机失败会直接把类别说出来 —— 是"超时"该去看线路、是"DNS"该去看
解析、是"面板明确拒绝"该去看凭据, 三种下一步完全不同。

#### 回归

* `scripts/router_install_check.py` 109 → **110 项**: [4b] 增加一条 —— 失败信息里必须出现
  具体的类别 (演练用的是"回复断在半路", 所以应当是"收到不完整的数据"), 不许只有"链路丢包"。
* `pytest` **290 项** (静态回归里补上: `http_why` 的表必须在、失败分支必须插 `${_cfg_why}`、
  agent 那份内联分类的格式串必须在)。

### 8.70 v2.11.19 (客户端 v1.4.20): 凭空长出一个「正在更新中」—— 那句兜底话被当成了"正在跑"

用户下一张图里的两个细节把病灶指了出来: 更新面板上的按钮写着「更新中…」, 而实时行显示的是
**「（还没有更新记录）」**。后者是 `update-log` 在 **`update.log` 不存在**时的兜底话 ——
按它自己的定义, 这台机器上**根本没有更新在跑**。

8.66 加的"刷新之后接着显示"那一句, 判据是"日志非空 + 没有终态", 于是这句人话被当成了
"有一次正在跑的更新": **每次打开页面都凭空长出一个进度面板, 连「更新客户端」按钮都被锁成
「更新中…」**。用户看到的是"卡住了", 而实际什么都没跑 —— 而且按钮锁着, 想点也点不动。

改法: 只有**像一次运行**的日志才认 —— 有 `==>` 小节, 或者带终态 (`EXIT=` / `SKIP=`)。那句
兜底话落在这两条之外, 于是它不再能伪造出一个进度面板 (刷新与轮询两处都按这个判据)。
顺带这也让"面板还没回话"那种真实的等待更干净: 真在跑的时候, 日志里一定有 `==>`。

#### 回归

`scripts/router_ui_check.cjs` 45 → **47 项**: 新增一节"没有更新记录时不许凭空长出「正在更新
中」" —— 让模拟路由器回那句兜底话, 断言进度面板是**隐藏**的、按钮是**可点**的 (文案仍是
「更新客户端」)。

### 8.71 v2.11.20 (客户端 v1.4.21): 那条"一直在转"的进度条 —— 断掉的运行也要有出口

8.70 修的是"没有更新记录却凭空长出进度面板"。真机上还有第二种: **上一次更新跑到一半断了**
(路由器重启 / 断电 / 进程被杀), 日志里留下一个永远没有终态的 `==>` 开头 —— 页面照实显示
"正在更新", 可**按钮因为"看起来在跑"被锁死**: 用户面对的就是那条既没成功、也不停止的进度条,
而且点不动、退不出 (真机上那台 GL-MT3000 的页面就是这样)。

改法两条:

* **日志很久没有新内容 = 这一次多半断了**: 45 秒没动静就把「重试」放出来、按钮解锁, 提示行
  写清原因 ("更新日志已经 45 秒没有新内容了 —— 这一次多半已经中断")。安装脚本每走一步都往
  日志里写字, 所以"静默"本身就是证据。
* **「重试」不再去"点"那个按钮**: 按钮在"看起来在跑"时是禁用的, 点它等于什么都没发生 ——
  现在重试直接调更新那条路。

#### 回归

`scripts/router_ui_check.cjs` 47 → **51 项**: 新增一节 —— 日志里留一次"开始了但没有终态"的
运行, 断言: 照实显示进度面板 / 「重试」自己出来 / 提示说清"很久没有新内容" / 按钮解锁。
(阈值在演练里调成 0.8 秒、真机 45 秒; 只给演练用的旋钮, 与 `ZP_DOCTOR_PROBES` 同一个思路。)

### 8.72 v2.11.21 (客户端 v1.4.21): 部署那两条路一次都没用上自建反代

运营方问的是"我给过 `github.i3.pub` 与 `docker.i3.pub`, 排查一下有没有用"。逐条查完是这样:

#### 已经在用的

`github.i3.pub` **接进了面板分发的那两张表** —— 内核二进制与分流数据库 —— 而且按 8.52 的
策略**排第一** (自建反代比任何公共前缀都稳), 还有一条测试盯着"自建镜像必须排第一"。
这次实测它对 release 资产返回 `200`、对 `releases/latest/download/...` 返回 `302`, 都在
0.8 秒内 —— 路由器的内核与分流数据走的就是它。

`docker.i3.pub` **一处都没接**, 而且是**有意的**: 本项目的安装链路全程不拉容器镜像 (面板是
systemd + 静态二进制, 路由器端也是静态二进制), 所以没有它的位置。README 8.52 那段就写着
这句话。要用上它, 只有两条路: ① 出一套容器化的部署方式 (Dockerfile / compose), 那时把
registry 指到 `docker.i3.pub`; ② 或者只是想让**你自己 VPS 上的 Docker** 走它 —— 那是
`/etc/docker/daemon.json` 里的 `registry-mirrors`, 与本程序无关。**这条我按"没接"保持现状,
等你决定要不要做容器分发。**

#### 真正的缺口: 部署与升级这两条路

同一个 `github.i3.pub`, 在**部署**那两条路上一次都没被用上:

* `install.sh` (面板首次部署): Xray / Hysteria / **自己的 tarball** / GeoIP 分流数据
  **全部直连 GitHub** —— 受限网络上面板就卡在这一步 (API 查询还带 `--max-time 20`, 失败后
  拿兜底地址再去连一次 GitHub, 于是"卡住"比"失败"更常见)。
* `upgrade.sh` (面板升级): 有镜像表, 但**第一个是直连 GitHub**, 而 `github.i3.pub`
  **根本不在表里**。升级恰恰是用户唯一的自救通道 (面板停在旧版本时, 点更新是唯一出路) ——
  8.52 那条注释本来就是为这件事写的, 却漏了自己的反代。

#### 改法

* `install.sh` 新增一张 `GH_PROXIES` 前缀表 (**自建反代排第一**, 与内核 / 分流数据两张表
  同一套策略) + 一个 `fetch_github_file` 助手: 反代依次试、最后才直连, 拿到的必须是**非空
  文件** (反代偶尔会回一页 HTML, 那不是我们要的东西)。Xray / Hysteria / 自己的 tarball /
  GeoIP 四条路全部改走它; tarball 那张 URL 表也改成"每个前缀 × (SHA / tag / 分支)",
  与 `upgrade.sh` 的顺序对齐 —— 这两处一旦走偏, 就会出现"能升级却装不上"这种最难查的组合。
* `upgrade.sh` 的镜像表把 `github.i3.pub` 放到**第一位**。
* 实测三条路径都通: release 资产 `200`、geo 的 `latest/download` `302`、Xray 的 zip `200`。

#### 回归

`pytest` 290 → **291 项**: 新增一条静态回归 —— 自建反代必须在两张表里**且排在公共前缀
前面**、Xray / Hysteria / tarball 三条路必须走那个助手 (不许留"wget 直连 GitHub"的老写法)、
分流数据那张表也要把自建反代排第一。`upgrade_sim.sh` 不受影响 (它把 `curl` 打桩了, 不看 URL)。

### 8.73 v2.11.22: `style-src` 也收紧了 —— 那 8 处内联宽度改走 CSSOM

早先给面板收 CSP 时只收了 `script-src`, `style-src` 一直留着 `'unsafe-inline'`, 理由写在
`security_headers` 的注释里: 进度条 / 延迟条 / 流量条的宽度是运行时算的, 写在 innerHTML 模板的
`style="width:42%"` 里, 想收紧得先把它们改成 CSSOM 赋值。这一版把那 8 处改完了。

为什么值得改: 只要 `unsafe-inline` 还在, "往页面里注入一个 `style=` 属性、或一段 `<style>`"
这条路就是开的 —— 面板是纯单页应用, 注入点本来就不多, 但这属于"能关就关"的一类, 而它挡着的正是
界面欺骗 (覆盖 UI / 伪造提示) 最顺手的那种注入。

改法必须两处一起动, 否则宽度会**静默停到 0**:

* 模板不再写 `style="width:42%"`, 改写字面量属性 `data-w="42"` (证书条那条还要个底色, 写 `data-bg`);
* 插入文档后由 `lib/dom.js` 新增的 `applyWidths(root)` 用 CSSOM 逐个赋值 —— `el.style.width = …`
  是脚本改样式对象, **不受 `style-src` 约束** (受约束的是内联 style **属性**)。五个挂载点:
  `lib/jobs.js` 的落地进度条、`views/update.js` 的升级进度条、`views/status.js` 的延迟条与上下行
  双轨、`views/traffic.js` 的双轨与证书有效期条。

失败方式很安静: 漏掉一个挂载点, 那条子只会停在 CSS 默认的 `width:0`, 页面上不报错, 得开控制台
才看得到 —— 所以回归里正面 (该落上的落上了) 反面 (该拦的拦住了) 两边都钉。

#### 回归

* `pytest` **291 项** (本次没新增用例): `test_csp_drops_unsafe_inline_but_whitelists_the_theme_bootstrap`
  扩成同时断言 `script-src` 与 `style-src` 都不含 `'unsafe-inline'`。
* `scripts/browser_check.cjs` 155 → **157 项** (真 Chromium): 注入的 `<style>` 执行不了;
  页面上所有带 `data-w` 的条子都已经由 `applyWidths` 赋过宽度、且至少有一条非零宽。

### 8.74 v2.11.23 (客户端 v1.4.22): "面板显示已连接, 家里却全断" —— auto-redirect 的另一半

真机 **GL-MT3600BE · 原厂 OpenWrt 21.02-SNAPSHOT / 内核 5.4.281**: 装完是这样 ——

```
✓ 数据面: TUN (全屋设备 + 路由器自身)
! 等了 30 秒 TUN 设备仍未出现 …
✓ TUN 已建立 (已按这台固件去掉 auto-redirect)
✓ 出口连通性正常
✓ 全屋代理已开启 —— 手机 / 电脑 / 电视连上这台路由器即可用
```

面板上设备卡是绿的「已连接 · TUN · 全屋 (含路由器自身)」, 路由器自己的网页界面也一切正常 ——
**而家里所有设备国内国外全断**。路由器自己还能上网 (所以"出口连通性正常"是实话),
装脚本、面板、路由器界面三处都看不出任何异常。

#### 病灶: auto-redirect 被拿掉的那一半, 是**防火墙放行**

8.45 决定"tun 起不来就把 `auto-redirect` 去掉再试", 并且写下了那句判断: *"全屋的本体是
`auto-route`…少了 auto-redirect 功能不受影响"*。**这句话只对了一半**, 而缺的那一半正好是
致命的那一半。

`auto-route` 那部分确实没错: 核对 `MetaCubeX/sing-tun` (mihomo v1.19.32 用的 v0.4.27)
`tun_linux.go`, 非 mark 模式下的兜底 ip rule 是 `invert iif lo → table` —— 局域网转发的包
(iif = br-lan) 一样命中, 会被拖进 tun。问题在**拖进去之后**:

同一个库里 `redirect_nftables_rules_openwrt.go` 干的是这件事 ——

```go
rulePath := "/etc/nftables.d/0-" + r.tableName + "-auto-redirect.nft"
os.WriteFile(rulePath, []byte(`chain forward {
	type filter hook forward priority filter; policy accept;
	iifname "`+r.tunOptions.Name+`" counter accept
	oifname "`+r.tunOptions.Name+`" counter accept
}`), 0o644)
shell.Exec(fw4Path, "reload").Read()
```

也就是说: **`auto-redirect` 在 OpenWrt(fw4) 上还负责写两条"放行转发进/出 tun"的 nft 规则**。
`zp-tun` 是个没归进任何 zone 的新接口, 少了那两条, 局域网转发到它的包全被 forward 策略丢掉。
只去掉 `auto-redirect`, 结果就是 **包进得来、出不去**: 家里全断, 而路由器自己的流量走的是
另一条链 (output), 于是自检、`doctor`、面板状态、路由器界面 —— 每一处都还是绿的。

一句话: **设备在 ≠ 流量过得去**。这正是 8.46 立下的"永不撒谎"最该守住的那个位置, 而它恰好
漏在这里 —— TUN 那一档的自愈只验了 `ip link show zp-tun`。

#### 改法

* 新增 `tunfw.sh` (与 `redirect.sh` 同一个套路): `zp_tunfw_allow` 补上上游本该写的那两条
  (**两个方向**都放行), `zp_tunfw_live` 按注释认领地查现场, `zp_tunfw_clear` 只删自己加的
  那几个 handle。有 fw4 就走 `nft insert rule inet fw4 forward/input`; 没有 fw4 的 fw3 机器
  退回 `iptables -I FORWARD/INPUT`。拆的时候用**有界**循环 (最多 8 条) —— `while iptables -D …`
  靠"删不到就返回非 0"退出, 那是惯例不是契约, 卡死在卸载里比不拆更糟。
* **只在 `autoredirect=0` 时动手** (caps 里那一格就是"上游那一步到底跑成了没有"的记录)。
  健康的机器**一个字节都不动** —— 演练里那台"有 tun 的健康机器"输出与改动前逐字相同。
* 安装时**必须验到位**: 补完 `zp_tunfw_live` 说在才算这一级生效; 补不上就把 `why.tun` 写清楚、
  置 `TUN_UNUSABLE`, 然后**顺着阶梯往下走** —— 宁可降到 `redirect` (只局域网 TCP) 或"不接管",
  也不留一个"家里全断"的状态在人家机器上。
* 三个出口都回收 (init 停服务 / `off` / `revert` / `uninstall`), `revert` 的"与装机前逐条比对"
  才继续成立。另外 agent 每轮顺手补一次: 直接插在 fw4 链上的规则**一次 `fw4 reload` 就没了**,
  没有这一步, 家里会在某次网络变动之后**静默地再断一次**。
* `doctor` 把这一项单独报出来: 不再是"设备在就算接管", 而是"防火墙放行在不在"。

8.45 里那句错判也一并改掉了 —— 注释里现在写着它错在哪、以及上游源码里对应的那几行。

#### 回归

* `pytest` 291 → **293 项**, 新增两条:
  * 静态审计 —— 两个方向都要放行 / fw3 要有 iptables 那条路 / 只在 `autoredirect=0` 时动手 /
    `TUN_UNUSABLE` 与"补不上防火墙放行"必须在, 且拆的出口不止一处;
  * **把生成出来的 `tunfw.sh` 拿假 nft 真跑一遍** —— 该动手才动手、重复调用幂等、
    拆完干净 (`autoredirect=1` 与选了别的数据面时, 一个规则都不许加)。
    这条是这次唯一能证明"逻辑真的对"的东西: 只断言字符串的话, 把 `allow` 和 `clear` 写反了
    也照样绿。
* `scripts/router_install_check.py` **110/110 项通过** (改动后重跑; 这台演练机器上 tun 那一档
  走的是"健康机器"路径, 输出与改动前一致 —— 也就是"能跑的机器一个字节不动"这条被验证了)。

### 8.75 v2.11.24 (客户端 v1.4.23): 分流数据库卡住不动 —— 它少了内核那条"换镜像"的路

真机 (GL-MT3600BE · 原厂 21.02) 上装到这一步就停住了, 屏幕上一行都不再动:

```
==> 写入运行文件
==> 准备分流数据库 (GeoIP / GeoSite)
        ← 之后什么都没有, 最多等 600 秒/份
```

不是死了, **是看不出来在动**; 而且它确实比该有的慢 —— 这两件事的根子是分开的。

#### 一、看不见: 整段输出被丢进了 /dev/null, 而超时是 600 秒/份

旧实现只有一句 `agent.sh geo force >/dev/null 2>&1`, 里面是 `curl -m 600` 逐份取。
两份就是最长 **20 分钟一个字都不打**。同一台机器上内核那一步是有输出的 (每 5 秒一行
`已下载 N KB (X KB/s)`) —— 用户能看出"慢"和"死"的区别, 而分流数据库这一段看不出。

#### 二、慢: 分流数据库只有**面板一条路**, 而内核有两条

截图上同一次安装里, 内核那一步是这样走的:

```
  … 已下载 1231 KB (41 KB/s)
  ! 面板直传太慢 (27 秒只下到 1279 KB, 47 KB/s) —— 换直连镜像
  ✓ 直连镜像完成 (19 MB, 615 KB/s)
```

**13 倍**。分流数据库当时**没有镜像可换**: 路线表里只有面板 (`/c/geo/<name>`), 而面板到
这台路由器的链路在某些运营商线路上就是几十 KB/s。同一个"面板直传太慢"的病, 内核治过了,
分流数据库没治。

#### 改法: 把内核那一整套原样搬过来

* **面板**把每一份的体积下限与**全部可用地址**一起发给路由器 (`/c/core/status` 新增
  `geo_sizes` / `geo_mirrors`)。地址是**拼好的完整 URL** —— 客户端不拼模板, 换镜像表时
  两边不会走偏 (与内核那条路同一套理由)。格式刻意做成浅层可解析的 (客户端没有 jq, 只有 sed):

  ```
  geo_sizes    "geoip.metadb=204800;geosite.dat=2097152"
  geo_mirrors  "geoip.metadb <url> <url>|geosite.dat <url> <url>"
  ```

  URL 里既没有空格也没有 `|`, 所以这两个分隔符不会歧义。
* **客户端**换成 `geo_fetch_one`: 面板先试, 太慢或失败就换面板给的那份镜像表。三样判据
  全部沿用内核那一套 —— **速率闸门** (面板知道文件多大, 于是"按这个速率在预算内跑不完"
  是能算出来的, 那就别把预算耗在一条跑不完的路上)、**体积闸门** (挡 404 页 / 面板那句
  "还在准备"的人话 / 下了一半的文件)、**单份预算** 180 秒 (旧的 600 秒纯属干等)。
* **进度条**: 已知总量时画一条原地刷新的条 ——

  ```
    [██████████░░░░░░░░░░░░░░]  47%  9.4 MB / 19.9 MB  615 KB/s
  ```

  **非 TTY 时自动退回"每 5 秒一行"**: `\r` 在日志/管道里会把输出堆成一坨乱码, 而日志里
  "每 5 秒一行"照样读得出来。内核那一步也顺带升级成了进度条。
* 输出不再丢进 `/dev/null`; 失败时把**面板写给人看的那句话**原样带出来 (与内核一致)。

#### 顺手抓到的那个 bug (只有真跑才看得见)

给新路径写测试时, 用例 2 是"面板失败 → 镜像给一个**体积不够**的文件 → 必须拒绝", 它
**没拒绝**。原因是变量撞名: 体积闸门用的 `_size`, 和失败分支里 `show_body()` 内部写的
`_size` 是同一个变量 (这个脚本没有 `local`)。于是"面板先失败"之后, 闸门比的是**那份 404
正文的大小** —— 一个残缺文件照样装了进去。

这条路径恰恰是慢线路上的常态 (面板先失败, 再换镜像), 所以它是真会发生的。
修法: 新代码的变量一律带前缀 (`_g*`), `show_body` 内部也改成 `sb_*`, 并在注释里写明为什么。
回归里那一条用例就是钉它的 —— **必须先让第一条路失败, 再送一个不够大的文件**。

#### 回归

* `pytest` 293 → **295 项**: 新增两条 —— ① `/c/core/status` 必须给出每份的大小与拼好的
  地址表 (地址里不许残留 `{url}`、不许含分隔符); ② 把生成的取数函数拿**真的本地 HTTP 服务**
  跑一遍: 面板 404 要落到镜像、体积不够必须拒绝 (就是上面那个撞名 bug 的看门人)。
* `scripts/router_install_check.py` **110/110 项通过**; 并确认非 TTY 的安装日志里
  **一个进度条字符都没有** (`grep '█\|░'` = 0) —— 条子只在终端上出现。

### 8.76 v2.11.25 (客户端 v1.4.24): OpenWrt 25.12 的包管理器是 apk —— 这套兼容做到位

25.12 不是"多一个版本号", 而是**换了一个包管理器**: opkg 退休, apk (Alpine 那套) 上位。
8.41 那一轮只做到了"两个名字都试一遍" —— 够让 25.12 上不再静默跳过依赖安装, 但剩下的
几处会在真机上继续咬人, 而且咬得比 8.41 那次更安静。

#### 现场: 25.12 上真正会出问题的四个地方

**一、判据只看命令是不够的。** 8.41 的写法是 `command -v apk` 优先、否则 opkg。可真机上
两代是**混着出现**的: 厂商固件会报着 25.x 的版本号、里面装的还是 opkg (dae 那边把这类
固件的坑写进了自己的安装脚本), 反过来刷了 backport 的 24.10 里塞进 apk 的也有。判错一边
的后果跟 8.41 那次一模一样 —— 命令一条都跑不动, 而屏幕上看不出哪里不对。

**二、apk 有两条 opkg 没有的脾气。**
* `apk add` 用索引之前**不会**替你刷新; 官方 cheatsheet 给的写法是 `apk -U add`
  (`--update-cache`, 一条命令干完 `opkg update && opkg install` 两条)。
* apk **要求所有包签名可验证**。自建 / 厂商源常常没有签名密钥, 于是报
  `UNTRUSTED signature` 就停 —— dae 的家用安装脚本正是在这里退一步用
  `--allow-untrusted` 才把包装上的。但这一步**只能对签名类错误退**: 源里根本没有这个包
  (厂商内核的 kmod 就不在官方源里) 时退它没有任何用, 只会把真正的原因盖住。

**三、装不上时只有一句"缺 kmod-tun"。** 25.12 官方镜像里 **既没有 kmod-tun 也没有
kmod-nft-tproxy** (核对过 25.12.5 mediatek/filogic 的正式 manifest), 也就是说这一版上
"两条数据面能不能起来"**完全取决于 kmod 装不装得上**。而它们不在普通包里, 在
`.../targets/<目标>/kmods/<内核版本>-<构建哈希>/` 这个**与内核版本绑定**的源里 —— 厂商
固件的内核和官方源对不上时, 源里根本没有这台机器的那份 kmod, 装不上是必然的。这件事不
说出来, 用户读到的就是"脚本坏了"。

**四、24.10 已经 EOL (2026-09)。** 设计文档 §1.3 要求的"主动提示升级"一直没落地, 而它
恰恰是"补内核模块越来越靠运气"这件事的根本原因。

#### 改法: 按事实选包管理器, 按事实说话

* **判据 = 固件世代 + 实际命令, 两条一起看** (dae 的做法)。`DISTRIB_RELEASE` 取主版本号
  (`25` / `24` / `21`), 25.x 优先 apk、24.10 及更早优先 opkg, **不一致时按命令走并把这件
  事打出来** ("固件是 25.12.5, 但本机只有 opkg (厂商固件的迁移态) —— 按 opkg 走");
  一个都没有就如实记 none。
* **apk 一侧按官方 cheatsheet + dae 的写法**: `apk -U add <pkg>` 一条命令 (慢线路上少一次
  索引往返); 失败且**报错是签名类**时才退到 `apk add --allow-untrusted`; 非 apk 的机器
  仍然走 `opkg update` + `opkg install`。签名类错误的判据是那几个字面量
  (`UNTRUSTED` / `signature` / `BADCKSUM`), **不做"一律再试一次"**。
* **失败不许悄悄过去**: 每次装包失败都把命令**第一行原话**攒起来, 于是
  `内核模块没装上: kmod-tun: unable to select packages: kmod-tun (no such package)`
  这种话会出现在安装输出里, 后面紧跟一条**这台机器能用**的补装命令 (`apk -U add ...` 或
  `opkg install ...`), 以及 25.12 那一层原因 ("内核模块来自与内核版本绑定的源")。
  只在**这一级真的没探通**时才报 —— 模块已经在、只是源离线时不多嘴 (不然每次重跑安装
  命令都会看到一条假警报)。
* **固件 / 包管理器 / 失败原因落进 caps** (`fw=` / `fwgen=` / `pkgmgr=` / `deps_why=`),
  于是装完之后的两个现场入口读的是同一份: `zeroproxy status` 报出"固件 + 包管理器",
  `zeroproxy doctor` 在"固件"一节里直接给出"模块没装上 + 补装命令"。
* **24.10 主动提示升级**: 在预检那一步就把话说清楚 (EOL 日期 + 升到 25.12 后重跑同一条
  安装命令, 设备凭据与配置都保留)。21.02~23.05 不做声。

#### 参考 dae 的那几条

dae 这一支 (daeuniverse/dae 的家用安装脚本, 以及 kenzok8/openwrt-daede 那份同时覆盖
24.10 / 25.12 的 `install.sh`) 把 opkg→apk 这段迁移写完了, 值得照搬的是三条:

| dae 的做法 | 我们这边的落点 |
|---|---|
| 选包管理器看 **SDK 版本 + 命令在不在**, 并专门处理"报 25.x 却只有 opkg"的迁移态固件 | `detect_pkgmgr` 的两条判据 + "按 opkg 走"那句话 |
| apk 要 `--allow-untrusted` 才装得上没有签名密钥的源 | 只在签名类错误上退这一步的 `pkg_install` |
| 装完**验证真的落地** (dae 查 `/usr/bin/daed` 在不在 —— opkg/apk 都出现过"退出码 0 但包被跳过") | 我们本来就更严: 每一级数据面都**真做一次**再判定 (建个设备再删), 这一条不变 |

它没做、而 25.12 上必须说清的一条 (内核模块在**与内核版本绑定**的源里) 我们补在了输出里 ——
"源里没有这个内核的 kmod"和"脚本用错了命令"是两件事, 用户有权知道是哪一件。

#### 顺手: 在路由器上跑错脚本时, 说人话

真机截图里那行 `curl -fsSL .../main/install.sh | bash` 是**面板 (服务器端)**的部署脚本 ——
在路由器上它跑到 `dpkg --print-architecture` 就撞死了 (`bash: line 78: dpkg: command not
found`, 紧接着 curl 报 `(23) Failure writing output to destination`), 而用户从这几行里读不出
"该装的是路由器端那一行命令"。现在识别到 OpenWrt 就当场停下并说清三件事: 面板装在服务器上、
路由器端用面板「客户端」页生成的那一行 (`wget -qO- https://<面板>/c/<配对码> | sh`)、还没有
面板就先去服务器上装。顺带把 `dpkg` 那一行加了兜底 —— 在 `set -e` 下, 命令替换里"没有这个
命令"会把整个脚本带走, 那正是"屏幕上只剩一行 dpkg: command not found"的来源。

#### 回归

* `pytest` 295 → **297 项**: 新增两条 —— ① 客户端静态审计: apk 一侧必须有 `-U` 与
  `--allow-untrusted` (且只在签名类错误上退), 固件与包管理器要落进 caps, 补装命令要按
  本机包管理器分岔, 25.12 的 kmod 源事实与 24.10 EOL 提示都要在; ② `install.sh` 认到
  OpenWrt 必须明说"这不是给路由器用的"并给出正确入口 (以及 `dpkg` 不在时不许把脚本带走)。
* `scripts/router_install_check.py` 110 → **125 项**: 新增一节, 用假工具在三台**模拟机**上
  各跑一遍真安装脚本 —— (A) 25.12 + apk: 先 `apk -U add`、签名不可信时退
  `--allow-untrusted`、装上之后 caps 的 `deps_why` 必须是空的 (不许喊疼); (B) 25.12 + 源里
  没有这台内核的 kmod: 不许再试 `--allow-untrusted`, 但原话、下一步命令与
  "与内核版本绑定"那句都要在, 且要落进 caps; (C) 25.x 却只有 opkg: 用 opkg 的命令, caps
  记 `pkgmgr=opkg`, 输出说明为什么按 opkg 走。这一节同时跑 `zeroproxy status` 与
  `doctor`, 断言那两条现场入口真的报出了固件 / 包管理器 / 补装命令。
* **这一轮没有真机**: 上一台 25.12 的机器 (GL-MT3600BE) 现在不在手上, 所以结论全部来自
  ① OpenWrt 官方的 opkg→apk cheatsheet 与 25.12.5 的**正式包索引** (`.../kmods/
   6.12.94-1-5a6c1f71…/` 里确实只有按内核版本命名的 kmod-tun / kmod-nft-tproxy, 而默认
   manifest 里两个都没有) ② 上面的模拟机演练。等有 25.12 的机器在手, 要跑的还是那一套:
  装机 → 开关 → 断网 → 重启 → 卸载, 以及 `apk` 那一侧的真装 (A)/(B) 两种情形。

### 8.77 v2.11.26 (客户端 v1.4.25): 那句"内核没有 BTF"不再是终点 —— 检测到就自动补上

真机 (GL-MT3600BE · OpenWrt 25.12.5 · 内核 6.12.94) 装完在屏幕上留下这么一行:

```
  · eBPF 数据面不可用: 内核没有 BTF (/sys/kernel/btf/vmlinux 不存在)
```

它说的是实话, 但它是个**终点** —— 用户从这行里读不出"这件事能不能解决"。而这件事实在
网上有现成解法 (社区那一套 `vmlinux-btf`), 所以这一轮把它接进来: 检测到缺 BTF, 就自动补。

#### 机制: BTF 为什么能补, 以及补到哪

* 不带 `CONFIG_DEBUG_INFO_BTF` 编译的固件没有 `/sys/kernel/btf/vmlinux`; 而 CO-RE eBPF
  (dae / daed 那一类, 也是"性能档"的候选) 加载内核类型信息时就要它。
* 社区的做法是拿**同一份内核源码**再编一个带 BTF 的影子内核, 用 pahole 导出 detached BTF,
  装成 `/usr/lib/debug/boot/vmlinux-<内核版本>`。
* 关键的一条: **cilium/ebpf 与 libbpf 在 sysfs 里找不到 BTF 时, 会按一张固定候选表回退** ——
  `/boot/vmlinux-<rel>` / `/lib/modules/<rel>/vmlinux-<rel>` / … / `/usr/lib/debug/boot/vmlinux-<rel>`
  (顺序照抄自 libbpf 的 `findVMLinux`, 见 `btf_candidates`)。所以补上那个文件, eBPF 那一档
  就真的能用了 —— 不是"看起来补上了"。
* BTF 在**同一 minor 系列内兼容** (6.12.x 的包装在别的 6.12.y 上 —— 包的 postinst 自己按
  `uname -r` 建软链), 所以 6.12.94 那台机器用上游的 6.12.103 包正好。

#### 自动补: 两条路, 顺序即优先级

| 路 | 做法 | 什么时候管用 |
|---|---|---|
| ① 本机软件源 | `apk -U add vmlinux-btf` / `opkg install vmlinux-btf` | 固件/feed 里就带这个包 (一条命令) |
| ② 面板分发 (`/c/btf`) | 路由器把 `uname -r` + `DISTRIB_ARCH` + 包格式报上去, 面板按 **minor 系列 + 架构**挑包、缓存、发下来; 路由器用 `apk add --allow-untrusted <本地包>` 装上 | 装机时那台路由器还没有任何代理可用, 让它自己去 GitHub 是 2.9.2 的教训 —— 与内核二进制 / 分流数据库同一套分发 |

* **只在"有戏"时才动手**: 内核低于 5.17 (dae 绑定 LAN 的下限), 或内核系列不在社区包覆盖
  的 6.6 / 6.12 之内, 或闪存放不下 —— 装上去也没用, 那就别占人家几 MB。
  (`ZP_BTF=0` 可以整个关掉这一步。)
* **补完要验证**: 装上之后按上面那张候选表重新找一次, 找到才算数, 并把
  `btf=` / `btf_how=`(kernel/detached/feed/panel) / `btf_path=` / `why.btf=` 落进 `caps` ——
  `zeroproxy status` 与 `doctor` 读的是同一份:

  ```
  ✓ eBPF 挡位的前提就绪（内核 BTF 已自动补上: /usr/lib/debug/boot/vmlinux-6.12.94）—— 性能模式尚未实现
  ```
* **补不上就把话说清楚**: 是"这个内核系列没有现成件"还是"这次没取到", 是两件完全不同的事;
  并且明确写出**它只影响未来的"直连旁路"性能模式, 当前的 TUN / tproxy 数据面一个字节都不
  受影响** —— 那行提示长得太像"装坏了"。
* 面板那一侧: `GET /c/btf?kver=<uname -r>&arch=<DISTRIB_ARCH>&fmt=apk|ipk` (匿名, 与 `/c/bin`
  同性质, 不含凭据), 上游是 `kenzok8/vmlinux-btf` 的 `latest` release, 走与内核同一张镜像表;
  **有硬上限** (默认 90 秒) —— 取不到就回一句人话, 不让路由器挂在那里等 (8.41 的规矩)。
  上游解析不到时还可以手工把包丢进 `data/client/btf/` (与内核那个"手动放压缩包"的兜底同款),
  面板会直接把它发出去。注册顺序也有讲究: `/c/btf` 只有一个路径段, 必须排在 `/c/{code}`
  前面, 否则会被那条"配对码"路由吃掉 (表现是 404 "配对码无效或已过期" —— 演练里现抓的)。

#### 演练抓到的那个 bug (这次也值得一提)

用假工具跑"面板说没有这一档"时, 它**还是把包装上了**: 面板回的是 502 + 一句中文,
而安装那条分支的判据是"文件够大 + 不像 HTML" —— 那句中文有几百字节, 过了体积闸门,
于是被当成包 `apk add --allow-untrusted` 装了。真机上 65536 的下限会把这种情况挡住,
但"靠体积挡状态码"本身就是 8.75 那次真机栽过的坑 (闸门比的是 404 正文的大小)。
修法是把顺序摆正: **状态码在前, 体积在后** —— 只有面板明确给了 200 且文件像那么回事,
才进安装那一步。演练里那两条断言现在钉着它。

#### 回归

* `pytest` 297 → **303 项**: 新增 6 条 —— 面板侧: 按 minor 系列 + 架构挑包 (精确架构优先、
  aarch64 通用档兜底、格式对不上就没有)、补不了时说清哪一种、缓存包直接发出去、
  取不到时立刻回一句人话 (含手工兜底路径与"不影响当前数据面")、清单 → 镜像 → 缓存这条链;
  客户端侧: 自动补 BTF 的静态审计 (候选路径与 libbpf 一致、两条路、只在有戏时动手、
  先补再判、caps 四个键、影响面那句话)。
* `scripts/router_install_check.py` 125 → **135 项**: 新增一节, 三台**模拟机**各跑一遍真安装
  脚本 —— (A) 面板手上没有: `btf=0` + 原因 + "只影响性能档", 且**不拿错误正文当包装**;
  (B) 面板缓存里有匹配的包: 先试软件源 (没有), 再用 `--allow-untrusted` 装面板发来的本地包,
  `caps` 记 `btf=1 btf_how=panel`, detached BTF 真的落在 `/usr/lib/debug/boot/vmlinux-6.12.94`,
  `doctor` 也报得出来; (C) 内核自带 BTF 的机器: 一个字节都不动 (`btf_how=kernel`, 不装任何包)。
  这一节用 `ZP_KERNEL` 把"这台机器"的内核版本钉成 6.12.94 (演练跑在 macOS 上, `uname -r`
  与 OpenWrt 毫无关系, 而 BTF 是按内核系列挑包的)。
* **仍然没有真机**: 这一轮同样没在 25.12 那台机器上跑过 —— 结论来自社区包的构建方式
  (Makefile: shadow kernel → pahole → `/usr/lib/debug/boot/vmlinux-<release>`)、上游 release
  的真实资产名 (6.12.103 apk / 6.6.151 ipk, 覆盖 aarch64_cortex-a53 / a72 / generic 与 x86_64)
  以及 libbpf / cilium-ebpf 的候选路径源码, 加上上面的模拟机演练。等 25.12 的机器在手,
  要验的是三件事: BTF 补上之后 `dae` 这一类真能加载、面板手工放包那条兜底、以及卸载/回滚
  (那个包会往 `/usr/lib/debug` 里放几 MB, `zeroproxy uninstall` 不碰它 —— 那是包管理器的活)。

### 8.78 v2.11.27 (客户端 v1.4.26): 性能模式 (eBPF / dae) —— 以及本机界面上那块跑车仪表盘

8.77 把"缺 BTF"这条拦路虎搬开了, 于是这一轮把那件一直挂着的事做完: **L0 性能模式真的能开**。
数据面交给 dae (eBPF, 在内核里分流, 直连流量真旁路), 入口是路由器本机界面上一块会扫表的
仪表盘 —— 但每一帧动画都必须对应一个真实的事实。

#### 它是什么, 以及为什么是一个"开关"而不是"再加一层"

性能模式与 tun / tproxy **互斥**: 两套都在抢同一批流量, 叠在一起就是互相截胡。所以它的语义
是"换过去 / 换回来": 进去时停掉 mihomo (并 disable 它的服务), 让 dae 接管; 出来时反过来。
这一点也顺手给了验证一个干净的判据 —— 那一档下 mihomo 是**停着**的, 所以"流量还通"只可能
是 dae 挣来的。

代价说在前面: 开着的时候 dae 一挂家里就断网 (没有第二个数据面兜着)。所以三条硬规矩直接写进
代码, 而不是靠人记得:

1. **进去之前先校验配置** (`dae validate -c`) —— 配置错就不该动现在的数据面;
2. **进去之后验证流量真的过得去** (出口探针拿回一个 IP), 不是"进程起来了"就算成功;
3. **任何一步失败都退回原来的模式**; 另有一只**看门狗** (挂在 agent 的 15 秒心跳里) 盯着
   "说好在用而 dae 已经不在": 连续 3 轮 (~45 秒) 就自动退回标准模式并说明原因。

#### 面板侧: dae 与它的配置都由面板发 (与内核 / 分流数据同一条路)

* **取 dae**: 上游发的是 `dae-linux-<arch>.tar.xz` (约 10 MB)。面板解包取出 `dae` 二进制
  (**只认 ELF** —— 反代回一页 HTML 时必须在这里挡住, 否则路由器上就是"chmod 能过、一执行
  就 Exec format error"), 再**重新压成 .gz** 发出去: 路由器那边只有 busybox, gzip 一定有而
  xz 不保证 (mihomo 内核走的就是 .gz 那条路)。缓存 `data/client/perf/`, 与内核同一个协议:
  没缓存就立刻 503 + Retry-After + 一句人话, 后台开取; 也支持手工放包兜底。
* **渲染 dae 配置** (`dae_config.py`): dae 有**自己的一套配置语言** (`global` / `node` /
  `group` / `dns` / `routing`), 与 Clash 的 YAML 没有对应关系 —— 单独渲染一份, 不硬套。
  节点内联成分享链接 (与主订阅同一份实现), 所以两个数据面看到的节点完全一致; 面板地址走
  直连 (管理面不能依赖代理 —— 那个死锁见 8.64)。
* **一条硬事实写进配置头部**: dae 支持 VLESS (含 Reality) / Trojan / Hysteria2, 但**没有
  XHTTP 传输** —— 那一个节点被排除, 而且**写出来** (`# 跳过: vless-xhttp`)。少一个节点是
  事实, 不该只活在代码里。
* **`geo=0` 是降级**: 面板自己还没拿到 geoip.dat / geosite.dat 时, 引用它们的规则**整条去掉**
  (dae 读不到数据文件不是"跳过规则", 而是起不来)。GEOSITE/GEOIP 那两份 v2ray 格式的数据
  面板本来就为 Xray 下好了, `/c/perf/geo/*` 直接复用 —— 路由器不必再去 GitHub。
* 三个端点: `GET /c/perf/{arch}` (内核, 匿名, 与 `/c/bin` 同性质) · `GET /c/perf/config`
  (设备凭据, 返回 dae 配置) · `GET /c/perf/geo/{name}` (白名单两份数据)。
  **注册顺序**: `/c/perf/config` 必须排在 `/c/perf/{arch}` 前面 —— 否则 "config" 会被当成
  架构名, 报一句"不支持的架构" (演练里现抓的, 与 `/c/btf` 那个坑同形)。

#### 路由器侧: 一处实现, 三个入口

`/etc/zeroproxy/perf.sh` 是唯一一份开关逻辑 (CLI 的 `zeroproxy perf on|off|status|progress`、
本机界面转发过来的动作、agent 的看门狗, 都走它):

| 步骤 | 做什么 | 为什么这么做 |
|---|---|---|
| `zp_perf_prepare` | 取 dae → 取分流数据 (取不到就降级) → 取配置 → `dae validate` | 幂等; 已经有的不重复取; 校验不过就**不动**现在的数据面 |
| `zp_perf_enter` | 记下原来那一档 → 停 mihomo (stop + disable) → caps 记 `chosen=ebpf` → 起 dae → 等进程 → **探针验出口** | 成功 = 数据面真的换过去了, 不是"命令跑过了" |
| `zp_perf_leave` | 停 dae (stop + disable) → caps 回到原来那一档 → 起 mihomo → 等它真的有数据面 | 幂等: 进入失败的回滚路径也调它 |
| `zp_perf_tick` | agent 每轮心跳前跑: 说好在用而 dae 不在 → 连续 3 轮就自动退回 | 那一档没有第二个人兜底, 不能留在断网状态 |

* **服务分开**: `/etc/init.d/zeroproxy-perf` (dae, procd) 与 mihomo 是两个服务 —— "谁在跑"
  必须能被单独开关。dae 那个 init 里还有一道防御: **mihomo 的服务还开着就不起 dae** (两个
  数据面同时跑, 现象是"时通时不通")。
* **心跳里的两个语义**: `actual` 与"谁在接管"都改成"这台机器现在有没有在提供代理"
  (`proxy_up`: mihomo 或 dae 任一个在跑), 而 mode/covered 认 dae (`ebpf` / `full`) —— 否则
  开了性能模式之后, 面板上会显示"已关闭", 而家里其实好好的。
* **总开关联动**: 面板把总开关关掉、或本机 `zeroproxy off`、或本机覆盖成 off —— 都会真的
  **退出性能模式** (只停 mihomo 等于什么都没关)。
* `caps` 新增 `perf_cap` / `perf` / `perf_why`; `zeroproxy perf status` 与 `doctor` 读同一份
  (doctor 的"在不在"直接用 `zp_perf_live`, 不另写一遍判据 —— 这个项目已经因为"两处判据"
  栽过)。`ZP_PERF=0` 可以整个关掉这一档。

#### 界面: 那块跑车仪表盘 (本机管理页)

入口在本机管理页 (`/cgi-bin/zeroproxy`, 或 zpcore 那个端口)。新的 `perf.js` (+ `index.html`
里那张卡) 画一块转速表: 半圆弧 + 刻度 + 数字 + 红灯区 + 一根会甩的针 + 五段进度 + 数码读数。

它的每一样东西都是真的:

* **转速 = 这台机器此刻 WAN 口的真实流量** (收+发字节数由 cgi / zpcore 给出, 前端算增量)。
  没有流量就贴怠速 (~0.7), 拿不到字节数就退回 0 —— 绝不假装在飙;
* **五段进度 = 切换真的走到哪一步** (取自 CLI 写进 `perf/progress` 的原话: 取内核 / 分流数据 /
  配置校验 / 切换 / 验证), 前端不猜, 也不编一个假百分比;
* **红灯区 + 出口 IP = 已经验证过的那个事实** (探针拿回来的出口地址就写在表盘下面);
* **点不动的时候表盘上写的是为什么** (内核 <5.17 / BTF 没补上 / `ZP_PERF=0`), 而不是给一个
  点了没反应的按钮。

四种状态各有各的画面: 未开启 (针贴 0, 按钮「启动引擎」) → 进入中 (针随进度上抬、五段依次
点亮、按钮禁用防连点) → 已开启 (针跟着真实流量走, 亮灯 + 报出口, 按钮变「熄火」) →
异常 (dae 不在: 针落回 0 并说明"正在自动退回")。动效只碰 `transform` / `opacity` (不触发
布局, 手机上不掉帧), 用临界阻尼弹簧让针"甩过去、稳下来", 并尊重
`prefers-reduced-motion`。**它跑在用户的手机/电脑上**, 路由器只负责把文件发下去。

#### 演练抓到并修掉的两处

* **验证顺序反了**: 原先的写法是"确认 mihomo 停了 **且** 出口通"。演练用一个"退出码永远是 0
  的 init 脚本"把前半句打成了恒真 —— 于是探针那一步永远走不到, 通的被误判成不通。改成
  **先探出口、再把 mihomo 当成需要排除的干扰项**: 探针才是证据, 而"mihomo 在不在"只是
  一个可能不可靠的判断 (真机上 `running` 子命令也有不支持的固件)。顺带把这层意思写清楚:
  mihomo 真的还在跑, 就不算换成功 (两个数据面同时在是坏状态)。
* **`ZP_PERF_DIR` 在 CLI 里没定义** (它只在 perf.sh 里有): 跨文件作用域那个老坑, 被既有断言
  (`test_heredoc_scripts_define_every_variable_they_use`) 当场抓住 —— CLI 里补上一行, 与
  `ZP_MIXED` / `ZP_API` 同一个理由。

#### 回归

* `pytest` 303 → **309 项**: 面板侧 dae 分发 (解包选取: 有 `dae` 选它 / 没有取最大的 / HTML
  拒绝)、dae 配置渲染 (语言成块 / 跳过 XHTTP 并写出来 / 面板直连 / `geo=0` 降级 / 凭据),
  `/c/perf/{arch}` 立刻回话而不是挂住, `/c/perf/geo/*` 白名单与"没有就说没有"; 客户端侧一条
  静态审计 (校验/验证/回退/看门狗/互斥/caps 字段/界面那两个入口)。
* `scripts/router_install_check.py` 135 → **149 项**: 新增一节, 用假 dae / 假 init / 假出口
  探针真跑一遍开关: 能开 → `perf=1 chosen=ebpf` + dae 在跑 + mihomo 停了 + 出口 IP 记下来,
  退出 → 回到原来那一档, **出口探针关掉之后自动退回** (原因里带上探针原话), 以及看门狗
  (dae 连续几轮不在 → 自动退回)。
* `scripts/router_ui_check.cjs` 51 → **62 项**: 真浏览器里点了一次那个按钮 —— 表盘刻度是脚本
  画的 (perf.js 真的加载了)、不可用态写清原因且按钮点不动、点击后进入"进入中"并禁用按钮、
  五段进度往前走、表针在动、生效后报出出口、五段全亮、按钮变「熄火」、**转速跟着模拟流量
  变化**、再点回到未开启。截图: `work/browser-check/router-ui-perf.png`。
* **仍然没有真机**: 这一轮同样没在真实路由器上跑过。dae 真的加载 eBPF、出口验证在真链路上的
  表现、以及回退之后的连通性, 都要等 25.12 那台机器到手再验 (真机验证时要盯的: `dae validate`
  能过、`dae run` 之后出口 IP 变了、`tc filter` 上真的有它的 eBPF、以及拔掉节点之后能不能
  自动退回标准模式)。在此之前, 这一档在真机上的表现按"未验证"对待 —— 界面与文档里都不说
  "已经跑通"。

### 8.79 v2.11.28 (客户端 v1.4.27): 升级之后点进去 **403** —— 那三件套以前是"直写重定向"

真机反馈: 路由器端升级之后, 打开 `http://192.168.8.1/cgi-bin/luci/admin/services/zeroproxy`
只有一句 **HTTP ERROR 403** (未获授权), 页面上没有半个字说明原因 —— 而它之前是好的。

#### 机制: 一次失败的请求就能把"打开管理页的钥匙"清成 0 字节

LuCI 那边一共三个小文件, 是"能不能打开这个页面"的全部:

| 文件 | 作用 | 坏了会怎样 |
|---|---|---|
| `/usr/share/rpcd/acl.d/luci-app-zeroproxy.json` | 声明我们的权限组 (菜单依赖它) | rpcd 读不出来 → **ACL 组不存在** → LuCI 的依赖检查不过 → **403** |
| `/usr/share/luci/menu.d/luci-app-zeroproxy.json` | 菜单项本身 | 菜单里看不到这一项 |
| `/www/luci-static/resources/view/zeroproxy/status.js` | 承载页 (iframe 把界面框进 LuCI) | 点进去是空白 |

而它们以前是这么写的:

```sh
http_get "$ZP_BASE/c/ui/acl.json" > /usr/share/rpcd/acl.d/luci-app-zeroproxy.json 2>/dev/null || true
```

**重定向会先把目标文件清空**, 而 `|| true` 把失败咽掉。于是只要有一次请求失败 —— 最典型的
是**面板正好在重启**(一键更新之后面板自己那一刻在换进程, nginx 回 502), 或者链路抖了一下 —
一份好端端的 ACL 就被换成 0 字节, 而安装过程"看起来一切正常"。三个文件都是这条写法, 所以
菜单与承载页也可能一起坏掉。这一轮的 403 就是这个形状: 症状在 LuCI, 根因在"写文件的方式"。

#### 改法

1. **原子写**: 下载到临时文件 → 验过 (非空 / JSON 得像个 JSON: 首字符 `{`) → `mv` 过去。
   取不到就**保留本机原来那一份**, 并说一句"面板没给出 X —— 保留本机已有的那份"。
   一句话: 一次失败的请求**不许毁掉一个能用的文件**。 (cgi 脚本那份也一样被修了 —— 同一条
   写法, 同样会把 `/www/cgi-bin/zeroproxy` 清空。)
2. **内置兜底**: 这三份一共几百字节、且很稳定 —— 让"点不点得开"依赖一次网络请求, 等于把它
   押在链路脸色上。所以 installer 里内置了同样内容的一份 (pytest 里有一条断言钉着它与
   `client/luci/` 下那三份**逐字节一致**, 免得两边漂移), 装机时还会在本机留一份
   (`/etc/zeroproxy/luci/`), 面板给不出就用它。
3. **`zeroproxy ui fix`**: 一条就地修好的命令 (面板能用就用面板最新的, 不能用就用本机兜底,
   然后 `rpcd reload` + 清 LuCI 的菜单索引缓存)。为什么必须是命令行: 这三件套坏掉时, 用户
   **什么都点不开** —— 能拿到的唯一入口就是 SSH, 不该逼他把安装命令再跑一遍。
4. **体检里单独报一项**: `zeroproxy doctor` 现在会写 `✓ LuCI 集成齐备` 或
   `✗ LuCI 集成缺了: 权限 —— 菜单里点「服务 → ZeroProxy」会报 403`, 并给出 `zeroproxy ui fix`。
   那个页面上看不到原因, 那就让体检替它说。

#### 回归 (这次是**照着事故现场**造的用例)

* `scripts/router_install_check.py` 149 → **158 项**: 新增一节把那次事故的反面钉住 ——
  ① 正常装机三件套从面板就位 (而且 `acl` 真的比占位的那份大, 不许"看起来在"就通过);
  ② 装机留了内置兜底, 且与仓库里那份逐字节一致; ③ **面板不可达时再装一次, 三件套一个字节
  都没被改**(这就是那次事故的反面), 并且明确说了"保留本机已有的那份"; ④ 把 ACL 清成 0 字节
  (= 事故现场) 后 `zeroproxy ui fix` 离线就能补回来; ⑤ 面板可达时从面板取回最新的一份;
  ⑥ 已经好的文件不会被"修"动 (幂等)。
* `pytest` 309 → **310 项**: 新增一条静态审计 —— 那种"直写重定向"的写法不许再出现,
  界面文件必须走原子落盘, 内置兜底必须与 `client/luci/` 一致, CLI 里必须有 `ui fix`。
* 顺手修掉一条既有断言的脆弱处: `test_install_ui_always_makes_a_token_and_prints_it` 原来用
  全文 `index()` 找"有没有 LuCI"那个判断来比顺序, 而这一轮 doctor 里也加了一处同样的判断,
  于是它指到了别处 —— 改成只在 `install_ui` 这一段里比 (它要钉的本来就是那一段内部的顺序)。

#### 附: 同一轮里还暴露了一个"用户看不见"的问题 —— 面板版本号没动

这一轮的改动**只抬了客户端版本** (1.4.26 → 1.4.27), 面板的 `__version__` 停在 2.11.27 ——
于是真机上出现了一个谁也说不清的状态: 面板**跑的是新代码** (客户端脚本、zpcore 制品、
perf.js 都在面板自己那份仓库副本里), 却报着旧版本号, 「检查更新」还说"已是最新",
用户完全无从判断"该不该点、点了有没有用"。

为什么非动不可: **客户端脚本本身也是面板分发的** —— 面板发 `/c/<配对码>` 与
`/c/install.sh` 时用的就是仓库里那份 `client/router-install.sh`。所以"改了 client/ 下的东西"
和"改了面板代码"是一回事, 面板版本必须跟着动。

这一轮把面板版本抬到 **2.11.28**, 并把这个规矩**变成一条会红的测试**: `README` 里最后两段
变更记录的"客户端版本"如果变了, 而"面板版本"没变, `pytest` 直接失败
(`test_readme_last_section_version_matches_the_panel_version`)。这类错误只有用户会碰到 ——
开发者本地怎么测都是好的。

### 8.80 v2.11.29 (客户端 v1.4.27): 点开面板链接"进不了初始化页" —— 第一跳的三处毛病

新装完的机器, 用户在浏览器里点开终端给出的那条链接, 得到的不是初始化页: 先是一页
「您的连接不是私密连接」, 之后又可能停在一页「无法访问此网站」; 运气差一点落在**登录页**
上 —— 而登录页对一个还没初始化的面板只会回 409「系统尚未初始化」, 用户既登不进去,
也回不到初始化页。三处毛病各修各的。

#### ① 第一跳走 80 端口明文 HTTP: 不再拿"证书警告页"当初始化页的门

引导阶段面板只有自签证书, 而终端打印的链接是 `https://<IP>:8899` —— 浏览器必然先拦一页
(实测就是那条 `NET::ERR_CERT_AUTHORITY_INVALID`)。而且 8899 还要用户自己去云安全组放行,
**80 却是 ACME 必须开着的端口**。所以引导期的初始化页现在同时挂在 80 上, 终端打印的主链接
也换成它:

```text
初始化页:  http://<IP>/?token=…        ← 打开就是初始化页, 没有证书警告
备用地址:  https://<IP>:8899/?token=…  ← 自签证书, 80 被占/被拦时用它
```

* 那份 80 的引导 server 用 `server_name $SERVER_IP;` 按 IP 精确匹配 —— **不用
  `default_server`**, 于是不必去动发行版自带的 default 站点, 也就不会撞上 nginx 的
  `duplicate default server` (那会让 `nginx -t` 直接不过)。ACME 路径仍然挂在 80 上。
* 面板一完成 setup, `apply` 会把整份引导配置覆盖掉 —— 那时 80 只剩 ACME 与跳转,
  **明文只存在于"还没有管理员账号"的引导期**。
* 初始化是在明文页面上做的, 而页面一被覆盖它的请求就全失效 (拿回的是伪装主页)。所以
  `/api/setup` 的回执里多一个 `secure_url`, 前端据此把人送到 HTTPS 入口 (域名面板就绪
  就跳域名, 否则回 IP 的 HTTPS 入口, 并说清那一次证书提示躲不掉)。这个字段只在
  **生产 + 从默认 HTTP 端口进来**时给 —— 本地 `dev.sh` / 回归脚本的面板自己就听在那个
  明文端口上, 不该被赶去没有人听的 https。

#### ② 第一次 `/api/status` 抖一下, 不再把人送进登录页

`boot()` 里连不上时的兜底只分"已登录 / 未登录"两支 (`sessionState()` 返回一个布尔值),
于是**未初始化**的面板只要第一个 `/api/status` 失败一次, 用户就被送进登录页 —— 而那里
永远登不进去 (409「系统尚未初始化」)。这正是"点开链接进不了初始化页"最直接的那条路。

改法: 重试时拿回**整个 status 对象** (`waitForStatus`), 再统一走一个 `routeByStatus()`
分流 —— `!configured` 一律回初始化页, 只有 `configured && !authenticated` 才是登录页。

#### ③ 刷新一次不再丢引导令牌

地址栏里的 `?token=` 一进页面就被抹掉 (一次性凭据不该长期留在历史 / 截图里, 这条保留),
可用户在引导页刷新是**常态**: 证书警告之后浏览器会重载一次, 用户自己也会按 F5。老代码
只认地址栏那一次, 于是刷新后只剩一句「请用带 ?token= 的链接打开本页」, 而那条链接在
终端里, 多半已经滚没了 —— 点「一键生成」还会拿到 403「引导令牌无效」。

现在令牌在进页面时同时记进**本标签页的 sessionStorage** (`lib/bootstrap.js`), 刷新读回来;
初始化成功 (服务端此刻已作废它) 之后才 `forgetToken()`。403 那次走的是 catch 分支, 不清。

#### 回归

* `scripts/browser_check.cjs` 157 → **159 项**: 新增一节 `[0] 第一跳` ——
  ① 用 Playwright 路由**故意让第一个 `/api/status` 失败一次**, 断言仍然落在初始化页而
  不是登录页; ② 带令牌打开后 `reload()`, 断言初始化页还在、且**没有**出现"请用带 ?token=
  的链接"那句提示。这一段单独开一个 page 跑, 免得它制造的失败请求把 `[4]` 的
  "无 console 错误 / 无失败请求"弄脏。(本地对照: 这两条在改动前分别是「进了登录页」与
  「出现了缺少令牌的提示」。)
* `pytest` 310 → **315 项**: ① `/api/setup` 从默认 HTTP 端口进来时给出 `secure_url`、
  从面板自己的 8899 端口进来时**不**给 (把开发验证挡在门外); ② 静态审计 `install.sh`
  的 80 端口引导块与两条链接; ③ 静态审计 `dashboard.js` 的 `routeByStatus` 分流, 并钉死
  "`const alive = await sessionState(8, 1500)` 这种只认布尔的写法不许回来"; ④ 静态审计
  令牌的驻留 (`lib/bootstrap.js` 用 sessionStorage, dashboard 记住, setup 成功后才清)。

### 8.81 v2.11.30 (客户端 v1.4.27): "执行面板生成的链接后, 没有任何反馈" —— 第一跳自己
把失败吞掉了

真机反馈 (OpenWrt 25.12): 在路由器上粘贴面板「客户端」页生成的那一行, 屏幕上**什么都没有**,
安装也没发生。没有报错、没有进度、连"失败"两个字都没有 —— 用户能拿到的唯一线索就是
"什么都没发生", 而那时他既不知道该重试还是该改配置。

#### 机制: 那一行把**所有**失败都变成了"空屏幕"

用户拿到的从来都是这一行:

```sh
wget -qO- https://<面板>:8899/c/<配对码> | sh
```

四个毛病叠在一起, 每一个都指向同一个现象:

| # | 毛病 | 在终端上长什么样 |
|---|---|---|
| ① | `-q` 把下载工具的输出**全部**吞掉 | 丢包 / 4xx / 证书错误 —— 一律一个字都没有 |
| ② | 只试一次 | 这条链路实测约四成 SYN 会被丢 (见 8.63 的真机记录); 安装脚本**内部**早几版就改成了"重试 5 次", 唯独第一跳一直是"一次不成就算了" |
| ③ | 校验证书, 且没有兜底 | 面板还在自签阶段 (用 IP 打开 / 证书还没签) 时, 这一跳**必然**失败 —— 脚本内部的 `TLS_OPTS` 回退管不到它 |
| ④ | `\| sh` 直接吃下载结果 | 面板的 4xx 正文被当成脚本喂进 shell (一堆语法错); 在 `-q` 下连这个都看不到 |

还有一条更容易漏的: `wget … | sh` 的退出码是 **`sh` 的** —— 拿到空输入时 `sh` 正常退出 (0),
于是"取不到脚本"这件事连自动化都看不出来。

#### 改法: 第一跳自己重试、带证书兜底、失败要说话

面板生成的那一行现在由 `routes._install_command()` 渲染 (面板与文档只有这一处, 不再手写),
它做四件事 —— 仍然是一行, 复制粘贴的体验没变:

* **认两个下载工具**: 先 `wget`, 没有就 `uclient-fetch` (OpenWrt 上 `wget` 这个名字就是
  uclient-fetch 提供的; 少数系统上只有它本身)。参数两边一样, 不猜。
* **重试 5 次, 且每一次都看得见**: 每轮先按正常方式取, 失败再带 `--no-check-certificate`
  取一次 (自签/证书还没签阶段的唯一出路, 与脚本内部的回退同一条规矩); 两次都不成就打一行
  `· 第 N 次没拿到 (网络抖了一下), 重试…` 再退避重试。等满 5 次打印
  `!! 取不到安装脚本 —— 面板不可达 / 域名解析不了 / 端口没开 / 证书不受信`, 并以**非 0** 退出。
* **只运行看起来像脚本的东西**: 正文必须以 `#!` 开头才交给 `sh`; 不是脚本就把面板给的原话
  前几行打出来 (这条同时挡住了"4xx 正文被当脚本执行")。
* **单次超时 `-T 20`**: 黑洞路由不会让用户对着不动的屏幕等十分钟。

#### 面板侧: 取不到脚本时, 下发的是**一份能跑的说明**

配对码无效/过期、面板还没初始化 —— 这两种情况以前回 `404/409` + 一句中文。问题是路由器那一跳
的下载工具**不保证会把 4xx 的正文写出来** (uclient-fetch 常常只回一句"失败"), 于是
"配对码过期"和"网线掉了"在终端里长得一模一样。现在这两种情况都下发一份 `#!/bin/sh` 的说明:
打印原因 (哪一步错了、下一步该做什么), 以 2 退出。**老的 `wget -qO- <url> | sh` 也照样看得见
这句话** —— 用户笔记里那种旧命令不会再无声无息。

顺手两处: 面板「客户端」页那条**固定的更新命令**改成由同一个渲染函数给出 (界面里手写一份,
改了命令就会漂移); 命令框从"横向滚动"改成按字符换行 (一行但很长, 以前只能看到开头一段)。

#### 回归

* `scripts/router_install_check.py` 158 → **166 项**: 新增 `[17] 第一跳` 一节 —— 真的用
  `sh` 跑面板生成的那一行, 前面顶着一个 **uclient-fetch 的替身** (`-q` 就什么都不说、
  默认校验证书、可配置"前 N 次丢包"):
  ① 丢包两次后新命令自己重试成功, 而**旧写法一个字都不输出** (真机反馈的那个形状, 现在就
     钉在测试里); ② 自签证书的靶子上新命令走 `--no-check-certificate` 装完, 旧写法同样是
     一片空白; ③ 面板整个不可达时说清是哪一类并以非 0 退出; ④ 用过的配对码, 终端里读得到
     面板的原话与下一步; ⑤ 命令仍然是一行, 且不再把面板正文直接喂给 `sh`。
* `pytest` 310 → **316 项**: 生成命令的形状 (带重试/证书兜底/只跑脚本/不是 `-qO-` 管道),
  以及"取不到脚本时下发的是能跑的说明" (真的用 `sh` 跑一遍, 断言退出码与那句话)。
* `scripts/clients_check.cjs`: 「生成安装命令」那条断言改成钉新形状。

#### 这一轮同样没有真机

25.12 那台机器不在手边, 结论来自上面的替身演练与真实 `sh`。下次在真机上要验收的就是这条路径:
在路由器上执行面板给的那一行, 应当看到 `==> 检查环境` 起头的正常流程; 拿一条**已经用过**的
配对码再跑一次, 应当看到面板写的那句"回面板重新生成安装命令"而不是空屏幕。

### 8.82 v2.11.31 (客户端 v1.4.27): 那一行被我写成了 570 字符 —— 界面上就是一堵 shell 墙

8.81 把第一跳修对了 (重试 + 证书兜底 + 活到能说话), 但**忘了那一行是给人看的**: 它会被
原样渲染在面板「客户端」页的代码框里。上线后用户截图反馈 —— 命令那一块铺满了小半屏, 那条
"固定的更新命令"更是直接铺成了正文里的一长串 shell, 看起来就像界面坏了。

这是我的错, 而且是个值得记下来的错: **同一个字符串有两个读者** —— shell 要执行它, 人要读它。
我只按前者优化, 于是把四件事 (重试、证书兜底、正文校验、失败摘要) 全塞进同一行, 每一件都
对, 加起来就不是给屏幕看的东西了。

#### 改法: 命令收回 150~190 字符, 判断挪回面板

```sh
(f=/tmp/zp-install.sh;for i in 1 2 3 4 5;do wget -T 20 -O "$f" "https://<面板>:8899/c/<配对码>"&&exec sh "$f";sleep 2;done;exit 1)
```

留下的是**最常用的三件**, 每一件都对应真机上真发生过的故障:

* **5 次重试** (8.63: 这条链路约四成 SYN 会被丢) —— 只试一次等于四分之一的安装白跑;
* **`&& exec sh`**: 只有**取到了**才执行。旧写法 `| sh` 会把空正文喂进去, 还把退出码变成
  sh 的 (空输入时是 0) —— "执行失败"却无人知晓, 就是这么来的;
* **不打 `-q`**: 少了它, 下载工具自己会把原话说出来 (`Connection error` / `SSL error` /
  `Download failed`), 终端的最后一行不再是空白。

挪走的那些各自有了更合适的地方:

* **证书校验**改成**面板按自己的状态决定** (`routes._panel_tls_skip_verify`): 域名面板 +
  Let's Encrypt 才校验证书; 自签阶段 (引导期) 与用 IP 打开的面板 (那台 nginx 的 8899
  default_server 就是自签证书) 直接带 `--no-check-certificate`。用户不必理解"什么时候该加 -k"。
* **正文校验**不再需要: 面板对自己的错误路径一律下发**能跑的说明脚本** (见 8.81), 而 `&&`
  保证只运行一次成功取回的东西 —— 两者合起来已经覆盖了旧 `head -c2 | grep '#!'` 要挡的事。
* **失败摘要**交给下载工具自己说 (它比我更清楚那是 DNS、证书, 还是根本连不上)。

界面那一侧一起收拾:

* 那条**固定的更新命令**不再铺成正文 —— 它现在和安装命令一样是代码框 + 「复制」按钮
  (字符串仍然只有一处渲染, 界面里不手写);
* 代码框按字符换行 (8.81 那一版就是被这个框的 `nowrap` 衬托成了一堵墙);
* 安装卡片的说明改成"自带 5 次重试", 并说清失败时是**下载工具**在报原因。

#### 回归

* `scripts/router_install_check.py` **167 项**: `[17] 第一跳` 的替身现在按真机行为**说话**
  (不带 `-q` 时把 `Connection error` 打出来), 于是"丢包那两次屏幕上有没有字"变成可断言的
  东西; 另加一条**长度闸门** (命令必须 < 220 字符) —— 上面那个错误要是再来一次, 这里就会红。
* `pytest` 316 → **317 项**: 命令形状 (一行 / < 220 字符 / 有重试 / `&&exec sh` / 非 0 退出 /
  不含 `-q`) + `_panel_tls_skip_verify` 的三种状态 (域名+LE / 自签 / 用 IP 打开)。
* `scripts/clients_check.cjs` 26 → **29 项**: 更新命令必须在代码框里、够短、带复制按钮 ——
  就是这次截图上坏掉的那两处。

### 8.83 v2.11.32 (客户端 v1.4.28): 性能模式在真机上第一次跑通 —— 卡住它的是**配置本身**两处

8.78 把性能模式做完了, 但从头到尾**没有真机**: 那一节的末尾自己写着"要等 25.12 那台机器到手
再验"。GL-MT3600BE (OpenWrt 25.12.5 · 内核 6.12.94 · BTF 已由 8.77 自动补上) 到手之后点下
那个按钮, 界面上留下的还是一句 **"上次的结论: 准备阶段失败 (见上)"** —— 而那个"上"只在终端
的滚动里, 在手机上等于什么都没说。

把设备上的现场翻出来 (`perf progress` 那几行就是准备阶段的原话):

```
permissions 0644 for '/etc/zeroproxy/perf/dae.dae' are too open; requires the file is
NOT writable by the same group and NOT accessible by others; suggest 0640 or 0600
配置校验失败: permissions 0644 for '/etc/zeroproxy/perf/dae.dae' are too open; …
```

#### 一、配置文件的重权限: 0644 在 dae 那里是**错误**, 不是讲究

dae 的配置合并器读完文件先看权限 (`config/config_merger.go`):

```go
if fi.Mode()&0037 > 0 {
    return fmt.Errorf("permissions %04o for '%v' are too open; … suggest 0640 or 0600", …)
}
```

而 `zp_perf_get` 是用 `curl -o` 落的盘: 新建文件的权限**跟着 umask 走** —— 固件默认 022,
于是它永远是 0644, `dae validate` 的第一句话就是上面那句。整条链路里唯一一处没管权限的地方
恰好在这里 (凭据那几份一直有 `umask 077` + `chmod 600`)。

改法两条一起做: 取的这一步放进子 shell 里 `umask 077` (不动调用方的 umask), 落盘之后再
`chmod 600` 一次 —— 后者管的是"上一版留下的那份 0644"这种存量。

#### 二、node 段的键: dae 只认**裸标识符**

第二处错了更久, 只是被权限那一步挡在后面 —— 权限一过, `dae validate` 立刻回:

```
line 17:19  'vless-reality': 'vless://f0faa9d4-…'
                       ^: mismatched input ':' expecting '}'
```

面板渲染的一直是 `'<节点 id>': '<分享链接>'` —— 值用引号是对的, **键不行**: dae 的语法里
键是裸标识符, 带引号的键不是"引号包起来的键", 而是一个语法错误。上游 `example.dae` 里
`node1: 'vless://LINK'` 就是这么写的, 而这一版之前我们照 YAML 的习惯给它加了引号。

对真解析器实测了一遍边界 (dae v2.1.1 的 ANTLR 语法): 首字符不能是数字或 `-`, 不能有 `:`
与非 ASCII; 中段允许 `_ . / + @ # % -`。节点 id 是我们自己生成的 (vless-reality /
chain-<8 位 hex>), 本来就合规 —— 但面板这一侧还是加了一层净化 (`dae_config._ident`):
不合法的字符换成 `_`, 首字符不合法就前置 `n`, 净完撞名再补序号。**理由不是现在, 是以后**:
少一个节点是静默的, 而配置起不来是看得见的 —— 下次加节点时不该再赌一次。

#### 三、那句"见上"换成真原因

失败原因原本只活在终端的滚动里, 而界面那格写的是"准备阶段失败 (见上)"。现在准备的输出被
收下来、原样打给终端, 同时取其中**最后一条非进度行**(也就是失败路径用来收尾的那句人话:
`取 dae 失败` / `配置校验失败: …`)写进 `perf/why` 与 caps —— 界面、CLI、面板看到的是同一句。

#### 四、这一次是真的在真机上验的

两处修完, 配置这一侧用**上游的真代码**过了一遍 (从 dae v2.1.1 的源码在本机编出的离线校验器):
它自己的 merger (含那条权限闸门) → 解析 → 四个规则优化器 (用面板发下去的那两份 v2ray 格式
分流数据真展开 geosite/geoip) → `Lower` (注册的是与 `dae run` 同一批函数解析器, 外加 domain
键名只认四个那一关) → 出口名解析 → DNS 路由校验 —— 三个模板 × 有/无分流数据 **6 种组合全过**;
净身函数拿 3 342 个对抗性键名 (含 `:`、引号、非 ASCII、前导数字、空串)扫过一遍, 0 个不合法。

「性能模式在真机上第一次真的能开」这件事本身, 剩下的最后一段 (dae 加载 eBPF、出口真的换成
节点 IP、以及拔掉节点之后的回退) 由这台机器继续验 —— 而这次卡住它的两处, 现在被钉进了回归:

* `scripts/router_install_check.py` **167 → 170 项**: `[15]` 那个假 dae **不再无条件 exit 0**
  (一个总是说 OK 的替身会让这两类事故永远绿着) —— 它现在照真机复刻同样两条硬规矩
  (0644 拒 / node 键带引号拒), 并且先自证一次 (0644 必须被拒、0600 必须过); 于是
  "配置落盘是 0600"与"准备失败时界面拿到的是真原因"变成可断言的东西。
* `pytest` **317 → 318 项**: `node` 段的键逐个按裸标识符校验 (带引号即红), 外加一条对
  净身函数的对抗性用例 (含撞名要各自区分开)。

### 8.84 v2.11.33 (客户端 v1.4.29): 权限与配置都过了, 卡在**切换** —— 拦下它的是"mihomo 还在跑"

8.83 之后面板与本机都升到位 (面板 v2.11.32 / 客户端 v1.4.28), 再点一次「启动引擎」:
`dae validate` 这次**过了** (配置本身没问题了), dae 也起来了 —— 然后出口验证判了失败,
自动退回标准模式 (家里没断, 看门狗与回退那两条规矩照常生效)。界面上留下的仍然是一句
"上次的结论: 准备阶段失败 (见上)"。

#### 先把"上一次的结论"这句假话拆掉

那句是**上一次**的旧结论: `perf_why` 这份文件只在进入路径里被改写, 退回路径只写了 `caps`
(`zp_perf_leave`), 而界面这张卡片读的是前者。于是"退回时的原因"永远进不到界面上 —— 用户看到的
是上一次失败的原因, 却以为它就是这一次的。改法: 退回时一并写 `perf/why`。

#### 现场那句原话的形状, 出卖了真正的关卡

退回来的原因里**没有**"探针说: …"那一段。而出口探针只在**失败**时写 `probe_err`, 成功时反而
把它删掉 —— 也就是说: 那一次探针**是通的**, 拦下这次切换的是下一句判据 ——
`mihomo 还在跑 —— 两个数据面同时在, 不能算换成功`。

这条判据本身是对的 (那一档下 mihomo 必须真的停着, 否则"通的"可能是它挣来的, 不能算数),
但它依赖的前提有两个都可能在真机上塌掉:

1. **`/etc/init.d/zeroproxy running` 不可靠**。它一旦"永远为真", 每次都会被判成"两个数据面
   同时在" —— 这一档就**永远进不去**, 而且报出来的原因是错的 (`dae` 那边用的判据一直是
   **进程**, mihomo 这边却是服务状态)。
2. **stop 与进程退出之间有一拍**。`stop` 只是让 procd 发信号, `tun` 设备与它加的路由是
   mihomo 自己**在退出路径里**收的 —— 这一拍没等完就开始验证, 就会被判成"它还在"。
3. 还有一条更隐蔽的: agent **每 15 秒**一轮心跳, 而"mihomo 已停、dae 还没起来"有一小段
   空档, 那个空档里 `proxy_up` 是假 —— agent 撞上就会替用户把标准模式**拉回来**, 于是
   两个数据面同时在, 出口验证必然失败。

三条一起修, 都是把判据与动作按证据收干净:

* **mihomo 在不在以进程为准** (`pidof mihomo` → `pgrep -f <内核路径>`; 服务状态只留给
  "两者都没有"的固件)。理由与 dae 那边统一: 现场是进程, 不是我们下过的命令。
* **停完再看一眼进程**真的走了没有; 没走就再送一次 `TERM` (最多 5 秒)。**不用 `-9`**:
  tun 设备与它加的路由是 mihomo 在退出路径里收的, 硬杀容易留下一条指向已消失设备的黑洞路由,
  那比"多等两秒"危险得多。
* **切换期间 agent 不许替用户把标准模式拉回来** (`perf_intending`): 那几秒该等它 —— dae 真挂了
  有看门狗在 45 秒内退回来, 退回来之后 agent 自然再接管。
* 顺带把"这一种失败"与"流量出不去"**分开说**: 前者拦下它的是标准模式 (探针那天是通的),
  后者才是节点/DNS。含混的一句话会把人带去查错地方 —— 这次就是。
* 失败原因里带上 **dae 日志的原话**(优先 `level=error|warning` 那一行, 没有就取最后一行) ——
  用户不必再去 `tail` 一个文件。

#### 回归

* `scripts/router_install_check.py` **170 → 176 项**: `[15]` 那一节现在有六条新判据 ——
  退回时写的是**这一次**的原因 (界面读的那份文件)、原因里带 dae 日志原话、"停不掉的标准模式"
  判得出来且说清是它、它先真的补送过 TERM、**agent 不会在性能模式期间拉起 mihomo**、
  以及不在性能模式时 agent 照旧按面板要求启动内核。替身也按真机行为说话: 那个"停不掉的
  mihomo"是一个**真进程**(直接跑 `perf/mihomo` 那个脚本, `pgrep -f` 看得见), dae 会往
  `dae.log` 里写一行 `level=error` (真 dae 就是这么说话的)。
* `pytest` 318 项 (同一处用例里加了四条断言: 进程判据 / TERM 补送 / 两种失败分开说 /
  dae 日志入原因 / agent 的 `perf_intending`)。

### 8.85 v2.11.34 (客户端 v1.4.30): 性能模式**其实开起来了** —— 是界面在撒谎, 而探针把直连当成了成功

8.84 之后面板升到 v2.11.33 / 客户端 v1.4.29, 真机日志第一次出现了这一行:

```
Sat Oct 10 09:34:51 2026 user.notice zeroproxy-perf: 性能模式开启, 出口 240e:3b2:3230:b570:a83b:5bff:fe36:729c
```

也就是**切换走完了**。但用户看到的是「全屋代理: 关 / 内核已停止 — 全屋按普通方式上网 /
性能模式: 异常 — dae 不在, 正在自动退回标准模式」, 于是判断"还是无法正常使用"。

#### 一、界面真的在撒谎, 而且只在一个入口上撒

设备上的现场是: `mode=ebpf` (dae 进程在)、`perf.state=on`、dae 注册过的出口也在 —— 从同一台
路由器取一次局域网出口, 走的是节点 (香港)。也就是说**代理一直在正常工作**。

问题出在 `perf.live` 这一个字段上: 界面的 `perfOn = perf.state === 'on' && perf.live === '1'`
—— 少了它, 卡片就是"内核已停止"、总开关就是"关"、表盘就是"异常/正在回退"。而**80 端口那条
cgi 的 status 里没有 `live`** (8399 的 zpcore 有: 同一个页面换个端口打开就是对的)。
`serve.go` 里那行注释写着"字段名与 cgi 里那一份**必须一样**" —— 这条契约漏了一次,
而它漏出来的正好是最容易让人误判"坏了"的三句话。

改法: cgi 补 `live`, 判据与 `perf.sh` 一致 (先看进程, 服务状态只作兜底)。

顺带堵一个**真陷阱**: 总开关显示"关"是在骗人, 而用户照着它点一下「打开」, 走的是 CLI 的
`on` —— 那会把 mihomo 也拉起来, 于是两个数据面同时在抢包 (这一档最坏的形状)。现在
`on` 在性能模式在用时不碰 mihomo, 只回一句"性能模式已经在用 (出口 …)"; dae 真不在了才
退回标准模式再开。

#### 二、探针把"直连"记成了成功 —— 那个出口是本机自己的地址

`240e:…:a83b:5bff:fe36:729c` 是**本机 WAN 上的 IPv6 地址** (240e 是中国电信, 中间那串
`…ff:fe…` 是 EUA-64 的痕迹)。原因是两层叠加:

* `curl` 默认优先 IPv6, 而**这台机器上路由器自身的 v6 出口没被 dae 接管** (局域网设备的 v6
  是走 dae 的 —— 那条路正常), 于是探针"通"着直连也拿到了一个能解析的 `ip=` 行;
* 判据只要求"能解析出一个出口", 没问"这个出口是不是我们自己"。

结果就是一个假成功连出口一起写进了 `caps`。改法两条: 探针**只探 v4** (`curl -4` —— 走的
是与局域网设备同一条被接管的路径, 答案才有意义), 并且**出口等于本机 WAN 上的地址就判失败**,
原话写进原因: `出口是本机自己的地址 (…) —— 这条流量没走代理`。

#### 三、两处 DNS 卫生

* 进出这一档时解析路径整个换掉 (dnsmasq ⇄ dae), 但**只有 mihomo 那条路会刷 dnsmasq** ——
  现在进出都刷。真机上就有一个域名在新路径下仍被发着旧答案 (表现: "这个站打不开, 别的都正常")。
* dae 的 DNS 显式关掉 stale 缓存 (`optimistic_cache: false`): 上游只要有一次被污染 (或那条
  查询走了直连), 那个坏答案就会在 stale 窗口里继续发给所有人。

#### 回归

* `scripts/router_install_check.py` **176 → 180 项**: 出口等于本机 WAN 地址时不算通 (替身用
  一个假的 `ip` 报出与探针相同的地址)、cgi 的 status 必须带 `perf.live` (直接跑仓库里那份
  cgi, 路径换到本机)、性能模式下总开关 `on` 不碰 mihomo、以及 dae 不在时它照旧先退回再开。
* `pytest` **318 → 320 项**: `perf.live` 在两个入口的字段表里必须都在 (这条契约从此有测试),
  以及 dae 的配置里不许吃 stale DNS 缓存。

#### 还没验完的

**路由器自身的 IPv6 出口没有走代理** (局域网设备的 v4/v6 都走)。dae 的 `wan_interface: auto`
在这台固件上是否没接上, 还是 v6 那条路压根没被 tc 钩住 —— 要等下一次真机验证才能定论,
在那之前这一条如实记在 analysis.md §16。

### 8.86 v2.11.35 (客户端 v1.4.31): 那块表盘重做 —— 它在**说谎**, 而且不好看

开启之后用户一眼看出"显示有问题", 顺带一句"而且这个仪表盘一点都不好看"。两条都成立, 而且
第一条是硬的 —— 那块表盘三处都在编:

* **指针的旋转方向算反了**。弧画在上半圈, 而 `rotate(180 - p*180)` 让一根"指向右"的线
  顺时针转, 于是针从**下半圈**扫过去: 0.7 的针掉到 0 刻度线下面, 3.5 的针笔直朝下 ——
  真机截图里就是这个样子。正确的映射是 `p*180 - 180` (西 → 北 → 东)。
* **大数是编出来的单位**。盘面正中间写 `RPM ×1000`, 而真实速率 (`当前 22 KB/s`) 挤在下面一行
  小字里 —— 读数与它要表达的事实之间隔了一层假单位。
* **开着的时候整条弧永远填满** (`setArc(1)`), 看着像"进度条走完了"; 那五段也一样: 它本来的
  含义是"切换走到第几步", 生效后却一直亮着五条。

#### 重做: 一个视觉一个含义

* **弧 = 当前 WAN 速率占上限的比例**, 值点 = 当前值, 两者由**同一个 p** 画出来 (第一版是指针
  与弧各算各的, 于是"点在哪"和"弧到哪"可以互相打架 —— 现在这一类 bug 从结构上没了);
* **读数 = 真实速率 + 真实单位** (小于 1 MB/s 用 KB/s, 否则 MB/s; 都按 1024 算),
  字号最大、位置最正 —— 它就该是这块表的主角;
* **刻度不写数字**: 半圈 9 根, 5 根长的。数字留给中间那个真读数 (第一版把 0/2/4/6/8 铺在盘面上,
  反而把真读数挤成了脚注);
* **五段只在切换时出现** (取自 CLI 写下的进度原话), 生效后收起; 而且**切换中不编速度** ——
  那一档一个包都还没从节点过, 读数照旧是真实的 0 (第一版让指针按进度乱走, 看着像在飙);
* 配色从"蓝→青→绿"换成本项目自己的 `--accent → --boost`, 去掉那截突兀的红弧; 值点带一圈白环
  (深浅色主题里都看得清)。

#### 顺带: 那个"出口"也是假的

用户看到的是 `出口 219.133.176.186` —— 那是他**自己宽带的地址**, 不是节点。原因在 8.85 记过
(路由器自身发出的流量没被 dae 接管, 而探针是从路由器自己发的), 但当时的判据只认"WAN 接口上
的地址", 碰上运营商那层 NAT 就漏了。现在面板在心跳回包里捎上**它看到的那台设备的公网地址**
(那条心跳走直连, 所以这个值就是本机出口): 探针出口与它相等时, 卡片如实写
`出口 219.133.176.186 (本机)` 并给出橙字警告"探针走的是本机出口: 路由器自身的流量没走代理
(局域网设备不受影响)" —— 不再把本机地址冒充成节点出口。

#### 回归

* `pytest` **320 → 322 项**: 表盘只许说真话 (读数用真实单位 / 弧与值点同一个 p / 刻度不写数字 /
  切换中不编速度 / 五段只在切换时出现 / 出口等于本机地址要标出来), 以及面板心跳回包里必须有 `ip`。
* `scripts/router_install_check.py` **180/180** 不变 (客户端这一侧只加了 `wan_ip` 的读写与
  cgi 的一个字段)。
* `scripts/router_ui_check.cjs` 的断言按新契约改过 (刻度 9 根 5 长 / 无数字 / 切换中读数为 0 /
  生效后五段收起 / 出口等于本机地址时的 (本机) 与警告) —— 但**这台开发机上没有 playwright,
  这一节没能在这里跑**, 只做了静态更新; 下一次在有浏览器的地方跑时要留意它。

### 8.87 v2.11.36 (客户端 v1.4.32): 性能模式**开着**的时候重跑安装命令 —— 那句"要补内核模块/换固件"是误诊

用户在性能模式正开着的时候又跑了一次安装命令 (= 升级客户端), 屏幕上出现的是:

```
! TUN / tproxy / iptables REDIRECT 三条路都没探通 —— 全屋透明代理这次不会生效
透明代理未生效 —— 这台设备上 TUN / tproxy / iptables REDIRECT 都用不了
  下一步任选一条: 1) 补内核模块 … 2) 换成带 TUN / nftables 支持的固件 …
  模式     未生效 (只有本机代理端口可用)
  覆盖     全屋设备 + 路由器自身
```

**这台设备其实是好的** —— 同一个屏幕上还写着"性能模式在用 (内核态 eBPF / dae)", 而现场是
`mode=ebpf`、局域网出口实测走的是节点。误诊的来路有三处, 全是"性能模式这一档没被认出来":

1. `case "$DATAPATH"` 里**没有 `ebpf` 那一支** → 性能模式正常工作时反而落进"三条路都没探通"
   那个分支 (而它的建议是"补内核模块 / 换固件" —— 会把人送去刷固件);
2. `verify()` 在性能模式分支里**提前 return, 没设 `ACTIVE_MODE`** → 摘要与「模式」那一行都读它,
   于是"现场验过的数据面"被当成"未生效";
3. 那三条探测本身是**在 dae 正接管的时候**做的: 探到的是"daemon 占着这台机器", 不是这台机器的
   底子 —— 而结论会被写进 `caps`。真机上这一跑把 `tun` / `nft` / `tproxy` / `redirect`
   的能力位全冲成 0, 于是"哪天熄火回标准模式"时没人知道该走哪一级。

三处一起改: `case` 与摘要的「模式」行都补 `ebpf` 那一支 (说清"标准模式那三级的判定要等熄火
之后再跑才准"); `verify()` 在那一档设 `ACTIVE_MODE="ebpf"`; 探测结论**不采信**, 回填 `caps`
里空机探测过的能力位 (并明说这件事)。顺带: 装机输出里那个"出口"也照 8.86 的口径标
`(本机)` 并说明"路由器自身的流量没走代理, 局域网设备不受影响"。

回归: `scripts/router_install_check.py` **180 → 182 项** (在 [15] 末尾摆了"性能模式正在用 +
空机探过的 caps"这个现场, 断言这次重跑不再误诊、且 `caps` 的能力位与 `chosen` 都还在);
`pytest` **322 → 323 项** (同一件事的静态判据: 两处 `ebpf` 分支 / `ACTIVE_MODE` / 探测不采信)。

---

### 8.88 v2.11.37 (客户端 v1.4.33): 性能模式**开着**的时候 `zeroproxy status` 报"未生效" —— 同一条现场判据被抄了四遍, 抄漂了

这一版没有新功能, 修的是**一处已经存在的、违反"永不撒谎"的缺陷**: 在性能模式 (eBPF / dae)
正接管着的时候, 用户 SSH 进来敲的第一条排障命令说的是反话:

```
内核:  已停止
模式:  未生效 (只有本机代理端口可用)      ← 家里正由 dae 在分流
```

来路不是某一个 bug, 是**同一个事实被四处各算了一遍**: "现在哪一级真的在接管"这个判断, 在
安装脚本 (`datapath_live`)、控制 agent 的心跳 (`actual_covered`)、运维 CLI (`status` 的
`if/elif` 与 `doctor`)、本地界面 (`zpcore` 的 `liveMode`) 里各写了一份。它们靠注释里的
"三处必须一致"维持 —— 而**判据本身会分叉**: eBPF 那一档下 mihomo 是停的, `zp-tun` / `nft`
表 / `iptables` 链一个都不存在, 所以任何"只看这三样"的副本都会报"未生效"。darwin 上这次
就抓到了两个这样的副本: CLI 的 `status` 与 `doctor`。心跳与界面那两份因为查了 dae, 反而是对的
—— 于是同一个屏幕上, 面板说"已连接", 命令行说"未生效"。

改法是把判据**收成一个文件**: 安装脚本落一份 `/etc/zeroproxy/live.sh` (只有三个函数:
`zp_live_mode` / `zp_live_covered` / `zp_level_live`, 判据一律是现场 —— dae 进程在不在、
`zp-tun` 在不在、nft 表 / iptables 链在不在), 四个消费者全部 `source` 它, 谁都不许再抄一遍。
eBPF 那一档的"dae 在不在"复用性能模式自己那份判定 (`perf.sh` 的 `zp_perf_live`: 进程优先、
服务兜底), 用**子 shell** source 以免污染调用方 (agent.sh 自己也定义了 `log()`)。

顺带两处同源的问题一起收口:

1. **心跳报的 `mode` 改成现场**。以前它取自 `caps` 里的意图 (`chosen`), 而同一帧里的
   `covered` 取自现场 —— `chosen=redirect` 而现场其实是 tproxy (残留规则) 时, 面板上会画出
   "iptables REDIRECT · 全屋 (路由器自身除外)" 这种自相矛盾的一格。现在两者同源, 面板上的
   「模式」与「覆盖」永远是一台机器、一个时刻说的话。面板要"该渲染哪份配置"时仍单独问
   `datapath_flag` (那才是意图) —— 意图与现场是两件事, 只是不该混在同一格里。
2. **`doctor` 不再以"mihomo 在不在"为门槛**。它以前把整个"现场 vs 意图"的判定套在
   `if running = yes` 里, 于是性能模式 (mihomo 停着) 时整段被跳过 —— 报的比它该报的少。

回归: `scripts/router_install_check.py` **182 → 186 项** (live.sh 落盘 + `sh -n`; 以及 [15]
里新增的两条: 性能模式在跑时 `status` / `doctor` 与界面说同一套话 —— 一个不存在 dae 的机器上
它们必须仍报"未接管")。演练里为此补了一处**保真度**修正: macOS 自带的 `/etc/rc.common` 会让
"带 procd shebang 的 init 脚本"执行后一律退出 0, 于是 `zeroproxy-perf running` 在没有 dae 的
机器上也为真 —— 演练本就用一份自己的假服务绕开它 (见 [15]), 现在把这份假服务默认补到每个
演练根上 ("没有 dae"), 由 [15] 覆盖成它会自己起 dae 的那一份。`pytest` **323 → 324 项**
(一条结构判据: 判据在单独的文件里、四个消费者都从它取 —— 否则下次加一级数据面又会有人漏改)。

---

### 8.89 v2.11.38 (客户端 v1.4.34): 运行时装机件从这里搬出去 —— 5000 行的安装脚本缩回 3000 行

这一版动的是**结构**, 不改任何行为: 把安装脚本里那些 heredoc 搬成仓库里版本化的文件。

那几段 heredoc 生成的是路由器上真正干活的东西 —— `live.sh`、`tproxy.nft`、数据面脚本
(`redirect.sh` / `tunfw.sh` / `perf.sh`)、控制 `agent.sh`、运维 `cli`、三个 init 脚本。
它们有两个共同的问题, 而且是同一个根:

1. **改不动、也测不了**。它们只以字符串的形式活在安装脚本里, 唯一的验证方式是把整条安装命令
   跑一遍再看落盘结果 —— 没法单独 `shellcheck`, 也没法给其中一个写单测;
2. **安装脚本长成一个 5578 行的单体**。设计文档一开始就写着"引导层越小越好", 而它自己成了
   这个系统里最大的一处风险面。

现在它们住在 `client/runtime/`, 随面板分发 (新端点 `GET /c/rt/<name>`, 与 `/c/ui`、`/c/bin`、
`/c/geo` 同一性质: 匿名可达、名字走白名单、不含任何凭据); 安装脚本只做三件事 —— 取回来、
替两个占位符 (`__ZP_CLIENT_VERSION__` 与机器相关的 `__ZP_LANIF__`)、原子落盘
(`install_runtime` / `runtime_put`)。**取不到时保留本机已有的那一份**, 本机也没有 (首次安装)
才报错 —— 8.79 那条"一次失败的请求不许毁掉能用的文件"照旧。默认路径与内容一个字节都没变,
净效果是 `router-install.sh` **5578 → 3040 行**, 而那十几个文件从此各自可读、可测。

一处**演练保真度**的修正值得记下来, 因为它差点让这一版看起来是坏的: 演练一直靠
`patch_for_local_run` 把安装脚本里的 `/etc/zeroproxy` 换成临时根目录 (整套东西才能装进
`mktemp -d` 里跑)。装机件搬出去之后, 它改不到那些文件了 —— 面板从仓库里原样发出去, 落到
临时根里的 `agent.sh` 还指向真实的 `/etc/zeroproxy`, 于是 `mkdir: /etc/zeroproxy: Permission
denied`。修法是让演练**自己**产出一份"路径已改写"的装机件副本: 面板读 `ZP_RUNTIME_DIR`
(与 `ZP_AGENT_DIR` 同一个用法), 每次装机前 `stage_runtime()` 按那一次的根目录重写一遍
(与 `patch_for_local_run` 同一套替换, 含 LuCI 三件套的落盘路径)。生产代码里因此没有一个
字符是为了演练而写的 —— 装机件写的就是它该写的路径。

回归: `scripts/router_install_check.py` **186 → 188 项** (两条新断言: `/c/rt/<name>` 分发装机件、
名字走白名单; 装机件同时进了"生成 + `sh -n`"的清单); `pytest` **324 → 325 项** (端点的契约:
每个装机件都取得到、版本占位符已替掉、未登记的名字 404、面板发出去的就是仓库里那一份)。
真机上要回看的只有一件事: **升级后重跑一次安装命令**, 看到 `==> 落运行时装机件` 那一行正常过去。

---

### 8.90 v2.11.39 (客户端 v1.4.34): 四个"现场"入口的一致性矩阵 —— 再也没法悄悄漂移

8.88 把"现在哪一级真的在接管"收成了一份判据 (`live.sh`), 但那份收束**当时只被两处钉住**:
性能模式下的 `status` / `doctor`。这一版把它变成一张**矩阵**, 于是漂移不会再有机会。

同一台机器上, "现场"有四个入口在回答同一个问题 —— 运维 CLI 的 `status` 与 `doctor`、本地
界面 (`zpcore`) 的 `status`、以及 agent 心跳交给面板的 `mode`/`covered`。以前它们各算一遍,
真机上的漂移正是从"某一档下某一个入口没跟上"开始的。现在: **四档 mihomo 数据面
(`tun` / `tproxy` / `redirect` / 未接管) 各跑一遍, 四个入口必须报同一档**, 覆盖范围
(`full` / `lan` / `lan_tcp` / `none`) 也必须一致。

演练里的做法值得记一笔 (它让这一节既真又便宜): 一组假工具 (`ip` / `nft` / `iptables` /
`pidof`) 按**一个状态文件**说话 —— 改那个文件就等于"现场换成了另一档", 所以四档只起一次
`zpcore`、装一次机器, 而不是四套环境。每档都把 `caps` 与现场摆成一致 (doctor 那句
"现场一致"读的就是它们), 于是矩阵断言的是四个入口**彼此**一致, 不是它们各自对不对 ——
后者是别的用例在管的。

回归: `scripts/router_install_check.py` **188 → 197 项** (新增的一节: 装一台"矩阵机" + 四档 ×
(四入口一致 + 覆盖一致) = 9 项)。这一版没有改任何发给用户的代码, 只动了演练脚本 —— 面板
版本照惯例抬一格, 客户端版本不动。

---

### 8.91 v2.11.40 (客户端 v1.4.35 · zpcore 1.3.0): 状态收进唯一的生产者 —— `zpcore state`

8.88 把"现在哪一级真的在接管"收成了一份判据 (`live.sh`), 8.90 又把四个入口的一致性钉成了
矩阵。但那份判据**仍然是 shell 的**, 而本地界面 (`zpcore`) 里还留着 Go 的第二份 (`liveMode`) ——
两套实现, 靠"必须一致"维持。这一版把它收成一处: **`zpcore state` 是这台机器上"现在是怎么个
情况"的唯一生产者**, shell 与界面都从它取。

新增 `zpcore state [--json]`: 一处解析 `caps`、一处探现场 (dae / `zp-tun` / nft 表 /
iptables 链)、一处算覆盖 (`full` / `lan` / `lan_tcp` / `none`), 再带上性能模式那几张牌、
接口计数与版本。shell 按 `caps` 那套 `key=value` 读它 (就当 caps 再读一次), 机器按 `--json`
读它; 本地界面的 status 与它由**同一个 snapshot** 组装 —— 于是"命令行说未生效、界面说已连接"
这类同一台机器两个说法, 从结构上就没有了。

shell 一侧只留两件事: `live.sh` 先看调用方有没有把整份状态取下来 (agent 每轮取一次, 存进
`$ZP_STATE`), 再问 `zpcore state`, **都没有才用各自那份等价的内联判据**; `agent.sh` 的
`caps_get` 也从这份快照读。zpcore 因此仍是**可选件** —— 面板没准备它时, 路由器退回内联判据,
装机与运行一切照旧 (这条底线没动)。

一处**跨平台**的硬要求在这一版暴露并修掉: Go 那边判断"dae 在不在"只看 `/proc` 里的进程名,
而真机上更准的是 procd 的服务状态、`pidof` 也常在。现在它与 `perf.sh` 的 `zp_perf_live` 走
同一条优先级 (pidof → `/proc` → 服务), 于是界面、命令行、心跳在同一台机器上给出同一个答案 ——
这一条是演练里的性能模式用例逼出来的 (它在没有 `/proc` 的机器上直接把差异照出来了)。

回归: `scripts/router_install_check.py` **197 → 199 项** (两条新断言: `zpcore state` 的
`key=value` 契约与 `--json` 契约); `pytest` 保持 **325 项** (客户端与面板版本按惯例一起抬,
`client/agent/dist/` 里的 6 个架构重新构建为 **zpcore 1.3.0**, 旧的 1.2.2 制品删掉)。
真机上要看的: 装完之后 `zpcore state` 与 `zeroproxy status` 说的是同一句话, 本地界面那块
仪表盘也与它们一致。

---

### 8.92 v2.11.41 (客户端 v1.4.36): 面板那份内核连都没连上时, 它却在"等面板准备好"

真机 (GL-MT3000 · OpenWrt 24.10 · opkg · 内核 6.6.110) 上的第一次升级跑成这个样子:

```
==> 下载代理内核 (mihomo · arm64)
/tmp/zp-install.sh: line 1589: can't open /etc/zeroproxy/.mihomo.gz: no such file
/tmp/zp-install.sh: line 1678: can't open /etc/zeroproxy/.mihomo.gz: no such file
… (每 5 秒一轮)
 已下载 [                    ]  0% 0 B / 19.8 MB 0 KB/s
```

那条链路上到面板的线路在丢包 (同一屏里, 第一跳的安装脚本也先超时了一次才算拉下来), 于是
`/c/bin/arm64` 这份 19.8 MB **连都没连上** —— 输出文件压根没建起来。问题不在"慢", 在我们
**把它当成了另一回事**:

旧判据只认两种"该换路"的情况: HTTP 200 (下了一半被掐断), 或者攒到了半个内核 (≥256 KB)。
而这条路上用的是 `uclient-fetch` —— 它拿不到 HTTP 状态码, 文件又是空的, 于是代码掉进
「面板给了一句话 (503 正在准备 / 502 取不到), 那就等它」那一支: 每 5 秒刷一轮, 一直等到
`CORE_WAIT` (**360 秒**)。既不换路, 也没说清在等什么; 那两行 `can't open …: no such file`
还挂在屏幕上, 看着像安装脚本自己坏了。

现在分清楚了: **一个字节都没拿到 = 这条路这次不通**, 连着两次就换直连镜像 (镜像表里不止
一个地址, 那边有自己的重试)。第一次 0 字节仍再试一次 —— 丢包打个嗝不该让我们放弃一条本来
能走的路。顺带按 `start_progress` 里早就写着的那条规矩, 把三处
`wc -c < 可能不存在的文件` 的**重定向噪音**收掉: 那句是 shell 自己打的, `2>/dev/null`
挡不住, 得先判存在性。

回归: `pytest` **325 → 326 项** (把 `core_from_panel` 原样抽出来, 拿一个"从来不下任何东西"
的 `core_download` 喂它: 只重试一次、说清"没连上/换直连镜像"、且不再有那句噪音)。
演练那一节 (`router_install_check.py` 的慢面板用例) 走的是"下了一半"那条路, 不受影响。

---

### 8.93 v2.11.42 (客户端 v1.4.37): 装机件一次取回 —— 别让一条爱丢包的线决定装不装得上

8.89 把运行时装机件从安装脚本里搬成"面板分发"的制品, 换来的是每个文件可测、安装脚本从
5578 行缩到 3040 行 —— 但顺手把一个**零往返**的动作变成了**十一次往返**。而真机上的那条线
(GL-MT3000 → 面板) 本就在丢包: 同一屏里连第一跳的安装脚本都先超时过一次才拉下来。

于是新版本上出现了这个形态: `落运行时装机件` 那一行下面滚出一串
`curl: (28) Connection timed out after 10002 milliseconds`, 每件重试 5 次 —— **十一次往返
就是十一次失败机会**, 串起来能把这一步卡住好几分钟 (虽然每一件的失败都被"本机已有的那份
留着"兜住了, 装机会继续)。

这是我自己引入的暴露面, 这一版把它收掉: 面板多给一条 `GET /c/rt/bundle`, 把整套装机件打
成**一份 tar.gz** (46 KB), 安装时**一次取回**, 解到一个临时目录再逐件落盘。一次失败机会,
而不是十一次。

- **注册顺序**: `/c/rt/bundle` 必须排在 `/c/rt/{name}` 前面 —— 否则 "bundle" 会被当成一个
  装机件的名字 (与 `/c/perf/config` 排在 `/c/perf/{arch}` 前面同一个坑);
- **不新增硬依赖**: 解包用 `gzip -dc | tar -xf -` (busybox 的 tar 绝大多数固件都有);
  真没有 (或这份包坏了), 就退回**逐个取**那条路 —— 那是兜底, 所以它在代码里, 也被演练真跑;
- 逐件落盘那一步与逐个取**完全相同** (两个占位符 + 权限), 所以两条路落出来的文件一模一样。

回归: `scripts/router_install_check.py` **199 → 201 项** (新增: `/c/rt/bundle` 给的是一份
gzip 的 tar; 以及**把"包取不到"这条兜底真跑一遍** —— 用一个"什么都 404"的本地服务模拟
面板给不出包, 断言它退回逐个取、单件失败不拖垮这一次、本机已有的那份留着)。`pytest`
保持 **326 项** (端点的契约: 打包内容是 gzip、tar 里就是那十件、模式 755/644、版本占位符
已替掉)。

---

### 8.94a v2.11.43: Debian 12 上装完打不开 —— 面板的语法下限比 Debian 12 的 Python 还新

`install.sh` 的抬头一直写着 "Ubuntu / Debian", 而真机验证记录里只有一台 **Ubuntu 24.04**
(Python 3.12)。这两句话中间那道缝一直没人踩, 直到问出"能装 Debian 12 吗":

**装得上, 但起不来。** `services.py` 里有一行 f-string 在**表达式**里用了反斜杠:

```python
return "", f"目标站返回异常: {head.split(b'\r\n', 1)[0].decode('latin1')}"
```

那是 Python **3.12** 才允许的写法 (PEP 701 之前, f-string 的表达式部分不许出现反斜杠)。
Debian 12 自带 **Python 3.11**, 于是 `python -m zeroproxy.main` 一启动就 `SyntaxError` ——
systemd 反复重启, 用户看到的现象只有"面板打不开" (那行日志没人会去读)。Ubuntu 22.04 (3.10)
同理。这行是 v2.4.0 (链式代理) 带进来的: 面板从那时起就只跑得动 3.12+。

为什么本机一直全绿: 开发机是 **3.14** —— 326 项回归跑的是**当前解释器**, 它比目标机新一档,
于是"全绿"和"装到 Debian 12 上能起来"之间没有必然关系。缝就在这里。

改法一窄一宽:

- **窄**: 那行改成先把状态行解析出来再拼 (纯语法改写, 拼出来的字符串一个字节没变);
- **宽**: 把"下限"从文档里的一句话变成两处**可执行**的东西 —— `install.sh` 里一道前置闸门
  (低于 3.10 直接停下, 说清是系统自带的 Python 太旧, 而不是把一串 SyntaxError 留给用户),
  以及守门测试 `backend/tests/test_python_compat.py`: 用
  `ast.parse(feature_version=(3,10))` 把每个面板模块**按目标版本重解析一遍** ——
  不需要第二个解释器, 开发机 / CI 上就能挡住这类回退。

  那道闸门顺带干了第二件事: **从新到旧挑解释器** (`python3.13` → `python3.12` → `python3.11`
   → `python3.10` → `python3`, 取第一个够版本的), venv 也用挑出来的这个建。理由是那句
  "装个 3.10+ 再重跑"在 Debian 11 / Ubuntu 20.04 上通常意味着**再装一个** python3.11,
  而 `python3` 还是 3.9 —— 死认 `python3` 会让这类机器装了解释器也没用。

顺带把 `install.sh` 的抬头与 FAQ 写成真正的支持面: **Ubuntu 22.04+ / Debian 12+**
(判据是系统自带的 Python ≥ 3.10; Debian 11 与 Ubuntu 20.04 的 3.9 明确排除)。

回归: `pytest` **326 → 327 项** (新增守门的那一项)。按 `feature_version=(3, 11)` 与
`(3, 10)` 把面板源码全量重解析过一遍: 之前唯一一处就是上面那行, 现在干净。**真机 (Debian 12)
仍未验** —— 手上没有那台机器, 这一版保证的是"不再写 3.12 专属语法 + 版本不够时立刻说清",
不等于"已经在 Debian 12 上跑完一遍"。第一次在 Debian 12 上装的时候请把终端输出留着。

---

### 8.95 v2.11.44: 点完「一键生成」落在一页 nginx 的 400 —— 那一跳的 scheme 拼错了

真机反馈 (新装的 VPS, Debian 与 Ubuntu 一样): 点带 token 的初始化页链接要**刷新很多次**才
跳出来; 填完信息点提交, 进不了登录页 —— 而是一页 nginx 的

```text
400 Bad Request
The plain HTTP request was sent to HTTPS port
nginx/1.22.1
```

地址栏停在 `lj.i3.pub:8899/?user=eric`。

#### ① 400 那一下: 面板自己那个端口被拼成了 http

初始化是在 **80 端口的明文页面**上做的 —— 那是故意的 (打开就是初始化页, 没有证书警告, 见
8.80)。所以那一次请求的 `X-Forwarded-Proto` 就是 `http`。而"初始化完成后把人送到域名面板"
这一步要跳到 `<域名>:8899`, 那个端口在生产上**只有 nginx 的 TLS 在听**; 老代码的
`share_links.panel_base_url()` 一直跟着请求的 scheme 走, 于是拼出 `http://<域名>:8899/` ——
一个**明文请求打在 TLS 端口上**, nginx 只能回上面那句 400。用户看到的是"点提交 → 怪页面",
还得自己想明白把 http 改成 https。

判据改成看 `X-Forwarded-Proto` (引导块与 `nginx_config._PANEL_PROXY` 都设了它, 面板侧 uvicorn
也开着 `proxy_headers`):

* `https` → https (本来就对);
* `http` → 这是 80 端口的引导页, 而**面板端口上没有明文在听**, 所以一律 https; 只有 Host 里
  就是面板端口自己 (有人拿明文反代顶在它前面) 时才跟着现实走;
* **没有这个头** → 没经过 nginx (本地 dev.sh / 回归脚本的面板自己就听在明文端口上) → 照旧
  跟着请求走, 不把开发验证赶去没有人听的 https。

订阅地址 / 客户端安装命令 / "打开面板"都出自同一个函数, 于是**一起正了** —— 从 80 端口的
页面打开仪表盘时, 以前给出的订阅地址也是 `http://<域名>:8899/sub/…` (粘进客户端只会拿到
同一个 400)。

#### ② "要刷新很多次才会跳出来": 面板还没起来的那几秒别再甩 502

install.sh 打印链接的那一刻, 面板可能还在 import uvicorn / fastapi / cryptography (1 核小机上
要几秒)。那时 nginx 回的是它自己的 **502 页** —— 而用户不知道那是"等几秒就好", 只知道要一遍遍
刷新。三处补上:

* 引导配置里 502/503/504 落到一页**自己会重试**的话上: 3 秒一跳, 并把 `?token=` 原样带回去
  (不带回去的话, 重试之后初始化页只剩一句"请用带 ?token= 的链接打开本页"); 停在那里超过
  一分钟, 它会告诉你去 `journalctl -u zeroproxy -n 30` 看面板为什么没起来。两个入口 (80 与
  面板端口) 共用一份定义 —— 免得两处各写一遍再慢慢漂开;
* 打印链接之前**先等面板真的回话** (最多 30 秒), 再**按用户那一跳** (经 nginx, 80 与面板端口
  各一次) 自检, 把结论印在终端上; 自检不过就直接告诉你查哪两个日志 —— 而不是让用户对着
  502 猜。判据是面板 `/api/info` 里的 `"name"`, 所以那页重试页不会被误判成"通了";
* 前端首屏也补了一句「正在连接面板…」: 以前三个视图都带 `.hidden`, 而面板重启 / 升级中
  `boot()` 要等 `/api/status`, 那一屏只剩一个 logo, 看着就像没打开。

#### 回归

`pytest` **327 → 333 项**:

* `panel_base_url` 的 scheme 四条 —— 从 80 端口进来时 `redirect.url` 必须是
  `https://<域名>:8899` (与 `secure_url` 一起钉住); https 进来时仍是 https; **没有
  `X-Forwarded-Proto` 时仍是 http** (本地开发的语义不许漂); 订阅地址同一条规矩;
* 静态审计 install.sh 与前端: 502 重试页只有一份定义、两个 server 块各挂一次、重试必须把
  `?token=` 带回去; 打印链接前有"等面板就绪 + 按用户那一跳自检"; 首屏那句提示在 index.html /
  lib/dom.js / base.css 三处齐全。

**真机仍未验**: 这一版的判据都落在"请求头 + 字符串"上, 本机回归能到的地方都到了, 但 80 端口
入口那一跳要一台真服务器才算走完 —— 第一次在真机上装的时候请把终端里那两行自检结论留着。

---

### 8.96 v2.11.45: SSH 一断, 安装就停在那儿 —— 现在它换个会话接着装

真机反馈 (香港 1 核小机, Debian 12), `curl … | bash` 走到这一步:

```text
[ZeroProxy] 创建 Python 虚拟环境并安装依赖 ...
[session closed (code 0)]
```

会话断了, 安装停在那儿 —— 而且**一点报错都没有**, 用户不知道发生了什么。那一步要下几十 MB
的 wheel (整条安装最慢的一段), 偏偏又是在一条本来就爱抖的线上。

**两条不同的路, 现象一模一样**: ① SSH 传输断了 (那条链路真机上四成 SYN 会被丢, 上面那些
记录都是它); ② 内存打满, OOM killer 挑了个进程杀 —— 小机上 sshd 往往正是那个"大内存进程",
于是会话跟着没了。两条都堵。

#### ① 换个独立会话接着装

只要是在 SSH 会话里、从**远程脚本**跑的, install.sh 先取一份自己的副本 (同一仓库 / 同一 ref,
走同一张镜像表), 用 `setsid` 放进**独立会话**重跑, 前台只 `tail` 日志 —— 断线不再影响安装,
证据留在 `/opt/zeroproxy/data/install.log`; 回来 `tail -f` 一下就知道装到哪、装完没有
(日志最后那几行就是初始化页地址)。

不该动的情况都留着: `tmux` / `screen` 里本来就不怕断线; 子进程自己 (带 `ZP_DETACHED=1` 重跑
那一次) 不再套娃; **本地代码目录里跑** (开发 / 复现) 原地跑 —— 免得把本地改动换成远端那份;
想留在前台: `ZP_NO_DETACH=1`。真取不到副本 (镜像都不通) 就原地继续, 并把"中途断线会中断
安装, 重跑本脚本即可"说清楚。

#### ② 小机补一块 swap

内存 < 1 GB、本来没有 swap、磁盘放得下 → 加 1 GB `/swapfile` 并写进 `/etc/fstab`
(同时 `vm.swappiness=10`: 有 swap 也别让内核平时就往盘上倒)。

**这一段从不 fail**: 建不出来 / 启用不了都只 warn, 并把"内存吃紧时可能被 OOM 杀掉 ——
查 `dmesg | grep -i oom`"写清楚。装不上 swap 是小事, 装不上面板是大事; 不想动它:
`ZP_NO_SWAP=1`。`uninstall.sh` 也补了一句: 这块 swap 不在它的清理范围里, 想撤怎么撤。

#### 回归

* `pytest` **333 → 335 项**;
* **会话自保那一整段真跑一遍** (setsid 与"取副本"都用桩): 断言子进程真的跑了、输出真的落在
  日志里、本进程交出去之后就不再往下走; 再把四条"不该动"的路各跑一遍 (tmux / `ZP_DETACHED` /
  本地代码目录 / `ZP_NO_DETACH`);
* swap 那一段静态钉住: 真读 `MemTotal` / `SwapTotal`、先查磁盘剩余、**整段里不许出现 `fail`**、
  卸载脚本要说清它的去向。

**真机仍未验**: 两条路都只能到"代码级 + 本机回归"这一步 —— 真正的验证是那台机器再装一次:
它现在会自己换个会话把活干完, 日志留在 `/opt/zeroproxy/data/install.log`。

---

### 8.97 v2.12.0: 原生 WireGuard —— 官方客户端扫码即用

用户要的是"WireGuard 客户端能直接连"。WireGuard 与现有四个 Xray 节点有一个根本区别:
**它不是能挂到 Xray 入站上的代理协议**，而是 UDP + 内核接口；官方 WireGuard App
不解析 vless:// / trojan:// / 订阅 YAML，只认标准 `.conf` 或二维码。因此这一版没有把它
硬塞进节点表，而是新增一个独立的「WireGuard」区块。

#### 做了什么

- **服务端 `wg0`**: 面板生成 `PrivateKey / ListenPort / Address / MTU / PostUp / PostDown`
  与每个 peer 的 `PublicKey / PresharedKey / AllowedIPs`；systemd 单元 `zeroproxy-wg` 负责
  开机启动与停止，`reload.sh` 用 `wg syncconf` 增量同步（改一个客户端不会踢掉其它在线设备）。
- **每台设备独立凭据**: 私钥 + PSK 独立生成，公钥显示在面板；地址从隧道网段确定性分配
  （服务端 `.1`，客户端 `.2` 起），删除后回收。支持改名、停用/启用、轮换密钥、删除。
- **交付方式**: 标准 `.conf` 下载、二维码（官方 App 扫码）、一次性链接（默认 10 分钟、
  取一次即作废）。面板的仪表盘 JSON **绝不包含**私钥或 PSK，只有配置接口/二维码/一次性链接会给出。
- **成熟案例里的实用能力**: 到期时间与自动回收（后台每 60 秒检查一次）、握手时间与
  ↑/↓ 流量、客户端在线状态、可选 IPv6 ULA 隧道、自定义 DNS / MTU / Endpoint / Keepalive。
- **NAT 与转发**: 独立 `firewall.sh` 生成幂等的 FORWARD + MASQUERADE 规则；iptables 优先
  （与 ufw 共用 nft 后端，跳转插在 FORWARD 最前面，避免 ufw 默认 drop 把转发挡掉），
  没有 iptables 时退回独立 nftables 表。`sysctl ip_forward` 在接口启动时设置。
- **内核 / 用户态自动回退**: 启动前不是只看 `/sys/module/wireguard`，而是真的建一个临时
  `ip link add ... type wireguard` 再删掉。失败时自动改用 `wireguard-go` 用户态单元
  `zeroproxy-wg-userspace`（容器需要 `/dev/net/tun` 与 NET_ADMIN）。面板可选择
  「自动 / 仅内核 / 仅用户态」，卡片上会标出当前实际模式。
- **失败原因可见**: `systemctl` 只给 "control process exited" 时，面板会把
  `journalctl -u zeroproxy-wg[-userspace]` 的最后几行拼进步骤详情和「一键诊断」，
  不再只有一个笼统结论。
- **不破坏既有链路**: WireGuard 的 UDP 端口与 Hysteria 2 做冲突校验；改端口 / MTU / DNS
  只同步 `wg0`，不重启 Xray / Hysteria 2 / nginx；节点全部停用也不影响 WireGuard。
- **诊断与安装**: `install.sh` 安装 `wireguard-tools` / `wireguard-go` / `iptables` 并放行 `51820/udp`；
  老部署升级后首次启用会自动尝试补装。`/api/diagnose` 增加 WireGuard 入站一项，
  检查工具、内核探测、`wg0` 接口、UDP 监听与 NAT/MASQUERADE 规则 (避免"连上但上不了网")。

#### 为什么不放进统一订阅

调研了 wg-easy v15、wg-ui、wg-dashboard 等成熟项目的共同做法：**每客户端一条 peer +
标准配置分发**，而不是把客户端私钥混进一个共享订阅。另一个硬约束来自 sing-box：
WireGuard 出站在 1.11 标记废弃、1.13 移除（改成 endpoint），把 WG 节点写进现有
`outbounds` 会让新版 sing-box 拒绝整份订阅。需要 WireGuard 的设备走独立 `.conf`，
Clash / sing-box 用户继续用原来的订阅，互不影响。

#### 回归

- `pytest`: **351 通过 / 6 skip**（新增 16 项 WireGuard 专项：密钥向量、地址回收、配置内容、
  文件权限、API 生命周期、一次性链接、私钥不外泄、参数校验、内核/用户态回退与日志回传）；
- 落地步骤从 6 步变为 7 步（新增「重新生成 WireGuard 配置」），链式 / GeoIP / 升级任务的
  进度总数都按 `len(apply.STEP_NAMES)` 自动跟随；
- 浏览器检查已渲染到新侧栏与 `sec-wireguard` 区块（该轮后续卡在既有的链式探测确认框，
  与 WireGuard 无关）。

**真机仍未验**: 本机是 macOS，无法启动内核 WireGuard 接口。真正要验的是 Linux 上
`systemctl start zeroproxy-wg` 后 `wg show wg0` 有 peer、手机扫码能握手，
以及 `iptables -t nat -L POSTROUTING -n -v` 的 MASQUERADE 计数在增长。

---

### 8.98 v2.12.1: 容器/受限内核上 WireGuard 起不来 —— 不再只报 systemd 的"exited"

真机反馈: 一台服务器上 Xray / Hysteria 2 / 链式都正常，WireGuard 却启动失败:

```text
Job for zeroproxy-wg.service failed because the control process exited with error code.
WireGuard 51820/udp 未监听; wg0 不存在
```

面板当时只拿到了 `systemctl` 的外层报错，`wg-quick` 真正的原因在 journal 里；一键诊断也只能
看到"wg0 不存在"。这类机器通常是 **容器 / 受限内核**：宿主可能有 `wireguard` 模块，但容器
没有 `NET_ADMIN`，或者内核根本没有模块。`wg-quick` 的自动回退只认"模块是否出现在
`/sys/module`"，对"模块在但没权限"并不可靠。

#### 这一版的两条修复

1. **真实能力探测**: 不再信任 `/sys/module/wireguard`。启动前实际执行一次
   `ip link add dev zpwgprobe0 type wireguard`，成功再删掉；失败就说明内核接口不可用。
2. **`wireguard-go` 用户态回退**: 新增 `zeroproxy-wg-userspace.service`
   (`wireguard-go -f wg0` + `userspace-up.sh` + `userspace-down.sh`)。面板可选
   「自动 / 仅内核 / 仅用户态」；自动模式在内核探测失败时切到用户态。容器需要
   `/dev/net/tun` 且允许 TUN/NET_ADMIN —— 缺任何一项时面板会直接说明，而不是只报
   "服务失败"。
3. **把 journal 带回面板**: `systemctl start/reload` 失败时追加
   `journalctl -u … -n 20` 的最后几行到步骤详情；「一键诊断」在 `wg0` 不存在时也会带上
   同一段日志。这样下次再遇到环境差异，不需要 SSH 才能知道原因。
4. `install.sh` 安装 `wireguard-go`；老部署首次启用时由面板按需补装，正常内核模式的服务器
   不会因此多碰一次 apt。

#### 回归

- `pytest`: **351 通过 / 6 skip**，新增内核/用户态选择、启动单元选择、失败日志回传等专项；
- `userspace-up.sh` / `userspace-down.sh` / `firewall.sh` / `reload.sh` 全部通过 `sh -n`；
- 浏览器验证了「自动 / 仅内核 / 仅用户态」选择器与保存后的状态回灌，无 console 错误。

**真机仍需确认**: 如果那台机器连 `/dev/net/tun` 都没有（部分 OpenVZ 容器），用户态也无法
建立接口；面板会明确写"内核不支持且没有 TUN"，此时只能用 Xray / Hysteria 2 节点。

---

### 8.99 v2.12.2: GL.iNet 路由器一直"连接中" —— PSK / MTU / 多 DNS 的兼容模式

真机反馈: GL.iNet（v4.9.0-op24）导入 WireGuard 配置后，VPN 仪表盘一直显示"连接中..."，
服务器地址 / 监听端口是 `--`，客户端虚拟 IP 一直"正在分配"。

GL.iNet 官方论坛里有一类已知问题: 配置含 `PresharedKey` 时，部分 4.x 固件会参数校验失败或
直接卡在连接中；旧固件还会把 `MTU` 行拼到 DNS / Address 字段里，多 DNS 也可能解析失败。
我们的客户端配置恰好同时包含 PSK、MTU 和两个 DNS，所以触发了解析问题。

#### 这一版的做法

- 新增每设备 **「GL.iNet / 路由器兼容模式」**（添加/编辑设备时勾选）。开启后：
  * 服务端和客户端**同时省略 PSK**（否则一端有、一端没有，握手仍然失败）；
  * 客户端只写**单 DNS**（取面板 DNS 的第一个）；
  * 不写 `MTU`（由客户端默认 1420 或路由器界面决定）；
  * 只保留 IPv4 地址 / `0.0.0.0/0`；
  * 字段顺序贴近 GL.iNet 自己导出的格式（AllowedIPs → Endpoint → Keepalive → PublicKey）；
  * 不再写非 ASCII 注释行。
- 所有客户端配置（包括非兼容模式）都去掉了注释行，并把 `Endpoint` 放在 `PresharedKey`
  之前 —— 即使某个固件不认 PSK，至少不会连服务器地址都解析不到。
- 切换兼容模式后面板会直接弹出新配置二维码，并提示必须重新下载 / 重新导入；旧配置会因
  PSK 状态变化而失效。

#### 已确认的排查顺序

1. 先确认生成配置里 `Endpoint` 是 `us.i3.pub:51820`（或服务器 IP:端口），不是空的；
2. GL.iNet 上删除旧 profile，重新上传新 `.conf`，不要只改 Item Mode 里的字段；
3. 如果仍停在连接中，看 VPN 仪表盘是否出现服务器地址/端口；没有就是路由器没解析成功；
4. 服务器侧 `nc -u -z <host> 51820` 能通、面板版本 v2.12.2 已部署，再排查 UDP 被上游
   ISP / 防火墙拦截（WireGuard 是 UDP，TCP 能通不代表 UDP 能通）。

#### 回归

- `pytest`: **353 通过 / 6 skip**，新增兼容模式配置内容与 API 切换测试；
- 兼容模式样例输出已对齐 GL.iNet 官方文档的字段顺序；
- 非兼容模式的 PSK / MTU / 多 DNS 行为保持不变。

---

### 8.100 v2.12.3: GL.iNet 4.9.0 的 `/8` 路由坑 —— 客户端地址改用 `/32`

继续排查上面那台 GL.iNet MT3000：配置已经正确出现在「VPN 客户端配置文件」里，列表也读出了
`hk.i3.pub:51820`，但仪表盘仍然停在“连接中”，服务器地址显示 `--`、客户端虚拟 IP 一直
“正在分配”。

GL.iNet 4.9.0 有一个已公开的 bug：它会按 classful 习惯把客户端隧道地址 `10.x.x.x/24`
当成 `/8`，于是把整个 `10.0.0.0/8` 路由进 WireGuard 隧道 —— 连路由器自己的上游 DNS / 网关
一起吞掉。表现就是域名解析不到、隧道起不来，仪表盘字段也读不完整。

这一版把**所有客户端配置的 Address 固定写成 `/32`（IPv6 写 `/128`）**：

```ini
[Interface]
PrivateKey = ...
Address = 10.66.66.2/32
DNS = 1.1.1.1

[Peer]
AllowedIPs = 0.0.0.0/0
Endpoint = hk.i3.pub:51820
PersistentKeepalive = 25
PublicKey = ...
```

`/32` 是 WireGuard 点对点隧道端点的标准写法，路由由 `AllowedIPs` 决定，因此全流量和分流
模式都不受影响；服务端 peer 本来也一直是 `/32`。

**如果路由器上还保留着旧的 Tunnel 1**：删除旧 profile 和旧隧道，重新下载 v2.12.3 生成的
`.conf`，再按「VPN → VPN 客户端配置文件 → WireGuard → Add Manually」导入并启动。旧隧道可能
缓存了旧的 `/24` 地址和 `/8` 路由，单纯换文件不一定能清掉。

回归仍为 **353 通过 / 6 skip**；客户端配置内容测试已改为断言 `/32` / `/128`。

### 8.101 v2.12.6 (客户端 v1.4.39): 路由器客户端稳定性大修
- **agent.sh 恢复命令行模式分派**: `case "${1:-}"` 补齐 config/geo/once 三路，
  安装脚本调用 `agent.sh config` 不再进入无限心跳循环 (装不上)。
- **心跳间隔自适应**: 不稳定态 5 秒 / 稳定态最长 30 秒，固定 15 秒 → 降低网络开销。
- **多服务器心跳容错**: 至少一台成功应答即算"面板可达"，FAILS 只在全量失败时累加。
- **配置拉取去重 + 校验超时**: 同一轮心跳内只拉一次; `mihomo -t` 失败保留旧配置，
  校验进程快速退出时不再固定等满 30 秒。
- **switch_core 后等 API 就绪**: `procd start` 后轮询 9090 真正监听再设 `core.up`，
  避免"假启动"触发重启风暴。
- **状态恢复**: 心跳重新带上 IPv6、MTU、转发卸载、未接管原因与实测吞吐。
- **安装脚本优化**: 本地 API 用单次短探测，配置校验快速返回，TUN 自愈最多重试两次。
- **压测端点收紧**: `/c/bench` 改为需要设备凭据，避免匿名拉取 8 MB 数据。

### 8.102 v2.12.7: P2 核心改进 (异步事件循环阻塞、设备配置版本追踪、原子写入、IPv6/独立探测)
- **F09 · 异步事件循环阻塞修复**: `restore` 路由将 `_reapply` (配置生成 + systemctl 重启, 可能 10-30 秒) 移出 `config.locked()` 上下文, 锁只用于 `save_state`/`load_state`, 不再阻塞所有其他 API 请求。
- **F10 · 设备配置版本追踪**: 心跳 `touch()` 新增 `heartbeat_rev` 参数, 设备携带的 rev 与面板 `config_rev` 一致时标记 `applied_rev`, 区分"已下载未应用"状态; 心跳响应返回 `applied_rev`。
- **F11 · 原子写入并发安全**: 预热后台线程 `save_state` 审计记录时先获取 `config.locked()`, 防止与面板并发写入冲突。
- **F12 · WireGuard IPv6 清理**: reload 脚本 / userspace_up 脚本在 IPv6 被禁用时主动 flush 旧 v6 地址, 防止残留导致配置不一致。
- **F12 · QUIC 进程跨进程认领**: 新增 `_port_in_use()` 检查, `_already_running_elsewhere` 在指纹不匹配时通过端口监听判断是否认领, 避免跨进程重复绑定同一端口导致升级失败。

### 8.103 v2.12.8 (客户端 v1.4.40): 路由器路线订阅移除全链路修复与流畅度优化
- **单/最后一台服务器移除死锁修复**: 解决只剩 1 台服务器时执行 `zeroproxy drop` 因 `agent.sh config` 空列表失败而自动回滚复原的问题。现剩余 0 台服务器时彻底安全停止代理服务、清除残留配置与防火墙重定向规则，平滑恢复普通直连上网。
- **根除 device.json 僵尸复活**: `migrate_servers()` 迁移完成后将原凭据归档至 `device.json.migrated`，移除全部服务器后不再从遗留文件复活已删除的节点订阅。
- **CGI 返回码如实上报**: 捕获 CLI 命令退出码 `_rc`，底层出错时返回 `{"ok": false, "error": "..."}`，杜绝向前端谎报成功的现象。
- **路由器管理面板 UI 体验优化**: 移除按钮增加操作中禁用与 `正在移除…` 状态提示；移除成功时为卡片增加淡出、缩放与平滑折叠动画 (`all .32s var(--ease)`)；Toast 提示正确反转义并展示真实结果。
- **zpcore 二进制同步更新**: 重新编译 6 架构二进制并完成打包，确保全平台与面板端完全同步。

### 8.104 v2.12.9 (客户端 v1.4.41): 严防 DNS/IPv6/WebRTC 泄漏与高纯净度出网优化
- **GEOIP,CN 增加 no-resolve**: 解决 fake-ip 模式下未匹配境外国外域名触发本地国内 DNS 查询导致的 DNS 泄漏与污染问题。
- **落地节点规则集大幅扩展**: 纳入 Cloudflare Turnstile、Arkose、Scamalytics、IPinfo、Stripe 等高纯净度与欺诈检测域名。
- **清除 WebRTC / STUN fake-ip 过滤**: 防止浏览器向国内 DNS 直查 STUN 导致暴露国内公网 IP。
- **多服务器骨架落地组容错**: 无链式节点时平滑回退至通用节点选择组，避免策略组不可用。

### 8.105 v2.12.10 (客户端 v1.4.42): 修复 VLESS Reality 与链式代理超时及全协议审计
- **修复 VLESS Reality 客户端超时**: Clash / Mihomo 配置补齐 `packet-encoding: xudp`、`fingerprint: chrome`，彻底消除现代 Xray 核心在客户端 Reality 握手超时的问题。
- **根除链式代理二次 Vision splice 冲突**: 链式中转端入站采用 `flow: ""` (标准 VLESS + Reality 隧道传输)，消除向二级代理出站 (vless 落地或 hysteria socks) 执行内核态 TLS 记录 splice 导致的帧冲突与连接超时。
- **Xray 顶层 DNS 与 Freedom UseIPv4 协同**: 在 `xray/config.json` 补齐顶层 `dns.servers` (`1.1.1.1`, `8.8.8.8`, `localhost`) 与 `queryStrategy: "UseIPv4"`，解决 Freedom 出站强制使用 IPv4 时因内置 DNS 模块缺上游而导致的域名解析超时。
- **全协议节点完整性审计与调优**: 对齐 `vless-xhttp`、`vless-ws`、`trojan`、`hysteria2` 的客户端指纹 (`chrome`) 与 UDP 数据包封装，确保所有节点在各类客户端下均实现低延迟秒通。

### 8.106 v2.12.11 (客户端 v1.4.43): 彻底根除入口公网 TFO 握手阻断与链式代理全链路流控对齐
- **公网入站彻底禁用 tcpFastOpen**: 拆分入站与出站 `sockopt`，公网监听入站仅保留 `tcpNoDelay` 与 `tcpKeepAliveInterval`，彻底杜绝中国大陆运营商及 GFW 对公网 SYN+TFO 报文丢弃导致的 VLESS Reality (8443) 与链式中转 (8446) 握手超时卡死。
- **出站保留 tcpFastOpen 提速**: 跨 VPS 数据中心出站链路 (香港中转→美国落地) 保持 TFO 握手减免 1 RTT。
- **链式代理全链路纯净流控对齐**: 落地端专用入站 (`chain-exit`)、中转端出站 (`chain-entry-outbound`) 与中转端入站 (`chain-entry`) 双端统一收敛至 `flow: ""`，并补全入站 `sniffing` 嗅探，彻底杜绝中转端二级代理与落地端之间的 Vision splice 冲突。
- **REALITY 客户端版本与短 ID 容错**: 服务端 `realitySettings` 显式注入 `minClientVer: "0.0.0"` 与宽松 `shortIds` 容错，严防 Xray 新内核 (26.x) 将未显式声明高版本的 Shadowrocket / 移动端客户端误判并静默回落到伪装站。
- **Clash 密钥协商与客户端兼容性加固**: 客户端 Reality 配置回归标准 X25519 密钥交换，消除 post-quantum MLKEM768 在主流客户端/核心上的握手拒绝问题。
- **服务重载时自动放行 UFW 端口**: 落地配置与服务重载时，自动对齐并放行所有活跃监听端口，防止系统级防火墙静默拦截。

### 8.107 v2.12.12 (客户端 v1.4.44 · zpcore 1.3.1): 修复链式 QUIC 证书固定与路由器鉴权回归
- **链式 QUIC 恢复可用**: 使用 Hysteria 2 实际支持的 `insecure: true` + `pinSHA256`，从落地端证书推导 DER SHA-256，并通过 v3 配对码传到入口端；旧版 QUIC 配对码会给出明确升级提示，不再生成注定 TLS 失败的节点。
- **修复 LuCI 会话误判**: zpcore 接受 OpenWrt 实际返回的 `{"values":{}}`，同时继续拒绝命令失败、非 JSON 和错误对象。
- **有副作用动作强制 POST**: 路由器 cgi 与 zpcore 的切换、刷新、更新、移除和性能模式动作不再允许 GET；页面调用同步改为 POST。
- **状态临时文件从创建起即为 0600**: 改用独占临时文件，消除 rename 后 chmod 前其他本地用户可读的窗口。
- **新增真实回归**: Go 测试覆盖 ubus 响应与方法边界，Python 测试覆盖 v3 配对码、证书指纹与 CGI 拒绝 GET，真实 Hysteria 2 进程测试覆盖服务端/客户端证书固定。

### 8.108 v2.12.13: 初始化页稳定性与标准 443 面板入口
- **证书申请不再持全局状态锁**: certbot / nginx / systemctl 的长步骤全部移出 `config.locked()`；证书等待期间状态、诊断和其他请求仍可响应，初始化入口也不会被全局锁拖住。
- **初始化只在成功后提交**: 证书未完成时 `configured=false`，引导令牌保留；证书失败、nginx 校验失败或服务步骤异常时可直接用同一链接重试，不再留下“已配置但进不去”的半成品状态。
- **证书阶段保留可重试入口**: 先用临时 nginx 配置同时承接当前 IP、目标域名和 ACME webroot，证书完成后才切到正式 443 配置。配置写入失败会恢复上一份可用文件。
- **标准 443 `/panel/` 入口**: 正式面板、API、静态资源与订阅统一走 `https://<域名>/panel/`，只依赖 80/443，不再要求云安全组额外放行 8899；8899 保留为兼容备用入口。
- **命令超时真正终止进程树**: certbot 等命令派生孙子进程并占住管道时，超时会对整个进程组发 SIGKILL，避免请求永久挂起。
- **去掉误导性启动告警**: 面板不再把“8899 被 nginx 正常占用”记为端口冲突。
- **验证**: Python 回归 **382 通过 / 6 skip**；服务器升级后 7 步 apply 全成功，浏览器经标准 443 入口进入登录页，首屏脚本、API 与静态资源均正常。

### 8.109 v2.12.14: 修复 Shadowrocket 无法导入订阅
- **根因**: Hysteria 2 节点把端口跳跃列表写进了 URI authority (`host:30001,31001,32001`)。标准解析器要求 authority 端口是单个整数，Shadowrocket/3445 拉取订阅后因此拒绝整份配置。
- **修复**: authority 只写主端口，跳跃列表改为 `mport=30001,31001,32001`。不支持跳跃的客户端仍可稳定连接主端口。
- **回归**: 默认 Base64 订阅中的每条 URI 都用标准 `urlsplit` 校验为单整数端口，并保留 Hysteria 2 密码与 `mport` 断言。





### 8.110 v2.12.15 (客户端 v1.4.45 · zpcore 1.3.2): 安全加固、供应链完整性与并发收敛
- **链式 QUIC 证书固定闭环**: 旧 v2 配对码（无 `hy_cert_sha256`）的启用条目不
  再启动「不校验证书」的 hysteria 客户端（fail-closed）；`/api/diagnose` 新增
  `chain_quic_pin` / `chain_quic_pin_mismatch` 两项，落地端证书重签后入口端会看到
  「pin 对不上」的告警；链式页给出红条与「重新配对」指引；重新启用旧条目被 API
  拒绝；apply 只跳过该链路并写审计，**不阻断升级**（旧条目需用落地端最新 v3 配对码
  重新配对后才会恢复）。
- **供应链完整性**: 新增仓库根 `SHA256SUMS`（逐文件）与生成器 `scripts/gen_sha256sums.sh`；
  `install.sh` / `upgrade.sh` 解压后用**同一 ref 的原始 raw 地址**独立取清单逐文件校验，
  镜像只负责传输，不一致/缺清单直接中止（`ZP_ALLOW_UNVERIFIED=1` 才跳过）；会话自保
  取回的脚本先校验 hash；zpcore 新增 `dist/SHA256SUMS`，面板下发 `/c/**` 时带
  `X-ZP-Sha256` / `X-ZP-Install-Sha256`，路由器端落盘前比对；Xray/Hysteria 支持
  `ZP_*_SHA256_<arch>` 钉扎（未提供时告警并记录）。
- **路由器 TLS 与 add/update**: CLI 不再无条件 `-k`：先正常校验证书，**仅证书错误**
  才降级一次并打印告警；装机探测不再因丢包/超时永久降级；`add` 仅在未配对或显式
  `--replace` 时允许更换面板，`update` 固定使用已配对 base，并校验面板下发的
  install.sh 摘要后才执行。
- **LuCI / zpcore 鉴权**: 有效 LuCI 会话还要求 `username=root` 或对应 ACL；cgi 与
  zpcore 补齐 `X-Frame-Options` / `frame-ancestors` / `nosniff`；cgi 补 `packets`
  判据；动作来源与布尔解析对齐；cgi JSON 转义控制字符。zpcore 升到 1.3.2 并重建
  6 个架构制品。
- **面板凭据与数据**: `/api/backup` 改 POST，支持 AES-256-GCM（`X-ZP-Passphrase`，
  PBKDF2-SHA256 600k）加密导出，备份不再包含 handoff 票据与未用配对码；`/api/restore`
  改为线程池执行并重新校验 domain/端口/证书路径/口令；`state.json` 损坏不再静默回落
  默认值（503 维护态），setup 在没有引导令牌但已有初始化痕迹时拒绝；设备凭据支持
  `Authorization: Bearer`（旧 `?k=` 兼容），下载只记「已下载」，设备上报后才推进
  「已应用」。
- **证书续期**: certbot 增加 `--deploy-hook`，`install.sh` / `upgrade.sh` / 面板三处
  写入同一份 `zeroproxy-reload.sh`（reload nginx + restart xray）；手动续期同样
  reload/restart；Hysteria 配置在重启前做结构校验（坏 YAML 不再进重启循环）。
- **并发与资源**: WireGuard 同步移出全局状态锁（锁内快照、锁外执行、失败回滚 + 审计）；
  后台 apply 不再整段持锁（`_APPLY_RUN_LOCK` 串行化）；dashboard 版本采样加 5s TTL；
  外部命令超时改为终止整个进程组。
- **HTTP 与日志**: 新增 HSTS（仅 HTTPS）与 `/api/*` `no-store`；写接口校验 Origin；
  登录限流对回环地址忽略 `X-Real-IP`；交接票据绑定签发 IP；nginx 日志格式不再记录
  query string，且 `/c/`、`/sub/`、`/wg/one/`（含 `/panel/` 前缀）整条不记录。
- **安装 / 升级 / systemd**: install.log 从创建起 0600、token 打码（完整链接走 0600
  `bootstrap_urls` 只打印到终端）；升级回滚覆盖 requirements / 五个 systemd 单元 /
  upgrade.sh 自身，回滚后 daemon-reload + apply + `/api/info` readiness 复验；五个
  unit 加沙箱与资源上限（不降 User）；`ZP_HOME` 在 install 与 unit 之间保持一致。
- **仓库卫生与验证**: 删除 6 个 `.bak` 文件并加入 `.gitignore`；`upgrade_sim.sh` 修掉
  WireGuard 惰性生成的旧断言并新增清单校验/回滚/hook/systemd 断言；`verify.py` 缺内核
  时默认非 0 退出（`--allow-skip` 放行）；浏览器脚本先 `require` 再起服务、异常时
  收掉子进程，修正 `.banner` / `.mini-card` 选择器；全量 pytest、Go test/vet、
  upgrade_sim 全部跑通。


### 8.111 v2.12.16: 修复沙箱白名单在缺目录机器上导致面板起不来 (502)
- **根因**: v2.12.15 给 `zeroproxy.service` 加了 `ProtectSystem=strict` + `ReadWritePaths`
  白名单。systemd 对 `ReadWritePaths` 里**不存在**的路径会让单元启动失败（必须加 `-`
  前缀才是"缺失则忽略"）。没装 ufw 的机器没有 `/etc/ufw`、`/var/lib/ufw`，升级后
  面板进程起不来，nginx 8899 于是返回 **502 Bad Gateway**。
- **修复**: 白名单里所有**可选**系统目录加 `-` 前缀（`-/etc/nginx`、nginx 运行目录、
  Let's Encrypt、ufw、`-/run`）；`/opt/zeroproxy` 保持必需（不存在应显式失败）。
- **已升级到 2.12.15 的机器**: 重新跑一次 `upgrade.sh` 即可；或先用 drop-in 临时恢复
  （见下），再升级到本版。
- **回归**: 单元字段由 `upgrade_sim.sh` 断言；systemd 的"缺失路径"行为以真机为准
  （本次真机踩到，已补注释说明为什么必须写 `-`）。


### 8.112 v2.12.17: 修复 Hysteria 2 端口跳跃被能力收窄中断 (升级在端口校验处回滚)
- **根因**: v2.12.15 给 `hysteria2.service` 加了
  `CapabilityBoundingSet=CAP_NET_BIND_SERVICE CAP_NET_RAW`。Hysteria 2 的端口跳跃
  （`listen` 逗号多端口）需要自己写 nftables/iptables 的 UDP REDIRECT 规则
  （`CAP_NET_ADMIN`）。能力被收掉后 hysteria 启动即退出，30001/udp 不监听；apply 的
  端口复查判红，`upgrade.sh` 于是回滚整次升级（2026-10-30 三台真机复现，
  `验证端口监听 | 以下端口未监听: Hysteria 2 30001/udp`）。
- **修复**: 去掉 `hysteria2` / `xray` / `zeroproxy-wg*` 的 `CapabilityBoundingSet`；
  `hysteria2` 的 `ReadWritePaths` 补上 `/run`（端口跳跃在没装 `nft` 的机器上会退回
  `iptables -w`，需要写 `/run/xtables.lock`）。文件系统沙箱（`ProtectSystem=strict` +
  `ReadWritePaths`、`PrivateTmp`、`ProtectHome`）与 `NoNewPrivileges=yes` 全部保留；
  内核网络能力不再收窄——这类依赖随上游版本演化，收窄的风险大于收益。
- **可观测性**: apply 端口校验失败时，结论里直接附 `journalctl -u xray/hysteria2`
  排查入口，不再只给"端口未监听"。
- **回归**: `upgrade_sim.sh` 把断言改成"这些单元不得做能力收窄"，防止再被加回来；
  全量 pytest、Go test、upgrade_sim 全绿。


### 8.113 v2.12.18: 三轮代码审计与修复 (竞态 / 注入 / 供应链 / 数据降级 / 锁)
- **竞态与数据一致性**: 后台落地闭环的收尾不再整份回写旧快照 —— 逐层只合并本次真正改过的
  叶子字段, 落地那 2-4 秒里用户在面板上点的开关不会再被静默覆盖 (`write_xray_config` 也
  不再顺手 `save_state`); WireGuard 回执改为合并式落盘 (锁外 `ufw` 最长 25 秒的窗口)。
- **注入 / 凭据边界**: WireGuard 客户端**改名**不再绕过名字净化 —— 名字会进 `wg0.conf` 的
  注释行, 换行能在 `[Interface]` 段注入 `PostUp`, 而 `wg-quick up` 以 root 执行它;
  VLESS UUID 改为**随机生成**, 不再由管理员口令做单轮 SHA-256 派生 (UUID 随每条订阅链接
  发给每个客户端, 等于把口令的快速哈希交出去, PBKDF2 那 12 万次迭代被完全绕过);
  口令哈希串改为记录迭代次数 (`pbkdf2$<iters>$<salt>$<digest>`), 老格式继续可验证。
- **崩溃面**: `/sub/<非 ASCII>`、`/c/<非 ASCII 配对码>` 不再 500; `restore` 校验
  `chain.entries` 的每个元素 (混进空 dict 会让仪表盘/诊断永久 500), 且**失败回滚真的会触发**
  (此前 `apply.reapply` 用 `add_step` 吞掉每步异常、自己从不抛, 那段回滚是死代码);
  未知节点 id 不再让仪表盘 500; state.json 字段类型被外部改坏时退化为默认值, 而不是每个
  已登录请求 500 (`"sessions": "abc"` 以前就是全站 500); 超深嵌套 state 不会让面板再也存不了盘。
- **配置落盘原子性**: `config.json` / hysteria YAML / nginx 配置改为 tmp + fsync + rename ——
  写一半崩溃不再留下半份配置 (那会让 Xray / Hysteria 2 起不来, 而这台机器往往就是用户唯一出口)。
- **锁**: 同一线程嵌套 `config.locked()` 不再自死锁 (flock 按**打开文件描述符**上锁,
  RLock 可重入不代表 flock 可重入) —— `python -m zeroproxy.apply` 这类"持锁跑完整闭环"的
  路径不再有卡死风险。
- **WireGuard 脚本**: `reload.sh` / `userspace-up.sh` 在 IPv6 关闭 (默认) 时生成的是字面量
  `{INTERFACE}` —— "关闭 IPv6 后清理旧 v6 地址"从来没有生效过, 每次 reload 还会往 journal
  丢一条 `Device "{INTERFACE}" does not exist`; 已修并加 `sh -n` 回归。
- **数据面降级**: dae 的 `geo=0` 降级配置不再引用 `geoip:private` (dae 读不到 geoip.dat 时是
  **整份配置校验失败**, 而"面板还没准备好数据文件"正是降级分支唯一的场景), 私有地址改用
  显式 CIDR; 分流数据下载必须收满 `Content-Length`, 半个 `geosite.dat` 不再被当成新鲜缓存
  用满 7 天 (mihomo 读不了数据文件 = 整份配置起不来); dae 缓存按架构**整段**匹配 (请求
  `mips` 不再拿到 `mipsle` 二进制) 且改为原子写。
- **回归**: 全量 pytest 486 项通过; 新增 20 条针对性用例 (坏 state 韧性 / 嵌套锁 / 原子写 /
  落地并发语义 / WG 脚本占位符与注入 / UUID 随机性 / 口令哈希版本化 / dae 降级)。
  三轮审计的完整记录见 `docs/BUG_REPORT.md`、`docs/FIX_REPORT.md`、`docs/SECOND_PASS_REPORT.md`。


### 8.114 v2.12.19: 收口二轮遗留项 (匿名放大面 / 缓存语义 / 日志脱敏 / 注入)
- **`/c/btf` 匿名放大面**: 上一版把它从"请求线程里同步跑 110 秒"改成了后台取, 但后台
  任务的 key 直接由 `?kver=&arch=` 构造 —— 不限长、不设上限、而且每个新 key 都会起一个
  线程去打一次**未认证**的 GitHub API。`for i in $(seq 200); do curl ...&arch=a$i; done`
  就能在几分钟内把未认证配额打满(60 次/小时), 让真实装机的 BTF 全部 503。现在:
  `kver`/`arch` 走字符集+长度白名单; 状态表上限 32 条(超出丢最旧的已结束项);
  后台抓取并发上限 2; 上游资产清单加 10 分钟 TTL 缓存 —— "只问一次"这句注释终于成立。
- **缓存语义各自失效**: `perf_cached_file` 以前只看 `os.path.exists` → 0 字节 / 截断 /
  **旧版本**的 `.gz` 都会被发出去, 路由器 `gunzip` 失败而 `perf_ready` 还说"已缓存",
  于是永不重下; 现在按"体积门槛 + gzip 魔数"判定, 且只认架构整段匹配的文件。
  `GEO_TTL` 以前是死代码(`ensure_geo_async` 一见到文件就 `ready`), 分流数据会一直停在
  装机那天的快照; 现在"有文件但过期"也会去后台换新。
- **摘要锚点按版本生效**: 固定摘要表是照 `v1.19.32 / v2.1.1` 抄的, 用
  `ZP_CORE_VERSION` / `ZP_PERF_VERSION` 换版本后, 以前拿旧摘要比新字节 —— 每个镜像都被
  判"摘要不一致 (可能被替换了)", 新版本永远取不到, 而且和真投毒长得一模一样。
  现在按"这一档没有可信锚点"如实记日志, 完整性交给体积 + `Content-Length` / `size` 闸门。
- **完整性**: 内核与 BTF 的下载循环补上 `Content-Length` 收满校验(以前只有分流数据那条
  有); dae 的 tar.xz 解包加体积上限(压缩炸弹能把 data 盘写满); 下载临时文件改成
  `<dst>.part-<pid>-<tid>` 唯一名 —— 看门狗重起一轮时, 旧线程的 `finally` 不会再删掉
  新线程正在写的文件。
- **访问日志脱敏**: 域名 80 端口那个 `server` 块是**唯一**没套 `if=$zeroproxy_loggable`
  的块, 而它恰恰是明文入口:`?k=<设备 secret>` / `?token=<引导令牌>` 会按发行版默认
  combined 格式原样落进 access.log。已补; 同时没有域名时不再生成 `server_name ;` /
  `https:///panel` 这种语法非法的配置, `http://域名/panel/` 也不会再被跳到
  `/panel/panel/`(以前会 404)。
- **注入**: 设备名/节点名前缀来自外部(`/c/pair` 的 model/hostname), 会拼进订阅 YAML 的
  `# ...` 注释行 —— 名字里的换行能跳出行注释插入**真正生效的顶层键**。已按控制字符净化。
- **其它**: `_SHA_CACHE` 保留最近 8 条(以前只留 1 条, 四个匿名端点交替请求让它永不命中,
  每个请求都在请求线程里重算 2-20 MB 的 sha256); `/c/ui/{name}` 缺文件时 404 而不是 500;
  21 处 import 期 `int(os.environ.get(...))` 统一走 `_env_int()` —— 写错一个环境变量不会
  再让面板起不来 (systemd 只会一直 Restart 循环 + 502)。
- **回归**: 全量 pytest 492 项通过; 新增/改写 12 条用例(BTF 不再同步取件与 key 收窄、
  性能内核缓存语义、分流数据过期刷新、明文入口脱敏与跳转、设备名注释注入、无域名配置合法性)。


### 8.115 v2.12.20: 修复面板内升级卡在"升级任务已排队" (PrivateTmp 与暂存脚本)
- **现象**: 面板上点「检查更新 → 立即升级」, 进度永远停在 `升级任务已排队, 正在准备…`,
  面板版本也不变 (真机 v2.12.17 → v2.12.19 复现); 按钮还被锁住, 提示"升级进行中"。
- **根因**: v2.12.15 给 `zeroproxy.service` 加了 `PrivateTmp=yes` —— 面板进程看到的 `/tmp`
  是**它自己的私有 tmpfs**; 而面板内升级是用 `systemd-run` 起一个**独立单元**去跑
  `upgrade.sh`, 那是另一个 mount namespace, **看不到**面板私有 `/tmp` 里的暂存脚本。
  于是 `bash /tmp/zeroproxy-update-xxxx/upgrade.sh` 直接
  `No such file or directory` (退出码 127)。这个失败格外隐蔽: 脚本一行都没执行, 所以它
  自己写不了失败状态, 面板就永远显示"已排队"; 而 `is_running()` 又把 `queued` 也按 1 小时
  算"还在跑", 按钮于是点不动。
  (v2.12.15 之前升级过的机器不受影响 —— 那时面板单元还没有 PrivateTmp, `/tmp` 是共享的;
  正是"上一次升级换上了新单元, 这一次才踩到"的时序。)
- **修复**: 暂存脚本改放 `$ZP_HOME/data/update-run/run-<随机>/` —— 面板可写(在
  `ReadWritePaths` 里)、独立单元可见、不受 PrivateTmp 隔离; 仍然复制成新 inode 执行
  (避免"脚本覆盖自己导致 bash 读串"), 收尾由脚本按新路径清理, 旧 `/tmp` 遗留照旧 prune。
- **兜底与可观测性**: `queued` 超过 2 分钟不再算"进行中"(`QUEUED_GRACE`), 界面直接给出
  "升级没能启动"和一句可以照抄的自救命令 `cd /opt/zeroproxy && bash upgrade.sh`;
  `upgrade.sh` 现在一进来就先写一次 running 状态, 让"脚本没起来"与"某一步失败"可区分。
- **已经卡住过的机器**: 面板内升级要**先**得到这个修复才可能工作 —— 到服务器上跑一次
  `cd /opt/zeroproxy && bash upgrade.sh`(命令行路径不经过 systemd-run, 一直是好的),
  升到本版之后面板按钮就恢复了。旧的失败状态会被脚本自己覆盖, 不必手工删。
- **发布清单**: 补齐 `SHA256SUMS`。v2.12.18/19/20 改了 19 个文件却没重跑
  `scripts/gen_sha256sums.sh`, 于是 upgrade.sh 在"代码包 SHA256SUMS 校验失败"处中止并
  回滚(真机复现)。现新增一条测试: 清单与工作树不同步就红 —— 以后忘了这件事会在本地
  失败, 而不是等用户点升级。
- **回归**: 全量 pytest 495 项通过; 新增用例: 暂存脚本必须落在 `$ZP_HOME` 内且不是原地
  执行、`queued` 超时后 `is_running()` 必须为假(界面不再被锁死)、`SHA256SUMS` 与代码同步。


### 8.116 v2.12.21: Universal Deep Link 一键唤醒导入 + AI/流媒体解锁与出口纯净度探针 + Reality 伪装智能寻优 (Auto-Hunter)
- **Universal Deep Link 一键唤醒导入**:
  - 针对主流科学上网客户端深度集成官方 URL Scheme (Clash Verge/Nyanpasu 的 `clash://`、sing-box 的 `sing-box://`、Shadowrocket 小火箭的 `shadowrocket://`、Surge 与 Quantumult X 等)。
  - 面板订阅卡片新增「一键导入」按钮，点击直接唤起本地对应客户端 App 并完成配置填充与更新，从原先复制链接、打开软件、粘贴、保存的 5 步交互压缩至 1 步秒级导入。
- **AI / 流媒体解锁 & 出口纯净度实时探针**:
  - 新增 `/api/probe/unlock` 接口与面板「出口质量与解锁诊断」卡片，以非阻塞协程池实时测试当前服务器出口对主流大模型 (OpenAI/ChatGPT、Claude、Google Gemini) 以及流媒体平台 (Netflix 原生完整片库 vs 仅自制剧、YouTube Premium、Google NCR 未送中判定) 的连通性与解锁状态。
  - 自动抓取出口公网 IP 与归属信息，配合 60 秒内存防刷缓存与离线测试模式保护。
- **Reality 伪装目标智能寻优与自愈 (Auto-Hunter)**:
  - 针对 REALITY 服务端 8KB 证书链缓冲上限设计了证书体积与 TLS 1.3 握手实时探测引擎。
  - 内置精选高可用紧凑证书池 (Apple iCloud、Apple CDN、iTunes、Yahoo、Cloudflare Anycast 等)，新增 `/api/reality/candidates` 与 `/api/reality/auto-dest` 接口。
  - 面板高级设置提供「✨ 智能寻优伪装 (Auto-Hunter)」按钮，一键测速并自动原子切换至最低延迟且证书安全 (<=8KB) 的最佳伪装目标并热重载生效。
- **发布清单与测试**:
  - 重新生成根 `SHA256SUMS`，保持发布清单与代码提交一致。
  - 全量回归测试通过，新增 deep_links、unlock_probe、reality_candidates 与 auto_dest 对应单元测试用例。


### 8.117 v2.12.22: 修复配置重载时后台预热的时序竞争 (Race Condition)
- **时序竞争问题修复**:
  - 故障现象：在升级或保存配置重载服务时，操作记录中偶发记录一条红色报错 `链路预热失败 chain_warmup_failed 8443 ↶ 0.0s (入口没在监听 (ConnectionRefusedError: [Errno 111] Connection refused))`，但几百毫秒后核心服务其实完全正常。
  - 根因：`systemctl restart xray` 是 systemd Simple 服务且前置了 `geodata guard` 自愈脚本，在端口正式调 `listen()` 之前进程还在初始化。紧随其后的后台预热线程连接回环 `127.0.0.1:8443` 时，因缺少端口就绪等待直接撞上 Linux 内核网络栈的瞬间 RST（0.0s 触发 ConnectionRefused），导致误判失败并提前中断预热。
  - 解决方案：在 `chain.py` 的 `_warm_one()` 中引入端口就绪等待机制（在总预算内提供最多 6 秒、步长 0.2 秒的自适应重试轮询），彻底消除服务启动初期回环 RST 引起的假阳性误报，同时保证 Reality 冷启动预热真正生效。
- **发布清单与回归测试**:
  - 重新生成 `SHA256SUMS` 清单。
  - 新增 `test_warm_one_retries_and_succeeds_when_port_listener_delayed` 与 `test_warm_one_fails_after_timeout_when_port_never_listens` 单元测试。


### 8.118 v2.12.23: 修复 Xray 顶层 DNS 顺序导致的出网解析假死与时间对齐强化
- **DNS 解析优化与防假死**:
  - 故障现象：客户端测速显示正常延迟（195ms / 193ms），但切换到 VLESS Reality / XHTTP 节点后国外网络无法访问（超时转圈），而国内网络（因直连规则）正常。
  - 根因：Xray 顶层 `dns.servers` 原先将 `1.1.1.1` 与 `8.8.8.8` 置于 `localhost` 之前。在部分海外云服务商或安全组下，对外公网 UDP 53 请求被机房静默丢弃，导致内置 DNS 模块逐级等待超时（每级 5s），浏览器端直接触发 ERR_CONNECTION_TIMED_OUT。
  - 解决方案：将 `localhost` 系统解析器（通过 `/etc/resolv.conf` 走云主机内网 DNS）提升为第一优先级，配合 `queryStrategy: UseIPv4` 达成 0.1ms 级极速出站解析，保留公共 DNS 作为备选。
- **Reality 时钟对齐强化**:
  - 生产环境配置落地阶段自动尝试启用 `timedatectl set-ntp true`，杜绝宿主机时间漂移超过 120 秒触发 Reality 强制回落至伪装网站（Fallback）。
- **发布清单**:
  - 重新生成 `SHA256SUMS` 清单并完成测试回归。


### 8.119 v2.12.24: 修复升级 Hysteria 2 内核文件名错误与界面假回滚告警
- **Hysteria 2 资产匹配与下载修复**:
  - 故障现象：在面板勾选「同时升级 Xray / Hysteria 2 内核」时，第 9 步提示「升级失败: 升级 Hysteria 2，下载失败, 已保留现有版本 · 代码已自动回滚到升级前版本」。
  - 根因分析：
    1. 官方 `apernet/hysteria` 发行版为单可执行 ELF 二进制文件（例如 `hysteria-linux-amd64` / `hysteria-linux-arm64`），而旧版 `upgrade.sh` 误写为 `hysteria-linux-$ARCH.tar.gz`，导致向 GitHub 发送请求时返回 404；且随后的提取逻辑调用 `tar -xzf` 也会因格式不匹配而崩溃。
    2. 缺失官方 CDN 兜底逻辑，若 GitHub 镜像遇到网络抖动或限流便直接中断。
  - 修复方案：
    1. 修正 `upgrade.sh` 与 `install.sh` 中的 Hysteria 资产名称为单二进制 `hysteria-linux-$HY_ARCH`，规范化 CPU 架构映射。
    2. 增加 Hysteria 官方 CDN `https://download.hysteria.network/app/latest/$HY_ASSET` 作为备选快速源。
    3. 升级前先对二进制执行 `hysteria version` 进行可执行与格式校验，验证通过后安全原子替换，兼顾兼容 legacy tar 包提取。
- **状态报告与回滚信息准确性改进**:
  - 根因：旧版 `update.js` 在升级失败横幅中硬编码了「代码已自动回滚到升级前版本」，但若仅是可选内核二进制下载未果、现有核心与新版面板代码均完好运行（`PANEL_READY=1`），该提示与实际状态矛盾。
  - 修复方案：
    1. `upgrade.sh` 与 `update.py` 引入显式 `rolled_back` 状态布尔字段，严格在实际执行 `rollback()` 时才标记为 true。
    2. 完善收尾判据：当核心面板已正常就绪且无回滚发生时，若仅可选内核步骤下载告警，整体状态标记为 `success (部分可选步骤有告警)`，面板给出带警示标记的正常升级完成状态并触发自动重载，避免阻断升级。
    3. 前端 `update.js` 仅在 `rolled_back: true` 时渲染回滚提示。
- **发布清单与回归测试**:
  - 重新生成 `SHA256SUMS` 清单。
  - 新增 `test_hysteria_core_upgrade_and_install_asset_structure` 测试用例。


### 8.120 v2.12.25: 修复内核升级验证与自举生效版本通道
- **内核验证免疫 `/tmp` noexec 隔离**:
  - 在升级和安装 Hysteria 2 二进制时，先行复制到目标目录 `/usr/local/bin/hysteria.tmp` 进行版本验证后再原子替换为正式路径，彻底避免部分系统 `/tmp` 挂载 `noexec` 或受限权限导致合法二进制调用 `version` 报 126 Permission denied。
- **发布更新通道以使 v2.12.24 修复自举生效**:
  - 部署架构特性：面板内升级由启动前暂存的旧脚本负责拉取与替换新代码。因 v2.12.23 升至 v2.12.24 阶段执行的仍是 v2.12.23 的旧脚本进程，现升级至 v2.12.25 可直接由已安装就位的 v2.12.24 全新修复脚本执行，完整闭环内核升级。
- **发布清单**:
  - 重新生成 `SHA256SUMS` 清单。


### 8.121 v2.12.26: 修复 Xray 26+ Reality 客户端版本门禁导致节点无法出网
- **修复 Reality 节点静默回落与外网无法连接故障**:
  - **根本成因**: Xray-core 26.x (如 26.7.11 ~ 26.10.29+) 强化了 REALITY 握手版本门禁逻辑。若服务端 `realitySettings` 中 `minClientVer` 留空 `""`，服务端将默认按自身高版本 (>= 26.10.29) 强制判定；Shadowrocket 或未上报新版特征的移动端客户端在握手阶段被判定为不匹配，连接被静默回落 (fallback) 至 `dest` 伪装站点。因此在客户端测速时能收到伪装目标返回的 TLS 延迟响应 (如 195ms)，但传输真实代理流量时被伪装站掐断重置，表现为节点外网无法访问、国内走直连规则正常。
  - **解决方案**: 在服务端 `xray_config._reality_settings` 中显式指定 `"minClientVer": "0.0.0"`，彻底禁用高版本强校验门禁，允许 Shadowrocket 及各客户端平滑完成 REALITY 握手与外网代理。
- **发布清单与测试回归**:
  - 同步更新测试用例断言与发布完整性校验清单 `SHA256SUMS`。


### 8.122 v2.12.27 (客户端 v1.4.46): 修复路由器端客户端一键更新识别 servers/ 凭据与退出码 1 故障
- **修复路由器端一键更新卡在「接入账号」报错退出码 1**:
  - **根本成因**: 路由器客户端引入多服务器聚合架构后，`agent.sh` 会将初次装机生成的单个 `device.json` 自动归档为 `device.json.migrated`，并在 `servers/*.json` 下独立维护每台面板的接入凭据。然而在安装脚本 `router-install.sh` 的 `pair()` 逻辑中，此前仅硬编码检测旧版单文件 `device.json`；当用户在路由器网页管理界面点击「更新客户端」时（更新模式无配对码），因找不到 `device.json` 而误判为“未接入过任何面板”，随即中断退出（退出码 1），界面显示卡在「接入账号」。
  - **解决方案**:
    1. 升级 `router-install.sh` 中的凭据检测机制：依次按多服务器清单匹配当前面板 `servers/<key>.json`、遍历 `servers/*.json`、单文件 `device.json` 以及归档文件 `device.json.migrated` 全链路检索现有凭据；
    2. 在更新模式或已有有效凭据时，平滑沿用现有凭据并自动确保当前面板在 `servers/` 下条目完整，彻底杜绝无配对码更新时的假性未接入报错。
- **版本对齐与发布清单**:
  - 路由器客户端版本由 `v1.4.45` 升级至 `v1.4.46`，面板版本升至 `v2.12.27`。
  - 重新生成 `SHA256SUMS` 发布清单。


### 8.123 v2.12.28 (客户端 v1.4.47): 修复 Mihomo (Clash) 订阅节点中误传 fingerprint: chrome 导致配置校验失败
- **修复路由器端拉取配置报错 `fingerprint is used for TLS certificate pinning`**:
  - **根本成因**: 在 Mihomo (Clash.Meta) 核心中，`client-fingerprint` 专用于指定浏览器 uTLS 伪装指纹 (如 `chrome`), 而 `fingerprint` 仅用于指定证书公钥 SHA-256 Pinning 散列。此前在生成 Clash 节点配置时同时注入了 `fingerprint: "chrome"`，导致路由器端内置的 Mihomo 核心 (v1.19+) 在 `拉取配置` 执行 `mihomo -t` 语法检测时报错并拒绝加载 (`proxy 4: fingerprint is used for TLS certificate pinning`)，安装与更新流程因此在拉配置环节中断。
  - **解决方案**: 在 `share_links._clash_proxy()` 中移除各代理节点的 `fingerprint: "chrome"`，保留规范标准的 `client-fingerprint: "chrome"`。
- **版本对齐与发布清单**:
  - 路由器客户端版本由 `v1.4.46` 升级至 `v1.4.47`，面板版本升至 `v2.12.28`。
  - 重新生成 `SHA256SUMS` 发布清单并对齐单元测试。


### 8.124 v2.12.29: 支持 AmneziaWG 协议与抗 DPI 混淆配置
- **WireGuard 抗 DPI 流量混淆与协议对抗升级**:
  - **背景与目标**: 原版 WireGuard 虽然握手轻量高效且具备内核级性能，但其固定的数据包头（如 4 字节消息类型 0x01/0x02/0x03/0x04）及握手包固定长度（Initiation 148 字节、Response 92 字节）在现代深度包检测 (DPI) 面前特征极其明显，极易遭遇针对性握手阻断或主动探测干扰。
  - **解决方案**: 深度集成 AmneziaWG (AWG) 混淆扩展机制：
    1. **核心混淆参数引擎**: 引入垃圾包数量与大小范围 (`Jc`, `Jmin`, `Jmax`)、握手包随机填充 (`S1`, `S2`) 以及四大报文类型的自定义魔数头 (`H1~H4`)，彻底抹除 WireGuard 经典握手特征。
    2. **服务端自适应运行时**: 系统启动脚本动态检测宿主机 `awg-quick` / `amneziawg-go` 工具链；检测通过且启用混淆时无缝切至 AWG 驱动，若未安装或未开启则平滑降级至原生 `wg-quick` / `wireguard-go`，并提供完整的依赖安装指引。
    3. **客户端配置双轨分发**: Web 面板与订阅接口支持一键重新生成随机混淆参数；节点导出支持 AWG 专属模式（兼容 Shadowrocket、sing-box 1.10+、AmneziaVPN）与标准 WG 模式（兼容官方 WireGuard App 与 GL.iNet 等硬路由），严格隔离未知语法字段以避免客户端配置解析错误。
- **配置持久化与发布清单**:
  - `state.json` 架构规范升级至 schema v7，兼容无缝升级并注入默认审计动作。
  - 重新生成 `SHA256SUMS` 校验清单并全面回归测试。


### 8.125 v2.12.30: 修复前端模块语法错误导致页面卡在「正在连接面板」
- **修复前端 ES 模块语法解析错误故障**:
  - **根本成因**: 在 `v2.12.29` 中修改 `wireguard.js` 节点渲染函数时，底部残留了一段冗余的代码块片段，导致浏览器在导入原生 ES 模块时抛出 `SyntaxError: Unexpected token '<'`。该错误中断了前端主入口 `main.js` 的装配与 `boot()` 引导流程，页面路由无法执行，导致界面永久停留在初始骨架屏「正在连接面板…」且无法响应。
  - **解决方案**:
    1. 清除 `wireguard.js` 中多余的悬空模板代码片段，使用 `node --check` 遍历检验前端全部 ES 模块语法；
    2. 优化 `diag.js` 局部容器为规范的 `mini-card` 语义样式类，满足前端 CSP 无内联样式约束；
    3. 升级版本号至 `v2.12.30`，自动更新静态资源缓存路径 `/static/v2.12.30/`，确保浏览器跳过旧版缓存并正常完成首屏初始化。
- **发布清单与测试回归**:
  - 重新生成 `SHA256SUMS` 清单。
  - 补齐前端 JS 语法全量自动化检测与回归测试。


### 8.126 v2.12.31: 分流模板体系重构升级 —— AI/流媒体专线解耦、用户自定义分流规则与实时命中自测器
- **出站策略组业务场景精细化与智能平铺自愈**:
  - **背景与痛点**: 原分流模板中仅有一个大一统的 `🌍 落地节点`，将 OpenAI/Claude、Netflix/YouTube 与纯净度风控平台强行绑定在一起。导致用户若将落地设为美国高延迟家宽链，看 4K 流媒体极慢；若设为香港直连，AI 又频遭地域拦截。
  - **改进方案**:
    1. 解耦出 `🤖 AI 服务` (覆盖 OpenAI/Claude/Gemini/Cursor/Grok) 与 `🎬 国际流媒体` (覆盖 YouTube/Netflix/Disney+/Spotify) 独立策略组；
    2. 策略组级联行为: 有链式中转时，AI 组自动绑定落地节点（≥2 条启用 `url-test`），流媒体组优先纳入所有代理节点并默认接入自动优选；无链式节点时优雅兜底至 `🚀 节点选择`，保证单机 0 配置体验零受损；
    3. Clash/Mihomo、sing-box 与 dae (eBPF) 路由器端三端语义同步对齐。
- **轻量级用户自定义分流规则引擎 (Layer 0.5 绝对控制权)**:
  - 在 `state.json` 的 `routing.custom_rules` 中支持用户自由定义 6 类动作（直连 `direct`、拦截 `block`、AI 专线 `ai`、流媒体 `streaming`、落地 `landing`、主代理 `proxy`）；
  - 支持域名、子域名与 IP/CIDR 网段，自动执行协议清洗与安全规范化；
  - 优先级置于 Layer 0.5（紧跟管理面直连之后，早于常规广告与 geo 规则）；
  - 0 毫秒极速热生效，修改后即刻同步至订阅与客户端，不触碰服务端核心进程，不产生系统重启。
- **分流模板扩充与实时命中自测器**:
  - 升级模板矩阵至 4 档: `smart` (经典智能)、`precision` (业务精细)、`global` (全局代理)、`direct` (全部直连)；
  - 面板新增 `GET /api/routing/test` 模拟测试接口，用户可在前端实时输入域名或 IP 查询分流走向与命中原因，彻底消灭“不知道网站为什么卡或打不开”的排障盲区；
  - 前端界面新增卡片式自定义规则编辑器与实时测试工具，严格符合 CSP 无内联样式标准。
- **发布清单与回归测试**:
  - 运行 `scripts/gen_sha256sums.sh` 同步全量文件校验摘要清单；
  - 新增精细模板、自定义规则持久化及路由模拟器等全套自动化测试用例，全量回归测试通过。


### 8.127 v2.12.32: 广告拦截与防护体系深度重构 —— 三维防护矩阵、防误杀白名单与客户端规则自适应
- **三维防护矩阵与规则粒度细化**:
  - **背景与痛点**: 原系统仅依赖单一的 `geosite:category-ads-all` 开关，缺乏对国内 App 滥用的埋点遥测、设备指纹追踪以及网页挖矿威胁的针对性防护；且订阅生成未关联 `block_ads` 开关状态，导致客户端无法灵活控制。
  - **改进方案**:
    1. 构建三维立体防护矩阵：商业广告拦截 (`block_ads`)、隐私遥测与数据防追踪 (`block_tracking`，覆盖友盟/极光/Sensors/Adjust/Appsflyer/Windows/Apple遥测)、恶意软件与挖矿脚本防护 (`block_malicious`，覆盖 Coinhive/挖矿/C2威胁)；
    2. 内置开箱即用高频商业广告 SDK 与隐私追踪核心域名库，在无 geo 数据文件或降级模式下依然保持精准拦截；
    3. Clash、sing-box、Xray 与 dae (eBPF) 四端分流规则全面联动，完美支持用户独立开关每档防护。
- **智能防误杀放行白名单 (Anti-False-Positive Allowlist)**:
  - 在 `geodata.ad_allowlist` 中提供高优先级白名单放行机制，彻底解决广告拦截误伤正常电商返利、Google 购物搜索、Apple 测速及企业认证等业务域名的顽疾；
  - 白名单规则在 Clash、sing-box、Xray 及 dae 中均先于广告/黑洞拦截生效，保障关键业务 100% 直连畅通；
  - 前端界面提供一键预设徽标（+Google推广、+Apple诊断、+微软更新、+电商返利），免去繁琐手动输入。
- **客户端策略组与分流模拟自测联动**:
  - Clash/Mihomo 的 `🛑 广告拦截` 策略组正式接入 `REJECT-DROP` 静默丢弃策略，彻底解决移动端 App 遇到 TCP RST 时持续疯狂重试导致开屏白屏卡顿的顽疾；
  - 分流模拟测试器 (`/api/routing/test`) 深度打通广告与白名单判断，输入广告域名直观呈现拦截类别与原因，输入白名单域名即刻呈现放行状态；
  - 前端 UI 全面升级并严格遵照 CSP 零内联样式要求。
- **发布清单与测试套件**:
  - 运行 `scripts/gen_sha256sums.sh` 重建全量文件指纹清单；
  - 新增三维防护与白名单放行优先权的端到端自动化测试套件。


### 8.128 v2.12.33 (客户端 v1.4.48): 路由器端功能技术逻辑深度重构与现代 UI 布局全新升级
- **现代 Apple HIG 玻璃拟态设计与响应式 5 大分栏布局**:
  - **设计系统升级**: 采用纯原生现代 CSS/JS 构建，无任何第三方重型框架依赖，整套页面尺寸保持在数十 KB 极轻量级别，低内存/低闪存的入门级嵌入式路由器也能瞬间渲染；
  - **视觉层次与动效**: 引入玻璃拟态磨砂卡片（`backdrop-filter: blur(16px)`）、微质感边框渐变、状态呼吸指示灯，全自动适配深浅双色主题；
  - **分段标签导航**: 划分为「控制概览」、「节点路线」、「设备监控」、「网络体检」与「系统日志」5 大独立交互视界，彻底解决此前单页长滚动的拥挤与杂乱。
- **功能技术逻辑突破**:
  - **三档分流策略实时切换**: 仪表盘提供「智能分流 (Rule)」、「全局代理 (Global)」、「全局直连 (Direct)」卡片式选择器，毫秒级热更新内核分流模式，无需重启代理服务；
  - **出海路线透视、动态切换与一键低延迟测速**: 自动聚合订阅节点与策略组，支持在界面中一键切换活跃节点，并支持逐节点或一键全部测速（根据延迟时间智能呈现绿/黄/红测速状态药丸）；
  - **实时网络流量与速率看板**: 实时计算 WAN 接口上下行吞吐速率（KB/s、MB/s），直观展示透明代理数据包处理计数与转送总流量；
  - **局域网设备在线透视**: 自动扫描并解析 OpenWrt 系统 DHCP 租约与 ARP 映射表，清晰呈现家庭各连网终端的主机名、局域网 IP 与 MAC 硬件标识；
  - **真机网络体检 Web 化 (Doctor Diagnostics)**: 将广受好评的 `zeroproxy doctor`、基准测速 (`bench`) 与防火墙快照还原校验 (`revert`) 直接集成入 Web 界面，点击即可发起端到端排障体检。
- **多端契约与发布验证**:
  - `cgi`、`serve.go` (zpcore) 与 `runtime/cli` 保持 100% 动作契约一致；
  - 重新编译全架构 Go 控制面二进制（arm64、armv7、armv6、amd64、mips、mipsle），并通过全套自检；
  - 运行 `scripts/gen_sha256sums.sh` 同步全量文件校验摘要清单；
  - `test_devices.py`（124 项测试）与前端/运行时测试全部通过。


### 8.129 v2.12.34 (客户端 v1.4.49): 路由器端面板订阅接入重构、智能命令解析与交互体验全面革新
- **节点订阅源与软件升级职责清晰解耦**:
  - **背景与痛点**: 原「接入的面板服务器」卡片右上角放置「更新客户端」按钮，将全量软件重装升级与节点订阅拉取混淆；用户在试图刷新节点或更换服务器时无所适从；
  - **交互与布局重构**: 将「更新客户端」完全剥离并迁移至独立的「客户端软件维护与升级」专属卡片，保留全量升级状态机与断言；原卡片升级为「节点订阅源 (面板服务器)」，配置明确的「同步订阅节点」操作入口。
- **直观易懂的服务器多源卡片与主控标识**:
  - 彻底去除内部无意义的 `us_i3_pub_panel` 等内部 slug 标识与原始哈希调试串，规范呈现面板服务域名、挂载路径与脱敏设备 ID；
  - 智能解析当前主控制面板 (`panel.base`)，在多源接入时醒目展示「主控制面板」与「聚合订阅源」徽标状态；
  - 每个订阅源卡片提供独立的「同步节点」与带风险等级评估的「移除」按钮。
- **零挫败感的智能配对命令提取与剪贴板一键粘贴**:
  - 用户从面板管理页复制的安装命令通常包含 `curl -sSL ... | sh` 或 `wget ...` 等复杂 shell 管道；以往粘贴后直接报错。现增加正则智能解析器，自动清洗并提取短链 `https://.../c/...`；
  - 提供「📋 粘贴」一键操作（调用剪贴板 API 并自动触发清洗），在输入框下方实时提供「✓ 识别到配对链接」预览；
  - 优雅处理「更换主控制面板」与「作为多源节点聚合接入」的意图分流，彻底杜绝 CLI 模式下未带 `--replace` 导致的静默报错与困惑。
- **全架构构建与全量测试验证**:
  - 重新编译全架构 Go 控制面二进制（arm64、armv7、armv6、amd64、mips、mipsle），并通过全套自检；
  - 运行 `scripts/gen_sha256sums.sh` 重新同步文件指纹清单；
  - `test_devices.py`（124项）、`test_frontend_behavior.py`（13项）与 `verify.py` 全量通过。


### 8.130 v2.12.35 (客户端 v1.4.50): 路由器端面板接入指引与操作帮助保姆级升级
- **保姆级图文引导与操作指引**:
  - **背景与痛点**: 用户在路由器端后台面对「添加订阅面板」输入框时，常困惑于“这个链接该去哪里拿”、“是不是填机场的 Clash 订阅”，缺乏从服务端到路由器端的完整引导桥梁；
  - **改进方案**: 在输入表单下方内置清晰的 4 步走操作指引（登录面板 → 进入客户端页 → 点击生成安装命令 → 一键复制粘入），并深度解析常见疑问 FAQ（Clash 订阅区别、配对码 30 分钟有效期与无服务端自建指南）。
- **动态主控面板一键直达快捷通道**:
  - 路由器当前若已接入主控面板，自动在操作标题栏动态渲染「🔗 打开当前主控面板后台 ↗」直达链接，用户无需手动在浏览器地址栏反复输入服务端面板地址。
- **命令解析器深度增强**:
  - `extractPairUrl` 支持解析省略 `https://` 协议前缀的短链（如 `domain.com:8899/c/xxxx`），并优化了配对码与所属域名的即时高亮拆解预览；
- **全量发布校验**:
  - 运行 `scripts/gen_sha256sums.sh` 同步全量文件指纹清单；
  - `test_devices.py`、`test_frontend_behavior.py` 全量通过。


### 8.131 v2.12.36 (客户端 v1.4.51): 状态事务、防护与分流一致性修复

- WireGuard 修改、配置应用、恢复和到期回收共用跨线程/跨进程事务锁；忙时明确返回冲突，避免并发覆盖。
- 同步失败尝试恢复运行配置；到期回收失败重试；不再返回未提交设备的密钥。
- Xray 私网隔离和固定广告、追踪、威胁域名防护不再依赖 Geo 文件；私网规则优先于放行白名单。
- 修正 dae、Clash、sing-box 的 IPv4/IPv6/CIDR 规则和优先级；补齐 sing-box 全局模板的业务策略。
- Clash 规则与预估器共用有序规则，不伪造 Geo 命中；明确客户端选组、DNS 和性能模式的验证边界。
- AWG 导出协议必须匹配服务端；独立探测内核与用户态工具，保留零值参数，切换协议时重建接口。
- 配置生成/校验失败恢复旧文件；失败或未取得完成结果的任务不再显示成功。
- 新增行为回归及 [验证与发布说明](docs/VALIDATION.md)；GitHub Actions 配置已在本地准备，待补齐 `workflow` 写入权限后发布。


### 8.132 v2.13.0：连接场域界面升级

- 用网络、设备、分流、诊断、维护五个工作区替代长侧栏；切换时保留表单草稿。
- 网络首页新增原生 SVG 连接预览与对象检查器，使用现有节点与链式数据；选中不修改配置。
- 明确区分启用、停用、探测失败、验证过期与未验证；服务器探测不冒充设备端延迟。
- 链式出口设置沿用原有影响确认与后台应用流程；新增 ⌘K / Ctrl+K 快捷查找。
- 统一深浅主题、参数栏、节点清单、按钮与移动布局；修复长路径溢出与弹窗重开竞争。
- 新增 `scripts/field_model_check.mjs` 与 `scripts/field_ui_check.cjs`，并更新既有浏览器回归以覆盖工作区导航。
- 版本和发布完整性清单同步更新。详见 [界面升级记录](docs/UI-UPGRADE-2.13.0.md)。


### 8.133 v2.13.1：链式代理可靠性与原地配对

- 不再将远端 QUIC pin 与本机落地证书比较；保留本机证书可读性诊断。
- Reality 远端探测与正式运行共用出站生成器，保留本机主力节点预热所需的 Vision。
- 入站与 QUIC SOCKS 统一端口预留；提交阶段重查配置预留和目标去重，显式端口冲突返回错误。
- 探测结果绑定连接参数与链式路由版本；切换传输、启停和带宽变化后不继承旧成功，迟到结果不覆盖新配置。
- 严格解析完整回显 IP，支持压缩 IPv6；无效地址或包含 IP 的错误文本不再算验证成功。
- 新增 `POST /api/chain/entries/{id}/pair`：预检新码、原地更新，保留 id/名称/本机端口/启停/默认出口。应用失败尝试恢复原凭据，检测到并发修改时不覆盖。
- 链式卡片、拓扑和连接画布统一配置/验证状态，明确默认出口只覆盖四类 Xray 入站；取消未经实测的 QUIC 性能承诺。

详见 [链式代理修复记录](docs/CHAIN-REPAIRS-2.13.1.md)。


### 8.134 v2.13.2 / 路由器 v1.4.52：路由器连接场域界面

- 路由器本机管理页采用骨白、墨黑、酸柠绿主题，配套连接路径、接管详情、横向工作区、连续计数栏与深浅主题。
- 明确区分接管范围、IPv6、代理组选择、版本应用记录与出网验证；设备发现不冒充在线或代理接管证明。
- 移除上传按下载 15% 推算的显示，CGI 提供实际 WAN 收/发计数；旧接口缺字段时显示未知。
- 工作区与主题偏好跨刷新保留；策略按钮和节点测速支持键盘，状态轮询保留输入与操作焦点。
- 网络中断保留上次状态并禁用变更，恢复后先读取状态；开关提交后等待实际回报，不将请求回执当成应用完成。
- 客户端更新移到“维护”工作区；现有 LuCI 与独立 CGI 共用同一份页面，不新增路由器运行依赖。

更新顺序及验证见 [路由器配套界面记录](docs/ROUTER-UI-1.4.52.md)。


### 8.135 v2.13.2：让连接图承担路线检查与操作

- 在画布内选择路线、点击设备/入口/出口查看证据，直接进入接入、节点、落地和分流管理。
- 单节点检查不再扫描全部节点；保留检查进度、结果、过期标记与错误提示，异步结果按路线隔离。
- 区分 TCP/TLS、UDP 监听与真实出网；设备段未验证时不点亮整条路径，落地段成功不冒充入口或设备连接成功。
- 链式默认出口操作继续要求确认；精简无效留白与装饰路径。

详见 [连接图交互改进](docs/CONNECTION-FIELD-2.13.2.md)。


### 8.136 v2.13.3 / 路由器 v1.4.53：LuCI 宿主主题与尺寸适配

- LuCI 嵌入页跟随路由器的背景、文字、强调色和明暗；独立入口保留自己的主题偏好，嵌入页隐藏独立主题开关。
- 紧凑标题、导航和间距，去除嵌套的独立网页尺寸；承载页按内容自动增高和缩回，交给 LuCI 外层滚动。
- 节点读取失败时不再残留“自动选择 / 就绪”，显示状态未知并禁用全部测速。
- 更新内置承载页及离线修复缓存，避免升级后又恢复旧的固定高度页面。

需先升级服务器，再更新路由器客户端到 v1.4.53，最后强制刷新整个 LuCI 页面，详情见 [LuCI 适配记录](docs/LUCI-HOST-1.4.53.md)。


### 8.137 v2.13.4 / 路由器 v1.4.54：兼容旧 LuCI 承载页

- 在真实浏览器现场确认：内页已更新，但外层仍执行旧的 `78vh` 承载脚本，导致内容比框架高而被裁切，主题桥接未启动。
- 尺寸与宿主主题适配移入内页，即使外层沿用旧脚本，也会自动修正高度和上限，不再依赖 LuCI 先加载新承载脚本。
- 首次进入网络页也执行工作区初始化；桌面连接图压缩为三段路径，减少对开关和分流操作的挤占。
- 浏览器回归增加旧承载页、强制高度上限、Argon 式固定外壳滚动、底部可达与页面缩回检查。

需先更新服务器，再更新路由器客户端到 v1.4.54；已经打开的内页需重新加载以获取新代码。详见 [旧 LuCI 外框兼容记录](docs/LUCI-LEGACY-1.4.54.md)。


### 8.138 v2.13.5 / 路由器 v1.4.55：嵌入页内容留白

- LuCI 内页统一增加上下左右的留白：桌面左右 32px、平板 24px、手机至少 16px，同时照顾安全区域。
- 页头、导航、工作区和页脚共用内容边线；保持旧外框高度自适应与外层滚动。
- 更新后重新加载内页，验证范围见 [VALIDATION.md](docs/VALIDATION.md)。


### 8.139 v2.13.6 / 路由器 v1.4.56：代理组状态与测速修复

- 节点与测速接口透传 mihomo 原始 JSON，没有 `ok` 字段；前端现按已知响应结构兼容，仍拒绝 HTTP 失败、显式错误和无效数据。
- 规则模式优先「节点选择」组，全局模式优先 GLOBAL，不再受接口返回顺序影响；切换模式时重绘正确的候选列表。
- 正确编码含空格、中文及 emoji 的节点和组名；指定组切换失败后不再尝试修改 GLOBAL。
- 测速超时使用失败颜色，测试夹具改为真实原始响应格式，新增成功、失败恢复、组优先级及 URL 编码回归。
- GL-MT3000 实机补丁已验证节点列表恢复、页面测速返回 214 ms。需先更新面板到 v2.13.6，再更新路由器客户端到 v1.4.56。验证范围见 [VALIDATION.md](docs/VALIDATION.md)。


### 8.140 v2.13.7 / 路由器 v1.4.57：REALITY 混合握手兼容

- Clash/mihomo 订阅显式启用 `reality-opts.support-x25519mlkem768`，修复 Xray 26.11.9 与 mihomo 1.19.32 组合中 TCP REALITY、XHTTP REALITY 的认证失败；本机链式入口同步处理。
- 默认字段进入设备配置哈希，旧状态加载后触发订阅重新拉取；显式关闭选项的旧服务端兼容配置保留。
- 已记录失败的节点不再显示成尚未测速；未知原因的探测失败不再全部标成超时。
- 已在真实 GL-MT3000 上进行开关对照、物理 WAN 绑定、五协议 HTTPS 小请求与受控下载验证。短窗口通过不代表长期吞吐最优。
- 先升级面板至 v2.13.7，再更新路由器客户端至 v1.4.57 并重新加载管理页。详见 [协议审计](docs/PROTOCOL-AUDIT-2026-11-15.md)。


### 8.141 v2.13.8 / 路由器 v1.4.58：TLS 错误与日志来源修复

- curl 35 作为 TLS 握手失败保留证书验证重试，不再误报证书问题或直接跳过验证；仅明确的对端证书验证错误保留既有自签证书兼容路径。wget/uclient-fetch 的错误文本判断同步收紧。
- 性能模块使用独立日志函数，不再把普通心跳和配置更新错误标成 `zeroproxy-perf`。
- 修复 agent 文件下载丢失失败退出码、性能模块未识别 curl HTTP 000 证书错误，以及兼容重试中遗漏响应头/旧认证目标的问题。
- 心跳连续握手失败会如实记录 TLS 错误，不隐藏真实失败。日志页说明为“刷新时读取、含历史记录”，升级不删除旧日志。
- 先升级面板，再更新路由器客户端至 v1.4.58。详见 [TLS 与日志修复说明](docs/TLS-LOGGING-1.4.58.md)。

### 8.142 v2.13.9：登录与初始化配套设计

- 登录与初始化采用统一分栏布局，延续主面板米白、深绿与荧光绿视觉；手机端自动切换为单列。
- 登录支持密码显隐、大写锁定提示、原生表单与回车提交；提交期间避免重复请求，错误可聚焦、可重试。
- 初始化显示三阶段流程、真实等待与部署结果，失败后恢复填写；保留引导令牌保护和正式域名交接。
- 修正旧页面“管理员密码同时作为代理口令”的过时说明：节点凭据独立生成。登录与初始化页隐藏主机和账号详情。
- 路由器客户端继续使用 v1.4.58；详细验证见 [AUTH-UI-2.13.9.md](docs/AUTH-UI-2.13.9.md)。


### 8.143 v2.14.0：交互与功能审计修复（2026-11-16）

- 统一域名事务取锁顺序和失败回滚结果，修复空步骤失败仍提示成功、断线后用流量变化误判成功。
- 新增幂等节点设置与配置版本冲突检查；任务记录落盘并支持刷新恢复，进程重启后的未完成任务显示结果待确认。
- 区分期望与应用版本，保留最近成功配置；运行失败尝试恢复原配置并验证，可在诊断页显式恢复。
- 修正 sing-box 的复制、二维码和下载格式；设备统计区分在线、运行与接管，本机覆盖始终可见。
- 设备可显式启用独立 Xray / Hysteria 凭据；旧共享凭据保持兼容，曾缓存的共享凭据仍需轮换才能撤销。
- 首页提供事实摘要，设备增加同步详情；补齐标签、焦点保留、持久错误、任务历史、修复预览与脱敏诊断摘要。
- 目标服务检查显示 HTTP 证据、时间与位置，不将端点响应或离线演练当作服务解锁。

详见 [修复范围、兼容与验收边界](docs/INTERACTION-REPAIRS-2.14.0.md)。


### 8.144 v2.15.0：限时变更保护、规则分析与设备诊断（2026-11-16）

- 高级端口/SNI/伪装设置及域名变更由网页显式申请限时保护；应用成功后 90 秒内确认保留，超时或面板重启自动恢复并验证旧配置。失败与回滚失败持续展示，支持手动重试；检测到外部配置漂移时不覆盖。
- 自定义规则保存前分析父子域名、IPv4/IPv6 包含与重叠，按真实顺序展示优先规则；保存校验预览版本，阻止其他窗口的修改被静默覆盖。
- 客户端 v1.4.59 按用户请求执行一次固定、限时诊断，回报进程、本机 DNS、接管计数、首个 TCP 入口和 HTTPS 目标证据。结果显示时间与过期状态，拒收超时/错配/重放结果。
- 本地验证不等于真实协议握手与 LAN 接管验收；线上升级、真机出网及回滚由操作者测试。

详见 [实现范围和验收步骤](docs/INTERACTION-REPAIRS-2.15.0.md)。


### 8.145 v2.15.1：网络变更统一确认保护（2026-11-16）

- 网页的节点启停、链路增删/默认出口/配对码更新、落地端凭据、Hysteria 端口跳跃，以及 WireGuard/AmneziaWG 设置和设备授权变更，均接入 90 秒确认与后台自动回滚。
- WireGuard 候选配置和保护快照原子落盘，服务同步在配置锁外进行；回滚先取得事务锁，再恢复状态，避免与密钥/接口同步交错。
- 保留链路更新配对码原有失败补偿，明确强制添加时失败探针仍是未验证证据，避免将其误判为服务应用失败并立即删除条目。
- 临时启用、删除和轮换明确提示超时会恢复旧配置/授权；保留期间可以导出备份。旧 API 不带确认协议时兼容原流程。
- 路由器客户端保持 v1.4.59；线上真实协议握手、LAN 接管和长期稳定性仍由操作者验收。

详见 [实现范围与验收](docs/INTERACTION-REPAIRS-2.15.1.md)。


### 8.146 v2.15.2：真实内核验收与私网规则修复（2026-11-16）

- 使用官方 macOS ARM64 Xray v26.11.9 / Hysteria app/v2.14.0 执行此前 6 项跳过测试，发布资产摘要均已核对。
- 移除会被真实 Xray 拒绝的备用私网规则 `::ffff:0:0/96`；保留 IPv4 私网范围，增加实际代理流量测试，验证映射私网地址仍被拦截。
- Xray 配置校验失败时保留末尾根因，避免启动横幅挤掉真正错误。
- 新增 `scripts/real_kernel_check.py`：缺少真实内核时明确失败，可执行指定验收或完整后端回归。

详见 [真实内核验证、路由器现场证据和适用边界](docs/REAL-KERNEL-ACCEPTANCE-2.15.2.md)。


### 8.147 v2.15.3：路线检测图圆心对齐（2026-11-16）

- 圆圈按圆心对齐 SVG 坐标，修正出口节点百分比位置；不再将圆圈左上角当成连接点。
- 手机竖线及入口至出口的状态线共用圆心轴线，线宽变化时不再横移，端点与对应圆心重合。
- 以实际 SVG 路径投影和 DOM 圆心进行浏览器几何测量，覆盖宽度、像素密度、缩放与不同状态。

详见 [修复原因与验收范围](docs/FIELD-ALIGNMENT-2.15.3.md)。


### 8.148 v2.16.0：同步正确性与控制面性能（2026-11-17）

- 路由器配置应用检查重载/重启结果、控制 API 和接管现场；失败恢复旧文件及服务，关闭状态仅暂存，运行确认后才推进应用版本。
- 路由器跟随面板全局模板；本机开/关覆盖在多面板聚合后最终裁决。每台面板独立记录期望、暂存与应用版本，第二台面板变化也会触发刷新；多源节点使用经过校验的版本快照，旧快照保留供恢复。
- 仪表盘慢采集移出配置锁，节点与系统复用服务状态；流量采样合并并发、缓存失败并缩短超时。刷新采用串行调度与响应代数保护，静默刷新只更新可见工作区，任务轮询按 250ms→1s→2s 退避。
- 节点/规则集合变化可尝试受限控制器重载；监听、DNS、TUN 或未知变更继续重启，重载失败自动回退。真实内核验证保留现有本地 HTTP 流并启用新节点集合，不据此保证所有协议零断流。
- mihomo 固定 v1.19.34，同步官方八架构资产摘要；修正可能被 YAML 误读为数字的 REALITY 短 ID。
- 新增控制面故障注入与 mihomo 验收脚本。MRS 已完成独立合成规则实验，尚未替换生产规则；真实 OpenWrt、WAN 吞吐和长稳仍需现场验收。

详见 [升级范围、迁移与验证记录](docs/UPGRADE-2.16.0.md)。先升级面板，再更新路由器客户端。


### 8.149 v2.16.1：手机与电脑客户端交互修复（2026-11-17）

- 修复客户端卡片按钮禁止换行导致的越界，网格按内容宽度重排并填满可用空间；现代浏览器按行对齐卡片内容，所有操作保留至少 44px 高度。
- 客户端类型标签增加完整键盘与选中语义，静默刷新保留按钮焦点和使用步骤；外部客户端明确不提供在线状态。
- 复制失败不再误报成功；剪贴板回退正确处理弹窗内焦点。订阅缺失时禁止空操作，导入仅提示尝试唤起兼容客户端。
- Android sing-box 1.14+ 使用独立 TUN/VPN 与 DNS 配置，复制、二维码、导入和下载使用同一个专用地址；原 Linux 通用 JSON 保留 127.0.0.1:2080 本机代理方式。
- JSON 由服务器提供附件文件名，避免跨域下载时忽略 download 属性。Android 旧通用订阅需从新卡片重新复制并导入专用地址。

详见 [根因、验证矩阵与实际设备边界](docs/CLIENT-PROFILES-2.16.1.md)。路由器客户端保持 v1.4.60，本次无需更新路由器。


### 8.150 路由器客户端 1.4.61：连接与状态架构第一阶段（2026-11-19，随 v2.17.0 发布，未部署真机）

心跳传输移入 zpcore 1.4.0：面板并发、12 秒整轮网络预算、有限重试及回执校验。逐面板缓存控制意图，修复部分断线时丢失关闭意图和失败计数每轮重置。订阅下载不再刷新控制在线，运行和接管证据独立过期；开关确认避免重叠轮询及旧操作回包。六种架构制品已重建。

配置协调仍由 Shell 执行，资源下载和校验期间仍可能推迟下一次心跳；本次未宣称完成整个原生 agent 迁移。详见 [改造记录](docs/ROUTER-ARCHITECTURE-1.4.61.md)。


### 8.151 路由器客户端 1.4.62：新设备安装接入（2026-11-19，随 v2.17.0 发布，未部署真机）

安装请求增加私有请求证明和 15 分钟受限恢复，回包丢失不会重复创建设备。先检查已有能力，只补必需模块；基础代理验证后再完善控制面、界面和性能能力。运行组件与界面合包，Geo 两路并行，内核在满足校验条件时断点续传，新候选验证通过才替换工作内核。安装阶段自动显示在设备卡，终态可由后台心跳补报确认，失败时保留本机恢复脚本。

详见 [协议、失败恢复、超时预算和验收边界](docs/ROUTER-ONBOARDING-1.4.62.md)。面板与路由器客户端需要一起更新。本次未将变更部署到真实路由器，也未据隔离测试承诺实际线路安装时间或长期稳定性。


### 8.152 v2.17.0：路由器连接与安装接入架构升级（2026-11-19）

本版发布客户端 1.4.62 和 zpcore 1.4.0：有界并发心跳、逐面板控制意图、独立状态时效、可恢复配对、内核断点续传、安装资源合包、自动进度和持久回执确认。面板与路由器客户端需分别升级；只升级面板不会自动替换路由器上的运行组件。

本地验收：后端 787 项通过、8 项因缺少真实 sing-box 跳过；安装故障专项 17 项通过；浏览器 36/36；隔离路由器安装演练 201/201。真实路由器弱网及长稳尚待线上验证，详见 [安装接入记录](docs/ROUTER-ONBOARDING-1.4.62.md) 与 [连接架构记录](docs/ROUTER-ARCHITECTURE-1.4.61.md)。

升级顺序：先在面板“程序更新”升级到 2.17.0 并重新加载页面，再使用设备页提供的更新命令升级已有路由器；新路由器使用新生成的安装命令。


### 8.153 v2.17.1：AI 登录出口一致性与 DNS 防泄漏（2026-11-20）

路由器客户端更新至 1.4.63。补齐 Gemini 的 Google 登录、授权、验证码与静态资源路由；AI 与人机验证共用落地组，多链路落地从测速择优改为故障切换，减少会话中出口跳动。Clash 桌面与路由器订阅增加代理 DoH；Android 的 AI DNS 优先使用同一落地出口。

修复 TPROXY/REDIRECT 错误放行 fake-IP 网段；TPROXY 增加独立标记、双栈策略路由、LAN 接口限制与失败清理。旧固件 TCP-only REDIRECT 模式拒绝公网 UDP，防止 QUIC/STUN 直出，局域网 UDP 保留；公网语音/游戏应使用 TUN/TPROXY。direct 模板不启用该 UDP 拦截。

先更新面板，再更新路由器客户端，电脑/手机刷新完整订阅。单节点 Base64 链接无法携带 DNS/分流策略；桌面系统代理不会自动接管全系统 UDP/IPv6，需客户端 TUN/VPN。详见 [分析、验证与使用边界](docs/LEAK-PROTECTION-2.17.1.md)。本次未部署到真实服务器或路由器，也未用用户账号验证 Gemini 登录。

### 8.154 v2.18.0：Hysteria 2 拥塞控制与变更恢复（2026-11-25）

在「高级设置 → Hysteria 2 拥塞控制」可选择客户端协商或 BBR 标准、保守、激进档位。默认沿用客户端协商。显式 BBR 需要 Hysteria 2.8.0 或更新的稳定内核。切换后在 90 秒内测试并保留，未确认会自动回滚。此设置无需刷新客户端订阅。

修复服务回退时设备订阅下载版本标记，以及节点或链式操作在响应丢失后的结果确认。安装器的 `XRAY_VERSION` 现在接受带或不带 `v` 的版本号。

已用官方 Hysteria 2.14.0 实核验证四种模式的本机 QUIC 转发。上游版本、选型依据与验证范围见 [协议兼容性与发布验证](docs/UPSTREAM-PROTOCOL-2026-11-25.md)。

### 8.155 v2.19.0：服务核心独立升级

运行状态中的「服务核心」可以查看 Xray 和 Hysteria 2 的已装版本，并手动检查官方稳定版。选择一个目标版本并确认后，面板独立升级该核心，校验发行包 SHA-256 并检查核心进程。新核心启动失败会尝试恢复旧二进制和服务。更新结果和步骤显示在「程序更新」。

### 8.156 v2.20.0：分流策略预览与模板确认

分流页可按 Clash / Mihomo、sing-box、带或不带 Geo 数据的常规路由器配置，批量预览最多 12 个域名或 IP，对照已保存与所选模板，查看首条可判定规则和待验证的前序规则。模板选择先作为草稿保留，确认保存后更新订阅。服务器 Geo 数据开关独立于基础防护，连接端口和传输设置位于独立卡片。

### 8.157 v2.21.0：自定义分流规则草稿预览

编辑自定义分流规则后，点击分流页的「预览命中」，可按所选客户端配置并排查看已保存配置和规则草稿的首条命中规则。若同时选择了新模板，右侧按新模板与规则草稿一起推演。预览期间订阅照常提供已生效的配置。保存规则仍会先列出重复、包含和重叠项，确认后客户端可重新获取并应用订阅。

### 8.158 v2.21.1：修复路由器 dae 下载中断

路由器客户端 1.4.64 识别 HTTP 200 后发生的传输中断，支持续传，并在压缩包完整通过 SHA-256、解压及可执行检查后才安装。首次下载会给面板留出准备时间，失败时显示具体步骤，准备失败时继续使用标准模式。可选分流数据也支持续传，每份最多等待约 55 秒，已完整下载的文件可供下一次使用。

### 8.159 v2.21.2：并发订阅与心跳隔离

普通订阅和路由器订阅使用各自的渲染并发额度，路由器在状态锁外生成配置。发出路由器订阅前会重新校验设备凭据与配置版本，再记录下载进度。流量采样在后台刷新，订阅下载无需等待 Xray Stats API。NGINX 复用回环面板连接。

Hysteria 2 的独立设备认证跳过 Python 的站点初始化，继续兼容已有设备与共享密码。该改动减少新连接的认证启动开销。已部署的站点可用现有服务日志和流量统计核对升级后的状态。


### 8.160 v2.22.0：部署预检与诊断证据

安装前检查端口计划、现有监听和主机防火墙。活动 UFW 按公网端口计划放行，Hysteria 2 端口跳跃按配置中的离散端口放行。重新安装时，现有配置应用失败会结束安装并保留错误日志。

诊断页分别展示 VPS 本机检查、面板侧节点探测与配对路由器回报。核心升级和回滚都核对实际进程与配置要求的监听，结果可在「程序更新」查看。

### 8.161 v2.22.1：修复新服务器首次签发证书

systemd 在面板启动前为 Certbot 创建工作与日志目录。新安装在域名证书签发失败时显示具体错误，并保留引导令牌供重试。跳转到域名面板前会验证证书链和实际面板响应。

### 8.162 v2.23.0：管理员两步验证、在线会话管理、订阅令牌轮换与核心供应链自动校验（2026-12-21）

新增零外部依赖的 RFC 6238 **TOTP 两步验证（2FA）**与 8 组一次性恢复码（服务端仅存哈希，时间步防重放，登录密码错误时不泄露 2FA 状态，并纳入限流保护）；终端管理工具新增 `z totp-reset`（菜单项 `3`）作为 SSH 紧急关闭兜底。`state.json` 升级至 v8，老状态自动无损迁移，加密/明文备份与恢复完整保留两步验证状态。

面板设置新增**在线会话列表与单会话精确踢出**（以 SHA-256 短 ID 标识，绝不暴露原始 Cookie），以及**主订阅令牌一键轮换**（旧 `/sub/…` 链接立即作废，无需重启代理核心，已接入路由器使用独立凭据不受影响）。相关接口拆分至独立子路由模块 `security_routes.py`，避免继续膨胀 `routes.py`。

`install.sh` 首次安装 Xray 与 Hysteria 2 时自动解析 GitHub Release API 的官方 `digest` 并强制校验 SHA-256，Hysteria 仓库同步迁移至官方 `HyNetworks/hysteria`（保留 `download.hysteria.network` CDN 兜底），默认回退基线更新至已实核验证的 `26.11.9`，并支持 `ZP_DIRECT=1` 供无受限服务器优先直连 GitHub。详见 [v2.23.0 升级说明](docs/SECURITY-UPGRADE-2.23.0.md)。

### 8.163 v2.24.0：网络速度与稳定性全栈升级（2026-12-21）

面向跨洋高延迟链路、晚高峰 UDP 限速与高负载交互卡顿做系统级优化：`install.sh` 与 `upgrade.sh` 统一刷新低延迟内核参数（关闭空闲慢启动 `tcp_slow_start_after_idle=0`、设置 `tcp_notsent_lowat=16384` 防多路复用缓冲膨胀、拉大 `netdev_max_backlog` / `somaxconn` 与默认 UDP 缓冲，并在内核原生支持时自动启用 `bbr3`）；`services.server_info()` 新增实时内核参数回显。

Hysteria 2 服务端与链式 QUIC 内层统一启用 2:5 大流控接收窗口（25MB/64MB）与 PMTU 探测（链式 QUIC 客户端同步开启 `fastOpen: true` 与 15s keepalive）；高级设置新增受 90 秒确认回滚保护的 **Salamander UDP 混淆**开关，自动生成独立混淆密钥并同步输出到 `hysteria2://`、Clash/Mihomo、sing-box 三格式订阅。

链式代理新增服务端多落地高可用开关（`off` / `leastPing` / `leastLoad`）：当启用 2 条以上落地且设有默认出口时，Xray 启用顶层 `observatory`（30s 并发健康探测）与 `routing.balancers`，主落地故障自动切流、客户端无感。路由器 eBPF 性能模式（`dae`）在接入链式落地节点时自动启用独立 `landing` 策略组，AI、流媒体与落地自定义规则不再降级到统一组。`state.json` 升至 v9，老版本自动无损迁移。详见 [v2.24.0 升级说明](docs/NETWORK-PERFORMANCE-2.24.0.md)。

### 8.164 v2.25.0：XHTTP XMUX 连接池、全端订阅加速与多路径 TCP (MPTCP)（2026-12-21）

释放 XHTTP 传输层全部潜力：高级设置新增受 90 秒确认回滚保护的 **XHTTP 传输模式**（`auto` / `packet-up` / `stream-up` / `stream-one`）、**XMUX 智能连接池**（`off` / `balanced` / `aggressive`）与 **100–1000B 抗 DPI 随机填充**，同步输出至 Xray 服务端配置、XTLS 标准 `vless://` `&extra=` 分享链接及 Clash/Mihomo `xhttp-opts.reuse-settings`。

补齐桌面与手机端 **Clash (Mihomo)** 订阅此前缺失的 `tcp-concurrent`（并发建连）、`unified-delay`（真实握手延迟）、`keep-alive-idle: 15`、`global-client-fingerprint: chrome` 与 SNI 嗅探；将 **sing-box** 自动测速组 `urltest` 周期从 5 分钟收紧至 1 分钟并增加 50ms 容忍阈值，弱网故障切换快 5 倍且不抖动。

新增可选 **多路径 TCP (MPTCP)** 全栈开关（默认关闭，Linux 6.x 服务端自动开启 `net.mptcp.enabled=1`，并同步写入 Xray `tcpMptcp`、Mihomo `mptcp` 与 sing-box `tcp_multi_path`），并在「系统」卡片实时回显 VPS 拥塞控制算法（BBR/BBRv3）与低延迟防膨胀生效状态。`state.json` 升至 v10，老版本自动无损迁移。详见 [v2.25.0 升级说明](docs/TRANSPORT-ACCELERATION-2.25.0.md)。

### 8.165 v3.0.0：现代控制台界面与交互全面重构（2026-12-21）

全面重构面板视觉体系与交互体验：废除旧版橄榄绿/米白覆盖层，统一为 **Linear / Vercel 极简高对比度设计系统 v4**（浅色 `#F7F8FA`/`#FFFFFF` 与深色 `#090B10`/`#11141D` 语义令牌，彻底消除深浅色切换闪烁与暗黑模式对比度故障）；同步翻新登录与初始化双栏页及图标。

桌面端升级为 **220px 固定左侧边栏 App Shell + 52px 磨砂顶栏**，精简标题留白与连接场域拓扑高度，使节点表与核心指标在桌面首屏直接可见；移动端（`≤ 600px`）自动切换为适配安全区的**原生固定底部 5-Tab 导航栏**；Toast 提示条迁至右上角，不再遮挡底部按钮。

交互层面引入三大核心升级：首页顶部新增零额外接口开销的**智能状态巡检条（Smart Triage）**，针对节点异常、证书临期/自签、2FA 未开启、多落地未启用故障转移及新版本给出直达建议；「服务器连接设置」新增 **4 套一键场景智能预设**（日常极速均衡 / 晚高峰抗限速 / 高审查强穿透 / 多线高可用），自动组合拥塞控制、Salamander 混淆、XHTTP XMUX/填充、MPTCP 与多落地策略并完整受 90 秒自动回滚保护，底层专家参数收敛进可折叠披露面板；`⌘K` 弹窗升级为**可执行指令面板**（支持 `↑↓`/`Enter`/`Esc` 键盘导航与直接触发测速、诊断、复制三格式订阅、切换主题、重载配置与 Reality 自动寻优）。详见 [v3.0.0 现代控制台重构说明](docs/UI-REDESIGN-3.0.0.md)。

### 8.166 v3.1.0：全高 App Shell、Bento 信息层级与活态微动效升级（2026-12-21）

针对 v3.0.0 首版上线后的实机观感进一步做深层次信息架构与交互质感重构：桌面端仪表盘升级为**全高固定左侧边栏（`244px`，逻辑属性原生适配 LTR/RTL）**，品牌栏与深浅色开关无缝嵌入侧栏顶部、底部新增常驻实时服务器概况卡（域名、内核调优与版本徽标），主区将原有多个堆叠头部合并为单条磨砂浮动命令顶栏（`.dash-topbar`），彻底释放首屏空间。

主内容区升级为 **12 列响应式 Bento 网格**并按高频操作动线重排首页层级（**4 格 Bento KPI + 延迟折线 → 智能巡检条 → 核心节点表首屏直达 → 活态连接拓扑 → 流量与链式代理**）；「设备与订阅」采用顶部客户端主卡 + 下方「订阅 / WireGuard」双栏并排，「连接诊断」采用「诊断 / 目标服务端点」双栏并排。

交互与视觉全面注入克制的现代动效与矢量细节：为 5 大导航、KPI 卡片、客户端 Tab 及 4 张智能场景预设全面换装定制线性 SVG 图标；连接场域升级为深空极光点阵画布，增加数据包流动虚线动画（`zp-wire-flow`）、选中跳点声呐光环（`zp-dot-ripple`）与磨砂悬停态；工作区切换增加丝滑淡入位移过渡（`zp-panel-in`），全站复制按钮点击后即时切换为翡翠绿 `✓ 已复制` 状态反馈（全部动效严格尊重 `prefers-reduced-motion` 与零 `unsafe-inline` CSP）。

### 8.167 v3.2.0：Liquid Glass 液态玻璃空间控制台（2026-12-21）

借鉴 **Apple Liquid Glass / liquidglass.onemorethink.dev** 空间材质与交互物理哲学，在零构建纯原生 ES 模块与严格无 `unsafe-inline` CSP 基线下完成全面视觉与空间重构：

- **顶部悬浮液态玻璃导航舱 + 建筑感舞台框架**：桌面端取消在 2560px 超宽屏上容易产生大面积留白割裂的左侧窄侧栏，改为吸顶悬浮液态玻璃胶囊顶栏，居中嵌套带**弹簧滑行拉伸玻璃透镜（`.glass-lens`）**的 5-Tab 导航胶囊，主舞台收敛在 `1460px` 精致细线边框内，超宽屏下视觉重心稳定紧凑。
- **原生液态玻璃交互物理引擎（`backend/static/app/lib/glass.js`）**：纯 CSSOM 驱动（静止零开销，尊重 `prefers-reduced-motion`），实现主导航与客户端分段 Tab 的弹簧滑行拉伸玻璃透镜、KPI/场景预设/巡检卡片的**实时光标追踪镜面边缘高光（`--gx` / `--gy`）**，以及节点/路由器开关拨动时的**液滴拉伸回弹形变（`.droplet-flip`）**。
- **真实透光氛围画布与多层倒角材质**：背景叠加柔和的多光源极光网格画布（浅色珍珠天际蓝/薰衣草/青碧微光，深色午夜黑曜石/宝石蓝/靛紫微光），为所有 `26px` 大圆角磨砂卡片、一体式液态玻璃操作胶囊组（`GlassButtonGroup`）、`⌘K` 弹窗与悬浮 Toast 提供真实可折射的色彩层次与顶底镜面高光边。
- **全页面宽屏均衡修补与 iOS 26 悬浮底栏**：「维护 → 面板设置」4 张卡片改为对称 **2×2 Bento 网格**（消除 3+1 孤立卡片）；「连接诊断」双卡等高铺展；移动端（`≤ 600px`）升级为适配安全区的**悬浮圆角液态玻璃底部胶囊导航栏**。

### 8.168 v3.3.0：Liquid Glass 棱镜光波昼夜过渡与电影级微交互打磨（2026-12-21）

借鉴 `liquidglass.onemorethink.dev` 的全局光波扫屏与光学微交互体验，在零依赖原生 ES 模块与严格零 `unsafe-inline` CSP 下进一步打磨全站动态质感：

- **棱镜色散光波昼夜切换（`backend/static/app/lib/theme.js`）**：结合浏览器原生 View Transitions API（`::view-transition-new(root)` 圆弧扩散）与精确求解 `cubic-bezier(0.22, 1, 0.36, 1)` 的 60fps Canvas 棱镜波峰，点击右上角旋转变形太阳/月亮按钮时，一道天青/电光蓝/靛紫色散液态光环精准骑在昼夜交界线上扫过全屏，完成后立即卸载画布（静止零消耗，减弱动态偏好下秒切）。
- **全站光学级动态细节**：新增 26 秒缓慢呼吸漂移的极光氛围背景层（GPU `transform`）；顶部悬浮栏、KPI 卡片与弹窗顶边增加微细棱镜色散高光边；工作区与 `⌘K` 弹窗采用光学景深模糊拉焦入场（`blur(7px) → blur(0)`，卡片错峰入场）；点击按钮或智能预设卡触发液态涟漪扩散（`glass-ripple`）；KPI 数值刷新触发光学滚动跳字（`num-roll`）；异步加载按钮新增流光扫过态。

### 8.169 v3.4.0：WebGL2 GLSL 液态水晶折射光波昼夜过渡与 3D 玻璃磁吸交互（2026-12-21）

针对上一版硬边圆弧扫屏过快、缺乏流动折射质感的问题，将昼夜切换与高频交互彻底重写为真正对标 `liquidglass.onemorethink.dev` 的实时图形级体验：

- **两段式 WebGL2 + View Transitions 液态水晶波（`backend/static/app/lib/theme.js`）**：引入独立 `view-transition-name: zp-wave-band` 顶层 **WebGL2 GLSL ES 3.00 片段着色器**（不支持 WebGL2 时自动降级 Canvas2D），配合 CSS `@property --vt-p` 驱动的 **240px 宽柔羽化遮罩**与 `1.42s` 电影级节奏：前 `180ms` 旧界面向按钮轻盈微倾聚能，随后多谐波自然起伏的**半透明三通道 RGB 色散液态水晶波**亚像素锁定在昼夜融化带正中扫过全屏，始终透见下方界面文字与卡片，结束后立即释放 WebGL 上下文（零驻留开销，减弱动态偏好下秒切）。
- **加权 3D 玻璃微倾与磁吸交互（`backend/static/app/lib/glass.js`）**：鼠标划过 4 张 KPI 卡片与 4 张智能场景预设卡时呈现细腻的 `±2.8°` 加权 3D 透视微倾 + 镜面焦散光斑追踪；主题液滴按钮、`⌘K` 搜索胶囊与主 CTA 按钮增加柔和磁吸跟随与弹簧回弹，导航滑行玻璃透镜拉伸时泛起微光描边。

### 8.170 v3.5.0：官方级 Liquid Glass WebGL2 折射光波切换与顶栏操作区交互重构（2026-12-21）

针对上一版自研波前与 `liquidglass.onemorethink.dev` 官方效果仍有明显差距、且页面微缩蓄力拉出外边框的问题，以及顶栏按钮排布平铺、危险操作「退出」紧贴「检查更新」的交互缺陷，完成两项彻底重构：

- **官方同源 WebGL2 Distortion Waves 引擎（`backend/static/app/lib/sweep/`）**：完整引入 `liquidglass.onemorethink.dev`（MIT）同源的 WebGL2 光学折射畸变引擎（`dom-snapshot.js`、`glass-gather.js`、`glass-wave-model.js`、`glass-wave-renderer.js`、`glass-sweep.js` + 零依赖驱动 `engine.js`），并将全部动态样式迁移至外部 `field.css` 与 CSSOM 规则注入（零内联 `<style>`、100% 满足 `style-src 'self'` CSP）。昼夜切换时通过 WebGL2 实时采样旧/新页面 DOM 纹理，呈现原汁原味的**液态吸入聚能、真实 DOM 光学弯曲与模糊折射、RGB 棱镜色散波前与星点粒子微光**，悬停主题按钮自动预热着色器，彻底消除视口缩放露边伪影（静止零开销，减弱动态偏好下秒切）。
- **顶栏操作区信息架构与交互重构（`index.html` / `field.css` / `status.js` / `diag.js` / `update.js`）**：将原先 5 项平权挤压的一体胶囊重构为符合运维直觉的四层分区——左侧「**指令 `⌘K`**」入口，随后视觉主焦点蓝色液态玻璃主按钮「**⚡ 节点测速**」，中间带线性图标与 `1px` 分割线的次级磨砂操作组「**诊断 ｜ 应用配置 ｜ 更新**」，最右侧物理隔离、常态克制仅在悬停泛红的独立退出胶囊「**退出**」；同步修复测速、诊断、更新按钮运行态更新仅改写文字 `<span>`、完整保留 SVG 图标；移动端（`390px`）自动优雅换行且零横向溢出。

### 8.171 v3.6.0：工程化基座 —— 锁文件、ruff/mypy 门禁与版本脚本（2026-12-22）

- **依赖锁定**：`backend/requirements.lock`（uv `pip compile`，Python 3.10 `--universal`），CI 重新生成后与提交版本 `diff`，漂移即红。
- **静态门禁**：`pyproject.toml` 统一 ruff（F/I）与 mypy 配置；CI 新增 `lint` job，ruff 锁全仓、mypy 锁已干净的 14 个文件（存量 74 条单独清）。
- **发布入口**：`scripts/bump_version.py` 一条命令升 `__version__` 并重建 `SHA256SUMS`（过去两次推送都漏了一样）；证书续期修复（`not_after` 回写、`--force-renewal`、前端 600s 超时）随本版发布。

### 8.172 v3.7.0：路由拆包 —— routes.py (5926 行) 拆为 common/panel/chain_routes/wireguard/clients（2026-12-22）

- **纯搬运, 零行为变更**：`zeroproxy.routes` 从单文件改为包, `routes.router` / `routes.<name>` / `monkeypatch.setattr(routes, ...)` 兼容层全部保留 (包 `__setattr__` 向子模块广播补丁)。
- **SHA256SUMS**：`scripts/gen_sha256sums.sh` 改为递归收 `backend/zeroproxy/**/*.py` (原 maxdepth 1 会漏掉 routes/ 包)。

### 8.173 v3.8.0：证书与健康 —— 7 天预警、≤14 天自动强制续期、诊断包导出（2026-12-22）

- **预警**：`_cert_view` 新增 `warning`（≤7 天）+ 前端红条提示；诊断「TLS 证书」改用磁盘到期（certbot.timer 续期后不再误报）。
- **自动续期**：`main._cert_loop` 每小时检查，≤14 天调 `renew_cert`（`--force-renewal`），锁外跑 certbot，审计 `cert_auto_renew`；`ZP_CERT_AUTO=0` 关闭。
- **诊断包**：`GET /api/diagnose/bundle` 导出 JSON（诊断项 + 证书 + 配置摘要，不含私钥/口令哈希），系统卡片新增下载入口。

### 8.174 v3.9.0：类型与风格门禁全包 —— mypy 74 条清零、ruff 加 E（2026-12-22）

- **mypy 全包清零**：`routes/common.py` 改显式 `__all__`（动态 `sorted(globals())` 让 star import 解析出 1664 条误报），其余 61 条真实错误逐个修（`or {}` 守卫、注解、`type: ignore` 仅 4 处）；CI 改为 `mypy backend/zeroproxy/`。
- **ruff 加 E**：忽略 E501 长行，其余 E701/E702/E402/E731/E741 清零（`--fix` + 定向脚本）。

### 8.175 v4.0.0：状态存储迁 SQLite —— state.db 主存 + state.json 镜像（2026-12-22）

- **主存**：`data/state.db`（sqlite3，WAL + `synchronous=FULL`，`kv` 单行 blob + `meta.db_schema`），`config.save_state` 先写 DB 再写 JSON 镜像。
- **读取**：`load_state` 按 mtime 取新者 —— 崩溃窗口取更新的 DB、人工改 JSON 取 JSON、删 JSON 从 DB 回退；损坏仍抛 `StateError` → 503 维护态。
- **兼容**：244 个 `load_state`/`save_state` 调用点不变；仅 `state.json` 的旧部署首次 `load_state` 即自动导入。

### 8.176 v4.1.0：收窄 `locked()` —— 续期 certbot 移出配置锁（2026-12-22）

- `/api/renew` 原在 `config.locked()` 内跑 certbot（最长 300s），登录/心跳/订阅全堵；改为只读-鉴权与审计/落盘在锁内，`renew_cert` 在锁外（与 `/api/diagnose` 同规矩）。全仓 103 处 `locked()` 审计确认仅此一处长持锁。

### 8.177 v4.2.0：`config.py` 拆包 —— defaults / store / audit（2026-12-22）

- 958 行单文件拆为 `config/` 包：`defaults.py`（常量 / DEFAULTS / `_merge`，显式 `__all__`）、`store.py`（`paths` / `locked` / SQLite+JSON 状态读写）、`audit.py`（审计日志）；`__init__` 再导出全部名字，244 处 `from .config import ...` 与 `config.xxx` 调用零改动。

### 8.178 v4.3.0：ruff 再加 5 条语义零变规则（2026-12-22）

- `COM812`（尾逗号，268 条 `--fix`）、`UP037`（引号注解）、`SIM105`（`try/except/pass` → `contextlib.suppress`）、`SIM108`、`PERF401`（带条件 append 的 9 处加 `noqa`，强转 comprehension 会改结构）。`PLW1510`（`subprocess.run` check 语义）/`SIM115`/`EM101`/`TRY003` 仍留下一版手工做。

### 8.179 v4.4.0：ruff 加 PLW1510 + SIM115（2026-12-22）

- `PLW1510`：79 处 `subprocess.run` 显式 `check=False`（AST 插入，语义零变——手动判 `returncode` 的写法不变）。
- `SIM115`：后端唯一处改 `with open(...)`；测试 61 处一行式 `open().read()` 按文件豁免。

### 8.180 v4.5.0：ruff 加 EM101 + TRY003（2026-12-22）

- 187 处 `raise X("…")` → 先赋 `msg = "…"` 再 `raise X(msg)`（AST 定位替换，含多行隐式拼接字符串与 f-string）。

### 8.181 v4.6.0：ruff 加 Q000 引号统一（2026-12-22）

- 2793 处单引号字符串 `--fix` 转双引号（ruff Q000，语义零变）。

### 8.182 v5.0.0：ruff ALL 一次清零（2026-12-22）

- `select = ["ALL"]`：约 12000 条一次清零——`--fix` 吃可修的，ANN001/201/202 用 `Any` 注解（mypy 仍全绿），D103 补 `"""name。"""`，其余行内 `noqa`（S101/ARG/PLR2004/PT018/PLC0415/SLF001/PTH…），D400/E501/CPY001/RUF002/INP001/EXE002/D205 按文件忽略（CJK docstring 风格）。`scripts/bump_version.py` 加可执行位。
