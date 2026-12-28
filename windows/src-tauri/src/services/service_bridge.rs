//! service_bridge —— 客户端侧管道桥 (常驻服务通信的唯一入口)。
//!
//! 形态: 一条持久 Overlapped 命名管道连接 (FILE_FLAG_OVERLAPPED, P0-04) + 读线程
//! (应答按 id 投递 + engine_exited 事件分发) + 同步 call() (写帧 → 等应答, 超时/断线自动重连一次)。
//!
//! 鉴权 (P0-02): 读取安装时落盘于 `%PROGRAMDATA%\ZeroProxy\rpc-auth\<SID>.key` 的
//! 32 字节每用户随机密钥 (ACL 仅该用户 SID + SYSTEM 可读), 构造 HMAC-SHA256 令牌逐帧验签。
//! 密钥值绝不写入日志。
//!
//! 降级: 服务离线或密钥文件未就绪 → probe() 恒 false → 引擎走子进程模式。

use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::{Arc, Mutex};

use serde_json::{json, Value};

use crate::services::rpc::{self, HmacSha256Alias};
use crate::services::service_host;

/// 引擎意外退出事件回调: (退出码, 会话 id)。
pub type ExitEventCallback = Arc<dyn Fn(i32, String) + Send + Sync>;

/// call() 默认超时 —— 普通 RPC (ping / status / stop_engine)。
const CALL_TIMEOUT_SECS: u64 = 20;

/// start_engine RPC 专用超时 —— 覆盖服务端 PORT_DRAIN_TIMEOUT (60s) + sing-box check + spawn。
const START_ENGINE_TIMEOUT_SECS: u64 = 75;

/// 持有 Windows 命名管道句柄的引用计数守卫:
/// 仅当最后一个持有者 (Conn / in-flight write / read_loop) 全部退出后才 CloseHandle,
/// 彻底杜绝 disconnect() 关闭句柄与并发 ReadFile/WriteFile 撞车的 Use-After-Close。
struct PipeHandle(isize);

impl PipeHandle {
    #[cfg(windows)]
    fn new(handle: isize) -> Self {
        Self(handle)
    }

    fn raw(&self) -> isize {
        self.0
    }
}

impl Drop for PipeHandle {
    fn drop(&mut self) {
        if self.0 != 0 && self.0 != win::INVALID_HANDLE_VALUE {
            win::cancel_io(self.0);
            unsafe {
                win::close_handle(self.0);
            }
        }
    }
}

pub struct ServiceBridge {
    inner: Arc<BridgeInner>,
}

struct BridgeInner {
    /// 缓存的每用户随机密钥令牌 (懒加载: 服务在客户端启动后才安装时也能自动恢复)。
    token: Mutex<Option<HmacSha256Alias>>,
    /// 当前连接 (None = 未连接)。
    conn: Mutex<Option<Conn>>,
    /// 串行化重连过程, 防止多线程 (8s probe + 心跳 + 连接) 并发打开/互相顶掉管道。
    reconnect_lock: Mutex<()>,
    /// 读线程断开标记 (EOF/坏帧流) —— probe/call 据此判断连接已死。
    disconnected: Arc<AtomicBool>,
    /// 当前连接纪元 (conn_id) —— 防旧读线程迟到置位错杀新连接。
    #[allow(dead_code)]
    current_conn: AtomicU64,
    /// 缓存的在线状态 (StateView.service_online 数据源)。
    online: AtomicBool,
    /// 最近一次探测失败原因 (供一键修复与排障面板回显真实原因)。
    last_probe_error: Mutex<Option<String>>,
    /// 服务 ping 应答里的 work_dir (%PROGRAMDATA%\ZeroProxy)。
    work_dir: Mutex<Option<PathBuf>>,
    exit_cb: Mutex<Option<ExitEventCallback>>,
    next_id: AtomicU64,
}

struct Conn {
    handle: Arc<PipeHandle>,
    conn_id: u64,
    write_lock: Arc<Mutex<()>>,
    closed: Arc<AtomicBool>,
    pending: Arc<Mutex<std::collections::HashMap<u64, std::sync::mpsc::Sender<Value>>>>,
}

