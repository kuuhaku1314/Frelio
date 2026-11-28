"""Read authoritative VapourSynth filter telemetry for the PotPlayer branch."""

import json
from pathlib import Path
import re

from engine import DATA
from potplayer.setup import filter_status, is_potplayer_alive


STATE_DIR = DATA / "potplayer"
STATUS_FILE = STATE_DIR / "status.json"

def _native_log(stage):
    name = stage.get("log")
    if not isinstance(name, str) or not name or Path(name).name != name:
        return ""
    try:
        return (STATE_DIR / "logs" / name).read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return ""


def read_snapshot():
    """Return a structured status snapshot directly from Frelio's filter outputs."""
    ready, ready_note = filter_status()
    snapshot = {
        "available": False,
        "running": False,
        "filter_ready": ready,
        "filter_note": ready_note,
        "profile": "",
        "rule": "",
        "input": {},
        "output": {},
        "refresh": 0.0,
        "display": "",
        "pid": None,
        "video": "",
        "updated_at": 0.0,
        "pass_through": False,
        "stages": [],
        "backend_summary": "等待 PotPlayer 滤镜数据",
        "backend_tone": "muted",
        "native_confirmed": False,
        "gpu": "",
        "libaji_log": "",
        "raw_status": None,
        "error": "",
    }
    if not STATUS_FILE.is_file():
        return snapshot

    try:
        stat = STATUS_FILE.stat()
        raw = json.loads(STATUS_FILE.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, TypeError) as error:
        snapshot["error"] = f"无法读取滤镜状态：{error}"
        return snapshot

    pid = raw.get("pid")
    running = is_potplayer_alive(pid)
    profile = raw.get("profile") or ""
    stages = []
    native_stages = []
    logs = []
    warnings = []
    gpu = ""
    stage_titles = {
        "shader": "GLSL 着色器", "resize": "尺寸缩放", "crop": "画面裁剪", "vs": "VapourSynth",
    }

    for stage in raw.get("stages") or ():
        entry = dict(stage)
        kind = entry.get("node")
        if kind == "libaji":
            models = entry.get("models") or []
            labels = [item["label"] for item in models]
            if models and models[0]["kind"] == "rife":
                labels[0] += f"（{entry.get('factor', 1):.3g}×）"
            entry["display_title"] = " + ".join(labels) or "AnimeJaNai"
            log = _native_log(entry)
            if log:
                logs.append(log)
            device = re.search(r"(?m)^GPU:\s*(.+)$", log)
            if device:
                gpu = device.group(1).strip()
            failure = entry.get("error") or (log if log.startswith("Native CUDA failed: ") else "")
            kernels = set(re.findall(r"Native kernels:\s*([^\s(]+)\s*\(", log))
            expected = {item["kernel"] for item in models}
            if failure:
                entry["state"] = "unavailable"
                warnings.append(failure)
            elif expected and expected <= kernels:
                entry["state"] = "cuda-native"
            else:
                entry["state"] = "pending"
            native_stages.append(entry["state"])
        else:
            entry["display_title"] = stage_titles.get(kind, kind or "自定义节点")
        stages.append(entry)

    confirmed = bool(native_stages) and all(state == "cuda-native" for state in native_stages)
    pass_through = bool(raw.get("pass_through"))
    if warnings:
        summary, tone = "原生 CUDA 不可用", "amber"
    elif confirmed:
        summary, tone = "CUDA 原生", "accent"
    elif native_stages:
        summary, tone = "正在确认处理方式", "amber"
    elif stages and not pass_through:
        names = dict.fromkeys(stage.get("backend") for stage in stages if stage.get("backend"))
        summary, tone = " + ".join(names) or "视频处理", "cyan"
    else:
        summary, tone = "原画直通", "muted"

    snapshot.update({
        "available": True,
        "running": running,
        "profile": profile,
        "rule": raw.get("reason") or "自动匹配",
        "input": raw.get("input") or {},
        "output": raw.get("output") or {},
        "refresh": float(raw.get("refresh") or 0.0),
        "display": raw.get("display") or "",
        "pid": pid,
        "video": raw.get("video") or "",
        "updated_at": float(raw.get("updated_at") or stat.st_mtime),
        "pass_through": pass_through,
        "stages": stages,
        "backend_summary": summary,
        "backend_tone": tone,
        "native_confirmed": confirmed,
        "gpu": gpu,
        "libaji_log": "\n\n".join(logs),
        "raw_status": raw,
        "error": warnings[0] if warnings else "",
    })
    return snapshot
