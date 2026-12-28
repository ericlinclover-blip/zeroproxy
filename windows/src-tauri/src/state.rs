//! AppState —— 应用全局状态 (阶段 / 凭据 / 模式 / 主题 / 语言) 与前端快照。
//! 连接控制器 (W1-6) 与配对流程 (W1-2) 都通过它读写, 每次变更 emit "zp://state" 给前端。

use crate::core::credential::DeviceCredential;
use crate::core::phase::ConnectionPhase;
use crate::core::routing::{RoutingMode, TakeoverMode};
use serde::Serialize;
use std::sync::Mutex;
use tauri::{AppHandle, Emitter, Manager};

/// 前端事件名: 状态快照推送。
pub const STATE_EVENT: &str = "zp://state";

/// 应用内自更新状态 —— 对齐 Mac AppUpdateState。
#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(tag = "state", rename_all = "lowercase")]
pub enum UpdateState {
    Idle,
    Checking,
    Available { version: String, download_path: String },
    Downloading { version: String },
}

impl UpdateState {
    /// checking / downloading 均算忙。
    pub fn is_busy(&self) -> bool {
        matches!(self, UpdateState::Checking | UpdateState::Downloading { .. })
    }
}

pub struct AppState {
    pub phase: Mutex<ConnectionPhase>,
    pub credential: Mutex<Option<DeviceCredential>>,
    pub routing_mode: Mutex<RoutingMode>,
    /// "" | entry | smart | landing ；空 = 跟随面板
    pub exit_mode: Mutex<String>,
    pub takeover_mode: Mutex<TakeoverMode>,
    /// "dark" | "light" (对齐 Mac zp.theme, 默认夜间)
    pub theme: Mutex<String>,
    /// "zh" | "en" (对齐 Mac zp.lang, 默认中文)
    pub lang: Mutex<String>,
    /// 一次性提示 (toast), 前端消费后由 clear_notice 清掉
    pub notice: Mutex<Option<String>>,
    /// 应用内自更新状态
    pub update_state: Mutex<UpdateState>,
    /// 常驻服务在线状态 (8s 探测循环更新; TUN 档位据此启用/禁用)
    pub service_online: Mutex<bool>,
    /// 正在执行「一键修复」常驻服务注册
    pub service_repairing: Mutex<bool>,
    /// 最近一次常驻服务修复失败的人话原因
    pub service_error: Mutex<Option<String>>,
    /// 最近一次配置同步成功的 Unix 时间戳 (秒)
    pub last_sync_ts: Mutex<Option<i64>>,
    /// 最近一次手动检查更新的内联结果文案
    pub update_check_result: Mutex<Option<String>>,
    /// 开机自启开关状态 (同步自 HKCU\...\Run\ZeroProxy)
    pub autostart: Mutex<bool>,
    /// 旧核心已停，正在等 2080 释放上一轮连接。
    pub port_drain: Mutex<bool>,
}

impl Default for AppState {
    fn default() -> Self {
        Self {
            phase: Mutex::default(),
            credential: Mutex::new(None),
            routing_mode: Mutex::default(),
            exit_mode: Mutex::new(String::new()),
            takeover_mode: Mutex::default(),
            theme: Mutex::new("dark".to_string()),
            lang: Mutex::new("zh".to_string()),
            notice: Mutex::new(None),
            update_state: Mutex::new(UpdateState::Idle),
            service_online: Mutex::new(false),
            service_repairing: Mutex::new(false),
            service_error: Mutex::new(None),
            last_sync_ts: Mutex::new(None),
            update_check_result: Mutex::new(None),
            autostart: Mutex::new(false),
            port_drain: Mutex::new(false),
        }
    }
}

