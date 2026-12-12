"""Guard the public TUI Platform naming convention."""
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
PREFIXED = re.compile(r"(?<![A-Za-z0-9])platform[_-][A-Za-z0-9]")


def test_platform_identifiers_use_suffix_form():
    package = ROOT / "src" / "tui_platform"
    assert package.is_dir()
    assert not (ROOT / "src" / "platform_tui").exists()

    for source in (ROOT / "src").rglob("*.py"):
        text = source.read_text(encoding="utf-8")
        assert PREFIXED.search(text) is None, f"Old prefixed platform identifier in {source}"


def test_distribution_and_cli_use_tui_platform():
    project = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert 'name = "tui-platform"' in project
    assert 'tui-platform = "tui_platform.cli:main"' in project
    assert 'ptui = "tui_platform.cli:main"' in project
    # Retain this legacy CLI entrypoint for Harbor-specific users.
    assert 'harbor-tui = "tui_platform.harbor.cli:main"' in project
