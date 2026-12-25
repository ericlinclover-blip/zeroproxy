//! rpc —— 客户端 ↔ 常驻服务的命名管道协议 (纯逻辑, 跨平台可测)。
//!
//! 帧格式: `[u32 LE 长度][UTF-8 JSON]`, 长度不含前缀本身。JSON 消息三形态:
//! - 请求  `{"id": u64, "method": str, "args": obj, "sig": hex}`   (客户端 → 服务)
//! - 应答  `{"id": u64, "ok": bool, "result"?: obj, "error"?: str}` (服务 → 客户端)
//! - 事件  `{"event": str, "data": obj}`                            (服务 → 客户端推送)
//!
//! 鉴权 (服务化授权的核心): 每用户令牌 = HMAC-SHA256(key = MachineGuid,
//! msg = 用户 SID 字符串)。MachineGuid 两侧都能从注册表读到, SID 经管道模拟
//! 得到 —— **无需分发任何秘密文件**, 服务只认「持有本机 MachineGuid 且令牌
//! 与自己 SID 派生一致」的调用方。每个请求帧再带 sig = HMAC(令牌, 规范化请求),
//! 防伪造与篡改。
//!
//! 规范化签名输入: 递归把对象键排序 (BTreeMap) 后序列化 —— 不依赖
//! serde_json 是否开 preserve_order, 跨进程确定性成立。

use base64::Engine as _;
use hmac::{Hmac, Mac};
use serde_json::{Map, Value};
use sha2::Sha256;

/// 管道名 (全局命名空间, 跨会话可达)。
pub const PIPE_NAME: &str = r"\\.\pipe\zeroproxy-rpc";

/// 协议版本 —— 握手 ping 应答携带, 版本不符时客户端降级子进程模式。
pub const PROTOCOL_VERSION: u32 = 1;

/// 服务方法名。
pub const M_PING: &str = "ping";
pub const M_START_ENGINE: &str = "start_engine";
pub const M_STOP_ENGINE: &str = "stop_engine";
pub const M_ENGINE_STATUS: &str = "engine_status";

/// 服务推送事件名。
pub const E_ENGINE_EXITED: &str = "engine_exited";

// ─────────────────────────────────────────────── 帧编解码

/// 把一条 JSON 消息编码为帧 (u32 LE 长度前缀 + UTF-8 JSON)。
pub fn encode_frame(value: &Value) -> Vec<u8> {
    let body = serde_json::to_vec(value).unwrap_or_else(|_| b"{}".to_vec());
    let mut out = Vec::with_capacity(4 + body.len());
    out.extend_from_slice(&(body.len() as u32).to_le_bytes());
    out.extend_from_slice(&body);
    out
}

/// 增量帧解串器: 管道读到的字节流可能任意切分, push 进来按完整帧吐出。
#[derive(Default)]
pub struct FrameReader {
    buf: Vec<u8>,
}

impl FrameReader {
    pub fn new() -> Self {
        Self::default()
    }

    /// 喂入一段读到的字节。
    pub fn push(&mut self, bytes: &[u8]) {
        self.buf.extend_from_slice(bytes);
    }

    /// 取出一条完整帧 (消费掉); 没有完整帧时返回 None。
    /// 长度上限 64 MiB —— 配置帧最大也就几百 KB, 超限视为流损坏, 清空重同步。
    pub fn next_frame(&mut self) -> Option<Value> {
        loop {
            if self.buf.len() < 4 {
                return None;
            }
            let len = u32::from_le_bytes([self.buf[0], self.buf[1], self.buf[2], self.buf[3]])
                as usize;
            if len > 64 * 1024 * 1024 {
                self.buf.clear();
                return None;
            }
            if self.buf.len() < 4 + len {
                return None;
            }
            let body: Vec<u8> = self.buf.drain(..4 + len).skip(4).collect();
            match serde_json::from_slice::<Value>(&body) {
                Ok(v) => return Some(v),
                // 坏帧: 跳过继续 (下一帧边界由对端写序保证, 这里只丢这一帧)。
                Err(_) => continue,
            }
        }
    }
}

// ─────────────────────────────────────────────── 消息构造

/// 构造请求 (未签名)。
pub fn build_request(id: u64, method: &str, args: Value) -> Value {
    serde_json::json!({
        "id": id,
        "method": method,
        "args": args,
    })
}

/// 构造成功应答。
pub fn build_response_ok(id: u64, result: Value) -> Value {
    serde_json::json!({"id": id, "ok": true, "result": result})
}

/// 构造失败应答。
pub fn build_response_err(id: u64, error: &str) -> Value {
    serde_json::json!({"id": id, "ok": false, "error": error})
}

/// 构造服务端推送事件。
pub fn build_event(event: &str, data: Value) -> Value {
    serde_json::json!({"event": event, "data": data})
}

// ─────────────────────────────────────────────── 签名与令牌

