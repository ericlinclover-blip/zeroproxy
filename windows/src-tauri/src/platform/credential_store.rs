//! credential_store —— 设备凭据的本机存储。
//!
//! **W1-3 将接 DPAPI** (CryptProtectData, 当前用户, 对应 Mac 钥匙串);
//! 本提交先用 JSON 文件占位, 让配对入口先行落地。存储位置与 Mac 对齐:
//! - Windows: `%LOCALAPPDATA%\ZeroProxy\credential.json` (per-user, W1-3 收紧 ACL)
//! - 开发机 (macOS/Linux): `~/.local/share/ZeroProxy/credential.json`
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

pub fn credential_path() -> PathBuf {
    app_dir().join("credential.json")
}

/// 保存凭据 (原子写: 先 tmp 后 rename, 写失败不动旧文件)。
pub fn save(credential: &DeviceCredential) -> std::io::Result<()> {
    let dir = app_dir();
    std::fs::create_dir_all(&dir)?;
    let path = credential_path();
    let tmp = path.with_extension("json.tmp");
    let json = serde_json::to_vec_pretty(credential)
        .map_err(|e| std::io::Error::new(std::io::ErrorKind::Other, e))?;
    std::fs::write(&tmp, &json)?;
    std::fs::rename(&tmp, &path)?;
    Ok(())
}

/// 读取凭据; 文件不存在 → Ok(None); 内容损坏 → Ok(None) (按未配对处理, 如实降级)。
pub fn load() -> std::io::Result<Option<DeviceCredential>> {
    let path = credential_path();
    if !path.is_file() {
        return Ok(None);
    }
    let bytes = std::fs::read(&path)?;
    match serde_json::from_slice::<DeviceCredential>(&bytes) {
        Ok(cred) => Ok(Some(cred)),
        Err(_) => Ok(None),
    }
}

/// 清除凭据 (解绑/被解绑时)。文件不存在也算成功。
pub fn clear() -> std::io::Result<()> {
    match std::fs::remove_file(credential_path()) {
        Ok(()) => Ok(()),
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(()),
        Err(e) => Err(e),
    }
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

    /// 用临时目录劫持 app_dir: 测试里直接操作 credential_path 的兄弟路径。
    /// (app_dir 依赖环境变量, 这里通过 HOME 覆盖实现隔离。
    ///  HOME 是进程级环境变量, 三个场景合并为一个测试串行跑, 避免并行互踩。)
    fn with_temp_home<T>(f: impl FnOnce() -> T) -> T {
        let dir = tempfile::tempdir().unwrap();
        let prev = std::env::var("HOME").ok();
        std::env::set_var("HOME", dir.path());
        let out = f();
        match prev {
            Some(v) => std::env::set_var("HOME", v),
            None => std::env::remove_var("HOME"),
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
            // 覆盖写 (对齐 Mac: 更新失败不丢旧值的原子写语义)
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
            // 损坏文件 → 按未配对降级
            std::fs::create_dir_all(app_dir()).unwrap();
            std::fs::write(credential_path(), b"{corrupt").unwrap();
            assert!(load().unwrap().is_none());
        });
    }
}