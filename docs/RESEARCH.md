# ZeroProxy 竞品与技术调研

> 调研时间: **2026-09-28** · 方法: GitHub API 实测取数 + 上游源码逐条核对 + 真实二进制端到端验证
> 更新: **2026-12-24**（§1b：Mistgate / Nova-Server / ForgePanel 三个逼近「0 配置」定位的新对手，逐项核实并修订结论先行）
> 取数口径: 星标/活跃度来自 GitHub REST API `/repos/{owner}/{repo}` 实时返回, 非二手文章转述。
> 结论先行: 现有生态里**没有第二个产品**把「0 配置 + 1 行部署」当成核心目标。竞品全是多用户
> 商业面板 (要数据库、要建用户、要域名证书、要向导), 本项目占据的是一个真实存在的空位。
>
> **2026-12-24 修订**: 上句为 2026-09-28 陈述, 已据实修订——三个新对手 (Mistgate / Nova-Server /
> ForgePanel) 正在逼近同一位置, 详见 §1b; 修订后仍成立的差异见 §1b.3。

---

## 1. 竞品全景

| 项目 | ★ | 语言 | 许可 | 最近推送 | 定位 |
|---|---:|---|---|---|---|
| [MHSanaei/3x-ui](https://github.com/MHSanaei/3x-ui) | 47,067 | Go | GPL-3.0 | 2026-09-28 | 事实标准: 多协议多用户面板 |
| [XTLS/Xray-core](https://github.com/XTLS/Xray-core) | 41,818 | Go | MPL-2.0 | 2026-09-27 | 内核 (Reality/Vision/XHTTP 发源地) |
| [SagerNet/sing-box](https://github.com/SagerNet/sing-box) | 38,368 | Go | GPL-3.0+附加 | 2026-09-28 | 通用内核 + 出站协议最全 |
| [MetaCubeX/mihomo](https://github.com/MetaCubeX/mihomo) | 34,470 | Go | MIT | 2026-09-27 | Clash.Meta 内核, 客户端解析基准 |
| [233boy/v2ray](https://github.com/233boy/v2ray) | 29,679 | Shell | GPL-3.0 | 2026-01-15 | 一键脚本 (无面板) |
| [apernet/hysteria](https://github.com/apernet/hysteria) | 22,577 | Go | MIT | 2026-09-27 | QUIC 内核, 弱网 + 端口跳跃 |
| [vaxilu/x-ui](https://github.com/vaxilu/x-ui) | 19,093 | JS/Go | GPL-3.0 | **2024-08-19** | 3x-ui 的前身, 已实质停更 |
| [tindy2013/subconverter](https://github.com/tindy2013/subconverter) | 17,079 | C++ | GPL-3.0 | 2026-07-09 | 订阅格式转换器 |
| [sub-store-org/Sub-Store](https://github.com/sub-store-org/Sub-Store) | 10,560 | JS | AGPL-3.0 | 2026-09-28 | 高级订阅管理器 |
| [hiddify/Hiddify-Manager](https://github.com/hiddify/Hiddify-Manager) | 9,304 | Python | GPL-3.0 | 2026-09-26 | 多用户反审查面板, 20+ 协议 |
| [Gozargah/Marzban](https://github.com/Gozargah/Marzban) | 7,398 | Python | AGPL-3.0 | 2026-06-08 | API 优先的 Xray 面板 |
| [remnawave/panel](https://github.com/remnawave/panel) | 5,137 | TypeScript | AGPL-3.0 | 2026-09-12 | 新一代订阅制面板 |
| [cedar2025/Xboard](https://github.com/cedar2025/Xboard) | 4,737 | PHP | MIT | 2026-08-29 | v2board 活跃分支 |
| [v2board/v2board](https://github.com/v2board/v2board) | 5,062 | PHP | MIT | **2024-03-19** | 商业化计费面板, 已停更 |

> 注: `MetaCubeX/mihomo` 的 GitHub 描述字段被污染 (显示成一句星铁 Pydantic 模型文案), 语言字段也
> 误报为 Python。真实身份是 Go 写的 Clash.Meta 内核。这是 GitHub 侧元数据问题, 星标数真实。

---

## 1b. 更新 (2026-12-24): 三个逼近「0 配置」的新对手

> 触发: 派活指出 Mistgate / ForgePanel / Nova 在逼近本项目定位。以下为逐项核实结果——
> GitHub REST API 实测 + 各家 README 逐条核对, **取数与核对日期均为 2026-12-24**。
> 上文「结论先行」是 2026-09-28 的陈述, 本节据实修订; 原文不改, 保留审计轨迹。

### 1b.1 核实结果

| 项目 | 创建 | ★/fork | 语言/许可 | 关键事实 (README 或 API, 2026-12-24) |
|---|---|---|---|---|
| [Mistgate/mistgate](https://github.com/Mistgate/mistgate) | 2026-10-01 | 358/30 | Go / AGPL-3.0 | Beta。自托管 VPN 面板, 定位「家庭、朋友或小团队」; Hysteria2 + VLESS REALITY + AmneziaWG + TrustTunnel (+实验性 MTProto)。**一行安装** `curl … install.sh \| sudo bash -- --public-url <域名>`, 安装器**校验发行版签名** (ssh-keygen -Y verify 或 OpenSSL 3.2+), systemd 拉起, 打印 30 分钟一次性设置链接, 不动防火墙; 之后**在浏览器里经 SSH 加节点** (比对主机密钥、放行 UFW/firewalld、装签名 agent, 或贴一次性命令), 再建用户发链接 (每人一条、五语言用户页、流量/期限/设备数限制、分组)。健康检查: 每 5 分钟对每节点每档案开真隧道, 连败两次告警 (Telegram), 每节点另有 26 项自检。多协议共享 TCP 443 (按 SNI 转发不解密)。**升级走 canary, 节点失败自动回退旧版并暂停滚动**。README 带内存对比表: 面板空闲 39–44 MiB vs 3x-ui 73–76 MiB (1 vCPU/1GB 实测, 方法见 docs/en/reference/benchmarks.md), 并诚实列出「Others are ahead」。两个 Go 二进制 + SQLite, 无 Docker; 提供 MCP 供 AI agent 操作。配套桌面客户端 **mistgate-client 仅 Windows** (5★)。 |
| [IRNova/Nova-Server](https://github.com/IRNova/Nova-Server) | 2026-07-20 | 367/91 | Shell / NOASSERTION | 自托管反审查代理平台: Xray-core + sing-box + AmneziaWG 统一在一个端口的 Linux VPS 上; 三语面板 (EN/FA/RU); **五问向导**——首访面板问五件事 (节点给谁用/大家从哪里连/怎么到达/有没有第二台服务器/谁在用), 每问可跳过且跳过时展示将采用的默认值, 未经审阅确认不写入任何配置; 全新安装即预置 starter 用户 (全协议), Quick connect 二维码让第一台设备一扫上线; Simple mode 完全隐藏内核内部, 一个开关恢复路由规则构建器等高级页; 伊朗桥接隧道。(第三方评述: hysenlabs.com/projects/irnova-nova-server, 发布 2026-09-18、更新 2026-10-06, 与项目 README 互证)。**注意: 创建于 2026-07-20, 早于本文件 2026-09-28 取数, 但原表未收录——属原调研遗漏。** 同机构 IRNova/Nova-Proxy 为 Cloudflare Worker 版 (免费层, VLESS/Trojan/SS/gRPC/XHTTP, 含 proxy chaining 与 WARP)。 |
| [paranoideveloper/forgepanel](https://github.com/paranoideveloper/forgepanel) | 2026-08-04 | 7/3 | Go / MIT | 单二进制多协议代理面板, 「一台机器、一个集群或托管平台」。README 自述 **「Zero-config creation」**: 选协议与端口, 面板自动补齐 keys/UUID/密码/REALITY 密钥对/可用伪装站点, 每个入站开箱即用独立凭据。**「自查作业的-setup 向导」**: 给域名 + Cloudflare token 即建整台多协议服务器, 写入前逐项验证前提 (token、zone、SSL mode、Cloudflare 实际代理的端口), 再向 Cloudflare 实测每个 CDN 前置入站可达性并把错误码翻译成修法; REALITY 伪装站点是**实测**而非查表。发布附 install.sh + .sha256, `forgectl update/repair/uninstall`, 一次性 setup token, 安装清单记录属主。同名另有 tryforge/ForgePanel (11★, 2026-01 后停更) 与 alexvoste/ForgePanel (5★); 活跃度最高者为 paranoideveloper (push 2026-12-07, v1.24.0), 另有第三方宿主变体 forgepanel-3rdp (Fly.io/Railway/Render, 4★)。 |

### 1b.2 结论先行的修订

原结论「现有生态里**没有第二个产品**把『0 配置 + 1 行部署』当成核心目标」:

1. **在 2026-09-28 已不完整**——Nova-Server 当时已创建两个月 (2026-07-20), 原调研漏检。
2. **在 2026-12-24 不再成立**——配置层面的「0 配置」已不稀缺: ForgePanel 自动补全全部密钥与伪装站点, Nova-Server 五问之后全自动写入, Mistgate 浏览器 SSH 完成节点接入。
3. **修订后的准确陈述**: 稀缺的是**端到端「裸 VPS → 一条命令 → 可用订阅」且以单用户为核心对象**。三个新对手都至少还要一步人工前提——Mistgate 装完面板仍要在浏览器加节点建人 (且 `--public-url`  presupposes 域名), Nova-Server 要过五问向导, ForgePanel 要域名 + Cloudflare token。**ZeroProxy 仍是唯一一条命令 + 三个输入直出订阅、且无域名也能首通 (IP 直连 + 自签, v5.1.0, 见 CHANGELOG) 的产品。** 但护城河已明显变窄: Mistgate 创建不足三个月即 358★/30 fork, 且其价值取向 (签名发行版、canary + 自动回退、诚实对比表、真隧道体检) 与本项目「可证明」哲学高度同构——它是最认真的追赶者, 不是贴牌模仿者。

### 1b.3 ZeroProxy 剩下的真实差异 (每条可在仓库内或竞品 README 核实)

1. **端到端一行部署 + 无域名首通**: 竞品均预设域名或浏览器后置步骤 (1b.1); 本项目 v5.1.0 起 IP 直连可首通。
2. **路由器端全套**: OpenWrt LuCI + zpcore (Go 控制面) + runtime (`live.sh` 现场判据唯一来源 / doctor / 能力阶梯诚实降级 / TUN 接管 / eBPF dae 性能模式)。三个新对手均无路由器客户端故事 (Mistgate 配套客户端仅 Windows; Nova/ForgePanel 的 README 未提路由器端, 2026-12-24 核对)。
3. **「可证明」工程化**: 214 项安装演练、规则存在 ≠ 有流量的 counter 判据、revert 与快照逐条比对。Mistgate 的 canary + 自动回退是最接近的跟进者, 但公开的演练与 doctor 体系仍不及本项目完整。
4. **macOS 原生菜单栏客户端** (v1.3.x): Mistgate 配套客户端仅 Windows, Nova/ForgePanel 无原生桌面客户端 (各自 README, 2026-12-24)。
5. **零构建前端 + 单文件状态**: 面板无 Node、无数据库、断网可开。Mistgate 用 SQLite, Nova-Server 自带存储。注意这是**单机单用户定位下的取舍**, 不是绝对优势。
6. **链式代理带真实出口探测**: Nova-Proxy (Worker 版) 也有 proxy chaining, 此项部分重叠; 本项目的差异在链式带真实出口探测与多落地高可用 (v2.24.0 observatory + balancer, 见 CHANGELOG)。

### 1b.4 本次更新暴露的差距 (建议并入 §5 诚实清单)

1. **发行版无签名**: Mistgate 安装器以 ssh-keygen -Y verify / OpenSSL 3.2 校验发行版签名; 本项目 SHA256SUMS 无签名 (2026-12-24《产品总结与改进》A4 已录, 修法: minisign 签名 + 公钥内置安装/升级脚本)。
2. **无公开资源实测**: Mistgate 有带方法说明的内存对比表; 本项目未实测面板常驻内存, 无从参与对比。
3. **traction 差距**: Mistgate 358★ (不足三个月)、Nova-Server 367★/91 fork (五个月), 本项目 0★/0 fork 且无对外推广 (总结 A5/C3)。
4. **AI agent 接口**: Mistgate 提供 MCP 与 agent 安装提示; 本项目有 AGENTS.md (工作区级, 不在仓库内) 与审计文化, 但无对外机器接口。

---

## 2. 分类剖析

### 2.1 多用户商业面板: 3x-ui / Hiddify / Marzban / Remnawave / Xboard

这一类是生态主体, 星标最高, 但它们的**共同成本结构**正是本项目的切入点:

1. **必有数据库**: 3x-ui 用 SQLite, Marzban 用 SQLAlchemy, Remnawave 用 PostgreSQL。部署后第一件事是迁移。
2. **必有多用户模型**: 用户名/密码/配额/到期时间/流量重置日。哪怕只有自己一个人用, 也要走一遍。
3. **必有部署向导**: 装完要登面板 → 改默认口令 → 配域名 → 申请证书 → 建入站 → 配 SNI 域名 → 才能拿到订阅链接。
   其中「证书」是最容易卡住的一步, 需要域名解析已生效 + 80 端口可达。
4. **大量选项**: 3x-ui 的入站面板有几十个字段。对追求"现在就通"的人, 这是**认知税**。

结论: 它们的「一键」只覆盖**安装**, 不覆盖**配置**。这正是本项目「0 配置」要抢的位。

### 2.2 订阅转换: subconverter / Sub-Store

- `subconverter` (C++): 把一种订阅转成另一种。部署需自建服务 + 上传配置, 是独立组件。
- `Sub-Store` (JS): 功能最强 (脚本化重写、节点筛选), 但活在客户端/云端, 需要 Node 运行时。

它们解决的是「**已有节点, 想换格式**」; 本项目解决的是「**还没有节点**」。本项目把三种订阅格式
**内建在面板里** (见 §4), 不走外部转换器, 少一个部署单元。

### 2.3 一键脚本: 233boy/v2ray

纯 Shell, 无面板, `bash <(curl ...)` 装完直接给链接。它最接近「1 行部署」, 但:

- 无面板、无流量统计、无可视化、改配置要重新跑菜单。
- 只覆盖单一内核 (Xray), 没有 Hysteria/端口跳跃。

本项目的野心正是: **保留脚本的"1 行", 补上面板的"看得见"**。

### 2.4 内核实测 (`2026-09-28` 真实二进制)

本项目直接调用上游内核, 因此内核行为即契约。下载并实跑验证:

| 内核 | 版本 | 用途 |
|---|---|---|
| Xray-core | 26.3.27 | Reality / XHTTP / WS / Trojan / Stats API |
| Hysteria | v2.12.3 | QUIC 节点 + 端口跳跃 |
| mihomo | v1.19.31 | 校验 Clash 订阅可被真实客户端解析 |
| sing-box | 1.14.2 | 校验 sing-box 订阅可被真实客户端解析 |
| sing-box | 1.13.21 | 同一份订阅在"上一个稳定大版本"上复测 (1.14 才加入的字段会在这里暴露兼容性代价) |

### 2.5 WireGuard 面板: wg-easy v15 / wg-ui / wg-dashboard (2026-10 复核)

WireGuard 不是一个能挂到 Xray 入站上的代理协议，同类产品的做法高度一致：

| 项目 | 形态 | 值得吸收的能力 |
|---|---|---|
| [wg-easy v15](https://github.com/wg-easy/wg-easy) | WireGuard + Web UI (Nuxt/Vue, SQLite) | 每客户端二维码 / `.conf` 下载、启用/停用、Tx/Rx 图表、**一次性链接**、**到期时间**、IPv6 / 自定义 CIDR、Prometheus、每客户端防火墙 |
| [EmbarkStudios/wg-ui](https://github.com/EmbarkStudios/wg-ui) | 自助客户端配置 (★1.5k, 2026-10 仍活跃) | 自助配置、服务端只读管理 |
| [wg-dashboard/wg-dashboard](https://github.com/wg-dashboard/wg-dashboard) | 传统 Web 面板 | peer 表格、二维码 / 下载、在线状态 |

共同结论:

1. **配置分发是一等公民**。官方客户端只吃标准 `.conf` 或二维码，不接受订阅链接；
   面板要给的是「这一台设备的一份配置」，不是一条全局 URI。
2. **改 peer 用 `wg syncconf`**，不是 `wg-quick down/up`。后者会把所有在线 peer 一起踢掉，
   在「加一个手机」这种操作上代价完全没必要。
3. **一次性链接 / 到期时间**是长期维护里最实用的两个小能力：前者避免把私钥留在聊天记录里，
   后者让临时设备自己失效。
4. **服务端只存公钥、客户端私钥按需下发**。本项目的面板 JSON 不返回私钥 / PSK；只有
   配置下载、二维码、一次性链接三个动作会给出。

本项目没有照搬 wg-easy 的容器 + SQLite 形态（我们的单一事实来源是 `state.json`），也没有
把 WireGuard 塞进 Clash / sing-box 订阅：mihomo 支持 WG 出站，但 sing-box 1.11 起把它标记为
废弃、1.13 移除（改成 endpoint），混进统一 `outbounds` 会让新版客户端拒绝整份配置。

另一条来自真机的经验：`wg-quick` 的内核回退只判断 `/sys/module/wireguard`，对"模块在、
但容器没有 NET_ADMIN"这一档不可靠。Debian 12 / Ubuntu 22.04+ 都提供 `wireguard-go` 包，
所以本项目改成"实际建一个临时接口"来探测内核，失败后走独立的 `wireguard-go` systemd 单元；
如果连 `/dev/net/tun` 都没有（部分 OpenVZ），则明确告知该环境无法承载 WireGuard。

---

## 3. 一手证据: 本项目采信的上游事实

以下每条都从上游源码或真实二进制中得到, 并已在 `scripts/verify.py` 里端到端复现。这些是"新闻稿
式文章"不会写、但会让面板直接启动失败的东西。

| # | 事实 | 证据 | 影响 |
|---|---|---|---|
| 1 | Xray 26.x TLS 证书字段是 `certificateFile` / `keyFile`; `certificate` / `key` 已变为 **PEM 内容数组** | `infra/conf/transport_security.go` `TLSCertConfig` | 用旧字段名会导致 Xray 拒绝启动 |
| 2 | `sniffing.destOverride` 合法值仅 `http` / `tls` / `quic` / `fakedns` | Xray 配置校验 | 写 `dns` 直接报配置错误 |
| 3 | Stats API 的路由规则 `outboundTag` 必须指向 **API 入站的 tag** (本项目为 `api`) | `infra/conf/api.go` `APIConfig{Tag,Listen,Services}` | 指 `direct` 则统计读数为空 |
| 4 | Hysteria 服务端口令是**整串比较** | `extras/auth/password.go` `auth == a.Password` | 决定订阅链接怎么写 |
| 5 | 端口跳跃判定: 端口串含 `-` 或 `,` 即视为跳跃端口 | `app/cmd/client.go` `isPortHoppingPort` | `mport` 参数必须与多端口监听一致 |
| 6 | Hysteria 伪装支持 `type: proxy` + `url` / `rewriteHost` / `xForwarded` / `insecure` | `app/cmd/server.go` `serverConfigMasqueradeProxy` | 非代理流量可反代到真实网站 |
| 7 | sing-box 1.13+ 移除入站 legacy 字段 `sniff: true` | 1.14.2 实测 `check PASS/FAIL` | 旧模板会导致订阅校验失败 |
| 8 | Clash 的 `ws-opts.headers` 必须是 **map**, 不是字符串 | mihomo `-t` 实测 | 手写序列化会产出非法 YAML |
| 9 | Xray 在**配置构建阶段**就要加载 geo 数据: 写了 `geoip:` / `geosite:` 规则而 `geoip.dat` 缺失时, 不是"跳过该规则", 而是**整份配置加载失败** (`failed to load GeoIP: cn > failed to open file: geoip.dat`) | 隔离目录实测 (26.3.27): 无 dat → 启动失败; `XRAY_LOCATION_ASSET` 指向含 dat 的目录 → 正常启动 | geo 规则绝不能"无条件下发", 必须与数据文件存在性绑定 |
| 10 | `geoip:private` 也依赖 `geoip.dat`, **不是**内置常量 | 同上 (隔离目录 + 仅 private 规则 → 同样启动失败) | 连"私有地址防护"这种基础规则都有前置条件 |
| 11 | Xray 找 geo 文件的顺序: 可执行文件所在目录 → `XRAY_LOCATION_ASSET` | 把二进制复制到空目录后立即失败, 加环境变量后恢复 | 生产必须在 systemd 单元里设置该变量, 面板调用 `xray` 时也要带上 |
| 12 | mihomo 加载含 `GEOIP` 规则的订阅时会下载 `geoip.metadb`, 默认源是 GitHub | 实测: `GEOIP,CN,DIRECT` → `can't download MMDB ... operation timed out` → 整个订阅 `test failed` | 订阅应内置 `geox-url` 指向可用镜像, 否则受限网络下用户首次导入直接失败 |
| 13 | sing-box 1.12 起**内置** `geoip` / `geosite` 规则字段被彻底移除, 分流只能改用远程 `rule_set` | 1.14.2 实测报错原文: `geosite database is deprecated in sing-box 1.8.0 and removed in 1.12.0` | 面向 sing-box 的分流模板必须用远程 rule-set, 不能再写 `route.geosite` |
| 14 | 远程 rule-set 若**不指定下载出口**, sing-box 会拿**默认出站 (即节点组)** 去下载; 节点不可达时直接 `FATAL` 起不来 (引导期死锁) | 1.14.2 + 1.13.21 双版本实测: 节点写不可解析域名时 `FATAL ... Get "http://…/ads.srs": lookup proxy.example.com: empty result`; 日志显示下载确实走了 `outbound/vless[node-A]` | 分流模板必须把下载指向直连, 否则"节点没通 → 客户端整个起不来" |
| 15 | `route.rule_set[].download_detour` (1.8~1.15 可用, 1.14 起标记废弃, **1.16 移除**) 与 1.14 新增的 `http_clients` + `route.default_http_client` 是**两代互斥写法** | 上游 `option/route.go` v1.14.2 源码 + docs「Changes in sing-box 1.14.0」; 实测 1.13.21 遇到 `http_clients` 直接 `decode config: http_clients: json: unknown field` (Options 解码用 `DisallowUnknownFields`) | v1.14.0 发布于 2026-08-31 (不到一个月), 绝大多数在用的客户端仍是 1.13 —— 默认订阅只能用 `download_detour`, 新版写法做成可选格式 |
| 16 | 写 `detour: "direct"` 的 HTTP 客户端会被拒绝: `detour to an empty direct outbound makes no sense`; **留空 detour 才是直连** | 1.14.2 实测 (http_clients 写法) | 生成 `http_clients` 时不能画蛇添足地写 `detour` |
| 17 | 证书文件"生成后消失"同样会让 Xray 拒绝启动 (`failed to parse certificate > open …: no such file or directory`) | 隔离二进制 + 指向不存在证书的 Trojan 入站 → `xray -test` exit 23 | 与 geo 数据同一个漏洞面, 启动前自检应一并兜底 |
| 18 | 远程 rule-set 的下载结果会被 `experimental.cache_file` 缓存, 第二次启动零下载 | 1.13.21 实测: 4 次启动只发出 3 次 GET (首轮各 3 次, 第二轮 0 次), 断网也能用上次数据启动 | 订阅应默认开启缓存, 启动速度和离线可用性都受益 |
| 19 | mihomo 引用 `geosite.dat` 里**不存在**的分类时, 不是"跳过这条规则", 而是**整份配置加载失败**: `rules[0] [GEOSITE,this-category-does-not-exist,…] error: load GeoSite data error, failed to decode geodata file: geosite.dat, base error: list … not found in geosite.dat` → `configuration file test failed` | mihomo v1.19.32 实测 (本机 `mihomo -t`, 数据取 MetaCubeX `geosite.dat`); 与证据 #9/#10 的 Xray 行为同一类 | 订阅里**不能出现拼错的分类名**; 新增分类只能从两份上游数据里核对过的分类里挑, 并要有白名单回归测试守着 |
| 20 | `geosite:cn` **不是国内域名的全集**: MetaCubeX `geosite.dat` 的 `cn` 有 111224 条, 但 `alipay.cn` / `alipay.com.cn` / `alipaylog.com` / `aliapp.org` / `cup62.cn` / `chinaunionpay.com.cn` / `baidu.cn` / `baidu.com.cn` / `duapp.com` / `duapps.com` / `mmstat.com` / `snssdk.com` / `alimama.com` / `amap.net` / `quyaoya.com` 这些确定的国内域名都不在 `cn` 里 | 把 `geosite.dat` 按 protobuf 解出各分类后逐条核对 (本机脚本); 它们落在公司分类里: `tencent` 683 / `alibaba` 463 / `aliyun` 88 / `bytedance` 955 / `baidu` 132 / `unionpay` 14 / `geolocation-cn` 5388 条 | 只写 `geosite:cn` 会漏直连; 补齐方式是"显式域名兜底 + 多选几个公司/地理分类" |
| 21 | 微信 / 支付宝生态的关键域名分别由谁覆盖: 公众号与登录长连接在 `qq.com` 之下 (`mp.weixin.qq.com` 等), 小程序运行环境是 `servicewechat.com`, 公众号图片是 `qpic.cn` / `qlogo.cn`, 支付是 `tenpay.com` / `wechatpay.com`; 支付宝小程序资源是 `alipayobjects.com`, 云闪付是 `cup62.cn` | 对 `geosite.dat` 的分类做后缀匹配核对 (同 #20 的脚本) | "国内 App 一定直连"必须按**生态**列显式域名, 而且要独立于分流数据库 (路由器降级时数据库是空的) |

### 3.1 一个反直觉的口令陷阱

Xray 的 VLESS/Trojan 用 `user:pass@` 是 **HTTP Basic 风格的 URI 语法糖**; 但 Hysteria2 的
`hy2://` URI 里, 客户端会把 `user:pass` **整串**当作 auth 发给服务端, 而服务端做的是整串比较
(见证据 #4/#5)。因此生成 Hysteria2 链接时**只能写密码, 不能写 `user:pass`**, 否则认证必然失败。
这一点在 `backend/zeroproxy/share_links.py` 中已固化, 并由真实客户端解析测试守护。

### 3.2 sing-box 分流模板: 三种写法的实测定档

证据 #14~#16 凑在一起, 就变成一道必须做选择的兼容题。三种候选写法在**两个真实版本**上的表现:

| 写法 | sing-box 1.13.21 | sing-box 1.14.2 | 结论 |
|---|---|---|---|
| 不指定下载出口 (改版前) | 下载走节点; 节点不可达 → `FATAL` | 同上, 且多一条废弃警告 | ✗ 引导期死锁 |
| `rule_set[].download_detour: "direct"` | **启动成功**, 下载走 `outbound/direct` | **启动成功**, 走直连, 有废弃警告 (1.16 移除) | ✓ 默认采用 |
| `http_clients` + `route.default_http_client` | ✗ `unknown field "http_clients"` | **启动成功**, 零警告 | ✓ 作为可选格式 |

因此本项目默认订阅 (面向**当前在用的 1.13 / 1.14**) 统一写 `download_detour: "direct"`, 并额外提供
`?format=singbox-next` 给 1.14+ 客户端生成 `http_clients` 写法。两者都由 `scripts/verify.py`
每天用"本地 rule-set 镜像 + 不可解析节点"实跑验证: 只有下载确实走了直连, 进程才能活下来。

---

## 4. 本项目的技术取舍 (吸收了什么, 拒绝什么)

**吸收自竞品**:

| 能力 | 来源参考 | 本项目实现 |
|---|---|---|
| VLESS + Vision + Reality 主力节点 | 3x-ui / Xray 社区默认推荐 | 默认节点, 免证书, 端口 8443 |
| VLESS + XHTTP + Reality | Xray 25+ 新传输 | 新增节点, 端口 8445 (特征最接近普通 HTTP) |
| Hysteria2 + 端口跳跃 | Hiddify / hysteria 官方 `mport` | UDP 30001 + 跳跃段 31001/32001 |
| Clash / sing-box / 通用 三格式订阅 | subconverter / Sub-Store | 内建生成, 无外部转换器 |
| 流量统计 (Stats API) | 3x-ui / Marzban | gRPC StatsService, 每节点上下行 |
| 订阅链接恒定 | 3x-ui `subId` / Sub-Store | 状态驱动, URL 永不随配置变更而变 |
| 证书自动续期 | 通用 | certbot `--keep-until-expiring --expand` |
| 私有地址防护 / 广告拦截 | 3x-ui 的路由模板、Hiddify 的 ACL | `geoip:private` + `geosite:category-ads-all` → `blackhole` |
| 分流数据库分发 | 商业面板自带 geo 同步 | 多镜像下载 + 真实 `xray -test` 校验 + 原子替换 + 每周自动更新 |
| 配置备份/迁移 | Marzban / 3x-ui 的备份功能 | 单文件 JSON + SHA-256 校验 + 一键还原 |

**刻意拒绝** (为了守住「0 配置」):

| 不做 | 理由 |
|---|---|
| 数据库 | 状态是一个 `data/state.json`, 无迁移、无依赖 |
| 多用户 / 配额 / 计费 | 目标是个人与小团队; 引入即成商业面板复杂度 |
| 强制域名 + 证书 | Reality 免证书是默认主力, 证书只在 WS/Trojan 分支可选 |
| 安装后配置向导 | 首次访问用引导令牌一键生成全部 5 个可用节点 |
| 外部订阅转换器 | 三格式内建, 少一个部署单元和故障点 |

**安全模型对标**: 竞品多为"安装即监听公网 + 默认口令"。本项目改为: 面板仅 127.0.0.1 回环,
由 nginx 终结 TLS; 首次初始化需一次性引导令牌 (`data/bootstrap_token`, 0600, 用后即删),
登录带 `2^n` 秒递增封禁, 并下发 CSP / X-Frame-Options / nosniff 等安全响应头。

---

## 5. 差距与后续路线 (诚实清单)

本项目**当前不如**竞品的地方:

1. **无多用户/配额** — 3x-ui / Marzban / Remnawave 的主战场, 本项目不覆盖 (定位差异, 非缺陷)。
2. **分流规则可定制性** — 已有三档模板 (智能/全局/直连), 但不支持用户自定义规则集
   (Sub-Store 在这一层更强)。
3. **无 Docker 交付** — 目前是 Shell 一行部署, 未提供镜像。
4. **无多域名/多证书** — 单域名单证书。
5. **IPv6 未专门处理** — 双栈环境需手动确认。
6. **核心二进制更新非自动 (故意)** — 面板「一键更新」只换面板代码; 要连 Xray / Hysteria 2
   一起升到最新, 需在「程序更新」卡片上勾「同时升级内核」(命令行等价 `ZP_UPDATE_CORE=1`)。
   默认不执行是**有意的**: 内核大版本会改变配置语义 (Xray 25 移除 `allowInsecure` / 证书字段改名 /
   REALITY 换密钥算法 / geo 数据加载策略收紧), 这种风险应由用户决定, 而不是由更新按钮顺手承担。

### 已补齐 (本轮)

| 原差距 | 现状 |
|---|---|
| 无节点健康/延迟探测 | `GET /api/probe`: Reality/Trojan 走**完整 TLS 握手**, WS 走 TCP, Hysteria 走 UDP 监听检测, 另测出口 RTT |
| 无分流数据自动更新 | GeoIP/GeoSite 多镜像下载 + `xray -test` 真机校验 + 原子替换, 面板后台每 6 小时检查、7 天 TTL; **版本可见** (上游数据集构建日期 + 提交 sha + 每个文件的 sha256 指纹, 见 `GET /api/geodata/check`) |
| 更新数据只能靠"重下 28 MB" | v2.6.22 起先比对仓库发布的 `<文件>.sha256sum` (几十字节), 内容一致就跳过下载; 只在真的变了才下 |
| 无备份/恢复 | `GET /api/backup` / `POST /api/restore`, 带 SHA-256 校验和与三重校验 |
| 订阅只有一条硬编码规则 | 三档**客户端分流模板** (智能分流 / 全局代理 / 全部直连), 面板切换或 `?rules=` 覆盖; Clash 侧带 5 个策略组, sing-box 侧带 selector/urltest 出站组 |
| 启动期可能被 geo 数据卡死 | `systemd ExecStartPre` 调用 `python -m zeroproxy.geodata guard`: 数据缺失或配置自检不过就按当前状态重新生成, 保证核心先起来 (证书丢失同路径兜底) |
| 国内热门 App (微信/支付宝/公众号/小程序) 直连 | **不依赖分流数据库**的显式域名层 (约 200 条, 按生态分组) + 有数据时补 `geolocation-cn` 与六个公司分类; 降级配置里也保留 —— 见 README 8.43 与上面的证据 #19~#21 |

---

## 6. 引用

- GitHub REST API `GET /repos/{owner}/{repo}` — 星标/语言/许可/推送时间, 取数于 2026-09-28。
- Xray-core 源码: `infra/conf/transport_security.go`, `infra/conf/api.go`,
  `transport/internet/splithttp/config.go` (版本 26.3.27)。
- Hysteria 源码: `app/cmd/client.go` (`isPortHoppingPort`, `fillServerAddr`),
  `app/cmd/server.go` (`serverConfigMasquerade*`), `extras/auth/password.go` (v2.12.3)。
- GeoIP/GeoSite 数据: [Loyalsoldier/v2ray-rules-dat](https://github.com/Loyalsoldier/v2ray-rules-dat)
  release 分支 (每日构建); 客户端侧数据源 [MetaCubeX/meta-rules-dat](https://github.com/MetaCubeX/meta-rules-dat)。
- sing-box 源码: `option/route.go` / `option/options.go` / `option/http.go` (v1.14.2),
  `docs/configuration/route/*` 与 `docs/configuration/shared/http-client*` (字段版本号与语义)。
- 端到端复现: 见仓库 `scripts/verify.py` (真实内核 **77/77**) 与 `backend/tests/` (**175 项**: 169 通过 / 6 跳过, 跳过多为 Linux 专属校验或需要真实内核二进制)。

原始取数结果保存在开发机的 `/tmp/zp-bin/competitors.json` (临时文件, 不入库)。
