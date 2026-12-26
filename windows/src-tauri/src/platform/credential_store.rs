//! credential_store —— 设备凭据的本机存储 (W1-3: DPAPI)。
//!
//! Windows: **DPAPI 当前用户加密** (CryptProtectData / CryptUnprotectData,
//! crypt32.dll) —— 密文绑定当前 Windows 账户, 换账户/换机器即失效, 与 Mac 钥匙串
//! (kSecAttrAccessible 随用户) 同姿态。密文落盘 `%LOCALAPPDATA%\ZeroProxy\credential.dat`
//! (目录 ACL 随 %LOCALAPPDATA% 继承, 已是 per-user, 无需单独收紧)。
//!
//! 开发机 (macOS/Linux, cargo test 用): 保留 W1-2 的 JSON 明文路径
//! `~/.local/share/ZeroProxy/credential.json` —— 核心逻辑测试不依赖 DPAPI。
//!
//! 迁移: Windows 上若存在 W1-2 时期的 `credential.json` 而尚无 `.dat`,
//! 读取时自动迁移 (JSON → DPAPI 密文, 删旧文件)。
//!
//! 写入语义对齐 Mac KeychainStore: 原子写 (tmp + rename), 写失败不丢旧值。

use crate::core::credential::DeviceCredential;
use std::path::PathBuf;

/// 应用数据目录 (%LOCALAPPDATA%\ZeroProxy 或开发机回落)。
pub fn app_dir() -> PathBuf {
    #[cfg(windows)]
    {
        if let Ok(local) = std::env::var("LOCALAPPDATA") {
            return PathBuf::from(local).join("ZeroProxy");
        }
    }
    let home = std::env::var("HOME")
        .or_else(|_| std::env::var("USERPROFILE"))
        .unwrap_or_else(|_| ".".to_string());
    PathBuf::from(home).join(".local").join("share").join("ZeroProxy")
}

/// 凭据文件 (Windows: DPAPI 密文 .dat; 其他: JSON .json)。
pub fn credential_path() -> PathBuf {
    #[cfg(windows)]
    return app_dir().join("credential.dat");
    #[cfg(not(windows))]
    return app_dir().join("credential.json");
}

/// W1-2 时期的旧 JSON 路径 (仅 Windows 迁移用)。
#[cfg(windows)]
fn legacy_json_path() -> PathBuf {
    app_dir().join("credential.json")
}

/// DPAPI 附加熵 (域分隔: 防其他应用用同一用户密钥解出我们的密文后再篡改语义;
/// 固定值, 不参与轮换 —— 轮换会丢掉旧凭据)。
#[cfg(windows)]
const ENTROPY: &[u8] = b"zeroproxy-windows-credential-v1";

/// 使用 volatile 写入清零敏感字节切片，避免编译器优化掉清理逻辑。
fn zeroize_bytes(buf: &mut [u8]) {
    for b in buf.iter_mut() {
        unsafe {
            core::ptr::write_volatile(b, 0);
        }
    }
    std::sync::atomic::compiler_fence(std::sync::atomic::Ordering::SeqCst);
}

/// 保存凭据 (原子写: 先 tmp 后 rename, 写失败不动旧文件并清理残骸)。
pub fn save(credential: &DeviceCredential) -> std::io::Result<()> {
    let dir = app_dir();
    std::fs::create_dir_all(&dir)?;
    let path = credential_path();
    let tmp = path.with_extension("tmp");
    let mut json = serde_json::to_vec(credential)
        .map_err(|e| std::io::Error::new(std::io::ErrorKind::Other, e))?;
    // protect 在 macOS 上是恒等 (与 load 的 decrypt 对称), Windows 上是 DPAPI。
    let protect_res = protect(&json);
    zeroize_bytes(&mut json);
    let bytes = protect_res?;
    if let Err(e) = std::fs::write(&tmp, &bytes) {
        let _ = std::fs::remove_file(&tmp);
        return Err(e);
    }
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        let _ = std::fs::set_permissions(&tmp, std::fs::Permissions::from_mode(0o600));
    }
    if let Err(e) = std::fs::rename(&tmp, &path) {
        let _ = std::fs::remove_file(&tmp);
        return Err(e);
    }
    Ok(())
}

