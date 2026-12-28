/** 仪表盘: 拉取 / 重画 / 侧栏滚动高亮, 以及"装配"那一步。
 *
 *  改动:
 *    1) 使用后端 fingerprint 做智能轮询间隔
 *    2) 渲染用 rAF 批次合并
 */
import { $, esc, toast, copyText, show } from "../lib/dom.js";
import { api, sleep, sessionState, markDisconnected } from "../lib/api.js";
import { readToken, rememberToken } from "../lib/bootstrap.js";
import { snapshotDraftInputs, restoreDraftInputs } from "../lib/drafts.js";
import { openQr, openConfirm, renderSubLink, SUB_FMT_LABEL } from "../lib/dialog.js";
import { S, setDashRenderers, pollInterval, redrawDash } from "../lib/state.js";
import { resumeApplyJobs, renderTaskHistory } from "../lib/jobs.js";
import { renderChangePanel } from "./change.js";
import { initWorkspace } from "./workspace.js";
import { renderAudit } from "./audit.js";
import { renderNodes, renderKpis, renderDashboardBanner, runProbe } from "./status.js";
import { renderTraffic, renderAdvanced, renderSystem } from "./traffic.js";
import { renderChain } from "./chain.js";
import { renderClients, currentSubExit, withSubExit, withSubExitDeep } from "./clients.js";
import { renderWireguard } from "./wireguard.js";
import { loadUpdate, renderUpdate } from "./update.js";
import { renderCachedDiag, renderAiShadow } from "./diag.js";
import { renderPanel } from "./panel.js";
import { renderTriage } from "./triage.js";

/* ---------------- 仪表盘 ---------------- */
let loading = false;
function scheduleDash(interval) {
  clearTimeout(S.refreshTimer);
  S.refreshTimer = setTimeout(() => {
    if (!S.dash) return;
    if (S.opBusy || S.applyJobId) { scheduleDash(1000); return; }
    loadDash(true);
  }, document.hidden ? Math.max(interval, 60000) : interval);
}

export async function loadDash(quiet) {
  if (loading) return;
  loading = true;
  clearTimeout(S.refreshTimer);
  const epoch = S.dashEpoch;
  try {
    const body = await api("/api/dashboard");
    // A response begun before a write cannot replace its newer result or drafts.
    if (epoch !== S.dashEpoch) { scheduleDash(1000); return; }
    S.dash = body;
    renderDash(quiet);
    show("view-dash");
    resumeApplyJobs(S.dash.recent_jobs);
  } catch (e) {
    if (!e.dropped && e.status === 401) {
      show("view-login");
      return;
    }
    markDisconnected();
    if (!quiet) toast("连接中断, 正在重连…");
    const alive = await sessionState();
    if (alive === false) { show("view-login"); return; }
    setTimeout(() => { if (S.dash && !S.opBusy) loadDash(true); else if (!S.dash) boot(); }, 1200);
    return;
  } finally {
    loading = false;
  }
  clearTimeout(S.refreshTimer);
  // 智能轮询: 操作期间 10s, 正常 20s, 连续无变化 60s
  const fp = S.dash && S.dash.fingerprint;
  const interval = pollInterval(fp, S.opBusy > 0 || S.applyJobId);
  scheduleDash(interval);
  if (!S.probeRan) { S.probeRan = true; runProbe(false); }
}

