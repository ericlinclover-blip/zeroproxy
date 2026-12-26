#!/bin/sh
# 构建 zpcore (路由器本地控制面), 产出面板要分发的那几个架构。
#
# 为什么制品要**进仓库**: 面板的分发模型是"面板缓存制品, 路由器只访问面板一个地址"
# (与 mihomo 内核同一条路)。zpcore 是我们自己的东西, 没有上游可以下载 —— 所以它得跟着
# 代码一起到服务器上。跑一次这个脚本, 把 dist/ 提交上去, 之后每台路由器装机时取自己
# 那一个架构的二进制 (面板直传)。
#
# 产出是 **.gz** (与 mihomo 内核同一种形态): Go 二进制压一下大约剩 45%, 而路由器端
# 判断/解压/校验那段代码已经在 mihomo 那条路上跑过七次真机 —— 直接复用, 不写第二套。
#
# 用法:
#   scripts/build-agent.sh                 # 常用的六个架构
#   scripts/build-agent.sh arm64 amd64     # 只构建指定的
#   scripts/build-agent.sh all             # 全部八个
#   ZP_AGENT_VERSION=1.0.1 scripts/build-agent.sh   # 换个版本号 (面板要跟着改)
#
# 本机没有 Go 时只提示、不失败 —— 没构建就等于"这台面板没有本地界面二进制", 路由器端
# 会自动退回原来的界面路径 (固件 Web 服务 / busybox httpd), 装机不会因此失败。
set -u

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SRC="$ROOT/backend/zeroproxy/client/agent"
DIST="$SRC/dist"
# 版本号只有一处定义: 面板代码里的 AGENT_VERSION。**不许在这里再写一个字面量** ——
# 两边一旦漂移, 面板会去找一个 build 从来没产出过的文件名, 结果就是"某一天开始所有
# 路由器都装不上本地控制面", 而且只在装机时才暴露。这里直接把它读出来。
VERSION="${ZP_AGENT_VERSION:-$(sed -n \
    's/^AGENT_VERSION = os.environ.get("ZP_AGENT_VERSION", "\(.*\)")$/\1/p' \
    "$ROOT/backend/zeroproxy/router_client.py" | head -n1)}"
if [ -z "$VERSION" ]; then
    echo "读不到 router_client.py 里的 AGENT_VERSION —— 两边的版本号必须一致, 停在这里。" >&2
    exit 1
fi

GO=""
for candidate in "${GO:-}" go /usr/local/go/bin/go /opt/homebrew/bin/go; do
    [ -n "$candidate" ] || continue
    if command -v "$candidate" >/dev/null 2>&1; then GO="$candidate"; break; fi
done
if [ -z "$GO" ]; then
    echo "本机没有 Go 工具链 —— 跳过 zpcore 构建。"
    echo "这不会让装机失败: 路由器端会自动退回原来的界面路径。"
    echo "要构建请先装 Go (https://go.dev/dl/ 或 brew install go), 再跑一次本脚本。"
    exit 0
fi

COMMON="arm64 armv7 armv6 amd64 mips mipsle"
ALL="arm64 armv7 armv6 amd64 mips mipsle mips64 mips64le"

if [ "$#" -eq 0 ]; then
    TARGETS="$COMMON"
elif [ "$1" = "all" ]; then
    TARGETS="$ALL"
else
    TARGETS="$*"
fi

# 我们自己的架构名 → Go 的 GOARCH/GOARM/GOMIPS。
go_env() {
    case "$1" in
        arm64)    printf 'GOARCH=arm64' ;;
        armv7)    printf 'GOARCH=arm GOARM=7' ;;
        armv6)    printf 'GOARCH=arm GOARM=6' ;;
        amd64)    printf 'GOARCH=amd64' ;;
        mips)     printf 'GOARCH=mips GOMIPS=softfloat' ;;
        mipsle)   printf 'GOARCH=mipsle GOMIPS=softfloat' ;;
        mips64)   printf 'GOARCH=mips64' ;;
        mips64le) printf 'GOARCH=mips64le' ;;
        *)        return 1 ;;
    esac
}

mkdir -p "$DIST"
cd "$SRC" || exit 1

