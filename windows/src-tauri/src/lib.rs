//! ZeroProxy Windows 客户端 (Tauri 2) —— 入口与全局装配。
//!
//! 结构 (派单 W1):
//! - `core::`     跨平台纯逻辑: 配对解析 / sing-box 配置加工 / 状态机 / 代理快照 / 文案格式化。
//!                **必须在 macOS 上 `cargo test` 全绿** (派单纪律), Windows 专属调用一律 cfg 隔离。
//! - `platform::` 凭据存储 (DPAPI, W1-3) / 系统代理 (WinINET, W1-4) / 深链协议注册 / 主机信息。
//! - `services::` 面板 HTTP / 配对编排 / sing-box 进程 / 遥测 / 连接控制器 (状态机编排)。
//! - `state::`    AppState 全局状态 + 前端快照 (事件 `zp://state`)。
//! - `tray::`     系统托盘常驻 (关窗只隐藏 / 菜单开关连接·打开·退出, W1-9)。
//! - `ui` (../ui) 液态球主窗口 + 系统托盘。

use tauri::{AppHandle, Manager};

pub mod core;
pub mod platform;
pub mod services;
pub mod state;
pub mod tray;

use services::connection_controller::ConnectionController;
use state::AppState;

/// 客户端版本号 —— 与 Cargo.toml `[package].version` 同源 (sync_versions.py 锚点 windows_app)。
pub const APP_VERSION: &str = env!("CARGO_PKG_VERSION");

// ─────────────────────────────────────────────────────────── tauri 命令

/// fire-and-forget: 控制器工作丢进异步运行时, 命令立即返回当前快照。
/// 前端靠 `zp://state` / `zp://telemetry` 事件推送驱动 UI (对齐 Mac Task + @Published)。
fn spawn_controller_work<F>(work: F)
where
    F: std::future::Future<Output = ()> + Send + 'static,
{
    tauri::async_runtime::spawn(work);
}

/// 前端启动时拉一次快照 (之后靠 `zp://state` 事件推送)。
#[tauri::command]
fn get_state(app: AppHandle) -> state::StateView {
    state::snapshot_of(&app)
}

/// 一键连接/断开开关 (对齐 Mac toggleConnection)。
#[tauri::command]
async fn toggle_connection(app: AppHandle) -> state::StateView {
    let app_bg = app.clone();
    spawn_controller_work(async move {
        if let Some(ctl) = app_bg.try_state::<ConnectionController>() {
            ctl.toggle_connection(&app_bg).await;
        }
    });
    state::snapshot_of(&app)
}

/// 三档分流切换 (smart | precision | global); connected 时热重载。
#[tauri::command]
async fn set_routing_mode(app: AppHandle, mode: String) -> Result<state::StateView, String> {
    let Some(parsed) = services::connection_controller::parse_routing_mode(&mode) else {
        return Err(format!("未知分流档位: {mode}"));
    };
    let app_bg = app.clone();
    spawn_controller_work(async move {
        if let Some(ctl) = app_bg.try_state::<ConnectionController>() {
            ctl.set_routing_mode(&app_bg, parsed).await;
        }
    });
    Ok(state::snapshot_of(&app))
}

/// 接管模式切换 (smartProxy | enhancedTun); connected 时静默断开重连。
#[tauri::command]
async fn set_takeover_mode(app: AppHandle, mode: String) -> Result<state::StateView, String> {
    let Some(parsed) = services::connection_controller::parse_takeover_mode(&mode) else {
        return Err(format!("未知接管模式: {mode}"));
    };
    let app_bg = app.clone();
    spawn_controller_work(async move {
        if let Some(ctl) = app_bg.try_state::<ConnectionController>() {
            ctl.set_takeover_mode(&app_bg, parsed).await;
        }
    });
    Ok(state::snapshot_of(&app))
}

/// 手动同步配置 (对齐 Mac syncNow)。
#[tauri::command]
async fn sync_now(app: AppHandle) -> state::StateView {
    let app_bg = app.clone();
    spawn_controller_work(async move {
        if let Some(ctl) = app_bg.try_state::<ConnectionController>() {
            ctl.sync_now(&app_bg).await;
        }
    });
    state::snapshot_of(&app)
}