/// 每用户令牌类型别名 (服务宿主与客户端桥共用)。
pub type HmacSha256Alias = Hmac<Sha256>;

/// 每用户令牌: HMAC-SHA256(key = MachineGuid, msg = SID 字符串)。
/// 纯函数 —— MachineGuid/SID 由调用方 (Windows FFI 侧) 取来喂入, 便于本机测试。
pub fn derive_token(machine_guid: &str, sid_string: &str) -> Hmac<Sha256> {
    let mut mac = Hmac::<Sha256>::new_from_slice(machine_guid.as_bytes())
        .expect("SHA256 key 长度恒合法");
    mac.update(sid_string.as_bytes());
    mac
}

/// 递归键排序 —— 签名输入的确定性规范化 (不依赖 serde_json 特性)。
fn canonicalize(value: &Value) -> Value {
    match value {
        Value::Object(map) => {
            let mut sorted: Vec<(&String, &Value)> = map.iter().collect();
            sorted.sort_by(|a, b| a.0.cmp(b.0));
            let mut out = Map::with_capacity(sorted.len());
            for (k, v) in sorted {
                out.insert(k.clone(), canonicalize(v));
            }
            Value::Object(out)
        }
        Value::Array(items) => Value::Array(items.iter().map(canonicalize).collect()),
        other => other.clone(),
    }
}

/// 签名输入 = 请求去掉 sig 字段后的规范化 JSON 字节。
fn signing_input(request: &Value) -> Vec<u8> {
    let mut clone = request.clone();
    if let Value::Object(map) = &mut clone {
        map.remove("sig");
    }
    serde_json::to_vec(&canonicalize(&clone)).unwrap_or_default()
}

fn to_hex(bytes: &[u8]) -> String {
    let mut s = String::with_capacity(bytes.len() * 2);
    for b in bytes {
        s.push_str(&format!("{b:02x}"));
    }
    s
}

/// 对请求帧签名 (就地写入 "sig")。
pub fn sign_request(token: &Hmac<Sha256>, request: &mut Value) {
    let input = signing_input(request);
    let mut mac = token.clone();
    mac.update(&input);
    if let Value::Object(map) = request {
        map.insert("sig".to_string(), Value::String(to_hex(&mac.finalize().into_bytes())));
    }
}

/// 校验请求帧签名 (常量时间比较由 hmac crate 保证)。
pub fn verify_request(token: &Hmac<Sha256>, request: &Value) -> bool {
    let Value::Object(map) = request else {
        return false;
    };
    let Some(sig_hex) = map.get("sig").and_then(Value::as_str) else {
        return false;
    };
    // 审查 MIN-1: 奇数长度会让 [i..i+2] 切片越界 panic (管道 SDDL 放行任何
    // 登录用户, 恶意帧可达)。先要求偶数长度; 非法 hex 字符由下方
    // from_str_radix 的 Err 拒绝。
    if sig_hex.len() % 2 != 0 {
        return false;
    }
    let Ok(sig_bytes) = (0..sig_hex.len())
        .step_by(2)
        .map(|i| u8::from_str_radix(&sig_hex[i..i + 2], 16))
        .collect::<Result<Vec<u8>, _>>()
    else {
        return false;
    };
    let input = signing_input(request);
    let mut mac = token.clone();
    mac.update(&input);
    mac.verify_slice(&sig_bytes).is_ok()
}

// ─────────────────────────────────────────────── 载荷编码

/// 配置字节 → base64 (JSON 内传输; 配置数百 KB, base64 膨胀 33% 可接受)。
pub fn encode_config_b64(config: &[u8]) -> String {
    base64::engine::general_purpose::STANDARD.encode(config)
}

