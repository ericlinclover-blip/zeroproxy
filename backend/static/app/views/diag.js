/** 一键诊断 / 一键修复 / 重新应用配置。 */
import { $, esc, escAttr, toast, revealSection } from "../lib/dom.js";
import { openConfirm } from "../lib/dialog.js";
import { api } from "../lib/api.js";
import { S, reloadDash } from "../lib/state.js";
import { waitPendingApply, settleApply, assertApplyResult } from "../lib/jobs.js";
import { renderSteps } from "../lib/render.js";
import { srcText } from "../lib/i18n.js";
import { renderSidebar } from "./status.js";

/* ---------------- 诊断 / 修复 ---------------- */
/* 三个入口 (一键诊断 / 节点探测 / 解锁检测) 都收敛成可 await 的具名函数:
 * 顶栏「诊断」、卡内「运行节点探测」「刷新检测」各自复用, 「全部运行」按顺序
 * 串联三者。单步失败自带提示、不阻断后续 —— 诊断挂了也值得看探测结果。 */
async function runDiagnose() {
  const btn = $("#btn-diag");
  const label = btn.querySelector("span") || btn;
  // srcText: 取引擎记录的中文源, 避免 EN 模式下捕获译文导致切回中文残留。
  const original = srcText(label) ?? label.textContent;
  btn.disabled = true;
  label.textContent = "诊断中…";
  // 结果落在下方「诊断」卡片里: 先把用户带过去, 再放一句"正在跑"的占位 ——
  // 否则他只会看到按钮文字变了一下, 还得自己翻下去才知道发生了什么。
  revealSection("#diag-card");
  $("#diag-list").innerHTML =
    '<div class="note">正在检查服务状态 / 配置合法性 / 证书 / 端口 / 链式落地端…</div>';
  try {
    const res = await api("/api/diagnose", { timeoutMs: 90000 });
    renderChecks(res);
    renderDeviceEvidence();
    await reloadDash(true).then(renderDeviceEvidence).catch(() => {});
  } catch (e) {
    toast("诊断失败: " + e.message);
    $("#diag-list").innerHTML = "";
  }
  btn.disabled = false;
  label.textContent = original;
}
$("#btn-diag").onclick = runDiagnose;

export function renderChecks(res, cached = false) {
  S.diagRes = res;
  $("#btn-restore-runtime").disabled = !S.dash?.runtime?.can_restore;
  $("#diag-list").innerHTML =
    `<div class="muted fs-sm mb-1">${cached ? "上次检查 · " : ""}${esc(res.summary)} · VPS 本机检查 · ${esc(checkedAt(res.checked_at))}</div>` +
    (res.checks || [])
      .map(
        (c) => `<div class="check">
          <span class="ico ${c.ok ? "ok" : "bad"}">${c.ok ? "✓" : "✗"}</span>
          <span class="name">${esc(c.name)}</span>
          <span class="detail">${esc(c.detail)}${!c.ok ? `<br><b>下一步：</b>${esc(c.next_step || (c.fixable ? "预览修复计划，执行后复检" : "检查对应网络或服务后重新诊断"))}` : ""}</span></div>`
      )
      .join("");
  $("#diag-actions").classList.toggle("hidden", !!res.ok);
  renderSidebar();
}
function checkedAt(timestamp) {
  return timestamp ? new Date(timestamp * 1000).toLocaleString() : "时间未知";
}

const evidenceLabels = {
  "server-listener": "服务器 UDP 监听",
  "panel-connectivity": "面板侧连通性",
  "panel-protocol": "面板侧协议探测",
};
const resultLabels = { passed: "通过", failed: "失败", unknown: "未测试" };
function resultStatus(ok) {
  if (ok === true) return "passed";
  if (ok === false) return "failed";
  return "unknown";
}

