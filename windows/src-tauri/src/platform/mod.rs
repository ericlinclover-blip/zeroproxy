//! 平台层: Windows 专属实现全部 cfg(windows) 隔离, 非 Windows 提供开发/测试回落。
//! - `credential_store` 凭据存储 (W1-3 接 DPAPI; 当前为 JSON 文件占位)
//! - `protocol`         zeroproxy:// 深链协议注册 (HKCU, per-user 免管理员)
//! - `sysinfo`          主机名 / 系统版本 / 硬件型号 (配对与心跳上报用)

pub mod credential_store;
pub mod protocol;
pub mod sysinfo;