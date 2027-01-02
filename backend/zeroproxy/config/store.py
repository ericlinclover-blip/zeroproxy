import contextlib  # noqa: D100, I001
import logging
from collections.abc import Callable

from .defaults import *  # noqa: F403
from typing import Any

# ---------------------------------------------------------------- 引导令牌

def bootstrap_token() -> str:
    """初始化引导令牌。.

    优先级: 环境变量 ZP_BOOTSTRAP_TOKEN > $ZP_HOME/data/bootstrap_token。
    两者都不存在时返回空串 — 本地开发 (dev.sh) 允许无令牌初始化;
    生产环境由 install.sh 必定写入该文件, 从而关闭「谁先打开面板谁就能
    抢注管理员」的时间窗。.
    .
    """
    env = os.environ.get("ZP_BOOTSTRAP_TOKEN", "").strip()
    if env:
        return env
    try:
        with open(paths()["bootstrap_token"], "r", encoding="utf-8") as fh:  # noqa: PTH123, UP015
            return fh.read().strip()
    except OSError:
        return ""

def write_bootstrap_token(token: str) -> None:
    """原子写入引导令牌 (0600, 消除创建时 0644 窗口)。."""
    _ensure_dirs()
    atomic_write_text(paths()["bootstrap_token"], token.strip() + "\n", mode=0o600)

def clear_bootstrap_token() -> None:
    """作废引导令牌 (初始化成功后调用, 防止重放)。."""
    with contextlib.suppress(OSError):
        os.remove(paths()["bootstrap_token"])

def initialization_traces() -> list[str]:
    """已经存在的初始化痕迹 (文件路径列表)。.

    用途: setup 在没有引导令牌时据此拒绝 —— 一台**已经动过**的机器不该因为
    state.json 被删/坏而重新变成"谁先打开谁初始化"。判据刻意选那些只有初始化
    才会产生的文件 (state.json / 证书 / nginx 配置 / xray 配置), 空目录不算。.
    .
    """
    p = paths()
    seen: list[str] = []
    for path in (
        p["state"],
        p["state_db"],
        p["cert_file"],
        p["cert_key"],
        p["panel_cert"],
        p["nginx_etc"],
        p["nginx_home"],
        p["xray_config"],
    ):
        if not path:
            continue
        try:
            if os.path.exists(path):
                seen.append(path)
        except OSError:  # pragma: no cover - 权限异常时当作"看不见"
            continue
    return seen



# ---------------------------------------------------------------- 状态读写

