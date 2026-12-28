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
    // sing-box 1.14+ (面板 ?format=singbox-next): 顶层 http_clients +
    // route.default_http_client, 缺此键 Windows 1.0.11 连接报
    // "安全策略拒绝未授权的顶层配置键: http_clients"。
    "http_clients",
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
    for section in ["dns", "outbounds", "ntp", "http_clients"] {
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

/// 从磁盘读取指定 SID 的 32 字节 RPC 随机密钥 (绝不打印密钥内容, 但保留可诊断的错误原因)。
pub fn load_rpc_key_for_sid(work_dir: &Path, sid: &str) -> Result<[u8; rpc::RPC_KEY_LEN], String> {
    let path = rpc_auth_key_path(work_dir, sid)?;
    let text = std::fs::read_to_string(&path).map_err(|e| match e.kind() {
        std::io::ErrorKind::NotFound => {
            format!("未找到 RPC 鉴权密钥文件 ({})", path.display())
        }
        std::io::ErrorKind::PermissionDenied => format!(
            "读取 RPC 鉴权密钥权限不足 ({}，os err {:?})",
            path.display(),
            e.raw_os_error()
        ),
        _ => format!("读取 RPC 鉴权密钥失败 ({}：{e})", path.display()),
    })?;
    rpc::decode_key_hex(&text)
}

/// 组合 SCM 实时状态 + RPC 探测错误 + `service.log` 末条错误，生成可直接展示给用户的诊断说明。
pub fn format_unresponsive_diagnostic(
    probe_error: Option<&str>,
    scm_summary: Option<&str>,
    last_log_error: Option<&str>,
) -> String {
    let mut parts: Vec<String> = Vec::new();
    if let Some(scm) = scm_summary.map(str::trim).filter(|s| !s.is_empty()) {
        parts.push(format!("服务状态：{scm}"));
    }
    if let Some(probe) = probe_error.map(str::trim).filter(|s| !s.is_empty()) {
        parts.push(format!("通道诊断：{probe}"));
    }
    if let Some(log_err) = last_log_error.map(str::trim).filter(|s| !s.is_empty()) {
        parts.push(format!("最近日志：{log_err}"));
    }
    if parts.is_empty() {
        return "后台服务未在预期时间内完成握手。请点击「日志目录」查看 C:\\ProgramData\\ZeroProxy\\service.log 后重试。"
            .to_string();
    }
    format!(
        "后台服务未就绪（{}）。可点击「日志目录」查看 C:\\ProgramData\\ZeroProxy\\service.log。",
        parts.join("；")
    )
}

/// 一键修复安装完成后若管道仍未就绪，查询 SCM 状态并结合探测错误/日志落盘返回真实原因。
pub fn diagnose_service_unresponsive(probe_error: Option<&str>) -> String {
    let scm_summary = query_service_state_summary();
    let log_path = service_work_dir().join("service.log");
    let last_err = last_error_line_from_log(&log_path);
    let diag = format_unresponsive_diagnostic(
        probe_error,
        scm_summary.as_deref(),
        last_err.as_deref(),
    );
    let _ = append_log_line(&log_path, "ERROR", &format!("[repair-probe] {diag}"));
    diag
}

/// 查询 Windows SCM 中 ZeroProxyService 当前状态摘要 (非 Windows 返回 None)。
pub fn query_service_state_summary() -> Option<String> {
    #[cfg(windows)]
    {
        windows::query_service_state_summary()
    }
    #[cfg(not(windows))]
    {
        None
    }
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

/// 安装与提权结果错误码 (覆盖全部失败分支, 供结果文件与人话文案统一分派)。
pub mod install_err {
    pub const OK: &str = "ok";
    pub const SCM_OPEN: &str = "scm_open";
    pub const STAGE_DIR: &str = "stage_dir";
    pub const STAGE_MISSING: &str = "stage_missing";
    pub const STAGE_COPY: &str = "stage_copy";
    pub const STAGE_ACL: &str = "stage_acl";
    pub const RPC_KEY: &str = "rpc_key";
    pub const CREATE_SERVICE: &str = "create_service";
    pub const OPEN_SERVICE: &str = "open_service";
    pub const CONFIG_SERVICE: &str = "config_service";
    pub const DESCRIPTION: &str = "description";
    pub const START_SERVICE: &str = "start_service";
    pub const UAC_CANCELLED: &str = "uac_cancelled";
    pub const TIMEOUT: &str = "timeout";
    pub const ELEVATE_LAUNCH: &str = "elevate_launch";
    pub const BINARY_MISSING: &str = "binary_missing";
    pub const UNKNOWN: &str = "unknown";
}

/// 跨 UAC 边界的结果回传载体 (写入非管理员预创建的 JSON 文件, 严禁只报裸退出码)。
#[derive(Debug, Clone, PartialEq, Eq, serde::Serialize, serde::Deserialize)]
pub struct InstallOutcome {
    pub ok: bool,
    pub code: String,
    #[serde(default)]
    pub win32_err: Option<u32>,
    pub message: String,
    #[serde(default)]
    pub detail: String,
}

impl InstallOutcome {
    pub fn success(detail: impl Into<String>) -> Self {
        Self {
            ok: true,
            code: install_err::OK.to_string(),
            win32_err: None,
            message: "常驻服务已安装并启动就绪。".to_string(),
            detail: detail.into(),
        }
    }

    pub fn failure(code: &str, win32_err: Option<u32>, detail: impl Into<String>) -> Self {
        let detail = detail.into();
        let message = format_install_error(code, win32_err, &detail);
        Self {
            ok: false,
            code: code.to_string(),
            win32_err,
            message,
            detail,
        }
    }
}

/// 按错误码与 Win32 err 生成人话失败文案 + 下一步建议 (每类失败分支独立清晰)。
pub fn format_install_error(code: &str, win32_err: Option<u32>, detail: &str) -> String {
    let err_tag = win32_err
        .map(|e| format!(" (err {e})"))
        .unwrap_or_default();
    let extra = if detail.trim().is_empty() {
        String::new()
    } else {
        format!("：{}", detail.trim())
    };
    match code {
        install_err::SCM_OPEN => format!(
            "打开 Windows 服务控制管理器失败{err_tag}{extra}。请确认以管理员身份授权，并检查系统安全软件是否拦截。"
        ),
        install_err::STAGE_DIR => format!(
            "创建受保护服务目录失败{err_tag}{extra}。请检查 C:\\Program Files\\ZeroProxy\\service 权限与磁盘空间后重试。"
        ),
        install_err::STAGE_MISSING => format!(
            "缺少必需的服务组件文件{extra}。请重新运行 ZeroProxy 安装包以修复完整安装目录。"
        ),
        install_err::STAGE_COPY => format!(
            "复制服务组件到受保护目录失败{err_tag}{extra}。请先关闭占用 zeroproxy-service/sing-box 的进程或杀毒软件拦截后重试。"
        ),
        install_err::STAGE_ACL => format!(
            "加固受保护目录安全权限 (ACL) 失败{err_tag}{extra}。请以管理员身份重试并检查系统安全策略。"
        ),
        install_err::RPC_KEY => format!(
            "写入常驻服务 RPC 鉴权密钥失败{err_tag}{extra}。请检查 C:\\ProgramData\\ZeroProxy\\rpc-auth 目录权限后重试。"
        ),
        install_err::CREATE_SERVICE => format!(
            "注册常驻服务失败{err_tag}{extra}。请点「日志目录」查看 C:\\ProgramData\\ZeroProxy\\service.log，或以管理员执行 sc.exe delete ZeroProxyService 后重试。"
        ),
        install_err::OPEN_SERVICE => format!(
            "常驻服务已存在但无法打开{err_tag}{extra}。请在管理员终端运行 sc.exe delete ZeroProxyService 清理残留后重试。"
        ),
        install_err::CONFIG_SERVICE => format!(
            "更新常驻服务配置失败{err_tag}{extra}。自动重建未完成，请先在管理员终端运行 sc.exe delete ZeroProxyService 后重试。"
        ),
        install_err::DESCRIPTION => format!(
            "写入常驻服务描述失败{err_tag}{extra}。请稍后重试或查看 C:\\ProgramData\\ZeroProxy\\service.log。"
        ),
        install_err::START_SERVICE => format!(
            "常驻服务已注册但启动失败{err_tag}{extra}。请打开日志目录检查 service.log，确认 sing-box.exe 未被安全软件隔离。"
        ),
        install_err::UAC_CANCELLED => {
            "已取消管理员授权（UAC）。如需使用全系统透明接管，请重新点击「一键修复」并在系统弹窗中点「是」。"
                .to_string()
        }
        install_err::TIMEOUT => {
            "等待常驻服务安装超时。请确认是否已响应系统授权弹窗，或稍后重试。".to_string()
        }
        install_err::ELEVATE_LAUNCH => format!(
            "无法拉起管理员授权{err_tag}{extra}。请尝试右键以管理员身份运行 ZeroProxy 后再点「一键修复」。"
        ),
        install_err::BINARY_MISSING => {
            "未找到常驻服务组件（zeroproxy-service.exe）。请重新运行 ZeroProxy 安装包修复安装目录。"
                .to_string()
        }
        _ => format!(
            "常驻服务注册未完成{err_tag}{extra}。请点击「日志目录」查看 C:\\ProgramData\\ZeroProxy\\service.log 获取详情。"
        ),
    }
}

/// 将安装结果 JSON 写入调用方预创建的结果文件 (使用 truncate 就地覆写, 保留非管理员 DACL)。
pub fn write_install_outcome(path: &Path, outcome: &InstallOutcome) -> Result<(), String> {
    if let Some(parent) = path.parent() {
        if !parent.as_os_str().is_empty() {
            let _ = std::fs::create_dir_all(parent);
        }
    }
    let payload =
        serde_json::to_vec_pretty(outcome).map_err(|e| format!("序列化安装结果失败: {e}"))?;
    let mut fh = std::fs::OpenOptions::new()
        .create(true)
        .write(true)
        .truncate(true)
        .open(path)
        .map_err(|e| format!("打开安装结果文件失败: {e}"))?;
    use std::io::Write;
    fh.write_all(&payload)
        .and_then(|()| fh.flush())
        .map_err(|e| format!("写入安装结果文件失败: {e}"))
}

/// 读取提权子进程回写的安装结果文件。
pub fn read_install_outcome(path: &Path) -> Option<InstallOutcome> {
    let raw = std::fs::read_to_string(path).ok()?;
    let trimmed = raw.trim();
    if trimmed.is_empty() {
        return None;
    }
    serde_json::from_str::<InstallOutcome>(trimmed).ok()
}

/// 从 service.log 末尾提取最近一条 `[ERROR]` 记录 (结果文件缺失时的兜底诊断)。
pub fn last_error_line_from_log(log_path: &Path) -> Option<String> {
    let text = std::fs::read_to_string(log_path).ok()?;
    text.lines()
        .rev()
        .find(|line| line.contains("[ERROR]"))
        .map(|line| {
            line.split_once("[ERROR]")
                .map(|(_, rest)| rest.trim())
                .unwrap_or_else(|| line.trim())
                .to_string()
        })
        .filter(|s| !s.is_empty())
}

/// UAC 提权子进程非零退出时解析真实错误原因: 优先结果文件 JSON → 次选 service.log 末条 ERROR → 带日志指引的结构化文案。
pub fn resolve_elevated_failure(
    exit_code: u32,
    result_file: Option<&Path>,
    log_file: Option<&Path>,
) -> String {
    if let Some(path) = result_file {
        if let Some(outcome) = read_install_outcome(path) {
            if !outcome.ok && !outcome.message.trim().is_empty() {
                return outcome.message;
            }
        }
    }
    if let Some(log_path) = log_file {
        if let Some(last_err) = last_error_line_from_log(log_path) {
            return format_install_error(install_err::UNKNOWN, Some(exit_code), &last_err);
        }
    }
    format_install_error(
        install_err::UNKNOWN,
        Some(exit_code),
        "提权安装进程提前中止且未写入详细结果",
    )
}

/// 解析 `zeroproxy-service.exe install` 的 `--user-sid` 与 `--result-file` 参数。
pub fn parse_install_cli_args(args: &[String]) -> (Option<String>, Option<PathBuf>) {
    let mut user_sid: Option<String> = None;
    let mut result_file: Option<PathBuf> = None;
    let mut idx = 2usize;
    while idx < args.len() {
        match args[idx].as_str() {
            "--user-sid" => {
                if let Some(val) = args.get(idx + 1) {
                    if !val.trim().is_empty() {
                        user_sid = Some(val.trim().to_string());
                    }
                    idx += 2;
                    continue;
                }
            }
            "--result-file" => {
                if let Some(val) = args.get(idx + 1) {
                    if !val.trim().is_empty() && !val.contains('\0') {
                        result_file = Some(PathBuf::from(val));
                    }
                    idx += 2;
                    continue;
                }
            }
            _ => {}
        }
        idx += 1;
    }
    (user_sid, result_file)
}

/// 构造传给 ShellExecuteExW 的 `install` 参数串 (对包含空格的 result_file 路径正确加引号)。
pub fn build_elevated_install_args(user_sid: Option<&str>, result_file: Option<&Path>) -> String {
    let mut parts = vec!["install".to_string()];
    if let Some(sid) = user_sid.filter(|s| rpc::is_valid_sid(s)) {
        parts.push("--user-sid".to_string());
        parts.push(sid.to_string());
    }
    if let Some(path) = result_file {
        let escaped = path.to_string_lossy().replace('"', "");
        if !escaped.is_empty() {
            parts.push("--result-file".to_string());
            parts.push(format!("\"{escaped}\""));
        }
    }
    parts.join(" ")
}

/// 构造传给 SCM 的 binPath 字符串 (去除 `\\?\` 扩展前缀并加双引号, 防空格路径截断)。
pub fn format_service_bin_path(exe: &Path) -> String {
    let raw = exe.to_string_lossy();
    let stripped = raw.strip_prefix(r"\\?\").unwrap_or(&raw);
    format!("\"{stripped}\"")
}

/// 比较 SCM 查询返回的 binPath 与期望 binPath 是否等价 (忽略首尾引号/空白、斜杠方向与大小写)。
pub fn bin_paths_equivalent(actual: &str, expected: &str) -> bool {
    let norm = |s: &str| {
        s.trim()
            .trim_matches('"')
            .strip_prefix(r"\\?\")
            .unwrap_or_else(|| s.trim().trim_matches('"'))
            .replace('/', "\\")
            .to_ascii_lowercase()
    };
    let a = norm(actual);
    let e = norm(expected);
    !a.is_empty() && a == e
}

/// 解析「打开日志目录」目标路径: 优先返回服务工作目录 (`C:\ProgramData\ZeroProxy`, 即 `service.log` 真实目录)。
pub fn resolve_log_dir(service_dir: &Path, fallback_dir: &Path) -> PathBuf {
    if service_dir.is_dir() || std::fs::create_dir_all(service_dir).is_ok() {
        return service_dir.to_path_buf();
    }
    fallback_dir.to_path_buf()
}

/// 直接向指定日志文件追加一条结构化日志 (供客户端侧与单测共用, 立即 flush)。
pub fn append_log_line(path: &Path, level: &str, message: &str) -> Result<(), String> {
    if let Some(parent) = path.parent() {
        if !parent.as_os_str().is_empty() {
            std::fs::create_dir_all(parent).map_err(|e| format!("创建日志目录失败: {e}"))?;
        }
    }
    if let Ok(meta) = std::fs::metadata(path) {
        if meta.len() > 2 * 1024 * 1024 {
            let rotated = path.with_extension("log.1");
            let _ = std::fs::rename(path, rotated);
        }
    }
    let mut fh = std::fs::OpenOptions::new()
        .create(true)
        .append(true)
        .open(path)
        .map_err(|e| format!("打开日志文件失败: {e}"))?;
    use std::io::Write;
    let ts = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_secs())
        .unwrap_or(0);
    writeln!(fh, "[{ts}] [{level}] {message}")
        .and_then(|()| fh.flush())
        .map_err(|e| format!("写入日志文件失败: {e}"))
}

/// 安装并启动服务 (以当前用户 SID 生成/加固 RPC 密钥)。
pub fn install_current() -> Result<(), String> {
    install_current_with_options(None, None)
}

/// 安装并启动服务 (支持 UAC 提权前透传原登录用户 SID)。
pub fn install_current_for_sid(target_user_sid: Option<&str>) -> Result<(), String> {
    install_current_with_options(target_user_sid, None)
}

/// 安装并启动服务 (支持透传原用户 SID 与跨 UAC 结果回传文件)。
pub fn install_current_with_options(
    target_user_sid: Option<&str>,
    result_file: Option<&Path>,
) -> Result<(), String> {
    #[cfg(windows)]
    {
        windows::install_current_with_options(target_user_sid, result_file)
    }
    #[cfg(not(windows))]
    {
        let _ = (target_user_sid, result_file);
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
        let _ = append_log_line(&self.path, record.level().as_str(), &record.args().to_string());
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
        append_log_line, bin_paths_equivalent, build_elevated_install_args, format_install_error,
        format_service_bin_path, install_err, is_existing_binary_in_protected_dir,
        load_rpc_key_for_sid, protected_service_dir, resolve_elevated_failure, rpc_auth_key_path,
        service_work_dir, write_install_outcome, InstallOutcome, NOT_INSTALLED,
        SERVICE_DESCRIPTION, SERVICE_DISPLAY_NAME, SERVICE_NAME,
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
    const ERROR_SERVICE_MARKED_FOR_DELETE: u32 = 0x00000430;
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
    /// P0-02 SDDL: `%ProgramData%\ZeroProxy\rpc-auth\` 目录仅 SYSTEM/Administrators 可列举与写入,
    /// Authenticated Users 仅赋予 FX (目录遍历/属性读取，不含 LIST_DIRECTORY)，避免受限策略下无法直达自己的 `<SID>.key`。
    const RPC_AUTH_DIR_SDDL: &str = "D:P(A;;GA;;;SY)(A;;GA;;;BA)(A;;FX;;;AU)";

    /// 服务运行所需的核心二进制与 DLL 清单 (P0-01): zeroproxy-service.exe 与 sing-box.exe 均必需。
    const SERVICE_BINARIES: &[(&str, bool)] = &[
        ("zeroproxy-service.exe", true),
        ("sing-box.exe", true),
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

    #[repr(C)]
    struct QueryServiceConfigWStruct {
        dw_service_type: u32,
        dw_start_type: u32,
        dw_error_control: u32,
        lp_binary_path_name: *mut u16,
        lp_load_order_group: *mut u16,
        dw_tag_id: u32,
        lp_dependencies: *mut u16,
        lp_service_start_name: *mut u16,
        lp_display_name: *mut u16,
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
        fn QueryServiceConfigW(
            h_service: isize,
            lp_service_config: *mut u8,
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

    fn wide_ptr_to_string(ptr: *const u16) -> String {
        if ptr.is_null() {
            return String::new();
        }
        unsafe {
            let mut len = 0usize;
            while *ptr.add(len) != 0 {
                len += 1;
            }
            String::from_utf16_lossy(std::slice::from_raw_parts(ptr, len))
        }
    }

    /// 查询已注册服务的实际 lpBinaryPathName, 用于迁移校验与损坏残留自愈。
    fn query_service_bin_path(svc: isize) -> Result<String, u32> {
        let mut needed = 0u32;
        unsafe {
            QueryServiceConfigW(svc, core::ptr::null_mut(), 0, &mut needed);
        }
        if needed == 0 {
            return Err(unsafe { GetLastError() });
        }
        let words = (needed as usize).div_ceil(8);
        let mut aligned_buf = vec![0u64; words.max(1)];
        let ok = unsafe {
            QueryServiceConfigW(
                svc,
                aligned_buf.as_mut_ptr() as *mut u8,
                (aligned_buf.len() * 8) as u32,
                &mut needed,
            )
        };
        if ok == 0 {
            return Err(unsafe { GetLastError() });
        }
        let cfg = unsafe { &*(aligned_buf.as_ptr() as *const QueryServiceConfigWStruct) };
        Ok(wide_ptr_to_string(cfg.lp_binary_path_name))
    }

    fn wait_service_deleted(scm: isize, name_w: &[u16], timeout_ms: u64) -> bool {
        let deadline = std::time::Instant::now() + std::time::Duration::from_millis(timeout_ms);
        while std::time::Instant::now() < deadline {
            let probe = unsafe { OpenServiceW(scm, name_w.as_ptr(), SERVICE_QUERY_STATUS) };
            if probe == 0 {
                let err = unsafe { GetLastError() };
                if err == ERROR_SERVICE_DOES_NOT_EXIST {
                    return true;
                }
            } else {
                unsafe { CloseServiceHandle(probe) };
            }
            std::thread::sleep(std::time::Duration::from_millis(250));
        }
        false
    }

    fn create_temp_result_file() -> Option<PathBuf> {
        let pid = std::process::id();
        let ts = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .map(|d| d.as_nanos())
            .unwrap_or(0);
        let path = std::env::temp_dir().join(format!("zeroproxy-service-install-{pid}-{ts}.json"));
        // 非管理员先创建空文件, 让文件继承当前用户可读 DACL; 提权进程就地 truncate 写入保证双方可读。
        if std::fs::OpenOptions::new()
            .create(true)
            .write(true)
            .truncate(true)
            .open(&path)
            .is_ok()
        {
            Some(path)
        } else {
            None
        }
    }

    fn log_client_repair_note(level: &str, msg: &str) {
        let log_path = service_work_dir().join("service.log");
        let _ = append_log_line(&log_path, level, msg);
    }

    fn run_elevated_and_wait(
        exe: &Path,
        arg: &str,
        timeout_ms: u32,
        result_file: Option<&Path>,
    ) -> Result<(), String> {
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
            let msg = if err == ERROR_CANCELLED {
                format_install_error(install_err::UAC_CANCELLED, Some(err), "")
            } else {
                format_install_error(install_err::ELEVATE_LAUNCH, Some(err), "ShellExecuteExW 失败")
            };
            log_client_repair_note("ERROR", &format!("[repair] {msg}"));
            return Err(msg);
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
            let msg = format_install_error(install_err::TIMEOUT, None, "");
            log_client_repair_note("ERROR", &format!("[repair] {msg}"));
            return Err(msg);
        }
        if wait_res != WAIT_OBJECT_0 {
            let msg = format_install_error(
                install_err::UNKNOWN,
                Some(wait_res),
                "等待提权安装进程返回异常状态",
            );
            log_client_repair_note("ERROR", &format!("[repair] {msg}"));
            return Err(msg);
        }
        if got_exit && exit_code != 0 {
            let log_path = service_work_dir().join("service.log");
            let msg = resolve_elevated_failure(exit_code, result_file, Some(&log_path));
            log_client_repair_note("ERROR", &format!("[repair] 提权安装失败: {msg}"));
            return Err(msg);
        }
        Ok(())
    }

    fn relaunch_elevated(arg: &str, result_file: Option<&Path>) -> Result<(), String> {
        let exe = current_exe_path()?;
        run_elevated_and_wait(&exe, arg, 40_000, result_file)
    }

    pub fn repair_service_from_client(resource_dir: Option<&Path>) -> Result<(), String> {
        let exe_dir = current_exe_path()
            .ok()
            .and_then(|p| p.parent().map(Path::to_path_buf));
        let Some(svc_exe) =
            super::locate_service_host_binary(resource_dir, exe_dir.as_deref())
        else {
            let msg = format_install_error(install_err::BINARY_MISSING, None, "");
            log_client_repair_note("ERROR", &format!("[repair] {msg}"));
            return Err(msg);
        };
        let sid = current_process_sid_string().filter(|s| rpc::is_valid_sid(s));
        let result_file = create_temp_result_file();
        let outcome = if is_admin() {
            use std::os::windows::process::CommandExt;
            let mut cmd = std::process::Command::new(&svc_exe);
            cmd.arg("install");
            if let Some(s) = sid.as_deref() {
                cmd.arg("--user-sid").arg(s);
            }
            if let Some(rf) = result_file.as_deref() {
                cmd.arg("--result-file").arg(rf);
            }
            cmd.creation_flags(CREATE_NO_WINDOW);
            match cmd.output() {
                Ok(output) if output.status.success() => Ok(()),
                Ok(output) => {
                    let exit_code = output.status.code().unwrap_or(1) as u32;
                    let log_path = service_work_dir().join("service.log");
                    if let Some(rf) = result_file.as_deref() {
                        if let Some(parsed) = super::read_install_outcome(rf) {
                            if !parsed.ok && !parsed.message.trim().is_empty() {
                                Err(parsed.message)
                            } else {
                                Err(resolve_elevated_failure(exit_code, Some(rf), Some(&log_path)))
                            }
                        } else {
                            let stderr = String::from_utf8_lossy(&output.stderr).trim().to_string();
                            let detail = if !stderr.is_empty() {
                                stderr
                            } else {
                                resolve_elevated_failure(exit_code, None, Some(&log_path))
                            };
                            Err(detail)
                        }
                    } else {
                        let stderr = String::from_utf8_lossy(&output.stderr).trim().to_string();
                        if !stderr.is_empty() {
                            Err(stderr)
                        } else {
                            Err(resolve_elevated_failure(exit_code, None, Some(&log_path)))
                        }
                    }
                }
                Err(e) => Err(format_install_error(
                    install_err::ELEVATE_LAUNCH,
                    None,
                    &format!("执行常驻服务安装程序失败: {e}"),
                )),
            }
        } else {
            let arg = build_elevated_install_args(sid.as_deref(), result_file.as_deref());
            run_elevated_and_wait(&svc_exe, &arg, 40_000, result_file.as_deref())
        };
        if let Some(rf) = result_file.as_deref() {
            let _ = std::fs::remove_file(rf);
        }
        outcome
    }

    /// P0-01: 复制服务二进制与运行库到管理员保护目录 `%ProgramFiles%\ZeroProxy\service\` 并加固 ACL。
    fn stage_protected_binaries(
        src_exe: &Path,
        protected_dir: &Path,
    ) -> Result<PathBuf, InstallOutcome> {
        log::info!(
            "[install] stage_protected_binaries: src={} dst={}",
            src_exe.display(),
            protected_dir.display()
        );
        std::fs::create_dir_all(protected_dir).map_err(|e| {
            log::error!("[install] 创建受保护服务目录失败: {e}");
            InstallOutcome::failure(
                install_err::STAGE_DIR,
                e.raw_os_error().map(|v| v as u32),
                format!("{} ({e})", protected_dir.display()),
            )
        })?;
        apply_protected_sddl(protected_dir, SERVICE_DIR_SDDL).map_err(|e| {
            log::error!("[install] 设置受保护目录 ACL 失败: {e}");
            InstallOutcome::failure(install_err::STAGE_ACL, None, e)
        })?;

        let src_dir = src_exe.parent().ok_or_else(|| {
            log::error!("[install] 无法定位源二进制目录: {}", src_exe.display());
            InstallOutcome::failure(install_err::STAGE_MISSING, None, "无法定位源二进制目录")
        })?;
        let mut candidate_dirs = vec![src_dir.to_path_buf(), src_dir.join("binaries")];
        if let Some(parent) = src_dir.parent() {
            candidate_dirs.push(parent.to_path_buf());
            candidate_dirs.push(parent.join("binaries"));
            candidate_dirs.push(parent.join("resources").join("binaries"));
        }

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
                    log::error!("[install] 缺少必需服务文件: {file_name}");
                    return Err(InstallOutcome::failure(
                        install_err::STAGE_MISSING,
                        None,
                        format!("缺少 {file_name}"),
                    ));
                }
                log::warn!("[install] 可选/伴随文件未在源目录发现: {file_name}");
                continue;
            };
            let dst_path = protected_dir.join(file_name);
            let same_file =
                match (std::fs::canonicalize(&src_path), std::fs::canonicalize(&dst_path)) {
                    (Ok(a), Ok(b)) => a == b,
                    _ => false,
                };
            if !same_file {
                std::fs::copy(&src_path, &dst_path).map_err(|e| {
                    log::error!(
                        "[install] 复制 {file_name} 失败 ({} -> {}): {e}",
                        src_path.display(),
                        dst_path.display()
                    );
                    InstallOutcome::failure(
                        install_err::STAGE_COPY,
                        e.raw_os_error().map(|v| v as u32),
                        format!("{file_name} ({e})"),
                    )
                })?;
                log::info!(
                    "[install] 已复制 {file_name} -> {}",
                    dst_path.display()
                );
            }
            apply_protected_sddl(&dst_path, SERVICE_DIR_SDDL).map_err(|e| {
                log::error!("[install] 加固 {file_name} ACL 失败: {e}");
                InstallOutcome::failure(install_err::STAGE_ACL, None, format!("{file_name}: {e}"))
            })?;
        }
        apply_protected_sddl(protected_dir, SERVICE_DIR_SDDL).map_err(|e| {
            log::error!("[install] 复固受保护目录 ACL 失败: {e}");
            InstallOutcome::failure(install_err::STAGE_ACL, None, e)
        })?;
        Ok(protected_dir.join("zeroproxy-service.exe"))
    }

    fn create_service_handle(
        scm: isize,
        name_w: &[u16],
        display_w: &[u16],
        bin_path_w: &[u16],
    ) -> Result<ScHandle, u32> {
        // 关键修复: lpLoadOrderGroup 为 NULL 且启动类型为 SERVICE_AUTO_START 时,
        // lpdwTagId 必须为 NULL (core::ptr::null_mut()), 传非空指针会必返 ERROR_INVALID_PARAMETER (87)。
        let raw = unsafe {
            CreateServiceW(
                scm,
                name_w.as_ptr(),
                display_w.as_ptr(),
                0x000F01FF,
                SERVICE_WIN32_OWN_PROCESS,
                SERVICE_AUTO_START,
                0x00000001,
                bin_path_w.as_ptr(),
                core::ptr::null(),
                core::ptr::null_mut(),
                core::ptr::null(),
                core::ptr::null(),
                core::ptr::null(),
            )
        };
        if raw == 0 {
            Err(unsafe { GetLastError() })
        } else {
            Ok(ScHandle(raw))
        }
    }

    fn install_inner(target_user_sid: Option<&str>) -> Result<InstallOutcome, InstallOutcome> {
        let src_exe = current_exe_path().map_err(|e| {
            log::error!("[install] 获取当前进程路径失败: {e}");
            InstallOutcome::failure(install_err::BINARY_MISSING, None, e)
        })?;
        let protected_dir = protected_service_dir();
        log::info!(
            "[install] 开始安装常驻服务: src_exe={} protected_dir={} target_sid={}",
            src_exe.display(),
            protected_dir.display(),
            target_user_sid.unwrap_or("(current)")
        );

        let scm_raw = unsafe {
            OpenSCManagerW(
                core::ptr::null(),
                core::ptr::null(),
                SC_MANAGER_CONNECT | SC_MANAGER_CREATE_SERVICE,
            )
        };
        if scm_raw == 0 {
            let err = unsafe { GetLastError() };
            log::error!("[install] OpenSCManagerW 失败 (err {err})");
            return Err(InstallOutcome::failure(
                install_err::SCM_OPEN,
                Some(err),
                "OpenSCManagerW",
            ));
        }
        let scm = ScHandle(scm_raw);
        let name_w = wide(SERVICE_NAME);

        // 若旧服务 (含存量 %LOCALAPPDATA% 注册) 正在运行, 先停服再覆盖受保护目录文件, 避免占用锁。
        let existing_raw = unsafe { OpenServiceW(scm.raw(), name_w.as_ptr(), 0x000F01FF) };
        if existing_raw != 0 {
            let existing = ScHandle(existing_raw);
            let old_bin = query_service_bin_path(existing.raw()).unwrap_or_default();
            log::info!("[install] 检测到已存在服务, 先停服再迁移: old_binPath={old_bin}");
            let mut status = ServiceStatus::default();
            unsafe { ControlService(existing.raw(), SERVICE_CONTROL_STOP, &mut status) };
            wait_service_stopped(existing.raw(), 8_000);
        }

        // P0-01: 复制二进制到 %ProgramFiles%\ZeroProxy\service\ 并设置严格 ACL
        let staged_exe = stage_protected_binaries(&src_exe, &protected_dir)?;
        let bin_path = format_service_bin_path(&staged_exe);
        let bin_path_w = wide(&bin_path);
        log::info!("[install] 目标服务 binPath={bin_path}");

        // P0-02: 为目标用户 SID 生成 32B 随机 RPC 密钥落盘 %ProgramData%\ZeroProxy\rpc-auth\<SID>.key
        let work_dir = service_work_dir();
        let sid_owned = target_user_sid
            .filter(|s| rpc::is_valid_sid(s))
            .map(str::to_string)
            .or_else(current_process_sid_string);
        if let Some(sid) = sid_owned.as_deref() {
            ensure_user_rpc_key(&work_dir, sid).map_err(|e| {
                log::error!("[install] ensure_user_rpc_key({sid}) 失败: {e}");
                InstallOutcome::failure(install_err::RPC_KEY, None, e)
            })?;
            log::info!("[install] 已写入并加固 RPC 鉴权密钥 (sid={sid})");
        }
        if let Some(admin_sid) = current_process_sid_string() {
            if sid_owned.as_deref() != Some(admin_sid.as_str()) {
                let _ = ensure_user_rpc_key(&work_dir, &admin_sid);
            }
        }

        let display_w = wide(SERVICE_DISPLAY_NAME);
        let mut desc_w = wide(SERVICE_DESCRIPTION);

        let mut create_res = create_service_handle(scm.raw(), &name_w, &display_w, &bin_path_w);
        if let Err(ERROR_SERVICE_MARKED_FOR_DELETE) = create_res {
            log::warn!("[install] CreateServiceW 返回 ERROR_SERVICE_MARKED_FOR_DELETE (1072), 等待 SCM 清理后重试");
            let _ = wait_service_deleted(scm.raw(), &name_w, 6_000);
            create_res = create_service_handle(scm.raw(), &name_w, &display_w, &bin_path_w);
        }

        let svc = match create_res {
            Ok(handle) => {
                log::info!("[install] CreateServiceW 成功注册新服务");
                handle
            }
            Err(ERROR_SERVICE_EXISTS) => {
                log::info!("[install] 服务已存在 (err 1073), 校验并更新现有服务配置");
                let open_raw = unsafe { OpenServiceW(scm.raw(), name_w.as_ptr(), 0x000F01FF) };
                if open_raw == 0 {
                    let err = unsafe { GetLastError() };
                    log::error!("[install] OpenServiceW 失败 (err {err})");
                    return Err(InstallOutcome::failure(
                        install_err::OPEN_SERVICE,
                        Some(err),
                        "OpenServiceW",
                    ));
                }
                let existing = ScHandle(open_raw);
                let before_bin = query_service_bin_path(existing.raw()).unwrap_or_default();
                log::info!("[install] 现有服务 binPath={before_bin}");
                let cfg_ok = unsafe {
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
                    ) != 0
                };
                let after_bin = query_service_bin_path(existing.raw()).ok();
                let verified = cfg_ok
                    && after_bin
                        .as_deref()
                        .is_some_and(|got| bin_paths_equivalent(got, &bin_path));
                if verified {
                    log::info!(
                        "[install] ChangeServiceConfigW 更新并校验 binPath 成功: {}",
                        after_bin.unwrap_or_default()
                    );
                    existing
                } else {
                    let cfg_err = unsafe { GetLastError() };
                    log::warn!(
                        "[install] 现有服务配置异常或 binPath 不匹配 (cfg_ok={cfg_ok}, err={cfg_err}, after_bin={after_bin:?}), 执行 DeleteService 自愈重建"
                    );
                    let mut status = ServiceStatus::default();
                    unsafe { ControlService(existing.raw(), SERVICE_CONTROL_STOP, &mut status) };
                    wait_service_stopped(existing.raw(), 6_000);
                    let del_ok = unsafe { DeleteService(existing.raw()) != 0 };
                    let del_err = unsafe { GetLastError() };
                    drop(existing);
                    if !del_ok && del_err != ERROR_SERVICE_MARKED_FOR_DELETE {
                        log::error!("[install] DeleteService 自愈失败 (err {del_err})");
                        return Err(InstallOutcome::failure(
                            install_err::CONFIG_SERVICE,
                            Some(del_err),
                            "删除损坏残留服务失败",
                        ));
                    }
                    let _ = wait_service_deleted(scm.raw(), &name_w, 6_000);
                    create_service_handle(scm.raw(), &name_w, &display_w, &bin_path_w).map_err(
                        |recreate_err| {
                            log::error!("[install] DeleteService 后重建服务失败 (err {recreate_err})");
                            InstallOutcome::failure(
                                install_err::CREATE_SERVICE,
                                Some(recreate_err),
                                "删除旧服务后重建 CreateServiceW 失败",
                            )
                        },
                    )?
                }
            }
            Err(err) => {
                log::error!("[install] CreateServiceW 失败 (err {err}, binPath={bin_path})");
                return Err(InstallOutcome::failure(
                    install_err::CREATE_SERVICE,
                    Some(err),
                    format!("CreateServiceW (binPath={bin_path})"),
                ));
            }
        };

        // 启动前再次强校验 SCM 中的实际 binPath 与落盘文件
        if !staged_exe.is_file() {
            log::error!(
                "[install] 启动前校验失败: staged_exe 不存在 ({})",
                staged_exe.display()
            );
            return Err(InstallOutcome::failure(
                install_err::STAGE_MISSING,
                None,
                format!("{} 不存在", staged_exe.display()),
            ));
        }
        match query_service_bin_path(svc.raw()) {
            Ok(actual_bin) if bin_paths_equivalent(&actual_bin, &bin_path) => {
                log::info!("[install] 启动前 binPath 校验通过: {actual_bin}");
            }
            Ok(actual_bin) => {
                log::error!(
                    "[install] 启动前 binPath 校验不匹配: actual={actual_bin} expected={bin_path}"
                );
                return Err(InstallOutcome::failure(
                    install_err::CONFIG_SERVICE,
                    None,
                    format!("服务路径校验不匹配 (actual={actual_bin})"),
                ));
            }
            Err(err) => {
                log::warn!("[install] 启动前 QueryServiceConfigW 失败 (err {err}), 继续尝试配置并启动");
            }
        }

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
            let err = unsafe { GetLastError() };
            log::error!("[install] ChangeServiceConfig2W(DESCRIPTION) 失败 (err {err})");
            return Err(InstallOutcome::failure(
                install_err::DESCRIPTION,
                Some(err),
                "ChangeServiceConfig2W(DESCRIPTION)",
            ));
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
        if !failure_actions_ok {
            log::warn!(
                "[install] ChangeServiceConfig2W(FAILURE_ACTIONS) 失败 (err {}), 继续启动服务",
                unsafe { GetLastError() }
            );
        }

        let started = unsafe { StartServiceW(svc.raw(), 0, core::ptr::null_mut()) };
        if started == 0 {
            let err = unsafe { GetLastError() };
            if err != ERROR_SERVICE_ALREADY_RUNNING {
                log::error!("[install] StartServiceW 失败 (err {err}, binPath={bin_path})");
                return Err(InstallOutcome::failure(
                    install_err::START_SERVICE,
                    Some(err),
                    "StartServiceW",
                ));
            }
            log::info!("[install] 服务已在运行中 (ERROR_SERVICE_ALREADY_RUNNING)");
        } else {
            log::info!("[install] StartServiceW 已提交启动请求，等待服务进入 RUNNING 状态");
        }

        // 强校验服务真正进入 RUNNING 且未立即崩溃退出 (避免 StartServiceW 成功但进程秒退导致"暂未响应")
        let running_pid = match wait_service_running(svc.raw(), 8_000) {
            Ok(pid) => {
                log::info!("[install] 常驻服务已确认进入 RUNNING 状态 (PID {pid})");
                pid
            }
            Err(reason) => {
                log::error!("[install] 常驻服务未能保持 RUNNING 状态: {reason}");
                return Err(InstallOutcome::failure(
                    install_err::START_SERVICE,
                    None,
                    reason,
                ));
            }
        };

        let detail = if failure_actions_ok {
            format!("binPath={bin_path} (PID {running_pid} / 受保护目录 / SYSTEM / 自动重启)")
        } else {
            format!("binPath={bin_path} (PID {running_pid} / 受保护目录 / SYSTEM)")
        };
        log::info!("[install] 常驻服务安装与启动全部完成: {detail}");
        println!("ZeroProxy 常驻服务已安装并启动 ({detail})。");
        Ok(InstallOutcome::success(detail))
    }

    pub fn install_current_with_options(
        target_user_sid: Option<&str>,
        result_file: Option<&Path>,
    ) -> Result<(), String> {
        if !is_admin() {
            let owned_rf = if result_file.is_none() {
                create_temp_result_file()
            } else {
                None
            };
            let rf = result_file.or(owned_rf.as_deref());
            let sid = target_user_sid
                .filter(|s| rpc::is_valid_sid(s))
                .map(str::to_string)
                .or_else(current_process_sid_string);
            let arg = build_elevated_install_args(sid.as_deref(), rf);
            let res = relaunch_elevated(&arg, rf);
            if let Some(tmp) = owned_rf.as_deref() {
                let _ = std::fs::remove_file(tmp);
            }
            return res;
        }

        match install_inner(target_user_sid) {
            Ok(outcome) => {
                if let Some(rf) = result_file {
                    if let Err(e) = write_install_outcome(rf, &outcome) {
                        log::warn!("[install] 写入成功结果文件失败: {e}");
                    }
                }
                Ok(())
            }
            Err(outcome) => {
                log::error!(
                    "[install] 安装中止: code={} win32_err={:?} detail={} msg={}",
                    outcome.code,
                    outcome.win32_err,
                    outcome.detail,
                    outcome.message
                );
                if let Some(rf) = result_file {
                    if let Err(e) = write_install_outcome(rf, &outcome) {
                        log::warn!("[install] 写入失败结果文件失败: {e}");
                    }
                }
                Err(outcome.message)
            }
        }
    }

    pub fn uninstall_current() -> Result<(), String> {
        if !is_admin() {
            relaunch_elevated("uninstall", None)?;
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

    fn service_state_label(state: u32) -> &'static str {
        match state {
            1 => "已停止",
            2 => "启动中",
            3 => "停止中",
            4 => "运行中",
            5 => "恢复中",
            6 => "暂停中",
            7 => "已暂停",
            _ => "未知状态",
        }
    }

    /// 等待服务进入 SERVICE_RUNNING，若服务秒退至 SERVICE_STOPPED 则立即返回退出码与日志诊断。
    fn wait_service_running(svc: isize, timeout_ms: u64) -> Result<u32, String> {
        let deadline = std::time::Instant::now() + std::time::Duration::from_millis(timeout_ms);
        let mut status = ServiceStatusProcess::default();
        let mut last_state = 0u32;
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
            if ok == 0 {
                return Err(format!("QueryServiceStatusEx 失败 (err {})", unsafe {
                    GetLastError()
                }));
            }
            last_state = status.dw_current_state;
            if status.dw_current_state == SERVICE_RUNNING {
                return Ok(status.dw_process_id);
            }
            if status.dw_current_state == SERVICE_STOPPED {
                return Err(format!(
                    "服务启动后立即退出 (win32_exit={} service_exit={})",
                    status.dw_win32_exit_code, status.dw_service_specific_exit_code
                ));
            }
            std::thread::sleep(std::time::Duration::from_millis(150));
        }
        Err(format!(
            "等待服务进入运行中超时（当前状态：{}）",
            service_state_label(last_state)
        ))
    }

    pub fn query_service_state_summary() -> Option<String> {
        let scm_raw =
            unsafe { OpenSCManagerW(core::ptr::null(), core::ptr::null(), SC_MANAGER_CONNECT) };
        if scm_raw == 0 {
            return Some(format!("无法访问 SCM (err {})", unsafe { GetLastError() }));
        }
        let scm = ScHandle(scm_raw);
        let name_w = wide(SERVICE_NAME);
        let svc_raw = unsafe { OpenServiceW(scm.raw(), name_w.as_ptr(), SERVICE_QUERY_STATUS) };
        if svc_raw == 0 {
            let err = unsafe { GetLastError() };
            return Some(if err == ERROR_SERVICE_DOES_NOT_EXIST {
                "服务未安装 (err 1060)".to_string()
            } else {
                format!("无法查询服务状态 (err {err})")
            });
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
            return Some(format!("查询状态失败 (err {})", unsafe { GetLastError() }));
        }
        let label = service_state_label(status.dw_current_state);
        if status.dw_current_state == SERVICE_RUNNING {
            Some(format!("{label} (PID {})", status.dw_process_id))
        } else if status.dw_current_state == SERVICE_STOPPED {
            Some(format!(
                "{label} (win32_exit={} service_exit={})",
                status.dw_win32_exit_code, status.dw_service_specific_exit_code
            ))
        } else {
            Some(label.to_string())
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
    /// 串行化睡眠挂起 stop 与唤醒 resume 线程, 防止 Modern Standby 秒唤醒时迟到的 suspend 线程误杀刚拉起的引擎。
    static POWER_OP_LOCK: Mutex<()> = Mutex::new(());

    fn report_status(state: u32, check_point: u32, wait_hint_ms: u32) {
        report_status_with_exit(state, check_point, wait_hint_ms, 0, 0);
    }

    fn report_status_with_exit(
        state: u32,
        check_point: u32,
        wait_hint_ms: u32,
        win32_exit_code: u32,
        service_specific_exit_code: u32,
    ) {
        let h = STATUS_HANDLE.load(Ordering::SeqCst);
        if h == 0 {
            return;
        }
        let controls = if state == SERVICE_START_PENDING || state == SERVICE_STOPPED {
            0
        } else {
            SERVICE_ACCEPT_STOP | SERVICE_ACCEPT_SHUTDOWN | SERVICE_ACCEPT_POWEREVENT
        };
        let status = ServiceStatus {
            dw_service_type: SERVICE_WIN32_OWN_PROCESS,
            dw_current_state: state,
            dw_controls_accepted: controls,
            dw_win32_exit_code: win32_exit_code,
            dw_service_specific_exit_code: service_specific_exit_code,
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
                        // P1-28: 挂起停止放到后台线程, 确保 SCM ctrl_handler 立即返回不阻塞;
                        // 持 POWER_OP_LOCK 保证不会被随后的秒唤醒 resume 竞态反超。
                        std::thread::spawn(move || {
                            let _g = POWER_OP_LOCK.lock().unwrap_or_else(|e| e.into_inner());
                            if !STOP_REQUESTED.load(Ordering::SeqCst) {
                                runner.stop();
                            }
                        });
                    }
                }
                ev if super::is_power_resume_event(ev) => {
                    report_status(SERVICE_RUNNING, 0, 0);
                    // P1-28: 含 PBT_APMRESUMEAUTOMATIC (18), 原子 swap(false) 防重复拉起,
                    // 并在后台线程持 POWER_OP_LOCK 恢复引擎 (绝不在 SCM ctrl_handler 内同步跑 sing-box check)
                    if super::consume_suspend_resume_flag(&WAS_RUNNING_BEFORE_SUSPEND) {
                        if let Some(runner) = runner {
                            std::thread::spawn(move || {
                                let _g = POWER_OP_LOCK.lock().unwrap_or_else(|e| e.into_inner());
                                if !STOP_REQUESTED.load(Ordering::SeqCst) {
                                    resume_engine(&runner);
                                }
                            });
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
        log::info!(
            "[service] 启动 SCM 服务调度 (pid={}, service={SERVICE_NAME})",
            std::process::id()
        );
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
            let msg = if err == ERROR_FAILED_SERVICE_CONTROLLER_CONNECT {
                "服务入口应由 SCM 启动 (zeroproxy-service.exe 不带子命令参数)。".to_string()
            } else {
                format!("SCM 调度失败 (err {err})")
            };
            log::error!("[service] StartServiceCtrlDispatcherW 失败: {msg}");
            return Err(msg);
        }
        log::info!("[service] StartServiceCtrlDispatcherW 正常退出");
        Ok(())
    }

    unsafe extern "system" fn service_entry(_argc: u32, _argv: *mut *mut u16) {
        log::info!("[service] service_entry 进入 (pid={})", std::process::id());
        // 使用进程私有匿名事件, 杜绝与旧进程或其它会话的命名事件碰撞
        let stop_event = unsafe { CreateEventW(core::ptr::null(), 1, 0, core::ptr::null()) };
        if stop_event == 0 || stop_event == INVALID_HANDLE {
            log::error!(
                "[service] CreateEventW 失败 (err {}) —— 停止信号退化为轮询",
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
            let err = unsafe { GetLastError() };
            log::error!("[service] RegisterServiceCtrlHandlerExW 失败 (err {err})");
            std::process::exit(1);
        }
        report_status(SERVICE_START_PENDING, 1, 5_000);

        let work_dir = service_work_dir();
        if let Err(e) = std::fs::create_dir_all(&work_dir) {
            log::warn!(
                "[service] 创建工作目录 {} 失败: {e}",
                work_dir.display()
            );
        }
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

        // 先等首条命名管道实例创建就绪后再上报 SERVICE_RUNNING, 消除启动后立即探测竞态并捕获管道初始化失败
        let (ready_tx, ready_rx) = std::sync::mpsc::sync_channel::<Result<(), String>>(1);
        let accept_state = Arc::clone(&state);
        std::thread::spawn(move || accept_loop(accept_state, ready_tx));

        match ready_rx.recv_timeout(std::time::Duration::from_secs(5)) {
            Ok(Ok(())) => {
                log::info!(
                    "[service] 命名管道 {} 已就绪，上报 SERVICE_RUNNING",
                    rpc::PIPE_NAME
                );
                report_status(SERVICE_RUNNING, 0, 0);
            }
            Ok(Err(err)) => {
                log::error!("[service] 命名管道初始化失败，服务中止启动: {err}");
                runner.stop();
                report_status_with_exit(SERVICE_STOPPED, 0, 0, 1066, 1);
                std::process::exit(1);
            }
            Err(_) => {
                log::error!("[service] 等待命名管道就绪超时 (5s)，服务中止启动");
                runner.stop();
                report_status_with_exit(SERVICE_STOPPED, 0, 0, 1066, 2);
                std::process::exit(1);
            }
        }

        if stop_event != 0 && stop_event != INVALID_HANDLE {
            let w = unsafe { WaitForSingleObject(stop_event, u32::MAX) };
            if w != 0 {
                log::warn!("[service] WaitForSingleObject 返回 {w} —— 继续清理退出");
            }
        } else {
            while !STOP_REQUESTED.load(Ordering::SeqCst) {
                std::thread::sleep(std::time::Duration::from_millis(200));
            }
        }

        log::info!("[service] 收到停止信号，正在停止内核并退出服务");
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
            // 拿锁后复查 dead: 防止 client_thread 退出期间刚好关闭句柄导致 Use-After-Close
            if slot.dead.load(Ordering::SeqCst) {
                continue;
            }
            // P0-04: Overlapped WriteFile, 与 client_thread 的 Overlapped ReadFile 并行无死锁
            if win_pipe::overlapped_write_all(slot.handle, frame).is_err()
                && !slot.dead.swap(true, Ordering::SeqCst)
            {
                log::warn!("conn#{} 管道广播写失败 —— 标记 dead", slot.conn_id);
            }
        }
    }

    fn accept_loop(state: Arc<ServiceState>, ready_tx: std::sync::mpsc::SyncSender<Result<(), String>>) {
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
            let err = unsafe { GetLastError() };
            let msg = format!("管道 SDDL 转换失败 (err {err})");
            log::error!("[service] {msg}");
            let _ = ready_tx.send(Err(msg));
            return;
        }
        let sa = SecurityAttributes {
            n_length: std::mem::size_of::<SecurityAttributes>() as u32,
            lp_security_descriptor: sd,
            b_inherit_handle: 0,
        };
        let pipe_name_w = wide(rpc::PIPE_NAME);
        let mut signaled_ready = false;

        loop {
            let pipe = unsafe {
                CreateNamedPipeW(
                    pipe_name_w.as_ptr(),
                    // P0-04: 启用 FILE_FLAG_OVERLAPPED, 支持并发读写无死锁
                    PIPE_ACCESS_DUPLEX | win_pipe::FILE_FLAG_OVERLAPPED,
                    PIPE_TYPE_BYTE | PIPE_WAIT,
                    8,
                    256 * 1024,
                    256 * 1024,
                    0,
                    &sa,
                )
            };
            if pipe == INVALID_HANDLE || pipe == 0 {
                let err = unsafe { GetLastError() };
                if !signaled_ready {
                    let msg = format!("CreateNamedPipeW({}) 首次建管失败 (err {err})", rpc::PIPE_NAME);
                    log::error!("[service] {msg}");
                    let _ = ready_tx.send(Err(msg));
                    return;
                }
                let n = PIPE_FAIL_SEQ.fetch_add(1, Ordering::SeqCst);
                if n % 10 == 0 {
                    log::warn!("[service] CreateNamedPipeW 失败 (err {err}) —— 500ms 后重试");
                }
                std::thread::sleep(std::time::Duration::from_millis(500));
                continue;
            }
            if !signaled_ready {
                signaled_ready = true;
                let _ = ready_tx.send(Ok(()));
            }
            // P0-04 + P1-21: Overlapped ConnectNamedPipe (正确接受 ERROR_PIPE_CONNECTED == 535)
            if let Err(err) = win_pipe::overlapped_connect_named_pipe(pipe) {
                if err != ERROR_BROKEN_PIPE {
                    log::warn!("[service] ConnectNamedPipe 失败 (err {err})");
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
            Ok(_) => {
                win_pipe::cancel_io_ex(pipe);
                unsafe {
                    DisconnectNamedPipe(pipe);
                    CloseHandle(pipe);
                }
                return;
            }
            Err(err) => {
                if err != ERROR_BROKEN_PIPE {
                    log::warn!("[service] conn#{conn_id} 首读失败 (err {err})");
                }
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
                log::warn!("[service] conn#{conn_id} 客户端模拟鉴权失败: {e}");
                win_pipe::cancel_io_ex(pipe);
                unsafe {
                    DisconnectNamedPipe(pipe);
                    CloseHandle(pipe);
                }
                return;
            }
        };
        // P0-02: 读取该 SID 专属的 32B 随机密钥构造 HMAC 令牌 (未授权用户直接拒连)
        let secret = match load_rpc_key_for_sid(&state.work_dir, &sid) {
            Ok(s) => s,
            Err(e) => {
                log::warn!("[service] conn#{conn_id} 拒绝未授权用户 (sid={sid}): {e}");
                win_pipe::cancel_io_ex(pipe);
                unsafe {
                    DisconnectNamedPipe(pipe);
                    CloseHandle(pipe);
                }
                return;
            }
        };
        let Ok(token) = rpc::token_from_secret(&secret) else {
            log::warn!("[service] conn#{conn_id} HMAC 令牌初始化失败 (sid={sid})");
            win_pipe::cancel_io_ex(pipe);
            unsafe {
                DisconnectNamedPipe(pipe);
                CloseHandle(pipe);
            }
            return;
        };
        log::info!("[service] conn#{conn_id} 客户端已连接并通过 SID 密钥加载 (sid={sid})");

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
        // 等所有在途 broadcast_all 写操作 (已被 cancel_io_ex 唤醒) 释放 write_lock 后再关句柄, 杜绝 Use-After-Close
        let _drain_writes = my_slot.write_lock.lock().unwrap_or_else(|e| e.into_inner());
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

        // 7) sing-box 1.14 面板真实生成形态: http_clients + route.default_http_client 放行
        let next_gen = json!({
            "log": {"level": "info"},
            "http_clients": [{"tag": "bootstrap-direct"}],
            "route": {"default_http_client": "bootstrap-direct", "rules": [],
                      "rule_set": [{"type": "remote", "tag": "ads",
                                    "url": "https://example.com/ads.srs"}]},
            "experimental": {"cache_file": {"enabled": true}},
        });
        let clean = sanitize_service_config(&serde_json::to_vec(&next_gen).unwrap(), work).unwrap();
        let clean: Value = serde_json::from_slice(&clean).unwrap();
        assert_eq!(clean["http_clients"], json!([{"tag": "bootstrap-direct"}]));
        assert_eq!(clean["route"]["default_http_client"], "bootstrap-direct");
        // http_clients 内嵌危险本地路径仍须拒绝
        let evil = json!({"http_clients": [{"tag": "x", "certificate_path": "C:\\\\Windows\\\\win.ini"}]});
        assert!(sanitize_service_config(&serde_json::to_vec(&evil).unwrap(), work).is_err());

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

    #[test]
    fn install_error_messages_cover_all_failure_codes_without_bare_exit_code() {
        let cases: &[(&str, Option<u32>, &str, &str)] = &[
            (install_err::SCM_OPEN, Some(5), "OpenSCManagerW", "服务控制管理器"),
            (install_err::STAGE_DIR, Some(5), "C:\\Program Files\\ZeroProxy\\service", "创建受保护服务目录"),
            (install_err::STAGE_MISSING, None, "缺少 sing-box.exe", "缺少必需的服务组件"),
            (install_err::STAGE_COPY, Some(32), "sing-box.exe", "复制服务组件"),
            (install_err::STAGE_ACL, None, "ACL", "安全权限"),
            (install_err::RPC_KEY, None, "rpc-auth", "RPC 鉴权密钥"),
            (install_err::CREATE_SERVICE, Some(87), "CreateServiceW", "注册常驻服务失败"),
            (install_err::OPEN_SERVICE, Some(5), "OpenServiceW", "已存在但无法打开"),
            (install_err::CONFIG_SERVICE, Some(1072), "ChangeServiceConfigW", "更新常驻服务配置"),
            (install_err::DESCRIPTION, Some(5), "ChangeServiceConfig2W", "写入常驻服务描述"),
            (install_err::START_SERVICE, Some(1053), "StartServiceW", "启动失败"),
            (install_err::UAC_CANCELLED, Some(1223), "", "已取消管理员授权"),
            (install_err::TIMEOUT, None, "", "超时"),
            (install_err::ELEVATE_LAUNCH, Some(1155), "ShellExecuteExW", "无法拉起管理员授权"),
            (install_err::BINARY_MISSING, None, "", "未找到常驻服务组件"),
        ];
        for (code, err, detail, expected_substr) in cases {
            let msg = format_install_error(code, *err, detail);
            assert!(
                msg.contains(expected_substr),
                "code={code} msg={msg} 应包含 {expected_substr}"
            );
            if let Some(e) = err {
                if !matches!(*code, install_err::UAC_CANCELLED | install_err::BINARY_MISSING | install_err::TIMEOUT) {
                    assert!(msg.contains(&format!("err {e}")), "code={code} 应含 Win32 err {e}: {msg}");
                }
            }
            assert!(
                !msg.contains("退出码 1"),
                "code={code} 不得退化为裸退出码 1: {msg}"
            );
        }
    }

    #[test]
    fn elevated_result_file_roundtrip_and_failure_resolution_priority() {
        let dir = tempfile::tempdir().unwrap();
        let rf = dir.path().join("install-result.json");
        let log_file = dir.path().join("service.log");

        // 1) 提权结果文件存在时优先返回精确中文原因 (含 Win32 err 码)
        let outcome = InstallOutcome::failure(
            install_err::CREATE_SERVICE,
            Some(87),
            "CreateServiceW",
        );
        write_install_outcome(&rf, &outcome).unwrap();
        let loaded = read_install_outcome(&rf).unwrap();
        assert_eq!(loaded, outcome);

        append_log_line(&log_file, "ERROR", "[install] 旧日志行").unwrap();
        let resolved = resolve_elevated_failure(1, Some(&rf), Some(&log_file));
        assert!(resolved.contains("注册常驻服务失败 (err 87)"), "{resolved}");
        assert!(resolved.contains("CreateServiceW"), "{resolved}");

        // 2) 结果文件为空时回退提取 service.log 最近一条 [ERROR]
        std::fs::write(&rf, "").unwrap();
        append_log_line(&log_file, "INFO", "[install] 开始安装").unwrap();
        append_log_line(&log_file, "ERROR", "[install] StartServiceW 失败 (err 1053)").unwrap();
        let fallback_log = resolve_elevated_failure(1, Some(&rf), Some(&log_file));
        assert!(fallback_log.contains("StartServiceW 失败 (err 1053)"), "{fallback_log}");
        assert!(fallback_log.contains("service.log"), "{fallback_log}");

        // 3) 两者皆空时仍返回带 service.log 路径指引的结构化文案, 绝不报裸 "退出码 1"
        let missing_rf = dir.path().join("missing.json");
        let missing_log = dir.path().join("missing.log");
        let fallback_default = resolve_elevated_failure(1, Some(&missing_rf), Some(&missing_log));
        assert!(fallback_default.contains("C:\\ProgramData\\ZeroProxy\\service.log"), "{fallback_default}");
        assert!(!fallback_default.contains("退出码 1"), "{fallback_default}");
    }

    #[test]
    fn install_cli_args_and_elevated_quoting_handle_spaces_in_paths() {
        let sid = "S-1-5-21-1000-2000-3000-1001";
        let rf = PathBuf::from(r"C:\Users\Eric Lin\AppData\Local\Temp\zp install.json");
        let cmdline = build_elevated_install_args(Some(sid), Some(&rf));
        assert_eq!(
            cmdline,
            format!("install --user-sid {sid} --result-file \"{}\"", rf.display())
        );

        let argv = vec![
            "zeroproxy-service.exe".to_string(),
            "install".to_string(),
            "--user-sid".to_string(),
            sid.to_string(),
            "--result-file".to_string(),
            rf.to_string_lossy().into_owned(),
        ];
        let (parsed_sid, parsed_rf) = parse_install_cli_args(&argv);
        assert_eq!(parsed_sid.as_deref(), Some(sid));
        assert_eq!(parsed_rf.as_deref(), Some(rf.as_path()));
    }

    #[test]
    fn service_bin_path_formatting_equivalence_and_log_dir_resolution() {
        let raw = Path::new(r"\\?\C:\Program Files\ZeroProxy\service\zeroproxy-service.exe");
        let formatted = format_service_bin_path(raw);
        assert_eq!(
            formatted,
            r#""C:\Program Files\ZeroProxy\service\zeroproxy-service.exe""#
        );
        assert!(bin_paths_equivalent(
            r#""c:/program files/zeroproxy/service/zeroproxy-service.exe""#,
            &formatted
        ));
        assert!(!bin_paths_equivalent(
            r#""C:\Users\Eric\AppData\Local\ZeroProxy\zeroproxy-service.exe""#,
            &formatted
        ));

        let dir = tempfile::tempdir().unwrap();
        let svc_dir = dir.path().join("ProgramDataZeroProxy");
        let fallback_dir = dir.path().join("AppLocal");
        std::fs::create_dir_all(&fallback_dir).unwrap();
        let picked = resolve_log_dir(&svc_dir, &fallback_dir);
        assert_eq!(picked, svc_dir);
        assert!(svc_dir.is_dir());

        // append_log_line 写入日志并可被 last_error_line_from_log 检索
        let log_path = svc_dir.join("service.log");
        append_log_line(&log_path, "INFO", "[install] stage ok").unwrap();
        append_log_line(&log_path, "ERROR", "[install] CreateServiceW 失败 (err 87)").unwrap();
        assert_eq!(
            last_error_line_from_log(&log_path).as_deref(),
            Some("[install] CreateServiceW 失败 (err 87)")
        );
    }

    #[test]
    fn unresponsive_diagnostic_surfaces_scm_probe_and_log_reasons() {
        let diag = format_unresponsive_diagnostic(
            Some("服务管道不可达 (err 2，服务尚未建立管道或未运行)"),
            Some("已停止 (win32_exit=1066 service_exit=1)"),
            Some("[service] CreateNamedPipeW 首次建管失败 (err 5)"),
        );
        assert!(diag.contains("已停止 (win32_exit=1066 service_exit=1)"), "{diag}");
        assert!(diag.contains("err 2"), "{diag}");
        assert!(diag.contains("CreateNamedPipeW"), "{diag}");
        assert!(diag.contains("service.log"), "{diag}");

        // 缺少密钥文件时 load_rpc_key_for_sid 必须保留真实文件缺失原因
        let work = tempfile::tempdir().unwrap();
        let err = load_rpc_key_for_sid(work.path(), "S-1-5-21-1000-2000-3000-1001").unwrap_err();
        assert!(err.contains("未找到 RPC 鉴权密钥文件"), "{err}");
    }
}
