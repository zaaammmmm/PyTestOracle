"""Deterministic AST rule engine (W01-W07)."""

from __future__ import annotations

import ast
from dataclasses import dataclass
from typing import Literal

from pytest_oracle.extractor import ExtractedTestFunction, FuncNode, PairedTarget, ProductionTarget
from pytest_oracle.models import Finding

BUILTIN_PYTEST_FIXTURES: frozenset[str] = frozenset(
    {
        "self",
        "cls",
        "tmp_path",
        "tmp_path_factory",
        "tmpdir",
        "tmpdir_factory",
        "capsys",
        "capsysbinary",
        "capfd",
        "capfdbinary",
        "caplog",
        "monkeypatch",
        "pytestconfig",
        "record_property",
        "record_testsuite_property",
        "record_xml_attribute",
        "recwarn",
        "request",
        "mocker",
        "doctest_namespace",
        "cache",
    }
)

VERIFICATION_HELPER_HINTS: tuple[str, ...] = (
    "assert",
    "verify",
    "check",
    "expect",
    "validate",
    "ensure",
    "helper",
)

OracleKind = Literal["assert", "raises", "warns", "mock_assert", "conditional_fail"]


@dataclass(frozen=True, slots=True)
class OracleNode:
    """Single recognized oracle construct inside a test function or its 1-level local helper."""

    kind: OracleKind
    node: ast.AST
    in_try_body: bool = False
    file: str = ""
    guard_tests: tuple[ast.expr, ...] = ()


def make_node_key(file: str, node: ast.AST) -> str:
    lineno = getattr(node, "lineno", 0)
    col = getattr(node, "col_offset", 0)
    return f"{file}:{lineno}:{col}"


def _node_end_lineno(node: ast.AST) -> int:
    return getattr(node, "end_lineno", None) or getattr(node, "lineno", 0)


def _is_pytest_call(call: ast.Call, names: frozenset[str]) -> bool:
    fn = call.func
    if isinstance(fn, ast.Name) and fn.id in names:
        return True
    if isinstance(fn, ast.Attribute) and fn.attr in names:
        return True
    return False


def _is_mock_assert_call(call: ast.Call) -> bool:
    return isinstance(call.func, ast.Attribute) and call.func.attr.startswith("assert_")


def _collect_oracles_in_func(func: FuncNode, file: str) -> list[OracleNode]:
    """Collect oracle nodes in a single function scope without descending into nested defs/classes."""
    oracles: list[OracleNode] = []

    class _OracleVisitor(ast.NodeVisitor):
        def __init__(self) -> None:
            self.cond_depth = 0
            self.try_depth = 0
            self.if_tests: list[ast.expr] = []

        def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
            return

        def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
            return

        def visit_ClassDef(self, node: ast.ClassDef) -> None:
            return

        def visit_If(self, node: ast.If) -> None:
            self.visit(node.test)
            self.cond_depth += 1
            self.if_tests.append(node.test)
            for s in node.body:
                self.visit(s)
            for s in node.orelse:
                self.visit(s)
            self.if_tests.pop()
            self.cond_depth -= 1

        def visit_Try(self, node: ast.Try) -> None:
            self.try_depth += 1
            for s in node.body:
                self.visit(s)
            self.try_depth -= 1
            self.cond_depth += 1
            for handler in node.handlers:
                for s in handler.body:
                    self.visit(s)
            self.cond_depth -= 1
            for s in node.orelse:
                self.visit(s)
            for s in node.finalbody:
                self.visit(s)

        def visit_Assert(self, node: ast.Assert) -> None:
            oracles.append(OracleNode("assert", node, in_try_body=self.try_depth > 0, file=file))

        def visit_With(self, node: ast.With) -> None:
            self._check_with_items(node.items)
            for s in node.body:
                self.visit(s)

        def visit_AsyncWith(self, node: ast.AsyncWith) -> None:
            self._check_with_items(node.items)
            for s in node.body:
                self.visit(s)

        def _check_with_items(self, items: list[ast.withitem]) -> None:
            for item in items:
                expr = item.context_expr
                if isinstance(expr, ast.Call):
                    if _is_pytest_call(expr, frozenset({"raises"})):
                        oracles.append(OracleNode("raises", expr, in_try_body=self.try_depth > 0, file=file))
                    elif _is_pytest_call(expr, frozenset({"warns"})):
                        oracles.append(OracleNode("warns", expr, in_try_body=self.try_depth > 0, file=file))

        def visit_Call(self, node: ast.Call) -> None:
            if _is_mock_assert_call(node):
                oracles.append(OracleNode("mock_assert", node, in_try_body=self.try_depth > 0, file=file))
            elif _is_pytest_call(node, frozenset({"raises"})) and len(node.args) >= 2:
                # Functional form: pytest.raises(ValueError, fn, arg)
                oracles.append(OracleNode("raises", node, in_try_body=self.try_depth > 0, file=file))
            elif _is_pytest_call(node, frozenset({"warns"})) and len(node.args) >= 2:
                oracles.append(OracleNode("warns", node, in_try_body=self.try_depth > 0, file=file))
            elif _is_pytest_call(node, frozenset({"fail"})) and (self.cond_depth > 0 or self.try_depth > 0):
                oracles.append(
                    OracleNode(
                        "conditional_fail",
                        node,
                        in_try_body=self.try_depth > 0,
                        file=file,
                        guard_tests=tuple(self.if_tests),
                    )
                )
            self.generic_visit(node)

    visitor = _OracleVisitor()
    for stmt in func.body:
        visitor.visit(stmt)
    return oracles


def collect_oracle_nodes(fn: ExtractedTestFunction) -> list[OracleNode]:
    """Collect all oracle nodes in the test function and its 1-level local helpers."""
    oracles = _collect_oracles_in_func(fn.node, fn.file)
    for helper in fn.local_helpers:
        oracles.extend(_collect_oracles_in_func(helper, fn.file))
    return oracles


