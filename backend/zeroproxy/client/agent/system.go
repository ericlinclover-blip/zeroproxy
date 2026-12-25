package main

import (
	"context"
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"regexp"
	"strconv"
	"strings"
	"time"
)

// : 单条外部命令的上限。状态类命令必须"问不出来就快速放弃" —— 界面卡住比报错更难查。
const probeTimeout = 5 * time.Second

// : 手动动作 (add / drop / refresh) 会真的去拉配置、重建、重启内核, 给足时间。
const actionTimeout = 90 * time.Second

// run 执行一条命令并返回 (stdout+stderr, 是否成功)。用 context 而不是自己起 goroutine:
// 到点连子进程一起收掉, 不会留下一个卡住的 procd 子进程。
func run(timeout time.Duration, name string, args ...string) (string, bool) {
	ctx, cancel := context.WithTimeout(context.Background(), timeout)
	defer cancel()
	out, err := exec.CommandContext(ctx, name, args...).CombinedOutput()
	return string(out), err == nil
}

func ok(timeout time.Duration, name string, args ...string) bool {
	_, good := run(timeout, name, args...)
	return good
}

// logf 走 **stdout** 而不是 stderr: procd 把 stderr 记成 `daemon.err`, 于是每次重启
// 日志里都躺一条看着像错误的东西 (真机上就是这样: `daemon.err zpcore[…]`), 日子久了对
// 真正的错误就麻木了。stdout 记成 user.notice, 是"说一句话"的正确档位。
func logf(format string, args ...any) {
	fmt.Fprintf(os.Stdout, "zpcore: "+format+"\n", args...)
}

// discoverLANIP 找本机的局域网地址。三处用它 (绑定 / 界面地址), 而**不能**拿它当
// "随便一个本机地址": 绑错就起不来, 绑成 0.0.0.0 等于把管理界面挂到 WAN 上。
// 先问 uci (权威), 再从接口地址里取第一个非回环 IPv4。
func discoverLANIP() string {
	if out, good := run(probeTimeout, "uci", "-q", "get", "network.lan.ipaddr"); good {
		if ip := trimSpace(out); isIPv4(ip) {
			return ip
		}
	}
	out, good := run(probeTimeout, "ip", "-4", "addr", "show")
	if !good {
		return ""
	}
	for _, line := range strings.Split(out, "\n") {
		fields := strings.Fields(line)
		for i := 0; i+1 < len(fields); i++ {
			if fields[i] != "inet" {
				continue
			}
			ip := strings.Split(fields[i+1], "/")[0]
			if isIPv4(ip) && !strings.HasPrefix(ip, "127.") {
				return ip
			}
		}
	}
	return ""
}

func isIPv4(s string) bool {
	parts := strings.Split(s, ".")
	if len(parts) != 4 {
		return false
	}
	for _, p := range parts {
		n, err := strconv.Atoi(p)
		if err != nil || n < 0 || n > 255 || (len(p) > 1 && p[0] == '0') {
			return false
		}
	}
	return true
}

func isLANIP(ip string) bool {
	if !isIPv4(ip) {
		return false
	}
	parts := strings.Split(ip, ".")
	a, _ := strconv.Atoi(parts[0])
	b, _ := strconv.Atoi(parts[1])
	switch {
	case a == 10:
		return true
	case a == 172 && b >= 16 && b <= 31:
		return true
	case a == 192 && b == 168:
		return true
	case a == 127:
		return true // 本机调试用; 见 serve() 里的说明
	}
	return false
}

// liveMode 判断内核**现在**接管到哪 —— 看现场 (设备/表在不在), 不看 caps 里的意图。
// 与安装脚本的 datapath_live / agent.sh 的 actual_covered 是同一条判据, 三处必须一致,
// 否则面板、路由界面、CLI 会各说各话。
// initd 是内核的 init 脚本路径; **性能模式那一个**按同样的约定取 (zeroproxy → zeroproxy-perf),
// 它是 dae "在不在"在**进程判据不可用**的机器上的最后退路 (macOS 没有 /proc、精简固件没有
// pgrep) —— 进程判据可用时不劳它 (见 daeRunning)。
// dir 是运行目录 —— dae 的命令行判据要按它拼路径: 真机上 dae 在 <dir>/perf/ 而 initd 在
// /etc/init.d/, 从 initd 推不出来。
func liveMode(initd, dir string) (mode string, covered string) {
	// 性能模式排第一: 它开着的时候 mihomo 是停的 (下面几条都不会命中), 但顺序上先说清楚 ——
	// "谁在接管"是界面上最该回答的问题。判据同样是现场: dae 进程在不在。
	if daeRunning(initd, dir) {
		return "ebpf", "full"
	}
	if ok(probeTimeout, "ip", "link", "show", "zp-tun") {
		return "tun", "full"
	}
	if ok(probeTimeout, "nft", "list", "table", "inet", "zp_router") {
		return "tproxy", "lan"
	}
	if ok(probeTimeout, "iptables", "-t", "nat", "-L", "zp_router") {
		return "redirect", "lan_tcp"
	}
	return "none", "none"
}

