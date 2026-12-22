/** 初始化 (三输入框 → 一键生成 → 交接到域名面板) 与登录页。
 *
 *  这一层只做"页面级"交互: 仪表盘的事一律通过 reloadDash() 钩子回调,
 *  免得和 views/dashboard.js 互相 import。模块被 import 时即绑定各按钮。
 */
import { $, esc, toast, show } from "../lib/dom.js";
import { api } from "../lib/api.js";
import { forgetToken } from "../lib/bootstrap.js";
import { S, reloadDash } from "../lib/state.js";
import { renderSteps } from "../lib/render.js";

/* ---------------- 初始化安全提示与口令强度 ---------------- */
(function initSetupSecurityHints() {
  const form = $("#setup-form");
  const fields = $("#setup-fields");
  if (form && fields && typeof location !== "undefined" && location.protocol === "http:") {
    if (!$("#setup-http-warn")) {
      const warn = document.createElement("div");
      warn.id = "setup-http-warn";
      warn.className = "banner warn setup-http-warn";
      warn.setAttribute("role", "alert");
      const msg = document.createElement("span");
      msg.textContent = "当前为明文 HTTP 初始化入口，提交的域名与管理员密码未经加密传输。建议仅在可信网络初始化，完成后改用域名 HTTPS 入口";
      warn.appendChild(msg);
      if (location.hostname && location.port !== "8899") {
        warn.append("；若已开放 8899 备用 HTTPS 入口，可优先 ");
        const link = document.createElement("a");
        link.href = `https://${location.hostname}:8899/${location.search || ""}`;
        link.textContent = "切换至 HTTPS (8899)";
        warn.appendChild(link);
        warn.append("。");
      } else {
        warn.append("。");
      }
      form.insertBefore(warn, fields);
    }
  }

  const passInput = $("#in-pass");
  const passHelp = $("#setup-pass-help");
  if (passInput && passHelp && !$("#setup-pass-strength")) {
    const meter = document.createElement("small");
    meter.id = "setup-pass-strength";
    meter.className = "pass-strength";
    meter.setAttribute("aria-live", "polite");
    passHelp.insertAdjacentElement("afterend", meter);

    const updateStrength = () => {
      const val = passInput.value || "";
      const len = val.length;
      meter.className = "pass-strength";
      if (!len) {
        meter.textContent = "推荐 ≥12 位强密码（含字母、数字与符号）；当前最低 6 位可提交。";
        return;
      }
      if (len < 6) {
        meter.classList.add("pass-weak");
        meter.textContent = `当前 ${len} 位（不足 6 位，无法提交）· 推荐 ≥12 位强密码`;
        return;
      }
      const kinds = [/[a-z]/, /[A-Z]/, /\d/, /[^a-zA-Z0-9]/].filter((re) => re.test(val)).length;
      if (len < 12) {
        meter.classList.add("pass-fair");
        meter.textContent = `当前 ${len} 位（偏短，仍可提交）· 强烈建议设置 ≥12 位强密码`;
      } else if (kinds >= 3) {
        meter.classList.add("pass-strong");
        meter.textContent = `当前 ${len} 位 · 强密码 ✓`;
      } else {
        meter.classList.add("pass-good");
        meter.textContent = `当前 ${len} 位 · 长度达标，混用大小写、数字或符号更安全`;
      }
    };
    passInput.addEventListener("input", updateStrength);
    updateStrength();
  }
})();