/// base64 → 配置字节。
pub fn decode_config_b64(s: &str) -> Result<Vec<u8>, String> {
    base64::engine::general_purpose::STANDARD
        .decode(s)
        .map_err(|e| format!("配置 base64 解码失败: {e}"))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn frame_round_trip() {
        let msg = serde_json::json!({"id": 7, "method": M_PING, "args": {}});
        let frame = encode_frame(&msg);
        let mut reader = FrameReader::new();
        reader.push(&frame);
        assert_eq!(reader.next_frame(), Some(msg));
        assert_eq!(reader.next_frame(), None);
    }

    #[test]
    fn frame_splitted_and_batched() {
        let a = serde_json::json!({"id": 1, "ok": true, "result": {"x": 1}});
        let b = serde_json::json!({"event": E_ENGINE_EXITED, "data": {"code": 3}});
        let mut stream = encode_frame(&a);
        stream.extend_from_slice(&encode_frame(&b));
        // 逐字节喂入 —— 任意切分都必须还原出同样两条帧
        let mut reader = FrameReader::new();
        let mut got = Vec::new();
        for &byte in &stream {
            reader.push(&[byte]);
            while let Some(f) = reader.next_frame() {
                got.push(f);
            }
        }
        assert_eq!(got, vec![a, b]);
    }

    #[test]
    fn frame_oversize_resyncs() {
        let mut reader = FrameReader::new();
        // 伪长度 0xFFFFFFFF > 64MiB → 清缓冲
        reader.push(&0xFFFF_FFFFu32.to_le_bytes());
        reader.push(b"garbage");
        assert_eq!(reader.next_frame(), None);
        assert!(reader.buf.is_empty());
    }

    #[test]
    fn signature_is_key_order_independent() {
        let token = derive_token("guid-123", "S-1-5-21-100");
        let mut a = build_request(1, M_START_ENGINE, serde_json::json!({"api_secret": "s", "config_b64": "YQ=="}));
        let mut b = build_request(1, M_START_ENGINE, serde_json::json!({"config_b64": "YQ==", "api_secret": "s"}));
        sign_request(&token, &mut a);
        sign_request(&token, &mut b);
        assert_eq!(a["sig"], b["sig"], "键序不同签名必须一致");
        assert!(verify_request(&token, &a));
        assert!(verify_request(&token, &b));
    }

    #[test]
    fn signature_detects_tamper_and_wrong_token() {
        let token = derive_token("guid-123", "S-1-5-21-100");
        let mut req = build_request(1, M_STOP_ENGINE, serde_json::json!({}));
        sign_request(&token, &mut req);

        // 篡改 args → 验签失败
        let mut tampered = req.clone();
        tampered["args"] = serde_json::json!({"injected": true});
        assert!(!verify_request(&token, &tampered));

        // 别的用户令牌 (SID 不同) → 验签失败
        let other = derive_token("guid-123", "S-1-5-21-200");
        assert!(!verify_request(&other, &req));

        // 别的机器 (MachineGuid 不同) → 验签失败
        let other_machine = derive_token("guid-999", "S-1-5-21-100");
        assert!(!verify_request(&other_machine, &req));

        // 无 sig 字段 → 失败
        let no_sig = build_request(1, M_PING, serde_json::json!({}));
        assert!(!verify_request(&token, &no_sig));

        // 原帧 → 通过
        assert!(verify_request(&token, &req));
    }

    #[test]
    fn malformed_signature_fields_rejected() {
        // 审查 MIN-1 回归: 奇数长度 hex 曾让 [i..i+2] 切片越界 panic
        // (管道放行任何登录用户, 恶意帧可达) —— 必须返 false 不 panic。
        let token = derive_token("guid-123", "S-1-5-21-100");
        let mut req = build_request(1, M_PING, serde_json::json!({}));

        req["sig"] = serde_json::json!("abc"); // 奇数长度
        assert!(!verify_request(&token, &req));

        req["sig"] = serde_json::json!("0"); // 奇数长度 = 1
        assert!(!verify_request(&token, &req));

        req["sig"] = serde_json::json!(""); // 空 → verify_slice 空切片失败
        assert!(!verify_request(&token, &req));

        req["sig"] = serde_json::json!("zz"); // 偶数但非法 hex 字符
        assert!(!verify_request(&token, &req));
    }

    #[test]
    fn derive_token_deterministic_and_salted() {
        let t1 = derive_token("g", "S-1");
        let t2 = derive_token("g", "S-1");
        let t3 = derive_token("g", "S-2");
        let msg = b"probe";
        let mut m1 = t1.clone();
        m1.update(msg);
        let mut m2 = t2.clone();
        m2.update(msg);
        let mut m3 = t3.clone();
        m3.update(msg);
        let o1 = m1.finalize().into_bytes();
        let o2 = m2.finalize().into_bytes();
        let o3 = m3.finalize().into_bytes();
        assert_eq!(o1, o2);
        assert_ne!(o1, o3);
    }

    #[test]
    fn config_b64_round_trip_including_binary() {
        let raw: Vec<u8> = (0u32..=255).map(|b| b as u8).collect();
        let encoded = encode_config_b64(&raw);
        assert_eq!(decode_config_b64(&encoded).unwrap(), raw);
        assert!(decode_config_b64("!!bad!!").is_err());
    }

    #[test]
    fn message_shapes_have_required_fields() {
        let req = build_request(9, M_ENGINE_STATUS, serde_json::json!({}));
        assert_eq!(req["id"], 9);
        assert_eq!(req["method"], M_ENGINE_STATUS);
        let ok = build_response_ok(9, serde_json::json!({"running": true}));
        assert_eq!(ok["ok"], true);
        let err = build_response_err(9, "炸了");
        assert_eq!(err["ok"], false);
        assert_eq!(err["error"], "炸了");
        let ev = build_event(E_ENGINE_EXITED, serde_json::json!({"code": 1}));
        assert_eq!(ev["event"], E_ENGINE_EXITED);
    }
}