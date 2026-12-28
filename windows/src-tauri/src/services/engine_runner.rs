//! engine_runner —— 常驻服务侧的 sing-box 进程管理 (与 SingBoxEngine 同语义的
//! 服务端子集: 写配置 → check → spawn → 有界停止 → 意外退出回调)。
//!
//! 为什么不在服务里复用 SingBoxEngine: 那个类型挂着 tauri 回调与流量 WS,
//! 服务只需要「起/停/活没活/死了通知」四件事。语义逐条对齐 (有界 1.2s 停止、
//! 世代号身份守卫、日志截断), 但依赖面最小 —— 纯 std, 可在 macOS 用假二进制测试。
//!
//! 就绪等待 (waitUntilReady) 不在这里做: 客户端自己轮询 127.0.0.1:19095/version
//! (TCP 回环跨会话可达), 服务不掺和。

use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::{Arc, Mutex, MutexGuard};
use std::time::{Duration, Instant};

#[cfg(windows)]
use std::os::windows::process::CommandExt;

#[cfg(windows)]
const CREATE_NO_WINDOW: u32 = 0x0800_0000;

fn configure_hidden_command(cmd: &mut Command) -> &mut Command {
    #[cfg(windows)]
    {
        cmd.creation_flags(CREATE_NO_WINDOW);
    }
    cmd
}

pub type ExitCallback = Arc<dyn Fn(i32) + Send + Sync>;

struct RunnerInner {
    process: Option<Child>,
    generation: u64,
    intentional_stop: bool,
    config_path: PathBuf,
    log_path: PathBuf,
    /// 启动/停止时检查释放的回环端口列表 (生产默认 [2080, 19095], 单测可注入独立端口避免与宿主机代理冲突)。
    check_ports: Vec<u16>,
    /// Windows Job Object 句柄 (KILL_ON_JOB_CLOSE): 服务进程死 → 孤儿内核随删。
    /// 0 = 创建失败 (降级无 Job, 孤儿边界回归) 或非 Windows。
    /// 读取方在 cfg(windows) 的 start() 里 —— macOS 侧只写不读属预期。
    #[cfg_attr(not(windows), allow(dead_code))]
    job: isize,
}

impl Drop for RunnerInner {
    fn drop(&mut self) {
        #[cfg(windows)]
        if self.job != 0 && self.job != -1 {
            winjob::close(self.job);
            self.job = 0;
        }
    }
}

/// 服务侧内核运行器。work_dir 由服务定 (Windows = %PROGRAMDATA%\ZeroProxy,
/// SYSTEM 可写; 客户端沙箱路径 SYSTEM 未必可写, 这是服务化的核心收益之一)。
pub struct EngineRunner {
    inner: Arc<Mutex<RunnerInner>>,
    exit_cb: Arc<Mutex<Option<ExitCallback>>>,
}

impl EngineRunner {
    pub fn new(work_dir: PathBuf) -> Self {
        Self::new_with_ports(
            work_dir,
            vec![
                crate::services::singbox_engine::MIXED_PORT,
                crate::services::singbox_engine::CLASH_API_PORT,
            ],
        )
    }

    fn new_with_ports(work_dir: PathBuf, check_ports: Vec<u16>) -> Self {
        let config_path = work_dir.join("runtime-config.json");
        let log_path = work_dir.join("singbox.log");
        #[cfg(windows)]
        let job = winjob::create();
        #[cfg(not(windows))]
        let job = 0isize;
        Self {
            inner: Arc::new(Mutex::new(RunnerInner {
                process: None,
                generation: 0,
                intentional_stop: true,
                config_path,
                log_path,
                check_ports,
                job,
            })),
            exit_cb: Arc::new(Mutex::new(None)),
        }
    }

