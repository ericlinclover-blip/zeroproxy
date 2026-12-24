/** 跨模块共享的可变状态。
 *
 *  改动:
 *    1) 使用后端返回的 fingerprint 字段做智能轮询判断
 *    2) 无变化时自动拉长轮询间隔到 60s
 */
export const S = {
  dash: null,
  dashEpoch: 0,
  refreshTimer: null,
  revealed: false,
  bootstrapToken: "",
  probeData: null,
  probeRan: false,
  diagRes: null,
  updateInfo: null,
  updateTimer: null,
  updatePollFailures: 0,
  pageVersion: "",
  opBusy: 0,
  applyJobId: null,
  applyJobWait: null,
  lastApplyJob: null,
  // 智能轮询
  _lastFingerprint: "",     // 后端返回的 fingerprint
  _pollCount: 0,            // 连续无变化次数
};

export const rateHist = [];

/* ---------------- 速率曲线历史: 跨刷新保留 ----------------
 * 面板后端没有历史流量数据, 曲线由前端每 20s 采样画出来。以前只存内存,
 * 刷新页面就从头开始 —— 用户看到的"趋势"永远只有几分钟。这里把采样点
 * 落 localStorage, 刷新后继续; 只保留窗口期内的点 (隔了很久的旧点会画出
 * 误导性的长跨度平均速率), 计数器归零检测 (Xray 重启) 在采样处照常生效。 */
export const RATE_HIST_MAX = 90;                    // 90 点 × 20s ≈ 30 分钟
export const RATE_HIST_KEY = "zp-rate-hist";
const RATE_HIST_WINDOW_MS = RATE_HIST_MAX * 20000;

(function loadRateHist() {
  try {
    const raw = localStorage.getItem(RATE_HIST_KEY);
    if (!raw) return;
    const parsed = JSON.parse(raw);
    if (!Array.isArray(parsed)) return;
    const cutoff = Date.now() - RATE_HIST_WINDOW_MS;
    for (const p of parsed) {
      if (p && typeof p.t === "number" && p.t >= cutoff && typeof p.total === "number") {
        rateHist.push(p);
      }
    }
    if (rateHist.length > RATE_HIST_MAX) rateHist.splice(0, rateHist.length - RATE_HIST_MAX);
  } catch { /* 隐私模式 / 数据损坏: 从空历史开始 */ }
})();

export function saveRateHist() {
  try { localStorage.setItem(RATE_HIST_KEY, JSON.stringify(rateHist)); } catch { /* 隐私模式 */ }
}

export let redrawDash = () => {};
export let reloadDash = async () => {};
export function setDashRenderers(redraw, reload) {
  redrawDash = redraw;
  reloadDash = reload;
}

/* ---------------- 智能轮询间隔 ---------------- */
const NORMAL_INTERVAL = 20000;
const QUIET_INTERVAL  = 60000;
const BUSY_INTERVAL   = 10000;
const QUIET_THRESHOLD = 3;

/** 计算下一次轮询间隔。在 dashboard.js 的 loadDash 里调用。 */
export function pollInterval(fingerprint, isBusy) {
  if (isBusy) { S._pollCount = 0; return BUSY_INTERVAL; }

  if (fingerprint === S._lastFingerprint) {
    S._pollCount = Math.min(S._pollCount + 1, 10);
  } else {
    S._pollCount = 0;
    S._lastFingerprint = fingerprint;
  }

  if (S._pollCount >= QUIET_THRESHOLD) return QUIET_INTERVAL;
  return NORMAL_INTERVAL;
}