def _iter_scoped_calls(func: FuncNode) -> list[ast.Call]:
    calls: list[ast.Call] = []

    class _Visitor(ast.NodeVisitor):
        def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
            return

        def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
            return

        def visit_ClassDef(self, node: ast.ClassDef) -> None:
            return

        def visit_Call(self, node: ast.Call) -> None:
            calls.append(node)
            self.generic_visit(node)

    v = _Visitor()
    for stmt in func.body:
        v.visit(stmt)
    return calls


def _parametrized_arg_names(func: FuncNode) -> set[str]:
    """Extract parameter names declared via @pytest.mark.parametrize(...)."""
    names: set[str] = set()
    for dec in func.decorator_list:
        if not isinstance(dec, ast.Call):
            continue
        target = dec.func
        is_param = (
            (isinstance(target, ast.Attribute) and target.attr == "parametrize")
            or (isinstance(target, ast.Name) and target.id == "parametrize")
        )
        if not is_param:
            continue
        argnames: ast.expr | None = dec.args[0] if dec.args else None
        if argnames is None:
            for kw in dec.keywords:
                if kw.arg == "argnames":
                    argnames = kw.value
                    break
        if isinstance(argnames, ast.Constant) and isinstance(argnames.value, str):
            for part in argnames.value.split(","):
                cleaned = part.strip()
                if cleaned:
                    names.add(cleaned)
        elif isinstance(argnames, (ast.List, ast.Tuple)):
            for elt in argnames.elts:
                if isinstance(elt, ast.Constant) and isinstance(elt.value, str) and elt.value.strip():
                    names.add(elt.value.strip())
    return names


def _custom_fixture_params(fn: ExtractedTestFunction) -> list[str]:
    args = fn.node.args
    names = [a.arg for a in (*args.posonlyargs, *args.args, *args.kwonlyargs)]
    parametrized = _parametrized_arg_names(fn.node)
    return [name for name in names if name not in BUILTIN_PYTEST_FIXTURES and name not in parametrized]


def _calls_external_verification_helper(fn: ExtractedTestFunction) -> bool:
    paired_ids = {id(call) for pt in fn.paired_targets for call in pt.call_nodes}
    local_helper_names = {h.name for h in fn.local_helpers}
    for call in _iter_scoped_calls(fn.node):
        if id(call) in paired_ids:
            continue
        if isinstance(call.func, ast.Name):
            name = call.func.id
            if name in local_helper_names:
                continue
            if any(hint in name.lower() for hint in VERIFICATION_HELPER_HINTS):
                return True
        elif isinstance(call.func, ast.Attribute):
            attr = call.func.attr.lower()
            if any(hint in attr for hint in VERIFICATION_HELPER_HINTS):
                return True
    return False


def check_w01(fn: ExtractedTestFunction, oracles: list[OracleNode]) -> list[Finding]:
    """W01: No Oracle (binary, W=70, C=70)."""
    base_key = make_node_key(fn.file, fn.node)

    if fn.is_unittest_case:
        return [
            Finding(
                rule_id="W01",
                file=fn.file,
                func_name=fn.qualname,
                lineno=fn.lineno,
                end_lineno=fn.end_lineno,
                col_offset=fn.node.col_offset,
                confidence_q=1.0,
                status="unknown",
                reason="unittest.TestCase style is outside pytest AST scope",
                node_key=base_key,
            )
        ]

    if fn.is_hypothesis:
        return [
            Finding(
                rule_id="W01",
                file=fn.file,
                func_name=fn.qualname,
                lineno=fn.lineno,
                end_lineno=fn.end_lineno,
                col_offset=fn.node.col_offset,
                confidence_q=1.0,
                status="unknown",
                reason="Hypothesis property-based test is outside static oracle scope",
                node_key=base_key,
            )
        ]

    if oracles:
        return []

    if _calls_external_verification_helper(fn):
        return [
            Finding(
                rule_id="W01",
                file=fn.file,
                func_name=fn.qualname,
                lineno=fn.lineno,
                end_lineno=fn.end_lineno,
                col_offset=fn.node.col_offset,
                confidence_q=1.0,
                status="unknown",
                reason="No local oracle found, but test calls an external helper that may assert",
                node_key=base_key,
            )
        ]

    custom_fixtures = _custom_fixture_params(fn)
    if custom_fixtures:
        return [
            Finding(
                rule_id="W01",
                file=fn.file,
                func_name=fn.qualname,
                lineno=fn.lineno,
                end_lineno=fn.end_lineno,
                col_offset=fn.node.col_offset,
                confidence_q=1.0,
                status="unknown",
                reason=f"No local oracle found, but custom fixture(s) {custom_fixtures} may assert",
                node_key=base_key,
            )
        ]

    return [
        Finding(
            rule_id="W01",
            file=fn.file,
            func_name=fn.qualname,
            lineno=fn.lineno,
            end_lineno=fn.end_lineno,
            col_offset=fn.node.col_offset,
            confidence_q=1.0,
            status="certain",
            reason="Test function has no assert, pytest.raises/warns, mock assert, or conditional pytest.fail",
            node_key=base_key,
        )
    ]


def _is_literal_expr(node: ast.expr) -> bool:
    if isinstance(node, ast.Constant):
        return True
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub, ast.Not)):
        return _is_literal_expr(node.operand)
    if isinstance(node, (ast.Tuple, ast.List, ast.Set)):
        return all(_is_literal_expr(elt) for elt in node.elts)
    if isinstance(node, ast.Dict):
        return all(
            (k is None or _is_literal_expr(k)) and _is_literal_expr(v)
            for k, v in zip(node.keys, node.values)
        )
    return False


def _is_eval_call(node: ast.expr) -> bool:
    return isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in {"eval", "exec"}