    fn lock(&self) -> MutexGuard<'_, RunnerInner> {
        self.inner.lock().unwrap_or_else(|e| e.into_inner())
    }

    pub fn set_exit_callback(&self, cb: ExitCallback) {
        // 审查 NIT: 与全文件其余锁一致 (into_inner), 回调持有者 panic 不级联。
        *self.exit_cb.lock().unwrap_or_else(|e| e.into_inner()) = Some(cb);
    }

    pub fn work_dir(&self) -> PathBuf {
        self.lock().config_path.parent().unwrap_or(Path::new(".")).to_path_buf()
    }

    /// 持久化配置文件路径 —— 电源事件唤醒后据此重启引擎 (审查 MIN-A)。
    pub fn config_path(&self) -> PathBuf {
        self.lock().config_path.clone()
    }

    pub fn log_path(&self) -> PathBuf {
        self.lock().log_path.clone()
    }

    pub fn generation(&self) -> u64 {
        self.lock().generation
    }

    /// 内核是否在跑 (对齐客户端 is_running 语义)。
    pub fn is_running(&self) -> bool {
        let mut guard = self.lock();
        match guard.process.as_mut() {
            Some(child) => matches!(child.try_wait(), Ok(None)),
            None => false,
        }
    }

    /// 启动内核: 停旧内核 → 写配置 → `sing-box check` → 回收孤儿与等端口释放 → spawn。
    /// 返回新世代号。旧内核未停干净则拒绝启动 (与客户端 start 同款守卫)。
    pub fn start(&self, binary: &Path, config: &[u8]) -> Result<u64, String> {
        // 旧内核必须确认停干净
        if !self.stop() {
            return Err("旧内核仍在运行，未启动新内核".to_string());
        }

        let (config_path, log_path, check_ports) = {
            let mut guard = self.lock();
            guard.intentional_stop = false;
            guard.generation += 1;
            (
                guard.config_path.clone(),
                guard.log_path.clone(),
                guard.check_ports.clone(),
            )
        };

        std::fs::create_dir_all(
            config_path.parent().unwrap_or(Path::new(".")),
        )
        .map_err(|e| format!("创建工作目录失败: {e}"))?;
        std::fs::write(&config_path, config)
            .map_err(|e| format!("写入运行时配置失败: {e}"))?;

        // sing-box check -c (静态校验不绑定端口, 放在端口等待之前使坏配置立刻报错而非空等 60s)
        let check_config = config_path.to_string_lossy().into_owned();
        let mut check_cmd = Command::new(binary);
        configure_hidden_command(&mut check_cmd);
        let check_out = check_cmd
            .args(["check", "-c", &check_config])
            .output()
            .map_err(|e| format!("内核校验进程失败: {e}"))?;
        if !check_out.status.success() {
            let text = String::from_utf8_lossy(&check_out.stderr).trim().to_string();
            let detail = if text.is_empty() {
                format!("exit {:?}", check_out.status.code())
            } else {
                text.chars().take(200).collect()
            };
            return Err(format!("配置校验未通过：{detail}"));
        }

        // 校验通过后再清理孤儿内核并等待本地监听端口释放
        crate::services::singbox_engine::cleanup_orphan_cores(&config_path);
        if !check_ports.is_empty()
            && !crate::services::singbox_engine::wait_for_loopback_ports(
                &check_ports,
                crate::services::singbox_engine::PORT_DRAIN_TIMEOUT,
            )
        {
            return Err("本地代理端口还在释放上一轮连接，请稍后再试。".to_string());
        }

        // 起进程: stdout/stderr → singbox.log (每次截断, 对齐客户端)
        let log_file = std::fs::OpenOptions::new()
            .create(true)
            .write(true)
            .truncate(true)
            .open(&log_path)
            .map_err(|e| format!("打开日志失败: {e}"))?;
        let mut run_cmd = Command::new(binary);
        configure_hidden_command(&mut run_cmd);
        let child = run_cmd
            .args(["run", "-c", config_path.to_string_lossy().as_ref()])
            .current_dir(config_path.parent().unwrap_or(Path::new(".")).to_path_buf())
            .stdout(Stdio::from(log_file.try_clone().map_err(|e| format!("日志克隆失败: {e}"))?))
            .stderr(Stdio::from(log_file))
            .spawn()
            .map_err(|e| format!("内核启动失败: {e}"))?;

        // Job Object 绑定: 服务进程死 → 孤儿内核随删 (否则僵尸占着
        // 19095/2080 端口, 服务重启后的新内核绑不上)。尽力而为。
        #[cfg(windows)]
        {
            let job = self.lock().job;
            if job != 0 {
                winjob::assign_pid(job, child.id());
            }
        }

        let generation = self.lock().generation;
        self.lock().process = Some(child);
        self.spawn_exit_watcher(generation);
        Ok(generation)
    }

    /// 停止内核。返回「是否确认已经停干净」—— 客户端据此如实上报 (不撒谎)。
    /// 有界等待 1.2s + 强杀 (与客户端 stop / Mac 同款)。
    pub fn stop(&self) -> bool {
        let mut guard = self.lock();
        guard.intentional_stop = true;
        let mut stopped = true;
        let had_process = guard.process.is_some();
        if let Some(child) = guard.process.as_mut() {
            let exited = matches!(child.try_wait(), Ok(Some(_)));
            if !exited {
                let _ = child.kill();
                let deadline = Instant::now() + Duration::from_millis(1200);
                loop {
                    match child.try_wait() {
                        Ok(Some(_)) => break,
                        Ok(None) if Instant::now() < deadline => {
                            std::thread::sleep(Duration::from_millis(50));
                        }
                        Ok(None) => {
                            let _ = child.kill();
                            std::thread::sleep(Duration::from_millis(100));
                            if child.try_wait().ok().flatten().is_none() {
                                stopped = false;
                                break;
                            }
                            break;
                        }
                        Err(_) => break,
                    }
                }
            }
            if stopped {
                guard.process = None;
            } else {
                stopped = child.try_wait().ok().flatten().is_some();
            }
        }
        let check_ports = guard.check_ports.clone();
        drop(guard);
        if stopped && had_process {
            let config_path = self.config_path();
            crate::services::singbox_engine::cleanup_orphan_cores(&config_path);
            if !check_ports.is_empty() {
                let _ = crate::services::singbox_engine::wait_for_loopback_ports(
                    &check_ports,
                    Duration::from_millis(800),
                );
            }
        }
        stopped
    }

    /// 意外退出监视 (身份守卫: 世代不符或主动停止 → 静默退出)。
    fn spawn_exit_watcher(&self, generation: u64) {
        let inner = Arc::clone(&self.inner);
        let cb = Arc::clone(&self.exit_cb);
        std::thread::spawn(move || {
            loop {
                std::thread::sleep(Duration::from_millis(300));
                let exited = {
                    let mut guard = inner.lock().unwrap_or_else(|e| e.into_inner());
                    if guard.generation != generation {
                        return;
                    }
                    if guard.intentional_stop {
                        return;
                    }
                    match guard.process.as_mut() {
                        Some(child) => match child.try_wait() {
                            Ok(Some(status)) => {
                                guard.process = None;
                                Some(status.code().unwrap_or(-1))
                            }
                            Ok(None) => None,
                            Err(_) => None,
                        },
                        None => None,
                    }
                };
                if let Some(code) = exited {
                    // 审查 OBS-e: 与全文件其余锁一致 (into_inner)。
                    if let Some(cb) = cb.lock().unwrap_or_else(|e| e.into_inner()).as_ref() {
                        cb(code);
                    }
                    return;
                }
            }
        });
    }
}

