"""v3.0.0 / v3.1.0 UI/UX redesign contracts: unified Linear/Vercel tokens,
full-height App Shell, 12-column Bento grid & logical hierarchy, living
topology motion, Smart Triage, Smart Network Presets, Actionable Cmd+K,
tactile copy feedback, mobile bottom nav, top-right toast, and strict CSP."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
STATIC = ROOT / "backend" / "static"
STYLE = STATIC / "app" / "style"
VIEWS = STATIC / "app" / "views"
LIB = STATIC / "app" / "lib"


def test_unified_linear_vercel_tokens_without_olive_legacy():
    tokens = (STYLE / "tokens.css").read_text(encoding="utf-8")
    field = (STYLE / "field.css").read_text(encoding="utf-8")
    auth = (STYLE / "auth.css").read_text(encoding="utf-8")
    html = (STATIC / "index.html").read_text(encoding="utf-8")

    # Unified high-contrast light & dark tokens live in tokens.css
    assert "--bg: #f6f7f9;" in tokens
    assert "--bg: #07090e;" in tokens
    assert "--sidebar-bg:" in tokens
    assert "--accent: #2563eb;" in tokens
    assert "--accent: #60a5fa;" in tokens
    assert "--field: #0b0f19;" in tokens

    # No legacy olive/paper palette leaks anywhere in CSS or favicon
    legacy_colors = ("#f2f2ea", "#141a11", "#d4f56a", "#536041", "#38452e", "#647442", "--lime")
    for text in (field, auth, html):
        for color in legacy_colors:
            assert color not in text, f"legacy olive token leaked: {color}"

    # field.css should not override :root or [data-theme="dark"] theme variables
    assert ":root {" not in field
    assert '[data-theme="dark"]' not in field


def test_full_height_app_shell_bento_hierarchy_and_motion():
    field = (STYLE / "field.css").read_text(encoding="utf-8")
    components = (STYLE / "components.css").read_text(encoding="utf-8")
    base = (STYLE / "base.css").read_text(encoding="utf-8")
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    dom_js = (LIB / "dom.js").read_text(encoding="utf-8")

    # Full-height docked sidebar App Shell on desktop dashboard
    assert 'body[data-view="view-dash"] .side' in field
    assert "inset-inline-start: 0;" in field
    assert 'id="side-card"' in html
    assert 'class="dash-topbar"' in html

    # 12-column Bento grid with logical above-the-fold order (KPI -> Triage -> Nodes -> Topology)
    assert "grid-template-columns: repeat(12, minmax(0, 1fr));" in field
    assert "#sec-nodes { order: 5; }" in field
    assert "#connection-field { order: 6; }" in field
    assert "#sec-subs { grid-column: 1 / 7; }" in field
    assert "#sec-wireguard { grid-column: 7 / 13; }" in field
    assert "#diag-card { grid-column: 1 / 7; }" in field
    assert "#unlock-card { grid-column: 7 / 13; }" in field

    # Living motion & tactile micro-feedback
    assert "@keyframes zp-wire-flow" in field
    assert "@keyframes zp-dot-ripple" in field
    assert "@keyframes zp-panel-in" in field
    assert ".btn.copied" in field
    assert 'activeBtn.classList.add("copied")' in dom_js

    # Mobile fixed bottom tab bar with safe-area padding & top-right toast
    assert "position: fixed; bottom: 0; left: 0; right: 0;" in field
    assert "env(safe-area-inset-bottom" in field
    assert "grid-template-columns: repeat(5, minmax(0, 1fr));" in field
    assert "top: 68px; right: 20px;" in components
    # Instant dark mode switch: body must not lag behind cards with background transition
    assert "transition: background" not in base


def test_smart_triage_module_and_html_mount():
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    triage_js = (VIEWS / "triage.js").read_text(encoding="utf-8")
    dash_js = (VIEWS / "dashboard.js").read_text(encoding="utf-8")
    workspace_js = (VIEWS / "workspace.js").read_text(encoding="utf-8")

    # Mounted as <div> (not <section>) so WORKSPACES section-ownership invariant holds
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

    # Actionable commands + keyboard navigation + preserved navigation anchors
    assert "QUICK_COMMANDS" in workspace_js
    for cmd_id in ("probe", "diag", "copy-clash", "copy-singbox", "theme", "apply", "update", "auto-dest"):
        assert f'id: "{cmd_id}"' in workspace_js
    assert '"ArrowDown"' in workspace_js
    assert '"ArrowUp"' in workspace_js
    assert '"Enter"' in workspace_js
    assert '<a href="#' in workspace_js

    # Zero inline style= or onclick= attributes in index.html or new/edited JS templates
    assert not re.search(r'\bstyle\s*=', html)
    assert not re.search(r'\bonclick\s*=', html, re.IGNORECASE)
    for js_text in (triage_js, workspace_js):
        assert 'style="' not in js_text
        assert 'onclick="' not in js_text

    # All HTML IDs remain unique
    ids = re.findall(r'\bid="([^"]+)"', html)
    assert len(ids) == len(set(ids)), "duplicate HTML id detected"
