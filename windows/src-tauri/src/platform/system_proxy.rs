//! system_proxy —— WinINET 当前用户系统代理接管 (派单 W1-4)。
//!
//! 对齐 Mac SystemProxyManager 的语义, 载体换成 Windows 的 WinINET:
//! - 载体: `HKCU\Software\Microsoft\Windows\CurrentVersion\Internet Settings` 的
//!   ProxyEnable / ProxyServer / ProxyOverride / AutoConfigURL (**不碰 WinHTTP 与环境变量**,
//!   派单明确);
//! - 先快照再接管: 快照记录用户原有的四个值 (含「原本不存在」), 断开时原样还原 ——
//!   热重载/网络切换重复接管时**不覆盖快照** (否则会把自家 127.0.0.1 记成「用户原来的」);
//! - 无接管记录 → disable 什么都不做 (防止误擦用户自己的代理设置, Mac 同款教训);
//! - 崩溃残留清理: 启动时发现状态文件还在 (上次没来得及还原) → 按快照还原;
//! - 改完广播刷新: InternetSetOptionW(INTERNET_OPTION_SETTINGS_CHANGED / REFRESH)。
//!
//! AutoConfigURL (PAC) 处理: 接管期间清空 (PAC 优先于静态代理, 不清空会架空接管),
//! 快照里有记录则断开时还原。
//!
//! 纯逻辑 `bypass_override` (CIDR/主机名 → ProxyOverride 通配符串) 在 macOS 上可测;
//! 注册表与 FFI 全部 cfg(windows)。

#[cfg(windows)]
use std::path::PathBuf;

/// 接管标记与快照的状态文件 (%LOCALAPPDATA%\ZeroProxy\active_proxy.json)。
#[cfg(windows)]
fn state_path() -> PathBuf {
    crate::platform::credential_store::app_dir().join("active_proxy.json")
}

/// ProxyOverride 条目 → Windows 通配符串 (分号分隔)。
///
/// Windows 的 ProxyOverride 不支持 CIDR, 用通配符等价表达:
/// - `10.0.0.0/8`    → `10.*`
/// - `192.168.0.0/16` → `192.168.*`
/// - `172.16.0.0/12` → `172.16.*` … `172.31.*` (逐第二段展开)
/// - `100.64.0.0/10` → `100.64.*` … `100.127.*`
/// - 普通主机名/`*.local` 原样保留; 另附 `<local>` (无点主机名直连, WinINET 惯例)。
///
/// 纯函数, macOS 可测。
pub fn bypass_override(entries: &[&str]) -> String {
    let mut out: Vec<String> = Vec::new();
    for entry in entries {
        let e = entry.trim();
        if e.is_empty() {
            continue;
        }
        if let Some((base, prefix_len)) = e.split_once('/') {
            out.extend(cidr_to_wildcards(base, prefix_len));
        } else {
            out.push(e.to_string());
        }
    }
    if !out.iter().any(|s| s == "<local>") {
        out.push("<local>".to_string());
    }
    out.join(";")
}

/// CIDR → 通配符条目列表 (见 bypass_override 的展开规则)。
fn cidr_to_wildcards(base: &str, prefix_len: &str) -> Vec<String> {
    let Ok(prefix_len) = prefix_len.parse::<u32>() else {
        return vec![format!("{base}/{prefix_len}")];
    };
    let parts: Vec<u32> = base.split('.').filter_map(|p| p.parse().ok()).collect();
    if parts.len() != 4 || prefix_len > 32 {
        return vec![format!("{base}/{prefix_len}")];
    }
    let full = (prefix_len / 8) as usize; // 全字面 octet 数
    let rem = prefix_len % 8; // 部分字面的位差
    let literal: Vec<String> = parts[..full.min(4)].iter().map(|p| p.to_string()).collect();
    if rem == 0 || full >= 4 {
        // 整 octet 边界: 字面 octet + 单个尾通配 (Windows 按前缀匹配, 折叠尾随 "*.*.*")
        if literal.len() == 4 {
            return vec![literal.join(".")]; // /32 精确
        }
        let mut oct = literal;
        oct.push("*".to_string());
        return vec![oct.join(".")];
    }
    // 部分 octet: 枚举该 octet 的取值区间 (高 rem 位固定, 低位可变)
    let mask = ((1u32 << rem) - 1) << (8 - rem);
    let start = parts[full] & mask;
    let end = parts[full] | ((!mask) & 0xFF);
    (start..=end)
        .map(|v| {
            let mut oct = literal.clone();
            oct.push(v.to_string());
            oct.push("*".to_string());
            oct.join(".")
        })
        .collect()
}

