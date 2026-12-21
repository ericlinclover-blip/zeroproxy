# ZeroProxy v2.23.0 安全与供应链升级说明

发布日期：2026-12-21  
版本：面板 **v2.23.0** · 状态模型 **state.json v8**

## 1. 对标调研与改造动因

结合 2025–2026 年主流同类开源代理/VPN 控制面（`3x-ui`、`Remnawave`、`Marzban`、`Hiddify`、`wg-easy`）及上游核心实况（`Xray-core`、`Hysteria 2`、`Mihomo`、`sing-box`），本轮升级聚焦于 **零新增依赖、不破坏任何客户端兼容性、解决真实安全短板** 的四个关键方向：

1. **管理员双因素认证（RFC 6238 TOTP + 一次性恢复码）**
   - 同类成熟面板普遍提供 2FA 防护；面板会话一旦泄露等价于全量节点凭据与 WireGuard 私钥暴露。
   - 刻意**不强制启用 `mldsa65` 等实验性 REALITY 签名字段**（上游 Mihomo 明确不支持 `mldsa65`，强开会导致 OpenWrt/Clash 客户端不可用）。
2. **在线会话可见性与单会话精确踢出**
   - 此前仅支持「退出全部设备」，无法识别异常登录来源或单独踢出旧设备。
3. **主订阅令牌一键轮换**
   - 弥补 `/sub/<token>` 链接误分享后的止血手段，且不影响已独立配对的路由器设备凭据与线上节点连接。
4. **首次安装核心供应链自动 SHA-256 校验**
   - 落实 `docs/UPSTREAM-PROTOCOL-2026-11-25.md` 指出的遗留风险：此前 `install.sh` 仅在手工提供环境变量时校验 Xray / Hysteria 2 的 SHA-256，且 Hysteria 仍引用旧仓库 `apernet/hysteria`。

## 2. 主要改动

### 2.1 TOTP 两步验证与终端兜底
- 新增独立模块 `backend/zeroproxy/totp.py`（纯标准库实现 RFC 6238/4226 + 复用已有 `qrcode` 渲染 SVG data URI，完全符合零 `'unsafe-inline'` CSP）：
  - 160-bit Base32 密钥、6 位 30 秒动态码、±1 步长容偏、记录 `last_step` 防止同窗口重放；
  - 启用时生成 8 组一次性恢复码（60-bit 熵，仅展示一次，服务端仅存 SHA-256 哈希）；
  - 兼容密码验证优先策略：账号或密码错误时不返回 `totp_required`，防止 2FA 状态枚举；错误验证码同样计入登录限流退避；
  - 服务器终端 `z totp-reset`（及交互菜单项 `3`）提供与 `z passwd` 对等的 root 紧急恢复入口。
- 状态版本升级至 `STATE_VERSION = 8`，`state.json` v7 及更早版本自动无损迁移，加密/明文备份与恢复完整保留 TOTP 状态。

### 2.2 独立安全子路由模块（`security_routes.py`）
- 拆分新增安全接口至 `backend/zeroproxy/security_routes.py`，避免继续膨胀 `routes.py`：
  - `GET /api/security/totp`、`POST /api/security/totp/setup`、`POST /api/security/totp/enable`、`POST /api/security/totp/disable`、`POST /api/security/totp/recovery/regenerate`
  - `GET /api/sessions`、`DELETE /api/sessions/{sid}`（`sid` 为 SHA-256 短指纹，绝不暴露原始 Cookie 令牌）
  - `POST /api/subscription/rotate`（需校验当前密码，无需重启任何代理核心）
- 登录成功时顺带自动重哈希旧迭代参数密码（`crypto.password_needs_rehash`）。

### 2.3 登录与面板设置 UI
- `backend/static/index.html` 与 `backend/static/app/views/setup.js`：登录表单按需展开两步验证码/恢复码输入框；未开启 2FA 时界面与交互零变化。
- `backend/static/app/views/panel.js` 与 `components.css`：在面板设置区新增「两步验证 (TOTP)」与「会话与订阅安全」卡片，支持扫码绑定、恢复码一键复制、单会话踢出与主订阅令牌轮换，零内联脚本/样式。

### 2.4 安装器供应链加固（`install.sh`）
- 新增基于已校验 Python 3.10+ 的 `parse_release_asset`，精确解析 GitHub Release JSON 与官方 `assets[].digest`；
- 未手工设置 `ZP_XRAY_SHA256_*` / `ZP_HYSTERIA_SHA256_*` 时，自动强制比对官方 Release API 返回的 SHA-256 摘要，篡改即拒绝安装；
- Hysteria 仓库地址统一迁移至官方 `HyNetworks/hysteria`（与 `core_update.py` 对齐，保留 `download.hysteria.network` CDN 兜底），`XRAY_PINNED` 回退基线更新至已实核验证的 `26.11.9`；
- 新增 `ZP_DIRECT=1` 选项供海外无受限服务器优先直连 GitHub（默认仍保持自建反代优先）。

## 3. 验证记录

- 单元测试与回归：`backend/tests/test_security_upgrades.py` + 全量 `pytest backend/tests` + `go test ./...`
- 静态与安全检查：29 个前端/LuCI JS 语法检查、249 个 HTML 唯一 ID 检查、零内联 `style=` 检查、`bash -n install.sh upgrade.sh`
- 发布与演练：`SHA256SUMS`（105 文件）全量校验通过、`scripts/upgrade_sim.sh` 成功与失败回滚双路径通过、`scripts/router_install_check.py` 演练通过。
