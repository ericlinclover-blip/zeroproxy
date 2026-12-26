# 发布资产 Ed25519 签名清单 (Wave 3 设计)

## 目的
P0-08 终态: 把「摘要信任锚」与「下载镜像」彻底分离。镜像 (含自有
github.i3.pub) 可以同时供二进制与清单, 但清单须经维护者 Ed25519 私钥
签名; 面板/双端内置公钥验签通过后才信任清单内 SHA-256, 任一篡改
都会验签或摘要失败并拒绝安装 (fail-closed)。

## 格式与代码
- 清单 `manifest.json`: version/tag/issued_at/key_id/assets{name:{sha256,size}}/signature
  (签名覆盖去掉 signature 后的规范 JSON)。
- 验签: `backend/zeroproxy/release_signing.py`
  (`verify_manifest` / `require_signed_asset`, 钥匙有效期+吊销+未来签发检查)。
- 签名工具: `scripts/sign_release.py` (keygen/sign/verify, 维护者本地运行)。
- `TRUSTED_KEYS` 为空时一律 fail-closed; 填入公钥后启用。

## 密钥管理 (需 Eric 拍板)
1. **生成**: Eric 本机运行 `sign_release.py keygen`, 私钥落本机 0600 文件,
   永不进仓库、永不上服务器、永不经聊天传输。
2. **保管选项** (拍板点 A): (a) Mac 本地文件 + 加密备份 (如 1Password/离线 U 盘);
   (b) 硬件钥匙 (YubiKey Ed25519) —— 更安全但签名流程多一步。
   推荐先 (a) 双备份, 私钥丢失 = 无法再签新版 (需发新版换公钥, 旧版客户端
   将拒绝新清单, 故备份至关重要)。
3. **轮换**: 每年或疑似泄露时换新 key_id; 新公钥随一个发布周期与旧钥匙
   重叠内置, 旧钥匙设 valid_until, 紧急时置 revoked 随热修复版下发。
4. **启用节奏** (拍板点 B): 先影子模式 (清单随 Release 上传、客户端只验
   不拦, 记录结果一个版本), 再强制模式 (无有效签名拒绝自更新)。
   推荐影子一个版本后强制, 避免钥匙/流程问题锁死更新通道。
5. **双端验签落地** (后续小波): macOS CryptoKit `Curve25519.Signing`,
   Windows 引入 ed25519 验签 crate; 面板先行 (本波已落地)。
   自更新下载后、替换前验签, 失败保留旧版并提示。

## 发布流程 (启用后)
1. 打包全部资产到同一目录 → `sign_release.py sign` 产出 manifest.json。
2. manifest.json 随 10 件资产一起上传 Release。
3. 客户端/面板下载 manifest + 资产 → 验签 → 摘要核对 → 才安装。
