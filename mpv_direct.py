"""Generate a playback plan for the script loaded by a standalone mpv."""

from dataclasses import asdict, replace
import ctypes
import json
import math
import re
import shutil
import sys
import time

from animejanai import native_groups, render_slots, stage_backends
from engine import DATA, atomic_text, backend_issue, filter_option, native_model_dirs
from policy import Policy, Source, Stage
from potplayer.config import config_path, read_settings


MPV_DATA = DATA / "mpv-direct"
SESSION_ID = re.compile(r"[0-9]{1,12}-[0-9]{1,16}-[0-9]{1,12}")


def _native_files(session, number):
    suffix = "" if number == 1 else f"-{number}"
    return session / f"animejanai{suffix}.conf", session / f"native-stats{suffix}.txt"


def _owner_exited(pid):
    if sys.platform != "win32" or not 0 < pid <= 0xffffffff:
        return False
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
    kernel.OpenProcess.restype = ctypes.c_void_p
    kernel.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    kernel.CloseHandle.argtypes = [ctypes.c_void_p]
    handle = kernel.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
    if not handle:
        return ctypes.get_last_error() == 87  # ERROR_INVALID_PARAMETER: no such process.
    try:
        return kernel.WaitForSingleObject(handle, 0) == 0
    finally:
        kernel.CloseHandle(handle)


def _reap_sessions(current):
    # Cancellation or an abrupt player exit can leave full ONNX copies on FAT/exFAT.
    # Never expire another player's session by age: it might still be paused.
    base = current.parent.resolve()
    exited = {int(current.name.split("-", 1)[0]): False}
    for path in base.iterdir():
        if path.name == current.name:
            continue
        session = SESSION_ID.fullmatch(path.name)
        status = re.fullmatch(r"([0-9]{1,12})\.json", path.name)
        if not (session or status):
            continue
        try:
            if path.resolve().parent != base or path.is_symlink() or path.is_junction():
                continue
            owner = int(path.name.split("-", 1)[0] if session else status[1])
            if owner not in exited:
                exited[owner] = _owner_exited(owner)
            if session and (exited[owner] or (path / "released").is_file()):
                shutil.rmtree(path)
            elif status and exited[owner]:
                path.unlink()
        except OSError:
            # Another planner or the OS may still hold a file. Retry on the next plan.
            continue


def write_plan(token, width, height, fps, refresh):
    if not SESSION_ID.fullmatch(token):
        raise ValueError("无效的 mpv 会话标识")
    session = MPV_DATA / token
    session.mkdir(parents=True, exist_ok=True)

    try:
        _reap_sessions(session)
        width, height = int(width), int(height)
        fps, refresh = float(fps), float(refresh)
        if width <= 0 or height <= 0 or not all(map(math.isfinite, (fps, refresh))) or fps < 0 or refresh <= 0:
            raise ValueError("无法读取 mpv 的画面参数")
        source = Source(width, height, fps, refresh)
        settings = read_settings()
        plan = Policy(config_path()).resolve(source, "auto", settings)
        result = {"profile": plan.profile, "reason": plan.reason or "原画直通", "stats_files": [],
                  "stages": [asdict(stage) for stage in plan.stages]}
        if plan.stages and (issue := backend_issue("animejanai")):
            result["error"] = issue
        elif plan.stages:
            models, rife = native_model_dirs(session, plan.stages)
            filters, labels, logs = [], [], []
            for number, group in enumerate(native_groups(plan.stages), 1):
                config, stats = _native_files(session, number)
                label = "frelio_aji" if number == 1 else f"frelio_aji_{number}"
                slot = {1: ("Frelio mpv", replace(plan, stages=group))}
                atomic_text(config, render_slots(slot, reuse_held_frames=settings["reuse_duplicates"]))
                filters.append(filter_option(config, stats, models=models, rife=rife, label=label))
                labels.append(label)
                logs.append(str(stats))
            scale = 2 ** sum(stage.kind == "upscale" for stage in plan.stages)
            result.update(filter=",".join(filters), labels=labels, stats_files=logs,
                          target={"width": width * scale, "height": height * scale, "fps": fps * float(plan.ratio)})
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as error:
        result = {"error": str(error)}

    atomic_text(session / "plan.json", json.dumps(result, ensure_ascii=False))


def read_snapshot():
    """Read playback metadata and confirm native kernels from the filter's own log."""
    latest = {}
    latest_time = time.time() - 3.5
    for path in MPV_DATA.glob("*.json"):
        try:
            updated = path.stat().st_mtime
            if updated <= latest_time:
                continue
            raw = json.loads(path.read_text(encoding="utf-8"))
            token = raw.get("token") or ""
            if not SESSION_ID.fullmatch(token) or token.split("-", 1)[0] != path.stem:
                continue
            session = MPV_DATA / token
            try:
                plan = json.loads((session / "plan.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                if not raw.get("error"):
                    continue
                plan = {}
            stages = [Stage(**stage) for stage in plan.get("stages", [])]
        except (OSError, ValueError, TypeError, AttributeError):
            continue

        logs, states = [], []
        for number, group in enumerate(native_groups(stages), 1):
            _, path_stats = _native_files(session, number)
            try:
                log = path_stats.read_text(encoding="utf-8", errors="replace")
            except OSError:
                log = ""
            states.extend(stage_backends(group, log))
            logs.append(log)
        stats = "\n\n".join(logs)
        device = re.search(r"(?m)^GPU:\s*(.+)$", stats)
        error = raw.get("error") or plan.get("error") or ""
        bypassed = raw.get("bypassed") is True
        confirmed = bool(states) and all(state == "cuda-native" for state in states)
        failed = bool(error or {"unavailable", "inactive"}.intersection(states))
        if bypassed:
            backend, tone, output_state = "原画直通", "amber", "ready"
        elif failed:
            backend, tone, output_state = "原生 CUDA 不可用", "amber", "unconfirmed"
        elif confirmed:
            backend, tone, output_state = "CUDA 原生", "accent", "ready"
        elif stages:
            backend, tone, output_state = "正在确认处理方式", "amber", "target"
        else:
            backend, tone, output_state = "原画直通", "muted", "ready"
        source = raw.get("input", {})
        output = {}
        if bypassed or not stages:
            output = source
        elif not failed and not confirmed and "target" in plan:
            output = plan["target"]
        elif not failed:
            # mpv's sampled FPS and renderer dimensions can still refer to the
            # previous filter after a switch. Use the active chain's output.
            output = dict(source)
            sizes = re.findall(r"New Video Resolution:\s*(\d+)x(\d+)", stats)
            rates = re.findall(r"New Video FPS:\s*([0-9.]+)", stats)
            if sizes:
                output["width"], output["height"] = map(int, sizes[-1])
            elif any(stage.kind == "upscale" for stage in stages):
                output.pop("width", None)
                output.pop("height", None)
            if rates:
                output["fps"] = float(rates[-1])
            elif any(stage.kind == "rife" for stage in stages):
                output.pop("fps", None)
        latest = {
            "available": True, "running": True, "updated_at": updated,
            "profile": plan.get("profile", "original"), "rule": plan.get("reason", "原画直通"),
            "input": source, "output": output,
            "output_state": output_state,
            "refresh": raw.get("refresh", 0), "stages": [] if bypassed else [{"display_title": stage.label} for stage in stages],
            "pass_through": bypassed or not stages, "backend_summary": backend, "backend_tone": tone,
            "gpu": device.group(1).strip() if device and confirmed and not bypassed else "",
            "error": error, "native_stats": stats, "raw_status": raw,
        }
        latest_time = updated
    return latest
