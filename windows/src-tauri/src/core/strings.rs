//! strings —— 控制器提示文案 zh/en 表 (移植自 ThemeSystem.swift ZPStrings 的相关条目)。
//!
//! 前端 UI 文案在 ui/i18n.js (W1-8), 本模块只覆盖**后端发出的提示**
//! (notice banner / 错误 phase 消息), 按 AppState.lang 取词。
//! 纯函数, macOS 可测。

fn is_en(lang: &str) -> bool {
    lang == "en"
}

/// 配对成功 (paired(domain)) —— ThemeSystem L231。
pub fn paired(lang: &str, domain: &str) -> String {
    if is_en(lang) {
        format!("Paired · {domain}")
    } else {
        format!("已自动完成绑定 · {domain}")
    }
}

/// 本机解绑 (unbound) —— L232。
pub fn unbound(lang: &str) -> String {
    if is_en(lang) {
        "Unpaired · local credential cleared".to_string()
    } else {
        "已解除绑定并清除本机凭据".to_string()
    }
}

/// 面板端解绑 (unboundRemotely) —— L233。
pub fn unbound_remotely(lang: &str) -> String {
    if is_en(lang) {
        "This device was unbound on the panel".to_string()
    } else {
        "此设备已在面板端解除绑定".to_string()
    }
}

/// 分流切换 (routingSwitched) —— L234。mode_title 由 RoutingMode::title() 给出。
pub fn routing_switched(lang: &str, mode_title: &str) -> String {
    if is_en(lang) {
        format!("Switched to {mode_title}")
    } else {
        format!("已切换至{mode_title}")
    }
}

/// 手动同步成功 (syncNow 的 reason) —— ConnectionController L364。
pub fn config_synced(lang: &str) -> String {
    if is_en(lang) {
        "Config synced with server".to_string()
    } else {
        "配置已与服务器同步".to_string()
    }
}

/// 心跳 rev 热同步 (configHotSynced) —— L236。
pub fn config_hot_synced(lang: &str) -> String {
    if is_en(lang) {
        "Server config updated · hot-synced seamlessly".to_string()
    } else {
        "服务器配置已更新，已无感热同步".to_string()
    }
}

/// 同步失败 (syncFailed) —— L235。
pub fn sync_failed(lang: &str, detail: &str) -> String {
    if is_en(lang) {
        format!("Sync failed: {detail}")
    } else {
        format!("同步暂未成功：{detail}")
    }
}

/// 网络切换自愈成功 (networkRecovered) —— L237。
pub fn network_recovered(lang: &str) -> String {
    if is_en(lang) {
        "Reconnected seamlessly after network shift".to_string()
    } else {
        "网络切换后已自动恢复连接".to_string()
    }
}

/// 内核异常退出 (coreCrashed) —— L238。
pub fn core_crashed(lang: &str, code: i32) -> String {
    if is_en(lang) {
        format!("Core exited unexpectedly ({code}) · auto-recovering…")
    } else {
        format!("核心异常退出 ({code})，正在自动恢复…")
    }
}

/// 模式切换时旧内核停不干净，回滚到原接管档。
pub fn mode_switch_cancelled(lang: &str, kept: crate::core::routing::TakeoverMode) -> String {
    let title = kept.localized_title(lang);
    if is_en(lang) {
        format!("Could not switch takeover mode · kept {title}")
    } else {
        format!("接管模式未能切换，仍保持「{title}」")
    }
}

/// 内核停不干净 (engineStuck) —— L239。
pub fn engine_stuck(lang: &str) -> String {
    if is_en(lang) {
        "Engine still running · retry disconnect".to_string()
    } else {
        "内核未能停止，请重试断开".to_string()
    }
}

/// 系统代理接管失败：内核已起来但 WinINET 没指过去，不能假装已连接。
pub fn proxy_takeover_failed(lang: &str, detail: &str) -> String {
    if is_en(lang) {
        format!("Could not apply the system proxy: {detail}")
    } else {
        format!("系统代理接管失败：{detail}")
    }
}

/// 断开未彻底完成 (审查 M2): 系统代理还原失败 —— 界面不许假装「已断开」。
pub fn teardown_incomplete(lang: &str, detail: &str) -> String {
    if is_en(lang) {
        format!("Disconnect incomplete: {detail}")
    } else {
        format!("断开未彻底完成：{detail}")
    }
}

/// 手动重新优选完成 (reprobeNow 的 notice) —— ConnectionController L375。
pub fn reprobe_done(lang: &str) -> String {
    if is_en(lang) {
        "Optimal node refreshed".to_string()
    } else {
        "已重新优选最快节点".to_string()
    }
}

