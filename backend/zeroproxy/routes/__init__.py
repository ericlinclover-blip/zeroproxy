"""ZeroProxy API 路由包。. # noqa: CPY001.

拆分自原 routes.py (5926 行): common (共享 helper) + panel / chain_routes /
wireguard / clients / diagnostics / system_routes / maintenance 七个领域模块。
`from zeroproxy import routes` 仍可用:
本包把各模块的公开/私有名字全部再导出, 兼容 routes._APPLY_JOBS、
routes.rollback_network_change 等既有引用。.
.
"""
import importlib as _importlib  # noqa: I001

from . import common
from .common import *  # noqa: F403
from typing import Any

_common_all = dir(common)
# 必须用 importlib: `from .common import *` 已把包属性 wireguard 设为
# zeroproxy.wireguard 领域模块, `from . import wireguard` 会命中它而不再
# 加载 routes.wireguard 子模块 (其 9 条路由就此不注册)。

_chain_routes = _importlib.import_module(".chain_routes", __package__)
_clients = _importlib.import_module(".clients", __package__)
_panel = _importlib.import_module(".panel", __package__)
_diagnostics = _importlib.import_module(".diagnostics", __package__)
_maintenance = _importlib.import_module(".maintenance", __package__)
_system_routes = _importlib.import_module(".system_routes", __package__)
_wireguard = _importlib.import_module(".wireguard", __package__)
_ai = _importlib.import_module(".ai", __package__)

# 收集各子模块顶层名字, 供 routes.<name> 兼容访问
import sys as _sys  # noqa: E402

for _name in [n for n in _common_all if not n.startswith("__")] + [n for n in dir(_panel) if not n.startswith("__")] + [n for n in dir(_diagnostics) if not n.startswith("__")] + [n for n in dir(_maintenance) if not n.startswith("__")] + [n for n in dir(_system_routes) if not n.startswith("__")] + [n for n in dir(_chain_routes) if not n.startswith("__")] + [n for n in dir(_wireguard) if not n.startswith("__")] + [n for n in dir(_clients) if not n.startswith("__")] + [n for n in dir(_ai) if not n.startswith("__")]:
    for _src in (_panel, _diagnostics, _maintenance, _system_routes, _chain_routes, _wireguard, _clients, _ai, common):
        if hasattr(_src, _name):
            globals()[_name] = getattr(_src, _name)
            break
del _name, _src

# monkeypatch.setattr(routes, 'X', v) 必须同步到子模块命名空间:
# 函数按 __globals__ (子模块 __dict__) 查名字, 只改包层会补丁落空。
# 把包换成会向各子模块广播 __setattr__ 的模块子类。
class _RoutesPropagatingModule(_sys.modules[__name__].__class__):  # type: ignore[misc]
    _subs = (_panel, _diagnostics, _maintenance, _system_routes, _chain_routes, _wireguard, _clients, _ai, common)

    def __setattr__(self, name: Any, value: Any) -> Any:  # noqa: ANN401
        super().__setattr__(name, value)
        for _sub in self._subs:
            if hasattr(_sub, name):
                _sub.__dict__[name] = value


_sys.modules[__name__].__class__ = _RoutesPropagatingModule
del _sys