/// 手动重新优选最快节点 (对齐 Mac reprobeNow)。
#[tauri::command]
async fn reprobe_now(app: AppHandle) -> state::StateView {
    let app_bg = app.clone();
    spawn_controller_work(async move {
        if let Some(ctl) = app_bg.try_state::<ConnectionController>() {
            ctl.reprobe_now(&app_bg).await;
        }
    });
    state::snapshot_of(&app)
}

/// 解绑 (对齐 Mac unpair): 静默断开 → 清凭据+缓存 → unpaired。
#[tauri::command]
async fn unpair(app: AppHandle) -> state::StateView {
    let app_bg = app.clone();
    spawn_controller_work(async move {
        if let Some(ctl) = app_bg.try_state::<ConnectionController>() {
            ctl.unpair(&app_bg).await;
        }
    });
    state::snapshot_of(&app)
}

/// 手动检查更新 (对齐 Mac checkForUpdates(userInitiated: true))。
#[tauri::command]
async fn check_for_updates(app: AppHandle) -> state::StateView {
    let app_bg = app.clone();
    spawn_controller_work(async move {
        if let Some(ctl) = app_bg.try_state::<ConnectionController>() {
            ctl.check_for_updates(&app_bg, true).await;
        }
    });
    state::snapshot_of(&app)
}

