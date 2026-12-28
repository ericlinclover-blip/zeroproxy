package main

import (
	"crypto/subtle"
	"encoding/json"
	"fmt"
	"io"
	"mime"
	"net"
	"net/http"
	"net/url"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"time"
)

// serverEntry 是服务器清单里的一条 (与安装脚本 / CLI 写的 servers/*.json 对应)。
type serverEntry struct {
	Key     string `json:"key"`
	Base    string `json:"base"`
	ID      string `json:"id"`
	Primary bool   `json:"primary,omitempty"`
}

// statusResp 与原来的 cgi 契约**逐字段一致** —— 界面页 (index.html + app.js) 因此
// 一个字节都不用改。多出来的 mode / covered / why 是老字段的细化: 原来只有 mode,
// 而且那个 mode 是按 "/dev/net/tun 在不在" 报的 (原厂 5.4 上就是这么骗人的)。
type statusResp struct {
	OK      bool   `json:"ok"`
	Core    string `json:"core"`
	Mode    string `json:"mode"`
	Covered string `json:"covered"`
	Why     string `json:"why"`
	IPv6    string `json:"ipv6"`
	//: 转发卸载: 开着时 tproxy/redirect 档的已建立连接可能绕过代理直出 WAN (连接跟踪被
	//: 卸载, 不再逐个过规则)。界面据此如实提示, 并提供一键修复 (offload-fix)。与原 cgi 同字段名。
	Offload string `json:"offload"`
	//: 数据面上真的过了多少包。规则在但 0 包 = 没人被接管 (多半是接口名不对),
	//: 这个数字是界面上唯一能一眼看出来的"真的接管了"的证据。
	Packets int `json:"packets"`
	//: WAN 口的收+发字节数。界面那块性能模式表盘的转速就是它算出来的 (真流量才有转速)。
	//: 与原 cgi 同一个字段名, 老页面拿到它也不会用坏 (它只读自己认识的键)。
	WAN    int64  `json:"wan"`
	Client string `json:"client"`
	//: 当前分流模式: rule / global / direct
	RoutingMode string `json:"routing_mode,omitempty"`
	//: 当前出口: follow / entry / smart / landing
	ExitMode string `json:"exit_mode,omitempty"`
	//: 性能模式 (内核态 eBPF / dae) 那几个值 —— 表盘按它们画。与原 cgi 逐字段一致。
	Perf    perfResp      `json:"perf"`
	Servers []serverEntry `json:"servers"`
}

// perfResp 是性能模式那几张牌。字段名与 cgi 里那一份**必须一样** (两个入口, 一套语义):
// cap=能不能开 / state=意图 / live=现场 / why=上一次的结论 / exit_ip=验证过的出口 /
// busy=正在切换 / progress=切换到了哪一步 (CLI 写下的原话)。
type perfResp struct {
	Cap    string `json:"cap"`
	State  string `json:"state"`
	Live   string `json:"live"`
	Why    string `json:"why"`
	ExitIP string `json:"exit_ip"`
	//: 面板看到的本机公网地址 (agent 心跳写下来的 wan_ip)。界面拿它判断"出口探针是不是
	//: 其实从本机直连出去的" —— 相等就把那个出口如实标成 (本机), 不冒充节点出口 (8.86)。
	WanIP    string `json:"wan_ip"`
	Busy     string `json:"busy"`
	Progress string `json:"progress"`
}

type simpleResp struct {
	OK      bool   `json:"ok"`
	Message string `json:"message,omitempty"`
	Error   string `json:"error,omitempty"`
	Log     string `json:"log,omitempty"`
}

// : 请求体上限。这是个只收一个 URL / 一个键的接口, 64 KB 已经宽到离谱了。
const maxBody = 64 << 10

// : 静态文件的**白名单**。写成白名单而不是"从 docroot 里按路径取", 是因为取错一个字节
// : 就是给面板开了个任意文件读取 —— 这里根本没有可穿越的路径。
var staticFiles = map[string]string{
	"index.html": "text/html; charset=utf-8",
	"app.js":     "text/javascript; charset=utf-8",
	// 性能模式那块表盘 (仪表盘 + 动画)。与 app.js 同一条分发路径: 面板下发、路由器只落盘。
	"perf.js": "text/javascript; charset=utf-8",
}