function renderDeviceEvidence() {
  const results = (S.dash?.devices?.items || []).filter((device) => device.diagnostic);
  const status = { passed: "通过", failed: "失败", observed: "有观测证据", unknown: "未测试" };
  $("#diag-device-list").innerHTML =
    '<p>到「设备」运行已配对路由器的分阶段诊断。路由器代理结果仅覆盖该路由器，LAN 终端实测与地址族需要单独确认。</p>' +
    (results.length ? results.map((device, index) => {
      const item = device.diagnostic;
      const report = item.state === "completed"
        ? `本机代理响应 ${status[item.stages?.exit] || "未测试"} · HTTPS 目标 ${status[item.stages?.target] || "未测试"} · ${checkedAt(item.checked_at)}${item.stale ? " · 已过期" : ""}`
        : item.state === "queued" ? "等待设备执行" : "未测试（已超时）";
      return `<p>${esc(device.name || `设备 ${index + 1}`)} · ${esc(report)}</p>`;
    }).join("") : "<p>未测试</p>");
}

function probeLines(result) {
  return (result.nodes || []).filter((node) => node.kind !== "off").map((node) => {
    const family = node.address_family || "地址族未确认";
    return `<p>${esc(node.node)} · ${esc(evidenceLabels[node.scope] || "探测")} · ${esc(family)} · ${resultLabels[resultStatus(node.ok)]} · ${esc(node.detail)}</p>`;
  }).join("");
}

async function runProbe() {
  const button = $("#btn-diag-probe");
  const list = $("#diag-probe-list");
  button.disabled = true;
  list.textContent = "正在从面板服务器探测节点…";
  try {
    const result = await api("/api/probe?deep=1&force=1", { timeoutMs: 90000 });
    S.diagProbes = result;
    list.innerHTML = `<p>${esc(checkedAt(result.checked_at))}</p>` + probeLines(result);
    renderDeviceEvidence();
  } catch (e) {
    list.textContent = "探测请求失败：" + e.message;
  } finally {
    button.disabled = false;
  }
}
$("#btn-diag-probe").onclick = runProbe;

/* 刷新页面 / 非静默重绘时用后端缓存 (S.dash.last_diagnose / last_panel_probe)
 * 回填诊断卡, 而不是清空 (P4)。本次会话里已经跑出的新结果 (S.diagRes /
 * S.diagProbes) 优先, 不被旧缓存覆盖; 无缓存时给引导文案, 不留白。 */
export function renderCachedDiag() {
  const dash = S.dash || {};
  if (!S.diagRes) {
    const cached = dash.last_diagnose;
    if (cached && (cached.checks || []).length) {
      renderChecks(cached, true);
    } else {
      $("#diag-list").innerHTML =
        '<div class="note">还没运行过诊断。点顶部「诊断」单独检查, 或点本卡「全部运行」一次跑完诊断、节点探测与目标端点检测。</div>';
      $("#diag-actions").classList.add("hidden");
    }
  }
  if (!S.diagProbes) {
    const list = $("#diag-probe-list");
    const cached = dash.last_panel_probe;
    if (cached && (cached.nodes || []).length) {
      list.innerHTML = `<p>上次探测 · ${esc(checkedAt(cached.checked_at))}</p>` + probeLines(cached);
    } else {
      list.innerHTML =
        '<div class="note">还没运行过节点探测。点「运行节点探测」单独测, 或「全部运行」一起测。</div>';
    }
  }
  renderDeviceEvidence();
  renderAiShadow();
}

/* ---------------- AI 影子评估卡 (#diag-ai-shadow) ----------------
 * 诚实渲染, 与连接场 AI 层同一数据源 (GET /api/ai/shadow):
 *   AI 关     → 引导到「服务器连接设置 → AI 小核心」
 *   接口失败  → 如实说明暂时读不到, 不装懂
 *   样本=0    → 「攒数据中」(label 15 分钟后回填, Phase 0 常态)
 *   样本>0    → AUC / 误报 / 召回 / 样本数 / 模型版本
 * 取数 60s TTL 缓存: 仪表盘每 20s 重绘, 避免每轮都打后端。 */
let aiShadowCache = null;   // { t, body }
const AI_SHADOW_TTL = 60000;

async function fetchAiShadow(force = false) {
  const now = Date.now();
  if (!force && aiShadowCache && now - aiShadowCache.t < AI_SHADOW_TTL) return aiShadowCache.body;
  try {
    const body = await api("/api/ai/shadow");
    aiShadowCache = { t: now, body };
    return body;
  } catch {
    return null;
  }
}