export function renderDash(quiet) {
  if (!S.dash) return;
  revealBlocks();
  const drafts = snapshotDraftInputs();
  $("#dash-domain").textContent = S.dash.domain;
  $("#dash-sub").textContent = `面板 ${S.dash.panel_url} · 管理用户 ${S.dash.admin_user}`;
  const sideDomain = $("#side-domain");
  if (sideDomain) sideDomain.textContent = S.dash.domain || "—";
  const sideKernel = $("#side-kernel");
  if (sideKernel) {
    const srv = S.dash.system?.server || {};
    const cc = srv.tcp_cc ? srv.tcp_cc.toUpperCase() : "";
    sideKernel.textContent = [cc || srv.os || "ZeroProxy", srv.arch || ""].filter(Boolean).join(" · ");
  }
  const sideVer = $("#side-ver-pill");
  if (sideVer && S.dash.system?.server?.panel_version) {
    sideVer.textContent = `v${S.dash.system.server.panel_version}`;
  }

  const exitSel = $("#sub-exit-mode");
  if (exitSel) {
    exitSel.value = currentSubExit();
    exitSel.onchange = () => {
      try { localStorage.setItem("zp-sub-exit", exitSel.value); } catch {}
      redrawDash(true);
    };
  }
  ["base64", "clash", "singbox"].forEach((fmt) => {
    renderSubLink($("#sub-" + fmt), withSubExit(S.dash.subscription_formats[fmt]));
  });
  renderSubLink($("#sub-singbox-mobile"), withSubExit(S.dash.subscription_formats.singbox_android || S.dash.subscription_formats.singbox));
  const rotateBtn = $("#btn-devices-sub-rotate");
  if (rotateBtn) rotateBtn.onclick = () => rotateSubscriptionFromDevices();

  renderNodes();
  document.querySelectorAll("[data-copy-fmt]").forEach((el) =>
    (el.onclick = () => copyText(withSubExit(S.dash.subscription_formats[el.dataset.copyFmt])))
  );
  document.querySelectorAll("[data-import-app]").forEach((el) =>
    (el.onclick = () => {
      const app = el.dataset.importApp;
      const links = S.dash.deep_links || {};
      const url = withSubExitDeep(links[app]);
      if (!url) {
        toast("未生成该客户端的导入链接");
        return;
      }
      toast(`正在唤起 ${app} 客户端…`);
      window.location.href = url;
    })
  );
  document.querySelectorAll("[data-qr-fmt]").forEach((el) =>
    (el.onclick = () => {
      const fmtKey = el.dataset.qrFmt;
      const isMobileSb = fmtKey === "singbox_android" || fmtKey === "singbox_ios";
      const fmt = isMobileSb ? "singbox" : fmtKey;
      const client = fmtKey === "singbox_android" ? "android" : fmtKey === "singbox_ios" ? "ios" : "";
      const params = new URLSearchParams({ format: fmt });
      if (client) params.set("client", client);
      if (currentSubExit()) params.set("exit", currentSubExit());
      const q = params.toString();
      openQr({
        title: "订阅二维码",
        sub: `${SUB_FMT_LABEL[fmt] || fmt}${client ? " 手机端" : ""} 订阅 · 手机 App 扫码导入`,
        link: withSubExit(S.dash.subscription_formats[fmtKey] || S.dash.subscription_formats[fmt]),
        svg: `/api/subscription/qr?img=svg&${q}`,
        png: `/api/subscription/qr?size=8&${q}`,
        file: `zeroproxy-sub-${fmtKey}.png`,
      });
    })
  );

  const visible = (id) => !quiet || !$("#" + id)?.classList.contains("workspace-hidden");
  if (visible("sec-traffic")) renderTraffic(S.dash.traffic);
  if (visible("sec-adv")) renderAdvanced(S.dash);
  if (visible("chain-intro")) renderChain(S.dash);
  if (visible("sec-clients")) renderClients(S.dash);
  if (visible("sec-wireguard")) renderWireguard(S.dash);
  if (visible("sec-sys")) renderSystem(S.dash);
  if (visible("sec-panel")) renderPanel(S.dash);
  if (visible("sec-audit")) renderAudit(S.dash.audit, S.dash.audit_facets, S.dash.audit_stats, S.dash.audit_more);
  if (visible("diag-card") || visible("ai-brain-card")) renderAiShadow(true);
  renderKpis();
  renderDashboardBanner();
  renderTriage();
  renderFirstDeviceCard();
  renderNetworkSummary();
  renderChangePanel();
  renderTaskHistory(S.dash.recent_jobs, S.dash.runtime);
  if (!S.updateInfo) loadUpdate(false);
  else renderUpdate();
  // 诊断卡不再盲清空: 用后端缓存的上次结果回填 (P4), 无缓存时给引导文案。
  if (!quiet) renderCachedDiag();
  restoreDraftInputs(drafts);
}

const FIRST_DEVICE_DISMISS_KEY = "zp-first-device-dismissed";

