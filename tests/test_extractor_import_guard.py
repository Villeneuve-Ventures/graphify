"""Exercise the source-only extractor dependency guard and its entry point."""

from pathlib import Path
import subprocess
import sys
import textwrap

import pytest

from tools.extractor_import_guard import check_repository


ROOT = Path(__file__).resolve().parents[1]
CHECKER = ROOT / "tools/extractor_import_guard.py"


def _repository(tmp_path: Path, source: str, name: str = "sample.py") -> Path:
    path = tmp_path / "graphify/extractors" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(textwrap.dedent(source), encoding="utf-8")
    return tmp_path


@pytest.mark.parametrize("source,name", [
    ("import graphify.extract", "sample.py"),
    ("import graphify.extract as facade", "sample.pyi"),
    ("from graphify.extract import helper as renamed", "sample.py"),
    ("from graphify import extract as facade", "sample.py"),
    ("from .. import extract as facade", "sample.py"),
    ("from ..extract import helper", "sample.py"),
    ("from ... import extract", "nested/sample.py"),
    ("from ...extract import helper", "nested/__init__.py"),
    ("def extract():\n    import graphify.extract", "sample.py"),
    ("from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    from ..extract import X", "sample.py"),
])
def test_forbidden_dependencies(tmp_path, source, name):
    diagnostics = check_repository(_repository(tmp_path, source, name))
    assert len(diagnostics) == 1
    diagnostic = str(diagnostics[0])
    assert "GRA-IMPORT-001" in diagnostic
    assert f"graphify/extractors/{name}:" in diagnostic
    assert "graphify.extract" in diagnostic
    assert "MIGRATION.md" in diagnostic
    assert "shared" in diagnostic and "facade" in diagnostic and "registry" in diagnostic


def test_only_static_import_statements_are_checked(tmp_path):
    source = """
        import importlib
        from graphify.extractors.models import LanguageConfig
        from . import engine
        importlib.import_module(config.ts_module)
        importlib.import_module("graphify.extract")
    """
    assert check_repository(_repository(tmp_path, source)) == []


def test_facade_reverse_exports_are_outside_scope(tmp_path):
    _repository(tmp_path, "from .models import LanguageConfig")
    (tmp_path / "graphify/extract.py").write_text(
        "from graphify.extractors.models import LanguageConfig\n", encoding="utf-8"
    )
    assert check_repository(tmp_path) == []


def test_repository_extractor_dependencies():
    """Make the complete local/CI pytest suite enforce the real source contract."""
    assert check_repository(ROOT) == []


def test_direct_module_imports_before_facade_preserve_identity():
    """Import the implementation package first in a fresh process, then the facade."""
    code = """
import importlib
from pathlib import Path
import sys

root = Path(sys.argv[1])
sys.path.insert(0, str(root))
import graphify
assert Path(graphify.__file__).resolve() == root / "graphify/__init__.py"
from graphify.extractors import LANGUAGE_EXTRACTORS
from graphify.extractors.models import LanguageConfig
from graphify.extractors.engine import _extract_generic
from graphify.extractors.resolution import _resolve_cross_file_imports
for function in LANGUAGE_EXTRACTORS.values():
    module = importlib.import_module(function.__module__)
    assert getattr(module, function.__name__) is function
assert "graphify.extract" not in sys.modules
import graphify.extract as facade
assert facade.LanguageConfig is LanguageConfig
assert facade._extract_generic is _extract_generic
assert facade._resolve_cross_file_imports is _resolve_cross_file_imports
"""
    subprocess.run([sys.executable, "-I", "-B", "-c", code, str(ROOT)], check=True, cwd=ROOT)


def _run_checker(root: Path):
    return subprocess.run(
        [sys.executable, "-I", "-S", "-B", str(CHECKER), "--root", str(root)],
        text=True, capture_output=True, check=False,
    )


def test_cli_failure_and_success(tmp_path):
    _repository(tmp_path, "import graphify.extract\nraise RuntimeError('never execute')")
    result = _run_checker(tmp_path)
    assert result.returncode == 1
    assert "GRA-IMPORT-001 graphify/extractors/sample.py:1:" in result.stdout
    assert "graphify.extract" in result.stdout
    assert not result.stderr
    (tmp_path / "graphify/extractors/sample.py").write_text("# fixed\n", encoding="utf-8")
    result = _run_checker(tmp_path)
    assert result.returncode == 0
    assert "passed" in result.stdout


def test_make_entry_point_preserves_failure(tmp_path):
    _repository(tmp_path, "import graphify.extract")
    tools = tmp_path / "tools"
    tools.mkdir()
    (tools / CHECKER.name).write_bytes(CHECKER.read_bytes())
    result = subprocess.run(
        ["make", "-s", "-f", str(ROOT / "Makefile"), "extractor-import-check",
         f"PYTHON={sys.executable}"],
        cwd=tmp_path, text=True, capture_output=True, check=False,
    )
    assert result.returncode != 0
    assert "GRA-IMPORT-001 graphify/extractors/sample.py:1:" in result.stdout


@pytest.mark.parametrize("source", ["def broken(", "\x00", "# coding: unknown-encoding\n"])
def test_cli_parse_error_is_not_a_clean_scan(tmp_path, source):
    result = _run_checker(_repository(tmp_path, source))
    assert result.returncode == 2
    assert "GRA-IMPORT-001" in result.stderr and "sample.py" in result.stderr
    assert "passed" not in result.stdout


def test_cli_missing_scope_is_an_error(tmp_path):
    result = _run_checker(tmp_path)
    assert result.returncode == 2
    assert "graphify/extractors" in result.stderr


def test_cli_empty_scope_is_an_error(tmp_path):
    (tmp_path / "graphify/extractors").mkdir(parents=True)
    assert _run_checker(tmp_path).returncode == 2


def test_cli_does_not_skip_symlinked_directories(tmp_path):
    _repository(tmp_path, "# safe")
    (tmp_path / "graphify/extractors/nested").symlink_to(tmp_path, target_is_directory=True)
    assert _run_checker(tmp_path).returncode == 2


def test_cli_read_error_is_not_a_clean_scan(tmp_path):
    _repository(tmp_path, "# safe")
    (tmp_path / "graphify/extractors/broken.py").symlink_to(tmp_path / "absent.py")
    result = _run_checker(tmp_path)
    assert result.returncode == 2
    assert "broken.py" in result.stderr
    assert "passed" not in result.stdout
