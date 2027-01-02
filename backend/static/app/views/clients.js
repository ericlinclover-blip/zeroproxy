/** 客户端 (路由器 / 手机 / 电脑)。
 *
 *  路由器端的设计原则: **面板是唯一事实来源**。
 *    - 「全屋代理」开关点下去写的只是服务器上的期望状态, 路由器每 15 秒取一次;
 *    - 卡片上的颜色取自设备回报的 actual —— 所以"显示已连接"永远是真的连上了,
 *      而不是前端点了一下变绿。desired ≠ actual 的那段时间显示「同步中…」。
 *
 *  手机 / 电脑: 官方 Mac / Windows 客户端优先, 第三方 App 走对应格式订阅。
 */
import { $, esc, escAttr, toast, copyText } from "../lib/dom.js";
import { api } from "../lib/api.js";
import { S } from "../lib/state.js";
import { settleApply } from "../lib/jobs.js";
import { openConfirm, openQr } from "../lib/dialog.js";

/** 当前 tab / 本页的临时状态 (不放进 S.dash: 它属于视图, 不属于服务器数据) */
let tab = "router";
let bodySignature = "";
let pairInfo = null;      // 刚生成的配对码 (含命令与有效期)
let macPairInfo = null;   // 刚生成的 Mac 零参数配对信息 (Deep Link / .zpconnect / ZPM1 码)
let winPairInfo = null;   // 刚生成的 Windows 零参数配对信息 (同上)
let macPairBaseline = 0;  // 生成 Mac 配对码时已绑定的 Mac 数量
let winPairBaseline = 0;  // 生成 Windows 配对码时已绑定的 Windows 数量
let androidPairInfo = null; // 原生 Android 一次性配对信息
let androidAppInfo = null;  // APK metadata，仅在手机页惰性读取
let androidAppError = "";
let androidAppLoading = false;
let androidAppRequested = false;
let busy = false;         // 生成命令 / 切换开关期间禁用按钮
let syncTimers = {};      // device_id -> 轮询定时器
const syncGenerations = {};
const pendingToggles = new Set();
let coreTimer = null;     // "准备内核"期间的轮询定时器

const KIND_LABEL = { router: "路由器", phone: "手机", desktop: "电脑" };
const TPL_LABEL = { "": "跟随面板", smart: "智能分流", precision: "精细分流", global: "全局代理", direct: "全部直连" };
const EXIT_LABEL = { "": "跟随面板", entry: "入口直出", smart: "智能出口", landing: "落地出口" };
const SUB_EXIT_KEY = "zp-sub-exit";

export function currentSubExit() {
  try { return localStorage.getItem(SUB_EXIT_KEY) || ""; } catch { return ""; }
}

export function withSubExit(url) {
  const mode = currentSubExit();
  if (!url || !mode) return url;
  return url + (url.includes("?") ? "&" : "?") + "exit=" + encodeURIComponent(mode);
}

function encodeBase64Url(text) {
  const bytes = new TextEncoder().encode(text);
  let bin = "";
  for (const b of bytes) bin += String.fromCharCode(b);
  return btoa(bin).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

function decodeBase64Url(b64) {
  const std = b64.replace(/-/g, "+").replace(/_/g, "/");
  const pad = std.length % 4 ? "=".repeat(4 - (std.length % 4)) : "";
  const bin = atob(std + pad);
  const bytes = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i += 1) bytes[i] = bin.charCodeAt(i);
  return new TextDecoder().decode(bytes);
}

/** 一键导入深链里的订阅 URL 也要带上当前出口。覆盖 Clash / sing-box / Surge / QX / Shadowrocket。 */
export function withSubExitDeep(deep) {
  if (!deep) return deep;
  const raw = String(deep);
  const mode = currentSubExit();
  if (!mode) return raw;
  if (raw.startsWith("shadowrocket://add/sub://")) {
    const rest = raw.slice("shadowrocket://add/sub://".length);
    const qIdx = rest.indexOf("?");
    const payload = qIdx >= 0 ? rest.slice(0, qIdx) : rest;
    const tail = qIdx >= 0 ? rest.slice(qIdx) : "";
    try {
      const nextUrl = withSubExit(decodeBase64Url(payload));
      return "shadowrocket://add/sub://" + encodeBase64Url(nextUrl) + tail;
    } catch {
      return raw;
    }
  }
  const hash = raw.indexOf("#");
  const head = hash >= 0 ? raw.slice(0, hash) : raw;
  const frag = hash >= 0 ? raw.slice(hash) : "";
  const next = head.replace(/([?&](?:url|remote-resource)=)([^&]*)/, (_, prefix, encoded) => {
    try {
      return prefix + encodeURIComponent(withSubExit(decodeURIComponent(encoded)));
    } catch {
      return prefix + encoded;
    }
  });
  return next + frag;
}

let diagnosticTimer, diagnosticPolling = false;

/** 手机页进入时惰性读取 APK metadata；失败不阻断第三方订阅入口。 */
async function ensureAndroidAppInfo(force = false) {
  if (androidAppLoading || (androidAppRequested && !force)) return;
  androidAppRequested = true;
  androidAppLoading = true;
  androidAppError = "";
  bodySignature = "";
  try {
    androidAppInfo = await api("/api/android-app/download?prepare=1");
  } catch (e) {
    androidAppInfo = null;
    androidAppError = e?.message || "Android 安装包信息暂不可用，请稍后重试";
  } finally {
    androidAppLoading = false;
    bodySignature = "";
    if (tab === "phone" && S.dash) renderClients(S.dash);
  }
}

export function renderClients(dash) {
  scheduleDiagnostics();
  const box = $("#client-body");
  if (!box || !dash) return;
  if (tab === "phone") ensureAndroidAppInfo();
  const dev = dash.devices || { items: [], count: 0, online: 0, on: 0 };
  const routers = dev.items.filter((d) => d.kind === "router");

  const nav = $("#nav-clients");
  if (nav) {
    // 单一口径: 导航徽章与网络概况都用「在线」(dev.online, 心跳在 ONLINE_WINDOW 内),
    // 不再拿「已接管」(dev.on) 冒充在线数 —— 两者会分叉 (在线但不接管 / 接管但掉线)。
    nav.textContent = dev.count ? `${dev.online || 0}/${dev.count}` : "—";
    nav.title = dev.count
      ? `${dev.online || 0} 台在线 · 共 ${dev.count} 台已登记（在线 = 最近有心跳回报）`
      : "尚未登记设备";
  }
  const desktops = dev.items.filter((d) => d.kind === "desktop");
  const phones = dev.items.filter((d) => d.kind === "phone");
  $("#client-count").textContent = dev.count
    ? `${dev.on} 台已接管 · ${dev.online || 0} 台在线 · 共 ${dev.count} 台`
    : "尚未登记设备";
  if (tab === "desktop") {
    $("#client-count").textContent = desktops.length
      ? `已绑定 ${desktops.length} 台电脑 · 第三方订阅在线状态由客户端查看`
      : "订阅导入 · 在线状态由客户端查看";
  } else if (tab === "phone") {
    $("#client-count").textContent = phones.length
      ? `已绑定 ${phones.length} 台手机 · 第三方订阅在线状态由客户端查看`
      : "订阅导入 · 在线状态由客户端查看";
  }

  document.querySelectorAll("[data-client-tab]").forEach((btn) => {
    const selected = btn.dataset.clientTab === tab;
    btn.classList.toggle("on", selected);
    btn.setAttribute("aria-selected", String(selected));
    btn.tabIndex = selected ? 0 : -1;
    btn.onclick = () => { tab = btn.dataset.clientTab; renderClients(S.dash); };
    btn.onkeydown = (event) => {
      if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;
      event.preventDefault();
      const tabs = [...document.querySelectorAll("#client-tabs [data-client-tab]")];
      const direction = getComputedStyle($("#client-tabs")).direction === "rtl" ? -1 : 1;
      const step = (event.key === "ArrowRight" ? 1 : -1) * direction;
      const next = event.key === "Home" ? tabs[0] : event.key === "End" ? tabs[tabs.length - 1]
        : tabs[(tabs.indexOf(btn) + step + tabs.length) % tabs.length];
      next.click(); next.focus();
    };
  });

  box.setAttribute("aria-labelledby", `client-tab-${tab}`);
  const hasChain = Boolean((dash.chain?.entries || []).some((e) => e.enabled !== false));
  const signature = tab === "router" ? "" : JSON.stringify([
    tab,
    hasChain,
    dash.subscription_formats,
    dash.deep_links,
    currentSubExit(),
    macPairInfo?.code || "",
    winPairInfo?.code || "",
    androidPairInfo?.code || "",
    androidAppLoading ? "loading" : "",
    androidAppError,
    androidAppInfo ? [androidAppInfo.version, androidAppInfo.size, androidAppInfo.sha256] : "",
    desktops.map((d) => [d.id, d.name, d.online, d.actual, d.version, d.template || "", d.exit_mode || "", Boolean(d.credentials_independent)]),
    phones.map((d) => [d.id, d.name, d.online, d.actual, d.version, d.template || "", d.exit_mode || "", Boolean(d.credentials_independent)]),
  ]);
  const focusedId = box.contains(document.activeElement) ? document.activeElement.id : "";
  if (tab === "router") box.innerHTML = routerTab(dash, routers);
  else if (signature !== bodySignature) box.innerHTML = mobileTab(dash, tab, desktops, phones);
  bodySignature = signature;
  bind(dash, routers);
  if (focusedId && document.activeElement === document.body) {
    document.getElementById(focusedId)?.focus({ preventScroll: true });
  }
}

/* ---------------- 路由器 */

