//! tray —— 系统托盘常驻 (派单 W1-9)。
//!
//! 语义对齐 Mac 菜单栏常驻:
//! - 关主窗口只隐藏不退出 (CloseRequested → prevent + hide, 见 lib.rs setup);
//! - 托盘菜单: 开关连接 / 打开主窗口 / 退出;
//! - 退出前同步拆系统代理 + 停内核 (cleanup_before_termination);
//! - 左键单击托盘 = 唤起主窗口 (对齐 macOS 点菜单栏图标)。
//!
//! 菜单文案按 AppState.lang 取词; 语言切换后 rebuild_tray 重挂菜单。

use crate::core::strings;
use crate::services::connection_controller::ConnectionController;
use tauri::{
    image::Image,
    menu::{Menu, MenuItem},
    tray::{MouseButton, TrayIconBuilder, TrayIconEvent},
    AppHandle, Manager,
};

pub const TRAY_ID: &str = "zp-tray";

/// 托盘图标: 编译期内嵌 128x128.png (打包后 resources 里没有图标文件, 不能走路径)。
fn tray_icon() -> tauri::Result<Image<'static>> {
    Image::from_bytes(include_bytes!("../icons/128x128.png"))
}

/// 唤起主窗口 (显示 + 取消最小化 + 焦点)。单实例回调与托盘左键共用。
pub fn show_main_window(app: &AppHandle) {
    if let Some(window) = app.get_webview_window("main") {
        let _ = window.show();
        let _ = window.unminimize();
        let _ = window.set_focus();
    }
}

/// 真退出: 同步拆代理停内核 → exit (对齐 Mac cleanupBeforeTermination 时序)。
pub fn quit_app(app: &AppHandle) {
    if let Some(ctl) = app.try_state::<ConnectionController>() {
        ctl.cleanup_before_termination();
    }
    app.exit(0);
}

fn tray_context(app: &AppHandle) -> (String, &'static str, bool) {
    app.try_state::<crate::state::AppState>()
        .map(|s| {
            let snap = s.snapshot();
            (snap.lang, snap.phase, snap.paired)
        })
        .unwrap_or_else(|| ("zh".to_string(), "unpaired", false))
}

fn menu_labels(app: &AppHandle) -> (String, String, String, String, bool) {
    let (lang, phase, paired) = tray_context(app);
    // 未配对但处于配对失败 error 态时也应禁用连接切换
    let can_toggle = paired && phase != "unpaired";
    (
        strings::tray_toggle_for_phase(&lang, phase),
        strings::tray_open(&lang),
        strings::tray_quit(&lang),
        strings::tray_tooltip(&lang, phase),
        can_toggle,
    )
}

fn build_menu(app: &AppHandle) -> tauri::Result<(Menu<tauri::Wry>, String)> {
    let (toggle_label, open_label, quit_label, tooltip, can_toggle) = menu_labels(app);
    let toggle = MenuItem::with_id(app, "toggle", toggle_label, can_toggle, None::<&str>)?;
    let open = MenuItem::with_id(app, "open", open_label, true, None::<&str>)?;
    let quit = MenuItem::with_id(app, "quit", quit_label, true, None::<&str>)?;
    let menu = Menu::with_items(app, &[&toggle, &open, &quit])?;
    Ok((menu, tooltip))
}

/// 建托盘 (setup 调用)。托盘随 app 生命周期存活。
pub fn setup_tray(app: &tauri::App) -> tauri::Result<()> {
    let (menu, tooltip) = build_menu(app.handle())?;
    TrayIconBuilder::with_id(TRAY_ID)
        .icon(tray_icon()?)
        .tooltip(&tooltip)
        .menu(&menu)
        .show_menu_on_left_click(false)
        .on_menu_event(|app, event| match event.id().as_ref() {
            "toggle" => {
                // fire-and-forget: 与 toggle_connection 命令同语义。
                let app_bg = app.clone();
                tauri::async_runtime::spawn(async move {
                    if let Some(ctl) = app_bg.try_state::<ConnectionController>() {
                        ctl.toggle_connection(&app_bg).await;
                    }
                });
            }
            "open" => show_main_window(app),
            "quit" => quit_app(app),
            _ => {}
        })
        .on_tray_icon_event(|tray, event| {
            if let TrayIconEvent::Click {
                button: MouseButton::Left,
                ..
            } = event
            {
                show_main_window(tray.app_handle());
            }
        })
        .build(app)?;
    Ok(())
}

/// 语言切换或连接阶段变更后同步刷新托盘菜单与 tooltip (幂等)。
pub fn rebuild_tray(app: &AppHandle) {
    if let Some(tray) = app.tray_by_id(TRAY_ID) {
        if let Ok((menu, tooltip)) = build_menu(app) {
            let _ = tray.set_menu(Some(menu));
            let _ = tray.set_tooltip(Some(&tooltip));
        }
    }
}