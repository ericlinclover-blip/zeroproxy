/** 面板设置: 管理员账号 / 面板域名 (换域名 = 一次带自动跳转的自动化部署)。
 *
 *  为什么单独一块: 这两件事动的是"面板本身"而不是节点配置 —— 改账号只影响谁能
 *  登进面板 (节点凭据一律不动); 换域名则是一次真正的部署: 重签证书 → 重写
 *  nginx / xray 配置 → 热重载 → 验证 → 把浏览器带到新地址。
 */
import { $, esc, escAttr, toast, copyText } from "../lib/dom.js";
import { fmtTime } from "../lib/format.js";
import { openConfirm } from "../lib/dialog.js";
import { api, sleep, markDisconnected } from "../lib/api.js";
import { S, reloadDash, redrawDash } from "../lib/state.js";
import { renderApplyStrip, waitPendingApply, assertApplyResult } from "../lib/jobs.js";

/** 把用户可能粘进来的整条地址收敛成主机名 (与后端 _normalize_domain 同一套规则)。 */
function normalizeDomain(raw) {
  let text = String(raw || "").trim().toLowerCase();
  text = text.replace(/^[a-z][a-z0-9+.-]*:\/\//, "");
  text = text.split("/")[0].split("?")[0].split("#")[0];
  if (text.includes(":")) text = text.split(":")[0];
  return text.replace(/\.+$/, "");
}

const isIpHost = (h) => /^\d{1,3}(\.\d{1,3}){3}$/.test(String(h || ""));

let _totpSetupDraft = null;
let _totpFreshCodes = null;

export function renderPanel(d) {
  const grid = $("#panel-grid");
  if (!grid) return;
  const note = $("#panel-note");
  if (note) note.textContent = `面板地址 ${d.panel_url || ""}`;
  grid.innerHTML = accountCard(d) + domainCard(d) + totpCard(d) + sessionsAndSubCard(d);
  bindAccount(d);
  bindDomain(d);
  bindTotp(d);
  bindSessionsAndSub(d);
}

/* ---------------- 管理员账号 ---------------- */
function accountCard(d) {
  const home = ((d.system || {}).server || {}).panel_home || "/opt/zeroproxy";
  return `<div class="card">
    <div class="row-between">
      <span class="badge vless">管理员账号</span>
      <button class="btn ghost small" id="btn-logout-others" title="把所有已登录的设备踢下线">退出所有设备</button>
    </div>
    <div class="field mt-3"><label for="acct-user">用户名</label>
      <input id="acct-user" value="${escAttr(d.admin_user || "")}" spellcheck="false" autocomplete="username"></div>
    <div class="field"><label for="acct-now">当前密码 (改任何一项都要先验证)</label>
      <input type="password" id="acct-now" autocomplete="current-password" placeholder="当前登录密码"></div>
    <div class="adv-grid">
      <div class="field"><label for="acct-new">新密码 (留空则不改)</label>
        <input type="password" id="acct-new" autocomplete="new-password" placeholder="至少 6 位"></div>
      <div class="field"><label for="acct-new2">确认新密码</label>
        <input type="password" id="acct-new2" autocomplete="new-password" placeholder="再输一遍"></div>
    </div>
    <div class="note">改密码会把<b>其它设备</b>踢下线 (当前这台保持登录)。节点凭据 (UUID / Trojan 与 Hysteria 口令)
      完全不受影响 —— 客户端不用重新导入订阅。</div>
    <div class="note">忘了密码也不怕: SSH 到服务器输入 <b>z</b> 就能改账号密码 / 在线更新
      (终端快捷管理, 面板登不进去时的兜底入口)。<br>
      <span class="muted">敲 z 提示 command not found 时, 用 <b>${esc(home)}/z</b> —— 同一支命令。</span></div>
    <div class="row mt-3">
      <button class="btn small" id="btn-acct-save">保存账号</button>
      <span class="muted fs-sm" id="acct-hint">用户名 2-32 位字母/数字/_-.</span>
    </div>
  </div>`;
}

function bindAccount(d) {
  const btn = $("#btn-acct-save");
  if (btn) btn.onclick = async () => {
    const username = $("#acct-user").value.trim();
    const current = $("#acct-now").value;
    const next = $("#acct-new").value;
    const again = $("#acct-new2").value;
    if (!current) return toast("请先填当前密码");
    if (next && next !== again) return toast("两次输入的新密码不一致");
    if (username === (d.admin_user || "") && !next) return toast("没有需要修改的内容");
    btn.disabled = true;
    btn.textContent = "保存中…";
    try {
      const res = await api("/api/account", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ current_password: current, username, new_password: next || null }),
      });
      ["#acct-now", "#acct-new", "#acct-new2"].forEach((id) => { $(id).value = ""; delete $(id).dataset.draft; });
      S.dash = res;
      redrawDash(true);        // 整个仪表盘重画: 侧栏的管理员名也跟着换
      toast(res.detail || "已保存" + (res.kicked ? ` (注销其它设备 ${res.kicked} 个)` : ""));
    } catch (e) {
      toast("保存失败: " + e.message);
    }
    const again2 = $("#btn-acct-save");
    if (again2) { again2.disabled = false; again2.textContent = "保存账号"; }
  };
  const out = $("#btn-logout-others");
  if (out) out.onclick = () => openConfirm({
    title: "把所有设备踢下线?",
    okLabel: "全部退出 (含本机)",
    html: `<div class="qr-sub">所有已登录的浏览器 / 手机都会立即失效, 包括当前这一台 —— 之后需要用账号密码重新登录。</div>`,
    onOk: async () => {
      try {
        const r = await api("/api/logout-all", { method: "POST" });
        toast(`已退出全部设备 (${r.cleared || 0} 个会话)`);
        setTimeout(() => location.reload(), 800);
      } catch (e) {
        toast("操作失败: " + e.message);
      }
    },
  });
}