function statusPill(d) {
  if (!d.running && d.installation?.status === "running") return `<span class="pill warn"><i class="dot warn"></i>正在安装</span>`;
  if (!d.running && d.installation?.status === "failed") return `<span class="pill bad"><i class="dot err"></i>安装未完成</span>`;
  if (d.connection_state === "waiting") return `<span class="pill other" title="已登记：配对已录入面板，但这台设备还没发出第一次心跳——去设备上完成配对，或检查它是否开机联网"><i class="dot other"></i>等待首次心跳</span>`;
  if (!d.online) return `<span class="pill other" title="控制通道已失联${d.control_seen || d.last_seen ? `（最后心跳 ${ago(d.control_seen || d.last_seen)}）` : ""}，代理的当前运行状态待确认——设备可能关机、断网或掉了 Wi-Fi"><i class="dot other"></i>控制通道离线</span>`;
  if (d.state_fresh === false) return `<span class="pill warn"><i class="dot warn"></i>等待状态回报</span>`;
  // 本机覆盖优先说。面板不可达时用户能在路由器上直接开关 (zeroproxy on|off), 那之后
  // 面板改不动它 —— 这时显示"同步中…"会让人以为再等等就好, 而其实要回路由器上
  // 执行 zeroproxy local-auto 才会交回面板。
  const override = String((d.report || {}).override || "").toLowerCase();
  if ((override === "on" || override === "off")) {
    const want = override === "on" ? "开" : "关";
    return `<span class="pill warn" title="这台路由器在面板不可达时被本机设成了「${want}」。面板的开关现在改不动它, 直到在路由器上执行 zeroproxy local-auto"><i class="dot warn"></i>本机覆盖 (${want})</span>`;
  }
  if (d.syncing) return `<span class="pill warn"><i class="dot warn"></i>同步中…</span>`;
  if (!d.actual) return `<span class="pill other"><i class="dot other"></i>已关闭</span>`;
  // "内核在跑" ≠ "流量被接管": 真机 8.45 上内核启动成功, 但 tun 建不出来、tproxy 也
  // 没有, 局域网里一台设备都没被接管 —— 面板当时还是绿的。设备把现场验过的覆盖范围
  // 一起报上来 (report.covered), 这里据此把话说细。
  const cov = coveredOf(d);
  if (!["full", "lan", "lan_tcp", "none"].includes(cov)) return `<span class="pill warn"><i class="dot warn"></i>接管范围未知</span>`;
  if (cov === "none") return `<span class="pill bad"><i class="dot err"></i>未接管</span>`;
  if (cov === "lan_tcp") return `<span class="pill warn" title="仅接管局域网 TCP —— 语音、游戏与 QUIC 应用会不可用或回落，需要 TUN 或 TPROXY 档"><i class="dot warn"></i>已连接 (仅 TCP)</span>`;
  return `<span class="pill ok" title="已接管：这台路由器正在为局域网代理流量，覆盖范围见下方标签"><i class="dot running"></i>已连接</span>`;
}

/** 设备上报的数据面与它真正覆盖到的范围。
 *
 *  这两个值由路由器**现场验证**后写进 caps 再随心跳上报 (不是面板猜的, 也不是"命令
 *  跑过了"就算): full=全屋+本机 / lan=全屋(本机除外) / lan_tcp=仅局域网 TCP / none=未接管。
 */
const COVERED_LABEL = {
  full: "全屋 (含路由器自身)",
  lan: "全屋 (路由器自身除外)",
  lan_tcp: "仅局域网 TCP",
  none: "未接管",
};
const MODE_LABEL = {
  // 性能模式: 内核态 eBPF 分流 (dae), 直连流量真旁路。它也是 covered=full 的一档,
  // 所以这里必须单独标出来 —— 否则面板上看起来和 TUN 没区别, 而用户是特意点开它的。
  ebpf: "性能模式 (eBPF)",
  tun: "TUN",
  tproxy: "tproxy",
  redirect: "iptables REDIRECT",
  none: "未接管",
};

function coveredOf(d) {
  return String((d.report || {}).covered || "").toLowerCase();
}

/** 设备卡上的那一枚"接管到哪"的标签 (带原因 tooltip)。 */
function coverageChip(d) {
  const r = d.report || {};
  const cov = coveredOf(d);
  if (!d.online || d.state_fresh === false || !d.actual || !cov) return "";
  const why = r.why ? ` title="${escAttr(r.why)}"` : "";
  // 覆盖范围是 none 时**不挂模式标签**: "TUN · 未接管" 自相矛盾 (真机截图里就是这么显示
  // 的), 而它正是这一整套改动要消灭的那种"看起来接管了"。要说就说一句"未接管"。
  if (cov === "none") return `<span class="tag-chip"${why}>未接管</span>`;
  const mode = MODE_LABEL[String(r.mode || "").toLowerCase()] || "";
  const txt = COVERED_LABEL[cov] || cov;
  // IPv6 是单独一格: 局域网设备从运营商那里拿到原生 v6, 而只接管 v4 的透明代理对 v6
  // 等于不存在 —— 那些流量直接出去, 目标网站看到的是真实 v6 地址。设备探得到就不标,
  // 探不到必须写出来 (它比"全屋已接管"更值得一眼看见)。
  const v6 = String(r.ipv6 ?? "") === "0" && cov !== "none"
    ? `<span class="tag-chip" title="这台设备的数据面覆盖不到 IPv6: 局域网设备的 v6 流量会直接出去, 目标网站能看到真实的 v6 地址">IPv6 未接管</span>`
    : "";
  // 实测吞吐: **这台机器**能跑多快, 不是节点好坏。同一个节点在手机上能跑 200 Mbps、
  // 在这台双核 A53 上可能只有 40 —— 它决定了"换协议 / 换节点还有没有意义"。
  // 数字来自设备上的 `zeroproxy bench` (靶子是面板, 两条路跑同一段路)。
  const dp = Number(r.bench_direct || 0);
  const pp = Number(r.bench_proxy || 0);
  const mb = (n) => Math.round((n / 1024) * 10) / 10;
  const bench = pp > 0
    ? `<span class="tag-chip" title="zeroproxy bench 实测: 直连 ${mb(dp)} MB/s · 经代理 ${mb(pp)} MB/s">实测 ${mb(pp)} MB/s</span>`
    : "";
  // 转发卸载开着时, tproxy/redirect 档的已建立连接可能绕过代理直出 WAN。设备卡上如实
  // 标出来 —— 修复在路由器侧做 (zeroproxy offload-fix, 或 LuCI 页面的「修复转发卸载」)。
  const off = String(r.offload ?? "") === "1" && ["tproxy", "redirect"].includes(String(r.mode || "").toLowerCase())
    ? `<span class="tag-chip" title="转发卸载开着: 已建立的连接可能绕过代理直出 WAN。在路由器上执行 zeroproxy offload-fix 一键关闭">转发卸载</span>`
    : "";
  return `<span class="tag-chip"${why}>${esc(mode ? `${mode} · ${txt}` : txt)}</span>${v6}${bench}${off}`;
}

/** 内核缓存这一行 —— 回答"现在发这条安装命令, 会不会卡在下载内核上"。
 *
 *  真机反馈 (GL-MT3600BE / OpenWrt 25.12.5): 安装停在「下载代理内核」上不动。
 *  根因在面板侧 (没有缓存 + 没有总时限), 但用户看到的只有路由器终端里那行不动的
 *  输出。所以面板这里要**提前**说清楚: 面板有没有这一档内核、正在取还是取失败了,
 *  并且给一个"先把内核取回来"的按钮 —— 取一次, 之后所有路由器都复用。
 */
function coreRow(dash) {
  const client = (dash && dash.client) || {};
  const cores = client.cores || [];
  if (!cores.length) return "";
  const ver = client.core_version ? `mihomo ${esc(client.core_version)}` : "mihomo";
  const main = cores.find((c) => c.arch === "arm64") || cores[0];
  if (main.state === "ready") {
    return `<div class="client-hint">
      内核已就绪 (${ver} · ${esc(main.label || main.arch)}) —— 安装命令跑到下载那一步
      是面板直传, 不会卡在"面板去上游取"上。
      ${restArches(cores)}
    </div>`;
  }
  if (main.state === "downloading") {
    const mb = Math.round((main.bytes || 0) / 1048576);
    return `<div class="client-hint">
      面板正在取内核 (${ver} · ${esc(main.label || main.arch)})${mb ? `, 已取 ${mb} MB` : ""}…
      <span class="muted fs-xs">取好后所有路由器复用同一份</span>
      <button class="btn ghost small" data-core-refresh>刷新状态</button>
    </div>`;
  }
  const bad = main.state === "error";
  return `<div class="client-hint">
    <b>面板还没有 ${esc(main.label || main.arch)} 这一档内核</b> (${ver})。
    先让面板取回来, 安装命令就不会卡在"下载代理内核"那一步 (取一次, 之后所有路由器复用):
    <button class="btn small" data-core-prepare="${escAttr(main.arch)}">准备内核</button>
    ${bad && main.error ? `<div class="muted fs-xs mt-1">上次失败: ${esc(main.error)}</div>` : ""}
    <div class="muted fs-xs mt-1">
      面板自己取不到时 (到上游的线路不通), 可以把压缩包手动放进面板的
      <code class="mono">data/client/cores/</code> 目录, 文件名:
      <code class="mono">mihomo-${esc(main.arch)}-${esc(client.core_version || "")}.gz</code>
    </div>
    ${restArches(cores)}
  </div>`;
}

/** 其它架构 (MIPS / x86 / 老 ARM): 折叠起来, 但让用小众设备的人也能自己准备。 */
function restArches(cores) {
  const rest = cores.filter((c) => c.arch !== "arm64" && c.arch !== "armv7");
  if (!rest.length) return "";
  const ready = rest.filter((c) => c.state === "ready").map((c) => c.label || c.arch);
  const todo = rest.filter((c) => c.state !== "ready");
  return `<details class="client-help">
    <summary>其它 CPU 架构的小设备 (${ready.length ? `已就绪 ${ready.length} 种` : "都没准备"})</summary>
    <div class="muted fs-xs mt-2">
      ${todo.map((c) => `<span class="tag-chip">${esc(c.label || c.arch)}</span>
        <button class="btn ghost small" data-core-prepare="${escAttr(c.arch)}">准备</button>`).join(" ")}
      ${todo.length ? "" : `<span class="tag-chip">全都准备好了</span>`}
    </div>
  </details>`;
}

/** 本地控制面 (zpcore) —— 面板分发的可选件。
 *
 *  为什么值得单独说一句: 管理界面原来是三条路 (固件 Web 服务 / 它的 cgi / 退回 busybox
 *  httpd), 三种固件三种坏法, 用户改不了。装上这个静态二进制之后, 路由器自己起服务、
 *  自己校验令牌、只绑局域网地址 —— "界面能不能打开"就不再是变量。
 *
 *  它是可选的: 没准备时装机照常完成, 只是走原来的界面路径。所以这里的口气是"可做",
 *  不是"缺了会坏"。
 */
