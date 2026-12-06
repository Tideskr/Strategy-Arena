"""Static rules and probe inputs from the 2026 course package."""
import ast

from .course_config import DEFAULT_CONFIG, build_payoff_table

VALIDATION_POLICY_VERSION = "2026.11.08-2"
ALLOWED_IMPORT_ROOTS = {
    "__future__", "bisect", "collections", "config", "copy", "dataclasses", "decimal",
    "enum", "fractions", "functools", "heapq", "itertools", "math",
    "operator", "random", "statistics", "string", "typing",
}
FORBIDDEN_CALLS = {
    "__import__", "breakpoint", "compile", "delattr", "dir", "eval", "exec",
    "getattr", "globals", "help", "input", "locals", "open", "setattr", "vars",
}
MAX_COURSE_GROUP = 99


def _find_strategy(tree: ast.Module) -> ast.FunctionDef | ast.AsyncFunctionDef | None:
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == "strategy":
            return node
    return None


def _assigned_names(target: ast.expr) -> list[str]:
    if isinstance(target, ast.Name):
        return [target.id]
    if isinstance(target, (ast.Tuple, ast.List)):
        return [name for item in target.elts for name in _assigned_names(item)]
    return []


def _is_immutable_constant(node: ast.expr) -> bool:
    if isinstance(node, ast.Constant):
        return True
    if isinstance(node, ast.Name):
        return node.id.isupper()
    if isinstance(node, ast.Tuple):
        return all(_is_immutable_constant(item) for item in node.elts)
    if isinstance(node, ast.UnaryOp):
        return _is_immutable_constant(node.operand)
    if isinstance(node, ast.BinOp):
        return _is_immutable_constant(node.left) and _is_immutable_constant(node.right)
    return False


def _default_may_hold_state(node: ast.expr) -> bool:
    if isinstance(node, (ast.List, ast.Dict, ast.Set, ast.ListComp, ast.DictComp, ast.SetComp, ast.Call)):
        return True
    if isinstance(node, (ast.Tuple, ast.List)):
        return any(_default_may_hold_state(item) for item in node.elts)
    return False


