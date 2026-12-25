//! ByteFormatter —— 移植自 AppModels.swift L258-284。
//! 遥测数字的显示格式 (速率 / 紧凑速率 / 连接时长), 与 Mac 逐档一致。

/// 完整速率: `123 B/s` → `1.5 KB/s` → `1.5 MB/s` → `1.23 GB/s`。
pub fn speed(bytes_per_sec: i64) -> String {
    let v = bytes_per_sec.max(0) as f64;
    if v < 1024.0 {
        format!("{} B/s", v as i64)
    } else if v < 1_048_576.0 {
        format!("{:.1} KB/s", v / 1024.0)
    } else if v < 1_073_741_824.0 {
        format!("{:.1} MB/s", v / 1_048_576.0)
    } else {
        format!("{:.2} GB/s", v / 1_073_741_824.0)
    }
}

/// 紧凑速率 (托盘/小字号场景): `0K` / `512K` / `1.5M` / `512M` / `1.5G`。
pub fn compact_speed(bytes_per_sec: i64) -> String {
    let v = bytes_per_sec.max(0) as f64;
    if v < 1024.0 {
        "0K".to_string()
    } else if v < 1_048_576.0 {
        format!("{:.0}K", v / 1024.0)
    } else if v < 10_485_760.0 {
        format!("{:.1}M", v / 1_048_576.0)
    } else if v < 1_073_741_824.0 {
        format!("{:.0}M", v / 1_048_576.0)
    } else {
        format!("{:.1}G", v / 1_073_741_824.0)
    }
}

/// 连接时长: `mm:ss` 或 `h:mm:ss` (与 Mac `duration(_:now:)` 一致)。
/// `secs` 为已传入的 max(0, now - since) 秒数; None → "00:00"。
pub fn duration(secs: Option<i64>) -> String {
    let sec = secs.unwrap_or(0).max(0);
    let h = sec / 3600;
    let m = (sec % 3600) / 60;
    let s = sec % 60;
    if h > 0 {
        format!("{h}:{m:02}:{s:02}")
    } else {
        format!("{m:02}:{s:02}")
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn speed_tiers() {
        assert_eq!(speed(0), "0 B/s");
        assert_eq!(speed(512), "512 B/s");
        assert_eq!(speed(1023), "1023 B/s");
        assert_eq!(speed(1024), "1.0 KB/s");
        assert_eq!(speed(1536), "1.5 KB/s");
        assert_eq!(speed(1_048_575), "1024.0 KB/s");
        assert_eq!(speed(1_048_576), "1.0 MB/s");
        assert_eq!(speed(1_572_864), "1.5 MB/s");
        assert_eq!(speed(1_073_741_823), "1024.0 MB/s");
        assert_eq!(speed(1_073_741_824), "1.00 GB/s");
        assert_eq!(speed(1_610_612_736), "1.50 GB/s");
    }

    #[test]
    fn speed_negative_clamped() {
        assert_eq!(speed(-5), "0 B/s");
        assert_eq!(compact_speed(-5), "0K");
    }

    #[test]
    fn compact_speed_tiers() {
        assert_eq!(compact_speed(0), "0K");
        assert_eq!(compact_speed(1023), "0K");
        assert_eq!(compact_speed(1024), "1K");
        assert_eq!(compact_speed(5120), "5K");
        assert_eq!(compact_speed(1_048_576), "1.0M");
        assert_eq!(compact_speed(1_572_864), "1.5M");
        assert_eq!(compact_speed(10_485_759), "10.0M");
        assert_eq!(compact_speed(10_485_760), "10M");
        assert_eq!(compact_speed(52_428_800), "50M");
        assert_eq!(compact_speed(1_073_741_824), "1.0G");
    }

    #[test]
    fn duration_formatting() {
        assert_eq!(duration(None), "00:00");
        assert_eq!(duration(Some(0)), "00:00");
        assert_eq!(duration(Some(59)), "00:59");
        assert_eq!(duration(Some(60)), "01:00");
        assert_eq!(duration(Some(3599)), "59:59");
        assert_eq!(duration(Some(3600)), "1:00:00");
        assert_eq!(duration(Some(3661)), "1:01:01");
        assert_eq!(duration(Some(86399)), "23:59:59");
        // 负数钳到 0 (Mac: max(0, ...))
        assert_eq!(duration(Some(-10)), "00:00");
    }
}