export function renderFirstDeviceCard() {
  const card = $("#first-device-card");
  const reopen = $("#first-device-reopen");
  if (!card || !S.dash) return;
  const ds = S.dash.devices || {};
  const hasDevices = (ds.count || 0) > 0 || (ds.items || []).length > 0;
  let dismissed = false;
  try { dismissed = localStorage.getItem(FIRST_DEVICE_DISMISS_KEY) === "1"; } catch {}

  if (hasDevices) {
    card.classList.add("hidden");
    if (reopen) reopen.classList.add("hidden");
    return;
  }
  if (dismissed) {
    card.classList.add("hidden");
    if (reopen) {
      reopen.classList.remove("hidden");
      const btnReopen = $("#btn-first-device-reopen");
      if (btnReopen) {
        btnReopen.onclick = () => {
          try { localStorage.removeItem(FIRST_DEVICE_DISMISS_KEY); } catch {}
          renderFirstDeviceCard();
        };
      }
    }
    return;
  }

  if (reopen) reopen.classList.add("hidden");
  card.classList.remove("hidden");

  const fmts = S.dash.subscription_formats || {};
  const phoneUrl = withSubExit(fmts.base64 || fmts.singbox || fmts.clash || "");
  const qrFmt = fmts.base64 ? "base64" : fmts.singbox ? "singbox" : "clash";
  const clashUrl = withSubExit(fmts.clash || fmts.singbox || fmts.base64 || "");
  const links = S.dash.deep_links || {};
  const desktopApp = links.clash ? "clash" : links.singbox ? "singbox" : links.shadowrocket ? "shadowrocket" : "";
  const desktopUrl = desktopApp ? withSubExitDeep(links[desktopApp]) : "";
  const activePair = (ds.pairing_sessions || []).find((p) => p.command && p.expires_at * 1000 > Date.now());

  card.innerHTML = `
    <div class="first-device-head">
      <div>
        <h2>连接第一台设备</h2>
        <span class="muted fs-xs">选一种方式，3 分钟内完成首次连通；接入路由器后本卡会自动收起。</span>
      </div>
      <button type="button" class="btn ghost small" id="btn-first-device-dismiss">我已连上，收起</button>
    </div>
    <div class="first-device-grid">
      <div class="first-device-tile">
        <div>
          <h3>① 手机扫码</h3>
          <p>打开 Shadowrocket、Stash、Clash Meta 或 sing-box，扫码直接导入订阅。</p>
        </div>
        <div class="first-device-actions">
          <button type="button" class="btn primary" id="fd-phone-qr">显示订阅二维码</button>
        </div>
      </div>
      <div class="first-device-tile">
        <div>
          <h3>② 电脑导入</h3>
          <p>复制订阅链接粘贴到客户端，或直接唤起本机已安装的代理软件。</p>
        </div>
        <div class="first-device-actions">
          <button type="button" class="btn primary" id="fd-desktop-copy">复制订阅链接</button>
          ${desktopUrl ? `<button type="button" class="btn ghost" id="fd-desktop-open">一键唤起客户端</button>` : ""}
        </div>
      </div>
      <div class="first-device-tile">
        <div>
          <h3>③ OpenWrt 全屋</h3>
          <p>在路由器 SSH 粘贴一行安装命令，家中手机、电脑、电视全部自动接管。</p>
        </div>
        <div class="first-device-actions">
          ${activePair ? `<button type="button" class="btn primary" id="fd-openwrt-copy">复制安装命令</button>` : `<a class="btn primary" href="#sec-clients" id="fd-openwrt-go">去生成安装命令 ↗</a>`}
        </div>
      </div>
    </div>`;

  const dismissBtn = $("#btn-first-device-dismiss");
  if (dismissBtn) {
    dismissBtn.onclick = () => {
      try { localStorage.setItem(FIRST_DEVICE_DISMISS_KEY, "1"); } catch {}
      renderFirstDeviceCard();
    };
  }
  const qrBtn = $("#fd-phone-qr");
  if (qrBtn) {
    qrBtn.onclick = () => {
      if (!phoneUrl) { toast("暂无可用订阅链接"); return; }
      const params = new URLSearchParams({ format: qrFmt });
      if (currentSubExit()) params.set("exit", currentSubExit());
      const q = params.toString();
      openQr({
        title: "订阅二维码",
        sub: `${SUB_FMT_LABEL[qrFmt] || qrFmt} 订阅 · 手机 App 扫码导入`,
        link: phoneUrl,
        svg: `/api/subscription/qr?img=svg&${q}`,
        png: `/api/subscription/qr?size=8&${q}`,
        file: `zeroproxy-sub-${qrFmt}.png`,
      });
    };
  }
  const copyBtn = $("#fd-desktop-copy");
  if (copyBtn) {
    copyBtn.onclick = () => {
      if (clashUrl) copyText(clashUrl);
      else toast("暂无可用订阅链接");
    };
  }
  const openBtn = $("#fd-desktop-open");
  if (openBtn && desktopUrl) {
    openBtn.onclick = () => {
      toast(`正在唤起 ${desktopApp} 客户端…`);
      window.location.href = desktopUrl;
    };
  }
  const owrtCopy = $("#fd-openwrt-copy");
  if (owrtCopy && activePair) {
    owrtCopy.onclick = () => copyText(activePair.command);
  }
}