/// 解包服务端 RPC 应答信封: `{"id": u64, "ok": true, "result": obj}` → `Ok(result)`，
/// `{"id": u64, "ok": false, "error": str}` → `Err(error)`。
/// 历史缺陷根因: 旧代码未解包直接把外层信封返回给调用方，导致 `probe()` 查 `v["protocol"]`、
/// `start_engine()` 查 `v["generation"]`、`stop_engine()` 查 `v["stopped"]` 全部恒为 None。
pub fn unwrap_rpc_response(frame: &Value) -> Result<Value, String> {
    let Some(ok) = frame.get("ok").and_then(Value::as_bool) else {
        return Err("服务应答格式无效（缺少 ok 字段）".to_string());
    };
    if ok {
        Ok(frame.get("result").cloned().unwrap_or_else(|| json!({})))
    } else {
        let msg = frame
            .get("error")
            .and_then(Value::as_str)
            .map(str::trim)
            .filter(|s| !s.is_empty())
            .unwrap_or("后台服务返回未指明错误");
        Err(msg.to_string())
    }
}

/// 校验解包后的 ping result 负载并提取服务 work_dir。
pub fn parse_ping_result(result: &Value) -> Result<Option<PathBuf>, String> {
    let proto = result.get("protocol").and_then(Value::as_u64);
    if proto != Some(rpc::PROTOCOL_VERSION as u64) {
        return Err(format!(
            "后台服务协议版本不匹配（期望 v{}，实际 {:?}）",
            rpc::PROTOCOL_VERSION,
            proto
        ));
    }
    let work_dir = result
        .get("work_dir")
        .and_then(Value::as_str)
        .filter(|s| !s.trim().is_empty())
        .map(PathBuf::from);
    Ok(work_dir)
}

fn load_current_user_token_detailed() -> Result<HmacSha256Alias, String> {
    let sid = service_host::current_user_sid_string()
        .ok_or_else(|| "无法获取当前登录用户 SID".to_string())?;
    let work_dir = service_host::service_work_dir();
    let secret = service_host::load_rpc_key_for_sid(&work_dir, &sid)?;
    rpc::token_from_secret(&secret)
}

impl ServiceBridge {
    /// 构造 (不连接)。密钥文件尚未就绪时先为 None, 后续 probe/reconnect 懒加载。
    pub fn new() -> Self {
        let token = load_current_user_token_detailed().ok();
        if token.is_none() {
            log::warn!("服务 RPC 密钥未就绪 —— 桥暂离线, 引擎走子进程模式 (安装服务后自动重探)");
        }
        Self {
            inner: Arc::new(BridgeInner {
                token: Mutex::new(token),
                conn: Mutex::new(None),
                reconnect_lock: Mutex::new(()),
                disconnected: Arc::new(AtomicBool::new(false)),
                current_conn: AtomicU64::new(0),
                online: AtomicBool::new(false),
                last_probe_error: Mutex::new(None),
                work_dir: Mutex::new(None),
                exit_cb: Mutex::new(None),
                next_id: AtomicU64::new(0),
            }),
        }
    }

    fn ensure_token(&self) -> Result<HmacSha256Alias, String> {
        {
            let guard = self.inner.token.lock().unwrap_or_else(|e| e.into_inner());
            if let Some(tok) = guard.as_ref() {
                return Ok(tok.clone());
            }
        }
        let tok = load_current_user_token_detailed()?;
        *self.inner.token.lock().unwrap_or_else(|e| e.into_inner()) = Some(tok.clone());
        Ok(tok)
    }

    /// 清除旧连接与缓存密钥令牌 (在「一键修复」重装服务并轮换密钥后必须先调用)。
    pub fn reset_for_reprobe(&self) {
        self.disconnect();
        *self.inner.token.lock().unwrap_or_else(|e| e.into_inner()) = None;
    }

    pub fn last_probe_error(&self) -> Option<String> {
        self.inner
            .last_probe_error
            .lock()
            .unwrap_or_else(|e| e.into_inner())
            .clone()
    }

    pub fn set_exit_callback(&self, cb: ExitEventCallback) {
        *self.inner.exit_cb.lock().unwrap_or_else(|e| e.into_inner()) = Some(cb);
    }

    pub fn online(&self) -> bool {
        self.inner.online.load(Ordering::SeqCst)
    }

    pub fn service_work_dir(&self) -> Option<PathBuf> {
        self.inner
            .work_dir
            .lock()
            .unwrap_or_else(|e| e.into_inner())
            .clone()
    }

