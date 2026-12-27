//! 端到端全链路模拟测试:
//! 面板生成 zeroproxy:// 深链 → Windows 注册表协议条目校验 ("URL Protocol" + NSIS 钩子)
//! → Windows Shell 展开 argv → find_deep_link_arg → PairingTicket::parse_url
//! → POST /c/pair → 获取 DeviceCredential → DPAPI/本地落盘验证
//! 同时覆盖 .zpconnect 双击路径与同源 PE 更新包下载校验。

use std::io::{Read, Write};
use std::net::TcpListener;
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::SystemTime;
use zeroproxy_windows_lib::core::pairing::PairingTicket;
use zeroproxy_windows_lib::platform::{autostart, protocol, sysinfo};
use zeroproxy_windows_lib::services::panel_client::PanelClient;

/// 启动一次性迷你 HTTP 测试面板，返回 (base_url, 收到的 /c/pair 请求体记录, 线程句柄)。
fn spawn_mock_panel(expected_code: &'static str) -> (String, Arc<Mutex<Vec<String>>>, thread::JoinHandle<()>) {
    let listener = TcpListener::bind("127.0.0.1:0").expect("bind mock panel");
    let addr = listener.local_addr().unwrap();
    let seen = Arc::new(Mutex::new(Vec::new()));
    let seen_bg = Arc::clone(&seen);

    let handle = thread::spawn(move || {
        // 服务最多 4 次请求（深链配对 + .zpconnect 配对 + latest + download）
        for _ in 0..4 {
            let Ok((mut stream, _)) = listener.accept() else {
                break;
            };
            let _ = stream.set_read_timeout(Some(std::time::Duration::from_secs(3)));
            let mut raw = Vec::new();
            let mut buf = [0u8; 4096];
            let mut content_len: usize = 0;
            let mut header_end: Option<usize> = None;
            loop {
                match stream.read(&mut buf) {
                    Ok(0) => break,
                    Ok(n) => {
                        raw.extend_from_slice(&buf[..n]);
                        if header_end.is_none() {
                            if let Some(pos) = raw.windows(4).position(|w| w == b"\r\n\r\n") {
                                header_end = Some(pos + 4);
                                let headers = String::from_utf8_lossy(&raw[..pos]);
                                for line in headers.lines() {
                                    if let Some((k, v)) = line.split_once(':') {
                                        if k.eq_ignore_ascii_case("content-length") {
                                            content_len = v.trim().parse().unwrap_or(0);
                                        }
                                    }
                                }
                            }
                        }
                        if let Some(end) = header_end {
                            if raw.len() >= end + content_len {
                                break;
                            }
                        }
                    }
                    Err(_) => break,
                }
            }
            let head_end = header_end.unwrap_or(raw.len());
            let head = String::from_utf8_lossy(&raw[..head_end]).to_string();
            let first_line = head.lines().next().unwrap_or("");
            let body = String::from_utf8_lossy(&raw[head_end..]).to_string();

            if first_line.starts_with("POST /c/pair ") {
                seen_bg.lock().unwrap().push(body.clone());
                let req: serde_json::Value = serde_json::from_str(&body).unwrap_or_default();
                if req["code"].as_str() == Some(expected_code) {
                    let resp_body = serde_json::json!({
                        "id": "dv11223344",
                        "secret": "sec-mock-token-998877",
                        "name": "Eric-Win11",
                        "kind": "desktop",
                        "domain": "panel.zeroproxy.test",
                        "desired": true,
                        "rev": "rev-20261226"
                    })
                    .to_string();
                    let resp = format!(
                        "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{}",
                        resp_body.len(),
                        resp_body
                    );
                    let _ = stream.write_all(resp.as_bytes());
                } else {
                    let err = r#"{"error":"配对码无效或已过期"}"#;
                    let resp = format!(
                        "HTTP/1.1 403 Forbidden\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{}",
                        err.len(),
                        err
                    );
                    let _ = stream.write_all(resp.as_bytes());
                }
            } else if first_line.starts_with("GET /c/windows/app/latest") {
                let resp_body = serde_json::json!({
                    "version": "9.9.9",
                    "panel_version": "5.4.13",
                    "download_path": "/c/windows/app/download"
                })
                .to_string();
                let resp = format!(
                    "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{}",
                    resp_body.len(),
                    resp_body
                );
                let _ = stream.write_all(resp.as_bytes());
            } else if first_line.starts_with("GET /c/windows/app/download") {
                assert!(
                    head.contains("authorization: Bearer sec-mock-token-998877")
                        || head.contains("Authorization: Bearer sec-mock-token-998877"),
                    "更新下载必须走 Authorization: Bearer 头，不能把 secret 暴露在 URL"
                );
                let mut pe = vec![0u8; 2048];
                pe[0] = b'M';
                pe[1] = b'Z';
                let resp_head = format!(
                    "HTTP/1.1 200 OK\r\nContent-Type: application/vnd.microsoft.portable-executable\r\nContent-Length: {}\r\nConnection: close\r\n\r\n",
                    pe.len()
                );
                let _ = stream.write_all(resp_head.as_bytes());
                let _ = stream.write_all(&pe);
            } else {
                let _ = stream.write_all(b"HTTP/1.1 404 Not Found\r\nContent-Length: 0\r\nConnection: close\r\n\r\n");
            }
        }
    });

    (format!("http://{addr}"), seen, handle)
}