/// 服务定位 sing-box.exe 用的候选 (与客户端 locate_binary 同思路):
/// 服务 exe 同目录及其 binaries/ 子目录 (NSIS resources 两种落位通吃)。
fn service_binary_name() -> &'static str {
    #[cfg(windows)]
    {
        "sing-box.exe"
    }
    #[cfg(not(windows))]
    {
        "sing-box"
    }
}

pub fn locate_service_binary(exe_dir: &Path) -> Option<PathBuf> {
    let name = service_binary_name();
    for candidate in [exe_dir.join(name), exe_dir.join("binaries").join(name)] {
        if candidate.is_file() {
            return Some(candidate);
        }
    }
    None
}

/// Windows Job Object (KILL_ON_JOB_CLOSE): 把内核的命绑在服务进程上 ——
/// 服务崩溃/被杀时 job 句柄关闭, 孤儿 sing-box 随系统回收。没有它, 僵尸会
/// 占着 19095/2080 端口, 服务重启 (SCM 失败动作) 后的新内核绑不上。
#[cfg(windows)]
mod winjob {
    use core::ffi::c_void;

    const PROCESS_SET_QUOTA: u32 = 0x0100;
    const PROCESS_TERMINATE: u32 = 0x0001;
    const JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE: u32 = 0x00002000;
    const JOB_OBJECT_EXTENDED_LIMIT_INFORMATION: u32 = 9;

    /// SDK IO_COUNTERS: 6 × ULONGLONG (48B)。审查 MIN-B: 原只写 3 个字段,
    /// ExtendedLimitInformation 整体尺寸短 24B (120 vs SDK 144), IoCounters
    /// 之后的字段偏移整体前移 —— 内核严格校验长度时 create() 静默失败,
    /// 孤儿保护整体失效。
    #[repr(C)]
    struct IoCounters {
        read_operation_count: i64,
        write_operation_count: i64,
        other_operation_count: i64,
        read_transfer_count: i64,
        write_transfer_count: i64,
        other_transfer_count: i64,
    }

