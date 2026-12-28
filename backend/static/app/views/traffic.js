import { renderCorePanel } from "./update.js";
/** 流量可视化 + 高级设置 + 系统卡片。
 *
 *  三块放在一起是因为它们共用同一个"改设置 → 落地 → 回灌"的收尾 (settleApply),
 *  且系统卡片里的证书 / 服务状态与仪表盘其它部分没有交叉。
 */
import { $, esc, escAttr, toast, applyWidths } from "../lib/dom.js";
import { fmtBytes, fmtUptime, fmtTime, STATE_TXT, stateClass } from "../lib/format.js";
import { clearDraft } from "../lib/drafts.js";
import { api } from "../lib/api.js";
import { S, rateHist, RATE_HIST_MAX, saveRateHist, redrawDash, reloadDash } from "../lib/state.js";
import { awaitJob, settleApply, applyAction, reportDroppedChange } from "../lib/jobs.js";
import { openConfirm } from "../lib/dialog.js";

/* 默认折叠专家参数面板，降低普通用户首屏认知负担（保留所有 DOM ID 与交互） */
(function collapseExpertDetailsByDefault() {
  const el = $("#adv-expert-details");
  if (el && el.hasAttribute("open")) el.removeAttribute("open");
})();

/* ---------------- 流量可视化 ----------------
 * 三块:
 *   1. 双弧圆环 (上/下行占比, stroke-dasharray 驱动, 值变化时 CSS 自己补间)
 *   2. 逐节点上下行双轨条 (归一化到全节点峰值, 带流光扫过)
 *   3. 实时速率曲线 —— 面板后端没有历史数据, 由本页每 20s 采一次样,
 *      保留最近 90 个点 (≈30 分钟) 画出来; 采样点落 localStorage,
 *      刷新页面后窗口期内的历史仍在, 曲线不再从零开始。 */
const RING_C = 2 * Math.PI * 50;   // r=50 的周长, 与 <circle r="50"> 对应

export function renderTraffic(traffic) {
  const empty = $("#traffic-empty");
  const main = $("#traffic-main");
  if (!empty || !main) return;
  const available = !!traffic && traffic.available !== false && !!S.dash.traffic;
  empty.classList.toggle("hidden", available);
  main.classList.toggle("hidden", !available);
  const note = $("#traffic-note");
  if (note) note.textContent = available ? `更新于 ${fmtTime(Math.floor(Date.now() / 1000))}` : "Xray 未运行";
  if (!available) { rateHist.length = 0; saveRateHist(); return; }

  const up = Number(traffic.uplink) || 0;
  const dn = Number(traffic.downlink) || 0;
  const total = Math.max(1, Number(traffic.total) || 0);
  const upLen = (up / total) * RING_C;
  const dnLen = (dn / total) * RING_C;

  const arcUp = $("#tr-arc-up"), arcDn = $("#tr-arc-dn");
  if (arcUp) arcUp.setAttribute("stroke-dasharray", `${upLen.toFixed(2)} ${(RING_C - upLen).toFixed(2)}`);
  if (arcDn) {
    arcDn.setAttribute("stroke-dasharray", `${dnLen.toFixed(2)} ${(RING_C - dnLen).toFixed(2)}`);
    arcDn.setAttribute("stroke-dashoffset", (-upLen).toFixed(2));   // 接在上行弧后面, 不重叠
  }
  const tt = $("#tr-total");
  if (tt) tt.textContent = fmtBytes(up + dn);
  const tv = (id, v) => { const el = $(id); if (el) el.textContent = v; };
  tv("#tr-up", fmtBytes(up));
  tv("#tr-down", fmtBytes(dn));

  const rows = (S.dash.nodes || []).filter((n) => n.traffic);
  tv("#tr-nodes", rows.length ? `${rows.length} 个` : "—");

  // 每条 = 一根"上下行分色"的条: 蓝=上行, 青=下行, 灰=剩余。
  // 归一化基准取"最忙节点的合计流量", 所以蓝+青正好等于该节点占最忙节点的比例 (不虚高)。
  const peak = Math.max(1, ...rows.map((n) => (n.traffic.uplink || 0) + (n.traffic.downlink || 0)));
  const bars = $("#tr-bars");
  if (bars) {
    bars.innerHTML = rows
      .map((n) => {
        const u = n.traffic.uplink || 0, d = n.traffic.downlink || 0;
        const sum = u + d;
        const share = Math.round((sum / (Number(traffic.total) || 1)) * 100);
        const w = (v) => (v > 0 ? Math.max(1.5, Math.round((v / peak) * 1000) / 10) : 0);
        return `<div class="trow">
          <span class="nm">${esc(n.name)}</span>
          <span class="val">↑${fmtBytes(u)} ↓${fmtBytes(d)} · ${share}%</span>
          <span class="rail" title="上行 ${fmtBytes(u)} / 下行 ${fmtBytes(d)}">
            <i class="up" data-w="${w(u)}"></i><i class="dn" data-w="${w(d)}"></i>
          </span>
        </div>`;
      })
      .join("");
    applyWidths(bars);   // 双轨条的宽度走 CSSOM (见 lib/dom.js)
  }
  sampleRate();
}

/* 采样一次累计流量 → 画实时速率曲线 (落 localStorage, 跨刷新保留, 见 state.js) */
function sampleRate() {
  const t = S.dash && S.dash.traffic;
  if (!t || t.available === false) return;
  const now = Date.now();
  const total = Math.max(0, Number(t.total) || 0);
  const last = rateHist[rateHist.length - 1];
  if (last && total < last.total) rateHist.length = 0;        // Xray 重启, 计数器归零
  const tail = rateHist[rateHist.length - 1];
  const sample = { t: now, total, up: Math.max(0, Number(t.uplink) || 0), dn: Math.max(0, Number(t.downlink) || 0) };
  if (tail && now - tail.t < 12000) Object.assign(tail, sample);   // 12s 内的重复渲染只更新最新值
  else rateHist.push(sample);
  if (rateHist.length > RATE_HIST_MAX) rateHist.splice(0, rateHist.length - RATE_HIST_MAX);
  saveRateHist();
  renderRate();
}

function renderRate() {
  const nowEl = $("#rate-now"), hintEl = $("#rate-hint");
  const lineEl = $("#rate-line"), areaEl = $("#rate-area");
  if (!nowEl || !lineEl) return;
  const W = 320, H = 46, padTop = 4, base = H - 3;

  // 相邻两点的差值就是这一段的平均速率 (总 / 上 / 下各一条)
  const rates = [], ups = [], dns = [];
  for (let i = 1; i < rateHist.length; i += 1) {
    const a = rateHist[i - 1], b = rateHist[i];
    const dt = Math.max(1, (b.t - a.t) / 1000);
    rates.push(Math.max(0, (b.total - a.total) / dt));
    ups.push(Math.max(0, ((b.up || 0) - (a.up || 0)) / dt));
    dns.push(Math.max(0, ((b.dn || 0) - (a.dn || 0)) / dt));
  }
  if (!rates.length) {
    nowEl.textContent = "—";
    if (hintEl) hintEl.textContent = "采样中, 每 20s 一点 (保留最近 30 分钟)";
    // 一个采样点也画不出趋势 —— 宁可空着, 也不画一条假的平线
    lineEl.setAttribute("d", "");
    if (areaEl) areaEl.setAttribute("d", "");
    const cur = $("#rate-cursor"), head = $("#rate-head");
    // 用 inline style 而不是 opacity 属性: CSS 规则 (.spark .cursor{opacity:.6}) 会盖掉属性
    if (cur) cur.style.opacity = "0";
    if (head) head.style.opacity = "0";
    return;
  }
  const peak = Math.max(...rates, 1);
  // 只用过一个采样点时画成一条平线 (表示"当前就是这个速率"), 而不是一个看不见的点
  const series = rates.length === 1 ? [rates[0], rates[0]] : rates;
  const pts = series.map((v, i) => {
    const x = (i / (series.length - 1)) * W;
    return [x, base - (v / peak) * (base - padTop)];
  });
  const d = pts.map(([x, y], i) => `${i ? "L" : "M"}${x.toFixed(1)} ${y.toFixed(1)}`).join(" ");
  lineEl.setAttribute("d", d);
  if (areaEl) {
    areaEl.setAttribute("d", `M${pts[0][0].toFixed(1)} ${base} ${d.slice(1)} L${pts[pts.length - 1][0].toFixed(1)} ${H} L${pts[0][0].toFixed(1)} ${H} Z`);
  }
  const lastPt = pts[pts.length - 1];
  const cur = $("#rate-cursor"), head = $("#rate-head");
  if (cur) {
    cur.style.opacity = "0.6";
    cur.setAttribute("x1", lastPt[0].toFixed(1)); cur.setAttribute("x2", lastPt[0].toFixed(1));
    cur.setAttribute("y1", "0"); cur.setAttribute("y2", String(H));
  }
  if (head) {
    head.style.opacity = "1";
    head.setAttribute("cx", lastPt[0].toFixed(1)); head.setAttribute("cy", lastPt[1].toFixed(1));
  }
  nowEl.textContent = `↑${fmtBytes(ups[ups.length - 1])}/s · ↓${fmtBytes(dns[dns.length - 1])}/s`;
  if (hintEl) {
    hintEl.textContent = `${rateHist.length} 点 · 峰值合计 ${fmtBytes(peak)}/s`;
  }
}