/// 默认绕过名单 —— 对齐 Mac bypassDomains (captive.apple.com 是 macOS 门户探针, 不带)。
pub const DEFAULT_BYPASS: &[&str] = &[
    "localhost",
    "127.0.0.1",
    "::1",
    "*.local",
    "10.0.0.0/8",
    "172.16.0.0/12",
    "192.168.0.0/16",
    "169.254.0.0/16",
    "100.64.0.0/10",
    "*.cn",
];

/// 状态文件内容: 接管前的用户原值快照。
#[derive(serde::Serialize, serde::Deserialize)]
#[cfg(windows)]
struct ProxyState {
    /// 接管前的 ProxyEnable (0/1)
    proxy_enable: u32,
    /// 接管前的 ProxyServer (None = 原本不存在该值)
    proxy_server: Option<String>,
    /// 接管前的 ProxyOverride
    proxy_override: Option<String>,
    /// 接管前的 AutoConfigURL
    autoconfig_url: Option<String>,
}

/// 接管系统代理: host:port + 绕过名单 (含 extra_bypass, 连接控制器传面板域名)。
/// 已有接管记录 → 只刷新现值, 不覆盖快照 (热重载/网络切换语义)。
pub fn enable(host: &str, port: u16, extra_bypass: &[String]) -> std::io::Result<()> {
    #[cfg(windows)]
    return enable_windows(host, port, extra_bypass);
    #[cfg(not(windows))]
    {
        let _ = (host, port, extra_bypass);
        Ok(())
    }
}

/// 还原: 有接管记录 → 按快照写回; 无记录 → 什么都不做 (Mac 同款教训)。
pub fn disable() -> std::io::Result<()> {
    #[cfg(windows)]
    return disable_windows();
    #[cfg(not(windows))]
    Ok(())
}

/// 防自环快照归一化 (纯逻辑, 跨平台可测):
/// 若接管前系统当前代理已经是指向本客户端自身的 `127.0.0.1:<port>` (例如上次异常崩溃
/// 导致状态文件丢失但注册表仍残留代理), 绝不把自家回环当成用户原始代理写进快照,
/// 避免将来还原后把系统代理永久指回已关闭的本地端口。
pub fn sanitize_snapshot_for_loopback(
    proxy_enable: u32,
    proxy_server: Option<String>,
    our_server: &str,
) -> (u32, Option<String>) {
    let is_self = proxy_server
        .as_deref()
        .map(|s| s.trim().eq_ignore_ascii_case(our_server.trim()))
        .unwrap_or(false);
    if is_self {
        (0, None)
    } else {
        (proxy_enable, proxy_server)
    }
}

/// 崩溃残留清理: 启动时状态文件还在 → 上次异常退出没还原, 按快照还原并清状态。
pub fn cleanup_stale_if_needed() -> std::io::Result<()> {
    #[cfg(windows)]
    return disable_windows();
    #[cfg(not(windows))]
    Ok(())
}

