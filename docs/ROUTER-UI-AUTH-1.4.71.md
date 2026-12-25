# ROUTER-UI-AUTH —— 路由器界面授权模型：威胁模型与 1.4.71 变更

> 2026-12-25 · 基线：面板 5.4.6 / 客户端 1.4.71。
> 本文回答四个问题：① 令牌能不能省？② X-Real-IP 信到哪一步、为什么不信 XFF？
> ③ 版本戳是干什么的、为什么只 warn 不拦？④ 「米黄页面」之谜的定论。
> 代码行号以 1.4.71 为准；改动清单见 §8。

## 1. 三条真机反馈与结论

1. **「带令牌的地址不好用」**——安装摘要与 `zeroproxy ui` 打印的永远是 `?k=令牌` 那条，
   用户每次打开都要拖一条长地址。→ 1.4.71 改为**普通地址在前、令牌地址作后备**（§5.3）。
2. **「令牌能不能干脆去掉」**——页面 GET 已经会种一年期 cookie，令牌是不是冗余？
   → **可以降级、不可无条件省去**（§3–4 是完整的威胁模型推导）。
3. **「用户截图里的页面是米黄色的，与手册对不上」**——仓库里的页面从来不是米黄色。
   → 定论见 §6：陈旧副本，或 CSS 未生效的浏览器默认渲染。

## 2. 授权模型现状（1.4.71 之前）

cgi 的鉴权是「满足任意一条即放行」（`luci/cgi:72-112`）：

- **⓪ 只读动作 + 局域网来源 + Host 是本地 IP/名字** → 免令牌（看状态「无感」）；
- **① `?k=` 令牌**（地址栏或表单带上）；
- **② 已种的 `zp_ui` cookie**（页面 GET 时种下，Max-Age 一年，`luci/cgi:87,164`）；
- **③ LuCI root 会话**（`sysauth` cookie + ubus 校验，仅 LuCI 固件）。

写动作另过三重门禁（`luci/cgi:238-257`，与 zpcore 的 writeGuard 同语义）：
Sec-Fetch-Site 不得 cross-site；带 Origin 必须与 Host 同源；请求体必须是 JSON。

种 cookie 的条件（`luci/cgi:160-165`）：页面 GET + **真实局域网 REMOTE_ADDR** + Host 可信。
Host 校验防 DNS rebinding：攻击者域名解析到路由器 IP 后 Host 仍是外站名，
享受不到「局域网自己人」的待遇。

## 3. 威胁模型：防的是谁

| 攻击者 | 能做什么 | 防线 |
|---|---|---|
| 局域网里的其他设备 | 直接打开普通地址 | ⓪ 只读免令牌；**写仍要凭据**——局域网不是安全区（IoT、访客 Wi-Fi 都在里面） |
| 浏览器里的恶意网页（跨站 fetch / DNS rebinding） | 用用户的浏览器够到路由器地址 | SameSite=Lax（跨站请求带不上 cookie）+ Host 校验（防 rebinding）+ 写动作三重门禁 |
| WAN 上的攻击者（端口转发 / 公网 IP） | 直接打路由器的地址 | 令牌是唯一长期凭据；cookie 只在局域网页面 GET 时种下 |

关键不对称：**读**便宜（状态信息不敏感，局域网即信任），**写**贵（写动作以 root 跑 CLI，
一条跨站 POST 就能改配置、重启代理）。所以 ⓪ 免令牌只对只读动作成立（1.4.68 收紧，
`router_client.py:189-191`），写动作永远要凭据。

## 4. 按固件形态分类：令牌什么时候能省

| 形态 | REMOTE_ADDR | 种 cookie | 写动作 | 结论 |
|---|---|---|---|---|
| 直连型（uhttpd / busybox httpd / zpcore 直接绑 LAN） | 真实局域网 IP | ✅ | 首次打开后以 cookie 无感 | 令牌**可降级为后备** |
| 代理型（nginx + fcgiwrap） | 127.*（代理自身） | ❌（1.4.71 前连只读都「未授权」） | 要令牌或 LuCI 会话 | 令牌**不可省** |
| 无 LuCI 固件（GL.iNet 系） | 视形态 | — | 没有会话兜底；cookie 丢了只剩令牌 | 令牌是**唯一长期凭据** |

