"""Dependency-free static checks: syntax, unresolved names and unused imports (a tiny pyflakes).

Run: python tests/static_check.py          (exit code 1 on findings)
"""
from __future__ import annotations

import ast
import builtins
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent / "app"
BUILTINS = set(dir(builtins)) | {"__file__", "__name__", "__doc__"}


def bound_names(tree: ast.AST) -> set[str]:
    names: set[str] = set()
    for n in ast.walk(tree):
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(n.name)
            if not isinstance(n, ast.ClassDef):
                a = n.args
                for x in a.posonlyargs + a.args + a.kwonlyargs + [a.vararg, a.kwarg]:
                    if x:
                        names.add(x.arg)
        elif isinstance(n, ast.Lambda):
            a = n.args
            for x in a.posonlyargs + a.args + a.kwonlyargs + [a.vararg, a.kwarg]:
                if x:
                    names.add(x.arg)
        elif isinstance(n, (ast.Import, ast.ImportFrom)):
            for al in n.names:
                names.add((al.asname or al.name).split(".")[0])
        elif isinstance(n, ast.Name) and isinstance(n.ctx, (ast.Store, ast.Del)):
            names.add(n.id)
        elif isinstance(n, ast.ExceptHandler) and n.name:
            names.add(n.name)
        elif isinstance(n, (ast.Global, ast.Nonlocal)):
            names.update(n.names)
    return names


def check(path: pathlib.Path) -> list[str]:
    src = path.read_text("utf-8")
    try:
        tree = ast.parse(src, str(path))
    except SyntaxError as e:
        return [f"{path}:{e.lineno}: SyntaxError {e.msg}"]
    out, bound = [], bound_names(tree)
    for n in ast.walk(tree):
        if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load) and n.id not in bound | BUILTINS:
            out.append(f"{path.relative_to(ROOT.parent)}:{n.lineno}: undefined name '{n.id}'")
    imported: dict[str, int] = {}
    for n in tree.body:
        if isinstance(n, (ast.Import, ast.ImportFrom)) and not (isinstance(n, ast.ImportFrom) and n.module == "__future__"):
            for al in n.names:
                imported[(al.asname or al.name).split(".")[0]] = n.lineno
    used = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)} | {
        n.value.id for n in ast.walk(tree) if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name)}
    # names used only inside string annotations still count
    text_used = {k for k in imported if f'"{k}' in src or f"'{k}" in src}
    for name, line in imported.items():
        if name not in used and name not in text_used and path.name != "__init__.py":
            out.append(f"{path.relative_to(ROOT.parent)}:{line}: unused import '{name}'")
    return out


def top_level_names(tree: ast.Module) -> set[str]:
    """Names a module exposes: defs, classes, imports and assignments (also inside module-level try/if)."""
    out: set[str] = set()

    def visit(stmts) -> None:
        for n in stmts:
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                out.add(n.name)
            elif isinstance(n, (ast.Import, ast.ImportFrom)):
                out.update((a.asname or a.name).split(".")[0] for a in n.names)
            elif isinstance(n, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
                for t in (n.targets if isinstance(n, ast.Assign) else [n.target]):
                    out.update(x.id for x in ast.walk(t) if isinstance(x, ast.Name))
            elif isinstance(n, ast.Try):
                visit(n.body); [visit(h.body) for h in n.handlers]; visit(n.orelse); visit(n.finalbody)
            elif isinstance(n, (ast.If, ast.With, ast.For, ast.While)):
                visit(n.body); visit(getattr(n, "orelse", []))

    visit(tree.body)
    return out


def check_internal_imports(path: pathlib.Path) -> list[str]:
    """Every `from .x import y` must point at a real module that defines y (catches wiring mistakes)."""
    out = []
    tree = ast.parse(path.read_text("utf-8"))
    for n in ast.walk(tree):
        if not (isinstance(n, ast.ImportFrom) and n.level):
            continue
        base = path.parent
        for _ in range(n.level - 1):
            base = base.parent
        target = base.joinpath(*(n.module.split(".") if n.module else []))
        mod = target.with_suffix(".py") if target.with_suffix(".py").exists() else target / "__init__.py"
        if not mod.exists() and not target.is_dir():
            out.append(f"{path.relative_to(ROOT.parent)}:{n.lineno}: cannot resolve module {'.' * n.level}{n.module or ''}")
            continue
        if not mod.exists():  # namespace package: names must be submodules
            for a in n.names:
                if not (target / f"{a.name}.py").exists() and not (target / a.name).is_dir():
                    out.append(f"{path.relative_to(ROOT.parent)}:{n.lineno}: '{a.name}' is not a module of {n.module}")
            continue
        names = top_level_names(ast.parse(mod.read_text("utf-8")))
        for a in n.names:
            if a.name != "*" and a.name not in names and not (target / f"{a.name}.py").exists():
                out.append(f"{path.relative_to(ROOT.parent)}:{n.lineno}: '{a.name}' not defined in {mod.relative_to(ROOT.parent)}")
    return out


def main() -> int:
    problems = []
    files = sorted(ROOT.rglob("*.py"))
    for f in files:
        problems += check(f) + check_internal_imports(f)
    print(f"checked {len(files)} files")
    for p in problems:
        print(p)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