/* ---------------- 面板域名 ---------------- */
function domainCard(d) {
  const current = d.domain || "";
  const curLabel = current
    ? `${esc(current)}${isIpHost(current) ? " <span class=\"muted fs-xs\">(IP 直连, 还没绑域名)</span>" : ""}`
    : "—";
  return `<div class="card">
    <div class="row-between">
      <span class="badge trojan">面板域名</span>
      <span class="muted fs-sm">当前 ${curLabel}</span>
    </div>
    <div class="note mt-3 mb-3">
      换域名会<b>重新签发证书、重写 nginx / xray 配置并热重载</b>, 完成后自动把你带到新地址。<br>
      前提: 新域名的 A 记录已经指向本机, 并且 80 端口能从公网访问 (Let's Encrypt 要验证)。
      失败会尝试恢复原域名与配置，回滚结果会单独显示。
    </div>
    <div class="field"><label for="dom-new">新域名</label>
      <input id="dom-new" placeholder="proxy2.example.com" spellcheck="false" autocapitalize="off"></div>
    <div class="note">换完之后: 订阅地址与节点地址都会变成新域名 (客户端重新导入订阅即可);
      已经发给别的机器的链式配对码里写的是旧域名, 需要在「链式代理」里重新生成。</div>
    <div class="row mt-3">
      <button class="btn small" id="btn-dom-save">更换域名并部署</button>
      <span class="muted fs-sm" id="panel-jump-hint"></span>
    </div>
  </div>`;
}

