//! opener —— 安全地用系统默认程序打开面板 URL / 日志目录 / 更新安装包。
//!
//! 安全边界:
//! - 严禁通过 `cmd /C start` 拼接字符串 (防 OS 命令注入);
//! - URL 仅允许 `http://` / `https://`, 拒绝控制字符/空白/引号及其他危险协议;
//! - Windows 全部直接走 `shell32::ShellExecuteW`, 零 shell 解析、零黑框闪烁;
//! - macOS / Linux (开发机 cargo test) 用 `open` / `xdg-open` 并直接传参 (不经 shell)。

use std::path::Path;

/// 校验待打开的 HTTP(S) URL 安全性 (纯函数, 跨平台可测)。
pub fn validate_http_url(url: &str) -> Result<&str, String> {
    let trimmed = url.trim();
    if trimmed.is_empty() {
        return Err("面板地址为空".to_string());
    }
    if trimmed.len() > 2048 {
        return Err("面板地址过长".to_string());
    }
    if trimmed.chars().any(|c| {
        c.is_control()
            || c.is_whitespace()
            || matches!(c, '"' | '\'' | '<' | '>' | '`' | '|' | '&' | ';')
    }) {
        return Err("面板地址包含非法字符".to_string());
    }
    let Some((scheme, rest)) = trimmed.split_once("://") else {
        return Err("面板地址缺少协议头".to_string());
    };
    if !scheme.eq_ignore_ascii_case("http") && !scheme.eq_ignore_ascii_case("https") {
        return Err("仅允许打开 http:// 或 https:// 面板地址".to_string());
    }
    let host = rest.split(['/', '?', '#']).next().unwrap_or("");
    if host.is_empty() {
        return Err("面板地址缺少主机名".to_string());
    }
    Ok(trimmed)
}

/// 用系统默认浏览器安全打开 http(s) URL。
pub fn open(url: &str) -> Result<(), String> {
    let safe_url = validate_http_url(url)?;
    shell_open_target(safe_url, "无法启动浏览器")
}

/// 在系统文件管理器中安全打开指定目录 (供「打开日志目录」使用)。
pub fn open_dir(path: &Path) -> Result<(), String> {
    if !path.is_dir() {
        return Err("日志目录尚未创建".to_string());
    }
    let s = path
        .to_str()
        .ok_or_else(|| "日志目录路径无效".to_string())?;
    shell_open_target(s, "无法打开日志目录")
}

/// 安全拉起已下载并校验 PE 魔数 (MZ) 的 Windows 安装包 (.exe)。
pub fn launch_installer(path: &Path) -> Result<(), String> {
    if !path.is_file() {
        return Err("更新安装包不存在".to_string());
    }
    let is_exe = path
        .extension()
        .and_then(|e| e.to_str())
        .map(|e| e.eq_ignore_ascii_case("exe"))
        .unwrap_or(false);
    if !is_exe {
        return Err("更新安装包必须是 .exe 文件".to_string());
    }
    // 魔数校验: 仅读元数据与前 2 字节校验合法 Windows PE ("MZ"), 避免将数十 MB 安装包整块读入内存
    let meta = std::fs::metadata(path)
        .map_err(|e| format!("读取更新安装包信息失败: {e}"))?;
    let mut head = [0u8; 2];
    let read_ok = std::fs::File::open(path)
        .and_then(|mut f| std::io::Read::read_exact(&mut f, &mut head))
        .is_ok();
    if meta.len() < 1024 || !read_ok || &head != b"MZ" {
        return Err("下载的安装包校验失败（文件损坏或非有效安装程序）".to_string());
    }
    let s = path
        .to_str()
        .ok_or_else(|| "安装包路径无效".to_string())?;
    shell_open_target(s, "无法启动更新安装程序")
}

#[cfg(windows)]
fn shell_open_target(target: &str, err_prefix: &str) -> Result<(), String> {
    #[link(name = "shell32")]
    unsafe extern "system" {
        fn ShellExecuteW(
            hwnd: isize,
            lp_operation: *const u16,
            lp_file: *const u16,
            lp_parameters: *const u16,
            lp_directory: *const u16,
            n_show_cmd: i32,
        ) -> isize;
    }
    let op: Vec<u16> = "open\0".encode_utf16().collect();
    let file: Vec<u16> = target.encode_utf16().chain(std::iter::once(0)).collect();
    let ret = unsafe {
        ShellExecuteW(
            0,
            op.as_ptr(),
            file.as_ptr(),
            core::ptr::null(),
            core::ptr::null(),
            1, // SW_SHOWNORMAL
        )
    };
    if ret <= 32 {
        return Err(format!("{err_prefix} (ShellExecuteW={ret})"));
    }
    Ok(())
}

#[cfg(target_os = "macos")]
fn shell_open_target(target: &str, err_prefix: &str) -> Result<(), String> {
    std::process::Command::new("open")
        .arg(target)
        .spawn()
        .map(|_| ())
        .map_err(|e| format!("{err_prefix}: {e}"))
}

#[cfg(all(unix, not(target_os = "macos")))]
fn shell_open_target(target: &str, err_prefix: &str) -> Result<(), String> {
    std::process::Command::new("xdg-open")
        .arg(target)
        .spawn()
        .map(|_| ())
        .map_err(|e| format!("{err_prefix}: {e}"))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn empty_and_malicious_urls_are_rejected() {
        for bad in [
            "",
            "   ",
            "file:///C:/Windows/System32/calc.exe",
            "javascript:alert(1)",
            "cmd.exe /c calc",
            "https://panel.example.com & calc.exe",
            "https://panel.example.com|whoami",
            "https://panel.example.com\ncalc.exe",
            "https://panel.example.com\"&calc",
            "ftp://example.com/file",
            "https://",
        ] {
            assert!(
                validate_http_url(bad).is_err(),
                "expected reject for: {bad:?}"
            );
        }
        assert!(open("").is_err());
        assert!(open("https://a.com & calc.exe").is_err());
    }

    #[test]
    fn valid_http_and_https_urls_pass() {
        assert_eq!(
            validate_http_url("https://panel.example.com:8443/path?a=1"),
            Ok("https://panel.example.com:8443/path?a=1")
        );
        assert_eq!(
            validate_http_url("  http://192.168.1.1:8080  "),
            Ok("http://192.168.1.1:8080")
        );
    }

    #[test]
    fn launch_installer_validates_extension_and_mz_header() {
        let dir = tempfile::tempdir().unwrap();
        let bad_ext = dir.path().join("setup.bat");
        std::fs::write(&bad_ext, vec![b'M', b'Z', 0]).unwrap();
        assert!(launch_installer(&bad_ext).is_err());

        let bad_magic = dir.path().join("setup.exe");
        std::fs::write(&bad_magic, b"<html>not an exe</html>".repeat(100)).unwrap();
        assert!(launch_installer(&bad_magic).is_err());
    }
}