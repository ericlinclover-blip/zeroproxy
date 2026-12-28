//! rpc —— 客户端 ↔ 常驻服务的命名管道协议 (纯逻辑 + Win32 Overlapped 管道 I/O 原语)。
//!
//! 帧格式: `[u32 LE 长度][UTF-8 JSON]`, 长度不含前缀本身。JSON 消息三形态:
//! - 请求  `{"id": u64, "method": str, "args": obj, "sig": hex}`   (客户端 → 服务)
//! - 应答  `{"id": u64, "ok": bool, "result"?: obj, "error"?: str}` (服务 → 客户端)
//! - 事件  `{"event": str, "data": obj}`                            (服务 → 客户端推送)
//!
//! 鉴权 (P0-02): 安装时为目标用户 SID 生成 32 字节密码学随机密钥, 落盘至
//! `%PROGRAMDATA%\ZeroProxy\rpc-auth\<SID>.key` (ACL 仅 SYSTEM/Administrators/该用户 SID 可读),
//! 退役全局可读的 MachineGuid 派生。每个请求帧带 sig = HMAC-SHA256(32B 密钥, 规范化请求)。
//! 密钥值绝不写入日志或错误文案。

use base64::Engine as _;
use hmac::{Hmac, Mac};
use serde_json::{Map, Value};
use sha2::Sha256;

/// 管道名 (全局命名空间, 跨会话可达)。
pub const PIPE_NAME: &str = r"\\.\pipe\zeroproxy-rpc";

/// 协议版本 —— 握手 ping 应答携带, 版本不符时客户端降级子进程模式。
pub const PROTOCOL_VERSION: u32 = 1;

/// 每用户随机鉴权密钥字节长度 (256-bit)。
pub const RPC_KEY_LEN: usize = 32;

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
                Err(_) => continue,
            }
        }
    }
}

// ─────────────────────────────────────────────── 消息构造

pub fn build_request(id: u64, method: &str, args: Value) -> Value {
    serde_json::json!({
        "id": id,
        "method": method,
        "args": args,
    })
}

pub fn build_response_ok(id: u64, result: Value) -> Value {
    serde_json::json!({"id": id, "ok": true, "result": result})
}

pub fn build_response_err(id: u64, error: &str) -> Value {
    serde_json::json!({"id": id, "ok": false, "error": error})
}

pub fn build_event(event: &str, data: Value) -> Value {
    serde_json::json!({"event": event, "data": data})
}

// ─────────────────────────────────────────────── 签名与随机密钥令牌 (P0-02)

/// 每用户令牌类型别名 (服务宿主与客户端桥共用)。
pub type HmacSha256Alias = Hmac<Sha256>;

/// 校验 Windows SID 字符串格式 (`S-1-<digits>-...`), 杜绝路径穿越或 SDDL 注入。
pub fn is_valid_sid(sid: &str) -> bool {
    let Some(rest) = sid.strip_prefix("S-1-") else {
        return false;
    };
    if rest.is_empty() || rest.len() > 128 {
        return false;
    }
    rest.split('-')
        .all(|seg| !seg.is_empty() && seg.bytes().all(|b| b.is_ascii_digit()))
}

/// 由 32 字节随机密钥构造每用户 HMAC-SHA256 令牌 (P0-02: 退役 MachineGuid 派生)。
pub fn token_from_secret(secret: &[u8]) -> Result<Hmac<Sha256>, String> {
    if secret.len() < RPC_KEY_LEN {
        return Err("RPC 鉴权密钥长度不足".to_string());
    }
    Hmac::<Sha256>::new_from_slice(secret).map_err(|_| "RPC 鉴权密钥初始化失败".to_string())
}

/// 编码 32 字节密钥为 64 字符小写 hex (供落盘写文件, 绝不打印到日志)。
pub fn encode_key_hex(secret: &[u8; RPC_KEY_LEN]) -> String {
    to_hex(secret)
}

