//! 配对流程编排 —— 三入口 (深链 / 粘贴 / .zpconnect 导入) 的统一出口。
//!
//! 语义对齐 Mac (MainWindowView 配对入口 + KeychainStore 落盘):
//! 1. busy 守卫 —— 配对/连接进行中忽略新的配对请求;
//! 2. 若当前处于已连接态, 覆盖配对前先安全断开旧连接 (防残留旧内核/旧代理);
//! 3. 置 Pairing 阶段 (前端转圈);
//! 4. POST /c/pair (kind=desktop);
//! 5. config_rev 空 → "initial" (与 Mac ConnectionController 持久化前归一一致);
//! 6. 凭据落盘 (DPAPI) → Disconnected + 通知 → 自动连接;
//! 7. 失败 → Error 阶段 (携带用户可读文案);
//! 8. 面板回 403「凭据」(被解绑) → 清凭据 → Unpaired。

use crate::core::credential::DeviceCredential;
use crate::core::pairing::{PairError, PairingTicket};
use crate::core::phase::ConnectionPhase;
use crate::core::strings;
use crate::platform::{credential_store, sysinfo};
use crate::services::connection_controller::ConnectionController;
use crate::services::panel_client::{PanelClient, PanelError};
use crate::state::AppState;
use std::time::{SystemTime, UNIX_EPOCH};
use tauri::{AppHandle, Manager};

fn now() -> SystemTime {
    SystemTime::now().max(UNIX_EPOCH)
}

fn current_lang(app: &AppHandle) -> String {
    app.try_state::<AppState>()
        .map(|s| s.lang.lock().unwrap().clone())
        .unwrap_or_else(|| "zh".to_string())
}

/// busy 守卫: 进行中阶段拒绝新的配对 (对齐 Mac 的 busy 判定)。
fn busy_guard(state: &AppState, lang: &str) -> Result<(), String> {
    if state.current_phase().is_busy() {
        return Err(if lang == "en" {
            "Pairing or connecting in progress, please try again shortly.".to_string()
        } else {
            "正在配对或连接中，请稍候再试。".to_string()
        });
    }
    Ok(())
}

/// 三入口共用出口。成功 → Disconnected 并自动连接; 失败 → Error; 被解绑 → Unpaired。
/// P1-30: 纳入 ConnectionController::op_lock 串行化, 重配对与 Revoked 均同步清理旧 cached-singbox.json。
pub async fn submit_ticket(app: AppHandle, ticket: PairingTicket) -> Result<(), String> {
    let state = app.state::<AppState>();
    let lang = current_lang(&app);
    let ctl = app.try_state::<ConnectionController>();
    let _op_guard = match ctl.as_ref() {
        Some(c) => Some(c.lock_op().await),
        None => None,
    };
    busy_guard(&state, &lang)?;

    // 若当前已有活动连接, 先确认停干净再换凭据。停不干净就中止配对，避免两套内核抢 2080。
    if state.current_phase().is_active() {
        if let Some(c) = ctl.as_ref() {
            if !c.disconnect_locked_silent(&app) {
                let msg = if lang == "en" {
                    "Could not stop the current connection. Retry pairing after it disconnects.".to_string()
                } else {
                    "当前连接未能停干净，请断开后再重新绑定。".to_string()
                };
                return Err(msg);
            }
        }
    }

    state.set_phase(&app, ConnectionPhase::Pairing);

    match do_pair(&ticket).await {
        Ok(credential) => {
            let domain = credential.domain.clone();
            // P1-30: 清理旧面板遗留的 cached-singbox.json, 防止新面板首拉超时误连旧面板
            if let Some(c) = ctl.as_ref() {
                c.clear_cached_config();
            }
            state.set_credential(Some(credential));
            state.set_phase(&app, ConnectionPhase::Disconnected);
            state.set_notice(&app, strings::paired(&lang, &domain));
            drop(_op_guard);
            // Mac 对齐: pair(autoConnect: true) —— 配对成功即自动连接。
            if state.current_credential().is_some() {
                let app_bg = app.clone();
                tauri::async_runtime::spawn(async move {
                    if let Some(ctl) = app_bg.try_state::<ConnectionController>() {
                        ctl.connect(&app_bg).await;
                    }
                });
            }
            Ok(())
        }
        // 面板回 403「凭据」: 该设备已被解绑 —— 清掉本地凭据与旧配置缓存, 回到未配对。
        Err(PanelError::Revoked) => {
            if let Some(c) = ctl.as_ref() {
                c.clear_cached_config();
            }
            let _ = credential_store::clear();
            state.set_credential(None);
            state.set_phase(&app, ConnectionPhase::Unpaired);
            state.set_notice(&app, strings::unbound_remotely(&lang));
            Ok(())
        }
        Err(e) => {
            state.set_phase(&app, ConnectionPhase::Error(e.message()));
            Err(e.message())
        }
    }
}

