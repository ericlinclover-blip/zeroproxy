//! protocol —— `zeroproxy://` 深链协议与 `.zpconnect` 文件关联注册 (配对入口)。
//!
//! Windows: per-user 注册 (HKCU\Software\Classes), **免管理员** —— 与 NSIS
//! per-user 安装同姿态。浏览器点 zeroproxy:// 链接或资源管理器双击 .zpconnect
//! → 系统按注册表拉起本 exe, 参数作为命令行传入; 单实例插件把第二实例的参数转给已运行实例。
//!
//! 关键契约 (MSDN Registering an Application to a URI Scheme):
//! - `HKCU\Software\Classes\zeroproxy` 下**必须**写入命名键值 `"URL Protocol" = ""`
//!   (REG_SZ 空串), 否则 Windows Shell / Chrome / Edge / Firefox 全部拒绝识别该协议!
//! - 写完注册表后调用 `SHChangeNotify(SHCNE_ASSOCCHANGED)` 立即刷新系统关联缓存。
//!
//! 纯逻辑 `registry_entries` / `find_deep_link_arg` / `find_zpconnect_arg` 在 macOS 上可测;
//! FFI 写注册表 cfg(windows)。

/// 协议 scheme (与 Mac Info.plist 的 CFBundleURLSchemes 一致)。
pub const SCHEME: &str = "zeroproxy";

/// `.zpconnect` 文件关联 ProgID。
pub const FILE_PROG_ID: &str = "ZeroProxy.ConnectFile";

/// 注册表写入条目: (HKCU 相对键路径, 值名 None=默认值 Some(name)=命名值, REG_SZ 值内容)。
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct RegistryEntry {
    pub sub_key: &'static str,
    pub value_name: Option<&'static str>,
    pub value_data: String,
}

/// 生成完整注册表条目 —— 纯函数, 可在 macOS 上断言验证。
///
/// 1. `zeroproxy://` URI 协议:
///    - `(Default)` = `"URL:ZeroProxy Protocol"`
///    - `"URL Protocol"` = `""` (**Windows/浏览器识别 URI 协议的强制标记**)
///    - `DefaultIcon\(Default)` = `"<exe>",0`
///    - `shell\open\command\(Default)` = `"<exe>" "%1"`
/// 2. `.zpconnect` 文件关联:
///    - `.zpconnect\(Default)` = `"ZeroProxy.ConnectFile"`
///    - `ZeroProxy.ConnectFile\(Default)` = `"ZeroProxy Connect Profile"`
///    - `ZeroProxy.ConnectFile\DefaultIcon\(Default)` = `"<exe>",0`
///    - `ZeroProxy.ConnectFile\shell\open\command\(Default)` = `"<exe>" "%1"`
pub fn registry_entries(exe_path: &str) -> Vec<RegistryEntry> {
    let icon = format!("\"{exe_path}\",0");
    let command = format!("\"{exe_path}\" \"%1\"");
    vec![
        RegistryEntry {
            sub_key: "Software\\Classes\\zeroproxy",
            value_name: None,
            value_data: "URL:ZeroProxy Protocol".to_string(),
        },
        RegistryEntry {
            sub_key: "Software\\Classes\\zeroproxy",
            value_name: Some("URL Protocol"),
            value_data: String::new(),
        },
        RegistryEntry {
            sub_key: "Software\\Classes\\zeroproxy\\DefaultIcon",
            value_name: None,
            value_data: icon.clone(),
        },
        RegistryEntry {
            sub_key: "Software\\Classes\\zeroproxy\\shell\\open\\command",
            value_name: None,
            value_data: command.clone(),
        },
        RegistryEntry {
            sub_key: "Software\\Classes\\.zpconnect",
            value_name: None,
            value_data: FILE_PROG_ID.to_string(),
        },
        RegistryEntry {
            sub_key: "Software\\Classes\\ZeroProxy.ConnectFile",
            value_name: None,
            value_data: "ZeroProxy Connect Profile".to_string(),
        },
        RegistryEntry {
            sub_key: "Software\\Classes\\ZeroProxy.ConnectFile\\DefaultIcon",
            value_name: None,
            value_data: icon,
        },
        RegistryEntry {
            sub_key: "Software\\Classes\\ZeroProxy.ConnectFile\\shell\\open\\command",
            value_name: None,
            value_data: command,
        },
    ]
}

/// 剥离 Windows Shell / 命令行可能附带的外层空白与引号。
fn strip_arg_quotes(raw: &str) -> &str {
    let s = raw.trim();
    if s.len() >= 2 && ((s.starts_with('"') && s.ends_with('"')) || (s.starts_with('\'') && s.ends_with('\''))) {
        &s[1..s.len() - 1]
    } else {
        s
    }
}