const NETWORK_PRESETS = [
  {
    id: "balanced",
    title: "日常极速均衡",
    desc: "低延迟直连，XHTTP 自动协商 + XMUX 均衡连接池，适合日常浏览与 AI 对话。",
    tags: ["BBR 协商", "XMUX 均衡", "零额外开销"],
    settings: {
      hysteria_congestion: "negotiated",
      hysteria_obfs_enabled: false,
      xhttp_mode: "auto",
      xhttp_xmux: "balanced",
      xhttp_padding: false,
      mptcp: false,
    },
  },
  {
    id: "anti-qos",
    title: "晚高峰抗限速",
    desc: "开启 Hysteria 2 Salamander 混淆与服务端 BBR，叠加 XHTTP 随机包长填充对抗 QoS。",
    tags: ["Salamander", "BBR 标准", "随机填充"],
    settings: {
      hysteria_congestion: "standard",
      hysteria_obfs_enabled: true,
      xhttp_mode: "auto",
      xhttp_xmux: "balanced",
      xhttp_padding: true,
      mptcp: false,
    },
  },
  {
    id: "stealth",
    title: "高审查强穿透",
    desc: "XHTTP 分片上行 + 随机填充 + 混淆 + 保守拥塞，最大化弱网与严苛防火墙环境稳定性。",
    tags: ["packet-up", "100–1000B 填充", "强隐蔽"],
    settings: {
      hysteria_congestion: "conservative",
      hysteria_obfs_enabled: true,
      xhttp_mode: "packet-up",
      xhttp_xmux: "balanced",
      xhttp_padding: true,
      mptcp: false,
    },
  },
  {
    id: "multi-ha",
    title: "多线高可用",
    desc: "启用全栈 MPTCP 与 XHTTP 高吞吐池，多落地自动按最低延迟故障转移。",
    tags: ["MPTCP", "XMUX 高吞吐", "leastPing"],
    settings: {
      hysteria_congestion: "standard",
      xhttp_mode: "auto",
      xhttp_xmux: "aggressive",
      xhttp_padding: false,
      mptcp: true,
      chain_failover: "leastPing",
    },
  },
];

function presetMatches(d, preset) {
  const s = preset.settings;
  const curCong = d.hysteria_congestion || "negotiated";
  const curObfs = Boolean(d.hysteria_obfs && d.hysteria_obfs.enabled);
  const curMode = (d.xhttp && d.xhttp.mode) || "auto";
  const curXmux = (d.xhttp && d.xhttp.xmux) || "off";
  const curPad = Boolean(d.xhttp && d.xhttp.padding);
  const curMptcp = Boolean(d.mptcp);
  const curFo = (d.chain && d.chain.failover) || "off";
  if (s.hysteria_congestion !== undefined && s.hysteria_congestion !== curCong) return false;
  if (s.hysteria_obfs_enabled !== undefined && s.hysteria_obfs_enabled !== curObfs) return false;
  if (s.xhttp_mode !== undefined && s.xhttp_mode !== curMode) return false;
  if (s.xhttp_xmux !== undefined && s.xhttp_xmux !== curXmux) return false;
  if (s.xhttp_padding !== undefined && s.xhttp_padding !== curPad) return false;
  if (s.mptcp !== undefined && s.mptcp !== curMptcp) return false;
  if (s.chain_failover !== undefined && s.chain_failover !== curFo) return false;
  return true;
}

function applyNetworkPreset(preset) {
  if (!S.dash) return;
  const d = S.dash;
  const payload = {};
  const s = preset.settings;
  if (s.hysteria_congestion !== undefined && s.hysteria_congestion !== (d.hysteria_congestion || "negotiated")) {
    payload.hysteria_congestion = s.hysteria_congestion;
  }
  if (s.hysteria_obfs_enabled !== undefined && s.hysteria_obfs_enabled !== Boolean(d.hysteria_obfs && d.hysteria_obfs.enabled)) {
    payload.hysteria_obfs_enabled = s.hysteria_obfs_enabled;
  }
  if (s.xhttp_mode !== undefined && s.xhttp_mode !== ((d.xhttp && d.xhttp.mode) || "auto")) {
    payload.xhttp_mode = s.xhttp_mode;
  }
  if (s.xhttp_xmux !== undefined && s.xhttp_xmux !== ((d.xhttp && d.xhttp.xmux) || "off")) {
    payload.xhttp_xmux = s.xhttp_xmux;
  }
  if (s.xhttp_padding !== undefined && s.xhttp_padding !== Boolean(d.xhttp && d.xhttp.padding)) {
    payload.xhttp_padding = s.xhttp_padding;
  }
  if (s.mptcp !== undefined && s.mptcp !== Boolean(d.mptcp)) {
    payload.mptcp = s.mptcp;
  }
  if (s.chain_failover !== undefined && s.chain_failover !== ((d.chain && d.chain.failover) || "off")) {
    payload.chain_failover = s.chain_failover;
  }
  if (!Object.keys(payload).length) {
    toast(`当前已处于「${preset.title}」配置`);
    return;
  }
  payload.expected_revision = d.configuration_revision || "";
  payload.expected_settings_revision = d.settings_revision || "";
  payload.require_confirmation = true;
  payload.confirmation_timeout = 90;
  openConfirm({
    title: `应用「${preset.title}」场景预设`,
    okLabel: "应用并验证 (90s 保护)",
    html: `<p>${esc(preset.desc)}</p>
      <p>将自动调整：${esc(preset.tags.join(" · "))}。</p>
      <p>应用后请在顶部 90 秒倒计时内测试并点击「保留变更」，超时将自动回滚至原配置；客户端需刷新订阅以同步新参数。</p>`,
    onOk: () => commitAdvanced(payload),
  });
}

const PRESET_ICONS = {
  balanced: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M13 2 3 14h9l-1 8 10-12h-9l1-8z"/></svg>',
  "anti-qos": '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/></svg>',
  stealth: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M17.94 17.94A10.07 10.07 0 0 1 12 20c-7 0-11-8-11-8a18.45 18.45 0 0 1 5.06-5.94"/><path d="M9.9 4.24A9.12 9.12 0 0 1 12 4c7 0 11 8 11 8a18.5 18.5 0 0 1-2.16 3.19"/><line x1="1" y1="1" x2="23" y2="23"/></svg>',
  "multi-ha": '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="5" r="2.5"/><circle cx="5" cy="19" r="2.5"/><circle cx="19" cy="19" r="2.5"/><path d="M10.8 7.2 6.2 16.8M13.2 7.2l4.6 9.6M7.5 19h9"/></svg>',
};

