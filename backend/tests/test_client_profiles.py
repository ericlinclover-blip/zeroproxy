"""Client import paths must match the platform, QR URL and downloaded artifact.."""  # noqa: CPY001, INP001.
from urllib.parse import parse_qs, urlsplit  # noqa: I001

import pytest
from conftest import PASSWORD, USERNAME
from fastapi.responses import Response

from zeroproxy import config, share_links
from typing import Any


def login(client: Any) -> Any:  # noqa: ANN401
    """login。."""
    assert client.post("/api/login",json={"username":USERNAME,"password":PASSWORD}).status_code==200  # noqa: PLR2004, S101


def path_of(url: Any) -> Any:  # noqa: ANN401
    """path_of。."""
    parsed=urlsplit(url)
    return parsed.path+"?"+parsed.query


@pytest.mark.parametrize("template",["smart","precision","global","direct"])
def test_android_profile_has_vpn_dns_and_independent_bootstrap(client: Any,configured: Any,template: Any) -> Any:  # noqa: ANN401
    """test_android_profile_has_vpn_dns_and_independent_bootstrap。."""
    with config.locked():
        state=config.load_state()
        state["routing"]["template"]=template
        config.save_state(state)
    url=configured["subscription_formats"]["singbox_android"]
    response=client.get(path_of(url))
    assert response.status_code==200  # noqa: PLR2004, S101
    profile=response.json()
    tun=profile["inbounds"][0]
    assert tun["type"]=="tun" and tun["auto_route"] is True  # noqa: PT018, S101
    assert len(tun["address"])==2 and "interface_name" not in tun and "strict_route" not in tun  # noqa: PLR2004, PT018, S101
    assert profile["route"]["default_domain_resolver"]=="local-dns"  # noqa: S101
    assert {"protocol":"dns","action":"hijack-dns"} in profile["route"]["rules"]  # noqa: S101
    assert profile["dns"]["final"]==("local-dns" if template=="direct" else "proxy-dns")  # noqa: S101
    assert response.headers["content-disposition"]=='attachment; filename="zeroproxy-android.json"'  # noqa: S101
    assert response.headers["cache-control"]=="no-store"  # noqa: S101
    legacy=client.get(path_of(configured["subscription_formats"]["singbox"])).json()
    assert legacy["inbounds"]==[{"type":"mixed","tag":"mixed-in","listen":"127.0.0.1","listen_port":2080}]  # noqa: S101