    /// 探测: 连接 + ping，并返回具体失败原因。
    /// 若首次调用因密钥轮换/连接失效失败，自动断链并刷新密钥后重试一次。
    pub fn probe_detailed(&self) -> Result<(), String> {
        let first = self.call_once(rpc::M_PING, json!({}), 3);
        let outcome = match first {
            Ok(v) => Ok(v),
            Err(ref e) if e.contains("服务应答超时") => first,
            Err(_) => {
                self.reset_for_reprobe();
                self.call_once(rpc::M_PING, json!({}), 3)
            }
        };
        match outcome {
            Ok(v) => match parse_ping_result(&v) {
                Ok(dir) => {
                    if let Some(d) = dir {
                        *self.inner.work_dir.lock().unwrap_or_else(|e| e.into_inner()) = Some(d);
                    }
                    self.inner.online.store(true, Ordering::SeqCst);
                    *self
                        .inner
                        .last_probe_error
                        .lock()
                        .unwrap_or_else(|e| e.into_inner()) = None;
                    Ok(())
                }
                Err(e) => {
                    self.inner.online.store(false, Ordering::SeqCst);
                    *self
                        .inner
                        .last_probe_error
                        .lock()
                        .unwrap_or_else(|e| e.into_inner()) = Some(e.clone());
                    log::warn!("服务管道探测协议校验失败: {e}");
                    Err(e)
                }
            },
            Err(e) if e.contains("服务应答超时") && self.inner.online.load(Ordering::SeqCst) => {
                // OBS-a: 服务已在线但因 sing-box check 暂忙时保持在线态, 下一 tick 复探
                Ok(())
            }
            Err(e) => {
                self.inner.online.store(false, Ordering::SeqCst);
                *self
                    .inner
                    .last_probe_error
                    .lock()
                    .unwrap_or_else(|e| e.into_inner()) = Some(e.clone());
                log::warn!("服务管道探测失败: {e}");
                Err(e)
            }
        }
    }

    /// 探测: 连接 + ping。成功 → online=true 并缓存 work_dir; 失败 → false。
    pub fn probe(&self) -> bool {
        self.probe_detailed().is_ok()
    }

    /// 同步 RPC (默认超时 CALL_TIMEOUT_SECS)。非超时失败自动重连(并刷新密钥)重试一次。
    pub fn call(&self, method: &str, args: Value) -> Result<Value, String> {
        self.call_with_timeout(method, args, CALL_TIMEOUT_SECS, true)
    }

    fn call_with_timeout(
        &self,
        method: &str,
        args: Value,
        timeout_secs: u64,
        retry_on_timeout: bool,
    ) -> Result<Value, String> {
        match self.call_once(method, args.clone(), timeout_secs) {
            Ok(v) => Ok(v),
            Err(first) => {
                if !retry_on_timeout && first.contains("服务应答超时") {
                    return Err(first);
                }
                self.disconnect();
                // 服务重装可能轮换密钥文件, 重连前清缓存重读一次
                *self.inner.token.lock().unwrap_or_else(|e| e.into_inner()) = None;
                self.call_once(method, args, timeout_secs)
                    .map_err(|second| {
                        // 重连后若收到明确的服务端业务错误 (而非底层传输/超时错误), 优先暴露真实原因
                        let second_is_transport = second.contains("管道")
                            || second.contains("服务应答超时")
                            || second.contains("连接");
                        if second_is_transport {
                            first
                        } else {
                            second
                        }
                    })
            }
        }
    }

    pub fn engine_running(&self) -> Option<bool> {
        match self.call(rpc::M_ENGINE_STATUS, json!({})) {
            Ok(v) => v.get("running").and_then(Value::as_bool),
            Err(_) => None,
        }
    }

    pub fn stop_engine(&self) -> bool {
        match self.call(rpc::M_STOP_ENGINE, json!({})) {
            Ok(v) => v.get("stopped").and_then(Value::as_bool).unwrap_or(false),
            Err(_) => false,
        }
    }

    pub fn start_engine(&self, config_b64: &str, session: &str) -> Result<u64, String> {
        // start_engine 含服务端端口 drain + sing-box check, 给足超时且不在超时时盲目二次启动
        let v = self.call_with_timeout(
            rpc::M_START_ENGINE,
            json!({ "config_b64": config_b64, "session": session }),
            START_ENGINE_TIMEOUT_SECS,
            false,
        )?;
        v.get("generation")
            .and_then(Value::as_u64)
            .ok_or_else(|| "服务应答缺少 generation".to_string())
    }

