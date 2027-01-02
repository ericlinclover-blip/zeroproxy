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

import ast
import copy
import json
import os
import pathlib
import sys
import threading

import pytest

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


def test_sqlite_wins_when_json_mirror_write_fails_at_same_mtime(home: Any, monkeypatch: Any) -> None:  # noqa: ANN401, ARG001
    """DB 先提交、JSON 镜像写失败且 mtime 相同，也不能读回过期状态."""
    state = config.load_state()
    state["domain"] = "before.example.com"
    config.save_state(state)
    state_path = config.paths()["state"]
    db_path = config.paths()["state_db"]
    original_replace = os.replace

    def fail_json_replace(src: Any, dst: Any) -> Any:  # noqa: ANN401
        """只让 state.json 的原子替换失败，模拟断盘/权限故障."""
        if dst == state_path:
            msg = "simulated JSON rename failure"
            raise OSError(msg)
        return original_replace(src, dst)

    monkeypatch.setattr(os, "replace", fail_json_replace)
    updated = copy.deepcopy(state)
    updated["domain"] = "after.example.com"
    with pytest.raises(OSError, match="simulated JSON"):
        config.save_state(updated)

    # 部分文件系统的 mtime 只有秒级精度; DB 是主存, 同 timestamp 时必须优先.
    timestamp = max(pathlib.Path(state_path).stat().st_mtime, pathlib.Path(db_path).stat().st_mtime)
    os.utime(state_path, (timestamp, timestamp))
    os.utime(db_path, (timestamp, timestamp))
    assert config.load_state()["domain"] == "after.example.com"  # noqa: S101


# ---------------------------------------------------------------- 5. mutate_state 事务入口 (Wave B2 第 2 项)


def test_mutate_state_round_trip(home: Any) -> Any:  # noqa: ANN401, ARG001
    """mutate_state 锁内读到最新 state, 改完落盘, 并返回改后的 state。."""
    config.save_state(config.load_state())  # 先铺一份基线
    returned = config.mutate_state(lambda st: st.update(domain="via-mutate.example.com"))
    assert returned["domain"] == "via-mutate.example.com"  # noqa: S101
    assert config.load_state()["domain"] == "via-mutate.example.com"  # noqa: S101
    with open(config.paths()["state"], encoding="utf-8") as fh:  # noqa: PTH123
        assert json.load(fh)["domain"] == "via-mutate.example.com"  # noqa: S101


def test_mutate_state_exception_does_not_persist(home: Any) -> Any:  # noqa: ANN401, ARG001
    """异常路径: fn 抛异常 → 异常原样上抛, 且不落盘 (事务未提交)。."""
    config.save_state({"domain": "before.example.com"})

    def boom(st: dict) -> None:
        """boom。."""
        st["domain"] = "after.example.com"
        msg = "boom"
        raise RuntimeError(msg)

    with pytest.raises(RuntimeError, match="boom"):
        config.mutate_state(boom)
    assert config.load_state()["domain"] == "before.example.com"  # noqa: S101
    with open(config.paths()["state"], encoding="utf-8") as fh:  # noqa: PTH123
        assert json.load(fh)["domain"] == "before.example.com"  # noqa: S101


def test_mutate_state_matches_manual_locked_pattern(home: Any) -> Any:  # noqa: ANN401, ARG001
    """mutate_state(fn) 与手写 `with locked(): load; fn; save` 逐字段等价。."""
    def mutate(st: dict) -> None:
        """mutate。."""
        st["domain"] = "eq.example.com"
        st["steps"] = [{"name": "eq"}]

    def manual() -> dict:
        """manual。."""
        with config.locked():
            st = config.load_state()
            mutate(st)
            config.save_state(st)
            return st

    config.save_state(config.load_state())
    baseline = config.load_state()

    via_helper = config.mutate_state(mutate)
    with open(config.paths()["state"], encoding="utf-8") as fh:  # noqa: PTH123
        disk_via_helper = json.load(fh)

    config.save_state(copy.deepcopy(baseline))  # 重新保存同一份基线快照, 再跑手写模式
    via_manual = manual()
    with open(config.paths()["state"], encoding="utf-8") as fh:  # noqa: PTH123
        disk_via_manual = json.load(fh)

    assert disk_via_helper == disk_via_manual  # noqa: S101
    assert via_helper == via_manual  # noqa: S101


def test_mutate_state_nested_does_not_deadlock(home: Any) -> Any:  # noqa: ANN401, ARG001
    """同一线程嵌套 mutate_state 不能死锁 (locked() 可重入, 见第 2 节)。."""
    config.save_state(config.load_state())
    done = threading.Event()
    error: list[BaseException] = []

    def worker() -> None:
        """worker。."""
        try:
            def outer(st: dict) -> None:
                """outer。."""
                st["domain"] = "outer.example.com"
                config.mutate_state(lambda inner: inner.update(steps=[{"name": "inner"}]))

            config.mutate_state(outer)
        except BaseException as exc:  # noqa: BLE001 - 线程里要如实回报
            error.append(exc)
        done.set()

    thread = threading.Thread(target=worker, daemon=True)
    thread.start()
    assert done.wait(10), "嵌套 mutate_state 死锁了"  # noqa: S101
    assert not error, error  # noqa: S101
    # 文档化语义: 内层先提交、外层最后整份写回 —— 外层加载早于内层提交,
    # 内层写进**自己** state 的字段会被外层覆盖 (与两层 `with locked():` 逐行等价)。
    assert config.load_state()["domain"] == "outer.example.com"  # noqa: S101


