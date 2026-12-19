"""Zero-execution AST extractor for changed tests, production targets, and 1-level local helpers."""

from __future__ import annotations

import ast
from dataclasses import dataclass
from pathlib import Path

GENERIC_METHOD_NAMES: frozenset[str] = frozenset(
    {
        "get",
        "set",
        "run",
        "save",
        "load",
        "read",
        "write",
        "open",
        "close",
        "start",
        "stop",
        "create",
        "update",
        "delete",
        "validate",
        "process",
        "execute",
        "call",
    }
)

FuncNode = ast.FunctionDef | ast.AsyncFunctionDef


class ParseError(ValueError):
    """Raised when a Python source file cannot be parsed with ast.parse."""

    def __init__(self, file: str, lineno: int | None, message: str) -> None:
        loc = f"{file}:{lineno}" if lineno is not None else file
        super().__init__(f"SyntaxError in {loc}: {message}")
        self.file = file
        self.lineno = lineno


@dataclass(frozen=True, slots=True)
class ImportBindings:
    """Static import map extracted from a test file."""

    # alias -> (module_or_empty, symbol_name) from `from mod import sym as alias`
    symbol_imports: dict[str, tuple[str, str]]
    # alias -> dotted module name from `import pkg.mod as alias`
    module_imports: dict[str, str]
    # dotted modules from `from pkg.mod import *`
    star_modules: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ProductionTarget:
    """Changed production function or class method extracted from git diff."""

    file: str
    module_candidates: tuple[str, ...]
    name: str
    class_name: str | None
    qualname: str
    lineno: int
    end_lineno: int
    is_non_void: bool


@dataclass(frozen=True, slots=True)
class PairedTarget:
    """Link between a changed production target and its call site(s) in a test."""

    target: ProductionTarget
    call_nodes: tuple[ast.Call, ...]
    ambiguous: bool = False


@dataclass(frozen=True, slots=True)
class ExtractedTestFunction:
    """Parsed pytest test function/method ready for rules W01-W08."""

    file: str
    func_name: str
    qualname: str
    class_name: str | None
    lineno: int
    end_lineno: int
    node: FuncNode
    imports: ImportBindings
    local_helpers: tuple[FuncNode, ...]
    paired_targets: tuple[PairedTarget, ...]
    criteria_marks: tuple[str, ...]
    is_unittest_case: bool
    is_hypothesis: bool


def parse_python_file(full_path: Path, rel_posix: str) -> ast.Module:
    """Read and parse a Python file without importing or executing it."""
    try:
        source = full_path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        raise ParseError(rel_posix, None, str(exc)) from exc
    try:
        return ast.parse(source, filename=rel_posix)
    except SyntaxError as exc:
        raise ParseError(rel_posix, exc.lineno, exc.msg) from exc


def _module_candidates_from_path(rel_posix: str) -> tuple[str, ...]:
    """Derive plausible import module paths (e.g. `src/pkg/mod.py` -> `src.pkg.mod`, `pkg.mod`, `mod`)."""
    no_ext = rel_posix[:-3] if rel_posix.endswith(".py") else rel_posix
    parts = [p for p in no_ext.split("/") if p]
    if parts and parts[-1] == "__init__":
        parts = parts[:-1]
    if not parts:
        return ()
    candidates: list[str] = []
    full = ".".join(parts)
    candidates.append(full)
    if parts[0] in {"src", "lib"} and len(parts) > 1:
        candidates.append(".".join(parts[1:]))
    if len(parts) > 1:
        candidates.append(parts[-1])
    return tuple(dict.fromkeys(candidates))


def _node_span(node: FuncNode) -> tuple[int, int]:
    start = node.lineno
    if node.decorator_list:
        start = min(start, min(d.lineno for d in node.decorator_list))
    end = node.end_lineno or node.lineno
    return start, end


def _intersects(start: int, end: int, changed_lines: set[int] | None) -> bool:
    if changed_lines is None:
        return True
    return any(start <= line <= end for line in changed_lines)


def _is_none_annotation(node: ast.expr | None) -> bool:
    if node is None:
        return True
    if isinstance(node, ast.Constant) and node.value is None:
        return True
    if isinstance(node, ast.Name) and node.id == "None":
        return True
    return False