function renderPresets(d) {
  const wrap = $("#adv-presets");
  if (!wrap) return;
  wrap.innerHTML = NETWORK_PRESETS.map((p) => {
    const active = presetMatches(d, p);
    return `<button type="button" class="preset-card${active ? " on" : ""}" data-preset="${escAttr(p.id)}" aria-pressed="${active ? "true" : "false"}">
      <div class="preset-top">
        <span class="preset-title-wrap"><span class="preset-ic">${PRESET_ICONS[p.id] || ""}</span><span class="preset-title">${esc(p.title)}</span></span>
        <span class="preset-badge">${active ? "✓ 当前生效" : "一键应用"}</span>
      </div>
      <p class="preset-desc">${esc(p.desc)}</p>
      <div class="preset-tags">${p.tags.map((t) => `<span class="preset-tag">${esc(t)}</span>`).join("")}</div>
    </button>`;
  }).join("");
  wrap.querySelectorAll("[data-preset]").forEach((btn) => {
    btn.onclick = () => {
      const preset = NETWORK_PRESETS.find((p) => p.id === btn.dataset.preset);
      if (preset) applyNetworkPreset(preset);
    };
  });
}

export function renderAdvanced(d) {
  renderPresets(d);
  $("#adv-sni").value = d.reality.server_name || "";
  $("#adv-masq").value = (d.hysteria_masquerade && d.hysteria_masquerade.url) || "";
  $("#adv-hy-congestion").value = d.hysteria_congestion || "negotiated";
  const hyObfs = $("#adv-hy-obfs");
  if (hyObfs && hyObfs.dataset.draft !== "1") {
    hyObfs.value = (d.hysteria_obfs && d.hysteria_obfs.enabled) ? "salamander" : "off";
  }
  const chainFo = $("#adv-chain-failover");
  if (chainFo && chainFo.dataset.draft !== "1") {
    chainFo.value = (d.chain && d.chain.failover) || "off";
  }
  const xMode = $("#adv-xhttp-mode");
  if (xMode && xMode.dataset.draft !== "1") {
    xMode.value = (d.xhttp && d.xhttp.mode) || "auto";
  }
  const xXmux = $("#adv-xhttp-xmux");
  if (xXmux && xXmux.dataset.draft !== "1") {
    xXmux.value = (d.xhttp && d.xhttp.xmux) || "off";
  }
  const xPad = $("#adv-xhttp-padding");
  if (xPad && xPad.dataset.draft !== "1") {
    xPad.checked = Boolean(d.xhttp && d.xhttp.padding);
  }
  const mptcpEl = $("#adv-mptcp");
  if (mptcpEl && mptcpEl.dataset.draft !== "1") {
    mptcpEl.value = d.mptcp ? "on" : "off";
  }
  const aiEl = $("#adv-ai-core");
  if (aiEl && aiEl.dataset.draft !== "1") {
    aiEl.value = (d.ai && d.ai.enabled) ? "on" : "off";
  }
  // 端口这一格只在"节点集合变了"时重建 DOM: 每 20s 整块重画会把正在输入的数字
  // 连同光标一起冲掉 (草稿保护能救回值, 但没必要每次都重画)
  const portNodes = d.nodes.filter((n) => n.editable_port);
  const grid = $("#port-grid");
  const signature = portNodes.map((n) => `${n.id}`).join(",");
  if (grid.dataset.signature !== signature) {
    grid.dataset.signature = signature;
    grid.innerHTML = portNodes
      .map(
        (n) => `<div class="field">
        <label>${esc(n.name)}</label>
        <input class="mono" data-port-node="${escAttr(n.id)}" inputmode="numeric">
      </div>`
      )
      .join("");
  }
  portNodes.forEach((n) => {
    const input = grid.querySelector(`[data-port-node="${n.id}"]`);
    if (input && input.value !== String(n.port) && input.dataset.draft !== "1") input.value = n.port;
  });
  const hop = $("#adv-hopping");
  if (hop) {
    hop.checked = !!d.hysteria_hopping;
    hop.onchange = () =>
      applyAction("POST", "/api/hysteria/hopping", undefined, null);
    const ports = (d.hysteria_ports || []).join(" / ");
    $("#adv-hopping-note").textContent = d.hysteria_hopping
      ? `${ports} · 同时监听 3 个 UDP 端口, 封锁单个端口不影响使用 (仅 Linux 生效)`
      : "关闭后只监听主端口 (同一端口被反复封锁时再打开)";
  }
  $("#btn-save-adv").onclick = saveAdvanced;
  const autoDestBtn = $("#btn-reality-auto-dest");
  if (autoDestBtn) autoDestBtn.onclick = autoRealityDest;
  renderRouting(d);
  renderGeo(d);
}

let templateDraft = null;
let templateSaving = false;

/* 自定义规则的保存模型统一 (P5): 从 renderRouting 闭包提升为模块级 ——
 * btnTest.onclick 的一次性绑定也要用同一份脏判定, 两处闭包共享。
 * 「未保存」的唯一判据: 文本框内容规范化 (逐行 trim、忽略空行) 后与服务器
 * 已保存快照不一致即脏。dataset.dirty 只用于草稿保护 (:463 防重渲染覆盖),
 * 不作状态展示依据 —— 用户打了又删回原样时, 内容其实与已保存一致。 */
const CR_MAP_IDS = { "cr-direct": "direct", "cr-block": "block", "cr-ai": "ai", "cr-streaming": "streaming", "cr-landing": "landing", "cr-proxy": "proxy" };
let savedCustomRules = {};
let customRulesSaving = false;
let previewRows = [];

function readCustomRules() {
  return Object.fromEntries(Object.keys(CR_MAP_IDS).map((id) => [
    id.slice(3), $("#" + id).value.split("\n").map((line) => line.trim()).filter(Boolean),
  ]));
}

function customRulesDirty() {
  return Object.keys(CR_MAP_IDS).some((id) => {
    const el = $("#" + id);
    if (!el) return false;
    const typed = el.value.split("\n").map((line) => line.trim()).filter(Boolean).join("\n");
    return typed !== (savedCustomRules[CR_MAP_IDS[id]] || []).join("\n");
  });
}

/* 可感知的已保存/未保存状态: 卡头汇总 (#route-note, 随 updateTemplateState
 * 一起刷新) + 面板内状态行 (#cr-draft-state) + 「保存规则」按钮的可用性,
 * 三处都出自同一个 customRulesDirty(), 口径不会互相打架。 */
function refreshCustomRulesState() {
  const dirty = customRulesDirty();
  const state = $("#cr-draft-state");
  if (state) {
    state.textContent = dirty
      ? "● 有未保存的改动 —— 点「保存规则」后, 客户端更新配置时生效"
      : "改动均已保存";
    state.className = dirty ? "fs-sm mt-1 cr-dirty" : "fs-sm mt-1 muted";
  }
  const btnSave = $("#btn-save-custom-rules");
  if (btnSave) btnSave.disabled = !dirty || customRulesSaving;
}
let previewSequence = 0;
let previewRevision;

function invalidateRoutingPreview() {
  previewSequence += 1;
  previewRows = [];
  $("#btn-route-test").disabled = false;
  $("#route-test-result").classList.add("hidden");
  $("#route-preview-filter-bar")?.classList.add("hidden");
  $("#route-preview-status").textContent = "";
}

