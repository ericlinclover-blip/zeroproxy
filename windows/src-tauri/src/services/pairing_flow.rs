//! 配对流程编排 —— 三入口 (深链 / 粘贴 / .zpconnect 导入) 的统一出口。
//!
//! 语义对齐 Mac (MainWindowView 配对入口 + KeychainStore 落盘):
//! 1. busy 守卫 —— 配对/连接进行中忽略新的配对请求;
//! 2. 置 Pairing 阶段 (前端转圈);
//! 3. POST /c/pair (kind=desktop);
//! 4. config_rev 空 → "initial" (与 Mac ConnectionController 持久化前归一一致);
//! 5. 凭据落盘 (DPAPI, W1-3 收紧) → Disconnected + 「配对成功」提示;
//! 6. 失败 → Error 阶段 (携带用户可读文案);
//! 7. 面板回 403「凭据」(被解绑) → 清凭据 → Unpaired。

use crate::core::credential::DeviceCredential;
use crate::core::pairing::{PairingTicket, PairError};
use crate::core::phase::ConnectionPhase;
use crate::platform::{credential_store, sysinfo};
use crate::services::panel_client::{PanelClient, PanelError};
use crate::state::AppState;
use tauri::{AppHandle, Manager};
use std::time::{SystemTime, UNIX_EPOCH};

fn now() -> SystemTime {
    SystemTime::now().max(UNIX_EPOCH)
}

/// busy 守卫: 进行中阶段拒绝新的配对 (对齐 Mac 的 busy 判定)。
fn busy_guard(state: &AppState) -> Result<(), String> {
    if state.current_phase().is_busy() {
        return Err("正在配对或连接中，请稍候再试。".to_string());
    }
    Ok(())
}

/// 三入口共用出口。成功 → Disconnected; 失败 → Error; 被解绑 → Unpaired。
pub async fn submit_ticket(app: AppHandle, ticket: PairingTicket) -> Result<(), String> {
    let state = app.state::<AppState>();
    busy_guard(&state)?;
    state.set_phase(&app, ConnectionPhase::Pairing);

    match do_pair(&ticket).await {
        Ok(credential) => {
            state.set_credential(Some(credential));
            state.set_phase(&app, ConnectionPhase::Disconnected);
            let name = state
                .current_credential()
                .map(|c| c.device_name)
                .unwrap_or_default();
            state.set_notice(&app, format!("配对成功：{name}，可以连接了。"));
            // Mac 对齐: pair(autoConnect: true) —— 配对成功即自动连接。
            // (面板端解绑路径 phase 是 Unpaired, 不会触发。)
            if state.current_credential().is_some() {
                let app_bg = app.clone();
                tauri::async_runtime::spawn(async move {
                    if let Some(ctl) = app_bg.try_state::<crate::services::connection_controller::ConnectionController>()
                    {
                        ctl.connect(&app_bg).await;
                    }
                });
            }
            Ok(())
        }
        // 面板回 403「凭据」: 该设备已被解绑 —— 清掉本地凭据, 回到未配对。
        Err(PanelError::Revoked) => {
            let _ = credential_store::clear();
            state.set_credential(None);
            state.set_phase(&app, ConnectionPhase::Unpaired);
            state.set_notice(&app, "该设备已在面板中被解绑，请重新配对。".to_string());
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

fn parse_err(e: PairError) -> String {
    e.default_message().to_string()
}

/// 入口 1: 深链 (zeroproxy://…) —— 首实例启动参数 / 单实例插件回调。
pub async fn pair_from_url(app: AppHandle, url: String) -> Result<(), String> {
    let ticket =
        PairingTicket::parse_url(&url, now()).map_err(parse_err)?;
    submit_ticket(app, ticket).await
}

/// 入口 2: 粘贴配对码 / 深链文本 / 内联 JSON (UI 文本框)。
pub async fn pair_from_text(app: AppHandle, text: String) -> Result<(), String> {
    let ticket = PairingTicket::parse_text(&text, now()).map_err(parse_err)?;
    submit_ticket(app, ticket).await
}

/// 入口 3: 导入 .zpconnect 文件 (对话框选中的路径)。
pub async fn pair_from_path(app: AppHandle, path: String) -> Result<(), String> {
    let ticket = PairingTicket::parse_file(&path, now()).map_err(parse_err)?;
    submit_ticket(app, ticket).await
}

/// 深链的异步投递 (single-instance 回调 / setup 启动参数用, 不阻塞调用方)。
pub fn spawn_pair_from_url(app: AppHandle, url: String) {
    tauri::async_runtime::spawn(async move {
        let _ = pair_from_url(app, url).await;
    });
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parse_err_messages_are_human_readable() {
        for err in [PairError::Unrecognized, PairError::InvalidChecksum, PairError::Expired] {
            let msg = parse_err(err);
            assert!(!msg.is_empty());
            assert!(msg.chars().count() >= 8);
        }
    }
}