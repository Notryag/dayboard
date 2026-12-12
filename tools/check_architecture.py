#!/usr/bin/env python3
"""Enforce dependency boundaries between Dayboard layers."""

from __future__ import annotations

import ast
from dataclasses import dataclass
from importlib.util import resolve_name
from pathlib import Path

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
DAYBOARD_ROOT = REPOSITORY_ROOT / "backend" / "app"

FRAMEWORK_IMPORTS = (
    "fastapi",
    "langchain",
    "langchain_core",
    "north",
    "sqlalchemy",
)
DAYBOARD_OUTER_LAYERS = (
    "app.agent",
    "app.api",
    "app.dependencies",
    "app.integrations",
    "app.workers",
)
APPLICATION_FORBIDDEN_IMPORTS = (
    "app.models",
    "app.db.session",
    *DAYBOARD_OUTER_LAYERS,
    *FRAMEWORK_IMPORTS,
)


@dataclass(frozen=True)
class LayerRule:
    name: str
    source_root: Path
    forbidden_import_prefixes: tuple[str, ...]
    included_relative_paths: tuple[str, ...] = ()


@dataclass(frozen=True)
class Violation:
    path: Path
    line: int
    imported_module: str
    layer: str


RULES = (
    LayerRule(
        name="app.api",
        source_root=DAYBOARD_ROOT / "api",
        forbidden_import_prefixes=("app.db", "app.models", "app.repositories", "sqlalchemy"),
    ),
    LayerRule(
        name="app.domain",
        source_root=DAYBOARD_ROOT / "domain",
        forbidden_import_prefixes=(
            "app.contracts",
            "app.db",
            "app.models",
            "app.repositories",
            "app.schemas",
            "app.services",
            *DAYBOARD_OUTER_LAYERS,
            *FRAMEWORK_IMPORTS,
        ),
    ),
    LayerRule(
        name="app.contracts",
        source_root=DAYBOARD_ROOT / "contracts",
        forbidden_import_prefixes=APPLICATION_FORBIDDEN_IMPORTS,
    ),
    LayerRule(
        name="app.services",
        source_root=DAYBOARD_ROOT / "services",
        forbidden_import_prefixes=APPLICATION_FORBIDDEN_IMPORTS,
    ),
    LayerRule(
        name="app.schemas",
        source_root=DAYBOARD_ROOT / "schemas",
        forbidden_import_prefixes=(
            "app.contracts",
            "app.db",
            "app.models",
            "app.repositories",
            "app.services",
            *DAYBOARD_OUTER_LAYERS,
            *FRAMEWORK_IMPORTS,
        ),
    ),
    LayerRule(
        name="app.repositories",
        source_root=DAYBOARD_ROOT / "repositories",
        forbidden_import_prefixes=(
            "app.api",
            "app.dependencies",
            "app.services",
            "fastapi",
        ),
    ),
    LayerRule(
        name="app.agent",
        source_root=DAYBOARD_ROOT / "agent",
        forbidden_import_prefixes=(
            "app.contracts.run_unit_of_work",
            "app.api",
            "app.dependencies",
            "app.db",
            "app.models",
            "app.repositories",
            "fastapi",
            "sqlalchemy",
        ),
    ),
    LayerRule(
        name="app.agent_run_execution",
        source_root=DAYBOARD_ROOT / "agent",
        forbidden_import_prefixes=("app.core.config",),
        included_relative_paths=(
            "run_execution.py",
            "run_result_projection.py",
        ),
    ),
)


def imported_modules(path: Path) -> list[tuple[int, str]]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    package = ".".join((DAYBOARD_ROOT.name, *path.parent.relative_to(DAYBOARD_ROOT).parts))
    modules: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.extend((node.lineno, alias.name) for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            module = resolve_name("." * node.level + (node.module or ""), package)
            modules.extend((node.lineno, f"{module}.{alias.name}") for alias in node.names)
    return modules


def find_violations(rule: LayerRule) -> list[Violation]:
    if not rule.source_root.is_dir():
        raise FileNotFoundError(f"architecture source root is missing: {rule.source_root}")

    paths = (
        [rule.source_root / relative_path for relative_path in rule.included_relative_paths]
        if rule.included_relative_paths
        else list(rule.source_root.rglob("*.py"))
    )
    missing_paths = [path for path in paths if not path.is_file()]
    if missing_paths:
        missing = ", ".join(str(path) for path in missing_paths)
        raise FileNotFoundError(f"architecture source file is missing: {missing}")

    violations: list[Violation] = []
    for path in sorted(paths):
        for line, imported_module in imported_modules(path):
            if any(
                imported_module == prefix or imported_module.startswith(f"{prefix}.")
                for prefix in rule.forbidden_import_prefixes
            ):
                violations.append(
                    Violation(
                        path=path,
                        line=line,
                        imported_module=imported_module,
                        layer=rule.name,
                    )
                )
    return violations


def main() -> int:
    violations = [violation for rule in RULES for violation in find_violations(rule)]
    if not violations:
        print("Architecture dependency checks passed.")
        return 0

    print("Architecture dependency checks failed:")
    for violation in violations:
        relative_path = violation.path.relative_to(REPOSITORY_ROOT)
        print(
            f"- {relative_path}:{violation.line}: {violation.layer} must not import "
            f"{violation.imported_module}"
        )
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