function renderRouting(d) {
  const r = d.routing || {};
  const templates = r.templates || [];
  const sel = $("#adv-template");
  if (!sel) return;
  if (!sel.options.length) {
    sel.innerHTML = templates.map((t) => `<option value="${escAttr(t.id)}">${esc(t.name)}</option>`).join("");
  }
  const saved = r.template || "smart";
  const revision = d.settings_revision;
  if (previewRevision && previewRevision !== revision) invalidateRoutingPreview();
  previewRevision = revision;
  const saveTemplate = $("#btn-save-template");
  sel.value = templateDraft?.value || saved;
  const updateTemplateState = () => {
    const label = (value) => templates.find((item) => item.id === value)?.name || value;
    const candidate = templates.find((item) => item.id === sel.value);
    $("#adv-template-desc").textContent = candidate?.desc || "";
    $("#route-note").textContent = `已保存：${label(saved)}` + (templateDraft ? " · 所选模板尚未保存" : "")
      + (customRulesDirty() ? " · 自定义规则尚未保存" : "");
    saveTemplate.disabled = !templateDraft || templateSaving;
    sel.disabled = templateSaving;
  };
  sel.onchange = () => {
    templateDraft = sel.value !== saved ? { value: sel.value, revision } : null;
    invalidateRoutingPreview();
    updateTemplateState();
  };
  saveTemplate.onclick = () => {
    if (!templateDraft || templateSaving) return;
    const draft = templateDraft;
    const label = templates.find((item) => item.id === draft.value)?.name || draft.value;
    openConfirm({
      title: `保存「${label}」到订阅？`,
      okLabel: "保存模板",
      html: "<p>更新订阅后，客户端需要重新获取并应用配置。指定了独立模板的设备或订阅链接继续使用自己的模板。</p>",
      onOk: async () => {
        templateSaving = true;
        updateTemplateState();
        try {
          const body = await api("/api/settings", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ template: draft.value, expected_settings_revision: draft.revision }),
          });
          templateDraft = null;
          invalidateRoutingPreview();
          await settleApply(body);
          toast("分流模板已保存，客户端重新获取并应用后生效");
        } catch (e) {
          if (e.status === 409) {
            templateDraft = null;
            invalidateRoutingPreview();
            await reloadDash(true);
          }
          toast("模板保存失败：" + e.message, { kind: "error" });
        } finally {
          templateSaving = false;
          renderRouting(S.dash || d);
        }
      },
    });
  };
  // 1. 填充并挂载自定义分流规则 (savedCustomRules 是脏判定的基线快照)
  const cr = r.custom_rules || {};
  savedCustomRules = cr;
  for (const [id, key] of Object.entries(CR_MAP_IDS)) {
    const el = $("#" + id);
    if (!el) continue;
    if (!el.dataset.dirty) el.value = (cr[key] || []).join("\n");
    el.oninput = () => {
      el.dataset.dirty = "1";
      invalidateRoutingPreview();
      refreshCustomRulesState();
      // 卡头汇总 (#route-note) 同步重算, 「自定义规则尚未保存」实时可见,
      // 不等下一次重渲染。updateTemplateState 只读 templateDraft/sel.value, 幂等。
      updateTemplateState();
    };
  }

  // 保存状态统一刷新: 模板汇总与自定义规则脏判定同源于当前服务器快照。
  updateTemplateState();
  refreshCustomRulesState();

  const btnToggleCr = $("#btn-toggle-custom-rules");
  const panelCr = $("#custom-rules-panel");
  if (btnToggleCr && panelCr && !btnToggleCr.dataset.bound) {
    btnToggleCr.dataset.bound = "1";
    btnToggleCr.onclick = () => {
      btnToggleCr.setAttribute("aria-expanded", String(!panelCr.classList.toggle("hidden")));
    };
  }

  const btnSaveCr = $("#btn-save-custom-rules");
  if (btnSaveCr && !btnSaveCr.dataset.bound) {
    btnSaveCr.dataset.bound = "1";
    btnSaveCr.onclick = async () => {
      if (customRulesSaving || !customRulesDirty()) return;
      const payload = { custom_rules: readCustomRules() };
      customRulesSaving = true;
      refreshCustomRulesState();
      let analysis;
      try {
        analysis = await api("/api/routing/analyze", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) });
      } catch (e) { toast("Rule analysis failed: " + e.message); return; }
      finally { customRulesSaving = false; refreshCustomRulesState(); }
      payload.custom_rules = analysis.rules;
      payload.expected_settings_revision = analysis.settings_revision;
      const labels = { duplicate: "目标重复", shadowed: "后者被完全覆盖", overlap: "部分重叠，交集按前者执行" };
      openConfirm({ title: "确认分流规则影响", okLabel: "保存到订阅",
        html: `<p>作用范围：订阅及路由器下次下载的配置；设备更新并应用后生效。</p>
          <p>优先级：拦截 → 落地 → AI → 流媒体 → 代理 → 直连。</p>
          <p>新增 ${analysis.changes.added} 条，移除 ${analysis.changes.removed} 条；关联 ${analysis.total_conflicts} 对规则。</p>
          ${analysis.conflicts.length ? `<ul>${analysis.conflicts.map((c) => `<li>${esc(labels[c.kind])}：${esc(c.earlier.group)} / ${esc(c.earlier.target)} → ${esc(c.later.group)} / ${esc(c.later.target)}</li>`).join("")}</ul>` : "<p>未发现自定义域名或 IP 网段间的重复、包含和重叠。</p>"}
          ${analysis.details_truncated ? "<p>关联较多，仅展示前 200 对。</p>" : ""}<p class="note">${esc(analysis.limits)}</p>`,
        onOk: async () => {
          customRulesSaving = true;
          refreshCustomRulesState();
          try {
            const response = await api("/api/settings", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) });
            S.dash = response;
            for (const id of Object.keys(CR_MAP_IDS)) { const el = $("#" + id); if (el) { delete el.dataset.dirty; delete el.dataset.draft; } }
            redrawDash(true);
            toast("自定义分流规则已保存，等待客户端更新并应用");
          } catch (e) { toast("保存失败: " + e.message); }
          finally { customRulesSaving = false; if (document.body.contains(btnSaveCr)) refreshCustomRulesState(); }
        },
      });
    };
  }

  const btnTest = $("#btn-route-test");
  const inpTest = $("#route-test-input");
  const scope = $("#route-test-scope");
  const resBox = $("#route-test-result");
  const status = $("#route-preview-status");
  const filterBar = $("#route-preview-filter-bar");
  const filterInput = $("#route-preview-filter");
  const filterCount = $("#route-preview-filter-count");
  if (!btnTest.dataset.bound) {
    btnTest.dataset.bound = "1";
    const describe = (item) => {
      const cls = `route-match-${item.action === "reject" ? "reject" : item.action === "direct" ? "direct" : "proxy"}`;
      return `<strong class="${cls}">${esc(item.group)}</strong>
        <span class="muted">${item.matched_rule === "final" ? "兜底策略" : `${esc(item.matched_rule)} · 第 ${esc(item.rule_index)} 条`}</span>
        ${item.certainty === "estimated" ? `<details><summary>有前序规则待验证</summary><p>${esc(item.unresolved_rules.join("、"))}</p></details>` : ""}`;
    };
    /* 预览结果筛选 (P5): 按目标 / 策略组 / 命中规则 / 动作搜索。
     * compareLabel 与 candidateLabel 由最近一次预览设置 (有无模板或规则草稿
     * 时两列含义不同); renderPreviewRows 同时被新结果与筛选框输入驱动。 */
    let compareLabel = false;
    let candidateLabel = "预览结果";
    const rowSearchText = (row) => {
      const parts = [row.target];
      for (const side of [row.current, row.candidate]) {
        if (side) parts.push(side.group, side.matched_rule, side.action, ...(side.unresolved_rules || []));
      }
      return parts.filter(Boolean).join(" ").toLowerCase();
    };
    const renderPreviewRows = () => {
      const query = (filterInput?.value || "").trim().toLowerCase();
      const rows = query ? previewRows.filter((row) => rowSearchText(row).includes(query)) : previewRows;
      resBox.innerHTML = rows.length
        ? rows.map((row) => `<div class="routing-preview-row"><strong>${esc(row.target)}</strong>
          ${row.error ? `<p>${esc(row.error)}</p>` : `<div class="routing-preview-outcomes">
            <div><span class="muted">${compareLabel ? "已保存" : "预览结果"}</span>${describe(row.current)}</div>
            ${compareLabel ? `<div><span class="muted">${candidateLabel}</span>${describe(row.candidate)}</div>` : ""}
          </div>`}</div>`).join("")
        : `<p class="muted">${query ? "没有符合筛选的结果，清空筛选词试试。" : "没有预览结果。"}</p>`;
      if (filterCount) filterCount.textContent = previewRows.length ? `显示 ${rows.length} / ${previewRows.length} 条` : "";
    };
    filterInput?.addEventListener("input", renderPreviewRows);
    btnTest.onclick = async () => {
      const targets = inpTest.value.split(/\r?\n/).map((value) => value.trim()).filter(Boolean);
      invalidateRoutingPreview();
      if (!targets.length || targets.length > 12 || targets.some((target) => target.length > 253)) {
        status.textContent = "请输入 1–12 个域名或 IP，每行一个，每个最多 253 个字符。";
        return;
      }
      const id = previewSequence;
      status.textContent = "正在生成规则预览…";
      btnTest.disabled = true;
      try {
        const payload = { scope: scope.value, tpl: sel.value, targets };
        if (customRulesDirty()) payload.custom_rules = readCustomRules();
        const result = await api("/api/routing/preview", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
        });
        if (id !== previewSequence) return;
        const templateChanged = result.current !== result.candidate;
        compareLabel = result.rules_changed;
        candidateLabel = result.rules_changed ? (templateChanged ? "所选模板与规则草稿" : "规则草稿") : "所选模板";
        previewRows = result.rows;
        if (filterInput) filterInput.value = "";
        filterBar?.classList.remove("hidden");
        renderPreviewRows();
        resBox.classList.remove("hidden");
        status.textContent = `已检查 ${result.rows.length} 个目标。预览显示配置里的策略组，实际出口取决于设备当前配置和选组。`;
      } catch (e) {
        if (id === previewSequence) status.textContent = "预览失败：" + e.message;
      } finally {
        if (id === previewSequence) btnTest.disabled = false;
      }
    };
    inpTest.addEventListener("input", invalidateRoutingPreview);
    scope.addEventListener("change", invalidateRoutingPreview);
    inpTest.addEventListener("keydown", (event) => {
      if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) {
        event.preventDefault();
        btnTest.click();
      }
    });
  }

}

