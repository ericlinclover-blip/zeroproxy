"""v3.2.0 Liquid Glass Spatial Console contracts: floating glass capsule dock,.
gliding refractive lens (glass.js), cursor specular rim tracking, liquid droplet
switches, ambient light mesh, symmetrical 2x2/6+6 Bento grids, Smart Triage,
Smart Presets, Actionable Cmd+K, mobile floating bottom dock, and strict CSP.
"""
import re
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
STATIC = ROOT / "backend" / "static"
STYLE = STATIC / "app" / "style"
VIEWS = STATIC / "app" / "views"
LIB = STATIC / "app" / "lib"


def test_device_online_count_single_metric() -> Any:  # noqa: ANN401
    """三处设备计数统一到「在线」口径。."""
    clients_js = (VIEWS / "clients.js").read_text(encoding="utf-8")
    dash_js = (VIEWS / "dashboard.js").read_text(encoding="utf-8")
    # 导航徽章 (#nav-clients) 必须基于 dev.online (在线), 不得拿 dev.on (已接管) 冒充。
    m = re.search(r"nav\.textContent = dev\.count \? `\$\{(dev\.\w+)", clients_js)
    assert m is not None, "找不到 #nav-clients 徽章赋值"  # noqa: S101
    assert m.group(1) == "dev.online", f"导航徽章应基于 dev.online (在线口径), 实为 {m.group(1)}"  # noqa: S101
    # 网络概况 (#summary-devices) 基于 ds.online —— 与导航徽章同源。
    assert "ds.online" in dash_js, "网络概况应基于 ds.online"  # noqa: S101
    # 设备页明细仍分列「已接管 / 在线 / 共」(各自显式标注), 其中「在线」一项与上两处同源。
    assert "dev.online" in clients_js, "设备页在线计数应基于 dev.online"  # noqa: S101


def test_every_workspace_section_has_order_rule() -> Any:  # noqa: ANN401
    """每个工作区的 section 都必须有 order 规则, 否则默认 order:0 会把页眉顶出视口。.

    .main 是 grid, .dash-topbar (工作区页眉) 是 order:1; 没写 order 的 section
    落在 order:0 —— 排在页眉之前, 切工作区后页眉沉到板块下方 (P3 实测:
    分流 1287px / 维护 1972px, 页眉不可见)。新增 section 忘了写 order 即红。
    """
    ws = (VIEWS / "workspace.js").read_text(encoding="utf-8")
    blocks = re.findall(r"ids: \[([^\]]+)\]", ws)
    assert len(blocks) == 5, "WORKSPACES 应有 5 个工作区的 ids 列表"  # noqa: S101, PLR2004
    section_ids = [s.strip().strip("\"'") for b in blocks for s in b.split(",") if s.strip()]
    assert len(section_ids) >= 15, f"WORKSPACES section 数异常: {len(section_ids)}"  # noqa: S101, PLR2004
    css = (STYLE / "field.css").read_text(encoding="utf-8") + "\n" \
        + (STYLE / "components.css").read_text(encoding="utf-8")
    rules = re.findall(r"([^{}]+)\{([^{}]*)\}", css)
    for sid in section_ids:
        hit = any(
            re.search(rf"(?:#|\.)?{re.escape(sid)}\b", sel) and re.search(r"\border\s*:", body)
            for sel, body in rules
        )
        assert hit, f"section #{sid} 没有 order 规则 —— 会落到默认 order:0, 把页眉顶出视口"  # noqa: S101


