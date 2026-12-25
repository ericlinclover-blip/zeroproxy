//! sysinfo —— 配对 (/c/pair) 与心跳 (/c/report) 上报用的主机信息。
//!
//! Mac 对应物 (PanelClient.swift):
//! - `hostname()`      ← Host.current().localizedName
//! - `os_summary()`    ← "macOS \(major).\(minor)"
//! - `hardware_model()`← sysctl hw.model
//! - `cpu_arch()`      ← "arm64" | "amd64"
//!
//! Windows 端 (派单: x64 先行, ARM64 不做 → arch 恒为 "amd64"):
//! - hostname       ← GetComputerNameW (回落 %COMPUTERNAME%)
//! - os_summary     ← RtlGetVersion → "Windows 11 (build N)" / "Windows 10 (build N)"
//!   (Win10 与 Win11 的 dwMajorVersion 都是 10, 以 build >= 22000 区分 —— 官方口径)
//! - hardware_model ← 注册表 HKLM\HARDWARE\DESCRIPTION\System\BIOS 的 SystemProductName
//!
//! FFI 全部手写 (MSDN 签名), 不引 windows crate —— cargo check --target
//! x86_64-pc-windows-msvc 可在 macOS 上验证编译。

/// 客户端上报的架构 (派单: x64 先行)。
pub fn cpu_arch() -> &'static str {
    "amd64"
}

/// 主机名 (计算机名)。
pub fn hostname() -> String {
    #[cfg(windows)]
    {
        unsafe {
            let mut buf = [0u16; 512];
            let mut len: u32 = buf.len() as u32;
            if GetComputerNameW(&mut buf[0], &mut len) != 0 && len > 0 {
                let end = buf[..len as usize]
                    .iter()
                    .position(|&c| c == 0)
                    .unwrap_or(len as usize);
                let name = String::from_utf16_lossy(&buf[..end]);
                if !name.is_empty() {
                    return name;
                }
            }
        }
    }
    std::env::var("COMPUTERNAME")
        .or_else(|_| std::env::var("HOSTNAME"))
        .unwrap_or_else(|_| "PC".to_string())
}

/// 操作系统摘要 —— 心跳按 os 下发 mac_app / windows_app 的判据是它, 必须以 "Windows" 开头。
pub fn os_summary() -> String {
    #[cfg(windows)]
    {
        unsafe {
            let mut vi = OsVersionInfoExW {
                dwOSVersionInfoSize: std::mem::size_of::<OsVersionInfoExW>() as u32,
                ..Default::default()
            };
            if RtlGetVersion(&mut vi) == 0 {
                let major = vi.dwMajorVersion;
                let build = vi.dwBuildNumber;
                let name = if major > 10 || (major == 10 && build >= 22000) {
                    "Windows 11"
                } else {
                    "Windows 10"
                };
                return format!("{name} (build {build})");
            }
        }
    }
    // 非 Windows (macOS 开发机上的测试/演练): 如实标注, 不让面板误判成 mac 设备
    "Windows (dev host)".to_string()
}

/// 硬件型号 (注册表 SystemProductName; 读不到回落 "PC")。
pub fn hardware_model() -> String {
    #[cfg(windows)]
    {
        if let Some(v) = unsafe {
            reg_query_string(
                HKEY_LOCAL_MACHINE,
                "HARDWARE\\DESCRIPTION\\System\\BIOS",
                "SystemProductName",
            )
        } {
            let v = v.trim();
            if !v.is_empty() {
                return v.chars().take(64).collect();
            }
        }
    }
    "PC".to_string()
}

// ─────────────────────────────────────────────────────────── FFI (cfg(windows))

#[cfg(windows)]
#[link(name = "kernel32")]
unsafe extern "system" {
    fn GetComputerNameW(buf: *mut u16, len: *mut u32) -> i32;
}

#[cfg(windows)]
#[link(name = "ntdll")]
unsafe extern "system" {
    fn RtlGetVersion(info: *mut OsVersionInfoExW) -> i32;
}

#[cfg(windows)]
#[link(name = "advapi32")]
unsafe extern "system" {
    fn RegOpenKeyExW(
        key: *const core::ffi::c_void,
        sub_key: *const u16,
        options: u32,
        desired: u32,
        result: *mut *const core::ffi::c_void,
    ) -> i32;
    fn RegQueryValueExW(
        key: *const core::ffi::c_void,
        name: *const u16,
        reserved: *mut u32,
        data_type: *mut u32,
        buffer: *mut u8,
        buffer_len: *mut u32,
    ) -> i32;
    fn RegCloseKey(key: *const core::ffi::c_void) -> i32;
}