def check_w02(fn: ExtractedTestFunction, oracles: list[OracleNode]) -> list[Finding]:
    """W02: Constant / Non-Empty Tuple Assert (proportional, W=65, C=65)."""
    findings: list[Finding] = []
    for oracle in oracles:
        if oracle.kind != "assert" or not isinstance(oracle.node, ast.Assert):
            continue
        node = oracle.node
        test = node.test
        key = make_node_key(fn.file, node)

        if isinstance(test, ast.Tuple) and len(test.elts) > 0:
            findings.append(
                Finding(
                    rule_id="W02",
                    file=fn.file,
                    func_name=fn.qualname,
                    lineno=node.lineno,
                    end_lineno=_node_end_lineno(node),
                    col_offset=node.col_offset,
                    confidence_q=1.0,
                    status="certain",
                    reason="assert on a non-empty tuple is always truthy (silent pass)",
                    node_key=key,
                )
            )
            continue

        if isinstance(test, ast.Constant) and bool(test.value):
            findings.append(
                Finding(
                    rule_id="W02",
                    file=fn.file,
                    func_name=fn.qualname,
                    lineno=node.lineno,
                    end_lineno=_node_end_lineno(node),
                    col_offset=node.col_offset,
                    confidence_q=1.0,
                    status="certain",
                    reason="assert on a truthy constant always passes",
                    node_key=key,
                )
            )
            continue

        if (
            isinstance(test, ast.UnaryOp)
            and isinstance(test.op, ast.Not)
            and isinstance(test.operand, ast.Constant)
            and not bool(test.operand.value)
        ):
            findings.append(
                Finding(
                    rule_id="W02",
                    file=fn.file,
                    func_name=fn.qualname,
                    lineno=node.lineno,
                    end_lineno=_node_end_lineno(node),
                    col_offset=node.col_offset,
                    confidence_q=1.0,
                    status="certain",
                    reason="assert on negated falsy constant always passes",
                    node_key=key,
                )
            )
            continue

        if isinstance(test, ast.Compare):
            operands = [test.left, *test.comparators]
            if all(_is_literal_expr(op) for op in operands):
                identical_pair = any(
                    isinstance(op, (ast.Eq, ast.Is, ast.LtE, ast.GtE))
                    and ast.dump(a) == ast.dump(b)
                    for a, op, b in zip(operands, test.ops, operands[1:])
                )
                if identical_pair:
                    findings.append(
                        Finding(
                            rule_id="W02",
                            file=fn.file,
                            func_name=fn.qualname,
                            lineno=node.lineno,
                            end_lineno=_node_end_lineno(node),
                            col_offset=node.col_offset,
                            confidence_q=1.0,
                            status="certain",
                            reason="assert compares identical constant literals",
                            node_key=key,
                        )
                    )
                    continue

        if _is_eval_call(test):
            findings.append(
                Finding(
                    rule_id="W02",
                    file=fn.file,
                    func_name=fn.qualname,
                    lineno=node.lineno,
                    end_lineno=_node_end_lineno(node),
                    col_offset=node.col_offset,
                    confidence_q=1.0,
                    status="unknown",
                    reason="Dynamic eval() expression in assert cannot be evaluated statically",
                    node_key=key,
                )
            )

    return findings


def _is_none_const(node: ast.expr) -> bool:
    return isinstance(node, ast.Constant) and node.value is None


def _is_len_call(node: ast.expr) -> bool:
    return isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "len"


def _is_shallow_len_compare(comp: ast.Compare) -> bool:
    if len(comp.ops) != 1 or len(comp.comparators) != 1:
        return False
    left, op, right = comp.left, comp.ops[0], comp.comparators[0]
    if _is_len_call(left) and isinstance(right, ast.Constant) and isinstance(right.value, int):
        if isinstance(op, ast.Gt) and right.value == 0:
            return True
        if isinstance(op, ast.GtE) and right.value == 1:
            return True
        if isinstance(op, ast.NotEq) and right.value == 0:
            return True
    if _is_len_call(right) and isinstance(left, ast.Constant) and isinstance(left.value, int):
        if isinstance(op, ast.Lt) and left.value == 0:
            return True
        if isinstance(op, ast.LtE) and left.value == 1:
            return True
        if isinstance(op, ast.NotEq) and left.value == 0:
            return True
    return False


def _is_broad_raises_without_match(call: ast.Call) -> bool:
    has_match = any(kw.arg == "match" and not _is_none_const(kw.value) for kw in call.keywords)
    if has_match:
        return False

    exc_expr: ast.expr | None = None
    if call.args:
        exc_expr = call.args[0]
    else:
        for kw in call.keywords:
            if kw.arg == "expected_exception":
                exc_expr = kw.value
                break

    if isinstance(exc_expr, ast.Name) and exc_expr.id in {"Exception", "BaseException"}:
        return True
    if isinstance(exc_expr, ast.Tuple):
        return any(
            isinstance(elt, ast.Name) and elt.id in {"Exception", "BaseException"}
            for elt in exc_expr.elts
        )
    return False


