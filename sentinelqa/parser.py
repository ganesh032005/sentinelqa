"""Source parsing: module inventory, function metadata and dependency graph."""
from __future__ import annotations

import ast
import re
import sys
from pathlib import Path
from typing import Any

from .ingestion import list_python_files
from .models import FunctionInfo, ModuleInfo

STDLIB = set(getattr(sys, "stdlib_module_names", ()))

_BRANCH_NODES = (ast.If, ast.For, ast.AsyncFor, ast.While, ast.ExceptHandler, ast.With,
                 ast.AsyncWith, ast.Assert, ast.IfExp, ast.comprehension)
_NEST_NODES = (ast.If, ast.For, ast.AsyncFor, ast.While, ast.Try, ast.With, ast.AsyncWith)


def cyclomatic_complexity(node: ast.AST) -> int:
    """McCabe complexity: 1 + decision points."""
    score = 1
    for child in ast.walk(node):
        if isinstance(child, _BRANCH_NODES):
            score += 1
        elif isinstance(child, ast.BoolOp):
            score += len(child.values) - 1
        elif isinstance(child, ast.match_case):
            score += 1
    return score


def max_nesting(node: ast.AST, depth: int = 0) -> int:
    best = depth
    for child in ast.iter_child_nodes(node):
        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        nd = depth + 1 if isinstance(child, _NEST_NODES) else depth
        best = max(best, max_nesting(child, nd))
    return best


def is_test_file(rel: str) -> bool:
    name = Path(rel).name
    return name.startswith("test_") or name.endswith("_test.py") or "/tests/" in f"/{rel}" or name == "conftest.py"


def module_name(rel: Path) -> str:
    parts = list(rel.with_suffix("").parts)
    if parts and parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