func serve(cfg serveConfig) error {
	if !cfg.allowWAN && !isLANIP(cfg.bind) {
		return fmt.Errorf("拒绝绑定 %s: 不是局域网地址 (确实需要就加 --allow-wan)", cfg.bind)
	}
	addr := net.JoinHostPort(cfg.bind, strconv.Itoa(cfg.port))
	srv := &http.Server{
		Addr:              addr,
		Handler:           http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) { route(w, r, cfg) }),
		ReadHeaderTimeout: 10 * time.Second,
		ReadTimeout:       30 * time.Second,
		// 手动动作 (add / refresh) 会同步等 CLI 跑完, 写超时必须比它松
		WriteTimeout: actionTimeout + 20*time.Second,
		IdleTimeout:  60 * time.Second,
	}
	logf("本地管理界面: http://%s (运行目录 %s)", addr, cfg.dir)
	err := srv.ListenAndServe()
	if err != nil {
		return err
	}
	return nil
}

func route(w http.ResponseWriter, r *http.Request, cfg serveConfig) {
	// 安全响应头 (与 cgi 的 sec_headers 是同一组): 页面会被 LuCI 的 status.js 用 iframe
	// 嵌进去 (同源), 所以只允许同源嵌入; 不许 MIME 嗅探; 也不把带令牌的地址当 Referer
	// 发出去。两个入口以前都没有这些头 (P2-8)。
	h := w.Header()
	h.Set("X-Frame-Options", "SAMEORIGIN")
	h.Set("Content-Security-Policy", "frame-ancestors 'self'")
	h.Set("X-Content-Type-Options", "nosniff")
	h.Set("Referrer-Policy", "no-referrer")
	switch {
	case r.URL.Path == "/favicon.ico":
		w.WriteHeader(http.StatusNoContent)
	case r.URL.Path == "/", r.URL.Path == "/index.html":
		seedUICookie(w, r, cfg)
		serveStatic(w, cfg, "index.html")
	case r.URL.Path == "/app.js":
		serveStatic(w, cfg, "app.js")
	case r.URL.Path == "/perf.js":
		serveStatic(w, cfg, "perf.js")
	case r.URL.Path == "/cgi-bin/zeroproxy", strings.HasPrefix(r.URL.Path, "/cgi-bin/zeroproxy/"):
		handleCGI(w, r, cfg)
	default:
		http.Error(w, "not found", http.StatusNotFound)
	}
}

// handleCGI 是页面 + 数据接口那一条路 (/cgi-bin/zeroproxy)。抽成函数是因为动作有两个
// 来源: `?a=` (页面用的) 与 PATH_INFO (`/cgi-bin/zeroproxy/add`, 外部脚本/手工路径用的)。
// 以前 zpcore 只认 ?a= —— "契约与 cgi 完全一致"对后者不成立 (P2-8, 契约漂移)。
func handleCGI(w http.ResponseWriter, r *http.Request, cfg serveConfig) {
	// 页面与脚本本身**不需要授权** (代码里不含任何机密, 授权只在数据接口上),
	// 这与原来的 cgi 完全一致 —— 否则用户第一眼看到的是浏览器弹的登录框。
	query := r.URL.Query()
	// 脚本名走白名单 (与原 cgi 一致): 这个分支不需要授权, 拼路径等于开任意文件读取。
	if want := query.Get("file"); want == "app.js" || want == "perf.js" {
		serveStatic(w, cfg, want)
		return
	}
	action := query.Get("a")
	if action == "" {
		// PATH_INFO: /cgi-bin/zeroproxy/add → add (与 cgi 的 PATH_INFO 判据同一个形状)
		if rest := strings.TrimPrefix(r.URL.Path, "/cgi-bin/zeroproxy/"); rest != r.URL.Path {
			if rest != "" {
				action = strings.SplitN(rest, "/", 2)[0]
			}
		}
	}
	if action == "" {
		if r.Method == http.MethodGet || r.Method == http.MethodHead {
			seedUICookie(w, r, cfg)
			serveStatic(w, cfg, "index.html")
			return
		}
		writeJSON(w, http.StatusMethodNotAllowed, simpleResp{Error: "缺少 a= 参数"})
		return
	}
	readOnly := readOnlyAction(action)
	if action == "exit" && r.Method != http.MethodGet && r.Method != http.MethodHead {
		readOnly = false
	}
	if !authorized(w, r, cfg, readOnly) {
		writeJSON(w, http.StatusForbidden, simpleResp{
			Error: "未授权 — 在路由器上执行 zeroproxy ui 拿到带令牌的地址",
		})
		return
	}
	handleAction(w, r, cfg, action)
}

