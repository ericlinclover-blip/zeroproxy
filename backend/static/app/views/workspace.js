/** Workspaces keep existing forms mounted, so navigation never destroys drafts. */
import { $, esc, escAttr, copyText, toast } from "../lib/dom.js";
import { openDialog, closeDialog } from "../lib/dialog.js";
import { S } from "../lib/state.js";
import { withSubExit } from "./clients.js";

const WORKSPACES = {
  network: { title: "网络总览", description: "实时链路状态、节点启停、流量趋势与链式出口管理。", ids: ["network-summary", "first-device-card", "connection-field", "sec-nodes", "sec-traffic", "chain-intro"] },
  devices: { title: "设备与订阅", description: "路由器一键接入、多格式订阅导入与 WireGuard 密钥管理。", ids: ["sec-clients", "sec-subs", "sec-wireguard"] },
  routing: { title: "分流与传输", description: "智能场景预设、分流策略预览、广告防护与传输底层调优。", ids: ["sec-routing", "sec-adv"] },
  diagnostics: { title: "连接诊断", description: "服务健康、深度握手、端口可达与流媒体解锁检测。", ids: ["diag-card", "unlock-card", "ai-brain-card"] },
  maintenance: { title: "系统与维护", description: "TLS 证书、内核版本、备份恢复、安全设置与版本更新。", ids: ["sec-sys", "sec-tasks", "sec-panel", "sec-audit", "update-card"] },
};
let current = "network";
let initialized = false;
let activeCmdIndex = 0;

export function activateWorkspace(key, focus = false) {
  if (!WORKSPACES[key]) key = "network";
  const changed = current !== key;
  current = key;
  const group = WORKSPACES[key];
  Object.entries(WORKSPACES).forEach(([name, value]) => value.ids.forEach((id) => {
    const el = $("#" + id);
    if (!el) return;
    const hide = name !== key;
    el.classList.toggle("workspace-hidden", hide);
    if (!hide && changed) {
      el.classList.remove("ws-enter");
      void el.offsetWidth;
      el.classList.add("ws-enter");
    }
  }));
  const kpi = $(".kpi");
  if (kpi) {
    kpi.classList.toggle("workspace-hidden", key !== "network");
    if (key === "network" && changed) {
      kpi.classList.remove("ws-enter");
      void kpi.offsetWidth;
      kpi.classList.add("ws-enter");
    }
  }
  $("#smart-triage")?.classList.toggle("workspace-hidden", key !== "network");
  $("#first-device-reopen")?.classList.toggle("workspace-hidden", key !== "network");
  document.querySelectorAll("[data-workspace]").forEach((a) => {
    const on = a.dataset.workspace === key;
    a.classList.toggle("on", on);
    if (on) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current");
  });
  $("#workspace-title").textContent = group.title;
  $("#workspace-description").textContent = group.description;
  document.title = `ZeroProxy · ${{ network: "网络", devices: "设备", routing: "分流", diagnostics: "诊断", maintenance: "维护" }[key]}`;
  if (focus) $("#workspace-title").focus({ preventScroll: true });
  if (changed) document.dispatchEvent(new Event("zp:workspace-changed"));
}

export function revealWorkspaceFor(el) {
  const section = el?.closest(".main > section");
  if (!section) return;
  const key = Object.keys(WORKSPACES).find((key) => WORKSPACES[key].ids.includes(section.id));
  if (key && key !== current) activateWorkspace(key);
}

