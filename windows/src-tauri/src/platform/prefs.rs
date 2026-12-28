//! prefs —— 用户偏好持久化 (主题 / 语言 / 分流策略 / 接管模式), 对齐 Mac UserDefaults。
//!
//! 落盘 `%LOCALAPPDATA%\ZeroProxy\prefs.json` (开发机回落 ~/.local/share)。
//! 原子写 (tmp + rename, 与凭据存储同姿态); 读失败一律回落默认 (dark/zh/smart/smartProxy)。

use serde::{Deserialize, Serialize};
use std::path::{Path, PathBuf};

use super::credential_store::app_dir;

fn default_theme() -> String {
    "dark".to_string()
}

fn default_lang() -> String {
    "zh".to_string()
}

fn default_routing() -> String {
    "smart".to_string()
}

fn default_takeover() -> String {
    "smartProxy".to_string()
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct Prefs {
    /// "dark" | "light"
    #[serde(default = "default_theme")]
    pub theme: String,
    /// "zh" | "en"
    #[serde(default = "default_lang")]
    pub lang: String,
    /// "smart" | "precision" | "global"
    #[serde(default = "default_routing")]
    pub routing_mode: String,
    /// "" | "entry" | "smart" | "landing"
    #[serde(default)]
    pub exit_mode: String,
    /// "smartProxy" | "enhancedTun"
    #[serde(default = "default_takeover")]
    pub takeover_mode: String,
}

impl Default for Prefs {
    fn default() -> Self {
        Self {
            theme: default_theme(),
            lang: default_lang(),
            routing_mode: default_routing(),
            exit_mode: String::new(),
            takeover_mode: default_takeover(),
        }
    }
}

pub fn prefs_path() -> PathBuf {
    app_dir().join("prefs.json")
}

/// 纯逻辑: 从指定路径读偏好; 文件缺失/损坏一律回落默认值 (界面不能因坏文件起不来)。
pub fn load_from(path: &Path) -> Prefs {
    let Ok(text) = std::fs::read_to_string(path) else {
        return Prefs::default();
    };
    serde_json::from_str(&text).unwrap_or_default()
}

/// 纯逻辑: 原子写 (tmp + rename) 到指定路径。
pub fn save_to(path: &Path, prefs: &Prefs) -> std::io::Result<()> {
    if let Some(parent) = path.parent() {
        std::fs::create_dir_all(parent)?;
    }
    let tmp = path.with_extension("json.tmp");
    if let Err(e) = std::fs::write(&tmp, serde_json::to_string_pretty(prefs)?) {
        let _ = std::fs::remove_file(&tmp);
        return Err(e);
    }
    if let Err(e) = std::fs::rename(&tmp, path) {
        let _ = std::fs::remove_file(&tmp);
        return Err(e);
    }
    Ok(())
}

/// 读偏好; 文件缺失/损坏一律回落默认值。
pub fn load() -> Prefs {
    load_from(&prefs_path())
}

/// 写偏好; 失败只报 Err 由调用方记日志 (偏好丢了下次再存)。
pub fn save(prefs: &Prefs) -> std::io::Result<()> {
    save_to(&prefs_path(), prefs)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn default_is_dark_zh_smart_proxy() {
        let p = Prefs::default();
        assert_eq!(p.theme, "dark");
        assert_eq!(p.lang, "zh");
        assert_eq!(p.routing_mode, "smart");
        assert_eq!(p.takeover_mode, "smartProxy");
    }

    #[test]
    fn roundtrip_legacy_compat_and_corrupt_fallback_on_injected_path() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("nested").join("prefs.json");

        // 缺失 → 默认
        assert_eq!(load_from(&path), Prefs::default());

        // 旧版只有 theme/lang 的 JSON 向前兼容
        std::fs::create_dir_all(path.parent().unwrap()).unwrap();
        std::fs::write(&path, r#"{"theme":"light","lang":"en"}"#).unwrap();
        let legacy = load_from(&path);
        assert_eq!(legacy.theme, "light");
        assert_eq!(legacy.lang, "en");
        assert_eq!(legacy.routing_mode, "smart");
        assert_eq!(legacy.takeover_mode, "smartProxy");

        // 写读回环
        let wanted = Prefs {
            theme: "light".to_string(),
            lang: "en".to_string(),
            routing_mode: "precision".to_string(),
            exit_mode: "entry".to_string(),
            takeover_mode: "enhancedTun".to_string(),
        };
        save_to(&path, &wanted).expect("save");
        assert_eq!(load_from(&path), wanted);

        // 损坏文件 → 默认 (不 panic)
        std::fs::write(&path, "{ not json").expect("write");
        assert_eq!(load_from(&path), Prefs::default());

        // 原子写不留 tmp 残骸
        save_to(&path, &Prefs::default()).expect("save2");
        assert!(!path.with_extension("json.tmp").exists());
    }
}