function renderAiWanSummary(body) {
  const wanEl = $("#diag-ai-wan");
  if (!wanEl) return;
  if (!body || body.ok === false) {
    wanEl.textContent = "真实公网感知数据暂时不可用。";
    return;
  }
  const wt = body.wan_telemetry || {};
  const br = body.battle_report || {};
  const tcpCnt = (wt.tcp_ss_nodes || []).length;
  const cliCnt = (wt.client_e2e_nodes || []).length;
  const hyTxt = wt.hysteria2_client_covered ? "Hysteria 2 已有端侧实测" : "Hysteria 2 待端侧上报";
  const swCnt = Number(br.hot_switches || br.total_switches || 0);
  const rbCnt = Number(br.rollbacks || 0);
  wanEl.textContent = `服务端 TCP 内核感知 ${tcpCnt} 节点 · 端侧 E2E 上报 ${cliCnt} 节点（${hyTxt}） · 近 7 天零断流热切 ${swCnt} 次 / 回滚 ${rbCnt} 次`;
}

const OBS_LABELS = {
  healthy: "观测正常",
  degraded: "质量下降",
  failed: "持续故障",
  unknown: "暂不能判断",
  disabled: "已停用",
};

function fmtEvidenceValue(item) {
  const v = item?.value;
  if (typeof v === "number") {
    if (item.unit === "ms") return `${Math.round(v)} ms`;
    if (v >= 0 && v <= 1 && (item.metric === "端侧失败率" || item.metric === "服务端 TCP 重传率")) {
      return `${Math.round(v * 1000) / 10}%`;
    }
    return String(v);
  }
  return v == null ? "—" : String(v);
}

async function renderAiDiagnosisCards() {
  const box = $("#diag-ai-cards");
  if (!box) return;
  const dash = S.dash || {};
  if (!(dash.ai && dash.ai.enabled)) {
    box.textContent = "AI 小核心未开启。开启后开始根据真实观测生成诊断卡。";
    return;
  }
  try {
    const res = await api("/api/ai/diagnosis");
    if (!box.isConnected) return;
    const cards = res.cards || [];
    if (!cards.length) {
      box.textContent = "暂无诊断卡。数据不足时会显示「暂不能判断」，不会猜测根因。";
      return;
    }
    box.innerHTML = cards.map((card) => {
      const state = OBS_LABELS[card.obs_state] || "暂不能判断";
      const scope = card.scope || {};
      const nets = (scope.net_types || []).join("/") || "网络类型未知";
      const evidence = (card.evidence || []).map((ev) =>
        `<li>${esc(ev.metric)} ${esc(fmtEvidenceValue(ev))} · ${esc(ev.window || "")} · ${esc(ev.source || "")}</li>`
      ).join("") || "<li>暂无足够证据</li>";
      const rec = card.recommendation || {};
      const recText = rec.text || "继续观察。";
      const outcome = card.outcome;
      let outcomeHtml = `<div class="muted fs-xs">尚无切换结果。执行后将记录延迟、失败率与重传变化，改善不足时可回滚。</div>`;
      if (outcome) {
        const before = typeof outcome.before_rtt_ms === "number" ? `${Math.round(outcome.before_rtt_ms)} ms` : "—";
        const after = typeof outcome.after_rtt_ms === "number" ? `${Math.round(outcome.after_rtt_ms)} ms` : "—";
        outcomeHtml = `<div class="fs-xs">切换结果：延迟 ${esc(before)} → ${esc(after)}` +
          (outcome.can_rollback ? " · 可在下方决策记录回滚" : "") + `</div>`;
      }
      const actionBtn = rec.action === "switch_node" && rec.target_node_id
        ? `<button type="button" class="btn small ai-diag-switch" data-target="${escAttr(rec.target_node_id)}" data-source="${escAttr(card.node_id)}" data-incident="${escAttr(card.incident_id || "")}" data-state="${escAttr(card.obs_state || "")}" data-name="${escAttr(rec.target_name || rec.target_node_id)}">确认切换新连接</button>` +
          `<button type="button" class="btn ghost small ai-diag-reject" data-target="${escAttr(rec.target_node_id)}" data-source="${escAttr(card.node_id)}" data-incident="${escAttr(card.incident_id || "")}" data-state="${escAttr(card.obs_state || "")}">暂不采纳建议</button>`
        : "";
      return `<article class="ai-diag-card" data-node="${escAttr(card.node_id)}">` +
        `<div class="ai-diag-head"><strong>${esc(card.node_name || card.node_id)}</strong>` +
        `<span class="pill">${esc(state)}</span>` +
        `<span class="muted fs-xs">${esc(card.headline || "")}</span></div>` +
        `<p class="ai-diag-text">${esc(card.diagnosis || "暂不能判断。")}</p>` +
        `<div class="muted fs-xs">影响范围：${esc(scope.node_name || card.node_id)} · ${esc(scope.protocol || "协议未知")} · ${esc(nets)}</div>` +
        `<ul class="ai-diag-evidence">${evidence}</ul>` +
        `<p class="ai-diag-text">${esc(recText)}</p>` +
        outcomeHtml + actionBtn +
        `</article>`;
    }).join("");
    box.querySelectorAll(".ai-diag-switch").forEach((btn) => {
      btn.onclick = () => openConfirm({
        title: "确认按诊断建议切换新连接",
        okLabel: "确认并热切",
        html: `将新连接切至「${esc(btn.dataset.name || "")}」。只影响新连接，不重启内核，存量长连接不中断；可在决策记录回滚。`,
        onOk: async () => {
          try {
            const execRes = await api("/api/ai/actions/execute", {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({
                action: "switch_node",
                target_node_id: btn.dataset.target,
                source_node_id: btn.dataset.source,
                confirm: true,
                reason: "诊断卡用户确认",
              }),
            });
            toast(execRes.detail || "已切换");
            aiShadowCache = null;
            await renderAiShadow(true);
          } catch (e) {
            toast("切换失败: " + e.message, { kind: "error" });
          }
        },
      });
    });
    box.querySelectorAll(".ai-diag-reject").forEach((btn) => {
      btn.onclick = async () => {
        try {
          await api("/api/ai/preference", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              action: "reject",
              source_node_id: btn.dataset.source,
              target_node_id: btn.dataset.target,
              incident_id: btn.dataset.incident,
              obs_state: btn.dataset.state,
            }),
          });
          toast("已记录：暂不采纳该建议");
        } catch (e) {
          toast("记录失败: " + e.message, { kind: "error" });
        }
      };
    });
  } catch {
    box.textContent = "诊断卡暂时读不到。稍后刷新重试。";
  }
}

