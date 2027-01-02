//! Windows 真实命名管道端到端集成测试 (Wave 2-A: P0-02 / P0-03 / P0-04 / P1-21)。
//!
//! 仅在 Windows CI (`windows-latest`) 及真机上执行; 在 macOS 上通过
//! `cargo check --target x86_64-pc-windows-msvc --tests` 验证零警告编译。
//!
//! 覆盖项:
//! 1. P1-21: 客户端在 ConnectNamedPipe 之前先连入 → 服务端收到 ERROR_PIPE_CONNECTED (535) 仍判定成功;
//! 2. P0-03: 服务端调用 `impersonate_pipe_client_sid()` (`OpenThreadToken(GetCurrentThread())`),
//!    准确还原出与 `current_user_sid_string()` 一致的客户端 SID;
//! 3. P0-02: 基于 32B 随机密钥 (BCryptGenRandom) 的 HMAC 签名验签 + 错误密钥拒绝;
//! 4. P0-04: 两端启用 `FILE_FLAG_OVERLAPPED`, 客户端 read_loop 阻塞于 `overlapped_read` 的同时
//!    主线程在**同一句柄**上并发 `overlapped_write_all` 发 10 条请求, 服务端同步回包并穿插推送
//!    `engine_exited` 事件 —— 2 秒内全部完成无死锁; 关闭前 `cancel_io_ex` 立即唤醒并回收读线程。

#![cfg(windows)]

use core::ffi::c_void;
use serde_json::{json, Value};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use std::time::{Duration, Instant};
use zeroproxy_windows_lib::services::rpc::{self, win_pipe};
use zeroproxy_windows_lib::services::service_bridge;
use zeroproxy_windows_lib::services::service_host;

const PIPE_ACCESS_DUPLEX: u32 = 0x0000_0003;
const PIPE_TYPE_BYTE: u32 = 0x0000_0000;
const PIPE_WAIT: u32 = 0x0000_0000;
const GENERIC_READ: u32 = 0x8000_0000;
const GENERIC_WRITE: u32 = 0x4000_0000;
const OPEN_EXISTING: u32 = 3;
const FILE_ATTRIBUTE_NORMAL: u32 = 0x80;
const INVALID_HANDLE_VALUE: isize = -1;

#[link(name = "kernel32")]
unsafe extern "system" {
    fn CreateNamedPipeW(
        lp_name: *const u16,
        dw_open_mode: u32,
        dw_pipe_mode: u32,
        n_max_instances: u32,
        n_out_buffer_size: u32,
        n_in_buffer_size: u32,
        n_default_time_out: u32,
        lp_security_attributes: *const c_void,
    ) -> isize;
    fn CreateFileW(
        lp_file_name: *const u16,
        dw_desired_access: u32,
        dw_share_mode: u32,
        lp_security_attributes: *const c_void,
        dw_creation_distribution: u32,
        dw_flags_and_attributes: u32,
        h_template_file: isize,
    ) -> isize;
    fn DisconnectNamedPipe(h_named_pipe: isize) -> i32;
    fn CloseHandle(h_object: isize) -> i32;
}

fn wide(s: &str) -> Vec<u16> {
    s.encode_utf16().chain(std::iter::once(0)).collect()
}

