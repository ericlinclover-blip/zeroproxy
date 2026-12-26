#!/usr/bin/env bash
# ============================================================
#  ZeroProxy 卸载脚本 — 与 install.sh 对称
#
#  用法 (服务器上, root):
#    bash uninstall.sh           # 停服务 + 删除 /opt/zeroproxy + systemd 单元 + nginx 配置
#    ZP_KEEP_DATA=1 bash uninstall.sh   # 保留 /opt/zeroproxy/data (含密钥/口令/订阅令牌)
#    ZP_KEEP_CERT=1 bash uninstall.sh   # 保留 Let's Encrypt 证书 (不执行 certbot delete)
# ============================================================
set -Eeuo pipefail

ZP_HOME="${ZP_HOME:-/opt/zeroproxy}"
PANEL_PORT="${ZP_PORT:-8899}"
SYSTEMD_DIR="${ZP_SYSTEMD_DIR:-/etc/systemd/system}"
LETSENCRYPT_DIR="${ZP_LETSENCRYPT_DIR:-/etc/letsencrypt}"

info() { printf '\033[1;34m[ZeroProxy]\033[0m %s\n' "$*"; }
ok()   { printf '\033[1;32m[ZeroProxy]\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m[ZeroProxy]\033[0m %s\n' "$*"; }

[ "$(id -u)" -eq 0 ] || { echo "请以 root 运行 (sudo bash uninstall.sh)"; exit 1; }

