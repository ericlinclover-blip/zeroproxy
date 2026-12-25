//! opener —— 用系统默认浏览器打开 URL (面板「打开面板」按钮, 对齐 Mac
//! openPanelInBrowser → NSWorkspace.open)。
//!
//! Windows: `cmd /C start "" <url>` —— start 的内建怪癖: 带引号的第一个参数
//! 被当窗口标题, 所以必须显式给空标题。不走 rundll32 url.dll (老且脆)。
//! macOS/Linux (开发机 cargo test / 本地跑): open / xdg-open。

use std::process::Command;

/// 打开 URL; 返回 Err(说明) 当找不到打开器。
pub fn open(url: &str) -> Result<(), String> {
    if url.is_empty() {
        return Err("面板地址为空".to_string());
    }
    #[cfg(windows)]
    {
        Command::new("cmd")
            .args(["/C", "start", "", url])
            .spawn()
            .map(|_| ())
            .map_err(|e| format!("无法启动浏览器: {e}"))
    }
    #[cfg(target_os = "macos")]
    {
        Command::new("open")
            .arg(url)
            .spawn()
            .map(|_| ())
            .map_err(|e| format!("无法启动浏览器: {e}"))
    }
    #[cfg(all(unix, not(target_os = "macos")))]
    {
        Command::new("xdg-open")
            .arg(url)
            .spawn()
            .map(|_| ())
            .map_err(|e| format!("无法启动浏览器: {e}"))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn empty_url_is_rejected() {
        assert!(open("").is_err());
    }
}