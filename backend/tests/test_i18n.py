"""中/英切换 (i18n) 的确定性内环检查.

覆盖四层:
1. 接线: i18n 模块、词典、切换按钮、main.js 副作用导入、命令面板入口都在。
2. 数据: DICT / PATTERNS / FRAGMENTS 可解析、正则可编译、关键词条抽查。
3. 覆盖率: index.html 里每一个中文文本节点与中文属性值都必须能被
   DICT、PATTERNS (真翻译, 恒等式不算) 或 FRAGMENTS 兜底解析 ——
   词典漂移会在这里直接红, 而不是在浏览器里红。
4. 行为: 用 node 跑真实模块 —— 默认中文零干预、英文模式精确翻译、
   插串模式翻译 (含捕获组递归与恒等式不遮蔽)、片段兜底、切回中文恢复原文。
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

BACKEND = Path(__file__).resolve().parents[1]
STATIC = BACKEND / "static"
APP = STATIC / "app"
INDEX = STATIC / "index.html"

CJK = re.compile(r"[\u4e00-\u9fff\u3400-\u4dbf]")
CJK_RUN = re.compile(r"[\u4e00-\u9fff\u3400-\u4dbf]+")
ATTRS = ("placeholder", "title", "aria-label", "alt")

MIN_DICT_ENTRIES = 1500
MIN_PATTERN_ENTRIES = 100
MIN_FRAGMENT_ENTRIES = 50


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


def _is_real_translation(en: str) -> bool:
    """恒等式模式 ($1$2 / $1 · $2 之类) 不算覆盖 —— 它只是把原文还回来."""
    return bool(re.search(r"[A-Za-z]", re.sub(r"\$\d", "", en)))


def _strip_js_comments(blob: str) -> str:
    """Drop whole-line // comments so hand-maintained dict files stay parseable.

    Only lines whose first non-space characters are "//" are removed; inline
    "://" inside string values (URLs) is untouched.
    """
    return "\n".join(
        line for line in blob.splitlines() if not line.lstrip().startswith("//")
    )


def _load_dict_parts() -> tuple[dict, list, dict]:
    """Parse the generated i18n-dict.js (all three literals are JSON-compatible)."""
    src = (APP / "lib" / "i18n-dict.js").read_text(encoding="utf-8")
    dict_blob = _strip_js_comments(
        src.split("export const DICT = Object.freeze(", 1)[1].split("\n});", 1)[0],
    )
    pat_blob = _strip_js_comments(
        src.split("export const PATTERNS = Object.freeze([", 1)[1].split("\n]);", 1)[0],
    )
    frag_blob = _strip_js_comments(
        src.split("export const FRAGMENTS = Object.freeze(", 1)[1].split("\n});", 1)[0],
    )
    return (
        json.loads(dict_blob.strip().rstrip(",") + "}"),
        json.loads("[" + pat_blob.strip().rstrip(",") + "]"),
        json.loads(frag_blob.strip().rstrip(",") + "}"),
    )


class _CoverageParser(HTMLParser):
    """Collect user-visible CJK text nodes and attribute values from index.html."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.texts: set[str] = set()
        self.attrs: set[str] = set()
        self._skip = 0

    def handle_starttag(self, tag: str, attrs: Any) -> None:  # noqa: ANN401
        if tag in ("script", "style", "code", "pre"):
            self._skip += 1
        for key, value in attrs:
            if value and CJK.search(value) and key in ATTRS:
                self.attrs.add(_norm(value))

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style", "code", "pre") and self._skip:
            self._skip -= 1

    def handle_data(self, data: str) -> None:
        if self._skip == 0 and CJK.search(data):
            self.texts.add(_norm(data))


def test_i18n_wiring_is_complete() -> None:  # noqa: D103
    assert (APP / "lib" / "i18n.js").is_file()  # noqa: S101
    assert (APP / "lib" / "i18n-dict.js").is_file()  # noqa: S101
    html = INDEX.read_text(encoding="utf-8")
    assert 'id="langBtn"' in html  # noqa: S101
    assert 'class="lang-btn"' in html  # noqa: S101
    main_js = (APP / "main.js").read_text(encoding="utf-8")
    assert 'import "./lib/i18n.js";' in main_js  # noqa: S101
    ws = (APP / "views" / "workspace.js").read_text(encoding="utf-8")
    assert 'id: "lang"' in ws  # noqa: S101
    engine = (APP / "lib" / "i18n.js").read_text(encoding="utf-8")
    assert '"zp-lang"' in engine  # noqa: S101  # 选择必须持久化
    assert "export function setLang" in engine  # noqa: S101
    assert "export function t" in engine  # noqa: S101
    css = (APP / "style" / "components.css").read_text(encoding="utf-8")
    assert ".lang-btn" in css  # noqa: S101
    # v5.2.2: 语言切换过渡动画的接线不得丢失 (按钮脉冲 + 暗场换文 + 减弱动态兜底)
    assert "zp-dipping" in engine  # noqa: S101
    assert "zp-pulse" in engine  # noqa: S101
    assert "prefers-reduced-motion" in engine  # noqa: S101
    assert "zp-dipping" in css  # noqa: S101
    assert "zp-lang-dip" in css  # noqa: S101
    assert "zp-lang-pulse" in css  # noqa: S101
    assert "prefers-reduced-motion" in css  # noqa: S101
    # v5.2.3: 陈旧页面自检的接线不得丢失 (模块 + 入口调用 + 提示样式)
    assert (APP / "lib" / "freshness.js").is_file()  # noqa: S101
    freshness = (APP / "lib" / "freshness.js").read_text(encoding="utf-8")
    assert "/api/info" in freshness  # noqa: S101
    assert 'import { startFreshnessCheck } from "./lib/freshness.js";' in main_js  # noqa: S101
    assert "startFreshnessCheck();" in main_js  # noqa: S101
    assert "zp-update-toast" in css  # noqa: S101