# P1-17: $ZP_HOME 安全护栏 — 拒绝空路径、相对路径、含 ..、系统根目录及无 ZeroProxy 特征的路径
_zp_clean="${ZP_HOME%/}"
case "$_zp_clean" in
  ""|"/"|"/opt"|"/etc"|"/usr"|"/var"|"/home"|"/root"|"/tmp"|"/bin"|"/sbin"|"/lib"|"/lib64"|"/boot"|"/dev"|"/proc"|"/sys"|"/run"|"/srv"|"/mnt"|"/media")
    echo "拒绝卸载: ZP_HOME ($_zp_clean) 为危险系统目录" >&2
    exit 1
    ;;
  /*)
    ;;
  *)
    echo "拒绝卸载: ZP_HOME ($ZP_HOME) 必须是绝对路径" >&2
    exit 1
    ;;
esac
case "/$_zp_clean/" in
  *"/../"*)
    echo "拒绝卸载: ZP_HOME ($ZP_HOME) 不能包含 .." >&2
    exit 1
    ;;
esac
if [[ "$_zp_clean" != *zeroproxy* ]] && [ ! -f "$_zp_clean/data/state.json" ] && [ ! -f "$_zp_clean/zeroproxy/__init__.py" ]; then
  echo "拒绝卸载: ZP_HOME ($_zp_clean) 不含 zeroproxy 路径标识且缺少面板特征文件" >&2
  exit 1
fi
ZP_HOME="$_zp_clean"

info "停止并禁用服务 ..."
for unit in zeroproxy zeroproxy-wg zeroproxy-wg-userspace xray hysteria2; do
  systemctl disable --now "$unit" 2>/dev/null || true
  rm -f "$SYSTEMD_DIR/${unit}.service"
done
systemctl daemon-reload 2>/dev/null || true

info "移除 nginx 面板配置 ..."
rm -f /etc/nginx/conf.d/zeroproxy.conf
if command -v nginx >/dev/null && nginx -t >/dev/null 2>&1; then
  systemctl reload nginx 2>/dev/null || systemctl restart nginx 2>/dev/null || true
fi

info "移除证书续期钩子 ..."
# 与 install.sh / upgrade.sh 落的是同一个文件 (只删带 ZeroProxy 标记的那份)
_HOOK="$LETSENCRYPT_DIR/renewal-hooks/deploy/zeroproxy-reload.sh"
if [ -f "$_HOOK" ] && grep -q "ZeroProxy" "$_HOOK" 2>/dev/null; then
  rm -f "$_HOOK" && ok "已移除 $_HOOK"
fi

info "移除终端快捷命令 (z / zeroproxy) ..."
# 只删我们装的那两个: 万一 `z` 是用户自己/别的东西的, 别替人做主
for cmd in /usr/local/bin/z /usr/local/bin/zeroproxy; do
  if [ -f "$cmd" ] && grep -q "ZeroProxy 终端快捷管理" "$cmd" 2>/dev/null; then
    rm -f "$cmd" && ok "已移除 $cmd"
  fi
done

if [ "${ZP_KEEP_CERT:-0}" != "1" ]; then
  # P1-17: 经 sys.argv[1] 传路径, 消除单引号字符串注入风险
  DOMAIN="$(python3 -c 'import json, sys; print(json.load(open(sys.argv[1], encoding="utf-8")).get("domain", ""))' "$ZP_HOME/data/state.json" 2>/dev/null || true)"
  if [ -n "$DOMAIN" ] && command -v certbot >/dev/null; then
    info "删除 Let's Encrypt 证书 ($DOMAIN) ..."
    certbot delete --cert-name "$DOMAIN" --non-interactive >/dev/null 2>&1 || warn "证书删除失败 (可手动 certbot delete)"
  fi
else
  warn "按 ZP_KEEP_CERT=1 保留证书"
fi

if [ "${ZP_KEEP_DATA:-0}" = "1" ]; then
  warn "按 ZP_KEEP_DATA=1 保留数据目录: $ZP_HOME/data"
  find "$ZP_HOME" -mindepth 1 -maxdepth 1 ! -name data -exec rm -rf {} + 2>/dev/null || true
else
  info "删除 $ZP_HOME ..."
  rm -rf "$ZP_HOME"
fi

_ufw_out=""
if command -v ufw >/dev/null; then
  _ufw_out="$(ufw status 2>/dev/null || true)"
fi
if [ -n "$_ufw_out" ] && grep -q "Status: active" <<< "$_ufw_out"; then
  info "回收 ufw 放行规则 ..."
  ufw delete allow "$PANEL_PORT/tcp" >/dev/null 2>&1 || true
  ufw delete allow 8443/tcp >/dev/null 2>&1 || true
  ufw delete allow 8444/tcp >/dev/null 2>&1 || true
  ufw delete allow 8445/tcp >/dev/null 2>&1 || true
  ufw delete allow 30001:32001/udp >/dev/null 2>&1 || true
  ufw delete allow 51820/udp >/dev/null 2>&1 || true
elif command -v firewall-cmd >/dev/null 2>&1 && firewall-cmd --state >/dev/null 2>&1; then
  warn "检测到 firewalld (本脚本只自动回收 ufw)。如需回收规则请执行:"
  printf '    firewall-cmd --permanent --remove-port=80/tcp --remove-port=443/tcp --remove-port=%s/tcp\n' "$PANEL_PORT"
  printf '    firewall-cmd --permanent --remove-port=8443/tcp --remove-port=8444/tcp --remove-port=8445/tcp\n'
  printf '    firewall-cmd --permanent --remove-port=30001-32001/udp --remove-port=51820/udp\n'
  printf '    firewall-cmd --reload\n'
fi

echo
ok "ZeroProxy 已卸载。"
echo "  未触碰: nginx / certbot / BBR 内核参数 (如需还原: 删除 /etc/sysctl.d/99-zeroproxy.conf 后 sysctl --system)"
if [ -e /swapfile ]; then
  echo "  也未触碰 /swapfile (install.sh 给 1 GB 以下的小机加的; 想撤: swapoff /swapfile, 再删掉 /swapfile 与 /etc/fstab 里那一行)"
fi
if [ "${ZP_KEEP_DATA:-0}" = "1" ]; then
  echo "  数据保留在: $ZP_HOME/data"
fi