function agentRow(dash) {
  const client = (dash && dash.client) || {};
  const agents = client.agents || [];
  if (!agents.length) {
    return `<div class="client-hint">
      <b>本地控制面 (zpcore) 还没准备</b> —— 这是可选件, 装上之后路由器不再依赖固件的
      Web 服务器就能打开管理界面; 不装不影响代理。
      在面板上跑一次 <code class="mono">scripts/build-agent.sh</code>, 把
      <code class="mono">client/agent/dist/</code> 一起部署即可 (只构建自己那几种架构也行)。
    </div>`;
  }
  const labels = agents.map((a) => esc(a.label || a.arch)).join(" · ");
  return `<div class="client-hint">
    本地控制面 zpcore 已准备 <b>${agents.length} 档</b> (${labels}) —— 这些架构的路由器
    装机时会自动装上, 管理界面由它自己发, 不再依赖固件 Web 服务器。
  </div>`;
}

function ago(ts) {
  if (!ts) return "从未";
  const s = Math.max(0, Math.floor(Date.now() / 1000 - ts));
  if (s < 60) return `${s} 秒前`;
  if (s < 3600) return `${Math.floor(s / 60)} 分钟前`;
  if (s < 86400) return `${Math.floor(s / 3600)} 小时前`;
  return `${Math.floor(s / 86400)} 天前`;
}

/** 配置版本语义 —— 「已下载」不等于「已应用」。
 *
 *  面板把新配置推给路由器, 只能证明设备**下载**到了 (downloaded_rev);
 *  只有设备自己回报"应用成功/数据面已生效"后 applied_rev 才推进。
 *  两者不一致 (或设备还没回报) 时必须显式说"已下载未应用", 不能拿下载冒充生效 ——
 *  真机上出现过"面板显示已应用, 而设备数据面根本没切过去"。
 *  字段缺失 (旧后端 / 旧设备) 时不显示, 不误报。
 */
function versionChip(d) {
  const downloaded = String(d.downloaded_rev || "");
  const applied = String(d.applied_rev || "");
  const staged = String(d.staged_rev || "");
  const short = (v) => esc(v.slice(0, 8));
  if (staged && staged !== applied && !d.actual) {
    return `<span class="badge hysteria" title="配置已校验保存，启动并确认运行后才标记应用">已暂存，等待启用</span>`;
  }
  if (downloaded && (!applied || downloaded !== applied)) {
    const why = applied
      ? `面板已让设备下载 v${short(downloaded)}, 设备上一次回报应用的是 v${short(applied)}`
      : `面板已让设备下载 v${short(downloaded)}, 但设备还没回报「已应用」`;
    return `<span class="badge hysteria" title="${escAttr(why)}">已下载未应用${
      applied ? ` (上报 v${short(applied)})` : ""
    }</span>`;
  }
  if (applied) {
    return `<span class="badge trojan" title="${escAttr(
      `设备已回报应用这一版配置 (v${short(applied)})`
    )}">配置已应用</span>`;
  }
  return "";
}

function routerTab(dash, routers) {
  if (!routers.length) return installCard(dash);
  // 更新命令由面板渲染 (与"生成安装命令"同一处): 界面里手写一份迟早在改命令时漂移。
  const updateCmd = ((dash && dash.client) || {}).update_command
    || "（面板还没给出更新命令 —— 刷新一下本页）";
  return `
    <div class="client-hint">
      开启后, 连在这台路由器上的<b>所有设备</b> (手机 / 电脑 / 电视) 直接就能用, 不需要每台各装客户端。<br>
      出口模式可在设备卡片切换：入口直出会回到入口服务器网络，落地出口走链式落地。WireGuard 不走订阅，始终从本机出网。
    </div>
    ${routers.map(deviceCard).join("")}
    <div class="client-foot">
      <button class="btn ghost small" id="btn-add-device">＋ 再接入一台路由器</button>
      <span class="muted fs-xs">换节点 / 改分流请在面板改 —— 路由器会自动同步, 不用再登上去。</span>
    </div>
    <div class="cmd-card">
      <div class="cmd-head">
        <b>升级路由器上的客户端</b>
        <span class="muted fs-xs">不需要配对码, 也不会多出一台设备</span>
      </div>
      <div class="cmd-box">
        <code class="mono">${esc(updateCmd)}</code>
        <button class="btn small" data-copy-cmd="${escAttr(updateCmd)}">复制</button>
      </div>
    </div>
    ${pairInfo ? pairCard(dash) : ""}`;
}

const diagnosticLabels = { device: "设备进程", dns: "本机 DNS", takeover: "接管计数", entry: "首个 TCP 入口", exit: "本机代理响应", target: "固定 HTTPS 目标" };
function scheduleDiagnostics() {
  clearTimeout(diagnosticTimer);
  const items = S.dash?.devices?.items || [];
  const pairing = (S.dash?.devices?.pairing_sessions || []).find((p) => p.code === pairInfo?.code);
  const paired = items.find((d) => d.id === pairing?.device_id);
  const waitingForInstall = pairInfo && pairInfo.expires_at * 1000 > Date.now() && paired?.installation?.status !== "completed";
  const waitingForMac = Boolean(macPairInfo && macPairInfo.expires_at * 1000 > Date.now());
  const waitingForWin = Boolean(winPairInfo && winPairInfo.expires_at * 1000 > Date.now());
  if (!waitingForInstall && !waitingForMac && !waitingForWin && !items.some((d) => d.diagnostic?.state === "queued" || d.installation?.status === "running")) return;
  diagnosticTimer = setTimeout(async () => {
    if (document.hidden) return scheduleDiagnostics();
    if (diagnosticPolling) return scheduleDiagnostics();
    diagnosticPolling = true;
    try {
      const data = await api("/api/devices");
      S.dash.devices = data.devices;
      const liveCodes = new Set((data.devices?.pair_codes || []).map((c) => c.code));
      const allDesktops = (data.devices?.items || []).filter((d) => d.kind === "desktop");
      const macCount = allDesktops.filter((d) => _IS_MAC(d) && !_IS_WINDOWS(d)).length;
      const winCount = allDesktops.filter((d) => _IS_WINDOWS(d)).length;
      const macExpired = Boolean(macPairInfo && macPairInfo.expires_at * 1000 <= Date.now());
      const winExpired = Boolean(winPairInfo && winPairInfo.expires_at * 1000 <= Date.now());
      if (macPairInfo && (!liveCodes.has(macPairInfo.code) || macCount > macPairBaseline)) {
        const consumed = !macExpired && (!liveCodes.has(macPairInfo.code) || macCount > macPairBaseline);
        macPairInfo = null;
        bodySignature = "";
        if (consumed) toast("Mac 客户端已完成零参数绑定");
      }
      if (winPairInfo && (!liveCodes.has(winPairInfo.code) || winCount > winPairBaseline)) {
        const consumed = !winExpired && (!liveCodes.has(winPairInfo.code) || winCount > winPairBaseline);
        winPairInfo = null;
        bodySignature = "";
        if (consumed) toast("Windows 客户端已完成零参数绑定");
      }
      if (!document.activeElement?.matches("input, textarea, select")) renderClients(S.dash);
    } catch (e) { /* Retry until the server marks the request expired. */ }
    finally { diagnosticPolling = false; scheduleDiagnostics(); }
  }, 3000);
}
function diagnosticCard(d) {
  const result = d.diagnostic;
  if (!result) return "";
  const stateLabel = { queued: "等待设备执行（最多 120 秒）", expired: "已超时，请确认设备在线后重试", completed: "设备已回报" };
  const statusLabel = { passed: "通过", failed: "失败", unknown: "未验证", observed: "有观测证据" };
  return `<div class="note" data-device-diagnostic="${escAttr(d.id)}"><b>分阶段诊断 · ${esc(stateLabel[result.state] || result.state)}</b>
    ${result.checked_at ? `<p>${esc(new Date(result.checked_at * 1000).toLocaleString())}${result.stale ? " · 结果已过期，请重新诊断" : ""}</p>` : ""}
    ${result.state === "completed" ? `<dl class="device-facts">${Object.entries(diagnosticLabels).map(([key, label]) => `<div><dt>${esc(label)}</dt><dd>${esc(statusLabel[result.stages?.[key]] || "未验证")}</dd></div>`).join("")}</dl><p>数据包 ${result.packets ?? "未知"} · DNS 包 ${result.dns_packets ?? "未知"} · HTTP ${result.http_status ?? "未知"}</p>` : ""}
    <p>入口只测 TCP 连通；计数是累计观测。本机代理探针不代表 LAN 终端已接管，性能模式的 HTTPS 探针仍需设备现场验证。</p></div>`;
}
function installationCard(d) {
  const job = d.installation;
  if (!job) return "";
  const label = { running: "安装进行中", failed: "安装未完成", interrupted: "安装进度已中断", completed: "安装流程已完成" };
  const elapsed = Math.max(0, Math.floor(Date.now() / 1000 - job.started_at));
  const duration = elapsed < 60 ? `${elapsed} 秒` : `${Math.floor(elapsed / 60)} 分钟`;
  return `<div class="note" data-installation="${escAttr(d.id)}" role="status" aria-live="polite"><b>${label[job.status] || "安装状态待更新"}</b> · ${esc(job.label || job.stage)}
    ${job.status === "running" ? `<p>已用时 ${duration}。进度自动更新，可以保留此页面查看。</p>` : ""}
    ${job.status === "failed" || job.status === "interrupted" ? `<p>${esc(job.error || "尚未收到新的安装进度，请检查路由器终端与连接。")}</p><p>在同一路由器重新执行安装命令可继续；恢复窗口过期后，可使用更新命令或重新生成安装命令。</p>` : ""}
    ${job.status === "completed" ? "<p>请从局域网设备打开目标网站，确认实际出网；接管范围以设备回报为准。</p>" : ""}
  </div>`;
}

function openwrtProgressBar({ step, failReason, failActionLabel, failActionAttr }) {
  const labels = ["① 待执行", "② 安装中", "③ 体检中", "④ 已全屋变绿"];
  const items = labels.map((text, idx) => {
    const n = idx + 1;
    let cls = "owrt-step";
    if (failReason && n === step) cls += " err";
    else if (n < step || (step === 4 && !failReason)) cls += " done";
    else if (n === step) cls += " active";
    return `<li class="${cls}">${text}</li>`;
  }).join("");
  const failHtml = failReason ? `
    <div class="banner bad owrt-fail-bar" role="alert">
      <span>${esc(failReason)}</span>
      ${failActionLabel ? `<button type="button" class="btn small" ${failActionAttr}>${esc(failActionLabel)}</button>` : ""}
    </div>` : "";
  return `<ol class="owrt-steps" aria-label="OpenWrt 接入进度">${items}</ol>${failHtml}`;
}

