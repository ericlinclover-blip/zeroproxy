//! singbox_engine —— 内嵌 sing-box 进程管理 (移植自 SingBoxEngine.swift)。
//!
//! 语义与 Mac 逐条对齐:
//! - start: 停旧内核 → 新 UUID secret → patchConfig → 写 runtime-config.json →
//!   `sing-box check -c` 校验 → 起进程 (stdout/stderr → singbox.log) →
//!   waitUntilReady (轮询 /version, 120ms 间隔, 4.5s 上限) → 起流量 WebSocket;
//! - stop: 返回「是否确认停干净」—— 调用方据此如实上报 (界面不许撒谎);
//! - 意外退出: 世代号身份守卫 (热重载换进程后, 旧进程的退出事件不得冒充) →
//!   onUnexpectedExit 回调;
//! - 流量流: ws://127.0.0.1:19095/traffic?token=<secret>, 帧 {up,down};
//!   断线按 1s/2s/5s 退避重连 (intentionalStop 时不重连) —— Mac 的同款教训:
//!   内核重启掐断流后若直接 break, 速率永远显示 0;
//! - queryActiveProxy: /proxies → 🚀 节点选择.now → ♻️ 自动选择.now → "自动优选",
//!   嵌套 now 下钻; 延迟 = history 末条 delay > 0;
//! - 延迟探测: /group/♻️ 自动选择/delay?url=…generate_204&timeout=4000。
//!
//! 服务化 (Windows): 桥接 Arc<ServiceBridge> 在线时, start/stop/is_running 走
//! 常驻服务路径 —— 内核由 SYSTEM 服务起停 (TUN 免弹窗), 配置经管道送达,
//! check 在服务侧做; 就绪等待/流量/延迟仍走 127.0.0.1 回环 (跨会话不变)。
//! 服务离线 → 自动降级本地子进程模式, 功能不缺失。
//!
//! 进程管理用 std::process (跨平台), 二进制定位在 macOS 开发机上可回落
//! /opt/homebrew/bin/sing-box 便于联调; Windows 上按 bundle.resources 布局找。

use crate::core::config_patch::{self, ConfigPatchError, PatchOptions};
use crate::core::routing::TakeoverMode;
use crate::services::rpc;
use crate::services::service_bridge::ServiceBridge;
use futures_util::StreamExt;
use serde_json::Value;
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::atomic::{AtomicBool, AtomicI64, Ordering};
use std::sync::{Arc, Mutex, MutexGuard};
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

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

pub const MIXED_PORT: u16 = config_patch::MIXED_PORT;
pub const CLASH_API_PORT: u16 = config_patch::CLASH_API_PORT;

#[derive(Debug)]
pub enum EngineError {
    /// 未找到内嵌的 sing-box 代理核心
    BinaryMissing,
    /// 配置校验未通过 (sing-box check 的 stderr 前 200 字符)
    InvalidConfig(String),
    /// 核心启动失败 (含日志尾 4 行)
    StartFailed(String),
}

impl EngineError {
    pub fn message(&self) -> String {
        self.message_for_lang("zh")
    }

    pub fn message_for_lang(&self, lang: &str) -> String {
        let en = lang == "en";
        match self {
            EngineError::BinaryMissing => {
                if en {
                    "Bundled sing-box core not found. Reinstall ZeroProxy and retry.".to_string()
                } else {
                    "未找到内嵌的 sing-box 代理核心，请确认安装包完整性。".to_string()
                }
            }
            EngineError::InvalidConfig(detail) => {
                let human = humanize_core_error(detail, lang);
                if human == strip_ansi(detail) && !looks_like_raw_core_log(detail) {
                    if en {
                        format!("Config check failed: {human}")
                    } else {
                        format!("配置校验未通过：{human}")
                    }
                } else {
                    human
                }
            }
            EngineError::StartFailed(detail) => humanize_core_error(detail, lang),
        }
    }
}

/// 去掉 ANSI 颜色码，避免把 sing-box 原始终端输出甩到界面。
pub fn strip_ansi(text: &str) -> String {
    let mut out = String::with_capacity(text.len());
    let bytes = text.as_bytes();
    let mut i = 0;
    while i < bytes.len() {
        if bytes[i] == 0x1b && i + 1 < bytes.len() && bytes[i + 1] == b'[' {
            i += 2;
            while i < bytes.len() {
                let b = bytes[i];
                i += 1;
                if (0x40..=0x7e).contains(&b) {
                    break;
                }
            }
            continue;
        }
        let ch = text[i..].chars().next().unwrap_or('\u{fffd}');
        if ch == '\n' || ch == '\t' || (!ch.is_control() && ch != '\u{7f}') {
            out.push(ch);
        }
        i += ch.len_utf8();
    }
    out.trim().to_string()
}

fn looks_like_raw_core_log(raw: &str) -> bool {
    let lower = strip_ansi(raw).to_ascii_lowercase();
    lower.contains("fatal")
        || lower.contains("panic:")
        || lower.contains("inbound/")
        || lower.contains("outbound/")
        || lower.contains("listen tcp")
        || lower.contains("exit status")
        || lower.contains("address already in use")
}

/// 将 sing-box 原始日志翻译成人话（对齐 Mac humanizeCoreError）。
pub fn humanize_core_error(raw: &str, lang: &str) -> String {
    let clean = strip_ansi(raw);
    let lower = clean.to_ascii_lowercase();
    let en = lang == "en";

    if lower.contains("address already in use") || lower.contains("eaddrinuse") {
        let port = if lower.contains(":19095") { "19095" } else { "2080" };
        return if en {
            format!("Local proxy port ({port}) is still closing the previous session. Retry in a moment.")
        } else {
            format!("本地代理端口（{port}）还在释放上一轮连接，请稍后再试。")
        };
    }
    if lower.contains("operation not permitted")
        || lower.contains("permission denied")
        || lower.contains("eacces")
        || lower.contains("access is denied")
    {
        return if en {
            "Insufficient permissions to initialize the tunnel. Repair the background service or switch to Smart Proxy mode.".to_string()
        } else {
            "权限不足，无法建立网络通道。请先一键修复常驻服务，或切回「无感智能代理」模式。".to_string()
        };
    }
    if lower.contains("wintun")
        || lower.contains("inbound/tun")
        || lower.contains("auto_route")
        || lower.contains("configure tun")
        || lower.contains("tun ")
    {
        return if en {
            "System TUN virtual adapter could not finish setup. Retry in a moment or switch back to Smart Proxy mode.".to_string()
        } else {
            "系统虚拟网卡初始化未完成，请稍后重试，或暂时切回「无感智能代理」模式。".to_string()
        };
    }
    if lower.contains("decode config")
        || (lower.contains("invalid") && lower.contains("json"))
        || (lower.contains("check") && lower.contains("config"))
    {
        return if en {
            "Configuration validation failed. Tap \"Sync Config\" and retry.".to_string()
        } else {
            "节点配置校验未通过，请点击「同步配置」后重试。".to_string()
        };
    }
    if clean.is_empty() || lower.contains("未在预期时间内") || lower.contains("did not respond") {
        return if en {
            "Local acceleration core did not respond in time. Please retry.".to_string()
        } else {
            "本地加速核心未在预期时间内就绪，请重试连接。".to_string()
        };
    }
    if !looks_like_raw_core_log(&clean) {
        return clean;
    }
    if en {
        "Acceleration core could not start cleanly. Please retry or switch takeover mode.".to_string()
    } else {
        "加速核心未能正常启动，请稍后重试连接或切换接管模式。".to_string()
    }
}