「降级而不省去」的三条理由：

1. **成本一行**：令牌就是 `/etc/zeroproxy/ui.token` 一个文件，无条件生成
   （`router-install.sh` install_ui 内、LuCI 分支之前——测试钉住这个顺序）；
2. **回退路径**：cookie 被清 / 换浏览器 / 隐私模式 → 令牌地址是唯一回来的路；
3. **设备卡**：agent 上报给面板的 ui 地址保持令牌形态（`runtime/agent.sh:187-189`）——
   面板「一键入口」要永远能用，不依赖那个浏览器有没有 cookie。

## 5. 1.4.71 的设计决策与理由

### 5.1 X-Real-IP：只在回环时信、只用于只读放行（`luci/cgi:97-111,235`）

- **为什么信**：代理型固件下 REMOTE_ADDR 恒为 127.*，客户端真实地址在 X-Real-IP 里
  （nginx `proxy_set_header` 的惯例，fcgiwrap 原样转成 CGI 环境）。不信它，代理型固件的
  「无感」就只覆盖页面渲染——数据接口全部「未授权」，用户必须用带令牌的地址。
- **为什么只在回环时信**：REMOTE_ADDR 已经是局域网地址时 X-Real-IP 是冗余的（且可被
  客户端伪造）；只有中间真有一个代理（回环来源）时 X-Real-IP 才携带新信息。
- **为什么不信 XFF**：X-Forwarded-For 可以是链（`"a, b, c"`），每一跳代理都追加，
  首末跳语义不明；单值的 X-Real-IP 干净得多。
- **为什么只扩只读**：种 cookie 仍要求**真实局域网 REMOTE_ADDR**（`luci/cgi:163`）——
  WAN 伪造者即使伪造 X-Real-IP，最多读到状态类只读接口，**拿不到令牌 cookie**；
  写动作照样要令牌 / LuCI 会话 + 三重门禁。信任边界没有扩大，只是把「只读无感」
  的覆盖面补到了代理型固件。**mode 是双面的**（`luci/cgi:231-234`）：GET = 读当前
  模式，POST 带 mode 字段 = 写 —— 按 body 从只读名单降级，伪造的 X-Real-IP
  因此改不动模式（审查 0eef2ba 的发现，测试矩阵第 ⑨⑩ 格钉住）。
- **serve.go 不改**：zpcore 直接绑定，REMOTE_ADDR 恒为真实值，`lanSource` 已含
  127/8（`client/agent/serve.go:214-227,237-248`），不存在代理形态。

### 5.2 版本戳：`<!-- zp-ui v$ZP_CLIENT_VERSION -->`（`router-install.sh:3196-3205`）

- **为什么需要**：`ui_probe` 只验 `<title>ZeroProxy`——回答「发出的是不是**我们的**页面」，
  回答不了「是不是**当前版本**」。固件的 Web 服务可能指着旧目录，发的是陈旧副本
  （§6 的米黄之谜可能正是如此）。
- **注入点**：install_ui 落盘之后、三条服务路之前——三条路都从同一个 `$_stage` 取文件
  （或从它复制到 /www），一处注入覆盖全部。
- **幂等**：没有戳才补（`grep -q 'zp-ui v'`）。「保留本机已有的那份」那条路留下的是
  旧副本自带的**旧戳**——探针正好拿它暴露陈旧，不能替旧副本盖上新戳。
- **陈旧检查**：三条服务路各自追踪（`_ui_serving`，`router-install.sh:3251-3270`），
  装完后对「正在发页面的那条路」探一次 `ui_stamp_ok`（`:2893-2900,3283-3294`）。
  戳对不上 → **warn，不拦安装**：旧页面总比没有页面强，代理本身一个字节都不受影响；
  如实报出来并给出下一步（`zeroproxy update`），好过让用户对着旧界面猜。