function deviceProgressBar(d) {
  const job = d.installation;
  const applied = String(d.applied_rev || "");
  const downloaded = String(d.downloaded_rev || "");
  const synced = Boolean(applied) && (!downloaded || applied === downloaded);
  if (job?.status === "failed" || job?.status === "interrupted") {
    return openwrtProgressBar({
      step: 2,
      failReason: job.error || "下载或安装未完成：请检查路由器外网连通后，重新执行同一安装命令续装。",
      failActionLabel: "重新生成安装命令",
      failActionAttr: 'data-owrt-repair="pair"',
    });
  }
  if (job?.status === "running") {
    return openwrtProgressBar({ step: 2 });
  }
  if (!d.online) {
    return openwrtProgressBar({
      step: 3,
      failReason: "超时未收到路由器心跳：请确认路由器与服务器网络互通后重跑命令。",
      failActionLabel: "重新生成安装命令",
      failActionAttr: 'data-owrt-repair="pair"',
    });
  }
  if (d.diagnostic?.state === "completed" && Object.values(d.diagnostic.stages || {}).includes("failed")) {
    return openwrtProgressBar({
      step: 3,
      failReason: "路由器体检未通过：部分阶段检查失败，请点击排查逐项修复。",
      failActionLabel: "查看排查",
      failActionAttr: `data-diag="${escAttr(d.id)}"`,
    });
  }
  if (d.online && d.running && synced) {
    return openwrtProgressBar({ step: 4 });
  }
  return openwrtProgressBar({ step: 3 });
}

function deviceCard(d) {
  const tpl = TPL_LABEL[d.template ?? ""] || d.template || "跟随面板";
  const exit = EXIT_LABEL[d.exit_mode ?? ""] || d.exit_mode || "跟随面板";
  const meta = [d.os, d.arch, d.ip].filter(Boolean).join(" · ");
  return `
  <div class="dev-card ${d.connected ? "on" : ""} ${d.online ? "" : "off"}">
    <div class="dev-body">
      ${deviceProgressBar(d)}
      <div class="dev-top">
        <b class="dev-name">${esc(d.name || "路由器")}</b>
        ${statusPill(d)}
      </div>
      <div class="dev-sub">${esc(meta || "已接入")}${d.connection_state === "waiting" ? " · 等待设备首次回报" : d.online ? ` · ${ago(d.control_seen || d.last_seen)}同步` : ` · 最后心跳 ${ago(d.control_seen || d.last_seen)}`}</div>
      <details class="client-help mt-2" id="device-details-${escAttr(d.id)}"><summary>状态与同步详情</summary>
        <dl class="device-facts">
          <div><dt>控制通道</dt><dd>${d.online ? "心跳在线" : d.connection_state === "waiting" ? "等待首次心跳" : "已失联，当前代理状态待确认"}${d.control_seen ? ` · ${ago(d.control_seen)}` : ""}</dd></div>
          <div><dt>状态可信度</dt><dd>${d.state_fresh === false ? "回报已过期，等待设备重新确认" : "以设备最近回报为准"}</dd></div>
          <div><dt>控制权</dt><dd>${d.control === "local" || ["on", "off"].includes(String(d.report?.override)) ? "本机覆盖 · 在路由器执行 zeroproxy local-auto 交还面板" : "面板管理"}</dd></div>
          <div><dt>期望 / 回报</dt><dd>${d.desired ? "开启" : "关闭"} / ${!d.online || d.state_fresh === false ? "等待设备回报" : d.actual ? "运行" : "停止"}</dd></div>
          <div><dt>下载 / 应用版本</dt><dd>${esc(d.downloaded_rev || "未知")} / ${esc(d.applied_rev || "未知")}</dd></div>
          <div><dt>已暂存版本</dt><dd>${esc(d.staged_rev || "未知")}</dd></div>
          <div><dt>设备说明</dt><dd>${esc(d.report?.why || "暂无错误回报；接管状态不等于实际出网验证")}</dd></div>
        </dl>
      </details>
      ${installationCard(d)}
      ${diagnosticCard(d)}
      <div class="dev-tags">
        <span class="tag-chip">分流 · ${esc(tpl)}</span>
        <span class="tag-chip">出口 · ${esc(exit)}</span>
        <span class="tag-chip">${!d.online || d.state_fresh === false ? "运行状态待更新" : d.actual ? "内核运行中" : "内核已停止"}</span>
        ${coverageChip(d)}
        ${versionChip(d)}
        <span class="tag-chip">${d.credentials_independent ? "独立数据面凭据" : "共享节点凭据"}</span>
        ${d.version ? `<span class="tag-chip">客户端 v${esc(d.version)}</span>` : ""}
      </div>
      ${d.ui ? `
      <div class="dev-sub">
        <a class="btn ghost small" href="${escAttr(d.ui)}" target="_blank" rel="noreferrer"
           title="只在路由器所在的局域网内可用; 打不开就在路由器上执行 zeroproxy ui">打开路由器管理界面</a>
        <span class="muted fs-xs">同一局域网内可直接打开 (地址里带着这台路由器的界面令牌)</span>
      </div>` : ""}
    </div>
    <div class="dev-switch">
      <label class="bigswitch" title="${d.desired ? "点击关闭全屋代理" : "点击开启全屋代理"}">
        <input type="checkbox" aria-label="${escAttr(d.name || "路由器")} 全屋代理" data-dev-toggle="${escAttr(d.id)}" ${pendingToggles.has(d.id) ? "disabled" : ""} ${d.desired ? "checked" : ""}>
        <span class="track"><span class="knob"></span></span>
      </label>
      <div class="dev-switch-label">全屋代理</div>
    </div>
    <div class="dev-actions">
      <label class="dev-tpl">
        <select aria-label="设备分流模板" data-dev-tpl="${escAttr(d.id)}">
          ${Object.entries(TPL_LABEL).map(([v, t]) =>
            `<option value="${escAttr(v)}" ${(d.template || "") === v ? "selected" : ""}>${esc(t)}</option>`).join("")}
        </select>
      </label>
      <label class="dev-tpl">
        <select aria-label="设备出口模式" data-dev-exit="${escAttr(d.id)}">
          ${Object.entries(EXIT_LABEL).map(([v, t]) =>
            `<option value="${escAttr(v)}" ${(d.exit_mode || "") === v ? "selected" : ""}>${esc(t)}</option>`).join("")}
        </select>
      </label>
      ${!d.credentials_independent ? `<button class="btn ghost small" data-dev-credentials="${escAttr(d.id)}">启用独立凭据</button>` : ""}
      <button class="btn ghost small" data-dev-diagnose="${escAttr(d.id)}" ${String(d.report?.diagnostics) !== "1" || d.diagnostic?.state === "queued" ? "disabled" : ""}>${String(d.report?.diagnostics) !== "1" ? "升级客户端后诊断" : d.diagnostic?.state === "queued" ? "诊断排队中…" : "分阶段诊断"}</button>
      <button class="btn ghost small" data-dev-rename="${escAttr(d.id)}">改名</button>
      <button class="btn ghost small danger" data-dev-remove="${escAttr(d.id)}">移除</button>
    </div>
  </div>`;
}

function installCard(dash) {
  return `
  <div class="client-hero">
    <div class="hero-ic">📶</div>
    <div>
      <b>把代理装进路由器</b>
      <div class="muted fs-sm">
        在路由器终端里粘贴一行命令, 剩下的它自己做完。装好之后, 连在这台路由器上的
        手机 / 电脑 / 电视全部自动走分流代理 —— 不用在每台设备上装客户端、也不用填任何参数。
      </div>
    </div>
  </div>
  ${pairInfo ? "" : coreRow(dash)}
  ${pairInfo ? "" : agentRow(dash)}
  ${pairInfo ? pairCard(dash) : `
  <div class="client-actions">
    <button class="btn primary" id="btn-pair">生成安装命令</button>
    <span class="muted fs-xs">命令里带一个一次性的配对码 (30 分钟内有效, 用过即废)。</span>
  </div>`}
  <details class="client-help">
    <summary>怎么打开路由器的终端？</summary>
    <div class="muted fs-sm mt-2">
      <b>GL.iNet</b>: 后台 → 系统 → 高级设置 → 启用 SSH, 然后用终端连 <code class="mono">root@192.168.8.1</code><br>
      <b>OpenWrt 原版</b>: 后台 → 系统 → 管理权 → 已默认开启 SSH, <code class="mono">ssh root@192.168.1.1</code><br>
      <b>小米 / 红米</b>: 需先刷成 OpenWrt, 之后同上<br>
      <b>软路由</b>: 直接在控制台或 SSH 里执行
    </div>
    <div class="muted fs-xs mt-2">
      支持 OpenWrt / GL.iNet / 小米 / 华硕等基于 OpenWrt 的设备。首次安装需要 ≥ 90 MB 可用
      空间 (内核约 57 MB + 分流数据约 5 MB); **已经装过内核的机器**重跑安装命令只需要
      十几 MB —— 它只更新客户端与分流数据。内核与分流数据都由面板分发, 路由器只需要能
      连上面板: 装机时它还没有代理可用, 不该去 GitHub 拉任何东西。<br>
      装完后每台路由器在面板上是一张卡片, 可以单独开关和移除。
    </div>
  </details>`;
}

function pairCard(dash) {
  const left = Math.max(0, Math.floor((pairInfo.expires_at - Date.now() / 1000) / 60));
  const expired = pairInfo.expires_at * 1000 <= Date.now();
  const progress = expired
    ? openwrtProgressBar({
        step: 1,
        failReason: "本次配对命令已过期，请重新生成后在路由器终端执行。",
        failActionLabel: "重新生成安装命令",
        failActionAttr: 'data-owrt-repair="pair"',
      })
    : openwrtProgressBar({ step: 1 });
  return `
  <div class="cmd-card">
    ${progress}
    <div class="cmd-head">
      <b>在路由器终端里粘贴这一行</b>
      <span class="muted fs-xs">约 ${left} 分钟内有效</span>
    </div>
    <div class="cmd-box">
      <code class="mono">${esc(pairInfo.command)}</code>
      <button class="btn small" id="btn-copy-cmd">复制</button>
    </div>
    ${coreRow(dash)}
    ${agentRow(dash)}
    <div class="muted fs-xs mt-2">
      设备接入成功后，本页会自动显示安装阶段，无需手动刷新。路由器会先检查已有能力，
      只安装缺失模块；内核与分流数据由面板缓存分发。基础代理完成自检后，再完善管理界面和性能模式。<br>
      如果中断，在同一路由器重新执行原命令可继续；配对回执丢失可在 15 分钟恢复窗口内重试，
      不会因此重复创建设备。下载工具的重试与具体失败原因仍会显示在终端。
    </div>
  </div>`;
}

