//! PairingTicket —— 移植自 `macos/Sources/ZeroProxyMac/Models/AppModels.swift` (L136-256)。
//!
//! 三种解析入口 (与 Mac 完全一致):
//! 1. `zeroproxy://pair?panel=…&code=…&insecure=0|1` 深链
//! 2. `ZPM1~<base64url payload>~<sha256 前缀校验和>` 配对码粘贴
//! 3. `.zpconnect` / 内联 JSON 配置档 (`{panel, code, …, expires_at}`)
//!
//! 逐条钉死的契约 (照抄 Mac 行为, 测试见文件尾):
//! - ZPM1 校验和 = SHA256(payload 原始字节) 小写 hex 的**前缀匹配** (不是全等);
//! - base64url 手动映射 (`-`→`+`, `_`→`/`) 并按 %4 补 `=`;
//! - 校验和通过但 payload JSON 坏 → 归入 InvalidChecksum (重新复制即恢复);
//! - `.zpconnect` 的 `expires_at` 只在 >0 时生效; `format` 字段读了但不校验;
//! - 深链 `insecure` 只认解码后的字符串 `"1"`;
//! - `normalize_base_url`: trim + 去掉**所有**结尾 `/`。

use base64::Engine;
use serde::Deserialize;
use sha2::{Digest, Sha256};
use std::time::{SystemTime, UNIX_EPOCH};

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct PairingTicket {
    pub panel_url: String,
    pub code: String,
    pub insecure_tls: bool,
    pub domain: String,
}

/// 解析失败 —— 与 Mac `PairingTicket.ParseError` 三态一一对应。
/// 用户文案由 UI 层 i18n 映射 (zh 缺省文案见 `default_message`, 与 Mac errorDescription 一致)。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum PairError {
    Unrecognized,
    InvalidChecksum,
    Expired,
}

impl PairError {
    /// 与 Mac AppModels.swift L147-156 的中文文案一致 (UI 未加载时的兜底)。
    pub fn default_message(&self) -> &'static str {
        self.localized_message("zh")
    }

    /// 按语言返回可读提示文案 (zh / en)。
    pub fn localized_message(&self, lang: &str) -> &'static str {
        if lang == "en" {
            match self {
                PairError::Unrecognized => {
                    "Unrecognized pairing ticket. Click Connect in your ZeroProxy panel (Devices → Desktop) or copy the pairing code."
                }
                PairError::InvalidChecksum => {
                    "Pairing code checksum failed (may be incomplete). Please copy the full code again."
                }
                PairError::Expired => {
                    "This pairing profile has expired. Generate a fresh one in your ZeroProxy panel."
                }
            }
        } else {
            match self {
                PairError::Unrecognized => {
                    "无法识别的配对信息，请在 ZeroProxy 面板「设备 → 电脑」点击一键连接或复制配对码。"
                }
                PairError::InvalidChecksum => {
                    "配对码校验未通过（可能复制不完整），请重新复制完整配对码。"
                }
                PairError::Expired => {
                    "这份配对文件已过期，请在面板重新点击「一键连接」。"
                }
            }
        }
    }
}

impl std::fmt::Display for PairError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str(self.default_message())
    }
}

impl std::error::Error for PairError {}

impl PairingTicket {
    /// 对应 Mac `parse(text:)` —— 粘贴板/深链/内联 JSON 的统一入口。
    pub fn parse_text(text: &str, now: SystemTime) -> Result<Self, PairError> {
        let trimmed = text.trim();
        if trimmed.is_empty() {
            return Err(PairError::Unrecognized);
        }
        if trimmed.to_lowercase().starts_with("zeroproxy://") {
            return Self::parse_url(trimmed, now);
        }
        if trimmed.starts_with('{') {
            return Self::parse_profile_json(trimmed.as_bytes(), now);
        }
        Self::parse_zpm1(trimmed)
    }

