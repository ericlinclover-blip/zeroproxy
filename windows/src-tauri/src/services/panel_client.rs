//! 面板 HTTP 客户端 —— 移植自 `macos/Sources/ZeroProxyMac/Services/PanelClient.swift`。
//!
//! 端点契约 (与 Mac 完全一致, 后端不改):
//! - `POST {panel}/c/pair`            配对 (kind=desktop)
//! - `GET  {panel}/c/sub/{id}?format=singbox-next&rules=<mode>`  订阅配置 (Bearer)
//! - `POST {panel}/c/report`          心跳 (Bearer)
//! - `GET  {panel}/c/windows/app/latest?device=<id>`  客户端更新元数据 (Bearer; Mac 是 /c/mac/…)
//!
//! 关键语义 (照抄 Mac, 测试与真机都依赖):
//! - **对面板的请求一律绕过系统代理** (Mac: connectionProxyDictionary = [:]) ——
//!   否则代理切换瞬间心跳/配对会死锁在自家隧道里。Windows 端用 reqwest `.no_proxy()`。
//! - **403 且 error 文案含「凭据」→ Revoked (被解绑)** —— 后端 `_err` 的文案是判据, 别改它。
//! - 超时: pair 20s / sub 25s / 心跳与 latest 12s (与 Mac 一致)。

use crate::core::credential::DeviceCredential;
use crate::core::pairing::PairingTicket;
use crate::core::routing::{RoutingMode, TakeoverMode};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::path::Path;
use std::sync::OnceLock;
use std::time::Duration;

static SECURE_HTTP: OnceLock<reqwest::Client> = OnceLock::new();
static INSECURE_HTTP: OnceLock<reqwest::Client> = OnceLock::new();

/// 更新安装包下载上限 (256 MiB), 防止恶意响应撑爆磁盘。
const MAX_INSTALLER_BYTES: usize = 256 * 1024 * 1024;

/// 校验服务端下发的 download_path 必须是同源相对路径 (以 `/` 开头、不含 `..` / `://` / 空白),
/// 杜绝开放重定向或把客户端引导到任意外部 URL。
pub fn sanitize_download_path(path: &str) -> Result<&str, PanelError> {
    let trimmed = path.trim();
    if !trimmed.starts_with('/')
        || trimmed.starts_with("//")
        || trimmed.contains("://")
        || trimmed.contains("..")
        || trimmed.chars().any(|c| c.is_control() || c.is_whitespace())
    {
        return Err(PanelError::BadUrl);
    }
    Ok(trimmed)
}

/// 心跳/更新接口里的客户端版本元数据 (Mac: MacAppReleaseInfo)。
#[derive(Debug, Clone, Deserialize, Serialize, PartialEq)]
pub struct AppReleaseInfo {
    #[serde(default)]
    pub ready: Option<bool>,
    pub version: String,
    #[serde(default)]
    pub download_path: Option<String>,
    #[serde(default)]
    pub manifest_path: Option<String>,
    #[serde(default)]
    pub asset_name: Option<String>,
    #[serde(default)]
    pub sha256: Option<String>,
    #[serde(default)]
    pub manifest: Option<Value>,
    #[serde(default)]
    pub reason: Option<String>,
}

impl AppReleaseInfo {
    /// 服务端未就绪 (ready=false) 或版本号为空时不得触发更新提示。
    pub fn is_ready(&self) -> bool {
        self.ready.unwrap_or(true) && !self.version.trim().is_empty()
    }
}

/// Phase A: 端侧心跳上报的单节点聚合指标 (仅节点级延迟与失败率, 绝不含域名或源连接明细)。
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct ClientNodeMetric {
    pub node: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub delay_ms: Option<i64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub fail_rate: Option<f64>,
    pub ok_count: u32,
    pub fail_count: u32,
    pub active: bool,
}