    fn call_once(&self, method: &str, args: Value, timeout_secs: u64) -> Result<Value, String> {
        let token = self.ensure_token()?;
        let conn = self.ensure_connected()?;

        let id = self.inner.next_id.fetch_add(1, Ordering::SeqCst) + 1;
        let mut request = rpc::build_request(id, method, args);
        rpc::sign_request(&token, &mut request);
        let frame = rpc::encode_frame(&request);

        let (tx, rx) = std::sync::mpsc::channel();
        conn.pending
            .lock()
            .unwrap_or_else(|e| e.into_inner())
            .insert(id, tx);

        if conn.closed.load(Ordering::SeqCst)
            || self.inner.current_conn.load(Ordering::SeqCst) != conn.conn_id
        {
            self.forget_pending(&conn, id);
            return Err("连接已被替换 (陈旧帧丢弃)".to_string());
        }

        // 写帧 (Overlapped WriteFile, 与 read_loop 的 Overlapped ReadFile 并行无死锁, P0-04)
        {
            let write_guard = conn.write_lock.lock().unwrap_or_else(|e| e.into_inner());
            if conn.closed.load(Ordering::SeqCst)
                || self.inner.current_conn.load(Ordering::SeqCst) != conn.conn_id
            {
                drop(write_guard);
                self.forget_pending(&conn, id);
                return Err("连接已关闭 (陈旧帧丢弃)".to_string());
            }
            if let Err(err) = win::write_all(conn.handle.raw(), &frame) {
                drop(write_guard);
                self.forget_pending(&conn, id);
                return Err(format!("管道写入失败 (err {err})"));
            }
            if conn.closed.load(Ordering::SeqCst)
                || self.inner.current_conn.load(Ordering::SeqCst) != conn.conn_id
            {
                drop(write_guard);
                self.forget_pending(&conn, id);
                return Err("连接在写入期间被替换 (陈旧帧丢弃)".to_string());
            }
        }

        let deadline = std::time::Instant::now() + std::time::Duration::from_secs(timeout_secs);
        loop {
            let remaining = deadline.saturating_duration_since(std::time::Instant::now());
            if remaining.is_zero() {
                self.forget_pending(&conn, id);
                return Err(format!("服务应答超时 ({timeout_secs}s)"));
            }
            match rx.recv_timeout(remaining.min(std::time::Duration::from_millis(500))) {
                Ok(value) => return unwrap_rpc_response(&value),
                Err(std::sync::mpsc::RecvTimeoutError::Disconnected) => {
                    self.forget_pending(&conn, id);
                    self.inner.disconnected.store(true, Ordering::SeqCst);
                    return Err("管道读线程已断开".to_string());
                }
                Err(std::sync::mpsc::RecvTimeoutError::Timeout) => {
                    if self.inner.disconnected.load(Ordering::SeqCst) {
                        self.forget_pending(&conn, id);
                        return Err("服务连接已断开".to_string());
                    }
                    if conn.closed.load(Ordering::SeqCst)
                        || self.inner.current_conn.load(Ordering::SeqCst) != conn.conn_id
                    {
                        self.forget_pending(&conn, id);
                        return Err("连接已被替换 (陈旧等待丢弃)".to_string());
                    }
                }
            }
        }
    }

    fn forget_pending(&self, conn: &Conn, id: u64) {
        conn.pending
            .lock()
            .unwrap_or_else(|e| e.into_inner())
            .remove(&id);
    }

    fn ensure_connected(&self) -> Result<Conn, String> {
        {
            let guard = self.inner.conn.lock().unwrap_or_else(|e| e.into_inner());
            if let Some(conn) = guard.as_ref() {
                if !self.inner.disconnected.load(Ordering::SeqCst)
                    && !conn.closed.load(Ordering::SeqCst)
                {
                    return Ok(clone_conn(conn));
                }
            }
        }
        // 串行化重连 + 锁内复查, 避免多线程同时建连互相覆盖旧连接
        let _reconn = self
            .inner
            .reconnect_lock
            .lock()
            .unwrap_or_else(|e| e.into_inner());
        {
            let guard = self.inner.conn.lock().unwrap_or_else(|e| e.into_inner());
            if let Some(conn) = guard.as_ref() {
                if !self.inner.disconnected.load(Ordering::SeqCst)
                    && !conn.closed.load(Ordering::SeqCst)
                {
                    return Ok(clone_conn(conn));
                }
            }
        }
        self.reconnect()?;
        let guard = self.inner.conn.lock().unwrap_or_else(|e| e.into_inner());
        guard
            .as_ref()
            .map(clone_conn)
            .ok_or_else(|| "重连后连接缺失".to_string())
    }