// daeRunning 判断性能模式的内核 (dae) 在不在。判据与 perf.sh 的 zp_perf_live / luci/cgi 的
// live 探针同一套优先级 (进程优先, 服务兜底) —— 三处必须给出同一个答案, 否则界面与命令行
// 又会对不上:
//  1. 有 pidof → 先用它 (busybox 上就有; 路由器上 fork 一次不贵, 而它最直接)。打不中**不判死**:
//     脚本形态的 dae (演练替身、个别固件的启动脚本) comm 是 sh, pidof 永远打不中, 必须继续
//     往下按命令行找 —— 旧写法"有 pidof → 只认它"就是在这个形态上与 shell 侧分叉的根源;
//  2. 进程判据可用 (有 pgrep 命令 —— 与 shell 的 `command -v pgrep` 同一个门槛) → 直接扫
//     /proc: 先翻 comm (真机 ELF 形态, 快路不起进程), 再扫 cmdline (pgrep -f 的等价物;
//     模式按运行目录拼 <dir>/perf/dae run —— 真机上 dae 在 /etc/zeroproxy/perf/ 而 initd
//     在 /etc/init.d/, 从 initd 推不出来)。**这一级说了算**: 命中 → 在, 落空 → 不在,
//     不回落服务 —— 进程判据能用时只认它。真机 8.84 的教训: 固件上的 `init running`
//     不可靠、可以永远为真, dae 明明死了却回落去问它, 看门狗早已退回标准模式而面板
//     还在报"性能模式在跑";
//  3. 进程判据不可用 (没有 pgrep, 或有 pgrep 而 /proc 扫不了 —— macOS 这类没有 /proc
//     的机器、精简到没有 pgrep 的固件) → 问性能模式自己的服务。服务也说不在, 才是真不在。
//
// 第二级的门槛取"pgrep 在不在"而不是"/proc 在不在", 是刻意的: 没有 pgrep 的精简固件上
// shell 回落服务, Go 也回落 —— Go 扫 /proc 本可以给得更准, 但两边说法不一致时面板与
// 看门狗就各说各话; 这一家子的事, "三处同一个答案"优先于"一处更准"。
func daeRunning(initd, dir string) bool {
	if path, err := exec.LookPath("pidof"); err == nil {
		if _, good := run(probeTimeout, path, "dae"); good {
			return true
		}
		// pidof 打不中不判死: 往下走命令行扫描 (脚本形态的 dae comm 不是 dae)。
	}
	if _, err := exec.LookPath("pgrep"); err == nil {
		// 进程判据可用: /proc 扫描说了算 (shell 的"pgrep 在 → 全由 pgrep 裁决"的 Go 等价物)。
		if entries, err := os.ReadDir("/proc"); err == nil {
			return daeProcRunning("/proc", entries, dir)
		}
		// 有 pgrep 而 /proc 扫不了 (罕见组合): 落到服务兜底。
	}
	return ok(probeTimeout, initd+"-perf", "running")
}

// daeProcRunning 翻 /proc 的进程条目: comm==dae 即真 (真机 ELF 形态的快路); 否则看 cmdline
// 是否含 "<dir>/perf/dae run" (脚本形态的兜底, pgrep -f 的等价物)。cmdline 以 NUL 分隔参数,
// 先转空格再匹配 —— pgrep -f 匹配的也是空白连接的命令行。
// procRoot 与 entries 分参: 本机 (macOS) 没有 /proc, 单测用假目录驱动这段逻辑;
// 真 /proc 路径由 CI 的 drill 实跑验证。
func daeProcRunning(procRoot string, entries []os.DirEntry, dir string) bool {
	pat := filepath.Join(dir, "perf", "dae") + " run"
	for _, entry := range entries {
		name := entry.Name()
		if name == "" || name[0] < '0' || name[0] > '9' {
			continue
		}
		comm, err := os.ReadFile(filepath.Join(procRoot, name, "comm"))
		if err == nil && strings.TrimSpace(string(comm)) == "dae" {
			return true
		}
		cmdline, err := os.ReadFile(filepath.Join(procRoot, name, "cmdline"))
		if err != nil {
			continue
		}
		if strings.Contains(strings.ReplaceAll(string(cmdline), "\x00", " "), pat) {
			return true
		}
	}
	return false
}