    /// 对应 Mac `parse(url:)` 的深链分支 (scheme 必须 zeroproxy, 大小写不敏感)。
    pub fn parse_url(url: &str, _now: SystemTime) -> Result<Self, PairError> {
        let trimmed = url.trim().trim_matches('"').trim_matches('\'').trim();
        let Some((scheme, rest)) = trimmed.split_once("://") else {
            return Err(PairError::Unrecognized);
        };
        if !scheme.eq_ignore_ascii_case("zeroproxy") {
            return Err(PairError::Unrecognized);
        }
        // 只要 query 部分 (与 Swift URLComponents.queryItems 对齐: 取第一个同名参数;
        // 同时兼容 zeroproxy://pair?... 与 zeroproxy://pair/?...)
        let Some(query) = rest.split(['?', '#']).nth(1) else {
            return Err(PairError::Unrecognized);
        };
        let mut panel = String::new();
        let mut code = String::new();
        let mut insecure: Option<bool> = None;
        for pair in query.split('&') {
            if pair.is_empty() {
                continue;
            }
            let (name, value) = pair.split_once('=').unwrap_or((pair, ""));
            let name = percent_decode(name.trim());
            let value = percent_decode(value.trim());
            match name.as_str() {
                "panel" if panel.is_empty() => panel = value.trim().to_string(),
                "code" if code.is_empty() => code = value.trim().to_string(),
                // P1-31: 同名 insecure 参数只认首个, 防止 ?insecure=0&insecure=1 降级 TLS。
                "insecure" if insecure.is_none() => insecure = Some(value == "1"),
                _ => {}
            }
        }
        if panel.is_empty() || code.is_empty() || !is_safe_panel_url(&panel) {
            return Err(PairError::Unrecognized);
        }
        let domain = extract_host(&panel).ok_or(PairError::Unrecognized)?;
        Ok(PairingTicket {
            panel_url: normalize_base_url(&panel),
            code,
            insecure_tls: insecure.unwrap_or(false),
            domain,
        })
    }

    /// 对应 Mac `parseProfileJSON` (.zpconnect 文件内容或内联 JSON)。
    pub fn parse_profile_json(data: &[u8], now: SystemTime) -> Result<Self, PairError> {
        #[derive(Deserialize)]
        struct ProfileFile {
            #[allow(dead_code)]
            format: Option<String>,
            panel: String,
            domain: Option<String>,
            code: String,
            insecure: Option<bool>,
            expires_at: Option<i64>,
        }
        // 与 Swift 一致: 解码失败 / panel 或 code 为空 → Unrecognized
        let file: ProfileFile = serde_json::from_slice(data).map_err(|_| PairError::Unrecognized)?;
        if file.panel.trim().is_empty()
            || file.code.trim().is_empty()
            || !is_safe_panel_url(&file.panel)
        {
            return Err(PairError::Unrecognized);
        }
        if let Some(exp) = file.expires_at {
            if exp > 0 {
                let now_secs = now
                    .duration_since(UNIX_EPOCH)
                    .map(|d| d.as_secs() as i64)
                    .unwrap_or(0);
                if now_secs > exp {
                    return Err(PairError::Expired);
                }
            }
        }
        let domain = file
            .domain
            .as_deref()
            .filter(|s| !s.is_empty())
            .map(str::to_string)
            .or_else(|| extract_host(&file.panel))
            .ok_or(PairError::Unrecognized)?;
        Ok(PairingTicket {
            panel_url: normalize_base_url(&file.panel),
            code: file.code.trim().to_string(),
            insecure_tls: file.insecure.unwrap_or(false),
            domain,
        })
    }