def check_w03(
    fn: ExtractedTestFunction,
    oracles: list[OracleNode],
    *,
    allow_type_or_presence: bool = False,
) -> list[Finding]:
    """W03: Shallow Check (proportional, W=25, C=30) with tiered confidence Q."""
    findings: list[Finding] = []
    status = "unknown" if allow_type_or_presence else "certain"

    for oracle in oracles:
        node = oracle.node
        key = make_node_key(fn.file, node)

        if oracle.kind == "raises" and isinstance(node, ast.Call):
            if _is_broad_raises_without_match(node):
                findings.append(
                    Finding(
                        rule_id="W03",
                        file=fn.file,
                        func_name=fn.qualname,
                        lineno=node.lineno,
                        end_lineno=_node_end_lineno(node),
                        col_offset=node.col_offset,
                        confidence_q=1.0,
                        status=status,
                        reason="pytest.raises catches broad Exception/BaseException without match=",
                        node_key=key,
                    )
                )
            continue

        if oracle.kind != "assert" or not isinstance(node, ast.Assert):
            continue

        test = node.test
        # 1. `x is not None` / `x != None` -> Q=1.0
        if isinstance(test, ast.Compare) and len(test.ops) == 1 and len(test.comparators) == 1:
            op = test.ops[0]
            left, right = test.left, test.comparators[0]
            if isinstance(op, (ast.IsNot, ast.NotEq)) and (_is_none_const(left) or _is_none_const(right)):
                findings.append(
                    Finding(
                        rule_id="W03",
                        file=fn.file,
                        func_name=fn.qualname,
                        lineno=node.lineno,
                        end_lineno=_node_end_lineno(node),
                        col_offset=node.col_offset,
                        confidence_q=1.0,
                        status=status,
                        reason="Shallow None check (`is not None` / `!= None`) does not verify value",
                        node_key=key,
                    )
                )
                continue

            if _is_shallow_len_compare(test):
                findings.append(
                    Finding(
                        rule_id="W03",
                        file=fn.file,
                        func_name=fn.qualname,
                        lineno=node.lineno,
                        end_lineno=_node_end_lineno(node),
                        col_offset=node.col_offset,
                        confidence_q=0.6,
                        status=status,
                        reason="Shallow length check (`len(x) > 0`) does not verify content",
                        node_key=key,
                    )
                )
                continue

        # 2. `isinstance(x, T)` -> Q=0.6
        if isinstance(test, ast.Call) and isinstance(test.func, ast.Name) and test.func.id == "isinstance":
            findings.append(
                Finding(
                    rule_id="W03",
                    file=fn.file,
                    func_name=fn.qualname,
                    lineno=node.lineno,
                    end_lineno=_node_end_lineno(node),
                    col_offset=node.col_offset,
                    confidence_q=0.6,
                    status=status,
                    reason="Shallow isinstance() check does not verify computed value",
                    node_key=key,
                )
            )
            continue

        # 3. Bare variable `assert res` -> Q=0.3
        if isinstance(test, ast.Name):
            findings.append(
                Finding(
                    rule_id="W03",
                    file=fn.file,
                    func_name=fn.qualname,
                    lineno=node.lineno,
                    end_lineno=_node_end_lineno(node),
                    col_offset=node.col_offset,
                    confidence_q=0.3,
                    status=status,
                    reason=f"Bare variable assert (`assert {test.id}`) only checks truthiness",
                    node_key=key,
                )
            )

    return findings


def _names_in_expr(node: ast.AST) -> set[str]:
    names: set[str] = set()
    for sub in ast.walk(node):
        if isinstance(sub, ast.Name):
            names.add(sub.id)
    return names


def _assigned_target_names(target: ast.AST) -> set[str]:
    names: set[str] = set()
    for sub in ast.walk(target):
        if isinstance(sub, ast.Name):
            names.add(sub.id)
    return names


def _collect_local_helper_verified_data(fn: ExtractedTestFunction) -> tuple[set[str], set[int]]:
    """Return (var_names, call_ids) passed as arguments into 1-level local helpers that contain oracles."""
    names: set[str] = set()
    call_ids: set[int] = set()
    asserting_helpers = {
        helper.name
        for helper in fn.local_helpers
        if _collect_oracles_in_func(helper, fn.file)
    }
    if not asserting_helpers:
        return names, call_ids

    for call in _iter_scoped_calls(fn.node):
        is_local_helper = (
            (isinstance(call.func, ast.Name) and call.func.id in asserting_helpers)
            or (
                isinstance(call.func, ast.Attribute)
                and isinstance(call.func.value, ast.Name)
                and call.func.value.id == "self"
                and call.func.attr in asserting_helpers
            )
        )
        if not is_local_helper:
            continue
        for arg in (*call.args, *(kw.value for kw in call.keywords)):
            names.update(_names_in_expr(arg))
            for sub in ast.walk(arg):
                if isinstance(sub, ast.Call):
                    call_ids.add(id(sub))
    return names, call_ids


def _collect_oracle_referenced_names(fn: ExtractedTestFunction, oracles: list[OracleNode]) -> set[str]:
    """Collect variable names referenced in oracles, guarding `if` tests, and local helpers with oracles."""
    names: set[str] = set()
    for oracle in oracles:
        names.update(_names_in_expr(oracle.node))
        for guard in oracle.guard_tests:
            names.update(_names_in_expr(guard))
    helper_names, _ = _collect_local_helper_verified_data(fn)
    names.update(helper_names)
    return names


def _collect_raises_body_call_ids(func: FuncNode) -> set[int]:
    """Collect IDs of ast.Call nodes executed inside `with pytest.raises/warns(...)` bodies."""
    ids: set[int] = set()

    class _Visitor(ast.NodeVisitor):
        def __init__(self) -> None:
            self.in_raises = False

        def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
            return

        def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
            return

        def visit_ClassDef(self, node: ast.ClassDef) -> None:
            return

        def visit_With(self, node: ast.With) -> None:
            triggers = any(
                isinstance(item.context_expr, ast.Call)
                and _is_pytest_call(item.context_expr, frozenset({"raises", "warns"}))
                for item in node.items
            )
            prev = self.in_raises
            self.in_raises = prev or triggers
            for s in node.body:
                self.visit(s)
            self.in_raises = prev

        def visit_AsyncWith(self, node: ast.AsyncWith) -> None:
            self.visit_With(node)  # type: ignore[arg-type]

        def visit_Call(self, node: ast.Call) -> None:
            if self.in_raises:
                ids.add(id(node))
            self.generic_visit(node)

    v = _Visitor()
    for stmt in func.body:
        v.visit(stmt)
    return ids