/// 读取凭据。
/// - 文件不存在 → Ok(None) (未配对);
/// - 内容损坏 / 解密失败 → Err (调用方按未配对降级并告警, 不撒谎);
/// - Windows 上发现旧 JSON 且无 .dat → 自动迁移。
pub fn load() -> std::io::Result<Option<DeviceCredential>> {
    let path = credential_path();
    if path.is_file() {
        let bytes = std::fs::read(&path)?;
        let mut plain = decrypt(&bytes)?;
        let parsed = parse_credential(&plain);
        zeroize_bytes(&mut plain);
        return Ok(Some(parsed?));
    }
    // Windows 迁移路径: 旧 JSON → DPAPI 密文
    #[cfg(windows)]
    {
        let legacy = legacy_json_path();
        if legacy.is_file() {
            let bytes = std::fs::read(&legacy)?;
            match serde_json::from_slice::<DeviceCredential>(&bytes) {
                Ok(credential) => {
                    save(&credential)?;
                    let _ = std::fs::remove_file(&legacy);
                    return Ok(Some(credential));
                }
                // 旧文件损坏: 删掉, 按未配对处理
                Err(_) => {
                    let _ = std::fs::remove_file(&legacy);
                    return Ok(None);
                }
            }
        }
    }
    Ok(None)
}

/// 清除凭据 (解绑/被解绑时)。文件不存在也算成功。
pub fn clear() -> std::io::Result<()> {
    for path in [credential_path(), legacy_json_path_if_windows()] {
        match std::fs::remove_file(path) {
            Ok(()) => {}
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => {}
            Err(e) => return Err(e),
        }
    }
    Ok(())
}

#[cfg(windows)]
fn legacy_json_path_if_windows() -> PathBuf {
    legacy_json_path()
}

#[cfg(not(windows))]
fn legacy_json_path_if_windows() -> PathBuf {
    // 非 Windows: 与 credential_path 相同, remove_file NotFound 即幂等
    app_dir().join("credential.json")
}

fn parse_credential(plain: &[u8]) -> std::io::Result<DeviceCredential> {
    serde_json::from_slice::<DeviceCredential>(plain)
        .map_err(|e| std::io::Error::new(std::io::ErrorKind::InvalidData, e))
}

// ─────────────────────────────────────────────────────────── DPAPI FFI (cfg(windows))

/// DATA_BLOB —— crypt32 的通用二进制块。
#[cfg(windows)]
#[repr(C)]
struct DataBlob {
    cb_data: u32,
    pb_data: *mut u8,
}

/// CRYPTPROTECT_UI_FORBIDDEN —— 解密失败时不弹 UI (后台守护进程不能弹窗)。
#[cfg(windows)]
const CRYPTPROTECT_UI_FORBIDDEN: u32 = 0x0000_0001;

#[cfg(windows)]
#[link(name = "crypt32")]
unsafe extern "system" {
    fn CryptProtectData(
        data_in: *const DataBlob,
        description: *const u16,
        entropy: *const DataBlob,
        reserved: *const core::ffi::c_void,
        prompt: *const core::ffi::c_void,
        flags: u32,
        out: *mut DataBlob,
    ) -> i32;
    fn CryptUnprotectData(
        data_in: *const DataBlob,
        description: *mut *mut u16,
        entropy: *mut DataBlob,
        reserved: *mut core::ffi::c_void,
        prompt: *mut core::ffi::c_void,
        flags: u32,
        out: *mut DataBlob,
    ) -> i32;
}