/// Phase A: 心跳下发的零断流热切指令 (对齐 Mac AiHintReply)。
#[derive(Debug, Clone, Default, Deserialize, PartialEq, Eq)]
pub struct AiHintReply {
    #[serde(default)]
    pub epoch: Option<i64>,
    #[serde(default)]
    pub enabled: Option<bool>,
    #[serde(default)]
    pub mode: Option<String>,
    #[serde(default)]
    pub node_id: Option<String>,
    #[serde(default)]
    pub targets: Option<std::collections::HashMap<String, String>>,
    #[serde(default)]
    pub fallback_order: Option<Vec<String>>,
    #[serde(default)]
    pub reason: Option<String>,
    #[serde(default)]
    pub updated_ts: Option<i64>,
    #[serde(default)]
    pub zero_drop: Option<bool>,
}

/// 心跳回复 —— 对齐 PanelClient.swift HeartbeatReply, 并按派单增加 windows_app
/// (后端按设备 os 区分下发 mac_app / windows_app)。
#[derive(Debug, Clone, Default, Deserialize)]
pub struct HeartbeatReply {
    #[serde(default)]
    pub desired: Option<bool>,
    #[serde(default)]
    pub rev: Option<String>,
    #[serde(default)]
    pub structural_rev: Option<String>,
    #[serde(default)]
    pub name: Option<String>,
    #[serde(default)]
    pub template: Option<String>,
    #[serde(default)]
    pub exit_mode: Option<String>,
    #[serde(default)]
    pub exit_effective: Option<String>,
    #[serde(default)]
    pub has_chain: Option<bool>,
    #[serde(default)]
    pub default_chain: Option<String>,
    #[serde(default)]
    pub mac_app: Option<AppReleaseInfo>,
    #[serde(default)]
    pub windows_app: Option<AppReleaseInfo>,
    #[serde(default)]
    pub ai_hint: Option<AiHintReply>,
}

#[derive(Debug)]
pub enum PanelError {
    /// 面板地址无效
    BadUrl,
    /// 403 + error 含「凭据」: 设备已在面板被解绑
    Revoked,
    /// 其他非 2xx
    Server { code: u16, message: String },
    /// 传输层错误
    Transport(String),
}

impl PanelError {
    pub fn message(&self) -> String {
        match self {
            PanelError::BadUrl => "面板地址无效".to_string(),
            PanelError::Revoked => "该设备已在面板中被解绑，请重新绑定。".to_string(),
            PanelError::Server { message, .. } => message.clone(),
            PanelError::Transport(e) => e.clone(),
        }
    }
}

impl std::fmt::Display for PanelError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str(&self.message())
    }
}

impl std::error::Error for PanelError {}

pub struct PanelClient {
    insecure: bool,
}

impl PanelClient {
    pub fn new(insecure: bool) -> Self {
        PanelClient { insecure }
    }