/// 卸载前无残留兜底清理:
/// 1. 有快照 → 按快照完整还原;
/// 2. 无快照但检测到 WinINET 当前仍开着并指向我们的 `127.0.0.1:<port>` → 关闭代理并广播刷新。
pub fn cleanup_for_uninstall(our_server: &str) -> std::io::Result<()> {
    #[cfg(windows)]
    {
        disable_windows()?;
        if reg_get_dword(PROXY_ENABLE).unwrap_or(0) == 1 {
            if let Ok(cur) = reg_get_sz("ProxyServer") {
                if cur.trim().eq_ignore_ascii_case(our_server.trim()) {
                    reg_set_dword(PROXY_ENABLE, 0)?;
                    let _ = reg_delete_value("ProxyServer");
                    broadcast_refresh();
                }
            }
        }
        Ok(())
    }
    #[cfg(not(windows))]
    {
        let _ = our_server;
        Ok(())
    }
}

// ─────────────────────────────────────────────────────────── Windows 实现

#[cfg(windows)]
pub fn enable_windows(host: &str, port: u16, extra_bypass: &[String]) -> std::io::Result<()> {
    let path = state_path();
    let mut entries: Vec<&str> = DEFAULT_BYPASS.to_vec();
    for extra in extra_bypass {
        let e = extra.trim();
        if !e.is_empty() && !entries.contains(&e) {
            entries.push(e);
        }
    }
    let override_value = bypass_override(&entries);
    let server = format!("{host}:{port}");

    // 快照: 只在首次接管时记录 (热重载不覆盖); 若发现残留的是自家回环代理则归一为关闭
    if !path.is_file() {
        let raw_enable = reg_get_dword(PROXY_ENABLE).unwrap_or(0);
        let raw_server = reg_get_sz("ProxyServer").ok();
        let (proxy_enable, proxy_server) =
            sanitize_snapshot_for_loopback(raw_enable, raw_server, &server);
        let snapshot = ProxyState {
            proxy_enable,
            proxy_server,
            proxy_override: reg_get_sz("ProxyOverride").ok(),
            autoconfig_url: reg_get_sz("AutoConfigURL").ok(),
        };
        let json = serde_json::to_vec(&snapshot)
            .map_err(|e| std::io::Error::new(std::io::ErrorKind::Other, e))?;
        std::fs::create_dir_all(crate::platform::credential_store::app_dir())?;
        // 原子写: tmp + rename (审查 M2)。写一半被杀 (断电/任务管理器) 只留 tmp 残留,
        // 旧快照完好 —— 截断的 JSON 不会再落盘。
        let tmp = path.with_extension("json.tmp");
        std::fs::write(&tmp, &json)?;
        std::fs::rename(&tmp, &path)?;
    }

    // 接管: 静态代理开启 + PAC 清空 (PAC 优先会架空静态代理)
    reg_set_dword(PROXY_ENABLE, 1)?;
    reg_set_sz("ProxyServer", &server)?;
    reg_set_sz("ProxyOverride", &override_value)?;
    reg_delete_value("AutoConfigURL")?;
    broadcast_refresh();
    Ok(())
}

#[cfg(windows)]
pub fn disable_windows() -> std::io::Result<()> {
    let path = state_path();
    if !path.is_file() {
        return Ok(()); // 无接管记录 → 不碰用户自己的设置
    }
    let bytes = std::fs::read(&path)?;
    let snapshot: ProxyState = match serde_json::from_slice(&bytes) {
        Ok(s) => s,
        Err(e) => {
            // 快照损坏 (历史非原子写/磁盘错误): 改名 .bad 留取证 + 保守还原 (审查 M2)。
            // 没有快照就不知道用户原值, 唯一诚实的兜底是 ProxyEnable=0 ——
            // 宁可全关代理, 也不留着指向已死内核的 127.0.0.1:2080 黑洞全网流量;
            // ProxyServer/Override 不动 (用户手动重开代理时它们仍生效)。
            // 旧行为: 这里直接 Err 返回, 坏文件永远没人删 → 之后每次 disable /
            // 启动残留清理都撞同一堵墙 → 系统代理永久卡死。
            log::error!("active_proxy.json 损坏 ({e}): 改名 .bad 保留, 保守还原 ProxyEnable=0");
            let bad = path.with_extension("json.bad");
            if std::fs::rename(&path, &bad).is_err() {
                let _ = std::fs::remove_file(&path); // rename 不成 → 直接删, 不留雷
            }
            reg_set_dword(PROXY_ENABLE, 0)?;
            broadcast_refresh();
            return Ok(());
        }
    };

    reg_set_dword(PROXY_ENABLE, snapshot.proxy_enable)?;
    restore_value("ProxyServer", snapshot.proxy_server.as_deref())?;
    restore_value("ProxyOverride", snapshot.proxy_override.as_deref())?;
    restore_value("AutoConfigURL", snapshot.autoconfig_url.as_deref())?;
    std::fs::remove_file(&path)?;
    broadcast_refresh();
    Ok(())
}

