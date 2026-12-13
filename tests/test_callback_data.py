"""Telegram rejects callback_data > 64 bytes. Statically evaluate every f-string callback_data in the bot
with worst-case placeholder widths (no aiogram needed)."""
import ast
import pathlib
import re

APP = pathlib.Path(__file__).resolve().parent.parent / "app"
WIDTH = {"key": 10, "job_id": 12, "page": 4, "i": 4, "idx": 4, "p": 12, "total": 4, "n": 4}


def _worst(node: ast.expr) -> int | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return len(node.value.encode())
    if isinstance(node, ast.JoinedStr):
        n = 0
        for v in node.values:
            if isinstance(v, ast.Constant):
                n += len(v.value.encode())
            else:
                names = [x.id for x in ast.walk(v.value) if isinstance(x, ast.Name)] or ["?"]
                n += max(WIDTH.get(x, 8) for x in names) if len(names) == 1 else max(WIDTH.get(x, 8) for x in names) + 2
        return n
    return None


def _collect():
    found = []
    for f in ("bot/keyboards.py", "bot/progress.py", "bot/handlers.py"):
        for n in ast.walk(ast.parse((APP / f).read_text("utf-8"))):
            if isinstance(n, ast.keyword) and n.arg == "callback_data":
                w = _worst(n.value)
                if w is not None:
                    found.append((f, n.value.lineno, w))
    return found


def test_all_callback_data_fit_in_64_bytes():
    found = _collect()
    assert len(found) >= 15, found
    bad = [x for x in found if x[2] > 64]
    assert not bad, bad
    print(f"   {len(found)} callback_data sites, worst case {max(x[2] for x in found)} bytes")


def test_handlers_register_every_prefix_the_keyboards_emit():
    kbs = (APP / "bot/keyboards.py").read_text() + (APP / "bot/progress.py").read_text()
    hs = (APP / "bot/handlers.py").read_text()
    for pref in set(re.findall(r'callback_data=f?"([a-z]+):', kbs)):
        assert f'startswith("{pref}:")' in hs, f"no handler for callback prefix {pref}:"
    for exact in set(re.findall(r'callback_data="([a-z]+)"', kbs)):
        assert f'F.data == "{exact}"' in hs or f'"{exact}": screen_' in hs, f"no handler for {exact}"