- **ui_probe 保持原样**：两个问题不同（「是不是我们的」vs「是不是当前版本」），
  合并就分不出「发的是陈旧副本」和「根本没发我们的页面」。

### 5.3 打印口径：普通地址在前、令牌作后备

- 安装摘要（`router-install.sh:3296-3305`）与 `zeroproxy ui`（`runtime/cli:1302-1322`）
  都改为：普通地址在前 + 「首次打开自动完成授权」说明 + 令牌地址作「未授权」时的后备。
- 口径演进的两轮真机反馈都写在测试的 docstring 里
  （`test_devices.py` test_install_summary_prints_plain_first_with_token_fallback）。
- `agent.sh:187-189` 设备卡**保持令牌形态**（故意不改，理由见 §4 第 3 条）。
- 令牌仍无条件生成（测试钉住）。

## 6. 「米黄页面」定论

事实核查（2026-12-25）：

- 仓库全部 **19 个历史版本**的页面均为冷灰蓝（`#f3f4f7` / `#f5f6f9`）、无衬线；
- `router-install.sh` 从未用 heredoc 内嵌整页（页面文件一直随面板分发）；
- proto-dashboard（面板侧的预览页）也是冷灰。

结论：Eric 看到的米黄页面只有两种可能——

1. **陈旧副本**：固件的 Web 服务指着旧目录（升级后没刷新 / 多份页面文件并存）；
2. **CSS 未生效**：浏览器默认渲染——白底 + Times 衬线 h1，恰合「米黄/不像我们页面」的描述。

自查三步：

1. 看 h1 旁的**版本 pill**（`luci/index.html:919`，由 `app.js:219` 用状态接口里的
   `state.client` 填充）：显示旧版本、或与安装版本不符 → 陈旧副本；
2. `zeroproxy update` 刷新一次（重跑 main() → install_ui 重新分发全部页面文件）；
3. 1.4.71 起，安装/升级时的版本戳陈旧检查会直接报出来，不再靠肉眼。

## 7. 验证

- **cgi 鉴权矩阵 8 格**（`test_devices.py` test_router_ui_cgi_trusts_x_real_ip_only_on_loopback_for_reads）：
  真把 cgi 当 cgi 跑（写死的 /etc/zeroproxy 与 /usr/bin/zeroproxy 换成临时目录），逐格核
  种 cookie / 不种 / X-Real-IP 只读放行 / WAN 伪造 / 无 X-Real-IP fail closed / 写动作门禁。
- **版本戳**（test_install_ui_stamps_page_and_stamp_ok_detects_stale_copies）：注入段原样跑
  两遍验幂等；ui_stamp_ok 原样跑，对新戳 / 旧戳 / 无戳三形态各起一个真 HTTP 服务器验证。
- **drill 不受影响**：`router_install_check.py` 的 main 停在 write_files，不跑 install_ui。

## 8. 改动行号索引（1.4.71 基线）

| 位置 | 内容 |
|---|---|
| `luci/cgi:97-111` | lanip/lanxff 判定（X-Real-IP 只在回环时信） |
| `luci/cgi:160-165` | 种 cookie（只认**真实**局域网 REMOTE_ADDR） |
| `luci/cgi:231-234` | mode 双面性：POST 带 mode 字段 = 写，按 body 从只读名单降级 |
| `luci/cgi:235` | ⓪ 门禁（`lanip$lanxff`，仅只读动作） |
| `router-install.sh:2893-2900` | `ui_stamp_ok`（版本戳探针） |
| `router-install.sh:3196-3205` | 版本戳注入（幂等） |
| `router-install.sh:3251-3294` | `_ui_serving` 追踪 + 陈旧检查（warn） |
| `router-install.sh:3296-3305` | 打印块（普通地址在前，令牌后备） |
| `runtime/cli:1302-1322` | `zeroproxy ui`（同口径） |
| `luci/index.html:919` | h1 版本 pill（米黄页面自查依据） |