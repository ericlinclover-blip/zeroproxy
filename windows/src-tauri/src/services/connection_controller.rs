//! connection_controller —— 连接状态机编排 (移植自 ConnectionController.swift)。
//!
//! 语义与 Mac 逐条对齐:
//! - connect_internal: 无凭据→unpaired; phase connecting; 拉配置 (revoked 单独走,
//!   其他错误回落缓存配置, 缓存也空才报错); engine.start; 接管 (smartProxy→系统代理,
//!   TUN→不动系统代理); telemetry connectedSince; phase connected;
//!   后台 延迟探测+遥测刷新+心跳。失败: 拆代理+停内核; revoked→清凭据 unpaired; 其余 error。
//! - disconnect_internal: phase disconnecting (silent 除外); 拆代理+停内核;
//!   速率清零; **停不干净或代理还原失败 → error, 不许撒谎**; 否则 disconnected/unpaired + 心跳。
//! - hot_reload_config: 先留旧配置副本; 拉新配置; connected → 重启内核+重写缓存+
//!   重指代理+探测+遥测; 否则只写缓存。失败: connected 且有旧配置 → 按旧配置拉回;
//!   拉不回 → 拆代理+停内核+error。
//! - set_routing_mode: 持久化; connected → 热重载。
//! - set_takeover_mode: busy 守卫; connected → 静默断开+重连。
//! - recover_after_drop: 凭据存在 && !isRecovering; phase reconnecting; 拆代理+停内核;
//!   500ms; **connect_internal** (connect 会被 busy 守卫挡掉)。
//! - handle_network_shift: 仅 connected; phase reconnecting; 重指代理;
//!   内核掉了 → recover_after_drop; 否则探测+遥测+connected+心跳。
//! - heartbeat_tick: actual = connected && 内核在跑; rev 不同 → 更新+保存+(connected)热重载;
//!   windows_app 比本机新且不在忙 → updateState=available (更新提示, W2 才自更新);
//!   Revoked → 静默断开+清凭据+unpaired; 瞬时错误静默 (下次心跳自动重试)。
//! - start_background_timers: 心跳 25s + 遥测轮询 8s (Mac startBackgroundTimers) +
//!   网络变化监视 (出口探测 1s 采样, 去抖 1.4s → handle_network_shift)。
//! - check_for_updates: 对齐 checkForUpdates(userInitiated:) —— 手动检查+提示。
//! - show_notice: 3.6s 自动清除 (世代号防止旧提示清掉新提示)。
//!
//! 操作级互斥 (审查 M1): connect / disconnect / hot_reload / recover / 接管切换 / unpair
//! 全程持 op_lock 相互串行 (busy 守卫 alone 是 TOCTOU)。持锁变体
//! (connect_internal_locked / disconnect_internal) 不再取锁; hot_reload 成功后的
//! 遥测刷新移到锁外 (refresh→recover 要再取锁, tokio Mutex 不可重入)。

use crate::core::{credential::DeviceCredential, phase::ConnectionPhase, routing::{RoutingMode, TakeoverMode}, strings};
use crate::core::updater::is_newer_semver;
use crate::platform::network_watch::{self, NetworkWatch};
use crate::platform::{credential_store, sysinfo, system_proxy};
use crate::services::panel_client::{PanelClient, PanelError};
use crate::services::service_bridge::ServiceBridge;
use crate::services::singbox_engine::{SingBoxEngine, MIXED_PORT};
use crate::state::{AppState, UpdateState};
use serde::Serialize;
use std::collections::VecDeque;
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};
use tauri::{AppHandle, Emitter, Manager};

/// 速率历史样本数 (对齐 Mac rateHistory 28)。
pub const RATE_HISTORY_LEN: usize = 28;

/// 遥测快照事件名 (前端监听)。
pub const TELEMETRY_EVENT: &str = "zp://telemetry";

fn now_epoch_secs() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_secs())
        .unwrap_or(0)
}

/// 发给前端的遥测快照 (对齐 Mac TelemetrySnapshot 的 UI 可见字段)。
#[derive(Debug, Clone, Serialize)]
pub struct TelemetryView {
    pub active_node: String,
    pub latency_ms: Option<i64>,
    pub up_rate: i64,
    pub down_rate: i64,
    pub connected_secs: Option<i64>,
    /// 总吞吐 (up+down, bytes/s) 最近 28 个样本 —— UI 能量/火花线用。
    pub rate_history: Vec<i64>,
    /// 涟漪世代号 —— 变化时前端放双环冲击波 (对齐 Mac rippleGeneration)。
    pub ripple_gen: u64,
}

impl Default for TelemetryView {
    fn default() -> Self {
        Self {
            active_node: "自动优选".to_string(),
            latency_ms: None,
            up_rate: 0,
            down_rate: 0,
            connected_secs: None,
            rate_history: vec![0; RATE_HISTORY_LEN],
            ripple_gen: 0,
        }
    }
}

#[derive(Debug)]
struct TelemetryState {
    active_node: String,
    latency_ms: Option<i64>,
    up_rate: i64,
    down_rate: i64,
    connected_since: Option<u64>,
    rate_history: VecDeque<i64>,
    /// 涟漪世代号 (对齐 Mac rippleGeneration): 落位 connected / 断开落位 disconnected
    /// 时 +1, 前端据此放双环冲击波。静默重连不放。
    ripple_gen: u64,
}

impl Default for TelemetryState {
    fn default() -> Self {
        Self {
            active_node: "自动优选".to_string(),
            latency_ms: None,
            up_rate: 0,
            down_rate: 0,
            connected_since: None,
            rate_history: VecDeque::from_iter(std::iter::repeat_n(0, RATE_HISTORY_LEN)),
            ripple_gen: 0,
        }
    }
}

impl TelemetryState {
    fn view(&self) -> TelemetryView {
        TelemetryView {
            active_node: self.active_node.clone(),
            latency_ms: self.latency_ms,
            up_rate: self.up_rate,
            down_rate: self.down_rate,
            connected_secs: self.connected_since.map(|s| now_epoch_secs().saturating_sub(s) as i64),
            rate_history: self.rate_history.iter().copied().collect(),
            ripple_gen: self.ripple_gen,
        }
    }
}

pub struct ConnectionController {
    engine: SingBoxEngine,
    /// 常驻服务桥 (服务化 TUN 的通信入口; 离线时引擎自动降级子进程模式)。
    bridge: Arc<ServiceBridge>,
    resource_dir: Option<std::path::PathBuf>,
    telemetry: Arc<Mutex<TelemetryState>>,
    is_syncing: AtomicBool,
    is_probing: AtomicBool,
    is_recovering: AtomicBool,
    is_repairing_service: AtomicBool,
    notice_gen: AtomicU64,
    /// 高延迟自动复测节流时间戳 (避免每 8s 重复测速)。
    last_auto_reprobe: Mutex<Option<Instant>>,
    /// 后台循环 (心跳/遥测轮询/网络监视) 的停机开关 —— cleanup 时置位。
    shutdown: Arc<AtomicBool>,
    /// 操作级互斥 (审查 M1): connect / disconnect / hot_reload / recover /
    /// 接管切换 / unpair 全程持锁串行。tokio Mutex 不可重入 —— 持锁变体
    /// (connect_internal_locked / disconnect_internal) 不再取锁; hot_reload
    /// 成功后的 refresh 移到锁外 (refresh→recover 要再取锁)。
    op_lock: tokio::sync::Mutex<()>,
    /// P1-29 + Wave B: 服务端 /c/windows/app/latest 返回的期望 SHA-256 与签名清单。
    available_update_sha256: Mutex<Option<String>>,
    available_update_manifest: Mutex<Option<serde_json::Value>>,
    available_update_manifest_path: Mutex<Option<String>>,
    /// Phase A 零断流热切: 跟踪结构化配置版本与已应用的 ai_hint epoch。
    last_structural_rev: Mutex<String>,
    last_applied_hint_epoch: Mutex<i64>,
    last_effective_exit: Mutex<String>,
    last_default_chain: Mutex<String>,
    last_has_chain: AtomicBool,
    pending_exit_push: Mutex<Option<String>>,
    /// 每次切换/回滚/解绑凭据自增，拦截旧面板在途心跳覆盖新凭据或误触发解绑。
    credential_generation: AtomicU64,
}

