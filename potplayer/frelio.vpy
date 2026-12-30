"""VapourSynth entry point for the Frelio DirectShow filter."""

import json
import os
from pathlib import Path
import runpy
import time

here = Path(__file__).resolve().parent
api = runpy.run_path(str(here / "pipeline.py"))
source = globals().get("VpsFilterSource")
if source is None:
    raise RuntimeError("Open this script through the Frelio VapourSynth Filter")

from potplayer.display import current_display
from frelio.engine import atomic_text

refresh, device = current_display()
profile = os.environ.get("FRELIO_POTPLAYER_PROFILE") or None
probe = bool(globals().get("VpsFilterIsProbe"))
# Only offered by the AX when the adjacent D3D11 input negotiated Frelio's private ABI.
packed = globals().get("VpsFilterPackedDepth", 0) if os.getenv("FRELIO_PACKED", "5") == "5" else 0
abi_mismatch = packed and globals().get("VpsFilterSurfaceAbi") != api["SURFACE_ABI"]
if abi_mismatch:
    packed = 0
result, status = api["run"](source, refresh, profile=profile, probe=probe, packed=packed)
if abi_mismatch and status["stages"] and status["stages"][-1].get("gpu_delivery"):
    status["stages"][-1]["delivery_issue"] = api["ABI_MISMATCH_NOTE"]
VpsFilterPackedOutput = status["stages"][-1].get("terminal_depth", 0) if status["stages"] else 0
VpsFilterSourceRadius = status["source_radius"]
VpsFilterDisconnect = status.pop("disconnect")
if not probe or VpsFilterDisconnect:
    status.update(display=device, pid=os.getpid(), updated_at=time.time())
    for key, var in (("downstream", "VpsFilterDownstream"), ("subtype", "VpsFilterOutputSubtype"),
                     ("renderer", "VpsFilterRenderer"), ("renderer_clsid", "VpsFilterRendererClsid")):
        value = globals().get(var)
        if value:
            status[key] = value.decode("utf-8", errors="replace") if isinstance(value, bytes) else str(value)
    video_path = globals().get("VpsFilterSourcePath")
    if isinstance(video_path, bytes):
        video_path = video_path.decode("utf-8", errors="replace")
    if video_path:
        status["video"] = video_path
    log = api["STATE"] / "status.json"
    try:
        log.parent.mkdir(parents=True, exist_ok=True)
        atomic_text(log, json.dumps(status, ensure_ascii=False, indent=2))
    except OSError:
        # An unavailable status file should not interrupt playback.
        pass
if not VpsFilterDisconnect:
    result.set_output()
