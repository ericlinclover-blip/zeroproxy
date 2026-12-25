//! 服务层: 面板 HTTP / 配对编排 / sing-box 进程 / 遥测 / 连接控制器。
//! rpc / engine_runner / service_host / service_bridge —— 常驻服务化 (TUN 免弹窗)。

pub mod connection_controller;
pub mod engine_runner;
pub mod panel_client;
pub mod pairing_flow;
pub mod rpc;
pub mod service_bridge;
pub mod service_host;
pub mod singbox_engine;