    /// 对应 Mac `parse(text:)` 的 ZPM1 分支。
    fn parse_zpm1(trimmed: &str) -> Result<Self, PairError> {
        let parts: Vec<&str> = trimmed.split('~').collect();
        if parts.len() != 3 || parts[0] != "ZPM1" {
            return Err(PairError::Unrecognized);
        }
        // P1-31: 校验段须至少 6 位且全部为合法十六进制, 杜绝 ZPM1~<b64>~ 空校验绕过。
        let checksum = parts[2].to_ascii_lowercase();
        if checksum.len() < 6 || !checksum.bytes().all(|b| b.is_ascii_hexdigit()) {
            return Err(PairError::InvalidChecksum);
        }
        // base64url → base64: -→+ _→/ 按 %4 补 =
        let mut b64: String = parts[1]
            .chars()
            .map(|c| match c {
                '-' => '+',
                '_' => '/',
                other => other,
            })
            .collect();
        let pad = (4 - b64.len() % 4) % 4;
        for _ in 0..pad {
            b64.push('=');
        }
        let raw = base64::engine::general_purpose::STANDARD
            .decode(b64.as_bytes())
            .map_err(|_| PairError::InvalidChecksum)?;
        // 校验和 = SHA256(raw) 小写 hex 的**前缀匹配** (Mac: digest.hasPrefix(checksum))
        let digest = sha256_hex(&raw);
        if !digest.starts_with(&checksum) {
            return Err(PairError::InvalidChecksum);
        }
        #[derive(Deserialize)]
        struct WirePayload {
            p: String,
            c: String,
            i: Option<i64>,
            d: Option<String>,
        }
        // 校验和通过但 JSON 坏 → InvalidChecksum (Mac L209-216 的注释语义)
        let decoded: WirePayload =
            serde_json::from_slice(&raw).map_err(|_| PairError::InvalidChecksum)?;
        if decoded.c.trim().is_empty() || !is_safe_panel_url(&decoded.p) {
            return Err(PairError::Unrecognized);
        }
        let domain = match decoded.d.as_deref() {
            Some(d) if !d.is_empty() => d.to_string(),
            _ => extract_host(&decoded.p).ok_or(PairError::Unrecognized)?,
        };
        Ok(PairingTicket {
            panel_url: normalize_base_url(&decoded.p),
            code: decoded.c.trim().to_string(),
            insecure_tls: decoded.i.unwrap_or(0) == 1,
            domain,
        })
    }

    /// 对应 Mac `parse(url:)` 的 file URL 分支: 读文件内容走 profile JSON。
    pub fn parse_file(path: &str, now: SystemTime) -> Result<Self, PairError> {
        let data = std::fs::read(path).map_err(|_| PairError::Unrecognized)?;
        Self::parse_profile_json(&data, now)
    }
}

/// 对应 Mac `normalizeBaseURL`: trim + 去掉所有结尾 `/`。
pub fn normalize_base_url(raw: &str) -> String {
    raw.trim().trim_end_matches('/').to_string()
}

/// 面板 URL 安全白名单校验: 仅允许 `http://` / `https://`, 禁止控制字符、空白、引号及非 HTTP 协议
/// (防 `file://` / `javascript:` / `cmd:` 注入进 open_panel)。
pub fn is_safe_panel_url(raw: &str) -> bool {
    let trimmed = raw.trim();
    if trimmed.is_empty() || trimmed.len() > 2048 {
        return false;
    }
    if trimmed
        .chars()
        .any(|c| c.is_control() || c.is_whitespace() || c == '"' || c == '\'' || c == '<' || c == '>')
    {
        return false;
    }
    let Some((scheme, _)) = trimmed.split_once("://") else {
        return false;
    };
    if !scheme.eq_ignore_ascii_case("http") && !scheme.eq_ignore_ascii_case("https") {
        return false;
    }
    extract_host(trimmed).is_some()
}

fn sha256_hex(data: &[u8]) -> String {
    let mut hasher = Sha256::new();
    hasher.update(data);
    let digest = hasher.finalize();
    let mut out = String::with_capacity(digest.len() * 2);
    for b in digest {
        out.push(char::from_digit((b >> 4) as u32, 16).unwrap());
        out.push(char::from_digit((b & 0xf) as u32, 16).unwrap());
    }
    out
}

