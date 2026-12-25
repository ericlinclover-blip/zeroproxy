//! ConnectionPhase —— 移植自 AppModels.swift L4-57。
//! 连接状态机 (纯逻辑): 状态枚举 + isActive/isBusy 判定 + 中文文案表。
//! 英文文案在 UI 层 i18n (ui/i18n.js), 与本文件的 zh 文案一一对应。

#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub enum ConnectionPhase {
    /// 未配对 (无凭据) —— 初始档
    #[default]
    Unpaired,
    /// 已就绪 (有凭据, 未连接)
    Disconnected,
    /// 配对中
    Pairing,
    /// 连接中
    Connecting,
    /// 已连接
    Connected,
    /// 断开中
    Disconnecting,
    /// 自愈中 (网络切换/内核掉落后的无感重连)
    Reconnecting,
    /// 错误 (携带用户可读信息)
    Error(String),
}

impl ConnectionPhase {
    /// Mac: connected / reconnecting 为 active。
    pub fn is_active(&self) -> bool {
        matches!(self, ConnectionPhase::Connected | ConnectionPhase::Reconnecting)
    }

    /// Mac: pairing / connecting / disconnecting / reconnecting 为 busy。
    pub fn is_busy(&self) -> bool {
        matches!(
            self,
            ConnectionPhase::Pairing
                | ConnectionPhase::Connecting
                | ConnectionPhase::Disconnecting
                | ConnectionPhase::Reconnecting
        )
    }

    /// 主文案 (zh, 与 AppModels.swift L32-44 一致)。
    pub fn headline(&self) -> &'static str {
        match self {
            ConnectionPhase::Unpaired => "轻触连接你的网络",
            ConnectionPhase::Disconnected => "已就绪",
            ConnectionPhase::Pairing => "正在建立专属加密通道…",
            ConnectionPhase::Connecting => "正在接入最优线路…",
            ConnectionPhase::Connected => "安全加密已开启",
            ConnectionPhase::Disconnecting => "正在平稳断开…",
            ConnectionPhase::Reconnecting => "网络变化，无感自愈中…",
            ConnectionPhase::Error(_) => "连接需要关注",
        }
    }

    /// 副文案 (zh, 与 AppModels.swift L46-56 一致; Error 携带具体消息)。
    pub fn subtitle(&self) -> String {
        match self {
            ConnectionPhase::Unpaired => "零参数自动配置 · 独立设备加密凭据".to_string(),
            ConnectionPhase::Disconnected => "轻触中央开关，即刻进入通透高速网络".to_string(),
            ConnectionPhase::Pairing => "正在与服务器交换一次性设备密钥".to_string(),
            ConnectionPhase::Connecting => "自动优选最低延迟协议并接管系统流量".to_string(),
            ConnectionPhase::Connected => "全协议智能护航 · 后台静默同步".to_string(),
            ConnectionPhase::Disconnecting => "正在恢复系统原始网络设置".to_string(),
            ConnectionPhase::Reconnecting => "检测到网络切换，正在无缝重连".to_string(),
            ConnectionPhase::Error(msg) => msg.clone(),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn active_phases() {
        // 对齐 AppModelsTests.ConnectionPhaseTests
        assert!(ConnectionPhase::Connected.is_active());
        assert!(ConnectionPhase::Reconnecting.is_active());
        assert!(!ConnectionPhase::Unpaired.is_active());
        assert!(!ConnectionPhase::Disconnected.is_active());
        assert!(!ConnectionPhase::Pairing.is_active());
        assert!(!ConnectionPhase::Connecting.is_active());
        assert!(!ConnectionPhase::Disconnecting.is_active());
        assert!(!ConnectionPhase::Error("x".into()).is_active());
    }

    #[test]
    fn busy_phases() {
        assert!(ConnectionPhase::Pairing.is_busy());
        assert!(ConnectionPhase::Connecting.is_busy());
        assert!(ConnectionPhase::Disconnecting.is_busy());
        assert!(ConnectionPhase::Reconnecting.is_busy());
        assert!(!ConnectionPhase::Connected.is_busy());
        assert!(!ConnectionPhase::Disconnected.is_busy());
        assert!(!ConnectionPhase::Unpaired.is_busy());
        assert!(!ConnectionPhase::Error("x".into()).is_busy());
    }

    #[test]
    fn error_phase_carries_message() {
        let p = ConnectionPhase::Error("内核启动失败".into());
        assert_eq!(p.headline(), "连接需要关注");
        assert_eq!(p.subtitle(), "内核启动失败");
    }

    #[test]
    fn headline_table_complete() {
        // 八个状态都有非空文案 (zh 表完整性)
        let phases = [
            ConnectionPhase::Unpaired,
            ConnectionPhase::Disconnected,
            ConnectionPhase::Pairing,
            ConnectionPhase::Connecting,
            ConnectionPhase::Connected,
            ConnectionPhase::Disconnecting,
            ConnectionPhase::Reconnecting,
            ConnectionPhase::Error("m".into()),
        ];
        for p in &phases {
            assert!(!p.headline().is_empty());
            assert!(!p.subtitle().is_empty());
        }
    }
}