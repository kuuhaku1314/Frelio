"""Generate a playback plan for the script loaded by a standalone mpv."""

from dataclasses import asdict
import json
import math
import re
import time

from animejanai import render_slots, stage_backends
from engine import DATA, INFERENCE, atomic_text, filter_option, native_model_dirs
from policy import Policy, Source, Stage
from potplayer.config import config_path, read_settings


MPV_DATA = DATA / "mpv-direct"
SESSION_ID = re.compile(r"[0-9]{1,12}-[0-9]{1,16}-[0-9]{1,12}")


def write_plan(token, width, height, fps, refresh):
    if not SESSION_ID.fullmatch(token):
        raise ValueError("无效的 mpv 会话标识")
    session = MPV_DATA / token
    session.mkdir(parents=True, exist_ok=True)

    try:
        width, height = int(width), int(height)
        fps, refresh = float(fps), float(refresh)
        if width <= 0 or height <= 0 or not all(map(math.isfinite, (fps, refresh))) or fps < 0 or refresh <= 0:
            raise ValueError("无法读取 mpv 的画面参数")
        source = Source(width, height, fps, refresh, "")
        plan = Policy(config_path()).resolve(source, "auto", read_settings())
        result = {"profile": plan.profile, "reason": plan.reason or "原画直通",
                  "stages": [asdict(stage) for stage in plan.stages]}
        if plan.stages:
            for dll in ("aji.dll", "nvinfer_11.dll"):
                if not (INFERENCE / dll).is_file():
                    raise FileNotFoundError(f"缺少推理运行库 · {dll}")
            models, rife = native_model_dirs(session, plan.stages)
            config = session / "animejanai.conf"
            stats = session / "native-stats.txt"
            atomic_text(config, render_slots({1: ("Frelio mpv", plan)}))
            result["filter"] = filter_option(config, stats, models=models, rife=rife)
            result["stats"] = str(stats)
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
            plan = json.loads((session / "plan.json").read_text(encoding="utf-8"))
            stages = [Stage(**stage) for stage in plan.get("stages", [])]
        except (OSError, ValueError, TypeError, AttributeError):
            continue

        stats = ""
        if stages:
            try:
                stats = (session / "native-stats.txt").read_text(encoding="utf-8", errors="replace")
            except OSError:
                pass
        states = stage_backends(stages, stats)
        error = raw.get("error") or plan.get("error") or ""
        if error or {"unavailable", "inactive"}.intersection(states):
            backend, tone = "原生 CUDA 不可用", "amber"
        elif states and all(state == "cuda-native" for state in states):
            backend, tone = "CUDA 原生", "accent"
        elif stages:
            backend, tone = "正在确认处理方式", "amber"
        else:
            backend, tone = "原画直通", "muted"
        source = raw.get("input", {})
        output = {}
        if not stages:
            output = source
        elif stats and not error:
            # mpv's sampled FPS and renderer dimensions can still refer to the
            # previous filter after a switch. Use the active chain's output.
            output = dict(source)
            sizes = re.findall(r"New Video Resolution:\s*(\d+)x(\d+)", stats)
            rates = re.findall(r"New Video FPS:\s*([0-9.]+)", stats)
            if sizes:
                output["width"], output["height"] = map(int, sizes[-1])
            if rates:
                output["fps"] = float(rates[-1])
        latest = {
            "available": True, "running": True, "updated_at": updated,
            "profile": plan.get("profile", "original"), "rule": plan.get("reason", "原画直通"),
            "input": source, "output": output,
            "refresh": raw.get("refresh", 0), "stages": [{"display_title": stage.label} for stage in stages],
            "pass_through": not stages, "backend_summary": backend, "backend_tone": tone,
            "error": error, "native_stats": stats, "raw_status": raw,
        }
        latest_time = updated
    return latest
