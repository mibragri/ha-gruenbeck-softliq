"""strings.json and the translations agree; every exception key used in code exists."""

import json
from pathlib import Path
import re

ROOT = Path(__file__).parent.parent / "custom_components" / "gruenbeck_softliq"


def load(name: str):
    return json.loads((ROOT / name).read_text(encoding="utf-8"))


def keys_and_placeholders(tree, prefix=""):
    if isinstance(tree, dict):
        for key, value in tree.items():
            path = f"{prefix}.{key}" if prefix else key
            yield from keys_and_placeholders(value, path)
    else:
        yield prefix, sorted(re.findall(r"\{[^{}]+\}", tree))


def test_english_translation_is_strings_json():
    assert (ROOT / "translations" / "en.json").read_bytes() == (
        ROOT / "strings.json"
    ).read_bytes()


def test_german_translation_has_the_same_keys_and_placeholders():
    assert dict(keys_and_placeholders(load("translations/de.json"))) == dict(
        keys_and_placeholders(load("strings.json"))
    )


def test_exception_keys_exist():
    used = set()
    for path in ROOT.glob("*.py"):
        used |= set(
            re.findall(r'translation_key="([a-z_]+)"', path.read_text(encoding="utf-8"))
        )
    exceptions = load("strings.json")["exceptions"]
    assert used and used <= set(exceptions)


def test_every_form_field_has_a_description():
    steps = load("strings.json")["config"]["step"]
    for step in steps.values():
        assert set(step.get("data", {})) == set(step.get("data_description", {}))


def test_icons_belong_to_translated_entities():
    names = load("strings.json")["entity"]
    for platform, entities in load("icons.json")["entity"].items():
        for key, icon in entities.items():
            assert key in names[platform], f"{platform}.{key}"
            assert set(icon.get("state", {})) <= set(
                names[platform][key].get("state", {"on": "", "off": ""})
            )