/* ---------------- 部署 ---------------- */
$("#setup-form").onsubmit = async (event) => {
  event.preventDefault();
  if ($("#btn-setup").disabled) return;
  const payload = {
    domain: $("#in-domain").value.trim(),
    username: $("#in-user").value.trim(),
    password: $("#in-pass").value,
    token: S.bootstrapToken,
  };
  const errBox = $("#setup-err");
  errBox.classList.add("hidden");
  const prog = $("#setup-progress");
  prog.classList.add("hidden");
  prog.innerHTML = "";
  const btn = $("#btn-setup");
  btn.disabled = true;
  $("#setup-fields").disabled = true;
  $("#setup-form").setAttribute("aria-busy", "true");
  setSetupStep(1);
  btn.textContent = "正在部署…";
  $("#setup-status").textContent = "正在申请证书并生成配置，请保持页面打开。通常需要 30–60 秒。";
  $("#setup-bar").classList.remove("hidden");
  try {
    const res = await api("/api/setup", {
      timeoutMs: 360000,
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    $("#setup-form").removeAttribute("aria-busy");
    $("#setup-status").textContent = "部署结果如下。";
    setSetupStep(2);
    renderSteps(res.steps || [], prog);
    prog.classList.remove("hidden");
    $("#setup-bar").classList.add("hidden");
    // 拿到 2xx = 服务端已经收下这次初始化 (并作废了引导令牌), 本标签页不用再留着它
    forgetToken();
    const failed = (res.steps || []).filter((s) => !s.ok);
    const dest = res.redirect || {};
    if (!failed.length && dest.ready) {
      // 部署顺利 + 域名已带真证书可达 → 直接把用户送到正式入口
      // (留在这个 IP 页面上只会一直看到"不安全"的证书警告)
      btn.textContent = "完成 ✓";
      showSetupHandoff(dest, payload.username);
      return;
    }
    if (res.ok === false || failed.length) {
      // 不再假装成功: 失败步骤留在页面上, 让用户先看到再进面板
      btn.textContent = "完成 (有步骤失败)";
      errBox.textContent =
        (failed.length ? `有 ${failed.length} 步失败: ${failed[0].name} — ${failed[0].detail}` : "服务端未能完成部署，请查看诊断结果。") +
        "\n面板已进入仪表盘, 可用「一键诊断」/「一键修复」重试。";
      errBox.classList.remove("hidden");
      toast(`部署完成但有 ${failed.length} 步失败`);
    } else {
      btn.textContent = dest.ready ? "完成 ✓" : "配置已保存";
    }
    if (!dest.ready && dest.reason) {
      const hint = $("#setup-hint");
      hint.textContent = dest.reason;
      if (dest.secure_url && location.protocol === "http:") {
        const link = document.createElement("a");
        link.href = dest.secure_url;
        link.textContent = "打开服务器 IP 的备用面板";
        hint.append("。备用入口使用自签证书，浏览器会显示证书警告。", link);
      }
      hint.classList.remove("hidden");
      if (location.protocol === "http:" && ["", "80"].includes(location.port)) return;
    }
    setTimeout(() => { reloadDash(); }, 1400);
  } catch (e) {
    $("#setup-bar").classList.add("hidden");
    if (e.body?.steps?.length) {
      renderSteps(e.body.steps, prog);
      prog.classList.remove("hidden");
    }
    errBox.textContent = "部署失败: " + e.message;
    errBox.classList.remove("hidden");
    btn.disabled = false;
    btn.textContent = "重试部署";
    $("#setup-fields").disabled = false;
    $("#setup-form").removeAttribute("aria-busy");
    $("#setup-status").textContent = "部署未完成。请检查错误提示后重试。";
    setSetupStep(0);
    errBox.focus();
  }
};

/* 部署完成 → 交接到新的面板入口。默认 3 秒后自动跳, 也给"留在本页"的出口
 * (opts.stay === false 时不提供它: 那种情况下本页已经不再提供面板, 留下来只会
 *  看到"连接中断" —— 例如初始化是在 80 端口的 HTTP 页面上做的)。 */
export function showSetupHandoff(dest, user, seconds, opts = {}) {
  const url = `${String(dest.url || "").replace(/\/+$/, "")}/?user=${encodeURIComponent(user || "")}`;
  const total = Number(seconds) > 0 ? Number(seconds) : 3;
  const note = opts.note || `该地址用的是真实证书, 不会再报"不安全"; 用户名已预填, 输入密码即可登录。`;
  const stay = opts.stay === false ? "" : `<button type="button" class="btn ghost small" id="handoff-stay">留在本页</button>`;
  const box = $("#setup-done");
  box.classList.remove("hidden");
  box.innerHTML = `
    <div class="progress mt-0">
      <div class="pstep"><span class="ico ok">✓</span><span>部署完成</span>
        <div class="detail">${esc(dest.reason || "域名面板已就绪")}</div></div>
    </div>
    <div class="hint-box">
      <div id="handoff-count">正在跳转到 <b>${esc(url)}</b> · ${total} 秒</div>
      <div class="row center mt-3">
        <button type="button" class="btn small" id="handoff-go">立即前往</button>
        ${stay}
      </div>
      <div class="muted fs-sm mt-2">${note}</div>
    </div>`;
  let left = total;
  const go = () => { location.href = url; };
  const timer = setInterval(() => {
    left -= 1;
    const el = $("#handoff-count");
    if (el) el.innerHTML = `正在跳转到 <b>${esc(url)}</b> · ${left} 秒`;
    if (left <= 0) { clearInterval(timer); go(); }
  }, 1000);
  $("#handoff-go").onclick = go;
  const stayBtn = $("#handoff-stay");
  if (stayBtn) stayBtn.onclick = () => {
    clearInterval(timer);
    box.classList.add("hidden");
    box.innerHTML = "";
    reloadDash();
  };
}

/* ---------------- 登录 ---------------- */
function setSetupStep(index) {
  document.querySelectorAll(".auth-steps li").forEach((step, i) => {
    if (i === index) step.setAttribute("aria-current", "step");
    else step.removeAttribute("aria-current");
  });
}

document.querySelectorAll("[data-password]").forEach((button) => {
  button.onclick = () => {
    const input = document.getElementById(button.dataset.password);
    const visible = input.type === "password";
    input.type = visible ? "text" : "password";
    button.textContent = visible ? "隐藏" : "显示";
    button.setAttribute("aria-pressed", String(visible));
    button.setAttribute("aria-label", `${visible ? "隐藏" : "显示"}${input.id === "in-pass" ? "管理员" : ""}密码`);
  };
});
["keydown", "keyup"].forEach((type) => $("#login-pass").addEventListener(type, (event) => {
  $("#login-caps").classList.toggle("hidden", !event.getModifierState("CapsLock"));
}));
$("#login-pass").addEventListener("blur", () => $("#login-caps").classList.add("hidden"));

$("#login-form").onsubmit = async (event) => {
  event.preventDefault();
  const btn = $("#btn-login");
  if (btn.disabled) return;
  const errBox = $("#login-err");
  errBox.classList.add("hidden");
  btn.disabled = true;
  btn.textContent = "正在登录…";
  $("#login-form").setAttribute("aria-busy", "true");
  try {
    const totpInput = $("#login-totp");
    const totpCode = totpInput ? totpInput.value.trim() : "";
    const payload = { username: $("#login-user").value.trim(), password: $("#login-pass").value };
    if (totpCode) payload.totp_code = totpCode;
    await api("/api/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    $("#login-pass").value = "";
    $("#login-pass").type = "password";
    if (totpInput) totpInput.value = "";
    const totpWrap = $("#login-totp-wrap");
    if (totpWrap) totpWrap.classList.add("hidden");
    const toggle = document.querySelector('[data-password="login-pass"]');
    toggle.textContent = "显示";
    toggle.setAttribute("aria-pressed", "false");
    toggle.setAttribute("aria-label", "显示密码");
    reloadDash();
  } catch (e) {
    if (e.body && e.body.totp_required) {
      const totpWrap = $("#login-totp-wrap");
      const totpInput = $("#login-totp");
      if (totpWrap) totpWrap.classList.remove("hidden");
      errBox.textContent = e.message;
      errBox.classList.remove("hidden");
      if (totpInput) totpInput.focus();
      else errBox.focus();
    } else {
      errBox.textContent = e.message;
      errBox.classList.remove("hidden");
      errBox.focus();
    }
  } finally {
    btn.disabled = false;
    btn.innerHTML = '登录面板 <span aria-hidden="true">↗</span>';
    $("#login-form").removeAttribute("aria-busy");
  }
};
$("#btn-logout").onclick = async () => {
  await api("/api/logout", { method: "POST" });
  S.dash = null;
  const totpInput = $("#login-totp");
  const totpWrap = $("#login-totp-wrap");
  if (totpInput) totpInput.value = "";
  if (totpWrap) totpWrap.classList.add("hidden");
  show("view-login");
};

$("#protoRow").innerHTML = [
  ["vless", "VLESS Reality"], ["vless", "VLESS XHTTP"], ["vless", "VLESS WS"],
  ["trojan", "Trojan TLS"], ["hysteria", "Hysteria 2"],
].map(([c, n]) => `<span class="badge ${c}">${n}</span>`).join("");