/// 回环 TCP 端口当前是否可被立即绑定。
pub fn is_loopback_tcp_port_available(port: u16) -> bool {
    std::net::TcpListener::bind(("127.0.0.1", port)).is_ok()
}

/// 等待一组回环端口释放，避免旧核心刚退出就撞 address already in use。
pub fn wait_for_loopback_ports(ports: &[u16], timeout: Duration) -> bool {
    let deadline = Instant::now() + timeout;
    loop {
        if ports.iter().copied().all(is_loopback_tcp_port_available) {
            return true;
        }
        if Instant::now() >= deadline {
            return false;
        }
        std::thread::sleep(Duration::from_millis(50));
    }
}

fn client_runtime_ports() -> [u16; 2] {
    [MIXED_PORT, CLASH_API_PORT]
}

/// 回收命令行指向本客户端 runtime-config.json 的残留 sing-box，绝不误杀其它代理核心。
pub fn cleanup_orphan_cores(config_path: &Path) {
    let needle = config_path.to_string_lossy().replace('/', "\\");
    let needle_fwd = config_path.to_string_lossy().replace('\\', "/");
    for (pid, cmd) in list_singbox_processes() {
        let matched = !needle.is_empty()
            && (cmd.contains(&*config_path.to_string_lossy())
                || cmd.contains(&needle)
                || cmd.contains(&needle_fwd));
        if matched {
            terminate_pid(pid);
        }
    }
}

fn list_singbox_processes() -> Vec<(u32, String)> {
    #[cfg(windows)]
    {
        let mut cmd = Command::new("powershell");
        configure_hidden_command(&mut cmd);
        let output = cmd
            .args([
                "-NoProfile",
                "-NonInteractive",
                "-Command",
                // 分隔符必须用 [char]9 (真 TAB): PowerShell 单引号字符串里的 `t 不转义,
                // 旧写法输出字面量 "PID`tCMD", parse_pid_cmd_lines 解析失败 → 孤儿内核清理永不生效。
                "Get-CimInstance Win32_Process -Filter \"Name='sing-box.exe'\" | ForEach-Object { [string]$_.ProcessId + [char]9 + [string]$_.CommandLine }",
            ])
            .output();
        let Ok(out) = output else {
            return Vec::new();
        };
        parse_pid_cmd_lines(&String::from_utf8_lossy(&out.stdout))
    }
    #[cfg(not(windows))]
    {
        let output = Command::new("ps").args(["-axo", "pid=,args="]).output();
        let Ok(out) = output else {
            return Vec::new();
        };
        parse_pid_cmd_lines(&String::from_utf8_lossy(&out.stdout))
            .into_iter()
            .filter(|(_, cmd)| cmd.to_ascii_lowercase().contains("sing-box"))
            .collect()
    }
}

pub fn parse_pid_cmd_lines(text: &str) -> Vec<(u32, String)> {
    let mut rows = Vec::new();
    for line in text.lines() {
        let trimmed = line.trim();
        if trimmed.is_empty() {
            continue;
        }
        let mut parts = trimmed.splitn(2, |c: char| c == '\t' || c == ' ');
        let Some(pid_s) = parts.next() else { continue };
        let Some(cmd) = parts.next() else { continue };
        if let Ok(pid) = pid_s.trim().parse::<u32>() {
            if pid > 0 {
                rows.push((pid, cmd.trim().to_string()));
            }
        }
    }
    rows
}

fn terminate_pid(pid: u32) {
    #[cfg(windows)]
    {
        let mut cmd = Command::new("taskkill");
        configure_hidden_command(&mut cmd);
        let _ = cmd.args(["/PID", &pid.to_string(), "/F"]).output();
    }
    #[cfg(not(windows))]
    {
        let _ = Command::new("kill").args(["-TERM", &pid.to_string()]).output();
        std::thread::sleep(Duration::from_millis(200));
        let _ = Command::new("kill").args(["-KILL", &pid.to_string()]).output();
    }
}

/// 旧核心退出后，2080 上已断开的连接仍可能暂时不能重新 bind。
/// 与 Mac 一样最多再等 60s；端口一空就返回，不会空等满。
pub const PORT_DRAIN_TIMEOUT: Duration = Duration::from_secs(60);

pub fn reclaim_runtime_ports(config_path: &Path) -> bool {
    reclaim_runtime_ports_notifying(config_path, None)
}

pub fn reclaim_runtime_ports_notifying(
    config_path: &Path,
    on_drain: Option<&(dyn Fn() + Send + Sync)>,
) -> bool {
    let ports = client_runtime_ports();
    if wait_for_loopback_ports(&ports, Duration::from_millis(400)) {
        return true;
    }
    cleanup_orphan_cores(config_path);
    if wait_for_loopback_ports(&ports, Duration::from_secs(1)) {
        return true;
    }
    if let Some(notify) = on_drain {
        notify();
    }
    wait_for_loopback_ports(&ports, PORT_DRAIN_TIMEOUT)
}

impl std::fmt::Display for EngineError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str(&self.message())
    }
}

impl std::error::Error for EngineError {}

impl From<ConfigPatchError> for EngineError {
    fn from(e: ConfigPatchError) -> Self {
        EngineError::InvalidConfig(e.to_string())
    }
}

type TrafficCallback = Arc<dyn Fn(i64, i64) + Send + Sync>;
type ExitCallback = Arc<dyn Fn(i32) + Send + Sync>;

struct EngineInner {
    process: Option<Child>,
    api_secret: String,
    /// 世代号: 每次 start/stop 递增 —— 退出监视线程的身份守卫 (对齐 Mac 的 process === finished)
    generation: u64,
    intentional_stop: bool,
    traffic_stop: Option<Arc<AtomicBool>>,
    config_path: PathBuf,
    cache_db_path: PathBuf,
    log_path: PathBuf,
    /// 服务桥 (Some = 服务化可用; 在线时 start/stop/is_running 走服务路径)。
    bridge: Option<Arc<ServiceBridge>>,
    /// 服务化模式当前会话 id —— engine_exited 事件的身份守卫
    /// (服务跨客户端重启存活, 世代号不通用, 只认会话 id)。
    service_session: String,
}

pub struct SingBoxEngine {
    inner: Arc<Mutex<EngineInner>>,
    traffic_cb: Arc<Mutex<Option<TrafficCallback>>>,
    exit_cb: Arc<Mutex<Option<ExitCallback>>>,
    drain_cb: Arc<Mutex<Option<Arc<dyn Fn() + Send + Sync>>>>,
    /// 复用本地 Clash API 回环客户端 (no_proxy), 避免 8s 遥测/就绪轮询反复重建连接池。
    local_http: reqwest::Client,
}

impl SingBoxEngine {
    /// work_dir = %LOCALAPPDATA%\ZeroProxy (与 Mac Application Support/ZeroProxyMac 对应)。
    pub fn new(work_dir: PathBuf) -> Self {
        let config_path = work_dir.join("runtime-config.json");
        let cache_db_path = work_dir.join("singbox-cache.db");
        let log_path = work_dir.join("singbox.log");
        let local_http = reqwest::Client::builder()
            .no_proxy()
            .timeout(Duration::from_secs(5))
            .build()
            .unwrap_or_else(|_| reqwest::Client::new());
        Self {
            inner: Arc::new(Mutex::new(EngineInner {
                process: None,
                api_secret: String::new(),
                generation: 0,
                intentional_stop: true,
                traffic_stop: None,
                config_path,
                cache_db_path,
                log_path,
                bridge: None,
                service_session: String::new(),
            })),
            traffic_cb: Arc::new(Mutex::new(None)),
            exit_cb: Arc::new(Mutex::new(None)),
            drain_cb: Arc::new(Mutex::new(None)),
            local_http,
        }
    }

