"""Windows 客户端 UI 的确定性内环守卫 (2026-12-26 拖放遮罩卡死教训)。.

背景: `#drop-overlay { display:flex }` (作者样式, ID 选择器) 无条件盖过
UA 样式表的 `[hidden] { display:none }`, app.js 的 `.hidden` 开关全部失效 ——
拖放遮罩一出现就再也不消失, 重启应用也不管用 (静态级联问题, 非瞬态状态)。
同根因波及 #toast / #update-banner / .paste-row / #connected-capsule /
#standby-pill 共 6 个元素。

修复: styles.css 全局 `[hidden] { display:none !important }` + app.js
拖拽心跳看门狗 (WebView2 drag-leave 不保证送达的兜底)。

本测试防三件事回退:
1. 全局 [hidden] 规则被删 / 弱化 (丢了 !important 就又能被作者 display 盖掉);
2. #drop-overlay 弃用 hidden 属性机制 (规则孤儿化);
3. app.js 拖拽处理丢了看门狗或 drag-over 保活 (drag-leave 缺席即复发卡死)。

行为级验证 (真实浏览器 18 项) 在 scripts/windows_drop_check.cjs, 本地跑。
"""
from __future__ import annotations

import re
from pathlib import Path

WINDOWS = Path(__file__).resolve().parents[2] / "windows"
UI = WINDOWS / "ui"


def _read(name: str) -> str:
    path = UI / name
    assert path.exists(), f"缺少 {path}"  # noqa: S101
    return path.read_text(encoding="utf-8")


def test_global_hidden_rule_wins_over_author_display() -> None:
    """styles.css 必须有全局 [hidden]{display:none !important}.

    关键: 没有它, 任何作者 display 声明 (ID/类选择器) 都能盖掉 hidden 属性。
    注意: 注释里也出现 [hidden]{display:none} 字样, 故遍历所有匹配取并集判断。
    """
    css = _read("styles.css")
    matches = re.findall(r"\[hidden\]\s*\{([^}]*)\}", css)
    assert matches, "styles.css 缺少 [hidden] 全局规则 (拖放遮罩卡死的根因修复)"  # noqa: S101
    ok = any(
        re.search(r"display:\s*none", body) and "!important" in body for body in matches
    )
    assert ok, (  # noqa: S101
        "所有 [hidden] 规则中必须有一条 display:none + !important —— "
        "否则 #drop-overlay{display:flex} 这类作者样式又能盖掉它, hidden 开关再次失效"
    )


def test_drop_overlay_still_uses_hidden_attribute() -> None:
    """#drop-overlay 必须继续用 hidden 属性做显隐开关 (全局规则的保护对象)。."""
    html = _read("index.html")
    assert re.search(r'id="drop-overlay"[^>]*\bhidden\b', html), (  # noqa: S101
        "#drop-overlay 不再使用 hidden 属性 —— 全局 [hidden] 规则失去保护对象, "
        "若改为 class 显隐请同步更新本测试"
    )


def test_drag_drop_handlers_have_watchdog() -> None:
    """app.js 拖拽处理必须保留: drag-over 保活 + 静默看门狗 + blur 兜底 + Esc 即时收幕.

    WebView2 (Windows) 的 drag-leave 不保证送达, 少了看门狗即复发『遮罩卡死』。
    """
    js = _read("app.js")
    for evt in ("tauri://drag-enter", "tauri://drag-leave", "tauri://drag-drop"):
        assert evt in js, f"app.js 缺少 {evt} 事件接线"  # noqa: S101
    assert "tauri://drag-over" in js, "app.js 缺少 drag-over 保活 (看门狗的计时来源)"  # noqa: S101
    assert re.search(r"setInterval\(", js), "app.js 缺少拖拽静默看门狗 (setInterval 心跳)"  # noqa: S101
    assert re.search(r'addEventListener\(\s*"blur"', js), "app.js 缺少窗口 blur 收幕兜底"  # noqa: S101
    assert re.search(r'addEventListener\(\s*"keydown"', js), "app.js 缺少 Esc keydown 收幕 (drag-leave/drop 缺席的直接退路)"  # noqa: S101
    assert '"Escape"' in js, "app.js Esc 处理缺少按键判定"  # noqa: S101