// wanBytes 是 WAN 口的收+发字节数。界面那块表盘的转速就是它算出来的 —— 真流量才有转速,
// 拿不到就是 0 (表针贴怠速), 绝不假装在动。
func wanBytes() int64 {
	dev := ""
	if out, good := run(probeTimeout, "sh", "-c",
		"ip route show default 2>/dev/null | awk 'NR==1{print $5}'"); good {
		dev = trimSpace(out)
	}
	if dev == "" {
		return 0
	}
	rx, _ := strconv.ParseInt(readTrimmed("/sys/class/net/"+dev+"/statistics/rx_bytes"), 10, 64)
	tx, _ := strconv.ParseInt(readTrimmed("/sys/class/net/"+dev+"/statistics/tx_bytes"), 10, 64)
	return rx + tx
}

// perfFile 读性能模式目录里的一个小文件 (state / why / exit_ip / progress)。读不到就是空 ——
// 界面据此显示"未开启", 而不是显示一个错的东西。
func perfFile(dir, name string) string {
	return readTrimmed(filepath.Join(dir, "perf", name))
}

// datapathPackets 是数据面上真的过了多少包 —— **规则存在 ≠ 有流量**。接口名写错时规则
// 照样"装得上", 却一个包都不命中; 这是唯一能证明"真的接管了"的现场证据。
// 与 CLI 的 datapath_packets 是同一条判据 (两处必须一致, 否则界面与命令行会各说各话)。
func datapathPackets(mode string) int {
	switch mode {
	case "tun":
		return atoi(readTrimmed("/sys/class/net/zp-tun/statistics/rx_packets"))
	case "tproxy":
		out, good := run(probeTimeout, "nft", "list", "table", "inet", "zp_router")
		if !good {
			return 0
		}
		total := 0
		for _, m := range reNFTCounter.FindAllStringSubmatch(out, -1) {
			total += atoi(m[1])
		}
		return total
	case "redirect":
		out, good := run(probeTimeout, "iptables", "-t", "nat", "-L", "zp_router", "-v", "-n")
		if !good {
			return 0
		}
		total := 0
		for i, line := range strings.Split(out, "\n") {
			if i < 2 { // 表头两行 (Chain xxx / 列名) 不算
				continue
			}
			fields := strings.Fields(line)
			if len(fields) > 0 {
				total += atoi(fields[0])
			}
		}
		return total
	}
	return 0
}

func atoi(s string) int {
	n, err := strconv.Atoi(strings.TrimSpace(s))
	if err != nil || n < 0 {
		return 0
	}
	return n
}

// readCaps 读 /etc/zeroproxy/caps (一行一个 key=value)。本进程直接读文件 —— 不必为了
// 读一个自己目录里的文本再去 fork 一个 cat (路由器上 fork 是要花钱的)。
func readCaps(dir string) map[string]string {
	caps := map[string]string{}
	data, err := os.ReadFile(filepath.Join(dir, "caps"))
	if err != nil {
		return caps
	}
	for _, line := range strings.Split(string(data), "\n") {
		if i := strings.IndexByte(line, '='); i > 0 {
			caps[line[:i]] = line[i+1:]
		}
	}
	return caps
}

var (
	reJSONString = regexp.MustCompile(`"([A-Za-z0-9_]+)"\s*:\s*"([^"]*)"`)
	reNFTCounter = regexp.MustCompile(`counter packets ([0-9]+)`)
)

// readServers 读 servers/*.json。文件是扁平的字符串字段 (安装脚本与 CLI 自己写的),
// 所以这里只认 "键": "值" 这一种写法 —— 与 cgi / CLI 的极简解析保持一致, 不引 YAML。
func readServers(dir string) []serverEntry {
	entries, err := os.ReadDir(filepath.Join(dir, "servers"))
	if err != nil {
		return nil
	}
	primaryBase := readTrimmed(filepath.Join(dir, "panel.base"))
	var out []serverEntry
	for _, dirent := range entries {
		name := dirent.Name()
		if dirent.IsDir() || !strings.HasSuffix(name, ".json") {
			continue
		}
		data, err := os.ReadFile(filepath.Join(dir, "servers", name))
		if err != nil {
			continue
		}
		// 文件名就是键 (安装脚本用 srv_key 把面板地址归一化成文件名) —— 不再归一化一次,
		// 免得两处规则哪天走偏。
		entry := serverEntry{Key: strings.TrimSuffix(name, ".json")}
		for _, m := range reJSONString.FindAllStringSubmatch(string(data), -1) {
			switch m[1] {
			case "base":
				entry.Base = m[2]
			case "id":
				entry.ID = m[2]
			}
		}
		if entry.Base != "" {
			entry.Primary = primaryBase != "" && entry.Base == primaryBase
			out = append(out, entry)
		}
	}
	return out
}

// tailLines 取最后 n 行 (日志用; 日志可能上万行)。
func tailLines(text string, n int) string {
	lines := strings.Split(strings.TrimRight(text, "\n"), "\n")
	if len(lines) > n {
		lines = lines[len(lines)-n:]
	}
	return strings.Join(lines, "\n")
}