function bindDomain(d) {
  const btn = $("#btn-dom-save");
  if (!btn) return;
  btn.onclick = () => {
    const next = normalizeDomain($("#dom-new").value);
    if (!next) return toast("请先填新域名");
    if (next === (d.domain || "").toLowerCase()) return toast("与当前域名相同");
    if (isIpHost(next)) return toast("这里要填域名 (示例: proxy2.example.com), 不是 IP");
    openConfirm({
      title: `把面板换到 ${next}?`,
      okLabel: "开始部署",
      html: `<div class="qr-sub">当前 ${esc(d.domain || "(IP)")} → <b>${esc(next)}</b></div>
        <div class="confirm-list">
          <div class="ustep"><span class="n">1</span><span class="uname">申请 TLS 证书</span>
            <span class="udetail">Let's Encrypt 从新域名验证本机 (要 80 端口通)</span></div>
          <div class="ustep"><span class="n">2</span><span class="uname">重写 nginx / xray 配置</span>
            <span class="udetail">新域名的证书、订阅地址、节点地址一起换</span></div>
          <div class="ustep"><span class="n">3</span><span class="uname">热重载并验证新域名</span>
            <span class="udetail">验证失败尝试回滚，并核对恢复结果</span></div>
          <div class="ustep"><span class="n">4</span><span class="uname">自动跳转到新地址</span>
            <span class="udetail">登录状态会带过去；请在新入口 90 秒内点击「保留变更」，超时自动回滚</span></div>
        </div>
        <div class="confirm-keep">不会动的部分: 节点密钥 / 客户端凭据 / 端口设置 / 订阅令牌本身
          (只是订阅地址里的域名变了)。</div>`,
      onOk: () => deployDomain(next),
    });
  };
}

/** 换域名的整条前端闭环: 发起 → 盯进度 → 等新地址可达 → 跳过去。 */
async function deployDomain(next) {
  const btn = $("#btn-dom-save");
  const fallbackUrl = `https://${next}${location.port ? ":" + location.port : ""}/`;
  if (btn) { btn.disabled = true; btn.textContent = "部署中…"; }
  await waitPendingApply();
  let target = fallbackUrl;
  let handoff = "";
  // 整个部署期间不要开 20 秒自动刷新: 那会跟进度条抢屏, 也会在切换那一刻白刷一次
  S.opBusy += 1;
  try {
    const res = await api("/api/domain", {
      timeoutMs: 360000,
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ domain: next, require_confirmation: true, confirmation_timeout: 90 }),
    });
    assertApplyResult(res);
    target = (res.redirect || {}).url || fallbackUrl;
    handoff = (res.redirect || {}).handoff || "";
    const verdict = await watchDomainJob(res.job);
    if (verdict === "failed") {
      await reloadDash(true);
      if (btn) { btn.disabled = false; btn.textContent = "更换域名并部署"; }
      return;
    }
  } catch (e) {
    if (!e.dropped) {
      toast("域名部署未完成: " + e.message, { kind: "error" });
      await reloadDash(true);
      const current = $("#btn-dom-save");
      if (current) { current.disabled = false; current.textContent = "更换域名并部署"; }
      return;
    }
    markDisconnected("连接中断，正在核对新入口…");
  } finally {
    S.opBusy -= 1;   // 失败提前 return 时也要还回去, 否则自动刷新再也回不来
  }
  // 本地开发环境面板是直连的 (没有 nginx, 也没有公网入口): 跳到 https://新域名:端口
  // 只会把用户扔到一个打不开的地址。配置照常落盘, 但这里不跳。
  if (!(((S.dash || {}).system || {}).prod)) {
    await reloadDash(true);
    if (btn) { btn.disabled = false; btn.textContent = "更换域名并部署"; }
    const local = $("#panel-jump-hint");
    if (local) local.textContent = "本地开发环境: 配置已更新, 不跳转 (没有 nginx / 公网入口)";
    toast("域名已写入配置 (本地开发环境不跳转)");
    return;
  }
  await jumpTo(target, handoff, (S.dash || {}).admin_user || "");
}