impl ConnectionController {
    /// 构建控制器并接线引擎回调。work_dir = %LOCALAPPDATA%\ZeroProxy。
    pub fn new(app: &AppHandle) -> Self {
        let engine = SingBoxEngine::new(credential_store::app_dir());
        let bridge = Arc::new(ServiceBridge::new());
        engine.set_service_bridge(Arc::clone(&bridge));
        let resource_dir = app.path().resource_dir().ok();
        let telemetry = Arc::new(Mutex::new(TelemetryState::default()));
        let shutdown = Arc::new(AtomicBool::new(false));
        let ctl = Self {
            engine,
            bridge: Arc::clone(&bridge),
            resource_dir,
            telemetry: Arc::clone(&telemetry),
            is_syncing: AtomicBool::new(false),
            is_probing: AtomicBool::new(false),
            is_recovering: AtomicBool::new(false),
            is_repairing_service: AtomicBool::new(false),
            notice_gen: AtomicU64::new(0),
            last_auto_reprobe: Mutex::new(None),
            shutdown: Arc::clone(&shutdown),
            op_lock: tokio::sync::Mutex::new(()),
            available_update_sha256: Mutex::new(None),
            available_update_manifest: Mutex::new(None),
            available_update_manifest_path: Mutex::new(None),
            last_structural_rev: Mutex::new(String::new()),
            last_applied_hint_epoch: Mutex::new(0),
            last_effective_exit: Mutex::new(String::new()),
            last_default_chain: Mutex::new(String::new()),
            last_has_chain: AtomicBool::new(false),
            pending_exit_push: Mutex::new(None),
            credential_generation: AtomicU64::new(0),
        };

        // 流量回调: sing-box traffic WS 帧 {up,down} → 遥测 + 推前端。
        {
            let t = Arc::clone(&telemetry);
            let app_bg = app.clone();
            ctl.engine.set_traffic_callback(Arc::new(move |up, down| {
                let view = {
                    let mut guard = t.lock().unwrap_or_else(|e| e.into_inner());
                    guard.up_rate = up;
                    guard.down_rate = down;
                    guard.rate_history.push_back(up.saturating_add(down));
                    while guard.rate_history.len() > RATE_HISTORY_LEN {
                        guard.rate_history.pop_front();
                    }
                    guard.view()
                };
                let _ = app_bg.emit_to("main", TELEMETRY_EVENT, view);
            }));
        }

        {
            let app_bg = app.clone();
            ctl.engine.set_drain_callback(Arc::new(move || {
                let state = app_bg.state::<AppState>();
                state.set_port_drain(&app_bg, true);
            }));
        }

        // 意外退出回调: 世代守卫已过滤热重载换进程 —— 到这里就是真掉落 → 自愈。
        {
            let app_bg = app.clone();
            ctl.engine.set_exit_callback(Arc::new(move |code| {
                let app2 = app_bg.clone();
                tauri::async_runtime::spawn(async move {
                    let Some(ctl) = app2.try_state::<ConnectionController>() else {
                        return;
                    };
                    let lang = app2.state::<AppState>().lang.lock().unwrap().clone();
                    let reason = strings::core_crashed(&lang, code);
                    ctl.recover_after_drop(&app2, reason).await;
                });
            }));
        }

        // 后台定时器 (对齐 Mac startBackgroundTimers): 心跳 25s / 遥测轮询 8s /
        // 网络变化监视 1s 轮询。循环每个 tick 用 try_state 取控制器 ——
        // manage() 在 setup 里同步完成, 远早于首个 tick。
        ctl.start_background_timers(app);

        // 服务首探: UI 不必等 8s 才有第一帧 (service_online 决定 TUN 档位可用性)。
        {
            let bridge0 = Arc::clone(&bridge);
            let app_bg = app.clone();
            tauri::async_runtime::spawn(async move {
                let online =
                    tokio::task::spawn_blocking(move || bridge0.probe()).await.unwrap_or(false);
                if let Some(s) = app_bg.try_state::<AppState>() {
                    s.set_service_online(&app_bg, online);
                }
            });
        }

        ctl
    }

    /// 对齐 Mac startBackgroundTimers() (25s 心跳 + 8s 代理轮询),
    /// 另加 Windows 侧网络变化监视 (NWPathMonitor 的近似, 见 platform::network_watch)。
    fn start_background_timers(&self, app: &AppHandle) {
        // ── 心跳循环: 25s 一次 (Mac heartbeatTimer)。
        let shutdown = Arc::clone(&self.shutdown);
        let app_hb = app.clone();
        tauri::async_runtime::spawn(async move {
            loop {
                tokio::time::sleep(Duration::from_secs(25)).await;
                if shutdown.load(Ordering::Relaxed) {
                    break;
                }
                let Some(ctl) = app_hb.try_state::<ConnectionController>() else {
                    break;
                };
                ctl.heartbeat_tick(&app_hb).await;
            }
        });

        // ── 遥测轮询: 8s 一次 (Mac proxyPollTimer; 内含内核存活检查 + 自愈)。
        let shutdown = Arc::clone(&self.shutdown);
        let app_poll = app.clone();
        tauri::async_runtime::spawn(async move {
            loop {
                tokio::time::sleep(Duration::from_secs(8)).await;
                if shutdown.load(Ordering::Relaxed) {
                    break;
                }
                let Some(ctl) = app_poll.try_state::<ConnectionController>() else {
                    break;
                };
                // 服务探测与 phase 无关 —— 任何阶段都刷新 service_online。
                ctl.service_probe_tick(&app_poll).await;
                ctl.refresh_proxy_telemetry(&app_poll).await;
            }
        });

        // ── 网络变化与睡眠唤醒监视: 1s 采样出口签名 + 墙钟跳跃检测 (同 IP 休眠唤醒自愈)。
        let shutdown = Arc::clone(&self.shutdown);
        let app_net = app.clone();
        let mut watch = NetworkWatch::new();
        tauri::async_runtime::spawn(async move {
            loop {
                tokio::time::sleep(network_watch::POLL_INTERVAL).await;
                if shutdown.load(Ordering::Relaxed) {
                    break;
                }
                let sig = network_watch::current_signature();
                if watch.observe_with_wall(&sig, Instant::now(), SystemTime::now()) {
                    let Some(ctl) = app_net.try_state::<ConnectionController>() else {
                        break;
                    };
                    ctl.handle_network_shift(&app_net).await;
                }
            }
        });
    }

    pub fn telemetry_view(&self) -> TelemetryView {
        self.telemetry.lock().unwrap_or_else(|e| e.into_inner()).view()
    }

    fn emit_telemetry(&self, app: &AppHandle) {
        let view = self.telemetry_view();
        let _ = app.emit_to("main", TELEMETRY_EVENT, view);
    }

    fn lang(&self, app: &AppHandle) -> String {
        app.state::<AppState>().lang.lock().unwrap().clone()
    }

    /// 提示横幅: 设置 + 3.6s 后自动清除 (世代号: 新提示出现则旧定时器失效)。
    fn show_notice(&self, app: &AppHandle, text: String) {
        let gen = self.notice_gen.fetch_add(1, Ordering::SeqCst) + 1;
        app.state::<AppState>().set_notice(app, text);
        let app_bg = app.clone();
        tauri::async_runtime::spawn(async move {
            tokio::time::sleep(Duration::from_millis(3600)).await;
            let Some(ctl) = app_bg.try_state::<ConnectionController>() else {
                return;
            };
            if ctl.notice_gen.load(Ordering::SeqCst) == gen {
                let state = app_bg.state::<AppState>();
                state.clear_notice();
                state.emit(&app_bg);
            }
        });
    }

    // ─────────────────────────────────────────────── 配置缓存

    fn cached_config_path(&self) -> std::path::PathBuf {
        credential_store::app_dir().join("cached-singbox.json")
    }

    fn write_cached_config(&self, data: &[u8]) {
        let path = self.cached_config_path();
        if let Err(e) = std::fs::create_dir_all(path.parent().unwrap_or(std::path::Path::new("."))) {
            log::warn!("配置缓存目录创建失败: {e}");
            return;
        }
        // P2(6c): tmp+rename 原子写, 写一半被杀不损坏离线回退缓存。
        let tmp = path.with_extension("json.tmp");
        let result = std::fs::write(&tmp, data).and_then(|()| std::fs::rename(&tmp, &path));
        if let Err(e) = result {
            log::warn!("配置缓存写入失败: {e}");
        }
    }

    fn read_cached_config(&self) -> Option<Vec<u8>> {
        std::fs::read(self.cached_config_path()).ok()
    }

    /// P1-30: 清理本地缓存配置 (重配对与被解绑时调用, 防止旧面板配置/凭据残留)。
    pub fn clear_cached_config(&self) {
        let _ = std::fs::remove_file(self.cached_config_path());
    }

    pub fn read_cached_config_snapshot(&self) -> Option<Vec<u8>> {
        self.read_cached_config()
    }

    pub fn write_cached_config_snapshot(&self, data: &[u8]) {
        self.write_cached_config(data);
    }

    /// 跨面板切换/回滚/解绑时递增凭据代际，确保旧面板在途心跳无法覆写新凭据。
    pub fn bump_credential_generation(&self) -> u64 {
        self.credential_generation.fetch_add(1, Ordering::SeqCst) + 1
    }

    /// 切换面板或解绑时重置单面板同步状态，防止旧面板 structural_rev / ai_hint / exit 状态串味。
    pub fn reset_per_panel_state(&self) {
        *self.last_structural_rev.lock().unwrap_or_else(|e| e.into_inner()) = String::new();
        *self.last_applied_hint_epoch.lock().unwrap_or_else(|e| e.into_inner()) = 0;
        *self.last_effective_exit.lock().unwrap_or_else(|e| e.into_inner()) = String::new();
        *self.last_default_chain.lock().unwrap_or_else(|e| e.into_inner()) = String::new();
        self.last_has_chain.store(false, Ordering::Relaxed);
        *self.pending_exit_push.lock().unwrap_or_else(|e| e.into_inner()) = None;
        *self.available_update_sha256.lock().unwrap_or_else(|e| e.into_inner()) = None;
        *self.available_update_manifest.lock().unwrap_or_else(|e| e.into_inner()) = None;
        *self.available_update_manifest_path.lock().unwrap_or_else(|e| e.into_inner()) = None;
    }

