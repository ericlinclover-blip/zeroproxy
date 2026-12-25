# ZeroProxy Windows 客户端 (W1)

Tauri 2 (Rust) + 原生 Web 前端，功能与 macOS 客户端 (`../macos/`) 对齐。
内嵌 sing-box 1.14.10 (windows-amd64，钉版 + SHA256 校验)。

## 目录

```
windows/
├── scripts/
│   ├── fetch-singbox.sh   # 下载并校验 sing-box (钉 SHA256), 解出到 src-tauri/binaries/
│   └── gen-icons.mjs      # 零依赖生成 icons/ (PNG/ICO/ICNS)
├── ui/                    # 前端 (液态球主窗口, 主题/中英)
└── src-tauri/
    ├── src/core/          # 跨平台纯逻辑: 配对/配置加工/状态机/代理快照 (macOS 上 cargo test)
    ├── src/platform/      # DPAPI 凭据 / WinINET 系统代理 / 网络监视 (cfg(windows))
    ├── src/services/      # 面板 HTTP / sing-box 进程 / 遥测 / 连接控制器
    └── tauri.conf.json    # NSIS per-user 安装配置
```

## 本地开发 (macOS/Linux 只能开发与测核心逻辑)

```bash
bash scripts/fetch-singbox.sh        # 首次: 拉 sing-box 并验 SHA256
cd src-tauri
cargo test                           # 跨平台核心逻辑测试 (必须全绿)
cargo check --target x86_64-pc-windows-msvc   # Windows 专属代码编译验证
```

Windows 真机构建 (或 CI windows job):

```bash
bash scripts/fetch-singbox.sh
cargo tauri build                    # 产出 NSIS 未签名安装包 (target/release/bundle/nsis/)
```

未签名说明：不买代码签名证书 (Eric 拍板)，SmartScreen 警告可接受；
tauri.conf.json 已留签名位 (`bundle.windows.nsis.certificateThumbprint` 等，W2 按需启用)。

## 版本

`version.json` (仓库根) 的 `windows_app` 键为单一来源，`scripts/sync_versions.py`
同步到本目录 `src-tauri/Cargo.toml`、`tauri.conf.json` 与后端 `__windows_app_version__`。