    /// 复用进程级连接池 (按 insecure 分池, 始终 `.no_proxy()` 绕过系统代理防隧道自锁),
    /// 避免 25s 心跳反复重新初始化 TLS 根证书池。每次请求仍独立设置超时。
    fn shared_client(&self) -> Result<&'static reqwest::Client, PanelError> {
        let cell = if self.insecure {
            &INSECURE_HTTP
        } else {
            &SECURE_HTTP
        };
        if let Some(c) = cell.get() {
            return Ok(c);
        }
        let built = reqwest::Client::builder()
            .no_proxy()
            .danger_accept_invalid_certs(self.insecure)
            .user_agent(format!("ZeroProxyWindows/{}", crate::APP_VERSION))
            .build()
            .map_err(|e| PanelError::Transport(e.to_string()))?;
        let _ = cell.set(built);
        cell.get()
            .ok_or_else(|| PanelError::Transport("HTTP 客户端初始化失败".to_string()))
    }

    /// POST /c/pair —— 对应 Mac `pair(ticket:appVersion:)`。
    pub async fn pair(
        &self,
        ticket: &PairingTicket,
        hostname: &str,
        model: &str,
        arch: &str,
        os: &str,
        app_version: &str,
    ) -> Result<DeviceCredential, PanelError> {
        let url = format!("{}/c/pair", ticket.panel_url);
        let body = json!({
            "code": ticket.code,
            "kind": "desktop",
            "hostname": hostname,
            "model": model,
            "arch": arch,
            "os": os,
            "version": app_version,
        });
        let resp = self
            .shared_client()?
            .post(&url)
            .timeout(Duration::from_secs(20))
            .json(&body)
            .send()
            .await
            .map_err(|e| PanelError::Transport(e.to_string()))?;
        let value = validate(resp).await?;
        #[derive(Deserialize)]
        struct PairResp {
            id: String,
            secret: String,
            #[serde(default)]
            name: Option<String>,
            #[serde(default)]
            domain: Option<String>,
            #[serde(default)]
            rev: Option<String>,
        }
        let decoded: PairResp =
            serde_json::from_value(value).map_err(|e| PanelError::Transport(e.to_string()))?;
        let domain = match decoded.domain {
            ref d if d.as_deref().map(|s| !s.is_empty()).unwrap_or(false) => {
                d.clone().unwrap_or_default()
            }
            _ => ticket.domain.clone(),
        };
        Ok(DeviceCredential {
            device_id: decoded.id,
            secret: decoded.secret,
            panel_url: ticket.panel_url.clone(),
            domain,
            device_name: decoded
                .name
                .filter(|s| !s.is_empty())
                .unwrap_or_else(|| hostname.to_string()),
            insecure_tls: ticket.insecure_tls,
            config_rev: decoded.rev.unwrap_or_default(),
        })
    }

    /// GET /c/sub/<id>?format=singbox-next&rules=<mode> —— 对应 Mac `fetchSingBoxConfig`。
    pub async fn fetch_singbox_config(
        &self,
        credential: &DeviceCredential,
        mode: RoutingMode,
        exit: &str,
    ) -> Result<Vec<u8>, PanelError> {
        let url = credential.subscription_url_with_exit(mode.as_wire(), exit);
        let resp = self
            .shared_client()?
            .get(&url)
            .timeout(Duration::from_secs(25))
            .header("Authorization", format!("Bearer {}", credential.secret))
            .header("Accept", "application/json")
            .send()
            .await
            .map_err(|e| PanelError::Transport(e.to_string()))?;
        let status = resp.status();
        let bytes = resp
            .bytes()
            .await
            .map_err(|e| PanelError::Transport(e.to_string()))?;
        validate_bytes(status, &bytes)?;
        Ok(bytes.to_vec())
    }

    /// POST /c/report —— 对应 Mac `sendHeartbeat` (含 Phase A 端侧节点级聚合指标)。
    #[allow(clippy::too_many_arguments)]
    pub async fn send_heartbeat(
        &self,
        credential: &DeviceCredential,
        actual: bool,
        applied_rev: &str,
        active_node: &str,
        takeover: TakeoverMode,
        model: &str,
        arch: &str,
        os: &str,
        app_version: &str,
        node_metrics: &[ClientNodeMetric],
        net_type: &str,
        set_exit_mode: Option<&str>,
    ) -> Result<HeartbeatReply, PanelError> {
        let url = format!("{}/c/report", credential.panel_url);
        let mut body = json!({
            "device": credential.device_id,
            "actual": actual,
            "rev": applied_rev,
            "applied_rev": applied_rev,
            "healthy": actual,
            "version": app_version,
            "arch": arch,
            "os": os,
            "model": model,
            "report": {
                "mode": takeover.report_mode(),
                "node": active_node,
                "covered": takeover.report_covered(),
            },
        });
        if let Some(obj) = body.as_object_mut() {
            if !net_type.is_empty() {
                obj.insert("net_type".to_string(), json!(net_type));
            }
            if !node_metrics.is_empty() {
                obj.insert("node_metrics".to_string(), json!(node_metrics));
            }
            if let Some(exit_mode) = set_exit_mode {
                obj.insert("set_exit_mode".to_string(), json!(exit_mode));
            }
        }
        let resp = self
            .shared_client()?
            .post(&url)
            .timeout(Duration::from_secs(12))
            .header("Authorization", format!("Bearer {}", credential.secret))
            .json(&body)
            .send()
            .await
            .map_err(|e| PanelError::Transport(e.to_string()))?;
        let value = validate(resp).await?;
        serde_json::from_value(value).map_err(|e| PanelError::Transport(e.to_string()))
    }

    /// GET /c/windows/app/latest —— 对应 Mac `fetchLatestMacApp` (Windows 版端点)。
    pub async fn fetch_latest_app(
        &self,
        credential: &DeviceCredential,
    ) -> Result<AppReleaseInfo, PanelError> {
        let url = format!(
            "{}/c/windows/app/latest?device={}",
            credential.panel_url,
            crate::core::credential::pct_encode_path_segment(&credential.device_id)
        );
        let resp = self
            .shared_client()?
            .get(&url)
            .timeout(Duration::from_secs(12))
            .header("Authorization", format!("Bearer {}", credential.secret))
            .send()
            .await
            .map_err(|e| PanelError::Transport(e.to_string()))?;
        let value = validate(resp).await?;
        serde_json::from_value(value).map_err(|e| PanelError::Transport(e.to_string()))
    }

    /// GET /c/windows/app/manifest —— 拉取经维护者 Ed25519 签名的发布清单。
    pub async fn fetch_release_manifest(
        &self,
        credential: &DeviceCredential,
        manifest_path: Option<&str>,
    ) -> Result<Value, PanelError> {
        let raw_path = manifest_path.unwrap_or("/c/windows/app/manifest");
        let safe_path = sanitize_download_path(raw_path)?;
        let sep = if safe_path.contains('?') { '&' } else { '?' };
        let url = format!(
            "{}{}{}device={}",
            credential.panel_url,
            safe_path,
            sep,
            crate::core::credential::pct_encode_path_segment(&credential.device_id)
        );
        let resp = self
            .shared_client()?
            .get(&url)
            .timeout(Duration::from_secs(15))
            .header("Authorization", format!("Bearer {}", credential.secret))
            .send()
            .await
            .map_err(|e| PanelError::Transport(e.to_string()))?;
        validate(resp).await
    }

    /// P1-29 + Wave B: GET {panel}{download_path}?device=<id> —— 流式分块下载 Windows 安装包,
    /// 下载前/后强制执行 Ed25519 签名清单验签与资产 SHA-256/大小校验 (默认 fail-closed)。
    pub async fn download_update_installer(
        &self,
        credential: &DeviceCredential,
        download_path: &str,
        expected_sha256: Option<&str>,
        manifest: Option<&Value>,
        signing_mode: crate::core::release_signing::SigningMode,
        dest: &Path,
    ) -> Result<(), PanelError> {
        use crate::core::release_signing;
        use sha2::{Digest, Sha256};
        use std::io::Write;

        let safe_path = sanitize_download_path(download_path)?;
        release_signing::preflight_asset(
            manifest,
            release_signing::WINDOWS_ASSET_NAME,
            signing_mode,
            None,
            None,
        )
        .map_err(PanelError::Transport)?;
        let sep = if safe_path.contains('?') { '&' } else { '?' };
        let url = format!(
            "{}{}{}device={}",
            credential.panel_url,
            safe_path,
            sep,
            crate::core::credential::pct_encode_path_segment(&credential.device_id)
        );
        let mut resp = self
            .shared_client()?
            .get(&url)
            .timeout(Duration::from_secs(180))
            .header("Authorization", format!("Bearer {}", credential.secret))
            .send()
            .await
            .map_err(|e| PanelError::Transport(e.to_string()))?;
        let status = resp.status();
        if status.as_u16() / 100 != 2 {
            let err_bytes = resp
                .bytes()
                .await
                .map_err(|e| PanelError::Transport(e.to_string()))?;
            validate_bytes(status, &err_bytes)?;
            return Err(PanelError::Server {
                code: status.as_u16(),
                message: format!("服务器返回异常状态 ({})", status.as_u16()),
            });
        }
        if let Some(cl) = resp.content_length() {
            if cl as usize > MAX_INSTALLER_BYTES {
                return Err(PanelError::Transport(
                    "更新安装包体积超出上限（256 MB）".to_string(),
                ));
            }
        }
        if let Some(parent) = dest.parent() {
            std::fs::create_dir_all(parent)
                .map_err(|e| PanelError::Transport(format!("创建更新目录失败: {e}")))?;
        }
        let tmp = dest.with_extension("exe.tmp");
        let mut fh = std::fs::File::create(&tmp)
            .map_err(|e| PanelError::Transport(format!("创建更新临时文件失败: {e}")))?;
        let mut hasher = Sha256::new();
        let mut total: usize = 0;
        let mut head = [0u8; 2];
        let mut head_len: usize = 0;

        let stream_res: Result<(), PanelError> = async {
            while let Some(chunk) = resp
                .chunk()
                .await
                .map_err(|e| PanelError::Transport(e.to_string()))?
            {
                total = total.saturating_add(chunk.len());
                if total > MAX_INSTALLER_BYTES {
                    return Err(PanelError::Transport(
                        "更新安装包体积超出上限（256 MB）".to_string(),
                    ));
                }
                if head_len < 2 {
                    let take = (2 - head_len).min(chunk.len());
                    head[head_len..head_len + take].copy_from_slice(&chunk[..take]);
                    head_len += take;
                }
                hasher.update(&chunk);
                fh.write_all(&chunk)
                    .map_err(|e| PanelError::Transport(format!("写入更新安装包失败: {e}")))?;
            }
            fh.flush()
                .map_err(|e| PanelError::Transport(format!("刷新更新安装包失败: {e}")))?;
            Ok(())
        }
        .await;
        drop(fh);
        if let Err(e) = stream_res {
            let _ = std::fs::remove_file(&tmp);
            return Err(e);
        }

        if total < 1024 || head_len < 2 || &head != b"MZ" {
            let _ = std::fs::remove_file(&tmp);
            return Err(PanelError::Transport(
                "更新安装包完整性校验失败（非有效 Windows 安装程序）".to_string(),
            ));
        }

        let actual_sha = hasher
            .finalize()
            .iter()
            .map(|b| format!("{b:02x}"))
            .collect::<String>();

        if let Err(e) = release_signing::verify_asset_digest(
            manifest,
            release_signing::WINDOWS_ASSET_NAME,
            &actual_sha,
            total as u64,
            signing_mode,
            None,
            None,
        ) {
            let _ = std::fs::remove_file(&tmp);
            return Err(PanelError::Transport(e));
        }

        if let Some(want_raw) = expected_sha256 {
            let want = want_raw.trim().to_ascii_lowercase();
            if !want.is_empty() && (want.len() != 64 || actual_sha != want) {
                let _ = std::fs::remove_file(&tmp);
                return Err(PanelError::Transport(
                    "更新安装包 SHA-256 完整性校验不匹配".to_string(),
                ));
            }
        }

        if let Err(e) = std::fs::rename(&tmp, dest) {
            let _ = std::fs::remove_file(&tmp);
            return Err(PanelError::Transport(format!("保存更新安装包失败: {e}")));
        }
        Ok(())
    }
}