def static_check(tree: ast.Module) -> tuple[list[str], list[str]]:
    """检查语法、函数接口和明显违规用法。"""

    errors: list[str] = []
    warnings: list[str] = []
    function = _find_strategy(tree)
    if function is None:
        errors.append("没有找到 strategy 函数")
    elif isinstance(function, ast.AsyncFunctionDef):
        errors.append("strategy 不能定义为 async 函数")
    else:
        args = function.args
        positional_count = len(args.posonlyargs) + len(args.args)
        if positional_count != 9 or args.vararg or args.kwarg or args.kwonlyargs:
            errors.append("strategy 必须恰好接收 9 个普通位置参数")

    random_module_aliases: set[str] = set()
    random_seed_aliases: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Global, ast.Nonlocal)):
            errors.append(f"第 {node.lineno} 行：不允许使用 global 或 nonlocal")
        elif isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".", 1)[0]
                if root not in ALLOWED_IMPORT_ROOTS:
                    errors.append(f"第 {node.lineno} 行：不允许导入 {root}")
                if alias.name == "random":
                    random_module_aliases.add(alias.asname or alias.name)
        elif isinstance(node, ast.ImportFrom):
            root = node.module.split(".", 1)[0] if node.module else ""
            if node.level:
                errors.append(f"第 {node.lineno} 行：不允许使用相对导入")
            elif root not in ALLOWED_IMPORT_ROOTS:
                errors.append(f"第 {node.lineno} 行：不允许从 {root} 导入内容")
            if any(alias.name == "*" for alias in node.names):
                errors.append(f"第 {node.lineno} 行：不允许使用星号导入")
            if node.module == "random":
                for alias in node.names:
                    if alias.name == "seed":
                        random_seed_aliases.add(alias.asname or alias.name)
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name) and node.func.id in FORBIDDEN_CALLS:
                errors.append(f"第 {node.lineno} 行：不允许调用 {node.func.id}")
        elif isinstance(node, ast.Attribute) and node.attr.startswith("__"):
            errors.append(f"第 {node.lineno} 行：不允许访问双下划线属性 {node.attr}")
        elif isinstance(node, ast.Name) and node.id.startswith("__"):
            errors.append(f"第 {node.lineno} 行：不允许使用双下划线名称 {node.id}")

    # 单独检查 random.seed，包括 import random as r 和 from random import seed。
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        if isinstance(node.func, ast.Name) and node.func.id in random_seed_aliases:
            errors.append(f"第 {node.lineno} 行：不允许修改全局随机数种子")
        elif (
            isinstance(node.func, ast.Attribute)
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id in random_module_aliases
            and node.func.attr == "seed"
        ):
            errors.append(f"第 {node.lineno} 行：不允许修改全局随机数种子")

    # 允许只读常量；列表、字典、对象等模块级状态会跨决策调用保留。
    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            warnings.append(f"第 {node.lineno} 行：模块级类可能保存跨调用状态，请人工复核")
            continue
        if not isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
            continue
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        value = node.value if not isinstance(node, ast.AugAssign) else None
        for target in targets:
            names = _assigned_names(target)
            if not names:
                errors.append(f"第 {node.lineno} 行：不允许在模块级修改对象或容器")
                continue
            for name in names:
                if value is not None and _is_immutable_constant(value):
                    if not name.isupper():
                        warnings.append(
                            f"第 {node.lineno} 行：模块级变量 {name!r} 应改为大写只读常量"
                        )
                else:
                    errors.append(
                        f"第 {node.lineno} 行：模块级变量 {name!r} 可能保存跨调用状态"
                    )

    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        defaults = [*node.args.defaults, *(item for item in node.args.kw_defaults if item)]
        if any(_default_may_hold_state(item) for item in defaults):
            errors.append(f"第 {node.lineno} 行：函数默认参数不得使用可变对象或函数调用结果")
    return errors, warnings


def test_arguments(
    length: int,
    round_index: int = 0,
    populated_history: bool = False,
) -> tuple:
    config = DEFAULT_CONFIG
    my_decisions = tuple(
        config.cooperation if index % 2 == 0 else config.betrayal
        for index in range(length)
    )
    opp_decisions = tuple(
        config.betrayal if index % 3 == 0 else config.cooperation
        for index in range(length)
    )
    missing_row = tuple(config.missing for _ in range(config.turns_per_match))
    if populated_history:
        opponent_history: list[tuple[str, ...]] = []
        opponents_history: list[tuple[str, ...]] = []
        for row in range(config.history_length):
            if row < 3:
                opponent_history.append(missing_row)
                opponents_history.append(missing_row)
                continue
            opponent_row: list[str] = []
            opponents_row: list[str] = []
            for turn in range(config.turns_per_match):
                # 正式引擎会让两份对应历史在同一位置同步缺失。
                if (row + turn) % 11 == 0:
                    opponent_row.append(config.missing)
                    opponents_row.append(config.missing)
                else:
                    opponent_row.append(
                        config.cooperation if (row + turn) % 2 == 0 else config.betrayal
                    )
                    opponents_row.append(
                        config.betrayal if turn % 3 == 0 else config.cooperation
                    )
            opponent_history.append(tuple(opponent_row))
            opponents_history.append(tuple(opponents_row))
        history = tuple(opponent_history)
        opponent_opponents = tuple(opponents_history)
    else:
        history = tuple(missing_row for _ in range(config.history_length))
        opponent_opponents = history
    return (
        round_index, length, 1, my_decisions, 2, opp_decisions,
        build_payoff_table(config), history, opponent_opponents,
    )


def runtime_cases() -> tuple[tuple[int, int, bool], ...]:
    """覆盖首回合、普通回合、非空历史和末回合。"""

    return (
        (0, 0, False),
        (1, 0, False),
        (12, 3, True),
        (DEFAULT_CONFIG.turns_per_match - 1, DEFAULT_CONFIG.rounds - 1, True),
    )
