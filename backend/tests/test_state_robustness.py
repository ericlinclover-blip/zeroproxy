"""状态健壮性 / 落地闭环并发语义的回归测试。. # noqa: CPY001, INP001.

这些用例对应一次 BUG 排查里修掉的几类问题, 每一条都曾经能"静默地"坏事:

  1. state.json 被外部改坏 (字段类型不对) → 之前会让**每个**已登录请求 500,
     现在退化成"该字段用默认值";
  2. 同一个线程嵌套 `with config.locked():` → flock 是**按文件描述符**上锁的,
     第二次 open 再 LOCK_EX 会自己把自己阻塞死 (RLock 可重入骗了我们);
  3. 配置生成器直接 `open(path, "w")` 写盘 → 写一半崩溃就留下半个 config.json,
     Xray 从此起不来, 而这台机器往往是用户唯一能连出去的路;
  4. 后台落地任务的收尾落盘 → 整份旧快照写回, 把这几秒里用户改的开关覆盖掉。.
.
"""
from __future__ import annotations  # noqa: I001
from typing import Any

import copy
import json
import os
import sys
import threading

from zeroproxy import apply, chain_quic, config, routes

# ---------------------------------------------------------------- 1. 坏 state


def test_wrong_typed_fields_fall_back_to_defaults(home: Any) -> Any:  # noqa: ANN401, ARG001
    """类型被改坏的字段必须保留默认值, 而不是把面板打挂。."""
    p = config.paths()
    os.makedirs(p["data_dir"], exist_ok=True)  # noqa: PTH103
    corrupted = {
        "configured": True,
        "domain": "proxy.example.com",
        "sessions": "not-a-dict",      # 之前: 每个已登录请求 AttributeError → 500
        "ports": [1, 2, 3],            # 之前: state["ports"]["reality"] → TypeError
        "nodes": "all-on",             # 之前: nodes.get(...) → AttributeError
        "audit": "oops",               # 之前: 审计分页遍历字符串
        "hysteria_ports": "30001",
        "uuid": 12345,                 # 之前: 拼订阅链接时 int.startswith → 500
        "configured_gate": None,
    }
    with open(p["state"], "w", encoding="utf-8") as fh:  # noqa: PTH123
        json.dump(corrupted, fh)

    state = config.load_state()

    assert isinstance(state["sessions"], dict)  # noqa: S101
    assert isinstance(state["ports"], dict) and state["ports"]["reality"] == 8443  # noqa: PLR2004, PT018, S101
    assert isinstance(state["nodes"], dict) and state["nodes"]["trojan"] is True  # noqa: PT018, S101
    assert isinstance(state["audit"], list)  # noqa: S101
    assert isinstance(state["hysteria_ports"], list)  # noqa: S101
    assert isinstance(state["uuid"], str)  # noqa: S101
    # 类型正常的字段照常恢复: 不能因为修坏字段就把好数据一起丢掉  # noqa: ERA001
    assert state["domain"] == "proxy.example.com"  # noqa: S101
    assert state["configured"] is True  # noqa: S101


def test_corrupted_state_does_not_break_authenticated_requests(client: Any, configured: Any) -> Any:  # noqa: ANN401, ARG001
    """Sessions 被改坏之后, 仪表盘必须还能给出 401/200, 而不是 500。."""
    p = config.paths()
    state = config.load_state()
    state["sessions"] = "broken-on-purpose"
    with open(p["state"], "w", encoding="utf-8") as fh:  # noqa: PTH123
        json.dump(state, fh)

    response = client.get("/api/dashboard")
    assert response.status_code == 401, response.text  # noqa: PLR2004, S101


def test_deeply_nested_state_is_dropped_not_fatal(home: Any) -> Any:  # noqa: ANN401, ARG001
    """上万层嵌套的 JSON 不能被收进 state: 否则之后每次 save_state 都在.
    json.dump 里 RecursionError, 面板从此一次都存不了盘。.
    """
    p = config.paths()
    os.makedirs(p["data_dir"], exist_ok=True)  # noqa: PTH103
    with open(p["state"], "w", encoding="utf-8") as fh:  # noqa: PTH123
        fh.write('{"chain":' * 8000 + "{}" + "}" * 8000)

    # 3.10 的 json C scanner 每层嵌套吃一个 Python 递归帧, 默认 limit 1000 下 8000 层
    # 会在到达 _too_deep 丢弃逻辑之前就 RecursionError (3.12+ 无此问题)。临时抬
    # limit, 让所有版本都走同一条"解析成功 → 丢弃过深垃圾"的路径。
    old_limit = sys.getrecursionlimit()
    sys.setrecursionlimit(max(old_limit, 40000))
    try:
        state = config.load_state()        # 不抛异常
    finally:
        sys.setrecursionlimit(old_limit)
    assert isinstance(state["chain"], dict)  # noqa: S101
    assert "exit" in state["chain"], "过深的垃圾数据不能覆盖默认结构"  # noqa: S101
    config.save_state(state)             # 关键: 还能写回
    assert config.load_state()["chain"]["exit"]["enabled"] is False  # noqa: S101


# ---------------------------------------------------------------- 2. 锁可重入