echo "zpcore v$VERSION → $DIST"
# 并行构建 (发版链路加速批): 每架构一个独立子 shell —— 之间无共享可写状态,
# 各写各的 zpcore-$arch-$VERSION 文件; wait 逐个收退出码聚合 FAILED。
# 输出行可能交错 —— 每行带架构名前缀, 可读。
build_one() {
    _arch="$1"
    _envs="$(go_env "$_arch")" || { echo "  ? 不认识的架构: $_arch"; return 1; }
    _out="$DIST/zpcore-$_arch-$VERSION"
    # -trimpath: 不要把本机路径写进二进制 (别人反查得到你的目录结构, 也没必要)
    # -s -w:     去掉符号表, 路由器闪存寸土寸金
    # -X:        把版本号**注入**进去 —— 源码里不写第二遍 (写死过一次, 结果面板发 1.1.1、
    #            二进制自报 1.0.0, 真机排查时被它绕进去)
    # shellcheck disable=SC2086
    if env GOOS=linux CGO_ENABLED=0 $_envs "$GO" build -trimpath \
        -ldflags "-s -w -X main.agentVersion=$VERSION" -o "$_out" . ; then
        gzip -9 -c "$_out" > "$_out.gz" && rm -f "$_out"
        # 产物自检: 这份 .gz 是要被发到路由器上解压执行的, "构建命令返回 0"不等于
        # "文件是对的"。注入的版本号必须真的在二进制里 (撤掉 -X 时构建照样成功,
        # 面板会一直发一个自报 dev 的件), 而且必须是 ELF、gzip 完整。
        _bad=""
        gzip -t "$_out.gz" 2>/dev/null || _bad="gzip 校验不过"
        [ -n "$_bad" ] || {
            case "$(gunzip -c "$_out.gz" 2>/dev/null | head -c 4 | od -An -tx1 | tr -d ' \n')" in
                7f454c46) ;;
                *) _bad="解压后不是 ELF" ;;
            esac
        }
        [ -n "$_bad" ] || {
            gunzip -c "$_out.gz" 2>/dev/null | grep -q "$VERSION" || _bad="二进制里没有注入版本号 $VERSION"
        }
        if [ -n "$_bad" ]; then
            printf '  ✗ %-9s 产物自检失败: %s\n' "$_arch" "$_bad"
            rm -f "$_out.gz"
            return 1
        fi
        printf '  ✓ %-9s %s KB (压缩后, 自检通过)\n' "$_arch" "$(( $(wc -c < "$_out.gz") / 1024 ))"
        return 0
    fi
    printf '  ✗ %-9s 构建失败\n' "$_arch"
    return 1
}
FAILED=0
PIDS=""
for arch in $TARGETS; do
    build_one "$arch" &
    PIDS="$PIDS $!"
done
for pid in $PIDS; do
    wait "$pid" || FAILED=1
done

# 旧版本制品必须**删掉**, 不能留: 面板按 AGENT_VERSION 挑文件, 旧件留在仓库里只会
# 占体积并让人以为"这一档已经准备好了" (升级后仍能在 dist 里看到上一版)。
for old in "$DIST"/zpcore-*-*.gz; do
    [ -f "$old" ] || continue
    case "$(basename "$old")" in
        *-"$VERSION".gz) ;;
        *)  rm -f "$old" && printf '  - 删掉旧版本制品 %s\n' "$(basename "$old")" ;;
    esac
done

# 摘要清单: 面板侧 router_client.agent_sha256() 读它, 路由器端拿到面板下发的
# X-ZP-Sha256 后比对 —— 供应链的信任锚点从"面板这一跳"前移到"仓库里的这份清单"。
# 只登记当前版本的文件 (旧版本上面已经删了), 名字用相对名 (与 sha256sum 默认一致)。
if [ "$FAILED" = "0" ]; then
    _sums="$DIST/SHA256SUMS"
    : > "$_sums"
    for f in "$DIST"/zpcore-*-"$VERSION".gz; do
        [ -f "$f" ] || continue
        _n="$(basename "$f")"
        if command -v sha256sum >/dev/null 2>&1; then
            _h="$(sha256sum "$f" | cut -d' ' -f1)"
        else
            _h="$(shasum -a 256 "$f" | cut -d' ' -f1)"
        fi
        [ -n "$_h" ] || { echo "算不出 $_n 的 sha256 —— 停在这里" >&2; exit 1; }
        printf '%s  %s\n' "$_h" "$_n" >> "$_sums"
    done
    printf '  ✓ 摘要清单 %s (%s 条)\n' "$_sums" "$(wc -l < "$_sums" | tr -d ' ')"
fi

if [ "$FAILED" = "1" ]; then
    echo "有架构没构建成功 —— 上面标 ✗ 的那几个上, 路由器会退回原来的界面路径。"
    exit 1
fi
echo "完成。记得把 $DIST 一起提交 (含 .gz 与 SHA256SUMS), 面板才发得出去。"
echo "体积提示: 六份 .gz 约 18MB/版, 是 .git 增长的主要来源 (14 个版本已积累 ~316MB)。"
echo "入库集合钉在 test_dist_tracked_set_is_pinned —— 多带一档 (all 模式) 或带第二个版本会红。"
echo "制品出 git 的迁移方案 (Release 资产 + 面板按需下载) 待拍板, 见 Wave B2 执行记录。"
echo "只需要部分架构的话: 删掉对应的 zpcore-<架构>-<版本>.gz, 然后刷新摘要清单 ——"
echo "  (cd $DIST && shasum -a 256 zpcore-*.gz > SHA256SUMS)"
echo "装了被删掉那一档的路由器会自动退回原来的界面路径 (装机不会失败)。"
