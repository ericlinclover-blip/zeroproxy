//! service_host —— zeroproxy-service.exe 的实现体 (Windows 服务 + 命名管道服务端)。
//!
//! 职责:
//! - `install_current`    —— 自举注册服务 (SYSTEM / 自动启动 / 失败自动重启),
//!                           非管理员时 ShellExecute runas 自提权 (一次 UAC);
//! - `uninstall_current`  —— 停服 + 删服 (同样自提权);
//! - `print_status`       —— 查询服务状态 (调试/脚本用);
//! - `run_service_main`   —— SCM 调度入口: 注册控制处理器 → 起管道服务端 →
//!                           引擎退出回调向所有客户端推 engine_exited 事件。
//!
//! 管道鉴权: DACL 只放行 Authenticated Users (读写) + SYSTEM/Administrators (全控);
//! 每客户端连接经管道模拟取 SID → 派生每用户令牌 (见 rpc.rs) → 逐帧验签。
//!
//! 非 Windows 平台: 全部桩实现 —— 本文件在 macOS 上只编译桩, 真逻辑由
//! `cargo check --target x86_64-pc-windows-msvc` 编译期验证 (与 W1 同纪律)。

use std::path::{Path, PathBuf};

/// 服务侧配置体上限 (4 MiB), 防止恶意大包耗尽 SYSTEM 服务内存。
pub const MAX_SERVICE_CONFIG_BYTES: usize = 4 * 1024 * 1024;