    #[repr(C)]
    struct BasicLimitInformation {
        per_process_user_time_limit: i64,
        per_job_user_time_limit: i64,
        limit_flags: u32,
        minimum_working_set_size: usize,
        maximum_working_set_size: usize,
        active_process_limit: u32,
        affinity: usize,
        priority_class: u32,
        scheduling_class: u32,
    }

    #[repr(C)]
    struct ExtendedLimitInformation {
        basic_limit_information: BasicLimitInformation,
        io_counters: IoCounters,
        process_memory_limit: usize,
        job_memory_limit: usize,
        peak_process_memory_used: usize,
        peak_job_memory_used: usize,
    }

    #[link(name = "kernel32")]
    unsafe extern "system" {
        fn CreateJobObjectW(lp_job_attributes: *const c_void, lp_name: *const u16) -> isize;
        fn SetInformationJobObject(
            h_job: isize,
            job_object_info_class: u32,
            lp_job_information: *mut c_void,
            job_object_info_length: u32,
        ) -> i32;
        fn OpenProcess(dw_desired_access: u32, b_inherit_handle: i32, dw_process_id: u32) -> isize;
        fn AssignProcessToJobObject(h_job: isize, h_process: isize) -> i32;
        fn CloseHandle(h_object: isize) -> i32;
        fn GetLastError() -> u32;
    }

    /// 建 KILL_ON_JOB_CLOSE 的 Job。失败 → 0 (降级无 Job, 调用方跳过绑定)。
    pub fn create() -> isize {
        unsafe {
            let job = CreateJobObjectW(core::ptr::null(), core::ptr::null());
            if job == 0 || job == -1 {
                return 0;
            }
            let mut limits = ExtendedLimitInformation {
                basic_limit_information: BasicLimitInformation {
                    per_process_user_time_limit: 0,
                    per_job_user_time_limit: 0,
                    limit_flags: JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE,
                    minimum_working_set_size: 0,
                    maximum_working_set_size: 0,
                    active_process_limit: 0,
                    affinity: 0,
                    priority_class: 0,
                    scheduling_class: 0,
                },
                io_counters: IoCounters {
                    read_operation_count: 0,
                    write_operation_count: 0,
                    other_operation_count: 0,
                    read_transfer_count: 0,
                    write_transfer_count: 0,
                    other_transfer_count: 0,
                },
                process_memory_limit: 0,
                job_memory_limit: 0,
                peak_process_memory_used: 0,
                peak_job_memory_used: 0,
            };
            if SetInformationJobObject(
                job,
                JOB_OBJECT_EXTENDED_LIMIT_INFORMATION,
                &mut limits as *mut _ as *mut c_void,
                std::mem::size_of::<ExtendedLimitInformation>() as u32,
            ) == 0
            {
                // 审查 MIN-B: 失败不再静默 —— 否则孤儿保护整体失效而无从查起。
                log::warn!(
                    "SetInformationJobObject 失败 (err {}) —— 降级无 Job, 服务崩溃时孤儿内核不随删",
                    GetLastError()
                );
                CloseHandle(job);
                return 0;
            }
            job
        }
    }

    /// 把进程 (按 pid) 绑进 job。尽力而为: 失败只警告, 不影响主流程。
    pub fn assign_pid(job: isize, pid: u32) {
        unsafe {
            let proc = OpenProcess(PROCESS_SET_QUOTA | PROCESS_TERMINATE, 0, pid);
            if proc == 0 || proc == -1 {
                log::warn!("Job 绑定失败: OpenProcess err {}", GetLastError());
                return;
            }
            if AssignProcessToJobObject(job, proc) == 0 {
                log::warn!(
                    "Job 绑定失败: AssignProcessToJobObject err {}",
                    GetLastError()
                );
            }
            CloseHandle(proc);
        }
    }

