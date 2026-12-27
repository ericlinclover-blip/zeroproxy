//! 跨平台纯逻辑模块 —— 派单纪律: 这些代码必须在 macOS 上 `cargo test` 全绿,
//! Windows 专属调用一律在 `platform::` / `services::` 里 cfg 隔离。

pub mod config_patch;
pub mod credential;
pub mod pairing;
pub mod phase;
pub mod release_signing;
pub mod routing;
pub mod strings;
pub mod updater;