/// 纵深防御 (SYSTEM 权限最小化):
/// 校验并清洗客户端发来的 sing-box JSON 配置:
/// 1. 必须是合法 JSON Object 且 <= 4 MiB;
/// 2. 强制将 `experimental.cache_file.path` 钳死在服务工作目录的 `singbox-cache.db`,
///    杜绝低权限用户借 SYSTEM 写任意系统路径;
/// 3. 若声明了 `experimental.clash_api.external_controller`, 仅允许 `127.0.0.1:` 回环地址。
pub fn sanitize_service_config(raw: &[u8], work_dir: &Path) -> Result<Vec<u8>, String> {
    if raw.is_empty() || raw.len() > MAX_SERVICE_CONFIG_BYTES {
        return Err("配置体大小超出安全限制".to_string());
    }
    let mut doc: serde_json::Value =
        serde_json::from_slice(raw).map_err(|e| format!("配置不是有效 JSON: {e}"))?;
    let Some(root) = doc.as_object_mut() else {
        return Err("配置顶层必须是 JSON 对象".to_string());
    };
    if let Some(exp) = root.get_mut("experimental").and_then(serde_json::Value::as_object_mut) {
        if let Some(cache) = exp
            .get_mut("cache_file")
            .and_then(serde_json::Value::as_object_mut)
        {
            let safe_db = work_dir.join("singbox-cache.db");
            cache.insert(
                "path".to_string(),
                serde_json::Value::String(safe_db.to_string_lossy().into_owned()),
            );
        }
        if let Some(clash) = exp
            .get("clash_api")
            .and_then(serde_json::Value::as_object)
        {
            if let Some(ctrl) = clash.get("external_controller").and_then(serde_json::Value::as_str) {
                if !ctrl.starts_with("127.0.0.1:") {
                    return Err(format!("安全策略拒绝非回环控制端口: {ctrl}"));
                }
            }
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

/// 审查 NIT-4: status 查询「未安装」的判别串 —— 常量化防调用方拼写漂移
/// (原为魔法字符串, 拼错会静默落入普通错误分支)。
pub const NOT_INSTALLED: &str = "not-installed";

// ─────────────────────────────────────────────── 公共入口 (跨平台签名)

/// 安装并启动服务。非管理员 → 自提权重跑 `install` (一次 UAC, 用户拒绝则如实报错)。
pub fn install_current() -> Result<(), String> {
    #[cfg(windows)]
    {
        windows::install_current()
    }
    #[cfg(not(windows))]
    {
        Err("常驻服务仅 Windows 支持。".to_string())
    }
}

/// 停止并删除服务。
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

/// 打印服务状态。返回 Ok = 已安装, Err(NotInstalled) 形态由调用方处理 ——
/// 这里用 Result<(), String> 足够 (bin 入口据返回值定 exit code)。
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

/// SCM 服务主入口 (zeroproxy-service.exe 无参/`service` 参数时进入)。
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

/// 服务侧工作目录 (%PROGRAMDATA%\ZeroProxy —— SYSTEM 可写, 客户端配置/缓存/日志落这里)。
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

/// 当前进程用户的 SID 字符串 (客户端派生令牌用)。非 Windows → None。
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

/// 机器 GUID (HKLM\SOFTWARE\Microsoft\Cryptography\MachineGuid) —— 令牌派生的 key。
pub fn machine_guid() -> Option<String> {
    #[cfg(windows)]
    {
        windows::read_machine_guid()
    }
    #[cfg(not(windows))]
    {
        None
    }
}

// ─────────────────────────────────────────────── Windows 实现

#[cfg(windows)]
mod windows {
    use super::{
        service_work_dir, SERVICE_DESCRIPTION, SERVICE_DISPLAY_NAME, SERVICE_NAME, NOT_INSTALLED,
    };
    use crate::services::engine_runner::EngineRunner;
    use std::path::PathBuf;
    use crate::services::engine_runner::locate_service_binary;
    use crate::services::rpc::{self, HmacSha256Alias};
    use core::ffi::c_void;
    use serde_json::{json, Value};
    use std::sync::atomic::{AtomicBool, AtomicIsize, AtomicU64, Ordering};
    use std::sync::{Arc, Mutex};

    // ── 常量 ────────────────────────────────────────────────────────
    const SC_MANAGER_CONNECT: u32 = 0x0001;
    const SC_MANAGER_CREATE_SERVICE: u32 = 0x0002;
    const SERVICE_QUERY_STATUS: u32 = 0x0004;
    const SERVICE_STOP: u32 = 0x0020;
    const SERVICE_STOPPED: u32 = 0x00000001;
    const SERVICE_START_PENDING: u32 = 0x00000002;
    const SERVICE_STOP_PENDING: u32 = 0x00000003;
    const SERVICE_RUNNING: u32 = 0x00000004;
    const SERVICE_CONTROL_STOP: u32 = 0x00000001;
    // 终审 MAJ: 四常量曾抄错 (SHUTDOWN 误 4=INTERROGATE, POWEREVENT 误 14=
    // SESSIONCHANGE, ACCEPT_SHUTDOWN 误 0x10=NETBINDCHANGE, ACCEPT_POWEREVENT
    // 误 0x200)。权威值取自 windows-sys (Win32 元数据生成): 5 / 13 / 4 / 64。
    // 锁值测试见 service_control_constants_locked_to_verified_values。
    const SERVICE_CONTROL_SHUTDOWN: u32 = 0x00000005;
    const SERVICE_CONTROL_POWEREVENT: u32 = 0x0000000D;
    const SERVICE_ACCEPT_STOP: u32 = 0x00000001;
    const SERVICE_ACCEPT_SHUTDOWN: u32 = 0x00000004;
    const SERVICE_ACCEPT_POWEREVENT: u32 = 0x00000040;
    // 电源广播通知 (winnt.h pbt.h, ReactOS sdk/include/psdk/pbt.h 核对):
    // 挂起类 4/5, 恢复类 6/7/8
    const PBT_APMSUSPEND: u32 = 4;
    const PBT_APMSTANDBY: u32 = 5;
    const PBT_APMRESUMECRITICAL: u32 = 6;
    const PBT_APMRESUMESUSPEND: u32 = 7;
    const PBT_APMRESUMESTANDBY: u32 = 8;
    const SERVICE_WIN32_OWN_PROCESS: u32 = 0x00000010;
    const SERVICE_AUTO_START: u32 = 0x00000002;
    const SERVICE_CONFIG_DESCRIPTION: u32 = 0x00000001;
    const SERVICE_CONFIG_FAILURE_ACTIONS: u32 = 0x00000002;
    const SC_ACTION_RESTART: u32 = 0x00000001;
    const ERROR_SUCCESS: u32 = 0;
    const ERROR_SERVICE_DOES_NOT_EXIST: u32 = 0x00000424; // 1060
    const ERROR_SERVICE_EXISTS: u32 = 0x00000431; // 1073
    const ERROR_SERVICE_ALREADY_RUNNING: u32 = 0x00000420; // 1056
    const ERROR_FAILED_SERVICE_CONTROLLER_CONNECT: u32 = 0x00000427; // 1063
    const ERROR_BROKEN_PIPE: u32 = 0x0000006D; // 109
    const PIPE_ACCESS_DUPLEX: u32 = 0x00000003;
    const PIPE_TYPE_BYTE: u32 = 0x00000000;
    const PIPE_WAIT: u32 = 0x00000000;
    const TOKEN_QUERY: u32 = 0x0008;
    const TOKEN_USER: u32 = 1;
    const RRF_RT_REG_SZ: u32 = 0x00000002;
    const INVALID_HANDLE: isize = -1;

    /// 终审 MAJ 回归: 控制码/接受位锁死经 windows-sys (Win32 元数据生成) 与
    /// ReactOS 头文件复核的字面量值, 防再抄错。注意: 本测试只锁字面量,
    /// 并非编译期联动 windows-sys (项目全手写 FFI, 无该依赖) —— 值若被改动,
    /// 此处先红。仅在 Windows 上编译运行 (cfg(windows) 模块) —— CI
    /// windows-latest 的 cargo test 覆盖。
    #[cfg(test)]
    #[test]
    fn service_control_constants_locked_to_verified_values() {
        assert_eq!(SERVICE_CONTROL_STOP, 1);
        assert_eq!(SERVICE_CONTROL_SHUTDOWN, 5); // 不是 4 (INTERROGATE)
        assert_eq!(SERVICE_CONTROL_POWEREVENT, 13); // 不是 14 (SESSIONCHANGE)
        assert_eq!(SERVICE_ACCEPT_STOP, 1);
        assert_eq!(SERVICE_ACCEPT_SHUTDOWN, 4); // 不是 0x10 (NETBINDCHANGE)
        assert_eq!(SERVICE_ACCEPT_POWEREVENT, 64); // 不是 0x200
        // 电源广播通知 (pbt.h, ReactOS 核对)
        assert_eq!(PBT_APMSUSPEND, 4);
        assert_eq!(PBT_APMSTANDBY, 5);
        assert_eq!(PBT_APMRESUMECRITICAL, 6);
        assert_eq!(PBT_APMRESUMESUSPEND, 7);
        assert_eq!(PBT_APMRESUMESTANDBY, 8);
    }
    /// SDDL: SYSTEM 全控 + Administrators 全控 + Authenticated Users 读写。
    /// GRGW = GENERIC_READ|GENERIC_WRITE (含 SYNCHRONIZE/READ_CONTROL 的展开位)。
    const PIPE_SDDL: &str = "D:P(A;;GA;;;SY)(A;;GA;;;BA)(A;;GRGW;;;AU)";

    // ── FFI ─────────────────────────────────────────────────────────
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

    /// RAII 封装 SC_HANDLE —— 统一调用 advapi32::CloseServiceHandle 释放,
    /// 彻底修复误用 CloseHandle 与早退路径句柄泄漏。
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
        fn OpenServiceW(h_scm: isize, lp_service_name: *const u16, dw_desired_access: u32)
            -> isize;
        fn DeleteService(h_service: isize) -> i32;
        fn StartServiceW(h_service: isize, dw_num_service_args: u32, lp_service_arg_vectors: *mut *mut u16) -> i32;
        fn ControlService(h_service: isize, dw_control: u32, lp_service_status: *mut ServiceStatus) -> i32;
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
        fn StartServiceCtrlDispatcherW(lp_service_table: *const ServiceTableEntryW) -> i32;
        fn RegisterServiceCtrlHandlerExW(
            lp_service_name: *const u16,
            lp_handler_proc: HandlerExFn,
            lp_context: *mut c_void,
        ) -> isize;
        fn SetServiceStatus(h_service_status: isize, lp_service_status: *const ServiceStatus) -> i32;
        fn RegGetValueW(
            h_key: *const c_void,
            lp_sub_key: *const u16,
            lp_value: *const u16,
            dw_flags: u32,
            pdw_type: *mut u32,
            pv_data: *mut u16,
            cb_data: *mut u32,
        ) -> i32;
        fn ImpersonateNamedPipeClient(h_named_pipe: isize) -> i32;
        fn RevertToSelf() -> i32;
        fn OpenThreadToken(
            thread_handle: isize,
            desired_access: u32,
            open_as_self: i32,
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
        fn ConnectNamedPipe(h_named_pipe: isize, lp_overlapped: *mut c_void) -> i32;
        fn DisconnectNamedPipe(h_named_pipe: isize) -> i32;
        fn ReadFile(
            h_file: isize,
            lp_buffer: *mut u8,
            n_number_of_bytes_to_read: u32,
            lp_number_of_bytes_read: *mut u32,
            lp_overlapped: *mut c_void,
        ) -> i32;
        fn WriteFile(
            h_file: isize,
            lp_buffer: *const u8,
            n_number_of_bytes_to_write: u32,
            lp_number_of_bytes_written: *mut u32,
            lp_overlapped: *mut c_void,
        ) -> i32;
        fn CloseHandle(h_object: isize) -> i32;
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
        fn LocalFree(h_mem: *mut c_void) -> *mut c_void;
    }

    #[link(name = "shell32")]
    unsafe extern "system" {
        fn IsUserAnAdmin() -> i32;
        fn ShellExecuteW(
            hwnd: isize,
            lp_operation: *const u16,
            lp_file: *const u16,
            lp_parameters: *const u16,
            lp_directory: *const u16,
            n_show_cmd: i32,
        ) -> isize;
    }

    const HKEY_LOCAL_MACHINE: *const c_void = 0x80000002usize as *const c_void;

    fn wide(s: &str) -> Vec<u16> {
        s.encode_utf16().chain(std::iter::once(0)).collect()
    }

    fn current_exe_path() -> Result<PathBuf, String> {
        let mut buf = vec![0u16; 32768];
        let len = unsafe { GetModuleFileNameW(0, buf.as_mut_ptr(), buf.len() as u32) };
        if len == 0 || len as usize >= buf.len() {
            return Err(format!("GetModuleFileNameW 失败 (err {})", unsafe { GetLastError() }));
        }
        let s = String::from_utf16_lossy(&buf[..len as usize]);
        Ok(PathBuf::from(s))
    }

    pub fn read_machine_guid() -> Option<String> {
        let mut buf = vec![0u16; 128];
        let mut data_type = 0u32;
        let mut len = (buf.len() * 2) as u32;
        let sub = wide(r"SOFTWARE\Microsoft\Cryptography");
        let val = wide("MachineGuid");
        let ok = unsafe {
            RegGetValueW(
                HKEY_LOCAL_MACHINE,
                sub.as_ptr(),
                val.as_ptr(),
                RRF_RT_REG_SZ,
                &mut data_type,
                buf.as_mut_ptr(),
                &mut len,
            )
        };
        if ok != ERROR_SUCCESS as i32 {
            return None;
        }
        let raw = String::from_utf16_lossy(&buf[..(len as usize) / 2]);
        let s = raw.trim_end_matches('\0').trim().to_string();
        if s.is_empty() {
            None
        } else {
            Some(s)
        }
    }

    pub fn current_process_sid_string() -> Option<String> {
        unsafe {
            // 当前进程令牌 (客户端侧: 不需要管道模拟)
            let mut token: isize = 0;
            // OpenProcessToken(GetCurrentProcess(), ...) —— GetCurrentProcess 返回 -1 伪句柄
            if open_current_process_token(&mut token) == 0 {
                return None;
            }
            let sid = token_user_sid_string(token);
            // 审查 NIT-3: 进程令牌句柄用 CloseHandle (LocalFree 语义是释放堆分配)
            CloseHandle(token);
            sid
        }
    }

    #[link(name = "kernel32")]
    unsafe extern "system" {
        fn GetCurrentProcess() -> isize;
    }

    #[link(name = "advapi32")]
    unsafe extern "system" {
        fn OpenProcessToken(
            process_handle: isize,
            desired_access: u32,
            token_handle: *mut isize,
        ) -> i32;
    }

    unsafe fn open_current_process_token(out: *mut isize) -> i32 {
        OpenProcessToken(GetCurrentProcess(), TOKEN_QUERY, out)
    }

    /// 从令牌句柄取 TokenUser → SID 字符串。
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

    // ── install / uninstall / status ────────────────────────────────

    fn is_admin() -> bool {
        unsafe { IsUserAnAdmin() != 0 }
    }

    /// 非管理员 → runas 自提权重跑自己 (参数透传)。返回是否已交棒。
    fn relaunch_elevated(arg: &str) -> Result<(), String> {
        let exe = current_exe_path()?;
        let exe_w = wide(&exe.to_string_lossy());
        let arg_w = wide(arg);
        let ret = unsafe {
            ShellExecuteW(
                0,
                wide("runas").as_ptr(),
                exe_w.as_ptr(),
                arg_w.as_ptr(),
                core::ptr::null(),
                1, // SW_SHOWNORMAL
            )
        };
        if ret <= 32 {
            return Err(format!(
                "提权启动失败 (ShellExecute 返回 {ret}) —— 请以管理员身份重试。"
            ));
        }
        println!("已请求管理员授权 (UAC) —— 请在弹窗中点击「是」完成服务安装。");
        Ok(())
    }

    pub fn install_current() -> Result<(), String> {
        if !is_admin() {
            relaunch_elevated("install")?;
            return Ok(());
        }
        let exe = current_exe_path()?;
        let bin_path = format!("\"{}\"", exe.to_string_lossy());
        let bin_path_w = wide(&bin_path);

        let scm_raw = unsafe { OpenSCManagerW(core::ptr::null(), core::ptr::null(), SC_MANAGER_CREATE_SERVICE) };
        if scm_raw == 0 {
            return Err(format!("打开服务控制管理器失败 (err {})", unsafe { GetLastError() }));
        }
        let scm = ScHandle(scm_raw);

        let name_w = wide(SERVICE_NAME);
        let display_w = wide(SERVICE_DISPLAY_NAME);
        let mut desc_w = wide(SERVICE_DESCRIPTION);
        let mut tag_id = 0u32;
        let svc_raw = unsafe {
            CreateServiceW(
                scm.raw(),
                name_w.as_ptr(),
                display_w.as_ptr(),
                0x000F01FF, // SERVICE_ALL_ACCESS
                SERVICE_WIN32_OWN_PROCESS,
                SERVICE_AUTO_START,
                0x00000001, // SERVICE_ERROR_NORMAL
                bin_path_w.as_ptr(),
                core::ptr::null(),
                &mut tag_id,
                core::ptr::null(),
                core::ptr::null(), // LocalSystem
                core::ptr::null(),
            )
        };

        let svc = if svc_raw == 0 {
            let err = unsafe { GetLastError() };
            if err != ERROR_SERVICE_EXISTS {
                return Err(format!("创建服务失败 (err {err})"));
            }
            // 已存在 (升级重装): 打开 → 更新 binPath 与显示名 → 停旧起新加载新二进制
            let existing_raw = unsafe { OpenServiceW(scm.raw(), name_w.as_ptr(), 0x000F01FF) };
            if existing_raw == 0 {
                return Err(format!("服务已存在但打开失败 (err {})", unsafe { GetLastError() }));
            }
            let existing = ScHandle(existing_raw);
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
                return Err(format!(
                    "更新服务配置失败 (err {err})",
                    err = unsafe { GetLastError() }
                ));
            }
            // 停旧起新 (尽力而为: 没在跑就跳过停止)
            let mut status = ServiceStatus::default();
            unsafe { ControlService(existing.raw(), SERVICE_CONTROL_STOP, &mut status) };
            wait_service_stopped(existing.raw(), 8_000);
            existing
        } else {
            ScHandle(svc_raw)
        };

        // 服务描述通过 ChangeServiceConfig2W(SERVICE_CONFIG_DESCRIPTION) 写入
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
            return Err(format!(
                "写入服务描述失败 (err {})",
                unsafe { GetLastError() }
            ));
        }

        // 失败动作: 意外退出 5s 后自动重启 (60s 内累计 3 次则重置计数)
        let action = ScAction { action_type: SC_ACTION_RESTART, delay: 5_000 };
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
            println!(
                "警告: 失败自动重启动作设置失败 (err {}) —— 服务崩溃后不会自动重启。",
                unsafe { GetLastError() }
            );
        }

        let started = unsafe { StartServiceW(svc.raw(), 0, core::ptr::null_mut()) };
        if started == 0 {
            let err = unsafe { GetLastError() };
            if err != ERROR_SERVICE_ALREADY_RUNNING {
                return Err(format!("服务启动失败 (err {err})"));
            }
        }
        if failure_actions_ok {
            println!("ZeroProxy 常驻服务已安装并启动 (SYSTEM / 自动启动 / 失败自动重启)。");
        } else {
            println!("ZeroProxy 常驻服务已安装并启动 (SYSTEM / 自动启动; 失败自动重启未设置, 见上方警告)。");
        }
        Ok(())
    }

    pub fn uninstall_current() -> Result<(), String> {
        if !is_admin() {
            relaunch_elevated("uninstall")?;
            return Ok(());
        }
        let scm_raw = unsafe { OpenSCManagerW(core::ptr::null(), core::ptr::null(), SC_MANAGER_CONNECT) };
        if scm_raw == 0 {
            return Err(format!("打开服务控制管理器失败 (err {})", unsafe { GetLastError() }));
        }
        let scm = ScHandle(scm_raw);
        let name_w = wide(SERVICE_NAME);
        let svc_raw = unsafe {
            OpenServiceW(
                scm.raw(),
                name_w.as_ptr(),
                SERVICE_QUERY_STATUS | SERVICE_STOP | 0x00010000 /* DELETE */,
            )
        };
        if svc_raw == 0 {
            let err = unsafe { GetLastError() };
            return if err == ERROR_SERVICE_DOES_NOT_EXIST {
                println!("服务未安装, 无需卸载。");
                Ok(())
            } else {
                Err(format!("打开服务失败 (err {err})"))
            };
        }
        let svc = ScHandle(svc_raw);
        // 停止 (若在跑): START_PENDING/RUNNING/PAUSE_PENDING/PAUSED 都先发停止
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
        println!("ZeroProxy 常驻服务已停止并删除。");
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
        let scm_raw = unsafe { OpenSCManagerW(core::ptr::null(), core::ptr::null(), SC_MANAGER_CONNECT) };
        if scm_raw == 0 {
            return Err(format!("打开服务控制管理器失败 (err {})", unsafe { GetLastError() }));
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
                0, // SC_STATUS_PROCESS_INFO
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
    /// 停止请求标志 —— CreateEventW 失败时的兜底 (service_entry 轮询它)。
    static STOP_REQUESTED: AtomicBool = AtomicBool::new(false);
    /// CreateNamedPipeW 连续失败计数 (节流日志用)。
    static PIPE_FAIL_SEQ: AtomicU64 = AtomicU64::new(0);
    /// 引擎运行器 —— ctrl_handler 的 POWEREVENT 分支要起停引擎
    /// (审查 MIN-A: 挂起停引擎释放 TUN, 唤醒从持久化配置重启)。
    static RUNNER_REG: Mutex<Option<Arc<EngineRunner>>> = Mutex::new(None);
    /// 挂起前引擎是否在跑 —— 唤醒时只在跑过的情况下重启,
    /// 防止用户已主动断开后唤醒误启引擎。
    static WAS_RUNNING_BEFORE_SUSPEND: AtomicBool = AtomicBool::new(false);

    fn report_status(state: u32, check_point: u32, wait_hint_ms: u32) {
        let h = STATUS_HANDLE.load(Ordering::SeqCst);
        if h == 0 {
            return;
        }
        let status = ServiceStatus {
            dw_service_type: SERVICE_WIN32_OWN_PROCESS,
            dw_current_state: state,
            dw_controls_accepted: SERVICE_ACCEPT_STOP | SERVICE_ACCEPT_SHUTDOWN | SERVICE_ACCEPT_POWEREVENT,
            dw_win32_exit_code: 0,
            dw_service_specific_exit_code: 0,
            dw_check_point: check_point,
            dw_wait_hint: wait_hint_ms,
        };
        unsafe { SetServiceStatus(h, &status) };
    }

    unsafe extern "system" fn ctrl_handler(
        control: u32,
        event_type: u32,
        _event_data: *mut c_void,
        _context: *mut c_void,
    ) -> u32 {
        // 审查 MIN-A: POWEREVENT 不走主线程退出路径 —— 否则合盖/Modern Standby
        // 时服务优雅退出 (exit 0 非 failure, 失败动作不触发), 唤醒后进程已不在:
        // 睡眠即死、唤醒不复生, TUN 失去免 UAC 收益。正确语义: 挂起停引擎
        // (释放 TUN 设备), 唤醒从持久化配置重启, 服务进程全程存活。
        if control == SERVICE_CONTROL_POWEREVENT {
            let runner = RUNNER_REG
                .lock()
                .unwrap_or_else(|e| e.into_inner())
                .clone();
            match event_type {
                PBT_APMSUSPEND | PBT_APMSTANDBY => {
                    if let Some(runner) = runner {
                        WAS_RUNNING_BEFORE_SUSPEND.store(runner.is_running(), Ordering::SeqCst);
                        // handler 内有界停止 (~1.3s) —— 阻塞 SCM 分发线程可接受;
                        // runner.stop 置 intentional_stop, 不会向客户端误推 engine_exited。
                        runner.stop();
                    }
                }
                PBT_APMRESUMECRITICAL | PBT_APMRESUMESUSPEND | PBT_APMRESUMESTANDBY => {
                    report_status(SERVICE_RUNNING, 0, 0);
                    if WAS_RUNNING_BEFORE_SUSPEND.load(Ordering::SeqCst) {
                        if let Some(runner) = runner {
                            resume_engine(&runner);
                        }
                    }
                }
                _ => {}
            }
            return 0;
        }
        // 审查 OBS-1: SHUTDOWN 走退出路径 (关机/重启, 进程退出合理)。
        // 先报 STOP_PENDING (SCM 契约), 再唤醒主线程做清理;
        // 事件句柄无效时置标志供轮询兜底。
        if control == SERVICE_CONTROL_STOP || control == SERVICE_CONTROL_SHUTDOWN {
            STOP_REQUESTED.store(true, Ordering::SeqCst);
            report_status(SERVICE_STOP_PENDING, 0, 5_000);
            let ev = STOP_EVENT.load(Ordering::SeqCst);
            if ev != 0 && ev != INVALID_HANDLE {
                SetEvent(ev);
            }
        }
        0 // NO_ERROR
    }

    /// 唤醒重启 (审查 MIN-A): 配置已持久化在 work_dir (runtime-config.json),
    /// 存在才重启 —— 引擎从未启动过 (无配置) 属正常态, 静默跳过。
    fn resume_engine(runner: &Arc<EngineRunner>) {
        let exe_dir = current_exe_path()
            .ok()
            .and_then(|p| p.parent().map(|d| d.to_path_buf()))
            .unwrap_or_else(|| std::path::PathBuf::from("."));
        let Some(binary) = locate_service_binary(&exe_dir) else {
            log::warn!("唤醒重启: 未找到 sing-box.exe —— 跳过");
            return;
        };
        let Ok(config) = std::fs::read(runner.config_path()) else {
            return;
        };
        match runner.start(&binary, &config) {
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
        let stop_event = unsafe { CreateEventW(core::ptr::null(), 1 /* manual reset */, 0, stop_name.as_ptr()) };
        // 审查 NIT: 事件创建失败时不能静默 —— STOP 会全被吞且等待立即返回。
        // 兜底: ctrl_handler 置 STOP_REQUESTED, 下方轮询。
        if stop_event == 0 || stop_event == INVALID_HANDLE {
            log::error!("CreateEventW 失败 (err {}) —— 停止信号退化为轮询", unsafe { GetLastError() });
        }
        STOP_EVENT.store(stop_event, Ordering::SeqCst);

        let name_w = wide(SERVICE_NAME);
        let h = RegisterServiceCtrlHandlerExW(name_w.as_ptr(), Some(ctrl_handler), core::ptr::null_mut());
        STATUS_HANDLE.store(h, Ordering::SeqCst);
        if h == 0 {
            std::process::exit(1);
        }
        report_status(SERVICE_START_PENDING, 1, 5_000);

        // 共享状态: 机器 GUID + 运行器 + 客户端注册表
        let machine_guid = read_machine_guid().unwrap_or_else(|| {
            // 极端兜底: 注册表读不到也要能起服务 (令牌派生退化为空 key)
            log::warn!("MachineGuid 读取失败 —— 服务令牌派生使用空 key");
            String::new()
        });
        let work_dir = service_work_dir();
        let runner = Arc::new(EngineRunner::new(work_dir.clone()));
        // 审查 MIN-A: 注册给 ctrl_handler 的 POWEREVENT 分支 (挂起停/唤醒重启)。
        *RUNNER_REG.lock().unwrap_or_else(|e| e.into_inner()) = Some(Arc::clone(&runner));

        let state = Arc::new(ServiceState {
            machine_guid,
            runner: Arc::clone(&runner),
            clients: Arc::new(Mutex::new(Vec::new())),
            session: Mutex::new(None),
        });

        // 引擎意外退出 → 向所有客户端推 engine_exited (带会话 id 供客户端过滤)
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

        // 管道服务端 (后台线程; 服务进程退出时随之终结)
        let accept_state = Arc::clone(&state);
        std::thread::spawn(move || accept_loop(accept_state));

        report_status(SERVICE_RUNNING, 0, 0);

        // 等 SCM 停止信号 (事件句柄无效时轮询停止请求标志兜底)
        if stop_event != 0 && stop_event != INVALID_HANDLE {
            let w = unsafe { WaitForSingleObject(stop_event, u32::MAX) };
            // WAIT_OBJECT_0=0 正常; WAIT_FAILED 亦继续清理 (退出路径不依赖它)
            if w != 0 {
                log::warn!("WaitForSingleObject 返回 {w} —— 继续清理退出");
            }
        } else {
            while !STOP_REQUESTED.load(Ordering::SeqCst) {
                std::thread::sleep(std::time::Duration::from_millis(200));
            }
        }

        // 清理: 停内核 (尽力而为)
        runner.stop();
        report_status(SERVICE_STOPPED, 0, 0);
        // 显式退出: 管道 accept/客户端线程不是守护线程, 不 exit 进程会滞留
        // (SCM 已判 STOPPED, 但进程要等所有线程结束 —— 升级重启场景会积僵尸)。
        std::process::exit(0);
    }

    struct ServiceState {
        machine_guid: String,
        runner: Arc<EngineRunner>,
        /// Arc 化: CLIENTS 注册表与 ServiceState 共享同一客户端表。
        clients: Arc<Mutex<Vec<Arc<ClientSlot>>>>,
        /// 当前引擎会话 id (start_engine 写入) —— engine_exited 事件携带,
        /// 客户端据此过滤「上一会话的退出事件」(服务跨客户端重启存活, 世代号不通用)。
        session: Mutex<Option<String>>,
    }

    struct ClientSlot {
        conn_id: u64,
        handle: isize,
        write_lock: Arc<Mutex<()>>,
        /// 审查 MIN-6: 写失败/客户端断开时置位。广播路径只标记不关句柄 ——
        /// 关闭的唯一所有者是 client_thread 清理路径, 杜绝「句柄值被新
        /// CreateNamedPipeW 复用后误关新对象」的双关闭竞态。
        dead: AtomicBool,
    }

    static CLIENTS: Mutex<Option<Arc<Mutex<Vec<Arc<ClientSlot>>>>>> = Mutex::new(None);

    fn register_clients_registry(clients: Arc<Mutex<Vec<Arc<ClientSlot>>>>) {
        *CLIENTS.lock().unwrap_or_else(|e| e.into_inner()) = Some(clients);
    }

    fn broadcast_all(frame: &[u8]) {
        let Some(clients) = CLIENTS.lock().unwrap_or_else(|e| e.into_inner()).as_ref().map(Arc::clone) else {
            return;
        };
        // 审查 MIN-5: 锁内只 snapshot (clone Arc), WriteFile 在锁外 ——
        // 否则一个冻结客户端填满 256KB 管道缓冲后, 广播线程持着 clients.lock
        // 阻塞在 WriteFile, 所有 dispatch 应答写 (也要 clients.lock 找槽) 全卡死,
        // 整个 RPC 服务被一个坏客户端拖冻。
        let snapshot: Vec<Arc<ClientSlot>> = {
            let guard = clients.lock().unwrap_or_else(|e| e.into_inner());
            guard
                .iter()
                .filter(|s| !s.dead.load(Ordering::SeqCst))
                .map(Arc::clone)
                .collect()
        };
        for slot in snapshot {
            // 快照后槽可能已被 client_thread 清理 (dead 置位) —— 写前再确认一次。
            if slot.dead.load(Ordering::SeqCst) {
                continue;
            }
            let _write = slot.write_lock.lock().unwrap_or_else(|e| e.into_inner());
            let mut written = 0u32;
            let ok = unsafe {
                WriteFile(
                    slot.handle,
                    frame.as_ptr(),
                    frame.len() as u32,
                    &mut written,
                    core::ptr::null_mut(),
                )
            };
            if ok == 0 || written as usize != frame.len() {
                // 审查 MIN-6: 只标记死, 不关句柄 (关闭归 client_thread)。
                if !slot.dead.swap(true, Ordering::SeqCst) {
                    log::warn!("conn#{} 管道写失败 —— 标记 dead, 待 client_thread 清理", slot.conn_id);
                }
            }
        }
    }

    fn accept_loop(state: Arc<ServiceState>) {
        register_clients_registry(Arc::clone(&state.clients));
        // SDDL → SECURITY_DESCRIPTOR → SECURITY_ATTRIBUTES
        let mut sd: *mut c_void = core::ptr::null_mut();
        let sddl_w = wide(PIPE_SDDL);
        let conv = unsafe {
            ConvertStringSecurityDescriptorToSecurityDescriptorW(
                sddl_w.as_ptr(),
                1, // SDDL_REVISION_1
                &mut sd,
                core::ptr::null_mut(),
            )
        };
        if conv == 0 || sd.is_null() {
            log::error!("管道 SDDL 转换失败 (err {}) —— 服务继续, 客户端将降级子进程模式", unsafe { GetLastError() });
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
                    PIPE_ACCESS_DUPLEX,
                    PIPE_TYPE_BYTE | PIPE_WAIT,
                    4, // 实例数: 主客户端 + 重试余量
                    256 * 1024,
                    256 * 1024,
                    0,
                    &sa,
                )
            };
            if pipe == INVALID_HANDLE || pipe == 0 {
                // INVALID_HANDLE_VALUE == -1; 0 理论上不出现, 防御。
                // 审查 NIT: 失败不再静默自旋 —— 节流日志 (每 10 次 ≈ 5s 一条)。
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
            let connected = unsafe { ConnectNamedPipe(pipe, core::ptr::null_mut()) };
            if connected == 0 {
                let err = unsafe { GetLastError() };
                // 失败原因不区分 (BROKEN_PIPE 等): 一律换新实例重来
                if err != ERROR_BROKEN_PIPE {
                    log::warn!("ConnectNamedPipe 失败 (err {err})");
                }
                unsafe { DisconnectNamedPipe(pipe) };
                unsafe { CloseHandle(pipe) };
                continue;
            }
            let conn_id = CONN_SEQ.fetch_add(1, Ordering::SeqCst) + 1;
            let thread_state = Arc::clone(&state);
            std::thread::spawn(move || client_thread(thread_state, pipe, conn_id));
        }
    }

    fn client_thread(state: Arc<ServiceState>, pipe: isize, conn_id: u64) {
        // 管道模拟 → SID → 每用户令牌
        let sid = unsafe {
            if ImpersonateNamedPipeClient(pipe) == 0 {
                log::warn!("conn#{conn_id} 管道模拟失败 (err {})", GetLastError());
                None
            } else {
                let mut token: isize = 0;
                // -1 = 当前线程 (GetCurrentThread 伪句柄)
                if OpenThreadToken(-1, TOKEN_QUERY, 1, &mut token) == 0 {
                    RevertToSelf();
                    None
                } else {
                    let sid = token_user_sid_string(token);
                    // 审查 NIT-3 残留: 线程令牌句柄同样用 CloseHandle
                    CloseHandle(token);
                    RevertToSelf();
                    sid
                }
            }
        };
        let Some(sid) = sid else {
            unsafe { DisconnectNamedPipe(pipe) };
            unsafe { CloseHandle(pipe) };
            return;
        };
        let token = rpc::derive_token(&state.machine_guid, &sid);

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

        let mut reader = rpc::FrameReader::new();
        let mut replay = super::ReplayGuard::default();
        let mut buf = vec![0u8; 65536];
        loop {
            let mut read = 0u32;
            let ok = unsafe {
                ReadFile(pipe, buf.as_mut_ptr(), buf.len() as u32, &mut read, core::ptr::null_mut())
            };
            if ok == 0 || read == 0 {
                break; // 客户端断开
            }
            reader.push(&buf[..read as usize]);
            while let Some(frame) = reader.next_frame() {
                let resp = dispatch_frame(&state, &token, &mut replay, frame);
                let Some(resp) = resp else { continue };
                let bytes = rpc::encode_frame(&resp);
                // 审查 MIN-5: 直接用本连接持有的槽 Arc, 不再查注册表
                // (原路径查槽虽不持锁跨 WriteFile, 但少一次锁竞争更干净)。
                let _guard = my_slot.write_lock.lock().unwrap_or_else(|e| e.into_inner());
                let mut written = 0u32;
                unsafe {
                    WriteFile(
                        pipe,
                        bytes.as_ptr(),
                        bytes.len() as u32,
                        &mut written,
                        core::ptr::null_mut(),
                    )
                };
            }
        }

        // 清理 (审查 MIN-6: 句柄关闭的唯一所有者是本线程)。
        // 先标记 dead 让广播停写, 再摘注册表, 最后关句柄。
        my_slot.dead.store(true, Ordering::SeqCst);
        state
            .clients
            .lock()
            .unwrap_or_else(|e| e.into_inner())
            .retain(|s| s.conn_id != conn_id);
        unsafe { DisconnectNamedPipe(pipe) };
        unsafe { CloseHandle(pipe) };
    }

    /// 分发一帧。返回 None = 无需应答 (无法识别 id 的坏帧)。
    fn dispatch_frame(
        state: &ServiceState,
        token: &HmacSha256Alias,
        replay: &mut super::ReplayGuard,
        frame: Value,
    ) -> Option<Value> {
        let id = frame.get("id").and_then(Value::as_u64)?;
        if !rpc::verify_request(token, &frame) {
            return Some(rpc::build_response_err(id, "请求签名校验失败 —— 令牌与调用方身份不一致。"));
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
                let config = match super::sanitize_service_config(&raw_config, &state.runner.work_dir()) {
                    Ok(c) => c,
                    Err(e) => return Some(rpc::build_response_err(id, &e)),
                };
                // 会话 id: 随 engine_exited 事件回显 —— 客户端过滤旧会话的退出事件
                let session = args
                    .get("session")
                    .and_then(Value::as_str)
                    .unwrap_or("")
                    .to_string();
                *state.session.lock().unwrap_or_else(|e| e.into_inner()) = Some(session);
                let exe_dir = current_exe_path()
                    .ok()
                    .and_then(|p| p.parent().map(|d| d.to_path_buf()))
                    .unwrap_or_else(|| std::path::PathBuf::from("."));
                let Some(binary) = locate_service_binary(&exe_dir) else {
                    return Some(rpc::build_response_err(
                        id,
                        "未找到 sing-box.exe —— 服务二进制与内核不同目录, 请重装客户端。",
                    ));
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
    fn sanitize_config_clamps_cache_path_and_blocks_non_loopback_api() {
        let work = PathBuf::from("/tmp/zp-service-test");
        let input = serde_json::json!({
            "experimental": {
                "cache_file": { "enabled": true, "path": "C:\\Windows\\System32\\evil.db" },
                "clash_api": { "external_controller": "127.0.0.1:19095" }
            }
        });
        let out = sanitize_service_config(&serde_json::to_vec(&input).unwrap(), &work).unwrap();
        let parsed: serde_json::Value = serde_json::from_slice(&out).unwrap();
        assert_eq!(
            parsed["experimental"]["cache_file"]["path"].as_str().unwrap(),
            work.join("singbox-cache.db").to_string_lossy()
        );

        let exposed = serde_json::json!({
            "experimental": {
                "clash_api": { "external_controller": "0.0.0.0:19095" }
            }
        });
        assert!(sanitize_service_config(&serde_json::to_vec(&exposed).unwrap(), &work).is_err());
        assert!(sanitize_service_config(b"not-json", &work).is_err());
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
}