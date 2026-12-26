//! 线路枚举 —— 移植自 AppModels.swift L59-102。
//! RoutingMode (三档分流) 与 TakeoverMode (接管模式) 的 wire 契约钉死:
//! - /c/sub?rules=smart|precision|global
//! - 心跳 report.mode = "system-proxy" | "tun", covered = "apps" | "full"

use serde::{Deserialize, Serialize};

#[derive(Debug, Clone, Copy, PartialEq, Eq, Default, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum RoutingMode {
    /// 智能分流 —— 国内直连 · 海外高速 (默认档)
    #[default]
    Smart,
    /// 精细专线 —— AI / 流媒体独立落地
    Precision,
    /// 全局护航 —— 全部流量加密转发
    Global,
}

impl RoutingMode {
    pub fn as_wire(&self) -> &'static str {
        match self {
            RoutingMode::Smart => "smart",
            RoutingMode::Precision => "precision",
            RoutingMode::Global => "global",
        }
    }

    pub fn title(&self) -> &'static str {
        self.localized_title("zh")
    }

    pub fn localized_title(&self, lang: &str) -> &'static str {
        if lang == "en" {
            match self {
                RoutingMode::Smart => "Smart Split",
                RoutingMode::Precision => "Precision",
                RoutingMode::Global => "Global",
            }
        } else {
            match self {
                RoutingMode::Smart => "智能分流",
                RoutingMode::Precision => "精细专线",
                RoutingMode::Global => "全局护航",
            }
        }
    }

    pub fn caption(&self) -> &'static str {
        match self {
            RoutingMode::Smart => "国内直连 · 海外高速",
            RoutingMode::Precision => "AI / 流媒体独立落地",
            RoutingMode::Global => "全部流量加密转发",
        }
    }

    pub const ALL: [RoutingMode; 3] = [
        RoutingMode::Smart,
        RoutingMode::Precision,
        RoutingMode::Global,
    ];
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Default, Serialize, Deserialize)]
pub enum TakeoverMode {
    /// 无感智能代理 (系统代理) —— 默认档 (TUN 在 W2)
    #[default]
    #[serde(rename = "smartProxy")]
    SmartProxy,
    /// 全局透明接管 (TUN, W2)
    #[serde(rename = "enhancedTun")]
    EnhancedTun,
}

impl TakeoverMode {
    /// 心跳 report.mode 字段值。
    pub fn report_mode(&self) -> &'static str {
        match self {
            TakeoverMode::SmartProxy => "system-proxy",
            TakeoverMode::EnhancedTun => "tun",
        }
    }

    /// 心跳 report.covered 字段值。
    pub fn report_covered(&self) -> &'static str {
        match self {
            TakeoverMode::SmartProxy => "apps",
            TakeoverMode::EnhancedTun => "full",
        }
    }

    pub fn title(&self) -> &'static str {
        match self {
            TakeoverMode::SmartProxy => "无感智能代理",
            TakeoverMode::EnhancedTun => "全局透明接管",
        }
    }

    pub const ALL: [TakeoverMode; 2] = [TakeoverMode::SmartProxy, TakeoverMode::EnhancedTun];
}

#[cfg(test)]
mod tests {
    use super::*;

    /// 对齐 AppModelsTests.WireEnumTests: rawValue 契约钉死。
    #[test]
    fn routing_mode_wire_values() {
        assert_eq!(serde_json::to_string(&RoutingMode::Smart).unwrap(), "\"smart\"");
        assert_eq!(
            serde_json::to_string(&RoutingMode::Precision).unwrap(),
            "\"precision\""
        );
        assert_eq!(
            serde_json::to_string(&RoutingMode::Global).unwrap(),
            "\"global\""
        );
        assert_eq!(
            serde_json::from_str::<RoutingMode>("\"smart\"").unwrap(),
            RoutingMode::Smart
        );
        assert_eq!(RoutingMode::ALL.len(), 3);
    }

    #[test]
    fn takeover_mode_wire_values() {
        assert_eq!(
            serde_json::to_string(&TakeoverMode::SmartProxy).unwrap(),
            "\"smartProxy\""
        );
        assert_eq!(
            serde_json::to_string(&TakeoverMode::EnhancedTun).unwrap(),
            "\"enhancedTun\""
        );
        assert_eq!(
            serde_json::from_str::<TakeoverMode>("\"smartProxy\"").unwrap(),
            TakeoverMode::SmartProxy
        );
        assert_eq!(TakeoverMode::SmartProxy.report_mode(), "system-proxy");
        assert_eq!(TakeoverMode::SmartProxy.report_covered(), "apps");
        assert_eq!(TakeoverMode::EnhancedTun.report_mode(), "tun");
        assert_eq!(TakeoverMode::EnhancedTun.report_covered(), "full");
        assert_eq!(TakeoverMode::ALL.len(), 2);
    }
}