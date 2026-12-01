"""Read authoritative VapourSynth filter telemetry for the PotPlayer branch."""

import json
import math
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
    try:
        stat = STATUS_FILE.stat()
        raw = json.loads(STATUS_FILE.read_text(encoding="utf-8-sig"))
        snapshot.update(_playback_status(raw, stat.st_mtime))
    except FileNotFoundError:
        pass
    except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError) as error:
        snapshot["error"] = f"无法读取滤镜状态：{error}"
    return snapshot


def _playback_status(raw, modified):
    if not isinstance(raw, dict) or not isinstance(raw.get("profile"), str) or not isinstance(raw.get("stages"), list):
        raise ValueError("状态文件缺少流程或节点列表")
    for stream in ("input", "output"):
        info = raw[stream]
        for field in ("width", "height", "fps"):
            value = info[field]
            if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
                raise ValueError(f"{stream}.{field} 需要有效的数值")
    refresh = float(raw.get("refresh") or 0.0)
    updated = float(raw.get("updated_at") or modified)
    if not math.isfinite(refresh) or not math.isfinite(updated):
        raise ValueError("状态文件的刷新率或更新时间无效")
    pid = raw.get("pid")
    running = is_potplayer_alive(pid)
    profile = raw.get("profile") or ""
    stages = []
    native_stages = []
    logs = []
    warnings = []
    runtime_failed = False
    vfg_mode = ""
    gpu = ""
    stage_titles = {
        "shader": "GLSL 着色器", "resize": "尺寸缩放", "crop": "画面裁剪", "vs": "VapourSynth",
    }

    for stage in raw.get("stages") or ():
        entry = dict(stage)
        kind = entry.get("node")
        if not isinstance(kind, str):
            raise ValueError("状态文件中的节点缺少类型")
        if kind == "libaji":
            models = entry.get("models") or []
            labels = [item["label"] for item in models]
            if models and models[0]["kind"] in {"rife", "vfg"}:
                labels[0] += f"（{entry.get('factor', 1):.3g}×）"
            entry["display_title"] = " → ".join(labels) or "AnimeJaNai"
            log = _native_log(entry)
            if log:
                logs.append(log)
            device = re.search(r"(?m)^GPU:\s*(.+)$", log)
            if device:
                gpu = device.group(1).strip()
            runtime_error = log if log.startswith("Native CUDA failed: ") else ""
            issue = entry.get("error")
            kernels = set(re.findall(r"Native kernels:\s*([^\s(]+)\s*\(", log))
            expected = {item["kernel"] for item in models}
            if "nvidia_vfg" in kernels:
                confirmed_mode = re.search(r"Native kernels: nvidia_vfg \(NVIDIA VFX SDK, (Low|Medium|High),", log)
                if confirmed_mode:
                    vfg_mode = confirmed_mode[1]
                    entry["active_vfg_mode"] = vfg_mode.lower()
            if issue or runtime_error:
                entry["state"] = "unavailable"
                entry["display_title"] += " · 未启用" if issue else " · 失败"
                runtime_failed |= bool(runtime_error and not issue)
                warnings.append(issue or ("所选模型未启用原生内核，详见诊断"
                                          if "AJN_ENGINE_MISSING" in runtime_error
                                          else "增强处理失败，详见诊断"))
            elif expected and expected <= kernels:
                entry["state"] = "cuda-native"
            else:
                entry["state"] = "pending"
            if not issue:
                native_stages.append(entry["state"])
        else:
            entry["display_title"] = stage_titles.get(kind, kind or "自定义节点")
            if issue := entry.get("error"):
                warnings.append(f"{entry['display_title']}：{issue}")
                entry["display_title"] += " · 未启用"
                entry["state"] = "unavailable"
        stages.append(entry)

    confirmed = bool(native_stages) and all(state == "cuda-native" for state in native_stages)
    pass_through = bool(raw.get("pass_through"))
    if warnings:
        if runtime_failed:
            summary, tone = "增强处理失败", "amber"
        else:
            summary, tone = ("原画直通" if pass_through else "部分节点未启用"), "amber"
    elif confirmed:
        summary, tone = f"NVIDIA VFG {vfg_mode} · CUDA" if vfg_mode else "CUDA 原生", "accent"
    elif native_stages:
        summary, tone = "正在确认处理方式", "amber"
    elif stages and not pass_through:
        names = dict.fromkeys(stage.get("backend") for stage in stages if stage.get("backend"))
        summary, tone = " + ".join(names) or "视频处理", "cyan"
    else:
        summary, tone = "原画直通", "muted"

    return {
        "available": True,
        "running": running,
        "profile": profile,
        "rule": raw.get("reason") or "自动匹配",
        "input": raw.get("input") or {},
        "output": raw.get("output") or {},
        "output_state": "unconfirmed" if runtime_failed else "target" if "pending" in native_stages else "ready",
        "refresh": refresh,
        "display": raw.get("display") or "",
        "pid": pid,
        "video": raw.get("video") or "",
        "updated_at": updated,
        "pass_through": pass_through,
        "stages": stages,
        "backend_summary": summary,
        "backend_tone": tone,
        "native_confirmed": confirmed,
        "gpu": gpu,
        "libaji_log": "\n\n".join(logs),
        "raw_status": raw,
        "error": warnings[0] if warnings else "",
    }
