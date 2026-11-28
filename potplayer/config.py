"""Unified configuration reader & local model catalog for the PotPlayer frontend."""

import json
from pathlib import Path

from engine import ASSETS, DATA, ROOT, atomic_text
from policy import DEFAULTS, Policy


UNIFIED_CONFIG = DATA / "rules.json"
UNIFIED_TEMPLATE = ASSETS / "rules.json"
SETTINGS_FILE = DATA / "settings.json"
RUNTIME_DEFAULTS_FILE = ROOT / "potplayer" / "runtime.json"


def config_path():
    if not UNIFIED_CONFIG.exists():
        UNIFIED_CONFIG.parent.mkdir(parents=True, exist_ok=True)
        atomic_text(UNIFIED_CONFIG, UNIFIED_TEMPLATE.read_text(encoding="utf-8"))
    return UNIFIED_CONFIG


def read_settings():
    settings = dict(DEFAULTS)
    if SETTINGS_FILE.is_file():
        try:
            saved = json.loads(SETTINGS_FILE.read_text(encoding="utf-8-sig"))
            for key, default in DEFAULTS.items():
                if key in saved and type(saved[key]) is type(default):
                    settings[key] = saved[key]
        except (OSError, ValueError, TypeError):
            pass
    return settings


def runtime_paths():
    """Resolve the optional Placebo plugin used by GLSL nodes."""
    defaults = {
        "placebo_plugin": str(DATA / "potplayer" / "libvs_placebo.dll"),
    }
    if RUNTIME_DEFAULTS_FILE.is_file():
        try:
            raw = json.loads(RUNTIME_DEFAULTS_FILE.read_text(encoding="utf-8-sig"))
            base = RUNTIME_DEFAULTS_FILE.parent
            if isinstance(raw.get("placebo_plugin"), str):
                defaults["placebo_plugin"] = str((base / raw["placebo_plugin"]).resolve())
        except (OSError, ValueError, TypeError):
            pass
    return defaults


def read_document(path=None):
    target = Path(path) if path else config_path()
    policy = Policy(target)
    doc = policy.document
    paths = runtime_paths()
    doc.setdefault("placebo_plugin", paths["placebo_plugin"])
    return doc
