//! ZeroProxy Windows 客户端 (Tauri 2) —— 入口与全局装配。
//!
//! 结构 (派单 W1):
//! - `core::`   跨平台纯逻辑: 配对解析 / sing-box 配置加工 / 状态机 / 代理快照 / 文案格式化。
//!              **必须在 macOS 上 `cargo test` 全绿** (派单纪律), Windows 专属调用一律 cfg 隔离。
//! - `platform::` 凭据存储 (DPAPI) / 系统代理 (WinINET) / 网络变化监视 —— cfg(windows) 真实现。
//! - `services::` 面板 HTTP / sing-box 进程 / 遥测 / 连接控制器 (状态机编排)。
//! - `ui` (../ui) 液态球主窗口 + 系统托盘。

use tauri::Manager;

pub mod core;

/// 客户端版本号 —— 与 Cargo.toml `[package].version` 同源 (sync_versions.py 锚点 windows_app)。
pub const APP_VERSION: &str = env!("CARGO_PKG_VERSION");

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    tauri::Builder::default()
        .plugin(tauri_plugin_single_instance::init(|_app, _argv, _cwd| {
            // 第二实例启动 (含 zeroproxy:// 深链参数) —— 配对入口在 W1 配对提交中接入。
        }))
        .setup(|app| {
            if let Some(window) = app.get_webview_window("main") {
                let _ = window.set_title(&format!("ZeroProxy {APP_VERSION}"));
            }
            Ok(())
        })
        .run(tauri::generate_context!())
        .expect("error while running tauri application");
}