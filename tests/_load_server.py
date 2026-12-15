"""测试辅助：在没有服务器环境的地方导入 server.py，打印注册的工具。

用法：python tests/_load_server.py   （身份由环境变量 DAFEIYU_ROLE 决定）
pyncm 已从 PyPI 下架，这里塞一个假模块，只为能导入，不会真的调用。
"""
import asyncio
import json
import pathlib
import sys
import types

ROOT = pathlib.Path(__file__).resolve().parents[1] / "dafeiyu-mcp"
sys.path.insert(0, str(ROOT))

if "pyncm" not in sys.modules:
    try:
        import pyncm  # noqa: F401
    except ImportError:
        fake = types.ModuleType("pyncm")
        apis = types.ModuleType("pyncm.apis")
        track = types.ModuleType("pyncm.apis.track")
        fake.apis = apis
        apis.track = track
        apis.WeapiCryptoRequest = lambda f: f       # 装饰器，原样返回
        apis.login = types.ModuleType("pyncm.apis.login")
        track.GetTrackDetail = lambda *a, **k: {}
        sys.modules.update({"pyncm": fake, "pyncm.apis": apis, "pyncm.apis.track": track,
                            "pyncm.apis.login": apis.login})


def tools():
    import server
    return [{"name": t.name, "doc": t.description or ""} for t in asyncio.run(server.mcp.list_tools())]


if __name__ == "__main__":
    print(json.dumps(tools(), ensure_ascii=False))
