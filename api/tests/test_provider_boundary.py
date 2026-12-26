"""Only app/providers may talk to an AI company, so the private-data guard cannot be skipped."""

import ast
from pathlib import Path

APP = Path(__file__).resolve().parent.parent / "app"
AI_MODULES = ("google", "voyageai", "httpx", "httpx2", "requests", "urllib.request")


def imported(tree):
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            yield from (alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            yield node.module


def offending_files(modules):
    return [
        str(file.relative_to(APP))
        for file in APP.rglob("*.py")
        if APP / "providers" not in file.parents
        for name in imported(ast.parse(file.read_text()))
        if any(name == m or name.startswith(m + ".") for m in modules)
    ]


def test_sdk_imports_only_in_providers():
    assert offending_files(AI_MODULES) == []


def test_only_the_gateway_is_used_outside_providers():
    """Other code must not reach an adapter directly, which would skip the guard."""
    inside = [f"app.providers.{name}" for name in ("gemini", "voyage", "fakes", "recording")]
    assert offending_files(inside) == []


def test_the_check_itself_notices_an_import():
    assert "http.py" in offending_files(["redis"])


def test_image_maths_is_never_used():
    """CI ignores CVE-2026-137940, a crash in PIL.ImageMath, only because of this."""
    assert offending_files(["PIL.ImageMath"]) == []
    assert not [f for f in APP.rglob("*.py") if "ImageMath" in f.read_text()]