/* ---------------- GeoIP 数据版本 ----------------
 * 用户的问题: "数据到底更新成功没有?" —— geoip.dat / geosite.dat 里**没有版本
 * 字符串**, 只有体积和修改时间, 而一天一版的日常更新在体积上完全看不出来。
 * 所以版本要从上游取: 数据集构建日期 + 提交 sha 是"哪天的数据", 每个文件的
 * sha256 前缀是"内容指纹" (更新前后对一眼就知道有没有换过), up_to_date 是后端
 * 拿仓库发布的 .sha256sum 和本地文件比对后的结论。
 * 三态是刻意的: "已是最新" / "上游有新版本" / "未能核对" 是三件事, 不能合并成一句。 */
const GEO_CHECK_TTL = 12 * 3600;   // 12 小时内有结论就不再自动核对
let geoCheckInflight = false;

function geoVersionText(g) {
  const files = g.files || {};
  const installed = Object.keys(files).filter((n) => files[n] && files[n].exists);
  if (!installed.length) return "数据版本: 未安装 (点「下载 / 更新」获取)";
  const build = g.dataset_build
    ? `数据集 ${g.dataset_build}${g.dataset_sha ? " (" + g.dataset_sha + ")" : ""}`
    : "数据集日期未知";
  const prints = installed
    .map((n) => `${n} ${String(files[n].sha256 || "").slice(0, 8) || "—"}`)
    .join(" · ");
  let verdict = "尚未核对上游";
  if (g.up_to_date === true) verdict = "已是最新";
  else if (g.up_to_date === false) verdict = "⚠ 上游有新版本, 点「下载 / 更新」";
  else if (g.checked_at) verdict = "未能核对上游";
  return `数据版本: ${build} · ${prints} · ${verdict}`;
}

/** 打开面板时顺手核对一次 (超过 TTL 才做), 让版本信息不用手点也是新的。 */
function autoCheckGeo(g) {
  const files = g.files || {};
  const installed = Object.keys(files).some((n) => files[n] && files[n].exists);
  if (!installed || geoCheckInflight) return;
  const age = Math.floor(Date.now() / 1000) - (g.checked_at || 0);
  if (g.checked_at && age < GEO_CHECK_TTL) return;
  geoCheckInflight = true;
  api("/api/geodata/check")
    .then((res) => {
      if (res && res.geo && S.dash) {
        S.dash.geodata = res.geo;
        renderGeo(S.dash);           // 只重画这张卡, 不动整页
      }
    })
    .catch(() => {})                 // 核对失败不是错误: 卡片上照旧显示上次结论
    .finally(() => { geoCheckInflight = false; });
}

