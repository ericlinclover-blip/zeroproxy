/** 链式代理 (入口 → 落地)。
 *
 *  落地端生成配对码, 入口端粘贴即连; 对客户端只是一个普通节点。这块交互最多
 *  (生成 / 轮换 / 关闭 / 连接探测 / 切换内层传输 / 设为默认出口 / 断开), 所以单独成模块。
 */
import { $, esc, escAttr, toast, copyText } from "../lib/dom.js";
import { fmtTime, chainHealth } from "../lib/format.js";
import { openConfirm, openQr } from "../lib/dialog.js";
import { api } from "../lib/api.js";
import { S } from "../lib/state.js";
import { waitPendingApply, settleApply, applyAction, confirmationNotice, reportDroppedChange } from "../lib/jobs.js";

/* ---------------- 链式代理 ----------------
 * 两台机器各装一份本程序, 接成一条链 (入口 → 落地):
 *   落地端: 生成专用凭据 (独立 UUID + 独立端口, 与订阅凭据分开, 可单独作废) → 配对码
 *   入口端: 粘贴配对码 → 真实握手探测 → 新增入站 + 出站 + 路由规则, 订阅里随即多一个节点
 * 对客户端只是"多了一个普通节点", 链式链路完全透明 (不用手写 Clash relay / sing-box detour)。
 * 可选「设为默认出口」: 客户端默认路径走落地端; 主力节点仍从本机出网, 可随时切回入口。 */
export function renderChain(d) {
  const grid = $("#chain-grid");
  if (!grid) return;
  const c = d.chain || {};
  const ex = c.exit || {};
  const entries = c.entries || [];
  renderChainPath(d);
  renderChainLandings(d);
  renderChainFailover(d);
  grid.innerHTML = chainExitCard(d, ex, c) + chainPeerCard(d, entries);
  $("#chain-entries").innerHTML = entries.length
    ? `<div class="section-title mb-0">已连接的落地端 (${entries.length})</div>` +
      chainPinSummary(c, entries) +
      entries.map((e) => chainEntryCard(d, e)).join("")
    : "";
  bindChainExit(ex, c);
  bindChainPeer();
  bindChainEntries(entries);
  bindChainFailover(c);
}

/** 这条链的证书指纹 (pin) 是否需要重新配对。
 *
 *  字段来自后端 /api/chain: needs_repair=true 或 pin_ok=false 就是"链是通的但 TLS
 *  指纹对不上 / 根本没固定" —— 客户端那侧只会看到 "no certificate matches the pinned
 *  hash", 面板这里不能静默。字段缺省 (旧后端) 时当作"未知", 不误报。
 */
function entryNeedsRepair(e) {
  return !!(e && (e.needs_repair === true || e.pin_ok === false));
}

/** 当前链式条目里"指纹待修复"的汇总提示 (红条, 写清怎么办)。 */
function chainPinSummary(c, entries) {
  const broken = entries.filter(entryNeedsRepair);
  const mismatch = c && c.pin_mismatch === true;
  if (!broken.length && !mismatch) return "";
  const reasons = [];
  if (broken.length) {
    reasons.push(
      `<b>${broken.length} 条链缺少有效的证书指纹</b> —— 请复制最新配对码更新证书固定。` +
        `若真实握手提示以下错误，也应核对远端证书是否变化：` +
        `<span class="mono">no certificate matches the pinned hash</span>。`
    );
  }
  if (mismatch) {
    reasons.push(
      `<b>旧版证书状态提示</b> —— 请重新验证各远端链路；本机 pin 不用于判断远端身份 (本机指纹: ` +
        `<span class="mono">${esc(String((c && c.exit_pin) || "").slice(0, 16))}…</span>)。`
    );
  }
  return `<div class="banner bad mt-3" id="chain-pin-banner">
      <span class="ico">!</span>
      <span>${reasons.join("<br>")}<br>
        <b>怎么修:</b> 在入口端点对应卡片上的「重新配对」，先到落地端复制现有配对码
        拿一份最新的配对码, 粘入更新窗口即可保留原节点身份与端口。
        落地端自己的订阅与其它节点完全不受影响。</span>
    </div>`;
}

/* 链式代理卡片顶部的三段式拓扑: 客户端 → 本机入口 → 落地端。
 * 没接链时画成虚线空位, 让"还没连上"这件事一眼可见。 */
