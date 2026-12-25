//! service_bridge —— 客户端侧管道桥 (常驻服务通信的唯一入口)。
//!
//! 形态: 一条持久命名管道连接 + 读线程 (应答按 id 投递 + engine_exited 事件
//! 分发) + 同步 call() (写帧 → 等应答, 超时/断线自动重连一次)。
//!
//! 鉴权: 构造时派生每用户令牌 (MachineGuid + 当前进程 SID, 见 rpc.rs);
//! 每个请求帧签名后发送, 服务侧验签 —— 无需分发秘密文件。
//!
//! 降级: 服务离线 (未安装/被停/崩溃) → probe() 恒 false → 引擎走子进程模式,
//! 应用功能不缺失, 只是 TUN 不可用 (前端据 service_online 禁用档位)。
//!
//! 所有方法都是阻塞形态 —— 异步调用方 (连接控制器) 用 spawn_blocking 包裹。
//! 非 Windows: 桩实现 (恒离线), 保证 macOS 开发机编译与测试。

use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::{Arc, Mutex};

use serde_json::{json, Value};

use crate::services::rpc::{self, HmacSha256Alias};

/// 引擎意外退出事件回调: (退出码, 会话 id)。
pub type ExitEventCallback = Arc<dyn Fn(i32, String) + Send + Sync>;

/// call() 默认超时 —— start_engine 含服务侧 sing-box check, 给足余量。
const CALL_TIMEOUT_SECS: u64 = 20;

pub struct ServiceBridge {
    inner: Arc<BridgeInner>,
}

struct BridgeInner {
    /// 每用户令牌; None = 本机取不到 MachineGuid/SID (理论不发生) → 恒离线。
    token: Option<HmacSha256Alias>,
    /// 当前连接 (None = 未连接)。
    conn: Mutex<Option<Conn>>,
    /// 读线程断开标记 (EOF/坏帧流) —— probe/call 据此判断连接已死。
    /// Arc 化: 读线程与桥共享同一标记。
    disconnected: Arc<AtomicBool>,
    /// 当前连接纪元 (conn_id) —— 读线程退出时只有纪元吻合才置断开标记,
    /// 防「旧连接读线程迟到置位」错杀新连接。Windows 侧由 read_loop 读取。
    #[allow(dead_code)]
    current_conn: AtomicU64,
    /// 缓存的在线状态 (StateView.service_online 数据源)。
    online: AtomicBool,
    /// 服务 ping 应答里的 work_dir (%PROGRAMDATA%\ZeroProxy)。
    work_dir: Mutex<Option<PathBuf>>,
    exit_cb: Mutex<Option<ExitEventCallback>>,
    next_id: AtomicU64,
}

struct Conn {
    handle: isize,
    conn_id: u64,
    write_lock: Arc<Mutex<()>>,
    /// 审查 MIN-C: 克隆间共享。disconnect 关句柄前置位 —— 在途 call() 最迟
    /// 500ms 内感知连接被换, 不再对着「句柄值已被新连接复用」的旧管道空等
    /// 到 20s 超时 (应答投递进了新连接的 pending map)。
    closed: Arc<AtomicBool>,
    /// id → 应答投递通道。读线程按 id 投递, call() 阻塞等待。
    pending: Arc<Mutex<std::collections::HashMap<u64, std::sync::mpsc::Sender<Value>>>>,
}

impl ServiceBridge {
    /// 构造 (不连接)。token 派生失败 → 恒离线降级。
    pub fn new() -> Self {
        let token = match (
            crate::services::service_host::machine_guid(),
            crate::services::service_host::current_user_sid_string(),
        ) {
            (Some(guid), Some(sid)) => Some(rpc::derive_token(&guid, &sid)),
            _ => {
                log::warn!("服务令牌派生失败 (MachineGuid/SID 缺失) —— 桥恒离线, 引擎走子进程模式");
                None
            }
        };
        Self {
            inner: Arc::new(BridgeInner {
                token,
                conn: Mutex::new(None),
                disconnected: Arc::new(AtomicBool::new(false)),
                current_conn: AtomicU64::new(0),
                online: AtomicBool::new(false),
                work_dir: Mutex::new(None),
                exit_cb: Mutex::new(None),
                next_id: AtomicU64::new(0),
            }),
        }
    }