#[cfg(windows)]
#[link(name = "kernel32")]
unsafe extern "system" {
    fn LocalFree(mem: *mut core::ffi::c_void) -> *mut core::ffi::c_void;
}

#[cfg(windows)]
fn wide(s: &str) -> Vec<u16> {
    s.encode_utf16().chain(std::iter::once(0)).collect()
}

/// DPAPI 加密 (当前用户 + 固定熵)。
#[cfg(windows)]
fn protect(plain: &[u8]) -> std::io::Result<Vec<u8>> {
    let desc = wide("ZeroProxy credential");
    let in_blob = DataBlob {
        cb_data: plain.len() as u32,
        pb_data: plain.as_ptr() as *mut u8,
    };
    let ent_blob = DataBlob {
        cb_data: ENTROPY.len() as u32,
        pb_data: ENTROPY.as_ptr() as *mut u8,
    };
    let mut out_blob = DataBlob {
        cb_data: 0,
        pb_data: core::ptr::null_mut(),
    };
    let rc = unsafe {
        CryptProtectData(
            &in_blob,
            desc.as_ptr(),
            &ent_blob,
            core::ptr::null(),
            core::ptr::null(),
            CRYPTPROTECT_UI_FORBIDDEN,
            &mut out_blob,
        )
    };
    if rc == 0 {
        return Err(std::io::Error::other(
            "CryptProtectData failed (DPAPI encrypt)",
        ));
    }
    let out = unsafe {
        let slice = std::slice::from_raw_parts_mut(out_blob.pb_data, out_blob.cb_data as usize);
        let copied = slice.to_vec();
        zeroize_bytes(slice);
        copied
    };
    unsafe {
        LocalFree(out_blob.pb_data as *mut core::ffi::c_void);
    }
    Ok(out)
}

/// DPAPI 解密。失败 (换账户/密文损坏) → Err。
#[cfg(windows)]
fn decrypt(cipher: &[u8]) -> std::io::Result<Vec<u8>> {
    let in_blob = DataBlob {
        cb_data: cipher.len() as u32,
        pb_data: cipher.as_ptr() as *mut u8,
    };
    let mut ent_blob = DataBlob {
        cb_data: ENTROPY.len() as u32,
        pb_data: ENTROPY.as_ptr() as *mut u8,
    };
    let mut out_blob = DataBlob {
        cb_data: 0,
        pb_data: core::ptr::null_mut(),
    };
    let rc = unsafe {
        CryptUnprotectData(
            &in_blob,
            core::ptr::null_mut(),
            &mut ent_blob,
            core::ptr::null_mut(),
            core::ptr::null_mut(),
            CRYPTPROTECT_UI_FORBIDDEN,
            &mut out_blob,
        )
    };
    if rc == 0 {
        return Err(std::io::Error::other(
            "CryptUnprotectData failed (DPAPI decrypt)",
        ));
    }
    let out = unsafe {
        let slice = std::slice::from_raw_parts_mut(out_blob.pb_data, out_blob.cb_data as usize);
        let copied = slice.to_vec();
        zeroize_bytes(slice);
        copied
    };
    unsafe {
        LocalFree(out_blob.pb_data as *mut core::ffi::c_void);
    }
    Ok(out)
}

#[cfg(not(windows))]
fn protect(plain: &[u8]) -> std::io::Result<Vec<u8>> {
    Ok(plain.to_vec())
}