function renderChainPath(d) {
  const el = $("#chain-path");
  if (!el) return;
  const c = d.chain || {};
  const ex = c.exit || {};
  const all = c.entries || [];
  // 拓扑只画"活着"的那条链: 优先默认出口, 其次是第一条启用中的; 全停用就别画成通的
  const live = all.filter((x) => x.enabled);
  const e = live.find((x) => x.default_out) || live[0];
  const broken = e && chainHealth(e).state !== "verified"; // Unknown/old results must not light a verified path.
  const probe = (e && e.last_probe) || {};
  const onCount = (d.nodes || []).filter((n) => n.enabled && !n.chain && n.service === "xray").length;
  const emptyMeta = all.length
    ? `已连接的 ${all.length} 条链都处于停用状态 — 在下面打开开关即可恢复`
    : ex.enabled
      ? "本机开着落地端, 等另一台机器接进来"
      : "还没接入落地端 — 在下面粘贴配对码";

  const client = `<div class="hop">
      <span class="who">你的设备</span><span class="id">Clash / sing-box / 手机 App</span>
      <span class="meta">订阅里自动多出链式节点, 不用手写 relay / detour</span></div>`;
  const entry = e
    ? `<div class="hop accent"><span class="who">入口 · 就近加速</span><span class="id">${esc(d.domain)}:${e.local_port}</span>
        <span class="meta">${onCount} 个 Xray 主力节点 · ${esc(chainHealth(e).text)}${
          entryNeedsRepair(e) ? " · <b>证书固定待修复</b>" : ""
        }</span></div>`
    : `<div class="hop empty"><span class="who">入口 · 就近加速</span><span class="id">${esc(d.domain)}</span>
        <span class="meta">${emptyMeta}</span></div>`;
  const exitHop = e
    ? `<div class="hop"><span class="who">落地 · ${esc(e.label || "出口")}</span><span class="id">${esc(e.host)}:${e.port}</span>
        <span class="meta">${broken ? "上次出口 IP" : "验证出口 IP"} ${esc(probe.exit_ip || "未探测")}${
          probe.tcp_ms ? " · 链路 " + Math.round(probe.tcp_ms) + "ms" : ""
        } · 内层 ${e.transport === "hysteria2" ? "QUIC" : "Reality"}${e.default_out ? " · 已设为默认出口" : ""}${
          entryNeedsRepair(e) ? ' · <b>证书固定待修复</b>' : ""
        }</span></div>`
    : `<div class="hop empty"><span class="who">落地 · 出口</span><span class="id">—</span>
        <span class="meta">${ex.enabled ? "本机可当别人的出口, 端口 " + ex.port : "本机既没接入也没开启落地端"}</span></div>`;

  el.innerHTML =
    client +
    `<div class="wire${e && !broken ? "" : " off"}"><i></i><span>${e ? "VLESS Reality" : "未接链"}</span><span class="mono">${e ? e.local_port + "/tcp" : ""}</span></div>` +
    entry +
    `<div class="wire${e && !broken ? "" : " off"}"><i></i><span>${
      e && e.transport === "hysteria2" ? "QUIC/UDP" : "专用凭据"
    }</span><span class="mono">${
      e ? (e.transport === "hysteria2" ? e.hy_port + "/udp" : e.port + "/tcp") : ""
    }</span></div>` +
    exitHop;
}

function renderChainLandings(d) {
  const el = $("#chain-landings");
  if (!el) return;
  const live = ((d.chain && d.chain.entries) || []).filter((x) => x.enabled);
  if (live.length < 2) {
    el.innerHTML = "";
    return;
  }
  el.innerHTML = `<div class="chain-landings">${live
    .map((item) => {
      const probe = item.last_probe || {};
      const health = chainHealth(item);
      return `<div class="chain-landing${item.default_out ? " default" : ""}">
        <div class="who">${item.default_out ? "默认出口" : "备用落地"}</div>
        <div class="id">${esc(item.label || item.host)} · ${esc(item.host)}:${item.port}</div>
        <div class="meta">${esc(health.text)}${
          probe.exit_ip ? " · 出口 " + esc(probe.exit_ip) : ""
        } · 本机 ${item.local_port}/tcp</div>
      </div>`;
    })
    .join("")}</div>`;
}

function failoverLabel(mode) {
  return {
    off: "固定走默认出口",
    fallback: "默认出口故障时切换",
    leastPing: "按最低延迟自动选择",
    leastLoad: "按负载自动均衡",
  }[mode] || "固定走默认出口";
}

function renderChainFailover(d) {
  const el = $("#chain-failover-bar");
  if (!el) return;
  const c = d.chain || {};
  const live = (c.entries || []).filter((x) => x.enabled);
  const mode = c.failover || "off";
  if (live.length < 2) {
    el.innerHTML = "";
    return;
  }
  const hasDefault = live.some((x) => x.default_out);
  const failoverFrom = c.failover_from
    ? (c.entries || []).find((x) => x.id === c.failover_from)
    : null;
  const failoverNotice = failoverFrom
    ? `<div class="banner info mt-2"><span class="ico">i</span><span>原默认出口「${esc(
        failoverFrom.label || failoverFrom.host
      )}」此前探测失败，已自动故障转移至当前默认出口。</span></div>`
    : "";
  const note = hasDefault
    ? `当前: ${esc(failoverLabel(mode))}。fallback 只在默认出口不通时改道；leastPing / leastLoad 可能更换出口 IP。`
    : "请先将下方某条落地设为「默认出口」，多落地策略才会对本机主力节点生效。";
  el.innerHTML = `<div class="chain-failover-bar">
    <div class="field">
      <label for="chain-page-failover">多落地策略</label>
      <select id="chain-page-failover"${hasDefault ? "" : " disabled"}>
        <option value="off"${mode === "off" ? " selected" : ""}>固定走默认出口</option>
        <option value="fallback"${mode === "fallback" ? " selected" : ""}>默认出口故障时切换</option>
        <option value="leastPing"${mode === "leastPing" ? " selected" : ""}>按最低延迟自动选择</option>
        <option value="leastLoad"${mode === "leastLoad" ? " selected" : ""}>按负载自动均衡</option>
      </select>
    </div>
    <p class="note m-0">${note}</p>
  </div>${failoverNotice}`;
}