    pub fn set_exit_callback(&self, cb: ExitEventCallback) {
        *self.inner.exit_cb.lock().unwrap_or_else(|e| e.into_inner()) = Some(cb);
    }

    /// 缓存的在线状态 (不发起探测)。
    pub fn online(&self) -> bool {
        self.inner.online.load(Ordering::SeqCst)
    }

    /// 服务侧工作目录 (%PROGRAMDATA%\ZeroProxy; ping 成功后缓存)。
    pub fn service_work_dir(&self) -> Option<PathBuf> {
        self.inner.work_dir.lock().unwrap_or_else(|e| e.into_inner()).clone()
    }

    /// 探测: 连接 + ping。成功 → online=true 并缓存 work_dir; 失败 → false。
    /// 阻塞但快 (本地管道; 服务不在时 CreateFile 立即失败)。
    pub fn probe(&self) -> bool {
        let outcome = self
            .inner
            .token
            .is_some()
            .then(|| self.call_once(rpc::M_PING, json!({}), 3));
        let ok = match outcome {
            Some(Ok(v)) => {
                let good =
                    v.get("protocol").and_then(Value::as_u64) == Some(rpc::PROTOCOL_VERSION as u64);
                if good {
                    if let Some(dir) = v.get("work_dir").and_then(Value::as_str) {
                        *self.inner.work_dir.lock().unwrap_or_else(|e| e.into_inner()) =
                            Some(PathBuf::from(dir));
                    }
                }
                good
            }
            Some(Err(e)) if e.contains("服务应答超时") => {
                // 审查 OBS-a: 服务忙 (sing-box check 阻塞服务侧分发线程) 会让
                // 同连接 ping 超时 —— 连接没死 (读线程 EOF 检测才是死亡判据),
                // 保持上一轮在线态, 避免 TUN 档位抖动; 下一 tick 再探。
                self.inner.online.load(Ordering::SeqCst)
            }
            _ => false,
        };
        self.inner.online.store(ok, Ordering::SeqCst);
        ok
    }

    /// 同步 RPC (默认超时 CALL_TIMEOUT_SECS)。失败自动重连重试一次; 仍失败 → Err。
    pub fn call(&self, method: &str, args: Value) -> Result<Value, String> {
        match self.call_once(method, args.clone(), CALL_TIMEOUT_SECS) {
            Ok(v) => Ok(v),
            Err(first) => {
                // 断线重试一次 (服务可能刚重启)
                self.disconnect();
                self.call_once(method, args, CALL_TIMEOUT_SECS)
                    .map_err(|_| first)
            }
        }
    }

    /// 引擎状态查询 (engine_status)。None = 调用失败 (离线)。
    pub fn engine_running(&self) -> Option<bool> {
        match self.call(rpc::M_ENGINE_STATUS, json!({})) {
            Ok(v) => v.get("running").and_then(Value::as_bool),
            Err(_) => None,
        }
    }

    /// 让服务停内核。返回「是否确认停干净」。
    pub fn stop_engine(&self) -> bool {
        match self.call(rpc::M_STOP_ENGINE, json!({})) {
            Ok(v) => v.get("stopped").and_then(Value::as_bool).unwrap_or(false),
            Err(_) => false,
        }
    }

    /// 让服务起内核。config/session 由调用方备好。
    pub fn start_engine(&self, config_b64: &str, session: &str) -> Result<u64, String> {
        let v = self.call(
            rpc::M_START_ENGINE,
            json!({ "config_b64": config_b64, "session": session }),
        )?;
        v.get("generation").and_then(Value::as_u64)
            .ok_or_else(|| "服务应答缺少 generation".to_string())
    }