@contextlib.contextmanager
def locked() -> Any:  # noqa: ANN401
    """读-改-写事务互斥锁。.

    进程内 threading.RLock (可重入, 允许嵌套), 进程间 fcntl.flock。
    锁文件独立于 state.json, 避免 rename 让锁失效。「读 → 改 → 写」应整体
    包在 `with locked():` 内。

    嵌套调用 (同一线程第二次进入) 只复用外层的锁: flock 不能重入, 见 _LOCK_DEPTH。.
    .
    """
    with LOCK:
        depth = int(getattr(_LOCK_DEPTH, "depth", 0) or 0)
        if fcntl is None or depth > 0:
            _LOCK_DEPTH.depth = depth + 1
            try:
                yield
            finally:
                _LOCK_DEPTH.depth = depth
            return
        _ensure_dirs()
        fd = os.open(paths()["lock"], os.O_CREAT | os.O_RDWR, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            _LOCK_DEPTH.depth = depth + 1
            yield
        finally:
            _LOCK_DEPTH.depth = depth
            try:
                fcntl.flock(fd, fcntl.LOCK_UN)
            finally:
                os.close(fd)

def lock_held_here() -> bool:
    """当前线程是否已经持有配置锁 (即正处在一次 `with locked():` 里)。.

    给"收尾落盘"这类逻辑用: 持锁期间**不可能**有别的写入者 (其它线程/进程都卡在
    同一把 flock 上), 所以此刻内存里的 state 就是权威的; 反之 (锁外跑了几秒的
    后台任务) 就必须只合并自己改过的字段, 免得覆盖别人在这期间写的东西。.
    .
    """
    return int(getattr(_LOCK_DEPTH, "depth", 0) or 0) > 0

def _db_schema_note(conn: sqlite3.Connection) -> str:
    """轻量读钩子: 比对 meta.db_schema 与程序 DB_SCHEMA_VERSION, 不一致时返回说明 (只记录, 不做自动迁移)。."""
    try:
        row = conn.execute("SELECT value FROM meta WHERE key = 'db_schema'").fetchone()
    except sqlite3.Error:
        return ""
    stored = str(row[0]) if row is not None and row[0] else ""
    if not stored or stored == str(DB_SCHEMA_VERSION):
        return ""
    return f"state.db 结构版本 {stored} 与程序版本 {DB_SCHEMA_VERSION} 不一致 (仅记录, 暂无自动迁移)"


def _state_db_read(path: str) -> Any:  # noqa: ANN401
    """从 state.db 读整份 state; 库不存在/损坏/无行返回 None (调用方决定是否报错)。."""
    if not os.path.exists(path):
        return None
    conn = sqlite3.connect(path)
    try:
        row = conn.execute("SELECT value FROM kv WHERE key = 'state'").fetchone()
        data = json.loads(row[0]) if row is not None else None
        note = _db_schema_note(conn)
        if note:
            logging.getLogger(__name__).warning("%s", note)
    except (sqlite3.Error, json.JSONDecodeError, RecursionError, UnicodeDecodeError, OSError):
        return None
    finally:
        conn.close()  # 显式 close: 不留滞留连接, 避免 GC 延迟的 checkpoint 改写主库 mtime
    return data if isinstance(data, dict) else None

def _state_db_write(path: str, state: dict) -> None:
    """事务写 state.db (schema v1): 预建 0600 + journal_mode=DELETE + synchronous=FULL。."""
    # P1-02: 先以 0600 预建文件再交 sqlite3.connect, 消除首次建库 0644 明文凭据暴露窗口;
    # 单行 KV 改用 DELETE 日志模式, 事务提交即落主库, 杜绝 -wal/-shm 0644 残留与崩溃 mtime 滞后。
    fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
    os.close(fd)
    with contextlib.suppress(OSError):
        os.chmod(path, 0o600)
    conn = sqlite3.connect(path)
    try:
        with conn:  # __exit__ 自动 commit
            conn.execute("PRAGMA journal_mode=DELETE")
            conn.execute("PRAGMA synchronous=FULL")
            conn.execute(
                "CREATE TABLE IF NOT EXISTS kv (key TEXT PRIMARY KEY, value TEXT NOT NULL)",
            )
            conn.execute(
                "CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)",
            )
            conn.execute("INSERT OR REPLACE INTO kv VALUES ('state', ?)", (json.dumps(state, ensure_ascii=False),))
            conn.execute("INSERT OR REPLACE INTO meta VALUES ('db_schema', ?)", (str(DB_SCHEMA_VERSION),))
    finally:
        conn.close()
    for target in (path, path + "-wal", path + "-shm", path + "-journal"):
        if os.path.exists(target):
            with contextlib.suppress(OSError):
                os.chmod(target, 0o600)

def load_state() -> dict:
    """读状态并补齐默认结构 (v4.0.0: SQLite 主存 + JSON 镜像, 按 mtime 取新者)。.

    save_state 先写 DB、再写 JSON 镜像, 故正常情况下 JSON 更新; 若进程在两写
    之间崩溃, DB 更新而 JSON 陈旧 —— mtime 判定正好取 DB。mtime 相同（部分文件系统
    只有秒级精度）时，DB 是主存，也必须优先，避免 JSON 写失败后读回旧状态。人工改
    JSON 且其 mtime 更新则取 JSON。**文件存在但读不出来时抛 StateError, 不回落 DEFAULTS** ——
    静默回落会把已初始化的面板伪装成"还没初始化", setup 引导令牌门禁随之失效 (P2-4)。
    两份都不存在 (真正的第一次启动) 才返回 DEFAULTS。.
    .
    """
    with LOCK:
        _ensure_dirs()
        state = copy.deepcopy(DEFAULTS)
        path = paths()["state"]
        db_path = paths()["state_db"]
        data = None
        db_exists = os.path.exists(db_path)
        db_mtime = max(
            (os.path.getmtime(p) for p in (db_path, db_path + "-wal") if os.path.exists(p)),
            default=0.0,
        )
        use_json = os.path.exists(path) and (
            not db_exists or os.path.getmtime(path) > db_mtime
        )
        if use_json:
            try:
                with open(path, "r", encoding="utf-8") as fh:  # noqa: PTH123, UP015
                    data = json.load(fh)
            except (json.JSONDecodeError, OSError, UnicodeDecodeError, RecursionError) as exc:
                msg = f"状态文件 {path} 无法读取 ({type(exc).__name__}: {exc})。"                     "面板已进入维护态: 请先备份/修复该文件再重启面板, 不要删掉它重新初始化 "                     "(那会丢掉全部节点凭据与设备注册)。"  # noqa: ISC001
                raise StateError(
                    msg,
                ) from exc
            if not isinstance(data, dict):
                msg = f"状态文件 {path} 的内容不是对象 ({type(data).__name__}), 已被外部改坏。"                     "请恢复上一份可用备份后重启面板。"  # noqa: ISC001
                raise StateError(
                    msg,
                )
        else:
            data = _state_db_read(db_path)
            if data is None and os.path.exists(db_path):
                msg = f"状态库 {db_path} 无法读取, 已被外部改坏。"                     "请恢复上一份可用备份后重启面板。"  # noqa: ISC001
                raise StateError(
                    msg,
                )
        if data is not None:
            _merge(state, data)
        state["version"] = STATE_VERSION
        ensure_audit_ids(state)
        return state

def state_from(data: dict) -> dict:
    """由外部数据构造完整 state (备份恢复用): DEFAULTS 兜底 + 递归合并 + 版本对齐。.

    缺失的新字段会被自动补齐, 因此旧版本备份也能恢复。.
    .
    """
    state = copy.deepcopy(DEFAULTS)
    if isinstance(data, dict):
        _merge(state, data)
    state["version"] = STATE_VERSION
    return state

def save_state(state: dict) -> None:
    """save_state。."""
    with LOCK:
        _ensure_dirs()
        state["version"] = STATE_VERSION
        state["updated_at"] = int(time.time())
        # 先写 DB (主存), 再写 JSON 镜像: 崩溃窗口里 mtime 判定会取更新的 DB。
        _state_db_write(paths()["state_db"], state)
        path = paths()["state"]
        fd, tmp = tempfile.mkstemp(
            prefix=".state.", suffix=".tmp", dir=os.path.dirname(path),
        )
        try:
            # mkstemp 从创建瞬间就是 0600，避免 rename 后再 chmod 的可见窗口。  # noqa: RUF003
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(state, fh, ensure_ascii=False, indent=2)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, path)
        finally:
            with contextlib.suppress(FileNotFoundError):
                os.remove(tmp)
        with contextlib.suppress(OSError):
            os.chmod(path, 0o600)