/* ---------------- 手机 / 电脑 */

export const CLIENT_APPS = [
  { id: "shadowrocket", kind: "phone", name: "iOS · Shadowrocket", format: "base64", importKey: "shadowrocket", tip: "添加订阅地址，更新节点后连接；节点列表已同时包含入口与链式落地节点。", steps: ["在 Shadowrocket 的订阅管理中添加复制的地址，或扫描订阅二维码。", "更新订阅，选择入口或链式节点并打开连接；首次连接允许系统添加 VPN。", "打开目标网站验证；随时在节点列表点击即可在入口与链式落地间切换。"] },
  { id: "sfi", kind: "phone", name: "iOS · sing-box", format: "singbox", profile: "singbox_ios", client: "ios", download: true, importKey: "singbox_ios", tip: "适用于 sing-box for iOS 1.14+，使用手机 VPN 配置，客户端内可一键切换入口与链式落地。", steps: ["添加远程配置并粘贴订阅地址，也可尝试“导入客户端”。", "更新配置后选择并启动，按系统提示允许 VPN 连接。", "如需在入口服务器与链式落地间切换，直接在策略组切换，无需重新导入订阅。"] },
  { id: "sfa", kind: "phone", name: "Android · sing-box", format: "singbox", profile: "singbox_android", client: "android", download: true, importKey: "singbox_android", tip: "适用于 sing-box for Android 1.14+，使用手机 VPN 配置，客户端内可一键切换入口与链式落地。", steps: ["添加远程配置并粘贴订阅地址，也可尝试“导入客户端”。", "更新配置后选择并启动，按系统提示允许 VPN 连接。", "如需在入口服务器与链式落地间切换，直接在策略组切换，无需重新导入订阅。"] },
  { id: "v2rayng", kind: "phone", name: "Android · v2rayNG", format: "base64", tip: "添加订阅分组，更新节点后启动连接；节点列表已同时包含入口与链式落地节点。", steps: ["在订阅分组设置中添加复制的订阅地址，或扫描订阅二维码。", "更新当前分组，选择入口或链式节点并启动；首次连接允许 VPN。", "打开目标网站验证；随时在节点列表点选即可切换入口或链式落地。"] },
  { id: "clash-verge", kind: "desktop", name: "Windows · Clash Verge Rev", format: "clash", importKey: "clash", tip: "导入远程订阅，选中配置并开启系统代理或 TUN；客户端内随时切换入口与链式落地。", steps: ["在订阅页粘贴地址并导入，也可尝试“导入客户端”。", "选中该配置与节点，再开启系统代理；需要全局接管时使用客户端的 TUN。", "可在策略组中将「节点选择」或「落地节点」切到「入口服务器」随时回入口网络。"] },
  { id: "mihomo", kind: "desktop", name: "macOS · Mihomo Party", format: "clash", importKey: "clash", tip: "导入远程订阅，选中配置并开启系统代理或 TUN；客户端内随时切换入口与链式落地。", steps: ["在订阅页粘贴地址并导入，也可尝试“导入客户端”。", "选中配置与节点，再开启系统代理或客户端的 TUN。", "可在策略组中将「节点选择」或「落地节点」切到「入口服务器」随时回入口网络。"] },
  { id: "singbox-linux", kind: "desktop", name: "Linux · sing-box", format: "singbox", download: true, tip: "提供本机 HTTP/SOCKS 代理配置，监听 127.0.0.1:2080。", steps: ["下载 JSON，执行 sing-box check -c zeroproxy-singbox.json 校验。", "执行 sing-box run -c zeroproxy-singbox.json 启动，并保持进程运行。", "将浏览器或应用代理设为 HTTP/SOCKS 127.0.0.1:2080；该配置不会自动接管整机。"] },
];

const CLIENT_FORMATS = { base64: "通用订阅 · Base64", clash: "Clash YAML", singbox: "sing-box JSON" };
const _IS_WINDOWS = (d) => /windows/i.test(d.os || "");
const _IS_MAC = (d) => /mac/i.test(d.os || "") || /darwin/i.test(d.os || "");
const _IS_ANDROID = (d) => /android/i.test(d.os || "");

function pairedDeviceRow(d, fallbackLabel) {
  const statusCls = d.online && d.actual ? "ok" : d.online ? "warn" : "other";
  const statusText = d.online && d.actual ? "已连接" : d.online ? "待机" : "离线";
  const meta = [d.os, d.arch, d.version ? "v" + d.version : "", d.report?.mode ? d.report.mode : ""].filter(Boolean).join(" · ");
  return `
      <div class="row-between mac-paired-row">
        <div>
          <span><b>${esc(d.name || fallbackLabel)}</b> <span class="muted fs-xs">${esc(meta)}</span></span>
          <div class="muted fs-xs">${d.credentials_independent ? "独立数据面凭据" : "共享节点凭据"}${d.online && d.control_seen ? ` · ${ago(d.control_seen)}同步` : ""}</div>
        </div>
        <span class="row">
          <span class="pill ${statusCls}">${statusText}</span>
          <label class="dev-tpl">
            <select aria-label="设备出口模式" data-dev-exit="${escAttr(d.id)}">
              ${Object.entries(EXIT_LABEL).map(([v, t]) =>
                `<option value="${escAttr(v)}" ${(d.exit_mode || "") === v ? "selected" : ""}>${esc(t)}</option>`).join("")}
            </select>
          </label>
          <label class="dev-tpl">
            <select aria-label="设备分流模板" data-dev-tpl="${escAttr(d.id)}">
              ${Object.entries(TPL_LABEL).map(([v, t]) =>
                `<option value="${escAttr(v)}" ${(d.template || "") === v ? "selected" : ""}>${esc(t)}</option>`).join("")}
            </select>
          </label>
          ${!d.credentials_independent ? `<button type="button" class="btn ghost small" data-dev-credentials="${escAttr(d.id)}">启用独立凭据</button>` : ""}
          <button type="button" class="btn ghost small" data-dev-rename="${escAttr(d.id)}">改名</button>
          <button type="button" class="btn ghost small danger" data-dev-remove="${escAttr(d.id)}">解绑</button>
        </span>
      </div>`;
}

function macNativeCard(desktops) {
  const macs = (desktops || []).filter((d) => _IS_MAC(d) && !_IS_WINDOWS(d));
  const activePair = macPairInfo && macPairInfo.expires_at * 1000 > Date.now() ? macPairInfo : null;
  const pairedHtml = macs.length
    ? `<div class="mac-paired-list mt-2">${macs.map((d) => pairedDeviceRow(d, "Mac")).join("")}</div>`
    : "";
  return `<div class="cmd-card mac-hero-card mb-3" id="mac-native-card" tabindex="-1">
    <div class="mac-hero-head">
      <div class="mac-hero-brand">
        <span class="mac-hero-mark" aria-hidden="true">Z</span>
        <div>
          <div class="mac-hero-title"><b>ZeroProxy for Mac</b><span class="mac-hero-badge">macOS 14+ · Apple Silicon / Intel</span></div>
          <div class="muted fs-xs">与面板同源液态玻璃设计 · 无需填写任何参数 · 菜单栏零断流秒切入口/链式出口</div>
        </div>
      </div>
    </div>
    <p class="muted fs-sm mt-2">推荐点击「一键安装到 Mac（免弹窗）」，在终端粘贴回车 5 秒完成安装与零参数自动绑定（自动识别芯片架构）；也可下载 DMG 拖入「应用程序」后一键唤起配对。</p>
    <div class="mini-actions mt-2">
      <button type="button" class="btn primary small" id="btn-mac-install">${activePair ? "刷新一键安装命令" : "一键安装到 Mac（免弹窗）"}</button>
      <a class="btn ghost small" id="btn-mac-download" href="/api/mac-app/download?arch=arm64" download="ZeroProxy-macOS-arm64.dmg"><svg class="btn-ic" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" y1="15" x2="12" y2="3"/></svg><span>下载 Apple Silicon (.dmg)</span></a>
      <a class="btn ghost small" id="btn-mac-download-intel" href="/api/mac-app/download?arch=amd64" download="ZeroProxy-macOS-amd64.dmg"><span>Intel Mac (.dmg)</span></a>
      <button type="button" class="btn ghost small" id="btn-mac-connect">${activePair ? "重新唤起 Mac 绑定" : "已装过？一键连接 Mac"}</button>
      ${activePair ? `<a class="btn ghost small" id="btn-mac-profile" href="${escAttr(activePair.profile_url)}" download>下载 .zpconnect 配对文件</a>` : ""}
      ${activePair ? `<button type="button" class="btn ghost small" id="btn-mac-copy-code" data-copy-cmd="${escAttr(activePair.connect_code)}">复制配对码</button>` : ""}
    </div>
    ${activePair && activePair.mac_install_command ? `<div class="cmd-box mt-2">
      <code class="mono">${esc(activePair.mac_install_command)}</code>
      <button type="button" class="btn small" id="btn-mac-copy-install">复制命令</button>
    </div>` : ""}
    ${activePair ? `<div class="muted fs-xs mt-2">一次性安装与绑定通道（30 分钟内有效）：打开 Mac「终端」粘贴上方命令回车，将自动下载、绕过浏览器隔离弹窗并完成零参数配对；绑定后本页自动更新。</div>` : `<div class="muted fs-xs mt-2">提示：浏览器直接下载 .dmg 若遇 macOS「无法验证」弹窗，推荐改用「一键安装到 Mac（免弹窗）」，或在「系统设置 → 隐私与安全性」点一次「仍要打开」。</div>`}
    ${pairedHtml}
  </div>`;
}
function windowsNativeCard(desktops) {
  const wins = (desktops || []).filter((d) => _IS_WINDOWS(d));
  const activePair = winPairInfo && winPairInfo.expires_at * 1000 > Date.now() ? winPairInfo : null;
  const pairedHtml = wins.length
    ? `<div class="mac-paired-list mt-2">${wins.map((d) => pairedDeviceRow(d, "Windows")).join("")}</div>`
    : "";
  return `<div class="cmd-card mac-hero-card mb-3" id="windows-native-card">
    <div class="mac-hero-head">
      <div class="mac-hero-brand">
        <span class="mac-hero-mark" aria-hidden="true">Z</span>
        <div>
          <div class="mac-hero-title"><b>ZeroProxy for Windows</b><span class="mac-hero-badge">Windows 10+ · x64</span></div>
          <div class="muted fs-xs">与面板同源液态玻璃设计 · 无需填写任何参数 · 客户端内零断流秒切入口/链式出口</div>
        </div>
      </div>
    </div>
    <p class="muted fs-sm mt-2">下载并运行安装包（按当前用户安装，无需管理员；首次运行如出现 SmartScreen 提示，点「更多信息 → 仍要运行」），安装完成后点击「一键连接 Windows」自动唤起绑定，或使用配对码 / 双击 .zpconnect 文件完成零参数绑定。</p>
    <div class="mini-actions mt-2">
      <a class="btn primary small" id="btn-win-download" href="/api/windows-app/download" download="ZeroProxy-windows-x64.exe"><svg class="btn-ic" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" y1="15" x2="12" y2="3"/></svg><span>下载 Windows 安装包 (.exe)</span></a>
      <button type="button" class="btn ghost small" id="btn-win-connect">${activePair ? "重新唤起 Windows 绑定" : "已装过？一键连接 Windows"}</button>
      ${activePair ? `<a class="btn ghost small" id="btn-win-profile" href="${escAttr(activePair.profile_url)}" download>下载 .zpconnect 配对文件</a>` : ""}
      ${activePair ? `<button type="button" class="btn ghost small" id="btn-win-copy-code" data-copy-cmd="${escAttr(activePair.connect_code)}">复制配对码</button>` : ""}
    </div>
    ${activePair ? `<div class="muted fs-xs mt-2">一次性配对通道（30 分钟内有效）：安装完成后点上方「重新唤起 Windows 绑定」，或把配对码粘贴进客户端主窗口的粘贴栏；绑定后本页自动更新。</div>` : `<div class="muted fs-xs mt-2">提示：安装包暂未签名，SmartScreen 提示「Windows 已保护你的电脑」时点「更多信息 → 仍要运行」即可；PowerShell 一键安装命令随后续版本提供。</div>`}
    ${pairedHtml}
  </div>`;
}

