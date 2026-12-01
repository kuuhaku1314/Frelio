"""VapourSynth entry point for the Frelio DirectShow filter."""

import json
import os
from pathlib import Path
import runpy
import time
import uuid

here = Path(__file__).resolve().parent
api = runpy.run_path(str(here / "pipeline.py"))
source = globals().get("VpsFilterSource")
if source is None:
    raise RuntimeError("Open this script through the Frelio VapourSynth Filter")

from potplayer.display import current_display

refresh, device = current_display()
profile = os.environ.get("FRELIO_POTPLAYER_PROFILE") or None
probe = bool(globals().get("VpsFilterIsProbe"))
result, status = api["run"](source, refresh, profile=profile, probe=probe)
VpsFilterSourceRadius = status["source_radius"]
VpsFilterDisconnect = status["pass_through"] and all(
    stage.get("preflight_blocked") for stage in status["stages"]
)
if not probe or VpsFilterDisconnect:
    status.update(display=device, pid=os.getpid(), updated_at=time.time())
    video_path = globals().get("VpsFilterSourcePath")
    if isinstance(video_path, bytes):
        video_path = video_path.decode("utf-8", errors="replace")
    if video_path:
        status["video"] = video_path
    log = api["STATE"] / "status.json"
    log.parent.mkdir(parents=True, exist_ok=True)
    temp = log.with_name(f"status-{uuid.uuid4().hex}.tmp")
    temp.write_text(json.dumps(status, ensure_ascii=False, indent=2), encoding="utf-8")
    temp.replace(log)
if not VpsFilterDisconnect:
    result.set_output()
