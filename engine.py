"""Shared runtime paths and AnimeJaNai filter configuration."""

import os
from pathlib import Path
import shutil
import sys
import uuid


ROOT = Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve().parent
ASSETS = Path(getattr(sys, "_MEIPASS", ROOT))
RUNTIME = ROOT / "runtime"
DATA = ROOT / "data"
INFERENCE = RUNTIME / "animejanai" / "inference"
MODELS = RUNTIME / "animejanai" / "onnx"
RIFE = RUNTIME / "animejanai" / "rife"


def atomic_text(path, content):
    temp = path.with_name(f"{path.name}.{uuid.uuid4().hex}.new")
    try:
        temp.write_text(content, encoding="utf-8")
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def filter_option(config, stats, *, models, rife):
    options = {
        "lib": INFERENCE / "aji.dll", "conf": config, "stats": stats,
        "model-dir": models, "rife-model-dir": rife, "stream-mode": "required", "slot": 1,
    }
    # mpv's length-quoted syntax preserves the colon in absolute drive paths.
    filter_string = "@frelio_aji:animejanai"
    for key, value in options.items():
        value = str(value)
        filter_string += f":{key}=%{len(value.encode('utf-8'))}%{value}"
    return filter_string


def native_model_dirs(session, stages=()):
    # stream-mode=required prohibits builds but can still load cached engines.
    # The per-session directories expose ONNX inputs only.
    models, rife = session / "onnx", session / "rife"
    for directory in (models, rife):
        directory.mkdir(exist_ok=True)
    for stage in stages:
        source, target = (RIFE, rife) if stage.kind == "rife" else (MODELS, models)
        dest = target / stage.model
        if not dest.exists():
            try:
                os.link(source / stage.model, dest)
            except OSError:
                temp = dest.with_suffix(".tmp")
                try:
                    shutil.copyfile(source / stage.model, temp)
                    temp.replace(dest)
                finally:
                    temp.unlink(missing_ok=True)
    return models, rife