def _has_non_void_return(func: FuncNode) -> bool:
    """Return True if function has a non-None return value or non-None return annotation."""
    if not _is_none_annotation(func.returns):
        return True

    found = False

    class _ReturnFinder(ast.NodeVisitor):
        def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
            return

        def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
            return

        def visit_ClassDef(self, node: ast.ClassDef) -> None:
            return

        def visit_Return(self, node: ast.Return) -> None:
            nonlocal found
            if node.value is not None and not (isinstance(node.value, ast.Constant) and node.value.value is None):
                found = True

        def visit_Yield(self, node: ast.Yield) -> None:
            nonlocal found
            found = True

        def visit_YieldFrom(self, node: ast.YieldFrom) -> None:
            nonlocal found
            found = True

    visitor = _ReturnFinder()
    for stmt in func.body:
        visitor.visit(stmt)
        if found:
            return True
    return False


def extract_production_targets(
    repo_root: Path,
    changed_prod_lines: dict[str, set[int] | None],
) -> list[ProductionTarget]:
    """Extract changed production functions and class methods from non-test Python files."""
    targets: list[ProductionTarget] = []
    for rel_posix in sorted(changed_prod_lines.keys()):
        if not rel_posix.endswith(".py"):
            continue
        full_path = repo_root / rel_posix
        if not full_path.is_file():
            continue
        tree = parse_python_file(full_path, rel_posix)
        line_filter = changed_prod_lines[rel_posix]
        mod_candidates = _module_candidates_from_path(rel_posix)

        for stmt in tree.body:
            if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                start, end = _node_span(stmt)
                if _intersects(start, end, line_filter):
                    targets.append(
                        ProductionTarget(
                            file=rel_posix,
                            module_candidates=mod_candidates,
                            name=stmt.name,
                            class_name=None,
                            qualname=stmt.name,
                            lineno=stmt.lineno,
                            end_lineno=end,
                            is_non_void=_has_non_void_return(stmt),
                        )
                    )
            elif isinstance(stmt, ast.ClassDef):
                for item in stmt.body:
                    if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        start, end = _node_span(item)
                        if _intersects(start, end, line_filter):
                            targets.append(
                                ProductionTarget(
                                    file=rel_posix,
                                    module_candidates=mod_candidates,
                                    name=item.name,
                                    class_name=stmt.name,
                                    qualname=f"{stmt.name}.{item.name}",
                                    lineno=item.lineno,
                                    end_lineno=end,
                                    is_non_void=_has_non_void_return(item),
                                )
                            )

    targets.sort(key=lambda t: (t.file, t.lineno, t.qualname))
    return targets


def _collect_imports_from_stmts(
    stmts: list[ast.stmt],
    base: ImportBindings | None = None,
) -> ImportBindings:
    symbol_imports = dict(base.symbol_imports) if base else {}
    module_imports = dict(base.module_imports) if base else {}
    star_modules = list(base.star_modules) if base else []

    class _ScopedImportVisitor(ast.NodeVisitor):
        def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
            return

        def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
            return

        def visit_ClassDef(self, node: ast.ClassDef) -> None:
            return

        def visit_Import(self, node: ast.Import) -> None:
            for alias in node.names:
                bound = alias.asname or alias.name.split(".")[0]
                module_imports[bound] = alias.name
                if alias.asname is None and "." in alias.name:
                    module_imports[alias.name] = alias.name

        def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
            mod = node.module or ""
            for alias in node.names:
                if alias.name == "*":
                    if mod and mod not in star_modules:
                        star_modules.append(mod)
                else:
                    bound = alias.asname or alias.name
                    symbol_imports[bound] = (mod, alias.name)

    visitor = _ScopedImportVisitor()
    for stmt in stmts:
        visitor.visit(stmt)

    return ImportBindings(
        symbol_imports=symbol_imports,
        module_imports=module_imports,
        star_modules=tuple(star_modules),
    )


def _extract_imports(tree: ast.Module) -> ImportBindings:
    return _collect_imports_from_stmts(tree.body)


def _dotted_name(expr: ast.expr) -> str | None:
    parts: list[str] = []
    cur: ast.expr = expr
    while isinstance(cur, ast.Attribute):
        parts.append(cur.attr)
        cur = cur.value
    if isinstance(cur, ast.Name):
        parts.append(cur.id)
        return ".".join(reversed(parts))
    return None


def _is_unittest_testcase_class(cls: ast.ClassDef) -> bool:
    for base in cls.bases:
        if isinstance(base, ast.Name) and base.id == "TestCase":
            return True
        if isinstance(base, ast.Attribute) and base.attr == "TestCase":
            return True
    return False