function renderGeo(d) {
  const g = d.geodata || {};
  const files = g.files || {};
  const ready = files["geoip.dat"]?.exists && files["geosite.dat"]?.exists;
  $("#geo-private").checked = g.block_private !== false;
  $("#geo-ads").checked = g.block_ads !== false;
  const trackingEl = $("#geo-tracking");
  if (trackingEl) {
    trackingEl.checked = g.block_tracking !== false;
    trackingEl.onchange = () =>
      save({ block_tracking: trackingEl.checked }, () => renderGeo(S.dash));
  }
  const malEl = $("#geo-malicious");
  if (malEl) {
    malEl.checked = g.block_malicious !== false;
    malEl.onchange = () =>
      save({ block_malicious: malEl.checked }, () => renderGeo(S.dash));
  }

  const allowEl = $("#geo-allowlist");
  if (allowEl && allowEl.dataset.draft !== "1" && document.activeElement !== allowEl) {
    allowEl.value = (g.ad_allowlist || []).join("\n");
  }

  const addPreset = (domain) => {
    if (!allowEl) return;
    const lines = allowEl.value.split("\n").map((s) => s.trim()).filter(Boolean);
    if (!lines.includes(domain)) {
      lines.push(domain);
      allowEl.value = lines.join("\n");
      allowEl.dataset.draft = "1";
      toast(`已填入白名单: ${domain}，请点击保存`);
    }
  };

  const pGoogle = $("#btn-preset-google");
  if (pGoogle) pGoogle.onclick = () => addPreset("googleadservices.com");
  const pApple = $("#btn-preset-apple");
  if (pApple) pApple.onclick = () => addPreset("metrics.apple.com");
  const pMs = $("#btn-preset-ms");
  if (pMs) pMs.onclick = () => addPreset("vortex.data.microsoft.com");
  const pRebate = $("#btn-preset-rebate");
  if (pRebate) pRebate.onclick = () => addPreset("alimama.com");

  const btnSaveAllow = $("#btn-save-allowlist");
  if (btnSaveAllow) {
    btnSaveAllow.onclick = async () => {
      const list = allowEl ? allowEl.value.split("\n").map((s) => s.trim()).filter(Boolean) : [];
      if (await save({ ad_allowlist: list }, () => renderGeo(S.dash))) {
        clearDraft("#geo-allowlist");
        allowEl.value = (S.dash.geodata?.ad_allowlist || []).join("\n");
      }
    };
  }
  let text;
  if (!ready) text = "Geo 数据未就绪 · 显式域名规则仍可用";
  else if (g.active) text = `${g.age_days >= 0 ? g.age_days + " 天前更新" : "已就绪"} · 服务器 Geo 规则已启用`;
  else text = g.enabled ? "服务器 Geo 规则已开启 · 当前数据不可用" : "数据已就绪 · 服务器 Geo 规则已停用";
  $("#geo-status").textContent = text;
  const versionEl = $("#geo-version");
  if (versionEl) versionEl.textContent = geoVersionText(g);
  autoCheckGeo(g);
  // 上次为什么没下下来 —— 以前只在 toast 里闪 2.4 秒, 用户回头再看就只剩
  // "数据未下载"这几个字, 完全不知道是镜像不可达还是校验没过
  const note = $("#geo-note");
  if (note) {
    const why = String(g.last_error || "");
    note.textContent = why ? `上次更新失败: ${why}` : "";
    note.classList.toggle("hidden", !why);
  }

  const save = async (payload, revert) => {
    try {
      await settleApply(
        await api("/api/settings", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
        })
      );
      toast("分流设置已应用");
      return true;
    } catch (e) {
      toast("设置失败: " + e.message);
      revert();
      return false;
    }
  };
  const geoToggle = $("#geo-enabled");
  geoToggle.checked = !!g.enabled;
  geoToggle.disabled = !ready && !g.enabled;
  geoToggle.onchange = () => save({ geodata_enabled: geoToggle.checked }, () => renderGeo(S.dash));
  $("#geo-private").onchange = () =>
    save({ block_private: $("#geo-private").checked }, () => renderGeo(S.dash));
  $("#geo-ads").onchange = () =>
    save({ block_ads: $("#geo-ads").checked }, () => renderGeo(S.dash));
  $("#btn-geo-update").onclick = async () => {
    const btn = $("#btn-geo-update");
    btn.disabled = true;
    btn.textContent = "下载中… (约 28 MB)";
    try {
      const res = await api("/api/geodata/update", { method: "POST" });
      S.dash = res;
      redrawDash(true);
      // 下载 + 校验 + 重新落地是后台任务 (真机上十几秒到几分钟), 这里等它跑完,
      // 期间顶部的进度条会显示"第几步 / 在做什么 / 已用多久"
      await awaitJob(res);
      const job = S.lastApplyJob;
      if (job && job.state === "running") {
        // 还没跑完 (慢线路), 不能报成功也不能报失败 —— 说清它还在后台跑
        toast("还在后台下载 GeoIP 数据, 顶部进度条会继续走; 完成后卡片会自己刷新");
      } else if (!res.ok || (job && (job.state === "failed" || job.error))) {
        const stepFail = job && (job.steps || []).find((s) => !s.ok);
        const why = (job && (job.error || (stepFail && stepFail.detail))) || res.detail || "";
        toast("更新失败: " + String(why).slice(0, 120));
      } else {
        toast("GeoIP 数据已更新并生效");
      }
      await reloadDash(true);   // 重新拉一次: 卡片要把数据状态 / 失败原因显示出来
    } catch (e) {
      if (e.dropped) {
        // 重启内核 (下载完要热重载) 会掐断"走本机链路访问面板"的浏览器 ——
        // 请求断了不等于更新失败, 数据很可能已经落好了。等连接回来再看真相。
        await reportDroppedChange(e);
      } else if (e.status === 409) {
        // 后台自动更新正在跑 (或上一次还没结束): 这不是"失败", 等一下再点就行
        toast("先等一下: " + e.message);
      } else {
        toast("更新失败: " + e.message);
      }
    }
    btn.disabled = false;
    btn.textContent = "下载 / 更新 GeoIP 数据";
  };

  const checkBtn = $("#btn-geo-check");
  if (checkBtn) checkBtn.onclick = async () => {
    checkBtn.disabled = true;
    checkBtn.textContent = "核对中…";
    try {
      const res = await api("/api/geodata/check");
      if (res && res.geo && S.dash) {
        S.dash.geodata = res.geo;
        renderGeo(S.dash);
      }
      if (res.up_to_date === true) toast("数据已是最新 (与上游校验值一致)");
      else if (res.up_to_date === false) toast("上游有新版本, 点「下载 / 更新」即可");
      else toast("未能核对上游: " + (res.detail || "镜像不可达"));
    } catch (e) {
      toast("核对失败: " + e.message);
    }
    const after = $("#btn-geo-check");
    if (after) {
      after.disabled = false;
      after.textContent = "检查数据版本";
    }
  };
}

async function saveAdvanced() {
  const congestion = $("#adv-hy-congestion");
  const ports = {};
  document.querySelectorAll("[data-port-node]").forEach((el) => {
    const value = parseInt(el.value, 10);
    const nodeId = el.dataset.portNode;
    const current = (S.dash.nodes.find((n) => n.id === nodeId) || {}).port;
    if (!Number.isNaN(value) && value !== current) ports[nodeId] = value;
  });
  const payload = {};
  const sni = $("#adv-sni").value.trim();
  const masquerade = $("#adv-masq").value.trim();
  if (sni !== S.dash.reality.server_name) payload.reality_sni = sni;
  if (masquerade !== (S.dash.hysteria_masquerade?.url || "")) payload.masquerade_url = masquerade;
  if (congestion.value !== (S.dash.hysteria_congestion || "negotiated")) {
    payload.hysteria_congestion = congestion.value;
  }
  const hyObfs = $("#adv-hy-obfs");
  const curObfs = Boolean(S.dash.hysteria_obfs && S.dash.hysteria_obfs.enabled);
  if (hyObfs && (hyObfs.value === "salamander") !== curObfs) {
    payload.hysteria_obfs_enabled = hyObfs.value === "salamander";
  }
  const chainFo = $("#adv-chain-failover");
  const curFo = (S.dash.chain && S.dash.chain.failover) || "off";
  if (chainFo && chainFo.value !== curFo) {
    payload.chain_failover = chainFo.value;
  }
  const xMode = $("#adv-xhttp-mode");
  const curXMode = (S.dash.xhttp && S.dash.xhttp.mode) || "auto";
  if (xMode && xMode.value !== curXMode) {
    payload.xhttp_mode = xMode.value;
  }
  const xXmux = $("#adv-xhttp-xmux");
  const curXXmux = (S.dash.xhttp && S.dash.xhttp.xmux) || "off";
  if (xXmux && xXmux.value !== curXXmux) {
    payload.xhttp_xmux = xXmux.value;
  }
  const xPad = $("#adv-xhttp-padding");
  const curXPad = Boolean(S.dash.xhttp && S.dash.xhttp.padding);
  if (xPad && Boolean(xPad.checked) !== curXPad) {
    payload.xhttp_padding = Boolean(xPad.checked);
  }
  const mptcpEl = $("#adv-mptcp");
  const curMptcp = Boolean(S.dash.mptcp);
  if (mptcpEl && (mptcpEl.value === "on") !== curMptcp) {
    payload.mptcp = mptcpEl.value === "on";
  }
  const aiEl = $("#adv-ai-core");
  const curAi = Boolean(S.dash.ai && S.dash.ai.enabled);
  if (aiEl && (aiEl.value === "on") !== curAi) {
    payload.ai_core_enabled = aiEl.value === "on";
  }
  if (Object.keys(ports).length) payload.ports = ports;
  if (!Object.keys(payload).length) {
    toast("没有需要修改的内容");
    return;
  }
  payload.expected_revision = S.dash.configuration_revision || "";
  payload.expected_settings_revision = S.dash.settings_revision || "";
  payload.require_confirmation = true;
  payload.confirmation_timeout = 90;
  // 纯 AI 开关改动走后端 client_rules_only 早退 (panel.py): 不重新生成配置、不重载服务、
  // 没有超时回滚窗口 —— 确认框不能照抄服务端改动的承诺 (review S2: 界面不许撒谎)。
  const aiOnly = payload.ai_core_enabled !== undefined
    && !("reality_sni" in payload) && !("masquerade_url" in payload)
    && !("hysteria_congestion" in payload) && !("hysteria_obfs_enabled" in payload)
    && !("chain_failover" in payload) && !("xhttp_mode" in payload)
    && !("xhttp_xmux" in payload) && !("xhttp_padding" in payload)
    && !("mptcp" in payload) && !("ports" in payload);
  openConfirm({ title: "确认服务器配置变更", okLabel: "应用并验证",
    html: `${aiOnly ? "" : "<p>将重新生成并校验服务器配置，必要时重载服务，可能短暂中断代理连接。</p>"}
      <p>${payload.ports ? `端口调整：${Object.entries(payload.ports).map(([key, value]) => `${esc(key)} → ${esc(value)}`).join("；")}` : "未调整节点端口。"}</p>
      ${payload.hysteria_congestion ? `<p>Hysteria 2 拥塞控制将切换为「${esc(congestion.selectedOptions[0].textContent)}」。</p>` : ""}
      ${payload.hysteria_obfs_enabled !== undefined ? `<p>Hysteria 2 Salamander 混淆将${payload.hysteria_obfs_enabled ? "开启（客户端需刷新订阅）" : "关闭"}。</p>` : ""}
      ${payload.reality_sni && S.dash?.chain?.exit?.enabled ? `<p>本机已开启链式落地端，修改伪装 SNI 后需到各入口服务器重新配对。</p>` : ""}
      ${payload.chain_failover ? `<p>链式多落地策略将切换为「${esc(chainFo.selectedOptions[0].textContent)}」。</p>` : ""}
      ${payload.xhttp_mode ? `<p>XHTTP 传输模式将切换为「${esc(xMode.selectedOptions[0].textContent)}」。</p>` : ""}
      ${payload.xhttp_xmux ? `<p>XHTTP XMUX 连接池将切换为「${esc(xXmux.selectedOptions[0].textContent)}」。</p>` : ""}
      ${payload.xhttp_padding !== undefined ? `<p>XHTTP 随机填充将${payload.xhttp_padding ? "开启 (100–1000B)" : "关闭"}。</p>` : ""}
      ${payload.mptcp !== undefined ? `<p>多路径 TCP (MPTCP) 将${payload.mptcp ? "开启" : "关闭"}。</p>` : ""}
      ${payload.ai_core_enabled !== undefined ? `<p>AI 小核心（神经核心巡检）将${payload.ai_core_enabled ? "开启" : "关闭"}；只读巡检，不重载服务、不影响转发，巡检即刻生效。</p>` : ""}
      <p>${aiOnly ? "改动即刻生效，随时可以再次切换。" : "应用后请在 90 秒内测试并点击「保留变更」，超时自动回滚。"}${payload.ports || payload.hysteria_obfs_enabled !== undefined || payload.xhttp_mode || payload.xhttp_xmux || payload.xhttp_padding !== undefined || payload.mptcp !== undefined ? "客户端需要更新订阅才能使用新配置。" : ""}</p>`,
    onOk: () => commitAdvanced(payload),
  });
}