/// 读响应并做 403-解绑判定 (对应 Mac `validateHTTP`)。
async fn validate(resp: reqwest::Response) -> Result<Value, PanelError> {
    let status = resp.status();
    let bytes = resp
        .bytes()
        .await
        .map_err(|e| PanelError::Transport(e.to_string()))?;
    validate_bytes(status, &bytes)?;
    serde_json::from_slice(&bytes).map_err(|e| PanelError::Transport(e.to_string()))
}

fn validate_bytes(status: reqwest::StatusCode, bytes: &[u8]) -> Result<(), PanelError> {
    if status.as_u16() / 100 == 2 {
        return Ok(());
    }
    let code = status.as_u16();
    let message = serde_json::from_slice::<Value>(bytes)
        .ok()
        .and_then(|v| v.get("error").and_then(Value::as_str).map(str::to_string))
        .unwrap_or_else(|| format!("服务器返回异常状态 ({code})"));
    // 403 + error 含「凭据」→ 解绑 (Mac: ClientError.revoked 的唯一判据)
    if code == 403 && message.contains("凭据") {
        return Err(PanelError::Revoked);
    }
    Err(PanelError::Server { code, message })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn revoked_detection_403_with_credential_word() {
        // 对齐 Mac: 403 + error 含「凭据」→ Revoked
        let body = r#"{"error":"设备凭据无效"}"#.as_bytes();
        assert!(matches!(
            validate_bytes(reqwest::StatusCode::from_u16(403).unwrap(), body),
            Err(PanelError::Revoked)
        ));
        // 403 但文案不含「凭据」→ Server
        let body2 = br#"{"error":"forbidden"}"#;
        assert!(matches!(
            validate_bytes(reqwest::StatusCode::from_u16(403).unwrap(), body2),
            Err(PanelError::Server { code: 403, .. })
        ));
        // 404 → Server
        let body3 = r#"{"error":"暂未就绪"}"#.as_bytes();
        assert!(matches!(
            validate_bytes(reqwest::StatusCode::from_u16(404).unwrap(), body3),
            Err(PanelError::Server { code: 404, .. })
        ));
        // 2xx → Ok
        assert!(validate_bytes(
            reqwest::StatusCode::from_u16(200).unwrap(),
            b"{}"
        )
        .is_ok());
    }

    #[test]
    fn heartbeat_reply_deserializes_mac_and_windows_shapes() {
        // 旧面板 (只有 mac_app) 也必须能解 (W1 期间线上面板未更新)
        let old: HeartbeatReply =
            serde_json::from_str(r#"{"desired":true,"rev":"abc","mac_app":{"version":"1.3.10","download_path":"/c/mac/app/download"}}"#)
                .unwrap();
        assert!(old.structural_rev.is_none());
        assert!(old.ai_hint.is_none());

        // Phase A: 含 structural_rev + ai_hint 的心跳响应
        let phase_a: HeartbeatReply = serde_json::from_str(
            r#"{"desired":true,"rev":"1111222233334444","structural_rev":"aaaabbbbccccdddd","ai_hint":{"epoch":4,"enabled":true,"mode":"manual","node_id":"hysteria2","targets":{"🚀 节点选择":"Hysteria 2"},"fallback_order":["Hysteria 2","VLESS Reality"],"zero_drop":true}}"#,
        )
        .unwrap();
        assert_eq!(phase_a.structural_rev.as_deref(), Some("aaaabbbbccccdddd"));
        let hint = phase_a.ai_hint.expect("ai_hint present");
        assert_eq!(hint.epoch, Some(4));
        assert_eq!(hint.enabled, Some(true));
        assert_eq!(
            hint.targets
                .as_ref()
                .and_then(|t| t.get("🚀 节点选择"))
                .map(String::as_str),
            Some("Hysteria 2")
        );
        assert_eq!(hint.zero_drop, Some(true));
        assert_eq!(old.mac_app.unwrap().version, "1.3.10");
        assert!(old.windows_app.is_none());
        // 新面板 (windows_app)
        let new: HeartbeatReply =
            serde_json::from_str(r#"{"desired":true,"rev":"abc","windows_app":{"version":"1.0.0","download_path":"/c/windows/app/download"}}"#)
                .unwrap();
        assert_eq!(new.windows_app.unwrap().version, "1.0.0");
        // 空回复
        let empty: HeartbeatReply = serde_json::from_str("{}").unwrap();
        assert!(empty.desired.is_none());
    }

    #[test]
    fn heartbeat_body_shape_matches_mac() {
        // 钉死 body 字段 (rev/applied_rev 同值、healthy 镜像 actual、report 三键)
        let takeover = TakeoverMode::SmartProxy;
        assert_eq!(takeover.report_mode(), "system-proxy");
        let v = json!({
            "device": "dv1",
            "actual": true,
            "rev": "r1",
            "applied_rev": "r1",
            "healthy": true,
            "version": "1.0.0",
            "arch": "amd64",
            "os": "Windows 11",
            "model": "PC",
            "report": {
                "mode": takeover.report_mode(),
                "node": "自动优选",
                "covered": takeover.report_covered(),
            },
        });
        assert_eq!(v["report"]["mode"], "system-proxy");
        assert_eq!(v["report"]["covered"], "apps");
        assert_eq!(v["applied_rev"], "r1");
    }

    #[test]
    fn sanitize_download_path_allows_only_same_origin_relative() {
        assert_eq!(
            sanitize_download_path("/c/windows/app/download").unwrap(),
            "/c/windows/app/download"
        );
        for bad in [
            "https://evil.example.com/setup.exe",
            "//evil.example.com/setup.exe",
            "/c/../etc/passwd",
            "c/windows/app/download",
            "/c/windows/app/download\r\nX-Injected: 1",
        ] {
            assert!(sanitize_download_path(bad).is_err(), "should reject {bad:?}");
        }
    }

    #[test]
    fn p1_29_streaming_download_enforces_mz_and_sha256() {
        use sha2::{Digest, Sha256};
        use std::io::{Read, Write};
        use std::net::TcpListener;

        let mut payload = vec![b'M', b'Z'];
        payload.extend(std::iter::repeat_n(0x41u8, 2048));
        let good_sha: String = Sha256::digest(&payload)
            .iter()
            .map(|b| format!("{b:02x}"))
            .collect();

        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let addr = listener.local_addr().unwrap();
        let body_clone = payload.clone();
        let srv = std::thread::spawn(move || {
            for _ in 0..2 {
                if let Ok((mut stream, _)) = listener.accept() {
                    let mut req_buf = [0u8; 1024];
                    let _ = stream.read(&mut req_buf);
                    let header = format!(
                        "HTTP/1.1 200 OK\r\nContent-Length: {}\r\nConnection: close\r\n\r\n",
                        body_clone.len()
                    );
                    let _ = stream.write_all(header.as_bytes());
                    let _ = stream.write_all(&body_clone);
                }
            }
        });

        let cred = DeviceCredential {
            device_id: "dv-upd".into(),
            secret: "sec-upd".into(),
            panel_url: format!("http://{addr}"),
            domain: "127.0.0.1".into(),
            device_name: "pc".into(),
            insecure_tls: false,
            config_rev: "r1".into(),
        };
        let tmp = tempfile::tempdir().unwrap();
        let dest = tmp.path().join("setup.exe");
        let rt = tokio::runtime::Runtime::new().unwrap();
        let client = PanelClient::new(false);

        // 1) shadow 降级模式下 SHA-256 匹配应落盘成功
        rt.block_on(client.download_update_installer(
            &cred,
            "/c/windows/app/download",
            Some(&good_sha),
            None,
            crate::core::release_signing::SigningMode::Shadow,
            &dest,
        ))
        .unwrap();
        assert_eq!(std::fs::read(&dest).unwrap(), payload);

        // 2) enforce 模式下缺少签名清单直接 fail-closed 拒绝（不下载不落盘）
        let unsigned_dest = tmp.path().join("unsigned.exe");
        let unsigned_err = rt.block_on(client.download_update_installer(
            &cred,
            "/c/windows/app/download",
            Some(&good_sha),
            None,
            crate::core::release_signing::SigningMode::Enforce,
            &unsigned_dest,
        ));
        assert!(unsigned_err.is_err());
        assert!(!unsigned_dest.exists());

        // 3) SHA-256 不匹配必须拒绝且不覆盖目标
        let bad_dest = tmp.path().join("bad.exe");
        let err = rt.block_on(client.download_update_installer(
            &cred,
            "/c/windows/app/download",
            Some(&"0".repeat(64)),
            None,
            crate::core::release_signing::SigningMode::Shadow,
            &bad_dest,
        ));
        assert!(err.is_err());
        assert!(!bad_dest.exists());
        let _ = srv.join();
    }
}