/// 从命令行参数里找出深链 URL (首实例启动 / 单实例转发路径)。
/// 容忍大小写与外层引号; 返回 None 表示没有深链参数。
pub fn find_deep_link_arg(args: &[String]) -> Option<String> {
    args.iter().find_map(|a| {
        let cleaned = strip_arg_quotes(a);
        // 用 get(..12) 而非 [..12]: 参数 (含 args[0] 的 exe 路径, 如 C:\Users\Li张三\...) 可能含
        // 多字节字符, 第 12 字节落在字符中间时硬切片会 panic (release=abort → 启动即崩)。
        if cleaned
            .get(..12)
            .is_some_and(|p| p.eq_ignore_ascii_case("zeroproxy://"))
        {
            Some(cleaned.to_string())
        } else {
            None
        }
    })
}

/// 从命令行参数里找出 `.zpconnect` 文件路径 (跳过 args[0] 自身 exe 与 `--` 选项)。
pub fn find_zpconnect_arg(args: &[String]) -> Option<String> {
    args.iter().skip(1).find_map(|a| {
        let cleaned = strip_arg_quotes(a);
        if cleaned.is_empty() || cleaned.starts_with('-') {
            return None;
        }
        if cleaned.to_ascii_lowercase().ends_with(".zpconnect") {
            Some(cleaned.to_string())
        } else {
            None
        }
    })
}

/// 注册协议与 `.zpconnect` 关联 (幂等; 每次启动刷新 —— exe 路径随安装目录变化)。
/// 非 Windows: no-op (开发机上深链由集成测试/手动解析覆盖)。
pub fn register_protocol(exe_path: &str) -> std::io::Result<()> {
    #[cfg(windows)]
    return register_windows(exe_path);
    #[cfg(not(windows))]
    {
        let _ = exe_path;
        Ok(())
    }
}

/// 卸载清理: 删除 `HKCU\Software\Classes` 下的 `zeroproxy` 与 `.zpconnect` 键并刷新 Shell。
pub fn unregister_protocol() -> std::io::Result<()> {
    #[cfg(windows)]
    return unregister_windows();
    #[cfg(not(windows))]
    Ok(())
}

#[cfg(windows)]
fn register_windows(exe_path: &str) -> std::io::Result<()> {
    for entry in registry_entries(exe_path) {
        unsafe {
            reg_set_sz(
                HKEY_CURRENT_USER,
                entry.sub_key,
                entry.value_name,
                &entry.value_data,
            )
        }?;
    }
    notify_shell_assoc_changed();
    Ok(())
}

#[cfg(windows)]
fn unregister_windows() -> std::io::Result<()> {
    for sub_key in [
        "Software\\Classes\\zeroproxy",
        "Software\\Classes\\.zpconnect",
        "Software\\Classes\\ZeroProxy.ConnectFile",
    ] {
        let sub_w = wide(sub_key);
        let rc = unsafe { RegDeleteTreeW(HKEY_CURRENT_USER, sub_w.as_ptr()) };
        // ERROR_SUCCESS (0) / ERROR_FILE_NOT_FOUND (2) / ERROR_PATH_NOT_FOUND (3) 均视为幂等成功
        if rc != 0 && rc != 2 && rc != 3 {
            return Err(std::io::Error::other(format!(
                "RegDeleteTreeW({sub_key}) rc={rc}"
            )));
        }
    }
    notify_shell_assoc_changed();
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
const SHCNE_ASSOCCHANGED: i32 = 0x0800_0000;

#[cfg(windows)]
const SHCNF_IDLIST: u32 = 0x0000;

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
    fn RegDeleteTreeW(key: HKEY, sub_key: *const u16) -> i32;
    fn RegCloseKey(key: HKEY) -> i32;
}

#[cfg(windows)]
#[link(name = "shell32")]
unsafe extern "system" {
    fn SHChangeNotify(
        event_id: i32,
        flags: u32,
        item1: *const core::ffi::c_void,
        item2: *const core::ffi::c_void,
    );
}

#[cfg(windows)]
fn notify_shell_assoc_changed() {
    unsafe {
        SHChangeNotify(
            SHCNE_ASSOCCHANGED,
            SHCNF_IDLIST,
            core::ptr::null(),
            core::ptr::null(),
        );
    }
}

#[cfg(windows)]
fn wide(s: &str) -> Vec<u16> {
    s.encode_utf16().chain(std::iter::once(0)).collect()
}

