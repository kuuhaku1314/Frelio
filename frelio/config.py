"""Unified configuration reader & local model catalog for both player integrations."""

import json
from pathlib import Path

from frelio.engine import DATA, FACTORY_RULES, ROOT, USERDATA, USER_MODELS, atomic_text
from frelio.policy import DEFAULTS, VFG_MODE_LABELS, VFG_PARALLEL_MODES, Policy


UNIFIED_CONFIG = USERDATA / "rules.json"
UNIFIED_TEMPLATE = FACTORY_RULES
SETTINGS_FILE = USERDATA / "settings.json"
RUNTIME_DEFAULTS_FILE = ROOT / "potplayer" / "runtime.json"


def config_path():
    for kind in ("onnx", "rife"):
        (USER_MODELS / kind).mkdir(parents=True, exist_ok=True)
    if not UNIFIED_CONFIG.exists():
        template = json.loads(UNIFIED_TEMPLATE.read_text(encoding="utf-8-sig"))
        template["models"] = {kind: {} for kind in template["models"]}
        atomic_text(UNIFIED_CONFIG, json.dumps(template, ensure_ascii=False, indent=2) + "\n", overwrite=False)
    return UNIFIED_CONFIG


def read_settings():
    settings = dict(DEFAULTS)
    if SETTINGS_FILE.is_file():
        try:
            saved = json.loads(SETTINGS_FILE.read_text(encoding="utf-8-sig"))
            if isinstance(saved, dict):
                settings.update(saved)
                for key, default in DEFAULTS.items():
                    if type(settings[key]) is not type(default):
                        settings[key] = default
        except (OSError, ValueError, TypeError):
            pass
    if settings["vfg_parallel"] not in VFG_PARALLEL_MODES:
        settings["vfg_parallel"] = DEFAULTS["vfg_parallel"]
    choice = settings["interpolation"]
    if choice.get("node") != "vfg" or not isinstance(choice.get("mode"), str) or choice["mode"] not in VFG_MODE_LABELS:
        settings["interpolation"] = DEFAULTS["interpolation"].copy()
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