function chainExitCard(d, ex, c) {
  const pin = String((c && c.exit_pin) || "");
  const mismatch = !!(c && c.pin_mismatch === true);
  // Compatibility hint from older backends; do not infer remote identities here.
  const pinWarn = mismatch
    ? `<div class="banner info mt-3" id="chain-exit-pin-warn"><span class="ico">i</span>
        <span>旧版 pin 状态需要重新核对。本机指纹 <span class="mono">${esc(pin.slice(0, 16))}…</span>
        仅用于本机作为落地端的身份；远端证书由各链路握手独立验证。</span></div>`
    : "";
  const head = `<div class="row-between">
      <span class="name card-title">
        <span class="badge trojan">落地端</span>本机对外当出口</span>
      ${ex.enabled ? '<span class="badge vless">已开启</span>' : '<span class="badge hysteria">未开启</span>'}
      ${mismatch ? '<span class="badge hysteria">入口端 pin 待重新配对</span>' : ""}
    </div>`;
  if (!ex.enabled) {
    return `<div class="card" id="chain-exit-card">${head}${pinWarn}
      <div class="note mt-3 mb-3">
        开启后本机会多一个<b>专用入站</b> (独立凭据, 与订阅里那份互不影响), 供另一台机器把本机当出口用。
        客户端最终看到的出口 IP 就是这台服务器。</div>
      <div class="adv-grid">
        <div class="field"><label for="chain-exit-port">落地端口 (TCP)</label>
          <input class="mono" id="chain-exit-port" value="${ex.port || 8447}" inputmode="numeric"></div>
        <div class="field"><label for="chain-exit-label">名称 (给对方看, 可留空)</label>
          <input id="chain-exit-label" value="${escAttr(ex.label || "")}"
            placeholder="${escAttr(d.domain)}" spellcheck="false"></div>
      </div>
      <div class="adv-grid">
        <div class="field"><label for="chain-exit-hyport">内层 QUIC 端口 (UDP, 可留空)</label>
          <input class="mono" id="chain-exit-hyport" value="${ex.hy_port || 8448}" inputmode="numeric"></div>
        <div class="field"><label>内层传输</label>
          <label class="chk m-0"><input type="checkbox" id="chain-exit-hy"
            ${ex.hy_enabled ? "checked" : ""}> 同时开放内层 QUIC (Hysteria 2)</label></div>
      </div>
      <div class="note mb-3">
        内层 QUIC 是给跨洋链路的: 默认的 Reality 内层是 TCP over TCP, 长肥管道上
        拥塞窗口爬得慢; 换 UDP 后没有双层重传互相拖累 (需要在安全组放行这个 UDP 端口)。</div>
      ${
        ex.hy_available
          ? ""
          : `<div class="note mb-3">本机还没装 <b>hysteria</b> 二进制 —— 勾了内层 QUIC 也起不来
             (那半个 UDP 端口不会有任何东西在监听)。装上之后再回来「保存并应用」一次即可, 配对码不用换。</div>`
      }
      <div class="row mt-1">
        <button class="btn small" id="btn-chain-exit-gen">生成配对码</button>
        <span class="muted fs-sm">生成后把配对码贴到入口端服务器</span>
      </div>
    </div>`;
  }
  const code = ex.code || "";
  return `<div class="card" id="chain-exit-card">${head}${pinWarn}
    <div class="note mt-3 mb-3">
      把这行配对码贴到入口端服务器的「连接到落地服务器」里, 它就会把本机的出口当自己的出口。</div>
    <div class="qr-link mono" id="chain-exit-code" title="${escAttr(code)}">${esc(code)}</div>
    <div class="row mt-3">
      <button class="btn ghost small" id="btn-chain-exit-copy">复制配对码</button>
      <button class="btn ghost small" id="btn-chain-exit-qr">二维码</button>
      <button class="btn ghost small" id="btn-chain-exit-rotate">重新生成</button>
      <button class="btn ghost small danger" id="btn-chain-exit-off">关闭落地端</button>
    </div>
    <div class="divider"></div>
    <div class="kv"><span class="k">落地端口</span><span class="mono">${ex.port} / tcp</span></div>
    <div class="kv"><span class="k">内层 QUIC</span><span class="mono">${
      ex.hy_enabled
        ? ex.hy_port + " / udp · " + (ex.hy_running ? "监听中" : "未在监听")
        : "未开启 (内层走 Reality/TCP)"
    }${ex.hy_enabled ? ` <button class="btn ghost small" id="btn-chain-exit-hy-off">关闭</button>` : ""}</span></div>
    <div class="kv"><span class="k">专用凭据</span><span class="mono">${esc(ex.credential || "")}… <span class="muted">与订阅凭据分开, 可单独作废</span></span></div>
    ${
      pin
        ? `<div class="kv"><span class="k">证书指纹 (pin)</span><span class="mono" title="${escAttr(pin)}">${esc(
            pin.slice(0, 24)
          )}${pin.length > 24 ? "…" : ""}${
            mismatch ? ' <span class="badge hysteria">入口端存的不是它</span>' : ""
          }</span></div>`
        : ""
    }
    ${ex.label ? `<div class="kv"><span class="k">名称</span><span>${esc(ex.label)}</span></div>` : ""}
    <div class="kv"><span class="k">开启时间</span><span>${esc(fmtTime(ex.created_at))}</span></div>
    <div class="kv"><span class="k">已连接入口</span><span>${
      (c.exit_peers || []).length
        ? (c.exit_peers || [])
            .map(
              (p) =>
                `<span class="mono">${esc(p.host)}</span>${
                  p.transport === "hysteria2" ? ' <span class="badge hysteria fs-xs">QUIC</span>' : ""
                }`
            )
            .join(" · ")
        : "当前没有入口连着"
    }</span></div>
    <div class="kv"><span class="k">级联转发</span><span><label class="chk m-0"><input type="checkbox" id="chain-exit-cascade"${
      ex.cascade ? " checked" : ""
    }> 允许经本机默认出口继续下一跳</label></span></div>
    ${
      ex.hy_enabled
        ? ""
        : `<div class="row mt-3">
      <input class="mono w-110" id="chain-exit-hyport" value="${ex.hy_port || 8448}" inputmode="numeric">
      <button class="btn ghost small" id="btn-chain-exit-hy-on">开放内层 QUIC (UDP)</button>
      <span class="muted fs-sm">开启后要重新把配对码贴到入口端</span>
    </div>`
    }
    <div class="divider"></div>
    <div class="row-between">
      <span class="k">多入口独立授权 (${(ex.grants || []).length})</span>
      <span class="muted fs-xs">每台入口服务器独立凭据，可单独吊销</span>
    </div>
    <div class="row mt-2">
      <input id="chain-exit-grant-name" placeholder="例如 香港入口" spellcheck="false">
      <button class="btn ghost small" id="btn-chain-exit-grant-add">新增入口授权</button>
    </div>
    ${
      (ex.grants || []).length
        ? `<div class="mt-2">${(ex.grants || [])
            .map(
              (g) => `<div class="grant-item mt-2" data-grant-id="${escAttr(g.id)}">
                <div class="kv">
                  <span><b>${esc(g.name)}</b> <span class="mono muted">${esc(g.credential || "")}…</span></span>
                  <span class="row">
                    <button class="btn ghost small" data-grant-copy="${escAttr(g.id)}">复制</button>
                    <button class="btn ghost small" data-grant-rotate="${escAttr(g.id)}">轮换</button>
                    <button class="btn ghost small danger" data-grant-del="${escAttr(g.id)}">吊销</button>
                  </span>
                </div>
                ${
                  g.code
                    ? `<div class="qr-link mono mt-1" data-grant-code="${escAttr(g.id)}" title="点击复制或直接选中该入口独立配对码">${esc(g.code)}</div>`
                    : ""
                }
              </div>`
            )
            .join("")}</div>`
        : ""
    }
    <div class="note mt-2">配对码等同凭据: 谁拿到都能把本机当出口用, 别公开发布; 万一泄露点「重新生成」即可
      (旧码暂时停用；90 秒内确认后保留新码，超时恢复旧授权)。对方连不上, 多半是云安全组没放行
      <span class="mono">${ex.port}/tcp</span>${ex.hy_enabled ? ` 或 <span class="mono">${ex.hy_port}/udp</span>` : ""}。</div>
  </div>`;
}

