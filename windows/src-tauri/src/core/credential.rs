//! DeviceCredential —— 移植自 AppModels.swift L104-112。
//!
//! **JSON 键名契约钉死为 Swift Codable 的 camelCase** (与 Mac 钥匙串/配置缓存同构,
//! 方便跨平台对照排障): deviceId / secret / panelURL / domain / deviceName /
//! insecureTLS / configRev。snake_case 必须解码失败 (测试钉住)。

use serde::{Deserialize, Serialize};

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct DeviceCredential {
    #[serde(rename = "deviceId")]
    pub device_id: String,
    pub secret: String,
    #[serde(rename = "panelURL")]
    pub panel_url: String,
    pub domain: String,
    #[serde(rename = "deviceName")]
    pub device_name: String,
    #[serde(rename = "insecureTLS")]
    pub insecure_tls: bool,
    #[serde(rename = "configRev")]
    pub config_rev: String,
}

impl DeviceCredential {
    /// 订阅地址 (与 Mac PanelClient.fetchSingBoxConfig 同构)。
    /// 审查 NIT-6: deviceId 拼进路径段做百分号转义 —— 当前后端生成 "dv"+hex8
    /// 全安全字符 (行为不变, 测试钉住), 但未来字符集若引入 `&`/`=`/`?`/`#`
    /// 也不会破坏查询串。
    pub fn subscription_url(&self, rules: &str) -> String {
        self.subscription_url_with_exit(rules, "")
    }

    /// 跟随面板时 `exit` 为空, 不附加查询参数, 旧 URL 契约保持不变。
    pub fn subscription_url_with_exit(&self, rules: &str, exit: &str) -> String {
        let mut url = format!(
            "{}/c/sub/{}?format=singbox-next&rules={}",
            self.panel_url,
            pct_encode_path_segment(&self.device_id),
            rules
        );
        if matches!(exit, "entry" | "smart" | "landing") {
            url.push_str("&exit=");
            url.push_str(exit);
        }
        url
    }

    /// 面板主机名 (对齐 Mac `URL(string: cred.panelURL)?.host ?? cred.domain`):
    /// 直连规则与系统代理 bypass 都用它 —— 心跳/热更新永不进隧道自环。
    pub fn panel_host(&self) -> String {
        host_of_url(&self.panel_url).unwrap_or_else(|| self.domain.clone())
    }
}

/// 百分号转义 URL 路径段 (RFC 3986 unreserved 之外全转)。
/// 审查 NIT-6: 无 url crate 依赖的最小实现 —— 只放行 ALPHA/DIGIT/-._~ ,
/// 其余逐字节 %XX (大写十六进制)。
pub fn pct_encode_path_segment(s: &str) -> String {
    let mut out = String::with_capacity(s.len());
    for b in s.bytes() {
        match b {
            b'A'..=b'Z' | b'a'..=b'z' | b'0'..=b'9' | b'-' | b'.' | b'_' | b'~' => {
                out.push(b as char)
            }
            _ => out.push_str(&format!("%{b:02X}")),
        }
    }
    out
}