#[cfg(not(windows))]
fn decrypt(cipher: &[u8]) -> std::io::Result<Vec<u8>> {
    Ok(cipher.to_vec())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn sample() -> DeviceCredential {
        DeviceCredential {
            device_id: "dv0a1b2c3d".into(),
            secret: "s3cr3t".into(),
            panel_url: "https://panel.example.com".into(),
            domain: "panel.example.com".into(),
            device_name: "test-pc".into(),
            insecure_tls: false,
            config_rev: "initial".into(),
        }
    }

    /// 进程级环境变量互斥闸: 三个路径敏感测试共用 HOME/LOCALAPPDATA,
    /// 并行会互踩 (run 51815629324: Windows runner 上 store_lifecycle 首断言
    /// load().is_none() 失败 —— 并行测试先把凭据写进了共享目录)。
    static ENV_LOCK: std::sync::Mutex<()> = std::sync::Mutex::new(());

    /// HOME (macOS/Linux 路径) 与 LOCALAPPDATA (Windows 路径, app_dir() 里
    /// 优先于 HOME) 同时隔离进临时目录, 且经 ENV_LOCK 串行。
    /// run 51815629324 教训: 只 set HOME 在 Windows 上等于没隔离 —— runner
    /// 必带 LOCALAPPDATA, 三个测试共享 %LOCALAPPDATA%\ZeroProxy 并行互踩。
    fn with_temp_home<T>(f: impl FnOnce() -> T) -> T {
        let _gate = ENV_LOCK.lock().unwrap();
        let dir = tempfile::tempdir().unwrap();
        let prev_home = std::env::var("HOME").ok();
        let prev_local = std::env::var("LOCALAPPDATA").ok();
        std::env::set_var("HOME", dir.path());
        std::env::set_var("LOCALAPPDATA", dir.path().join("AppData"));
        let out = f();
        match prev_home {
            Some(v) => std::env::set_var("HOME", v),
            None => std::env::remove_var("HOME"),
        }
        match prev_local {
            Some(v) => std::env::set_var("LOCALAPPDATA", v),
            None => std::env::remove_var("LOCALAPPDATA"),
        }
        out
    }

    #[test]
    fn store_lifecycle() {
        with_temp_home(|| {
            // 空 → None
            assert!(load().unwrap().is_none());
            // 存 → 读回全等
            let cred = sample();
            save(&cred).unwrap();
            let loaded = load().unwrap().unwrap();
            assert_eq!(loaded, cred);
            // 覆盖写 (原子写语义: 失败不丢旧值)
            let cred2 = DeviceCredential {
                device_id: "dv9z8y7x6w".into(),
                ..sample()
            };
            save(&cred2).unwrap();
            assert_eq!(load().unwrap().unwrap().device_id, "dv9z8y7x6w");
            // 清除
            clear().unwrap();
            assert!(load().unwrap().is_none());
            // 清除幂等
            clear().unwrap();
            // 损坏 → Err (调用方按未配对降级 + 告警; 不假装是未配对)
            std::fs::write(credential_path(), b"{corrupt").unwrap();
            assert!(load().is_err());
        });
    }

    #[cfg(windows)]
    #[test]
    fn cipher_on_disk_is_not_plaintext_json() {
        with_temp_home(|| {
            save(&sample()).unwrap();
            let bytes = std::fs::read(credential_path()).unwrap();
            // DPAPI 密文不应以 '{' 开头 (明文 JSON 泄漏检查)
            assert_ne!(bytes.first(), Some(&b'{'));
            // 且包含 JSON 的关键片段被打乱 (secret 不直接可见)
            assert!(!bytes.windows(6).any(|w| w == b"s3cr3t"));
        });
    }

    #[cfg(windows)]
    #[test]
    fn legacy_json_migrates_to_dpapi() {
        with_temp_home(|| {
            // 手工放一个 W1-2 时期的明文 JSON
            std::fs::create_dir_all(app_dir()).unwrap();
            let json = serde_json::to_vec(&sample()).unwrap();
            std::fs::write(legacy_json_path(), &json).unwrap();
            let loaded = load().unwrap().unwrap();
            assert_eq!(loaded, sample());
            // 迁移后: .dat 存在, 旧 .json 已删
            assert!(credential_path().is_file());
            assert!(!legacy_json_path().exists());
            // 再读一次走 DPAPI 路径
            assert_eq!(load().unwrap().unwrap(), sample());
        });
    }
}