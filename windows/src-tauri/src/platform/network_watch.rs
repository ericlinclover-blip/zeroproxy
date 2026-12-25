//! network_watch —— 网络变化监视 (Mac NetworkWatcher.swift 的 Windows 侧近似)。
//!
//! Mac 用 NWPathMonitor (推送: 接口集合 + status) + 睡眠/唤醒通知。Windows 没有
//! 等价的推送 API (WM_POWERBROADCAST 要自建消息窗口), 用 1s 轮询的出口探测近似:
//!
//! - 采样: UDP connect 8.8.8.8:53 后取 local_addr() —— UDP connect 不发数据包,
//!   只按路由表选路, 得到默认路由出口的 IPv4。不依赖 ICMP/TCP 放行;
//!   WinINET 系统代理不影响 UDP (智能代理模式下探测仍走真实路由)。
//! - 签名: "up:<ip>" / "down"。
//! - 去抖: 签名变化后 1.4s 内不再变化 → 通知一次 (Mac scheduleNotify 1.4s 语义);
//!   首次采样只记录不通知 (Mac lastSignature 初始为空语义)。
//! - 睡眠/唤醒: 唤醒后路由表/出口 IP 通常变化 → 被轮询路径覆盖, 无专门处理
//!   (Mac 的 1.8s 唤醒延迟无对应物; 真机验证留 W3)。

use std::time::{Duration, Instant};

/// 轮询间隔 —— 比去抖窗口密, 保证变化最多晚 1 个采样周期被看到。
pub const POLL_INTERVAL: Duration = Duration::from_secs(1);

/// 去抖窗口 (对齐 Mac scheduleNotify 的 1.4s)。
pub const DEBOUNCE: Duration = Duration::from_millis(1400);

/// 纯状态机: 喂签名样本, 判断是否到了「去抖后的变化通知」。
/// 可在 macOS 上确定性测试 (observe 接受外部 Instant)。
#[derive(Debug, Default)]
pub struct NetworkWatch {
    last_sig: Option<String>,
    pending_since: Option<Instant>,
}

impl NetworkWatch {
    pub fn new() -> Self {
        Self::default()
    }

    /// 喂一个采样。返回 true = 该发网络变化通知了 (且只发一次)。
    ///
    /// 语义 (对齐 Mac pathUpdateHandler):
    /// - 首次采样: 只记录。
    /// - 签名变化: 记录新签名 + 重置去抖计时, 本次不通知。
    /// - 签名稳定且距上次变化 ≥ DEBOUNCE: 通知一次, 清计时。
    pub fn observe(&mut self, sig: &str, now: Instant) -> bool {
        let changed = match &self.last_sig {
            None => {
                self.last_sig = Some(sig.to_string());
                false
            }
            Some(last) => last != sig,
        };
        if changed {
            self.last_sig = Some(sig.to_string());
            self.pending_since = Some(now);
            return false;
        }
        // 签名稳定: 检查去抖是否到期。
        if let Some(since) = self.pending_since {
            if now.duration_since(since) >= DEBOUNCE {
                self.pending_since = None;
                return true;
            }
        }
        false
    }
}

/// 当前网络签名 (跨平台: macOS 测试与 Windows 生产同一实现)。
pub fn current_signature() -> String {
    // bind 0.0.0.0:0 → connect 公版地址 → local_addr = 默认路由出口。
    // connect 失败 = 无路由 (断网) → "down"。
    let Ok(sock) = std::net::UdpSocket::bind("0.0.0.0:0") else {
        return "down".to_string();
    };
    match sock.connect("8.8.8.8:53").and_then(|_| sock.local_addr()) {
        Ok(addr) => format!("up:{}", addr.ip()),
        Err(_) => "down".to_string(),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn first_observation_only_records() {
        let mut w = NetworkWatch::new();
        let t0 = Instant::now();
        assert!(!w.observe("up:192.168.1.10", t0));
        // 之后稳定不通知
        assert!(!w.observe("up:192.168.1.10", t0 + Duration::from_secs(10)));
    }

    #[test]
    fn change_notifies_after_debounce_once() {
        let mut w = NetworkWatch::new();
        let t0 = Instant::now();
        w.observe("up:192.168.1.10", t0);
        // 变化 → 本次不通知, 开始去抖
        assert!(!w.observe("up:10.0.0.5", t0 + Duration::from_millis(100)));
        // 去抖未到期 → 不通知
        assert!(!w.observe("up:10.0.0.5", t0 + Duration::from_millis(900)));
        // 到期 → 通知一次
        assert!(w.observe("up:10.0.0.5", t0 + Duration::from_millis(1600)));
        // 只通知一次
        assert!(!w.observe("up:10.0.0.5", t0 + Duration::from_millis(2000)));
    }

    #[test]
    fn flapping_resets_debounce() {
        let mut w = NetworkWatch::new();
        let t0 = Instant::now();
        w.observe("up:1.1.1.1", t0);
        w.observe("up:2.2.2.2", t0 + Duration::from_millis(100));
        // 1.4s 内又变 → 去抖重置 (从最后一次变化起算)
        assert!(!w.observe("up:3.3.3.3", t0 + Duration::from_millis(1200)));
        // 距第一次变化已过 1.5s, 但距最后一次只 0.3s → 不通知
        assert!(!w.observe("up:3.3.3.3", t0 + Duration::from_millis(1500)));
        // 距最后一次变化 1.4s+ → 通知
        assert!(w.observe("up:3.3.3.3", t0 + Duration::from_millis(2600)));
    }

    #[test]
    fn down_up_transition_notifies() {
        let mut w = NetworkWatch::new();
        let t0 = Instant::now();
        w.observe("up:192.168.1.10", t0);
        assert!(!w.observe("down", t0 + Duration::from_millis(50)));
        assert!(w.observe("down", t0 + Duration::from_millis(1600)));
        // 恢复 → 再通知
        assert!(!w.observe("up:192.168.1.10", t0 + Duration::from_millis(1700)));
        assert!(w.observe("up:192.168.1.10", t0 + Duration::from_millis(3200)));
    }

    #[test]
    fn current_signature_is_up_or_down() {
        // 本机跑测试必有网络栈; 无论有无外网路由, 签名形态必须合法。
        let sig = current_signature();
        assert!(sig == "down" || sig.starts_with("up:"), "非法签名: {sig}");
    }
}