/// 遥测快照 (节点/延迟/速率/时长/速率历史)。
#[tauri::command]
fn get_telemetry(app: AppHandle) -> services::connection_controller::TelemetryView {
    match app.try_state::<ConnectionController>() {
        Some(ctl) => ctl.telemetry_view(),
        None => services::connection_controller::TelemetryView::default(),
    }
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

/// 打开面板 (系统默认浏览器, 对齐 Mac openPanelInBrowser → NSWorkspace.open)。
#[tauri::command]
async fn open_panel(app: AppHandle) -> Result<(), String> {
    let url = app
        .state::<AppState>()
        .current_credential()
        .map(|c| c.panel_url)
        .ok_or_else(|| "尚未绑定面板，没有可打开的面板地址。".to_string())?;
    platform::opener::open(&url)
}

/// 把当前 theme+lang 持久化到 prefs.json (任一项变更后调用; 失败只记日志)。
fn persist_prefs(app: &AppHandle) {
    let state = app.state::<AppState>();
    let prefs = platform::prefs::Prefs {
        theme: state.theme.lock().unwrap().clone(),
        lang: state.lang.lock().unwrap().clone(),
    };
    if let Err(e) = platform::prefs::save(&prefs) {
        log::warn!("偏好持久化失败: {e}");
    }
}

/// 白天/黑夜主题切换 (对齐 Mac toggleTheme): 校验 → 持久化 → 窗口主题 → 快照。
/// 前端 body 类随快照 theme 字段切换 CSS 变量; 窗口主题跟随影响原生滚动条等。
#[tauri::command]
async fn set_theme(app: AppHandle, theme: String) -> Result<state::StateView, String> {
    if theme != "dark" && theme != "light" {
        return Err(format!("未知主题: {theme}"));
    }
    let state = app.state::<AppState>();
    *state.theme.lock().unwrap() = theme.clone();
    persist_prefs(&app);
    if let Some(window) = app.get_webview_window("main") {
        let t = if theme == "dark" {
            tauri::Theme::Dark
        } else {
            tauri::Theme::Light
        };
        let _ = window.set_theme(Some(t));
    }
    Ok(state::snapshot_of(&app))
}

/// 语言切换 (对齐 Mac lang toggle): 校验 → 持久化 → 重挂托盘菜单 → 快照。
/// 后端通知文案 (core/strings.rs) 跟随 AppState.lang, 下一次变更即生效。
#[tauri::command]
async fn set_lang(app: AppHandle, lang: String) -> Result<state::StateView, String> {
    if lang != "zh" && lang != "en" {
        return Err(format!("未知语言: {lang}"));
    }
    let state = app.state::<AppState>();
    *state.lang.lock().unwrap() = lang.clone();
    persist_prefs(&app);
    tray::rebuild_tray(&app);
    Ok(state::snapshot_of(&app))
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
            // 深链/二次启动 → 唤起主窗口 (可能处于隐藏状态)。
            tray::show_main_window(app);
        }))
        .plugin(tauri_plugin_dialog::init())
        // 审查 NIT-4: 文件日志 sink —— 没有它所有 log::warn!/error! 静默丢弃,
        // 真机排障 (尤其 M2 代理还原失败) 无据可查。
        .plugin(
            tauri_plugin_log::Builder::new()
                .target(tauri_plugin_log::Target::new(
                    tauri_plugin_log::TargetKind::LogDir {
                        file_name: Some("zeroproxy.log".to_string()),
                    },
                ))
                .level(log::LevelFilter::Info)
                .build(),
        )
        .manage(AppState::default())
        .invoke_handler(tauri::generate_handler![
            get_state,
            pair_from_text,
            pair_from_path,
            import_zpconnect,
            clear_notice,
            toggle_connection,
            set_routing_mode,
            set_takeover_mode,
            sync_now,
            reprobe_now,
            unpair,
            check_for_updates,
            get_telemetry,
            open_panel,
            set_theme,
            set_lang,
        ])
        .setup(|app| {
            let handle = app.handle().clone();
            let state = handle.state::<AppState>();

            // 连接控制器 (引擎 + 状态机编排) —— 必须在任何命令前托管。
            handle.manage(ConnectionController::new(&handle));

            // 凭据载入 → 阶段初始化 (有凭据 = disconnected 已就绪, 无 = unpaired)。
            match platform::credential_store::load() {
                Ok(Some(credential)) => state.init_from_credential(Some(credential)),
                Ok(None) => state.init_from_credential(None),
                Err(e) => {
                    log::warn!("凭据读取失败, 按未配对处理: {e}");
                    state.init_from_credential(None);
                }
            }

            // 用户偏好 (主题/语言, W1-8): 载入 → 应用到 AppState
            // (托盘菜单文案与前端快照 theme/lang 字段随之跟随)。
            let prefs = platform::prefs::load();
            {
                let state = handle.state::<AppState>();
                *state.theme.lock().unwrap() = prefs.theme.clone();
                *state.lang.lock().unwrap() = prefs.lang.clone();
            }

            // 崩溃残留清理: 上次异常退出没还原系统代理 → 按快照还原 (W1-4 语义)。
            if let Err(e) = platform::system_proxy::cleanup_stale_if_needed() {
                log::warn!("系统代理残留清理失败: {e}");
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
                // 持久化主题应用到窗口 (W1-8): 覆盖 tauri.conf 的默认 Dark。
                let dark = handle.state::<AppState>().theme.lock().unwrap().clone() == "dark";
                let _ = window.set_theme(Some(if dark {
                    tauri::Theme::Dark
                } else {
                    tauri::Theme::Light
                }));
                let window_bg = window.clone();
                window.on_window_event(move |event| {
                    match event {
                        // 关主窗口只隐藏不退出 —— 托盘常驻 (派单 W1-9)。
                        tauri::WindowEvent::CloseRequested { api, .. } => {
                            api.prevent_close();
                            let _ = window_bg.hide();
                        }
                        // 真退出 (窗口销毁) → 拆代理 + 停内核。兜底路径;
                        // 托盘「退出」走 tray::quit_app (同一清理时序)。
                        tauri::WindowEvent::Destroyed => {
                            if let Some(ctl) = window_bg.try_state::<ConnectionController>() {
                                ctl.cleanup_before_termination();
                            }
                        }
                        _ => {}
                    }
                });
            }

            // 系统托盘 (派单 W1-9): 常驻 + 菜单 (开关连接/打开主窗口/退出)。
            if let Err(e) = tray::setup_tray(app) {
                log::warn!("托盘创建失败: {e}");
            }

            state.emit(&handle);
            Ok(())
        })
        .run(tauri::generate_context!())
        .expect("error while running tauri application");
}