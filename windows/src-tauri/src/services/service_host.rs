//! service_host —— zeroproxy-service.exe 的实现体 (Windows 服务 + Overlapped 命名管道服务端)。
//!
//! 安全加固 (Wave 2-A P0-01 ~ P0-04 + P1-21):
//! - P0-01: 提权安装时将 zeroproxy-service.exe / sing-box.exe / wintun.dll / libcronet.dll
//!   复制至管理员保护目录 `%ProgramFiles%\ZeroProxy\service\` (ACL 仅 SYSTEM/Administrators 可写,
//!   Users 只读执行), 以该路径注册 LocalSystem 服务 (自动迁移存量 %LOCALAPPDATA% 服务);
//!   启动 sing-box 前严格校验其位于受保护目录内; 卸载时干净移除服务注册与服务目录。
//! - P0-02: `sanitize_service_config` 改为严格白名单 (强制覆盖 `log` 禁 `output`, 删 `external_ui*`,
//!   拒绝非回环 `inbounds` 与 `work_dir` 外本地路径, `route.rule_set(local)` 路径限 `work_dir` 内);
//!   管道鉴权改由安装时生成 32B 随机密钥落盘 `%ProgramData%\ZeroProxy\rpc-auth\<SID>.key`
//!   (ACL 仅目标用户 SID + SYSTEM + Administrators 可读), 退役全局可读的 MachineGuid 派生。
//! - P0-03: `OpenThreadToken(GetCurrentThread(), ...)` (伪句柄 -2, 纠正旧代码误传 -1)。
//! - P0-04: 管道全链路 `FILE_FLAG_OVERLAPPED` + 独立 OVERLAPPED/Event, 清理前 `CancelIoEx`,
//!   根治同步句柄并发 ReadFile + WriteFile 内核级永久死锁。
//! - P1-21: `ConnectNamedPipe` 返回 `ERROR_PIPE_CONNECTED (535)` 正确视为成功连接。

