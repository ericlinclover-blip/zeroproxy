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

/// 三入口共用出口。原子预检 + 切换 + 失败自动回滚 (与 Mac 客户端语义严格对齐)。
pub async fn submit_ticket(app: AppHandle, ticket: PairingTicket) -> Result<(), String> {
    let state = app.state::<AppState>();
    let lang = current_lang(&app);
    let ctl = app.try_state::<ConnectionController>();
    let _op_guard = match ctl.as_ref() {
        Some(c) => Some(c.lock_op().await),
        None => None,
    };
    busy_guard(&state, &lang)?;

    let previous_cred = state.current_credential();
    let previous_cached = ctl.as_ref().and_then(|c| c.read_cached_config_snapshot());
    let was_active = state.current_phase().is_active();
    let mode = *state.routing_mode.lock().unwrap();
    let exit_mode = state.exit_mode.lock().unwrap().clone();

    state.set_phase(&app, ConnectionPhase::Pairing);

    // 阶段 1 原子预检：不断开旧连接也不覆写 DPAPI，先完成新面板配对与配置拉取。
    let new_cred = match do_pair_only(&ticket).await {
        Ok(c) => c,
        Err(PanelError::Revoked) if previous_cred.is_none() => {
            if let Some(c) = ctl.as_ref() {
                c.clear_cached_config();
                c.bump_credential_generation();
                c.reset_per_panel_state();
            }
            let _ = credential_store::clear();
            state.set_credential(None);
            state.set_phase(&app, ConnectionPhase::Unpaired);
            state.set_notice(&app, strings::unbound_remotely(&lang));
            return Ok(());
        }
        Err(e) => {
            let reason = e.message();
            if let Some(prev) = previous_cred {
                state.set_phase(
                    &app,
                    if was_active {
                        ConnectionPhase::Connected
                    } else {
                        ConnectionPhase::Disconnected
                    },
                );
                let msg = switch_kept_notice(&lang, &ticket.domain, &prev.domain, &reason);
                state.set_notice(&app, msg.clone());
                return Err(msg);
            }
            state.set_phase(&app, ConnectionPhase::Error(reason.clone()));
            return Err(reason);
        }
    };

    let prefetched_cfg = match PanelClient::new(new_cred.insecure_tls)
        .fetch_singbox_config(&new_cred, mode, &exit_mode)
        .await
    {
        Ok(cfg) => cfg,
        Err(e) => {
            let reason = e.message();
            if let Some(prev) = previous_cred {
                state.set_phase(
                    &app,
                    if was_active {
                        ConnectionPhase::Connected
                    } else {
                        ConnectionPhase::Disconnected
                    },
                );
                let msg = switch_kept_notice(&lang, &new_cred.domain, &prev.domain, &reason);
                state.set_notice(&app, msg.clone());
                return Err(msg);
            }
            state.set_phase(&app, ConnectionPhase::Error(reason.clone()));
            return Err(reason);
        }
    };

    // 阶段 2 切换：旧连接停干净后再落盘新凭据与配置。
    if was_active {
        if let Some(c) = ctl.as_ref() {
            if !c.disconnect_locked_silent(&app) {
                let msg = if lang == "en" {
                    "Could not stop the current connection. Retry pairing after it disconnects.".to_string()
                } else {
                    "当前连接未能停干净，请断开后再重新绑定。".to_string()
                };
                if let Some(prev) = previous_cred {
                    let full = switch_kept_notice(&lang, &new_cred.domain, &prev.domain, &msg);
                    state.set_notice(&app, full.clone());
                    return Err(full);
                }
                return Err(msg);
            }
        }
    }

    if let Err(e) = credential_store::save(&new_cred) {
        let reason = format!("凭据写入失败: {e}");
        if let Some(prev) = previous_cred {
            let _ = credential_store::save(&prev);
            state.set_credential(Some(prev.clone()));
            state.set_phase(&app, ConnectionPhase::Disconnected);
            let msg = switch_rolled_back_notice(&lang, &new_cred.domain, &prev.domain, &reason);
            state.set_notice(&app, msg.clone());
            return Err(msg);
        }
        state.set_phase(&app, ConnectionPhase::Error(reason.clone()));
        return Err(reason);
    }

    let target_domain = new_cred.domain.clone();
    if let Some(c) = ctl.as_ref() {
        c.clear_cached_config();
        c.write_cached_config_snapshot(&prefetched_cfg);
        c.bump_credential_generation();
        c.reset_per_panel_state();
    }
    state.set_credential(Some(new_cred));
    state.set_phase(&app, ConnectionPhase::Disconnected);

    // 阶段 3 持锁自动连接新面板；建连失败时自动回滚到旧面板凭据与连接。
    if let Some(c) = ctl.as_ref() {
        let connected = c.connect_locked_with_prefetched(&app, Some(prefetched_cfg)).await;
        if connected {
            state.set_notice(&app, strings::paired(&lang, &target_domain));
            return Ok(());
        }
        let fail_reason = match state.current_phase() {
            ConnectionPhase::Error(m) => m,
            _ => if lang == "en" {
                "Failed to connect to target panel".to_string()
            } else {
                "连接目标面板失败".to_string()
            },
        };
        if let Some(prev) = previous_cred {
            let _ = credential_store::save(&prev);
            if let Some(ref old_cfg) = previous_cached {
                c.write_cached_config_snapshot(old_cfg);
            }
            state.set_credential(Some(prev.clone()));
            c.bump_credential_generation();
            c.reset_per_panel_state();
            if was_active {
                let restored = c.connect_locked_with_prefetched(&app, previous_cached).await;
                let msg = switch_rolled_back_notice(&lang, &target_domain, &prev.domain, &fail_reason);
                if !restored {
                    state.set_phase(&app, ConnectionPhase::Error(msg.clone()));
                }
                state.set_notice(&app, msg.clone());
                return Err(msg);
            }
            state.set_phase(&app, ConnectionPhase::Disconnected);
            let msg = switch_rolled_back_notice(&lang, &target_domain, &prev.domain, &fail_reason);
            state.set_notice(&app, msg.clone());
            return Err(msg);
        }
        return Err(fail_reason);
    }

    state.set_notice(&app, strings::paired(&lang, &target_domain));
    Ok(())
}

fn switch_kept_notice(lang: &str, target: &str, kept: &str, reason: &str) -> String {
    if lang == "en" {
        format!("Switch to {target} failed ({reason}) · kept {kept}")
    } else {
        format!("切换至 {target} 失败（{reason}），已保持当前 {kept}")
    }
}

fn switch_rolled_back_notice(lang: &str, target: &str, restored: &str, reason: &str) -> String {
    if lang == "en" {
        format!("Switch to {target} failed ({reason}) · rolled back to {restored}")
    } else {
        format!("切换至 {target} 失败（{reason}），已自动回滚至 {restored}")
    }
}

async fn do_pair_only(ticket: &PairingTicket) -> Result<DeviceCredential, PanelError> {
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

    #[test]
    fn switch_rollback_notices_include_target_and_restored_domains() {
        let zh_kept = switch_kept_notice("zh", "hk.i3.pub", "us.i3.pub", "timeout");
        assert!(zh_kept.contains("hk.i3.pub") && zh_kept.contains("us.i3.pub") && zh_kept.contains("timeout"));
        let en_rb = switch_rolled_back_notice("en", "hk.i3.pub", "us.i3.pub", "bad config");
        assert!(en_rb.contains("hk.i3.pub") && en_rb.contains("us.i3.pub") && en_rb.contains("bad config"));
    }
}