def test_i18n_dict_and_patterns_are_sane() -> None:  # noqa: D103
    dct, pats, frags = _load_dict_parts()
    assert len(dct) >= MIN_DICT_ENTRIES  # noqa: S101
    assert len(pats) >= MIN_PATTERN_ENTRIES  # noqa: S101
    assert len(frags) >= MIN_FRAGMENT_ENTRIES  # noqa: S101
    for entry in pats:
        assert entry["src"]  # noqa: S101
        assert entry["en"]  # noqa: S101
        re.compile(entry["src"])  # 正则在 Python 侧可编译 (与 JS 侧同源转义)
    # 恒等式模式 ($1$2) 是深度黑洞: 它在整串上自递归烧光 MAX_DEPTH,
    # 让真正的模式拿不到捕获组翻译预算 —— 必须删除, 防止回归。
    for entry in pats:
        assert entry["en"] != "$1$2", "纯拼接恒等模式会烧光递归深度, 不该存在"  # noqa: S101
    samples = {
        "保存并应用": "Save & apply",
        "一键诊断": "Run diagnostics",
        "节点": "Node",
        "设备": "Devices",
        "分流": "Routing",
        "订阅": "Subscription",
        "已保留网络变更。": "Network changes kept.",
        "连接并测试": "Connect & test",
        "生成配对码": "Generate pairing code",
        "入口": "Entry",
        "落地": "Exit",
        "保留变更": "Keep changes",
        "保存规则": "Save rules",
        "退出所有设备": "Sign out all devices",
        "系统与维护": "System & maintenance",
        # v5.2.1 审计补录: 审计动作名 / 高频按钮 / 设置步骤
        "初始化部署": "Initial setup",
        "申请证书": "Request certificate",
        "一键应用": "Apply all",
        "生成密钥材料": "Generate key material",
        "安全": "Security",
    }
    for zh, en in samples.items():
        assert dct.get(zh) == en, f"词条缺失或翻译漂移: {zh!r} -> {dct.get(zh)!r}"  # noqa: S101
    frag_samples = {"在线": "Online", "已启用": "Enabled", "不可达": "unreachable"}
    for zh, en in frag_samples.items():
        assert frags.get(zh) == en, f"片段缺失或漂移: {zh!r} -> {frags.get(zh)!r}"  # noqa: S101


def test_index_html_fully_covered_by_dictionary() -> None:  # noqa: D103
    dct, pats, frags = _load_dict_parts()
    compiled = [
        re.compile(p["src"]) for p in pats if _is_real_translation(p["en"])
    ]
    parser = _CoverageParser()
    parser.feed(INDEX.read_text(encoding="utf-8"))
    missing = []
    for value in sorted(parser.texts | parser.attrs):
        if value in dct:
            continue
        if any(rx.match(value) for rx in compiled):
            continue
        # 片段兜底: 至少一个中文段能换成英文, 就不算裸中文
        if any(frags.get(run) is not None for run in CJK_RUN.findall(value)):
            continue
        missing.append(value)
    assert not missing, f"index.html 有 {len(missing)} 条中文未被词典覆盖: {missing[:10]}"  # noqa: S101


def _node_bin() -> str | None:
    return shutil.which("node")


