# ZeroProxy

当前面板版本：**v5.2.4**（语言切换过渡效果增强：线上主线程繁忙（轮询/图表）时 v5.2.2 的 90ms transition 会被样式重算合并而整体跳过，用户升级后看不到过渡（创始人两次反馈「点击没效果」）。暗场从 transition+提前移除 class 改为关键帧动画（`#workspace-main.zp-dipping`，420ms，一旦触发跑满全程，animationend 清理 + 900ms 兜底），暗场加深至 12% 并加 3px 位移，按钮脉冲加深至 scale(0.78)。换文落在关键帧 30% 最暗点（+140ms）。实测：正常与 250ms 主线程阻塞两种场景动画均完整播放（最暗 opacity 0.16-0.18），终态干净；0.18x 慢放截图取证最暗点 opacity 0.124。另修复 v5.2.1 审计未覆盖的更新区块英文泄漏：升级成功横幅「用时 X · 结束于 T · 触发方式: Y」与运行横幅「别关这个页面; …」共 4 条整串模式 + 7 条 FRAGMENTS 兜底。上一版 v5.2.3（陈旧页面自检：陈旧页面自检：面板在用户背后升级后，升级前打开的标签页内存里仍是旧 JS/CSS——点新功能的按钮「没反应」且页面不给任何解释（v5.2.2 语言切换过渡效果即因此被误报为无效）。新增 `lib/freshness.js`：页面自身版本取自带版本号的 `/static/vX.Y.Z/` 资源地址（`import.meta.url`），与 `/api/info` 比对；不一致时在右下角弹出可点击刷新的提示（整条点击刷新，× 关闭后下次检查重新出现）。检查时机：启动后 8s、标签页重新可见、打开期间每 90s。未带版本号的开发环境直接跳过不误报。提示样式与 `.toast` 同一套设计语言，`prefers-reduced-motion` 关闭过渡。i18n：新增整串模式（版本号保留）+ FRAGMENTS/DICT 双兜底；`test_i18n.py` 新增接线与行为断言。上一版 v5.2.2（语言切换过渡效果：语言切换过渡效果（创始人提议）：点击「中/EN」按钮时按钮做一次 240ms 按压脉冲，工作区内容先以 90ms 快速暗至 30% 透明度、文字在最暗点完成替换、再以 160ms 柔和亮起（全程约 320ms），整页换文不再是生硬闪断；品牌栏与按钮本身保持清晰，点击目标不闪。连点保护：换文延迟期间记录待生效语言，快速连点按真实点击次数翻转。`prefers-reduced-motion: reduce` 时跳过全部动画直接换文。零依赖纯 CSS/JS，`test_i18n.py` 新增过渡接线防回归断言。实测：单击正常切换、双击回原语言、减弱动态立即换文、终态无残留 class。线上面板实审发现 v5.2.0 的英文模式在系统页等区块仍有 73 处动态拼接串残留中文——恒等式模式 `^(.*?)(.*?)$` 遮蔽了其后全部真模式、且在整串上自递归烧光捕获组翻译的深度预算。修复翻译引擎（恒等结果不再遮蔽真模式、删除深度黑洞模式），新增 FRAGMENTS 片段兜底表（无模式可管的复合串按中文段降级为词级英文，不再裸中文），补录审计动作名、设置步骤、节点描述、安全/两步验证/WireGuard 提示等约 130 条词条与 27 条插串模式；`test_i18n.py` 覆盖率检查改为只认真翻译（恒等式不算覆盖），并新增 13 条 v5.2.1 泄漏形态行为断言。复审计：英文模式全区块可见中文残留 73 → 1（仅剩语言切换按钮自身的「中」字，属设计）。中/英切换功能本身不变：右上角「中/EN」按钮一键切换，默认中文零干扰，选择持久化。上一版 v5.2.0（中/英切换首版）。版本历史、界面改版与逐版本修复记录已移至 [docs/CHANGELOG.md](docs/CHANGELOG.md)，README 只保留产品现状与安装/升级说明。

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
| **可回归验证** | `pytest` **887 通过 + 16 skip** (2026-12-22 实测) (带 `ZP_XRAY_BIN` + `ZP_HYSTERIA2_BIN` 时全通过); `scripts/verify.py` (缺内核二进制时默认非 0 退出, `--allow-skip` 放行; 含**两台机器真跑一条链**与四档数据面路由配置过真 mihomo); `scripts/router_install_check.py` (真的用 shell 跑一遍路由器安装脚本, 含四类机器 / 本机覆盖 / revert 比对 / zpcore 真跑 / 四档数据面四个现场入口一致性矩阵); `scripts/upgrade_sim.sh` (**43 项全绿**, 含坏清单回滚与证书 hook 断言); 另有真 Chromium 的 `browser_check.cjs` / `clients_check.cjs` / `router_ui_check.cjs` 与 `geo_slow_check.cjs` (150 s 慢速桩)。**用例数以脚本自身输出为准** |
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
  nftables / iptables 的 REDIRECT 规则转到主端口 (Linux 独有, 见 [CHANGELOG](docs/CHANGELOG.md) §8.4), 封锁单端口不影响服务;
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
不需要 Node)。设计系统历经多轮界面改版, 完整历史见 [CHANGELOG](docs/CHANGELOG.md):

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