export async function renderAiShadow(force = false) {
  const el = $("#diag-ai-shadow");
  if (!el) return;
  const dash = S.dash || {};
  const aiOn = !!(dash.ai && dash.ai.enabled);
  // RouteNet 影子建议与决策账本独立于 HealthNet 采样进度，始终可读
  renderAiDiagnosisCards();
  renderAiRouteNet();
  renderAiDecisions();
  if (!aiOn) {
    const wanEl = $("#diag-ai-wan");
    if (wanEl) wanEl.textContent = "AI 小核心未开启。到「服务器连接设置 → AI 小核心」开启后开始真实公网感知。";
    el.textContent = "AI 小核心未开启。到「服务器连接设置 → AI 小核心」开启后开始攒数据。";
    renderAiAutoBox({
      qualified: false,
      preferred_node: dash.ai?.preferred_node || "",
      auto_policy: { auto_enabled: false, auto_min_confidence: 0.88, auto_cooldown_s: 1800 },
    });
    return;
  }
  if (!aiShadowCache) el.textContent = "正在读取 AI 影子数据…";
  const body = await fetchAiShadow(force);
  if (!el.isConnected) return;   // 等待期间 DOM 被重绘掉
  if (!body || body.ok === false) {
    renderAiWanSummary(null);
    el.textContent = "AI 影子数据暂时读不到（接口失败或库未就绪）。稍后刷新重试。";
    renderAiAutoBox({
      qualified: false,
      preferred_node: dash.ai?.preferred_node || "",
      auto_policy: { auto_enabled: false, auto_min_confidence: 0.88, auto_cooldown_s: 1800 },
    });
    return;
  }
  renderAiWanSummary(body);
  const fmtNum = (v) => (typeof v === "number" ? v.toFixed(3) : "—");
  const fmtPct = (v) => (typeof v === "number" ? `${Math.round(v * 100)}%` : "—");
  if ((body.samples || 0) > 0) {
    const ver = body.model_label || (body.model_version ? `HealthNet ${body.model_version}` : "HealthNet");
    const gate = body.model_gate_passed ? "模型门已通过" : "合成数据验证模型 / 影子评估中";
    const basePart = typeof body.baseline_auc === "number" ? ` · 基线 ${fmtNum(body.baseline_auc)}` : "";
    el.textContent = `${gate} · AUC ${fmtNum(body.auc)}${basePart} · 误报 ${fmtPct(body.false_alarm)} · 召回 ${fmtPct(body.recall)} · 样本 ${body.samples} · ${ver}`;
  } else {
    el.textContent = "神经核心攒数据中 · 暂无已回填样本";
  }
  renderAiAutoBox(body);
}