def mutate_state(fn: Callable[[dict], Any]) -> dict:
    """读-改-写的**唯一入口**: 锁内 load → fn(state) → save, 返回改后的 state。.

    为什么要有它 (Wave B2 第 2 项, 结构债 B1): 面板里「读-改-写」有三种写法 ——
    `with locked():` 包住 load/mutate/save、锁外裸 load/save、以及 helper 代存
    (调用方事务)。前两种都合法, 第三种是漏洞温床: 新增写入点的人只要忘了
    `with locked():`, 并发端点就会互相覆盖 (lost update)。mutate_state 把事务
    收进一个函数: fn 只碰 state, 锁与落盘由入口负责, 调用方没有忘记的余地。

    语义 (与 `with locked(): state = load_state(); fn(state); save_state(state)`
    逐条等价, 行为不变):

    * fn 就地改 state; 返回任意值会被忽略 —— 本函数返回**改后的 state**,
      供调用方继续构造回执 (不少端点在锁外用这份 state 画响应)。
    * fn 抛异常 → 异常原样上抛, **不落盘** (事务未提交), 锁照常释放。
    * 可嵌套: locked() 是 RLock+flock 双层的可重入锁 (见 locked 的 docstring),
      嵌套语义与两层 `with locked():` 相同 —— 内层先提交, 外层随后整份写回。
    * 跨进程: flock 与 install/upgrade 的 state.lock 快照互斥同一把锁
      (upgrade.sh:151-207), 锁文件独立于 state.json, rename 不会让它失效。

    不在事务里的 save_state 调用点只剩三个「调用方事务」helper (5 个写入点:
    hysteria_config 的随配置文件同落盘、_reapply_job 的任务前置落盘 ×2、
    setup 的 _SETUP_GATE 闭环 ×2), 由 test_state_writes_go_through_a_transaction
    钉住白名单, 防悄悄新增。
    """
    with locked():
        state = load_state()
        fn(state)
        save_state(state)
        return state


