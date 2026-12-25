// ZeroProxy Windows 客户端前端 —— 骨架 (完整 UI 在 W1 的「主题/中英与主界面」提交中落地)。
"use strict";

const { invoke } = window.__TAURI__ ? window.__TAURI__.core : { invoke: async () => null };

async function boot() {
  try {
    const state = await invoke("get_state");
    const el = document.getElementById("phase");
    if (el) el.textContent = state && state.headline ? state.headline : "已就绪";
  } catch (err) {
    const el = document.getElementById("phase");
    if (el) el.textContent = String(err);
  }
}

window.addEventListener("DOMContentLoaded", boot);