function formatAndroidSize(value) {
  const bytes = Number(value);
  if (!Number.isFinite(bytes) || bytes <= 0) return "—";
  if (bytes >= 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
  return `${Math.max(1, Math.ceil(bytes / 1024))} KB`;
}

function androidNativeCard(phones) {
  const androids = (phones || []).filter((d) => _IS_ANDROID(d));
  const activePair = androidPairInfo && androidPairInfo.expires_at * 1000 > Date.now() ? androidPairInfo : null;
  const info = androidAppInfo;
  const pairedHtml = androids.length
    ? `<div class="mac-paired-list mt-2">${androids.map((d) => pairedDeviceRow(d, "Android")).join("")}</div>`
    : "";
  const status = info
    ? "下载后核对 APK SHA-256，并由 Ed25519 发布清单验签。"
    : androidAppLoading
      ? "正在读取安装包信息…"
      : androidAppError || "Android 安装包暂未发布，请先生成正式签名包。";
  return `<div class="cmd-card mac-hero-card mb-3" id="android-native-card">
    <div class="mac-hero-head">
      <div class="mac-hero-brand">
        <span class="mac-hero-mark" aria-hidden="true">Z</span>
        <div>
          <div class="mac-hero-title"><b>ZeroProxy for Android</b><span class="mac-hero-badge">Android 8+ · arm64</span></div>
          <div class="muted fs-xs">原生 APK · VpnService · 官方 libbox</div>
        </div>
      </div>
    </div>
    <p class="muted fs-sm mt-2">下载并安装后，在 ZeroProxy for Android 中生成一次性配对码；第三方 sing-box 入口仍保留在下方。</p>
    <div class="android-app-meta" aria-label="APK 安装信息">
      <div><span>版本</span><b>${info ? `v${esc(info.version)}` : "—"}</b></div>
      <div><span>大小</span><b>${info ? esc(formatAndroidSize(info.size)) : "—"}</b></div>
      <div class="android-app-check"><span>SHA-256 校验</span><code class="mono">${info ? esc(info.sha256) : "—"}</code></div>
    </div>
    <div class="muted fs-xs mt-2" role="status">${esc(status)}</div>
    <div class="mini-actions mt-2">
      <a class="btn primary small" id="btn-android-download" href="/api/android-app/download" download="ZeroProxy-android-arm64.apk"><svg class="btn-ic" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" y1="15" x2="12" y2="3"/></svg><span>下载 Android APK</span></a>
      <button type="button" class="btn ghost small" id="btn-android-pair">${activePair ? "刷新 Android 配对码" : "生成 Android 配对码"}</button>
      ${activePair ? `<button type="button" class="btn ghost small" id="btn-android-qr">扫码配对</button><button type="button" class="btn ghost small" data-copy-cmd="${escAttr(activePair.connect_code)}">复制配对码</button>` : ""}
      ${!info && !androidAppLoading ? `<button type="button" class="btn ghost small" id="btn-android-retry">重试</button>` : ""}
    </div>
    ${activePair ? `<div class="cmd-box mt-2"><code class="mono">${esc(activePair.connect_code)}</code></div><div class="muted fs-xs mt-2">一次性配对通道（30 分钟内有效）：安装后打开 ZeroProxy for Android，点击「扫码配对」或粘贴配对码；绑定后本页自动更新。</div>` : `<div class="muted fs-xs mt-2">提示：先下载并安装 APK，再生成一次性配对码；下方第三方客户端仍可直接导入订阅。</div>`}
    ${pairedHtml}
  </div>`;
}
function extraPairedCard(list, title, fallbackLabel) {
  if (!list.length) return "";
  return `<div class="cmd-card mb-3">
    <div class="cmd-head"><b>${esc(title)}</b><span class="muted fs-xs">共 ${list.length} 台</span></div>
    <div class="mac-paired-list mt-2">${list.map((d) => pairedDeviceRow(d, fallbackLabel)).join("")}</div>
  </div>`;
}
function chainExitCallout(dash) {
  const hasChain = Boolean((dash.chain?.entries || []).some((e) => e.enabled !== false));
  if (!hasChain) return "";
  const cur = currentSubExit();
  return `<div class="note mb-3 row-between">
    <span><b>已启用链式代理</b>：Clash / sing-box 导入一份订阅即可，随时在客户端策略组「节点选择 / 落地节点」切回「入口服务器」；Base64 客户端直接在节点列表点选入口或链式节点即可切换。</span>
    <label class="dev-tpl">
      <select aria-label="订阅默认出口" data-sub-exit-inline>
        ${Object.entries(EXIT_LABEL).map(([v, t]) => `<option value="${escAttr(v)}" ${cur === v ? "selected" : ""}>默认出口 · ${esc(t)}</option>`).join("")}
      </select>
    </label>
  </div>`;
}
function mobileTab(dash, kind, desktops = [], phones = []) {
  const macBanner = kind === "desktop" ? macNativeCard(desktops) : "";
  const windowsBanner = kind === "desktop" ? windowsNativeCard(desktops) : "";
  const androidBanner = kind === "phone" ? androidNativeCard(phones) : "";
  const otherDesktops = kind === "desktop" ? desktops.filter((d) => !_IS_MAC(d) && !_IS_WINDOWS(d)) : [];
  const otherPhones = kind === "phone" ? phones.filter((d) => !_IS_ANDROID(d)) : [];
  const extraCard = kind === "desktop"
    ? extraPairedCard(otherDesktops, "其他已绑定电脑", "电脑")
    : extraPairedCard(otherPhones, "已绑定第三方手机设备", "手机");
  const chainTip = chainExitCallout(dash);
  const thirdPartyTitle = kind === "desktop"
    ? `<div class="client-hint">第三方电脑客户端：按应用选择对应格式。官方 Mac / Windows 客户端请用上方入口，不必再导入订阅。</div>`
    : `<div class="client-hint">选择正在使用的客户端，导入对应格式。面板变更后需在客户端更新并应用订阅；面板无法确认外部客户端是否在线。</div>`;
  return `${macBanner}${windowsBanner}${androidBanner}${extraCard}${chainTip}${thirdPartyTitle}
  <div class="dev-grid client-app-grid">${CLIENT_APPS.filter((app) => app.kind === kind).map((app) => {
    const url = withSubExit(dash.subscription_formats?.[app.profile || app.format] || "");
    const deep = withSubExitDeep(dash.deep_links?.[app.importKey] || "");
    const importUrl = /^(clash:\/\/install-config\?|sing-box:\/\/import-remote-profile\?|shadowrocket:\/\/add\/sub:\/\/)/.test(deep) ? deep : "";
    const label = `client-app-${app.id}`;
    const downloadFile = app.client === "android"
      ? "zeroproxy-android.json"
      : app.client === "ios"
        ? "zeroproxy-ios.json"
        : "zeroproxy-singbox.json";
    return `<article class="mini-card client-app-card" data-client-app="${app.id}" aria-labelledby="${label}">
      <div class="client-app-heading"><b id="${label}">${esc(app.name)}</b><span class="client-app-format">${CLIENT_FORMATS[app.format]}</span></div>
      <div><p class="client-app-tip">${esc(app.tip)}</p>${url ? "" : '<p class="client-app-unavailable" role="status">订阅尚未就绪，请刷新面板后重试。</p>'}</div>
      <div class="mini-actions client-app-actions">
        <button type="button" class="btn primary small" id="client-copy-${app.id}" data-sub-copy="${escAttr(url)}" aria-label="复制订阅：${escAttr(app.name)}"${url ? "" : " disabled"}>复制订阅</button>
        <button type="button" class="btn ghost small" id="client-qr-${app.id}" data-sub-qr="${escAttr(url)}" data-sub-format="${app.format}" data-sub-client="${app.client || ""}" data-sub-name="${escAttr(app.name)}" aria-label="二维码：${escAttr(app.name)}"${url ? "" : " disabled"}>二维码</button>
        ${url && importUrl ? `<a class="btn ghost small" id="client-import-${app.id}" data-client-import href="${escAttr(importUrl)}" aria-label="导入客户端：${escAttr(app.name)}">导入客户端</a>` : ""}
        ${url && app.download ? `<a class="btn ghost small" id="client-download-${app.id}" href="${escAttr(url)}" download="${downloadFile}" aria-label="下载 JSON：${escAttr(app.name)}">下载 JSON</a>` : ""}
      </div>
      <details class="client-app-guide" id="client-guide-${app.id}"><summary id="client-guide-toggle-${app.id}">使用步骤</summary><ol>${app.steps.map((step) => `<li>${esc(step)}</li>`).join("")}</ol></details>
    </article>`;
  }).join("")}</div>`;
}

/* ---------------- 事件绑定 ---------------- */

function bind(dash, routers) {
  const pairBtn = $("#btn-pair");
  if (pairBtn) pairBtn.onclick = makePairCode;
  const macInstallBtn = $("#btn-mac-install");
  if (macInstallBtn) macInstallBtn.onclick = installMacApp;
  const macCopyInstall = $("#btn-mac-copy-install");
  if (macCopyInstall && macPairInfo?.mac_install_command) {
    macCopyInstall.onclick = () => copyText(macPairInfo.mac_install_command, "已复制 Mac 一键安装命令，打开「终端」粘贴回车即可");
  }
  const macBtn = $("#btn-mac-connect");
  if (macBtn) macBtn.onclick = connectMacApp;
  const winBtn = $("#btn-win-connect");
  if (winBtn) winBtn.onclick = connectWindowsApp;
  const winDlBtn = $("#btn-win-download");
  if (winDlBtn) {
    winDlBtn.onclick = (event) => {
      if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
      event.preventDefault();
      downloadDesktopInstaller(winDlBtn, "ZeroProxy-windows-x64.exe");
    };
  }
  const macDlBtn = $("#btn-mac-download");
  if (macDlBtn) {
    macDlBtn.onclick = (event) => {
      if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
      event.preventDefault();
      downloadDesktopInstaller(macDlBtn, "ZeroProxy-macOS-arm64.dmg");
    };
  }
  const macIntelDlBtn = $("#btn-mac-download-intel");
  if (macIntelDlBtn) {
    macIntelDlBtn.onclick = (event) => {
      if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
      event.preventDefault();
      downloadDesktopInstaller(macIntelDlBtn, "ZeroProxy-macOS-amd64.dmg");
    };
  }
  const androidPairBtn = $("#btn-android-pair");
  if (androidPairBtn) androidPairBtn.onclick = makeAndroidPairCode;
  const androidQrBtn = $("#btn-android-qr");
  if (androidQrBtn) androidQrBtn.onclick = showAndroidPairQr;
  const androidRetryBtn = $("#btn-android-retry");
  if (androidRetryBtn) {
    androidRetryBtn.onclick = () => {
      ensureAndroidAppInfo(true);
      if (S.dash) renderClients(S.dash);
    };
  }
  const androidDlBtn = $("#btn-android-download");
  if (androidDlBtn) {
    androidDlBtn.onclick = (event) => {
      if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
      event.preventDefault();
      downloadDesktopInstaller(androidDlBtn, "ZeroProxy-android-arm64.apk");
    };
  }
  document.querySelectorAll("[data-sub-exit-inline]").forEach((el) => {
    el.onchange = () => {
      try { localStorage.setItem(SUB_EXIT_KEY, el.value); } catch {}
      const mainSel = $("#sub-exit-mode");
      if (mainSel) {
        mainSel.value = el.value;
        mainSel.dispatchEvent(new Event("change"));
      } else {
        bodySignature = "";
        renderClients(S.dash);
      }
    };
  });
  const copy = $("#btn-copy-cmd");
  if (copy) copy.onclick = () => copyText(pairInfo.command);
  const add = $("#btn-add-device");
  if (add) add.onclick = makePairCode;
  document.querySelectorAll('[data-owrt-repair="pair"]').forEach((btn) => {
    btn.onclick = makePairCode;
  });
  document.querySelectorAll("[data-core-prepare]").forEach((el) => {
    el.onclick = () => prepareCore(el.dataset.corePrepare);
  });
  const coreRefresh = $("[data-core-refresh]");
  if (coreRefresh) coreRefresh.onclick = () => { refreshDevices().catch(() => {}); };

  document.querySelectorAll("[data-sub-copy]").forEach((el) => {
    el.onclick = async () => {
      if (el.disabled) return;
      el.disabled = true;
      el.setAttribute("aria-busy", "true");
      try { await copyText(el.dataset.subCopy); }
      finally { el.disabled = false; el.removeAttribute("aria-busy"); }
    };
  });
  // 更新命令也是"复制走的东西" —— 面板上不再把它铺成正文 (那是一堵 shell 墙)
  document.querySelectorAll("[data-copy-cmd]").forEach((el) => {
    el.onclick = () => copyText(el.dataset.copyCmd);
  });
  document.querySelectorAll("[data-sub-qr]").forEach((el) => {
    el.onclick = () => {
      const fmt = el.dataset.subFormat || "base64";
      const params = new URLSearchParams({ format: fmt });
      if (el.dataset.subClient) params.set("client", el.dataset.subClient);
      if (currentSubExit()) params.set("exit", currentSubExit());
      const q = params.toString();
      openQr({
        title: `${el.dataset.subName || "客户端"} · 订阅二维码`,
        sub: "使用该客户端的订阅扫码功能；扫码后仍需更新配置并连接",
        link: el.dataset.subQr,
        svg: `/api/subscription/qr?img=svg&${q}`,
        png: `/api/subscription/qr?size=8&${q}`,
        file: `zeroproxy-sub-${fmt}.png`,
      });
    };
  });

  document.querySelectorAll("[data-client-import]").forEach((el) => {
    el.onclick = (event) => {
      if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
      toast("正在请求打开兼容客户端；若未打开，请复制订阅手动导入");
    };
  });

  document.querySelectorAll("[data-dev-toggle]").forEach((el) => {
    el.onchange = () => toggleDevice(el.dataset.devToggle, el.checked);
  });
  document.querySelectorAll("[data-dev-tpl]").forEach((el) => {
    el.onchange = async () => {
      try {
        await api(`/api/devices/${encodeURIComponent(el.dataset.devTpl)}`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ template: el.value }),
        });
        toast("服务器已保存，等待路由器下载并应用配置");
        await refreshDevices();
      } catch (e) {
        toast(e.message || "修改失败");
      }
    };
  });
  document.querySelectorAll("[data-dev-exit]").forEach((el) => {
    el.onchange = async () => {
      try {
        await api(`/api/devices/${encodeURIComponent(el.dataset.devExit)}`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ exit_mode: el.value }),
        });
        toast("服务器已保存出口模式，等待设备下载并应用配置");
        await refreshDevices();
      } catch (e) {
        toast(e.message || "修改失败");
      }
    };
  });
  document.querySelectorAll("[data-dev-credentials]").forEach((el) => {
    el.onclick = () => openConfirm({
      title: "为设备启用独立代理凭据？", okLabel: "启用并应用",
      html: "这会更新服务器认证配置，可能短暂中断代理连接。设备下次同步会收到独立凭据；应用后应确认设备已更新。设备此前缓存的共享凭据仍需单独轮换才能撤销。",
      onOk: async () => {
        try {
          await settleApply(await api(`/api/devices/${encodeURIComponent(el.dataset.devCredentials)}/credentials`, { method: "POST" }));
          toast("独立凭据已应用，等待设备更新配置后验证出网");
        } catch (e) { toast("启用失败: " + e.message); }
      },
    });
  });
  document.querySelectorAll("[data-dev-diagnose]").forEach((el) => {
    el.onclick = async () => {
      el.disabled = true;
      try {
        const result = await api(`/api/devices/${encodeURIComponent(el.dataset.devDiagnose)}/diagnose`, { method: "POST" });
        const item = (S.dash.devices.items || []).find((d) => d.id === el.dataset.devDiagnose);
        if (item) item.diagnostic = result;
        renderClients(S.dash);
        toast("已排队，将在设备下一次心跳执行固定诊断");
      } catch (e) { el.disabled = false; toast(e.message); }
    };
  });
  document.querySelectorAll("[data-dev-rename]").forEach((el) => {
    el.onclick = () => renameDevice(el.dataset.devRename);
  });
  document.querySelectorAll("[data-dev-remove]").forEach((el) => {
    el.onclick = () => removeDevice(el.dataset.devRemove);
  });
}