def _extract_criteria_marks(func: FuncNode) -> tuple[str, ...]:
    marks: list[str] = []
    for dec in func.decorator_list:
        if not isinstance(dec, ast.Call):
            continue
        target = dec.func
        # Match `@pytest.mark.criteria("AC-01")` or `@mark.criteria("AC-01")` or `@criteria("AC-01")`
        is_criteria = (
            (isinstance(target, ast.Attribute) and target.attr == "criteria")
            or (isinstance(target, ast.Name) and target.id == "criteria")
        )
        if not is_criteria:
            continue
        for arg in dec.args:
            if isinstance(arg, ast.Constant) and isinstance(arg.value, str) and arg.value.strip():
                marks.append(arg.value.strip())
    return tuple(dict.fromkeys(marks))


def _has_hypothesis_decorator(func: FuncNode) -> bool:
    for dec in func.decorator_list:
        target = dec.func if isinstance(dec, ast.Call) else dec
        if isinstance(target, ast.Name) and target.id == "given":
            return True
        if isinstance(target, ast.Attribute) and target.attr == "given":
            return True
    return False


def collect_scoped_calls(func: FuncNode) -> list[ast.Call]:
    """Collect ast.Call nodes inside `func`, stopping at nested FunctionDef/AsyncFunctionDef/ClassDef."""
    calls: list[ast.Call] = []

    class _ScopedCallVisitor(ast.NodeVisitor):
        def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
            return

        def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
            return

        def visit_ClassDef(self, node: ast.ClassDef) -> None:
            return

        def visit_Call(self, node: ast.Call) -> None:
            calls.append(node)
            self.generic_visit(node)

    visitor = _ScopedCallVisitor()
    for stmt in func.body:
        visitor.visit(stmt)
    return calls


def _resolve_local_helpers(
    calls: list[ast.Call],
    module_helpers: dict[str, FuncNode],
    class_helpers: dict[str, FuncNode],
) -> tuple[FuncNode, ...]:
    """Resolve 1-level local helper functions/methods invoked directly by a test."""
    resolved: list[FuncNode] = []
    seen: set[int] = set()
    for call in calls:
        helper: FuncNode | None = None
        if isinstance(call.func, ast.Name) and call.func.id in module_helpers:
            helper = module_helpers[call.func.id]
        elif (
            isinstance(call.func, ast.Attribute)
            and isinstance(call.func.value, ast.Name)
            and call.func.value.id == "self"
            and call.func.attr in class_helpers
        ):
            helper = class_helpers[call.func.attr]
        if helper is not None and id(helper) not in seen:
            seen.add(id(helper))
            resolved.append(helper)
    return tuple(resolved)


def _module_matches(imported_mod: str, candidates: tuple[str, ...]) -> bool:
    if not imported_mod or not candidates:
        return True
    for cand in candidates:
        if imported_mod == cand or imported_mod.endswith(f".{cand}") or cand.endswith(f".{imported_mod}"):
            return True
    return False


def _match_call_to_target(
    call: ast.Call,
    target: ProductionTarget,
    imports: ImportBindings,
) -> tuple[bool, bool]:
    """Return (matched, ambiguous) for a single call node against a changed ProductionTarget."""
    fn = call.func

    # Top-level production function
    if target.class_name is None:
        if isinstance(fn, ast.Name):
            bound = imports.symbol_imports.get(fn.id)
            if bound is not None:
                mod, sym = bound
                if sym == target.name and _module_matches(mod, target.module_candidates):
                    return True, False
            if fn.id == target.name and any(_module_matches(m, target.module_candidates) for m in imports.star_modules):
                return True, False
            return False, False

        if isinstance(fn, ast.Attribute) and fn.attr == target.name:
            dotted = _dotted_name(fn.value)
            if dotted:
                mod_name = imports.module_imports.get(dotted)
                if mod_name and _module_matches(mod_name, target.module_candidates):
                    return True, False
                root_name = dotted.split(".")[0]
                root_mod = imports.module_imports.get(root_name)
                if root_mod and _module_matches(dotted, target.module_candidates):
                    return True, False
                sym_bound = imports.symbol_imports.get(dotted)
                if sym_bound is not None:
                    parent_mod, sym = sym_bound
                    combined = f"{parent_mod}.{sym}" if parent_mod else sym
                    if _module_matches(combined, target.module_candidates):
                        return True, False
        return False, False

    # Class method production target (`Cart.discount`)
    if isinstance(fn, ast.Attribute) and fn.attr == target.name:
        class_imported = any(
            sym == target.class_name and _module_matches(mod, target.module_candidates)
            for mod, sym in imports.symbol_imports.values()
        )
        module_imported = any(
            _module_matches(mod, target.module_candidates)
            for mod in (*imports.module_imports.values(), *imports.star_modules)
        ) or any(
            _module_matches(f"{mod}.{sym}" if mod else sym, target.module_candidates)
            for mod, sym in imports.symbol_imports.values()
        )

        if not (class_imported or module_imported):
            return False, False

        ambiguous = target.name in GENERIC_METHOD_NAMES and not class_imported
        return True, ambiguous

    return False, False


