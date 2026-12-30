"""Generate a playback plan for the script loaded by a standalone mpv."""

from dataclasses import asdict, replace
from itertools import groupby
import ctypes
import json
import math
import re
import shutil
import sys
import time

from frelio.animejanai import native_groups, render_slots, stage_backends
from frelio.engine import DATA, atomic_text, backend_issue, filter_option, native_model_dirs
from frelio.policy import Policy, Source, Stage
from frelio.config import config_path, read_settings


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


def pixel_bit_depth(name):
    """Component depth of the decoded pixel format, including NVDEC surface formats."""
    if not isinstance(name, str):
        return None
    fmt = re.sub(r"(?:le|be)$", "", name)
    if fmt in {"nv12", "nv21", "nv16", "nv24", "nv42", "yuyv422", "uyvy422",
               "rgb24", "bgr24", "rgba", "bgra", "argb", "abgr", "rgb0", "bgr0", "0rgb", "0bgr"}:
        return 8
    if fmt in {"x2rgb10", "x2bgr10", "rgb10a2", "v210", "y210", "y410"}:
        return 10
    planar = re.fullmatch(r"(?:yuv[aj]?\d{3}p|gbra?p|gr[ae]y)(8|9|10|12|14|16)?", fmt)
    if planar:
        return int(planar[1] or 8)
    semiplanar = re.fullmatch(r"p[024](10|12|16)", fmt)
    return int(semiplanar[1]) if semiplanar else None


def playback_groups(stages):
    for conversion, run in groupby(stages, key=lambda s: s.kind == "depth8"):
        group = tuple(run)
        if conversion:
            yield group
        else:
            yield from native_groups(group)


def depth8_filter(pixel_format, hardware):
    fmt = re.sub(r"(?:le|be)$", "", pixel_format)
    if hardware:
        if hardware == "cuda" and fmt in {"p010", "yuv420p10"}:
            return "scale_cuda=format=nv12", "FFmpeg / CUDA"
        raise ValueError(f"mpv 的 10-bit 转 8-bit 不支持 {hardware}[{fmt}]。NVDEC 的 P010 输入可在显存内转换")
    packed = {"p010": "yuv420p", "p210": "yuv422p", "p410": "yuv444p", "v210": "yuv422p", "y210": "yuv422p"}
    planar = re.fullmatch(r"(yuva?\d{3}p|gbra?p|gray)10", fmt)
    target = planar[1] if planar else packed.get(fmt)
    if not target:
        raise ValueError(f"mpv 的 10-bit 转 8-bit 不支持 {fmt} 输入")
    return f"zscale=dither=ordered,format=pix_fmts={target}", "FFmpeg / zimg"


def write_plan(token, width, height, fps, refresh, pixel_format="", hardware=""):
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
        source = Source(width, height, fps, refresh, pixel_bit_depth(pixel_format))
        settings = read_settings()
        plan = Policy(config_path()).resolve(source, "auto", settings)
        result = {"profile": plan.profile, "reason": plan.reason or "原画直通", "stats_files": [],
                  "stages": [asdict(stage) for stage in plan.stages]}
        model_stages = [s for s in plan.stages if s.kind != "depth8"]
        converts = len(model_stages) != len(plan.stages)
        # AnimeJaNai otherwise expands 4:2:0 to 16-bit 4:4:4. Preserve P010 before
        # the requested conversion and NV12 after it, including between native slots.
        keep_420 = converts and bool(re.fullmatch(r"(?:p010|yuv420p10)(?:le|be)?", pixel_format))
        if model_stages and (issue := backend_issue("animejanai")):
            result["error"] = issue
        elif plan.stages:
            if model_stages:
                models, rife = native_model_dirs(session, model_stages)
            filters, labels, logs = [], [], []
            for number, group in enumerate(playback_groups(plan.stages), 1):
                if group[0].kind == "depth8":
                    graph, result["depth_backend"] = depth8_filter(pixel_format, hardware)
                    labels.append("frelio_depth8")
                    filters.append(f"@frelio_depth8:lavfi=[{graph}]")
                    continue
                config, stats = _native_files(session, number)
                label = "frelio_aji" if number == 1 else f"frelio_aji_{number}"
                slot = {1: ("Frelio mpv", replace(plan, stages=group))}
                atomic_text(config, render_slots(slot, reuse_held_frames=settings["reuse_duplicates"]))
                filters.append(filter_option(config, stats, models=models, rife=rife, label=label, keep_420=keep_420))
                labels.append(label)
                logs.append(str(stats))
            scale = 2 ** sum(stage.kind == "upscale" for stage in plan.stages)
            target = {"width": width * scale, "height": height * scale, "fps": fps * float(plan.ratio)}
            if keep_420 or plan.stages[-1].kind == "depth8":
                target["bit_depth"] = 8
            result.update(filter=",".join(filters), labels=labels, stats_files=logs, target=target)
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as error:
        result = {"error": str(error)}

    atomic_text(session / "plan.json", json.dumps(result, ensure_ascii=False))