    pub fn close(job: isize) {
        unsafe {
            CloseHandle(job);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// 假内核: check → 0; run → 睡 30s (被 stop 杀掉)。
    #[cfg(unix)]
    fn fake_binary(dir: &Path, run_sleep_ms: u64) -> PathBuf {
        let path = dir.join("fake-sing-box");
        std::fs::write(
            &path,
            format!(
                "#!/bin/sh\nif [ \"$1\" = \"check\" ]; then exit 0; fi\nsleep {}\n",
                run_sleep_ms as f64 / 1000.0
            ),
        )
        .unwrap();
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            let mut perms = std::fs::metadata(&path).unwrap().permissions();
            perms.set_mode(0o755);
            std::fs::set_permissions(&path, perms).unwrap();
        }
        path
    }

    #[cfg(unix)]
    #[test]
    fn runner_lifecycle_start_stop() {
        let dir = tempfile::tempdir().unwrap();
        let binary = fake_binary(dir.path(), 30_000);
        // 假内核不绑定 2080/19095, 用空待检端口列表避免被宿主机运行中的代理干扰
        let runner = EngineRunner::new_with_ports(dir.path().join("work"), Vec::new());
        let gen = runner
            .start(&binary, br#"{"log":{},"inbounds":[]}"#)
            .expect("启动应成功");
        assert_eq!(gen, 1);
        assert!(runner.is_running(), "内核应在跑");
        assert!(runner.stop(), "stop 应确认停干净");
        assert!(!runner.is_running());
        // 幂等
        assert!(runner.stop());
        // 日志与配置文件都落在 work_dir
        assert!(runner.config_path().is_file());
        assert!(runner.log_path().is_file());
    }

    #[cfg(unix)]
    #[test]
    fn runner_check_failure_surfaces_detail() {
        let dir = tempfile::tempdir().unwrap();
        let binary = dir.path().join("bad-sing-box");
        std::fs::write(
            &binary,
            "#!/bin/sh\nif [ \"$1\" = \"check\" ]; then echo '配置炸了' >&2; exit 1; fi\nsleep 30\n",
        )
        .unwrap();
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            let mut perms = std::fs::metadata(&binary).unwrap().permissions();
            perms.set_mode(0o755);
            std::fs::set_permissions(&binary, perms).unwrap();
        }
        // 即便宿主机 2080/19095 被占用, 静态 check 失败也必须立即暴露而不空等 60s
        let runner = EngineRunner::new(dir.path().join("work"));
        let err = runner.start(&binary, b"{}").unwrap_err();
        assert!(err.contains("配置校验未通过"), "错误应带校验细节: {err}");
        assert!(err.contains("配置炸了"));
        assert!(!runner.is_running());
    }

    /// 意外退出 → 回调触发 (服务据此向客户端推 engine_exited)。
    #[cfg(unix)]
    #[test]
    fn runner_unexpected_exit_fires_callback() {
        let dir = tempfile::tempdir().unwrap();
        // run 分支 0.3s 后自然退出
        let binary = fake_binary(dir.path(), 300);
        let runner = EngineRunner::new_with_ports(dir.path().join("work"), Vec::new());
        let (tx, rx) = std::sync::mpsc::channel::<i32>();
        let tx = Arc::new(tx);
        runner.set_exit_callback(Arc::new(move |code| {
            let _ = tx.send(code);
        }));
        runner.start(&binary, b"{}").unwrap();
        let code = rx.recv_timeout(Duration::from_secs(5)).expect("退出回调应触发");
        assert_eq!(code, 0);
    }

    #[cfg(unix)]
    #[test]
    fn runner_stop_suppresses_exit_callback() {
        let dir = tempfile::tempdir().unwrap();
        let binary = fake_binary(dir.path(), 30_000);
        let runner = EngineRunner::new_with_ports(dir.path().join("work"), Vec::new());
        let (tx, rx) = std::sync::mpsc::channel::<()>();
        let tx = Arc::new(tx);
        runner.set_exit_callback(Arc::new(move |_| {
            let _ = tx.send(());
        }));
        runner.start(&binary, b"{}").unwrap();
        assert!(runner.stop());
        // 主动停止不应触发退出回调 (intentional_stop 守卫)
        assert!(rx.recv_timeout(Duration::from_millis(700)).is_err());
    }

    #[test]
    fn locate_service_binary_prefers_direct_then_binaries() {
        let dir = tempfile::tempdir().unwrap();
        let name = service_binary_name();
        assert!(locate_service_binary(dir.path()).is_none());
        std::fs::write(dir.path().join(name), b"MZ").unwrap();
        assert_eq!(
            locate_service_binary(dir.path()),
            Some(dir.path().join(name))
        );
    }
}