// readOnlyAction 是"看一眼"的动作: 局域网来源免令牌只对这几个放行。
// 其余 (toggle / add / drop / perform / update / offload-fix …) 都会以 root 跑 CLI,
// 必须带令牌 / cookie / Bearer / LuCI root 会话。
func readOnlyAction(action string) bool {
	switch action {
	case "status", "log", "update-log", "proxies", "clients", "doctor", "mode", "exit":
		return true
	default:
		return false
	}
}

// hostTrusted 防 DNS rebinding: 局域网免令牌之前, Host 必须是 IP 字面量或本地名。
// 攻击者把 evil.com 解析到路由器 IP 后, Host 仍是 evil.com —— 不能享受免令牌。
func hostTrusted(r *http.Request) bool {
	host := r.Host
	if h, _, err := net.SplitHostPort(host); err == nil {
		host = h
	}
	host = strings.ToLower(strings.TrimSuffix(strings.Trim(host, "[]"), "."))
	if host == "" {
		return false
	}
	if net.ParseIP(host) != nil {
		return true
	}
	if !strings.Contains(host, ".") {
		return true // 单标签名: openwrt / router
	}
	for _, suffix := range []string{".lan", ".local", ".home.arpa", ".internal", ".localdomain"} {
		if strings.HasSuffix(host, suffix) {
			return true
		}
	}
	return false
}

// seedUICookie 给局域网里打开页面的浏览器种一份 zp_ui cookie —— 这是"无感"写动作的凭据:
// 页面 GET 走局域网免令牌, cookie 之后随同源 fetch 一起带上; 跨站请求带不上
// (SameSite=Lax), 再有 Origin/Sec-Fetch-Site 校验兜底。
func seedUICookie(w http.ResponseWriter, r *http.Request, cfg serveConfig) {
	if cfg.token == "" || !lanSource(r) || !hostTrusted(r) {
		return
	}
	if c, err := r.Cookie("zp_ui"); err == nil && c.Value == cfg.token {
		return
	}
	http.SetCookie(w, &http.Cookie{
		Name: "zp_ui", Value: cfg.token, Path: "/",
		MaxAge: 31536000, HttpOnly: true, SameSite: http.SameSiteLaxMode,
	})
}