def _video_info(info):
    if not isinstance(info, dict):
        raise ValueError("缺少 mpv 视频参数")
    for field in ("width", "height", "fps", "bit_depth"):
        value = info.get(field, 0)
        if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
            raise ValueError(f"无效的 mpv 视频参数 {field}")
    return dict(info)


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
            source = _video_info(raw.get("input", {}))
            refresh = raw.get("refresh", 0)
            if type(refresh) not in (int, float) or not math.isfinite(refresh):
                continue
            session = MPV_DATA / token
            try:
                plan = json.loads((session / "plan.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                if not raw.get("error"):
                    continue
                plan = {}
            stages = [Stage(**stage) for stage in plan.get("stages", [])]
            if not all(isinstance(value, str) for stage in stages for value in (stage.kind, stage.model, stage.label)):
                continue
            target = _video_info(plan.get("target", {}))
        except (OSError, ValueError, TypeError, AttributeError, OverflowError):
            continue

        logs, states = [], []
        for number, group in enumerate(playback_groups(stages), 1):
            if group[0].kind == "depth8":
                continue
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
        converter = plan.get("depth_backend")
        output_depth = pixel_bit_depth(raw.get("output_format"))
        confirmed = bool(states or converter) and all(state == "cuda-native" for state in states)
        if converter and target.get("bit_depth") == 8:
            confirmed = confirmed and output_depth == 8
        failed = bool(error or {"unavailable", "inactive"}.intersection(states))
        if bypassed:
            backend, tone, output_state = "原画直通", "amber", "ready"
        elif failed:
            backend, tone, output_state = "原生 CUDA 不可用", "amber", "unconfirmed"
        elif confirmed:
            backend, tone, output_state = "CUDA 原生" if states else converter, "accent", "ready"
        elif stages:
            backend, tone, output_state = "正在确认处理方式", "amber", "target"
        else:
            backend, tone, output_state = "原画直通", "muted", "ready"
        if depth := pixel_bit_depth(source.get("format")):
            source["bit_depth"] = depth
        output = {}
        if bypassed or not stages:
            output = source
        elif not failed and not confirmed:
            output = target
        elif not failed:
            # mpv's sampled FPS and renderer dimensions can still refer to the
            # previous filter after a switch. Use the active chain's output.
            output = dict(source)
            if output_depth:
                output.update(bit_depth=output_depth, format=raw["output_format"])
            sizes = re.findall(r"New Video Resolution:\s*(\d{1,8})x(\d{1,8})\b", stats)
            rates = re.findall(r"New Video FPS:\s*(\d{1,6}(?:\.\d+)?)(?![\d.])", stats)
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
            "refresh": refresh, "stages": [] if bypassed else [{"display_title": stage.label} for stage in stages],
            "pass_through": bypassed or not stages, "backend_summary": backend, "backend_tone": tone,
            "gpu": device.group(1).strip() if device and confirmed and not bypassed else "",
            "error": error, "native_stats": stats, "raw_status": raw,
        }
        latest_time = updated
    return latest