/// 从 `scheme://host[:port]/...` 提取 host (对应 Swift `URL(string:)?.host`)。
/// 覆盖面板地址的常见形态; 解析不出 host 返回 None。
pub fn extract_host(raw: &str) -> Option<String> {
    let trimmed = raw.trim();
    let (_, rest) = match trimmed.split_once("://") {
        Some(v) => v,
        None => return None,
    };
    // 去掉路径 / query / fragment
    let authority = rest.split(['/', '?', '#']).next().unwrap_or("");
    // 去掉 userinfo
    let authority = authority.rsplit('@').next().unwrap_or(authority);
    if authority.is_empty() {
        return None;
    }
    // IPv6 字面量 [::1]:port
    if let Some(close) = authority.find(']') {
        let host = &authority[..=close];
        return Some(host.trim_start_matches('[').trim_end_matches(']').to_string());
    }
    // host:port —— 端口是最后一个冒号后的纯数字段
    let host = match authority.rsplit_once(':') {
        Some((h, p)) if !p.is_empty() && p.chars().all(|c| c.is_ascii_digit()) => h,
        _ => authority,
    };
    if host.is_empty() {
        None
    } else {
        Some(host.to_string())
    }
}

/// 百分号解码 (query 参数值; 对应 URLComponents 的自动解码)。解码失败原样返回。
fn percent_decode(input: &str) -> String {
    let bytes = input.as_bytes();
    let mut out: Vec<u8> = Vec::with_capacity(bytes.len());
    let mut i = 0;
    while i < bytes.len() {
        if bytes[i] == b'%' && i + 2 < bytes.len() {
            // 按字节切片并转 UTF-8 校验, 绝不直接对 &str 切 [i+1..i+3] (若 % 后紧跟中文字符会 panic)
            if let Ok(hex) = std::str::from_utf8(&bytes[i + 1..i + 3]) {
                if let Ok(v) = u8::from_str_radix(hex, 16) {
                    out.push(v);
                    i += 3;
                    continue;
                }
            }
        }
        out.push(bytes[i]);
        i += 1;
    }
    String::from_utf8(out).unwrap_or_else(|_| input.to_string())
}

/// 测试侧便捷: 用当前时间解析。
#[cfg(test)]
fn now() -> SystemTime {
    SystemTime::now()
}

#[cfg(test)]
mod tests {
    use super::*;

    /// 与后端 _mac_connect_bundle 同构地造一枚 ZPM1 码 (p/c/i/d + sha256 前 6 位)。
    fn make_zpm1(panel: &str, code: &str, insecure: i64, domain: Option<&str>) -> String {
        let mut payload = serde_json::json!({"p": panel, "c": code, "i": insecure});
        if let Some(d) = domain {
            payload["d"] = serde_json::Value::String(d.to_string());
        }
        let raw = serde_json::to_vec(&payload).unwrap();
        let encoded =
            base64::engine::general_purpose::URL_SAFE_NO_PAD.encode(&raw);
        let checksum = sha256_hex(&raw);
        format!("ZPM1~{encoded}~{}", &checksum[..6])
    }

    // ───────────────────────────────────────────── ZPM1 (对齐 AppModelsTests 14 例)

    #[test]
    fn zpm1_round_trip_normal() {
        let code_text = make_zpm1("https://panel.example.com", "abc123", 0, Some("panel.example.com"));
        let t = PairingTicket::parse_text(&code_text, now()).unwrap();
        assert_eq!(t.panel_url, "https://panel.example.com");
        assert_eq!(t.code, "abc123");
        assert!(!t.insecure_tls);
        assert_eq!(t.domain, "panel.example.com");
    }

    #[test]
    fn zpm1_insecure_flag_one() {
        let code_text = make_zpm1("https://p.example.com", "c1", 1, None);
        let t = PairingTicket::parse_text(&code_text, now()).unwrap();
        assert!(t.insecure_tls);
        // d 缺失 → 回落 panel 的 host
        assert_eq!(t.domain, "p.example.com");
    }