    fn call_once(&self, method: &str, args: Value, timeout_secs: u64) -> Result<Value, String> {
        let token = self
            .inner
            .token
            .as_ref()
            .ok_or_else(|| "服务令牌不可用".to_string())?;
        let conn = self.ensure_connected()?;

        let id = self.inner.next_id.fetch_add(1, Ordering::SeqCst) + 1;
        let mut request = rpc::build_request(id, method, args);
        rpc::sign_request(token, &mut request);
        let frame = rpc::encode_frame(&request);

        // 注册应答等待
        let (tx, rx) = std::sync::mpsc::channel();
        conn.pending
            .lock()
            .unwrap_or_else(|e| e.into_inner())
            .insert(id, tx);

        // 审查 MIN-C: 写前检查连接是否已被换 (disconnect→关句柄→CreateFileW
        // 可能复用句柄值)。陈旧则立即退出 —— call() 的重试会落到新连接。
        if conn.closed.load(Ordering::SeqCst)
            || self.inner.current_conn.load(Ordering::SeqCst) != conn.conn_id
        {
            self.forget_pending(&conn, id);
            return Err("连接已被替换 (陈旧帧丢弃)".to_string());
        }

        // 写帧 (持写锁; 与事件广播互斥)
        {
            let write_guard = conn
                .write_lock
                .lock()
                .unwrap_or_else(|e| e.into_inner());
            let mut written = 0u32;
            let ok = unsafe { win::write_file(conn.handle, &frame, &mut written) };
            if ok == 0 || written as usize != frame.len() {
                drop(write_guard);
                self.forget_pending(&conn, id);
                return Err(format!("管道写入失败 (err {})", unsafe { win::last_error() }));
            }
            // 审查 MIN-C: 写后复查 —— 写成功的瞬间连接被换, 应答会投递进
            // 新连接的 pending map, 本侧空等。
            if conn.closed.load(Ordering::SeqCst)
                || self.inner.current_conn.load(Ordering::SeqCst) != conn.conn_id
            {
                drop(write_guard);
                self.forget_pending(&conn, id);
                return Err("连接在写入期间被替换 (陈旧帧丢弃)".to_string());
            }
        }

        // 等应答 (阻塞; 调用方已包 spawn_blocking)
        let deadline =
            std::time::Instant::now() + std::time::Duration::from_secs(timeout_secs);
        loop {
            let remaining = deadline.saturating_duration_since(std::time::Instant::now());
            if remaining.is_zero() {
                self.forget_pending(&conn, id);
                // 审查 OBS-a: 超时 ≠ 连接死 —— 服务忙 (如 sing-box check 阻塞
                // 服务侧分发线程) 也会让 ping 超时。不置 disconnected,
                // 读线程的 EOF 检测才是死亡判据。
                return Err(format!("服务应答超时 ({timeout_secs}s)"));
            }
            match rx.recv_timeout(remaining.min(std::time::Duration::from_millis(500))) {
                Ok(value) => return Ok(value),
                Err(std::sync::mpsc::RecvTimeoutError::Disconnected) => {
                    self.forget_pending(&conn, id);
                    self.inner.disconnected.store(true, Ordering::SeqCst);
                    return Err("管道读线程已断开".to_string());
                }
                Err(std::sync::mpsc::RecvTimeoutError::Timeout) => {
                    // 读线程可能已死 (服务崩溃) —— 检查连接存活
                    if self.inner.disconnected.load(Ordering::SeqCst) {
                        self.forget_pending(&conn, id);
                        return Err("服务连接已断开".to_string());
                    }
                    // 审查 MIN-C: 等待期间连接被换 (句柄值被复用) —— 500ms 内
                    // 退出, 不再对着旧 pending map 空等到超时。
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

    /// 取现有连接; 死了就重连。
    fn ensure_connected(&self) -> Result<Conn, String> {
        // 快路径: 现有连接且读线程活着
        {
            let guard = self.inner.conn.lock().unwrap_or_else(|e| e.into_inner());
            if let Some(conn) = guard.as_ref() {
                if !self.inner.disconnected.load(Ordering::SeqCst) {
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
            let handle = unsafe {
                win::create_file(
                    rpc::PIPE_NAME,
                    win::GENERIC_READ | win::GENERIC_WRITE,
                    win::OPEN_EXISTING,
                )
            };
            if handle == win::INVALID_HANDLE_VALUE {
                return Err(format!(
                    "服务管道不可达 (err {}) —— 服务未运行或未安装",
                    unsafe { win::last_error() }
                ));
            }
            let conn_id = self.inner.next_id.fetch_add(1, Ordering::SeqCst) + 1;
            // 纪元先行置位: 读线程退出时比对纪元, 只有仍属当前连接才置断开标记
            self.inner.current_conn.store(conn_id, Ordering::SeqCst);
            self.inner.disconnected.store(false, Ordering::SeqCst);
            let conn = Conn {
                handle,
                conn_id,
                write_lock: Arc::new(Mutex::new(())),
                closed: Arc::new(AtomicBool::new(false)),
                pending: Arc::new(Mutex::new(std::collections::HashMap::new())),
            };
            // 读线程: 应答按 id 投递, 事件分发 (exit_cb 经 inner 共享)
            let pending = Arc::clone(&conn.pending);
            let inner = Arc::clone(&self.inner);
            std::thread::spawn(move || {
                read_loop(handle, pending, inner, conn_id);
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
        let old = self.inner.conn.lock().unwrap_or_else(|e| e.into_inner()).take();
        if let Some(conn) = old {
            // 审查 MIN-C: 先置 closed 再关句柄 —— 在途 call() 据此感知连接被换。
            conn.closed.store(true, Ordering::SeqCst);
            unsafe {
                win::disconnect_named_pipe(conn.handle);
                win::close_handle(conn.handle);
            }
            // 唤醒可能在等的 call(): 投递哨兵让 rx 收到 Disconnected
            let mut pending = conn.pending.lock().unwrap_or_else(|e| e.into_inner());
            for (_, tx) in pending.drain() {
                drop(tx); // 所有发送端 drop → recv 侧 Disconnected
            }
        }
        self.inner.disconnected.store(true, Ordering::SeqCst);
    }
}

/// Conn 跨线程克隆 (handle/锁共享, pending 共享)。
fn clone_conn(conn: &Conn) -> Conn {
    Conn {
        handle: conn.handle,
        conn_id: conn.conn_id,
        write_lock: Arc::clone(&conn.write_lock),
        closed: Arc::clone(&conn.closed),
        pending: Arc::clone(&conn.pending),
    }
}

/// 读循环: 帧 → 应答投递 / 事件分发。退出时若纪元仍属当前连接则置断开标记
/// (防「旧连接读线程迟到置位」错杀新连接)。
#[cfg(windows)]
fn read_loop(
    handle: isize,
    pending: Arc<Mutex<std::collections::HashMap<u64, std::sync::mpsc::Sender<Value>>>>,
    inner: Arc<BridgeInner>,
    epoch: u64,
) {
    let mut reader = rpc::FrameReader::new();
    let mut buf = vec![0u8; 65536];
    loop {
        let mut read = 0u32;
        let ok = unsafe { win::read_file(handle, &mut buf, &mut read) };
        if ok == 0 || read == 0 {
            break;
        }
        reader.push(&buf[..read as usize]);
        while let Some(frame) = reader.next_frame() {
            // 应答 (带 id) → 投递给等待中的 call()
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
            // 事件 (engine_exited) → 分发给引擎退出回调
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
                // 审查 OBS-c: clone 回调后置位释放锁再调用 —— 回调内部还要取
                // 引擎锁, 持 exit_cb 锁跨回调会与其他锁序成环。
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
    // 纪元守卫: 仅当本读线程所属连接仍是当前连接时才置断开标记
    if inner.current_conn.load(Ordering::SeqCst) == epoch {
        inner.disconnected.store(true, Ordering::SeqCst);
    }
}

#[cfg(not(windows))]
#[allow(dead_code)] // macOS 桩: reconnect 在 create_file 前即失败, 此循环不会被派到
fn read_loop(
    _handle: isize,
    _pending: Arc<Mutex<std::collections::HashMap<u64, std::sync::mpsc::Sender<Value>>>>,
    _inner: Arc<BridgeInner>,
    _epoch: u64,
) {
}

// ─────────────────────────────────────────────── 非 Windows 桩

#[cfg(not(windows))]
#[allow(dead_code)] // macOS 桩: 签名镜像 Windows FFI, 保证跨平台编译
mod win {
    pub const GENERIC_READ: u32 = 0x8000_0000;
    pub const GENERIC_WRITE: u32 = 0x4000_0000;
    pub const OPEN_EXISTING: u32 = 3;
    pub const INVALID_HANDLE_VALUE: isize = -1;
    pub unsafe fn create_file(_name: &str, _access: u32, _disp: u32) -> isize {
        INVALID_HANDLE_VALUE
    }
    pub unsafe fn read_file(_h: isize, _buf: &mut [u8], _read: &mut u32) -> i32 {
        0
    }
    pub unsafe fn write_file(_h: isize, _buf: &[u8], _written: &mut u32) -> i32 {
        0
    }
    pub unsafe fn disconnect_named_pipe(_h: isize) -> i32 {
        0
    }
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
    use core::ffi::c_void;

    pub const GENERIC_READ: u32 = 0x8000_0000;
    pub const GENERIC_WRITE: u32 = 0x4000_0000;
    pub const OPEN_EXISTING: u32 = 3;
    pub const FILE_ATTRIBUTE_NORMAL: u32 = 0x80;
    pub const INVALID_HANDLE_VALUE: isize = -1;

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
        pub fn ReadFile(
            h_file: isize,
            lp_buffer: *mut u8,
            n_number_of_bytes_to_read: u32,
            lp_number_of_bytes_read: *mut u32,
            lp_overlapped: *mut c_void,
        ) -> i32;
        pub fn WriteFile(
            h_file: isize,
            lp_buffer: *const u8,
            n_number_of_bytes_to_write: u32,
            lp_number_of_bytes_written: *mut u32,
            lp_overlapped: *mut c_void,
        ) -> i32;
        pub fn DisconnectNamedPipe(h_named_pipe: isize) -> i32;
        pub fn CloseHandle(h_object: isize) -> i32;
        pub fn GetLastError() -> u32;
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
                FILE_ATTRIBUTE_NORMAL,
                0,
            )
        }
    }

    pub unsafe fn read_file(h: isize, buf: &mut [u8], read: &mut u32) -> i32 {
        unsafe { ReadFile(h, buf.as_mut_ptr(), buf.len() as u32, read, core::ptr::null_mut()) }
    }

    pub unsafe fn write_file(h: isize, buf: &[u8], written: &mut u32) -> i32 {
        unsafe { WriteFile(h, buf.as_ptr(), buf.len() as u32, written, core::ptr::null_mut()) }
    }

    pub unsafe fn disconnect_named_pipe(h: isize) -> i32 {
        unsafe { DisconnectNamedPipe(h) }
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
        // macOS/桩环境: 令牌派生失败或管道不可达 → 恒离线, call 报错不 panic。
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
        // 重复设置不 panic
        bridge.set_exit_callback(Arc::new(|_code, _session| {}));
    }
}