#[cfg(windows)]
type HKEY = *const core::ffi::c_void;

#[cfg(windows)]
const HKEY_LOCAL_MACHINE: HKEY = 0x80000002usize as HKEY;

#[cfg(windows)]
const KEY_READ: u32 = 0x20019;

#[cfg(windows)]
const REG_SZ: u32 = 1;

#[cfg(windows)]
#[repr(C)]
#[allow(non_snake_case)] // 字段名照抄 Win32 SDK (OS_VERSIONINFOEXW), 不改名
struct OsVersionInfoExW {
    dwOSVersionInfoSize: u32,
    dwMajorVersion: u32,
    dwMinorVersion: u32,
    dwBuildNumber: u32,
    dwPlatformId: u32,
    szCSDVersion: [u16; 128],
    wServicePackMajor: u16,
    wServicePackMinor: u16,
    wSuiteMask: u16,
    wProductType: u8,
    wReserved: u8,
}

// [u16; 128] 不满足 derive(Default) 的数组约束 (>32), 手写。
#[cfg(windows)]
impl Default for OsVersionInfoExW {
    fn default() -> Self {
        Self {
            dwOSVersionInfoSize: 0,
            dwMajorVersion: 0,
            dwMinorVersion: 0,
            dwBuildNumber: 0,
            dwPlatformId: 0,
            szCSDVersion: [0; 128],
            wServicePackMajor: 0,
            wServicePackMinor: 0,
            wSuiteMask: 0,
            wProductType: 0,
            wReserved: 0,
        }
    }
}

#[cfg(windows)]
fn wide(s: &str) -> Vec<u16> {
    s.encode_utf16().chain(std::iter::once(0)).collect()
}

/// 读一个 REG_SZ 注册表值 (两步: 查长度 → 取值)。失败返回 None。
#[cfg(windows)]
unsafe fn reg_query_string(key: HKEY, sub: &str, value: &str) -> Option<String> {
    let mut hkey: HKEY = core::ptr::null();
    let sub_w = wide(sub);
    let rc = RegOpenKeyExW(
        key,
        sub_w.as_ptr(),
        0,
        KEY_READ,
        &mut hkey,
    );
    if rc != 0 || hkey.is_null() {
        return None;
    }
    let value_w = wide(value);
    // 第一遍: 只查数据长度
    let mut buf_len: u32 = 0;
    let mut data_type: u32 = 0;
    let rc = RegQueryValueExW(
        hkey,
        value_w.as_ptr(),
        core::ptr::null_mut(),
        &mut data_type,
        core::ptr::null_mut(),
        &mut buf_len,
    );
    if rc != 0 || data_type != REG_SZ || buf_len == 0 {
        RegCloseKey(hkey);
        return None;
    }
    // 第二遍: 取值
    let mut buf = vec![0u8; buf_len as usize];
    let rc = RegQueryValueExW(
        hkey,
        value_w.as_ptr(),
        core::ptr::null_mut(),
        &mut data_type,
        buf.as_mut_ptr(),
        &mut buf_len,
    );
    RegCloseKey(hkey);
    if rc != 0 {
        return None;
    }
    let units = buf.len() / 2;
    let mut words: Vec<u16> = buf[..units * 2]
        .chunks_exact(2)
        .map(|c| u16::from_le_bytes([c[0], c[1]]))
        .collect();
    if let Some(zero) = words.iter().position(|&c| c == 0) {
        words.truncate(zero);
    }
    Some(String::from_utf16_lossy(&words))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn arch_is_amd64() {
        // 派单: x64 先行, ARM64 不做
        assert_eq!(cpu_arch(), "amd64");
    }

    #[test]
    fn hostname_never_empty() {
        assert!(!hostname().is_empty());
    }

    #[test]
    fn os_summary_starts_with_windows() {
        // 心跳按 os 下发 windows_app 的判据: startswith("windows") (大小写不敏感)
        let os = os_summary();
        assert!(
            os.to_lowercase().starts_with("windows"),
            "os_summary = {os}"
        );
    }

    #[test]
    fn hardware_model_never_empty() {
        assert!(!hardware_model().is_empty());
        assert!(hardware_model().chars().count() <= 64);
    }
}