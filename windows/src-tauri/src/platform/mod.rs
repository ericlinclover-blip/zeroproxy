//! 平台层: Windows 专属实现全部 cfg(windows) 隔离, 非 Windows 提供开发/测试回落。
//! - `credential_store` 凭据存储 (DPAPI, W1-3 已接)
//! - `system_proxy`     WinINET 系统代理接管 (W1-4: 快照/还原/残留清理/广播刷新)
//! - `protocol`         zeroproxy:// 深链协议注册 (HKCU, per-user 免管理员)
//! - `sysinfo`          主机名 / 系统版本 / 硬件型号 (配对与心跳上报用)
//! - `network_watch`    网络变化监视 (出口探测 + 去抖, W1-6)

pub mod autostart;
pub mod credential_store;
pub mod network_watch;
pub mod opener;
pub mod prefs;
pub mod protocol;
pub mod sysinfo;
pub mod system_proxy;