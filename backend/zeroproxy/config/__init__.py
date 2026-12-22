"""ZeroProxy 运行时状态包 (v4.2.0 拆分自原 config.py)。

defaults (常量/DEFAULTS/_merge) + store (paths/locked/SQLite 读写) + audit。
`from zeroproxy import config` 与 `from .config import load_state` 仍可用:
本包把各子模块名字全部再导出。
"""
# store/audit 的 __all__ 补进包级, 供 `from .config import *` 与 mypy 解析
import sys as _sys

from . import audit as _audit  # noqa: F401
from . import defaults as _defaults  # noqa: F401
from . import store as _store  # noqa: F401
from .audit import *  # noqa: F401,F403
from .defaults import *  # noqa: F401,F403
from .store import *  # noqa: F401,F403

for _mod in (_defaults, _store, _audit):
    for _name in getattr(_mod, '__all__', []):
        if _name not in globals():
            globals()[_name] = getattr(_mod, _name)
    # 私有顶层函数 (_archive_audit 等) 不在 __all__ 里, 测试/外部仍按
    # `config._archive_audit` 访问, 补导出 (与 routes 包的兼容层同理)。
    for _name in dir(_mod):
        if _name.startswith('_') and not _name.startswith('__') and _name not in globals():
            globals()[_name] = getattr(_mod, _name)
del _mod, _name, _sys