    fn lock(&self) -> MutexGuard<'_, EngineInner> {
        self.inner.lock().unwrap_or_else(|e| e.into_inner())
    }

    pub fn set_traffic_callback(&self, cb: TrafficCallback) {
        *self.traffic_cb.lock().unwrap() = Some(cb);
    }

    pub fn set_exit_callback(&self, cb: ExitCallback) {
        *self.exit_cb.lock().unwrap() = Some(cb);
    }

    pub fn set_drain_callback(&self, cb: Arc<dyn Fn() + Send + Sync>) {
        *self.drain_cb.lock().unwrap() = Some(cb);
    }

    /// 装服务桥 (控制器启动后调用)。退出回调在此注册: 服务的 engine_exited
    /// 事件 → 会话守卫 + intentional_stop 守卫 → exit_cb (与本地退出监视同语义)。
    pub fn set_service_bridge(&self, bridge: Arc<ServiceBridge>) {
        let inner = Arc::clone(&self.inner);
        let exit_cb = Arc::clone(&self.exit_cb);
        bridge.set_exit_callback(Arc::new(move |code, session| {
            let accepted = {
                let guard = inner.lock().unwrap_or_else(|e| e.into_inner());
                !session.is_empty() && guard.service_session == session && !guard.intentional_stop
            };
            if !accepted {
                return;
            }
            if let Some(cb) = exit_cb.lock().unwrap_or_else(|e| e.into_inner()).as_ref() {
                cb(code);
            }
        }));
        self.lock().bridge = Some(bridge);
    }

    /// 内核是否在跑 (对齐 Mac isRunning)。服务化在线 → 问服务; 否则查本地子进程。
    pub fn is_running(&self) -> bool {
        let bridge = {
            let guard = self.lock();
            guard
                .bridge
                .as_ref()
                .filter(|b| b.online())
                .map(Arc::clone)
        };
        if let Some(bridge) = bridge {
            return bridge.engine_running().unwrap_or(false);
        }
        let mut guard = self.lock();
        match guard.process.as_mut() {
            Some(child) => match child.try_wait() {
                Ok(Some(_)) => false,
                Ok(None) => true,
                Err(_) => false,
            },
            None => false,
        }
    }

    /// 定位 sing-box 二进制 (对齐 Mac locateBinary 的多候选思路)。
    /// resource_dir 由调用方传入 (Tauri app.path().resource_dir()); exe 目录与
    /// cwd 的 binaries/ 作为开发机回落; macOS 上再回落 homebrew 路径便于联调。
    pub fn locate_binary(resource_dir: Option<&Path>) -> Option<PathBuf> {
        let name = sing_box_binary_name();
        let mut candidates: Vec<PathBuf> = Vec::new();
        if let Some(dir) = resource_dir {
            candidates.push(dir.join(&name));
            // 审查 MAJ-3: tauri.conf.json resources 写的是 "binaries/sing-box.exe"。
            // Tauri v2 解包后若保留 binaries/ 子路径 (而非拍平到资源目录根),
            // 只查 dir.join(name) 会永远 BinaryMissing。两个候选都查, 落位通吃。
            candidates.push(dir.join("binaries").join(&name));
        }
        if let Ok(exe) = std::env::current_exe() {
            if let Some(dir) = exe.parent() {
                candidates.push(dir.join(&name));
                candidates.push(dir.join("resources").join(&name));
                candidates.push(dir.join("bin").join(&name));
            }
        }
        if let Ok(cwd) = std::env::current_dir() {
            candidates.push(cwd.join("binaries").join(&name));
            candidates.push(cwd.join("src-tauri").join("binaries").join(&name));
        }
        #[cfg(not(windows))]
        {
            candidates.push(PathBuf::from("/opt/homebrew/bin/sing-box"));
            candidates.push(PathBuf::from("/usr/local/bin/sing-box"));
        }
        candidates
            .into_iter()
            .find(|p| p.is_file())
    }

    /// 启动内核。raw = 面板下发的原始 sing-box 配置。
    pub async fn start(
        &self,
        raw_server_config: &[u8],
        panel_host: &str,
        takeover: TakeoverMode,
        resource_dir: Option<&Path>,
    ) -> Result<(), EngineError> {
        // 旧内核必须确认停干净 (对齐 Mac: guard stop())
        if !self.stop() {
            return Err(EngineError::StartFailed(
                "旧内核仍在运行，未启动新内核".to_string(),
            ));
        }

        // 每会话新 secret (对齐 Mac UUID 去横线)
        let api_secret = uuid::Uuid::new_v4().simple().to_string();

        // 服务化: 桥在线 → 内核由常驻服务起停 (TUN 免弹窗), 本地二进制不需要。
        // 先顺手回收本客户端可能残留的本地子进程, 再将服务侧孤儿清理与端口 drain 交由具备 SYSTEM 权限的
        // EngineRunner::start() 执行, 避免普通用户客户端杀不掉服务侧孤儿却白等 60s 阻塞。
        let service_bridge = {
            let guard = self.lock();
            guard
                .bridge
                .as_ref()
                .filter(|b| b.online())
                .map(Arc::clone)
        };
        if let Some(bridge) = service_bridge {
            let local_cfg = self.lock().config_path.clone();
            cleanup_orphan_cores(&local_cfg);
            let session = uuid::Uuid::new_v4().to_string();
            return self
                .start_service(
                    &bridge,
                    &session,
                    raw_server_config,
                    panel_host,
                    takeover,
                    &api_secret,
                )
                .await;
        }

        let binary = Self::locate_binary(resource_dir).ok_or(EngineError::BinaryMissing)?;

        let (config_path, cache_db_path, log_path) = {
            let mut guard = self.lock();
            guard.intentional_stop = false;
            guard.api_secret = api_secret.clone();
            guard.generation += 1;
            (
                guard.config_path.clone(),
                guard.cache_db_path.clone(),
                guard.log_path.clone(),
            )
        };

        // 配置加工
        let cache_db_str = cache_db_path.to_string_lossy().into_owned();
        let patched = config_patch::patch_config(
            raw_server_config,
            &PatchOptions {
                panel_host,
                takeover,
                api_secret: &api_secret,
                cache_db_path: &cache_db_str,
            },
        )?;
        std::fs::create_dir_all(config_path.parent().unwrap_or(Path::new(".")))
            .map_err(|e| EngineError::StartFailed(e.to_string()))?;
        std::fs::write(&config_path, &patched)
            .map_err(|e| EngineError::StartFailed(format!("写入运行时配置失败: {e}")))?;

        // sing-box check -c (静态校验不占端口, 放在端口 drain 之前使坏配置秒报而非空等 60s)
        let check_binary = binary.clone();
        let check_config = config_path.to_string_lossy().into_owned();
        let check_out = tokio::task::spawn_blocking(move || {
            let mut cmd = Command::new(&check_binary);
            configure_hidden_command(&mut cmd);
            cmd.args(["check", "-c", &check_config]).output()
        })
        .await
        .map_err(|e| EngineError::StartFailed(e.to_string()))?
        .map_err(|e| EngineError::StartFailed(e.to_string()))?;
        if !check_out.status.success() {
            let text = String::from_utf8_lossy(&check_out.stderr).trim().to_string();
            let detail = if text.is_empty() {
                format!("exit {:?}", check_out.status.code())
            } else {
                text.chars().take(200).collect()
            };
            return Err(EngineError::InvalidConfig(detail));
        }

        let drain_cb = self.drain_cb.lock().unwrap().clone();
        let notify = || {
            if let Some(cb) = drain_cb.as_ref() {
                cb();
            }
        };
        if !reclaim_runtime_ports_notifying(&config_path, Some(&notify)) {
            return Err(EngineError::StartFailed(
                "listen tcp 127.0.0.1:2080: bind: address already in use".to_string(),
            ));
        }

        // 起进程: stdout/stderr → singbox.log (每次截断, 对齐 Mac; Windows CREATE_NO_WINDOW)
        let log_file = std::fs::OpenOptions::new()
            .create(true)
            .write(true)
            .truncate(true)
            .open(&log_path)
            .map_err(|e| EngineError::StartFailed(format!("打开日志失败: {e}")))?;
        let mut run_cmd = Command::new(&binary);
        configure_hidden_command(&mut run_cmd);
        let child = run_cmd
            .args(["run", "-c", config_path.to_string_lossy().as_ref()])
            .current_dir(
                config_path
                    .parent()
                    .unwrap_or(Path::new("."))
                    .to_path_buf(),
            )
            .stdout(Stdio::from(
                log_file
                    .try_clone()
                    .map_err(|e| EngineError::StartFailed(e.to_string()))?,
            ))
            .stderr(Stdio::from(log_file))
            .spawn()
            .map_err(|e| EngineError::StartFailed(e.to_string()))?;

        let generation = self.lock().generation;
        {
            let mut guard = self.lock();
            guard.process = Some(child);
        }

        // TUN 需要建虚拟网卡与系统路由表，给足 8.5s；智能代理 5.0s（对齐 Mac）。
        let ready_ms = if matches!(takeover, TakeoverMode::EnhancedTun) {
            8500
        } else {
            5000
        };
        let ready = self.wait_until_ready(Duration::from_millis(ready_ms)).await;
        if !ready {
            let tail = self.read_log_tail();
            self.stop();
            return Err(EngineError::StartFailed(if tail.is_empty() {
                "本地内核未在预期时间内响应".to_string()
            } else {
                tail
            }));
        }

        // 退出监视线程 (身份守卫: 世代号不符 → 静默退出)
        self.spawn_exit_watcher(generation);

        // 流量 WebSocket
        self.start_traffic_stream();

        Ok(())
    }

    /// 服务化启动: 配置经管道送服务, 服务侧做 check + spawn;
    /// 就绪/流量/延迟走回环 (跨会话不变, 与本地模式同款)。
    async fn start_service(
        &self,
        bridge: &Arc<ServiceBridge>,
        session: &str,
        raw_server_config: &[u8],
        panel_host: &str,
        takeover: TakeoverMode,
        api_secret: &str,
    ) -> Result<(), EngineError> {
        // cache_db 落服务侧工作目录 (%PROGRAMDATA%\ZeroProxy —— SYSTEM 可写;
        // 客户端进程对服务目录只有读权限, 缓存必须放服务侧)
        let cache_db = bridge
            .service_work_dir()
            .unwrap_or_else(|| std::env::temp_dir().join("zeroproxy-service"))
            .join("singbox-cache.db");
        let cache_db_str = cache_db.to_string_lossy().into_owned();
        let patched = config_patch::patch_config(
            raw_server_config,
            &PatchOptions {
                panel_host,
                takeover,
                api_secret,
                cache_db_path: &cache_db_str,
            },
        )?;
        let config_b64 = rpc::encode_config_b64(&patched);

        {
            let mut guard = self.lock();
            guard.intentional_stop = false;
            guard.api_secret = api_secret.to_string();
            guard.generation += 1;
            guard.service_session = session.to_string();
        }

        // 服务侧 check + spawn (阻塞管道调用 → spawn_blocking;
        // start_engine Err = 校验未通过或启动失败, 服务侧已如实带回)
        let b = Arc::clone(bridge);
        let b64 = config_b64;
        let s = session.to_string();
        let started = tokio::task::spawn_blocking(move || b.start_engine(&b64, &s))
            .await
            .map_err(|e| EngineError::StartFailed(e.to_string()))?;
        if started.is_err() {
            let mut guard = self.lock();
            guard.intentional_stop = true;
            guard.service_session.clear();
        }
        started.map_err(EngineError::StartFailed)?;

        let ready_ms = if matches!(takeover, TakeoverMode::EnhancedTun) {
            8500
        } else {
            5000
        };
        let ready = self.wait_until_ready(Duration::from_millis(ready_ms)).await;
        if !ready {
            let tail = self.read_log_tail();
            self.stop();
            return Err(EngineError::StartFailed(if tail.is_empty() {
                "本地内核未在预期时间内响应".to_string()
            } else {
                tail
            }));
        }

        // 流量 WebSocket (回环, 与本地模式同款)
        self.start_traffic_stream();

        Ok(())
    }

    /// 停止内核。返回「是否确认已经停干净」—— 调用方必须据此如实上报状态。
    /// 同步停止并确认内核退出。
    ///
    /// 审查 MIN-6 (已知边界, 刻意不改): 内部 std Mutex + 最长 ~1.3s 等待会阻塞
    /// 调用线程。保持同步的理由: ① cleanup_before_termination (托盘退出) 必须
    /// 同步形态; ② 等待有界 (1.2s + 100ms 强杀, 对齐 Mac); ③ async 调用点在
    /// rt-multi-thread 上, 单 worker 短暂停顿由其余 worker 吸收; ④ 调用方多数
    /// 已持 op_lock, 串行化本就是目的。真机若观察到 UI 卡顿再改 Arc +
    /// spawn_blocking。
    pub fn stop(&self) -> bool {
        // 簿记 (两模式共用) + 抽出服务桥与是否存在活动服务会话
        let (service_bridge, had_service_session) = {
            let mut guard = self.lock();
            guard.intentional_stop = true;
            guard.generation += 1;
            if let Some(flag) = guard.traffic_stop.take() {
                flag.store(true, Ordering::SeqCst);
            }
            let had_sess = !guard.service_session.is_empty();
            (guard.bridge.as_ref().map(Arc::clone), had_sess)
        };

        // 服务化: 内核在服务里。RPC 必须在锁外做 —— 服务停内核时会推
        // engine_exited, 桥读线程要拿引擎锁分发事件; 持锁等应答会互等到超时。
        let mut service_stopped: Option<bool> = None;
        let mut called_service_stop = false;
        if let Some(bridge) = service_bridge {
            if !bridge.online() {
                // 服务离线: 内核命运不可控 (服务侧 Job Object 收孤儿),
                // 视为已停放行; 端口真被占时下次 start 以就绪失败暴露。
                self.lock().service_session.clear();
                service_stopped = Some(true);
            } else {
                called_service_stop = true;
                let stopped = bridge.stop_engine();
                if stopped {
                    self.lock().service_session.clear();
                }
                service_stopped = Some(stopped);
            }
        }

        let mut guard = self.lock();
        let mut stopped = service_stopped.unwrap_or(true);
        let had_local = guard.process.is_some();
        if let Some(child) = guard.process.as_mut() {
            let exited = matches!(child.try_wait(), Ok(Some(_)));
            if !exited {
                let _ = child.kill();
                // 等最多 1.2s (对齐 Mac), 之后强杀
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
        let config_path = guard.config_path.clone();
        drop(guard);
        // 仅当本次确实停止了本地进程或活跃服务会话时做有界短等 (800ms, 对齐 EngineRunner::stop),
        // 严禁在 stop()/退出路径调用 60s 的 reclaim_runtime_ports 导致无连接退出卡死 1 分钟。
        if stopped && (had_local || (called_service_stop && had_service_session)) {
            if had_local {
                cleanup_orphan_cores(&config_path);
            }
            let _ = wait_for_loopback_ports(&client_runtime_ports(), Duration::from_millis(800));
        }
        stopped
    }

    async fn wait_until_ready(&self, timeout: Duration) -> bool {
        let secret = self.lock().api_secret.clone();
        let url = format!("http://127.0.0.1:{CLASH_API_PORT}/version");
        let deadline = Instant::now() + timeout;
        while Instant::now() < deadline {
            if !self.is_running() {
                return false; // 进程已死, 不必再等
            }
            let ok = self
                .local_http
                .get(&url)
                .timeout(Duration::from_secs(1))
                .bearer_auth(&secret)
                .send()
                .await
                .map(|r| r.status().is_success())
                .unwrap_or(false);
            if ok {
                return true;
            }
            tokio::time::sleep(Duration::from_millis(120)).await;
        }
        false
    }

    /// 查当前节点与延迟 (对齐 Mac queryActiveProxy)。失败 → ("自动优选", None)。
    pub async fn query_active_proxy(&self) -> (String, Option<i64>) {
        let (node, lat, _) = self.query_node_metrics().await;
        (node, lat)
    }

    /// 采集本地 Clash API 每节点聚合延迟与失败率 (补齐 Hysteria 2 / QUIC; 绝不采集域名或连接明细)。
    pub async fn query_node_metrics(
        &self,
    ) -> (String, Option<i64>, Vec<crate::services::panel_client::ClientNodeMetric>) {
        let secret = self.lock().api_secret.clone();
        if secret.is_empty() {
            return ("自动优选".to_string(), None, Vec::new());
        }
        let url = format!("http://127.0.0.1:{CLASH_API_PORT}/proxies");
        let Ok(resp) = self
            .local_http
            .get(&url)
            .timeout(Duration::from_secs(3))
            .bearer_auth(&secret)
            .send()
            .await
        else {
            return ("自动优选".to_string(), None, Vec::new());
        };
        let Ok(value) = resp.json::<Value>().await else {
            return ("自动优选".to_string(), None, Vec::new());
        };
        Self::extract_node_metrics(&value)
    }

    /// 纯函数解析 Clash API `/proxies` JSON -> (活跃节点, 活跃延迟, 每节点聚合指标)。
    pub fn extract_node_metrics(
        value: &Value,
    ) -> (String, Option<i64>, Vec<crate::services::panel_client::ClientNodeMetric>) {
        let Some(proxies) = value.get("proxies").and_then(Value::as_object) else {
            return ("自动优选".to_string(), None, Vec::new());
        };
        let now_of = |tag: &str| {
            proxies
                .get(tag)
                .and_then(|p| p.get("now"))
                .and_then(Value::as_str)
                .map(str::to_string)
        };
        let mut current = now_of("🚀 节点选择")
            .or_else(|| now_of("♻️ 自动选择"))
            .unwrap_or_else(|| "自动优选".to_string());
        if let Some(nested) = now_of(&current) {
            if !nested.is_empty() {
                current = nested;
            }
        }
        let latency = proxies
            .get(&current)
            .and_then(|p| p.get("history"))
            .and_then(Value::as_array)
            .and_then(|h| h.last())
            .and_then(|last| last.get("delay"))
            .and_then(Value::as_i64)
            .filter(|d| *d > 0);

        let candidates: Vec<&str> = proxies
            .get("♻️ 自动选择")
            .or_else(|| proxies.get("🚀 节点选择"))
            .and_then(|g| g.get("all"))
            .and_then(Value::as_array)
            .map(|arr| arr.iter().filter_map(Value::as_str).collect())
            .unwrap_or_default();

        let mut metrics = Vec::new();
        let mut seen = std::collections::HashSet::new();
        for tag in candidates {
            if !seen.insert(tag) {
                continue;
            }
            if matches!(tag, "direct" | "DIRECT" | "♻️ 自动选择" | "🚀 节点选择") {
                continue;
            }
            let Some(item) = proxies.get(tag) else {
                continue;
            };
            if let Some(tp) = item.get("type").and_then(Value::as_str) {
                if matches!(
                    tp,
                    "Selector" | "URLTest" | "Fallback" | "LoadBalance" | "Direct" | "Reject" | "Block"
                ) {
                    continue;
                }
            }
            let mut ok_count: u32 = 0;
            let mut fail_count: u32 = 0;
            let mut latest_delay: Option<i64> = None;
            if let Some(hist) = item.get("history").and_then(Value::as_array) {
                for entry in hist {
                    if let Some(d) = entry.get("delay").and_then(Value::as_i64) {
                        if d > 0 {
                            ok_count = ok_count.saturating_add(1);
                            latest_delay = Some(d);
                        } else {
                            fail_count = fail_count.saturating_add(1);
                        }
                    }
                }
            }
            let total = ok_count.saturating_add(fail_count);
            if total == 0 && latest_delay.is_none() {
                continue;
            }
            let fail_rate = if total > 0 {
                Some((fail_count as f64) / (total as f64))
            } else {
                None
            };
            metrics.push(crate::services::panel_client::ClientNodeMetric {
                node: tag.to_string(),
                delay_ms: latest_delay,
                fail_rate,
                ok_count,
                fail_count,
                active: tag == current,
            });
            if metrics.len() >= 16 {
                break;
            }
        }
        (current, latency, metrics)
    }

    /// 通过本地 Clash API `PUT /proxies/{group}` 零断流热切新连接出口 (不重启内核、不掐断存量长连接)。
    pub async fn select_proxy(
        &self,
        group: &str,
        target: &str,
        fallback_order: &[String],
    ) -> Option<String> {
        let secret = self.lock().api_secret.clone();
        if secret.is_empty() {
            return None;
        }
        let list_url = format!("http://127.0.0.1:{CLASH_API_PORT}/proxies");
        let resp = self
            .local_http
            .get(&list_url)
            .timeout(Duration::from_secs(3))
            .bearer_auth(&secret)
            .send()
            .await
            .ok()?;
        let value = resp.json::<Value>().await.ok()?;
        let grp = value.get("proxies")?.get(group)?;
        let all: Vec<&str> = grp
            .get("all")?
            .as_array()?
            .iter()
            .filter_map(Value::as_str)
            .collect();
        let current_now = grp.get("now").and_then(Value::as_str).unwrap_or("");
        let chosen = if all.contains(&target) {
            target.to_string()
        } else {
            fallback_order
                .iter()
                .find(|cand| all.contains(&cand.as_str()))?
                .clone()
        };
        if current_now == chosen {
            return Some(chosen);
        }
        let encoded = percent_encode_path(group);
        let put_url = format!("http://127.0.0.1:{CLASH_API_PORT}/proxies/{encoded}");
        let put_resp = self
            .local_http
            .put(&put_url)
            .timeout(Duration::from_secs(3))
            .bearer_auth(&secret)
            .json(&serde_json::json!({ "name": chosen }))
            .send()
            .await
            .ok()?;
        if put_resp.status().is_success() {
            Some(chosen)
        } else {
            None
        }
    }

    /// 通过本地 Clash API 零断流热切出口模式 (entry / smart / landing), 不重启内核、不中断存量连接、离线可用。
    /// 返回 true 表示本地配置已具备「🚪 入口服务器」策略组并完成热切；false 表示需回退配置重载。
    pub async fn apply_exit_mode(
        &self,
        effective_mode: &str,
        default_chain: Option<&str>,
    ) -> bool {
        let secret = self.lock().api_secret.clone();
        if secret.is_empty() {
            return false;
        }
        let list_url = format!("http://127.0.0.1:{CLASH_API_PORT}/proxies");
        let Ok(resp) = self
            .local_http
            .get(&list_url)
            .timeout(Duration::from_secs(3))
            .bearer_auth(&secret)
            .send()
            .await
        else {
            return false;
        };
        let Ok(value) = resp.json::<Value>().await else {
            return false;
        };
        let Some(proxies) = value.get("proxies").and_then(Value::as_object) else {
            return false;
        };
        let g_entry = "🚪 入口服务器";
        let g_select = "🚀 节点选择";
        let g_landing = "🌍 落地节点";
        let g_streaming = "🎬 国际流媒体";
        if !proxies.contains_key(g_entry) {
            return false;
        }
        let landing_all: Vec<String> = proxies
            .get(g_landing)
            .and_then(|g| g.get("all"))
            .and_then(Value::as_array)
            .map(|arr| {
                arr.iter()
                    .filter_map(Value::as_str)
                    .map(str::to_string)
                    .collect()
            })
            .unwrap_or_default();
        let preferred_landing: Option<String> = default_chain
            .filter(|dc| !dc.is_empty() && landing_all.iter().any(|x| x == dc))
            .map(str::to_string)
            .or_else(|| landing_all.iter().find(|x| x.contains("链式")).cloned());

        let auto_fallback = ["♻️ 自动选择".to_string()];
        let select_fallback = [g_select.to_string()];
        let entry_select_fallback = [g_entry.to_string(), g_select.to_string()];
        let landing_entry_fallback = [g_landing.to_string(), g_entry.to_string()];

        match effective_mode {
            "entry" => {
                let ok_select = self
                    .select_proxy(g_select, g_entry, &auto_fallback)
                    .await
                    .is_some();
                let ok_landing = self
                    .select_proxy(g_landing, g_entry, &select_fallback)
                    .await
                    .is_some();
                let _ = self
                    .select_proxy(g_streaming, g_entry, &select_fallback)
                    .await;
                ok_select && ok_landing
            }
            "smart" => {
                let ok_select = self
                    .select_proxy(g_select, g_entry, &auto_fallback)
                    .await
                    .is_some();
                let ok_landing = match preferred_landing.as_deref() {
                    Some(target) => self
                        .select_proxy(g_landing, target, &entry_select_fallback)
                        .await
                        .is_some(),
                    None => true,
                };
                let _ = self
                    .select_proxy(g_streaming, g_landing, &entry_select_fallback)
                    .await;
                ok_select && ok_landing
            }
            "landing" => {
                let select_target = preferred_landing.as_deref().unwrap_or(g_landing);
                let ok_select = self
                    .select_proxy(g_select, select_target, &landing_entry_fallback)
                    .await
                    .is_some();
                let ok_landing = match preferred_landing.as_deref() {
                    Some(target) => self
                        .select_proxy(g_landing, target, &entry_select_fallback)
                        .await
                        .is_some(),
                    None => true,
                };
                let _ = self
                    .select_proxy(g_streaming, g_landing, &entry_select_fallback)
                    .await;
                ok_select && ok_landing
            }
            _ => false,
        }
    }

    /// 手动触发最快节点探测 (对齐 Mac triggerDelayProbe; 结果由下一次轮询读出)。
    pub async fn trigger_delay_probe(&self) {
        let secret = self.lock().api_secret.clone();
        if secret.is_empty() {
            return;
        }
        let group = percent_encode_path("♻️ 自动选择");
        let url = format!(
            "http://127.0.0.1:{CLASH_API_PORT}/group/{group}/delay?url=http://www.gstatic.com/generate_204&timeout=4000"
        );
        let _ = self
            .local_http
            .get(&url)
            .timeout(Duration::from_secs(5))
            .bearer_auth(&secret)
            .send()
            .await;
    }

    /// 触发全节点测速并通过 Clash API 零断流切换至延迟最低的健康节点。
    /// 返回 `Some((node, delay_ms))` 表示已切换至更优节点；`None` 表示当前已是最佳或无更优候选。
    pub async fn switch_to_fastest_node(&self) -> Option<(String, Option<i64>)> {
        self.trigger_delay_probe().await;
        let (current, _, metrics) = self.query_node_metrics().await;
        let best = pick_fastest_metric(&metrics)?;
        if best.node == current {
            return None;
        }
        let chosen = self
            .select_proxy("🚀 节点选择", &best.node, &[])
            .await?;
        Some((chosen, best.delay_ms))
    }

    /// 日志尾 4 行 (启动失败时如实上报用, 对齐 Mac readLogTail)。
    /// 服务化在线 → 读服务侧工作目录的日志 (%PROGRAMDATA% 用户可读)。
    fn read_log_tail(&self) -> String {
        let path = {
            let guard = self.lock();
            match guard.bridge.as_ref().filter(|b| b.online()) {
                Some(b) => match b.service_work_dir() {
                    Some(dir) => dir.join("singbox.log"),
                    None => guard.log_path.clone(),
                },
                None => guard.log_path.clone(),
            }
        };
        let Ok(text) = std::fs::read_to_string(&path) else {
            return String::new();
        };
        let mut lines: Vec<&str> = text.lines().rev().take(4).collect();
        lines.reverse();
        lines.join(" · ")
    }

    // ── 流量 WebSocket + /connections 增量回退 ──

    fn start_traffic_stream(&self) {
        let (secret, stop_flag) = {
            let mut guard = self.lock();
            if let Some(flag) = guard.traffic_stop.take() {
                flag.store(true, Ordering::SeqCst);
            }
            let flag = Arc::new(AtomicBool::new(false));
            guard.traffic_stop = Some(Arc::clone(&flag));
            (guard.api_secret.clone(), flag)
        };
        let url = format!("ws://127.0.0.1:{CLASH_API_PORT}/traffic?token={secret}");
        let last_ws_ms = Arc::new(AtomicI64::new(0));

        // 1) 主路径: Clash API WebSocket /traffic (同时携带 ?token= 与 Authorization: Bearer)
        {
            let cb = Arc::clone(&self.traffic_cb);
            let stop_ws = Arc::clone(&stop_flag);
            let ws_ts = Arc::clone(&last_ws_ms);
            let secret_ws = secret.clone();
            tauri::async_runtime::spawn(async move {
                use tokio_tungstenite::tungstenite::{
                    client::IntoClientRequest,
                    http::header::{HeaderValue, AUTHORIZATION},
                    Message,
                };
                let mut attempt: u32 = 0;
                loop {
                    if stop_ws.load(Ordering::SeqCst) {
                        return;
                    }
                    let req = match url.as_str().into_client_request() {
                        Ok(mut r) => {
                            if !secret_ws.is_empty() {
                                if let Ok(val) = HeaderValue::from_str(&format!("Bearer {secret_ws}")) {
                                    r.headers_mut().insert(AUTHORIZATION, val);
                                }
                            }
                            r
                        }
                        Err(e) => {
                            log::warn!("构造 /traffic WebSocket 请求失败: {e}");
                            return;
                        }
                    };
                    match tokio_tungstenite::connect_async(req).await {
                        Ok((mut ws, _)) => {
                            while let Some(msg) = ws.next().await {
                                if stop_ws.load(Ordering::SeqCst) {
                                    let _ = ws.close(None).await;
                                    return;
                                }
                                let Ok(msg) = msg else { break };
                                attempt = 0;
                                let parsed = match msg {
                                    Message::Text(text) => parse_traffic_frame(text.as_bytes()),
                                    Message::Binary(bin) => parse_traffic_frame(&bin),
                                    _ => None,
                                };
                                if let Some((up, down)) = parsed {
                                    ws_ts.store(now_epoch_ms(), Ordering::Relaxed);
                                    if let Some(cb) = cb.lock().unwrap().as_ref() {
                                        cb(up, down);
                                    }
                                }
                            }
                        }
                        Err(e) => {
                            if attempt == 0 {
                                log::warn!("Clash /traffic WebSocket 连接失败，将自动重试并启用 /connections 回退: {e}");
                            }
                        }
                    }
                    if stop_ws.load(Ordering::SeqCst) {
                        return;
                    }
                    attempt = (attempt + 1).min(3);
                    let delay = [1.0f64, 2.0, 5.0][(attempt - 1) as usize];
                    tokio::time::sleep(Duration::from_secs_f64(delay)).await;
                }
            });
        }

        // 2) 回退路径: 若 WS 超过 3s 无帧到达，轮询 /connections 累计字节差分计算真实吞吐
        {
            let cb = Arc::clone(&self.traffic_cb);
            let stop_poll = Arc::clone(&stop_flag);
            let ws_ts = Arc::clone(&last_ws_ms);
            let http = self.local_http.clone();
            let conn_url = format!("http://127.0.0.1:{CLASH_API_PORT}/connections");
            tauri::async_runtime::spawn(async move {
                let mut prev: Option<(u64, u64, Instant)> = None;
                loop {
                    tokio::time::sleep(Duration::from_millis(1500)).await;
                    if stop_poll.load(Ordering::SeqCst) {
                        return;
                    }
                    let last = ws_ts.load(Ordering::Relaxed);
                    if last > 0 && now_epoch_ms().saturating_sub(last) <= 3000 {
                        prev = None;
                        continue;
                    }
                    let Ok(resp) = http
                        .get(&conn_url)
                        .timeout(Duration::from_secs(2))
                        .bearer_auth(&secret)
                        .send()
                        .await
                    else {
                        continue;
                    };
                    let Ok(val) = resp.json::<Value>().await else {
                        continue;
                    };
                    let Some(up_total) = val.get("uploadTotal").and_then(Value::as_u64) else {
                        continue;
                    };
                    let Some(down_total) = val.get("downloadTotal").and_then(Value::as_u64) else {
                        continue;
                    };
                    let now = Instant::now();
                    if let Some((up_rate, down_rate)) =
                        compute_connections_rate(prev, up_total, down_total, now)
                    {
                        if let Some(cb) = cb.lock().unwrap().as_ref() {
                            cb(up_rate, down_rate);
                        }
                    }
                    prev = Some((up_total, down_total, now));
                }
            });
        }
    }

    // ── 意外退出监视 ──

    fn spawn_exit_watcher(&self, generation: u64) {
        let inner = Arc::clone(&self.inner);
        let cb = Arc::clone(&self.exit_cb);
        std::thread::spawn(move || {
            loop {
                std::thread::sleep(Duration::from_millis(300));
                let exited = {
                    let mut guard = inner.lock().unwrap_or_else(|e| e.into_inner());
                    // 身份守卫: 世代不符 = 进程已被替换 (热重载) → 静默退出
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
                    if let Some(cb) = cb.lock().unwrap().as_ref() {
                        cb(code);
                    }
                    return;
                }
            }
        });
    }
}

fn now_epoch_ms() -> i64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_millis() as i64)
        .unwrap_or(0)
}

