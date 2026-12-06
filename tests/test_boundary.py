"""The cloud client and the timing rules must not import Home Assistant.

That keeps the client movable into its own library and testable without HA.
"""

import ast
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent / "custom_components" / "gruenbeck_softliq"
EXPECTED_CLIENT = {
    "__init__.py",
    "const.py",
    "errors.py",
    "transport.py",
    "auth.py",
    "api.py",
    "realtime.py",
    "models.py",
    "redact.py",
}


def _imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            names.add(node.module)
    return names


def _guarded() -> list[Path]:
    return sorted((ROOT / "client").glob("*.py")) + [ROOT / "schedule.py"]


def test_client_is_complete() -> None:
    assert {p.name for p in (ROOT / "client").glob("*.py")} >= EXPECTED_CLIENT
    assert (ROOT / "schedule.py").exists()


@pytest.mark.parametrize("path", _guarded(), ids=lambda p: p.name)
def test_no_homeassistant_import(path: Path) -> None:
    if not path.exists():
        pytest.fail(f"{path.name} missing")
    bad = {
        name
        for name in _imports(path)
        if name == "homeassistant" or name.startswith("homeassistant.")
    }
    assert not bad, f"{path.name} imports {bad}"