    #[test]
    fn zpm1_missing_i_key_defaults_safe() {
        // 手造缺 i 键的 payload (对齐「缺 i 键默认安全」例)
        let raw = br#"{"p":"https://x.example.com","c":"cc"}"#;
        let encoded = base64::engine::general_purpose::URL_SAFE_NO_PAD.encode(raw);
        let checksum = sha256_hex(raw);
        let t = PairingTicket::parse_text(
            &format!("ZPM1~{encoded}~{}", &checksum[..6]),
            now(),
        )
        .unwrap();
        assert!(!t.insecure_tls);
        assert_eq!(t.domain, "x.example.com");
    }

    #[test]
    fn zpm1_domain_empty_string_falls_back_to_panel_host() {
        let raw = br#"{"p":"https://a.example.com","c":"c","i":0,"d":""}"#;
        let encoded = base64::engine::general_purpose::URL_SAFE_NO_PAD.encode(raw);
        let checksum = sha256_hex(raw);
        let t = PairingTicket::parse_text(
            &format!("ZPM1~{encoded}~{}", &checksum[..6]),
            now(),
        )
        .unwrap();
        assert_eq!(t.domain, "a.example.com");
    }

    #[test]
    fn zpm1_base64url_mapping_and_padding() {
        // 造一个 base64url 编码后含 - 或 _ 且需要补位的 payload
        for i in 0..200 {
            let panel = format!("https://panel-{:05}.example.com", i * 7919 % 100000);
            let code_text = make_zpm1(&panel, "codeqx", 0, None);
            let t = PairingTicket::parse_text(&code_text, now());
            assert!(t.is_ok(), "case {i} failed: {code_text}");
            assert_eq!(t.unwrap().panel_url, panel);
        }
    }

    #[test]
    fn zpm1_trailing_slash_panel_normalized() {
        let code_text = make_zpm1("https://panel.example.com///", "c", 0, None);
        let t = PairingTicket::parse_text(&code_text, now()).unwrap();
        assert_eq!(t.panel_url, "https://panel.example.com");
    }

    #[test]
    fn zpm1_wrong_checksum_rejected() {
        let code_text = make_zpm1("https://p.example.com", "c", 0, None);
        let broken = format!("{}x", &code_text[..code_text.len() - 1]);
        assert_eq!(
            PairingTicket::parse_text(&broken, now()),
            Err(PairError::InvalidChecksum)
        );
    }

    #[test]
    fn zpm1_bad_base64_is_invalid_checksum() {
        // 校验和段合法但 payload 不是合法 base64 → InvalidChecksum (与 Mac 一致: Data(base64:) 失败)
        assert_eq!(
            PairingTicket::parse_text("ZPM1~!!!!~abc123", now()),
            Err(PairError::InvalidChecksum)
        );
    }

    #[test]
    fn zpm1_checksum_ok_but_json_broken_is_invalid_checksum() {
        // 校验和覆盖的是原始字节: 字节合法 (base64 可解) 但 JSON 坏 → InvalidChecksum
        let raw = b"{not json at all";
        let encoded = base64::engine::general_purpose::URL_SAFE_NO_PAD.encode(raw);
        let checksum = sha256_hex(raw);
        assert_eq!(
            PairingTicket::parse_text(
                &format!("ZPM1~{encoded}~{}", &checksum[..6]),
                now()
            ),
            Err(PairError::InvalidChecksum)
        );
    }

    #[test]
    fn zpm1_uppercase_checksum_accepted() {
        let code_text = make_zpm1("https://p.example.com", "c", 0, None);
        let idx = code_text.rfind('~').unwrap();
        let (head, tail) = code_text.split_at(idx);
        // head 不含最后一个 '~'; tail 以 '~' 开头, 大写不影响它
        let upper = format!("{head}{}", tail.to_uppercase());
        assert_eq!(
            PairingTicket::parse_text(&upper, now()).map(|t| t.code),
            Ok("c".to_string())
        );
    }