/// 创建键 (递归) 并写默认值 (value_name=None) 或命名值 (value_name=Some)。ERROR_SUCCESS = 0。
#[cfg(windows)]
unsafe fn reg_set_sz(
    key: HKEY,
    sub_key: &str,
    value_name: Option<&str>,
    value: &str,
) -> std::io::Result<()> {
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
        return Err(std::io::Error::other(format!(
            "RegCreateKeyExW({sub_key}) rc={rc}"
        )));
    }
    let name_w = value_name.map(wide);
    let name_ptr = name_w
        .as_ref()
        .map_or(core::ptr::null(), |v| v.as_ptr());
    let value_w = wide(value);
    let rc = RegSetValueExW(
        hkey,
        name_ptr,
        0,
        REG_SZ,
        value_w.as_ptr() as *const u8,
        (value_w.len() * 2) as u32,
    );
    RegCloseKey(hkey);
    if rc != 0 {
        return Err(std::io::Error::other(format!(
            "RegSetValueExW({sub_key}, {:?}) rc={rc}",
            value_name
        )));
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn registry_entries_include_url_protocol_and_zpconnect() {
        let exe = r"C:\Users\eric\AppData\Local\ZeroProxy\ZeroProxy.exe";
        let entries = registry_entries(exe);
        assert!(
            entries.iter().any(|e| {
                e.sub_key == "Software\\Classes\\zeroproxy"
                    && e.value_name == Some("URL Protocol")
                    && e.value_data.is_empty()
            }),
            "必须写入强制命名值 URL Protocol = \"\"，否则 Windows/浏览器拒绝唤起 zeroproxy://"
        );
        assert!(entries.iter().any(|e| {
            e.sub_key == "Software\\Classes\\zeroproxy"
                && e.value_name.is_none()
                && e.value_data == "URL:ZeroProxy Protocol"
        }));
        assert!(entries.iter().any(|e| {
            e.sub_key == "Software\\Classes\\zeroproxy\\shell\\open\\command"
                && e.value_name.is_none()
                && e.value_data == format!("\"{exe}\" \"%1\"")
        }));
        assert!(entries.iter().any(|e| {
            e.sub_key == "Software\\Classes\\.zpconnect"
                && e.value_name.is_none()
                && e.value_data == FILE_PROG_ID
        }));
        assert!(entries.iter().any(|e| {
            e.sub_key == "Software\\Classes\\ZeroProxy.ConnectFile\\shell\\open\\command"
                && e.value_name.is_none()
                && e.value_data == format!("\"{exe}\" \"%1\"")
        }));
    }

    #[test]
    fn find_deep_link_arg_basics_and_quotes() {
        assert_eq!(
            find_deep_link_arg(&[
                "C:\\app.exe".to_string(),
                "zeroproxy://pair?panel=x&code=y".to_string()
            ]),
            Some("zeroproxy://pair?panel=x&code=y".to_string())
        );
        assert_eq!(find_deep_link_arg(&["C:\\app.exe".to_string()]), None);
        // 大小写不敏感 + 剥离 Shell 传入的外层引号
        assert_eq!(
            find_deep_link_arg(&["\"ZeroProxy://pair?x=1\"".to_string()]),
            Some("ZeroProxy://pair?x=1".to_string())
        );
    }

    /// 回归: 含多字节字符的参数 (中文用户名的 exe 路径) 第 12 字节落在字符中间时不得 panic。
    #[test]
    fn find_deep_link_arg_survives_multibyte_args() {
        // "C:\Users\Li" = 11 字节, "张" 占 11..14 → 旧实现 [..12] 切在字符中间直接 panic
        let exe = r"C:\Users\Li张三\AppData\Local\ZeroProxy\ZeroProxy.exe".to_string();
        assert_eq!(find_deep_link_arg(&[exe.clone()]), None);
        assert_eq!(
            find_deep_link_arg(&[exe, "zeroproxy://pair?x=1".to_string()]),
            Some("zeroproxy://pair?x=1".to_string())
        );
        assert_eq!(find_deep_link_arg(&["你好你好你好你好".to_string()]), None);
    }

    #[test]
    fn find_zpconnect_arg_basics() {
        assert_eq!(
            find_zpconnect_arg(&[
                "C:\\ZeroProxy.exe".to_string(),
                r"C:\Users\eric\Downloads\ZeroProxy-panel.zpconnect".to_string()
            ]),
            Some(r"C:\Users\eric\Downloads\ZeroProxy-panel.zpconnect".to_string())
        );
        assert_eq!(
            find_zpconnect_arg(&[
                "C:\\ZeroProxy.exe".to_string(),
                "\"C:\\Downloads\\a.ZPCONNECT\"".to_string()
            ]),
            Some("C:\\Downloads\\a.ZPCONNECT".to_string())
        );
        assert_eq!(
            find_zpconnect_arg(&[
                "C:\\ZeroProxy.exe".to_string(),
                "--minimized".to_string()
            ]),
            None
        );
    }
}