"""Dependency-free test runner:  python tests/run_stdlib.py   (also works under pytest)."""
import asyncio
import importlib
import inspect
import pathlib
import sys
import time
import traceback

HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE)]
import _shims  # noqa: E402

shimmed = _shims.install()
MODULES = ["test_resilience", "test_fmt", "test_router", "test_http", "test_migration", "test_contract", "test_callback_data"]


def main() -> int:
    passed = failed = 0
    print("shims in use:", shimmed or "none (real deps present)")
    for name in MODULES:
        mod = importlib.import_module(name)
        for fn_name, fn in sorted(vars(mod).items()):
            if not fn_name.startswith("test_") or not callable(fn):
                continue
            t0 = time.perf_counter()
            try:
                r = fn()
                if inspect.iscoroutine(r):
                    asyncio.run(r)
                passed += 1
                print(f"PASS {name}.{fn_name} ({(time.perf_counter() - t0) * 1000:.0f} ms)")
            except Exception:  # noqa: BLE001
                failed += 1
                print(f"FAIL {name}.{fn_name}")
                traceback.print_exc()
    print(f"\n{passed} passed, {failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