/// 发现新版本 (checkForUpdates 的 notice) —— ConnectionController.swift L427。
pub fn update_available(lang: &str, version: &str) -> String {
    if is_en(lang) {
        format!("New version v{version} available")
    } else {
        format!("发现新版本 v{version}，可一键更新")
    }
}

/// 已是最新 (checkForUpdates 的 notice) —— ConnectionController.swift L432。
pub fn up_to_date(lang: &str, version: &str) -> String {
    if is_en(lang) {
        format!("ZeroProxy v{version} is up to date")
    } else {
        format!("当前 v{version} 已是最新版本")
    }
}

/// 检查更新失败 (checkForUpdates 的 notice) —— ConnectionController.swift L438。
pub fn update_check_failed(lang: &str, detail: &str) -> String {
    if is_en(lang) {
        format!("Update check failed: {detail}")
    } else {
        format!("检查更新失败：{detail}")
    }
}

/// 更新下载开始。
pub fn update_downloading(lang: &str, version: &str) -> String {
    if is_en(lang) {
        format!("Downloading ZeroProxy v{version}…")
    } else {
        format!("正在下载新版 ZeroProxy v{version}…")
    }
}

/// 更新安装程序已启动。
pub fn update_launching(lang: &str, version: &str) -> String {
    if is_en(lang) {
        format!("Installer for v{version} launched · follow prompts to update")
    } else {
        format!("v{version} 安装程序已启动，请按向导完成覆盖升级")
    }
}

/// 更新下载/启动失败。
pub fn update_failed(lang: &str, detail: &str) -> String {
    if is_en(lang) {
        format!("Update failed: {detail}")
    } else {
        format!("更新失败：{detail}")
    }
}

/// 开机自启切换提示。
pub fn autostart_toggled(lang: &str, enabled: bool) -> String {
    if is_en(lang) {
        if enabled {
            "Launch at sign-in enabled".to_string()
        } else {
            "Launch at sign-in disabled".to_string()
        }
    } else if enabled {
        "已开启开机静默自启".to_string()
    } else {
        "已关闭开机自启".to_string()
    }
}

/// 常驻服务一键修复成功。
pub fn service_repaired(lang: &str) -> String {
    if is_en(lang) {
        "Background service installed · full-system takeover is ready".to_string()
    } else {
        "常驻服务已注册就绪，现可切换全系统透明接管".to_string()
    }
}

/// 常驻服务修复后仍未连通管道 (无诊断详情兜底)。
pub fn service_repair_not_online(lang: &str) -> String {
    if is_en(lang) {
        "Service installer finished but background service did not respond yet. Retry or open the log folder."
            .to_string()
    } else {
        "服务安装已执行，但后台服务暂未响应。请稍后重试或查看日志目录。".to_string()
    }
}

/// 常驻服务修复后仍未连通管道 (携带 SCM 状态 / 通道错误 / service.log 真实诊断)。
pub fn service_repair_not_online_detail(lang: &str, detail: &str) -> String {
    let trimmed = detail.trim();
    if trimmed.is_empty() {
        return service_repair_not_online(lang);
    }
    if is_en(lang) {
        format!("Service installed, but health check failed: {trimmed}")
    } else {
        format!("服务安装已执行，但健康检查未通过：{trimmed}")
    }
}

/// 常驻服务一键修复失败。
pub fn service_repair_failed(lang: &str, detail: &str) -> String {
    if is_en(lang) {
        format!("Service repair failed: {detail}")
    } else {
        format!("常驻服务修复未完成：{detail}")
    }
}

/// 一键换更快节点成功。
pub fn faster_node_switched(lang: &str, node: &str, delay_ms: Option<i64>) -> String {
    match (is_en(lang), delay_ms) {
        (true, Some(ms)) => format!("Switched to {node} ({ms} ms)"),
        (true, None) => format!("Switched to {node}"),
        (false, Some(ms)) => format!("已切换至更快节点 {node}（{ms} ms）"),
        (false, None) => format!("已切换至节点 {node}"),
    }
}

/// 已在最快可用节点。
pub fn already_fastest_node(lang: &str) -> String {
    if is_en(lang) {
        "Re-probed · already on the fastest available node".to_string()
    } else {
        "已完成测速，当前已是可用最快节点".to_string()
    }
}

// ─────────────────────────────────────────────── 托盘菜单 (W1-9)