    /// 调用方已持 op_lock 时直接连接 (用于跨面板原子切换，失败返回 false 供调用方回滚)。
    pub async fn connect_locked_with_prefetched(&self, app: &AppHandle, prefetched: Option<Vec<u8>>) -> bool {
        if let Some(ref data) = prefetched {
            if !data.is_empty() {
                self.write_cached_config(data);
            }
        }
        self.connect_internal(app).await;
        app.state::<AppState>().current_phase() == ConnectionPhase::Connected
    }

    /// P1-30: 供配对流程获取统一操作锁, 防止配对与连接/断开/解绑并发踩踏。
    pub async fn lock_op(&self) -> tokio::sync::MutexGuard<'_, ()> {
        self.op_lock.lock().await
    }

    /// P1-30: 调用方已持 op_lock 时的静默断开。返回是否确认停干净且代理已还原。
    /// 必须走同步拆除：disconnect_internal 的心跳 spawn 会再回到本函数，异步环会让 future 失去 Send。
    pub fn disconnect_locked_silent(&self, app: &AppHandle) -> bool {
        self.disconnect_sync(app, true)
    }

    /// P1-30: 统一在已持 op_lock 时处理设备被面板解绑 (拆代理 + 停内核 + 清缓存与凭据 + Unpaired)。
    fn handle_revoked_locked(&self, app: &AppHandle) {
        let state = app.state::<AppState>();
        let _ = self.disconnect_locked_silent(app);
        self.clear_cached_config();
        let _ = credential_store::clear();
        state.set_credential(None);
        self.bump_credential_generation();
        self.reset_per_panel_state();
        state.set_phase(app, ConnectionPhase::Unpaired);
        let lang = self.lang(app);
        self.show_notice(app, strings::unbound_remotely(&lang));
    }

    // ─────────────────────────────────────────────── 主开关

    /// 对齐 Mac toggleConnection。
    pub async fn toggle_connection(&self, app: &AppHandle) {
        let phase = app.state::<AppState>().current_phase();
        match phase {
            ConnectionPhase::Disconnected | ConnectionPhase::Error(_) => self.connect(app).await,
            ConnectionPhase::Connected | ConnectionPhase::Reconnecting => self.disconnect(app).await,
            _ => {}
        }
    }

    /// 对齐 Mac connect() (带 busy 守卫)。
    /// 审查 M1: busy 在锁内复查 —— 旧的「先查后做」是 TOCTOU
    /// (同 tick 到达的两条命令双双通过检查 → 两份 engine.start 交错)。
    pub async fn connect(&self, app: &AppHandle) {
        let _guard = self.op_lock.lock().await;
        if app.state::<AppState>().current_phase().is_busy() {
            return;
        }
        self.connect_internal(app).await;
    }

    /// 对齐 Mac connectInternal()。自愈路径 (phase 已是 .reconnecting) 必须走这里。
    /// 审查 M1: 前提 —— 调用方持 op_lock (connect / recover_after_drop /
    /// set_takeover_mode 都持); 本函数自身不再取锁 (tokio Mutex 不可重入)。
    ///
    /// 盒装 future 是为了打断 opaque 类型环:
    /// connect_internal → 后台 block → refresh → recover → connect_internal。
    /// 环上任何一处展开都会绕回自身; 盒装后所有调用方只看到具体类型。
    fn connect_internal<'a>(
        &'a self,
        app: &'a AppHandle,
    ) -> std::pin::Pin<Box<dyn std::future::Future<Output = ()> + Send + 'a>> {
        Box::pin(self.connect_inner_locked(app))
    }

    /// 审查 M1: 调用方持 op_lock (见 connect_internal)。
    async fn connect_inner_locked(&self, app: &AppHandle) {
        let state = app.state::<AppState>();
        let Some(cred) = state.current_credential() else {
            state.set_phase(app, ConnectionPhase::Unpaired);
            return;
        };
        state.set_phase(app, ConnectionPhase::Connecting);

        let mode = *state.routing_mode.lock().unwrap();
        let exit = state.exit_mode.lock().unwrap().clone();
        let takeover = *state.takeover_mode.lock().unwrap();
        let panel_host = cred.panel_host();
        let client = PanelClient::new(cred.insecure_tls);

        // 拉配置: revoked 单独识别; 其他错误回落缓存 (面板瞬时重启不断网)。
        let config: Vec<u8> = match client.fetch_singbox_config(&cred, mode, &exit).await {
            Ok(fetched) => {
                self.write_cached_config(&fetched);
                state.set_last_sync_ts(app, Some(now_epoch_secs() as i64));
                fetched
            }
            Err(PanelError::Revoked) => {
                disable_proxy_or_log();
                self.engine.stop();
                self.on_revoked(app);
                return;
            }
            Err(e) => match self.read_cached_config() {
                Some(cached) if !cached.is_empty() => cached,
                _ => {
                    disable_proxy_or_log();
                    self.engine.stop();
                    self.set_error(app, e.message());
                    return;
                }
            },
        };

        let lang = self.lang(app);
        // 内核启动 (含 sing-box check + waitUntilReady)。
        if let Err(e) = self
            .engine
            .start(&config, &panel_host, takeover, self.resource_dir.as_deref())
            .await
        {
            disable_proxy_or_log();
            self.engine.stop();
            self.set_error(app, e.message_for_lang(&lang));
            return;
        }

        // 接管: smartProxy → WinINET 指向本地 mixed 入站 (面板域名进 bypass);
        // TUN → 系统代理不参与 (W2 UAC 提权)。失败必须如实报错，不能显示已连接。
        if let Err(detail) = self.apply_takeover(&cred, takeover) {
            disable_proxy_or_log();
            self.engine.stop();
            self.set_error(app, strings::proxy_takeover_failed(&lang, &detail));
            return;
        }

        // 遥测落位 + 阶段落位。
        {
            let mut t = self.telemetry.lock().unwrap_or_else(|e| e.into_inner());
            t.connected_since = Some(now_epoch_secs());
            t.up_rate = 0;
            t.down_rate = 0;
            t.latency_ms = None;
        }
        state.set_phase(app, ConnectionPhase::Connected);
        // 落位 connected → 放双环冲击波 (对齐 Mac rippleGeneration &+= 1)。
        self.telemetry
            .lock()
            .unwrap_or_else(|e| e.into_inner())
            .ripple_gen += 1;
        self.emit_telemetry(app);

        // 后台: 延迟探测 + 遥测刷新 + 心跳 (对齐 Mac 的连接后三连)。
        // dyn 协变擦除 block 的 opaque 类型, 打断
        // connect_internal → spawn(F::Output 投影) → block → refresh → recover → connect_internal 环。
        let app_bg = app.clone();
        let task: std::pin::Pin<Box<dyn std::future::Future<Output = ()> + Send>> =
            Box::pin(async move {
                let Some(ctl) = app_bg.try_state::<ConnectionController>() else {
                    return;
                };
                ctl.engine.trigger_delay_probe().await;
                ctl.refresh_proxy_telemetry(&app_bg).await;
                ctl.heartbeat_tick(&app_bg).await;
            });
        tauri::async_runtime::spawn(task);
    }

    /// 对齐 Mac disconnect() (用户断开: 仅 connected/reconnecting/connecting 可断)。
    /// 审查 M1: 全程持锁, phase 在锁内复查 —— 旧版 disconnect 与心跳热同步的
    /// engine.start 无互斥 → 停掉的进程被新 start 顶替后留下僵尸内核。
    pub async fn disconnect(&self, app: &AppHandle) {
        let _guard = self.op_lock.lock().await;
        let phase = app.state::<AppState>().current_phase();
        if !matches!(
            phase,
            ConnectionPhase::Connected | ConnectionPhase::Reconnecting | ConnectionPhase::Connecting
        ) {
            return;
        }
        self.disconnect_internal(app, false).await;
    }

    /// 同步拆除。不 spawn 心跳，避免与 heartbeat → revoked → disconnect 形成不可 Send 的 future 环。
    fn disconnect_sync(&self, app: &AppHandle, silent: bool) -> bool {
        let state = app.state::<AppState>();
        if !silent {
            state.set_phase(app, ConnectionPhase::Disconnecting);
        }
        // 审查 M2: 还原失败不许吞 —— 内核已停、代理还指着它、界面却显示
        // 「已断开」: 全网流量黑洞, 是撒谎。记下, 并入下方 error 路径。
        let restore_failed = match system_proxy::disable() {
            Ok(()) => None,
            Err(e) => {
                log::error!("系统代理还原失败: {e}");
                Some(e.to_string())
            }
        };
        let stopped = self.engine.stop();
        {
            let mut t = self.telemetry.lock().unwrap_or_else(|e| e.into_inner());
            t.up_rate = 0;
            t.down_rate = 0;
            t.connected_since = None;
            t.rate_history = VecDeque::from_iter(std::iter::repeat_n(0, RATE_HISTORY_LEN));
        }
        self.emit_telemetry(app);
        if let Some(detail) = restore_failed {
            // 界面不许撒谎: 内核停了但系统代理没还原 → error 如实报。
            let lang = self.lang(app);
            let msg = strings::teardown_incomplete(&lang, &detail);
            state.set_phase(app, ConnectionPhase::Error(msg.clone()));
            if !silent {
                self.show_notice(app, msg);
            }
            return false;
        }
        if !stopped {
            // 界面不许撒谎: 内核没确认停干净就是 error。
            let lang = self.lang(app);
            let msg = strings::engine_stuck(&lang);
            state.set_phase(app, ConnectionPhase::Error(msg.clone()));
            if !silent {
                self.show_notice(app, msg);
            }
            return false;
        }
        let phase = if state.current_credential().is_some() {
            ConnectionPhase::Disconnected
        } else {
            ConnectionPhase::Unpaired
        };
        // 落位「已断开」同样放双环冲击波 (与连接动画对称); 静默断开 (热同步重连)
        // 不放, 保持无感 —— 对齐 Mac disconnectInternal。
        let ripple = !silent && phase == ConnectionPhase::Disconnected;
        state.set_phase(app, phase);
        if ripple {
            self.telemetry
                .lock()
                .unwrap_or_else(|e| e.into_inner())
                .ripple_gen += 1;
        }
        true
    }

    /// 对齐 Mac disconnectInternal()。silent = 热同步/解绑/模式切换的内部断开。
    /// 审查 M1: 前提 —— 调用方持 op_lock (disconnect / set_takeover_mode / unpair)。
    /// 返回是否确认停干净且系统代理已还原。
    async fn disconnect_internal(&self, app: &AppHandle, silent: bool) -> bool {
        let ok = self.disconnect_sync(app, silent);
        if ok && !silent {
            // dyn 协变: 心跳 → 热重载 → 遥测刷新 → 自愈 → connect_internal 成环。
            let app_bg = app.clone();
            let task: std::pin::Pin<Box<dyn std::future::Future<Output = ()> + Send>> =
                Box::pin(async move {
                    if let Some(ctl) = app_bg.try_state::<ConnectionController>() {
                        ctl.heartbeat_tick(&app_bg).await;
                    }
                });
            tauri::async_runtime::spawn(task);
        }
        ok
    }

    fn apply_takeover(&self, cred: &DeviceCredential, takeover: TakeoverMode) -> Result<(), String> {
        let panel_host = cred.panel_host();
        match takeover {
            TakeoverMode::SmartProxy => {
                let extra: Vec<String> = if panel_host.is_empty() {
                    Vec::new()
                } else {
                    vec![panel_host]
                };
                system_proxy::enable("127.0.0.1", MIXED_PORT, &extra).map_err(|e| e.to_string())
            }
            TakeoverMode::EnhancedTun => {
                // TUN 本体由常驻服务里的 sing-box 接管 (SYSTEM 身份, 配置带
                // auto_route/strict_route, 起停零弹窗); 客户端这里只还原系统
                // 代理, 避免代理与 TUN 双重接管。服务化前后语义一致。
                system_proxy::disable().map_err(|e| e.to_string())
            }
        }
    }

    fn set_error(&self, app: &AppHandle, message: String) {
        let state = app.state::<AppState>();
        state.set_phase(app, ConnectionPhase::Error(message.clone()));
        self.show_notice(app, message);
    }

    /// 面板端解绑 (403+「凭据」): 清凭据回未配对。
    fn on_revoked(&self, app: &AppHandle) {
        let state = app.state::<AppState>();
        let _ = credential_store::clear();
        state.set_credential(None);
        self.bump_credential_generation();
        self.reset_per_panel_state();
        state.set_phase(app, ConnectionPhase::Unpaired);
        let lang = self.lang(app);
        self.show_notice(app, strings::unbound_remotely(&lang));
    }

    // ─────────────────────────────────────────────── 模式切换

    /// 对齐 Mac setRoutingMode: 持久化; connected → 热重载。
    pub async fn set_routing_mode(&self, app: &AppHandle, mode: RoutingMode) {
        let state = app.state::<AppState>();
        {
            let mut cur = state.routing_mode.lock().unwrap();
            if *cur == mode {
                return;
            }
            *cur = mode;
        }
        crate::persist_prefs(app);
        state.emit(app);
        // 连接进行中先等操作锁：connect 已按旧分流拉配置时，落位后再按新档热重载。
        // 未连接只持久化，下次连接会按新档拉取，避免离线时误报同步失败。
        let phase_after = {
            let _guard = self.op_lock.lock().await;
            state.current_phase()
        };
        if phase_after == ConnectionPhase::Connected {
            let lang = self.lang(app);
            let reason = strings::routing_switched(&lang, mode.localized_title(&lang));
            self.hot_reload_config(app, reason).await;
        }
    }

    pub async fn set_exit_mode(&self, app: &AppHandle, mode: String) {
        let state = app.state::<AppState>();
        let previous = {
            let mut cur = state.exit_mode.lock().unwrap();
            if *cur == mode {
                return;
            }
            let prev = cur.clone();
            *cur = mode.clone();
            prev
        };
        {
            let mut push = self
                .pending_exit_push
                .lock()
                .unwrap_or_else(|e| e.into_inner());
            *push = Some(mode.clone());
        }
        crate::persist_prefs(app);
        state.emit(app);
        let phase_after = {
            let _guard = self.op_lock.lock().await;
            state.current_phase()
        };
        let lang = self.lang(app);
        let title = exit_title(&lang, &mode);
        let reason = strings::routing_switched(&lang, title);
        if phase_after == ConnectionPhase::Connected {
            let target_effective = if mode.is_empty() {
                self.last_effective_exit
                    .lock()
                    .unwrap_or_else(|e| e.into_inner())
                    .clone()
            } else {
                mode.clone()
            };
            let default_chain = self
                .last_default_chain
                .lock()
                .unwrap_or_else(|e| e.into_inner())
                .clone();
            if !target_effective.is_empty()
                && self
                    .engine
                    .apply_exit_mode(&target_effective, Some(default_chain.as_str()))
                    .await
            {
                *self
                    .last_effective_exit
                    .lock()
                    .unwrap_or_else(|e| e.into_inner()) = target_effective;
                self.refresh_proxy_telemetry(app).await;
                self.show_notice(app, reason);
                self.heartbeat_tick(app).await;
                return;
            }
            let ok = self.hot_reload_config(app, reason).await;
            if !ok && state.current_phase() == ConnectionPhase::Connected {
                // 失败且已回滚到旧配置: UI 选项同步回退, 绝不展示未生效的出口模式
                *state.exit_mode.lock().unwrap() = previous;
                *self
                    .pending_exit_push
                    .lock()
                    .unwrap_or_else(|e| e.into_inner()) = None;
                crate::persist_prefs(app);
                state.emit(app);
            } else {
                self.heartbeat_tick(app).await;
            }
        } else {
            self.heartbeat_tick(app).await;
        }
    }

    /// 对齐 Mac setTakeoverMode: busy 守卫 + 持久化; connected → 静默断开+重连。
    /// 审查 M1: 全程持锁 —— 内部 disconnect_internal / connect_internal 均为持锁变体。
    pub async fn set_takeover_mode(&self, app: &AppHandle, mode: TakeoverMode) {
        let _guard = self.op_lock.lock().await;
        let state = app.state::<AppState>();
        // 审查 MIN-1: busy 守卫前移 (对齐 Mac L351-353: 先查 busy 再写模式)。
        // 旧顺序 busy 期间也会把新模式写进状态 —— 与在途操作交叉。
        {
            let cur = state.takeover_mode.lock().unwrap();
            if *cur == mode || state.current_phase().is_busy() {
                return;
            }
        }
        let previous = *state.takeover_mode.lock().unwrap();
        {
            let mut cur = state.takeover_mode.lock().unwrap();
            *cur = mode;
        }
        crate::persist_prefs(app);
        state.emit(app);
        if state.current_phase() == ConnectionPhase::Connected {
            // 切模式全程进入 Disconnecting，避免 8s 遥测轮询把「内核刚停」误判成掉线自愈。
            state.set_phase(app, ConnectionPhase::Disconnecting);
            let stopped = self.disconnect_internal(app, true).await;
            if !stopped {
                *state.takeover_mode.lock().unwrap() = previous;
                crate::persist_prefs(app);
                if self.engine.is_running() {
                    state.set_phase(app, ConnectionPhase::Connected);
                    let lang = self.lang(app);
                    self.show_notice(app, strings::mode_switch_cancelled(&lang, previous));
                }
                state.emit(app);
                return;
            }
            {
                let mut t = self.telemetry.lock().unwrap_or_else(|e| e.into_inner());
                t.active_node = "自动优选".to_string();
                t.latency_ms = None;
            }
            // 持锁中: 用持锁变体 (connect() 会二次取锁 → 死锁)。
            self.connect_internal(app).await;
        }
    }

    /// 对齐 Mac syncNow。
    pub async fn sync_now(&self, app: &AppHandle) {
        let lang = self.lang(app);
        self.hot_reload_config(app, strings::config_synced(&lang)).await;
    }

    /// 对齐 Mac reprobeNow (isProbing 守卫)。
    pub async fn reprobe_now(&self, app: &AppHandle) {
        let state = app.state::<AppState>();
        if state.current_phase() != ConnectionPhase::Connected {
            return;
        }
        if self.is_probing.swap(true, Ordering::SeqCst) {
            return; // 已有探测在跑
        }
        let app_bg = app.clone();
        tauri::async_runtime::spawn(async move {
            let Some(ctl) = app_bg.try_state::<ConnectionController>() else {
                return;
            };
            ctl.engine.trigger_delay_probe().await;
            ctl.refresh_proxy_telemetry(&app_bg).await;
            ctl.is_probing.store(false, Ordering::SeqCst);
            let lang = ctl.lang(&app_bg);
            ctl.show_notice(&app_bg, strings::reprobe_done(&lang));
        });
    }

    /// 高延迟一键「换更快节点」: 触发全节点测速并零断流切换至延迟最低的健康节点。
    pub async fn switch_faster_node(&self, app: &AppHandle) {
        let state = app.state::<AppState>();
        if state.current_phase() != ConnectionPhase::Connected {
            return;
        }
        if self.is_probing.swap(true, Ordering::SeqCst) {
            return;
        }
        let switched = self.engine.switch_to_fastest_node().await;
        self.refresh_proxy_telemetry(app).await;
        self.is_probing.store(false, Ordering::SeqCst);
        let lang = self.lang(app);
        match switched {
            Some((node, delay_ms)) => {
                self.show_notice(app, strings::faster_node_switched(&lang, &node, delay_ms));
            }
            None => {
                self.show_notice(app, strings::already_fastest_node(&lang));
            }
        }
    }

    /// 客户端内「一键修复」TUN 常驻服务注册: 提权运行 zeroproxy-service.exe install
    /// 并轮询管道连通性，即时刷新 service_online 与 service_error。
    pub async fn repair_service(&self, app: &AppHandle) {
        if self.is_repairing_service.swap(true, Ordering::SeqCst) {
            return;
        }
        let state = app.state::<AppState>();
        state.set_service_repairing(app, true);
        let res_dir = self.resource_dir.clone();
        let install_res = tokio::task::spawn_blocking(move || {
            crate::services::service_host::repair_service_from_client(res_dir.as_deref())
        })
        .await
        .unwrap_or_else(|e| Err(format!("修复任务异常中断: {e}")));

        let lang = self.lang(app);
        match install_res {
            Ok(()) => {
                // 安装可能已轮换 <SID>.key 并重启了常驻服务, 必须先清空旧连接与旧密钥缓存再探测
                self.bridge.reset_for_reprobe();
                let mut online = false;
                let mut last_probe_err: Option<String> = None;
                for _ in 0..10 {
                    let bridge = Arc::clone(&self.bridge);
                    match tokio::task::spawn_blocking(move || bridge.probe_detailed())
                        .await
                        .unwrap_or_else(|e| Err(format!("探测任务异常中断: {e}")))
                    {
                        Ok(()) => {
                            online = true;
                            break;
                        }
                        Err(err) => {
                            last_probe_err = Some(err);
                        }
                    }
                    tokio::time::sleep(Duration::from_millis(400)).await;
                }
                if online {
                    state.set_service_online(app, true);
                    state.set_service_error(app, None);
                    self.show_notice(app, strings::service_repaired(&lang));
                } else {
                    let diag = tokio::task::spawn_blocking(move || {
                        crate::services::service_host::diagnose_service_unresponsive(
                            last_probe_err.as_deref(),
                        )
                    })
                    .await
                    .unwrap_or_else(|_| strings::service_repair_not_online(&lang));
                    let msg = strings::service_repair_not_online_detail(&lang, &diag);
                    state.set_service_error(app, Some(msg.clone()));
                    self.show_notice(app, msg);
                }
            }
            Err(e) => {
                state.set_service_error(app, Some(e.clone()));
                self.show_notice(app, strings::service_repair_failed(&lang, &e));
            }
        }
        state.set_service_repairing(app, false);
        self.is_repairing_service.store(false, Ordering::SeqCst);
    }

    /// 对齐 Mac unpair: 静默断开 → 清凭据+缓存 → 遥测归零 → unpaired。
    /// 审查 M1: 全程持锁 (内部 disconnect_internal 为持锁变体)。
    pub async fn unpair(&self, app: &AppHandle) {
        let _guard = self.op_lock.lock().await;
        let state = app.state::<AppState>();
        if state.current_phase().is_busy() {
            return;
        }
        self.disconnect_internal(app, true).await;
        let _ = credential_store::clear();
        let _ = std::fs::remove_file(self.cached_config_path());
        state.set_credential(None);
        self.bump_credential_generation();
        self.reset_per_panel_state();
        {
            let mut t = self.telemetry.lock().unwrap_or_else(|e| e.into_inner());
            *t = TelemetryState::default();
        }
        state.set_phase(app, ConnectionPhase::Unpaired);
        self.emit_telemetry(app);
        let lang = self.lang(app);
        self.show_notice(app, strings::unbound(&lang));
    }

    // ─────────────────────────────────────────────── 热重载

    /// 对齐 Mac hotReloadConfig。失败回滚旧配置 (engine.start 先停旧内核 ——
    /// 新配置起不来时内核已停, 必须拉回来, 拉不回就拆代理如实 error)。
    /// 审查 M1: 全程持锁。注意 refresh→recover 要再取 op_lock, 所以成功后的
    /// 遥测刷新移到锁外 (tokio Mutex 不可重入)。
    async fn hot_reload_config(&self, app: &AppHandle, reason: String) -> bool {
        let _guard = self.op_lock.lock().await;
        let state = app.state::<AppState>();
        let Some(cred) = state.current_credential() else {
            return false;
        };
        if self.is_syncing.swap(true, Ordering::SeqCst) {
            return false; // 已有一份同步在跑
        }

        let previous_config = self.read_cached_config().filter(|c| !c.is_empty());
        let panel_host = cred.panel_host();
        let mode = *state.routing_mode.lock().unwrap();
        let exit = state.exit_mode.lock().unwrap().clone();
        let takeover = *state.takeover_mode.lock().unwrap();
        let client = PanelClient::new(cred.insecure_tls);

        enum ReloadErr {
            Revoked,
            Other(String),
        }

        let was_connected = state.current_phase() == ConnectionPhase::Connected;
        let outcome: Result<(), ReloadErr> = async {
            let fresh = client
                .fetch_singbox_config(&cred, mode, &exit)
                .await
                .map_err(|e| match e {
                    PanelError::Revoked => ReloadErr::Revoked,
                    other => ReloadErr::Other(other.to_string()),
                })?;
            if state.current_phase() == ConnectionPhase::Connected {
                self.engine
                    .start(&fresh, &panel_host, takeover, self.resource_dir.as_deref())
                    .await
                    .map_err(|e| ReloadErr::Other(e.message_for_lang(&self.lang(app))))?;
                self.write_cached_config(&fresh);
                if matches!(takeover, TakeoverMode::SmartProxy) {
                    let extra: Vec<String> = if panel_host.is_empty() {
                        Vec::new()
                    } else {
                        vec![panel_host.clone()]
                    };
                    // 审查 M2: 重指失败不吞 —— 内核已换、代理还指旧端口, 要能发现。
                    system_proxy::enable("127.0.0.1", MIXED_PORT, &extra)
                        .map_err(|e| ReloadErr::Other(strings::proxy_takeover_failed(&self.lang(app), &e.to_string())))?;
                }
                self.engine.trigger_delay_probe().await;
            } else {
                self.write_cached_config(&fresh);
            }
            Ok(())
        }
        .await;

        self.is_syncing.store(false, Ordering::SeqCst);
        let lang = self.lang(app);
        let reprobe;
        let succeeded = outcome.is_ok();
        match outcome {
            Ok(()) => {
                state.set_last_sync_ts(app, Some(now_epoch_secs() as i64));
                self.show_notice(app, reason);
                reprobe = state.current_phase() == ConnectionPhase::Connected;
            }
            Err(ReloadErr::Revoked) => {
                // P1-30: 绝不吞掉 PanelError::Revoked — 锁内立刻停核清缓存与凭据并回 Unpaired
                self.handle_revoked_locked(app);
                reprobe = false;
            }
            Err(ReloadErr::Other(e)) => {
                // P1-30: 离线态 syncNow 失败不把 Disconnected 误置成 Error
                if !was_connected || state.current_phase() != ConnectionPhase::Connected {
                    self.show_notice(app, strings::sync_failed(&lang, &e));
                    reprobe = false;
                } else {
                    let mut recovered = false;
                    if let Some(prev) = previous_config {
                        if self
                            .engine
                            .start(&prev, &panel_host, takeover, self.resource_dir.as_deref())
                            .await
                            .is_ok()
                        {
                            self.engine.trigger_delay_probe().await;
                            recovered = true;
                        }
                    }
                    if !recovered {
                        disable_proxy_or_log();
                        self.engine.stop();
                        state.set_phase(app, ConnectionPhase::Error(strings::sync_failed(&lang, &e)));
                    }
                    self.show_notice(app, strings::sync_failed(&lang, &e));
                    reprobe = recovered;
                }
            }
        }
        // 审查 M1: refresh→recover 要再取 op_lock —— 放到锁外调用。
        drop(_guard);
        if reprobe {
            self.refresh_proxy_telemetry(app).await;
        }
        succeeded
    }

    // ─────────────────────────────────────────────── 自愈 & 心跳

    /// 对齐 Mac handleNetworkShift (网络切换通知的入口, W1-6 接线)。
    pub async fn handle_network_shift(&self, app: &AppHandle) {
        let state = app.state::<AppState>();
        // 审查 OBS-新1: 入口持 op_lock 并在锁内复查 phase —— 外层检查与
        // set_phase 之间用户 disconnect 若恰好完成 (phase=Disconnected),
        // 不复查则 Reconnecting 覆盖 Disconnected, 自愈把已断开的连接「复活」。
        // recover_after_drop / refresh_proxy_telemetry 内部要再取 op_lock,
        // 故锁只覆盖到 is_running 判定, 之后放锁再调。
        let mut need_recover = false;
        {
            let _guard = self.op_lock.lock().await;
            if state.current_phase() != ConnectionPhase::Connected {
                return;
            }
            let Some(cred) = state.current_credential() else {
                return;
            };
            state.set_phase(app, ConnectionPhase::Reconnecting);
            // 网络切换可能重置 WinINET → 重指系统代理。
            let takeover = *state.takeover_mode.lock().unwrap();
            if matches!(takeover, TakeoverMode::SmartProxy) {
                let panel_host = cred.panel_host();
                let extra: Vec<String> = if panel_host.is_empty() {
                    Vec::new()
                } else {
                    vec![panel_host]
                };
                if system_proxy::enable("127.0.0.1", MIXED_PORT, &extra).is_err() {
                    need_recover = true;
                }
            }
            need_recover = need_recover || !self.engine.is_running();
        }
        if need_recover {
            let lang = self.lang(app);
            self.recover_after_drop(app, strings::network_recovered(&lang)).await;
            return;
        }
        self.engine.trigger_delay_probe().await;
        // P1-24: 锁内复查仍为 Reconnecting 时先落位 Connected, 再调 refresh_proxy_telemetry,
        // 避免 refresh_proxy_telemetry 首行 phase != Connected 守卫永远短路导致延迟不刷新。
        let promoted;
        {
            let _guard = self.op_lock.lock().await;
            if state.current_phase() == ConnectionPhase::Reconnecting {
                state.set_phase(app, ConnectionPhase::Connected);
                promoted = true;
            } else {
                promoted = false;
            }
        }
        if promoted {
            self.refresh_proxy_telemetry(app).await;
            self.heartbeat_tick(app).await;
        }
    }

    /// 对齐 Mac recoverAfterDrop (内核掉落/网络切换后的无感自愈)。
    /// 审查 M1: 全程持锁。调用方 (exit 回调 / 8s 轮询 / 网络切换 / 热重载后
    /// 遥测刷新) 要么不持锁、要么已放锁 —— 不会重入死锁。
    pub async fn recover_after_drop(&self, app: &AppHandle, reason: String) {
        let _guard = self.op_lock.lock().await;
        let state = app.state::<AppState>();
        if state.current_credential().is_none() {
            return;
        }
        // 审查 M1: 锁内复查 —— 排队期间若前一份自愈已完成 (connected 且内核在跑),
        // 不再重复断开重连 (旧的 is_recovering 去重盖不住这种交错)。
        if state.current_phase() == ConnectionPhase::Connected && self.engine.is_running() {
            return;
        }
        if self.is_recovering.swap(true, Ordering::SeqCst) {
            return; // 已有一份自愈在跑
        }
        state.set_phase(app, ConnectionPhase::Reconnecting);
        disable_proxy_or_log();
        self.engine.stop();
        tokio::time::sleep(Duration::from_millis(500)).await;
        // 必须 connect_internal: phase=.reconnecting 是 busy, connect() 会直接返回。
        // (持锁中 → connect_internal 是持锁变体, 不会再取锁。)
        self.connect_internal(app).await;
        self.is_recovering.store(false, Ordering::SeqCst);
        if state.current_phase() == ConnectionPhase::Connected {
            self.show_notice(app, reason);
        }
    }

    /// 对齐 Mac refreshProxyTelemetry (8s 轮询): 内核存活检查 + 当前节点查询。
    /// 服务探测 (8s tick + 启动首帧): 刷新 service_online —— 前端 TUN 档位
    /// 启用/禁用的依据。probe 是本地管道调用 (服务不在时 CreateFile 立即失败,
    /// 不拖 tick); spawn_blocking 包裹避免阻塞异步运行时。
    async fn service_probe_tick(&self, app: &AppHandle) {
        let bridge = Arc::clone(&self.bridge);
        let online = tokio::task::spawn_blocking(move || bridge.probe())
            .await
            .unwrap_or(false);
        if let Some(s) = app.try_state::<AppState>() {
            s.set_service_online(app, online);
        }
    }

    pub async fn refresh_proxy_telemetry(&self, app: &AppHandle) {
        let state = app.state::<AppState>();
        if state.current_phase() != ConnectionPhase::Connected {
            return;
        }
        // 内核存活检查: 进程掉了但 phase 还是 connected → 全网已断, 必须自愈。
        if !self.engine.is_running() {
            let lang = self.lang(app);
            self.recover_after_drop(app, strings::core_crashed(&lang, -1)).await;
            return;
        }
        let (node, latency) = self.engine.query_active_proxy().await;
        let current_latency = {
            let mut t = self.telemetry.lock().unwrap_or_else(|e| e.into_inner());
            t.active_node = node;
            // 审查 MIN-4: 探测失败 (latency=None) 保留旧值 —— 与 Mac 同款
            // (ConnectionController.swift:604 `if let ms`)。内核短暂 API 抖动时
            // 显示最后一次成功值优于 null; 真掉落由上方存活检查自愈兜底。
            if let Some(ms) = latency {
                t.latency_ms = Some(ms);
            }
            t.latency_ms
        };
        self.emit_telemetry(app);

        // 高延迟自动复测 (>= 260ms, 节流 >= 30s), 避免首连冷握手延迟长期红灯僵死。
        if current_latency.is_some_and(|ms| ms >= 260) {
            let should_reprobe = {
                let mut guard = self
                    .last_auto_reprobe
                    .lock()
                    .unwrap_or_else(|e| e.into_inner());
                let due = guard
                    .map(|t| t.elapsed() >= Duration::from_secs(30))
                    .unwrap_or(true);
                if due && !self.is_probing.load(Ordering::SeqCst) {
                    *guard = Some(Instant::now());
                    true
                } else {
                    false
                }
            };
            if should_reprobe {
                let app_bg = app.clone();
                tauri::async_runtime::spawn(async move {
                    let Some(ctl) = app_bg.try_state::<ConnectionController>() else {
                        return;
                    };
                    if ctl.is_probing.swap(true, Ordering::SeqCst) {
                        return;
                    }
                    ctl.engine.trigger_delay_probe().await;
                    let (n, l) = ctl.engine.query_active_proxy().await;
                    {
                        let mut t = ctl.telemetry.lock().unwrap_or_else(|e| e.into_inner());
                        t.active_node = n;
                        if let Some(ms) = l {
                            t.latency_ms = Some(ms);
                        }
                    }
                    ctl.emit_telemetry(&app_bg);
                    ctl.is_probing.store(false, Ordering::SeqCst);
                });
            }
        }
    }

    /// 对齐 Mac sendHeartbeatTick: 25s 定时 + 连接/断开后触发。
    pub async fn heartbeat_tick(&self, app: &AppHandle) {
        let state = app.state::<AppState>();
        let Some(mut cred) = state.current_credential() else {
            return;
        };
        let sent_gen = self.credential_generation.load(Ordering::SeqCst);
        let sent_device_id = cred.device_id.clone();
        let takeover = *state.takeover_mode.lock().unwrap();
        let actual = state.current_phase() == ConnectionPhase::Connected && self.engine.is_running();
        let node_metrics = if actual {
            let (node, latency, metrics) = self.engine.query_node_metrics().await;
            if !credential_generation_matches(
                sent_gen,
                &sent_device_id,
                self.credential_generation.load(Ordering::SeqCst),
                state.current_credential().as_ref().map(|c| c.device_id.as_str()),
            ) {
                return;
            }
            {
                let mut t = self.telemetry.lock().unwrap_or_else(|e| e.into_inner());
                t.active_node = node;
                if let Some(ms) = latency {
                    t.latency_ms = Some(ms);
                }
            }
            metrics
        } else {
            Vec::new()
        };
        let active_node = self
            .telemetry
            .lock()
            .unwrap_or_else(|e| e.into_inner())
            .active_node
            .clone();
        let client = PanelClient::new(cred.insecure_tls);

        let exit_push = self
            .pending_exit_push
            .lock()
            .unwrap_or_else(|e| e.into_inner())
            .clone();
        let reply = match client
            .send_heartbeat(
                &cred,
                actual,
                &cred.config_rev,
                &active_node,
                takeover,
                &sysinfo::hardware_model(),
                sysinfo::cpu_arch(),
                &sysinfo::os_summary(),
                crate::APP_VERSION,
                &node_metrics,
                "unknown",
                exit_push.as_deref(),
            )
            .await
        {
            Ok(r) => r,
            Err(PanelError::Revoked) => {
                // P1-30: 必须持 op_lock 串行拆代理+停核+清缓存与凭据, 并复核代际防旧面板误清
                let _guard = self.op_lock.lock().await;
                if !credential_generation_matches(
                    sent_gen,
                    &sent_device_id,
                    self.credential_generation.load(Ordering::SeqCst),
                    state.current_credential().as_ref().map(|c| c.device_id.as_str()),
                ) {
                    return;
                }
                self.handle_revoked_locked(app);
                return;
            }
            // 瞬时错误静默 —— 下次心跳自动重试 (对齐 Mac)。
            Err(_) => return,
        };

        // 凭据代际校验：跨面板切换后旧面板在途心跳回包必须直接丢弃，绝不覆写新凭据。
        if !credential_generation_matches(
            sent_gen,
            &sent_device_id,
            self.credential_generation.load(Ordering::SeqCst),
            state.current_credential().as_ref().map(|c| c.device_id.as_str()),
        ) {
            return;
        }

        if exit_push.is_some() {
            let mut push = self
                .pending_exit_push
                .lock()
                .unwrap_or_else(|e| e.into_inner());
            if *push == exit_push {
                *push = None;
            }
        }
        if let Some(has_chain) = reply.has_chain {
            self.last_has_chain.store(has_chain, Ordering::Relaxed);
        }
        if let Some(dc) = reply.default_chain.as_deref() {
            *self
                .last_default_chain
                .lock()
                .unwrap_or_else(|e| e.into_inner()) = dc.to_string();
        }
        if exit_push.is_none() {
            if let Some(remote_exit) = reply.exit_mode.as_deref() {
                let mut cur = state.exit_mode.lock().unwrap();
                if *cur != remote_exit {
                    *cur = remote_exit.to_string();
                    drop(cur);
                    crate::persist_prefs(app);
                    state.emit(app);
                }
            }
        }
        let remote_effective = reply.exit_effective.as_deref().unwrap_or("");
        let exit_changed_remotely = {
            let mut guard = self
                .last_effective_exit
                .lock()
                .unwrap_or_else(|e| e.into_inner());
            let changed = !remote_effective.is_empty() && *guard != remote_effective;
            if !remote_effective.is_empty() {
                *guard = remote_effective.to_string();
            }
            changed
        };

        // Phase A 零断流热切: 仅 structural_rev 变更才拉配置并重启内核;
        // 仅 preferred_node / ai_hint / exit_mode 变更时直接走 Clash API PUT /proxies/{group} 切新连接。
        let remote_rev = reply.rev.as_deref().unwrap_or("");
        let remote_srev = reply.structural_rev.as_deref().unwrap_or("");
        let hint_enabled = reply
            .ai_hint
            .as_ref()
            .and_then(|h| h.enabled)
            .unwrap_or(false);
        let need_reload = if !remote_srev.is_empty() {
            let mut guard = self
                .last_structural_rev
                .lock()
                .unwrap_or_else(|e| e.into_inner());
            if guard.is_empty() {
                *guard = remote_srev.to_string();
                !remote_rev.is_empty()
                    && remote_rev != cred.config_rev
                    && !hint_enabled
                    && !exit_changed_remotely
            } else if *guard != remote_srev {
                *guard = remote_srev.to_string();
                true
            } else {
                false
            }
        } else {
            !remote_rev.is_empty() && remote_rev != cred.config_rev
        };
        if !remote_rev.is_empty() && remote_rev != cred.config_rev {
            cred.config_rev = remote_rev.to_string();
            state.set_credential(Some(cred.clone()));
            if let Err(e) = credential_store::save(&cred) {
                log::warn!("rev 更新落盘失败: {e}");
            }
        }
        if need_reload && state.current_phase() == ConnectionPhase::Connected {
            let lang = self.lang(app);
            let _ = self
                .hot_reload_config(app, strings::config_hot_synced(&lang))
                .await;
        } else if state.current_phase() == ConnectionPhase::Connected {
            if exit_changed_remotely && self.last_has_chain.load(Ordering::Relaxed) {
                let default_chain = self
                    .last_default_chain
                    .lock()
                    .unwrap_or_else(|e| e.into_inner())
                    .clone();
                let applied = self
                    .engine
                    .apply_exit_mode(remote_effective, Some(default_chain.as_str()))
                    .await;
                if applied {
                    self.refresh_proxy_telemetry(app).await;
                } else {
                    let lang = self.lang(app);
                    let cur_exit = state.exit_mode.lock().unwrap().clone();
                    let title = exit_title(&lang, &cur_exit);
                    let _ = self
                        .hot_reload_config(app, strings::routing_switched(&lang, title))
                        .await;
                }
            }
            if let Some(hint) = reply.ai_hint.as_ref() {
                let epoch = hint.epoch.unwrap_or(0);
                let prev_epoch = *self
                    .last_applied_hint_epoch
                    .lock()
                    .unwrap_or_else(|e| e.into_inner());
                if hint.enabled == Some(true) && epoch > prev_epoch {
                    if let Some(targets) = hint.targets.as_ref().filter(|m| !m.is_empty()) {
                        let fallback = hint.fallback_order.as_deref().unwrap_or(&[]);
                        let mut switched_to: Option<String> = None;
                        for (group, target) in targets {
                            if let Some(chosen) =
                                self.engine.select_proxy(group, target, fallback).await
                            {
                                switched_to = Some(chosen);
                            }
                        }
                        if let Some(chosen) = switched_to {
                            *self
                                .last_applied_hint_epoch
                                .lock()
                                .unwrap_or_else(|e| e.into_inner()) = epoch;
                            self.refresh_proxy_telemetry(app).await;
                            let lang = self.lang(app);
                            let msg = if lang == "en" {
                                format!(
                                    "AI hot-switched new connections to {chosen} (existing streams kept)"
                                )
                            } else {
                                format!("AI 已零断流切换新连接至 {chosen}（存量长连接不中断）")
                            };
                            self.show_notice(app, msg);
                        }
                    }
                }
            }
        }

        // 更新提示 (Mac sendHeartbeatTick 的 mac_app 分支): 面板下发了更新的
        // windows_app 且不在忙 → updateState = available (W1 只提示; 下载/安装 W2)。
        if let Some(windows_app) = reply.windows_app.as_ref() {
            if windows_app.is_ready()
                && !state.current_update_state().is_busy()
                && is_newer_semver(&windows_app.version, crate::APP_VERSION)
            {
                let download_path = windows_app
                    .download_path
                    .clone()
                    .unwrap_or_else(|| "/c/windows/app/download".to_string());
                *self
                    .available_update_sha256
                    .lock()
                    .unwrap_or_else(|e| e.into_inner()) = windows_app.sha256.clone();
                *self
                    .available_update_manifest
                    .lock()
                    .unwrap_or_else(|e| e.into_inner()) = windows_app.manifest.clone();
                *self
                    .available_update_manifest_path
                    .lock()
                    .unwrap_or_else(|e| e.into_inner()) = windows_app.manifest_path.clone();
                state.set_update_state(
                    app,
                    UpdateState::Available {
                        version: windows_app.version.clone(),
                        download_path,
                    },
                );
            }
        }
    }

    /// 对齐 Mac checkForUpdates(userInitiated:)。W1: 检查 + 提示;
    /// performSelfUpdate (下载/安装) 是 W2。
    pub async fn check_for_updates(&self, app: &AppHandle, user_initiated: bool) {
        let state = app.state::<AppState>();
        let Some(cred) = state.current_credential() else {
            return;
        };
        if state.current_update_state().is_busy() {
            return;
        }
        if user_initiated {
            state.set_update_check_result(app, None);
            state.set_update_state(app, UpdateState::Checking);
        }
        let client = PanelClient::new(cred.insecure_tls);
        match client.fetch_latest_app(&cred).await {
            Ok(info) => {
                if info.is_ready() && is_newer_semver(&info.version, crate::APP_VERSION) {
                    let download_path = info
                        .download_path
                        .clone()
                        .unwrap_or_else(|| "/c/windows/app/download".to_string());
                    *self
                        .available_update_sha256
                        .lock()
                        .unwrap_or_else(|e| e.into_inner()) = info.sha256.clone();
                    *self
                        .available_update_manifest
                        .lock()
                        .unwrap_or_else(|e| e.into_inner()) = info.manifest.clone();
                    *self
                        .available_update_manifest_path
                        .lock()
                        .unwrap_or_else(|e| e.into_inner()) = info.manifest_path.clone();
                    state.set_update_state(
                        app,
                        UpdateState::Available {
                            version: info.version.clone(),
                            download_path,
                        },
                    );
                    if user_initiated {
                        let lang = self.lang(app);
                        let msg = strings::update_available(&lang, &info.version);
                        state.set_update_check_result(app, Some(msg.clone()));
                        self.show_notice(app, msg);
                    }
                } else {
                    state.set_update_state(app, UpdateState::Idle);
                    if user_initiated {
                        let lang = self.lang(app);
                        let msg = strings::up_to_date(&lang, crate::APP_VERSION);
                        state.set_update_check_result(app, Some(msg.clone()));
                        self.show_notice(app, msg);
                    }
                }
            }
            Err(e) => {
                // 对齐 Mac: 失败回 idle; 只有用户主动检查才提示。
                state.set_update_state(app, UpdateState::Idle);
                if user_initiated {
                    let lang = self.lang(app);
                    let msg = strings::update_check_failed(&lang, &e.to_string());
                    state.set_update_check_result(app, Some(msg.clone()));
                    self.show_notice(app, msg);
                }
            }
        }
    }

    /// 一键下载并校验 PE 魔数后拉起新版 NSIS 安装程序。
    pub async fn download_and_install_update(&self, app: &AppHandle) {
        let state = app.state::<AppState>();
        let Some(cred) = state.current_credential() else {
            return;
        };
        let (version, download_path) = match state.current_update_state() {
            UpdateState::Available {
                version,
                download_path,
            } => (version, download_path),
            _ => return,
        };
        let lang = self.lang(app);
        state.set_update_state(
            app,
            UpdateState::Downloading {
                version: version.clone(),
            },
        );
        self.show_notice(app, strings::update_downloading(&lang, &version));

        let safe_ver: String = version
            .chars()
            .filter(|c| c.is_ascii_alphanumeric() || *c == '.' || *c == '-')
            .collect();
        let dest = std::env::temp_dir().join(format!(
            "ZeroProxy-Setup-{}.exe",
            if safe_ver.is_empty() {
                "latest"
            } else {
                &safe_ver
            }
        ));
        let expected_sha256 = self
            .available_update_sha256
            .lock()
            .unwrap_or_else(|e| e.into_inner())
            .clone();
        let cached_manifest = self
            .available_update_manifest
            .lock()
            .unwrap_or_else(|e| e.into_inner())
            .clone();
        let manifest_path = self
            .available_update_manifest_path
            .lock()
            .unwrap_or_else(|e| e.into_inner())
            .clone();
        let client = PanelClient::new(cred.insecure_tls);
        let manifest = match cached_manifest {
            Some(m) => Some(m),
            None => client
                .fetch_release_manifest(&cred, manifest_path.as_deref())
                .await
                .ok(),
        };
        let signing_mode = crate::core::release_signing::effective_signing_mode(None);
        match client
            .download_update_installer(
                &cred,
                &download_path,
                expected_sha256.as_deref(),
                manifest.as_ref(),
                signing_mode,
                &dest,
            )
            .await
        {
            Ok(()) => {
                // P1-29: 拉起 NSIS 安装器前停内核、拆系统代理并退出自身, 释放文件锁防止覆盖失败
                let _guard = self.op_lock.lock().await;
                let was_connected = matches!(
                    state.current_phase(),
                    ConnectionPhase::Connected | ConnectionPhase::Reconnecting
                );
                self.cleanup_before_termination();
                match crate::platform::opener::launch_installer(&dest) {
                    Ok(()) => {
                        state.set_update_state(
                            app,
                            UpdateState::Available {
                                version: version.clone(),
                                download_path,
                            },
                        );
                        self.show_notice(app, strings::update_launching(&lang, &version));
                        app.exit(0);
                    }
                    Err(e) => {
                        state.set_update_state(
                            app,
                            UpdateState::Available {
                                version,
                                download_path,
                            },
                        );
                        self.show_notice(app, strings::update_failed(&lang, &e));
                        // 安装包没拉起来 (如被杀软隔离) 但应用仍在运行: 上面的清理已停掉
                        // 内核/系统代理/后台循环, 不恢复的话界面会继续显示「已连接」而实际全断、
                        // 心跳与自愈永久停摆。撤销停机标记, 并按原状态重新连接。
                        self.shutdown.store(false, Ordering::Relaxed);
                        if was_connected {
                            self.connect_internal(app).await;
                        }
                    }
                }
            }
            Err(e) => {
                state.set_update_state(
                    app,
                    UpdateState::Available {
                        version,
                        download_path,
                    },
                );
                self.show_notice(app, strings::update_failed(&lang, &e.message()));
            }
        }
    }

    /// 对齐 Mac cleanupBeforeTermination: 停后台循环 + 拆代理 + 停内核。
    pub fn cleanup_before_termination(&self) {
        self.shutdown.store(true, Ordering::Relaxed);
        disable_proxy_or_log();
        self.engine.stop();
    }
}