def test_i18n_runtime_behavior_under_node(tmp_path: Any) -> None:  # noqa: ANN401
    """真实模块行为: 默认中文零干预 / 英文翻译 / 插串模式 / 切回恢复."""
    node_bin = _node_bin()
    if not node_bin:
        return  # 本机没有 node 时只跑静态断言, 与 test_frontend_behavior 同策略
    script = tmp_path / "i18n_behavior.mjs"
    script.write_text(
        """
import assert from 'node:assert/strict';
import { pathToFileURL } from 'node:url';

globalThis.window = { addEventListener() {}, dispatchEvent: () => true };
globalThis.CustomEvent = class CustomEvent {
  constructor(type, options) { this.type = type; this.detail = options && options.detail; }
};
globalThis.localStorage = { getItem: () => null, setItem: () => {} };
globalThis.MutationObserver = class { observe() {} };
globalThis.NodeFilter = { SHOW_TEXT: 4, SHOW_ELEMENT: 1, FILTER_REJECT: 2, FILTER_ACCEPT: 1 };
const emptyWalker = { nextNode: () => null };
globalThis.document = {
  readyState: 'complete',
  documentElement: { lang: '' },
  getElementById: () => null,
  createTreeWalker: () => emptyWalker,
  querySelector: () => null,
};

const i18n = await import(pathToFileURL(process.argv[2]).href);

// 默认中文: t() 必须是恒等映射 (零干预 = 现有行为与测试完全不变)
assert.equal(i18n.currentLang(), 'zh');
assert.equal(i18n.t('保存并应用'), '保存并应用');
assert.equal(i18n.t('已停用 3 个'), '已停用 3 个');

// 英文: 精确词条
i18n.setLang('en', false);
assert.equal(i18n.currentLang(), 'en');
assert.equal(i18n.t('保存并应用'), 'Save & apply');
assert.equal(i18n.t('节点'), 'Node');

// 英文: 插串动态串走 PATTERNS, 捕获组保留并递归翻译
const rolled = i18n.t('已停用 3 个');
assert.match(rolled, /3/);
assert.match(rolled, /disabled/);
assert.equal(i18n.t('ZeroProxy · 网络'), 'ZeroProxy · Network');

// v5.2.1 审计回归: 恒等式不得遮蔽真模式 (旧版 "$1$2" 烧光递归深度)
assert.equal(i18n.t('已保存\uff1a智能分流'), 'Saved: Smart routing');

// v5.2.1 审计回归: 动态拼接串 (系统页实测泄漏形态)
assert.equal(i18n.t('3649 天'), '3649 d');
assert.equal(i18n.t('已启用 (30001 / 31001 / 32001)'), 'Enabled (30001 / 31001 / 32001)');
assert.equal(i18n.t('在线会话 1 个'), '1 online session(s)');
assert.equal(i18n.t('当前 v5.2.0 · 2026-12-22 21:34:19 检查'), 'Current v5.2.0 · checked 2026-12-22 21:34:19');
assert.equal(i18n.t('更新源 github.com/x/y @ main'), 'Update source: github.com/x/y @ main');
assert.equal(i18n.t('Darwin 27.3.0 · arm64 · 在线 3天 5小时'), 'Darwin 27.3.0 · arm64 · up 3d 5h');
assert.equal(i18n.t('IP 127.0.0.1 · 登录于 2026-12-22 21:34:17 · ID abc123'), 'IP 127.0.0.1 · signed in at 2026-12-22 21:34:17 · ID abc123');
assert.equal(i18n.t('Node · VLESS WebSocket\uff08停用\uff09'), 'Node · VLESS WebSocket (disabled)');
assert.equal(i18n.t('已连接的落地端 (0)'), 'Connected exits (0)');

// v5.2.1 审计回归: 无模式可管的串走 FRAGMENTS 兜底, 不再裸中文
assert.equal(i18n.t('TCP + Vision · XTLS-Reality (无证书)'), 'TCP + Vision · XTLS-Reality (no certificate)');
assert.equal(i18n.t('初始化部署'), 'Initial setup');
assert.equal(i18n.t('申请证书'), 'Request certificate');

// v5.2.3: 陈旧页面更新提示 (lib/freshness.js) — 整串模式, 版本号保留
assert.equal(i18n.t('面板已更新到 v5.2.3 · 点击刷新'), 'Panel updated to v5.2.3 · Click to refresh');

// v5.2.4: 升级横幅整串 (update.js 成功/运行横幅 — v5.2.1 审计未覆盖更新区块)
assert.equal(i18n.t('用时 8 s · 结束于 2026-12-22 23:47:37 · 触发方式: 面板按钮'), 'Took 8 s · finished at 2026-12-22 23:47:37 · trigger: Panel button');
assert.equal(i18n.t('用时 8 s · 结束于 2026-12-22 23:47:37 · 触发方式: 命令行'), 'Took 8 s · finished at 2026-12-22 23:47:37 · trigger: command line');
assert.equal(i18n.t('别关这个页面; 面板重启期间本页会自动重连。'), "Don't close this page; this page reconnects automatically while the panel restarts.");
assert.equal(i18n.t('别关这个页面; 连接短暂中断时\uff0c本页会自动重连。'), "Don't close this page; during a brief interruption this page reconnects automatically.");

// 切回中文: 恢复恒等
i18n.setLang('zh', false);
assert.equal(i18n.t('保存并应用'), '保存并应用');
assert.equal(i18n.t('已停用 3 个'), '已停用 3 个');
assert.equal(i18n.t('3649 天'), '3649 天');

console.log('i18n behavior OK');
""",
        encoding="utf-8",
    )
    proc = subprocess.run(  # noqa: S603
        [node_bin, str(script), str(APP / "lib" / "i18n.js")],
        capture_output=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr.decode("utf-8", "replace")[:800]  # noqa: S101
    assert "i18n behavior OK" in proc.stdout.decode("utf-8", "replace")  # noqa: S101