def test_android_deep_link_qr_download_and_copy_share_the_same_url(client: Any,configured: Any,monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """test_android_deep_link_qr_download_and_copy_share_the_same_url。."""
    from zeroproxy import routes  # noqa: PLC0415
    login(client)
    dash=client.get("/api/dashboard").json()
    copied=dash["subscription_formats"]["singbox_android"]
    deep=urlsplit(dash["deep_links"]["singbox_android"])
    assert parse_qs(deep.query)["url"]==[copied]  # noqa: S101
    monkeypatch.setattr(routes,"_qr_response",lambda data,*args:Response(data))  # noqa: ARG005
    qr=client.get("/api/subscription/qr?format=singbox&client=android")
    assert qr.status_code==200 and qr.text==copied  # noqa: PLR2004, PT018, S101
    assert client.get(path_of(copied)).json()["inbounds"][0]["type"]=="tun"  # noqa: S101


@pytest.mark.parametrize("fmt",["singbox","sing-box","singbox-json","json","singbox-next","singbox14","singbox-1.14","singbox-new"])
def test_json_downloads_have_reliable_server_filename(client: Any,configured: Any,fmt: Any) -> Any:  # noqa: ANN401
    """test_json_downloads_have_reliable_server_filename。."""
    response=client.get(path_of(configured["subscription_url"])+"&format="+fmt)
    assert response.status_code==200  # noqa: PLR2004, S101
    assert response.headers["content-disposition"]=='attachment; filename="zeroproxy-singbox.json"'  # noqa: S101
    assert response.headers["content-type"].startswith("application/json")  # noqa: S101
    assert response.json()["inbounds"][0]["type"]=="mixed"  # noqa: S101


@pytest.mark.parametrize("query",["format=clash&client=android","format=base64&client=android","format=singbox&client=other"])
def test_rejects_incompatible_platform_format_without_falling_back(client: Any,configured: Any,query: Any) -> Any:  # noqa: ANN401
    """test_rejects_incompatible_platform_format_without_falling_back。."""
    login(client)
    assert client.get(path_of(configured["subscription_url"])+"&"+query).status_code==400  # noqa: PLR2004, S101
    assert client.get("/api/subscription/qr?"+query).status_code==400  # noqa: PLR2004, S101


def test_android_download_preserves_last_working_server_credentials(client: Any,configured: Any) -> Any:  # noqa: ANN401
    """test_android_download_preserves_last_working_server_credentials。."""
    from pathlib import Path  # noqa: PLC0415
    with config.locked():
        state=config.load_state()
        good={key:state.get(key) for key in config.RUNTIME_FIELDS}
        config.atomic_write_json(str(Path(config.paths()["data_dir"])/"runtime-last-good.json"),good)
        state["uuid"]="00000000-0000-4000-8000-000000000000"
        state["runtime"].update(status="failed",rollback_state="restored")
        config.save_state(state)
    response=client.get(path_of(configured["subscription_formats"]["singbox_android"]))
    assert response.status_code==200  # noqa: PLR2004, S101
    credentials=[out["uuid"] for out in response.json()["outbounds"] if out.get("type")=="vless"]
    assert good["uuid"] in credentials and state["uuid"] not in credentials  # noqa: PT018, S101


@pytest.mark.parametrize("template",["smart","precision","global","direct"])
@pytest.mark.parametrize("kind",["android","linux"])
def test_profiles_with_real_singbox(client: Any,configured: Any,tmp_path: Any,template: Any,kind: Any) -> Any:  # noqa: ANN401, ARG001
    """test_profiles_with_real_singbox。."""
    import os  # noqa: PLC0415
    import subprocess  # noqa: PLC0415
    binary=os.environ.get("ZP_SINGBOX_BIN")
    if not binary:
        pytest.skip("需要真实 sing-box 二进制 (ZP_SINGBOX_BIN)")
    state=config.load_state()
    text=share_links.singbox_android_profile(state,template) if kind=="android" else share_links.singbox_profile(state,template)
    candidate=tmp_path/f"{template}-{kind}.json"
    candidate.write_text(text)
    result=subprocess.run([binary,"check","-c",str(candidate)],text=True,capture_output=True,timeout=20, check=False)  # noqa: S603
    assert result.returncode==0,(result.stdout+result.stderr)[-1600:]  # noqa: S101


def test_phone_device_subscription_uses_android_profile(client: Any, configured: Any) -> None:  # noqa: ANN401, ARG001
    """配对 phone 必须拿到 Android TUN profile，不能回退成桌面 mixed inbound."""
    login(client)
    pair = client.post("/api/devices/pair", json={"label": "Android phone"}).json()
    registered = client.post(
        "/c/pair",
        json={
            "code": pair["code"],
            "kind": "phone",
            "hostname": "Android-phone",
            "arch": "arm64",
            "os": "Android",
            "version": "0.1.0",
        },
    )
    assert registered.status_code == 200, registered.text  # noqa: PLR2004, S101
    device = registered.json()
    response = client.get(
        f"/c/sub/{device['id']}?format=singbox-next&rules=global",
        headers={"Authorization": f"Bearer {device['secret']}"},
    )
    assert response.status_code == 200, response.text  # noqa: PLR2004, S101
    profile = response.json()
    assert profile["inbounds"][0]["type"] == "tun"  # noqa: S101
    assert profile["inbounds"][0]["auto_route"] is True  # noqa: S101
    assert profile["route"]["default_domain_resolver"] == "local-dns"  # noqa: S101
    assert {"protocol": "dns", "action": "hijack-dns"} in profile["route"]["rules"]  # noqa: S101
