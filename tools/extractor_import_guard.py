"""Check static imports in extractor source and stubs without executing them."""

from __future__ import annotations

import argparse
import ast
from dataclasses import dataclass
from importlib.util import resolve_name
import os
from pathlib import Path
import sys
import tokenize


RULE = "GRA-IMPORT-001"
FACADE = "graphify.extract"
SCOPE = Path("graphify/extractors")
REPAIR = (
    "MIGRATION.md invariant 4 requires extract.py -> extractors/; a reverse dependency "
    "can create circular imports and break facade/registry object identity. "
    "Move the needed helper to its shared or private extractor owner and import it there; "
    "keep the facade re-export. Run tests/test_extractor_import_guard.py and "
    "tests/test_extractors_registry.py, including direct-module import regressions."
)


@dataclass(frozen=True)
class Violation:
    """A source location and observed dependency; formatting is stable CLI output."""

    path: Path
    line: int
    dependency: str

    def __str__(self) -> str:
        return f"{RULE} {self.path.as_posix()}:{self.line}: {self.dependency}; {REPAIR}"


def _forbidden(module: str) -> bool:
    return module == FACADE or module.startswith(FACADE + ".")


def _absolute(module: str, level: int, package: str) -> str:
    return resolve_name("." * level + module, package) if level else module


def _check_file(path: Path, root: Path) -> list[Violation]:
    relative = path.relative_to(root)
    package = ".".join(relative.parent.parts)
    with tokenize.open(path) as source:
        tree = ast.parse(source.read(), filename=relative.as_posix())
    violations = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            targets = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            module = _absolute(node.module or "", node.level, package)
            targets = [module] if _forbidden(module) else [
                f"{module}.{alias.name}" for alias in node.names
            ]
        else:
            continue
        for target in targets:
            if _forbidden(target):
                violations.append(Violation(relative, node.lineno, f"import {target}"))
    return sorted(violations, key=lambda item: (item.line, item.dependency))


def check_repository(root: Path) -> list[Violation]:
    """Read all extractor .py/.pyi files and return static facade imports in deterministic order.

    ``root`` is the repository directory, never an import/search path. No scanned
    code is executed. Missing/empty scope, traversal/read/decoding/parse errors,
    and invalid relative imports raise an exception rather than report a clean
    scan. The CLI maps those failures to status 2. Symlinked directories are
    refused, so a subtree cannot silently disappear from the scan.
    """
    root = root.absolute()
    directory = root / SCOPE
    if not directory.is_dir() or directory.is_symlink():
        raise ValueError(f"missing or symlinked extractor scope: {directory}")
    paths = []

    def fail(error: OSError) -> None:
        raise error

    for parent, directories, files in os.walk(directory, onerror=fail):
        for name in directories:
            if (Path(parent) / name).is_symlink():
                raise ValueError(f"symlinked extractor directory: {Path(parent) / name}")
        paths.extend(Path(parent) / name for name in files if Path(name).suffix in {".py", ".pyi"})
    if not paths:
        raise ValueError(f"no Python sources in extractor scope: {directory}")
    violations = []
    for path in sorted(paths):
        try:
            violations.extend(_check_file(path, root))
        except (OSError, UnicodeError, SyntaxError, ValueError, ImportError, LookupError) as error:
            raise ValueError(f"cannot check {path.relative_to(root).as_posix()}: {error}") from error
    return violations


def main(argv: list[str] | None = None) -> int:
    """Print diagnostics and return 0 clean, 1 violations, or 2 checker failure.

    ``--root`` selects a repository for fixtures or local use; by default the
    checker scans its own checkout, regardless of the working directory.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    args = parser.parse_args(argv)
    try:
        violations = check_repository(args.root)
    except (OSError, ValueError) as error:
        print(f"{RULE} checker error: {error}", file=sys.stderr)
        return 2
    for violation in violations:
        print(violation)
    if not violations:
        print(f"{RULE} passed: {SCOPE.as_posix()} has no static facade imports")
    return int(bool(violations))


if __name__ == "__main__":
    raise SystemExit(main())