class _FuncCollector(ast.NodeVisitor):
    def __init__(self, rel: str, mod: str, lines: list[str]):
        self.rel, self.mod, self.lines = rel, mod, lines
        self.funcs: list[FunctionInfo] = []
        self.classes: list[str] = []
        self._class_stack: list[str] = []

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        self.classes.append(node.name)
        self._class_stack.append(node.name)
        self.generic_visit(node)
        self._class_stack.pop()

    def _visit_func(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        cls = self._class_stack[-1] if self._class_stack else None
        a = node.args
        all_args = [x.arg for x in a.posonlyargs + a.args + a.kwonlyargs]
        ann = {x.arg: ast.unparse(x.annotation) for x in a.posonlyargs + a.args + a.kwonlyargs if x.annotation}
        defaults: dict[str, str] = {}
        pos = a.posonlyargs + a.args
        for arg, d in zip(pos[len(pos) - len(a.defaults):], a.defaults):
            defaults[arg.arg] = ast.unparse(d)
        for arg, d in zip(a.kwonlyargs, a.kw_defaults):
            if d is not None:
                defaults[arg.arg] = ast.unparse(d)
        end = getattr(node, "end_lineno", node.lineno) or node.lineno
        start = min([d.lineno for d in node.decorator_list] + [node.lineno])
        self.funcs.append(FunctionInfo(
            name=node.name,
            qualname=f"{cls}.{node.name}" if cls else node.name,
            file=self.rel, module=self.mod, lineno=node.lineno, end_lineno=end,
            args=all_args, annotations=ann, defaults=defaults,
            returns=ast.unparse(node.returns) if node.returns else None,
            docstring=ast.get_docstring(node), is_method=cls is not None, class_name=cls,
            complexity=cyclomatic_complexity(node), loc=end - node.lineno + 1,
            max_nesting=max_nesting(node), source="\n".join(self.lines[start - 1:end]),
        ))
        # nested functions are intentionally not descended into for the public inventory

    visit_FunctionDef = _visit_func
    visit_AsyncFunctionDef = _visit_func


def parse_module(root: Path, path: Path) -> tuple[ModuleInfo, ast.Module | None]:
    rel = path.relative_to(root)
    rel_s = rel.as_posix()
    text = path.read_text(encoding="utf-8", errors="replace")
    lines = text.splitlines()
    info = ModuleInfo(path=rel_s, module=module_name(rel), loc=len(lines), imports=[], is_test=is_test_file(rel_s))
    try:
        tree = ast.parse(text, filename=rel_s)
    except SyntaxError as e:
        info.parse_error = f"{e.msg} (line {e.lineno})"
        return info, None
    imports: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imports.extend(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.level and node.level > 0:
                base = info.module.split(".")
                if not rel.name == "__init__.py":
                    base = base[:-1]
                base = base[: len(base) - (node.level - 1)] if node.level > 1 else base
                prefix = ".".join(base)
                mod = f"{prefix}.{node.module}" if node.module else prefix
                imports.append(mod.strip("."))
                if not node.module:
                    imports.extend(f"{prefix}.{a.name}".strip(".") for a in node.names)
            elif node.module:
                imports.append(node.module)
                imports.extend(f"{node.module}.{a.name}" for a in node.names)
    info.imports = sorted(set(imports))
    col = _FuncCollector(rel_s, info.module, lines)
    col.visit(tree)
    info.functions, info.classes = col.funcs, col.classes
    return info, tree


def _requirements(root: Path) -> list[str]:
    reqs: set[str] = set()
    for f in ("requirements.txt", "requirements-dev.txt"):
        p = root / f
        if p.exists():
            for line in p.read_text(errors="ignore").splitlines():
                line = line.split("#")[0].strip()
                if line and not line.startswith("-"):
                    reqs.add(re.split(r"[<>=!~\[; ]", line)[0].lower())
    pp = root / "pyproject.toml"
    if pp.exists():
        try:
            import tomllib
            data = tomllib.loads(pp.read_text())
            for dep in data.get("project", {}).get("dependencies", []):
                reqs.add(re.split(r"[<>=!~\[; ]", dep)[0].lower())
        except Exception:
            pass
    return sorted(reqs)


def _find_cycles(graph: dict[str, list[str]]) -> list[list[str]]:
    cycles: list[list[str]] = []
    color: dict[str, int] = {}
    stack: list[str] = []

    def dfs(n: str) -> None:
        color[n] = 1
        stack.append(n)
        for m in graph.get(n, []):
            if color.get(m, 0) == 0:
                dfs(m)
            elif color.get(m) == 1:
                cyc = stack[stack.index(m):] + [m]
                if len(cycles) < 20:
                    cycles.append(cyc)
        stack.pop()
        color[n] = 2

    for n in graph:
        if color.get(n, 0) == 0:
            dfs(n)
    return cycles


def parse_project(root: Path) -> dict[str, Any]:
    """Parse every Python file and build the project model + dependency graph."""
    modules: list[ModuleInfo] = []
    trees: dict[str, ast.Module] = {}
    for p in list_python_files(root):
        info, tree = parse_module(root, p)
        modules.append(info)
        if tree is not None:
            trees[info.path] = tree

    names = {m.module for m in modules}
    # also allow top-level packages to match "pkg" when importing "pkg.sub"
    external: dict[str, int] = {}
    graph: dict[str, list[str]] = {}
    for m in modules:
        deps: set[str] = set()
        for imp in m.imports:
            cand = imp
            matched = None
            while cand:
                if cand in names:
                    matched = cand
                    break
                cand = cand.rpartition(".")[0]
            if matched and matched != m.module:
                deps.add(matched)
            elif not matched:
                top = imp.split(".")[0]
                if top and top not in STDLIB and top not in {"__future__"}:
                    external[top] = external.get(top, 0) + 1
        m.internal_deps = sorted(deps)
        graph[m.module] = m.internal_deps

    declared = _requirements(root)
    return {
        "root": str(root),
        "modules": modules,
        "trees": trees,
        "dependency_graph": graph,
        "external_dependencies": dict(sorted(external.items())),
        "declared_requirements": declared,
        "undeclared_dependencies": sorted(
            d for d in external
            if declared and d.lower() not in declared and d.lower().replace("_", "-") not in declared
            and d not in names and d not in {m.module.split(".")[0] for m in modules}
        ),
        "import_cycles": _find_cycles(graph),
    }