#[cfg(windows)]
fn restore_value(name: &str, value: Option<&str>) -> std::io::Result<()> {
    match value {
        Some(v) => reg_set_sz(name, v),
        None => reg_delete_value(name),
    }
}

// ─────────────────────────────────────────────────────────── 注册表 FFI

#[cfg(windows)]
type HKEY = *const core::ffi::c_void;

#[cfg(windows)]
const HKEY_CURRENT_USER: HKEY = 0x80000001usize as HKEY;

#[cfg(windows)]
const INTERNET_SETTINGS_SUB: &str =
    "Software\\Microsoft\\Windows\\CurrentVersion\\Internet Settings";

#[cfg(windows)]
const PROXY_ENABLE: &str = "ProxyEnable";

#[cfg(windows)]
const KEY_ALL_ACCESS: u32 = 0xF003F;

#[cfg(windows)]
const REG_SZ: u32 = 1;

#[cfg(windows)]
const REG_DWORD: u32 = 4;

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

#[cfg(windows)]
fn wide(s: &str) -> Vec<u16> {
    s.encode_utf16().chain(std::iter::once(0)).collect()
}

#[cfg(windows)]
struct RegKey(HKEY);

#[cfg(windows)]
impl RegKey {
    fn open(sub: &str) -> std::io::Result<Self> {
        let mut hkey: HKEY = core::ptr::null();
        let sub_w = wide(sub);
        let rc = unsafe {
            RegCreateKeyExW(
                HKEY_CURRENT_USER,
                sub_w.as_ptr(),
                0,
                core::ptr::null(),
                0,
                KEY_ALL_ACCESS,
                core::ptr::null(),
                &mut hkey,
                core::ptr::null_mut(),
            )
        };
        if rc != 0 || hkey.is_null() {
            return Err(std::io::Error::other(format!(
                "RegCreateKeyExW({sub}) rc={rc}"
            )));
        }
        Ok(Self(hkey))
    }

    fn get_sz(&self, name: &str) -> std::io::Result<String> {
        let name_w = wide(name);
        let mut buf_len: u32 = 0;
        let mut data_type: u32 = 0;
        let rc = unsafe {
            RegQueryValueExW(
                self.0,
                name_w.as_ptr(),
                core::ptr::null_mut(),
                &mut data_type,
                core::ptr::null_mut(),
                &mut buf_len,
            )
        };
        if rc != 0 {
            return Err(std::io::Error::other(format!(
                "RegQueryValueExW({name}) len rc={rc}"
            )));
        }
        if data_type != REG_SZ || buf_len == 0 {
            return Err(std::io::Error::other(format!("{name}: not REG_SZ")));
        }
        let mut buf = vec![0u8; buf_len as usize];
        let rc = unsafe {
            RegQueryValueExW(
                self.0,
                name_w.as_ptr(),
                core::ptr::null_mut(),
                &mut data_type,
                buf.as_mut_ptr(),
                &mut buf_len,
            )
        };
        if rc != 0 {
            return Err(std::io::Error::other(format!(
                "RegQueryValueExW({name}) rc={rc}"
            )));
        }
        let units = buf.len() / 2;
        let mut words: Vec<u16> = buf[..units * 2]
            .chunks_exact(2)
            .map(|c| u16::from_le_bytes([c[0], c[1]]))
            .collect();
        if let Some(zero) = words.iter().position(|&c| c == 0) {
            words.truncate(zero);
        }
        Ok(String::from_utf16_lossy(&words))
    }

