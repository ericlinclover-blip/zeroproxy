// ZeroProxy Windows 客户端前端 —— W1-2 配对入口。
// 完整液态球界面 (主题/中英/托盘) 在 W1-8 提交落地; 本文件只承载状态渲染 + 配对三入口。
"use strict";

const TAURI = window.__TAURI__ || null;
const invoke = TAURI ? TAURI.core.invoke : async () => null;
const listen = TAURI && TAURI.event && TAURI.event.listen;

let latest = null;

// ─────────────────────────────────────────────────────── 渲染

function render(state) {
  latest = state;
  const $ = (id) => document.getElementById(id);
  if (!state) return;

  $("headline").textContent = state.headline || "";
  $("subtitle").textContent = state.subtitle || "";
  $("status-text").textContent = state.headline || "";

  const dot = $("status-dot");
  dot.className = "";
  if (state.active) dot.classList.add("on");
  else if (state.busy) dot.classList.add("busy");
  else if (state.phase === "error") dot.classList.add("err");

  const dev = $("device-line");
  dev.textContent = state.paired
    ? `${state.device_name || ""}${state.domain ? " · " + state.domain : ""}`
    : "";

  // 未配对 → 显示配对卡片; 其余隐藏。
  $("pair-card").hidden = state.paired;

  if (state.notice) showToast(state.notice);
}

let toastTimer = null;
function showToast(message) {
  const toast = document.getElementById("toast");
  toast.textContent = message;
  toast.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(async () => {
    toast.hidden = true;
    try { await invoke("clear_notice"); } catch (_) { /* 吞掉 */ }
  }, 4200);
}

// ─────────────────────────────────────────────────────── 配对入口

async function submitPair(text) {
  const trimmed = (text || "").trim();
  if (!trimmed) return;
  const btn = document.getElementById("pair-submit");
  btn.disabled = true;
  try {
    const state = await invoke("pair_from_text", { text: trimmed });
    render(state);
  } catch (err) {
    // 后端命令返回 Err(String) —— 文案已可读, 直接 toast。
    showToast(String(err));
  } finally {
    btn.disabled = false;
  }
}

async function importZpconnect() {
  const btn = document.getElementById("pair-import");
  btn.disabled = true;
  try {
    const state = await invoke("import_zpconnect");
    render(state);
  } catch (err) {
    showToast(String(err));
  } finally {
    btn.disabled = false;
  }
}

// ─────────────────────────────────────────────────────── 启动

async function boot() {
  try {
    render(await invoke("get_state"));
  } catch (err) {
    document.getElementById("headline").textContent = String(err);
  }
  if (listen) {
    listen("zp://state", (ev) => render(ev.payload));
  }

  document.getElementById("pair-submit").addEventListener("click", () =>
    submitPair(document.getElementById("pair-text").value)
  );
  document.getElementById("pair-import").addEventListener("click", importZpconnect);
  // Ctrl/Cmd+Enter 在文本框内快捷提交
  document.getElementById("pair-text").addEventListener("keydown", (ev) => {
    if ((ev.metaKey || ev.ctrlKey) && ev.key === "Enter") {
      ev.preventDefault();
      submitPair(ev.target.value);
    }
  });
}

window.addEventListener("DOMContentLoaded", boot);