    fn reconnect(&self) -> Result<(), String> {
        self.disconnect();
        #[cfg(windows)]
        {
            let mut handle = win::INVALID_HANDLE_VALUE;
            let mut last_err = 0u32;
            for attempt in 0..3 {
                handle = unsafe {
                    win::create_file(
                        rpc::PIPE_NAME,
                        win::GENERIC_READ | win::GENERIC_WRITE,
                        win::OPEN_EXISTING,
                    )
                };
                if handle != win::INVALID_HANDLE_VALUE {
                    break;
                }
                last_err = unsafe { win::last_error() };
                if last_err == win::ERROR_PIPE_BUSY && attempt < 2 {
                    unsafe {
                        win::wait_named_pipe(rpc::PIPE_NAME, 1500);
                    }
                    continue;
                }
                break;
            }
            if handle == win::INVALID_HANDLE_VALUE {
                let hint = match last_err {
                    2 => "服务尚未建立管道或未运行",
                    5 => "管道访问权限被拒绝",
                    231 => "服务管道正忙",
                    _ => "服务未运行或管道不可达",
                };
                return Err(format!("服务管道不可达 (err {last_err}，{hint})"));
            }
            let conn_id = self.inner.next_id.fetch_add(1, Ordering::SeqCst) + 1;
            self.inner.current_conn.store(conn_id, Ordering::SeqCst);
            self.inner.disconnected.store(false, Ordering::SeqCst);
            let pipe_handle = Arc::new(PipeHandle::new(handle));
            let closed = Arc::new(AtomicBool::new(false));
            let conn = Conn {
                handle: Arc::clone(&pipe_handle),
                conn_id,
                write_lock: Arc::new(Mutex::new(())),
                closed: Arc::clone(&closed),
                pending: Arc::new(Mutex::new(std::collections::HashMap::new())),
            };
            let pending = Arc::clone(&conn.pending);
            let inner = Arc::clone(&self.inner);
            std::thread::spawn(move || {
                read_loop(pipe_handle, closed, pending, inner, conn_id);
            });
            *self.inner.conn.lock().unwrap_or_else(|e| e.into_inner()) = Some(conn);
            Ok(())
        }
        #[cfg(not(windows))]
        {
            Err("服务管道仅 Windows 支持。".to_string())
        }
    }

    fn disconnect(&self) {
        let old = self
            .inner
            .conn
            .lock()
            .unwrap_or_else(|e| e.into_inner())
            .take();
        if let Some(conn) = old {
            conn.closed.store(true, Ordering::SeqCst);
            // P0-04 + 句柄生命周期守卫: 仅 CancelIoEx 立即唤醒挂起的 Overlapped ReadFile/WriteFile,
            // 真正的 CloseHandle 交由 Arc<PipeHandle> 在所有并发线程退出后自动执行, 杜绝 Use-After-Close。
            win::cancel_io(conn.handle.raw());
            let mut pending = conn.pending.lock().unwrap_or_else(|e| e.into_inner());
            for (_, tx) in pending.drain() {
                drop(tx);
            }
        }
        self.inner.disconnected.store(true, Ordering::SeqCst);
    }
}

fn clone_conn(conn: &Conn) -> Conn {
    Conn {
        handle: Arc::clone(&conn.handle),
        conn_id: conn.conn_id,
        write_lock: Arc::clone(&conn.write_lock),
        closed: Arc::clone(&conn.closed),
        pending: Arc::clone(&conn.pending),
    }
}