def _collect_call_assignments(func: FuncNode) -> dict[int, set[str]]:
    """Map id(call_node) -> variable name(s) assigned from an expression containing that call."""
    mapping: dict[int, set[str]] = {}

    class _Visitor(ast.NodeVisitor):
        def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
            return

        def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
            return

        def visit_ClassDef(self, node: ast.ClassDef) -> None:
            return

        def _record(self, targets: list[ast.AST], value: ast.AST | None) -> None:
            if value is None:
                return
            var_names: set[str] = set()
            for t in targets:
                var_names.update(_assigned_target_names(t))
            if not var_names:
                return
            for sub in ast.walk(value):
                if isinstance(sub, ast.Call):
                    mapping.setdefault(id(sub), set()).update(var_names)

        def visit_Assign(self, node: ast.Assign) -> None:
            self._record(list(node.targets), node.value)
            self.generic_visit(node)

        def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
            self._record([node.target], node.value)
            self.generic_visit(node)

        def visit_NamedExpr(self, node: ast.NamedExpr) -> None:
            self._record([node.target], node.value)
            self.generic_visit(node)

    v = _Visitor()
    for stmt in func.body:
        v.visit(stmt)
    return mapping


def _uses_getattr(func: FuncNode) -> bool:
    for call in _iter_scoped_calls(func):
        if isinstance(call.func, ast.Name) and call.func.id == "getattr":
            return True
    return False


def _var_passed_to_external_helper(fn: ExtractedTestFunction, var_names: set[str]) -> bool:
    paired_ids = {id(c) for pt in fn.paired_targets for c in pt.call_nodes}
    local_helper_names = {h.name for h in fn.local_helpers}
    for call in _iter_scoped_calls(fn.node):
        if id(call) in paired_ids:
            continue
        if isinstance(call.func, ast.Name) and call.func.id in local_helper_names:
            continue
        arg_names: set[str] = set()
        for arg in call.args:
            arg_names.update(_names_in_expr(arg))
        for kw in call.keywords:
            arg_names.update(_names_in_expr(kw.value))
        if arg_names & var_names:
            # Passed to an external call (likely external helper/wrapper)
            if isinstance(call.func, ast.Name) and call.func.id in fn.imports.symbol_imports:
                return True
            if isinstance(call.func, ast.Attribute) and isinstance(call.func.value, ast.Name):
                if call.func.value.id in fn.imports.module_imports or call.func.value.id in fn.imports.symbol_imports:
                    return True
    return False


def check_w04(fn: ExtractedTestFunction, oracles: list[OracleNode]) -> list[Finding]:
    """W04: Unverified Target (binary, W=40, C=40)."""
    if not fn.paired_targets:
        if _uses_getattr(fn.node):
            return [
                Finding(
                    rule_id="W04",
                    file=fn.file,
                    func_name=fn.qualname,
                    lineno=fn.lineno,
                    end_lineno=fn.end_lineno,
                    col_offset=fn.node.col_offset,
                    confidence_q=1.0,
                    status="unknown",
                    reason="Dynamic getattr() target invocation cannot be statically verified",
                    node_key=make_node_key(fn.file, fn.node),
                )
            ]
        return []

    oracle_node_ids = {id(sub) for o in oracles for sub in ast.walk(o.node)}
    _, helper_arg_call_ids = _collect_local_helper_verified_data(fn)
    oracle_node_ids.update(helper_arg_call_ids)
    raises_call_ids = _collect_raises_body_call_ids(fn.node)
    call_assignments = _collect_call_assignments(fn.node)
    for helper in fn.local_helpers:
        raises_call_ids.update(_collect_raises_body_call_ids(helper))
        call_assignments.update(_collect_call_assignments(helper))

    oracle_names = _collect_oracle_referenced_names(fn, oracles)

    unverified_certain: list[tuple[PairedTarget, ast.Call]] = []
    unverified_unknown: list[tuple[PairedTarget, ast.Call, str]] = []

    for pt in fn.paired_targets:
        verified = False
        unknown_reason: str | None = None

        for call in pt.call_nodes:
            # 1. Directly inside an oracle expression or inside `with pytest.raises/warns:`
            if id(call) in oracle_node_ids or id(call) in raises_call_ids:
                verified = True
                break

            # 2. Assigned to variable(s) referenced by any oracle
            assigned = call_assignments.get(id(call), set())
            if assigned & oracle_names:
                verified = True
                break

            # 3. Void method mutating receiver object referenced in an oracle (`cart.save(); assert cart.ok`)
            if (
                not pt.target.is_non_void
                and isinstance(call.func, ast.Attribute)
                and isinstance(call.func.value, ast.Name)
                and call.func.value.id in oracle_names
            ):
                verified = True
                break

            # 4. Assigned variable forwarded to an external helper
            if assigned and _var_passed_to_external_helper(fn, assigned):
                unknown_reason = f"Result of `{pt.target.qualname}` passed to external helper"

        if verified:
            continue

        first_call = pt.call_nodes[0]
        if unknown_reason is not None:
            unverified_unknown.append((pt, first_call, unknown_reason))
        elif pt.ambiguous:
            unverified_unknown.append(
                (pt, first_call, f"Ambiguous method match `{pt.target.qualname}` without explicit class import")
            )
        else:
            unverified_certain.append((pt, first_call))

    if unverified_certain:
        pt, call = unverified_certain[0]
        return [
            Finding(
                rule_id="W04",
                file=fn.file,
                func_name=fn.qualname,
                lineno=call.lineno,
                end_lineno=_node_end_lineno(call),
                col_offset=call.col_offset,
                confidence_q=1.0,
                status="certain",
                reason=f"Changed target `{pt.target.qualname}` is called, but its result is not checked by any oracle",
                node_key=make_node_key(fn.file, call),
            )
        ]

    if unverified_unknown:
        pt, call, reason = unverified_unknown[0]
        return [
            Finding(
                rule_id="W04",
                file=fn.file,
                func_name=fn.qualname,
                lineno=call.lineno,
                end_lineno=_node_end_lineno(call),
                col_offset=call.col_offset,
                confidence_q=0.6 if pt.ambiguous else 1.0,
                status="unknown",
                reason=reason,
                node_key=make_node_key(fn.file, call),
            )
        ]

    return []