/// 失败路径上的系统代理拆除 (审查 M2): 各站已如实上报自己的 phase/notice,
/// 还原失败在这里额外记一笔, 便于事后排查。
fn disable_proxy_or_log() {
    if let Err(e) = system_proxy::disable() {
        log::error!("系统代理还原失败: {e}");
    }
}

/// 凭据代际校验纯函数：判断在途心跳是否仍属于当前绑定设备。
pub fn credential_generation_matches(
    sent_gen: u64,
    sent_device_id: &str,
    current_gen: u64,
    current_device_id: Option<&str>,
) -> bool {
    sent_gen == current_gen && current_device_id == Some(sent_device_id)
}

/// 前端命令字符串 → 枚举 (容忍 serde 名与 report 名两种写法)。
pub fn parse_exit_mode(s: &str) -> Option<String> {
    match s.trim() {
        "" | "follow" => Some(String::new()),
        "entry" | "smart" | "landing" => Some(s.trim().to_string()),
        _ => None,
    }
}

fn exit_title<'a>(lang: &str, mode: &str) -> &'a str {
    let en = lang == "en";
    match mode {
        "entry" => {
            if en {
                "Entry"
            } else {
                "入口直出"
            }
        }
        "smart" => {
            if en {
                "Smart Exit"
            } else {
                "智能出口"
            }
        }
        "landing" => {
            if en {
                "Landing"
            } else {
                "落地出口"
            }
        }
        _ => {
            if en {
                "Follow Panel"
            } else {
                "跟随面板"
            }
        }
    }
}