const QUICK_COMMANDS = [
  { id: "probe", name: "立即全节点测速", hint: "检测握手与延迟", keywords: "测速 probe latency speed ping", run: () => $("#btn-probe")?.click() },
  { id: "diag", name: "运行一键诊断", hint: "检查服务、证书与端口", keywords: "诊断 diagnose health check fix", run: () => $("#btn-diag")?.click() },
  {
    id: "copy-clash",
    name: "复制 Clash / Mihomo 订阅",
    hint: "复制到剪贴板",
    keywords: "复制 clash mihomo sub 订阅",
    run: () => {
      const url = withSubExit(S.dash?.subscription_formats?.clash || "");
      if (url) copyText(url); else toast("暂无 Clash 订阅链接");
    },
  },
  {
    id: "copy-singbox",
    name: "复制 sing-box 订阅",
    hint: "复制到剪贴板",
    keywords: "复制 singbox sing-box sub 订阅",
    run: () => {
      const url = withSubExit(S.dash?.subscription_formats?.singbox || "");
      if (url) copyText(url); else toast("暂无 sing-box 订阅链接");
    },
  },
  {
    id: "copy-base64",
    name: "复制 Base64 通用订阅",
    hint: "Shadowrocket / v2rayN",
    keywords: "复制 base64 shadowrocket v2ray sub 订阅",
    run: () => {
      const url = withSubExit(S.dash?.subscription_formats?.base64 || "");
      if (url) copyText(url); else toast("暂无 Base64 订阅链接");
    },
  },
  { id: "theme", name: "切换深色 / 浅色外观", hint: "即时切换主题", keywords: "深色 浅色 主题 theme dark light mode", run: () => $("#themeBtn")?.click() },
  { id: "lang", name: "切换中 / 英文界面", hint: "即时切换面板语言", keywords: "语言 language 英文 中文 english chinese 切换", run: () => $("#langBtn")?.click() },
  { id: "apply", name: "重新应用服务器配置", hint: "生成并热重载内核", keywords: "应用 apply reload config 重载", run: () => $("#btn-apply")?.click() },
  { id: "update", name: "检查程序更新", hint: "检查最新 Release", keywords: "更新 update version upgrade 升级", run: () => $("#btn-update")?.click() },
  {
    id: "auto-dest",
    name: "智能寻优 Reality 伪装目标",
    hint: "Auto-Hunter 自动探测",
    keywords: "寻优 reality sni auto hunter 伪装",
    run: () => {
      activateWorkspace("routing");
      $("#sec-adv")?.scrollIntoView({ behavior: "auto", block: "start" });
      $("#btn-reality-auto-dest")?.click();
    },
  },
];

export function initWorkspace() {
  if (initialized) return;
  initialized = true;
  const target = document.getElementById(location.hash.slice(1));
  activateWorkspace("network");
  if (target) revealWorkspaceFor(target);
  // Event delegation also covers anchors emitted by the existing renderers.
  document.addEventListener("click", (event) => {
    const a = event.target.closest('a[href^="#"]');
    if (!a || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey || event.button !== 0) return;
    const target = document.getElementById(a.hash.slice(1));
    if (!target || !target.closest(".main")) return;
    event.preventDefault();
    revealWorkspaceFor(target);
    if (a.dataset.workspace) {
      activateWorkspace(a.dataset.workspace, true);
      window.scrollTo({ top: 0, behavior: "auto" });
    } else {
      target.scrollIntoView({ behavior: "auto", block: "start" });
      const heading = target.querySelector("h2");
      if (heading) { heading.tabIndex = -1; heading.focus({ preventScroll: true }); }
    }
    history.replaceState(null, "", a.hash);
  });
  window.addEventListener("hashchange", () => {
    const target = document.getElementById(location.hash.slice(1));
    if (target) { revealWorkspaceFor(target); target.scrollIntoView({ block: "start" }); }
  });
  document.addEventListener("zp:reveal-section", (event) => revealWorkspaceFor(event.detail));
  $("#btn-find").onclick = () => {
    $("#find-input").value = "";
    activeCmdIndex = 0;
    renderFind();
    openDialog("#find-mask");
    $("#find-input").focus();
  };
  $("#find-close").onclick = () => closeDialog("#find-mask");
  $("#find-input").oninput = () => { activeCmdIndex = 0; renderFind(); };
  $("#find-input").addEventListener("keydown", (event) => {
    const items = [...$("#find-results").querySelectorAll("button.cmd-item, a")];
    if (!items.length) return;
    if (event.key === "ArrowDown") {
      event.preventDefault();
      activeCmdIndex = (activeCmdIndex + 1) % items.length;
      syncActiveCmd(items);
    } else if (event.key === "ArrowUp") {
      event.preventDefault();
      activeCmdIndex = (activeCmdIndex - 1 + items.length) % items.length;
      syncActiveCmd(items);
    } else if (event.key === "Enter") {
      event.preventDefault();
      const targetItem = items[activeCmdIndex] || items[0];
      if (targetItem) targetItem.click();
    }
  });
  document.addEventListener("keydown", (event) => {
    if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k" && !$("#view-dash").classList.contains("hidden") && !document.querySelector("dialog[open]")) {
      event.preventDefault(); $("#btn-find").click();
    }
  });
}