/// 托盘: 开关连接 (根据当前连接态动态展示)。
pub fn tray_toggle(lang: &str) -> String {
    if is_en(lang) {
        "Connect / Disconnect".to_string()
    } else {
        "连接 / 断开".to_string()
    }
}

pub fn tray_toggle_for_phase(lang: &str, phase: &str) -> String {
    match (is_en(lang), phase) {
        (true, "connected" | "reconnecting") => "Disconnect".to_string(),
        (false, "connected" | "reconnecting") => "断开连接".to_string(),
        (true, "disconnected" | "error") => "Connect".to_string(),
        (false, "disconnected" | "error") => "立即连接".to_string(),
        _ => tray_toggle(lang),
    }
}

/// 托盘悬停状态提示。
pub fn tray_tooltip(lang: &str, phase: &str) -> String {
    let status = match (is_en(lang), phase) {
        (true, "connected") => "Connected",
        (false, "connected") => "已连接",
        (true, "connecting") => "Connecting…",
        (false, "connecting") => "连接中…",
        (true, "reconnecting") => "Reconnecting…",
        (false, "reconnecting") => "自愈重连中…",
        (true, "disconnecting") => "Disconnecting…",
        (false, "disconnecting") => "断开中…",
        (true, "pairing") => "Pairing…",
        (false, "pairing") => "配对中…",
        (true, "disconnected") => "Ready",
        (false, "disconnected") => "已就绪",
        (true, "error") => "Attention Needed",
        (false, "error") => "连接异常",
        (true, _) => "Not Paired",
        (false, _) => "未配对",
    };
    format!("ZeroProxy · {status}")
}

/// 托盘: 打开主窗口。
pub fn tray_open(lang: &str) -> String {
    if is_en(lang) {
        "Open ZeroProxy".to_string()
    } else {
        "打开主窗口".to_string()
    }
}

/// 托盘: 退出。
pub fn tray_quit(lang: &str) -> String {
    if is_en(lang) {
        "Quit ZeroProxy".to_string()
    } else {
        "退出 ZeroProxy".to_string()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn zh_and_en_variants_differ() {
        assert_eq!(paired("zh", "p.example.com"), "已自动完成绑定 · p.example.com");
        assert_eq!(paired("en", "p.example.com"), "Paired · p.example.com");
        assert_ne!(unbound("zh"), unbound("en"));
        assert_ne!(unbound_remotely("zh"), unbound_remotely("en"));
        assert_ne!(config_synced("zh"), config_synced("en"));
        assert_ne!(config_hot_synced("zh"), config_hot_synced("en"));
        assert_ne!(network_recovered("zh"), network_recovered("en"));
        assert_ne!(engine_stuck("zh"), engine_stuck("en"));
        assert_ne!(reprobe_done("zh"), reprobe_done("en"));
    }

    #[test]
    fn interpolated_strings_carry_payload() {
        assert!(routing_switched("zh", "全局护航").contains("全局护航"));
        assert!(routing_switched("en", "X").contains("X"));
        assert!(sync_failed("zh", "超时").contains("超时"));
        assert!(sync_failed("en", "timeout").contains("timeout"));
        assert!(core_crashed("zh", -1).contains("-1"));
        assert!(core_crashed("en", 42).contains("42"));
        assert!(update_available("zh", "1.1.0").contains("1.1.0"));
        assert!(update_available("en", "1.1.0").contains("1.1.0"));
        assert!(up_to_date("zh", "1.0.0").contains("1.0.0"));
        assert!(update_check_failed("zh", "x").contains("x"));
        assert!(update_check_failed("en", "x").contains("x"));
        assert_ne!(service_repaired("zh"), service_repaired("en"));
        assert_ne!(service_repair_not_online("zh"), service_repair_not_online("en"));
        assert!(service_repair_failed("zh", "UAC").contains("UAC"));
        assert!(faster_node_switched("zh", "US-1", Some(120)).contains("120"));
        assert!(faster_node_switched("en", "US-1", Some(120)).contains("120"));
        assert_ne!(already_fastest_node("zh"), already_fastest_node("en"));
        assert_ne!(tray_toggle("zh"), tray_toggle("en"));
        assert_ne!(tray_open("zh"), tray_open("en"));
        assert_ne!(tray_quit("zh"), tray_quit("en"));
    }

    #[test]
    fn unknown_lang_falls_back_to_zh() {
        // 契约: 只有 "en" 走英文, 其余 (含缺省) 一律中文
        assert_eq!(unbound("fr"), unbound("zh"));
        assert_eq!(config_synced(""), config_synced("zh"));
    }
}