export function renderNetworkSummary() {
  const box = $("#network-summary");
  if (!S.dash || !$("#summary-health")) return;
  const nodes = (S.dash.nodes || []).filter((n) => n.enabled);
  const data = S.probeData;
  const fresh = data?.checked_at && Date.now() / 1000 - data.checked_at <= 300 &&
    (!data.chain_revision || data.chain_revision === S.dash.chain?.probe_revision);
  const results = fresh ? (data.nodes || []).filter((p) => nodes.some((n) => n.id === p.node)) : [];
  const okAll = results.filter((p) => p.ok === true).length;
  const verified = results.filter((p) => p.ok === true && p.kind === "deep").length;
  const failed = results.filter((p) => p.ok === false).length;

  let verdict = "idle";
  let headline = `待测速 · 已启用 ${nodes.length} 个节点`;
  let proof = "尚无近期测速结果 · 点「节点测速」核验真实连通性";
  if (!nodes.length) {
    verdict = "warn";
    headline = "没有启用的节点";
    proof = "先在下方节点表启用至少一个节点";
  } else if (failed && okAll === 0) {
    verdict = "bad";
    headline = `0/${nodes.length} 节点握手失败 · 当前不可用`;
    proof = `已启用 ${nodes.length} 个节点，但握手全部失败 · 建议立即运行一键诊断`;
  } else if (failed) {
    verdict = "warn";
    headline = `${okAll}/${nodes.length} 节点握手通过 · ${failed} 个失败`;
    proof = `服务器检查 · ${new Date(data.checked_at * 1000).toLocaleTimeString("zh-CN")} · 请检查异常节点`;
  } else if (verified) {
    verdict = "ok";
    headline = `${verified}/${nodes.length} 节点通过出网检查`;
    proof = `服务器检查 · ${new Date(data.checked_at * 1000).toLocaleTimeString("zh-CN")} · 不代表设备端结果`;
  } else if (okAll) {
    verdict = "warn";
    headline = `${okAll}/${nodes.length} 节点端口可达 · 待深度验证`;
    proof = `服务器检查 · ${new Date(data.checked_at * 1000).toLocaleTimeString("zh-CN")} · 不代表设备端结果`;
  }
  if (box) box.dataset.verdict = verdict;
  $("#summary-health").textContent = headline;
  $("#summary-proof").textContent = proof;
  const ds = S.dash.devices || {};
  const needs = (ds.items || []).filter((d) => !d.online || d.syncing || d.report?.covered === "none" || String(d.report?.ipv6) === "0" || (d.downloaded_rev && d.downloaded_rev !== d.applied_rev)).length;
  const sumDev = $("#summary-devices");
  sumDev.textContent = `${ds.online || 0} 台在线 / ${ds.count || 0} 台已登记`;
  sumDev.title = "在线 = 最近有心跳回报的设备；已登记 = 已配对录入面板的设备（不一定在线）。与「设备」页、导航徽章同一口径。";
  $("#summary-device-note").textContent = needs ? `${needs} 台需核对离线、接管或应用状态` : "外部手机/电脑客户端无法由面板确认在线";
  const next = $("#summary-next");
  next.href = failed ? "#diag-card" : !ds.count || needs ? "#sec-clients" : "#connection-field";
  next.textContent = failed ? "运行诊断排查" : !ds.count ? "连接第一台设备" : needs ? "查看需要处理的设备" : "检查当前路线";
}

