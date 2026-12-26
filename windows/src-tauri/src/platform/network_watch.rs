//! network_watch —— 网络变化与睡眠唤醒监视 (Mac NetworkWatcher.swift 的 Windows 侧等价实现)。
//!
//! 两个检测通道协同工作:
//! 1. 路由出口变化: 1s 轮询 UDP connect 8.8.8.8:53 取 local_addr() → "up:<ip>" / "down";
//!    签名变化后 1.4s 去抖通知一次 (对齐 Mac scheduleNotify 1.4s 语义)。
//! 2. 睡眠/唤醒检测 (修复同 IP 唤醒漏检):
//!    对比连续两次采样的墙钟时间 `SystemTime` 差值; 若跳跃 >= 15s (远超 1s 轮询周期),
//!    说明主机刚经历睡眠/现代待机 (Modern Standby) 并唤醒 —— 即便路由器分配了相同 IPv4,
//!    底层 TCP/UDP NAT 映射已失效, 延迟 1.8s 等网卡/DNS 稳定后主动触发一次恢复通知!

use std::time::{Duration, Instant, SystemTime};

/// 轮询间隔 —— 比去抖窗口密, 保证变化最多晚 1 个采样周期被看到。
pub const POLL_INTERVAL: Duration = Duration::from_secs(1);

/// 去抖窗口 (对齐 Mac scheduleNotify 的 1.4s)。
pub const DEBOUNCE: Duration = Duration::from_millis(1400);

/// 墙钟跳跃阈值: 单次轮询周期内墙钟向前跳跃 >= 15s 判定为系统睡眠后唤醒。
pub const WAKE_JUMP_THRESHOLD: Duration = Duration::from_secs(15);

/// 睡眠唤醒后的网卡/DNS 稳定延迟 (对齐 Mac 1.8s 唤醒延迟)。
pub const WAKE_SETTLE_DELAY: Duration = Duration::from_millis(1800);

/// 纯状态机: 喂签名样本与时间, 判断是否到了「去抖后的变化/唤醒恢复通知」。
/// 可在 macOS 上确定性测试 (接受外部 Instant 与 SystemTime)。
#[derive(Debug, Default)]
pub struct NetworkWatch {
    last_sig: Option<String>,
    pending_since: Option<Instant>,
    pending_delay: Duration,
    last_wall: Option<SystemTime>,
}

impl NetworkWatch {
    pub fn new() -> Self {
        Self::default()
    }

    /// 兼容入口: 仅做签名变化与去抖判断 (不检测墙钟睡眠跳跃)。
    pub fn observe(&mut self, sig: &str, now: Instant) -> bool {
        self.observe_inner(sig, now, None)
    }

    /// 完整入口 (生产循环调用): 同时检测网络签名变化与睡眠唤醒墙钟跳跃。
    pub fn observe_with_wall(&mut self, sig: &str, now: Instant, wall: SystemTime) -> bool {
        self.observe_inner(sig, now, Some(wall))
    }

    fn observe_inner(&mut self, sig: &str, now: Instant, wall: Option<SystemTime>) -> bool {
        let mut wake_detected = false;
        if let Some(w) = wall {
            if let Some(prev) = self.last_wall {
                if let Ok(jump) = w.duration_since(prev) {
                    if jump >= WAKE_JUMP_THRESHOLD {
                        wake_detected = true;
                    }
                }
            }
            self.last_wall = Some(w);
        }

        let changed = match &self.last_sig {
            None => {
                self.last_sig = Some(sig.to_string());
                false
            }
            Some(last) => last != sig,
        };

        if wake_detected {
            self.last_sig = Some(sig.to_string());
            self.pending_since = Some(now);
            self.pending_delay = WAKE_SETTLE_DELAY;
            return false;
        }

        if changed {
            self.last_sig = Some(sig.to_string());
            self.pending_since = Some(now);
            self.pending_delay = DEBOUNCE;
            return false;
        }

        // 签名稳定: 检查去抖/唤醒稳定窗口是否到期。
        if let Some(since) = self.pending_since {
            if now.duration_since(since) >= self.pending_delay {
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
    fn sleep_wake_on_same_ip_triggers_after_settle_delay() {
        let mut w = NetworkWatch::new();
        let t0 = Instant::now();
        let wall0 = SystemTime::UNIX_EPOCH + Duration::from_secs(1_700_000_000);
        assert!(!w.observe_with_wall("up:192.168.1.10", t0, wall0));
        // 正常 1s tick, 不触发
        assert!(!w.observe_with_wall(
            "up:192.168.1.10",
            t0 + Duration::from_secs(1),
            wall0 + Duration::from_secs(1)
        ));
        // 睡眠 5 分钟后醒来, 同一个 Wi-Fi 相同 IPv4 → 墙钟跳变 300s
        let wake_mono = t0 + Duration::from_secs(2);
        let wake_wall = wall0 + Duration::from_secs(301);
        assert!(!w.observe_with_wall("up:192.168.1.10", wake_mono, wake_wall));
        // 唤醒后 1.0s 未满 1.8s 稳定窗口 → 暂不触发
        assert!(!w.observe_with_wall(
            "up:192.168.1.10",
            wake_mono + Duration::from_secs(1),
            wake_wall + Duration::from_secs(1)
        ));
        // 满 1.8s → 触发一次恢复通知
        assert!(w.observe_with_wall(
            "up:192.168.1.10",
            wake_mono + Duration::from_secs(2),
            wake_wall + Duration::from_secs(2)
        ));
        // 不重复触发
        assert!(!w.observe_with_wall(
            "up:192.168.1.10",
            wake_mono + Duration::from_secs(3),
            wake_wall + Duration::from_secs(3)
        ));
    }

    #[test]
    fn current_signature_is_up_or_down() {
        // 本机跑测试必有网络栈; 无论有无外网路由, 签名形态必须合法。
        let sig = current_signature();
        assert!(sig == "down" || sig.starts_with("up:"), "非法签名: {sig}");
    }
}