// authorized 认五样东西: 只读动作的局域网来源 (无感放行, 且 Host 必须是本地 IP/名字)、
// 地址里的 ?k= (顺手种成一年期的 cookie)、已种下的 cookie、Authorization: Bearer、
// 或一个有效的 LuCI root 会话。cgi 是同一套语义 —— 用户看到的地址形状不变。
//
// 写动作 (readOnly=false) 不享受局域网免令牌: v5.3.8 把整套 root 级 CLI 动作
// (add/drop/toggle/perf-on/update) 开放给任意局域网来源, 而两个入口都不校验
// Origin/Host/Content-Type —— 任意网页能跨站 POST 驱动它们 (也可 DNS rebinding)。
// 浏览器在局域网里的凭据来自页面 GET 时种下的 zp_ui cookie (seedUICookie)。
func authorized(w http.ResponseWriter, r *http.Request, cfg serveConfig, readOnly bool) bool {
	if readOnly && lanSource(r) && hostTrusted(r) {
		return true
	}
	if given := r.URL.Query().Get("k"); given != "" {
		if !constantEq(given, cfg.token) {
			return false
		}
		http.SetCookie(w, &http.Cookie{
			Name: "zp_ui", Value: cfg.token, Path: "/",
			MaxAge: 31536000, HttpOnly: true, SameSite: http.SameSiteLaxMode,
		})
		return true
	}
	if cookie, err := r.Cookie("zp_ui"); err == nil && cookie.Value != "" {
		if constantEq(cookie.Value, cfg.token) {
			return true
		}
	}
	if head := r.Header.Get("Authorization"); strings.HasPrefix(head, "Bearer ") {
		if constantEq(strings.TrimPrefix(head, "Bearer "), cfg.token) {
			return true
		}
	}
	// 第五样: 一个有效的 **LuCI 会话**。为什么 zpcore 也要认它 —— 从 LuCI 菜单点进来的
	// 那个 iframe 是浏览器自己发的请求, **带不上令牌**; 用户能做的只有"先登录路由器后台"。
	// 只认令牌的话, LuCI 固件上这一页永远显示未授权 (真机 GL-MT3000 / OpenWrt 24.10 实测)。
	return luciSession(r)
}

// lanSource 判断请求是否来自局域网。复用 isLANIP (10/8, 172.16/12, 192.168/16,
// 127/8)。RemoteAddr 形如 "192.168.8.100:54321"; 取不出主机部分 (空值、IPv6 等)
// 一律当作非局域网, 交给后面的令牌 / 会话判断 —— fail closed。
func lanSource(r *http.Request) bool {
	host, _, err := net.SplitHostPort(r.RemoteAddr)
	if err != nil {
		return false
	}
	return isLANIP(host)
}

// luciSession 拿 `sysauth*` cookie 去问 ubus: 有效会话返回 JSON, 无效会话打印
// "Command failed … (Not found)"。**两种情况退出码都是 0**, 所以只能看文本。
//
// 会话有效只是第一层: **身份**也要对 (P2-8)。zpcore 会以 root 执行 CLI (add / update /
// drop / perf-on 都是 root 级动作), 而 `sysauth` 是**任意已登录 LuCI 账号**的会话 ——
// 在配了多账号 + ACL 的固件上, 一个被 ACL 限制的账号以前能借这里越权。判据:
//   - `values.username == "root"` → 放行 (默认单 root 固件就是这一条);
//   - 否则该会话的 ACL 必须明确放行本应用 (`luci-app-zeroproxy`, 见 acl.json) → 放行;
//   - 都不满足 → 拒绝 (fail closed)。
func luciSession(r *http.Request) bool {
	for _, cookie := range r.Cookies() {
		if !strings.HasPrefix(cookie.Name, "sysauth") {
			continue
		}
		sid := strings.TrimSpace(cookie.Value)
		if !isSessionID(sid) {
			continue
		}
		out, ok := run(probeTimeout, "ubus", "call", "session", "get",
			fmt.Sprintf(`{"ubus_rpc_session":%q}`, sid))
		if !ok || out == "" || strings.Contains(out, "Command failed") {
			continue
		}
		// 解析 JSON 并确认不是错误对象。OpenWrt 的有效响应通常是
		// `{"values":{}}`, 不会把请求的 session id 再抄回来。
		var resp map[string]any
		if json.Unmarshal([]byte(out), &resp) != nil {
			continue
		}
		if _, hasErr := resp["error"]; hasErr {
			continue
		}
		values, _ := resp["values"].(map[string]any)
		username := ""
		if values != nil {
			username, _ = values["username"].(string)
		}
		if strings.TrimSpace(username) == "root" {
			return true
		}
		// 非 root: 只认"该会话的 ACL 明确放行本应用"。找 access (顶层或 values 里都认,
		// 不同 OpenWrt 版本的 session get 输出形状略有差别)。
		if sessionAllowsApp(resp) || (values != nil && sessionAllowsApp(values)) {
			return true
		}
	}
	return false
}

