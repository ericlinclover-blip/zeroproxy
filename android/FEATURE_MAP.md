# ZeroProxy Android FEATURE_MAP

>用途：Android 内环的共享词汇、功能—代码—测试映射。改 Android 代码时同一提交更新本文件。
>基线：ZeroProxy 面板 5.8.3 / Mac 1.3.24 / Windows 1.0.16；Android MVP 初始版本 0.1.0，不 bump 现有版本。
>技术路线：原生 Kotlin + VpnService + 官方 libbox 1.14.10，MVP 只构建 arm64-v8a。

## 1. 共享词汇表

| 术语 | 权威定义 / 锚点 | 性质 |
|---|---|---|
| 配对码 | 后端 `devices.create_pair_code`；一次性、30 分钟有效，`/api/devices/pair` 生成、`/c/pair` 换凭据 | 代码精确定义 |
| 设备凭据 | `device_credentials.py`；Android 以 Bearer 保存 `device_id + secret`，secret 不进 URL | 代码精确定义 |
| Android 订阅 | `/c/sub/{device_id}?format=singbox-next`；phone 设备必须返回 `singbox_mobile_profile` 的 TUN/DNS/diversion 配置 | 代码精确定义 |
| libbox | 官方 `singbox-libbox/libbox-android` Release `1.14.10`；JitPack coordinate `com.github.singbox-libbox:libbox-android:1.14.10` | 代码精确定义 |
| VpnService | Android 系统 VPN 授权与生命周期入口；libbox 通过桥接 session 使用系统 VPN | 代码精确定义 |
| APK 校验 | Ed25519 维护者 manifest + APK SHA-256/大小；Android platform signature 是独立第二层 | 代码精确定义 |
| ABI | MVP 只打 `arm64-v8a`；其他 ABI 留到 P3 | 计划约束 |

## 2. 功能地图

| 功能 | 入口 / 代码 | 测试 / 演练 | 当前状态 |
|---|---|---|---|
| 内环检查 | `android/check.sh`、`android/check.js`、`ensure_libbox.sh` | `./android/check.sh offline`、`./android/check.sh online` | offline 16 项已通过；online 核对 1.14.10 Release/大小/SHA-256 |
| 最小构建骨架 | `android/settings.gradle.kts`、`android/app/` | `./android/check.sh build` | 已通过：JDK 17 + Android SDK 35，debug APK 可构建，仅 arm64-v8a libbox.so |
| phone Android 分流配置 | 后端 `routes/clients.py §_client_subscription`、`share_links.py §singbox_mobile_profile` | `backend/tests/test_client_profiles.py` 扩展 | 已实现并本地提交 `93e9e6c` |
| APK latest/manifest/download | 后端 `routes/clients.py` 同构桌面接口；`scripts/release.py` 收集 APK | `backend/tests/test_android_panel_card.py` 及 Android API 测试 | 本地已实现并提交 `93e9e6c`；正式签名 APK 与本地 Ed25519 manifest 已生成，Release asset 待发布 |
| 面板原生 Android 卡片 | `backend/static/app/views/clients.js`、`lib/i18n-dict.js` | `backend/tests/test_android_panel_card.py` + 中文/英文截图 | 面板卡片与下载交互已验证；本地提交 `aa84c5e`，英文未发布状态回归已补 |
| 原生配对与连接 | `android/app/src/main/` Kotlin、Android Keystore、VpnService | Android unit test + arm64 真机 | Kotlin MVP 已实现并通过本地 unit test/ debug build；配对与一键连接待 arm64 真机验收 |
| CI 与 Release asset | `.github/workflows/check.yml`、`scripts/release.py` | CI android job | Android job 已配置但尚未实际运行；本地正式签名 APK 与 manifest 已生成，Release asset 待发布 |

## 3. 验收与 Review Focus

- 离线检查必须离线运行；在线检查只校验锁定 Release 元数据和 SHA-256。
- 最小骨架必须能生成 debug APK；最终 APK 体积与 arm64-only 打包另行实测。
- 配对、Bearer 凭据、配置分支、VPN start/stop、断网恢复和自更新逐项验证。
- 面板中英双语卡片需实际截图； Eric arm64 真机一键连接是最终证据。
- 不写死 Eric 的域名或 IP，面板地址继续由请求与面板状态生成。