function chainPeerCard(d, entries) {
  return `<div class="card" id="chain-peer-card">
    <div class="row-between">
      <span class="name card-title">
        <span class="badge vless">入口端</span>连接到落地服务器</span>
      <span class="note">已连接 ${entries.length} 条</span>
    </div>
    <div class="field mt-3">
      <label for="chain-code">配对码 (在落地服务器面板「链式代理 → 落地端」里生成)</label>
      <textarea class="mono" id="chain-code" rows="3" spellcheck="false"
        placeholder="ZPC1~… 整段粘贴, 别只复制一部分"></textarea>
    </div>
    <div class="adv-grid">
      <div class="field"><label for="chain-label">名称 (可留空, 默认用落地地址)</label>
        <input id="chain-label" placeholder="例如 美国落地" spellcheck="false"></div>
      <div class="field"><label for="chain-local-port">本机对外端口 (留空自动分配)</label>
        <input class="mono" id="chain-local-port" placeholder="自动" inputmode="numeric"></div>
    </div>
    <div class="field"><label for="chain-transport">内层传输 (两台服务器之间那一跳)</label>
      <select id="chain-transport">
        <option value="reality">Reality / TCP (默认, 免证书抗封锁)</option>
        <option value="hysteria2" id="chain-transport-quic">QUIC / Hysteria 2 (UDP, 需实测线路表现)</option>
      </select>
      <div class="muted fs-xs mt-1" id="chain-transport-hint">
        粘贴配对码后这里会告诉你能不能选 QUIC。</div>
    </div>
    <label class="chk mt-1"><input type="checkbox" id="chain-default-out">
      设为默认出口: 客户端默认走这条链; 主力节点仍从本机出网, 可随时切回入口</label>
    <div class="row mt-4">
      <button class="btn small" id="btn-chain-connect">连接并测试</button>
      <span class="muted fs-sm">会真的穿过去出一次网并读回落地出口 IP (约 3-10 秒)</span>
    </div>
  </div>`;
}