def test_nested_locked_does_not_deadlock(home: Any) -> Any:  # noqa: ANN401, ARG001
    """同一线程嵌套进入 locked() 不能死锁 (flock 不能重入)。."""
    config.save_state(config.load_state())
    done = threading.Event()
    error: list[BaseException] = []

    def worker() -> None:
        """worker。."""
        try:
            with config.locked():
                config.save_state(config.load_state())
                with config.locked():      # 以前这里会永久阻塞
                    state = config.load_state()
                    state["domain"] = "nested.example.com"
                    config.save_state(state)
        except BaseException as exc:  # noqa: BLE001 - 线程里要如实回报
            error.append(exc)
        done.set()

    thread = threading.Thread(target=worker, daemon=True)
    thread.start()
    assert done.wait(10), "嵌套 locked() 死锁了"  # noqa: S101
    assert not error, error  # noqa: S101
    assert config.load_state()["domain"] == "nested.example.com"  # noqa: S101


def test_lock_held_here_reports_nesting(home: Any) -> Any:  # noqa: ANN401, ARG001
    """test_lock_held_here_reports_nesting。."""
    assert config.lock_held_here() is False  # noqa: S101
    with config.locked():
        assert config.lock_held_here() is True  # noqa: S101
        with config.locked():
            assert config.lock_held_here() is True  # noqa: S101
        assert config.lock_held_here() is True  # noqa: S101
    assert config.lock_held_here() is False  # noqa: S101


# ---------------------------------------------------------------- 3. 原子写盘


def test_atomic_write_text_leaves_no_partial_file(home: Any) -> Any:  # noqa: ANN401, ARG001
    """test_atomic_write_text_leaves_no_partial_file。."""
    target = os.path.join(config.paths()["xray_dir"], "atomic.txt")  # noqa: PTH118
    config.atomic_write_text(target, "hello", mode=0o600)
    with open(target, encoding="utf-8") as fh:  # noqa: PTH123
        assert fh.read() == "hello"  # noqa: S101
    assert os.stat(target).st_mode & 0o777 == 0o600  # noqa: PLR2004, PTH116, S101
    leftovers = [n for n in os.listdir(os.path.dirname(target)) if n.startswith(".zp-")]  # noqa: PTH120, PTH208
    assert leftovers == []  # noqa: S101


def test_generated_configs_are_valid_json(home: Any) -> Any:  # noqa: ANN401, ARG001
    """真正走一遍生成器: 落盘的 config.json 必须是完整可解析的。."""
    from zeroproxy import xray_config  # noqa: PLC0415

    state = config.load_state()
    state["uuid"] = "11111111-2222-3333-4444-555555555555"
    xray_config.write_xray_config(state)
    path = config.paths()["xray_config"]
    with open(path, encoding="utf-8") as fh:  # noqa: PTH123
        parsed = json.load(fh)
    assert "inbounds" in parsed  # noqa: S101
    # write_xray_config 不再自己保存 state —— 落盘由 apply.reapply 统一负责
    assert os.path.exists(path)  # noqa: PTH110, S101


# ---------------------------------------------------------------- 4. 落地收尾


def test_apply_save_keeps_concurrent_changes(client: Any, configured: Any) -> Any:  # noqa: ANN401, ARG001
    """后台闭环收尾时, 不能用旧快照覆盖这几秒里别人写进 state 的改动。."""
    baseline = config.load_state()
    in_flight = copy.deepcopy(baseline)
    # 本次闭环自己的改动
    in_flight["nodes"]["trojan"] = False

    # 与此同时, 另一个请求 (例如用户点了「启停节点」) 已持锁落盘
    with config.locked():
        fresh = config.load_state()
        fresh["nodes"]["vless-ws"] = False
        config.save_state(fresh)

    # 闭环收尾 (此刻未持锁 → 后台任务路径, 只合并自己改过的字段)
    apply._save_merged(in_flight, baseline)  # noqa: SLF001

    final = config.load_state()
    assert final["nodes"]["trojan"] is False, "本次闭环的改动必须生效"  # noqa: S101
    assert final["nodes"]["vless-ws"] is False, "并发的改动不能被旧快照覆盖"  # noqa: S101


# ---------------------------------------------------------------- 5. 其它防御


def test_unknown_node_id_does_not_crash_dashboard(client: Any, configured: Any) -> Any:  # noqa: ANN401, ARG001
    """未知节点 id 不该让仪表盘 500 —— 少一个端口号比整页打不开好。."""
    state = config.load_state()
    assert routes._port_for(state, "no-such-node") == 0  # noqa: S101, SLF001
    assert routes._port_for(state, "vless-ws") == 443  # noqa: PLR2004, S101, SLF001
    assert routes._port_for(state, "vless-reality") == state["ports"]["reality"]  # noqa: S101, SLF001


def test_running_claims_process_recorded_in_pid_file(home: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """Apply 由别的进程拉起时, 面板内存里没有 Popen —— 要按 pid 文件认领。."""
    base = chain_quic.work_dir()
    os.makedirs(base, exist_ok=True)  # noqa: PTH103
    chain_quic._PROCS.clear()  # noqa: SLF001
    with open(os.path.join(base, "exit.pid"), "w", encoding="utf-8") as fh:  # noqa: PTH118, PTH123
        fh.write(f"{os.getpid()} fingerprint-abc")
    monkeypatch.setattr(
        chain_quic, "_cmdline",
        lambda pid: f"/usr/local/bin/hysteria server -c {base}/exit.yaml",  # noqa: ARG005
    )
    assert chain_quic.running("exit") is True  # noqa: S101

    # pid 文件里是 0 / 不存在的进程 → 必须报"没在跑", 不能凭空乐观
    with open(os.path.join(base, "entry-x.pid"), "w", encoding="utf-8") as fh:  # noqa: PTH118, PTH123
        fh.write("0 ")
    assert chain_quic.running("entry-x") is False  # noqa: S101