def test_connection_field_caption_has_no_orphan_number() -> Any:  # noqa: ANN401
    """板块 caption 不带孤零零的「01」—— 内部 hop 编号 01/02/03 才是真实连接顺序。.

    春丽线上反馈: 「CONNECTION FIELD / 01」与同区块内 hop 的 01/02/03 两套编号
    撞车 (一个像章节号、一个是跳数), 且全站没有第二个「/ 02」可配对。
    """
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    m = re.search(r'<div class="field-caption"><span>([^<]+)</span>', html)
    assert m is not None, "找不到 field-caption"  # noqa: S101
    assert m.group(1).strip() == "CONNECTION FIELD", f"caption 应为纯名称, 实为 {m.group(1)!r}"  # noqa: S101
    # 三跳顺序编号保留 —— 那是真实顺序 (CLIENT → ENTRY → EGRESS)。
    assert "01 / CLIENT" in html, "hop 01 编号丢失"  # noqa: S101
    assert "02 / ENTRY" in html, "hop 02 编号丢失"  # noqa: S101
    assert "03 / EGRESS" in html, "hop 03 编号丢失"  # noqa: S101


def test_diag_card_caches_last_results_and_runs_all() -> Any:  # noqa: ANN401
    """诊断卡缓存回显 + 「全部运行」串联三入口 + 无缓存空状态引导 (P4)。."""
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    assert 'id="btn-diag-all"' in html  # noqa: S101
    diag_js = (VIEWS / "diag.js").read_text(encoding="utf-8")
    # 三个入口收敛为可 await 的具名函数, 「全部运行」按顺序串联。
    assert "async function runDiagnose()" in diag_js  # noqa: S101
    assert "async function runProbe()" in diag_js  # noqa: S101
    assert "async function runUnlockProbe()" in diag_js  # noqa: S101
    assert "diagAllBtn.onclick" in diag_js  # noqa: S101
    # 缓存渲染: renderChecks 带 cached 标记; 缓存字段来自 /api/dashboard 载荷。
    assert "function renderChecks(res, cached" in diag_js  # noqa: S101
    assert "last_diagnose" in diag_js  # noqa: S101
    assert "last_panel_probe" in diag_js  # noqa: S101
    # 无缓存时给引导文案, 不留白。
    assert "还没运行过诊断" in diag_js  # noqa: S101
    assert "还没运行过节点探测" in diag_js  # noqa: S101
    # dashboard 重绘不再盲清空诊断卡, 改走缓存渲染。
    dash_js = (VIEWS / "dashboard.js").read_text(encoding="utf-8")
    assert "renderCachedDiag" in dash_js  # noqa: S101
    assert '$("#diag-list").innerHTML = "";' not in dash_js  # noqa: S101
    # 后端: dashboard 载荷带两个缓存字段; diagnose/repair/probe 都持久化。
    routes = ROOT / "backend" / "zeroproxy" / "routes"
    panel_py = (routes / "panel.py").read_text(encoding="utf-8")
    assert 'body["last_diagnose"]' in panel_py  # noqa: S101
    assert 'body["last_panel_probe"]' in panel_py  # noqa: S101
    diag_py = (routes / "diagnostics.py").read_text(encoding="utf-8")
    # Wave B2 收敛后三处持久化都走 config.mutate_state(st.update(...)) ——
    # 文本钉跟着换: diagnose 落 last_diagnose, repair 复检落 last_diagnose,
    # probe 落 last_panel_probe。
    assert "last_diagnose=result" in diag_py  # noqa: S101
    assert "last_diagnose=_diagnose_result(checks)" in diag_py  # noqa: S101
    assert "last_panel_probe=body" in diag_py  # noqa: S101