// sessionAllowsApp 判断会话数据里的 `access` 有没有本应用 (rpc 的 ACL 组名)。
// access 可能是 {组名: 方法表} (map)、也可能是组名列表 (array)、或一段文本 —— 三种都认,
// 但只认**明确出现** zeroproxy 的那一项 (宁可拒绝, 不要放过)。
func sessionAllowsApp(container map[string]any) bool {
	if container == nil {
		return false
	}
	switch access := container["access"].(type) {
	case map[string]any:
		for group := range access {
			if strings.Contains(group, "zeroproxy") {
				return true
			}
		}
	case []any:
		for _, item := range access {
			if name, isString := item.(string); isString && strings.Contains(name, "zeroproxy") {
				return true
			}
		}
	case string:
		return strings.Contains(access, "zeroproxy")
	}
	return false
}

// 会话 id 是 32 位十六进制。先自己卡一道再拼进 JSON —— 它是从 cookie 里来的。
func isSessionID(sid string) bool {
	if len(sid) != 32 {
		return false
	}
	for i := 0; i < len(sid); i++ {
		c := sid[i]
		if (c < '0' || c > '9') && (c < 'a' || c > 'f') && (c < 'A' || c > 'F') {
			return false
		}
	}
	return true
}

func constantEq(a, b string) bool {
	return subtle.ConstantTimeCompare([]byte(a), []byte(b)) == 1
}

func serveStatic(w http.ResponseWriter, cfg serveConfig, name string) {
	media, allowed := staticFiles[name]
	if !allowed {
		http.Error(w, "not found", http.StatusNotFound)
		return
	}
	data, err := os.ReadFile(filepath.Join(cfg.dir, "www", "zeroproxy", name))
	if err != nil {
		http.Error(w, "界面文件缺失 —— 重跑一次安装命令会重新下发", http.StatusNotFound)
		return
	}
	w.Header().Set("Content-Type", media)
	w.Header().Set("Cache-Control", "no-store")
	_, _ = w.Write(data)
}

