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
    pub fn subscription_url(&self, rules: &str) -> String {
        format!(
            "{}/c/sub/{}?format=singbox-next&rules={}",
            self.panel_url, self.device_id, rules
        )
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
        // 后端生成 "dv"+hex8 —— 拼进 /c/sub/<id> 路径不需要转义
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
    }
}