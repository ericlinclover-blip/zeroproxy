//! zeroproxy-service —— ZeroProxy 常驻服务入口 (SYSTEM)。
//!
//! 子命令:
//! - `install`    —— 注册服务 (SYSTEM / 自动启动 / 失败自动重启) 并启动;
//!                   非管理员时自提权 (一次 UAC)。NSIS 安装钩子调用。
//! - `uninstall`  —— 停服 + 删服。NSIS 卸载钩子调用。
//! - `status`     —— 打印服务状态 (exit 0 = 已安装, 非 0 = 未安装/查询失败)。
//! - 无参/`service` —— SCM 服务主入口 (StartServiceCtrlDispatcher)。
//!
//! 实现体在 lib 的 services::service_host (与客户端共享 rpc/引擎代码);
//! 本文件只做参数分派与 exit code 映射。

use zeroproxy_windows_lib::services::service_host;
use zeroproxy_windows_lib::services::service_host::NOT_INSTALLED;

fn main() {
    // P1-28: 初始化常驻服务文件日志器 (%PROGRAMDATA%\ZeroProxy\service.log)
    service_host::init_service_logger();
    let args: Vec<String> = std::env::args().collect();
    let arg = args.get(1).map(String::as_str).unwrap_or("");
    let (user_sid, result_file) = service_host::parse_install_cli_args(&args);
    let result = match arg {
        "install" => {
            service_host::install_current_with_options(user_sid.as_deref(), result_file.as_deref())
        }
        "uninstall" => service_host::uninstall_current(),
        "status" => service_host::print_status(),
        "" | "service" => service_host::run_service_main(),
        other => {
            let msg = format!(
                "zeroproxy-service: 未知子命令 '{other}' (可用: install / uninstall / status / service)"
            );
            log::error!("{msg}");
            eprintln!("{msg}");
            Err("unknown-subcommand".to_string())
        }
    };
    match result {
        Ok(()) => std::process::exit(0),
        Err(e) => {
            // status 的「未安装」不是错误形态, 但不影响 exit code 语义 (非 0)。
            if e != NOT_INSTALLED {
                log::error!("zeroproxy-service ({arg}) 失败: {e}");
                eprintln!("zeroproxy-service: {e}");
            }
            std::process::exit(1);
        }
    }
}