package main

import (
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func fakeExecutable(t *testing.T, dir, name, body string) string {
	t.Helper()
	path := filepath.Join(dir, name)
	if err := os.WriteFile(path, []byte("#!/bin/sh\n"+body), 0o700); err != nil {
		t.Fatal(err)
	}
	return path
}

func TestLuciSessionAcceptsTheShapeReturnedByRealUbus(t *testing.T) {
	// 真实的 ubus session get 一定带 values.username —— 1.3.2 起除了"会话有效", 还要
	// 校验身份是 root (或该会话的 ACL 放行本应用), 见 P2-8。
	bin := t.TempDir()
	fakeExecutable(t, bin, "ubus", "printf '%s\\n' '{\"values\":{\"username\":\"root\"}}'\n")
	t.Setenv("PATH", bin+string(os.PathListSeparator)+os.Getenv("PATH"))

	req := httptest.NewRequest(http.MethodGet, "/", nil)
	req.AddCookie(&http.Cookie{
		Name:  "sysauth",
		Value: "0123456789abcdef0123456789abcdef",
	})
	if !luciSession(req) {
		t.Fatal("valid LuCI session of root was rejected")
	}
}

// 非 root 的会话只有在 ACL 明确放行本应用时才认 —— 默认拒绝 (fail closed)。
// 多账号 + ACL 的固件上, 一个被限制的账号以前能借这个入口跑 update (root 级)。
func TestLuciSessionRequiresRootOrAppACL(t *testing.T) {
	cases := []struct {
		name string
		body string
		want bool
	}{
		{"root", "printf '%s\\n' '{\"values\":{\"username\":\"root\"}}'\n", true},
		{"guest without acl", "printf '%s\\n' '{\"values\":{\"username\":\"guest\"}}'\n", false},
		{"guest with app acl", "printf '%s\\n' '{\"values\":{\"username\":\"guest\",\"access\":{\"luci-app-zeroproxy\":true}}}'\n", true},
		{"guest with other acl", "printf '%s\\n' '{\"values\":{\"username\":\"guest\",\"access\":{\"luci-app-other\":true}}}'\n", false},
		{"empty values", "printf '%s\\n' '{\"values\":{}}'\n", false},
	}
	for _, tc := range cases {
		bin := t.TempDir()
		fakeExecutable(t, bin, "ubus", tc.body)
		t.Setenv("PATH", bin+string(os.PathListSeparator)+os.Getenv("PATH"))
		req := httptest.NewRequest(http.MethodGet, "/", nil)
		req.AddCookie(&http.Cookie{
			Name:  "sysauth",
			Value: "0123456789abcdef0123456789abcdef",
		})
		if got := luciSession(req); got != tc.want {
			t.Fatalf("%s: luciSession = %v, want %v", tc.name, got, tc.want)
		}
	}
}

// 两个入口都补了安全头 (P2-8): 只允许同源 iframe、不许 MIME 嗅探、不带 Referer 出去。
func TestRouteSetsSecurityHeaders(t *testing.T) {
	dir := t.TempDir()
	cfg := serveConfig{
		commonConfig: commonConfig{dir: dir, cli: filepath.Join(dir, "cli")},
		token:        "test-token",
	}
	for _, path := range []string{"/", "/cgi-bin/zeroproxy?a=status&k=test-token"} {
		rec := httptest.NewRecorder()
		route(rec, httptest.NewRequest(http.MethodGet, path, nil), cfg)
		want := map[string]string{
			"X-Frame-Options":         "SAMEORIGIN",
			"Content-Security-Policy": "frame-ancestors 'self'",
			"X-Content-Type-Options":  "nosniff",
			"Referrer-Policy":         "no-referrer",
		}
		for key, value := range want {
			if got := rec.Header().Get(key); got != value {
				t.Fatalf("%s: header %s = %q, want %q", path, key, got, value)
			}
		}
	}
}

// 动作名有两个来源: `?a=` 与 PATH_INFO (`/cgi-bin/zeroproxy/status`)。页面只发 ?a=,
// 但外部脚本/手工路径走 PATH_INFO —— 以前 zpcore 只认 ?a=, 契约与 cgi 不一致。
func TestRouteAcceptsPathInfoAction(t *testing.T) {
	dir := t.TempDir()
	called := filepath.Join(dir, "called")
	cli := fakeExecutable(t, dir, "cli", "printf '%s\\n' \"$*\" >> \""+called+"\"\n")
	cfg := serveConfig{
		commonConfig: commonConfig{dir: dir, cli: cli},
		token:        "test-token",
	}
	req := httptest.NewRequest(
		http.MethodPost,
		"/cgi-bin/zeroproxy/toggle?k=test-token",
		strings.NewReader(`{"on":true}`),
	)
	req.Header.Set("Content-Type", "application/json")
	rec := httptest.NewRecorder()
	route(rec, req, cfg)
	if rec.Code != http.StatusOK {
		t.Fatalf("PATH_INFO toggle status = %d, want 200; body=%s", rec.Code, rec.Body.String())
	}
	got, err := os.ReadFile(called)
	if err != nil {
		t.Fatal(err)
	}
	if strings.TrimSpace(string(got)) != "on" {
		t.Fatalf("PATH_INFO toggle invoked CLI with %q, want on", strings.TrimSpace(string(got)))
	}
}

// 布尔解析与 cgi 对齐: yes/on/大写 也算"开" (以前 cgi 只认 true|1)。
func TestAsBoolMatchesCgiSemantics(t *testing.T) {
	for _, value := range []any{true, "true", "1", "yes", "on", "ON", " Yes "} {
		if !asBool(value) {
			t.Fatalf("asBool(%#v) = false, want true", value)
		}
	}
	for _, value := range []any{false, "false", "0", "no", "off", "", nil, float64(0)} {
		if asBool(value) {
			t.Fatalf("asBool(%#v) = true, want false", value)
		}
	}
}

func TestLuciSessionRejectsErrorsAndMalformedJSON(t *testing.T) {
	cases := []string{
		"printf '%s\\n' 'Command failed: Not found'\n",
		"printf '%s\\n' 'not json'\n",
		"printf '%s\\n' '{\"error\":\"not found\"}'\n",
		"printf '%s\\n' '{\"values\":{}}'\nexit 1\n",
	}
	for _, body := range cases {
		bin := t.TempDir()
		fakeExecutable(t, bin, "ubus", body)
		t.Setenv("PATH", bin+string(os.PathListSeparator)+os.Getenv("PATH"))
		req := httptest.NewRequest(http.MethodGet, "/", nil)
		req.AddCookie(&http.Cookie{
			Name:  "sysauth",
			Value: "0123456789abcdef0123456789abcdef",
		})
		if luciSession(req) {
			t.Fatalf("invalid ubus result was accepted: %q", body)
		}
	}
}

func TestRouteRejectsGETAndAcceptsPOSTForToggle(t *testing.T) {
	dir := t.TempDir()
	called := filepath.Join(dir, "called")
	cli := fakeExecutable(t, dir, "cli", "printf '%s\\n' \"$*\" >> \""+called+"\"\n")
	cfg := serveConfig{
		commonConfig: commonConfig{dir: dir, cli: cli},
		token:        "test-token",
	}

	getReq := httptest.NewRequest(
		http.MethodGet,
		"/cgi-bin/zeroproxy?a=toggle&k=test-token",
		nil,
	)
	getResp := httptest.NewRecorder()
	route(getResp, getReq, cfg)
	if getResp.Code != http.StatusMethodNotAllowed {
		t.Fatalf("GET toggle status = %d, want 405; body=%s", getResp.Code, getResp.Body.String())
	}
	if _, err := os.Stat(called); !os.IsNotExist(err) {
		t.Fatal("GET toggle invoked the CLI")
	}

	postReq := httptest.NewRequest(
		http.MethodPost,
		"/cgi-bin/zeroproxy?a=toggle&k=test-token",
		strings.NewReader(`{"on":false}`),
	)
	postReq.Header.Set("Content-Type", "application/json")
	postResp := httptest.NewRecorder()
	route(postResp, postReq, cfg)
	if postResp.Code != http.StatusOK {
		t.Fatalf("POST toggle status = %d, want 200; body=%s", postResp.Code, postResp.Body.String())
	}
	got, err := os.ReadFile(called)
	if err != nil {
		t.Fatal(err)
	}
	if strings.TrimSpace(string(got)) != "off" {
		t.Fatalf("POST toggle invoked CLI with %q, want off", strings.TrimSpace(string(got)))
	}
}

// 局域网来源直接放行是"无感"的落点: zpcore 只绑局域网地址, 家里的设备不该再要令牌。
// 判据复用 isLANIP; 取不出主机 (空值、无端口、IPv6) 一律 fail closed, 交回令牌判断。
func TestLanSource(t *testing.T) {
	cases := []struct {
		remoteAddr string
		want       bool
	}{
		{"192.168.8.100:54321", true},
		{"10.0.0.5:1234", true},
		{"172.16.0.5:1234", true},
		{"172.31.255.5:1234", true},
		{"127.0.0.1:1234", true},
		{"203.0.113.5:1234", false},
		{"8.8.8.8:53", false},
		{"172.32.0.5:1234", false},
		{"", false},
		{"192.168.8.100", false},
		{"[fe80::1]:1234", false},
	}
	for _, tc := range cases {
		req := httptest.NewRequest(http.MethodGet, "/", nil)
		req.RemoteAddr = tc.remoteAddr
		if got := lanSource(req); got != tc.want {
			t.Errorf("lanSource(%q) = %v, want %v", tc.remoteAddr, got, tc.want)
		}
	}
}

// 局域网来源免令牌只对只读动作成立: 看状态无感放行, 且 Host 必须是本地 IP / 本地名。
// (v5.3.8 把整套写动作也开放给了局域网来源 → 任意网页能跨站 POST 驱动 root 级 CLI。)
func TestAuthorizedLANSourceReadOnlyWithoutToken(t *testing.T) {
	cfg := serveConfig{token: "test-token"}
	req := httptest.NewRequest(http.MethodGet, "/cgi-bin/zeroproxy?a=status", nil)
	req.RemoteAddr = "192.168.8.100:54321"
	req.Host = "192.168.8.1:7878"
	if !authorized(nil, req, cfg, true) {
		t.Fatal("LAN source was rejected for a read-only action without a token")
	}
}

// 写动作没有这种待遇: 局域网来源 + 无令牌 → 拒绝; 页面 GET 时种的 zp_ui cookie 才是凭据。
func TestAuthorizedLANSourceNeedsCredentialForWrites(t *testing.T) {
	cfg := serveConfig{token: "test-token"}
	req := httptest.NewRequest(http.MethodPost, "/cgi-bin/zeroproxy?a=toggle", strings.NewReader(`{"on":true}`))
	req.RemoteAddr = "192.168.8.100:54321"
	req.Host = "192.168.8.1:7878"
	if authorized(nil, req, cfg, false) {
		t.Fatal("LAN write without any credential was accepted")
	}
	withCookie := httptest.NewRequest(http.MethodPost, "/cgi-bin/zeroproxy?a=toggle", strings.NewReader(`{"on":true}`))
	withCookie.RemoteAddr = "192.168.8.100:54321"
	withCookie.Host = "192.168.8.1:7878"
	withCookie.AddCookie(&http.Cookie{Name: "zp_ui", Value: "test-token"})
	if !authorized(nil, withCookie, cfg, false) {
		t.Fatal("LAN write with the seeded cookie was rejected")
	}
}

// DNS rebinding: 攻击者域名解析到路由器 IP 后 Host 仍是外站名, 不能享受局域网免令牌。
func TestHostTrustedRejectsRebindingHost(t *testing.T) {
	cases := map[string]bool{
		"192.168.8.1:7878":  true,
		"127.0.0.1:7878":    true,
		"[::1]:7878":        true,
		"openwrt.lan":       true,
		"router":            true,
		"evil.example":      false,
		"evil.example:7878": false,
		"":                  false,
	}
	for host, want := range cases {
		req := httptest.NewRequest(http.MethodGet, "/cgi-bin/zeroproxy?a=status", nil)
		req.Host = host
		if got := hostTrusted(req); got != want {
			t.Errorf("hostTrusted(%q) = %v, want %v", host, got, want)
		}
	}
	req := httptest.NewRequest(http.MethodGet, "/cgi-bin/zeroproxy?a=status", nil)
	req.RemoteAddr = "192.168.8.100:1"
	req.Host = "evil.example:7878"
	if authorized(nil, req, serveConfig{token: "test-token"}, true) {
		t.Fatal("DNS-rebinding host was accepted without a token")
	}
}

// 页面 GET 给局域网里的浏览器种一份 zp_ui cookie (无感写动作的凭据); Host 不可信时不种。
func TestSeedUICookieOnlyForTrustedLANHost(t *testing.T) {
	cfg := serveConfig{token: "test-token"}
	req := httptest.NewRequest(http.MethodGet, "/", nil)
	req.RemoteAddr = "192.168.8.100:54321"
	req.Host = "192.168.8.1:7878"
	rec := httptest.NewRecorder()
	route(rec, req, cfg)
	seeded := false
	for _, c := range rec.Result().Cookies() {
		if c.Name == "zp_ui" && c.Value == "test-token" && c.HttpOnly && c.SameSite == http.SameSiteLaxMode {
			seeded = true
		}
	}
	if !seeded {
		t.Fatalf("zp_ui cookie was not seeded for a LAN page view: %v", rec.Header())
	}
	rebind := httptest.NewRequest(http.MethodGet, "/", nil)
	rebind.RemoteAddr = "192.168.8.100:54321"
	rebind.Host = "evil.example:7878"
	rec2 := httptest.NewRecorder()
	route(rec2, rebind, cfg)
	for _, c := range rec2.Result().Cookies() {
		if c.Name == "zp_ui" {
			t.Fatal("cookie was seeded for an untrusted Host")
		}
	}
}

// 写动作的跨站防护: 跨站 Origin / Sec-Fetch-Site=cross-site / 非 JSON 请求体一律拒。
func TestWriteGuardRejectsCrossSiteAndNonJSON(t *testing.T) {
	cfg := serveConfig{token: "test-token"}
	call := func(origin, site, ct string) int {
		req := httptest.NewRequest(http.MethodPost, "/cgi-bin/zeroproxy?a=toggle&k=test-token", strings.NewReader(`{"on":true}`))
		req.RemoteAddr = "192.168.8.100:54321"
		req.Host = "192.168.8.1:7878"
		if origin != "" {
			req.Header.Set("Origin", origin)
		}
		if site != "" {
			req.Header.Set("Sec-Fetch-Site", site)
		}
		if ct != "" {
			req.Header.Set("Content-Type", ct)
		}
		rec := httptest.NewRecorder()
		route(rec, req, cfg)
		return rec.Code
	}
	if code := call("http://192.168.8.1:7878", "same-origin", "application/json"); code != http.StatusOK {
		t.Fatalf("same-origin write status = %d, want 200", code)
	}
	if code := call("http://evil.example", "cross-site", "application/json"); code != http.StatusForbidden {
		t.Fatalf("cross-site Origin write status = %d, want 403", code)
	}
	if code := call("", "cross-site", "application/json"); code != http.StatusForbidden {
		t.Fatalf("cross-site fetch-metadata write status = %d, want 403", code)
	}
	if code := call("http://192.168.8.1:7878", "same-origin", "text/plain"); code != http.StatusUnsupportedMediaType {
		t.Fatalf("text/plain write status = %d, want 415", code)
	}
}

// 非局域网来源 + 没带令牌/cookie/会话 → 仍然拒绝。令牌只是退到幕后, 没有白给。
func TestAuthorizedRejectsWANSourceWithoutToken(t *testing.T) {
	cfg := serveConfig{token: "test-token"}
	req := httptest.NewRequest(http.MethodGet, "/cgi-bin/zeroproxy?a=status", nil)
	req.RemoteAddr = "203.0.113.5:1234"
	if authorized(nil, req, cfg, true) {
		t.Fatal("WAN source was accepted without any credential")
	}
}