#[tokio::test]
async fn full_deep_link_wakeup_and_pairing_chain_e2e() {
    let expected_code = "paircode20261226xyz";
    let (panel_base, seen, server_handle) = spawn_mock_panel(expected_code);

    // 1. 验证 Windows 协议注册表项 (含强制 "URL Protocol" = "") 与 NSIS 钩子一致性
    let exe = r"C:\Users\Eric\AppData\Local\ZeroProxy\ZeroProxy.exe";
    let entries = protocol::registry_entries(exe);
    assert!(
        entries.iter().any(|e| {
            e.sub_key == "Software\\Classes\\zeroproxy"
                && e.value_name == Some("URL Protocol")
                && e.value_data.is_empty()
        }),
        "缺少强制命名值 URL Protocol = \"\""
    );
    let cmd_entry = entries
        .iter()
        .find(|e| e.sub_key == "Software\\Classes\\zeroproxy\\shell\\open\\command")
        .expect("missing shell open command");
    assert_eq!(cmd_entry.value_data, format!("\"{exe}\" \"%1\""));

    // 同步核对 installer-hooks.nsh 在安装期注册了同一套键且卸载期全量清除
    let nsh = std::fs::read_to_string(concat!(env!("CARGO_MANIFEST_DIR"), "/installer-hooks.nsh"))
        .expect("read installer-hooks.nsh");
    assert!(nsh.contains(r#"WriteRegStr HKCU "Software\Classes\zeroproxy" "URL Protocol" """#));
    assert!(nsh.contains(r#"DeleteRegKey HKCU "Software\Classes\zeroproxy""#));
    assert!(nsh.contains(r#"DeleteRegKey HKCU "Software\Classes\.zpconnect""#));
    assert!(nsh.contains(r#"DeleteRegValue HKCU "Software\Microsoft\Windows\CurrentVersion\Run" "ZeroProxy""#));
    assert!(nsh.contains(autostart::CLEANUP_UNINSTALL_ARG));

    // 2. 模拟面板 _mac_connect_bundle 生成的深链 URL (urlencode panel/code/insecure)
    let encoded_panel = panel_base.replace(':', "%3A").replace('/', "%2F");
    let deep_link = format!("zeroproxy://pair?panel={encoded_panel}&code={expected_code}&insecure=0");

    // 3. 模拟浏览器唤起 Windows Shell 按 shell\open\command 传入 argv (带引号场景)
    let argv = vec![exe.to_string(), format!("\"{deep_link}\"")];
    let extracted = protocol::find_deep_link_arg(&argv).expect("应从 argv 提取出深链");
    assert_eq!(extracted, deep_link);

    // 4. 客户端解析深链参数
    let ticket = PairingTicket::parse_url(&extracted, SystemTime::now()).expect("深链解析应成功");
    assert_eq!(ticket.panel_url, panel_base);
    assert_eq!(ticket.code, expected_code);
    assert!(!ticket.insecure_tls);

    // 5. 真实向模拟面板 POST /c/pair 完成设备绑定
    let client = PanelClient::new(ticket.insecure_tls);
    let cred = client
        .pair(
            &ticket,
            &sysinfo::hostname(),
            &sysinfo::hardware_model(),
            sysinfo::cpu_arch(),
            &sysinfo::os_summary(),
            zeroproxy_windows_lib::APP_VERSION,
        )
        .await
        .expect("POST /c/pair 应返回有效设备凭据");
    assert_eq!(cred.device_id, "dv11223344");
    assert_eq!(cred.secret, "sec-mock-token-998877");
    assert_eq!(cred.domain, "panel.zeroproxy.test");
    assert_eq!(cred.config_rev, "rev-20261226");

    // 核对上报给面板的字段契约
    let req_body: serde_json::Value =
        serde_json::from_str(&seen.lock().unwrap()[0]).expect("parse pair body");
    assert_eq!(req_body["kind"], "desktop");
    assert_eq!(req_body["arch"], "amd64");
    assert!(req_body["os"].as_str().unwrap().to_lowercase().starts_with("windows"));

    // 6. 同时模拟入口 3: 双击 .zpconnect 文件唤醒绑定
    let tmp = tempfile::tempdir().unwrap();
    let zp_path = tmp.path().join("ZeroProxy-panel.zpconnect");
    std::fs::write(
        &zp_path,
        serde_json::json!({
            "format": "zeroproxy-mac-connect",
            "version": 1,
            "panel": panel_base,
            "domain": "panel.zeroproxy.test",
            "code": expected_code,
            "insecure": false,
            "expires_at": 0
        })
        .to_string(),
    )
    .unwrap();
    let argv_file = vec![exe.to_string(), zp_path.to_string_lossy().to_string()];
    let extracted_file = protocol::find_zpconnect_arg(&argv_file).expect("应识别 .zpconnect 参数");
    let file_ticket =
        PairingTicket::parse_file(&extracted_file, SystemTime::now()).expect("解析 .zpconnect 应成功");
    let cred2 = client
        .pair(
            &file_ticket,
            "WinHost",
            "PC",
            "amd64",
            "Windows 11 (build 22631)",
            zeroproxy_windows_lib::APP_VERSION,
        )
        .await
        .expect(".zpconnect 配对成功");
    assert_eq!(cred2.device_id, "dv11223344");

    // 7. 顺带验证在线更新元数据查询 + 强制签名拦截 (无清单拒绝) + shadow 逃生下载与 PE 魔数校验
    let latest = client.fetch_latest_app(&cred).await.expect("查询最新版本应成功");
    assert_eq!(latest.version, "9.9.9");
    let dl_dest = tmp.path().join("ZeroProxy-Setup-9.9.9.exe");
    let blocked = client
        .download_update_installer(
            &cred,
            latest.download_path.as_deref().unwrap_or("/c/windows/app/download"),
            latest.sha256.as_deref(),
            latest.manifest.as_ref(),
            zeroproxy_windows_lib::core::release_signing::SigningMode::Enforce,
            &dl_dest,
        )
        .await;
    assert!(blocked.is_err(), "enforce 模式下缺少签名清单必须拒绝下载");
    assert!(!dl_dest.exists());
    client
        .download_update_installer(
            &cred,
            latest.download_path.as_deref().unwrap_or("/c/windows/app/download"),
            latest.sha256.as_deref(),
            latest.manifest.as_ref(),
            zeroproxy_windows_lib::core::release_signing::SigningMode::Shadow,
            &dl_dest,
        )
        .await
        .expect("shadow 逃生模式同源更新包下载与 MZ 校验应通过");
    let downloaded = std::fs::read(&dl_dest).unwrap();
    assert!(downloaded.len() >= 1024 && &downloaded[..2] == b"MZ");

    let _ = server_handle.join();
}