    #[test]
    fn zpm1_surrounding_whitespace_trimmed() {
        let code_text = format!("  \n{}  ", make_zpm1("https://p.example.com", "c", 0, None));
        assert!(PairingTicket::parse_text(&code_text, now()).is_ok());
    }

    #[test]
    fn zpm1_wrong_shape_unrecognized() {
        // 段数不对 / 前缀不对 / 完全不像 → Unrecognized
        assert_eq!(
            PairingTicket::parse_text("ZPM1~onlytwo", now()),
            Err(PairError::Unrecognized)
        );
        assert_eq!(
            PairingTicket::parse_text("ZPM2~abc~def123", now()),
            Err(PairError::Unrecognized)
        );
        assert_eq!(
            PairingTicket::parse_text("garbage text", now()),
            Err(PairError::Unrecognized)
        );
        assert_eq!(
            PairingTicket::parse_text("", now()),
            Err(PairError::Unrecognized)
        );
        // 形状对 (3 段 ZPM1) 但校验不过 → InvalidChecksum (与 Swift 一致:
        // "onlytwo=" 是合法 base64, 解码成功后败在校验和比对)
        assert_eq!(
            PairingTicket::parse_text("ZPM1~onlytwo~parts", now()),
            Err(PairError::InvalidChecksum)
        );
    }

    #[test]
    fn zpm1_checksum_prefix_match_semantics() {
        // P1-31: 校验和前缀匹配要求至少 6 位且纯 hex (3 位短前缀须拒收, 6 位与 12 位前缀通过)
        let raw = br#"{"p":"https://p.example.com","c":"c","i":0}"#;
        let encoded = base64::engine::general_purpose::URL_SAFE_NO_PAD.encode(raw);
        let checksum = sha256_hex(raw);
        assert_eq!(
            PairingTicket::parse_text(&format!("ZPM1~{encoded}~{}", &checksum[..3]), now()),
            Err(PairError::InvalidChecksum)
        );
        for prefix_len in [6usize, 12usize] {
            let t = PairingTicket::parse_text(
                &format!("ZPM1~{encoded}~{}", &checksum[..prefix_len]),
                now(),
            )
            .unwrap();
            assert_eq!(t.code, "c");
        }
    }

    // ───────────────────────────────────────────── 深链 (对齐 5 例)

    #[test]
    fn deep_link_normal() {
        let t = PairingTicket::parse_text(
            "zeroproxy://pair?panel=https%3A%2F%2Fpanel.example.com&code=abc123&insecure=0",
            now(),
        )
        .unwrap();
        assert_eq!(t.panel_url, "https://panel.example.com");
        assert_eq!(t.code, "abc123");
        assert!(!t.insecure_tls);
        assert_eq!(t.domain, "panel.example.com");
    }

    #[test]
    fn deep_link_insecure_one() {
        let t = PairingTicket::parse_text(
            "zeroproxy://pair?panel=https%3A%2F%2Fp.example.com&code=c&insecure=1",
            now(),
        )
        .unwrap();
        assert!(t.insecure_tls);
    }

    #[test]
    fn deep_link_insecure_other_value_is_false() {
        // 只认字符串 "1"
        let t = PairingTicket::parse_text(
            "zeroproxy://pair?panel=https%3A%2F%2Fp.example.com&code=c&insecure=true",
            now(),
        )
        .unwrap();
        assert!(!t.insecure_tls);
    }

    #[test]
    fn deep_link_case_insensitive_scheme() {
        assert!(PairingTicket::parse_text(
            "ZeroProxy://pair?panel=https%3A%2F%2Fp.example.com&code=c",
            now()
        )
        .is_ok());
    }

    #[test]
    fn deep_link_missing_params_unrecognized() {
        assert_eq!(
            PairingTicket::parse_text("zeroproxy://pair?panel=https%3A%2F%2Fp.example.com", now()),
            Err(PairError::Unrecognized)
        );
        assert_eq!(
            PairingTicket::parse_text("zeroproxy://pair?code=c", now()),
            Err(PairError::Unrecognized)
        );
        // 非 zeroproxy scheme
        assert_eq!(
            PairingTicket::parse_text("https://p.example.com?code=c", now()),
            Err(PairError::Unrecognized)
        );
    }