/** 盯后台任务的进度。返回 "done" | "failed" | "gone"(老地址已经不通 = 正在切换)。 */
async function watchDomainJob(job) {
  if (!job) return "gone";
  let last = job;
  renderApplyStrip(job);
  let missed = 0;
  // 一步 certbot 最长 300 秒, 再留一点余量
  const deadline = Date.now() + 360000;
  while (Date.now() < deadline) {
    await sleep(600);
    try {
      last = await api(`/api/apply/job?id=${encodeURIComponent(job.id)}`, { timeoutMs: Math.max(1, Math.min(10000, deadline - Date.now())) });
      missed = 0;
    } catch (e) {
      if (e.status === 404 || e.status === 401) break;
      missed += 1;
      if (missed >= 3) return "gone";     // 连续三次连不上: nginx 已经换过去了
      continue;
    }
    renderApplyStrip(last);
    if (last.state !== "running") break;
  }
  renderApplyStrip(last);
  S.lastApplyJob = last;
  if (last.state === "failed" || last.error) {
    toast("换域名失败: " + String(last.error || "未知原因").slice(0, 150));
    return "failed";
  }
  if (last.state === "running") {
    // 还在跑 (比如 certbot 慢): 老地址仍然可用, 让用户自己决定要不要等
    toast("新域名还在部署中, 顶部进度条会继续走; 完成后卡片会自己刷新");
    await reloadDash(true);
    return "failed";
  }
  return "done";
}

/** 新地址能打开了就跳过去 (跳之前把一次性票据带上, 免去重新登录)。 */
async function jumpTo(target, handoff, username) {
  const hint = $("#panel-jump-hint");
  // handoff: 一张一次性票据, 换过去就是登录态 (不用重新输密码);
  // user: 万一票据过期, 登录页至少把用户名填好 —— 密码绝不会出现在 URL 里。
  const q = new URLSearchParams();
  if (handoff) q.set("handoff", handoff);
  if (username) q.set("user", username);
  const query = q.toString();
  const url = query ? `${target}${target.includes("?") ? "&" : "?"}${query}` : target;
  if (hint) hint.textContent = `正在验证新入口 ${target}`;
  const deadline = Date.now() + 60000;
  while (Date.now() < deadline) {
    if (await reachable(target, Math.min(5000, deadline - Date.now()))) {
      if (hint) hint.textContent = `新入口可达，正在跳转到 ${target}`;
      location.replace(url);
      return;
    }
    await sleep(1500);
  }
  if (hint) hint.textContent = `未能确认新入口，请保留本页并核对域名、证书与部署结果：${target}`;
  toast("新入口尚未验证可达，已保留当前页面，请核对部署结果", { kind: "error" });
}

/** 新地址通不通 (no-cors: 只关心网络层有没有响应, 不需要读内容)。 */
async function reachable(target, timeoutMs = 5000) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    await fetch(target + "api/status", { mode: "no-cors", cache: "no-store", signal: controller.signal });
    return true;
  } catch (e) {
    return false;
  } finally { clearTimeout(timer); }
}