async function commitAdvanced(payload) {
  const btn = $("#btn-save-adv");
  btn.disabled = true;
  btn.textContent = "应用中…";
  try {
    const steps = await settleApply(
      await api("/api/settings", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      })
    );
    // 提交成功 → 解除草稿保护, 让服务器值 (含后端规范化, 如 SNI 转小写) 正常回灌
    clearDraft("#adv-sni, #adv-masq, #adv-hy-congestion, #adv-hy-obfs, #adv-chain-failover, #adv-xhttp-mode, #adv-xhttp-xmux, #adv-xhttp-padding, #adv-mptcp, #adv-ai-core, [data-port-node]");
    const failed = steps.filter((s) => !s.ok);
    toast(failed.length ? `已应用, 但 ${failed.length} 步告警: ${failed[0].name}`
                        : "临时设置已应用，请在顶部倒计时内确认保留");
  } catch (e) {
    toast("保存失败: " + e.message);
  }
  btn.disabled = false;
  btn.textContent = "保存并应用";
}

async function autoRealityDest() {
  const btn = $("#btn-reality-auto-dest");
  btn.disabled = true;
  btn.textContent = "测速优选中…";
  try {
    const res = await api("/api/reality/auto-dest", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: "{}",
    });
    if (res.ok) {
      toast(`已切换至最优伪装: ${res.server_name} (${res.dest})`);
      clearDraft("#adv-sni");
      $("#adv-sni").value = res.server_name;
      reloadDash(true);
    }
  } catch (e) {
    toast("优选失败: " + e.message);
  } finally {
    btn.disabled = false;
    btn.textContent = "✨ 智能寻优伪装 (Auto-Hunter)";
  }
}