#: 调用方事务白名单: 这些写入点自己持锁 / 自定落盘时机, mutate_state 不覆盖。
#: 新增条目必须带理由 (见每条注释) —— 这是防漂移测试的唯一豁免通道。
_TX_CALLER_TRANSACTION = {
    # write_hysteria_config: state 必须与 Hysteria 配置文件同批落盘
    # (build 会现生成 trafficStats 端口/secret); apply.py:286 是调用方事务。
    ("hysteria_config.py", "write_hysteria_config"),
    # _reapply_job: 任务前置落盘 —— 后台线程从磁盘读最新 state, 不先存这次
    # 改动就白改了。同步分支仅 on_result 非 None 时落盘; 异步分支无条件先落盘
    # 再派任务 —— 两处都是调用方事务, 拆不成 mutate_state。
    ("routes/common.py", "_reapply_job"),
    # setup: 两次写跨服务启停, _SETUP_GATE 串行保护, 拆不成两次 mutate_state。
    ("routes/panel.py", "setup"),
}

#: load_state / save_state / mutate_state 的实现本身。
_TX_IMPL_FILES = {"config/store.py"}


def _with_is_locked(node: ast.With) -> bool:
    """该 with 语句的上下文是否 locked() (裸调用或属性访问都算)。."""
    for item in node.items:
        ce = item.context_expr
        if isinstance(ce, ast.Call):
            func = ce.func
            name = func.id if isinstance(func, ast.Name) else func.attr if isinstance(func, ast.Attribute) else ""
            if name == "locked":
                return True
    return False


def _call_name(node: ast.Call) -> str:
    """调用目标的裸名字 (Name.id 或 Attribute.attr)。."""
    func = node.func
    return func.id if isinstance(func, ast.Name) else func.attr if isinstance(func, ast.Attribute) else ""


def _enclosing_function(tree: ast.AST, lineno: int) -> str:
    """包住行号的最内层函数名 (白名单按 (文件, 函数) 查)。."""
    best: tuple[int, str] | None = None
    for node in ast.walk(tree):
        if (
            isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and node.end_lineno is not None
            and node.lineno <= lineno <= node.end_lineno
        ):
            span = node.end_lineno - node.lineno
            if best is None or span < best[0]:
                best = (span, node.name)
    return best[1] if best is not None else ""


def test_state_writes_go_through_a_transaction() -> None:
    """每个 save_state 调用点必须在 locked() 事务内、白名单里、或 store.py 里。.

    根因 (Wave B2 第 2 项): 读-改-写有三种写法 —— with locked() 包住
    load/mutate/save、锁外裸 load/save、helper 代存 (调用方事务)。前两种合法,
    第三种是 lost-update 的漏洞温床: 新增写入点的人只要忘了 `with locked():`,
    并发端点就会互相覆盖。收敛后常规读-改-写一律走 config.mutate_state,
    本测试钉住剩下的白名单, 防它悄悄变大。

    已知盲点: lambda 里的 save_state 由最内层**具名函数**兜住
    (_enclosing_function 沿 FunctionDef 查); 模块级 lambda 里的调用按
    (文件, "") 计, 白名单没有 "" 条目 —— 照样红。
    """
    pkg = pathlib.Path(config.__file__).resolve().parent.parent  # zeroproxy 包根
    violations: list[str] = []
    checked = 0
    for py in sorted(pkg.rglob("*.py")):
        if "__pycache__" in py.parts:
            continue
        rel = str(py.relative_to(pkg))
        if rel in _TX_IMPL_FILES:
            continue
        tree = ast.parse(py.read_text(encoding="utf-8"))
        locked_ranges = [
            (node.lineno, node.end_lineno)
            for node in ast.walk(tree)
            if isinstance(node, ast.With) and _with_is_locked(node)
        ]
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and _call_name(node) == "save_state":
                checked += 1
                if any(a <= node.lineno <= b for a, b in locked_ranges):
                    continue
                if (rel, _enclosing_function(tree, node.lineno)) in _TX_CALLER_TRANSACTION:
                    continue
                violations.append(f"{rel}:{node.lineno}")
    assert not violations, (  # noqa: S101
        "save_state 绕过事务 (不在 locked() 内且不在白名单): " + ", ".join(violations)
        + " —— 用 config.mutate_state(fn) 包住, 或加进 _TX_CALLER_TRANSACTION 并写明理由"
    )
    # 下限 70: 当前实际 73 个 —— 扫描若悄悄失效 (路径错/解析挂) 会掉到 70 以下;
    # 留 3 个的余量给将来合法删除写入点。
    assert checked >= 70, f"只看到 {checked} 个 save_state 调用点 —— AST 扫描可能失效了"  # noqa: S101, PLR2004
