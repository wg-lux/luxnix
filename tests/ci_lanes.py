"""Split the repository suite into CI lanes by whether a test starts `nix`.

About 1,700 of the 3,800 tests evaluate NixOS configurations with
`nix eval`. Each evaluation takes seconds to minutes, so they need about 38 of
the 40 minutes a serial run takes, while every other test finishes in under a
minute. CI therefore runs:

- `--lane fast`: every test that does not start Nix, in one job;
- `--lane nix --shard K/N`: the Nix tests, spread over N jobs by file.

A test belongs to the Nix lane when its function, a fixture it uses, or a
helper defined under `tests/` that either one calls (followed recursively)
starts `nix`: a list or tuple literal whose first element is `"nix"`, or a
string that begins with a Nix subcommand such as `nix eval`. Literals inside
an `assert` or a comparison only describe a command and do not count.
`pytestmark = pytest.mark.nix_eval` forces a test into the Nix lane.

Tests that start Nix only through application code (for example
`lx_administration` helpers) are not followed and carry the marker explicitly.
A test the detector misses stays correct: it runs in the fast lane, which uses
the same development shell, and only makes that lane slower.

Shards keep each file together, so module-scoped fixtures and the cached
`eval_json` results are evaluated once per file. Files are spread by their
recorded duration in `tests/ci-durations.json` (seconds per node id, written
by `scripts/ci-test-durations.py` from CI JUnit reports); a test without a
recorded duration counts as `DEFAULT_SECONDS`.
"""

from __future__ import annotations

import ast
import inspect
import json
import re
import sys
import textwrap
import types
from collections.abc import Callable, Iterable
from functools import lru_cache
from pathlib import Path

import pytest

TESTS_ROOT = Path(__file__).resolve().parent
DURATIONS = TESTS_ROOT / "ci-durations.json"
DEFAULT_SECONDS = 1.0
LANES = ("all", "fast", "nix")
MARKER = "nix_eval"

NIX_COMMAND = re.compile(
    r"^\s*nix\s+(?:eval|build|run|flake|develop|shell|instantiate|path-info|store|copy|repl)\b"
)


def _starts_nix(node: ast.AST) -> bool:
    if isinstance(node, (ast.List, ast.Tuple)) and node.elts:
        first = node.elts[0]
        return isinstance(first, ast.Constant) and first.value == "nix"
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return bool(NIX_COMMAND.match(node.value))
    if isinstance(node, ast.JoinedStr) and node.values:
        first = node.values[0]
        return isinstance(first, ast.Constant) and bool(NIX_COMMAND.match(str(first.value)))
    return False


class _Scan(ast.NodeVisitor):
    """Collect Nix command literals and referenced names of one function."""

    def __init__(self) -> None:
        self.starts_nix = False
        self.names: set[str] = set()
        self.attributes: set[tuple[str, str]] = set()
        self.imports: set[tuple[str, str]] = set()

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        # Helpers imported inside a test function, e.g. `from nix_eval_helpers import eval_json`.
        if node.module and not node.level:
            for alias in node.names:
                self.imports.add((node.module, alias.name))

    def visit_Assert(self, node: ast.Assert) -> None:
        # Literals in an assertion describe a command; names may still be helpers.
        self._names_only(node)

    def visit_Compare(self, node: ast.Compare) -> None:
        self._names_only(node)

    def _names_only(self, node: ast.AST) -> None:
        for child in ast.walk(node):
            if isinstance(child, ast.Name):
                self.names.add(child.id)

    def visit_Name(self, node: ast.Name) -> None:
        self.names.add(node.id)

    def visit_Attribute(self, node: ast.Attribute) -> None:
        if isinstance(node.value, ast.Name):
            self.attributes.add((node.value.id, node.attr))
        self.generic_visit(node)

    def generic_visit(self, node: ast.AST) -> None:
        if _starts_nix(node):
            self.starts_nix = True
        super().generic_visit(node)


def _under_tests(obj: object) -> bool:
    try:
        source = inspect.getsourcefile(obj)  # type: ignore[arg-type]
    except TypeError:
        return False
    return source is not None and Path(source).resolve().is_relative_to(TESTS_ROOT)


@lru_cache(maxsize=None)
def _function_starts_nix(function: Callable[..., object]) -> bool:
    return _starts_nix_recursive(function, set())


@lru_cache(maxsize=None)
def _scan_function(function: Callable[..., object]) -> tuple[bool, tuple[Callable[..., object], ...]]:
    """Return whether the function itself starts nix, and the helpers it references."""
    try:
        tree = ast.parse(textwrap.dedent(inspect.getsource(function)))
    except (OSError, SyntaxError, TypeError):
        return False, ()
    scan = _Scan()
    scan.visit(tree)
    namespace = getattr(function, "__globals__", {})
    return scan.starts_nix, tuple(_callees(namespace, scan))


