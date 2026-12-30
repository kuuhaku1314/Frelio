"""Read authoritative VapourSynth filter telemetry for the PotPlayer branch."""

from collections import Counter
import json
import math
from pathlib import Path
import re

from frelio.animejanai import native_kernels
from frelio.engine import DATA
from frelio.policy import VSR_NODE_LABELS, VSR_SOURCE_LABELS
from potplayer.setup import RENDERER_CLSID, filter_status, is_potplayer_alive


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


def _renderer_info(raw, stages):
    clsid = str(raw.get("renderer_clsid") or "").strip().upper()
    name = str(raw.get("renderer") or "").strip()
    if name.lower() == "unknown":
        name = ""
    fvr = clsid == RENDERER_CLSID
    if fvr:
        name = "Frelio Video Renderer"
    elif name.lower() == "frelio video renderer":
        name = ""
    last = stages[-1] if stages else {}
    delivery = last.get("delivery", "cpu")
    if last.get("terminal_depth") and "delivery" not in last:
        delivery = "pending"
    return {"renderer_name": name, "fvr_active": fvr, "delivery": delivery}


def _delivery_note(raw, stages):
    if stages and stages[-1].get("delivery_issue"):
        return stages[-1]["delivery_issue"]
    if stages and stages[-1].get("terminal_depth") and stages[-1].get("delivery") == "cpu":
        return "已协商直连，当前使用 CPU 回传。请检查可用显存和渲染队列。"
    if not stages or not stages[-1].get("gpu_delivery") or stages[-1].get("terminal_depth"):
        return ""
    downstream = str(raw.get("downstream") or "")
    subtype = raw.get("subtype") or "unknown"
    if "directvobsub" in downstream.lower():
        return f"{downstream} 位于视频链路中，GPU 直连未启用。可改用播放器内置字幕，使用 PGS 图形字幕时请先确认显示正常。"
    if "frelio video renderer" in downstream.lower():
        if subtype not in ("NV12", "P010", "unknown"):
            return f"普通交付 · 下游协商格式为 {subtype}。GPU 直连支持 NV12 和 P010。"
        return "普通交付 · 未协商到 GPU 直连。请检查 D3D11 设置，并确认滤镜与渲染器来自同一版本。"
    return ""


def _native_failure(log):
    if "failed to initialize CUDA runtime (error 35)" in log or "driver version is insufficient" in log.lower():
        return "NVIDIA 驱动版本过低，请更新驱动"
    if "failed to load (error 126)" in log or re.search(r"Loading .+\.dll failed: 126\b", log):
        return "运行库或其依赖缺失，请检查隔离记录并完整解压发行包"
    if "failed to load (error 193)" in log or re.search(r"Loading .+\.dll failed: 193\b", log):
        return "运行库或其依赖已损坏或位数不符，请重新解压 x64 发行包"
    if "the native kernels can't run this model" in log or "Native CUDA kernel unavailable" in log:
        return "所选模型未启用原生内核，详见诊断"
    if "Initializing libaji:" in log:
        return "AnimeJaNai 初始化失败，详见诊断"
    return "增强处理失败，详见诊断"


def _rifecpp_state(log):
    """Status is updated once per second. left_out covers the last two seconds."""
    if not log:
        return "pending", "正在准备", "", ""
    try:
        live = json.loads(log)
        if live["new_frames"] is False:
            return "unavailable", "失败", "", str(live.get("error") or "未生成新帧")
        ms, skipped = live["mean_ms"], live.get("left_out", 0)
        if (live["new_frames"] is not True or type(ms) not in (int, float) or not math.isfinite(ms) or ms < 0
                or type(skipped) is not int or skipped < 0 or type(live.get("processor", False)) is not bool
                or not all(isinstance(live[key], str) and live[key].strip() for key in ("device", "level"))):
            raise ValueError
        state = "cpu" if live.get("processor") else "vulkan"
        note = f"{live['level']} · {ms:.1f} ms"
        if state == "cpu":
            note += " · 已回退 CPU"
        if skipped:
            note += f" · 近 2 秒跳过 {skipped} 张补帧"
            state += "-limited"
        return state, note, live["device"], ""
    except (ValueError, TypeError, KeyError, OverflowError):
        return "pending", "等待有效状态", "", ""


def _vsr_state(entry, log):
    kind = entry["node"]
    quality = entry["quality"].title()
    if kind == "vsr" and entry.get("source") == "high_bitrate":
        quality = f"High Bitrate {quality}"
    elif kind == "vsr" and entry.get("source") == "streaming":
        quality = f"Streaming {quality}"
    elif kind == "vsr_denoise":
        quality = f"Denoise {quality}"
    elif kind == "vsr_deblur":
        quality = f"Deblur {quality}"
    size = f"{entry['output']['width']}x{entry['output']['height']}"
    lines = log.splitlines()
    fallback = f"Fallback output: {size}" in lines
    failed = re.search(r"(?m)^Native CUDA failed: (.+)$", log)
    if failed:
        return ("fallback" if fallback else "unavailable"), failed[1].strip()
    kernel = re.search(r"(?m)^Native kernels: nvidia_vsr \(NVIDIA VFX SDK, ([^,()\n]+), (RGBA8|RGB10A2)\)$", log)
    mode_matches = "sdk_mode" not in entry or f"VSR mode: {entry['sdk_mode']}" in lines
    if kernel and kernel[1] == quality and mode_matches and f"New Video Resolution: {size}" in lines:
        return "cuda-native", ""
    return ("warming" if fallback else "pending"), ""


