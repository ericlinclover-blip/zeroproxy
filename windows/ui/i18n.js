// ZeroProxy Windows 前端文案表 —— Mac ZPStrings (ThemeSystem.swift L132-271) 的 1:1 移植。
//
// 分工:
// - 后端通知/toast 文案已由 Rust core/strings.rs 按 AppState.lang 本地化, 前端直接显示;
// - phase.rs 的 headline/subtitle 只有 zh (设计如此), 英文由本表按 state.phase 覆盖;
//   error 阶段的 subtitle 是动态消息, 直接透传后端值。
"use strict";

const I18N = {
  zh: {
    headline: {
      unpaired: "轻触连接你的网络",
      disconnected: "已就绪",
      pairing: "正在建立专属加密通道…",
      connecting: "正在接入最优线路…",
      connected: "安全加密已开启",
      disconnecting: "正在平稳断开…",
      reconnecting: "网络变化，无感自愈中…",
      error: "连接需要关注",
    },
    subtitle: {
      unpaired: "零参数自动配置 · 独立设备加密凭据",
      disconnected: "轻触中央开关或按空格键，即刻进入通透高速网络",
      pairing: "正在与服务器交换一次性设备密钥",
      connecting: "自动优选最低延迟协议并接管系统流量",
      connected: "全协议智能护航 · 后台静默同步",
      disconnecting: "正在恢复系统原始网络设置",
      reconnecting: "检测到网络切换，正在无缝重连",
    },
    routingTitle: { smart: "智能分流", precision: "精细专线", global: "全局护航" },
    // 审查 MIN-3: 键 = wire 值 (与后端 StateView.takeover_mode 同源),
    // 待机胶囊 (state.takeover_mode) 与抽屉 (item.wire) 共用同一张表。
    takeoverTitle: { "system-proxy": "无感智能代理", tun: "全局透明接管" },
    takeoverHint: { "system-proxy": "零密码秒连", tun: "含终端 / UDP" },
    tunNeedsService: "服务未运行 — TUN 需 ZeroProxy 常驻服务，重装客户端可修复",
    zeroParamTitle: "无需填写任何服务器参数",
    zeroParamHint:
      "在面板「设备 → 电脑」点击一键连接，或直接拖入 .zpconnect 文件",
    pastePlaceholder: "粘贴 ZPM1~ 配对码或 zeroproxy:// 链接",
    pairAction: "绑定",
    pasteButton: "粘贴配对码",
    importButton: "导入配对文件",
    dropHint: "松开即自动完成零参数绑定",
    standbyBadge: "待机",
    routingSection: "分流策略",
    takeoverSection: "接管方式",
    syncConfig: "同步配置",
    openPanel: "打开面板",
    unbind: "解绑",
    confirmUnbind: "确认解绑",
    reprobeTip: "点击立即重新测速优选节点",
    themeTip: "切换白天 / 黑夜主题 (Ctrl+T)",
    langTipToEn: "Switch to English",
    prefsTip: "偏好与同步 (Ctrl+,)",
    hideTip: "隐藏至托盘 (Ctrl+W)",
    checkUpdate: "检查更新",
    checkingUpdate: "检查中…",
    updateAvailable: (v) => `发现新版 v${v}`,
    orbAria: "连接开关",
    speedDown: "下载",
    speedUp: "上传",
  },
  en: {
    headline: {
      unpaired: "Connect Your Network",
      disconnected: "Ready",
      pairing: "Establishing Encrypted Link…",
      connecting: "Selecting Fastest Route…",
      connected: "Protected & Accelerated",
      disconnecting: "Disconnecting Smoothly…",
      reconnecting: "Network Shifted · Healing…",
      error: "Attention Needed",
    },
    subtitle: {
      unpaired: "Zero-parameter setup · Per-device encrypted credential",
      disconnected: "Tap the switch or press Space for seamless acceleration",
      pairing: "Exchanging one-time device credentials with your panel",
      connecting: "Picking the lowest-latency protocol & securing traffic",
      connected: "All-protocol smart routing · Silent background sync",
      disconnecting: "Restoring original network settings",
      reconnecting: "Re-locking optimal node after interface change",
    },
    routingTitle: { smart: "Smart Split", precision: "Precision", global: "Global" },
    // 审查 MIN-3: 键 = wire 值, 与 zh 块 / 后端 StateView 同源。
    takeoverTitle: { "system-proxy": "Smart Proxy", tun: "System TUN" },
    takeoverHint: { "system-proxy": "Zero-password · Instant", tun: "All TCP / UDP / CLI" },
    tunNeedsService: "Service offline — TUN needs the ZeroProxy service; reinstall the client to fix",
    zeroParamTitle: "No server parameters required",
    zeroParamHint:
      'Click Connect in your ZeroProxy panel (Devices → Desktop), or drop a .zpconnect file here.',
    pastePlaceholder: "Paste ZPM1~ code or zeroproxy:// link",
    pairAction: "Pair",
    pasteButton: "Paste Code",
    importButton: "Import File",
    dropHint: "Drop to pair automatically",
    standbyBadge: "Standby",
    routingSection: "ROUTING POLICY",
    takeoverSection: "TRAFFIC TAKEOVER",
    syncConfig: "Sync",
    openPanel: "Panel",
    unbind: "Unbind",
    confirmUnbind: "Confirm Unbind",
    reprobeTip: "Click to re-probe fastest node",
    themeTip: "Switch Light / Dark theme (Ctrl+T)",
    langTipToZh: "切换为中文",
    prefsTip: "Preferences & Sync (Ctrl+,)",
    hideTip: "Hide to Tray (Ctrl+W)",
    checkUpdate: "Check Update",
    checkingUpdate: "Checking…",
    updateAvailable: (v) => `New v${v} ready`,
    orbAria: "Connection switch",
    speedDown: "Down",
    speedUp: "Up",
  },
};

/// 取当前语言的文案表。lang 来自后端快照 (zh | en), 未知值回落 zh。
function stringsFor(lang) {
  return I18N[lang === "en" ? "en" : "zh"];
}