def test_routing_page_unified_save_state_and_preview_filter() -> Any:  # noqa: ANN401
    """分流页: 保存模型统一 (可感知的已保存/未保存) + 预览结果筛选 (P5)。."""
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    # 预览结果筛选栏 (有结果才显示) 与自定义规则面板内的状态行。
    assert 'id="route-preview-filter-bar"' in html  # noqa: S101
    assert 'id="cr-draft-state"' in html  # noqa: S101
    traffic_js = (VIEWS / "traffic.js").read_text(encoding="utf-8")
    # 脏判定唯一口径 customRulesDirty(): 规范化内容 vs 服务器快照;
    # 状态行、保存按钮可用性、卡头汇总、预览载荷四处同源, 口径不漂移。
    assert "function customRulesDirty()" in traffic_js  # noqa: S101
    assert "function refreshCustomRulesState()" in traffic_js  # noqa: S101
    assert "btnSave.disabled = !dirty || customRulesSaving" in traffic_js  # noqa: S101
    assert "自定义规则尚未保存" in traffic_js  # noqa: S101
    # 无改动时保存按钮禁用 (省一次无谓的 analyze 往返)。
    assert "if (customRulesSaving || !customRulesDirty()) return;" in traffic_js  # noqa: S101
    assert "if (customRulesDirty()) payload.custom_rules = readCustomRules();" in traffic_js  # noqa: S101
    # 旧的 dataset.dirty 批量检查已被单一口径取代。
    assert "Object.keys(mapIds)" not in traffic_js  # noqa: S101
    # 预览筛选: 结果存 previewRows, 筛选框输入驱动 renderPreviewRows。
    assert "const renderPreviewRows = () =>" in traffic_js  # noqa: S101
    assert 'filterInput?.addEventListener("input", renderPreviewRows)' in traffic_js  # noqa: S101
    assert "previewRows = result.rows;" in traffic_js  # noqa: S101
    css = (STYLE / "components.css").read_text(encoding="utf-8")
    assert ".cr-dirty" in css  # noqa: S101


def test_liquid_glass_tokens_and_ambient_canvas_without_olive_legacy() -> Any:  # noqa: ANN401
    """test_liquid_glass_tokens_and_ambient_canvas_without_olive_legacy。."""
    tokens = (STYLE / "tokens.css").read_text(encoding="utf-8")
    field = (STYLE / "field.css").read_text(encoding="utf-8")
    auth = (STYLE / "auth.css").read_text(encoding="utf-8")
    html = (STATIC / "index.html").read_text(encoding="utf-8")

    # Liquid Glass translucent surface & ambient light tokens
    assert "--glass-lens:" in tokens  # noqa: S101
    assert "--shadow-glass:" in tokens  # noqa: S101
    assert "--mesh-a:" in tokens  # noqa: S101
    assert "--spring:" in tokens  # noqa: S101
    assert "--accent: #007aff;" in tokens  # noqa: S101
    assert "--accent: #0a84ff;" in tokens  # noqa: S101

    # No legacy olive/paper palette leaks anywhere in CSS or favicon
    legacy_colors = ("#f2f2ea", "#141a11", "#d4f56a", "#536041", "#38452e", "#647442", "--lime")
    for text in (field, auth, html):
        for color in legacy_colors:
            assert color not in text, f"legacy olive token leaked: {color}"  # noqa: S101

    # field.css should not override :root or [data-theme="dark"] theme variables
    assert ":root {" not in field  # noqa: S101
    assert "background-color: var(--glass-pill);" in field  # noqa: S101