async function installMacApp() {
  if (busy) return;
  busy = true;
  try {
    const items = (S.dash?.devices?.items || []).filter((d) => d.kind === "desktop" && _IS_MAC(d) && !_IS_WINDOWS(d));
    macPairBaseline = items.length;
    macPairInfo = await api("/api/devices/pair", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ label: "Mac" }),
    });
    bodySignature = "";
    renderClients(S.dash);
    if (macPairInfo.mac_install_command) {
      copyText(macPairInfo.mac_install_command, "已复制 Mac 一键安装命令，打开「终端」粘贴回车即可");
    }
  } catch (e) {
    toast(e.message || "生成 Mac 配对信息失败");
  } finally {
    busy = false;
  }
}

async function connectMacApp() {
  if (busy) return;
  busy = true;
  try {
    const items = (S.dash?.devices?.items || []).filter((d) => d.kind === "desktop" && _IS_MAC(d) && !_IS_WINDOWS(d));
    macPairBaseline = items.length;
    macPairInfo = await api("/api/devices/pair", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ label: "Mac" }),
    });
    bodySignature = "";
    renderClients(S.dash);
    if (macPairInfo.deep_link) {
      toast("正在唤起 ZeroProxy for Mac 完成零参数绑定…");
      let handedOff = false;
      const markHandedOff = () => { handedOff = true; };
      window.addEventListener("blur", markHandedOff, { once: true });
      document.addEventListener("visibilitychange", markHandedOff, { once: true });
      const a = document.createElement("a");
      a.href = macPairInfo.deep_link;
      a.style.display = "none";
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => {
        window.removeEventListener("blur", markHandedOff);
        document.removeEventListener("visibilitychange", markHandedOff);
        if (!handedOff && !document.hidden) {
          toast("若未自动弹出客户端，请在浏览器弹窗点「允许打开」，或点击「复制配对码」/「下载 .zpconnect 配对文件」完成绑定");
        }
      }, 2200);
    }
  } catch (e) {
    toast(e.message || "生成 Mac 配对信息失败");
  } finally {
    busy = false;
  }
}