def check_w05(fn: ExtractedTestFunction, oracles: list[OracleNode]) -> list[Finding]:
    """W05: Tautology Indicator (proportional, W=35, C=35)."""
    findings: list[Finding] = []
    for oracle in oracles:
        if oracle.kind != "assert" or not isinstance(oracle.node, ast.Assert):
            continue
        node = oracle.node
        test = node.test
        if not isinstance(test, ast.Compare):
            continue

        operands = [test.left, *test.comparators]
        for left, op, right in zip(operands, test.ops, operands[1:]):
            if not isinstance(op, (ast.Eq, ast.Is)):
                continue
            # Pure constant literal comparisons (`1 == 1`) belong to W02.
            if _is_literal_expr(left) and _is_literal_expr(right):
                continue
            if ast.dump(left) == ast.dump(right):
                findings.append(
                    Finding(
                        rule_id="W05",
                        file=fn.file,
                        func_name=fn.qualname,
                        lineno=node.lineno,
                        end_lineno=_node_end_lineno(node),
                        col_offset=node.col_offset,
                        confidence_q=1.0,
                        status="certain",
                        reason="Tautological comparison: left and right expressions have identical AST",
                        node_key=make_node_key(fn.file, node),
                    )
                )
                break

    return findings


MOCK_ASSERT_ATTR_PREFIXES: tuple[str, ...] = (
    "assert_called",
    "assert_not_called",
    "assert_any_call",
    "assert_has_calls",
    "assert_awaited",
    "assert_not_awaited",
    "assert_any_await",
    "assert_has_awaits",
)

SWALLOWED_EXCEPTIONS: frozenset[str] = frozenset({"Exception", "BaseException", "AssertionError"})


def _iter_scoped_stmts(func: FuncNode) -> list[ast.stmt]:
    """Collect all statements in `func` without descending into nested defs/classes."""
    stmts: list[ast.stmt] = []

    class _Visitor(ast.NodeVisitor):
        def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
            return

        def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
            return

        def visit_ClassDef(self, node: ast.ClassDef) -> None:
            return

        def generic_visit(self, node: ast.AST) -> None:
            if isinstance(node, ast.stmt):
                stmts.append(node)
            super().generic_visit(node)

    v = _Visitor()
    for stmt in func.body:
        v.visit(stmt)
    return stmts


def _patch_call_kind(call: ast.Call) -> Literal["patch_str", "patch_obj", "monkeypatch", None]:
    fn = call.func
    if isinstance(fn, ast.Name) and fn.id == "patch":
        return "patch_str"
    if isinstance(fn, ast.Attribute):
        if fn.attr == "patch":
            return "patch_str"
        if fn.attr == "object" and isinstance(fn.value, ast.Name) and fn.value.id == "patch":
            return "patch_obj"
        if fn.attr == "object" and isinstance(fn.value, ast.Attribute) and fn.value.attr == "patch":
            return "patch_obj"
        if fn.attr == "setattr":
            return "monkeypatch"
    return None


def _string_patch_matches_target(patch_str: str, target: ProductionTarget) -> bool:
    if patch_str == target.name or patch_str == target.qualname:
        return True
    if not (patch_str.endswith(f".{target.name}") or patch_str.endswith(f".{target.qualname}")):
        return False
    prefix = patch_str.rsplit(".", 1)[0]
    if target.class_name and prefix.endswith(f".{target.class_name}"):
        prefix = prefix.rsplit(".", 1)[0]
    for cand in target.module_candidates:
        if prefix == cand or prefix.endswith(f".{cand}") or cand.endswith(f".{prefix}"):
            return True
    return False


def _obj_patch_matches_target(
    obj_expr: ast.expr,
    attr_name: str,
    target: ProductionTarget,
    fn: ExtractedTestFunction,
) -> bool:
    if attr_name != target.name:
        return False
    if not isinstance(obj_expr, ast.Name):
        return False
    obj_id = obj_expr.id
    # Direct class match (`patch.object(Cart, "save")`)
    if target.class_name and obj_id == target.class_name:
        return True
    # Module import match (`monkeypatch.setattr(pricing, "discount", ...)`)
    mod_name = fn.imports.module_imports.get(obj_id)
    if mod_name and any(
        mod_name == c or mod_name.endswith(f".{c}") or c.endswith(f".{mod_name}")
        for c in target.module_candidates
    ):
        return True
    sym = fn.imports.symbol_imports.get(obj_id)
    if sym is not None:
        parent_mod, sym_name = sym
        combined = f"{parent_mod}.{sym_name}" if parent_mod else sym_name
        if sym_name == target.class_name or any(
            combined == c or combined.endswith(f".{c}") or c.endswith(f".{combined}")
            for c in target.module_candidates
        ):
            return True
    return False


