//! config_patch —— sing-box 配置加工 (纯逻辑, 移植自 SingBoxEngine.patchConfig
//! macos/Sources/ZeroProxyMac/Services/SingBoxEngine.swift L217-321)。
//!
//! 加工规则 (与 Mac 逐条对齐):
//! 1. inbounds 整体替换: mixed 127.0.0.1:2080 tag "mixed-in"; TUN 模式追加
//!    tun 172.19.0.1/30 mtu 1480 auto_route strict_route stack "mixed";
//! 2. experimental.clash_api = 127.0.0.1:19095 + 每次启动随机 secret;
//!    experimental.cache_file = {enabled, path, store_dns: true}
//!    (store_rdrc 在 1.14 弃用/1.16 移除, 官方迁移方案是 store_dns);
//! 3. outbounds: 存在 "♻️ 自动选择" 时把 "🚀 节点选择" 的 default 指向它;
//! 4. route.rules[0] 保证 {"action":"sniff"}; TUN 模式 rules[1] 插 hijack-dns
//!    + 补 dns 段 (local-dns / proxy-dns) + default_domain_resolver + auto_detect_interface;
//! 5. 面板域名直连规则插在 min(len, TUN?2:1) —— 心跳/热更新永不进隧道自环;
//!    IP 形态 → ip_cidr (v4 /32, v6 /128), 域名形态 → domain;
//! 6. log = {level: "warn", timestamp: true}。
//!
//! 纯函数 (输入 JSON 字节 → 输出 JSON 字节), macOS 上 cargo test 全量覆盖。

use crate::core::routing::TakeoverMode;
use serde_json::{json, Value};

pub const MIXED_PORT: u16 = 2080;
pub const CLASH_API_PORT: u16 = 19095;

#[derive(Debug)]
pub enum ConfigPatchError {
    /// 服务器返回的不是有效的 JSON 配置 (或不是 JSON 对象)
    InvalidConfig(String),
}

impl std::fmt::Display for ConfigPatchError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            ConfigPatchError::InvalidConfig(detail) => {
                write!(f, "配置校验未通过：{detail}")
            }
        }
    }
}

impl std::error::Error for ConfigPatchError {}

pub struct PatchOptions<'a> {
    /// 面板主机名 (心跳/热更新直连规则用); 空 = 不插面板规则
    pub panel_host: &'a str,
    pub takeover: TakeoverMode,
    /// 每次启动新UUID (Clash API Bearer 鉴权)
    pub api_secret: &'a str,
    /// singbox-cache.db 路径 (cache_file.path)
    pub cache_db_path: &'a str,
}

/// 面板主机是否 IP 形态 (决定直连规则用 ip_cidr 还是 domain)。
pub fn is_ip_address(host: &str) -> bool {
    let cleaned = host.trim().trim_start_matches('[').trim_end_matches(']');
    if cleaned.contains(':') {
        return is_ipv6(cleaned);
    }
    is_ipv4(cleaned)
}

fn is_ipv4(s: &str) -> bool {
    let parts: Vec<&str> = s.split('.').collect();
    parts.len() == 4
        && parts.iter().all(|p| {
            !p.is_empty()
                && p.len() <= 3
                && p.chars().all(|c| c.is_ascii_digit())
                && p.parse::<u8>().is_ok()
        })
}

fn is_ipv6(s: &str) -> bool {
    // 宽松但够用: 只含 hex/':'/'.', 且至多一个 "::" 压缩段
    if s.is_empty() || !s.chars().all(|c| c.is_ascii_hexdigit() || c == ':' || c == '.') {
        return false;
    }
    let double_colon = s.matches("::").count();
    if double_colon > 1 {
        return false;
    }
    if double_colon == 1 {
        let (left, right) = s.split_once("::").unwrap();
        let left_groups = if left.is_empty() { 0 } else { left.split(':').count() };
        let right_groups = if right.is_empty() { 0 } else { right.split(':').count() };
        return left_groups + right_groups <= 7;
    }
    // 无压缩: 恰好 8 组, 或 7 组 + 1 个 IPv4 尾巴
    let groups: Vec<&str> = s.split(':').collect();
    if groups.len() == 8 {
        return groups.iter().all(|g| g.len() <= 4 && !g.is_empty());
    }
    if groups.len() == 7 {
        return groups[..6].iter().all(|g| g.len() <= 4 && !g.is_empty())
            && is_ipv4(groups[6]);
    }
    false
}