    fn get_dword(&self, name: &str) -> std::io::Result<u32> {
        let name_w = wide(name);
        let mut value: u32 = 0;
        let mut buf_len: u32 = 4;
        let mut data_type: u32 = 0;
        let rc = unsafe {
            RegQueryValueExW(
                self.0,
                name_w.as_ptr(),
                core::ptr::null_mut(),
                &mut data_type,
                &mut value as *mut u32 as *mut u8,
                &mut buf_len,
            )
        };
        if rc != 0 {
            return Err(std::io::Error::other(format!(
                "RegQueryValueExW({name}) rc={rc}"
            )));
        }
        Ok(value)
    }

    fn set_sz(&self, name: &str, value: &str) -> std::io::Result<()> {
        let name_w = wide(name);
        let value_w = wide(value);
        let rc = unsafe {
            RegSetValueExW(
                self.0,
                name_w.as_ptr(),
                0,
                REG_SZ,
                value_w.as_ptr() as *const u8,
                (value_w.len() * 2) as u32,
            )
        };
        if rc != 0 {
            return Err(std::io::Error::other(format!(
                "RegSetValueExW({name}) rc={rc}"
            )));
        }
        Ok(())
    }

    fn set_dword(&self, name: &str, value: u32) -> std::io::Result<()> {
        let name_w = wide(name);
        let rc = unsafe {
            RegSetValueExW(
                self.0,
                name_w.as_ptr(),
                0,
                REG_DWORD,
                &value as *const u32 as *const u8,
                4,
            )
        };
        if rc != 0 {
            return Err(std::io::Error::other(format!(
                "RegSetValueExW({name}) rc={rc}"
            )));
        }
        Ok(())
    }

    fn delete_value(&self, name: &str) -> std::io::Result<()> {
        let name_w = wide(name);
        let rc = unsafe { RegDeleteValueW(self.0, name_w.as_ptr()) };
        // ERROR_FILE_NOT_FOUND (2): 值本来就不存在, 视为成功
        if rc != 0 && rc != 2 {
            return Err(std::io::Error::other(format!(
                "RegDeleteValueW({name}) rc={rc}"
            )));
        }
        Ok(())
    }
}

#[cfg(windows)]
impl Drop for RegKey {
    fn drop(&mut self) {
        unsafe {
            RegCloseKey(self.0);
        }
    }
}

#[cfg(windows)]
fn reg_get_sz(name: &str) -> std::io::Result<String> {
    RegKey::open(INTERNET_SETTINGS_SUB)?.get_sz(name)
}

#[cfg(windows)]
fn reg_get_dword(name: &str) -> std::io::Result<u32> {
    RegKey::open(INTERNET_SETTINGS_SUB)?.get_dword(name)
}

#[cfg(windows)]
fn reg_set_sz(name: &str, value: &str) -> std::io::Result<()> {
    RegKey::open(INTERNET_SETTINGS_SUB)?.set_sz(name, value)
}

#[cfg(windows)]
fn reg_set_dword(name: &str, value: u32) -> std::io::Result<()> {
    RegKey::open(INTERNET_SETTINGS_SUB)?.set_dword(name, value)
}

#[cfg(windows)]
fn reg_delete_value(name: &str) -> std::io::Result<()> {
    RegKey::open(INTERNET_SETTINGS_SUB)?.delete_value(name)
}

// ─────────────────────────────────────────────────────────── WinINET 广播

#[cfg(windows)]
const INTERNET_OPTION_REFRESH: u32 = 37;
#[cfg(windows)]
const INTERNET_OPTION_SETTINGS_CHANGED: u32 = 39;

#[cfg(windows)]
#[link(name = "wininet")]
unsafe extern "system" {
    fn InternetSetOptionW(
        h_internet: *mut core::ffi::c_void,
        dw_option: u32,
        lp_buffer: *mut core::ffi::c_void,
        dw_buffer_size: u32,
    ) -> i32;
}