#[test]
fn windows_named_pipe_overlapped_impersonation_535_and_concurrent_rw() {
    let pipe_name = format!(
        r"\\.\pipe\zeroproxy-wave2a-e2e-{}-{}",
        std::process::id(),
        uuid::Uuid::new_v4().simple()
    );
    let pipe_w = wide(&pipe_name);

    // 1. 创建 Overlapped 服务端管道实例
    let server_pipe = unsafe {
        CreateNamedPipeW(
            pipe_w.as_ptr(),
            PIPE_ACCESS_DUPLEX | win_pipe::FILE_FLAG_OVERLAPPED,
            PIPE_TYPE_BYTE | PIPE_WAIT,
            2,
            64 * 1024,
            64 * 1024,
            0,
            core::ptr::null(),
        )
    };
    assert_ne!(server_pipe, INVALID_HANDLE_VALUE, "CreateNamedPipeW 应成功");
    assert_ne!(server_pipe, 0);

    // 2. P1-21: 在服务端调用 ConnectNamedPipe 之前先连入客户端,
    //    故意触发 ERROR_PIPE_CONNECTED (535) 路径!
    let client_pipe = unsafe {
        CreateFileW(
            pipe_w.as_ptr(),
            GENERIC_READ | GENERIC_WRITE,
            0,
            core::ptr::null(),
            OPEN_EXISTING,
            FILE_ATTRIBUTE_NORMAL | win_pipe::FILE_FLAG_OVERLAPPED,
            0,
        )
    };
    assert_ne!(client_pipe, INVALID_HANDLE_VALUE, "CreateFileW 应成功连入");

    // 服务端调用 overlapped_connect_named_pipe 必须把 535 视为成功
    win_pipe::overlapped_connect_named_pipe(server_pipe)
        .expect("ERROR_PIPE_CONNECTED (535) 必须视为连接成功");

    // 3. P0-02: 生成 32B 随机密钥构造双向 HMAC 令牌
    let secret = service_host::generate_random_rpc_key().expect("BCryptGenRandom 应成功");
    let client_token = rpc::token_from_secret(&secret).expect("客户端令牌构造成功");
    let server_token = rpc::token_from_secret(&secret).expect("服务端令牌构造成功");
    let expected_sid = service_host::current_user_sid_string().expect("应能读取当前进程 SID");

    // 4. 起服务端线程: 验证 P0-03 OpenThreadToken(GetCurrentThread()) SID, 并处理 10 帧 + 推事件
    let server_sid_ok = Arc::new(AtomicBool::new(false));
    let server_sid_ok_clone = Arc::clone(&server_sid_ok);
    let expected_sid_clone = expected_sid.clone();
    let server_handle = std::thread::spawn(move || {
        let mut reader = rpc::FrameReader::new();
        let mut buf = vec![0u8; 8192];

        // Win32 MSDN 硬契约: 必须先 ReadFile 读到至少 1 字节, 再调用 ImpersonateNamedPipeClient!
        let first_n = win_pipe::overlapped_read(server_pipe, &mut buf).expect("服务端首读应成功");
        assert!(first_n > 0);
        reader.push(&buf[..first_n]);

        // P0-03 实证: 首读后模拟管道客户端并经 OpenThreadToken(GetCurrentThread()) 取得 SID
        let got_sid = service_host::impersonate_pipe_client_sid(server_pipe)
            .expect("OpenThreadToken(GetCurrentThread()) 必须成功取得 SID");
        assert_eq!(got_sid, expected_sid_clone);
        server_sid_ok_clone.store(true, Ordering::SeqCst);

        // 主动推一条异步事件验证双工并发写不死锁
        let push_frame = rpc::encode_frame(&rpc::build_event(
            rpc::E_ENGINE_EXITED,
            json!({"code": 0, "session": "e2e-test"}),
        ));
        win_pipe::overlapped_write_all(server_pipe, &push_frame).expect("服务端推送事件应成功");

        let mut handled = 0u64;
        loop {
            while let Some(frame) = reader.next_frame() {
                assert!(rpc::verify_request(&server_token, &frame), "请求签名应有效");
                let id = frame["id"].as_u64().unwrap();
                let resp = rpc::build_response_ok(
                    id,
                    json!({
                        "echo": id,
                        "service": "zeroproxy",
                        "protocol": rpc::PROTOCOL_VERSION,
                        "work_dir": r"C:\ProgramData\ZeroProxy",
                    }),
                );
                win_pipe::overlapped_write_all(server_pipe, &rpc::encode_frame(&resp))
                    .expect("服务端回包应成功");
                handled += 1;
            }
            if handled >= 10 {
                break;
            }
            let n = win_pipe::overlapped_read(server_pipe, &mut buf).expect("服务端后续读应成功");
            assert!(n > 0);
            reader.push(&buf[..n]);
        }
        // 不在此关闭服务端句柄：客户端读线程可能尚未消费完最后一批帧。
        // 关闭由主线程在收到全部应答与事件后完成，避免提前触发 ERROR_BROKEN_PIPE。
    });

    // 5. P0-04: 客户端起 read_loop 阻塞于 overlapped_read, 同时主线程在**同一句柄**并发写 10 帧
    let (tx, rx) = std::sync::mpsc::channel::<Value>();
    let read_thread = std::thread::spawn(move || {
        let mut reader = rpc::FrameReader::new();
        let mut buf = vec![0u8; 8192];
        loop {
            let Ok(n) = win_pipe::overlapped_read(client_pipe, &mut buf) else {
                break;
            };
            if n == 0 {
                break;
            }
            reader.push(&buf[..n]);
            while let Some(frame) = reader.next_frame() {
                let _ = tx.send(frame);
            }
        }
    });

    // 稍微让出调度, 确保 read_thread 已经挂在 overlapped_read 上 (同步管道此处必死锁!)
    std::thread::sleep(Duration::from_millis(50));

    let started = Instant::now();
    for id in 1u64..=10 {
        let mut req = rpc::build_request(id, rpc::M_PING, json!({"n": id}));
        rpc::sign_request(&client_token, &mut req);
        win_pipe::overlapped_write_all(client_pipe, &rpc::encode_frame(&req))
            .expect("客户端并发写不得死锁或失败");
    }

    let mut got_event = false;
    let mut got_replies = 0usize;
    while got_replies < 10 || !got_event {
        let msg = rx
            .recv_timeout(Duration::from_secs(3))
            .expect("3s 内必须收到全部应答与推送事件 (无死锁)");
        if msg.get("event").and_then(Value::as_str) == Some(rpc::E_ENGINE_EXITED) {
            got_event = true;
        } else if let Ok(unwrapped) = service_bridge::unwrap_rpc_response(&msg) {
            let work_dir = service_bridge::parse_ping_result(&unwrapped)
                .expect("真实命名管道 ping 应答解包后协议版本必须匹配");
            assert_eq!(
                work_dir.as_deref(),
                Some(std::path::Path::new(r"C:\ProgramData\ZeroProxy"))
            );
            got_replies += 1;
        }
    }
    assert!(started.elapsed() < Duration::from_secs(3));

    // 6. P0-04: 关闭前 CancelIoEx 唤醒阻塞中的 read_thread, 不调用客户端非法 API DisconnectNamedPipe
    win_pipe::cancel_io_ex(client_pipe);
    server_handle.join().expect("服务端线程应正常退出");
    unsafe {
        DisconnectNamedPipe(server_pipe);
        CloseHandle(server_pipe);
        CloseHandle(client_pipe);
    }

    read_thread
        .join()
        .expect("客户端读线程应被 CancelIoEx 正常唤醒退出");
    assert!(server_sid_ok.load(Ordering::SeqCst));
}