/// 配置加工主函数。
pub fn patch_config(raw: &[u8], opts: &PatchOptions) -> Result<Vec<u8>, ConfigPatchError> {
    let mut obj: Value = serde_json::from_slice(raw)
        .map_err(|e| ConfigPatchError::InvalidConfig(e.to_string()))?;
    if !obj.is_object() {
        return Err(ConfigPatchError::InvalidConfig(
            "服务器返回的不是有效的 JSON 配置".to_string(),
        ));
    }

    let tun = matches!(opts.takeover, TakeoverMode::EnhancedTun);

    // 1. Inbounds: 本地 mixed 代理始终暴露; TUN 模式追加 tun 入站。
    let mut inbounds = vec![json!({
        "type": "mixed",
        "tag": "mixed-in",
        "listen": "127.0.0.1",
        "listen_port": MIXED_PORT,
    })];
    if tun {
        inbounds.push(json!({
            "type": "tun",
            "tag": "tun-in",
            "address": ["172.19.0.1/30"],
            "mtu": 1480,
            "auto_route": true,
            "strict_route": true,
            "stack": "mixed",
        }));
    }
    obj["inbounds"] = Value::Array(inbounds);

    // 2. Experimental: Clash API (环回 + 每会话 secret) + 规则集缓存文件。
    let mut experimental = obj
        .get("experimental")
        .filter(|v| v.is_object())
        .cloned()
        .unwrap_or_else(|| json!({}));
    experimental["clash_api"] = json!({
        "external_controller": format!("127.0.0.1:{CLASH_API_PORT}"),
        "secret": opts.api_secret,
    });
    experimental["cache_file"] = json!({
        "enabled": true,
        "path": opts.cache_db_path,
        "store_dns": true,
    });
    obj["experimental"] = experimental;

    // 3. Outbounds (与 Mac P1-10 对齐): 仅当服务端未给出有效 🚀 节点选择.default 时
    //    回退到 ♻️ 自动选择; 服务端已指定 AI 首选节点时必须保留, 不再无条件覆盖。
    let mut has_ai_group = false;
    let mut has_landing_group = false;
    if let Some(outbounds) = obj.get_mut("outbounds").filter(|v| v.is_array()) {
        let arr = outbounds.as_array().unwrap();
        let has_auto = arr
            .iter()
            .any(|o| o.get("tag").and_then(Value::as_str) == Some("♻️ 自动选择"));
        has_ai_group = arr
            .iter()
            .any(|o| o.get("tag").and_then(Value::as_str) == Some("🤖 AI 服务"));
        has_landing_group = arr
            .iter()
            .any(|o| o.get("tag").and_then(Value::as_str) == Some("🌍 落地节点"));
        if has_auto {
            for ob in outbounds.as_array_mut().unwrap() {
                if ob.get("tag").and_then(Value::as_str) == Some("🚀 节点选择") {
                    let existing_default = ob
                        .get("default")
                        .and_then(Value::as_str)
                        .map(str::trim)
                        .unwrap_or("");
                    let members: Vec<&str> = ob
                        .get("outbounds")
                        .and_then(Value::as_array)
                        .map(|items| items.iter().filter_map(Value::as_str).collect())
                        .unwrap_or_default();
                    let valid_existing = !existing_default.is_empty()
                        && (members.is_empty() || members.contains(&existing_default));
                    if !valid_existing {
                        ob["default"] = json!("♻️ 自动选择");
                    }
                }
            }
        }
    }

    // 4 & 5. Route: sniff 首规则; TUN 加 hijack-dns + DNS 段; 面板域名直连。
    let mut route = obj
        .get("route")
        .filter(|v| v.is_object())
        .cloned()
        .unwrap_or_else(|| json!({}));
    let mut rules: Vec<Value> = route
        .get("rules")
        .filter(|v| v.is_array())
        .map(|v| v.as_array().unwrap().clone())
        .unwrap_or_default();

    let has_sniff = rules
        .first()
        .and_then(|r| r.get("action"))
        .and_then(Value::as_str)
        == Some("sniff");
    if !has_sniff {
        rules.insert(0, json!({"action": "sniff"}));
    }
    if tun {
        let has_hijack = rules
            .iter()
            .any(|r| r.get("action").and_then(Value::as_str) == Some("hijack-dns"));
        if !has_hijack {
            rules.insert(1, json!({"protocol": "dns", "action": "hijack-dns"}));
        }
        let injected_default_dns = obj.get("dns").is_none();
        if injected_default_dns {
            let mut servers = vec![
                json!({"type": "local", "tag": "local-dns"}),
                json!({"type": "https", "tag": "proxy-dns", "server": "1.1.1.1",
                       "path": "/dns-query", "detour": "🚀 节点选择"}),
            ];
            let mut dns_rules = Vec::new();
            if has_ai_group {
                servers.push(json!({"type": "https", "tag": "ai-dns", "server": "1.1.1.1",
                                    "path": "/dns-query", "detour": "🤖 AI 服务"}));
                dns_rules.push(json!({
                    "domain_suffix": ["openai.com", "chatgpt.com", "anthropic.com", "claude.ai", "gemini.google.com"],
                    "server": "ai-dns"
                }));
            }
            if has_landing_group {
                servers.push(json!({"type": "https", "tag": "landing-dns", "server": "1.1.1.1",
                                    "path": "/dns-query", "detour": "🌍 落地节点"}));
                dns_rules.push(json!({
                    "domain_suffix": ["scamalytics.com", "browserleaks.com", "whoer.net", "challenges.cloudflare.com"],
                    "server": "landing-dns"
                }));
            }
            dns_rules.push(json!({"domain_suffix": ["lan", "local", "home.arpa"], "server": "local-dns"}));
            obj["dns"] = json!({
                "servers": servers,
                "rules": dns_rules,
                "final": "proxy-dns",
                "strategy": "prefer_ipv4",
            });
        }
        let has_local_dns = injected_default_dns
            || obj
                .get("dns")
                .and_then(|d| d.get("servers"))
                .and_then(Value::as_array)
                .is_some_and(|servers| {
                    servers
                        .iter()
                        .any(|s| s.get("tag").and_then(Value::as_str) == Some("local-dns"))
                });
        if has_local_dns {
            route["default_domain_resolver"] = json!("local-dns");
        } else if route.get("default_domain_resolver").is_none() {
            if let Some(first_tag) = obj
                .get("dns")
                .and_then(|d| d.get("servers"))
                .and_then(Value::as_array)
                .and_then(|arr| arr.first())
                .and_then(|s| s.get("tag"))
                .and_then(Value::as_str)
            {
                route["default_domain_resolver"] = json!(first_tag);
            }
        }
        route["auto_detect_interface"] = json!(true);
    }
    if !opts.panel_host.is_empty() {
        let insert_at = rules.len().min(if tun { 2 } else { 1 });
        let direct_panel_rule = if is_ip_address(opts.panel_host) {
            // 剥除 IPv6 字面量可能携带的外层方括号, 避免生成非法 "[2001:db8::1]/128"
            let clean_ip = opts
                .panel_host
                .trim()
                .trim_start_matches('[')
                .trim_end_matches(']');
            let cidr = if clean_ip.contains(':') {
                format!("{clean_ip}/128")
            } else {
                format!("{clean_ip}/32")
            };
            json!({"ip_cidr": [cidr], "action": "route", "outbound": "direct"})
        } else {
            json!({"domain": [opts.panel_host], "action": "route", "outbound": "direct"})
        };
        rules.insert(insert_at, direct_panel_rule);
    }
    route["rules"] = Value::Array(rules);
    obj["route"] = route;

    // 6. Log level。
    obj["log"] = json!({"level": "warn", "timestamp": true});

    serde_json::to_vec_pretty(&obj).map_err(|e| ConfigPatchError::InvalidConfig(e.to_string()))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn opts(panel: &str, takeover: TakeoverMode) -> PatchOptions<'_> {
        PatchOptions {
            panel_host: panel,
            takeover,
            api_secret: "testsecret",
            cache_db_path: "/tmp/singbox-cache.db",
        }
    }

    fn base_raw() -> Vec<u8> {
        serde_json::to_vec(&json!({
            "outbounds": [
                {"type": "selector", "tag": "🚀 节点选择", "outbounds": ["a", "b"]},
                {"type": "urltest", "tag": "♻️ 自动选择", "outbounds": ["a", "b"]},
                {"type": "direct", "tag": "direct"}
            ]
        }))
        .unwrap()
    }

    #[test]
    fn invalid_json_rejected() {
        let err = patch_config(b"{not json", &opts("p.example.com", TakeoverMode::SmartProxy));
        assert!(matches!(err, Err(ConfigPatchError::InvalidConfig(_))));
        // JSON 数组也不是合法配置
        assert!(patch_config(b"[1,2]", &opts("", TakeoverMode::SmartProxy)).is_err());
    }

    #[test]
    fn mixed_inbound_and_clash_api_and_cache() {
        let out = patch_config(&base_raw(), &opts("p.example.com", TakeoverMode::SmartProxy)).unwrap();
        let v: Value = serde_json::from_slice(&out).unwrap();
        assert_eq!(v["inbounds"][0]["type"], "mixed");
        assert_eq!(v["inbounds"][0]["tag"], "mixed-in");
        assert_eq!(v["inbounds"][0]["listen"], "127.0.0.1");
        assert_eq!(v["inbounds"][0]["listen_port"], 2080);
        assert_eq!(v["inbounds"].as_array().unwrap().len(), 1); // 非 TUN 无第二个入站
        assert_eq!(v["experimental"]["clash_api"]["external_controller"], "127.0.0.1:19095");
        assert_eq!(v["experimental"]["clash_api"]["secret"], "testsecret");
        assert_eq!(v["experimental"]["cache_file"]["enabled"], true);
        assert_eq!(v["experimental"]["cache_file"]["path"], "/tmp/singbox-cache.db");
        assert_eq!(v["experimental"]["cache_file"]["store_dns"], true);
        assert_eq!(v["log"]["level"], "warn");
        assert_eq!(v["log"]["timestamp"], true);
    }

    #[test]
    fn auto_select_becomes_default_under_node_selector() {
        let out = patch_config(&base_raw(), &opts("", TakeoverMode::SmartProxy)).unwrap();
        let v: Value = serde_json::from_slice(&out).unwrap();
        let outbounds = v["outbounds"].as_array().unwrap();
        let selector = outbounds
            .iter()
            .find(|o| o["tag"] == "🚀 节点选择")
            .unwrap();
        assert_eq!(selector["default"], "♻️ 自动选择");
    }

    #[test]
    fn no_auto_group_leaves_selector_untouched() {
        let raw = serde_json::to_vec(&json!({
            "outbounds": [{"type": "selector", "tag": "🚀 节点选择", "outbounds": ["a"]}]
        }))
        .unwrap();
        let out = patch_config(&raw, &opts("", TakeoverMode::SmartProxy)).unwrap();
        let v: Value = serde_json::from_slice(&out).unwrap();
        assert!(v["outbounds"][0].get("default").is_none());
    }

    #[test]
    fn sniff_is_first_rule_and_not_duplicated() {
        let raw = serde_json::to_vec(&json!({
            "route": {"rules": [{"action": "sniff"}, {"protocol": "dns", "action": "hijack-dns"}]}
        }))
        .unwrap();
        let out = patch_config(&raw, &opts("", TakeoverMode::SmartProxy)).unwrap();
        let v: Value = serde_json::from_slice(&out).unwrap();
        let rules = v["route"]["rules"].as_array().unwrap();
        assert_eq!(rules[0]["action"], "sniff");
        assert_eq!(
            rules.iter().filter(|r| r["action"] == "sniff").count(),
            1,
            "sniff 不重复插入"
        );
    }

    #[test]
    fn sniff_inserted_when_missing() {
        let raw = serde_json::to_vec(&json!({"route": {"rules": [{"protocol": "bittorrent"}]}})).unwrap();
        let out = patch_config(&raw, &opts("", TakeoverMode::SmartProxy)).unwrap();
        let v: Value = serde_json::from_slice(&out).unwrap();
        assert_eq!(v["route"]["rules"][0]["action"], "sniff");
        assert_eq!(v["route"]["rules"][1]["protocol"], "bittorrent");
    }

    #[test]
    fn panel_domain_rule_position_and_shape() {
        let out = patch_config(&base_raw(), &opts("panel.example.com", TakeoverMode::SmartProxy)).unwrap();
        let v: Value = serde_json::from_slice(&out).unwrap();
        let rules = v["route"]["rules"].as_array().unwrap();
        // 非 TUN: 插在 index 1 (sniff 之后第一条)
        assert_eq!(rules[0]["action"], "sniff");
        assert_eq!(rules[1]["domain"][0], "panel.example.com");
        assert_eq!(rules[1]["action"], "route");
        assert_eq!(rules[1]["outbound"], "direct");
    }

    #[test]
    fn panel_ip_rule_uses_ip_cidr() {
        let out = patch_config(&base_raw(), &opts("203.0.113.7", TakeoverMode::SmartProxy)).unwrap();
        let v: Value = serde_json::from_slice(&out).unwrap();
        let rule = &v["route"]["rules"][1];
        assert_eq!(rule["ip_cidr"][0], "203.0.113.7/32");
        assert_eq!(rule["outbound"], "direct");
        // v6 → /128 (含带方括号形态也必须剥括号, 否则 sing-box check 拒绝)
        let out6 =
            patch_config(&base_raw(), &opts("2001:db8::1", TakeoverMode::SmartProxy)).unwrap();
        let v6: Value = serde_json::from_slice(&out6).unwrap();
        assert_eq!(v6["route"]["rules"][1]["ip_cidr"][0], "2001:db8::1/128");
        let out6_bracket =
            patch_config(&base_raw(), &opts("[2001:db8::1]", TakeoverMode::SmartProxy)).unwrap();
        let v6b: Value = serde_json::from_slice(&out6_bracket).unwrap();
        assert_eq!(v6b["route"]["rules"][1]["ip_cidr"][0], "2001:db8::1/128");
    }

    #[test]
    fn tun_mode_adds_inbound_hijack_dns_and_dns_section() {
        let out = patch_config(&base_raw(), &opts("panel.example.com", TakeoverMode::EnhancedTun)).unwrap();
        let v: Value = serde_json::from_slice(&out).unwrap();
        // tun 入站
        let tun = &v["inbounds"][1];
        assert_eq!(tun["type"], "tun");
        assert_eq!(tun["address"][0], "172.19.0.1/30");
        assert_eq!(tun["mtu"], 1480);
        assert_eq!(tun["auto_route"], true);
        assert_eq!(tun["strict_route"], true);
        assert_eq!(tun["stack"], "mixed");
        // hijack-dns 在 index 1
        let rules = v["route"]["rules"].as_array().unwrap();
        assert_eq!(rules[1]["action"], "hijack-dns");
        assert_eq!(rules[1]["protocol"], "dns");
        // 面板规则在 index 2 (TUN: min(len, 2))
        assert_eq!(rules[2]["domain"][0], "panel.example.com");
        // DNS 段
        assert_eq!(v["dns"]["final"], "proxy-dns");
        assert_eq!(v["dns"]["strategy"], "prefer_ipv4");
        assert_eq!(v["route"]["default_domain_resolver"], "local-dns");
        assert_eq!(v["route"]["auto_detect_interface"], true);
    }

    #[test]
    fn existing_dns_section_not_overwritten() {
        let raw = serde_json::to_vec(&json!({
            "dns": {"servers": [{"type": "udp", "tag": "custom-dns", "server": "223.5.5.5"}], "final": "custom"}
        }))
        .unwrap();
        let out =
            patch_config(&raw, &opts("", TakeoverMode::EnhancedTun)).unwrap();
        let v: Value = serde_json::from_slice(&out).unwrap();
        assert_eq!(v["dns"]["final"], "custom"); // 保留用户的
        assert_eq!(v["route"]["default_domain_resolver"], "custom-dns"); // 不硬指向不存在的 local-dns
    }

    #[test]
    fn existing_hijack_dns_not_duplicated() {
        let raw = serde_json::to_vec(&json!({
            "route": {"rules": [{"action": "sniff"}, {"protocol": "dns", "action": "hijack-dns"}]}
        }))
        .unwrap();
        let out = patch_config(&raw, &opts("", TakeoverMode::EnhancedTun)).unwrap();
        let v: Value = serde_json::from_slice(&out).unwrap();
        let rules = v["route"]["rules"].as_array().unwrap();
        assert_eq!(
            rules
                .iter()
                .filter(|r| r["action"] == "hijack-dns")
                .count(),
            1
        );
    }

    #[test]
    fn preserves_existing_valid_default_selector() {
        let raw = serde_json::to_vec(&json!({
            "outbounds": [
                {"type": "selector", "tag": "🚀 节点选择", "outbounds": ["♻️ 自动选择", "ZeroProxy Trojan"], "default": "ZeroProxy Trojan"},
                {"type": "urltest", "tag": "♻️ 自动选择", "outbounds": ["ZeroProxy Trojan"]},
                {"type": "direct", "tag": "direct"}
            ]
        }))
        .unwrap();
        let out = patch_config(&raw, &opts("", TakeoverMode::SmartProxy)).unwrap();
        let v: Value = serde_json::from_slice(&out).unwrap();
        let selector = v["outbounds"]
            .as_array()
            .unwrap()
            .iter()
            .find(|o| o["tag"] == "🚀 节点选择")
            .unwrap();
        assert_eq!(selector["default"], "ZeroProxy Trojan");
    }

    #[test]
    fn tun_mode_adds_ai_and_landing_dns_when_groups_exist() {
        let raw = serde_json::to_vec(&json!({
            "outbounds": [
                {"type": "selector", "tag": "🚀 节点选择", "outbounds": ["a"]},
                {"type": "selector", "tag": "🤖 AI 服务", "outbounds": ["🌍 落地节点"]},
                {"type": "selector", "tag": "🌍 落地节点", "outbounds": ["ZeroProxy 链式 · 美国", "🚀 节点选择"]},
                {"type": "direct", "tag": "direct"}
            ]
        }))
        .unwrap();
        let out = patch_config(&raw, &opts("p.example.com", TakeoverMode::EnhancedTun)).unwrap();
        let v: Value = serde_json::from_slice(&out).unwrap();
        let servers = v["dns"]["servers"].as_array().unwrap();
        assert!(servers.iter().any(|s| s["tag"] == "ai-dns" && s["detour"] == "🤖 AI 服务"));
        assert!(servers.iter().any(|s| s["tag"] == "landing-dns" && s["detour"] == "🌍 落地节点"));
    }

    #[test]
    fn ip_detection() {
        assert!(is_ip_address("203.0.113.7"));
        assert!(is_ip_address("127.0.0.1"));
        assert!(is_ip_address("2001:db8::1"));
        assert!(is_ip_address("[2001:db8::1]"));
        assert!(is_ip_address("::1"));
        assert!(!is_ip_address("panel.example.com"));
        assert!(!is_ip_address(""));
        assert!(!is_ip_address("999.0.0.1")); // octet 越界
        assert!(!is_ip_address("1.2.3"));
        assert!(!is_ip_address("2001:db8::1::2")); // 两个压缩段
    }
}