def check_w06(
    fn: ExtractedTestFunction,
    oracles: list[OracleNode],
    prod_targets: list[ProductionTarget] | None = None,
) -> list[Finding]:
    """W06: Broken Mock / Over-Mocking (W06a=50, W06b=50, W06c=30, family cap C=50)."""
    findings: list[Finding] = []
    targets = prod_targets if prod_targets is not None else [pt.target for pt in fn.paired_targets]

    # W06a: bare `mock.assert_called*` attribute access without `()`
    for scope_fn in (fn.node, *fn.local_helpers):
        for stmt in _iter_scoped_stmts(scope_fn):
            if isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Attribute):
                attr = stmt.value.attr
                if attr.startswith(MOCK_ASSERT_ATTR_PREFIXES):
                    findings.append(
                        Finding(
                            rule_id="W06a",
                            file=fn.file,
                            func_name=fn.qualname,
                            lineno=stmt.value.lineno,
                            end_lineno=_node_end_lineno(stmt.value),
                            col_offset=stmt.value.col_offset,
                            confidence_q=1.0,
                            status="certain",
                            reason=f"Mock assertion attribute `{attr}` accessed without calling `()` (silent pass)",
                            node_key=make_node_key(fn.file, stmt.value),
                        )
                    )

    # W06b: patch / monkeypatch.setattr replacing a changed production target
    patch_calls: list[ast.Call] = []
    if targets:
        patch_calls = [dec for dec in fn.node.decorator_list if isinstance(dec, ast.Call)]
        for scope_fn in (fn.node, *fn.local_helpers):
            patch_calls.extend(_iter_scoped_calls(scope_fn))

    seen_patch_keys: set[str] = set()
    for call in patch_calls:
        kind = _patch_call_kind(call)
        if kind is None:
            continue
        key = make_node_key(fn.file, call)
        if key in seen_patch_keys:
            continue

        if kind == "patch_str" and call.args:
            arg0 = call.args[0]
            if isinstance(arg0, ast.Constant) and isinstance(arg0.value, str):
                for target in targets:
                    if _string_patch_matches_target(arg0.value, target):
                        seen_patch_keys.add(key)
                        findings.append(
                            Finding(
                                rule_id="W06b",
                                file=fn.file,
                                func_name=fn.qualname,
                                lineno=call.lineno,
                                end_lineno=_node_end_lineno(call),
                                col_offset=call.col_offset,
                                confidence_q=1.0,
                                status="certain",
                                reason=f"patch() replaces changed production target `{target.qualname}`",
                                node_key=key,
                            )
                        )
                        break
            else:
                seen_patch_keys.add(key)
                findings.append(
                    Finding(
                        rule_id="W06b",
                        file=fn.file,
                        func_name=fn.qualname,
                        lineno=call.lineno,
                        end_lineno=_node_end_lineno(call),
                        col_offset=call.col_offset,
                        confidence_q=1.0,
                        status="unknown",
                        reason="Dynamic patch() target string cannot be resolved statically",
                        node_key=key,
                    )
                )

        elif kind in {"patch_obj", "monkeypatch"} and call.args:
            # Handle 2-arg string form: monkeypatch.setattr("pkg.mod.fn", fake)
            if kind == "monkeypatch" and isinstance(call.args[0], ast.Constant) and isinstance(call.args[0].value, str):
                for target in targets:
                    if _string_patch_matches_target(call.args[0].value, target):
                        seen_patch_keys.add(key)
                        findings.append(
                            Finding(
                                rule_id="W06b",
                                file=fn.file,
                                func_name=fn.qualname,
                                lineno=call.lineno,
                                end_lineno=_node_end_lineno(call),
                                col_offset=call.col_offset,
                                confidence_q=1.0,
                                status="certain",
                                reason=f"monkeypatch.setattr() replaces changed production target `{target.qualname}`",
                                node_key=key,
                            )
                        )
                        break
                continue

            if len(call.args) >= 2:
                obj_arg, attr_arg = call.args[0], call.args[1]
                if isinstance(attr_arg, ast.Constant) and isinstance(attr_arg.value, str):
                    for target in targets:
                        if _obj_patch_matches_target(obj_arg, attr_arg.value, target, fn):
                            seen_patch_keys.add(key)
                            findings.append(
                                Finding(
                                    rule_id="W06b",
                                    file=fn.file,
                                    func_name=fn.qualname,
                                    lineno=call.lineno,
                                    end_lineno=_node_end_lineno(call),
                                    col_offset=call.col_offset,
                                    confidence_q=1.0,
                                    status="certain",
                                    reason=f"Mock patch replaces changed production target `{target.qualname}`",
                                    node_key=key,
                                )
                            )
                            break
                elif not isinstance(attr_arg, ast.Constant):
                    seen_patch_keys.add(key)
                    findings.append(
                        Finding(
                            rule_id="W06b",
                            file=fn.file,
                            func_name=fn.qualname,
                            lineno=call.lineno,
                            end_lineno=_node_end_lineno(call),
                            col_offset=call.col_offset,
                            confidence_q=1.0,
                            status="unknown",
                            reason="Dynamic attribute name in patch/monkeypatch cannot be resolved statically",
                            node_key=key,
                        )
                    )

    # W06c: mock-only assertions when paired production target is non-void
    if oracles and all(o.kind == "mock_assert" for o in oracles):
        non_void_paired = [pt for pt in fn.paired_targets if pt.target.is_non_void]
        if non_void_paired:
            certain_nv = [pt for pt in non_void_paired if not pt.ambiguous]
            anchor = oracles[0].node
            if certain_nv:
                findings.append(
                    Finding(
                        rule_id="W06c",
                        file=fn.file,
                        func_name=fn.qualname,
                        lineno=getattr(anchor, "lineno", fn.lineno),
                        end_lineno=_node_end_lineno(anchor),
                        col_offset=getattr(anchor, "col_offset", 0),
                        confidence_q=1.0,
                        status="certain",
                        reason=(
                            f"Only mock interactions are asserted while non-void target "
                            f"`{certain_nv[0].target.qualname}` return value is unchecked"
                        ),
                        node_key=make_node_key(fn.file, anchor),
                    )
                )
            else:
                findings.append(
                    Finding(
                        rule_id="W06c",
                        file=fn.file,
                        func_name=fn.qualname,
                        lineno=getattr(anchor, "lineno", fn.lineno),
                        end_lineno=_node_end_lineno(anchor),
                        col_offset=getattr(anchor, "col_offset", 0),
                        confidence_q=0.6,
                        status="unknown",
                        reason=f"Only mock interactions are asserted on ambiguous target `{non_void_paired[0].target.qualname}`",
                        node_key=make_node_key(fn.file, anchor),
                    )
                )

    return findings