const AI_ACTION_LABELS = {
  switch_node: "切换主力节点",
  restart_kernel: "重启代理内核",
  refresh_subscription: "刷新订阅",
  routenet_hint: "分流参考",
};
const AI_STATUS_LABELS = {
  executed: "已执行",
  auto_executed: "自动执行",
  rolled_back: "已回滚",
  blocked: "门禁拦截",
  failed: "执行失败",
  suggested: "已建议",
};

function renderAiAutoBox(body) {
  const box = $("#diag-ai-auto");
  if (!box) return;
  const pol = body.auto_policy || {};
  const autoOn = !!pol.auto_enabled;
  const gatePassed = !!body.model_gate_passed;
  const pref = body.preferred_node || "";
  const stateTxt = autoOn ? "已开启" : (gatePassed ? "已关闭（可开启）" : "默认关闭（模型门未通过）");
  const prefSpan = pref ? ` <span class="muted">· 当前首选 ${esc(pref)}</span>` : "";
  const confPct = Math.round((pol.auto_min_confidence || 0.88) * 100);
  const coolMin = Math.round(Math.max(1800, pol.auto_cooldown_s || 1800) / 60);
  box.innerHTML = `<div class="row-between">` +
    `<span class="fs-xs"><b>白名单自动动作</b> · ${esc(stateTxt)} · 规则门槛 ${confPct}% · 冷却 ${coolMin} 分钟` + prefSpan + `</span>` +
    `<div class="row">` +
    `<button type="button" class="btn ghost small" id="btn-ai-toggle-auto"${!autoOn && !gatePassed ? " disabled" : ""}>${autoOn ? "关闭自动动作" : "开启自动动作"}</button>` +
    `<button type="button" class="btn ghost small" id="btn-ai-refresh-sub">刷新订阅</button>` +
    `</div></div>`;
  const toggleBtn = $("#btn-ai-toggle-auto");
  if (toggleBtn) {
    toggleBtn.onclick = async () => {
      toggleBtn.disabled = true;
      try {
        await api("/api/ai/auto-policy", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ auto_enabled: !autoOn }),
        });
        aiShadowCache = null;
        toast(!autoOn ? "白名单自动动作已开启" : "白名单自动动作已关闭");
        await renderAiShadow();
      } catch (e) {
        toast("策略更新失败: " + e.message, { kind: "error" });
        toggleBtn.disabled = false;
      }
    };
  }
  const subBtn = $("#btn-ai-refresh-sub");
  if (subBtn) {
    subBtn.onclick = () => openConfirm({
      title: "确认刷新订阅代际",
      okLabel: "立即刷新",
      html: "递增订阅同步代际并通知客户端与路由器同步最新节点顺序（绝不轮换订阅令牌或凭据，支持一键回滚）。",
      onOk: async () => {
        try {
          const res = await api("/api/ai/actions/execute", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ action: "refresh_subscription", confirm: true }),
          });
          toast(res.detail || "已刷新订阅");
          renderAiDecisions();
        } catch (e) {
          toast("刷新失败: " + e.message, { kind: "error" });
        }
      },
    });
  }
}