def atomic_write_text(path: str, text: str, mode: int = 0o600) -> None:
    """原子写一个文本文件 (临时文件 + fsync + rename)。.

    为什么不能 `open(path, "w").write(...)`: 写一半崩溃 / 断电 / 磁盘满, 留下的
    就是**半个配置** —— Xray 与 Hysteria 2 读到半截 JSON/YAML 会直接拒绝启动,
    下次开机整台机器就没节点了, 而这台机器往往是用户唯一能连出去的路。rename
    在同一文件系统内是原子的, 读方看到的永远是完整的旧版或完整的新版。

    临时文件建在**目标目录里** (而不是 /tmp): 跨文件系统的 rename 会
    `OSError: [Errno 18] Invalid cross-device link` (见 geodata.atomic_install)。.
    .
    """
    directory = os.path.dirname(path) or "."
    os.makedirs(directory, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".zp-", suffix=".tmp", dir=directory)
    try:
        # mkstemp 建出来就是 0600; 需要更宽权限 (nginx 配置) 由调用方显式声明。
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        with contextlib.suppress(OSError):
            os.chmod(tmp, mode)
        os.replace(tmp, path)
    finally:
        with contextlib.suppress(FileNotFoundError):
            os.remove(tmp)

def atomic_write_json(path: str, data: object, mode: int = 0o600) -> None:
    """原子写一份 JSON (缩进 2, 不转义非 ASCII) —— 供各配置生成器共用。."""
    atomic_write_text(path, json.dumps(data, indent=2, ensure_ascii=False) + "\n", mode)

def ensure_audit_ids(state: dict) -> None:
    """给老版本留下的、没有 id 的审计记录补上序号。.

    v2.6.15 之前的记录只有 ts/action/detail/actor; 没有 id 就没法按游标分页
    (新记录一进来, 按条数翻页会错位)。这里按现有顺序补号并推进 audit_seq。.
    .
    """
    entries = state.get("audit")
    if not isinstance(entries, list) or not entries:
        return
    if all(isinstance(e, dict) and int(e.get("id") or 0) > 0 for e in entries):
        return
    seq = int(state.get("audit_seq") or 0)
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        own = int(entry.get("id") or 0)
        if own > seq:
            seq = own
            continue
        seq += 1
        entry["id"] = seq
    state["audit_seq"] = seq