#[cfg(windows)]
fn read_loop(
    handle: Arc<PipeHandle>,
    closed: Arc<AtomicBool>,
    pending: Arc<Mutex<std::collections::HashMap<u64, std::sync::mpsc::Sender<Value>>>>,
    inner: Arc<BridgeInner>,
    epoch: u64,
) {
    let mut reader = rpc::FrameReader::new();
    let mut buf = vec![0u8; 65536];
    loop {
        if closed.load(Ordering::SeqCst) {
            break;
        }
        let Ok(read) = rpc::win_pipe::overlapped_read(handle.raw(), &mut buf) else {
            break;
        };
        if read == 0 {
            break;
        }
        reader.push(&buf[..read]);
        while let Some(frame) = reader.next_frame() {
            if let Some(id) = frame.get("id").and_then(Value::as_u64) {
                let sender = pending
                    .lock()
                    .unwrap_or_else(|e| e.into_inner())
                    .remove(&id);
                if let Some(sender) = sender {
                    let _ = sender.send(frame);
                }
                continue;
            }
            if frame.get("event").and_then(Value::as_str) == Some(rpc::E_ENGINE_EXITED) {
                let code = frame
                    .get("data")
                    .and_then(|d| d.get("code"))
                    .and_then(Value::as_i64)
                    .unwrap_or(-1) as i32;
                let session = frame
                    .get("data")
                    .and_then(|d| d.get("session"))
                    .and_then(Value::as_str)
                    .unwrap_or("")
                    .to_string();
                let cb = inner
                    .exit_cb
                    .lock()
                    .unwrap_or_else(|e| e.into_inner())
                    .clone();
                if let Some(cb) = cb {
                    cb(code, session);
                }
            }
        }
    }
    if inner.current_conn.load(Ordering::SeqCst) == epoch {
        inner.disconnected.store(true, Ordering::SeqCst);
    }
}

#[cfg(not(windows))]
#[allow(dead_code)]
fn read_loop(
    _handle: Arc<PipeHandle>,
    _closed: Arc<AtomicBool>,
    _pending: Arc<Mutex<std::collections::HashMap<u64, std::sync::mpsc::Sender<Value>>>>,
    _inner: Arc<BridgeInner>,
    _epoch: u64,
) {
}

// ─────────────────────────────────────────────── 非 Windows 桩

#[cfg(not(windows))]
#[allow(dead_code)]
mod win {
    pub const GENERIC_READ: u32 = 0x8000_0000;
    pub const GENERIC_WRITE: u32 = 0x4000_0000;
    pub const OPEN_EXISTING: u32 = 3;
    pub const INVALID_HANDLE_VALUE: isize = -1;
    pub unsafe fn create_file(_name: &str, _access: u32, _disp: u32) -> isize {
        INVALID_HANDLE_VALUE
    }
    pub fn write_all(_h: isize, _buf: &[u8]) -> Result<(), u32> {
        Err(0)
    }
    pub fn cancel_io(_h: isize) {}
    pub unsafe fn close_handle(_h: isize) -> i32 {
        0
    }
    pub unsafe fn last_error() -> u32 {
        0
    }
}

// ─────────────────────────────────────────────── Windows FFI

#[cfg(windows)]
mod win {
    use crate::services::rpc::win_pipe;
    use core::ffi::c_void;

    pub const GENERIC_READ: u32 = 0x8000_0000;
    pub const GENERIC_WRITE: u32 = 0x4000_0000;
    pub const OPEN_EXISTING: u32 = 3;
    pub const FILE_ATTRIBUTE_NORMAL: u32 = 0x80;
    pub const INVALID_HANDLE_VALUE: isize = -1;
    pub const ERROR_PIPE_BUSY: u32 = 231;

    #[link(name = "kernel32")]
    unsafe extern "system" {
        pub fn CreateFileW(
            lp_file_name: *const u16,
            dw_desired_access: u32,
            dw_share_mode: u32,
            lp_security_attributes: *const c_void,
            dw_creation_distribution: u32,
            dw_flags_and_attributes: u32,
            h_template_file: isize,
        ) -> isize;
        pub fn WaitNamedPipeW(lp_named_pipe_name: *const u16, n_time_out: u32) -> i32;
        pub fn CloseHandle(h_object: isize) -> i32;
        pub fn GetLastError() -> u32;
    }

    pub unsafe fn wait_named_pipe(name: &str, timeout_ms: u32) -> bool {
        let wide: Vec<u16> = name.encode_utf16().chain(std::iter::once(0)).collect();
        unsafe { WaitNamedPipeW(wide.as_ptr(), timeout_ms) != 0 }
    }