/* ---------------- 两步验证 (TOTP 2FA) ---------------- */
function totpCard(d) {
  const sec = (d.security || {}).totp || {};
  const enabled = Boolean(sec.enabled);
  const remain = Number(sec.recovery_remaining || 0);
  const pill = enabled
    ? `<span class="pill ok">已开启 · 剩余恢复码 ${remain} 组</span>`
    : `<span class="pill">未开启</span>`;

  let body = "";
  if (_totpFreshCodes && _totpFreshCodes.length) {
    const items = _totpFreshCodes.map((c) => `<code>${esc(c)}</code>`).join("");
    body = `
      <div class="hint-box mt-3">
        <div><b>请立即保存这 ${_totpFreshCodes.length} 组一次性恢复码（仅展示这一次）</b></div>
        <div class="totp-codes mt-2">${items}</div>
        <div class="row mt-3">
          <button type="button" class="btn small" id="btn-totp-copy-codes">复制全部恢复码</button>
          <button type="button" class="btn ghost small" id="btn-totp-dismiss-codes">我已妥善保存</button>
        </div>
      </div>`;
  } else if (!enabled) {
    if (_totpSetupDraft) {
      body = `
        <div class="totp-setup mt-3">
          <img class="totp-qr" src="${escAttr(_totpSetupDraft.qr_svg)}" alt="两步验证二维码">
          <div class="totp-setup-info">
            <div class="muted fs-sm">用认证器 App（Google Authenticator / 1Password / Bitwarden）扫码，或手动录入密钥：</div>
            <div class="row mt-2">
              <code class="mono fs-sm" id="totp-secret-text">${esc(_totpSetupDraft.secret)}</code>
              <button type="button" class="btn ghost small" id="btn-totp-copy-secret">复制密钥</button>
            </div>
            <div class="adv-grid mt-3">
              <div class="field"><label for="totp-enable-pass">当前密码</label>
                <input type="password" id="totp-enable-pass" autocomplete="current-password" placeholder="验证身份"></div>
              <div class="field"><label for="totp-enable-code">6 位验证码</label>
                <input id="totp-enable-code" inputmode="numeric" autocomplete="one-time-code" placeholder="输入 App 显示的 6 位数字" maxlength="8"></div>
            </div>
            <div class="row mt-2">
              <button type="button" class="btn small" id="btn-totp-confirm">验证并开启</button>
              <button type="button" class="btn ghost small" id="btn-totp-cancel">取消</button>
            </div>
          </div>
        </div>`;
    } else {
      body = `
        <div class="note mt-3">
          开启后，登录面板除了用户名密码外，还需输入认证器 App 的 6 位动态码，显著降低密码泄露风险。
          支持 8 组一次性恢复码，也可随时在服务器终端用 <b>z totp-reset</b> 紧急关闭。
        </div>
        <div class="field mt-3"><label for="totp-start-pass">当前密码（验证后生成绑定二维码）</label>
          <input type="password" id="totp-start-pass" autocomplete="current-password" placeholder="输入当前登录密码"></div>
        <div class="row mt-2">
          <button type="button" class="btn small" id="btn-totp-start">开始配置两步验证</button>
        </div>`;
    }
  } else {
    body = `
      <div class="note mt-3">
        两步验证已生效（启用时间 ${sec.enabled_at ? esc(fmtTime(sec.enabled_at)) : "—"}）。
        当前剩余 <b>${remain}</b> 组一次性恢复码；丢失手机与恢复码时可在服务器 SSH 执行 <b>z totp-reset</b>。
      </div>
      <div class="adv-grid mt-3">
        <div class="field"><label for="totp-manage-pass">当前密码</label>
          <input type="password" id="totp-manage-pass" autocomplete="current-password" placeholder="验证身份"></div>
        <div class="field"><label for="totp-manage-code">当前 6 位验证码（关闭时也可用恢复码）</label>
          <input id="totp-manage-code" inputmode="text" autocomplete="one-time-code" placeholder="6 位动态码" maxlength="16"></div>
      </div>
      <div class="row mt-2">
        <button type="button" class="btn ghost small" id="btn-totp-regen">重发恢复码</button>
        <details class="danger-zone">
          <summary>危险操作</summary>
          <div class="dz-body">
            <button type="button" class="btn ghost small danger" id="btn-totp-disable">关闭两步验证</button>
          </div>
        </details>
      </div>`;
  }

  return `<div class="card">
    <div class="row-between">
      <span class="badge vless">两步验证 (TOTP)</span>
      ${pill}
    </div>
    ${body}
  </div>`;
}

