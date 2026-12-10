"""Every key used in the code exists in all translation and icon files."""

import json
from pathlib import Path
import re

BASE = Path(__file__).parent.parent / "custom_components" / "avrios"
FILES = ["strings.json", "translations/en.json", "translations/de.json"]


def _load(name: str) -> dict:
    return json.loads((BASE / name).read_text(encoding="utf-8"))


def _keys(data: dict, prefix: str = "") -> set[str]:
    keys: set[str] = set()
    for key, value in data.items():
        path = f"{prefix}.{key}" if prefix else key
        keys.add(path)
        if isinstance(value, dict):
            keys |= _keys(value, path)
    return keys


def test_languages_have_the_same_keys() -> None:
    """German and English cover the same texts as strings.json."""
    reference = _keys(_load("strings.json"))
    for name in FILES[1:]:
        assert _keys(_load(name)) == reference, name


def test_exception_keys_exist() -> None:
    """Every translation_key raised in the code has a message."""
    code = "\n".join(p.read_text() for p in BASE.glob("*.py"))
    used = set(re.findall(r'translation_key="([a-z_]+)"', code))
    assert used
    for name in FILES:
        exceptions = _load(name)["exceptions"]
        missing = {key for key in used if key not in exceptions}
        assert not missing, (name, missing)


def test_icons_match_entities_and_services() -> None:
    """icons.json only refers to existing entities, states and services."""
    icons = _load("icons.json")
    strings = _load("strings.json")
    for platform, entities in icons["entity"].items():
        for key, icon in entities.items():
            names = strings["entity"][platform][key]
            assert icon["default"].startswith("mdi:")
            for state in icon.get("state", {}):
                assert state in names["state"], (key, state)
    for service in icons["services"]:
        assert service in strings["services"]