pub fn parse_routing_mode(s: &str) -> Option<RoutingMode> {
    match s.trim() {
        "smart" | "smartProxy" => Some(RoutingMode::Smart),
        "precision" => Some(RoutingMode::Precision),
        "global" => Some(RoutingMode::Global),
        _ => None,
    }
}

pub fn parse_takeover_mode(s: &str) -> Option<TakeoverMode> {
    match s.trim() {
        "smartProxy" | "system-proxy" | "smart-proxy" => Some(TakeoverMode::SmartProxy),
        "enhancedTun" | "tun" => Some(TakeoverMode::EnhancedTun),
        _ => None,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parse_mode_strings() {
        assert_eq!(parse_routing_mode("smart"), Some(RoutingMode::Smart));
        assert_eq!(parse_routing_mode(" precision "), Some(RoutingMode::Precision));
        assert_eq!(parse_routing_mode("global"), Some(RoutingMode::Global));
        assert_eq!(parse_routing_mode("nope"), None);
        assert_eq!(parse_takeover_mode("smartProxy"), Some(TakeoverMode::SmartProxy));
        assert_eq!(parse_takeover_mode("system-proxy"), Some(TakeoverMode::SmartProxy));
        assert_eq!(parse_takeover_mode("tun"), Some(TakeoverMode::EnhancedTun));
        assert_eq!(parse_takeover_mode("vpn"), None);
    }

    #[test]
    fn telemetry_state_defaults() {
        let t = TelemetryState::default();
        let v = t.view();
        assert_eq!(v.active_node, "自动优选");
        assert_eq!(v.latency_ms, None);
        assert_eq!(v.rate_history.len(), RATE_HISTORY_LEN);
        assert!(v.rate_history.iter().all(|x| *x == 0));
        assert_eq!(v.connected_secs, None);
    }

    #[test]
    fn credential_generation_guard_blocks_stale_panel_heartbeat() {
        assert!(credential_generation_matches(2, "dv-hk", 2, Some("dv-hk")));
        assert!(!credential_generation_matches(1, "dv-us", 2, Some("dv-hk")));
        assert!(!credential_generation_matches(2, "dv-us", 2, Some("dv-hk")));
        assert!(!credential_generation_matches(1, "dv-us", 1, None));
    }

    #[test]
    fn telemetry_view_connected_secs_monotonic() {
        let mut t = TelemetryState::default();
        t.connected_since = Some(now_epoch_secs().saturating_sub(42));
        let v = t.view();
        let secs = v.connected_secs.unwrap();
        assert!((40..=45).contains(&secs), "got {secs}");
    }
}