function chainEntryCard(d, e) {
  const p = e.last_probe || {};
  const repair = entryNeedsRepair(e);
  const health = chainHealth(e);
  let probe;
  if (e.probe_current === false || (p.ts && Date.now() / 1000 - p.ts > 300) || e.enabled === false) {
    probe = `<span class="ping other">历史结果</span><span class="muted fs-sm">${esc(health.text)}${p.ts ? " · 上次检测 " + esc(fmtTime(p.ts)) : ""}；请在启用后重新验证。</span>`;
  } else if (!p.ts && !p.detail) {
    probe = `<span class="note">还没测过这条链 —— 点「测速」跑一次真实出口往返。</span>`;
  } else if (p.probe_ok === false) {
    // 环境不允许探测 (本机没有 xray 二进制): 这不是"链不通", 别标成红的
    probe = `<span class="ping other">未测得</span>
      <span class="muted fs-sm">${esc(p.detail || "")}${
        p.ts ? " · " + esc(fmtTime(p.ts)) : ""
      }</span>`;
  } else {
    const cls = p.ok ? "ok" : "bad";
    const head = p.ok ? `出口 IP ${esc(p.exit_ip || "?")}` : "不通";
    // 链路 RTT (入口→落地这一次 TCP 握手) 与"整段探测耗时"分开: 前者才是用户
    // 体感的那一跳, 后者含起临时客户端 + 经链问一次回显服务, 天然是秒级。
    const rtt = p.tcp_ms
      ? `<span class="ping other" title="入口→落地这一跳的 TCP 握手耗时">链路 ${Math.round(p.tcp_ms)}ms</span>`
      : "";
    const cost = p.ms ? ` · 探测用时 ${(p.ms / 1000).toFixed(1)}s` : "";
    probe = `<span class="ping ${cls}">${esc(head)}</span>${rtt}
      <span class="muted fs-sm">${esc(p.detail || "")}${cost}${
        p.ts ? " · " + esc(fmtTime(p.ts)) : ""
      }</span>`;
  }
  return `<div class="card chain-entry${repair ? " pin-broken" : ""}"${
    repair ? ' data-pin-broken="1"' : ""
  }>
    <div class="top">
      <span class="name"><span class="badge hysteria">链式</span><span class="nm">${esc(
        e.label || e.host
      )}</span>${e.default_out ? '<span class="badge trojan">默认出口</span>' : ""}${
        repair ? '<span class="badge hysteria">证书指纹待修复</span>' : ""
      }</span>
      <label class="switch"><input type="checkbox" aria-label="启用 ${escAttr(e.label || e.host)}" data-chain-toggle="${escAttr(e.id)}" ${
        e.enabled ? "checked" : ""
      }><span class="slider"></span></label>
    </div>
    <div class="meta">经落地 ${esc(e.host)}:${e.port} · 内层 ${
      e.transport === "hysteria2"
        ? `QUIC/UDP ${e.hy_port}${e.hy_bw ? " · Brutal " + e.hy_bw + "M" : ""}`
        : "Reality/TCP"
    } · SNI ${esc(e.sni || "")}</div>
    ${
      repair
        ? `<div class="banner bad mt-2" id="chain-pin-warn-${escAttr(e.id)}">
        <span class="ico">!</span>
        <span><b>这条链的证书固定未就绪</b> —— 配对码缺少有效的远端证书指纹。
        请用带指纹的新码更新；真实握手仍会独立校验远端身份 (客户端日志: <span class="mono">no certificate
        matches the pinned hash</span>)。点「重新配对」粘贴最新配对码，验证后原地更新。</span></div>`
        : ""
    }
    ${
      e.enabled && e.transport === "hysteria2" && e.hy_ready === false
        ? `<div class="note">内层 QUIC 客户端没在跑 —— 点「重新应用」或看程序日志; 这条链现在多半是断的。</div>`
        : ""
    }
    <div class="addr mono">${esc(d.domain)}:${e.local_port} <span class="dot ${
      health.state === "verified" ? "running" : health.state === "failed" ? "failed" : health.state === "off" ? "off" : "other"
    }"></span> <span class="muted">${e.enabled ? "已启用 · " : ""}${esc(health.text)}</span>${
      e.enabled ? ` <span class="badge hysteria fs-xs">订阅里有它</span>` : ""
    }</div>
    <div class="ce-foot">
      <div class="ce-probe">${probe}</div>
      <div class="actions">
        <button class="btn ghost small" data-chain-probe="${escAttr(e.id)}">测速</button>
        <button class="btn small" data-chain-repair="${escAttr(e.id)}">${repair ? "重新配对" : "更新配对码"}</button>
        <button class="btn ghost small" data-chain-rename="${escAttr(e.id)}">重命名</button>
        ${
          e.has_quic || e.transport === "hysteria2"
            ? `<button class="btn ghost small" data-chain-transport="${escAttr(e.id)}">${
                e.transport === "hysteria2" ? "改回 Reality 内层" : "改用 QUIC 内层"
              }</button>`
            : ""
        }
        ${
          e.transport === "hysteria2"
            ? `<button class="btn ghost small" data-chain-bw="${escAttr(e.id)}">带宽设置</button>`
            : ""
        }
        <button class="btn ghost small" data-chain-default="${escAttr(e.id)}" data-on="${
          e.default_out ? "1" : "0"
        }">${e.default_out ? "取消默认出口" : "设为默认出口"}</button>
        <button class="btn ghost small danger" data-chain-del="${escAttr(e.id)}">断开</button>
      </div>
    </div>
  </div>`;
}


