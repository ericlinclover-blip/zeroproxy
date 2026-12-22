"""Behavior checks for guarded changes, overlap previews and device evidence.."""  # noqa: CPY001, INP001.
import copy  # noqa: I001
from typing import Any
import json
import os
import subprocess
import threading
import time
from pathlib import Path

import pytest

from zeroproxy import apply, change_guard, config, main, routes, share_links
from zeroproxy import device_diagnostics as diagnostics


def arm(state: Any, timeout: Any=90) -> Any:  # noqa: ANN401
    """arm。."""
    identity = change_guard.begin(state, copy.deepcopy(state), "settings", ["ports"], timeout)
    state["ports"]["reality"] += 1
    config.save_state(state)
    change_guard.finish(identity, [{"ok": True}])
    return identity


def test_guard_confirmation_is_idempotent_and_does_not_expose_baseline(client: Any, configured: Any) -> Any:  # noqa: ANN401, ARG001
    """test_guard_confirmation_is_idempotent_and_does_not_expose_baseline。."""
    identity = arm(config.load_state())
    view = client.get(f"/api/changes/{identity}").json()
    assert view["state"] == "awaiting_confirmation"  # noqa: S101
    assert "before" not in view and "keys" not in view  # noqa: PT018, S101
    assert client.post("/api/settings", json={"reality_sni":"www.example.org"}).status_code == 409  # noqa: PLR2004, S101
    assert client.post(f"/api/changes/{identity}/confirm").status_code == 200  # noqa: PLR2004, S101
    assert client.post(f"/api/changes/{identity}/confirm").status_code == 200  # noqa: PLR2004, S101
    assert not change_guard.active(config.load_state())  # noqa: S101
    assert not config.load_state()["pending_change"]["before"]  # noqa: S101


