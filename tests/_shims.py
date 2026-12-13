"""Install tiny stand-ins for pydantic_settings / httpx ONLY when the real packages are missing, so the
pure-logic tests can run in a bare Python. With the real dependencies installed this is a no-op."""
import importlib.util
import os
import sys
import types


def install() -> list[str]:
    used = []
    if importlib.util.find_spec("pydantic_settings") is None:
        m = types.ModuleType("pydantic_settings")

        class BaseSettings:
            def __init__(self, **kw):
                for name in getattr(type(self), "__annotations__", {}):
                    default = getattr(type(self), name)
                    env = os.environ.get(name.upper())
                    if env is not None:
                        default = (env.lower() in ("1", "true", "yes") if isinstance(default, bool)
                                   else type(default)(env))
                    setattr(self, name, kw.get(name, default))

        m.BaseSettings, m.SettingsConfigDict = BaseSettings, dict
        sys.modules["pydantic_settings"] = m
        used.append("pydantic_settings")
    if importlib.util.find_spec("httpx") is None:
        h = types.ModuleType("httpx")

        class HTTPError(Exception): ...
        class TransportError(HTTPError): ...
        class TimeoutException(TransportError): ...
        class HTTPStatusError(HTTPError): ...

        h.HTTPError, h.TransportError, h.TimeoutException, h.HTTPStatusError = HTTPError, TransportError, TimeoutException, HTTPStatusError
        h.AsyncClient = lambda **kw: None
        h.Limits = h.Timeout = lambda *a, **k: None
        sys.modules["httpx"] = h
        used.append("httpx")
    return used
