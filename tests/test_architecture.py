"""Common ArchUnit tests"""

from __future__ import annotations

import ast
import re
from pathlib import Path

from archunitpython import assert_passes, project_files
from archunitpython.files.assertion.custom_file_logic import FileInfo

# Anchor discovery to the project root so pytest can run from any directory.
ROOT = str(Path(__file__).resolve().parents[1])
_SCHEMA_DDL = re.compile(r"\b(ALTER|CREATE)\s+")
_INSERT = re.compile(r"\bINSERT INTO\s+")


def _in_package(file: FileInfo, package: str) -> bool:
    return package in Path(file.path).parts


def _class_defs(file: FileInfo) -> list[ast.ClassDef]:
    # Inspect class declarations without importing application modules.
    return [node for node in ast.walk(ast.parse(file.content)) if isinstance(node, ast.ClassDef)]


def _decorator_name(decorator: ast.expr) -> str | None:
    # Handle bare, qualified, and called decorators such as @dataclasses.dataclass().
    if isinstance(decorator, ast.Name):
        return decorator.id
    if isinstance(decorator, ast.Attribute):
        return decorator.attr
    if isinstance(decorator, ast.Call):
        return _decorator_name(decorator.func)
    return None


def exceptions_reside_in_exception_package(file: FileInfo) -> bool:
    for node in _class_defs(file):
        if node.name.endswith("Error") and not _in_package(file, "exception"):
            return False
    return True


def dataclasses_reside_in_model_package(file: FileInfo) -> bool:
    for node in _class_defs(file):
        decorated = any(_decorator_name(item) == "dataclass" for item in node.decorator_list)
        if decorated and not _in_package(file, "model"):
            return False
    return True


def _calls_print(node: ast.AST) -> bool:
    if not isinstance(node, ast.Call):
        return False
    func = node.func
    if isinstance(func, ast.Name):
        return func.id == "print"
    if isinstance(func, ast.Attribute) and func.attr == "print":
        return isinstance(func.value, ast.Name) and func.value.id == "builtins"
    return False


def python_files_contain_no_print(file: FileInfo) -> bool:
    # Inspect calls so comments and strings mentioning print() are ignored.
    tree = ast.parse(file.content)
    return not any(_calls_print(node) for node in ast.walk(tree))


def python_files_contain_no_ddl(file: FileInfo) -> bool:
    # Keep schema changes in SQL files and row inserts in the persistence layer.
    if _SCHEMA_DDL.search(file.content):
        return False
    if _INSERT.search(file.content) and not _in_package(file, "repository"):
        return False
    return True


def clients_reside_in_client_package(file: FileInfo) -> bool:
    for node in _class_defs(file):
        if node.name.endswith("Client") and not _in_package(file, "client"):
            return False
    return True


def _is_logging_get_logger(node: ast.AST) -> bool:
    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and isinstance(node.func.value, ast.Name)
        and node.func.value.id == "logging"
        and node.func.attr == "getLogger"
    )


def _is_module_logger_definition(node: ast.AST) -> bool:
    if not isinstance(node, ast.Assign) or len(node.targets) != 1:
        return False
    target = node.targets[0]
    if not isinstance(target, ast.Name) or target.id != "log":
        return False
    call = node.value
    if not isinstance(call, ast.Call) or not _is_logging_get_logger(call):
        return False
    if call.keywords or len(call.args) != 1:
        return False
    argument = call.args[0]
    return isinstance(argument, ast.Name) and argument.id == "__name__"


def loggers_defined_with_module_name(file: FileInfo) -> bool:
    tree = ast.parse(file.content)
    # Check each logger call's parent for the expected assignment.
    for node in ast.walk(tree):
        for child in ast.iter_child_nodes(node):
            if _is_logging_get_logger(child) and not _is_module_logger_definition(node):
                return False
    return True


# ArchUnit runs each predicate against the selected Python files.
def test_exceptions_reside_in_exception_package() -> None:
    rule = (
        project_files(ROOT)
        .with_name("*.py")
        .should()
        .adhere_to(
            exceptions_reside_in_exception_package,
            "classes ending with Error reside in the exception package",
        )
    )
    assert_passes(rule)


def test_dataclasses_reside_in_model_package() -> None:
    rule = (
        project_files(ROOT)
        .with_name("*.py")
        .should()
        .adhere_to(
            dataclasses_reside_in_model_package,
            "classes marked with dataclass reside in the model package",
        )
    )
    assert_passes(rule)


def test_python_files_contain_no_print() -> None:
    rule = (
        project_files(ROOT)
        .with_name("*.py")
        .should()
        .adhere_to(
            python_files_contain_no_print,
            "output goes through logging, not print()",
        )
    )
    assert_passes(rule)