function revealBlocks() {
  if (S.revealed) return;
  S.revealed = true;
  document.querySelectorAll("#view-dash .reveal").forEach((el, i) => {
    setTimeout(() => el.classList.add("in"), Math.min(i * 40, 400));
  });
  initWorkspace();
}

(function bindBackToTop() {
  const btn = $("#to-top");
  if (!btn) return;
  const sync = () => btn.classList.toggle("on", window.scrollY > 400);
  window.addEventListener("scroll", sync, { passive: true });
  sync();
  btn.onclick = () =>
    window.scrollTo({
      top: 0,
      behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth",
    });
})();

async function waitForStatus(tries = 8, delay = 1500) {
  for (let i = 0; i < tries; i++) {
    try { return await api("/api/status"); }
    catch (e) { if (i < tries - 1) await sleep(delay); }
  }
  return null;
}

function routeByStatus(st, presetUser) {
  if (!st.configured) {
    show("view-setup");
    if (st.token_required && !S.bootstrapToken) {
      const hint = $("#setup-hint");
      hint.textContent = "本面板已启用引导令牌保护。请使用安装完成时终端打印的、带 ?token= 的链接打开本页, 否则无法完成初始化。";
      hint.classList.remove("hidden");
    }
    return;
  }
  if (st.authenticated) return loadDash();
  if (presetUser) {
    $("#login-user").value = presetUser;
    const hint = $("#login-hint");
    hint.textContent = "已切换到域名面板 (真实证书)。用刚设置的账号密码登录即可, 用户名已填好。";
    hint.classList.remove("hidden");
  }
  show("view-login");
  if (presetUser) $("#login-pass").focus();
}

export async function boot() {
  const params = new URLSearchParams(location.search);
  const urlToken = params.get("token") || "";
  if (urlToken) rememberToken(urlToken);
  S.bootstrapToken = urlToken || readToken();
  const presetUser = params.get("user") || "";
  if (urlToken || presetUser) history.replaceState(null, "", location.pathname);
  const handoff = params.get("handoff") || "";
  if (handoff) {
    history.replaceState(null, "", location.pathname);
    try {
      await api("/api/session/handoff", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ token: handoff }),
      });
    } catch (e) { /* 票据过期/用过了, 照常走登录页 */ }
  }
  try {
    return routeByStatus(await api("/api/status"), presetUser);
  } catch (e) {
    markDisconnected();
    const st = await waitForStatus(8, 1500);
    if (st) return routeByStatus(st, presetUser);
    show("view-login");
    const hint = $("#login-hint");
    hint.textContent = "面板暂时连不上 (可能正在重启内核)。稍等几秒刷新本页即可, 不需要重新初始化。";
    hint.classList.remove("hidden");
  }
}

function rotateSubscriptionFromDevices() {
  const current_password = ($("#devices-sub-rotate-pass") || {}).value || "";
  if (!current_password) return toast("请先输入当前密码");
  openConfirm({
    title: "轮换主订阅令牌?",
    okLabel: "确认轮换",
    html: `<div class="qr-sub">将立即生成新的订阅地址并作废旧链接。手机和电脑客户端需重新导入订阅；路由器端不受影响，服务无需重启。</div>`,
    onOk: async () => {
      const rotateBtn = $("#btn-devices-sub-rotate");
      if (rotateBtn) rotateBtn.disabled = true;
      try {
        const res = await api("/api/subscription/rotate", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ current_password }),
        });
        const passEl = $("#devices-sub-rotate-pass");
        if (passEl) passEl.value = "";
        S.dash = res;
        redrawDash(true);
        toast(res.detail || "已轮换订阅令牌");
      } catch (e) {
        toast("轮换失败: " + e.message);
        if (rotateBtn) rotateBtn.disabled = false;
      }
    },
  });
}

setDashRenderers(renderDash, loadDash);

document.addEventListener("zp:proof-updated", () => {
  renderNetworkSummary();
  renderTriage();
});

// Refresh a newly revealed workspace from the latest snapshot before interaction.
document.addEventListener("zp:workspace-changed", () => renderDash(true));
document.addEventListener("visibilitychange", () => {
  if (!document.hidden && S.dash && !S.opBusy && !S.applyJobId) loadDash(true);
});