def test_floating_glass_dock_gliding_lens_and_bento_symmetry() -> Any:  # noqa: ANN401, PLR0915
    """test_floating_glass_dock_gliding_lens_and_bento_symmetry。."""
    field = (STYLE / "field.css").read_text(encoding="utf-8")
    components = (STYLE / "components.css").read_text(encoding="utf-8")
    base = (STYLE / "base.css").read_text(encoding="utf-8")
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    glass_js = (LIB / "glass.js").read_text(encoding="utf-8")
    main_js = (STATIC / "app" / "main.js").read_text(encoding="utf-8")
    dom_js = (LIB / "dom.js").read_text(encoding="utf-8")

    # Floating centered glass capsule dock + gliding lens + WebGL2 liquid prism wave
    assert 'import "./lib/glass.js";' in main_js  # noqa: S101
    assert 'mountLens("#dash-nav"' in glass_js  # noqa: S101
    assert 'mountLens("#client-tabs"' in glass_js  # noqa: S101
    assert "initSpecularAndTilt" in glass_js  # noqa: S101
    assert "initDropletSwitches" in glass_js  # noqa: S101
    assert "initLiquidRipples" in glass_js  # noqa: S101
    assert "initMetricRoll" in glass_js  # noqa: S101
    theme_js = (LIB / "theme.js").read_text(encoding="utf-8")
    sweep_dir = LIB / "sweep"
    for fname in ("engine.js", "dom-snapshot.js", "glass-gather.js", "glass-wave-model.js", "glass-wave-renderer.js", "glass-sweep.js"):
        assert (sweep_dir / fname).is_file(), f"missing sweep engine module: {fname}"  # noqa: S101
    sweep_js = (sweep_dir / "glass-sweep.js").read_text(encoding="utf-8")
    wave_renderer_js = (sweep_dir / "glass-wave-renderer.js").read_text(encoding="utf-8")
    assert "sweepPage" in theme_js  # noqa: S101
    assert "sweepFrom" in theme_js  # noqa: S101
    assert "warmSweep" in theme_js  # noqa: S101
    assert "WAVE_TUNE" in theme_js  # noqa: S101
    assert "PALETTE_TO_DARK" in theme_js  # noqa: S101
    assert "PALETTE_TO_LIGHT" in theme_js  # noqa: S101
    assert "#version 300 es" in wave_renderer_js  # noqa: S101
    assert "this.canvas = canvas" in wave_renderer_js  # noqa: S101
    assert "document.createElement('style')" not in sweep_js  # noqa: S101
    assert "html[data-sweep]::view-transition" in field  # noqa: S101
    assert "view-transition-name: sweep-band" in field  # noqa: S101
    assert "zp-vt-peel" not in field  # noqa: S101
    assert "topbar-controls" in html  # noqa: S101
    assert 'class="btn primary small" id="btn-probe"' in html  # noqa: S101
    assert "action-sep" in html  # noqa: S101
    assert "logout-pill" in html  # noqa: S101
    assert "zp-aurora-drift" in field  # noqa: S101
    assert "zp-num-roll" in field  # noqa: S101
    assert "zp-ripple-out" in field  # noqa: S101
    assert "theme-ic-sun" in html  # noqa: S101
    assert "theme-ic-moon" in html  # noqa: S101
    assert '<span class="glass-lens" aria-hidden="true"></span>' in html  # noqa: S101
    assert ".glass-lens.traveling" in field  # noqa: S101
    assert ".switch.droplet-flip" in field  # noqa: S101

    # 12-column Bento grid with Wave 1 honest order (verdict -> field -> nodes) + symmetrical 2x2 Panel Settings & 6+6 Diag/Devices
    assert "grid-template-columns: repeat(12, minmax(0, 1fr));" in field  # noqa: S101
    assert "#network-summary { order: 3; }" in field  # noqa: S101
    assert "#connection-field { order: 7; }" in field  # noqa: S101
    assert "#sec-nodes { order: 8; }" in field  # noqa: S101
    assert "#sec-subs { grid-column: 1 / 7;" in field  # noqa: S101
    assert "#sec-wireguard { grid-column: 7 / 13;" in field  # noqa: S101
    assert "#diag-card { grid-column: 1 / 7;" in field  # noqa: S101
    assert "#unlock-card { grid-column: 7 / 13;" in field  # noqa: S101
    assert "#sec-panel > .grid" in field  # noqa: S101
    assert "grid-template-columns: repeat(2, minmax(0, 1fr));" in field  # noqa: S101

    # Living topology motion & tactile copy feedback
    assert "@keyframes zp-wire-flow" in field  # noqa: S101
    assert "@keyframes zp-dot-ripple" in field  # noqa: S101
    assert "@keyframes zp-panel-in" in field  # noqa: S101
    assert ".btn.copied" in field  # noqa: S101
    assert 'activeBtn.classList.add("copied")' in dom_js  # noqa: S101

    # Mobile iOS-style floating glass bottom pill bar & top-right toast
    assert "env(safe-area-inset-bottom" in field  # noqa: S101
    assert "grid-template-columns: repeat(5, minmax(0, 1fr));" in field  # noqa: S101
    assert "top: 68px; right: 20px;" in components  # noqa: S101
    assert "transition: background" not in base  # noqa: S101