### 8.3 及往后: 逐版本修复记录

v2.6.5 → v2.6.30 的逐版本修复与复核记录 (原 §8.3–8.22, 约 760 行) 已移至 [docs/CHANGELOG.md](docs/CHANGELOG.md)。README 只保留现状; 上文表格里的 「见 8.N」引用已同步改指 CHANGELOG。


## 9. API

| 方法 | 路径 | 鉴权 | 说明 |
|---|---|---|---|
| GET | `/api/status` | 无 | `{configured, authenticated, token_required}` 视图路由 |
| POST | `/api/setup` | 引导令牌 | `{domain, username, password, token}` → 完整部署流水线 |
| POST | `/api/login` / `/api/logout` / `/api/logout-all` | — / 会话 | 会话 Cookie (72h, 登录限流) |
| POST | `/api/session/handoff` | — (一次性票据) | 换域名跳转时用票据换会话: 单次有效、10 分钟过期。见 [CHANGELOG](docs/CHANGELOG.md) §8.17 |
| POST | `/api/account` | 会话 | 改管理员用户名 / 密码: `{current_password, username?, new_password?}`。先验当前密码; 改密码会把其它设备踢下线 (当前会话保留); **不动节点凭据** |
| POST | `/api/domain` | 会话 | 换面板域名并自动化部署: 预检 DNS → 签发证书 → 重写 nginx/xray 配置 → 热重载 → 验证新域名 (失败整份回滚)。返回 `{steps, job, redirect:{url, handoff, ready}}`, 前端据此平滑跳转 |
| GET | `/api/dashboard` | 会话 | 节点 / 证书 / 系统 / 订阅 / 流量 / 审计 全量视图 |
| GET | `/api/audit` | 会话 | 操作记录分页 (`?limit=&before=&category=&q=&failed=`) → `{entries, total, has_more, next_before, facets, stats}`。`before` 是上一页最后一条的 id (游标分页, 翻页期间来新记录也不会错位 / 漏项); `facets` 是**未筛选**的分类存量, 按钮上的数字不随点击跳动; 仪表盘只顺带下发最近 20 条 + facets, 更早的按需拉这里 |
| POST | `/api/nodes/{id}/toggle` | 会话 | 节点启停 → 热重载 |
| POST | `/api/hysteria/hopping` | 会话 | 端口跳跃开关 → 热重载 |
| POST | `/api/settings` | 会话 | 改 Reality SNI / Hysteria 伪装站点 / 节点端口 / 分流模板 (含端口占用校验; 只改模板时不重载服务) |
| GET | `/api/probe` | 会话 | 节点探测 + 服务器出口 RTT (`?deep=1` 用临时 Xray 客户端真的从每个节点穿一次外网, 生产环境面板默认走它; 3s / 20s 缓存) |
| POST | `/api/geodata/update` | 会话 | 核对上游 → **内容变了才下载** GeoIP + GeoSite 数据并热重载 (从 v2.6.22 起; 一致时直接返回「数据已是最新」, 省掉 28 MB)。`?force=1` 跳过核对强制重下。从 v2.6.12 起和改配置一样**立刻回执 + 带 `job`** (前端轮询 `/api/apply/job` 看"下载 geoip.dat 4.0 MB"这样的实时进度), 下载与校验跑在后台; 已有任务在跑时返回同一个任务 (与后台自动更新共用一把锁, 真正冲突才 409) |
| GET | `/api/geodata/check` | 会话 | 核对本地 Geo 数据与上游当前版本 (只下两个几十字节的 `.sha256sum`): 返回 `{up_to_date, detail, geo}`。`up_to_date` 是三态 —— `true` 一致 / `false` 上游有新内容 / `null` 问不到上游; `geo` 里带 `dataset_build`(如 `2026-09-29`)、`dataset_sha`、`checked_at` 与每个文件的 sha256 指纹。见 [CHANGELOG](docs/CHANGELOG.md) §8.15 |
| GET | `/api/backup` | 会话 | 导出备份 JSON (含密钥与令牌, 带 SHA-256 校验和, 不含会话) |
| POST | `/api/restore` | 会话 | 从备份恢复并热重载 (校验和/必填字段/版本三重校验) |
| POST | `/api/apply` | 会话 | 重新生成全部配置并热重载 |
| GET | `/api/apply/job?id=` | 会话 (发起任务的那个) | 后台落地任务的进度: `{state, index, total, current, steps, error, elapsed_ms}`。改配置的接口 (节点开关 / 端口跳跃 / 设置 / 链式 / 重新应用) 从 v2.6.9 起一律**立刻回执 + 带 `job`**, 前端每 400ms 轮询这里画进度条 (见 [CHANGELOG](docs/CHANGELOG.md) §8.7); `ZP_APPLY_ASYNC=0` 时接口直接返回 `steps`、不带 `job` |
| POST | `/api/renew` | 会话 | `certbot renew` + reload nginx |
| GET | `/api/update` | 会话 | 当前版本 / 远端最新版本 (600s 缓存, `?force=1` 强刷) / 上次升级进度与日志尾部; `last` 里含 `plan` (这次要做哪几步) 与 `current` (正在做哪一步), 面板据此渲染实时清单 |
| POST | `/api/update` | 会话 | 一键更新: 后台拉起 `upgrade.sh` (systemd 瞬时单元, 面板重启不打断); 已有任务或本地开发环境返回 409。可选 body `{"core": true}` —— 只由用户在「程序更新」卡片显式勾选, 会同时升级 Xray / Hysteria 2 二进制 (等价 `ZP_UPDATE_CORE=1`, 见 [CHANGELOG](docs/CHANGELOG.md) §8.15) |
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
  v2.6.11 一轮代码复核另补 8 项 (见 [CHANGELOG](docs/CHANGELOG.md) §8.8): 节点全关时订阅里不再引用不存在的策略组 (mihomo / sing-box 都会拒载整份订阅) /
  一次请求把两个节点改成同一端口、抢占 WS 回环 / Stats API / nginx / 链式端口都被当场拦下,
  **两个节点对调端口不再被误拦** / 诊断的"端口占用"只报别的进程, 不再把本机核心自己的监听算成冲突 /
  证书文件丢失时重新应用配置会补回自签 (换机恢复备份的典型场景) / 备份结构被改坏返回 400 而不是 500 /
  `state.json` 嵌套字段被改坏时退化为"字段缺失"而不是把面板打挂 / 链式入口在锁外探测期间端口被抢走会重新挑一个。
  v2.6.12 又补 8 项 (见 [CHANGELOG](docs/CHANGELOG.md) §8.9): GeoIP 下载改成后台任务 (进度可轮询) / 单源 30s + 整体 180s 两块超时 /
  失败原因写进 `state` + 仪表盘 + 诊断 + 审计 / 连点接管同一个任务 / 与后台自动更新互斥 / `merge_result` 不覆盖用户在下载期间改的开关 /
  跑着"改配置"任务时点下载会起自己的任务而不是接管别人。
  v2.6.13 补 3 项浏览器断言 (见 [CHANGELOG](docs/CHANGELOG.md) §8.10): 「已连接的落地端」那张卡是自己竖排而不是套节点表的 5 列网格 /
  出口 IP 药丸单行不折成三行 / 测速等按钮不压到探测结果上且不越出卡片。
  v2.6.14 再补 2 项 (见 [CHANGELOG](docs/CHANGELOG.md) §8.11): 下载撞上后台自动更新时给的是「先等一下 … 请稍等再点」而不是「更新失败」 /
  这之后按钮自己恢复可用 (不再卡在"下载中…")。
  v2.6.15 再补 4 项 (见 [CHANGELOG](docs/CHANGELOG.md) §8.12): 下载的 staging 必须建在 geo 目录里 (跨文件系统 rename 会 Errno 18) /
  中断的下载残留会被下一次下载清掉 / `atomic_install` 跨盘时的拷贝兜底 / `update()` 抛异常时失败原因
  也要落进 state 与「一键诊断」。
  v2.6.16 再补 8 项 (见 [CHANGELOG](docs/CHANGELOG.md) §8.13, 操作记录): 审计 id 单调递增且 60 秒窗口内重复只合并计数 (被合并的那次
  不占号) / `before` 游标分页不重不漏 / 分类与关键字只筛条目而 facets 保持**未筛选**存量 /
  超 500 条滚进 `data/audit.log` 且 `audit_dropped` 计数正确 / 老 state 加载时补 id /
  风险动作标 `risk`、失败动作 (`_failed` 与写法不规则的) 标 `ok=False` / `/api/audit` 未登录 401 /
  仪表盘与独立接口下发的视图字段齐全。
  v2.6.17 再补 13 项 (见 [CHANGELOG](docs/CHANGELOG.md) §8.14, 链式代理提速): 主力入站与链式入口出站都带上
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
   即端口跳跃 —— 见 [CHANGELOG](docs/CHANGELOG.md) §8.4: 这两个端口没有自己的 socket)。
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
三个动作各跑一遍 (数据见 [CHANGELOG](docs/CHANGELOG.md) §8.7 的表):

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
  装的 nftables / iptables REDIRECT 规则转过来 (见 [CHANGELOG](docs/CHANGELOG.md) §8.4), 非 Linux 环境自动退化为单端口。
  面板对这几个转发端口只能"尽力确认"(读得到 nft/iptables 就说, 读不到不判失败) —— 跳跃
  到底可不可用, 最终要用客户端实测。