function bindTotp(d) {
  const copyCodes = $("#btn-totp-copy-codes");
  if (copyCodes) copyCodes.onclick = () => copyText((_totpFreshCodes || []).join("\n"));
  const dismissCodes = $("#btn-totp-dismiss-codes");
  if (dismissCodes) dismissCodes.onclick = () => { _totpFreshCodes = null; renderPanel(S.dash || d); };

  const startBtn = $("#btn-totp-start");
  if (startBtn) startBtn.onclick = async () => {
    const current_password = ($("#totp-start-pass") || {}).value || "";
    if (!current_password) return toast("请先输入当前密码");
    startBtn.disabled = true;
    startBtn.textContent = "生成中…";
    try {
      const res = await api("/api/security/totp/setup", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ current_password }),
      });
      _totpSetupDraft = res;
      renderPanel(S.dash || d);
    } catch (e) {
      toast("生成失败: " + e.message);
      startBtn.disabled = false;
      startBtn.textContent = "开始配置两步验证";
    }
  };

  const copySecret = $("#btn-totp-copy-secret");
  if (copySecret && _totpSetupDraft) copySecret.onclick = () => copyText(_totpSetupDraft.secret);

  const cancelBtn = $("#btn-totp-cancel");
  if (cancelBtn) cancelBtn.onclick = () => { _totpSetupDraft = null; renderPanel(S.dash || d); };

  const confirmBtn = $("#btn-totp-confirm");
  if (confirmBtn) confirmBtn.onclick = async () => {
    const current_password = ($("#totp-enable-pass") || {}).value || "";
    const code = (($("#totp-enable-code") || {}).value || "").trim();
    if (!current_password) return toast("请先输入当前密码");
    if (!code) return toast("请输入认证器显示的 6 位验证码");
    confirmBtn.disabled = true;
    confirmBtn.textContent = "验证中…";
    try {
      const res = await api("/api/security/totp/enable", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ current_password, code }),
      });
      _totpSetupDraft = null;
      _totpFreshCodes = res.recovery_codes || [];
      S.dash = res;
      redrawDash(true);
      toast("两步验证已开启，请妥善保存恢复码");
    } catch (e) {
      toast("开启失败: " + e.message);
      confirmBtn.disabled = false;
      confirmBtn.textContent = "验证并开启";
    }
  };

  const regenBtn = $("#btn-totp-regen");
  if (regenBtn) regenBtn.onclick = async () => {
    const current_password = ($("#totp-manage-pass") || {}).value || "";
    const code = (($("#totp-manage-code") || {}).value || "").trim();
    if (!current_password || !code) return toast("请填写当前密码与 6 位验证码");
    regenBtn.disabled = true;
    try {
      const res = await api("/api/security/totp/recovery/regenerate", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ current_password, code }),
      });
      _totpFreshCodes = res.recovery_codes || [];
      S.dash = res;
      redrawDash(true);
      toast("已生成新的恢复码，旧恢复码已作废");
    } catch (e) {
      toast("重发失败: " + e.message);
      regenBtn.disabled = false;
    }
  };

  const disableBtn = $("#btn-totp-disable");
  if (disableBtn) disableBtn.onclick = () => {
    const current_password = ($("#totp-manage-pass") || {}).value || "";
    const code = (($("#totp-manage-code") || {}).value || "").trim();
    if (!current_password || !code) return toast("请先填写当前密码与验证码或恢复码");
    openConfirm({
      title: "关闭管理员两步验证?",
      okLabel: "确认关闭",
      html: `<div class="qr-sub">关闭后登录面板仅验证用户名与密码，现有密钥和恢复码会立即清除。</div>`,
      onOk: async () => {
        try {
          const res = await api("/api/security/totp/disable", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ current_password, code }),
          });
          _totpFreshCodes = null;
          _totpSetupDraft = null;
          S.dash = res;
          redrawDash(true);
          toast("两步验证已关闭");
        } catch (e) {
          toast("关闭失败: " + e.message);
        }
      },
    });
  };
}