def _starts_nix_recursive(function: Callable[..., object], seen: set[int]) -> bool:
    if id(function) in seen or not _under_tests(function):
        return False
    seen.add(id(function))
    starts_nix, callees = _scan_function(function)
    if starts_nix:
        return True
    return any(_starts_nix_recursive(callee, seen) for callee in callees)


def _callees(namespace: dict[str, object], scan: _Scan) -> Iterable[Callable[..., object]]:
    for name in sorted(scan.names):
        yield from _functions_of(namespace.get(name))
    for owner, attribute in sorted(scan.attributes):
        module = namespace.get(owner)
        if isinstance(module, types.ModuleType):
            yield from _functions_of(getattr(module, attribute, None))
    for module_name, attribute in sorted(scan.imports):
        module = sys.modules.get(module_name)
        if module is not None:
            yield from _functions_of(getattr(module, attribute, None))


def _functions_of(value: object) -> Iterable[Callable[..., object]]:
    # functools.lru_cache, functools.wraps and pytest fixtures keep the original in __wrapped__.
    if callable(value) and not isinstance(value, type):
        try:
            value = inspect.unwrap(value)
        except ValueError:  # unittest.mock objects claim endless __wrapped__ chains
            return
    if isinstance(value, types.FunctionType):
        yield value
    elif isinstance(value, type):
        for member in vars(value).values():
            if isinstance(member, (staticmethod, classmethod)):
                member = member.__func__
            if isinstance(member, types.FunctionType):
                yield member


def item_starts_nix(item: pytest.Item) -> bool:
    if item.get_closest_marker(MARKER) is not None:
        return True
    function = getattr(item, "function", None)
    if function is None:
        return False
    if _function_starts_nix(function):
        return True
    fixtureinfo = getattr(item, "_fixtureinfo", None)
    if fixtureinfo is None:
        return False
    for definitions in fixtureinfo.name2fixturedefs.values():
        for definition in definitions:
            if _function_starts_nix(definition.func):
                return True
    return False


def parse_shard(value: str) -> tuple[int, int]:
    match = re.fullmatch(r"(\d+)/(\d+)", value)
    if not match or not 1 <= int(match[1]) <= int(match[2]):
        raise pytest.UsageError(f"--shard must be K/N with 1 <= K <= N, got {value!r}")
    return int(match[1]), int(match[2])


def read_durations(path: Path = DURATIONS) -> dict[str, float]:
    if not path.is_file():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    return {str(node_id): float(seconds) for node_id, seconds in data.items()}


def assign_shards(
    node_ids: list[str], total: int, durations: dict[str, float]
) -> dict[str, int]:
    """Assign whole files to `total` shards, longest file first (LPT)."""
    weights: dict[str, float] = {}
    for node_id in node_ids:
        group = node_id.split("::", 1)[0]
        weights[group] = weights.get(group, 0.0) + durations.get(node_id, DEFAULT_SECONDS)
    loads = [0.0] * total
    shard_of_group: dict[str, int] = {}
    for group in sorted(weights, key=lambda name: (-weights[name], name)):
        shard = min(range(total), key=lambda index: (loads[index], index))
        loads[shard] += weights[group]
        shard_of_group[group] = shard + 1
    return {node_id: shard_of_group[node_id.split("::", 1)[0]] for node_id in node_ids}


def pytest_addoption(parser: pytest.Parser) -> None:
    group = parser.getgroup("luxnix CI lanes")
    group.addoption(
        "--lane",
        choices=LANES,
        default="all",
        help="fast: tests that do not start nix; nix: tests that do; all (default): both",
    )
    group.addoption(
        "--shard",
        default=None,
        metavar="K/N",
        help="with --lane nix, run only shard K of N (whole files, balanced by tests/ci-durations.json)",
    )


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line(
        "markers", f"{MARKER}: the test starts nix; CI runs it in the sharded Nix lane"
    )
    if config.getoption("--shard") and config.getoption("--lane") != "nix":
        raise pytest.UsageError("--shard requires --lane nix")


@pytest.hookimpl(tryfirst=True)
def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    lane = config.getoption("--lane")
    for item in items:
        if item_starts_nix(item):
            item.add_marker(MARKER)
    if lane == "all":
        return
    wanted = lane == "nix"
    keep = [item for item in items if (item.get_closest_marker(MARKER) is not None) == wanted]
    shard = config.getoption("--shard")
    if shard:
        index, total = parse_shard(shard)
        shards = assign_shards([item.nodeid for item in keep], total, read_durations())
        keep = [item for item in keep if shards[item.nodeid] == index]
    kept = {id(item) for item in keep}
    dropped = [item for item in items if id(item) not in kept]
    if dropped:
        config.hook.pytest_deselected(items=dropped)
    items[:] = keep