func handleAction(w http.ResponseWriter, r *http.Request, cfg serveConfig, action string) {
	readOnly := readOnlyAction(action)
	if action == "exit" && r.Method == http.MethodPost {
		readOnly = false
	}
	if !readOnly {
		if r.Method != http.MethodPost {
			writeJSON(w, http.StatusMethodNotAllowed, simpleResp{Error: "这个操作必须使用 POST"})
			return
		}
		if !writeGuard(w, r) {
			return
		}
	}
	switch action {
	case "status":
		writeJSON(w, http.StatusOK, currentStatus(cfg))
	case "log":
		out, good := run(probeTimeout, "logread", "-e", "zeroproxy")
		if !good && trimSpace(out) == "" {
			writeJSON(w, http.StatusOK, simpleResp{OK: true, Log: "（这台固件上没有 logread, 看不到日志）"})
			return
		}
		writeJSON(w, http.StatusOK, simpleResp{OK: true, Log: tailLines(out, 60)})
	case "proxies":
		out, _ := run(probeTimeout, cfg.cli, "proxies")
		w.Header().Set("Content-Type", "application/json; charset=utf-8")
		if trimSpace(out) == "" {
			_, _ = w.Write([]byte(`{"proxies":{}}`))
		} else {
			_, _ = w.Write([]byte(out))
		}
	case "select-node":
		payload, err := readBody(r)
		if err != nil {
			writeJSON(w, http.StatusBadRequest, simpleResp{Error: err.Error()})
			return
		}
		grp := strings.TrimSpace(asString(payload["group"]))
		if grp == "" {
			grp = "GLOBAL"
		}
		node := strings.TrimSpace(asString(payload["name"]))
		if node == "" {
			writeJSON(w, http.StatusBadRequest, simpleResp{Error: "未指定节点"})
			return
		}
		out, good := run(probeTimeout, cfg.cli, "select-node", grp, node)
		writeJSON(w, http.StatusOK, simpleResp{OK: good, Message: out})
	case "test-delay":
		payload, err := readBody(r)
		if err != nil {
			writeJSON(w, http.StatusBadRequest, simpleResp{Error: err.Error()})
			return
		}
		node := strings.TrimSpace(asString(payload["name"]))
		if node == "" {
			writeJSON(w, http.StatusBadRequest, simpleResp{Error: "未指定节点"})
			return
		}
		out, _ := run(probeTimeout, cfg.cli, "test-delay", node)
		w.Header().Set("Content-Type", "application/json; charset=utf-8")
		if trimSpace(out) == "" {
			_, _ = w.Write([]byte(`{"delay":0}`))
		} else {
			_, _ = w.Write([]byte(out))
		}
	case "mode":
		payload, _ := readBody(r)
		m := strings.TrimSpace(asString(payload["mode"]))
		if m != "" {
			out, good := run(probeTimeout, cfg.cli, "mode", m)
			writeJSON(w, http.StatusOK, simpleResp{OK: good, Message: out})
		} else {
			out, _ := run(probeTimeout, cfg.cli, "mode")
			writeJSON(w, http.StatusOK, map[string]any{"ok": true, "mode": strings.TrimSpace(out)})
		}
	case "exit":
		payload, _ := readBody(r)
		m := strings.TrimSpace(asString(payload["exit"]))
		if m != "" {
			out, good := run(probeTimeout, cfg.cli, "exit", m)
			writeJSON(w, http.StatusOK, simpleResp{OK: good, Message: out})
		} else {
			out, _ := run(probeTimeout, cfg.cli, "exit")
			writeJSON(w, http.StatusOK, map[string]any{"ok": true, "exit": strings.TrimSpace(out)})
		}
	case "clients":
		out, _ := run(probeTimeout, cfg.cli, "clients")
		w.Header().Set("Content-Type", "application/json; charset=utf-8")
		if trimSpace(out) == "" {
			_, _ = w.Write([]byte(`{"ok":true,"clients":[]}`))
		} else {
			_, _ = fmt.Fprintf(w, `{"ok":true,"clients":%s}`, out)
		}
	case "doctor":
		out, _ := run(actionTimeout, cfg.cli, "doctor")
		writeJSON(w, http.StatusOK, simpleResp{OK: true, Message: out})
	case "bench":
		out, _ := run(actionTimeout, cfg.cli, "bench")
		writeJSON(w, http.StatusOK, simpleResp{OK: true, Message: out})
	case "revert":
		out, _ := run(probeTimeout, cfg.cli, "revert")
		writeJSON(w, http.StatusOK, simpleResp{OK: true, Message: out})
	case "add", "drop", "toggle", "refresh", "offload-fix", "update", "update-log", "perf-on", "perf-off":
		payload, err := readBody(r)
		if err != nil {
			writeJSON(w, http.StatusBadRequest, simpleResp{Error: err.Error()})
			return
		}
		args, err := cliArgs(action, payload)
		if err != nil {
			writeJSON(w, http.StatusBadRequest, simpleResp{Error: err.Error()})
			return
		}
		out, good := run(actionTimeout, cfg.cli, args...)
		if !good {
			msg := trimSpace(out)
			if msg == "" {
				msg = "执行失败: " + cfg.cli + " " + strings.Join(args, " ")
			}
			writeJSON(w, http.StatusOK, simpleResp{Error: msg})
			return
		}
		writeJSON(w, http.StatusOK, simpleResp{OK: true, Message: out})
	default:
		writeJSON(w, http.StatusBadRequest, simpleResp{Error: "未知操作: " + action})
	}
}