/// 解析 64 字符 hex 密钥文件为 32 字节数组。
pub fn decode_key_hex(raw: &str) -> Result<[u8; RPC_KEY_LEN], String> {
    let trimmed = raw.trim();
    if trimmed.len() != RPC_KEY_LEN * 2 || !trimmed.bytes().all(|b| b.is_ascii_hexdigit()) {
        return Err("RPC 鉴权密钥格式无效".to_string());
    }
    let mut out = [0u8; RPC_KEY_LEN];
    for (idx, slot) in out.iter_mut().enumerate() {
        let pos = idx * 2;
        *slot = u8::from_str_radix(&trimmed[pos..pos + 2], 16)
            .map_err(|_| "RPC 鉴权密钥解析失败".to_string())?;
    }
    Ok(out)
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
        map.insert(
            "sig".to_string(),
            Value::String(to_hex(&mac.finalize().into_bytes())),
        );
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
    // 必须校验 is_ascii() 与精确长度 (HMAC-SHA256 = 64 hex 字符):
    // 否则含多字节 UTF-8 字符的偶数长度 sig (如 "你好") 会在 &sig_hex[i..i + 2] 触发
    // char boundary panic, 在 release(abort) 下直接击溃 SYSTEM 常驻服务。
    if sig_hex.len() != RPC_KEY_LEN * 2 || !sig_hex.is_ascii() {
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

pub fn encode_config_b64(config: &[u8]) -> String {
    base64::engine::general_purpose::STANDARD.encode(config)
}

pub fn decode_config_b64(s: &str) -> Result<Vec<u8>, String> {
    base64::engine::general_purpose::STANDARD
        .decode(s)
        .map_err(|e| format!("配置 base64 解码失败: {e}"))
}

// ─────────────────────────────────────────────── Win32 Overlapped 管道 I/O 原语 (P0-04 + P1-21)

/// 服务端与客户端共享的异步 (FILE_FLAG_OVERLAPPED) 命名管道原语:
/// 每次 ReadFile / WriteFile / ConnectNamedPipe 使用独立的 OVERLAPPED + 手动重置 Event,
/// 彻底消除同步句柄上双线程并发 ReadFile + WriteFile 引发的 Windows 内核排他锁死锁 (P0-04);
/// 并把 ConnectNamedPipe 的 ERROR_PIPE_CONNECTED (535) 正确视为成功连接 (P1-21)。
#[cfg(windows)]
pub mod win_pipe {
    use core::ffi::c_void;

    pub const FILE_FLAG_OVERLAPPED: u32 = 0x4000_0000;
    pub const ERROR_PIPE_CONNECTED: u32 = 535;
    pub const ERROR_IO_PENDING: u32 = 997;

    #[repr(C)]
    #[derive(Default)]
    pub struct Overlapped {
        pub internal: usize,
        pub internal_high: usize,
        pub offset: u32,
        pub offset_high: u32,
        pub h_event: isize,
    }

    #[link(name = "kernel32")]
    unsafe extern "system" {
        fn CreateEventW(
            lp_event_attributes: *const c_void,
            b_manual_reset: i32,
            b_initial_state: i32,
            lp_name: *const u16,
        ) -> isize;
        fn ReadFile(
            h_file: isize,
            lp_buffer: *mut u8,
            n_number_of_bytes_to_read: u32,
            lp_number_of_bytes_read: *mut u32,
            lp_overlapped: *mut Overlapped,
        ) -> i32;
        fn WriteFile(
            h_file: isize,
            lp_buffer: *const u8,
            n_number_of_bytes_to_write: u32,
            lp_number_of_bytes_written: *mut u32,
            lp_overlapped: *mut Overlapped,
        ) -> i32;
        fn ConnectNamedPipe(h_named_pipe: isize, lp_overlapped: *mut Overlapped) -> i32;
        fn GetOverlappedResult(
            h_file: isize,
            lp_overlapped: *mut Overlapped,
            lp_number_of_bytes_transferred: *mut u32,
            b_wait: i32,
        ) -> i32;
        fn CancelIoEx(h_file: isize, lp_overlapped: *const Overlapped) -> i32;
        fn CloseHandle(h_object: isize) -> i32;
        fn GetLastError() -> u32;
    }

    struct EventGuard(isize);

    impl EventGuard {
        fn create() -> Result<Self, u32> {
            let h = unsafe { CreateEventW(core::ptr::null(), 1, 0, core::ptr::null()) };
            if h == 0 || h == -1 {
                return Err(unsafe { GetLastError() });
            }
            Ok(Self(h))
        }
        fn raw(&self) -> isize {
            self.0
        }
    }

    impl Drop for EventGuard {
        fn drop(&mut self) {
            if self.0 != 0 && self.0 != -1 {
                unsafe {
                    CloseHandle(self.0);
                }
            }
        }
    }

    /// 取消句柄上所有挂起的 Overlapped I/O (关闭句柄前调用, 立刻唤醒阻塞的 read_loop)。
    pub fn cancel_io_ex(handle: isize) {
        if handle != 0 && handle != -1 {
            unsafe {
                CancelIoEx(handle, core::ptr::null());
            }
        }
    }

    /// Overlapped ConnectNamedPipe: 正确处理 ERROR_PIPE_CONNECTED (535) 与 ERROR_IO_PENDING (997)。
    pub fn overlapped_connect_named_pipe(pipe: isize) -> Result<(), u32> {
        let ev = EventGuard::create()?;
        let mut ov = Overlapped {
            h_event: ev.raw(),
            ..Overlapped::default()
        };
        let ok = unsafe { ConnectNamedPipe(pipe, &mut ov) };
        if ok != 0 {
            return Ok(());
        }
        let err = unsafe { GetLastError() };
        if err == ERROR_PIPE_CONNECTED {
            return Ok(());
        }
        if err == ERROR_IO_PENDING {
            let mut transferred = 0u32;
            let res = unsafe { GetOverlappedResult(pipe, &mut ov, &mut transferred, 1) };
            if res != 0 {
                return Ok(());
            }
            return Err(unsafe { GetLastError() });
        }
        Err(err)
    }

    /// Overlapped ReadFile: 与同句柄上的 WriteFile 完全并行无死锁。
    pub fn overlapped_read(handle: isize, buf: &mut [u8]) -> Result<usize, u32> {
        let ev = EventGuard::create()?;
        let mut ov = Overlapped {
            h_event: ev.raw(),
            ..Overlapped::default()
        };
        let mut transferred = 0u32;
        let ok = unsafe {
            ReadFile(
                handle,
                buf.as_mut_ptr(),
                buf.len() as u32,
                &mut transferred,
                &mut ov,
            )
        };
        if ok != 0 {
            return Ok(transferred as usize);
        }
        let err = unsafe { GetLastError() };
        if err == ERROR_IO_PENDING {
            let res = unsafe { GetOverlappedResult(handle, &mut ov, &mut transferred, 1) };
            if res != 0 {
                return Ok(transferred as usize);
            }
            return Err(unsafe { GetLastError() });
        }
        Err(err)
    }

    /// Overlapped WriteFile 循环写满整帧: 与同句柄上的 ReadFile 完全并行无死锁。
    pub fn overlapped_write_all(handle: isize, data: &[u8]) -> Result<(), u32> {
        let mut offset = 0usize;
        while offset < data.len() {
            let ev = EventGuard::create()?;
            let mut ov = Overlapped {
                h_event: ev.raw(),
                ..Overlapped::default()
            };
            let chunk = &data[offset..];
            let mut written = 0u32;
            let ok = unsafe {
                WriteFile(
                    handle,
                    chunk.as_ptr(),
                    chunk.len() as u32,
                    &mut written,
                    &mut ov,
                )
            };
            if ok != 0 {
                if written == 0 {
                    return Err(unsafe { GetLastError() });
                }
                offset += written as usize;
                continue;
            }
            let err = unsafe { GetLastError() };
            if err == ERROR_IO_PENDING {
                let res = unsafe { GetOverlappedResult(handle, &mut ov, &mut written, 1) };
                if res == 0 || written == 0 {
                    return Err(unsafe { GetLastError() });
                }
                offset += written as usize;
                continue;
            }
            return Err(err);
        }
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn test_token(seed: u8) -> Hmac<Sha256> {
        let secret = [seed; RPC_KEY_LEN];
        token_from_secret(&secret).unwrap()
    }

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
        reader.push(&0xFFFF_FFFFu32.to_le_bytes());
        reader.push(b"garbage");
        assert_eq!(reader.next_frame(), None);
        assert!(reader.buf.is_empty());
    }

    #[test]
    fn signature_is_key_order_independent() {
        let token = test_token(0x42);
        let mut a = build_request(
            1,
            M_START_ENGINE,
            serde_json::json!({"api_secret": "s", "config_b64": "YQ=="}),
        );
        let mut b = build_request(
            1,
            M_START_ENGINE,
            serde_json::json!({"config_b64": "YQ==", "api_secret": "s"}),
        );
        sign_request(&token, &mut a);
        sign_request(&token, &mut b);
        assert_eq!(a["sig"], b["sig"], "键序不同签名必须一致");
        assert!(verify_request(&token, &a));
        assert!(verify_request(&token, &b));
    }

    #[test]
    fn signature_detects_tamper_and_wrong_secret() {
        let token = test_token(0x11);
        let mut req = build_request(1, M_STOP_ENGINE, serde_json::json!({}));
        sign_request(&token, &mut req);

        let mut tampered = req.clone();
        tampered["args"] = serde_json::json!({"injected": true});
        assert!(!verify_request(&token, &tampered));

        let other = test_token(0x22);
        assert!(!verify_request(&other, &req));

        let no_sig = build_request(1, M_PING, serde_json::json!({}));
        assert!(!verify_request(&token, &no_sig));

        assert!(verify_request(&token, &req));
    }

    #[test]
    fn malformed_signature_fields_rejected() {
        let token = test_token(0x33);
        let mut req = build_request(1, M_PING, serde_json::json!({}));

        req["sig"] = serde_json::json!("abc");
        assert!(!verify_request(&token, &req));
        req["sig"] = serde_json::json!("0");
        assert!(!verify_request(&token, &req));
        req["sig"] = serde_json::json!("");
        assert!(!verify_request(&token, &req));
        req["sig"] = serde_json::json!("zz");
        assert!(!verify_request(&token, &req));
        // 回归: 多字节 UTF-8 字符的偶数长度/64字节 sig 不得 panic 击溃 SYSTEM 服务
        req["sig"] = serde_json::json!("你好");
        assert!(!verify_request(&token, &req));
        req["sig"] = serde_json::json!("你".repeat(21) + "a"); // 64 bytes, non-ASCII
        assert!(!verify_request(&token, &req));
    }

    #[test]
    fn key_hex_roundtrip_and_sid_validation() {
        let raw = [0xABu8; RPC_KEY_LEN];
        let hex = encode_key_hex(&raw);
        assert_eq!(hex.len(), 64);
        assert_eq!(decode_key_hex(&format!("  {hex}\n")).unwrap(), raw);
        assert!(decode_key_hex("short").is_err());
        assert!(decode_key_hex(&"z".repeat(64)).is_err());
        assert!(token_from_secret(&[0u8; 16]).is_err());

        assert!(is_valid_sid("S-1-5-21-3623811015-3361044348-30300820-1013"));
        assert!(is_valid_sid("S-1-5-18"));
        assert!(!is_valid_sid("../evil"));
        assert!(!is_valid_sid("S-1-5-21;injected"));
        assert!(!is_valid_sid(""));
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
