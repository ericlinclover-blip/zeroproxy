//! 版本比对纯逻辑 —— 逐行对齐 Mac AppUpdater.isNewer / parseSemver。
//!
//! 规则 (Mac 语义, 不许自创):
//! - 去首尾空白, 再去首尾所有 'v'/'V' 字符 ("v1.2.3" == "1.2.3")。
//! - 按 "." 分段, 每段只取前导数字, 解析不出 (含溢出) 记 0。
//! - 逐段比较到 max(两边段数), 缺段记 0 ("1.2" < "1.2.1")。
//! - 全部相等 → false。

/// 解析一段 semver 为数字数组 (Mac parseSemver 的 Rust 移植)。
pub fn parse_semver(raw: &str) -> Vec<u64> {
    raw.trim()
        .trim_matches(|c| c == 'v' || c == 'V')
        .split('.')
        .map(|part| {
            part.chars()
                .take_while(char::is_ascii_digit)
                .collect::<String>()
                .parse::<u64>()
                .unwrap_or(0)
        })
        .collect()
}

/// remote 是否比 local 新 (Mac AppUpdater.isNewer 语义)。
pub fn is_newer_semver(remote: &str, local: &str) -> bool {
    let r = parse_semver(remote);
    let l = parse_semver(local);
    for i in 0..r.len().max(l.len()) {
        let rv = r.get(i).copied().unwrap_or(0);
        let lv = l.get(i).copied().unwrap_or(0);
        if rv != lv {
            return rv > lv;
        }
    }
    false
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parse_strips_v_and_whitespace() {
        assert_eq!(parse_semver("  v1.2.3 "), vec![1, 2, 3]);
        assert_eq!(parse_semver("Vv1.0Vv"), vec![1, 0]);
        assert_eq!(parse_semver("1.2.3"), vec![1, 2, 3]);
    }

    #[test]
    fn parse_bad_parts_are_zero() {
        assert_eq!(parse_semver("1.x.3"), vec![1, 0, 3]);
        assert_eq!(parse_semver("abc"), vec![0]);
        assert_eq!(parse_semver(""), vec![0]); // "".split('.') → [""] → 0
        // 溢出同样记 0 (对齐 Swift Int(...) ?? 0)
        assert_eq!(parse_semver("99999999999999999999.1"), vec![0, 1]);
    }

    #[test]
    fn newer_detection() {
        assert!(is_newer_semver("1.2.4", "1.2.3"));
        assert!(is_newer_semver("1.3", "1.2.9"));
        assert!(is_newer_semver("2.0", "1.9.9"));
        assert!(is_newer_semver("v1.0.1", "1.0.0"));
    }

    #[test]
    fn not_newer_when_equal_or_older() {
        assert!(!is_newer_semver("1.2.3", "1.2.3"));
        assert!(!is_newer_semver("1.2.3", "1.2.4"));
        assert!(!is_newer_semver("1.2", "1.2.0")); // 缺段 = 0, 相等
        assert!(!is_newer_semver("", "1.0.0"));
        assert!(!is_newer_semver("abc", "1.0.0"));
    }

    #[test]
    fn missing_segments_compare_as_zero() {
        // "1.2.0.1" vs "1.2": 第 4 段 1 > 0 → 更新
        assert!(is_newer_semver("1.2.0.1", "1.2"));
        // "1.2" vs "1.2.0.1": 反过来 → 不更新
        assert!(!is_newer_semver("1.2", "1.2.0.1"));
    }
}