// cliArgs 把界面上的动作翻成 CLI 参数。**动作本身在 CLI 里实现, 这里只做转发** ——
// 一处实现、两处入口 (SSH 与网页), 不会出现"界面能做的和命令行能做的不是一回事"。
func cliArgs(action string, payload map[string]any) ([]string, error) {
	switch action {
	case "add":
		url := strings.TrimSpace(asString(payload["url"]))
		if url == "" {
			return nil, fmt.Errorf("没有收到服务器链接")
		}
		if !strings.HasPrefix(url, "http://") && !strings.HasPrefix(url, "https://") {
			return nil, fmt.Errorf("这看起来不是一个面板链接")
		}
		if !strings.Contains(url, "/c/") {
			return nil, fmt.Errorf("这看起来不是一个面板链接 (要 /c/<配对码> 那一段)")
		}
		// `replace` 是"接入另一台/更换面板"的显式确认 (P1-4)。真正的收口在 CLI 里
		// (已配对却换了 base 的 add 必须带 --replace) —— 这里只把确认原样转过去。
		if asBool(payload["replace"]) || asBool(payload["confirm"]) {
			return []string{"add", "--replace", url}, nil
		}
		return []string{"add", url}, nil
	case "drop":
		key := strings.TrimSpace(asString(payload["key"]))
		if key == "" {
			return nil, fmt.Errorf("没有指定要移除的服务器")
		}
		// 键会进 shell 参数, 而且 CLI 用它拼文件名 —— 收紧到清单里出现过的那套字符。
		if strings.ContainsAny(key, " /\\$`'\"*?[]") {
			return nil, fmt.Errorf("服务器键不合法")
		}
		return []string{"drop", key}, nil
	case "toggle":
		if asBool(payload["on"]) {
			return []string{"on"}, nil
		}
		return []string{"off"}, nil
	case "refresh":
		return []string{"refresh"}, nil
	case "offload-fix":
		return []string{"offload-fix"}, nil
	case "update":
		return []string{"update"}, nil
	case "update-log":
		return []string{"update-log"}, nil
	// 表盘上的那个按钮: 进 = perf on, 出 = perf off。CLI 里没有 TTY 时会**后台跑**并把
	// 进度写进 perf/progress, 界面轮询状态就能把"进入中"那段动画一气画完。
	case "perf-on":
		return []string{"perf", "on"}, nil
	case "perf-off":
		return []string{"perf", "off"}, nil
	}
	return nil, fmt.Errorf("未知操作")
}

func currentStatus(cfg serveConfig) statusResp {
	// 与 `zpcore state`、agent 心跳、CLI 用的是同一个 snapshot —— 界面上不会再出现
	// "命令行说未生效、界面说已连接"这种同一台机器两个说法 (8.88 / 8.90)。
	s := snapshotAt(cfg.commonConfig)
	rmode := "rule"
	if s.Core == "running" {
		if out, good := run(time.Second, cfg.cli, "mode"); good && strings.TrimSpace(out) != "" {
			rmode = strings.TrimSpace(out)
		}
	}
	emode := "follow"
	if out, good := run(time.Second, cfg.cli, "exit"); good && strings.TrimSpace(out) != "" {
		emode = strings.TrimSpace(out)
	}
	return statusResp{
		OK:      true,
		Core:    s.Core,
		Mode:    s.Mode,
		Covered: s.Covered,
		Why:     s.Why,
		// IPv6 是泄漏面: 探不到就必须显示出来 (目标网站会看到真实的 v6 地址)
		IPv6: s.Caps.get("ipv6"),
		// 转发卸载: 与 IPv6 同一个理由 —— 它会静默绕过代理, 必须显示出来
		Offload:     s.Caps.get("offload"),
		Packets:     s.Packets,
		WAN:         s.WAN,
		Client:      s.Version,
		RoutingMode: rmode,
		ExitMode:    emode,
		Perf:        s.Perf,
		Servers:     s.Servers,
	}
}

// currentPerf 把性能模式的状态汇总成界面上那几张牌。
//
// "正在切换"的判据: 进度文件存在且还没有终态行 (DONE=…)。CLI 是这么写的 (见安装在
// perf.sh 里的 zp_perf_enter), 这里只是把它读出来 —— 前端不猜, 后端也不编。
func currentPerf(dir, initd string) perfResp {
	progress := perfFile(dir, "progress")
	busy := "0"
	if progress != "" && !strings.Contains(progress, "DONE=") {
		busy = "1"
	}
	live := "0"
	if daeRunning(initd, dir) {
		live = "1"
	}
	caps := readCaps(dir)
	// 进度只取最后几行: 界面上的标题栏放不下整份日志, 而且前面那几行是"取内核"的旧闻。
	tail := progress
	if lines := strings.Split(progress, "\n"); len(lines) > 3 {
		tail = strings.Join(lines[len(lines)-3:], "|")
	} else {
		tail = strings.ReplaceAll(progress, "\n", "|")
	}
	return perfResp{
		Cap:      caps["perf_cap"],
		State:    perfFile(dir, "state"),
		Live:     live,
		Why:      perfFile(dir, "why"),
		WanIP:    perfFile(dir, "wan_ip"),
		ExitIP:   perfFile(dir, "exit_ip"),
		Busy:     busy,
		Progress: tail,
	}
}