async fn do_pair(ticket: &PairingTicket) -> Result<DeviceCredential, PanelError> {
    let client = PanelClient::new(ticket.insecure_tls);
    let mut credential = client
        .pair(
            ticket,
            &sysinfo::hostname(),
            &sysinfo::hardware_model(),
            sysinfo::cpu_arch(),
            &sysinfo::os_summary(),
            crate::APP_VERSION,
        )
        .await?;
    // config_rev 空 → "initial" (Mac: 持久化前归一, 避免首连热同步误判)
    if credential.config_rev.is_empty() {
        credential.config_rev = "initial".to_string();
    }
    credential_store::save(&credential)
        .map_err(|e| PanelError::Transport(format!("凭据写入失败: {e}")))?;
    Ok(credential)
}

fn parse_err(e: PairError, lang: &str) -> String {
    e.localized_message(lang).to_string()
}

/// 入口 1: 深链 (zeroproxy://…) —— 首实例启动参数 / 单实例插件回调。
pub async fn pair_from_url(app: AppHandle, url: String) -> Result<(), String> {
    let lang = current_lang(&app);
    let ticket = match PairingTicket::parse_url(&url, now()) {
        Ok(t) => t,
        Err(e) => {
            let msg = parse_err(e, &lang);
            if let Some(state) = app.try_state::<AppState>() {
                state.set_notice(&app, msg.clone());
            }
            return Err(msg);
        }
    };
    submit_ticket(app, ticket).await
}

/// 入口 2: 粘贴配对码 / 深链文本 / 内联 JSON (UI 文本框)。
pub async fn pair_from_text(app: AppHandle, text: String) -> Result<(), String> {
    let lang = current_lang(&app);
    let ticket = PairingTicket::parse_text(&text, now()).map_err(|e| parse_err(e, &lang))?;
    submit_ticket(app, ticket).await
}

/// 入口 3: 导入 .zpconnect 文件 (对话框选中 / 双击文件 / 拖放路径)。
pub async fn pair_from_path(app: AppHandle, path: String) -> Result<(), String> {
    let lang = current_lang(&app);
    let ticket = match PairingTicket::parse_file(&path, now()) {
        Ok(t) => t,
        Err(e) => {
            let msg = parse_err(e, &lang);
            if let Some(state) = app.try_state::<AppState>() {
                state.set_notice(&app, msg.clone());
            }
            return Err(msg);
        }
    };
    submit_ticket(app, ticket).await
}

/// 深链的异步投递 (single-instance 回调 / setup 启动参数用, 不阻塞调用方)。
pub fn spawn_pair_from_url(app: AppHandle, url: String) {
    tauri::async_runtime::spawn(async move {
        if let Err(e) = pair_from_url(app, url).await {
            log::warn!("深链自动配对失败: {e}");
        }
    });
}

/// `.zpconnect` 文件双击/命令行启动的异步投递。
pub fn spawn_pair_from_path(app: AppHandle, path: String) {
    tauri::async_runtime::spawn(async move {
        if let Err(e) = pair_from_path(app, path).await {
            log::warn!("配对文件自动绑定失败: {e}");
        }
    });
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parse_err_messages_are_human_readable() {
        for err in [PairError::Unrecognized, PairError::InvalidChecksum, PairError::Expired] {
            for lang in ["zh", "en"] {
                let msg = parse_err(err, lang);
                assert!(!msg.is_empty());
                assert!(msg.chars().count() >= 8);
            }
            assert_ne!(parse_err(err, "zh"), parse_err(err, "en"));
        }
    }
}