export function renderSystem(d) {
  const c = d.cert;
  const certName = c.type === "letsencrypt" ? "Let's Encrypt" : c.type === "selfsigned" ? "自签名证书" : "无证书";
  const days = c.days_left;
  const barPct = days > 90 ? 100 : days > 30 ? Math.round((days / 90) * 100) : Math.round((days / 30) * 100);
  const barColor = days > 30 ? "var(--ok)" : days > 14 ? "var(--warn)" : "var(--err)";
  const sys = d.system;

  $("#sys-grid").innerHTML = `
    <div class="card">
      <div class="row-between">
        <span class="badge ${c.type === "letsencrypt" ? "vless" : "hysteria"}">TLS 证书</span>
        <button class="btn ghost small" id="btn-renew">${c.type === "letsencrypt" ? "续期" : "申请证书"}</button>
      </div>
      <div class="kv mt-3"><span class="k">类型</span><span>${certName}</span></div>
      <div class="kv"><span class="k">剩余有效期</span><span>${days} 天</span></div>
      <div class="bar"><i data-w="${barPct}" data-bg="${barColor}"></i></div>
      ${c.warning ? '<div class="note">⚠ 剩余 ≤7 天 — 请立即续期; 系统会在 ≤14 天时自动强制续期 (certbot.timer 兜底), 若仍到期请检查 80 端口与 DNS。</div>' : ""}
      ${c.type === "selfsigned" ? '<div class="note">自签证书: 客户端已带 allowInsecure, 不影响使用; 点「申请证书」可再试一次 Let\'s Encrypt (需域名已解析、80 端口可达)</div>' : ""}
    </div>
    <div class="card">
      <div id="core-versions"></div>
      ${d.wireguard ? `<div class="kv"><span class="k">WireGuard</span><span><span class="dot ${d.wireguard.enabled ? stateClass(sys.wireguard.state) : "other"}"></span> ${d.wireguard.enabled ? (STATE_TXT[sys.wireguard.state] || esc(sys.wireguard.state)) : "未启用"}</span></div>` : ""}
      <div class="kv"><span class="k">Nginx</span><span><span class="dot ${stateClass(sys.nginx.state)}"></span> ${STATE_TXT[sys.nginx.state] || esc(sys.nginx.state)}</span></div>
      <div class="kv"><span class="k">服务器</span><span>${esc(sys.server.os)} · ${esc(sys.server.arch)} · 在线 ${fmtUptime(sys.server.uptime_s)}</span></div>
      ${sys.server.tcp_cc ? `<div class="kv"><span class="k">内核调优</span><span>${esc(sys.server.tcp_cc.toUpperCase())}${sys.server.tcp_slow_start_after_idle === false && Number(sys.server.tcp_notsent_lowat || 0) > 0 ? " · 低延迟防膨胀已生效" : ""}</span></div>` : ""}
      <div class="kv"><span class="k">端口跳跃</span><span>${d.hysteria_hopping ? "已启用 (" + d.hysteria_ports.join(" / ") + ")" : "未启用"}</span></div>
      <div class="kv"><span class="k">面板版本</span><span>v${esc(sys.server.panel_version)}</span></div>
    </div>
    <div class="card">
      <div class="row-between">
        <span class="badge vless">备份 / 恢复</span>
      </div>
      <div class="note mt-3 mb-3">
        备份里含 Reality 私钥 / WireGuard 私钥与 PSK / 管理员密码哈希 / 订阅令牌 ——
        <b>拿到它等价于拿到这台服务器的 root</b>。导出时可以设一个口令加密 (AES-GCM),
        明文导出只建议在本机安全环境使用。
      </div>
      <div class="row">
        <button class="btn small" id="btn-backup">导出备份 (可选加密)</button>
        <button class="btn ghost small" id="btn-restore">从备份恢复</button>
        <a class="btn ghost small" href="/api/diagnose/bundle" download>导出诊断包</a>
        <input type="file" id="restore-file" class="hidden"
          accept="application/json,.json,.enc,.zpbackup,application/octet-stream">
      </div>
      <div class="note mt-2">恢复接受明文 JSON 与加密备份 (加密备份需要在确认框里填同一个口令)。
        恢复是覆盖操作: 密钥 / 管理员口令 / 订阅地址都会换成备份里的那一份。</div>
    </div>`;
  renderCorePanel(sys);
  applyWidths($("#sys-grid"));   // 证书有效期条的宽度与底色都走 CSSOM (见 lib/dom.js)
  const renewBtn = $("#btn-renew");
  if (renewBtn) renewBtn.onclick = async () => {
    const label = renewBtn.textContent;
    renewBtn.disabled = true; renewBtn.textContent = "续期中…（约 1 分钟）";
    try {
      const r = await api("/api/renew", { method: "POST" });
      const failed = (await awaitJob(r)).filter((s) => !s.ok);
      toast(
        r.ok
          ? failed.length ? `证书已更新, 但 ${failed.length} 步配置落地失败` : r.detail || "证书已更新"
          : r.detail
      );
      reloadDash(true);
    } catch (e) { toast("操作失败: " + e.message); }
    renewBtn.disabled = false; renewBtn.textContent = label;
  };

  // 备份 / 恢复
  //   - 备份: POST /api/backup (旧版是 GET 直接跳转下载)。导出前先弹确认: 说清"等价 root",
  //     并给一个可选口令 → encrypt=1 + X-ZP-Passphrase 头, 后端返回 AES-GCM 加密文件
  //     (恢复时用同一个口令)。
  //   - 恢复: 原文件直接上传 (明文 JSON / 加密包都行, 由后端自动识别; 加密包需要口令)。
  const backupBtn = $("#btn-backup");
  if (backupBtn) backupBtn.onclick = () => {
    openConfirm({
      title: "导出备份?",
      okLabel: "导出",
      html: `<div class="qr-sub">备份包含 <b>Reality 私钥 / WireGuard 私钥与 PSK / 管理员密码哈希 /
        订阅令牌 / 链式凭据</b> —— 拿到它等价于拿到这台服务器的 root。<br><br>
        建议设置一个口令加密导出 (AES-GCM); 口令不会被面板保存, 恢复时必须输入同一个。</div>
        <div class="field mt-3"><label for="backup-pass">加密口令 (留空 = 明文导出, 不推荐)</label>
          <input type="password" id="backup-pass" autocomplete="new-password"
            placeholder="留空则导出明文 JSON"></div>
        <div class="note">明文备份请只落在本机安全位置; 加密备份忘记口令将无法恢复。</div>`,
      onOk: () => downloadBackup(($("#backup-pass") || {}).value || ""),
    });
  };
  const restoreBtn = $("#btn-restore");
  const fileInput = $("#restore-file");
  if (restoreBtn && fileInput) {
    restoreBtn.onclick = () => fileInput.click();
    fileInput.onchange = () => {
      const file = fileInput.files && fileInput.files[0];
      fileInput.value = "";        // 立刻清掉: 同一个文件再选一次也要能再次触发 change
      if (!file) return;
      // 与升级确认、链式开关一致: 走自定义弹窗而不是浏览器原生 confirm ——
      // 原生弹窗长得像系统警告、有几行纯文本的容量, 也没法把"哪些东西会被替换"排版讲清。
      // 文件名来自用户的磁盘, 拼进 innerHTML 前必须转义。
      openConfirm({
        title: "用备份覆盖当前配置?",
        okLabel: "覆盖并恢复",
        html: `<div class="qr-sub">将用 <b>${esc(file.name)}</b> 覆盖当前配置:<br>
          节点开关 / 端口 / <b>密钥</b> / 管理员口令都会被备份里的内容替换。<br><br>
          恢复后会按备份重新生成全部配置并热重载; 订阅地址也会跟着变成备份里的那一个
          —— 客户端需要重新导入订阅。</div>
          <div class="field mt-3"><label for="restore-pass">备份口令 (明文备份留空)</label>
            <input type="password" id="restore-pass" autocomplete="current-password"
              placeholder="加密导出时设置的口令"></div>`,
        onOk: async () => {
          restoreBtn.disabled = true;
          restoreBtn.textContent = "恢复中…";
          try {
            const pass = ($("#restore-pass") || {}).value || "";
            const headers = { "Content-Type": "application/octet-stream" };
            if (pass) headers["X-ZP-Passphrase"] = pass;
            // 原文件按字节上传: 加密包不是 JSON (也读不成 text), 明文 JSON 由后端自己识别。
            const res = await fetch("/api/restore", {
              method: "POST",
              credentials: "same-origin",
              headers,
              body: await file.arrayBuffer(),
            });
            const body = await res.json().catch(() => null);
            if (!res.ok) throw new Error((body && body.error) || `HTTP ${res.status}`);
            S.dash = body;
            redrawDash(true);
            toast("备份已恢复, 配置已重新生成");
          } catch (e) {
            toast("恢复失败: " + e.message);
          }
          restoreBtn.disabled = false;
          restoreBtn.textContent = "从备份恢复";
        },
      });
    };
  }
}

/** 导出备份: POST /api/backup, 口令可选 (走请求头, 不留在 URL / 历史 / access log)。
 *
 *  旧实现是 `window.location.href = "/api/backup"` —— GET 有副作用、无法带口令, 而且
 *  "要不要加密"这类选择只能塞进 URL。现在改为 POST + blob 下载, 响应文件名由
 *  Content-Disposition 决定 (.json 明文 / .enc 加密)。 */
async function downloadBackup(passphrase) {
  const btn = $("#btn-backup");
  // 后端对加密口令有最小长度 (备份等价 root, 短口令等于没加密); 这里先挡一次,
  // 免得用户填一个 3 位口令、点导出才收到 400。
  if (passphrase && passphrase.length < 8) {
    toast("加密口令至少 8 个字符 —— 备份等价于 root 凭据, 口令太短等于没加密");
    return;
  }
  const label = btn ? btn.textContent : "";
  if (btn) { btn.disabled = true; btn.textContent = "导出中…"; }
  try {
    const headers = { "Content-Type": "application/json" };
    if (passphrase) headers["X-ZP-Passphrase"] = passphrase;
    // encrypt=1 同时放在 query 与 body: 后端两种读法都能识别, 前端不必猜实现细节。
    const res = await fetch("/api/backup" + (passphrase ? "?encrypt=1" : ""), {
      method: "POST",
      credentials: "same-origin",
      headers,
      body: JSON.stringify({ encrypt: passphrase ? 1 : 0 }),
    });
    if (!res.ok) {
      const body = await res.json().catch(() => null);
      throw new Error((body && body.error) || `HTTP ${res.status}`);
    }
    const blob = await res.blob();
    const cd = res.headers.get("content-disposition") || "";
    const m = /filename\*?=(?:UTF-8''|")?([^";]+)/i.exec(cd);
    let name = passphrase ? "zeroproxy-backup.enc" : "zeroproxy-backup.json";
    if (m) {
      const raw = m[1].replace(/"/g, "").trim();
      try {
        name = decodeURIComponent(raw);
      } catch (e) {
        name = raw;        // 非法百分号编码: 原样用服务器给的文件名, 不因此让下载失败
      }
    }
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = name;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 2000);
    toast(passphrase ? "已导出加密备份 (恢复时需要同一口令)" : "已导出明文备份 —— 请妥善保管");
  } catch (e) {
    toast("导出失败: " + e.message);
  }
  if (btn && document.body.contains(btn)) {
    btn.disabled = false;
    btn.textContent = label || "导出备份 (可选加密)";
  }
}