    // ───────────────────────────────────────────── .zpconnect / 内联 JSON (对齐 6 例)

    #[test]
    fn profile_inline_json_normal() {
        let t = PairingTicket::parse_text(
            r#"{"format":"zeroproxy-mac-connect","version":1,"panel":"https://p.example.com","domain":"p.example.com","code":"abc","insecure":false,"expires_at":0}"#,
            now(),
        )
        .unwrap();
        assert_eq!(t.panel_url, "https://p.example.com");
        assert_eq!(t.code, "abc");
        assert!(!t.insecure_tls);
        assert_eq!(t.domain, "p.example.com");
    }

    #[test]
    fn profile_file_read() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("ZeroProxy-test.zpconnect");
        std::fs::write(
            &path,
            r#"{"panel":"https://f.example.com","code":"fc","insecure":true}"#,
        )
        .unwrap();
        let t = PairingTicket::parse_file(path.to_str().unwrap(), now()).unwrap();
        assert_eq!(t.panel_url, "https://f.example.com");
        assert!(t.insecure_tls);
        assert_eq!(t.domain, "f.example.com");
        // 不存在的文件 → Unrecognized
        assert_eq!(
            PairingTicket::parse_file("/nonexistent/x.zpconnect", now()),
            Err(PairError::Unrecognized)
        );
    }

    #[test]
    fn profile_expired() {
        let doc = r#"{"panel":"https://p.example.com","code":"c","expires_at":1000}"#;
        let past = UNIX_EPOCH + std::time::Duration::from_secs(2000);
        assert_eq!(
            PairingTicket::parse_text(doc, past),
            Err(PairError::Expired)
        );
    }

    #[test]
    fn profile_expiry_zero_or_absent_never_expires() {
        let past = UNIX_EPOCH + std::time::Duration::from_secs(99999999999_i64 as u64);
        assert!(PairingTicket::parse_text(
            r#"{"panel":"https://p.example.com","code":"c","expires_at":0}"#,
            past
        )
        .is_ok());
        assert!(PairingTicket::parse_text(
            r#"{"panel":"https://p.example.com","code":"c"}"#,
            past
        )
        .is_ok());
    }

    #[test]
    fn profile_bad_document_unrecognized() {
        // 坏 JSON
        assert_eq!(
            PairingTicket::parse_text("{broken", now()),
            Err(PairError::Unrecognized)
        );
        // 缺 panel / code
        assert_eq!(
            PairingTicket::parse_text(r#"{"code":"c"}"#, now()),
            Err(PairError::Unrecognized)
        );
        assert_eq!(
            PairingTicket::parse_text(r#"{"panel":"https://p.example.com"}"#, now()),
            Err(PairError::Unrecognized)
        );
        // 空 panel / code
        assert_eq!(
            PairingTicket::parse_text(r#"{"panel":"","code":"c"}"#, now()),
            Err(PairError::Unrecognized)
        );
        // 类型错 (insecure 是字符串) → 解码失败 → Unrecognized (与 Swift Decodable 一致)
        assert_eq!(
            PairingTicket::parse_text(
                r#"{"panel":"https://p.example.com","code":"c","insecure":"yes"}"#,
                now()
            ),
            Err(PairError::Unrecognized)
        );
    }

    #[test]
    fn profile_domain_fallback_and_unsafe_panel_url_rejected() {
        // 无 domain → panel host
        let t = PairingTicket::parse_text(
            r#"{"panel":"https://fb.example.com","code":"c"}"#,
            now(),
        )
        .unwrap();
        assert_eq!(t.domain, "fb.example.com");
        // 非 http/https 协议与恶意字符一律拒绝 (安全加固)
        for bad in [
            r#"{"panel":"not-a-url","code":"c"}"#,
            r#"{"panel":"file:///C:/Windows/System32/calc.exe","code":"c"}"#,
            r#"{"panel":"javascript:alert(1)","code":"c"}"#,
            r#"{"panel":"https://p.example.com & calc.exe","code":"c"}"#,
        ] {
            assert_eq!(
                PairingTicket::parse_text(bad, now()),
                Err(PairError::Unrecognized),
                "should reject unsafe panel URL: {bad}"
            );
        }
        // 深链同样拒绝非 http/https 协议
        assert_eq!(
            PairingTicket::parse_url("zeroproxy://pair?panel=file%3A%2F%2F%2FC%3A%2Fcalc.exe&code=c", now()),
            Err(PairError::Unrecognized)
        );
        // 深链兼容尾部斜杠与外层引号
        let quoted = PairingTicket::parse_url(
            "\"zeroproxy://pair/?panel=https%3A%2F%2Fpanel.example.com%2F&code=c123&insecure=0\"",
            now(),
        )
        .unwrap();
        assert_eq!(quoted.panel_url, "https://panel.example.com");
        assert_eq!(quoted.code, "c123");
    }

    // ───────────────────────────────────────────── 工具函数

    #[test]
    fn normalize_base_url_strips_all_trailing_slashes() {
        assert_eq!(normalize_base_url("  https://a.com///  "), "https://a.com");
        assert_eq!(normalize_base_url("https://a.com/"), "https://a.com");
    }

    #[test]
    fn extract_host_variants() {
        assert_eq!(extract_host("https://a.com").unwrap(), "a.com");
        assert_eq!(extract_host("https://a.com:8443/x?y=1").unwrap(), "a.com");
        assert_eq!(extract_host("http://192.168.1.10:9000").unwrap(), "192.168.1.10");
        assert_eq!(extract_host("https://user@a.com").unwrap(), "a.com");
        assert_eq!(extract_host("https://[::1]:8443").unwrap(), "::1");
        assert_eq!(extract_host("no-scheme"), None);
        assert_eq!(extract_host("https://"), None);
    }

    #[test]
    fn percent_decode_basics() {
        assert_eq!(percent_decode("https%3A%2F%2Fa.com"), "https://a.com");
        assert_eq!(percent_decode("plain"), "plain");
        assert_eq!(percent_decode("%E4%B8%AD"), "中");
        // 回归: % 后紧跟多字节 UTF-8 字符不得 panic
        assert_eq!(percent_decode("100%测试"), "100%测试");
        assert_eq!(percent_decode("%中"), "%中");
    }

    #[test]
    fn p1_31_rejects_empty_short_nonhex_zpm1_checksum_and_duplicate_insecure() {
        let now = SystemTime::now();
        let raw = br#"{"v":1,"p":"https://panel.example.com","c":"abc123","i":0,"d":"panel.example.com"}"#;
        let b64 = base64::engine::general_purpose::URL_SAFE_NO_PAD.encode(raw);
        let digest = sha256_hex(raw);

        assert_eq!(
            PairingTicket::parse_text(&format!("ZPM1~{b64}~"), now),
            Err(PairError::InvalidChecksum)
        );
        assert_eq!(
            PairingTicket::parse_text(&format!("ZPM1~{b64}~{}", &digest[..5]), now),
            Err(PairError::InvalidChecksum)
        );
        assert_eq!(
            PairingTicket::parse_text(&format!("ZPM1~{b64}~zzzzzz"), now),
            Err(PairError::InvalidChecksum)
        );
        assert!(PairingTicket::parse_text(&format!("ZPM1~{b64}~{}", &digest[..6]), now).is_ok());

        let t = PairingTicket::parse_text(
            "zeroproxy://pair?panel=https%3A%2F%2Fpanel.example.com&code=abc123&insecure=0&insecure=1",
            now,
        )
        .expect("合法深链应解析成功");
        assert!(!t.insecure_tls, "重复 insecure=1 不得覆盖首个 insecure=0");
    }
}