async function renderAiRouteNet() {
  const box = $("#diag-ai-routenet");
  if (!box) return;
  try {
    const res = await api("/api/ai/routenet");
    if (!box.isConnected) return;
    const hints = res.group_hints || [];
    if (!hints.length) {
      box.textContent = "暂无分流建议。";
      return;
    }
    box.innerHTML = hints.map((h) =>
      `<div class="ai-routenet-row">` +
      `<span class="ai-rn-group">${esc(h.group_label || h.group)}</span>` +
      `<strong class="ai-rn-node">${esc(h.node_name || "—")}</strong>` +
      `<span class="muted fs-xs ai-rn-reason">${esc((h.rule_score != null ? `规则排序分 ${h.rule_score} · ` : "") + (h.reason || ""))}</span>` +
      `</div>`
    ).join("");
  } catch {
    box.textContent = "RouteNet 影子接口暂时不可用。";
  }
}

async function renderAiDecisions() {
  const box = $("#diag-ai-decisions");
  if (!box) return;
  try {
    const res = await api("/api/ai/decisions?limit=12");
    if (!box.isConnected) return;
    const items = res.items || [];
    if (!items.length) {
      box.textContent = "暂无 AI 决策记录。";
      return;
    }
    box.innerHTML = items.map((d) => {
      const act = AI_ACTION_LABELS[d.action] || d.action;
      const st = AI_STATUS_LABELS[d.status] || d.status;
      const outBadge = d.outcome_label === 1 ? "有效" : d.outcome_label === 0 ? "未改善" : "待验证";
      const outCls = d.outcome_label === 1 ? "ok" : d.outcome_label === 0 ? "bad" : "warn";
      const m = d.metrics || null;
      const metricBits = [];
      if (m && m.zero_drop) metricBits.push("零断流");
      if (m && typeof m.before_rtt_ms === "number" && typeof m.after_rtt_ms === "number") {
        const sign = m.delta_rtt_ms > 0 ? "+" : "";
        metricBits.push(`延迟 ${Math.round(m.before_rtt_ms)}→${Math.round(m.after_rtt_ms)}ms (${sign}${Math.round(m.delta_rtt_ms)}ms)`);
      }
      if (m && typeof m.before_retrans === "number") {
        metricBits.push(`切前重传 ${(m.before_retrans * 100).toFixed(1)}%`);
      }
      const metricLine = metricBits.length ? ` · ${metricBits.join(" · ")}` : "";
      const rb = d.can_rollback
        ? `<button type="button" class="btn ghost small" data-ai-rollback="${escAttr(String(d.id))}">回滚</button>`
        : "";
      return `<div class="ai-decision-row">` +
        `<div class="ai-dec-main">` +
        `<div class="ai-dec-head">` +
        `<span class="pill ${outCls}">${esc(outBadge)}</span>` +
        `<strong>${esc(act)}</strong>` +
        `<span class="muted fs-xs">${esc(st)} · ${esc(checkedAt(d.ts))}</span>` +
        `</div>` +
        `<div class="muted fs-xs">${esc(d.detail)}${d.outcome_detail ? " · " + esc(d.outcome_detail) : ""}${esc(metricLine)}</div>` +
        `</div>${rb}</div>`;
    }).join("");
    box.querySelectorAll("[data-ai-rollback]").forEach((btn) => {
      btn.onclick = () => {
        const id = Number(btn.dataset.aiRollback);
        openConfirm({
          title: "确认回滚 AI 决策",
          okLabel: "确认回滚",
          html: "将首选节点与订阅状态恢复为执行该决策前的快照，并写入审计记录。",
          onOk: async () => {
            try {
              await api(`/api/ai/decisions/${id}/rollback`, { method: "POST" });
              aiShadowCache = null;
              toast("已回滚该条 AI 决策");
              await reloadDash(true);
              await renderAiShadow(true);
            } catch (e) {
              toast("回滚失败: " + e.message, { kind: "error" });
            }
          },
        });
      };
    });
  } catch {
    box.textContent = "暂时无法读取 AI 决策记录。";
  }
}

const aiDecRefreshBtn = $("#btn-ai-decisions-refresh");
if (aiDecRefreshBtn) aiDecRefreshBtn.onclick = () => renderAiDecisions();
document.addEventListener("zp:ai-decision-updated", () => {
  aiShadowCache = null;
  renderAiShadow(true);
});

/* 「全部运行」: 一键诊断 → 深度节点探测 → 目标端点检测, 按顺序串联。
 * 每步自带按钮态与错误提示; 单步失败不阻断后续。 */