/// 解析 Clash API `/traffic` 帧 (支持 Text/Binary JSON `{"up":..,"down":..}`)。
pub fn parse_traffic_frame(bytes: &[u8]) -> Option<(i64, i64)> {
    let value: Value = serde_json::from_slice(bytes).ok()?;
    let up = value.get("up").and_then(Value::as_i64)?;
    let down = value.get("down").and_then(Value::as_i64)?;
    Some((up.max(0), down.max(0)))
}

/// 由 `/connections` 两次累计字节快照差分出实时上下行速率 (bytes/s)。
pub fn compute_connections_rate(
    prev: Option<(u64, u64, Instant)>,
    cur_up: u64,
    cur_down: u64,
    now: Instant,
) -> Option<(i64, i64)> {
    let (prev_up, prev_down, prev_at) = prev?;
    let dt = now.saturating_duration_since(prev_at).as_secs_f64();
    if dt < 0.1 {
        return None;
    }
    let du = cur_up.checked_sub(prev_up)?;
    let dd = cur_down.checked_sub(prev_down)?;
    Some(((du as f64 / dt).round() as i64, (dd as f64 / dt).round() as i64))
}

/// 从节点指标列表中挑出延迟最低的健康节点 (正延迟且失败率 < 50%)。
pub fn pick_fastest_metric(
    metrics: &[crate::services::panel_client::ClientNodeMetric],
) -> Option<&crate::services::panel_client::ClientNodeMetric> {
    metrics
        .iter()
        .filter(|m| m.delay_ms.is_some_and(|d| d > 0) && m.fail_rate.unwrap_or(0.0) < 0.5)
        .min_by(|a, b| {
            let da = a.delay_ms.unwrap_or(i64::MAX);
            let db = b.delay_ms.unwrap_or(i64::MAX);
            da.cmp(&db).then_with(|| {
                let fa = a.fail_rate.unwrap_or(0.0);
                let fb = b.fail_rate.unwrap_or(0.0);
                fa.total_cmp(&fb)
            })
        })
}