def test_smart_triage_module_and_html_mount() -> Any:  # noqa: ANN401
    """test_smart_triage_module_and_html_mount。."""
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    triage_js = (VIEWS / "triage.js").read_text(encoding="utf-8")
    dash_js = (VIEWS / "dashboard.js").read_text(encoding="utf-8")
    workspace_js = (VIEWS / "workspace.js").read_text(encoding="utf-8")

    assert '<div id="smart-triage"' in html  # noqa: S101
    assert 'import { renderTriage } from "./triage.js";' in dash_js  # noqa: S101
    assert "renderTriage();" in dash_js  # noqa: S101
    assert '"#smart-triage"' in workspace_js  # noqa: S101
    assert "security?.totp?.enabled" in triage_js  # noqa: S101
    assert "update_available" in triage_js  # noqa: S101
    assert "leastPing" in triage_js  # noqa: S101


def test_smart_network_presets_with_90s_rollback_guard() -> Any:  # noqa: ANN401
    """test_smart_network_presets_with_90s_rollback_guard。."""
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    traffic_js = (VIEWS / "traffic.js").read_text(encoding="utf-8")

    assert 'id="adv-presets"' in html  # noqa: S101
    assert 'id="adv-expert-details"' in html  # noqa: S101
    assert "PRESET_ICONS" in traffic_js  # noqa: S101
    for preset_id in ("balanced", "anti-qos", "stealth", "multi-ha"):
        assert f'id: "{preset_id}"' in traffic_js  # noqa: S101
    assert "require_confirmation = true" in traffic_js  # noqa: S101
    assert "confirmation_timeout = 90" in traffic_js  # noqa: S101
    assert "applyNetworkPreset" in traffic_js  # noqa: S101


def test_actionable_command_palette_and_strict_csp() -> Any:  # noqa: ANN401
    """test_actionable_command_palette_and_strict_csp。."""
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    workspace_js = (VIEWS / "workspace.js").read_text(encoding="utf-8")
    triage_js = (VIEWS / "triage.js").read_text(encoding="utf-8")
    glass_js = (LIB / "glass.js").read_text(encoding="utf-8")

    assert "QUICK_COMMANDS" in workspace_js  # noqa: S101
    for cmd_id in ("probe", "diag", "copy-clash", "copy-singbox", "theme", "apply", "update", "auto-dest"):
        assert f'id: "{cmd_id}"' in workspace_js  # noqa: S101
    assert '"ArrowDown"' in workspace_js  # noqa: S101
    assert '"ArrowUp"' in workspace_js  # noqa: S101
    assert '"Enter"' in workspace_js  # noqa: S101
    assert '<a href="#' in workspace_js  # noqa: S101

    # Zero inline style= or onclick= attributes in index.html or JS templates
    assert not re.search(r"\bstyle\s*=", html)  # noqa: S101
    assert not re.search(r"\bonclick\s*=", html, re.IGNORECASE)  # noqa: S101
    for js_text in (triage_js, workspace_js, glass_js):
        assert 'style="' not in js_text  # noqa: S101
        assert 'onclick="' not in js_text  # noqa: S101

    # All HTML IDs remain unique
    ids = re.findall(r'\bid="([^"]+)"', html)
    assert len(ids) == len(set(ids)), "duplicate HTML id detected"  # noqa: S101