// writeGuard 是所有写动作的跨站防护 (纵深防御, 令牌/cookie 已是第一道):
//   - 带了 Origin 就必须与 Host 同源 (跨站 fetch/form 一定带 Origin 或 Sec-Fetch-Site);
//   - Sec-Fetch-Site 存在且为 cross-site 直接拒;
//   - 请求体必须是 JSON (text/plain 的 sendBeacon / 表单编造不出 JSON 请求头)。
func writeGuard(w http.ResponseWriter, r *http.Request) bool {
	if site := r.Header.Get("Sec-Fetch-Site"); site != "" && site != "same-origin" && site != "same-site" && site != "none" {
		writeJSON(w, http.StatusForbidden, simpleResp{Error: "跨站请求被拒绝"})
		return false
	}
	if origin := r.Header.Get("Origin"); origin != "" {
		u, err := url.Parse(origin)
		if err != nil || u.Host == "" || !strings.EqualFold(u.Host, r.Host) {
			writeJSON(w, http.StatusForbidden, simpleResp{Error: "来源与站点不一致, 已拒绝"})
			return false
		}
	}
	if ct := r.Header.Get("Content-Type"); ct != "" {
		if mt, _, err := mime.ParseMediaType(ct); err != nil || mt != "application/json" {
			writeJSON(w, http.StatusUnsupportedMediaType, simpleResp{Error: "请求体必须是 JSON (Content-Type: application/json)"})
			return false
		}
	} else if r.ContentLength != 0 {
		writeJSON(w, http.StatusUnsupportedMediaType, simpleResp{Error: "请求体必须是 JSON (Content-Type: application/json)"})
		return false
	}
	return true
}

func readBody(r *http.Request) (map[string]any, error) {
	body, err := io.ReadAll(io.LimitReader(r.Body, maxBody))
	if err != nil {
		return nil, fmt.Errorf("读请求失败")
	}
	if len(body) == 0 {
		return map[string]any{}, nil
	}
	payload := map[string]any{}
	if err := json.Unmarshal(body, &payload); err != nil {
		return nil, fmt.Errorf("请求体不是 JSON")
	}
	return payload, nil
}

func writeJSON(w http.ResponseWriter, code int, v any) {
	w.Header().Set("Content-Type", "application/json; charset=utf-8")
	w.Header().Set("Cache-Control", "no-store")
	w.WriteHeader(code)
	enc := json.NewEncoder(w)
	// 面板那边回的中文话里可能有 < > (比如 "<配对码>"), 转义了不好看也不好查
	enc.SetEscapeHTML(false)
	_ = enc.Encode(v)
}

func asString(v any) string {
	if s, isString := v.(string); isString {
		return s
	}
	if v == nil {
		return ""
	}
	return fmt.Sprintf("%v", v)
}

func asBool(v any) bool {
	// 与 cgi 的 toggle 解析**同一套语义** (P2-8 的"布尔解析不一致"): 以前 cgi 只认
	// true/1, zpcore 还认 yes/on/非零数字 —— 于是 `on:"yes"` 在两个入口一个是开一个是关。
	switch t := v.(type) {
	case bool:
		return t
	case string:
		switch strings.ToLower(strings.TrimSpace(t)) {
		case "true", "1", "yes", "on":
			return true
		}
	case float64:
		return t != 0
	}
	return false
}

func readTrimmed(path string) string {
	data, err := os.ReadFile(path)
	if err != nil {
		return ""
	}
	return trimSpace(string(data))
}