class VulkanSession:
    """Keep the latest valid status for diagnostics, scoped to one playback graph."""

    def __init__(self):
        self.key = self.last = None

    def observe(self, snapshot):
        stage = next((s for s in snapshot["stages"] if s.get("node") == "rifecpp" and s.get("log")), None)
        name = stage["log"] if stage else None
        key = (snapshot["pid"], name)
        if key != self.key:
            self.key, self.last = key, None
        if not stage or not isinstance(name, str) or Path(name).name != name:
            return
        if snapshot.get("rifecpp_log") and stage.get("state") != "pending":
            self.last = snapshot["rifecpp_log"]
        elif self.last and not snapshot.get("rifecpp_log") and not (STATE_DIR / "logs" / name).exists():
            # rife.cpp removes the file when its graph is destroyed. PotPlayer can stay open.
            snapshot.update(running=False, backend_summary="上次播放已结束", backend_tone="muted",
                            rifecpp_log=self.last, rifecpp_ended=True)
            stage.update(state="ended", display_title="RIFE Vulkan · 已结束")


def read_snapshot(vulkan_session=None):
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
        if vulkan_session is not None:
            vulkan_session.observe(snapshot)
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
    warnings = [raw["error"]] if raw.get("error") else []
    runtime_failed = False
    active_backends = []
    vsr_preparing = ""
    vsr_fallback = ""
    vk_state = vk_log = vk_device = ""
    gpu = ""
    stage_titles = {
        "depth8": "10-bit 转 8-bit",
        "shader": "GLSL 着色器", "resize": "尺寸缩放", "crop": "画面裁剪", "vs": "VapourSynth",
        "rifecpp": "RIFE Vulkan",
    }

    for stage in raw.get("stages") or ():
        entry = dict(stage)
        kind = entry.get("node")
        if not isinstance(kind, str):
            raise ValueError("状态文件中的节点缺少类型")
        if kind == "libaji" or kind in VSR_NODE_LABELS:
            log = _native_log(entry)
            if log:
                logs.append(log)
            device = re.search(r"(?m)^GPU:\s*(.+)$", log)
            if device:
                gpu = device.group(1).strip()
        if kind in VSR_NODE_LABELS:
            if kind == "vsr":
                name = "NVIDIA VSR"
                family = entry.get("source", "standard")
                if family != "standard":
                    name += f" {VSR_SOURCE_LABELS[family]}"
                scale, fallback = "2×", "常规缩放"
            else:
                name = VSR_NODE_LABELS[kind]
                scale, fallback = "1×", "输入直通"
            title = f"{name} {entry['quality'].title()}"
            entry["display_title"] = f"{title} {scale}"
            if issue := entry.get("error"):
                entry.update(state="unavailable", display_title=f"{title} · 未启用")
                warnings.append(f"{title}：{issue}")
            else:
                state, error = _vsr_state(entry, log)
                entry["state"] = state
                native_stages.append(state)
                if state == "cuda-native":
                    active_backends.append(title)
                elif state in {"warming", "pending"}:
                    if not vsr_preparing:
                        vsr_preparing = f"{title} 正在准备"
                        if state == "warming":
                            vsr_preparing += f" · 临时{fallback}"
                else:
                    runtime_failed |= state == "unavailable"
                    warnings.append(f"{title}：{error}")
                if state in {"warming", "fallback"}:
                    entry["display_title"] += f" · {fallback}"
                if state == "fallback" and not vsr_fallback:
                    vsr_fallback = f"{title} 不可用 · {fallback}"
        elif kind == "libaji":
            models = entry.get("models") or []
            labels = [item["label"] for item in models]
            if models and models[0]["kind"] in {"rife", "vfg"}:
                labels[0] += f"（{entry.get('factor', 1):.3g}×）"
            entry["display_title"] = " → ".join(labels) or "AnimeJaNai"
            if entry.get("terminal_depth") in (8, 10):
                # Producer allocations alone cannot confirm Direct3D consumption.
                delivery = re.search(r"(?m)^GPU terminal (\d+) CPU fallback (\d+).*", log)
                reader = re.search(r"(?m)^Renderer input GPU (\d+) CPU (\d+)", log)
                gpu_used = bool(reader and int(reader[1]))
                cpu_used = bool((delivery and int(delivery[2])) or (reader and int(reader[2])))
                if gpu_used:
                    entry["delivery"] = "mixed" if cpu_used else "gpu"
                    if delivery and re.search(r"\bpulse [1-9]\d*\b", delivery[0]):
                        entry["display_title"] += " · 渲染反馈"
                elif cpu_used:
                    entry["delivery"] = "cpu"
            if "native layout 3" in log and "rife" in entry:
                entry["display_title"] += " · 优化内核"
            runtime_error = log if log.startswith("Native CUDA failed: ") else ""
            issue = entry.get("error")
            # A custom model name can include spaces or parentheses. Each use
            # of a model in a slot needs its own kernel record.
            expected = Counter(item["kernel"] for item in models)
            missing = expected - native_kernels(log)
            if "nvidia_vfg" in expected and "nvidia_vfg" not in missing:
                confirmed_mode = re.search(r"Native kernels: nvidia_vfg \(NVIDIA VFX SDK, (Low|Medium|High),", log)
                if confirmed_mode:
                    active_backends.append(f"NVIDIA VFG {confirmed_mode[1]}")
                    entry["active_vfg_mode"] = confirmed_mode[1].lower()
                    workers = re.search(r"(?m)^VFG workers ([12]) predicted \d+ used \d+ secondary (\d+)", log)
                    if workers:
                        if workers[1] == "2" and int(workers[2]) > 0:
                            entry["display_title"] += " · 双实例"
                        elif workers[1] == "1":
                            entry["display_title"] += " · 单实例"
                            if "\nSingle VFG: insufficient free memory" in log:
                                entry["display_title"] += "（显存余量不足）"
                            elif "\nSingle VFG: memory budget unavailable" in log:
                                entry["display_title"] += "（无法估算显存）"
            if issue or runtime_error:
                entry["state"] = "unavailable"
                entry["display_title"] += " · 未启用" if issue else " · 失败"
                runtime_failed |= bool(runtime_error and not issue)
                warnings.append(issue or _native_failure(runtime_error))
            elif expected and not missing:
                entry["state"] = "cuda-native"
            elif set(missing) == {"nvidia_vfg"} and "Exact duplicate: skipped interpolation" in log:
                entry["state"] = "reused"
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
            elif kind == "rifecpp":
                vk_log = _native_log(entry)
                vk_state, note, vk_device, issue = _rifecpp_state(vk_log)
                entry["state"] = vk_state
                entry["display_title"] += f" · {note}"
                if issue:
                    runtime_failed = True
                    entry["state"] = "unavailable"
                    warnings.append(f"RIFE Vulkan：{issue}")
        held = re.search(r"(?m)^Held frames: reused (\d+) of ([1-9]\d*)$", log) if kind == "libaji" else None
        if held:
            entry["display_title"] += f" · 静帧复用 {int(held[1]) / int(held[2]):.0%}"
        elif (kind == "libaji" or kind in VSR_NODE_LABELS) and "Exact duplicate:" in log:
            entry["display_title"] += " · 已复用重复帧"
        stages.append(entry)

    confirmed = bool(native_stages) and all(state == "cuda-native" for state in native_stages)
    gpu = " + ".join(dict.fromkeys(name for name in (gpu, vk_device) if name))
    vk_limited = vk_state.endswith("-limited")
    pass_through = bool(raw.get("pass_through"))
    if warnings:
        if runtime_failed:
            summary, tone = "增强处理失败", "amber"
        elif vsr_fallback:
            summary, tone = vsr_fallback, "amber"
        else:
            summary, tone = ("原画直通" if pass_through else "部分节点未启用"), "amber"
    elif vk_state == "pending":
        summary, tone = "RIFE Vulkan 正在准备", "amber"
    elif vk_state and (not native_stages or confirmed):
        cpu = vk_state.startswith("cpu")
        summary = ("CUDA + " if confirmed else "") + ("RIFE · CPU 回退" if cpu else "RIFE Vulkan")
        if vk_limited:
            summary += " · 部分补帧已跳过"
        tone = "amber" if cpu or vk_limited else "accent"
    elif confirmed:
        names = " + ".join(dict.fromkeys(active_backends))
        summary, tone = f"{names} · CUDA" if names else "CUDA 原生", "accent"
    elif vsr_preparing:
        summary, tone = vsr_preparing, "amber"
    elif "reused" in native_stages and "pending" not in native_stages:
        summary, tone = "重复帧复用 · 等待首次插值", "cyan"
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
        "output_state": ("unconfirmed" if runtime_failed else "target"
                         if "pending" in native_stages or vk_state == "pending" or vk_limited else "ready"),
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
        **_renderer_info(raw, stages),
        "delivery_note": _delivery_note(raw, stages),
        "gpu": gpu,
        "libaji_log": "\n\n".join(logs),
        "rifecpp_log": vk_log,
        "raw_status": raw,
        "error": warnings[0] if warnings else "",
    }