    pub unsafe fn create_file(name: &str, access: u32, _disp: u32) -> isize {
        let wide: Vec<u16> = name.encode_utf16().chain(std::iter::once(0)).collect();
        unsafe {
            CreateFileW(
                wide.as_ptr(),
                access,
                0,
                core::ptr::null(),
                OPEN_EXISTING,
                // P0-04: 必须启用 FILE_FLAG_OVERLAPPED, 允许 read_loop 与 call_once 并发读写。
                FILE_ATTRIBUTE_NORMAL | win_pipe::FILE_FLAG_OVERLAPPED,
                0,
            )
        }
    }

    pub fn write_all(h: isize, buf: &[u8]) -> Result<(), u32> {
        win_pipe::overlapped_write_all(h, buf)
    }

    pub fn cancel_io(h: isize) {
        win_pipe::cancel_io_ex(h);
    }

    pub unsafe fn close_handle(h: isize) -> i32 {
        unsafe { CloseHandle(h) }
    }

    pub unsafe fn last_error() -> u32 {
        unsafe { GetLastError() }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn bridge_without_service_is_offline() {
        let bridge = ServiceBridge::new();
        assert!(!bridge.online());
        assert!(!bridge.probe());
        assert!(bridge.call(rpc::M_PING, json!({})).is_err());
        assert!(bridge.engine_running().is_none());
        assert!(!bridge.stop_engine());
    }

    #[test]
    fn exit_callback_registration_is_safe() {
        let bridge = ServiceBridge::new();
        bridge.set_exit_callback(Arc::new(|_code, _session| {}));
        bridge.set_exit_callback(Arc::new(|_code, _session| {}));
    }

    #[test]
    fn unwrap_rpc_response_and_parse_ping_extract_inner_result_envelope() {
        // 回归 Windows 1.0.9 "后台服务暂未响应" 根因:
        // 服务端返回 {"id":1,"ok":true,"result":{"service":"zeroproxy","protocol":1,"work_dir":"..."}}
        // 客户端必须解包 result 才能拿到 protocol/work_dir/generation/running/stopped。
        let ping_frame = rpc::build_response_ok(
            1,
            json!({
                "service": "zeroproxy",
                "protocol": rpc::PROTOCOL_VERSION,
                "work_dir": r"C:\ProgramData\ZeroProxy",
            }),
        );
        let unwrapped = unwrap_rpc_response(&ping_frame).expect("ok=true 信封应解包成功");
        let work_dir = parse_ping_result(&unwrapped)
            .expect("解包后的 protocol 必须匹配")
            .expect("work_dir 必须被提取");
        assert_eq!(work_dir, PathBuf::from(r"C:\ProgramData\ZeroProxy"));

        // start_engine / engine_status / stop_engine 应答信封均应正确解包
        let start_frame = rpc::build_response_ok(2, json!({ "generation": 42 }));
        let start_res = unwrap_rpc_response(&start_frame).unwrap();
        assert_eq!(start_res.get("generation").and_then(Value::as_u64), Some(42));

        let status_frame = rpc::build_response_ok(3, json!({ "running": true, "generation": 42 }));
        let status_res = unwrap_rpc_response(&status_frame).unwrap();
        assert_eq!(status_res.get("running").and_then(Value::as_bool), Some(true));

        let stop_frame = rpc::build_response_ok(4, json!({ "stopped": true }));
        let stop_res = unwrap_rpc_response(&stop_frame).unwrap();
        assert_eq!(stop_res.get("stopped").and_then(Value::as_bool), Some(true));

        // 服务端业务错误 (ok=false) 必须映射为 Err(reason), 绝不当成 Ok
        let err_frame = rpc::build_response_err(5, "请求签名校验失败 —— 令牌与调用方身份不一致。");
        let err_msg = unwrap_rpc_response(&err_frame).unwrap_err();
        assert!(err_msg.contains("请求签名校验失败"), "{err_msg}");

        // 缺少 ok 字段的畸形帧必须报错
        assert!(unwrap_rpc_response(&json!({"id": 6})).is_err());

        // 协议版本不匹配必须返回明确错误
        let bad_proto = json!({"protocol": 999, "work_dir": r"C:\ProgramData\ZeroProxy"});
        let proto_err = parse_ping_result(&bad_proto).unwrap_err();
        assert!(proto_err.contains("协议版本不匹配"), "{proto_err}");
    }
}