def _resolve_paired_targets(
    calls: list[ast.Call],
    imports: ImportBindings,
    prod_targets: list[ProductionTarget],
) -> tuple[PairedTarget, ...]:
    paired: list[PairedTarget] = []
    for target in prod_targets:
        matched_calls: list[ast.Call] = []
        any_ambiguous = False
        for call in calls:
            ok, amb = _match_call_to_target(call, target, imports)
            if ok:
                matched_calls.append(call)
                any_ambiguous = any_ambiguous or amb
        if matched_calls:
            paired.append(
                PairedTarget(
                    target=target,
                    call_nodes=tuple(matched_calls),
                    ambiguous=any_ambiguous,
                )
            )
    paired.sort(key=lambda p: (p.target.file, p.target.qualname))
    return tuple(paired)


def extract_test_functions(
    repo_root: Path,
    test_files: list[str],
    changed_lines_map: dict[str, set[int]] | None,
    prod_targets: list[ProductionTarget],
) -> list[ExtractedTestFunction]:
    """Extract changed (or all) pytest functions/methods with 1-level helpers and paired targets."""
    extracted: list[ExtractedTestFunction] = []

    for rel_posix in sorted(test_files):
        full_path = repo_root / rel_posix
        if not full_path.is_file():
            continue
        tree = parse_python_file(full_path, rel_posix)
        imports = _extract_imports(tree)
        line_filter = None if changed_lines_map is None else changed_lines_map.get(rel_posix)

        module_helpers: dict[str, FuncNode] = {
            stmt.name: stmt
            for stmt in tree.body
            if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)) and not stmt.name.startswith("test_")
        }

        def _register(
            node: FuncNode,
            class_name: str | None,
            class_helpers: dict[str, FuncNode],
            is_unittest: bool,
        ) -> None:
            start, end = _node_span(node)
            if not _intersects(start, end, line_filter):
                return
            fn_imports = _collect_imports_from_stmts(node.body, base=imports)
            direct_calls = collect_scoped_calls(node)
            helpers = _resolve_local_helpers(direct_calls, module_helpers, class_helpers)
            all_calls = list(direct_calls)
            for helper in helpers:
                all_calls.extend(collect_scoped_calls(helper))
            paired = _resolve_paired_targets(all_calls, fn_imports, prod_targets)
            qualname = f"{class_name}.{node.name}" if class_name else node.name
            extracted.append(
                ExtractedTestFunction(
                    file=rel_posix,
                    func_name=node.name,
                    qualname=qualname,
                    class_name=class_name,
                    lineno=node.lineno,
                    end_lineno=end,
                    node=node,
                    imports=fn_imports,
                    local_helpers=helpers,
                    paired_targets=paired,
                    criteria_marks=_extract_criteria_marks(node),
                    is_unittest_case=is_unittest,
                    is_hypothesis=_has_hypothesis_decorator(node),
                )
            )

        for stmt in tree.body:
            if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)) and stmt.name.startswith("test_"):
                _register(stmt, None, {}, False)
            elif isinstance(stmt, ast.ClassDef):
                is_unittest = _is_unittest_testcase_class(stmt)
                if not (stmt.name.startswith("Test") or is_unittest):
                    continue
                class_helpers: dict[str, FuncNode] = {
                    item.name: item
                    for item in stmt.body
                    if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)) and not item.name.startswith("test_")
                }
                for item in stmt.body:
                    if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)) and item.name.startswith("test_"):
                        _register(item, stmt.name, class_helpers, is_unittest)

    extracted.sort(key=lambda fn: (fn.file, fn.lineno, fn.qualname))
    return extracted