function bindChainExit(ex, c) {
  if (!ex.enabled) {
    const btn = $("#btn-chain-exit-gen");
    if (btn) btn.onclick = () => applyAction("POST", "/api/chain/exit", {
      action: "generate",
      port: parseInt($("#chain-exit-port").value, 10) || undefined,
      label: $("#chain-exit-label").value.trim(),
      hy_enabled: $("#chain-exit-hy").checked,
      hy_port: parseInt($("#chain-exit-hyport").value, 10) || undefined,
    }, btn, "生成中…");
    return;
  }
  // 已经开着落地端时, 内层 QUIC 可以单独开关 (不轮换凭据, 只是多一个 UDP 监听 /
  // 少一个 UDP 监听)。开了之后配对码会从 v1 变 v3, 得重新贴到入口端才生效。
  const hyOn = $("#btn-chain-exit-hy-on");
  if (hyOn)
    hyOn.onclick = () =>
      applyAction(
        "POST",
        "/api/chain/exit",
        { action: "generate", hy_enabled: true, hy_port: parseInt($("#chain-exit-hyport").value, 10) || undefined },
        hyOn,
        "开启中…"
      );
  const hyOff = $("#btn-chain-exit-hy-off");
  if (hyOff)
    hyOff.onclick = () =>
      openConfirm({
        title: "关闭内层 QUIC?",
        okLabel: "关闭 (QUIC 密码作废)",
        html: `<div class="qr-sub">落地端的 UDP 监听会下线, 用 QUIC 内层的入口端
          会立刻断链 (改回 Reality 内层即可恢复)。<br>本机的 Reality 落地入站与自己的订阅完全不受影响。</div>`,
        onOk: () =>
          applyAction("POST", "/api/chain/exit", { action: "generate", hy_enabled: false }, hyOff, "关闭中…"),
      });
  const code = ex.code || "";
  $("#btn-chain-exit-copy").onclick = () => copyText(code);
  $("#btn-chain-exit-qr").onclick = () =>
    openQr({
      title: "落地端配对码",
      sub: `在入口端服务器面板粘贴, 端口 ${ex.port}/tcp`,
      link: code,
      svg: "/api/chain/exit/qr?img=svg",
      png: "/api/chain/exit/qr?size=8",
      file: "zeroproxy-chain-exit.png",
    });
  const peers = (c && c.exit_peers) || [];
  const peerNote = peers.length
    ? `当前有 ${peers.length} 个入口连着: ${peers.map((p) => esc(p.host)).join("、")}。`
    : "当前没有读到入口连接。";
  $("#btn-chain-exit-rotate").onclick = () =>
    openConfirm({
      title: "重新生成配对码?",
      okLabel: "重新生成 (旧的作废)",
      html: `<div class="qr-sub">${peerNote}<br>已经连上本机的入口服务器会<b>立刻断链</b>,
        需要拿新配对码重新连接一次。请在 90 秒内确认保留，超时会恢复旧凭据。<br>本机自己的订阅凭据 / 节点 / 客户端配置完全不受影响。</div>`,
      onOk: () => applyAction("POST", "/api/chain/exit", { action: "rotate" }, $("#btn-chain-exit-rotate"), "生成中…"),
    });
  $("#btn-chain-exit-off").onclick = () =>
    openConfirm({
      title: "关闭落地端?",
      okLabel: "关闭 (配对码作废)",
      html: `<div class="qr-sub">${peerNote}<br>本机的落地入站会下线, 配对码暂时停用;
        已连接的入口服务器那条链会不通。<br>随时可以再点「生成配对码」重新开启 —— 端口沿用原来的,
        凭据会重新生成 (确认保留后旧配对码失效；超时回滚会恢复旧授权)。</div>`,
      onOk: () => applyAction("POST", "/api/chain/exit", { action: "disable" }, $("#btn-chain-exit-off"), "关闭中…"),
    });
  const cascadeChk = $("#chain-exit-cascade");
  if (cascadeChk) {
    cascadeChk.onchange = () =>
      applyAction("POST", "/api/chain/exit", { action: "generate", cascade: cascadeChk.checked }, null);
  }
  const grantAddBtn = $("#btn-chain-exit-grant-add");
  if (grantAddBtn) {
    grantAddBtn.onclick = () => {
      const inp = $("#chain-exit-grant-name");
      const name = (inp && inp.value.trim()) || "";
      if (inp) inp.value = "";
      applyAction("POST", "/api/chain/exit/grants", { name }, grantAddBtn, "生成中…", "已生成独立入口授权");
    };
  }
  const grants = ex.grants || [];
  document.querySelectorAll("[data-grant-copy]").forEach((el) => {
    const g = grants.find((x) => x.id === el.dataset.grantCopy);
    if (g) el.onclick = () => copyText(g.code || "");
  });
  document.querySelectorAll("[data-grant-code]").forEach((el) => {
    const g = grants.find((x) => x.id === el.dataset.grantCode);
    if (g) el.onclick = () => copyText(g.code || "");
  });
  document.querySelectorAll("[data-grant-rotate]").forEach((el) => {
    const g = grants.find((x) => x.id === el.dataset.grantRotate);
    if (!g) return;
    el.onclick = () =>
      openConfirm({
        title: `轮换「${g.name}」的独立授权?`,
        okLabel: "轮换此授权",
        html: `<div class="qr-sub">仅该入口服务器的配对码会失效，其它入口服务器与本机主配对码完全不受影响。</div>`,
        onOk: () => applyAction("POST", `/api/chain/exit/grants/${g.id}/rotate`, {}, el, "轮换中…"),
      });
  });
  document.querySelectorAll("[data-grant-del]").forEach((el) => {
    const g = grants.find((x) => x.id === el.dataset.grantDel);
    if (!g) return;
    el.onclick = () =>
      openConfirm({
        title: `吊销「${g.name}」的独立授权?`,
        okLabel: "吊销此授权",
        html: `<div class="qr-sub">仅该入口服务器将断开连接，其它入口服务器完全不受影响。</div>`,
        onOk: () => applyAction("DELETE", `/api/chain/exit/grants/${g.id}`, undefined, el, "吊销中…"),
      });
  });
}