def test_kpi_diff_render_guard() -> Any:  # noqa: ANN401
    """KPI 卡片 innerHTML 整块重建走 setHtml 签名守卫 (Wave B2-4 最小试点)。."""
    dom_js = (LIB / "dom.js").read_text(encoding="utf-8")
    status_js = (VIEWS / "status.js").read_text(encoding="utf-8")
    api_js = (LIB / "api.js").read_text(encoding="utf-8")

    # 守卫本体: WeakMap 签名缓存 + 导出
    assert "export function setHtml" in dom_js  # noqa: S101
    assert "new WeakMap()" in dom_js  # noqa: S101

    # renderKpis 内 6 个 innerHTML 块全走 setHtml, 不再有无守卫的裸写
    kpis = status_js.split("export function renderKpis()")[1].split("export function renderSidebar()")[0]
    guarded_blocks = 6
    assert kpis.count("setHtml(") == guarded_blocks  # noqa: S101
    assert ".innerHTML" not in kpis  # noqa: S101
    # 只在 eg / eg-sub 真被重建时重绑复制按钮 (守卫跳过时旧按钮的 onclick 还挂着)
    assert "if (wroteEg || wroteSub) bindIpCopy" in status_js  # noqa: S101
    # 延迟迷你折线以 ms 全序列为签名 (均值相同不保证 ms 相同), 不用均值
    spark = status_js.split("function renderLatSpark(ms)")[1].split("export async function runProbe")[0]
    assert "_sparkSig" in spark  # noqa: S101
    assert "JSON.stringify(ms)" in spark  # noqa: S101

    # #dash-state 有两个写入方 (renderKpis 与 markDisconnected), 必须共享同一缓存,
    # 否则重连后 renderKpis 判「签名相同」跳过写入, 药丸停在「连接中断」。
    assert re.search(r'import \{[^}]*setHtml[^}]*\} from "\.\./lib/dom\.js"', status_js)  # noqa: S101
    assert re.search(r'import \{[^}]*setHtml[^}]*\} from "\./dom\.js"', api_js)  # noqa: S101
    # 切片边界取到下一个顶层 doc 注释 / export, 不受函数体内嵌套块影响;
    # 显式断言钉住函数体起点, 防切片变空串让下面的否定断言真空通过。
    mark = re.split(r"\n(?=/\*\*|export\b)", api_js.split("export function markDisconnected")[1])[0]
    assert 'const st = $("#dash-state")' in mark  # noqa: S101
    assert "setHtml(st," in mark  # noqa: S101
    assert "esc(msg" in mark  # noqa: S101
    assert ".innerHTML" not in mark  # noqa: S101


def test_wave1_honest_kpi_ai_noise_reduction_and_mobile_clearance() -> Any:  # noqa: ANN401
    """Wave 1 (F1/F7/F14 + 连接场 AI 可视化升级) 契约守卫。."""
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    status_js = (VIEWS / "status.js").read_text(encoding="utf-8")
    dash_js = (VIEWS / "dashboard.js").read_text(encoding="utf-8")
    field_ai_js = (VIEWS / "field-ai.js").read_text(encoding="utf-8")
    field_css = (STYLE / "field.css").read_text(encoding="utf-8")

    # F1: KPI 1 改为握手通过数, 不再用「全部启用」冒充可用
    assert '<div class="k-lab">握手通过</div>' in html  # noqa: S101
    assert "全部握手失败" in status_js  # noqa: S101
    assert "全部启用" not in status_js  # noqa: S101
    assert "节点握手失败 · 当前不可用" in dash_js  # noqa: S101

    # F7 + Eric 可视化升级 + v5.4.12 融合神经路径重构
    for elem_id in (
        "field-topology", "field-ai-hub", "field-neurons", "field-entry-ring",
        "field-ai-pulse", "field-ai-trend", "field-ai-contrib", "field-ai-rate",
    ):
        assert f'id="{elem_id}"' in html  # noqa: S101
    assert 'class="field-wires"' not in html  # noqa: S101  # v5.4.12 彻底删除悬浮虚线弧
    assert "body.qualified === true" in field_ai_js  # noqa: S101
    assert "drawBrokenSynapse" in field_ai_js  # noqa: S101
    assert "drawCoreHub" in field_ai_js  # noqa: S101
    assert "measureGraph" in field_ai_js  # noqa: S101
    assert "影子评估中" in field_ai_js  # noqa: S101
    assert "if (!reduced && sf > 0)" in field_ai_js  # noqa: S101
    assert "Math.random()" not in field_ai_js  # noqa: S101  # 零随机假放电
    field_js = (VIEWS / "field.js").read_text(encoding="utf-8")
    assert "function renderNeurons(" in field_js  # noqa: S101

    # F14: 390px 底部安全留白与滚动内边距
    assert "scroll-padding-bottom:" in field_css  # noqa: S101
    assert "#sec-sys .kv" in field_css  # noqa: S101