use crate::services::rpc;
use serde_json::{json, Value};
use std::path::{Component, Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Mutex;

/// 服务侧配置体上限 (4 MiB), 防止恶意大包耗尽 SYSTEM 服务内存。
pub const MAX_SERVICE_CONFIG_BYTES: usize = 4 * 1024 * 1024;

/// 顶层允许的配置键白名单 (与 config_patch.rs / share_links.py 对齐)。
const ALLOWED_TOP_LEVEL_KEYS: &[&str] = &[
    "log",
    "dns",
    "inbounds",
    "outbounds",
    "route",
    "experimental",
    "ntp",
];

/// 禁止出现或不得指向 work_dir 之外的本地文件系统字段名。
const FORBIDDEN_FS_KEYS: &[&str] = &[
    "output",
    "external_ui",
    "external_ui_download_url",
    "external_ui_download_detour",
    "certificate_path",
    "key_path",
    "client_certificate_path",
    "client_key_path",
    "private_key_path",
    "credential_path",
    "unix_socket",
    "download_path",
];

/// 校验逻辑路径是否严格落在 `base_dir` 内部 (拒绝 `..` 穿越与任意绝对越界路径)。
/// 若路径尚未在磁盘创建, 结合规范化的逻辑段比较; 已存在时优先 canonicalize 防符号链接逃逸。
pub fn is_path_within_dir(candidate: &Path, base_dir: &Path) -> bool {
    let raw_str = candidate.to_string_lossy();
    if raw_str.is_empty() || raw_str.contains('\0') {
        return false;
    }
    // 禁止任何 `..` 父目录穿越段 (含 Windows 反斜杠形态在 Unix 上也做显式拦截)
    if candidate
        .components()
        .any(|c| matches!(c, Component::ParentDir))
        || raw_str.split(['/', '\\']).any(|seg| seg == "..")
    {
        return false;
    }
    if let (Ok(canon_base), Ok(canon_cand)) =
        (std::fs::canonicalize(base_dir), std::fs::canonicalize(candidate))
    {
        #[cfg(windows)]
        {
            let b = canon_base.to_string_lossy().to_ascii_lowercase();
            let c = canon_cand.to_string_lossy().to_ascii_lowercase();
            return c == b || c.starts_with(&format!("{b}\\"));
        }
        #[cfg(not(windows))]
        {
            return canon_cand.starts_with(&canon_base);
        }
    }
    // 目标文件尚未创建 (如 singbox-cache.db / 本地 rule_set): 归一化比较
    let resolved = if candidate.is_absolute() {
        candidate.to_path_buf()
    } else {
        base_dir.join(candidate)
    };
    #[cfg(windows)]
    {
        let b = base_dir
            .to_string_lossy()
            .replace('/', "\\")
            .trim_end_matches('\\')
            .to_ascii_lowercase();
        let r = resolved
            .to_string_lossy()
            .replace('/', "\\")
            .to_ascii_lowercase();
        r == b || r.starts_with(&format!("{b}\\"))
    }
    #[cfg(not(windows))]
    {
        // 非 Windows 上同时拦截 Windows 盘符绝对路径 (如 C:\Windows\...)
        let first_bytes = raw_str.as_bytes();
        if first_bytes.len() >= 2 && first_bytes[0].is_ascii_alphabetic() && first_bytes[1] == b':' {
            return false;
        }
        if raw_str.starts_with("\\\\") {
            return false;
        }
        resolved.starts_with(base_dir)
    }
}

/// 校验一个已存在的二进制路径严格位于受保护目录内 (P0-01: 必须经 canonicalize 确认)。
pub fn is_existing_binary_in_protected_dir(binary: &Path, protected_dir: &Path) -> bool {
    let Ok(canon_dir) = std::fs::canonicalize(protected_dir) else {
        return false;
    };
    let Ok(canon_bin) = std::fs::canonicalize(binary) else {
        return false;
    };
    if !canon_bin.is_file() {
        return false;
    }
    #[cfg(windows)]
    {
        let d = canon_dir.to_string_lossy().to_ascii_lowercase();
        let b = canon_bin.to_string_lossy().to_ascii_lowercase();
        b.starts_with(&format!("{d}\\"))
    }
    #[cfg(not(windows))]
    {
        canon_bin.starts_with(&canon_dir)
    }
}

fn is_valid_loopback_controller(ctrl: &str) -> bool {
    let Some(port_str) = ctrl.strip_prefix("127.0.0.1:") else {
        return false;
    };
    !port_str.is_empty()
        && port_str.bytes().all(|b| b.is_ascii_digit())
        && port_str.parse::<u16>().map(|p| p > 0).unwrap_or(false)
}

fn check_no_forbidden_fs_fields(value: &Value, context: &str) -> Result<(), String> {
    match value {
        Value::Object(map) => {
            for (k, v) in map {
                if FORBIDDEN_FS_KEYS.contains(&k.as_str()) {
                    return Err(format!("安全策略拒绝危险本地路径字段: {context}.{k}"));
                }
                check_no_forbidden_fs_fields(v, &format!("{context}.{k}"))?;
            }
        }
        Value::Array(items) => {
            for (i, item) in items.iter().enumerate() {
                check_no_forbidden_fs_fields(item, &format!("{context}[{i}]"))?;
            }
        }
        _ => {}
    }
    Ok(())
}

/// 纵深防御 (P0-02 SYSTEM 权限最小化 —— 严格白名单清洗):
/// 1. 必须是合法 JSON Object 且 <= 4 MiB, 顶层键必须在白名单内;
/// 2. 强制覆盖 `log` 为 `{"level": "warn", "timestamp": true}` (彻底禁止 `log.output` 任意写文件);
/// 3. `experimental`: 强制 `cache_file.path` 钳死在 `work_dir/singbox-cache.db`;
///    删除 `clash_api.external_ui*`; 仅允许 `127.0.0.1:<port>` 回环控制端口; 禁止 `v2ray_api`/`debug`;
/// 4. `inbounds`: 仅允许 `tun` 或监听 `127.0.0.1`/`::1` 的 `mixed`/`http`/`socks`;
/// 5. `route.rule_set`: `type == "local"` 的 `path` 必须严格落在 `work_dir` 内;
///    `route.geoip.path` / `route.geosite.path` 若存在也必须落在 `work_dir` 内;
/// 6. 深度扫描所有段落, 拒绝 `certificate_path` / `key_path` / `output` / `external_ui*` 等危险本地路径字段。
pub fn sanitize_service_config(raw: &[u8], work_dir: &Path) -> Result<Vec<u8>, String> {
    if raw.is_empty() || raw.len() > MAX_SERVICE_CONFIG_BYTES {
        return Err("配置体大小超出安全限制".to_string());
    }
    let mut doc: Value =
        serde_json::from_slice(raw).map_err(|e| format!("配置不是有效 JSON: {e}"))?;
    let Some(root) = doc.as_object_mut() else {
        return Err("配置顶层必须是 JSON 对象".to_string());
    };

    // 1. 顶层键白名单
    for key in root.keys() {
        if !ALLOWED_TOP_LEVEL_KEYS.contains(&key.as_str()) {
            return Err(format!("安全策略拒绝未授权的顶层配置键: {key}"));
        }
    }

    // 2. 强制覆盖 log, 彻底禁用 log.output (防 SYSTEM 任意覆写系统文件)
    root.insert("log".to_string(), json!({"level": "warn", "timestamp": true}));

    // 3. inbounds 白名单校验
    if let Some(inbounds_val) = root.get("inbounds") {
        let Some(inbounds) = inbounds_val.as_array() else {
            return Err("inbounds 必须是数组".to_string());
        };
        for (idx, inbound) in inbounds.iter().enumerate() {
            let Some(obj) = inbound.as_object() else {
                return Err(format!("inbounds[{idx}] 必须是对象"));
            };
            let kind = obj.get("type").and_then(Value::as_str).unwrap_or("");
            match kind {
                "tun" => {}
                "mixed" | "http" | "socks" => {
                    let listen = obj.get("listen").and_then(Value::as_str).unwrap_or("");
                    if listen != "127.0.0.1" && listen != "::1" {
                        return Err(format!(
                            "安全策略拒绝非回环入站监听: inbounds[{idx}] ({kind}) listen={listen:?}"
                        ));
                    }
                }
                other => {
                    return Err(format!(
                        "安全策略拒绝未授权的入站类型: inbounds[{idx}] type={other:?}"
                    ));
                }
            }
            check_no_forbidden_fs_fields(inbound, &format!("inbounds[{idx}]"))?;
        }
    }

    // 4. experimental 严格清洗
    if let Some(exp_val) = root.get_mut("experimental") {
        let Some(exp) = exp_val.as_object_mut() else {
            return Err("experimental 必须是对象".to_string());
        };
        // 仅允许 cache_file 与 clash_api, 移除其他未授权子键 (如 v2ray_api / debug)
        exp.retain(|k, _| k == "cache_file" || k == "clash_api");
        if let Some(cache) = exp.get_mut("cache_file").and_then(Value::as_object_mut) {
            let safe_db = work_dir.join("singbox-cache.db");
            cache.insert(
                "path".to_string(),
                Value::String(safe_db.to_string_lossy().into_owned()),
            );
        }
        if let Some(clash) = exp.get_mut("clash_api").and_then(Value::as_object_mut) {
            // 彻底移除 external_ui* (防止 SYSTEM 下载解压攻击者 ZIP 到任意目录)
            clash.remove("external_ui");
            clash.remove("external_ui_download_url");
            clash.remove("external_ui_download_detour");
            if let Some(ctrl) = clash.get("external_controller").and_then(Value::as_str) {
                if !is_valid_loopback_controller(ctrl) {
                    return Err(format!("安全策略拒绝非回环控制端口: {ctrl}"));
                }
            }
        }
        check_no_forbidden_fs_fields(exp_val, "experimental")?;
    }

    // 5. route.rule_set (local) 与 geoip/geosite 本地路径钳制在 work_dir 内
    if let Some(route_val) = root.get("route") {
        let Some(route) = route_val.as_object() else {
            return Err("route 必须是对象".to_string());
        };
        if let Some(rule_sets) = route.get("rule_set") {
            let Some(arr) = rule_sets.as_array() else {
                return Err("route.rule_set 必须是数组".to_string());
            };
            for (idx, rs) in arr.iter().enumerate() {
                let Some(rs_obj) = rs.as_object() else {
                    return Err(format!("route.rule_set[{idx}] 必须是对象"));
                };
                if rs_obj.get("type").and_then(Value::as_str) == Some("local") {
                    let Some(p) = rs_obj.get("path").and_then(Value::as_str) else {
                        return Err(format!("route.rule_set[{idx}] 缺少本地路径"));
                    };
                    if !is_path_within_dir(Path::new(p), work_dir) {
                        return Err(format!(
                            "安全策略拒绝越界的本地 rule_set 路径: route.rule_set[{idx}]"
                        ));
                    }
                }
            }
        }
        for geo_key in ["geoip", "geosite"] {
            if let Some(geo) = route.get(geo_key).and_then(Value::as_object) {
                if let Some(p) = geo.get("path").and_then(Value::as_str) {
                    if !is_path_within_dir(Path::new(p), work_dir) {
                        return Err(format!(
                            "安全策略拒绝越界的本地 {geo_key}.path"
                        ));
                    }
                }
            }
        }
        check_no_forbidden_fs_fields(route_val, "route")?;
    }

    // 6. 深度扫描其余段落 (dns / outbounds / ntp) 杜绝任意本地路径注入
    for section in ["dns", "outbounds", "ntp"] {
        if let Some(val) = root.get(section) {
            check_no_forbidden_fs_fields(val, section)?;
        }
    }

    serde_json::to_vec(&doc).map_err(|e| format!("序列化清洗后配置失败: {e}"))
}

/// 单连接 RPC 请求 ID 单调递增防重放守卫 (纯逻辑, 跨平台可测)。
#[derive(Debug, Default)]
pub struct ReplayGuard {
    last_id: u64,
}

impl ReplayGuard {
    pub fn check_and_advance(&mut self, id: u64) -> bool {
        if id == 0 || id <= self.last_id {
            return false;
        }
        self.last_id = id;
        true
    }
}

pub const SERVICE_NAME: &str = "ZeroProxyService";
pub const SERVICE_DISPLAY_NAME: &str = "ZeroProxy 服务 (TUN 免弹窗)";
pub const SERVICE_DESCRIPTION: &str =
    "ZeroProxy Windows 客户端常驻服务 —— 以 SYSTEM 身份起停代理内核, TUN 接管无需每次 UAC。";

pub const NOT_INSTALLED: &str = "not-installed";

/// P0-01: 管理员保护服务目录 (`%ProgramFiles%\ZeroProxy\service\`)。
/// ACL 仅 SYSTEM / Administrators 可写, Built-in Users 只读执行。
pub fn protected_service_dir() -> PathBuf {
    #[cfg(windows)]
    {
        if let Ok(pf) = std::env::var("ProgramFiles") {
            if !pf.trim().is_empty() {
                return PathBuf::from(pf).join("ZeroProxy").join("service");
            }
        }
        PathBuf::from(r"C:\Program Files\ZeroProxy\service")
    }
    #[cfg(not(windows))]
    {
        service_work_dir().join("service")
    }
}

/// P0-02: 每用户随机 RPC 鉴权密钥文件路径 (`%ProgramData%\ZeroProxy\rpc-auth\<SID>.key`)。
pub fn rpc_auth_key_path(work_dir: &Path, sid: &str) -> Result<PathBuf, String> {
    if !rpc::is_valid_sid(sid) {
        return Err("无效的用户 SID".to_string());
    }
    Ok(work_dir.join("rpc-auth").join(format!("{sid}.key")))
}

/// 从磁盘读取指定 SID 的 32 字节 RPC 随机密钥 (绝不打印密钥内容)。
pub fn load_rpc_key_for_sid(work_dir: &Path, sid: &str) -> Result<[u8; rpc::RPC_KEY_LEN], String> {
    let path = rpc_auth_key_path(work_dir, sid)?;
    let text = std::fs::read_to_string(&path).map_err(|_| "读取 RPC 鉴权密钥失败".to_string())?;
    rpc::decode_key_hex(&text)
}

// ─────────────────────────────────────────────── 公共入口 (跨平台签名)

/// 定位常驻服务可执行文件 `zeroproxy-service.exe` (跨平台纯路径查找, macOS 可测)。
/// 按优先级检查 resource_dir、主程序目录 (含 binaries/ 与 resources/binaries/) 及受保护服务目录。
pub fn locate_service_host_binary(
    resource_dir: Option<&Path>,
    exe_dir: Option<&Path>,
) -> Option<PathBuf> {
    let mut candidates: Vec<PathBuf> = Vec::new();
    if let Some(res) = resource_dir {
        candidates.push(res.join("binaries").join("zeroproxy-service.exe"));
        candidates.push(res.join("zeroproxy-service.exe"));
    }
    if let Some(exe) = exe_dir {
        candidates.push(exe.join("binaries").join("zeroproxy-service.exe"));
        candidates.push(exe.join("resources").join("binaries").join("zeroproxy-service.exe"));
        candidates.push(exe.join("zeroproxy-service.exe"));
    }
    candidates.push(protected_service_dir().join("zeroproxy-service.exe"));
    candidates.into_iter().find(|p| p.is_file())
}

/// 客户端内「一键修复」入口: 定位 `zeroproxy-service.exe` 并同步提权执行
/// `install --user-sid <SID>`，阻塞等待安装并启动服务完成。
pub fn repair_service_from_client(resource_dir: Option<&Path>) -> Result<(), String> {
    #[cfg(windows)]
    {
        windows::repair_service_from_client(resource_dir)
    }
    #[cfg(not(windows))]
    {
        let _ = resource_dir;
        Err("常驻服务修复仅 Windows 支持。".to_string())
    }
}

/// 安装并启动服务 (以当前用户 SID 生成/加固 RPC 密钥)。
pub fn install_current() -> Result<(), String> {
    install_current_for_sid(None)
}

/// 安装并启动服务 (支持 UAC 提权前透传原登录用户 SID)。
pub fn install_current_for_sid(target_user_sid: Option<&str>) -> Result<(), String> {
    #[cfg(windows)]
    {
        windows::install_current_for_sid(target_user_sid)
    }
    #[cfg(not(windows))]
    {
        let _ = target_user_sid;
        Err("常驻服务仅 Windows 支持。".to_string())
    }
}

/// 停止并删除服务, 同步清理受保护服务目录与 RPC 密钥。
pub fn uninstall_current() -> Result<(), String> {
    #[cfg(windows)]
    {
        windows::uninstall_current()
    }
    #[cfg(not(windows))]
    {
        Err("常驻服务仅 Windows 支持。".to_string())
    }
}

pub fn print_status() -> Result<(), String> {
    #[cfg(windows)]
    {
        windows::print_status()
    }
    #[cfg(not(windows))]
    {
        println!("(非 Windows 平台) ZeroProxy 服务不适用。");
        Ok(())
    }
}

pub fn run_service_main() -> Result<(), String> {
    #[cfg(windows)]
    {
        windows::run_service_main()
    }
    #[cfg(not(windows))]
    {
        Err("常驻服务仅 Windows 支持。".to_string())
    }
}

/// 服务侧工作目录 (`%PROGRAMDATA%\ZeroProxy`)。
pub fn service_work_dir() -> PathBuf {
    #[cfg(windows)]
    {
        if let Ok(pd) = std::env::var("PROGRAMDATA") {
            return PathBuf::from(pd).join("ZeroProxy");
        }
        PathBuf::from(r"C:\ProgramData\ZeroProxy")
    }
    #[cfg(not(windows))]
    {
        PathBuf::from(std::env::var("HOME").unwrap_or_else(|_| ".".into())).join(".zeroproxy-service")
    }
}

/// 当前进程用户的 SID 字符串。非 Windows → None。
pub fn current_user_sid_string() -> Option<String> {
    #[cfg(windows)]
    {
        windows::current_process_sid_string()
    }
    #[cfg(not(windows))]
    {
        None
    }
}

/// P1-28: 跨平台电源唤醒事件判定 — 覆盖 Win10/11 Modern Standby 的 PBT_APMRESUMEAUTOMATIC (18)。
pub const PBT_APMRESUMECRITICAL_VAL: u32 = 6;
pub const PBT_APMRESUMESUSPEND_VAL: u32 = 7;
pub const PBT_APMRESUMESTANDBY_VAL: u32 = 8;
pub const PBT_APMRESUMEAUTOMATIC_VAL: u32 = 18;

pub fn is_power_resume_event(event_type: u32) -> bool {
    matches!(
        event_type,
        PBT_APMRESUMECRITICAL_VAL
            | PBT_APMRESUMESUSPEND_VAL
            | PBT_APMRESUMESTANDBY_VAL
            | PBT_APMRESUMEAUTOMATIC_VAL
    )
}

/// P1-28: 原子消费睡眠前运行标记 (swap(false)), 防止多次唤醒事件重复拉起或误拉已手动停止的内核。
pub fn consume_suspend_resume_flag(flag: &AtomicBool) -> bool {
    flag.swap(false, Ordering::SeqCst)
}

/// P1-28: 常驻服务轻量级文件日志器 (%PROGRAMDATA%\ZeroProxy\service.log, 单文件 2 MiB 轮转),
/// 解决 zeroproxy-service.exe 未初始化 log backend 导致所有 log::info/warn/error 静默丢失问题。
struct ServiceFileLogger {
    path: PathBuf,
    lock: Mutex<()>,
}

impl log::Log for ServiceFileLogger {
    fn enabled(&self, metadata: &log::Metadata) -> bool {
        metadata.level() <= log::Level::Info
    }

    fn log(&self, record: &log::Record) {
        if !self.enabled(record.metadata()) {
            return;
        }
        let _g = self.lock.lock().unwrap_or_else(|e| e.into_inner());
        if let Some(parent) = self.path.parent() {
            let _ = std::fs::create_dir_all(parent);
        }
        if let Ok(meta) = std::fs::metadata(&self.path) {
            if meta.len() > 2 * 1024 * 1024 {
                let rotated = self.path.with_extension("log.1");
                let _ = std::fs::rename(&self.path, rotated);
            }
        }
        if let Ok(mut fh) = std::fs::OpenOptions::new()
            .create(true)
            .append(true)
            .open(&self.path)
        {
            use std::io::Write;
            let ts = std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .map(|d| d.as_secs())
                .unwrap_or(0);
            let _ = writeln!(fh, "[{ts}] [{}] {}", record.level(), record.args());
        }
    }

    fn flush(&self) {}
}

/// 初始化常驻服务文件日志器 (幂等, 失败时静默降级不阻塞服务启动)。
pub fn init_service_logger() {
    let path = service_work_dir().join("service.log");
    let logger = Box::leak(Box::new(ServiceFileLogger {
        path,
        lock: Mutex::new(()),
    }));
    if log::set_logger(logger).is_ok() {
        log::set_max_level(log::LevelFilter::Info);
    }
}

/// 暴露给 Windows E2E 命名管道测试: 模拟命名管道客户端并经 `OpenThreadToken(GetCurrentThread())` 取 SID。
/// 注意 Win32 契约: 服务端必须先对该管道完成至少一次 ReadFile 后再调用本函数,
/// 否则 Windows 内核必返 ERROR_CANNOT_IMPERSONATE (1368)。
#[cfg(windows)]
pub fn impersonate_pipe_client_sid(pipe: isize) -> Result<String, String> {
    windows::impersonate_pipe_client_sid(pipe)
}

/// 暴露给 Windows E2E 测试: 生成随机 32 字节密钥 (BCryptGenRandom)。
#[cfg(windows)]
pub fn generate_random_rpc_key() -> Result<[u8; rpc::RPC_KEY_LEN], String> {
    windows::generate_random_rpc_key()
}

// ─────────────────────────────────────────────── Windows 实现

#[cfg(windows)]
mod windows {
    use super::{
        is_existing_binary_in_protected_dir, load_rpc_key_for_sid, protected_service_dir,
        rpc_auth_key_path, service_work_dir, NOT_INSTALLED, SERVICE_DESCRIPTION,
        SERVICE_DISPLAY_NAME, SERVICE_NAME,
    };
    use crate::services::engine_runner::{locate_service_binary, EngineRunner};
    use crate::services::rpc::{self, win_pipe, HmacSha256Alias};
    use core::ffi::c_void;
    use serde_json::{json, Value};
    use std::path::{Path, PathBuf};
    use std::sync::atomic::{AtomicBool, AtomicIsize, AtomicU64, Ordering};
    use std::sync::{Arc, Mutex};

    const SC_MANAGER_CONNECT: u32 = 0x0001;
    const SC_MANAGER_CREATE_SERVICE: u32 = 0x0002;
    const SERVICE_QUERY_STATUS: u32 = 0x0004;
    const SERVICE_STOP: u32 = 0x0020;
    const SERVICE_STOPPED: u32 = 0x00000001;
    const SERVICE_START_PENDING: u32 = 0x00000002;
    const SERVICE_STOP_PENDING: u32 = 0x00000003;
    const SERVICE_RUNNING: u32 = 0x00000004;
    const SERVICE_CONTROL_STOP: u32 = 0x00000001;
    const SERVICE_CONTROL_SHUTDOWN: u32 = 0x00000005;
    const SERVICE_CONTROL_POWEREVENT: u32 = 0x0000000D;
    const SERVICE_ACCEPT_STOP: u32 = 0x00000001;
    const SERVICE_ACCEPT_SHUTDOWN: u32 = 0x00000004;
    const SERVICE_ACCEPT_POWEREVENT: u32 = 0x00000040;
    const PBT_APMSUSPEND: u32 = 4;
    const PBT_APMSTANDBY: u32 = 5;
    const SERVICE_WIN32_OWN_PROCESS: u32 = 0x00000010;
    const SERVICE_AUTO_START: u32 = 0x00000002;
    const SERVICE_CONFIG_DESCRIPTION: u32 = 0x00000001;
    const SERVICE_CONFIG_FAILURE_ACTIONS: u32 = 0x00000002;
    const SC_ACTION_RESTART: u32 = 0x00000001;
    const ERROR_SERVICE_DOES_NOT_EXIST: u32 = 0x00000424;
    const ERROR_SERVICE_EXISTS: u32 = 0x00000431;
    const ERROR_SERVICE_ALREADY_RUNNING: u32 = 0x00000420;
    const ERROR_FAILED_SERVICE_CONTROLLER_CONNECT: u32 = 0x00000427;
    const ERROR_BROKEN_PIPE: u32 = 0x0000006D;
    const ERROR_CANCELLED: u32 = 1223;
    const SEE_MASK_NOCLOSEPROCESS: u32 = 0x0000_0040;
    const WAIT_OBJECT_0: u32 = 0x0000_0000;
    const WAIT_TIMEOUT: u32 = 0x0000_0102;
    const CREATE_NO_WINDOW: u32 = 0x0800_0000;
    const PIPE_ACCESS_DUPLEX: u32 = 0x00000003;
    const PIPE_TYPE_BYTE: u32 = 0x00000000;
    const PIPE_WAIT: u32 = 0x00000000;
    const TOKEN_QUERY: u32 = 0x0008;
    const TOKEN_USER: u32 = 1;
    const INVALID_HANDLE: isize = -1;
    const SE_FILE_OBJECT: u32 = 1;
    const DACL_SECURITY_INFORMATION: u32 = 0x0000_0004;
    const PROTECTED_DACL_SECURITY_INFORMATION: u32 = 0x8000_0000;
    const BCRYPT_USE_SYSTEM_PREFERRED_RNG: u32 = 0x0000_0002;

    /// SDDL: 命名管道允许 Authenticated Users 读写 (具体权限由每用户 32B 随机密钥把关)。
    const PIPE_SDDL: &str = "D:P(A;;GA;;;SY)(A;;GA;;;BA)(A;;GRGW;;;AU)";
    /// P0-01 SDDL: `%ProgramFiles%\ZeroProxy\service\` 仅 SYSTEM/Administrators 全控, Users 只读执行。
    const SERVICE_DIR_SDDL: &str = "D:P(A;OICI;GA;;;SY)(A;OICI;GA;;;BA)(A;OICI;GRGX;;;BU)";
    /// P0-02 SDDL: `%ProgramData%\ZeroProxy\rpc-auth\` 目录仅 SYSTEM/Administrators 可列举与写入。
    const RPC_AUTH_DIR_SDDL: &str = "D:P(A;;GA;;;SY)(A;;GA;;;BA)";

    /// 服务运行所需的核心二进制与 DLL 清单 (P0-01)。
    const SERVICE_BINARIES: &[(&str, bool)] = &[
        ("zeroproxy-service.exe", true),
        ("sing-box.exe", false),
        ("wintun.dll", false),
        ("libcronet.dll", false),
    ];

    #[cfg(test)]
    #[test]
    fn service_control_constants_locked_to_verified_values() {
        assert_eq!(SERVICE_CONTROL_STOP, 1);
        assert_eq!(SERVICE_CONTROL_SHUTDOWN, 5);
        assert_eq!(SERVICE_CONTROL_POWEREVENT, 13);
        assert_eq!(SERVICE_ACCEPT_STOP, 1);
        assert_eq!(SERVICE_ACCEPT_SHUTDOWN, 4);
        assert_eq!(SERVICE_ACCEPT_POWEREVENT, 64);
        assert_eq!(PBT_APMSUSPEND, 4);
        assert_eq!(PBT_APMSTANDBY, 5);
        assert_eq!(super::PBT_APMRESUMECRITICAL_VAL, 6);
        assert_eq!(super::PBT_APMRESUMESUSPEND_VAL, 7);
        assert_eq!(super::PBT_APMRESUMESTANDBY_VAL, 8);
        assert_eq!(super::PBT_APMRESUMEAUTOMATIC_VAL, 18);
    }

    #[repr(C)]
    #[derive(Default)]
    struct ServiceStatus {
        dw_service_type: u32,
        dw_current_state: u32,
        dw_controls_accepted: u32,
        dw_win32_exit_code: u32,
        dw_service_specific_exit_code: u32,
        dw_check_point: u32,
        dw_wait_hint: u32,
    }

    #[repr(C)]
    #[derive(Default)]
    struct ServiceStatusProcess {
        dw_service_type: u32,
        dw_current_state: u32,
        dw_controls_accepted: u32,
        dw_win32_exit_code: u32,
        dw_service_specific_exit_code: u32,
        dw_check_point: u32,
        dw_wait_hint: u32,
        dw_process_id: u32,
        dw_service_flags: u32,
    }

    #[repr(C)]
    struct ServiceTableEntryW {
        lp_service_name: *mut u16,
        lp_service_proc: Option<unsafe extern "system" fn(u32, *mut *mut u16)>,
    }

    #[repr(C)]
    #[derive(Default)]
    struct SecurityAttributes {
        n_length: u32,
        lp_security_descriptor: *mut c_void,
        b_inherit_handle: i32,
    }

    #[repr(C)]
    #[derive(Default)]
    struct ScAction {
        action_type: u32,
        delay: u32,
    }

    #[repr(C)]
    struct ServiceDescriptionW {
        lp_description: *mut u16,
    }

    struct ScHandle(isize);

    impl ScHandle {
        fn raw(&self) -> isize {
            self.0
        }
    }

    impl Drop for ScHandle {
        fn drop(&mut self) {
            if self.0 != 0 {
                unsafe {
                    CloseServiceHandle(self.0);
                }
            }
        }
    }

    #[repr(C)]
    #[derive(Default)]
    struct ServiceFailureActions {
        dw_reset_period: u32,
        lp_reboot_msg: *mut u16,
        lp_command: *mut u16,
        c_actions: u32,
        lpsa_actions: *const ScAction,
    }

    #[repr(C)]
    #[derive(Default)]
    struct TokenUserStruct {
        sid: *mut c_void,
        attributes: u32,
    }

    #[repr(C)]
    struct ShellExecuteInfoW {
        cb_size: u32,
        f_mask: u32,
        hwnd: isize,
        lp_verb: *const u16,
        lp_file: *const u16,
        lp_parameters: *const u16,
        lp_directory: *const u16,
        n_show: i32,
        h_inst_app: isize,
        lp_id_list: *mut c_void,
        lp_class: *const u16,
        hkey_class: isize,
        dw_hot_key: u32,
        h_icon_or_monitor: isize,
        h_process: isize,
    }

    type HandlerExFn =
        Option<unsafe extern "system" fn(u32, u32, *mut c_void, *mut c_void) -> u32>;

    #[link(name = "advapi32")]
    unsafe extern "system" {
        fn OpenSCManagerW(
            lp_machine_name: *const u16,
            lp_database_name: *const u16,
            dw_desired_access: u32,
        ) -> isize;
        fn CreateServiceW(
            h_scm: isize,
            lp_service_name: *const u16,
            lp_display_name: *const u16,
            dw_desired_access: u32,
            dw_service_type: u32,
            dw_start_type: u32,
            dw_error_control: u32,
            lp_binary_path_name: *const u16,
            lp_load_order_group: *const u16,
            dw_tag_id: *mut u32,
            lp_dependencies: *const u16,
            lp_service_start_name: *const u16,
            lp_password: *const u16,
        ) -> isize;
        fn OpenServiceW(
            h_scm: isize,
            lp_service_name: *const u16,
            dw_desired_access: u32,
        ) -> isize;
        fn DeleteService(h_service: isize) -> i32;
        fn StartServiceW(
            h_service: isize,
            dw_num_service_args: u32,
            lp_service_arg_vectors: *mut *mut u16,
        ) -> i32;
        fn ControlService(
            h_service: isize,
            dw_control: u32,
            lp_service_status: *mut ServiceStatus,
        ) -> i32;
        fn QueryServiceStatusEx(
            h_service: isize,
            info_class: u32,
            lp_buffer: *mut u8,
            cb_buf_size: u32,
            pcb_bytes_needed: *mut u32,
        ) -> i32;
        fn ChangeServiceConfigW(
            h_service: isize,
            dw_service_type: u32,
            dw_start_type: u32,
            dw_error_control: u32,
            lp_binary_path_name: *const u16,
            lp_load_order_group: *const u16,
            dw_tag_id: *mut u32,
            lp_dependencies: *const u16,
            lp_service_start_name: *const u16,
            lp_password: *const u16,
            lp_display_name: *const u16,
        ) -> i32;
        fn ChangeServiceConfig2W(
            h_service: isize,
            dw_info_level: u32,
            lp_info: *mut c_void,
        ) -> i32;
        fn CloseServiceHandle(h_sc_object: isize) -> i32;
        fn ConvertStringSecurityDescriptorToSecurityDescriptorW(
            string_security_descriptor: *const u16,
            sd_revision: u32,
            security_descriptor: *mut *mut c_void,
            p_security_descriptor_length: *mut u32,
        ) -> i32;
        fn GetSecurityDescriptorDacl(
            p_security_descriptor: *mut c_void,
            lpb_dacl_present: *mut i32,
            p_dacl: *mut *mut c_void,
            lpb_dacl_defaulted: *mut i32,
        ) -> i32;
        fn SetNamedSecurityInfoW(
            p_object_name: *const u16,
            object_type: u32,
            security_info: u32,
            psid_owner: *mut c_void,
            psid_group: *mut c_void,
            p_dacl: *mut c_void,
            p_sacl: *mut c_void,
        ) -> u32;
        fn StartServiceCtrlDispatcherW(lp_service_table: *const ServiceTableEntryW) -> i32;
        fn RegisterServiceCtrlHandlerExW(
            lp_service_name: *const u16,
            lp_handler_proc: HandlerExFn,
            lp_context: *mut c_void,
        ) -> isize;
        fn SetServiceStatus(h_service_status: isize, lp_service_status: *const ServiceStatus) -> i32;
        fn ImpersonateNamedPipeClient(h_named_pipe: isize) -> i32;
        fn RevertToSelf() -> i32;
        fn OpenThreadToken(
            thread_handle: isize,
            desired_access: u32,
            open_as_self: i32,
            token_handle: *mut isize,
        ) -> i32;
        fn OpenProcessToken(
            process_handle: isize,
            desired_access: u32,
            token_handle: *mut isize,
        ) -> i32;
        fn GetTokenInformation(
            token_handle: isize,
            token_information_class: u32,
            token_information: *mut c_void,
            token_information_length: u32,
            return_length: *mut u32,
        ) -> i32;
        fn ConvertSidToStringSidW(p_sid: *mut c_void, string_sid: *mut *mut u16) -> i32;
    }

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
            lp_security_attributes: *const SecurityAttributes,
        ) -> isize;
        fn DisconnectNamedPipe(h_named_pipe: isize) -> i32;
        fn CloseHandle(h_object: isize) -> i32;
        fn GetCurrentProcess() -> isize;
        fn GetCurrentThread() -> isize;
        fn GetModuleFileNameW(h_module: isize, lp_filename: *mut u16, n_size: u32) -> u32;
        fn GetLastError() -> u32;
        fn CreateEventW(
            lp_event_attributes: *const c_void,
            b_manual_reset: i32,
            b_initial_state: i32,
            lp_name: *const u16,
        ) -> isize;
        fn SetEvent(h_event: isize) -> i32;
        fn WaitForSingleObject(h_handle: isize, dw_milliseconds: u32) -> u32;
        fn GetExitCodeProcess(h_process: isize, lp_exit_code: *mut u32) -> i32;
        fn LocalFree(h_mem: *mut c_void) -> *mut c_void;
    }

    #[link(name = "bcrypt")]
    unsafe extern "system" {
        fn BCryptGenRandom(
            h_algorithm: *mut c_void,
            pb_buffer: *mut u8,
            cb_buffer: u32,
            dw_flags: u32,
        ) -> i32;
    }

    #[link(name = "shell32")]
    unsafe extern "system" {
        fn IsUserAnAdmin() -> i32;
        fn ShellExecuteExW(p_exec_info: *mut ShellExecuteInfoW) -> i32;
    }

    fn wide(s: &str) -> Vec<u16> {
        s.encode_utf16().chain(std::iter::once(0)).collect()
    }

    fn current_exe_path() -> Result<PathBuf, String> {
        let mut buf = vec![0u16; 32768];
        let len = unsafe { GetModuleFileNameW(0, buf.as_mut_ptr(), buf.len() as u32) };
        if len == 0 || len as usize >= buf.len() {
            return Err(format!("GetModuleFileNameW 失败 (err {})", unsafe {
                GetLastError()
            }));
        }
        Ok(PathBuf::from(String::from_utf16_lossy(&buf[..len as usize])))
    }

    /// 对文件或目录应用受保护的 SDDL DACL (P0-01 / P0-02)。
    fn apply_protected_sddl(path: &Path, sddl: &str) -> Result<(), String> {
        let mut sd: *mut c_void = core::ptr::null_mut();
        let sddl_w = wide(sddl);
        let ok = unsafe {
            ConvertStringSecurityDescriptorToSecurityDescriptorW(
                sddl_w.as_ptr(),
                1,
                &mut sd,
                core::ptr::null_mut(),
            )
        };
        if ok == 0 || sd.is_null() {
            return Err(format!("构造 ACL 安全描述符失败 (err {})", unsafe {
                GetLastError()
            }));
        }
        let mut present = 0i32;
        let mut defaulted = 0i32;
        let mut dacl: *mut c_void = core::ptr::null_mut();
        let got = unsafe { GetSecurityDescriptorDacl(sd, &mut present, &mut dacl, &mut defaulted) };
        if got == 0 || present == 0 || dacl.is_null() {
            unsafe {
                LocalFree(sd);
            }
            return Err("提取 DACL 失败".to_string());
        }
        let path_w = wide(&path.to_string_lossy());
        let rc = unsafe {
            SetNamedSecurityInfoW(
                path_w.as_ptr(),
                SE_FILE_OBJECT,
                DACL_SECURITY_INFORMATION | PROTECTED_DACL_SECURITY_INFORMATION,
                core::ptr::null_mut(),
                core::ptr::null_mut(),
                dacl,
                core::ptr::null_mut(),
            )
        };
        unsafe {
            LocalFree(sd);
        }
        if rc != 0 {
            return Err(format!("设置路径 ACL 失败 (err {rc})"));
        }
        Ok(())
    }

    /// 使用系统 CSPRNG (BCryptGenRandom) 生成 32 字节随机 RPC 密钥。
    pub fn generate_random_rpc_key() -> Result<[u8; rpc::RPC_KEY_LEN], String> {
        let mut key = [0u8; rpc::RPC_KEY_LEN];
        let status = unsafe {
            BCryptGenRandom(
                core::ptr::null_mut(),
                key.as_mut_ptr(),
                key.len() as u32,
                BCRYPT_USE_SYSTEM_PREFERRED_RNG,
            )
        };
        if status != 0 {
            return Err(format!("BCryptGenRandom 生成随机密钥失败 (status {status})"));
        }
        Ok(key)
    }

    /// 为指定用户 SID 创建或刷新 32B 随机密钥文件并施加严格 ACL (仅 SYSTEM/Administrators/该 SID 可读)。
    fn ensure_user_rpc_key(work_dir: &Path, sid: &str) -> Result<(), String> {
        if !rpc::is_valid_sid(sid) {
            return Err("无法安装 RPC 鉴权密钥: 用户 SID 格式非法".to_string());
        }
        let auth_dir = work_dir.join("rpc-auth");
        std::fs::create_dir_all(&auth_dir).map_err(|e| format!("创建 rpc-auth 目录失败: {e}"))?;
        apply_protected_sddl(&auth_dir, RPC_AUTH_DIR_SDDL)?;

        let key_path = rpc_auth_key_path(work_dir, sid)?;
        let key = generate_random_rpc_key()?;
        let hex = rpc::encode_key_hex(&key);
        let tmp_path = key_path.with_extension("key.tmp");
        std::fs::write(&tmp_path, hex.as_bytes())
            .map_err(|e| format!("写入 RPC 鉴权密钥失败: {e}"))?;
        let key_sddl = format!("D:P(A;;GA;;;SY)(A;;GA;;;BA)(A;;GR;;;{sid})");
        apply_protected_sddl(&tmp_path, &key_sddl)?;
        if key_path.exists() {
            let _ = std::fs::remove_file(&key_path);
        }
        std::fs::rename(&tmp_path, &key_path).map_err(|e| format!("落盘 RPC 鉴权密钥失败: {e}"))?;
        apply_protected_sddl(&key_path, &key_sddl)?;
        Ok(())
    }

    pub fn current_process_sid_string() -> Option<String> {
        unsafe {
            let mut token: isize = 0;
            if OpenProcessToken(GetCurrentProcess(), TOKEN_QUERY, &mut token) == 0 {
                return None;
            }
            let sid = token_user_sid_string(token);
            CloseHandle(token);
            sid
        }
    }

    /// 模拟命名管道客户端并通过 `OpenThreadToken(GetCurrentThread(), ...)` 取客户端 SID (P0-03)。
    /// 前置条件 (Win32 MSDN): 调用方必须先从该管道完成至少一次 ReadFile,
    /// 否则 ImpersonateNamedPipeClient 必返回 ERROR_CANNOT_IMPERSONATE (1368)。
    pub fn impersonate_pipe_client_sid(pipe: isize) -> Result<String, String> {
        unsafe {
            if ImpersonateNamedPipeClient(pipe) == 0 {
                let err = GetLastError();
                log::warn!("管道模拟失败 (err {err})");
                return Err(format!("ImpersonateNamedPipeClient 失败 (err {err})"));
            }
            let mut token: isize = 0;
            // P0-03: GetCurrentThread() 返回当前线程伪句柄 (-2), 绝不能传 -1 (GetCurrentProcess)。
            let opened = OpenThreadToken(GetCurrentThread(), TOKEN_QUERY, 1, &mut token);
            if opened == 0 {
                let err = GetLastError();
                RevertToSelf();
                log::warn!("OpenThreadToken(GetCurrentThread) 失败 (err {err})");
                return Err(format!("OpenThreadToken(GetCurrentThread) 失败 (err {err})"));
            }
            let sid = token_user_sid_string(token);
            CloseHandle(token);
            RevertToSelf();
            sid.ok_or_else(|| "token_user_sid_string 解析客户端 SID 失败".to_string())
        }
    }

    unsafe fn token_user_sid_string(token: isize) -> Option<String> {
        let mut needed = 0u32;
        GetTokenInformation(token, TOKEN_USER, core::ptr::null_mut(), 0, &mut needed);
        if needed == 0 {
            return None;
        }
        let mut buf = vec![0u8; needed as usize];
        if GetTokenInformation(
            token,
            TOKEN_USER,
            buf.as_mut_ptr() as *mut c_void,
            needed,
            &mut needed,
        ) == 0
        {
            return None;
        }
        let tu = &*(buf.as_ptr() as *const TokenUserStruct);
        let mut str_ptr: *mut u16 = core::ptr::null_mut();
        if ConvertSidToStringSidW(tu.sid, &mut str_ptr) == 0 || str_ptr.is_null() {
            return None;
        }
        let mut len = 0usize;
        while *str_ptr.add(len) != 0 {
            len += 1;
        }
        let s = String::from_utf16_lossy(std::slice::from_raw_parts(str_ptr, len));
        LocalFree(str_ptr as *mut c_void);
        Some(s)
    }

    fn is_admin() -> bool {
        unsafe { IsUserAnAdmin() != 0 }
    }

    fn run_elevated_and_wait(exe: &Path, arg: &str, timeout_ms: u32) -> Result<(), String> {
        let verb_w = wide("runas");
        let exe_w = wide(&exe.to_string_lossy());
        let arg_w = wide(arg);
        let dir_w = exe.parent().map(|p| wide(&p.to_string_lossy()));
        let mut sei = ShellExecuteInfoW {
            cb_size: std::mem::size_of::<ShellExecuteInfoW>() as u32,
            f_mask: SEE_MASK_NOCLOSEPROCESS,
            hwnd: 0,
            lp_verb: verb_w.as_ptr(),
            lp_file: exe_w.as_ptr(),
            lp_parameters: arg_w.as_ptr(),
            lp_directory: dir_w
                .as_ref()
                .map_or(core::ptr::null(), |v| v.as_ptr()),
            n_show: 0, // SW_HIDE: UAC 弹窗仍正常前置，但不闪出空白控制台窗口
            h_inst_app: 0,
            lp_id_list: core::ptr::null_mut(),
            lp_class: core::ptr::null(),
            hkey_class: 0,
            dw_hot_key: 0,
            h_icon_or_monitor: 0,
            h_process: 0,
        };
        let ok = unsafe { ShellExecuteExW(&mut sei) };
        if ok == 0 {
            let err = unsafe { GetLastError() };
            if err == ERROR_CANCELLED {
                return Err(
                    "已取消管理员授权（UAC）。如需使用全系统透明接管，请重新点击「一键修复」并在系统弹窗中点「是」。"
                        .to_string(),
                );
            }
            return Err(format!(
                "无法拉起管理员授权（Win32 错误码 {err}），请尝试右键以管理员身份运行安装程序。"
            ));
        }
        if sei.h_process == 0 {
            return Ok(());
        }
        let wait_res = unsafe { WaitForSingleObject(sei.h_process, timeout_ms) };
        let mut exit_code: u32 = 0;
        let got_exit = if wait_res == WAIT_OBJECT_0 {
            unsafe { GetExitCodeProcess(sei.h_process, &mut exit_code) != 0 }
        } else {
            false
        };
        unsafe { CloseHandle(sei.h_process) };
        if wait_res == WAIT_TIMEOUT {
            return Err(
                "等待常驻服务安装超时，请确认是否已响应系统授权弹窗，或稍后重试。".to_string(),
            );
        }
        if wait_res != WAIT_OBJECT_0 {
            return Err(format!("等待服务安装进程异常 (wait={wait_res})，请稍后重试。"));
        }
        if got_exit && exit_code != 0 {
            return Err(format!(
                "常驻服务注册失败（退出码 {exit_code}），可打开日志目录查看 service.log。"
            ));
        }
        Ok(())
    }

    fn relaunch_elevated(arg: &str) -> Result<(), String> {
        let exe = current_exe_path()?;
        run_elevated_and_wait(&exe, arg, 40_000)
    }

    pub fn repair_service_from_client(resource_dir: Option<&Path>) -> Result<(), String> {
        let exe_dir = current_exe_path()
            .ok()
            .and_then(|p| p.parent().map(Path::to_path_buf));
        let Some(svc_exe) =
            super::locate_service_host_binary(resource_dir, exe_dir.as_deref())
        else {
            return Err(
                "未找到常驻服务组件（zeroproxy-service.exe），请重新运行 ZeroProxy 安装包修复安装目录。"
                    .to_string(),
            );
        };
        let sid = current_process_sid_string().filter(|s| rpc::is_valid_sid(s));
        let arg = match sid.as_deref() {
            Some(s) => format!("install --user-sid {s}"),
            None => "install".to_string(),
        };
        if is_admin() {
            use std::os::windows::process::CommandExt;
            let mut cmd = std::process::Command::new(&svc_exe);
            cmd.arg("install");
            if let Some(s) = sid.as_deref() {
                cmd.arg("--user-sid").arg(s);
            }
            cmd.creation_flags(CREATE_NO_WINDOW);
            let output = cmd
                .output()
                .map_err(|e| format!("执行常驻服务安装程序失败: {e}"))?;
            if !output.status.success() {
                let stderr = String::from_utf8_lossy(&output.stderr).trim().to_string();
                let stdout = String::from_utf8_lossy(&output.stdout).trim().to_string();
                let detail = if !stderr.is_empty() {
                    stderr
                } else if !stdout.is_empty() {
                    stdout
                } else {
                    format!("退出码 {:?}", output.status.code())
                };
                return Err(format!("常驻服务注册失败：{detail}"));
            }
            Ok(())
        } else {
            run_elevated_and_wait(&svc_exe, &arg, 40_000)
        }
    }

    /// P0-01: 复制服务二进制与运行库到管理员保护目录 `%ProgramFiles%\ZeroProxy\service\` 并加固 ACL。
    fn stage_protected_binaries(src_exe: &Path, protected_dir: &Path) -> Result<PathBuf, String> {
        std::fs::create_dir_all(protected_dir)
            .map_err(|e| format!("创建受保护服务目录失败: {e}"))?;
        apply_protected_sddl(protected_dir, SERVICE_DIR_SDDL)?;

        let src_dir = src_exe
            .parent()
            .ok_or_else(|| "无法定位源二进制目录".to_string())?;
        let candidate_dirs = [src_dir.to_path_buf(), src_dir.join("binaries")];

        for (file_name, required) in SERVICE_BINARIES {
            let src = if *file_name == "zeroproxy-service.exe" {
                Some(src_exe.to_path_buf())
            } else {
                candidate_dirs
                    .iter()
                    .map(|d| d.join(file_name))
                    .find(|p| p.is_file())
            };
            let Some(src_path) = src else {
                if *required {
                    return Err(format!("缺少必需的服务文件: {file_name}"));
                }
                continue;
            };
            let dst_path = protected_dir.join(file_name);
            let same_file = match (std::fs::canonicalize(&src_path), std::fs::canonicalize(&dst_path)) {
                (Ok(a), Ok(b)) => a == b,
                _ => false,
            };
            if !same_file {
                std::fs::copy(&src_path, &dst_path)
                    .map_err(|e| format!("复制 {file_name} 到受保护目录失败: {e}"))?;
            }
            apply_protected_sddl(&dst_path, SERVICE_DIR_SDDL)?;
        }
        apply_protected_sddl(protected_dir, SERVICE_DIR_SDDL)?;
        Ok(protected_dir.join("zeroproxy-service.exe"))
    }

    pub fn install_current_for_sid(target_user_sid: Option<&str>) -> Result<(), String> {
        if !is_admin() {
            let arg = match current_process_sid_string() {
                Some(sid) if rpc::is_valid_sid(&sid) => format!("install --user-sid {sid}"),
                _ => "install".to_string(),
            };
            relaunch_elevated(&arg)?;
            return Ok(());
        }

        let src_exe = current_exe_path()?;
        let protected_dir = protected_service_dir();

        // 若旧服务 (含存量 %LOCALAPPDATA% 注册) 正在运行, 先停服再覆盖受保护目录文件, 避免占用锁。
        let scm_raw =
            unsafe { OpenSCManagerW(core::ptr::null(), core::ptr::null(), SC_MANAGER_CREATE_SERVICE) };
        if scm_raw == 0 {
            return Err(format!("打开服务控制管理器失败 (err {})", unsafe {
                GetLastError()
            }));
        }
        let scm = ScHandle(scm_raw);
        let name_w = wide(SERVICE_NAME);

        let existing_raw = unsafe { OpenServiceW(scm.raw(), name_w.as_ptr(), 0x000F01FF) };
        if existing_raw != 0 {
            let existing = ScHandle(existing_raw);
            let mut status = ServiceStatus::default();
            unsafe { ControlService(existing.raw(), SERVICE_CONTROL_STOP, &mut status) };
            wait_service_stopped(existing.raw(), 8_000);
        }

        // P0-01: 复制二进制到 %ProgramFiles%\ZeroProxy\service\ 并设置严格 ACL
        let staged_exe = stage_protected_binaries(&src_exe, &protected_dir)?;
        let bin_path = format!("\"{}\"", staged_exe.to_string_lossy());
        let bin_path_w = wide(&bin_path);

        // P0-02: 为目标用户 SID 生成 32B 随机 RPC 密钥落盘 %ProgramData%\ZeroProxy\rpc-auth\<SID>.key
        let work_dir = service_work_dir();
        let sid_owned = target_user_sid
            .filter(|s| rpc::is_valid_sid(s))
            .map(str::to_string)
            .or_else(current_process_sid_string);
        if let Some(sid) = sid_owned.as_deref() {
            ensure_user_rpc_key(&work_dir, sid)?;
        }
        // 若提权管理员与原用户不同, 同时为当前管理员 SID 补发一份密钥方便调试
        if let Some(admin_sid) = current_process_sid_string() {
            if sid_owned.as_deref() != Some(admin_sid.as_str()) {
                let _ = ensure_user_rpc_key(&work_dir, &admin_sid);
            }
        }

        let display_w = wide(SERVICE_DISPLAY_NAME);
        let mut desc_w = wide(SERVICE_DESCRIPTION);
        let mut tag_id = 0u32;
        let svc_raw = unsafe {
            CreateServiceW(
                scm.raw(),
                name_w.as_ptr(),
                display_w.as_ptr(),
                0x000F01FF,
                SERVICE_WIN32_OWN_PROCESS,
                SERVICE_AUTO_START,
                0x00000001,
                bin_path_w.as_ptr(),
                core::ptr::null(),
                &mut tag_id,
                core::ptr::null(),
                core::ptr::null(),
                core::ptr::null(),
            )
        };

        let svc = if svc_raw == 0 {
            let err = unsafe { GetLastError() };
            if err != ERROR_SERVICE_EXISTS {
                return Err(format!("创建服务失败 (err {err})"));
            }
            // 存量用户升级迁移: 更新 binPath 指向 %ProgramFiles%\ZeroProxy\service\zeroproxy-service.exe
            let open_raw = unsafe { OpenServiceW(scm.raw(), name_w.as_ptr(), 0x000F01FF) };
            if open_raw == 0 {
                return Err(format!("服务已存在但打开失败 (err {})", unsafe {
                    GetLastError()
                }));
            }
            let existing = ScHandle(open_raw);
            if unsafe {
                ChangeServiceConfigW(
                    existing.raw(),
                    SERVICE_WIN32_OWN_PROCESS,
                    SERVICE_AUTO_START,
                    0x00000001,
                    bin_path_w.as_ptr(),
                    core::ptr::null(),
                    core::ptr::null_mut(),
                    core::ptr::null(),
                    core::ptr::null(),
                    core::ptr::null(),
                    display_w.as_ptr(),
                )
            } == 0
            {
                return Err(format!("更新服务配置失败 (err {})", unsafe {
                    GetLastError()
                }));
            }
            existing
        } else {
            ScHandle(svc_raw)
        };

        let mut desc = ServiceDescriptionW {
            lp_description: desc_w.as_mut_ptr(),
        };
        if unsafe {
            ChangeServiceConfig2W(
                svc.raw(),
                SERVICE_CONFIG_DESCRIPTION,
                &mut desc as *mut ServiceDescriptionW as *mut c_void,
            )
        } == 0
        {
            return Err(format!("写入服务描述失败 (err {})", unsafe {
                GetLastError()
            }));
        }

        let action = ScAction {
            action_type: SC_ACTION_RESTART,
            delay: 5_000,
        };
        let mut failures = ServiceFailureActions {
            dw_reset_period: 60,
            lp_reboot_msg: core::ptr::null_mut(),
            lp_command: core::ptr::null_mut(),
            c_actions: 1,
            lpsa_actions: &action,
        };
        let failure_actions_ok = unsafe {
            ChangeServiceConfig2W(
                svc.raw(),
                SERVICE_CONFIG_FAILURE_ACTIONS,
                &mut failures as *mut ServiceFailureActions as *mut c_void,
            )
        } != 0;

        let started = unsafe { StartServiceW(svc.raw(), 0, core::ptr::null_mut()) };
        if started == 0 {
            let err = unsafe { GetLastError() };
            if err != ERROR_SERVICE_ALREADY_RUNNING {
                return Err(format!("服务启动失败 (err {err})"));
            }
        }
        if failure_actions_ok {
            println!("ZeroProxy 常驻服务已安装并启动 (受保护目录 / SYSTEM / 自动重启)。");
        } else {
            println!("ZeroProxy 常驻服务已安装并启动 (受保护目录 / SYSTEM)。");
        }
        Ok(())
    }

    pub fn uninstall_current() -> Result<(), String> {
        if !is_admin() {
            relaunch_elevated("uninstall")?;
            return Ok(());
        }
        let scm_raw =
            unsafe { OpenSCManagerW(core::ptr::null(), core::ptr::null(), SC_MANAGER_CONNECT) };
        if scm_raw == 0 {
            return Err(format!("打开服务控制管理器失败 (err {})", unsafe {
                GetLastError()
            }));
        }
        let scm = ScHandle(scm_raw);
        let name_w = wide(SERVICE_NAME);
        let svc_raw = unsafe {
            OpenServiceW(
                scm.raw(),
                name_w.as_ptr(),
                SERVICE_QUERY_STATUS | SERVICE_STOP | 0x00010000,
            )
        };
        if svc_raw != 0 {
            let svc = ScHandle(svc_raw);
            let mut status = ServiceStatusProcess::default();
            let mut bytes_needed = 0u32;
            if unsafe {
                QueryServiceStatusEx(
                    svc.raw(),
                    0,
                    &mut status as *mut _ as *mut u8,
                    std::mem::size_of::<ServiceStatusProcess>() as u32,
                    &mut bytes_needed,
                )
            } != 0
                && matches!(status.dw_current_state, 2 | 4 | 6 | 7)
            {
                let mut ctrl_status = ServiceStatus::default();
                unsafe { ControlService(svc.raw(), SERVICE_CONTROL_STOP, &mut ctrl_status) };
                wait_service_stopped(svc.raw(), 10_000);
            }
            let deleted = unsafe { DeleteService(svc.raw()) };
            if deleted == 0 {
                return Err(format!("删除服务失败 (err {})", unsafe { GetLastError() }));
            }
        } else {
            let err = unsafe { GetLastError() };
            if err != ERROR_SERVICE_DOES_NOT_EXIST {
                return Err(format!("打开服务失败 (err {err})"));
            }
        }

        // P0-01 / P0-02: 干净移除受保护服务目录与 RPC 密钥目录
        let protected_dir = protected_service_dir();
        if protected_dir.exists() {
            let _ = std::fs::remove_dir_all(&protected_dir);
            if let Some(parent) = protected_dir.parent() {
                let _ = std::fs::remove_dir(parent); // 仅空目录时成功删除
            }
        }
        let auth_dir = service_work_dir().join("rpc-auth");
        if auth_dir.exists() {
            let _ = std::fs::remove_dir_all(&auth_dir);
        }
        println!("ZeroProxy 常驻服务及受保护目录已清理。");
        Ok(())
    }

    fn wait_service_stopped(svc: isize, timeout_ms: u64) {
        let deadline = std::time::Instant::now() + std::time::Duration::from_millis(timeout_ms);
        let mut status = ServiceStatusProcess::default();
        while std::time::Instant::now() < deadline {
            let mut bytes_needed = 0u32;
            let ok = unsafe {
                QueryServiceStatusEx(
                    svc,
                    0,
                    &mut status as *mut _ as *mut u8,
                    std::mem::size_of::<ServiceStatusProcess>() as u32,
                    &mut bytes_needed,
                )
            };
            if ok == 0 || status.dw_current_state == SERVICE_STOPPED {
                return;
            }
            std::thread::sleep(std::time::Duration::from_millis(200));
        }
    }

    pub fn print_status() -> Result<(), String> {
        let scm_raw =
            unsafe { OpenSCManagerW(core::ptr::null(), core::ptr::null(), SC_MANAGER_CONNECT) };
        if scm_raw == 0 {
            return Err(format!("打开服务控制管理器失败 (err {})", unsafe {
                GetLastError()
            }));
        }
        let scm = ScHandle(scm_raw);
        let name_w = wide(SERVICE_NAME);
        let svc_raw = unsafe { OpenServiceW(scm.raw(), name_w.as_ptr(), SERVICE_QUERY_STATUS) };
        if svc_raw == 0 {
            let err = unsafe { GetLastError() };
            return if err == ERROR_SERVICE_DOES_NOT_EXIST {
                println!("ZeroProxy 服务: 未安装。");
                Err(NOT_INSTALLED.to_string())
            } else {
                Err(format!("打开服务失败 (err {err})"))
            };
        }
        let svc = ScHandle(svc_raw);
        let mut status = ServiceStatusProcess::default();
        let mut bytes_needed = 0u32;
        let ok = unsafe {
            QueryServiceStatusEx(
                svc.raw(),
                0,
                &mut status as *mut _ as *mut u8,
                std::mem::size_of::<ServiceStatusProcess>() as u32,
                &mut bytes_needed,
            )
        };
        if ok == 0 {
            return Err(format!("查询状态失败 (err {})", unsafe { GetLastError() }));
        }
        let state = match status.dw_current_state {
            1 => "已停止",
            2 => "启动中",
            3 => "停止中",
            4 => "运行中",
            5 => "恢复中",
            6 => "暂停中",
            7 => "已暂停",
            other => return Err(format!("未知状态 {other}")),
        };
        println!("ZeroProxy 服务: {state} (PID {})", status.dw_process_id);
        Ok(())
    }

    // ── 服务主入口 ──────────────────────────────────────────────────

    static STATUS_HANDLE: AtomicIsize = AtomicIsize::new(0);
    static STOP_EVENT: AtomicIsize = AtomicIsize::new(0);
    static CONN_SEQ: AtomicU64 = AtomicU64::new(0);
    static STOP_REQUESTED: AtomicBool = AtomicBool::new(false);
    static PIPE_FAIL_SEQ: AtomicU64 = AtomicU64::new(0);
    static RUNNER_REG: Mutex<Option<Arc<EngineRunner>>> = Mutex::new(None);
    static WAS_RUNNING_BEFORE_SUSPEND: AtomicBool = AtomicBool::new(false);

    fn report_status(state: u32, check_point: u32, wait_hint_ms: u32) {
        let h = STATUS_HANDLE.load(Ordering::SeqCst);
        if h == 0 {
            return;
        }
        let status = ServiceStatus {
            dw_service_type: SERVICE_WIN32_OWN_PROCESS,
            dw_current_state: state,
            dw_controls_accepted: SERVICE_ACCEPT_STOP
                | SERVICE_ACCEPT_SHUTDOWN
                | SERVICE_ACCEPT_POWEREVENT,
            dw_win32_exit_code: 0,
            dw_service_specific_exit_code: 0,
            dw_check_point: check_point,
            dw_wait_hint: wait_hint_ms,
        };
        unsafe { SetServiceStatus(h, &status) };
    }

    /// P0-01: 解析并严格校验 sing-box.exe 必须位于受保护目录 `%ProgramFiles%\ZeroProxy\service\` 内。
    fn resolve_protected_singbox_binary() -> Result<PathBuf, String> {
        let protected = protected_service_dir();
        let exe_dir = current_exe_path()
            .ok()
            .and_then(|p| p.parent().map(|d| d.to_path_buf()))
            .unwrap_or_else(|| protected.clone());
        let Some(binary) = locate_service_binary(&exe_dir) else {
            return Err("未找到 sing-box.exe —— 请重新安装客户端。".to_string());
        };
        if !is_existing_binary_in_protected_dir(&binary, &protected) {
            return Err(
                "安全策略拒绝从非受保护目录启动代理内核 —— 请重新运行安装以迁移服务。".to_string(),
            );
        }
        Ok(binary)
    }

    unsafe extern "system" fn ctrl_handler(
        control: u32,
        event_type: u32,
        _event_data: *mut c_void,
        _context: *mut c_void,
    ) -> u32 {
        if control == SERVICE_CONTROL_POWEREVENT {
            let runner = RUNNER_REG
                .lock()
                .unwrap_or_else(|e| e.into_inner())
                .clone();
            match event_type {
                PBT_APMSUSPEND | PBT_APMSTANDBY => {
                    if let Some(runner) = runner {
                        WAS_RUNNING_BEFORE_SUSPEND.store(runner.is_running(), Ordering::SeqCst);
                        // P1-28: 挂起停止放到后台线程, 确保 SCM ctrl_handler 立即返回不阻塞
                        std::thread::spawn(move || runner.stop());
                    }
                }
                ev if super::is_power_resume_event(ev) => {
                    report_status(SERVICE_RUNNING, 0, 0);
                    // P1-28: 含 PBT_APMRESUMEAUTOMATIC (18), 原子 swap(false) 防重复拉起,
                    // 并在后台线程恢复引擎 (绝不在 SCM ctrl_handler 内同步跑 sing-box check)
                    if super::consume_suspend_resume_flag(&WAS_RUNNING_BEFORE_SUSPEND) {
                        if let Some(runner) = runner {
                            std::thread::spawn(move || resume_engine(&runner));
                        }
                    }
                }
                _ => {}
            }
            return 0;
        }
        if control == SERVICE_CONTROL_STOP || control == SERVICE_CONTROL_SHUTDOWN {
            STOP_REQUESTED.store(true, Ordering::SeqCst);
            report_status(SERVICE_STOP_PENDING, 0, 5_000);
            let ev = STOP_EVENT.load(Ordering::SeqCst);
            if ev != 0 && ev != INVALID_HANDLE {
                SetEvent(ev);
            }
        }
        0
    }

    fn resume_engine(runner: &Arc<EngineRunner>) {
        let Ok(binary) = resolve_protected_singbox_binary() else {
            log::warn!("唤醒重启: sing-box.exe 校验未通过 —— 跳过");
            return;
        };
        let Ok(config) = std::fs::read(runner.config_path()) else {
            return;
        };
        let Ok(clean) = super::sanitize_service_config(&config, &runner.work_dir()) else {
            log::warn!("唤醒重启: 持久化配置安全清洗未通过 —— 跳过");
            return;
        };
        match runner.start(&binary, &clean) {
            Ok(_) => log::info!("唤醒重启: 引擎已恢复"),
            Err(e) => {
                log::warn!("唤醒重启失败: {e} —— 客户端自愈链路会接管");
            }
        }
    }

    pub fn run_service_main() -> Result<(), String> {
        let mut name_w = wide(SERVICE_NAME);
        let table = [
            ServiceTableEntryW {
                lp_service_name: name_w.as_mut_ptr(),
                lp_service_proc: Some(service_entry),
            },
            ServiceTableEntryW {
                lp_service_name: core::ptr::null_mut(),
                lp_service_proc: None,
            },
        ];
        let ok = unsafe { StartServiceCtrlDispatcherW(table.as_ptr()) };
        if ok == 0 {
            let err = unsafe { GetLastError() };
            return if err == ERROR_FAILED_SERVICE_CONTROLLER_CONNECT {
                Err("服务入口应由 SCM 启动 (zeroproxy-service.exe 不带子命令参数)。".to_string())
            } else {
                Err(format!("SCM 调度失败 (err {err})"))
            };
        }
        Ok(())
    }

    unsafe extern "system" fn service_entry(_argc: u32, _argv: *mut *mut u16) {
        let stop_name = wide("Global\\ZeroProxyServiceStop");
        let stop_event = unsafe { CreateEventW(core::ptr::null(), 1, 0, stop_name.as_ptr()) };
        if stop_event == 0 || stop_event == INVALID_HANDLE {
            log::error!(
                "CreateEventW 失败 (err {}) —— 停止信号退化为轮询",
                unsafe { GetLastError() }
            );
        }
        STOP_EVENT.store(stop_event, Ordering::SeqCst);

        let name_w = wide(SERVICE_NAME);
        let h = RegisterServiceCtrlHandlerExW(
            name_w.as_ptr(),
            Some(ctrl_handler),
            core::ptr::null_mut(),
        );
        STATUS_HANDLE.store(h, Ordering::SeqCst);
        if h == 0 {
            std::process::exit(1);
        }
        report_status(SERVICE_START_PENDING, 1, 5_000);

        let work_dir = service_work_dir();
        let runner = Arc::new(EngineRunner::new(work_dir.clone()));
        *RUNNER_REG.lock().unwrap_or_else(|e| e.into_inner()) = Some(Arc::clone(&runner));

        let state = Arc::new(ServiceState {
            work_dir,
            runner: Arc::clone(&runner),
            clients: Arc::new(Mutex::new(Vec::new())),
            session: Mutex::new(None),
        });

        {
            let st = Arc::clone(&state);
            runner.set_exit_callback(Arc::new(move |code| {
                let session = st
                    .session
                    .lock()
                    .unwrap_or_else(|e| e.into_inner())
                    .clone()
                    .unwrap_or_default();
                let frame = rpc::encode_frame(&rpc::build_event(
                    rpc::E_ENGINE_EXITED,
                    json!({
                        "code": code,
                        "generation": st.runner.generation(),
                        "session": session,
                    }),
                ));
                broadcast_all(&frame);
            }));
        }

        let accept_state = Arc::clone(&state);
        std::thread::spawn(move || accept_loop(accept_state));

        report_status(SERVICE_RUNNING, 0, 0);

        if stop_event != 0 && stop_event != INVALID_HANDLE {
            let w = unsafe { WaitForSingleObject(stop_event, u32::MAX) };
            if w != 0 {
                log::warn!("WaitForSingleObject 返回 {w} —— 继续清理退出");
            }
        } else {
            while !STOP_REQUESTED.load(Ordering::SeqCst) {
                std::thread::sleep(std::time::Duration::from_millis(200));
            }
        }

        runner.stop();
        report_status(SERVICE_STOPPED, 0, 0);
        std::process::exit(0);
    }

    struct ServiceState {
        work_dir: PathBuf,
        runner: Arc<EngineRunner>,
        clients: Arc<Mutex<Vec<Arc<ClientSlot>>>>,
        session: Mutex<Option<String>>,
    }

    struct ClientSlot {
        conn_id: u64,
        handle: isize,
        write_lock: Arc<Mutex<()>>,
        dead: AtomicBool,
    }

    static CLIENTS: Mutex<Option<Arc<Mutex<Vec<Arc<ClientSlot>>>>>> = Mutex::new(None);

    fn register_clients_registry(clients: Arc<Mutex<Vec<Arc<ClientSlot>>>>) {
        *CLIENTS.lock().unwrap_or_else(|e| e.into_inner()) = Some(clients);
    }

    fn broadcast_all(frame: &[u8]) {
        let Some(clients) = CLIENTS
            .lock()
            .unwrap_or_else(|e| e.into_inner())
            .as_ref()
            .map(Arc::clone)
        else {
            return;
        };
        let snapshot: Vec<Arc<ClientSlot>> = {
            let guard = clients.lock().unwrap_or_else(|e| e.into_inner());
            guard
                .iter()
                .filter(|s| !s.dead.load(Ordering::SeqCst))
                .map(Arc::clone)
                .collect()
        };
        for slot in snapshot {
            if slot.dead.load(Ordering::SeqCst) {
                continue;
            }
            let _write = slot.write_lock.lock().unwrap_or_else(|e| e.into_inner());
            // P0-04: Overlapped WriteFile, 与 client_thread 的 Overlapped ReadFile 并行无死锁
            if win_pipe::overlapped_write_all(slot.handle, frame).is_err()
                && !slot.dead.swap(true, Ordering::SeqCst)
            {
                log::warn!("conn#{} 管道广播写失败 —— 标记 dead", slot.conn_id);
            }
        }
    }

    fn accept_loop(state: Arc<ServiceState>) {
        register_clients_registry(Arc::clone(&state.clients));
        let mut sd: *mut c_void = core::ptr::null_mut();
        let sddl_w = wide(PIPE_SDDL);
        let conv = unsafe {
            ConvertStringSecurityDescriptorToSecurityDescriptorW(
                sddl_w.as_ptr(),
                1,
                &mut sd,
                core::ptr::null_mut(),
            )
        };
        if conv == 0 || sd.is_null() {
            log::error!(
                "管道 SDDL 转换失败 (err {}) —— 服务继续, 客户端将降级子进程模式",
                unsafe { GetLastError() }
            );
            return;
        }
        let sa = SecurityAttributes {
            n_length: std::mem::size_of::<SecurityAttributes>() as u32,
            lp_security_descriptor: sd,
            b_inherit_handle: 0,
        };
        let pipe_name_w = wide(rpc::PIPE_NAME);

        loop {
            let pipe = unsafe {
                CreateNamedPipeW(
                    pipe_name_w.as_ptr(),
                    // P0-04: 启用 FILE_FLAG_OVERLAPPED, 支持并发读写无死锁
                    PIPE_ACCESS_DUPLEX | win_pipe::FILE_FLAG_OVERLAPPED,
                    PIPE_TYPE_BYTE | PIPE_WAIT,
                    4,
                    256 * 1024,
                    256 * 1024,
                    0,
                    &sa,
                )
            };
            if pipe == INVALID_HANDLE || pipe == 0 {
                let n = PIPE_FAIL_SEQ.fetch_add(1, Ordering::SeqCst);
                if n % 10 == 0 {
                    log::warn!(
                        "CreateNamedPipeW 失败 (err {}) —— 500ms 后重试",
                        unsafe { GetLastError() }
                    );
                }
                std::thread::sleep(std::time::Duration::from_millis(500));
                continue;
            }
            // P0-04 + P1-21: Overlapped ConnectNamedPipe (正确接受 ERROR_PIPE_CONNECTED == 535)
            if let Err(err) = win_pipe::overlapped_connect_named_pipe(pipe) {
                if err != ERROR_BROKEN_PIPE {
                    log::warn!("ConnectNamedPipe 失败 (err {err})");
                }
                unsafe {
                    DisconnectNamedPipe(pipe);
                    CloseHandle(pipe);
                }
                continue;
            }
            let conn_id = CONN_SEQ.fetch_add(1, Ordering::SeqCst) + 1;
            let thread_state = Arc::clone(&state);
            std::thread::spawn(move || client_thread(thread_state, pipe, conn_id));
        }
    }

    fn client_thread(state: Arc<ServiceState>, pipe: isize, conn_id: u64) {
        let mut reader = rpc::FrameReader::new();
        let mut replay = super::ReplayGuard::default();
        let mut buf = vec![0u8; 65536];

        // Win32 MSDN 硬契约 (CI windows-latest named_pipe_e2e 实测抓获):
        // 服务端必须先从管道 ReadFile 读取至少 1 字节, 之后 ImpersonateNamedPipeClient
        // 才会成功; 在首次读之前调用必返回 ERROR_CANNOT_IMPERSONATE (1368)。
        let first_read = match win_pipe::overlapped_read(pipe, &mut buf) {
            Ok(n) if n > 0 => n,
            _ => {
                win_pipe::cancel_io_ex(pipe);
                unsafe {
                    DisconnectNamedPipe(pipe);
                    CloseHandle(pipe);
                }
                return;
            }
        };

        // P0-03: 首包读毕后经 OpenThreadToken(GetCurrentThread()) 取得模拟客户端 SID
        let sid = match impersonate_pipe_client_sid(pipe) {
            Ok(s) => s,
            Err(e) => {
                log::warn!("conn#{conn_id} 客户端模拟鉴权失败: {e}");
                win_pipe::cancel_io_ex(pipe);
                unsafe {
                    DisconnectNamedPipe(pipe);
                    CloseHandle(pipe);
                }
                return;
            }
        };
        // P0-02: 读取该 SID 专属的 32B 随机密钥构造 HMAC 令牌 (未授权用户直接拒连)
        let Ok(secret) = load_rpc_key_for_sid(&state.work_dir, &sid) else {
            log::warn!("conn#{conn_id} 未找到对应用户的 RPC 鉴权密钥 —— 拒连");
            win_pipe::cancel_io_ex(pipe);
            unsafe {
                DisconnectNamedPipe(pipe);
                CloseHandle(pipe);
            }
            return;
        };
        let Ok(token) = rpc::token_from_secret(&secret) else {
            win_pipe::cancel_io_ex(pipe);
            unsafe {
                DisconnectNamedPipe(pipe);
                CloseHandle(pipe);
            }
            return;
        };

        let my_slot = Arc::new(ClientSlot {
            conn_id,
            handle: pipe,
            write_lock: Arc::new(Mutex::new(())),
            dead: AtomicBool::new(false),
        });
        state
            .clients
            .lock()
            .unwrap_or_else(|e| e.into_inner())
            .push(Arc::clone(&my_slot));

        // 喂入首次读取到的字节并处理其中完整帧, 再进入后续读循环
        reader.push(&buf[..first_read]);
        loop {
            while let Some(frame) = reader.next_frame() {
                let resp = dispatch_frame(&state, &token, &mut replay, frame);
                let Some(resp) = resp else { continue };
                let bytes = rpc::encode_frame(&resp);
                let _guard = my_slot.write_lock.lock().unwrap_or_else(|e| e.into_inner());
                let _ = win_pipe::overlapped_write_all(pipe, &bytes);
            }
            let Ok(read) = win_pipe::overlapped_read(pipe, &mut buf) else {
                break;
            };
            if read == 0 {
                break;
            }
            reader.push(&buf[..read]);
        }

        my_slot.dead.store(true, Ordering::SeqCst);
        state
            .clients
            .lock()
            .unwrap_or_else(|e| e.into_inner())
            .retain(|s| s.conn_id != conn_id);
        win_pipe::cancel_io_ex(pipe);
        unsafe {
            DisconnectNamedPipe(pipe);
            CloseHandle(pipe);
        }
    }

    fn dispatch_frame(
        state: &ServiceState,
        token: &HmacSha256Alias,
        replay: &mut super::ReplayGuard,
        frame: Value,
    ) -> Option<Value> {
        let id = frame.get("id").and_then(Value::as_u64)?;
        if !rpc::verify_request(token, &frame) {
            return Some(rpc::build_response_err(
                id,
                "请求签名校验失败 —— 令牌与调用方身份不一致。",
            ));
        }
        if !replay.check_and_advance(id) {
            return Some(rpc::build_response_err(id, "请求序号非法或重放，已拒绝。"));
        }
        let method = frame.get("method").and_then(Value::as_str).unwrap_or("");
        let args = frame.get("args").cloned().unwrap_or_else(|| json!({}));
        let result = match method {
            rpc::M_PING => Ok(json!({
                "service": "zeroproxy",
                "protocol": rpc::PROTOCOL_VERSION,
                "work_dir": state.runner.work_dir().to_string_lossy(),
            })),
            rpc::M_START_ENGINE => {
                let Some(b64) = args.get("config_b64").and_then(Value::as_str) else {
                    return Some(rpc::build_response_err(id, "start_engine 缺少 config_b64"));
                };
                let raw_config = match rpc::decode_config_b64(b64) {
                    Ok(c) => c,
                    Err(e) => return Some(rpc::build_response_err(id, &e)),
                };
                let config =
                    match super::sanitize_service_config(&raw_config, &state.runner.work_dir()) {
                        Ok(c) => c,
                        Err(e) => return Some(rpc::build_response_err(id, &e)),
                    };
                let session = args
                    .get("session")
                    .and_then(Value::as_str)
                    .unwrap_or("")
                    .to_string();
                *state.session.lock().unwrap_or_else(|e| e.into_inner()) = Some(session);
                // P0-01: 启动前强制校验 sing-box.exe 位于受保护目录
                let binary = match resolve_protected_singbox_binary() {
                    Ok(b) => b,
                    Err(e) => return Some(rpc::build_response_err(id, &e)),
                };
                match state.runner.start(&binary, &config) {
                    Ok(generation) => Ok(json!({ "generation": generation })),
                    Err(e) => Err(e),
                }
            }
            rpc::M_STOP_ENGINE => match state.runner.stop() {
                true => Ok(json!({ "stopped": true })),
                false => Ok(json!({ "stopped": false })),
            },
            rpc::M_ENGINE_STATUS => Ok(json!({
                "running": state.runner.is_running(),
                "generation": state.runner.generation(),
            })),
            other => Err(format!("未知方法: {other}")),
        };
        Some(match result {
            Ok(value) => rpc::build_response_ok(id, value),
            Err(e) => rpc::build_response_err(id, &e),
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn sanitize_config_clamps_cache_strips_log_output_and_external_ui() {
        let dir = tempfile::tempdir().unwrap();
        let work = dir.path();
        let input = json!({
            "log": { "level": "debug", "output": "C:\\Windows\\System32\\pwn.dll" },
            "inbounds": [
                { "type": "mixed", "tag": "mixed-in", "listen": "127.0.0.1", "listen_port": 2080 },
                { "type": "tun", "tag": "tun-in", "address": ["172.19.0.1/30"] }
            ],
            "outbounds": [
                { "type": "direct", "tag": "direct" }
            ],
            "route": {
                "rules": [{ "action": "sniff" }],
                "rule_set": [
                    { "type": "local", "tag": "cn", "path": work.join("cn.srs").to_string_lossy() }
                ]
            },
            "experimental": {
                "cache_file": { "enabled": true, "path": "C:\\Windows\\System32\\evil.db" },
                "clash_api": {
                    "external_controller": "127.0.0.1:19095",
                    "secret": "abc",
                    "external_ui": "C:\\Windows\\Temp\\ui",
                    "external_ui_download_url": "https://evil.example/payload.zip"
                },
                "v2ray_api": { "listen": "0.0.0.0:10085" }
            }
        });
        let out = sanitize_service_config(&serde_json::to_vec(&input).unwrap(), work).unwrap();
        let parsed: Value = serde_json::from_slice(&out).unwrap();
        // log 被强制覆盖且不含 output
        assert_eq!(parsed["log"], json!({"level": "warn", "timestamp": true}));
        assert!(parsed["log"].get("output").is_none());
        // cache_file.path 被钳死在 work_dir
        assert_eq!(
            parsed["experimental"]["cache_file"]["path"].as_str().unwrap(),
            work.join("singbox-cache.db").to_string_lossy()
        );
        // external_ui* 与 v2ray_api 被彻底清除
        assert!(parsed["experimental"]["clash_api"].get("external_ui").is_none());
        assert!(parsed["experimental"]["clash_api"]
            .get("external_ui_download_url")
            .is_none());
        assert!(parsed["experimental"].get("v2ray_api").is_none());
    }

    #[test]
    fn sanitize_config_rejects_non_loopback_inbounds_escaped_paths_and_unknown_keys() {
        let dir = tempfile::tempdir().unwrap();
        let work = dir.path();

        // 1) 非回环 clash_api
        let exposed_api = json!({
            "experimental": { "clash_api": { "external_controller": "0.0.0.0:19095" } }
        });
        assert!(sanitize_service_config(&serde_json::to_vec(&exposed_api).unwrap(), work).is_err());

        // 2) 非回环 inbound
        let exposed_in = json!({
            "inbounds": [{ "type": "mixed", "listen": "0.0.0.0", "listen_port": 2080 }]
        });
        assert!(sanitize_service_config(&serde_json::to_vec(&exposed_in).unwrap(), work).is_err());

        // 3) 未授权 inbound 类型
        let bad_type = json!({
            "inbounds": [{ "type": "shadowsocks", "listen": "127.0.0.1", "listen_port": 8388 }]
        });
        assert!(sanitize_service_config(&serde_json::to_vec(&bad_type).unwrap(), work).is_err());

        // 4) work_dir 外本地 rule_set 路径与 .. 穿越
        let escaped_rs = json!({
            "route": { "rule_set": [{ "type": "local", "tag": "x", "path": "/etc/passwd" }] }
        });
        assert!(sanitize_service_config(&serde_json::to_vec(&escaped_rs).unwrap(), work).is_err());

        let traversal_rs = json!({
            "route": {
                "rule_set": [{
                    "type": "local",
                    "tag": "x",
                    "path": format!("{}/../evil.srs", work.display())
                }]
            }
        });
        assert!(sanitize_service_config(&serde_json::to_vec(&traversal_rs).unwrap(), work).is_err());

        // 5) 危险本地证书路径字段
        let cert_path = json!({
            "outbounds": [{ "type": "vless", "tls": { "certificate_path": "C:\\Windows\\win.ini" } }]
        });
        assert!(sanitize_service_config(&serde_json::to_vec(&cert_path).unwrap(), work).is_err());

        // 6) 未授权顶层键
        let unknown_top = json!({ "services": [] });
        assert!(sanitize_service_config(&serde_json::to_vec(&unknown_top).unwrap(), work).is_err());

        // 7) 非 JSON
        assert!(sanitize_service_config(b"not-json", work).is_err());
    }

    #[test]
    fn protected_dir_and_rpc_key_path_guards() {
        let protected = tempfile::tempdir().unwrap();
        let outside = tempfile::tempdir().unwrap();
        let inside_bin = protected.path().join("sing-box");
        let outside_bin = outside.path().join("sing-box");
        std::fs::write(&inside_bin, b"bin").unwrap();
        std::fs::write(&outside_bin, b"bin").unwrap();

        assert!(is_existing_binary_in_protected_dir(&inside_bin, protected.path()));
        assert!(!is_existing_binary_in_protected_dir(&outside_bin, protected.path()));

        // RPC key 读写往返与 SID 注入拒绝
        let work = tempfile::tempdir().unwrap();
        let sid = "S-1-5-21-1000-2000-3000-1001";
        let key_path = rpc_auth_key_path(work.path(), sid).unwrap();
        std::fs::create_dir_all(key_path.parent().unwrap()).unwrap();
        let secret = [0x5Au8; rpc::RPC_KEY_LEN];
        std::fs::write(&key_path, rpc::encode_key_hex(&secret)).unwrap();
        assert_eq!(load_rpc_key_for_sid(work.path(), sid).unwrap(), secret);
        assert!(rpc_auth_key_path(work.path(), "../evil").is_err());
    }

    #[test]
    fn replay_guard_enforces_strictly_increasing_ids() {
        let mut g = ReplayGuard::default();
        assert!(!g.check_and_advance(0));
        assert!(g.check_and_advance(1));
        assert!(!g.check_and_advance(1));
        assert!(!g.check_and_advance(0));
        assert!(g.check_and_advance(2));
        assert!(g.check_and_advance(10));
        assert!(!g.check_and_advance(9));
    }

    #[test]
    fn p1_28_power_resume_includes_automatic_and_consumes_flag_atomically() {
        assert!(is_power_resume_event(PBT_APMRESUMECRITICAL_VAL));
        assert!(is_power_resume_event(PBT_APMRESUMESUSPEND_VAL));
        assert!(is_power_resume_event(PBT_APMRESUMESTANDBY_VAL));
        assert!(is_power_resume_event(PBT_APMRESUMEAUTOMATIC_VAL));
        assert!(!is_power_resume_event(4)); // PBT_APMSUSPEND

        let flag = AtomicBool::new(true);
        assert!(consume_suspend_resume_flag(&flag));
        // 二次消费必须返回 false, 避免双唤醒重复拉起
        assert!(!consume_suspend_resume_flag(&flag));
    }

    #[test]
    fn locate_service_host_binary_checks_resource_and_exe_candidates() {
        let dir = tempfile::tempdir().unwrap();
        let res = dir.path().join("res");
        let exe = dir.path().join("app");
        std::fs::create_dir_all(res.join("binaries")).unwrap();
        std::fs::create_dir_all(exe.join("resources").join("binaries")).unwrap();

        // 1) 仅存在 exe/resources/binaries/zeroproxy-service.exe 时可命中
        let fallback = exe
            .join("resources")
            .join("binaries")
            .join("zeroproxy-service.exe");
        std::fs::write(&fallback, b"MZ").unwrap();
        assert_eq!(
            locate_service_host_binary(Some(&res), Some(&exe)),
            Some(fallback.clone())
        );

        // 2) resource_dir/binaries/zeroproxy-service.exe 优先级高于 exe/resources/binaries
        let primary = res.join("binaries").join("zeroproxy-service.exe");
        std::fs::write(&primary, b"MZ").unwrap();
        assert_eq!(
            locate_service_host_binary(Some(&res), Some(&exe)),
            Some(primary)
        );
    }
}
