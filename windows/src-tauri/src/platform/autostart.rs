//! autostart —— Windows 当前用户开机自启 (`HKCU\Software\Microsoft\Windows\CurrentVersion\Run`)。
//!
//! 免管理员、与 NSIS per-user 安装同姿态:
//! - 开启时写入 `ZeroProxy = "\"<exe>\" --minimized"`, 开机登录后静默驻留托盘;
//! - 关闭或卸载时删除该值, 零残留;
//! - 纯逻辑函数 (`run_value_for_exe` / `is_minimized_arg` / `is_uninstall_cleanup_arg`)
//!   全平台可测; 注册表 FFI 隔离在 `cfg(windows)`。

pub const RUN_SUBKEY: &str = "Software\\Microsoft\\Windows\\CurrentVersion\\Run";
pub const RUN_VALUE_NAME: &str = "ZeroProxy";
pub const MINIMIZED_ARG: &str = "--minimized";
pub const CLEANUP_UNINSTALL_ARG: &str = "--cleanup-uninstall";

/// 拼装写入 Run 键的命令行 (`"<exe>" --minimized`)。
pub fn run_value_for_exe(exe_path: &str) -> String {
    format!("\"{exe_path}\" {MINIMIZED_ARG}")
}

/// 命令行参数是否要求静默启动到托盘 (`--minimized`)。
pub fn is_minimized_arg(args: &[String]) -> bool {
    args.iter().skip(1).any(|a| a.trim() == MINIMIZED_ARG)
}

/// 命令行参数是否为卸载前无界面清理模式 (`--cleanup-uninstall`)。
pub fn is_uninstall_cleanup_arg(args: &[String]) -> bool {
    args.iter().skip(1).any(|a| a.trim() == CLEANUP_UNINSTALL_ARG)
}

/// 查询当前用户是否已启用开机自启。非 Windows 开发机返回 false。
pub fn is_enabled() -> bool {
    #[cfg(windows)]
    {
        windows_impl::is_enabled()
    }
    #[cfg(not(windows))]
    {
        false
    }
}

/// 启用或关闭开机自启。启用时使用当前进程 exe 路径。
pub fn set_enabled(enabled: bool) -> std::io::Result<()> {
    #[cfg(windows)]
    {
        if enabled {
            let exe = std::env::current_exe()?;
            windows_impl::enable(&exe.to_string_lossy())
        } else {
            windows_impl::disable()
        }
    }
    #[cfg(not(windows))]
    {
        let _ = enabled;
        Ok(())
    }
}

/// 卸载清理: 删除 Run 键中的 ZeroProxy 条目 (幂等)。
pub fn remove() -> std::io::Result<()> {
    set_enabled(false)
}

#[cfg(windows)]
mod windows_impl {
    use super::{run_value_for_exe, RUN_SUBKEY, RUN_VALUE_NAME};

    type HKEY = *const core::ffi::c_void;
    const HKEY_CURRENT_USER: HKEY = 0x80000001usize as HKEY;
    const KEY_READ: u32 = 0x20019;
    const KEY_SET_VALUE: u32 = 0x0002;
    const REG_OPTION_NON_VOLATILE: u32 = 0;
    const REG_SZ: u32 = 1;

    #[link(name = "advapi32")]
    unsafe extern "system" {
        fn RegOpenKeyExW(
            key: HKEY,
            sub_key: *const u16,
            options: u32,
            desired: u32,
            result: *mut HKEY,
        ) -> i32;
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
        fn RegQueryValueExW(
            key: HKEY,
            name: *const u16,
            reserved: *mut u32,
            data_type: *mut u32,
            buffer: *mut u8,
            buffer_len: *mut u32,
        ) -> i32;
        fn RegSetValueExW(
            key: HKEY,
            name: *const u16,
            reserved: u32,
            data_type: u32,
            buffer: *const u8,
            size: u32,
        ) -> i32;
        fn RegDeleteValueW(key: HKEY, name: *const u16) -> i32;
        fn RegCloseKey(key: HKEY) -> i32;
    }

    fn wide(s: &str) -> Vec<u16> {
        s.encode_utf16().chain(std::iter::once(0)).collect()
    }