def _handler_catches_assertion_error(handler: ast.ExceptHandler) -> bool:
    if handler.type is None:
        return True
    if isinstance(handler.type, ast.Name):
        return handler.type.id in SWALLOWED_EXCEPTIONS
    if isinstance(handler.type, ast.Tuple):
        return any(
            isinstance(elt, ast.Name) and elt.id in SWALLOWED_EXCEPTIONS
            for elt in handler.type.elts
        )
    return False


def _handler_reraises_or_fails(handler: ast.ExceptHandler) -> bool:
    found = False

    class _RaiseFinder(ast.NodeVisitor):
        def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
            return

        def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
            return

        def visit_ClassDef(self, node: ast.ClassDef) -> None:
            return

        def visit_Raise(self, node: ast.Raise) -> None:
            nonlocal found
            found = True

        def visit_Call(self, node: ast.Call) -> None:
            nonlocal found
            if _is_pytest_call(node, frozenset({"fail"})):
                found = True
            self.generic_visit(node)

    v = _RaiseFinder()
    for stmt in handler.body:
        v.visit(stmt)
        if found:
            return True
    return False


def _suppress_call_swallows_assertion(call: ast.Call) -> Literal["certain", "unknown", None]:
    fn = call.func
    is_suppress = (
        (isinstance(fn, ast.Name) and fn.id == "suppress")
        or (isinstance(fn, ast.Attribute) and fn.attr == "suppress")
    )
    if not is_suppress:
        return None
    for arg in call.args:
        if isinstance(arg, ast.Name) and arg.id in SWALLOWED_EXCEPTIONS:
            return "certain"
        if not isinstance(arg, ast.Name):
            return "unknown"
    return None


def _oracles_inside_stmts(stmts: list[ast.stmt], oracle_by_id: dict[int, OracleNode]) -> list[OracleNode]:
    found: list[OracleNode] = []
    seen: set[int] = set()

    class _Finder(ast.NodeVisitor):
        def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
            return

        def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
            return

        def visit_ClassDef(self, node: ast.ClassDef) -> None:
            return

        def generic_visit(self, node: ast.AST) -> None:
            nid = id(node)
            if nid in oracle_by_id and nid not in seen:
                seen.add(nid)
                found.append(oracle_by_id[nid])
            super().generic_visit(node)

    v = _Finder()
    for stmt in stmts:
        v.visit(stmt)
    return found


def check_w07(fn: ExtractedTestFunction, oracles: list[OracleNode]) -> list[Finding]:
    """W07: Swallowed Oracle (proportional, W=65, C=65)."""
    if not oracles:
        return []

    oracle_by_id = {id(o.node): o for o in oracles}
    findings: list[Finding] = []
    flagged_keys: set[str] = set()

    for scope_fn in (fn.node, *fn.local_helpers):
        for stmt in _iter_scoped_stmts(scope_fn):
            if isinstance(stmt, ast.Try) or (hasattr(ast, "TryStar") and isinstance(stmt, ast.TryStar)):
                swallows = any(
                    _handler_catches_assertion_error(h) and not _handler_reraises_or_fails(h)
                    for h in stmt.handlers
                )
                if not swallows:
                    continue
                for oracle in _oracles_inside_stmts(stmt.body, oracle_by_id):
                    key = make_node_key(fn.file, oracle.node)
                    if key in flagged_keys:
                        continue
                    flagged_keys.add(key)
                    findings.append(
                        Finding(
                            rule_id="W07",
                            file=fn.file,
                            func_name=fn.qualname,
                            lineno=getattr(oracle.node, "lineno", fn.lineno),
                            end_lineno=_node_end_lineno(oracle.node),
                            col_offset=getattr(oracle.node, "col_offset", 0),
                            confidence_q=1.0,
                            status="certain",
                            reason="Oracle inside try block is swallowed by except handler without re-raise",
                            node_key=key,
                        )
                    )

            elif isinstance(stmt, (ast.With, ast.AsyncWith)):
                for item in stmt.items:
                    if not isinstance(item.context_expr, ast.Call):
                        continue
                    sup = _suppress_call_swallows_assertion(item.context_expr)
                    if sup is None:
                        continue
                    for oracle in _oracles_inside_stmts(stmt.body, oracle_by_id):
                        key = make_node_key(fn.file, oracle.node)
                        if key in flagged_keys:
                            continue
                        flagged_keys.add(key)
                        findings.append(
                            Finding(
                                rule_id="W07",
                                file=fn.file,
                                func_name=fn.qualname,
                                lineno=getattr(oracle.node, "lineno", fn.lineno),
                                end_lineno=_node_end_lineno(oracle.node),
                                col_offset=getattr(oracle.node, "col_offset", 0),
                                confidence_q=1.0,
                                status=sup,
                                reason="Oracle inside contextlib.suppress() may be silently swallowed",
                                node_key=key,
                            )
                        )

    return findings


def evaluate_rules(
    fn: ExtractedTestFunction,
    *,
    prod_targets: list[ProductionTarget] | None = None,
    allow_type_or_presence: bool = False,
) -> tuple[list[OracleNode], list[Finding]]:
    """Run all function-level rules W01-W07 on one extracted test function."""
    oracles = collect_oracle_nodes(fn)
    if fn.is_unittest_case or fn.is_hypothesis:
        return oracles, check_w01(fn, oracles)

    findings: list[Finding] = []
    findings.extend(check_w01(fn, oracles))
    findings.extend(check_w02(fn, oracles))
    findings.extend(check_w03(fn, oracles, allow_type_or_presence=allow_type_or_presence))
    findings.extend(check_w04(fn, oracles))
    findings.extend(check_w05(fn, oracles))
    findings.extend(check_w06(fn, oracles, prod_targets=prod_targets))
    findings.extend(check_w07(fn, oracles))
    findings.sort(key=lambda f: (f.lineno, f.col_offset, f.rule_id))
    return oracles, findings