const diagAllBtn = $("#btn-diag-all");
if (diagAllBtn) {
  diagAllBtn.onclick = async () => {
    const original = srcText(diagAllBtn) ?? diagAllBtn.textContent;
    diagAllBtn.disabled = true;
    diagAllBtn.textContent = "全部运行中…";
    // 每步自带按钮态与错误提示; 单步失败不阻断后续。逐步包 try: 三步内部虽各自
    // 吞 API 错误, 但按钮缺失这类早于 try 的异常仍会中断整条链 —— 逐步兜底才与
    // 这句注释的契约一致。
    for (const step of [runDiagnose, runProbe, runUnlockProbe]) {
      try { await step(); } catch { /* 该步已自行报错或被跳过, 继续后续步骤 */ }
    }
    toast("全部检查已运行完毕, 结果见诊断卡与「目标服务端点检查」");
    diagAllBtn.disabled = false;
    diagAllBtn.textContent = original;
  };
}

$("#btn-repair").onclick = () => openConfirm({
  title: "确认修复计划", okLabel: "执行并复检",
  html: "将按当前期望配置重新生成并校验 Xray、Hysteria、nginx 与启用的 WireGuard 配置，重载有变化的服务，再运行诊断。可能短暂中断代理连接；不会主动轮换账号或节点凭据。DNS、设备接管和目标服务问题可能仍需分别处理。",
  onOk: runRepair,
});
async function runRepair() {
  const btn = $("#btn-repair");
  btn.disabled = true;
  btn.textContent = "修复中…";
  try {
    const res = await api("/api/repair", { method: "POST", timeoutMs: 240000 });
    assertApplyResult(res);
    renderSteps(res.steps || [], $("#diag-list"));
    const detail = document.createElement("div");
    detail.style.marginTop = "12px";
    detail.innerHTML =
      `<div class="note">修复后复检: ${esc(res.checks ? res.checks.filter((c) => c.ok).length + "/" + res.checks.length : "—")} 项通过</div>` +
      (res.checks || [])
        .map(
          (c) => `<div class="check"><span class="ico ${c.ok ? "ok" : "bad"}">${c.ok ? "✓" : "✗"}</span>
            <span class="name">${esc(c.name)}</span><span class="detail">${esc(c.detail)}${!c.ok ? `<br><b>下一步：</b>${esc(c.next_step || (c.fixable ? "预览修复计划，执行后复检" : "检查对应网络或服务后重新诊断"))}` : ""}</span></div>`
        )
        .join("");
    $("#diag-list").appendChild(detail);
    $("#diag-actions").classList.add("hidden");
    toast(res.ok ? "修复完成, 全部检查通过" : "已重新生成配置, 仍有项目需要人工检查");
    reloadDash(true);
  } catch (e) {
    toast("修复失败: " + e.message);
  }
  btn.disabled = false;
  btn.textContent = "一键修复 (重新生成 + 重启)";
}