/// 发给前端的只读快照。
#[derive(Debug, Clone, Serialize)]
pub struct StateView {
    pub phase: &'static str,
    pub headline: String,
    pub subtitle: String,
    pub busy: bool,
    pub active: bool,
    pub paired: bool,
    pub device_name: Option<String>,
    pub panel_url: Option<String>,
    pub domain: Option<String>,
    pub routing_mode: String,
    pub exit_mode: String,
    pub takeover_mode: String,
    pub theme: String,
    pub lang: String,
    pub notice: Option<String>,
    pub update_state: UpdateState,
    /// 常驻服务在线 (TUN 档位可用性的前端依据)。
    pub service_online: bool,
    /// 正在修复/注册常驻服务。
    pub service_repairing: bool,
    /// 常驻服务修复失败的简明原因。
    pub service_error: Option<String>,
    /// 最近一次同步配置时间戳 (秒)。
    pub last_sync_ts: Option<i64>,
    /// 最近一次检查更新的内联结果。
    pub update_check_result: Option<String>,
    /// 开机静默自启是否开启。
    pub autostart: bool,
    pub app_version: String,
    /// 正在等待本地端口释放上一轮连接。
    pub port_drain: bool,
}

fn phase_key(phase: &ConnectionPhase) -> &'static str {
    match phase {
        ConnectionPhase::Unpaired => "unpaired",
        ConnectionPhase::Disconnected => "disconnected",
        ConnectionPhase::Pairing => "pairing",
        ConnectionPhase::Connecting => "connecting",
        ConnectionPhase::Connected => "connected",
        ConnectionPhase::Disconnecting => "disconnecting",
        ConnectionPhase::Reconnecting => "reconnecting",
        ConnectionPhase::Error(_) => "error",
    }
}

impl AppState {
    pub fn snapshot(&self) -> StateView {
        let phase = self.phase.lock().unwrap().clone();
        let credential = self.credential.lock().unwrap().clone();
        StateView {
            phase: phase_key(&phase),
            headline: phase.headline().to_string(),
            subtitle: phase.subtitle(),
            busy: phase.is_busy(),
            active: phase.is_active(),
            paired: credential.is_some(),
            device_name: credential.as_ref().map(|c| c.device_name.clone()),
            panel_url: credential.as_ref().map(|c| c.panel_url.clone()),
            domain: credential.as_ref().map(|c| c.domain.clone()),
            routing_mode: self.routing_mode.lock().unwrap().as_wire().to_string(),
            exit_mode: self.exit_mode.lock().unwrap().clone(),
            takeover_mode: self
                .takeover_mode
                .lock()
                .unwrap()
                .report_mode()
                .to_string(),
            theme: self.theme.lock().unwrap().clone(),
            lang: self.lang.lock().unwrap().clone(),
            notice: self.notice.lock().unwrap().clone(),
            update_state: self.update_state.lock().unwrap().clone(),
            service_online: *self.service_online.lock().unwrap(),
            service_repairing: *self.service_repairing.lock().unwrap(),
            service_error: self.service_error.lock().unwrap().clone(),
            last_sync_ts: *self.last_sync_ts.lock().unwrap(),
            update_check_result: self.update_check_result.lock().unwrap().clone(),
            autostart: *self.autostart.lock().unwrap(),
            app_version: crate::APP_VERSION.to_string(),
            port_drain: *self.port_drain.lock().unwrap(),
        }
    }

    /// 推快照给前端。
    pub fn emit(&self, app: &AppHandle) {
        let _ = app.emit_to("main", STATE_EVENT, self.snapshot());
    }

    /// 初始状态: 有凭据 → disconnected (已就绪), 无 → unpaired (对齐 Mac init)。
    pub fn init_from_credential(&self, credential: Option<DeviceCredential>) {
        *self.phase.lock().unwrap() = match credential {
            Some(_) => ConnectionPhase::Disconnected,
            None => ConnectionPhase::Unpaired,
        };
        *self.credential.lock().unwrap() = credential;
    }

    pub fn set_phase(&self, app: &AppHandle, phase: ConnectionPhase) {
        if !matches!(phase, ConnectionPhase::Connecting | ConnectionPhase::Disconnecting | ConnectionPhase::Reconnecting) {
            *self.port_drain.lock().unwrap() = false;
        }
        *self.phase.lock().unwrap() = phase;
        self.emit(app);
        crate::tray::rebuild_tray(app);
    }