/// 从 URL 提取主机名 (无 url crate 依赖的手写解析, 覆盖本项目的 URL 形态):
/// - `https://panel.example.com` → `panel.example.com`
/// - `https://panel.example.com:8443/path` → `panel.example.com` (剥端口/路径)
/// - `http://user:pw@host.com` → `host.com` (剥 userinfo)
/// - `https://[2001:db8::1]:8443` → `2001:db8::1` (IPv6 字面量剥括号)
/// - 无 scheme / 空主机 → None
pub fn host_of_url(url: &str) -> Option<String> {
    let (_, rest) = url.split_once("://")?;
    let authority = rest.split(['/', '?', '#']).next().unwrap_or("");
    let authority = match authority.rfind('@') {
        Some(i) => &authority[i + 1..],
        None => authority,
    };
    // IPv6 字面量: [....] 内为主机
    if let Some(close) = authority.find(']') {
        let inner = authority.get(..close)?.trim_start_matches('[');
        return if inner.is_empty() { None } else { Some(inner.to_string()) };
    }
    let host = match authority.rfind(':') {
        Some(i) => &authority[..i],
        None => authority,
    };
    if host.is_empty() {
        None
    } else {
        Some(host.to_string())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// 字面 JSON 钉死键名契约 (对齐 AppModelsTests.DeviceCredentialCodableTests)。
    #[test]
    fn credential_camel_case_contract() {
        let json = r#"{
            "deviceId": "dv1a2b3c4d",
            "secret": "s3cr3t",
            "panelURL": "https://panel.example.com",
            "domain": "panel.example.com",
            "deviceName": "test-pc",
            "insecureTLS": false,
            "configRev": "initial"
        }"#;
        let cred: DeviceCredential = serde_json::from_str(json).unwrap();
        assert_eq!(cred.device_id, "dv1a2b3c4d");
        assert_eq!(cred.config_rev, "initial");
        let round = serde_json::to_string(&cred).unwrap();
        assert!(round.contains("\"deviceId\""));
        assert!(round.contains("\"panelURL\""));
        assert!(round.contains("\"insecureTLS\""));
        assert!(round.contains("\"configRev\""));
    }

    #[test]
    fn snake_case_must_fail_to_decode() {
        let json = r#"{
            "device_id": "dv1",
            "secret": "s",
            "panel_url": "https://p.example.com",
            "domain": "p.example.com",
            "device_name": "n",
            "insecure_tls": false,
            "config_rev": "r"
        }"#;
        assert!(serde_json::from_str::<DeviceCredential>(json).is_err());
    }

    #[test]
    fn device_id_is_url_safe_for_sub_path() {
        // 后端生成 "dv"+hex8 —— 全 unreserved 字符, 转义后不变 (测试钉住现形态)
        let cred = DeviceCredential {
            device_id: "dv0a1b2c3d".into(),
            secret: "x".into(),
            panel_url: "https://p.example.com".into(),
            domain: "p.example.com".into(),
            device_name: "n".into(),
            insecure_tls: false,
            config_rev: "initial".into(),
        };
        let url = cred.subscription_url("smart");
        assert_eq!(
            url,
            "https://p.example.com/c/sub/dv0a1b2c3d?format=singbox-next&rules=smart"
        );
        assert_eq!(
            cred.subscription_url_with_exit("smart", "entry"),
            "https://p.example.com/c/sub/dv0a1b2c3d?format=singbox-next&rules=smart&exit=entry"
        );
        assert_eq!(
            cred.subscription_url_with_exit("smart", "follow"),
            "https://p.example.com/c/sub/dv0a1b2c3d?format=singbox-next&rules=smart"
        );
    }

    /// 审查 NIT-6: 未来字符集引入查询串危险字符时, 路径段转义兜底。
    #[test]
    fn pct_encode_protects_path_segment() {
        assert_eq!(pct_encode_path_segment("dv0a1b2c3d"), "dv0a1b2c3d");
        assert_eq!(pct_encode_path_segment("a b&c=d?e#f"), "a%20b%26c%3Dd%3Fe%23f");
        assert_eq!(pct_encode_path_segment("-._~"), "-._~"); // unreserved 直通
        assert_eq!(pct_encode_path_segment(""), "");
        assert_eq!(pct_encode_path_segment("é"), "%C3%A9"); // UTF-8 逐字节
    }

    #[test]
    fn host_of_url_shapes() {
        assert_eq!(host_of_url("https://panel.example.com").as_deref(), Some("panel.example.com"));
        assert_eq!(host_of_url("https://panel.example.com:8443").as_deref(), Some("panel.example.com"));
        assert_eq!(host_of_url("http://panel.example.com/path?q=1#f").as_deref(), Some("panel.example.com"));
        assert_eq!(host_of_url("https://user:pw@host.com").as_deref(), Some("host.com"));
        assert_eq!(host_of_url("https://[2001:db8::1]:8443").as_deref(), Some("2001:db8::1"));
        assert_eq!(host_of_url("http://127.0.0.1:2080").as_deref(), Some("127.0.0.1"));
        assert_eq!(host_of_url("not-a-url"), None);
        assert_eq!(host_of_url("https://"), None);
        assert_eq!(host_of_url("https://:8443"), None);
    }

    #[test]
    fn panel_host_falls_back_to_domain() {
        let mut cred = DeviceCredential {
            device_id: "dv".into(),
            secret: "s".into(),
            panel_url: "https://p.example.com".into(),
            domain: "p.example.com".into(),
            device_name: "n".into(),
            insecure_tls: false,
            config_rev: "initial".into(),
        };
        assert_eq!(cred.panel_host(), "p.example.com");
        // 非法 panelURL → 回落 domain
        cred.panel_url = "garbage".into();
        cred.domain = "fallback.example.com".into();
        assert_eq!(cred.panel_host(), "fallback.example.com");
    }
}