fn sing_box_binary_name() -> &'static str {
    #[cfg(windows)]
    {
        "sing-box.exe"
    }
    #[cfg(not(windows))]
    {
        "sing-box"
    }
}

/// URL path 百分号编码 (对齐 Swift addingPercentEncoding(.urlPathAllowed) 的本用例语义:
/// 非 ASCII 与空格必须编码, 其余可打印 ASCII 保留)。纯函数, 可测。
fn percent_encode_path(s: &str) -> String {
    let mut out = String::with_capacity(s.len() * 3);
    for c in s.chars() {
        match c {
            'A'..='Z' | 'a'..='z' | '0'..='9' | '-' | '_' | '.' | '~' | '!' | '$' | '&' | '\''
            | '(' | ')' | '*' | '+' | ',' | ';' | '=' | ':' | '@' | '/' => out.push(c),
            _ => {
                for b in c.to_string().as_bytes() {
                    out.push_str(&format!("%{b:02X}"));
                }
            }
        }
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn percent_encode_matches_expected_group_name() {
        let encoded = percent_encode_path("♻️ 自动选择");
        assert_eq!(
            encoded,
            "%E2%99%BB%EF%B8%8F%20%E8%87%AA%E5%8A%A8%E9%80%89%E6%8B%A9"
        );
    }

    #[test]
    fn parse_traffic_frame_handles_valid_and_invalid_payloads() {
        assert_eq!(parse_traffic_frame(br#"{"up":1024,"down":4096}"#), Some((1024, 4096)));
        assert_eq!(parse_traffic_frame(br#"{"up":-5,"down":0}"#), Some((0, 0)));
        assert_eq!(parse_traffic_frame(br#"{"up":100}"#), None);
        assert_eq!(parse_traffic_frame(b"not-json"), None);
    }

    #[test]
    fn compute_connections_rate_calculates_delta_and_guards_reset() {
        let t0 = Instant::now();
        let t1 = t0 + Duration::from_secs(2);
        assert_eq!(compute_connections_rate(None, 100, 200, t0), None);
        assert_eq!(
            compute_connections_rate(Some((1000, 2000, t0)), 3000, 10000, t1),
            Some((1000, 4000))
        );
        // 内核重启导致累计值回绕归零时返回 None，避免负速率
        assert_eq!(
            compute_connections_rate(Some((5000, 9000, t0)), 100, 200, t1),
            None
        );
    }

    #[test]
    fn pick_fastest_metric_prefers_lowest_healthy_delay() {
        use crate::services::panel_client::ClientNodeMetric;
        let metrics = vec![
            ClientNodeMetric {
                node: "US-High".into(),
                delay_ms: Some(557),
                fail_rate: Some(0.0),
                ok_count: 3,
                fail_count: 0,
                active: true,
            },
            ClientNodeMetric {
                node: "HK-Flaky".into(),
                delay_ms: Some(45),
                fail_rate: Some(0.6),
                ok_count: 2,
                fail_count: 3,
                active: false,
            },
            ClientNodeMetric {
                node: "JP-Fast".into(),
                delay_ms: Some(118),
                fail_rate: Some(0.0),
                ok_count: 4,
                fail_count: 0,
                active: false,
            },
        ];
        let best = pick_fastest_metric(&metrics).unwrap();
        assert_eq!(best.node, "JP-Fast");
        assert_eq!(best.delay_ms, Some(118));
    }

    #[test]
    fn percent_encode_keeps_ascii_safe() {
        assert_eq!(percent_encode_path("abc-123_~.x/"), "abc-123_~.x/");
    }

    #[test]
    fn engine_error_messages_are_chinese_and_specific() {
        assert!(EngineError::BinaryMissing.message().contains("sing-box"));
        assert!(EngineError::InvalidConfig("x".into()).message().contains("配置校验未通过"));
        assert!(EngineError::StartFailed("y".into()).message().contains('y'));
        let raw = "\u{1b}[31mFATAL\u{1b}[0m[0000] start inbound/mixed[mixed-in]: listen tcp 127.0.0.1:2080: bind: address already in use";
        let zh = EngineError::StartFailed(raw.into()).message();
        assert!(zh.contains("2080"), "{zh}");
        assert!(zh.contains("释放"), "{zh}");
        assert!(!zh.contains("FATAL"), "{zh}");
        assert!(!zh.contains('\u{1b}'), "{zh}");
        let en = EngineError::StartFailed(raw.into()).message_for_lang("en");
        assert!(en.contains("2080"), "{en}");
        assert!(!en.contains("FATAL"), "{en}");
    }

    #[test]
    fn wait_for_loopback_ports_detects_occupied_and_released_socket() {
        let listener = std::net::TcpListener::bind(("127.0.0.1", 0)).unwrap();
        let port = listener.local_addr().unwrap().port();
        assert!(!is_loopback_tcp_port_available(port));
        assert!(!wait_for_loopback_ports(&[port], Duration::from_millis(150)));
        drop(listener);
        assert!(wait_for_loopback_ports(&[port], Duration::from_secs(2)));
        assert!(is_loopback_tcp_port_available(port));
    }

    #[test]
    fn parse_pid_cmd_lines_reads_ps_and_tab_rows() {
        let rows = parse_pid_cmd_lines("  101 /tmp/sing-box run -c /tmp/runtime-config.json\n202\tC:\\ZeroProxy\\sing-box.exe run -c C:\\Users\\a\\runtime-config.json\n");
        assert_eq!(rows[0].0, 101);
        assert!(rows[0].1.contains("runtime-config.json"));
        assert_eq!(rows[1].0, 202);
    }

    #[test]
    fn engine_starts_stopped() {
        let dir = tempfile::tempdir().unwrap();
        let engine = SingBoxEngine::new(dir.path().to_path_buf());
        assert!(!engine.is_running());
        // stop 无进程 → true (幂等)
        assert!(engine.stop());
    }

    /// 真进程集成测试 (缺 sing-box 二进制时跳过):
    /// 配置加工 → sing-box check → 起进程 → waitUntilReady → 节点查询 → stop。
    /// 本机 binaries/sing-box (darwin-arm64, gitignore 的联调件) 提供二进制;
    /// Windows 真机/CI 由 fetch-singbox.sh 放置 windows 版。
    #[tokio::test]
    async fn engine_real_process_lifecycle() {
        let Some(_binary) = SingBoxEngine::locate_binary(None) else {
            eprintln!("sing-box 未找到, 跳过真进程集成测试");
            return;
        };
        if std::net::TcpListener::bind(("127.0.0.1", MIXED_PORT)).is_err()
            || std::net::TcpListener::bind(("127.0.0.1", CLASH_API_PORT)).is_err()
        {
            eprintln!(
                "本机 127.0.0.1:{MIXED_PORT}/{CLASH_API_PORT} 已被其他代理实例占用, 跳过真进程集成测试"
            );
            return;
        }
        let dir = tempfile::tempdir().unwrap();
        let engine = SingBoxEngine::new(dir.path().to_path_buf());
        let raw: &[u8] = r#"{"outbounds":[
            {"type":"direct","tag":"direct"},
            {"type":"selector","tag":"🚀 节点选择","outbounds":["direct"]}
        ]}"#.as_bytes();
        engine
            .start(raw, "panel.example.com", TakeoverMode::SmartProxy, None)
            .await
            .expect("内核应能启动");
        assert!(engine.is_running(), "内核应在跑");
        // waitUntilReady 已过 (/version 可达); 节点查询应返回当前选中的档
        let (node, _latency) = engine.query_active_proxy().await;
        assert!(!node.is_empty(), "节点名非空");
        assert!(engine.stop(), "stop 应确认停干净");
        assert!(!engine.is_running());
        // stop 幂等
        assert!(engine.stop());
    }

    #[test]
    fn phase_a_extract_node_metrics_covers_hysteria2_and_fail_rate() {
        let payload = serde_json::json!({
            "proxies": {
                "🚀 节点选择": { "type": "Selector", "now": "♻️ 自动选择", "all": ["♻️ 自动选择", "VLESS Reality", "Hysteria 2", "direct"] },
                "♻️ 自动选择": { "type": "URLTest", "now": "VLESS Reality", "all": ["VLESS Reality", "Hysteria 2"] },
                "VLESS Reality": { "type": "VLESS", "history": [{ "delay": 180 }, { "delay": 0 }, { "delay": 210 }] },
                "Hysteria 2": { "type": "Hysteria2", "history": [{ "delay": 62 }, { "delay": 58 }] },
                "direct": { "type": "Direct", "history": [] }
            }
        });
        let (active, lat, metrics) = SingBoxEngine::extract_node_metrics(&payload);
        assert_eq!(active, "VLESS Reality");
        assert_eq!(lat, Some(210));
        assert_eq!(metrics.len(), 2);
        let hy = metrics.iter().find(|m| m.node == "Hysteria 2").unwrap();
        assert_eq!(hy.delay_ms, Some(58));
        assert_eq!(hy.ok_count, 2);
        assert_eq!(hy.fail_count, 0);
        assert!(!hy.active);
        let rl = metrics.iter().find(|m| m.node == "VLESS Reality").unwrap();
        assert_eq!(rl.delay_ms, Some(210));
        assert_eq!(rl.ok_count, 2);
        assert_eq!(rl.fail_count, 1);
        assert!(rl.active);
    }
}