def test_python_files_contain_no_ddl() -> None:
    rule = (
        project_files(ROOT)
        .with_name("*.py")
        .should()
        .adhere_to(
            python_files_contain_no_ddl,
            "schema changes live in SQL, and insert statements live in the repository package",
        )
    )
    assert_passes(rule)


def test_clients_reside_in_client_package() -> None:
    rule = (
        project_files(ROOT)
        .with_name("*.py")
        .should()
        .adhere_to(
            clients_reside_in_client_package,
            "classes ending with Client reside in the client package",
        )
    )
    assert_passes(rule)


def test_loggers_defined_with_module_name() -> None:
    rule = (
        project_files(ROOT)
        .with_name("*.py")
        .should()
        .adhere_to(
            loggers_defined_with_module_name,
            "loggers are defined as log = logging.getLogger(__name__)",
        )
    )
    assert_passes(rule)


def _is_util_module(file: FileInfo) -> bool:
    # FileInfo.name omits the .py extension.
    return file.name in {"util", "utils"} or file.name.endswith("_util")


def util_modules_reside_in_util_package(file: FileInfo) -> bool:
    if _is_util_module(file) and not _in_package(file, "util"):
        return False
    return True


def test_util_modules_reside_in_util_package() -> None:
    rule = (
        project_files(ROOT)
        .with_name("*.py")
        .should()
        .adhere_to(
            util_modules_reside_in_util_package,
            "files named util.py, utils.py, or *_util.py reside in the util package",
        )
    )
    assert_passes(rule)


_FUNCTION_NODES = (ast.FunctionDef, ast.AsyncFunctionDef)


def _missing_annotations(source: str, filename: str) -> list[str]:
    nodes = list(ast.walk(ast.parse(source, filename=filename)))
    # Only instance and class methods can have an implicit receiver.
    methods = {
        member
        for node in nodes
        if isinstance(node, ast.ClassDef)
        for member in node.body
        if isinstance(member, _FUNCTION_NODES)
        and all(_decorator_name(decorator) != "staticmethod" for decorator in member.decorator_list)
    }

    missing: list[str] = []
    for node in nodes:
        if not isinstance(node, _FUNCTION_NODES):
            continue
        positional = [*node.args.posonlyargs, *node.args.args]
        if node in methods and positional and positional[0].arg in {"self", "cls"}:
            positional = positional[1:]
        parameters = [*positional, node.args.vararg, *node.args.kwonlyargs, node.args.kwarg]
        missing.extend(
            f"{filename}:{parameter.lineno}: {node.name}: parameter '{parameter.arg}'"
            for parameter in parameters
            if parameter is not None and parameter.annotation is None
        )
        if node.returns is None:
            missing.append(f"{filename}:{node.lineno}: {node.name}: return annotation")
    return missing


def test_functions_define_parameter_and_return_types() -> None:
    missing: list[str] = []

    def has_complete_annotations(file: FileInfo) -> bool:
        relative = Path(file.path).relative_to(ROOT)
        directories = relative.parts[:-1]
        # Check maintained source and tests, skipping generated copies and virtual environments.
        if {"build", "dist", ".venv", "venv"}.intersection(directories):
            return True
        if any((parent / "pyvenv.cfg").is_file() for parent in Path(file.path).parents):
            return True
        issues = _missing_annotations(file.content, relative.as_posix())
        missing.extend(issues)
        return not issues

    rule = (
        project_files(ROOT)
        .with_name("*.py")
        .should()
        .adhere_to(has_complete_annotations, "functions define parameter and return types")
    )
    # Include the exact signatures that failed the file-level rule.
    assert not rule.check(), "\n".join(missing)


def test_annotation_check_handles_methods_and_nested_functions() -> None:
    # Parse this sample as text to exercise failures without adding untyped project code.
    source = """\
class Example:
    @classmethod
    async def create(cls, value: str, /, *args: int, flag: bool, **kwargs: str) -> None:
        def inner(self, /, *args, flag, **kwargs):
            pass

    @staticmethod
    def convert(self) -> None:
        pass

    def run(self, value: int) -> int:
        return value

async def untyped(value):
    pass
"""
    assert set(_missing_annotations(source, "example.py")) == {
        "example.py:4: inner: parameter 'self'",
        "example.py:4: inner: parameter 'args'",
        "example.py:4: inner: parameter 'flag'",
        "example.py:4: inner: parameter 'kwargs'",
        "example.py:4: inner: return annotation",
        "example.py:8: convert: parameter 'self'",
        "example.py:14: untyped: parameter 'value'",
        "example.py:14: untyped: return annotation",
    }