/* ---------------- 在线会话 & 订阅令牌轮换 ---------------- */
function sessionsAndSubCard(d) {
  const sessions = ((d.security || {}).sessions) || [];
  const rows = sessions.length
    ? sessions.map((item) => `
      <div class="session-row">
        <div class="session-meta">
          <div><b>${esc(item.ua || "浏览器会话")}</b>${item.current ? ' <span class="pill ok">本机</span>' : ""}</div>
          <div class="muted fs-xs">IP ${esc(item.ip || "unknown")} · 登录于 ${item.created ? esc(fmtTime(item.created)) : "—"} · ID ${esc(item.sid)}</div>
        </div>
        <details class="danger-zone">
          <summary>危险操作</summary>
          <div class="dz-body">
            <button type="button" class="btn ghost small danger" data-revoke-sid="${escAttr(item.sid)}" data-revoke-self="${item.current ? "1" : ""}">${item.current ? "退出本机" : "踢出"}</button>
          </div>
        </details>
      </div>`).join("")
    : `<div class="muted fs-sm">暂无可展示的活跃会话</div>`;

  return `<div class="card">
    <div class="row-between">
      <span class="badge trojan">会话与订阅安全</span>
      <span class="muted fs-sm">在线会话 ${sessions.length} 个</span>
    </div>
    <div class="session-list mt-3">${rows}</div>
    <details class="danger-zone sub-rotate-zone">
      <summary>危险操作</summary>
      <div class="dz-body">
        <div class="field">
          <label for="sub-rotate-pass">轮换主订阅地址（防订阅链接泄露）</label>
          <div class="row">
            <input type="password" id="sub-rotate-pass" autocomplete="current-password" placeholder="输入当前密码后轮换">
            <button type="button" class="btn ghost small danger" id="btn-sub-rotate">轮换订阅令牌</button>
          </div>
        </div>
        <div class="note">轮换后旧 <code>/sub/…</code> 链接立即失效，手机/电脑客户端需重新导入新订阅；已接入的路由器使用独立设备凭据，不受影响。</div>
      </div>
    </details>
  </div>`;
}

function bindSessionsAndSub(d) {
  document.querySelectorAll("[data-revoke-sid]").forEach((btn) => {
    btn.onclick = () => {
      const sid = btn.dataset.revokeSid;
      // 踢出 / 退出本机都是不可恢复的动作 (会话直接作废), 与其它危险按钮一致先弹确认。
      // 正文写成两个完整静态变体而不是插值拼接: i18n 按整段文本匹配词典。
      const self = btn.dataset.revokeSelf === "1";
      openConfirm({
        title: self ? "退出本机登录?" : "踢出这台设备?",
        okLabel: self ? "退出本机" : "踢出",
        html: `<div class="qr-sub">${self
          ? "当前页面会立即失去面板登录态, 并跳转到登录页 —— 需要用账号密码重新登录。会话踢出后不能恢复, 只能重新登录。"
          : "这台设备的面板登录态立即失效, 需要重新输入账号密码。会话踢出后不能恢复, 只能重新登录。"}</div>`,
        onOk: async () => {
          btn.disabled = true;
          try {
            const res = await api(`/api/sessions/${encodeURIComponent(sid)}`, { method: "DELETE" });
            if (res.revoked_self) {
              toast("已退出当前会话");
              setTimeout(() => location.reload(), 600);
              return;
            }
            toast("已踢出该登录会话");
            await reloadDash(true);
          } catch (e) {
            toast("操作失败: " + e.message);
            btn.disabled = false;
          }
        },
      });
    };
  });

  const rotateBtn = $("#btn-sub-rotate");
  if (rotateBtn) rotateBtn.onclick = () => {
    const current_password = ($("#sub-rotate-pass") || {}).value || "";
    if (!current_password) return toast("请先输入当前密码");
    openConfirm({
      title: "轮换主订阅令牌?",
      okLabel: "确认轮换",
      html: `<div class="qr-sub">将立即生成新的 <code>/sub/…</code> 订阅地址并作废旧链接。手机和电脑客户端需重新导入订阅；路由器端不受影响，服务无需重启。</div>`,
      onOk: async () => {
        rotateBtn.disabled = true;
        try {
          const res = await api("/api/subscription/rotate", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ current_password }),
          });
          const passEl = $("#sub-rotate-pass");
          if (passEl) { passEl.value = ""; delete passEl.dataset.draft; }
          S.dash = res;
          redrawDash(true);
          toast(res.detail || "已轮换订阅令牌");
        } catch (e) {
          toast("轮换失败: " + e.message);
          rotateBtn.disabled = false;
        }
      },
    });
  };
}