/* 连接: 400 + needs_force 表示"链路测试没通过", 让用户看清楚原因再决定要不要硬加 */
async function connectChain(force) {
  const btn = $("#btn-chain-connect");
  await waitPendingApply();
  const code = $("#chain-code").value.trim();
  if (!code) { toast("先把落地端的配对码粘进来"); return; }
  const localPort = parseInt($("#chain-local-port").value, 10);
  const payload = {
    code,
    label: $("#chain-label").value.trim(),
    local_port: Number.isNaN(localPort) ? null : localPort,
    transport: $("#chain-transport") ? $("#chain-transport").value : "reality",
    default_out: $("#chain-default-out").checked,
    force: !!force,
  };
  btn.disabled = true;
  btn.textContent = force ? "强制连接中…" : "连接并测试中…";
  S.opBusy += 1;
  try {
    let body;
    try {
      body = await api("/api/chain/entries", {
        method: "POST",
        timeoutMs: 240000,
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
    } catch (e) {
      if (e.dropped) {
        if (await reportDroppedChange(e)) clearChainForm();
        return;
      }
      if (e.body?.needs_force) {
        btn.disabled = false;
        btn.textContent = "连接并测试";
        openConfirm({
          title: "链路测试没通过, 仍然添加?",
          okLabel: "仍然添加",
          html: `<div class="qr-sub">真实握手 / 出口往返失败:<br>
            <span class="mono">${esc(e.message)}</span><br><br>
            常见原因: 落地端安全组或防火墙没放行配对码里的端口; 落地端已关闭 / 配对码被轮换过;
            配对码复制不完整。<br>
            仍然添加的话, 这条链在客户端那边多半连不通 (但可以稍后修好落地端再点「测速」复验)。</div>`,
          onOk: () => connectChain(true),
        });
        return;
      }
      throw e;
    }
    // 先把表单清空再重绘: 草稿保护会把"正在编辑的输入"原样放回来, 不清就成了"粘进去的码还在"
    clearChainForm();
    const steps = await settleApply(body);
    const probe = steps.find((s) => s.probe_observation || s.name.indexOf("链路测试") === 0) || {};
    if (probe.skipped) {
      toast(confirmationNotice("已添加; 本机缺少 xray 二进制, 没能做链路测试 —— 可在保留变更后点「测速」复验"));
    } else if (probe.probe_ok === false || probe.ok === false) {
      toast(confirmationNotice("已添加, 但链路测试没通过: " + String(probe.detail || "").slice(0, 60)));
    } else {
      toast(confirmationNotice("链路已接通, 订阅里已多出这个节点"));
    }
  } catch (e) {
    toast("连接失败: " + e.message);
  } finally {
    if (document.body.contains(btn)) { btn.disabled = false; btn.textContent = "连接并测试"; }
    S.opBusy -= 1;
  }
}

function clearChainForm() {
  $("#chain-code").value = "";
  $("#chain-label").value = "";
  $("#chain-local-port").value = "";
  $("#chain-default-out").checked = false;
}

function bindChainPeer() {
  const btn = $("#btn-chain-connect");
  if (btn) btn.onclick = () => connectChain(false);
  const box = $("#chain-code");
  if (box) {
    box.addEventListener("input", updateChainTransportHint);
    updateChainTransportHint();
  }
}

/* 配对码的前端"预览": 只用来判断落地端有没有开内层 QUIC, 决定下拉框能不能选。
 * 真正的校验仍然在服务端 (checksum / 字段合法性)。 */
export function chainCodeInfo(code) {
  const parts = (code || "").trim().split("~");
  if (parts.length !== 3 || parts[0] !== "ZPC1") return null;
  try {
    const b64 = parts[1].replace(/-/g, "+").replace(/_/g, "/");
    const padded = b64 + "=".repeat((4 - (b64.length % 4)) % 4);
    const bytes = Uint8Array.from(atob(padded), (c) => c.charCodeAt(0));
    const info = JSON.parse(new TextDecoder().decode(bytes));
    return info && typeof info === "object" ? info : null;
  } catch (e) {
    return null;
  }
}

function updateChainTransportHint() {
  const sel = $("#chain-transport");
  const hint = $("#chain-transport-hint");
  const opt = $("#chain-transport-quic");
  if (!sel || !hint || !opt) return;
  const info = chainCodeInfo($("#chain-code").value);
  const hasCreds = !!(info && info.y && info.y.p && info.y.w);
  const hasPin = !!(info && info.y && typeof info.y.c === "string" && /^[0-9a-f]{64}$/i.test(info.y.c));
  const localHy = !!((((S.dash || {}).chain || {}).exit || {}).hy_available);
  const quic = hasCreds && hasPin && localHy;
  opt.disabled = !quic;
  opt.textContent = quic
    ? "QUIC / Hysteria 2 (UDP, 需实测线路表现)"
    : !hasCreds
      ? "QUIC / Hysteria 2 (UDP) —— 需要落地端开启内层 QUIC"
      : !hasPin
        ? "QUIC / Hysteria 2 (UDP) —— 旧版配对码缺少证书指纹"
        : "QUIC / Hysteria 2 (UDP) —— 本机缺少 hysteria 二进制";
  if (hasCreds && !hasPin) {
    hint.textContent =
      "这份配对码来自旧版落地端，缺少 QUIC 证书指纹，请升级落地端后复制新配对码。";
  } else if (hasCreds && !localHy) {
    hint.textContent =
      "这份配对码支持 QUIC, 但本机没有 hysteria 二进制 —— 内层 QUIC 由它承载, 连接会被服务端拒绝。装上 hysteria 之后再来选它。";
  } else if (quic) {
    hint.textContent = "落地端开了内层 QUIC —— 可以选择 QUIC (UDP)，实际速度需按当前线路测试。";
  } else if (!hasCreds && !info) {
    hint.textContent =
      "粘贴配对码后这里会告诉你能不能选 QUIC。要用 QUIC, 得先在落地端勾选「同时开放内层 QUIC (Hysteria 2)」再生成配对码。";
  } else if (!hasCreds) {
    hint.textContent =
      "这份配对码里没有 QUIC 凭据 —— 落地端生成时没勾「同时开放内层 QUIC」。想要 QUIC: 在落地端填好内层 QUIC 端口并勾上它, 重新生成配对码, 再回到这里粘贴。";
  }
  if (sel.value === "hysteria2" && !quic) sel.value = "reality";
}

function bindChainEntries(entries) {
  document.querySelectorAll("[data-chain-toggle]").forEach((el) =>
    (el.onchange = () =>
      applyAction("POST", `/api/chain/entries/${el.dataset.chainToggle}`, { enabled: el.checked }, null))
  );
  document.querySelectorAll("[data-chain-probe]").forEach((el) =>
    (el.onclick = () =>
      applyAction("POST", `/api/chain/entries/${el.dataset.chainProbe}/probe`, {}, el, "测速中…"))
  );
  document.querySelectorAll("[data-chain-transport]").forEach((el) =>
    (el.onclick = () => {
      const entry = entries.find((e) => e.id === el.dataset.chainTransport) || {};
      const toQuic = entry.transport !== "hysteria2";
      const doIt = () =>
        applyAction(
          "POST",
          `/api/chain/entries/${el.dataset.chainTransport}`,
          { transport: toQuic ? "hysteria2" : "reality" },
          el,
          "切换中…"
        );
      openConfirm({
        title: toQuic ? `把「${entry.label || entry.host}」的内层换成 QUIC?` : `把内层换回 Reality?`,
        okLabel: toQuic ? "改用 QUIC 内层" : "改回 Reality 内层",
        html: toQuic
          ? `<div class="qr-sub">这两台机器之间那一跳改成 <b>Hysteria 2 (QUIC/UDP)</b>:
              跨洋链路上不再有两层 TCP 互相拖累, 实际速度取决于线路丢包、拥塞与运营商策略，请切换后实测。<br>
              落地端要放行配对码里的那个 UDP 端口; 切换会重启内核, 客户端连接会瞬断。</div>`
          : `<div class="qr-sub">换回 <b>Reality (TCP)</b> 内层: 免证书、
              可在 UDP 受限时使用，请切换后重新验证。切换会重启内核。</div>`,
        onOk: doIt,
      });
    })
  );
  document.querySelectorAll("[data-chain-default]").forEach((el) =>
    (el.onclick = () => {
      const on = el.dataset.on !== "1";
      const entry = entries.find((e) => e.id === el.dataset.chainDefault) || {};
      const doIt = () =>
        applyAction("POST", `/api/chain/entries/${el.dataset.chainDefault}`, { default_out: on }, el);
      if (!on) return doIt();
      openConfirm({
        title: `把「${entry.label || entry.host}」设为默认出口?`,
        okLabel: "设为默认出口",
        html: `<div class="qr-sub">客户端默认路径会走这台落地服务器。主力节点仍从本机出网,
          可在客户端切到「入口直出」或手选主力节点回到入口网络。<br>
          分流模板里的广告 / 私有地址拦截规则优先级更高, 不受影响。</div>`,
        onOk: doIt,
      });
    })
  );
  document.querySelectorAll("[data-chain-rename]").forEach((el) =>
    (el.onclick = () => {
      const entry = entries.find((e) => e.id === el.dataset.chainRename) || {};
      openConfirm({
        title: "修改链式节点名称",
        okLabel: "保存名称",
        html: `<div class="field"><label for="chain-rename-input">显示名称</label>
          <input id="chain-rename-input" value="${escAttr(entry.label || "")}" placeholder="${escAttr(entry.host || "")}" spellcheck="false"></div>`,
        onOk: () => {
          const label = $("#chain-rename-input").value.trim();
          if (!label) { toast("名称不能为空"); return; }
          return applyAction("POST", `/api/chain/entries/${el.dataset.chainRename}`, { label }, el, "保存中…");
        },
      });
    })
  );
  document.querySelectorAll("[data-chain-bw]").forEach((el) =>
    (el.onclick = () => {
      const entry = entries.find((e) => e.id === el.dataset.chainBw) || {};
      openConfirm({
        title: "设置 QUIC 内层带宽",
        okLabel: "应用带宽",
        html: `<div class="qr-sub">填 0 表示关闭 Brutal 并回到默认 BBR；填写正整数（如 200）表示启用 Brutal 声明带宽（Mbps）。</div>
          <div class="field mt-2"><label for="chain-bw-input">声明带宽 (Mbps)</label>
          <input class="mono" id="chain-bw-input" value="${Number(entry.hy_bw || 0)}" inputmode="numeric"></div>`,
        onOk: () => {
          const bw = parseInt($("#chain-bw-input").value, 10);
          if (Number.isNaN(bw) || bw < 0 || bw > 10000) { toast("带宽需在 0–10000 Mbps 之间"); return; }
          return applyAction("POST", `/api/chain/entries/${el.dataset.chainBw}`, { hy_bw: bw }, el, "应用中…");
        },
      });
    })
  );
  document.querySelectorAll("[data-chain-repair]").forEach((el) =>
    (el.onclick = () => {
      const entry = entries.find((e) => e.id === el.dataset.chainRepair) || {};
      const localHy = !!((((S.dash || {}).chain || {}).exit || {}).hy_available);
      const canSwitchQuic = entry.transport !== "hysteria2" && localHy;
      openConfirm({
        title: `重新配对「${entry.label || entry.host}」?`,
        okLabel: "验证并更新",
        html: `<div class="qr-sub">在落地端复制最新配对码。将先验证新连接，再更新凭据；
          节点身份、本机端口、名称和默认出口设置保留。验证失败时保留原条目。<br>
          继续使用当前内层 ${entry.transport === "hysteria2" ? "QUIC" : "Reality"}。
          ${entry.default_out ? "此条目为默认出口，客户端默认路径会跟随新配对码的落地出网。<br>" : ""}
          不必为了复制配对码而轮换落地端共享凭据，轮换会影响其它入口。</div>
          <label for="chain-repair-code">新的配对码</label>
          <textarea id="chain-repair-code" rows="4" spellcheck="false" placeholder="ZPC1~…"></textarea>
          ${
            canSwitchQuic
              ? `<label class="chk mt-2"><input type="checkbox" id="chain-repair-quic"> 同时切换内层为 QUIC (Hysteria 2)</label>`
              : ""
          }`,
        onOk: () => {
          const code = $("#chain-repair-code").value.trim();
          if (!code) { toast("配对码为空，原条目未修改"); return; }
          const wantQuic = $("#chain-repair-quic") && $("#chain-repair-quic").checked;
          const body = wantQuic ? { code, transport: "hysteria2" } : { code };
          return applyAction("POST", `/api/chain/entries/${el.dataset.chainRepair}/pair`, body, el, "验证中…", "配对参数已更新，请核对应用结果");
        },
      });
      const codeBox = $("#chain-repair-code");
      $("#confirm-mask").addEventListener("close", () => { codeBox.value = ""; }, { once: true });
    })
  );
  document.querySelectorAll("[data-chain-del]").forEach((el) =>
    (el.onclick = () => {
      const entry = entries.find((e) => e.id === el.dataset.chainDel) || {};
      openConfirm({
        title: `断开「${entry.label || entry.host}」?`,
        okLabel: "断开并删除",
        html: `<div class="qr-sub">本机的链式入站 / 出站 / 路由规则都会删掉,
          订阅里这个节点同时消失。请在 90 秒内确认删除，超时会恢复条目。<br>落地端服务器上的凭据不受影响 (需要时重新贴一次配对码即可)。</div>`,
        onOk: () => applyAction("DELETE", `/api/chain/entries/${el.dataset.chainDel}`, undefined, el, "断开中…"),
      });
    })
  );
}

function bindChainFailover(c) {
  const sel = $("#chain-page-failover");
  if (!sel) return;
  sel.onchange = () => {
    const next = sel.value;
    const cur = (c && c.failover) || "off";
    if (next === cur) return;
    openConfirm({
      title: "切换多落地策略?",
      okLabel: "切换并应用",
      html: `<div class="qr-sub">将多落地高可用策略切换为「${esc(failoverLabel(next))}」。切换会重载 Xray 配置，请在 90 秒内确认保留。</div>`,
      onOk: () => applyAction("POST", "/api/settings", { chain_failover: next }, null, "切换中…"),
      onCancel: () => { sel.value = cur; },
    });
  };
}
