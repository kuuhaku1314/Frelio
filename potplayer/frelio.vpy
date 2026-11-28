"""Entry point for DirectShow VapourSynth Filter or PotPlayer's script input."""

import json
import os
from pathlib import Path
import runpy
import time
import uuid

here = Path(__file__).resolve().parent
api = runpy.run_path(str(here / "pipeline.py"))
source = globals().get("VpsFilterSource")
external = source is not None
if source is None:
    source = globals().get("video_in")
if source is None:
    raise RuntimeError("Open this script from PotPlayer or the DirectShow VapourSynth Filter")

from potplayer.display import current_display

refresh = globals().get("display_fps")
device = ""
if not refresh:
    refresh, device = current_display() if external else (60.0, "")
profile = os.environ.get("FRELIO_POTPLAYER_PROFILE") or None
result, status = api["run"](source, refresh, profile=profile, display=device)
status.update(display=device, pid=os.getpid(), updated_at=time.time())
video_path = globals().get("VpsFilterSourcePath") or os.environ.get("FRELIO_POTPLAYER_VIDEO")
if isinstance(video_path, bytes):
    video_path = video_path.decode("utf-8", errors="replace")
if video_path:
    status["video"] = video_path
log = api["STATE"] / "status.json"
log.parent.mkdir(parents=True, exist_ok=True)
temp = log.with_name(f"status-{uuid.uuid4().hex}.tmp")
temp.write_text(json.dumps(status, ensure_ascii=False, indent=2), encoding="utf-8")
temp.replace(log)
VpsFilterDisconnect = external and status["pass_through"] and not status["stages"]
if not VpsFilterDisconnect:
    result.set_output()
