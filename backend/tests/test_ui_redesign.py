"""v3.2.0 Liquid Glass Spatial Console contracts: floating glass capsule dock,
gliding refractive lens (glass.js), cursor specular rim tracking, liquid droplet
switches, ambient light mesh, symmetrical 2x2/6+6 Bento grids, Smart Triage,
Smart Presets, Actionable Cmd+K, mobile floating bottom dock, and strict CSP."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
STATIC = ROOT / "backend" / "static"
STYLE = STATIC / "app" / "style"
VIEWS = STATIC / "app" / "views"
LIB = STATIC / "app" / "lib"


def test_liquid_glass_tokens_and_ambient_canvas_without_olive_legacy():
    tokens = (STYLE / "tokens.css").read_text(encoding="utf-8")
    field = (STYLE / "field.css").read_text(encoding="utf-8")
    auth = (STYLE / "auth.css").read_text(encoding="utf-8")
    html = (STATIC / "index.html").read_text(encoding="utf-8")

    # Liquid Glass translucent surface & ambient light tokens
    assert "--glass-lens:" in tokens
    assert "--shadow-glass:" in tokens
    assert "--mesh-a:" in tokens
    assert "--spring:" in tokens
    assert "--accent: #007aff;" in tokens
    assert "--accent: #0a84ff;" in tokens

    # No legacy olive/paper palette leaks anywhere in CSS or favicon
    legacy_colors = ("#f2f2ea", "#141a11", "#d4f56a", "#536041", "#38452e", "#647442", "--lime")
    for text in (field, auth, html):
        for color in legacy_colors:
            assert color not in text, f"legacy olive token leaked: {color}"

    # field.css should not override :root or [data-theme="dark"] theme variables
    assert ":root {" not in field
    assert "background-color: var(--glass-pill);" in field


def test_floating_glass_dock_gliding_lens_and_bento_symmetry():
    field = (STYLE / "field.css").read_text(encoding="utf-8")
    components = (STYLE / "components.css").read_text(encoding="utf-8")
    base = (STYLE / "base.css").read_text(encoding="utf-8")
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    glass_js = (LIB / "glass.js").read_text(encoding="utf-8")
    main_js = (STATIC / "app" / "main.js").read_text(encoding="utf-8")
    dom_js = (LIB / "dom.js").read_text(encoding="utf-8")

    # Floating centered glass capsule dock + gliding lens + WebGL2 liquid prism wave
    assert 'import "./lib/glass.js";' in main_js
    assert 'mountLens("#dash-nav"' in glass_js
    assert 'mountLens("#client-tabs"' in glass_js
    assert "initSpecularAndTilt" in glass_js
    assert "initDropletSwitches" in glass_js
    assert "initLiquidRipples" in glass_js
    assert "initMetricRoll" in glass_js
    theme_js = (LIB / "theme.js").read_text(encoding="utf-8")
    sweep_dir = LIB / "sweep"
    for fname in ("engine.js", "dom-snapshot.js", "glass-gather.js", "glass-wave-model.js", "glass-wave-renderer.js", "glass-sweep.js"):
        assert (sweep_dir / fname).is_file(), f"missing sweep engine module: {fname}"
    sweep_js = (sweep_dir / "glass-sweep.js").read_text(encoding="utf-8")
    wave_renderer_js = (sweep_dir / "glass-wave-renderer.js").read_text(encoding="utf-8")
    assert "sweepPage" in theme_js
    assert "sweepFrom" in theme_js
    assert "warmSweep" in theme_js
    assert "#version 300 es" in wave_renderer_js
    assert "this.canvas = canvas" in wave_renderer_js
    assert "document.createElement('style')" not in sweep_js
    assert "html[data-sweep]::view-transition" in field
    assert "view-transition-name: sweep-band" in field
    assert "zp-vt-peel" not in field
    assert "topbar-controls" in html
    assert 'class="btn primary small" id="btn-probe"' in html
    assert "action-sep" in html
    assert "logout-pill" in html
    assert "zp-aurora-drift" in field
    assert "zp-num-roll" in field
    assert "zp-ripple-out" in field
    assert "theme-ic-sun" in html
    assert "theme-ic-moon" in html
    assert '<span class="glass-lens" aria-hidden="true"></span>' in html
    assert ".glass-lens.traveling" in field
    assert ".switch.droplet-flip" in field

    # 12-column Bento grid with logical order + symmetrical 2x2 Panel Settings & 6+6 Diag/Devices
    assert "grid-template-columns: repeat(12, minmax(0, 1fr));" in field
    assert "#sec-nodes { order: 5; }" in field
    assert "#connection-field { order: 6; }" in field
    assert "#sec-subs { grid-column: 1 / 7;" in field
    assert "#sec-wireguard { grid-column: 7 / 13;" in field
    assert "#diag-card { grid-column: 1 / 7;" in field
    assert "#unlock-card { grid-column: 7 / 13;" in field
    assert "#sec-panel > .grid" in field
    assert "grid-template-columns: repeat(2, minmax(0, 1fr));" in field

    # Living topology motion & tactile copy feedback
    assert "@keyframes zp-wire-flow" in field
    assert "@keyframes zp-dot-ripple" in field
    assert "@keyframes zp-panel-in" in field
    assert ".btn.copied" in field
    assert 'activeBtn.classList.add("copied")' in dom_js

    # Mobile iOS-style floating glass bottom pill bar & top-right toast
    assert "env(safe-area-inset-bottom" in field
    assert "grid-template-columns: repeat(5, minmax(0, 1fr));" in field
    assert "top: 68px; right: 20px;" in components
    assert "transition: background" not in base


def test_smart_triage_module_and_html_mount():
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    triage_js = (VIEWS / "triage.js").read_text(encoding="utf-8")
    dash_js = (VIEWS / "dashboard.js").read_text(encoding="utf-8")
    workspace_js = (VIEWS / "workspace.js").read_text(encoding="utf-8")

    assert '<div id="smart-triage"' in html
    assert 'import { renderTriage } from "./triage.js";' in dash_js
    assert "renderTriage();" in dash_js
    assert '"#smart-triage"' in workspace_js
    assert "totp_enabled === false" in triage_js
    assert "leastPing" in triage_js


def test_smart_network_presets_with_90s_rollback_guard():
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    traffic_js = (VIEWS / "traffic.js").read_text(encoding="utf-8")

    assert 'id="adv-presets"' in html
    assert 'id="adv-expert-details"' in html
    assert "PRESET_ICONS" in traffic_js
    for preset_id in ("balanced", "anti-qos", "stealth", "multi-ha"):
        assert f'id: "{preset_id}"' in traffic_js
    assert "require_confirmation = true" in traffic_js
    assert "confirmation_timeout = 90" in traffic_js
    assert "applyNetworkPreset" in traffic_js


def test_actionable_command_palette_and_strict_csp():
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    workspace_js = (VIEWS / "workspace.js").read_text(encoding="utf-8")
    triage_js = (VIEWS / "triage.js").read_text(encoding="utf-8")
    glass_js = (LIB / "glass.js").read_text(encoding="utf-8")

    assert "QUICK_COMMANDS" in workspace_js
    for cmd_id in ("probe", "diag", "copy-clash", "copy-singbox", "theme", "apply", "update", "auto-dest"):
        assert f'id: "{cmd_id}"' in workspace_js
    assert '"ArrowDown"' in workspace_js
    assert '"ArrowUp"' in workspace_js
    assert '"Enter"' in workspace_js
    assert '<a href="#' in workspace_js

    # Zero inline style= or onclick= attributes in index.html or JS templates
    assert not re.search(r"\bstyle\s*=", html)
    assert not re.search(r"\bonclick\s*=", html, re.IGNORECASE)
    for js_text in (triage_js, workspace_js, glass_js):
        assert 'style="' not in js_text
        assert 'onclick="' not in js_text

    # All HTML IDs remain unique
    ids = re.findall(r'\bid="([^"]+)"', html)
    assert len(ids) == len(set(ids)), "duplicate HTML id detected"
