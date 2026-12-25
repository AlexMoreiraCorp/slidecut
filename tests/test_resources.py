from __future__ import annotations

import re
from pathlib import Path

from slidecut import __version__
from slidecut import resources


def test_versions_agree_across_application_package_and_installer():
    root = Path(__file__).resolve().parents[1]
    for file, pattern in (
        ("pyproject.toml", r'^version\s*=\s*"([^"]+)"'),
        ("installer/slidecut.iss", r'^#define AppVersion\s+"([^"]+)"'),
    ):
        content = (root / file).read_text(encoding="utf-8")
        assert re.findall(pattern, content, re.MULTILINE) == [__version__]


def test_icon_ships_with_the_package():
    icon = resources.icon_path()
    assert icon.is_file()
    assert icon.suffix == ".ico"


def test_icon_lives_inside_the_package_so_it_survives_freezing():
    """Empacotado com PyInstaller, o icone tem de acompanhar o modulo."""
    icon = resources.icon_path()
    package_dir = resources.PACKAGE_DIR
    assert package_dir in icon.parents


def test_icon_file_is_a_real_ico():
    header = resources.icon_path().read_bytes()[:4]
    assert header == b"\x00\x00\x01\x00"