- 订阅文件由面板实时生成, 未做 CDN 缓存与 ETag 协商 (单用户场景无影响)。
- 节点测速给的是「入站握手是否成功 + 出口 RTT」; 客户端到服务器的 RTT 服务端无法自测。
- Hysteria 2 无法用 TCP 探测, 只能检测 UDP 端口是否被监听 (Windows 上可能显示「无法主动探测」)。
- GeoIP 数据自动更新依赖 jsdelivr / GitHub 至少一个可达; 全部不可达时保留旧数据并记录审计,
  面板上的数据版本行会如实显示「未能核对上游」(而不是谎称已是最新 —— 见 [CHANGELOG](docs/CHANGELOG.md) §8.15)。
- 分流模板是三档预设 (智能/全局/直连), `?rules=` 只能选这三档; 用户自定义规则**已支持** —— `routing.custom_rules` 六类动作 (直连/拦截/AI 专线/流媒体/落地/主代理), 面板卡片式编辑器可改, 订阅实时合并输出 (share_links.py `custom_rules_of`)。
- 面向 sing-box ≥1.14 的 `?format=singbox-next` 是**手选格式**: 面板无法识别客户端版本,
  默认格式 (`download_detour`) 才能同时兼容 1.13 与 1.14。等 1.16 发布 (该字段移除) 后默认值会切到新版写法。
- 尚未内置: 多域名与多证书、多用户与配额。内核二进制升级是**显式可选**:
  面板「程序更新」默认只换面板代码, 要连 Xray / Hysteria 2 一起升级就在那张卡片上勾
  「同时升级 Xray / Hysteria 2 内核」(命令行等价于 `ZP_UPDATE_CORE=1`)。**刻意不做自动升级** ——
  内核大版本会改变配置语义 (Xray 25 移除 `allowInsecure`、证书字段改名、REALITY 换密钥算法), 见 [CHANGELOG](docs/CHANGELOG.md) §8.15。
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


## 17. 界面改版史

v2.5.0 → v5.0.0 的界面改版全记录 (原 §17, 约 4,700 行) 已移至 [docs/CHANGELOG.md](docs/CHANGELOG.md)。

