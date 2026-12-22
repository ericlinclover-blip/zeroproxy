/** Local deterministic health & security triage bar (zero extra API calls). */
import { $, esc, copyText, toast } from "../lib/dom.js";
import { S } from "../lib/state.js";

let bound = false;

function buildTriageItems() {
  const d = S.dash;
  if (!d) return [];
  const items = [];

  const nodes = (d.nodes || []).filter((n) => n.enabled);
  const failedServices = nodes.filter((n) => n.service_state === "failed");
  const probeNodes = (S.probeData && S.probeData.nodes) || [];
  const freshProbe =
    S.probeData?.checked_at &&
    Date.now() / 1000 - S.probeData.checked_at <= 300;
  const failedProbes = freshProbe
    ? probeNodes.filter((p) => p.ok === false && nodes.some((n) => n.id === p.node))
    : [];
  const brokenChains = ((d.chain && d.chain.entries) || []).filter(
    (e) => e.enabled && (e.needs_repair === true || e.pin_ok === false || (e.transport === "hysteria2" && e.hy_ready === false))
  );

  if (failedServices.length || failedProbes.length || brokenChains.length) {
    const count = failedServices.length + failedProbes.length + brokenChains.length;
    items.push({
      level: "err",
      title: `检测到 ${count} 项链路异常`,
      desc: "建议运行一键诊断定位故障，或重新优选 Reality 伪装目标。",
      actions: [
        { kind: "click", target: "#btn-diag", label: "一键诊断" },
        { kind: "href", href: "#sec-adv", label: "前往伪装设置" },
      ],
    });
  }

  const cert = d.cert || {};
  if (cert.type === "selfsigned" || (typeof cert.days_left === "number" && cert.days_left < 14)) {
    items.push({
      level: "warn",
      title: cert.type === "selfsigned" ? "当前使用自签名证书" : `TLS 证书将于 ${cert.days_left} 天后过期`,
      desc: cert.type === "selfsigned" ? "确认域名解析与 80 端口可达后可申请正式 Let's Encrypt 证书。" : "请尽快续期以免节点与面板中断。",
      actions: [{ kind: "href", href: "#sec-sys", label: "管理证书" }],
    });
  }

  const totpEnabled = d.security?.totp?.enabled ?? d.totp_enabled;
  if (totpEnabled === false) {
    items.push({
      level: "warn",
      title: "尚未开启两步验证 (2FA)",
      desc: "建议启用 TOTP 动态码与恢复码加固面板管理员登录。",
      actions: [{ kind: "href", href: "#sec-panel", label: "去开启 2FA" }],
    });
  }

  const enabledChains = ((d.chain && d.chain.entries) || []).filter((e) => e.enabled);
  const failover = (d.chain && d.chain.failover) || "off";
  if (enabledChains.length >= 2 && failover === "off") {
    items.push({
      level: "warn",
      title: `已启用 ${enabledChains.length} 条链式落地，未开启自动切流`,
      desc: "开启 leastPing 故障转移后，主落地波动时 Xray 将自动无感切换。",
      actions: [{ kind: "href", href: "#sec-adv", label: "开启故障转移" }],
    });
  }

  const hasUpdate = S.updateInfo?.update_available ?? S.updateInfo?.has_update;
  if (hasUpdate && S.updateInfo.latest) {
    items.push({
      level: "warn",
      title: `发现新版本 v${S.updateInfo.latest}`,
      desc: "升级仅更新程序代码，密钥、配置与订阅链接全部保留。",
      actions: [{ kind: "href", href: "#update-card", label: "查看更新" }],
    });
  }

  return items.slice(0, 2);
}

function bindTriageEvents(root) {
  if (bound || !root) return;
  bound = true;
  root.addEventListener("click", (event) => {
    const btn = event.target.closest("[data-triage-action]");
    if (!btn) return;
    const action = btn.dataset.triageAction;
    if (action === "copy-clash") {
      const url = S.dash?.subscription_formats?.clash;
      if (url) copyText(url);
      else toast("尚未生成 Clash 订阅链接");
      return;
    }
    if (action.startsWith("#")) {
      const target = document.querySelector(action);
      if (target) target.click();
    }
  });
}

export function renderTriage() {
  const root = $("#smart-triage");
  if (!root || !S.dash) return;
  bindTriageEvents(root);

  const items = buildTriageItems();
  if (!items.length) {
    const cc = S.dash.system?.server?.tcp_cc;
    const ccNote = cc ? `内核 ${cc.toUpperCase()} · ` : "";
    root.innerHTML = `<div class="triage-row ok">
      <div class="triage-main">
        <span class="triage-dot" aria-hidden="true"></span>
        <div class="triage-text"><strong>运行巡检正常</strong><span>${esc(ccNote)}服务、证书与安全配置状态良好</span></div>
      </div>
      <div class="triage-actions">
        <button type="button" class="btn ghost small" data-triage-action="copy-clash">复制 Clash 订阅</button>
        <button type="button" class="btn ghost small" data-triage-action="#btn-probe">快速测速</button>
      </div>
    </div>`;
    return;
  }

  root.innerHTML = items
    .map((item) => {
      const actionsHtml = item.actions
        .map((act) =>
          act.kind === "href"
            ? `<a class="btn ghost small" href="${esc(act.href)}">${esc(act.label)} ↗</a>`
            : `<button type="button" class="btn ghost small" data-triage-action="${esc(act.target)}">${esc(act.label)}</button>`
        )
        .join("");
      return `<div class="triage-row ${esc(item.level)}">
        <div class="triage-main">
          <span class="triage-dot" aria-hidden="true"></span>
          <div class="triage-text"><strong>${esc(item.title)}</strong><span>${esc(item.desc)}</span></div>
        </div>
        <div class="triage-actions">${actionsHtml}</div>
      </div>`;
    })
    .join("");
}