    pub fn is_enabled() -> bool {
        let mut hkey: HKEY = core::ptr::null();
        let sub_w = wide(RUN_SUBKEY);
        let rc = unsafe { RegOpenKeyExW(HKEY_CURRENT_USER, sub_w.as_ptr(), 0, KEY_READ, &mut hkey) };
        if rc != 0 || hkey.is_null() {
            return false;
        }
        let name_w = wide(RUN_VALUE_NAME);
        let mut data_type = 0u32;
        let mut len = 0u32;
        let rc = unsafe {
            RegQueryValueExW(
                hkey,
                name_w.as_ptr(),
                core::ptr::null_mut(),
                &mut data_type,
                core::ptr::null_mut(),
                &mut len,
            )
        };
        unsafe { RegCloseKey(hkey) };
        rc == 0 && data_type == REG_SZ && len > 2
    }

    pub fn enable(exe_path: &str) -> std::io::Result<()> {
        let mut hkey: HKEY = core::ptr::null();
        let sub_w = wide(RUN_SUBKEY);
        let rc = unsafe {
            RegCreateKeyExW(
                HKEY_CURRENT_USER,
                sub_w.as_ptr(),
                0,
                core::ptr::null(),
                REG_OPTION_NON_VOLATILE,
                KEY_SET_VALUE,
                core::ptr::null(),
                &mut hkey,
                core::ptr::null_mut(),
            )
        };
        if rc != 0 || hkey.is_null() {
            return Err(std::io::Error::other(format!(
                "RegCreateKeyExW(Run) rc={rc}"
            )));
        }
        let name_w = wide(RUN_VALUE_NAME);
        let val_w = wide(&run_value_for_exe(exe_path));
        let rc = unsafe {
            RegSetValueExW(
                hkey,
                name_w.as_ptr(),
                0,
                REG_SZ,
                val_w.as_ptr() as *const u8,
                (val_w.len() * 2) as u32,
            )
        };
        unsafe { RegCloseKey(hkey) };
        if rc != 0 {
            return Err(std::io::Error::other(format!(
                "RegSetValueExW(Run) rc={rc}"
            )));
        }
        Ok(())
    }

    pub fn disable() -> std::io::Result<()> {
        let mut hkey: HKEY = core::ptr::null();
        let sub_w = wide(RUN_SUBKEY);
        let rc = unsafe {
            RegOpenKeyExW(
                HKEY_CURRENT_USER,
                sub_w.as_ptr(),
                0,
                KEY_SET_VALUE,
                &mut hkey,
            )
        };
        if rc == 2 || rc == 3 {
            return Ok(());
        }
        if rc != 0 || hkey.is_null() {
            return Err(std::io::Error::other(format!(
                "RegOpenKeyExW(Run) rc={rc}"
            )));
        }
        let name_w = wide(RUN_VALUE_NAME);
        let rc = unsafe { RegDeleteValueW(hkey, name_w.as_ptr()) };
        unsafe { RegCloseKey(hkey) };
        if rc != 0 && rc != 2 {
            return Err(std::io::Error::other(format!(
                "RegDeleteValueW(Run) rc={rc}"
            )));
        }
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn run_value_quotes_exe_and_appends_minimized_flag() {
        assert_eq!(
            run_value_for_exe(r"C:\Users\eric\AppData\Local\ZeroProxy\ZeroProxy.exe"),
            "\"C:\\Users\\eric\\AppData\\Local\\ZeroProxy\\ZeroProxy.exe\" --minimized"
        );
    }

    #[test]
    fn cli_flag_detectors_work() {
        assert!(is_minimized_arg(&[
            "ZeroProxy.exe".to_string(),
            "--minimized".to_string()
        ]));
        assert!(!is_minimized_arg(&["ZeroProxy.exe".to_string()]));
        assert!(is_uninstall_cleanup_arg(&[
            "ZeroProxy.exe".to_string(),
            "--cleanup-uninstall".to_string()
        ]));
        assert!(!is_uninstall_cleanup_arg(&[
            "ZeroProxy.exe".to_string(),
            "--minimized".to_string()
        ]));
    }
}
