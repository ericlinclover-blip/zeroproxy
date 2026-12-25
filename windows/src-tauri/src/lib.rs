//! ZeroProxy Windows 客户端 (Tauri 2) —— 入口与全局装配。
//!
//! 结构 (派单 W1):
//! - `core::`     跨平台纯逻辑: 配对解析 / sing-box 配置加工 / 状态机 / 代理快照 / 文案格式化。
//!                **必须在 macOS 上 `cargo test` 全绿** (派单纪律), Windows 专属调用一律 cfg 隔离。
//! - `platform::` 凭据存储 (DPAPI, W1-3) / 系统代理 (WinINET, W1-4) / 深链协议注册 / 主机信息。
//! - `services::` 面板 HTTP / 配对编排 / sing-box 进程 / 遥测 / 连接控制器 (状态机编排)。
//! - `state::`    AppState 全局状态 + 前端快照 (事件 `zp://state`)。
//! - `ui` (../ui) 液态球主窗口 + 系统托盘。

use tauri::{AppHandle, Manager};

pub mod core;
pub mod platform;
pub mod services;
pub mod state;

use state::AppState;

/// 客户端版本号 —— 与 Cargo.toml `[package].version` 同源 (sync_versions.py 锚点 windows_app)。
pub const APP_VERSION: &str = env!("CARGO_PKG_VERSION");

// ─────────────────────────────────────────────────────────── tauri 命令

/// 前端启动时拉一次快照 (之后靠 `zp://state` 事件推送)。
#[tauri::command]
fn get_state(app: AppHandle) -> state::StateView {
    state::snapshot_of(&app)
}

/// 入口 2: 粘贴配对码 / 深链文本。
#[tauri::command]
async fn pair_from_text(app: AppHandle, text: String) -> Result<state::StateView, String> {
    services::pairing_flow::pair_from_text(app.clone(), text).await?;
    Ok(state::snapshot_of(&app))
}

/// 入口 3a: 已知路径直接配对 (.zpconnect)。
#[tauri::command]
async fn pair_from_path(app: AppHandle, path: String) -> Result<state::StateView, String> {
    services::pairing_flow::pair_from_path(app.clone(), path).await?;
    Ok(state::snapshot_of(&app))
}

/// 入口 3b: 弹文件对话框选 .zpconnect 再配对。用户取消 → 返回当前快照 (不算错误)。
#[tauri::command]
async fn import_zpconnect(app: AppHandle) -> Result<state::StateView, String> {
    use tauri_plugin_dialog::DialogExt;
    let (tx, rx) = tokio::sync::oneshot::channel();
    app.dialog()
        .file()
        .add_filter("ZeroProxy 配对文件", &["zpconnect", "json"])
        .set_title("导入配对文件")
        .pick_file(move |path| {
            let _ = tx.send(path);
        });
    let picked = rx
        .await
        .map_err(|_| "文件对话框异常，请重试。".to_string())?;
    let Some(file_path) = picked else {
        return Ok(state::snapshot_of(&app));
    };
    let path = file_path
        .into_path()
        .map_err(|_| "所选路径无效。".to_string())?;
    services::pairing_flow::pair_from_path(app.clone(), path.to_string_lossy().to_string()).await?;
    Ok(state::snapshot_of(&app))
}

/// 前端消费掉一次性提示后清掉。
#[tauri::command]
fn clear_notice(app: AppHandle) {
    app.state::<AppState>().clear_notice();
}

// ─────────────────────────────────────────────────────────── 入口

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    tauri::Builder::default()
        // 单实例: 第二实例 (浏览器点深链拉起) 的参数转给已运行实例。
        .plugin(tauri_plugin_single_instance::init(|app, argv, _cwd| {
            if let Some(url) = platform::protocol::find_deep_link_arg(&argv) {
                services::pairing_flow::spawn_pair_from_url(app.clone(), url);
            }
            if let Some(window) = app.get_webview_window("main") {
                let _ = window.set_focus();
            }
        }))
        .plugin(tauri_plugin_dialog::init())
        .manage(AppState::default())
        .invoke_handler(tauri::generate_handler![
            get_state,
            pair_from_text,
            pair_from_path,
            import_zpconnect,
            clear_notice,
        ])
        .setup(|app| {
            let handle = app.handle().clone();
            let state = handle.state::<AppState>();

            // 凭据载入 → 阶段初始化 (有凭据 = disconnected 已就绪, 无 = unpaired)。
            match platform::credential_store::load() {
                Ok(Some(credential)) => state.init_from_credential(Some(credential)),
                Ok(None) => state.init_from_credential(None),
                Err(e) => {
                    log::warn!("凭据读取失败, 按未配对处理: {e}");
                    state.init_from_credential(None);
                }
            }

            // 注册 zeroproxy:// 深链协议 (HKCU per-user, 幂等; exe 路径随安装目录变化, 每次刷新)。
            if let Ok(exe) = std::env::current_exe() {
                if let Err(e) = platform::protocol::register_protocol(&exe.to_string_lossy()) {
                    log::warn!("深链协议注册失败: {e}");
                }
            }

            // 首实例启动参数可能带深链 (浏览器直接拉起时)。
            let args: Vec<String> = std::env::args().collect();
            if let Some(url) = platform::protocol::find_deep_link_arg(&args) {
                services::pairing_flow::spawn_pair_from_url(handle.clone(), url);
            }

            if let Some(window) = app.get_webview_window("main") {
                let _ = window.set_title(&format!("ZeroProxy {APP_VERSION}"));
            }
            state.emit(&handle);
            Ok(())
        })
        .run(tauri::generate_context!())
        .expect("error while running tauri application");
}