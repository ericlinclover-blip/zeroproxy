//! protocol —— `zeroproxy://` 深链协议注册 (配对入口之一)。
//!
//! Windows: per-user 注册 (HKCU\Software\Classes), **免管理员** —— 与 NSIS
//! per-user 安装同姿态。浏览器点 zeroproxy:// 链接 → 系统按注册表拉起本 exe,
//! URL 作为命令行参数传入; 单实例插件把第二实例的参数转给已运行实例。
//!
//! 纯逻辑 `registry_entries` 在 macOS 上可测; FFI 写注册表 cfg(windows)。

/// 协议 scheme (与 Mac Info.plist 的 CFBundleURLSchemes 一致)。
pub const SCHEME: &str = "zeroproxy";

/// 注册表条目 (HKCU 相对路径, 值内容) —— 纯函数, 可测。
///
/// - 协议根键默认值 = "URL:ZeroProxy Protocol" (资源管理器显示名)
/// - shell\open\command 默认值 = `"exe路径" "%1"` (拉起命令, %1 = 深链 URL)
pub fn registry_entries(exe_path: &str) -> Vec<(&'static str, String)> {
    vec![
        (
            "Software\\Classes\\zeroproxy",
            "URL:ZeroProxy Protocol".to_string(),
        ),
        (
            "Software\\Classes\\zeroproxy\\shell\\open\\command",
            format!("\"{exe_path}\" \"%1\""),
        ),
    ]
}

/// 从命令行参数里找出深链 URL (第一实例启动路径)。
/// 返回 None 表示没有深链参数。
pub fn find_deep_link_arg(args: &[String]) -> Option<String> {
    args.iter()
        .find(|a| a.to_lowercase().starts_with("zeroproxy://"))
        .cloned()
}

/// 注册协议 (幂等; 每次启动刷新 —— exe 路径随安装目录变化)。
/// 非 Windows: no-op (开发机上深链由面板深链按钮/手动解析覆盖)。
pub fn register_protocol(exe_path: &str) -> std::io::Result<()> {
    #[cfg(windows)]
    return register_windows(exe_path);
    #[cfg(not(windows))]
    {
        let _ = exe_path;
        Ok(())
    }
}

#[cfg(windows)]
fn register_windows(exe_path: &str) -> std::io::Result<()> {
    for (sub_key, value) in registry_entries(exe_path) {
        unsafe { reg_set_sz(HKEY_CURRENT_USER, sub_key, &value) }?;
    }
    Ok(())
}

// ─────────────────────────────────────────────────────────── FFI (cfg(windows))

#[cfg(windows)]
type HKEY = *const core::ffi::c_void;

#[cfg(windows)]
const HKEY_CURRENT_USER: HKEY = 0x80000001usize as HKEY;

#[cfg(windows)]
const KEY_SET_VALUE: u32 = 0x0002;

#[cfg(windows)]
const REG_OPTION_NON_VOLATILE: u32 = 0;

#[cfg(windows)]
const REG_SZ: u32 = 1;

#[cfg(windows)]
#[link(name = "advapi32")]
unsafe extern "system" {
    fn RegCreateKeyExW(
        key: HKEY,
        sub_key: *const u16,
        reserved: u32,
        class: *const u16,
        options: u32,
        desired: u32,
        sa: *const core::ffi::c_void,
        result: *mut HKEY,
        disposition: *mut u32,
    ) -> i32;
    fn RegSetValueExW(
        key: HKEY,
        name: *const u16,
        reserved: u32,
        data_type: u32,
        buffer: *const u8,
        size: u32,
    ) -> i32;
    fn RegCloseKey(key: HKEY) -> i32;
}

#[cfg(windows)]
fn wide(s: &str) -> Vec<u16> {
    s.encode_utf16().chain(std::iter::once(0)).collect()
}

/// 创建键 (递归) 并写默认值 (REG_SZ)。ERROR_SUCCESS = 0。
#[cfg(windows)]
unsafe fn reg_set_sz(key: HKEY, sub_key: &str, value: &str) -> std::io::Result<()> {
    let mut hkey: HKEY = core::ptr::null();
    let sub_w = wide(sub_key);
    let rc = RegCreateKeyExW(
        key,
        sub_w.as_ptr(),
        0,
        core::ptr::null(),
        REG_OPTION_NON_VOLATILE,
        KEY_SET_VALUE,
        core::ptr::null(),
        &mut hkey,
        core::ptr::null_mut(),
    );
    if rc != 0 || hkey.is_null() {
        return Err(std::io::Error::new(
            std::io::ErrorKind::Other,
            format!("RegCreateKeyExW({sub_key}) rc={rc}"),
        ));
    }
    let value_w = wide(value);
    let rc = RegSetValueExW(
        hkey,
        core::ptr::null(), // 默认值
        0,
        REG_SZ,
        value_w.as_ptr() as *const u8,
        (value_w.len() * 2) as u32,
    );
    RegCloseKey(hkey);
    if rc != 0 {
        return Err(std::io::Error::new(
            std::io::ErrorKind::Other,
            format!("RegSetValueExW({sub_key}) rc={rc}"),
        ));
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn registry_entries_shape() {
        let entries = registry_entries(r"C:\Users\eric\AppData\Local\ZeroProxy\ZeroProxy.exe");
        assert_eq!(entries.len(), 2);
        assert_eq!(entries[0].0, "Software\\Classes\\zeroproxy");
        assert_eq!(entries[0].1, "URL:ZeroProxy Protocol");
        assert_eq!(entries[1].0, "Software\\Classes\\zeroproxy\\shell\\open\\command");
        assert_eq!(
            entries[1].1,
            "\"C:\\Users\\eric\\AppData\\Local\\ZeroProxy\\ZeroProxy.exe\" \"%1\""
        );
    }

    #[test]
    fn find_deep_link_arg_basics() {
        assert_eq!(
            find_deep_link_arg(&[
                "C:\\app.exe".to_string(),
                "zeroproxy://pair?panel=x&code=y".to_string()
            ]),
            Some("zeroproxy://pair?panel=x&code=y".to_string())
        );
        assert_eq!(find_deep_link_arg(&["C:\\app.exe".to_string()]), None);
        // 大小写不敏感 (与解析侧一致)
        assert_eq!(
            find_deep_link_arg(&["ZeroProxy://pair?x=1".to_string()]),
            Some("ZeroProxy://pair?x=1".to_string())
        );
    }
}