async function connectWindowsApp() {
  if (busy) return;
  busy = true;
  try {
    const items = (S.dash?.devices?.items || []).filter((d) => d.kind === "desktop" && _IS_WINDOWS(d));
    winPairBaseline = items.length;
    winPairInfo = await api("/api/devices/pair", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ label: "Windows" }),
    });
    bodySignature = "";
    renderClients(S.dash);
    if (winPairInfo.deep_link) {
      toast("正在唤起 ZeroProxy for Windows 完成零参数绑定…");
      let handedOff = false;
      const markHandedOff = () => { handedOff = true; };
      window.addEventListener("blur", markHandedOff, { once: true });
      document.addEventListener("visibilitychange", markHandedOff, { once: true });
      // 使用隐藏 <a href="zeroproxy://..."> 模拟原生协议点击，同时避免破坏 SPA 当前路由历史
      const a = document.createElement("a");
      a.href = winPairInfo.deep_link;
      a.style.display = "none";
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => {
        window.removeEventListener("blur", markHandedOff);
        document.removeEventListener("visibilitychange", markHandedOff);
        if (!handedOff && !document.hidden) {
          toast("若未自动弹出客户端，请先安装新版客户端，或点击「复制配对码」/「下载 .zpconnect 配对文件」完成绑定");
        }
      }, 2200);
    }
  } catch (e) {
    toast(e.message || "生成 Windows 配对信息失败");
  } finally {
    busy = false;
  }
}

async function makeAndroidPairCode() {
  if (busy) return;
  busy = true;
  try {
    androidPairInfo = await api("/api/devices/pair", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ label: "Android" }),
    });
    bodySignature = "";
    renderClients(S.dash);
  } catch (e) {
    toast(e.message || "生成 Android 配对信息失败");
  } finally {
    busy = false;
  }
}

function showAndroidPairQr() {
  const pair = androidPairInfo;
  if (!pair || pair.expires_at * 1000 <= Date.now()) {
    toast("Android 配对码已过期，请重新生成");
    return;
  }
  const code = encodeURIComponent(pair.code);
  openQr({
    title: "ZeroProxy for Android · 配对二维码",
    sub: "用原生客户端扫码，或在 App 内粘贴配对码",
    link: pair.deep_link || pair.url || "",
    svg: `/api/devices/pair/${code}/qr?img=svg`,
    png: `/api/devices/pair/${code}/qr?size=8`,
    file: "zeroproxy-android-pair.png",
  });
}

async function makePairCode() {
  if (busy) return;
  busy = true;
  try {
    pairInfo = await api("/api/devices/pair", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ label: "" }),
    });
    renderClients(S.dash);
    const box = $("#btn-copy-cmd");
    if (box) box.focus();
  } catch (e) {
    toast(e.message || "生成失败");
  } finally {
    busy = false;
  }
}

/** 让面板现在就去把这一档内核取回来 (取一次, 之后所有路由器复用)。
 *
 *  为什么要这一步: 面板没缓存时, 第一次安装要等面板从上游拉 20 MB —— 那段时间
 *  路由器那边只是在等 (真机上表现为"卡在下载代理内核上不动")。提前取好, 安装就是
 *  纯局域网传输。
 */
async function downloadDesktopInstaller(linkEl, fallbackName) {
  if (!linkEl || linkEl.dataset.downloading === "1") return;
  const url = linkEl.getAttribute("href");
  if (!url) return;
  linkEl.dataset.downloading = "1";
  linkEl.setAttribute("aria-busy", "true");
  toast("正在确认安装包缓存并准备下载…");
  try {
    const prepareUrl = url + (url.includes("?") ? "&" : "?") + "prepare=1";
    const resp = await fetch(prepareUrl, { credentials: "same-origin" });
    if (!resp.ok) {
      let detail = "";
      try {
        const body = await resp.json();
        detail = body?.error || body?.detail || "";
      } catch {
        detail = `HTTP ${resp.status}`;
      }
      toast("安装包下载失败: " + (detail || `HTTP ${resp.status}`), { kind: "error", persistent: true });
      return;
    }
    const a = document.createElement("a");
    a.href = url;
    a.download = linkEl.getAttribute("download") || fallbackName;
    a.style.display = "none";
    document.body.appendChild(a);
    a.click();
    a.remove();
    toast("安装包已开始下载");
  } catch (e) {
    toast("安装包下载失败: " + (e?.message || "网络异常"), { kind: "error", persistent: true });
  } finally {
    delete linkEl.dataset.downloading;
    linkEl.removeAttribute("aria-busy");
  }
}

async function prepareCore(arch) {
  try {
    await api(`/api/devices/cores/${encodeURIComponent(arch)}/prepare`, { method: "POST" });
  } catch (e) {
    toast(e.message || "无法开始下载");
    return;
  }
  toast("面板开始取内核 (约 1 分钟), 取好后所有路由器复用同一份");
  await refreshDevices().catch(() => {});
  clearInterval(coreTimer);
  let tries = 0;
  coreTimer = setInterval(async () => {
    if (document.hidden) return;   // 后台标签页不轮询
    tries += 1;
    try {
      await refreshDevices();
    } catch (e) {
      return;
    }
    const st = ((S.dash.client || {}).cores || []).find((c) => c.arch === arch) || {};
    if (st.state === "downloading" && tries < 40) return;
    clearInterval(coreTimer);
    coreTimer = null;
    if (st.state === "ready") toast("内核已就绪 —— 现在发安装命令不会卡在下载那一步");
    else if (st.state === "error") toast(`面板没取到内核: ${st.error || "未知原因"}`);
  }, 3000);
}

async function refreshDevices(isCurrent = () => true) {
  const data = await api("/api/devices");
  if (!isCurrent()) return null;
  S.dash.devices = data.devices;
  S.dash.client = data.client;
  renderClients(S.dash);
  return data.devices;
}

async function toggleDevice(id, on) {
  if (pendingToggles.has(id)) return;
  pendingToggles.add(id);
  const generation = (syncGenerations[id] || 0) + 1;
  syncGenerations[id] = generation;
  const isCurrent = () => syncGenerations[id] === generation;
  clearTimeout(syncTimers[id]);
  document.querySelectorAll("[data-dev-toggle]").forEach((el) => {
    if (el.dataset.devToggle === id) el.disabled = true;
  });
  let saveConfirmed = false;
  try {
    await api(`/api/devices/${encodeURIComponent(id)}/proxy`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ on }),
    });
    saveConfirmed = true;
  } catch (e) {
    if (!e.unknown && !e.dropped) {
      pendingToggles.delete(id);
      toast(e.message || "操作失败");
      renderClients(S.dash);
      return;
    }
    toast("连接中断，正在确认开关是否保存");
  }
  pendingToggles.delete(id);
  const item = (S.dash.devices.items || []).find((d) => d.id === id);
  if (item && saveConfirmed) { item.desired = on; item.syncing = item.online && item.control !== "local"; }
  renderClients(S.dash);

  // Schedule the next read after completion. Slow requests cannot overlap, and
  // an earlier toggle's response cannot finish a newer toggle's synchronization.
  const deadline = Date.now() + 90000;
  const poll = async () => {
    if (!isCurrent()) return;
    let devices;
    try { devices = await refreshDevices(isCurrent); } catch (e) { /* retry within deadline */ }
    if (!isCurrent()) return;
    const now = devices?.items?.find((d) => d.id === id);
    if (now?.desired === on) saveConfirmed = true;
    if (devices && (!now || (saveConfirmed && (!now.online || now.control === "local" ||
        (now.state_fresh !== false && now.desired === on && now.actual === on))))) {
      delete syncTimers[id];
      if (now?.control === "local") toast("路由器正在使用本机覆盖；执行 zeroproxy local-auto 后可恢复面板管理");
      else if (now && !now.online) toast("开关已保存，等待路由器恢复心跳后确认");
      return;
    }
    if (Date.now() >= deadline) {
      delete syncTimers[id];
      toast(saveConfirmed ? "开关已保存，尚未收到生效回报；请检查路由器连接和日志" : "尚未确认开关是否保存；请刷新设备状态后重试");
      return;
    }
    syncTimers[id] = setTimeout(poll, 3000);
  };
  syncTimers[id] = setTimeout(poll, 3000);
}

function renameDevice(id) {
  const item = (S.dash.devices.items || []).find((d) => d.id === id);
  openConfirm({
    title: "重命名设备",
    html: `<label for="dev-rename-input">设备名</label><input id="dev-rename-input" value="${escAttr(item ? item.name : "")}" maxlength="40">`,
    okLabel: "保存",
    onOk: async () => {
      const value = ($("#dev-rename-input") || {}).value || "";
      try {
        await api(`/api/devices/${encodeURIComponent(id)}`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ name: value }),
        });
        await refreshDevices();
      } catch (e) {
        toast(e.message || "改名失败");
      }
    },
  });
  const input = $("#dev-rename-input");
  if (input) { input.focus(); input.select(); }
}

function removeDevice(id) {
  const item = (S.dash.devices.items || []).find((d) => d.id === id);
  const isRouter = (item?.kind || "router") === "router";
  openConfirm({
    title: "移除这台设备？",
    html: `<b>${esc(item ? item.name : "")}</b> 将失去配置同步与管理权限。已缓存的代理配置可能仍能使用，需要轮换节点凭据才能彻底撤销访问。<br>
           ${item?.credentials_independent ? "独立授权移除后会重新应用服务器配置，可能短暂中断其他代理连接。<br>" : ""}
           <span class="muted">${isRouter
             ? '设备上的程序不会自动卸载 —— 需要在路由器上执行 <code class="mono">zeroproxy uninstall</code> 才会清干净。'
             : "客户端将在下一次心跳时自动退出绑定并清理本地缓存。"}</span>`,
    okLabel: "移除",
    onOk: async () => {
      try {
        const result = await api(`/api/devices/${encodeURIComponent(id)}`, { method: "DELETE" });
        if (result.job || result.steps) await settleApply(result);
        toast(result.notice || "已移除设备管理权限；缓存配置的代理访问尚未撤销", { kind: "notice", persistent: true });
        await refreshDevices();
      } catch (e) {
        toast(e.message || "移除失败");
      }
    },
  });
}