$("#btn-export-diag").onclick = () => {
  if (!S.diagRes) return toast("请先运行诊断");
  // Explicit allowlist: never export raw dashboard, check details, hostnames,
  // share links, credentials or backend exception text.
  const payload = { format: "zeroproxy-diagnostic-summary", checked_at: S.diagRes.checked_at ? new Date(S.diagRes.checked_at * 1000).toISOString() : null,
    version: S.pageVersion || "unknown", scope: "server-checks",
    counts: { total: (S.diagRes.checks || []).length, passed: (S.diagRes.checks || []).filter((c) => c.ok).length },
    checks: (S.diagRes.checks || []).map((c, index) => ({ index: index + 1, stage: c.stage || "server", passed: !!c.ok, fixable: !!c.fixable })),
    devices: (S.dash?.devices?.items || []).filter((d) => d.diagnostic).map((d, index) => ({
      index: index + 1, state: d.diagnostic.state, checked_at: d.diagnostic.checked_at,
      stale: !!d.diagnostic.stale, scope: d.diagnostic.scope || "router-proxy",
      stages: Object.fromEntries(["device", "dns", "takeover", "entry", "exit", "target"].map((key) => [key,
        ["passed", "failed", "observed", "unknown"].includes(d.diagnostic.stages?.[key]) ? d.diagnostic.stages[key] : "unknown"])),
    })),
    panel_probes: (S.diagProbes?.nodes || []).filter((node) => node.kind !== "off").map((node, index) => ({
      index: index + 1, checked_at: S.diagProbes.checked_at, status: resultStatus(node.ok),
      scope: Object.hasOwn(evidenceLabels, node.scope) ? node.scope : "unknown",
      address_family: ["IPv4", "IPv6"].includes(node.address_family) ? node.address_family : null,
    })),
    boundaries: ["lan-egress-unverified", "external-protocol-handshake-unverified"] };
  const url = URL.createObjectURL(new Blob([JSON.stringify(payload, null, 2)], { type: "application/json" }));
  const a = document.createElement("a"); a.href = url; a.download = "zeroproxy-diagnostic-summary.json"; a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
};
$("#btn-restore-runtime").onclick = () => openConfirm({
  title: "恢复最近成功配置？", okLabel: "恢复并验证",
  html: "将恢复最近一次完整应用成功的服务器配置并重载服务，可能中断连接。管理员、会话和设备登记会保留；设备授权仍以当前登记为准。",
  onOk: async () => {
    await waitPendingApply();
    try {
      await settleApply(await api("/api/apply/rollback", { method: "POST", timeoutMs: 240000 }));
      toast("最近成功配置已恢复并验证");
    } catch (e) { toast("恢复未完成: " + e.message); }
  },
});

/* ---------------- 重新应用 ---------------- */
$("#btn-apply").onclick = async () => {
  const btn = $("#btn-apply");
  const label = btn.querySelector("span") || btn;
  const original = srcText(label) ?? label.textContent;
  await waitPendingApply();
  btn.disabled = true; label.textContent = "应用中…";
  try {
    const steps = await settleApply(await api("/api/apply", { method: "POST" }));
    const failed = steps.filter((s) => !s.ok);
    toast(failed.length ? `已重载, 但 ${failed.length} 步失败: ${failed[0].name}` : "配置已重新生成并热重载");
  } catch (e) { toast("应用失败: " + e.message); }
  btn.disabled = false; label.textContent = original;
};

/* ---------------- AI / 流媒体解锁与出口纯净度检测 ---------------- */
async function runUnlockProbe() {
  const btn = $("#btn-unlock-probe");
  if (!btn) return;
  btn.disabled = true;
  btn.textContent = "检测中…";
  $("#unlock-summary").textContent = "正在从面板服务器直连检查目标端点；不验证设备当前路线…";
  try {
    const res = await api("/api/probe/unlock?force=1");
    renderUnlock(res);
    toast(res.summary || "检测完成");
  } catch (e) {
    toast("检测失败: " + e.message);
    $("#unlock-summary").textContent = "检测失败: " + e.message;
  } finally {
    btn.disabled = false;
    btn.textContent = "刷新检测";
  }
}
const unlockBtn = $("#btn-unlock-probe");
if (unlockBtn) unlockBtn.onclick = runUnlockProbe;

export function renderUnlock(res) {
  if (!res) return;
  const summaryEl = $("#unlock-summary");
  if (summaryEl) {
    summaryEl.textContent = `${res.summary || "检测完成"} · 服务器直连 IP: ${res.ip || "—"} · ${res.checked_at ? new Date(res.checked_at * 1000).toLocaleString("zh-CN") : "检查时间未知"}`;
  }
  const grid = $("#unlock-grid");
  if (!grid) return;
  const items = res.items || [];
  grid.innerHTML = items
    .map(
      (item) => `
        <div class="mini-card">
          <div class="row-between mb-1">
            <span class="fs-sm fw-bold">${esc(item.name)}</span>
            <span class="pill ${item.status === "reachable" ? "ok" : item.status === "restricted" ? "bad" : "warn"}">${esc(({ reachable: "端点可达", auth_required: "需要身份验证", restricted: "访问被拒绝", rate_limited: "受到限流", error: "目标错误" })[item.status] || "结果未知")}</span>
          </div>
          <div class="muted fs-xs">${esc(item.detail)}</div>
          <div class="muted fs-xs mt-2">${esc(item.target || "目标未提供")} · 面板服务器直连</div>
        </div>
      `
    )
    .join("");
}

