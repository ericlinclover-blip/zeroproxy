# ZeroProxy 路由器客户端分析与升级建议（2026-12-23）

分析对象：路由器客户端 1.4.64（SCRIPT_VERSION，router_client.py:187）、zpcore Go 控制面、mihomo v1.19.34 数据面、dae eBPF 性能模式、LuCI 本地界面、面板侧 /c/* 交互面。
分析依据：两份代码精读报告（安装/配对/控制面 + 数据面/LuCI，均带 file:line 证据）、仓库设计文档（ROUTER-ARCHITECTURE-1.4.61、ROUTER-ONBOARDING-1.4.62、ROUTER-CLIENT-REDESIGN）、以及截至 2026-12-23 的全网生态调研。

---

## 0. 总评

路由器客户端在同类开源生态（Nikki / OpenClash / PassWall2 / HomeProxy / ShellCrash）中处于**第一梯队偏上**，其核心工程理念——**意图与证据分离、诚实状态、能力协商、优雅降级**——比大多数竞品更彻底：

- 状态面用四个独立时间戳（last_seen / control_seen / actual_at / report_at）区分「可达、控制在线、进程在跑、流量在过」，90 秒窗口，拒绝用下载掩盖失联（devices.py、ROUTER-ARCHITECTURE-1.4.61）。
- 安装面有可恢复配对（HMAC 确定性派生 secret、15 分钟恢复窗口、服务端只存哈希）、断点续装脚本、Range 续传、候选内核 `-v` 试跑后原子替换（router-install.sh、devices.py:165-167）。
- 数据面五档能力阶梯（ebpf→tun→tproxy→redirect→none）+ 装机时逐级降级验证 + 现场判据唯一来源 live.sh（「规则存在≠有流量」）。
- opkg→apk 迁移处理成熟到覆盖厂商固件混合状态（router-install.sh 中 opkg/apk 双路径 + 混合态兜底）。

**真正的改进空间不在架构重构，而在三层：**

1. **运行时自愈没有达到安装时自愈的严谨度**——装机时的降级阶梯很完整，但装机之后数据面坏掉（节点全死、fw4 reload 冲掉规则、offload 绕过）时系统只会「保持现状并上报」，不会自我修复。这与「无感通透」的差距最大。
2. **服务端协议生成落后于路由器内核已具备的能力**——mihomo v1.19.34 已内置 anytls/shadowtls/restls/jls/shadowquic/tuic，而面板只生成 VLESS×3 + Trojan + Hysteria2 五种节点。内核在等面板。
3. **2026 年的网络技术红利尚未收割**——ECH（RFC 9849 已标准化）、eBPF 直连旁路、多 WAN/MPTCP、QoS/CAKE 与代理的共存，都是可落地的差异化方向。

---

## 1. 现状：安装对接 / 交互逻辑 / 功能逻辑

### 1.1 安装与配对（首跳 → ready）

| 阶段 | 实现 | 证据 |
| --- | --- | --- |
| 首跳 | 一行命令最多 5 次拉脚本；`--no-check-certificate` 仅在面板非「域名+Let's Encrypt」时加入；脚本带 `x-zp-install-sha256` 头供 1.4.45+ 校验 | routes/common.py:679、:690-699；routes/clients.py `_client_script` |
| 互斥与续装 | 符号链接锁（内容 pid:boot_id）+ `.reclaim` 二次互斥回收陈旧锁；`install-resume.sh`（0600）供断点续装；trap EXIT/INT/TERM 打印继续命令 | router-install.sh:146-184、:239-264 |
| 预检 | apk/opkg 感知；闪存空间检查（新装约 90MB、换内核额外 90MB、已下前缀可抵扣）；面板探测对证书类错误（curl 51/60）才降级 TLS 并告警 | router-install.sh:739-804、:283-315 |
| 配对 | 32 位 hex 码、TTL 30 分钟、同屏最多 6 条；路由器生成 256 位请求证明存 `.pair/<code>`（0700/0600）；secret = HMAC-SHA256(request_id, `code:device_id`) **确定性派生**，恢复窗口 15 分钟内同请求证明重放返回同一凭据；服务端只存两个 SHA256 | devices.py:40-43、:159-167、:201-208、:252-263；router-install.sh:905-938 |
| 依赖 | 先探测后安装（缺什么装什么）；opkg update 预算 30s、单包 60s | router-install.sh:1695 |
| 内核 | 面板直传优先、太慢/失败转镜像（顺序可对调）；Range 续传（前缀保留、摘要绑定）；`gzip -t` 判定；解出 `.new` → `-v` 试跑 → 原子替换；替换前 ≥90MB 否则保留旧内核 | router-install.sh:2175-2255 |
| 运行组件 | `/c/rt/bundle?ui=1` 合包（10 运行组件+7 界面文件，整包 X-ZP-Sha256）；GeoIP/GeoSite 并行子 shell、各自预算与体积闸门 | router-install.sh:2411、:2509-2613 |
| 安装进度 | `/c/install/report` 独立通道（不刷 control_seen）；stage 九段、seq 栅栏、15s 同 seq 节流、120s 无进度显示 interrupted；终态本机回执 + installation_ack 删除 | device_installation.py:19、:49、:64；router-install.sh:213-228 |
| 验证 | 真启动后等数据面生效而非命令跑过；失败沿 tun→tproxy→redirect 降级；TUN 另有一次去掉 auto-redirect 的自愈 | router-install.sh:3285-3308、:3375-3518 |
| 可选件 | zpcore/UI 永不失败安装：版本一致跳过、404/摘要不符只 note、内置三件套兜底（与 client/luci/ 逐字节一致，pytest 钉住） | router-install.sh:2730-2800、:2988-3003、:3101 |

### 1.2 控制面（心跳与收敛）

- zpcore Go 交换：整轮 12 秒预算、并发槽 8、最多 32 台面板、单次 3.5s×3 次、仅网络/5xx/429 重试、100-350ms 抖动、`.tmp+rename` 原子发布、64KiB 上限、响应校验 desired 布尔 + rev 16 位 hex（agent/exchange.go:55、:72、:84-87、:129、:153、:208-215）。
- desired 收敛：每台面板的意图持久化到 `revisions/<key>.control`（面板失联时其 OFF 不会被静默变 ON，agent.sh:839-846）；任一台 desired=false 即 any-false-wins；`local.override` 本机覆盖最高优先级且全部面板失联时仍执行（agent.sh:923-929、:1011-1023）。
- 配置事务：rev 变化或 ≥21600s 才拉配置；`.new` → `mihomo -t`（30s）→ 替换；失败回滚 `config.yaml.previous`（agent.sh:579-648、:1072-1086）。
- 退避：5/10/20/30s 递增（agent.sh:847-849）；稳定态 30s 心跳。

### 1.3 数据面

- 能力阶梯选择：`choose_datapath()` 按 perf 在用过→ebpf、NET_TUN→tun、NET_TPROXY→tproxy、NET_REDIRECT→redirect（router-install.sh:1665-1674）；covered 映射 tun=full、tproxy=lan、redirect=lan_tcp、ebpf=full（:1650-1663）。
- TUN：system 栈、auto-route/redirect/detect-interface、MTU 按 WAN 实算（1280-1500）、`dns-hijack any:53`；tunfw.sh 补 fw4 放行规则（按 comment 认领、有界回收），agent 每轮幂等补一次抗 fw4 reload（tunfw.sh:43-97；agent.sh:941-947）。
- TPROXY：策略路由 table 20290 + mark 0x1fe/0x1ff；nft 表只接管 LAN 口、豁免 local4/local6 与已标记出站、dport 53 走 dns 链、TCP+UDP 双栈 tproxy 到 :7893；ipv6=0 时 reject 公网 v6 转发（tproxy.nft:2-64；tproxy.sh:18-54）。
- REDIRECT：iptables nat 挂局域网口（接口名 uci 取值兜底 br-lan，绝不退化成所有接口）；TCP→7892、DNS→7874；公网 UDP 一律 REJECT（zp_udp_guard，防 QUIC/STUN 绕过）；无 ip6tables 时如实记 caps ipv6=0（redirect.sh:6-15、:45-119）。
- 现场判据：live.sh 的 zp_live_mode/zp_live_covered 是唯一来源，cgi 与心跳都按现场而非意图上报（live.sh:57-82）。
- DNS：fake-ip 198.18.0.1/16 + 精选过滤（WebRTC/STUN 绝不进 filter，有泄漏被风控的真实历史）；nameserver-policy 国内 223.5.5.5/119.29.29.29、海外经代理 DoH；proxy-server-nameserver 纯 IP 防死锁；SNI sniffer 覆盖 HTTP/TLS/QUIC（share_links.py:675-786、:1506-1516）。
- dae 性能模式：BTF 门槛（装机自动补）、`dae validate` 不过不动现有数据面、进入后一次性出口验证（排除双数据面与「出口=本机 WAN」）、看门狗连续 3 轮进程不在自动回退（perf.sh:285-542）。

### 1.4 交互（面板 + LuCI + CLI）

- 面板设备页：开关提交期间禁用、以真实设备回报确认（操作代数丢弃旧回包、最长观察 90s）；安装阶段自动出现、自动刷新、不制造无依据百分比（views/clients.js、clients.py:1298-1372）。
- LuCI：五工作区（接管/路线订阅/局域网设备/诊断/维护日志）；鉴权三路（一次性令牌→cookie→LuCI 会话 ACL）；「已发现」诚实标注（在线≠流量过代理）；更新按钮十步进度状态机；perf 仪表盘表针用 WAN 口真实字节差分（perf.js:23、:168-187）。
- CLI：`zeroproxy on/off` 同时写 local.override 并经 /c/report set_desired 同步面板（面板仍是唯一事实来源，审计 actor=device）；模式切换走 mihomo 9090 API。

---

## 2. 与「无感通透」的差距（按影响排序）

### P0 —— 真实场景下会破坏「无感」的

1. **转发卸载静默绕过**：software flow offloading / HNAT 开着时，tproxy/redirect 档已建立连接绕过 netfilter 直出 WAN。代码只探测并提示「要稳就关掉」，不自动修（router-install.sh:1536-1541、:1855-1858）。用户不照做就静默漏流量——这是「无感」最大的单点漏洞。
2. **REDIRECT 档只接管 TCP**：公网 UDP 一律 REJECT（redirect.sh:60-62），QUIC/STUN/语音/游戏在该档直接不可用或回落 TCP，注释自己承认「语音/游戏需要 TUN/TPROXY」。老固件上这一档会被自动选中而用户无感。
3. **运行时没有连通性驱动的降级/自愈**：降级阶梯只在装机 verify() 跑（router-install.sh:3285-3308）；装机之后节点全死、nft 表被外部冲掉时，agent 只「保持现状并上报」（agent.sh:1006-1037）。perf 看门狗只判 dae 进程存活不判连通性（perf.sh:531-542），进入时出口验证是一次性的。doctor 是手动触发。
4. **IPv6 防护不一致**：TPROXY 档 ipv6=0 时显式 reject 公网 v6 转发（tproxy.nft:59-64），但 REDIRECT 档无 ip6tables 时既无接管也无 reject——公网 IPv6 直接漏出，只靠文字提示（redirect.sh:94-96、:119-120）。性能模式下路由器自身 v6 出口不被 dae 接管（perf.sh:210-213）。
5. **DNS 边缘情况**：客户端硬编码 DoT(853) 在 TPROXY 档被接走但 mihomo 无 853 服务（行为未定义）、REDIRECT 档被 REJECT；dnsmasq 上游若指向 127.0.0.1 则 dns_output 链因 local4 RETURN 不劫持，该查询绕过 mihomo（tproxy.nft:53）。

### P1 —— 体验与健壮性缺口

6. **healthy 恒为 false 硬编码**（agent.sh:969）：数据面健康位通道形同虚设，「内核在跑但配置陈旧」与「健康」在面板侧不可区分。applied_rev 是唯一收敛证据。
7. **geo 数据无 TTL/版本比对**：ensure_geo 只在缺失时重取（agent.sh:656-661）；面板侧数据更新后设备最长等 rev 变化或 6 小时轮询，CN 分类过期不会自愈。
8. **agent.sh 主循环单线程**：apply_config（含 mihomo -t 30s）与 ensure_geo（预算最长 600s）同步阻塞下一次心跳（agent.sh:651-766）——1.4.61 文档自认的债，代码未解决。
9. **Shell 兼容路径非原子**：`.response` 直接 printf 写入（agent.sh:831），崩溃可读到半截；退避无抖动（5/10/20/30 固定），面板恢复瞬间多台旧机可能同时重连。
10. **local.override 粘性认知分叉**：本机 on/off 后面板恢复也不交回，直到手动 `zeroproxy local-auto`——与「面板是唯一开关出处」的其他语义并存，用户易困惑。
11. **客户端「已发现」≠「在走代理」**：clients 列表只读 DHCP 租约/ARP、online 恒 true（cli:1375-1400），无活跃探测；文案缓解但用户仍会误读。
12. **弱网安装进度先显示「已中断」**：install_send 超时仅 2s 不重试（router-install.sh:195-212）+ 服务端 120s stale 判定——安装仍在跑但界面先报 interrupted。
13. **update 版本闸门只比前三段**（cli:~1541 awk）：第四段修订号差异被忽略。
14. **订阅密钥走查询参数** `/c/sub/<id>?k=<secret>`（clients.py:1134-1147）：进反代/访问日志，未见脱敏。
15. **ui.token 长期静态无轮换**（router-install.sh:2695-2700）；令牌经 URL 传递可能进浏览器历史（有 no-referrer + cookie 缓解）。
16. **面板数 >32 整轮失败**（exchange.go:84-87）而非截断处理。
17. **LuCI iframe 固定 640px** 依赖宿主桥动态改高（status.js:9、app.js:1188-1197），桥失败内容被裁切。

### P2 —— 已知设计取舍（记录在案）

- 配对 secret 可由「路由器文件 + 配对码」再推导（devices.py:165-167）——恢复窗口的代价，可接受。
- 恢复要求设备仍存活（devices.py:159-161）——删设备后码不可恢复，已文档化。
- dae 模式跳过 vless-xhttp 节点、只用第一台面板的节点（dae_config.py:36；perf.sh:68-77）——多面板/纯 XHTTP 用户切性能模式后节点集合不一致。
- 内核替换 ≥90MB 硬门槛，小闪存设备无「直接覆盖」备选（router-install.sh:2199-2203）。

---

## 3. 底层网络技术突破机会（截至 2026-12-23 全网案例）

### 3.1 ECH 已标准化（RFC 9849）——SNI 嗅探红利在消退

ECH 让 TLS ClientHello 的 SNI 也加密，纯 SNI 分流/识别开始失效（mihomo issue #2635：fake-ip 模式下 HTTPS/SVCB 记录被拦截）。ZeroProxy 的位置其实**有利**：主分流路径是 fake-ip 反查 + DNS nameserver-policy（域名在 DNS 阶段就已分类），SNI sniff 只是直连 IP 流量的补充。建议：跟踪 mihomo 的 ECH 处理（HTTPS/SVCB 记录解析），把「DNS 优先、SNI 兜底」的架构讲成卖点；服务端配合（Xray 侧 ECH/Finalmask，见 3.2）。

### 3.2 协议代差：内核已就位，面板没跟上（最便宜的升级）

mihomo v1.19.29+ 已内置 **anytls、shadowtls、restls、jls、shadowquic、tuic**；v1.19.33 有 TUN dns-mode；v1.19.35 可关 fake-ip 的 redir-host 映射。而面板当前只生成 VLESS×3（Reality/XHTTP/WS）+ Trojan + Hysteria2 五种节点（share_links.py 核实）。路由器内核在等面板：

- **AnyTLS**：比 TLS-in-TLS 更轻的抗审查传输，mihomo 原生支持，服务端 Xray 侧也有对应实现——加一种节点类型即可让路由器无感受益。
- **shadowtls / shadowquic**：针对深度包检测的握手伪装，正是「无感」在审查场景的延伸。
- **Xray Finalmask / ECH**（服务端）：ROUTER-CLIENT-REDESIGN 10 月时标注「不适用（面板不生成）」，现在 Xray 26.x 已具备能力，属于服务端生成器的扩展项。
- 生态参照：PassWall2 的卖点就是「按节点选内核 + 多协议」，HomeProxy 用 sing-box .srs 规则集压内存。ZeroProxy 的内核已经比它们统一，缺的只是节点类型的生成。

### 3.3 eBPF：dae 模式有真价值，但当前是「半成品卖点」

dae 的核心优势是**真直连旁路**（内核态直接放行直连流量，不过用户态）与按进程/MAC 分流。当前实现的局限：只用第一台面板节点、跳过 XHTTP、DNS 无加密（只有 udp alidns + tcp/udp googledns，dae_config.py:43-46）、看门狗只判进程。两条路：要么补齐（多面板、加密 DNS、连通性看门狗）把性能模式做成真差异化；要么在界面上诚实标注当前边界。生态参照：dae 官方仍在活跃演进（eBPF in production 系列），PassWall 系也在跟进 eBPF 分流。

### 3.4 QoS/CAKE 与代理共存——「通透」缺的延迟保障

代理隧道把每应用流量搅成一条加密流，WAN 口 CAKE 看不到 DSCP，bufferbloat 时游戏/语音延迟劣化且无解。可行方向：① 安装时可选启用 `piece_of_cake.qos` + 95% 线路速率（社区共识配置）；② mihomo/dae 侧对延迟敏感组做 DSCP/ECN 标记透传（需要内核支持）；③ 至少把「开 QoS 后代理吞吐损失」做成 bench 可选项。这是从「能通」到「通透」的关键一跳，目前全网没有谁真正做好。

### 3.5 多 WAN / MPTCP——当前全程单 WAN 假设

局域网口取 `uci network.lan` 单值兜底 br-lan（redirect.sh:10-15）、WAN 探测取默认路由第一个 dev（perf.sh:218-227）、dae `wan_interface: auto`、mihomo auto-detect-interface——双宽带/5G 备份/策略路由场景下接管哪条口不确定。生态参照：OpenMPTCProuter v0.65（kernel 6.18，MPTCP BPF 调度器 ECF/BLEST/overflow）把多线聚合做成产品级。对家庭用户，「光纤断自动切 5G 且会话不断」是比协议堆料更强的无感卖点。MPTCP 到代理服务器方向（mptcp-hysteria 类）尚早期，可观望。

### 3.6 mihomo 1.19 新旋钮的即时收益

- `fake-ip-filter-mode: rule`（v1.19.19）：过滤规则可维护性提升。
- 规则命中/未命中 RESTful API（v1.19.19）：可做「这条流量为什么走了直连」的解释器——「通透」的可解释性。
- TUN `dns-mode`（v1.19.33）：DNS 行为更精细可控。
- PROCESS-NAME-WILDCARD：为按进程分流（dae 的强项）补了 mihomo 侧能力。

### 3.7 真机验证矩阵（文档自认的边界）

设计文档明确：自动测试与隔离演练不能证明真实 OpenWrt 长期稳定性、LAN 全设备接管、WAN 吞吐。建议建立真机验收矩阵：首装/弱网/掉电恢复/系统重启/fw4 reload/LAN 多终端/24-72h 持续运行/IPv4+IPv6/TCP+UDP，每种固件（24.10 opkg、25.12 apk、厂商混合态）各跑一遍。这比任何新功能都更「无感」。

---

## 4. 路线图建议

### Wave A —— 无感加固（最高杠杆，建议先做）

1. 转发卸载自动处理：探测到 offload 开启且会绕过时，提供一键修复（或安装时默认关闭并告知），而不是只提示。
2. 运行时健康驱动回退：把装机时的降级阶梯延伸到运行时——节点全死/N 轮探测失败时自动降档或重启数据面；perf 看门狗加连通性判据。
3. REDIRECT 档诚实化：选中该档时明确告知「语音/游戏可能不可用」，或默认引导到 TPROXY。
4. IPv6 泄漏统一防护：REDIRECT 档无 ip6tables 时补 reject（与 TPROXY 档对齐）。
5. DoT 853 显式处理 + dnsmasq 上游 127.0.0.1 情形覆盖。
6. geo 数据加版本比对/TTL，面板更新后设备侧能自愈。

### Wave B —— 协议代差（便宜且差异化）

7. 面板新增 AnyTLS 节点生成（内核已支持，服务端 Xray 对应实现评估）。
8. shadowtls/shadowquic 作为审查场景的可选节点类型。
9. 评估 Xray Finalmask/ECH 服务端生成。

### Wave C —— 体验跃迁

10. 真实健康信号：用数据面探测证据替换 healthy=false 硬编码。
11. 按设备分流策略（PassWall2 式设备级访问控制：指定 MAC/IP 直连或代理）——家庭场景刚需。
12. 规则命中可解释器（mihomo 1.19 rule API）。
13. ui.token 轮换 + 订阅密钥脱敏（日志侧）。
14. agent.sh 主循环异步化（解 1.4.61 旧债：配置事务不阻塞心跳）。

### Wave D —— 前沿（可选，按用户画像）

15. 多 WAN 感知与 5G 故障切换（对标 OpenMPTCProuter 的体验，不必抄 MPTCP 聚合）。
16. QoS/CAKE 集成与代理吞吐 bench。
17. dae 模式补齐（多面板、加密 DNS、连通性看门狗）或诚实标注边界。

---

## 附：证据来源

- 安装/配对/控制面精读：`~/.hermes/cache/delegation/live/deleg_e4b51837/task-0.log`（2026-12-23）
- 数据面/LuCI 精读：`~/.hermes/cache/delegation/live/deleg_e4b51837/task-1.log`（2026-12-23）
- 仓库文档：docs/ROUTER-ARCHITECTURE-1.4.61.md、docs/ROUTER-ONBOARDING-1.4.62.md、docs/ROUTER-CLIENT-REDESIGN.md
- 生态调研（2026-12-23）：Nikki/OpenClash/PassWall2/HomeProxy/ShellCrash 对比与内存实测、mihomo v1.19.x release 记录、ECH RFC 9849 与 mihomo #2635、dae eBPF 演进、OpenMPTCProuter v0.65、CAKE piece_of_cake.qos 实践、OpenWrt 25.12 apk 迁移。