def test_expired_change_cannot_be_confirmed_and_restores_only_owned_fields(client: Any, configured: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """test_expired_change_cannot_be_confirmed_and_restores_only_owned_fields。."""
    original = config.load_state()
    identity = arm(copy.deepcopy(original))
    state = config.load_state()
    state["pending_change"]["deadline"] = time.time() - 1
    state["routing"]["template"] = "global"
    config.save_state(state)
    assert client.post(f"/api/changes/{identity}/confirm").status_code == 409  # noqa: PLR2004, S101
    def reapply(state: Any) -> Any:  # noqa: ANN401
        """reapply。."""
        assert not config.lock_held_here()  # noqa: S101
        assert state["ports"] == original["ports"]  # noqa: S101
        return [{"name":"verify", "ok":True}]
    monkeypatch.setattr(apply, "reapply", reapply)
    assert routes.rollback_network_change()[-1]["ok"]  # noqa: S101
    fresh = config.load_state()
    assert fresh["routing"]["template"] == "global"  # noqa: S101
    assert fresh["pending_change"]["state"] == "rolled_back"  # noqa: S101


def test_restart_immediately_rolls_back_unconfirmed_change(client: Any, configured: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """test_restart_immediately_rolls_back_unconfirmed_change。."""
    identity = arm(config.load_state())
    monkeypatch.setattr(change_guard, "INSTANCE", "new-process")
    assert change_guard.due(config.load_state())  # noqa: S101
    monkeypatch.setattr(apply, "reapply", lambda state: [{"ok":True}])  # noqa: ARG005
    assert client.post(f"/api/changes/{identity}/rollback").json()["ok"]  # noqa: S101
    assert not change_guard.due(config.load_state())  # noqa: S101


def test_watchdog_records_rollback_exception_for_the_panel(client: Any, configured: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """看门狗回滚抛错时, 要把原因写进 pending_change, 界面才能显示。."""
    identity = arm(config.load_state())
    state = config.load_state()
    state["pending_change"]["deadline"] = time.time() - 1
    config.save_state(state)

    def boom(identity: Any=None, force: Any=False) -> Any:  # noqa: ANN401, ARG001, FBT002
        """boom。."""
        msg = "watchdog boom"
        raise RuntimeError(msg)

    monkeypatch.setenv("ZP_CHANGE_GUARD_AUTO", "1")
    monkeypatch.setattr(routes, "rollback_network_change", boom)
    stop = threading.Event()
    worker = threading.Thread(target=main._change_guard_loop, args=(stop, config.home()), daemon=True)  # noqa: SLF001
    worker.start()
    deadline = time.time() + 4
    pending = {}
    while time.time() < deadline:
        pending = config.load_state().get("pending_change") or {}
        if pending.get("state") == "rollback_failed":
            break
        time.sleep(0.1)
    stop.set()
    worker.join(timeout=2)
    assert pending.get("id") == identity  # noqa: S101
    assert pending.get("state") == "rollback_failed"  # noqa: S101
    assert "watchdog boom" in str(pending.get("error") or "")  # noqa: S101
    view = client.get(f"/api/changes/{identity}").json()
    assert view["state"] == "rollback_failed" and "watchdog boom" in view["error"]  # noqa: PT018, S101


def test_rollback_failure_can_retry_but_preserves_external_drift(client: Any, configured: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """test_rollback_failure_can_retry_but_preserves_external_drift。."""
    identity = arm(config.load_state())
    monkeypatch.setattr(apply, "reapply", lambda state: [{"ok":False, "detail":"service failed"}])  # noqa: ARG005
    assert not client.post(f"/api/changes/{identity}/rollback").json()["ok"]  # noqa: S101
    assert config.load_state()["pending_change"]["state"] == "rollback_failed"  # noqa: S101
    monkeypatch.setattr(apply, "reapply", lambda state: [{"ok":True}])  # noqa: ARG005
    assert client.post(f"/api/changes/{identity}/rollback").json()["ok"]  # noqa: S101
    identity = arm(config.load_state())
    state = config.load_state()
    state["ports"]["reality"] += 2
    config.save_state(state)
    assert not client.post(f"/api/changes/{identity}/rollback").json()["ok"]  # noqa: S101
    assert config.load_state()["ports"] == state["ports"]  # noqa: S101


def test_settings_guard_arms_after_success_and_stale_rule_revision_is_rejected(client: Any, configured: Any) -> Any:  # noqa: ANN401, ARG001
    """test_settings_guard_arms_after_success_and_stale_rule_revision_is_rejected。."""
    before = config.load_state()
    response = client.post("/api/settings", json={"reality_sni":"www.example.org", "require_confirmation":True})
    assert response.status_code == 200, response.text  # noqa: PLR2004, S101
    assert response.json()["pending_change"]["state"] == "awaiting_confirmation"  # noqa: S101
    identity = response.json()["pending_change"]["id"]
    assert client.post(f"/api/changes/{identity}/rollback").json()["ok"]  # noqa: S101
    assert config.load_state()["reality"] == before["reality"]  # noqa: S101
    preview = client.post("/api/routing/analyze", json={"custom_rules":{"proxy":["example.com"]}}).json()
    assert client.post("/api/settings", json={"custom_rules":{"direct":["new.example.com"]}}).status_code == 200  # noqa: PLR2004, S101
    assert client.post("/api/settings", json={"custom_rules":preview["rules"], "expected_settings_revision":preview["settings_revision"]}).status_code == 409  # noqa: PLR2004, S101


def analyze(raw: Any, old: Any=None) -> Any:  # noqa: ANN401
    """analyze。."""
    return __import__("zeroproxy.rule_analysis", fromlist=["analyze"]).analyze(raw, old or {}, share_links.normalize_target)


def test_rule_analysis_domains_and_networks_follow_first_match_priority() -> Any:  # noqa: ANN401
    """test_rule_analysis_domains_and_networks_follow_first_match_priority。."""
    result = analyze({"direct":["sub.example.com","10.1.0.0/16","2001:db8:1::/48"],
                      "block":["EXAMPLE.com.","10.0.0.0/8","2001:db8::/32"],
                      "proxy":["sibling.invalid","1.2.3.4"]})
    assert result["counts"]["shadowed"] == 3  # noqa: PLR2004, S101
    assert all(c["earlier"]["group"] == "block" for c in result["conflicts"])  # noqa: S101
    assert result["rules"]["proxy"][-1] == "1.2.3.4/32"  # noqa: S101
    assert not analyze({"proxy":["1.2.3.4/32"]}, {"proxy":["1.2.3.4"]})["changes"]["added"]  # noqa: S101
    assert analyze({"block":["sub.example.com"], "direct":["example.com"]})["counts"]["overlap"] == 1  # noqa: S101
    assert analyze({"block":["1.2.3.4"], "direct":["example.com"]})["total_conflicts"] == 0  # noqa: S101
    assert analyze({"block":["example.com","example.com"]})["counts"]["duplicate"] == 1  # noqa: S101


def test_analysis_bounds_output_and_rejects_unknown_groups() -> Any:  # noqa: ANN401
    """test_analysis_bounds_output_and_rejects_unknown_groups。."""
    result = analyze({"block":["example.com"] * 25})
    assert result["total_conflicts"] == 300 and len(result["conflicts"]) == 200  # noqa: PLR2004, PT018, S101
    assert result["details_truncated"]  # noqa: S101
    with pytest.raises(ValueError):  # noqa: PT011
        analyze({"unknown":["example.com"]})
    with pytest.raises(ValueError):  # noqa: PT011
        analyze({"block":["bad host"]})
    with pytest.raises(ValueError):  # noqa: PT011
        analyze({"block":["example.com"] * 2049})


def test_device_diagnostics_never_accepts_stale_replayed_or_arbitrary_evidence() -> Any:  # noqa: ANN401
    """test_device_diagnostics_never_accepts_stale_replayed_or_arbitrary_evidence。."""
    device = {"report":{"diagnostics":"1"}}
    pending = diagnostics.start(device, 100)
    assert diagnostics.start(device, 101)["id"] == pending["id"]  # noqa: S101
    assert not diagnostics.accept(device, {"id":"wrong", "evidence":{}}, 102)  # noqa: S101
    evidence = {"device":"passed", "dns":"failed", "takeover":["bad"], "packets":4, "http_status":204, "secret":"must-not-copy", "target":"<script>"}
    assert diagnostics.accept(device, {"id":pending["id"], "evidence":evidence}, 110)  # noqa: S101
    assert not diagnostics.accept(device, {"id":pending["id"], "evidence":{}}, 111)  # noqa: S101
    public = diagnostics.view(device, 500)
    assert public["stale"] and public["stages"]["takeover"] == "unknown"  # noqa: PT018, S101
    assert public["stages"]["target"] == "unknown" and "secret" not in json.dumps(public)  # noqa: PT018, S101
    pending = diagnostics.start(device, 501)
    assert not diagnostics.accept(device, {"id":pending["id"], "evidence":{}}, 622)  # noqa: S101
    assert diagnostics.view(device, 622)["state"] == "expired"  # noqa: S101
    with pytest.raises(ValueError):  # noqa: PT011
        diagnostics.start({"report":{}})


def test_device_heartbeat_request_and_result_roundtrip(client: Any, configured: Any) -> Any:  # noqa: ANN401, ARG001
    """test_device_heartbeat_request_and_result_roundtrip。."""
    pair = client.post("/api/devices/pair", json={"label":"test"}).json()
    registration = client.post("/c/pair", json={"code":pair["code"], "name":"test"}).json()
    identity, secret = registration["id"], registration["secret"]
    payload = {"device":identity, "k":secret, "report":{"diagnostics":1}}
    assert client.post("/c/report", json=payload).status_code == 200  # noqa: PLR2004, S101
    queued = client.post(f"/api/devices/{identity}/diagnose").json()
    response = client.post("/c/report", json=payload).json()
    assert response["diagnostic_request"] == queued["id"]  # noqa: S101
    payload["diagnostic"] = {"id":queued["id"], "evidence":{"device":"passed","target":"passed","packets":3}}
    assert client.post("/c/report", json=payload).json()["diagnostic_request"] == ""  # noqa: S101
    view = client.get("/api/devices").json()["devices"]["items"][0]["diagnostic"]
    assert view["state"] == "completed" and view["stages"]["target"] == "passed"  # noqa: PT018, S101


@pytest.mark.parametrize("mode,http,expected", [("tun","204","passed"),("tun","503","failed"),("ebpf","204","unknown")])  # noqa: PT006
def test_real_cli_structured_probe_uses_fixed_bounded_targets(tmp_path: Any, mode: Any, http: Any, expected: Any) -> Any:  # noqa: ANN401
    """test_real_cli_structured_probe_uses_fixed_bounded_targets。."""
    source = (Path(__file__).resolve().parents[1] / "zeroproxy/client/runtime/cli").read_text()
    # Exercise the real function in isolation, with deterministic local commands.
    function = source[source.index("doctor_json() {"):source.index('case "${1:-status}" in')]
    data = tmp_path/"data"
    data.mkdir()
    (data/"caps").write_text("chosen="+mode+"\n")
    bin_dir = tmp_path/"bin"
    bin_dir.mkdir()
    for name, body in {"curl":f'printf "%s" "{http}"\n',"timeout":"exit 0\n","nslookup":"exit 0\n"}.items():
        path = bin_dir/name
        path.write_text("#!/bin/sh\n"+body)
        path.chmod(0o700)
    script = f'ZP_DIR="{data}"; ZP_MIXED=7890\nzp_live_mode() {{ echo {mode}; }}\nrunning() {{ echo yes; }}\ndatapath_packets() {{ echo "12 3"; }}\nentry_endpoints() {{ echo "example.com:443"; }}\ntcp_once() {{ echo ok; }}\n'+function+"\ndoctor_json\n"
    result = subprocess.run(["sh","-c",script], env={**os.environ,"PATH":str(bin_dir)+":/usr/bin:/bin"}, capture_output=True, text=True, timeout=5, check=False)  # noqa: S603, S607
    assert result.returncode == 0, result.stderr  # noqa: S101
    report = json.loads(result.stdout)
    assert report["target"] == expected and report["takeover"] == "observed"  # noqa: PT018, S101
    assert report["entry"] == "observed"  # noqa: S101


def test_watchdog_expires_without_browser_and_never_holds_config_lock(client: Any, configured: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """test_watchdog_expires_without_browser_and_never_holds_config_lock。."""
    import threading  # noqa: PLC0415

    from zeroproxy import main  # noqa: PLC0415
    monkeypatch.setenv("ZP_CHANGE_GUARD_AUTO", "1")
    identity = arm(config.load_state())
    state = config.load_state()
    state["pending_change"]["deadline"] = time.time() - 1
    config.save_state(state)
    done = threading.Event()
    def reapply(state: Any) -> Any:  # noqa: ANN401, ARG001
        """reapply。."""
        assert not config.lock_held_here()  # noqa: S101
        done.set()
        return [{"ok":True}]
    monkeypatch.setattr(apply, "reapply", reapply)
    stop = threading.Event()
    worker = threading.Thread(target=main._change_guard_loop, args=(stop,config.paths()["home"]))  # noqa: SLF001
    worker.start()
    try:
        assert done.wait(4)  # noqa: S101
    finally:
        stop.set()
        worker.join(3)
    assert config.load_state()["pending_change"]["state"] == "rolled_back"  # noqa: S101
    assert client.post(f"/api/changes/{identity}/confirm").status_code == 409  # noqa: PLR2004, S101


def test_applying_change_external_drift_is_never_overwritten(client: Any, configured: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """test_applying_change_external_drift_is_never_overwritten。."""
    state = config.load_state()
    change_guard.begin(state, copy.deepcopy(state), "settings", ["ports"])
    state["pending_change"]["instance"] = "previous-process"
    state["ports"]["reality"] += 2
    config.save_state(state)
    monkeypatch.setattr(apply, "reapply", lambda state: pytest.fail("must not apply a stale baseline"))  # noqa: ARG005
    assert not routes.rollback_network_change()[-1]["ok"]  # noqa: S101
    assert config.load_state()["ports"] == state["ports"]  # noqa: S101


def test_agent_executes_each_request_once_and_reports_result_next_heartbeat(tmp_path: Any) -> Any:  # noqa: ANN401
    """test_agent_executes_each_request_once_and_reports_result_next_heartbeat。."""
    source = (Path(__file__).resolve().parents[1] / "zeroproxy/client/runtime/agent.sh").read_text()
    import re  # noqa: PLC0415
    functions = "\n".join(re.search(rf"^{name}\(\) \{{.*?^\}}", source, re.M | re.S).group(0)  # noqa: FURB167
                          for name in ("diagnostic_payload", "accept_diagnostic"))
    segment = """
BODY="$BODY$(diagnostic_payload "$_b")"',"report":'"$(report_fields_json)"'}'
RESP="$(http_post "$_b/c/report" "$BODY" "$_k")"
accept_diagnostic "$_b" "$RESP"
"""
    bin_dir=tmp_path/"bin"
    bin_dir.mkdir()
    command=bin_dir/"zeroproxy"
    command.write_text('#!/bin/sh\necho run >> "$ZP_DIR/invocations"\nprintf \'{"device":"passed"}\'\n')
    command.chmod(0o700)  # noqa: E501, RUF100
    helper="""
key_of() { printf 'panel'; }
json_get() { printf '%s' "$1" | sed -n 's/.*"'"$2"'"[[:space:]]*:[[:space:]]*"\\([^"]*\\)".*/\\1/p'; }
report_fields_json() { printf '{"diagnostics":1}'; }
http_post() { printf '%s\\n' "$2" >> "$ZP_DIR/bodies"; printf '{"diagnostic_request":"%s"}' "$REQUEST"; }
_b=https://panel.invalid;_k=secret
for REQUEST in aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb 'invalid;command'; do
BODY='{"device":"test"'
"""
    script='export ZP_DIR="'+str(tmp_path)+'"\n'+functions+"\n"+helper+segment+"\ndone\n"
    result=subprocess.run(["sh","-c",script],env={**os.environ,"PATH":str(bin_dir)+":/usr/bin:/bin"},text=True,capture_output=True,timeout=5, check=False)  # noqa: S603, S607
    assert result.returncode == 0, result.stderr  # noqa: S101
    assert (tmp_path/"invocations").read_text().splitlines() == ["run","run"]  # noqa: S101
    bodies=[json.loads(line) for line in (tmp_path/"bodies").read_text().splitlines()]
    assert "diagnostic" not in bodies[0]  # noqa: S101
    assert bodies[1]["diagnostic"]["id"] == "a"*32  # noqa: S101
    assert bodies[3]["diagnostic"]["id"] == "b"*32  # noqa: S101
    assert (tmp_path/"diagnostic-panel.json").stat().st_mode & 0o777 == 0o600  # noqa: PLR2004, S101


def test_failed_step_without_detail_never_starts_confirmation(client: Any, configured: Any) -> Any:  # noqa: ANN401, ARG001
    """test_failed_step_without_detail_never_starts_confirmation。."""
    state = config.load_state()
    identity = change_guard.begin(state, copy.deepcopy(state), "settings", ["ports"])
    config.save_state(state)
    change_guard.finish(identity, [{"name":"failed", "ok":False, "detail":""}])
    assert config.load_state()["pending_change"]["state"] == "rollback_pending"  # noqa: S101
    assert client.post(f"/api/changes/{identity}/confirm").status_code == 409  # noqa: PLR2004, S101


def test_async_task_start_failure_arms_immediate_recovery(client: Any, configured: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """test_async_task_start_failure_arms_immediate_recovery。."""
    monkeypatch.setenv("ZP_APPLY_ASYNC", "1")
    state=config.load_state()
    identity=change_guard.begin(state, copy.deepcopy(state), "settings", ["ports"])
    class CannotStart:
        def __init__(self, **kwargs): pass  # noqa: ANN003, ANN204
        def start(self) -> Any:  # noqa: ANN401
            """start。."""
            msg = "thread unavailable"
            raise RuntimeError(msg)
    monkeypatch.setattr(routes.threading, "Thread", CannotStart)
    with pytest.raises(RuntimeError):
        routes._reapply_job(state, on_result=lambda steps,error: change_guard.finish(identity,steps,error) or [])  # noqa: SLF001
    assert change_guard.due(config.load_state())  # noqa: S101
    assert config.load_state()["pending_change"]["state"] == "rollback_pending"  # noqa: S101


def test_tcp_diagnostic_formats_ipv6_without_changing_tcp_scope(tmp_path: Any) -> Any:  # noqa: ANN401
    """test_tcp_diagnostic_formats_ipv6_without_changing_tcp_scope。."""
    source=(Path(__file__).resolve().parents[1]/"zeroproxy/client/runtime/cli").read_text()
    function=source[source.index("tcp_once() {"):source.index("entry_probe() {")]
    command=tmp_path/"curl"
    command.write_text('#!/bin/sh\nprintf "%s\\n" "$@" > "$PROBE_ARGS"\nprintf "0.03"\n')
    command.chmod(0o700)
    result=subprocess.run(["sh","-c",function+"\ntcp_once 2001:db8::1 443\n"],env={**os.environ,"PATH":str(tmp_path)+":/usr/bin:/bin","PROBE_ARGS":str(tmp_path/"args")},text=True,capture_output=True,timeout=5, check=False)  # noqa: S603, S607
    assert result.stdout == "ok"  # noqa: S101
    args=(tmp_path/"args").read_text().splitlines()
    assert "https://[2001:db8::1]:443/" in args  # noqa: S101
    assert args[args.index("--connect-timeout")+1] == "2"  # noqa: S101
    assert args[args.index("-m")+1] == "4"  # noqa: S101