function syncActiveCmd(items) {
  items.forEach((el, idx) => {
    const on = idx === activeCmdIndex;
    el.classList.toggle("is-active", on);
    if (on) el.scrollIntoView({ block: "nearest" });
  });
}

function renderFind() {
  const q = $("#find-input").value.trim().toLowerCase();
  const cmdHits = QUICK_COMMANDS.filter((c) =>
    !q || c.name.toLowerCase().includes(q) || c.hint.toLowerCase().includes(q) || c.keywords.toLowerCase().includes(q)
  );
  const navEntries = [
    ["connection-field", "网络 · 连接路径"], ["sec-nodes", "节点 · 分享与启停"],
    ["chain-intro", "链式代理 · 落地与默认出口"], ["sec-clients", "设备 · 路由器、手机、电脑"],
    ["sec-subs", "订阅 · Clash / sing-box"], ["sec-wireguard", "WireGuard / AWG"],
    ["sec-traffic", "流量统计"], ["sec-routing", "分流 · 模板、规则预览与防护"], ["sec-adv", "传输与智能预设 · 端口 / XHTTP / MPTCP"],
    ["diag-card", "一键诊断与修复"], ["unlock-card", "目标服务端点检查"],
    ["sec-sys", "系统 · 证书与备份恢复"], ["sec-tasks", "配置版本 · 任务记录 · 失败详情"], ["sec-panel", "面板设置 · 2FA / 会话 / 域名"],
    ["sec-audit", "操作记录"], ["update-card", "程序更新"],
    ...(S.dash?.nodes || []).map((n) => ["sec-nodes", `节点 · ${n.name}`]),
    ...((S.dash?.chain || {}).entries || []).map((e) => ["chain-intro", `落地 · ${e.label || e.host}`]),
  ];
  const navHits = navEntries.filter(([, name]) => !q || String(name).toLowerCase().includes(q));

  const chunks = [];
  if (cmdHits.length) {
    chunks.push('<div class="cmd-group">快捷指令 / ACTIONS</div>');
    chunks.push(
      cmdHits
        .map((c) => `<button type="button" class="cmd-item" data-cmd="${escAttr(c.id)}"><span class="cmd-label"><span class="cmd-kind">RUN</span>${esc(c.name)}</span><span class="cmd-meta">${esc(c.hint)}</span></button>`)
        .join("")
    );
  }
  if (navHits.length) {
    chunks.push('<div class="cmd-group">跳转导航 / NAVIGATE</div>');
    chunks.push(
      navHits
        .map(([id, name]) => `<a href="#${escAttr(id)}"><span class="cmd-label">${esc(name)}</span><span class="cmd-meta" aria-hidden="true">↗</span></a>`)
        .join("")
    );
  }

  const box = $("#find-results");
  box.innerHTML = chunks.length ? chunks.join("") : '<p class="muted">没有找到匹配项，试试“测速”、“Clash”、“WireGuard”或“分流”。</p>';
  box.querySelectorAll("a").forEach((a) => a.addEventListener("click", () => closeDialog("#find-mask")));
  box.querySelectorAll("button.cmd-item").forEach((btn) =>
    btn.addEventListener("click", () => {
      const cmd = QUICK_COMMANDS.find((c) => c.id === btn.dataset.cmd);
      closeDialog("#find-mask");
      if (cmd) cmd.run();
    })
  );
  const items = [...box.querySelectorAll("button.cmd-item, a")];
  if (items.length) {
    activeCmdIndex = Math.min(activeCmdIndex, items.length - 1);
    syncActiveCmd(items);
  }
}