/// 广播刷新: 让各进程的 WinINET 立刻重读注册表 (派单: 改完广播刷新)。
#[cfg(windows)]
fn broadcast_refresh() {
    unsafe {
        InternetSetOptionW(
            core::ptr::null_mut(),
            INTERNET_OPTION_SETTINGS_CHANGED,
            core::ptr::null_mut(),
            0,
        );
        InternetSetOptionW(
            core::ptr::null_mut(),
            INTERNET_OPTION_REFRESH,
            core::ptr::null_mut(),
            0,
        );
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn bypass_override_cidr_expansion() {
        let s = bypass_override(&["10.0.0.0/8"]);
        // /8 → 10.* (单条)
        assert_eq!(s, "10.*;<local>");
    }

    #[test]
    fn bypass_override_slash16_and_slash12() {
        let s = bypass_override(&["192.168.0.0/16"]);
        assert_eq!(s, "192.168.*;<local>");
        let s12 = bypass_override(&["172.16.0.0/12"]);
        // /12 → 172.16.* … 172.31.* (16 条) + <local>
        let tokens: Vec<&str> = s12.split(';').collect();
        assert_eq!(tokens.len(), 17);
        assert_eq!(tokens[0], "172.16.*");
        assert_eq!(tokens[15], "172.31.*");
        assert_eq!(tokens[16], "<local>");
    }

    #[test]
    fn bypass_override_slash10_and_slash32() {
        let s10 = bypass_override(&["100.64.0.0/10"]);
        let tokens: Vec<&str> = s10.split(';').collect();
        assert_eq!(tokens.len(), 65); // 100.64.* … 100.127.* + <local>
        assert_eq!(tokens[0], "100.64.*");
        assert_eq!(tokens[63], "100.127.*");
        assert_eq!(tokens[64], "<local>");
        // /32 精确匹配
        assert_eq!(bypass_override(&["203.0.113.7/32"]), "203.0.113.7;<local>");
    }

    #[test]
    fn bypass_override_hosts_passthrough() {
        let s = bypass_override(&["localhost", "127.0.0.1", "*.local", "*.cn"]);
        assert_eq!(s, "localhost;127.0.0.1;*.local;*.cn;<local>");
    }

    #[test]
    fn bypass_override_dedup_local_and_empty() {
        let s = bypass_override(&["localhost", "", "  ", "<local>"]);
        assert_eq!(s, "localhost;<local>");
    }

    #[test]
    fn default_bypass_matches_mac_list() {
        // 对齐 Mac bypassDomains (除 captive.apple.com)
        assert_eq!(
            DEFAULT_BYPASS,
            &[
                "localhost",
                "127.0.0.1",
                "::1",
                "*.local",
                "10.0.0.0/8",
                "172.16.0.0/12",
                "192.168.0.0/16",
                "169.254.0.0/16",
                "100.64.0.0/10",
                "*.cn",
            ]
        );
    }

    #[test]
    fn full_bypass_string_covers_private_ranges() {
        let s = bypass_override(DEFAULT_BYPASS);
        for token in [
            "localhost",
            "127.0.0.1",
            "*.local",
            "10.*",
            "172.16.*",
            "192.168.*",
            "169.254.*",
            "100.64.*",
            "*.cn",
            "<local>",
        ] {
            assert!(s.split(';').any(|t| t == token), "missing {token} in {s}");
        }
    }

    #[test]
    fn sanitize_snapshot_prevents_self_loopback_capture() {
        assert_eq!(
            sanitize_snapshot_for_loopback(1, Some("127.0.0.1:2080".into()), "127.0.0.1:2080"),
            (0, None)
        );
        assert_eq!(
            sanitize_snapshot_for_loopback(1, Some("10.0.0.2:7890".into()), "127.0.0.1:2080"),
            (1, Some("10.0.0.2:7890".into()))
        );
    }
}