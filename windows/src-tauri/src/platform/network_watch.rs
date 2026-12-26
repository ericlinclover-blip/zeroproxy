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
            // P1-27: 唤醒瞬间若物理网络尚未就绪 ("down"), 不安排无效恢复通知; 等切回 "up:..." 再触发
            if sig == "down" {
                self.pending_since = None;
            } else {
                self.pending_since = Some(now);
                self.pending_delay = WAKE_SETTLE_DELAY;
            }
            return false;
        }

        if changed {
            self.last_sig = Some(sig.to_string());
            // P1-27: 断网态 ("down") 不触发无意义的 5s 探测 + 12s 心跳超时; 仅在物理网络可达 ("up:...") 时去抖恢复
            if sig == "down" {
                self.pending_since = None;
            } else {
                self.pending_since = Some(now);
                self.pending_delay = DEBOUNCE;
            }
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

/// P1-27: 过滤虚拟 TUN/Wintun/回环/APIPA 网卡, 仅由真实物理网卡 IPv4 构造稳定网络签名。
/// 即使 TUN 开启 strict_route (UDP connect 8.8.8.8 恒返 172.19.0.1), 物理 Wi-Fi/以太网切换仍可精确感知。
pub fn filter_physical_ipv4s(entries: &[(u32, &str, std::net::Ipv4Addr)]) -> String {
    const IF_TYPE_SOFTWARE_LOOPBACK: u32 = 24;
    const IF_TYPE_PROP_VIRTUAL: u32 = 53;
    const IF_TYPE_TUNNEL: u32 = 131;

    let mut ips: Vec<String> = Vec::new();
    for &(if_type, desc, ip) in entries {
        if if_type == IF_TYPE_SOFTWARE_LOOPBACK
            || if_type == IF_TYPE_PROP_VIRTUAL
            || if_type == IF_TYPE_TUNNEL
        {
            continue;
        }
        let oct = ip.octets();
        if ip.is_loopback()
            || ip.is_unspecified()
            || ip.is_link_local()
            || ip.is_broadcast()
            || ip.is_multicast()
            || (oct[0] == 172 && oct[1] == 19 && oct[2] == 0)
        {
            continue;
        }
        let low = desc.to_ascii_lowercase();
        if low.contains("wintun")
            || low.contains("sing-box")
            || low.contains("wireguard")
            || low.contains("tap-windows")
            || low.contains("loopback")
            || low.contains("teredo")
            || low.contains("pseudo")
            || low.contains("zeroproxy")
        {
            continue;
        }
        let s = ip.to_string();
        if !ips.contains(&s) {
            ips.push(s);
        }
    }
    ips.sort();
    if ips.is_empty() {
        "down".to_string()
    } else {
        format!("up:{}", ips.join(","))
    }
}

#[cfg(windows)]
mod win_net {
    use super::filter_physical_ipv4s;
    use std::net::Ipv4Addr;

    const ERROR_INSUFFICIENT_BUFFER: u32 = 122;
    const IF_OPER_STATUS_OPERATIONAL: u32 = 5;
    const IF_OPER_STATUS_CONNECTED: u32 = 4;

    #[repr(C)]
    #[derive(Clone, Copy)]
    struct MibIpAddrRow {
        dw_addr: u32,
        dw_index: u32,
        dw_mask: u32,
        dw_bcast_addr: u32,
        dw_reasm_size: u32,
        unused1: u16,
        w_type: u16,
    }

    #[repr(C)]
    struct MibIfRow {
        wsz_name: [u16; 256],
        dw_index: u32,
        dw_type: u32,
        dw_mtu: u32,
        dw_speed: u32,
        dw_phys_addr_len: u32,
        b_phys_addr: [u8; 8],
        dw_admin_status: u32,
        dw_oper_status: u32,
        dw_last_change: u32,
        dw_in_octets: u32,
        dw_in_ucast_pkts: u32,
        dw_in_nucast_pkts: u32,
        dw_in_discards: u32,
        dw_in_errors: u32,
        dw_in_unknown_protos: u32,
        dw_out_octets: u32,
        dw_out_ucast_pkts: u32,
        dw_out_nucast_pkts: u32,
        dw_out_discards: u32,
        dw_out_errors: u32,
        dw_out_qlen: u32,
        dw_descr_len: u32,
        b_descr: [u8; 256],
    }

    #[link(name = "iphlpapi")]
    unsafe extern "system" {
        fn GetIpAddrTable(p_ip_addr_table: *mut u8, pdw_size: *mut u32, b_order: i32) -> u32;
        fn GetIfEntry(p_if_row: *mut MibIfRow) -> u32;
    }

    pub fn physical_signature() -> Option<String> {
        let mut size: u32 = 0;
        let rc = unsafe { GetIpAddrTable(core::ptr::null_mut(), &mut size, 0) };
        if rc != ERROR_INSUFFICIENT_BUFFER || size < 4 {
            return None;
        }
        let mut buf = vec![0u8; size as usize];
        let rc = unsafe { GetIpAddrTable(buf.as_mut_ptr(), &mut size, 0) };
        if rc != 0 {
            return None;
        }
        let num = u32::from_ne_bytes([buf[0], buf[1], buf[2], buf[3]]) as usize;
        let row_size = core::mem::size_of::<MibIpAddrRow>();
        if 4 + num.saturating_mul(row_size) > buf.len() {
            return None;
        }
        let mut owned: Vec<(u32, String, Ipv4Addr)> = Vec::new();
        for i in 0..num {
            let row = unsafe {
                core::ptr::read_unaligned(buf.as_ptr().add(4 + i * row_size) as *const MibIpAddrRow)
            };
            let ip = Ipv4Addr::from(row.dw_addr.to_ne_bytes());
            let mut if_row: MibIfRow = unsafe { core::mem::zeroed() };
            if_row.dw_index = row.dw_index;
            if unsafe { GetIfEntry(&mut if_row) } != 0 {
                continue;
            }
            if if_row.dw_oper_status != IF_OPER_STATUS_OPERATIONAL
                && if_row.dw_oper_status != IF_OPER_STATUS_CONNECTED
            {
                continue;
            }
            let dlen = (if_row.dw_descr_len as usize).min(if_row.b_descr.len());
            let desc = String::from_utf8_lossy(&if_row.b_descr[..dlen])
                .trim_end_matches('\0')
                .to_string();
            owned.push((if_row.dw_type, desc, ip));
        }
        let refs: Vec<(u32, &str, Ipv4Addr)> = owned
            .iter()
            .map(|(t, d, ip)| (*t, d.as_str(), *ip))
            .collect();
        Some(filter_physical_ipv4s(&refs))
    }
}

/// 当前网络签名 (Windows 优先枚举物理网卡过滤 TUN/Wintun; 其它平台/兜底用 UDP 路由探测)。
pub fn current_signature() -> String {
    #[cfg(windows)]
    if let Some(sig) = win_net::physical_signature() {
        return sig;
    }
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
    fn down_suppresses_spurious_recovery_and_up_notifies() {
        let mut w = NetworkWatch::new();
        let t0 = Instant::now();
        w.observe("up:192.168.1.10", t0);
        // P1-27: 掉线到 down 不应触发无效恢复探测
        assert!(!w.observe("down", t0 + Duration::from_millis(50)));
        assert!(!w.observe("down", t0 + Duration::from_millis(1600)));
        // 物理网络恢复到 up → 去抖后通知一次
        assert!(!w.observe("up:192.168.1.10", t0 + Duration::from_millis(1700)));
        assert!(w.observe("up:192.168.1.10", t0 + Duration::from_millis(3200)));
    }

    #[test]
    fn physical_filter_excludes_wintun_and_loopback() {
        use std::net::Ipv4Addr;
        let entries = [
            (24, "Software Loopback Interface", Ipv4Addr::new(127, 0, 0, 1)),
            (53, "Wintun Userspace Tunnel", Ipv4Addr::new(172, 19, 0, 1)),
            (6, "ZeroProxy sing-box TUN", Ipv4Addr::new(172, 19, 0, 1)),
            (71, "Intel(R) Wi-Fi 6 AX201", Ipv4Addr::new(192, 168, 50, 12)),
            (6, "Realtek PCIe GbE", Ipv4Addr::new(10, 0, 0, 8)),
        ];
        assert_eq!(filter_physical_ipv4s(&entries), "up:10.0.0.8,192.168.50.12");

        let only_virtual = [
            (53, "Wintun Userspace Tunnel", Ipv4Addr::new(172, 19, 0, 1)),
            (24, "Loopback", Ipv4Addr::new(127, 0, 0, 1)),
        ];
        assert_eq!(filter_physical_ipv4s(&only_virtual), "down");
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