    pub fn set_port_drain(&self, app: &AppHandle, draining: bool) {
        *self.port_drain.lock().unwrap() = draining;
        self.emit(app);
    }

    pub fn set_notice(&self, app: &AppHandle, notice: String) {
        *self.notice.lock().unwrap() = Some(notice);
        self.emit(app);
    }

    pub fn clear_notice(&self) {
        *self.notice.lock().unwrap() = None;
    }

    /// 更新自更新状态并推快照 (对齐 Mac updateState 赋值即 @Published 推送)。
    pub fn set_update_state(&self, app: &AppHandle, state: UpdateState) {
        *self.update_state.lock().unwrap() = state;
        self.emit(app);
    }

    pub fn current_update_state(&self) -> UpdateState {
        self.update_state.lock().unwrap().clone()
    }

    /// 更新服务在线状态并推快照 (仅变化时 emit —— 8s 探测循环不刷屏)。
    pub fn set_service_online(&self, app: &AppHandle, online: bool) {
        let mut cur = self.service_online.lock().unwrap();
        let changed = *cur != online;
        *cur = online;
        drop(cur);
        if online {
            *self.service_error.lock().unwrap() = None;
        }
        if changed {
            self.emit(app);
        }
    }

    pub fn set_service_repairing(&self, app: &AppHandle, repairing: bool) {
        *self.service_repairing.lock().unwrap() = repairing;
        if repairing {
            *self.service_error.lock().unwrap() = None;
        }
        self.emit(app);
    }

    pub fn set_service_error(&self, app: &AppHandle, err: Option<String>) {
        *self.service_error.lock().unwrap() = err;
        self.emit(app);
    }

    pub fn set_last_sync_ts(&self, app: &AppHandle, ts: Option<i64>) {
        *self.last_sync_ts.lock().unwrap() = ts;
        self.emit(app);
    }

    pub fn set_update_check_result(&self, app: &AppHandle, res: Option<String>) {
        *self.update_check_result.lock().unwrap() = res;
        self.emit(app);
    }

    pub fn set_credential(&self, credential: Option<DeviceCredential>) {
        *self.credential.lock().unwrap() = credential;
    }

    pub fn current_phase(&self) -> ConnectionPhase {
        self.phase.lock().unwrap().clone()
    }

    pub fn current_credential(&self) -> Option<DeviceCredential> {
        self.credential.lock().unwrap().clone()
    }
}

/// 从托管状态构建快照 (tauri 命令用)。
pub fn snapshot_of(app: &AppHandle) -> StateView {
    app.state::<AppState>().snapshot()
}

#[cfg(test)]
mod tests {
    use super::*;

    fn cred(id: &str) -> DeviceCredential {
        DeviceCredential {
            device_id: id.into(),
            secret: "s".into(),
            panel_url: "https://p.example.com".into(),
            domain: "p.example.com".into(),
            device_name: "pc".into(),
            insecure_tls: false,
            config_rev: "initial".into(),
        }
    }

    #[test]
    fn init_phase_from_credential() {
        let state = AppState::default();
        state.init_from_credential(None);
        assert_eq!(state.snapshot().phase, "unpaired");
        assert!(!state.snapshot().paired);

        state.init_from_credential(Some(cred("dv1")));
        assert_eq!(state.snapshot().phase, "disconnected");
        assert!(state.snapshot().paired);
        assert_eq!(state.snapshot().device_name.as_deref(), Some("pc"));
    }

    #[test]
    fn snapshot_carries_mode_and_version() {
        let state = AppState::default();
        let view = state.snapshot();
        assert_eq!(view.routing_mode, "smart");
        assert_eq!(view.exit_mode, "");
        assert_eq!(view.takeover_mode, "system-proxy");
        assert_eq!(view.lang, "zh");
        assert_eq!(view.theme, "dark");
        assert_eq!(view.app_version, crate::APP_VERSION);
    }
}