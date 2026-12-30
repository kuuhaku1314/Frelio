"""Headless JSON-RPC stdio bridge for the Tauri 2 desktop UI.

Keeps policy validation, PotPlayer/mpv telemetry, hardware detection, and
portable userdata handling 100% aligned with the existing Python engine.
"""

from pathlib import Path
import sys

_ROOT = str(Path(__file__).resolve().parents[1])
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

import copy
import ctypes
from functools import lru_cache
import json
import subprocess
import threading
import uuid

from frelio.engine import (
    AJI_LIBRARIES,
    ASSETS,
    BACKEND_LABELS,
    DATA,
    FACTORY_RULES,
    INFERENCE,
    ROOT,
    USERDATA,
    USER_MODELS,
    atomic_text,
    backend_issue,
    cuda_device,
    cuda_devices,
    cuda_driver_api,
    model_path,
    rifecpp_file_issue,
)
from frelio.mpv_direct import read_snapshot as read_mpv_snapshot
from frelio.policy import (
    DEFAULTS,
    DEFAULT_REPAIR_MODELS,
    DEFAULT_TARGET_FPS,
    DEFAULT_RIFECPP_LEVEL,
    DEFAULT_VFG_MODE,
    VFG_PARALLEL_MODES,
    DEFAULT_VSR_QUALITY,
    DEFAULT_VSR_SOURCE,
    INTERPOLATION_FACTORS,
    RULE_BIT_DEPTHS,
    MIN_TARGET_FPS,
    MAX_TARGET_FPS,
    MODES,
    POTPLAYER_OPERATIONS,
    RESERVED_PIPELINE_IDS,
    RESOLUTIONS,
    RIFECPP_LEVEL_LABELS,
    SD_SIZE,
    VFG_MODE_LABELS,
    VSR_DEFAULT_QUALITY,
    VSR_NODE_LABELS,
    VSR_QUALITY_LABELS,
    VSR_SOURCE_LABELS,
    VSR_STREAMING_QUALITIES,
    Policy,
    registered_filename,
)
from frelio.config import SETTINGS_FILE, UNIFIED_CONFIG as RULES, config_path, read_settings
from potplayer.setup import change_system_filter_registration, filter_status, renderer_status
from potplayer.telemetry import VulkanSession, read_snapshot as read_potplayer_snapshot


@lru_cache(maxsize=1)
def nvidia_driver_version():
    """NVML is optional. Only the desktop needs the display driver's release number."""
    if sys.platform == "win32":
        try:
            nvml = ctypes.WinDLL("nvml.dll", winmode=0x800)
            if nvml.nvmlInit_v2() == 0:
                try:
                    version = ctypes.create_string_buffer(96)
                    if nvml.nvmlSystemGetDriverVersion(version, len(version)) == 0:
                        return version.value.decode("ascii", errors="replace")
                finally:
                    nvml.nvmlShutdown()
        except (OSError, AttributeError):
            pass
    return ""


def _aji_image_issue():
    """Map the image for a structural check without executing DLL code or loading dependencies."""
    if sys.platform != "win32":
        return ""
    kernel = ctypes.WinDLL("kernel32.dll", use_last_error=True, winmode=0x800)
    load = kernel.LoadLibraryExW
    load.argtypes = [ctypes.c_wchar_p, ctypes.c_void_p, ctypes.c_uint]
    load.restype = ctypes.c_void_p
    kernel.FreeLibrary.argtypes = [ctypes.c_void_p]
    for name in AJI_LIBRARIES:
        handle = load(str(INFERENCE / name), None, 0x20)  # LOAD_LIBRARY_AS_IMAGE_RESOURCE
        if not handle:
            error = ctypes.get_last_error()
            if error == 193:
                return f"{name} 格式异常，请重新完整解压发行包"
            return f"无法读取 {name}（Windows 错误 {error}）"
        kernel.FreeLibrary(handle)
    return ""


def _probe_vulkan():
    """Keep Vulkan driver startup, faults and DLL handles out of the desktop bridge."""
    issue = rifecpp_file_issue()
    if not issue:
        try:
            result = subprocess.run(
                [sys.executable, "-I", "-B", str(ROOT / "frelio" / "engine.py"), "--probe-vulkan"],
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                timeout=4, check=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            names, issue = json.loads(result.stdout)
            if not isinstance(issue, str) or not isinstance(names, list):
                raise ValueError
            if not issue and names:
                return {"ready": True, "issue": "", "label": " · ".join(names)}
            issue = issue or "没有可用的 Vulkan 显卡"
        except subprocess.TimeoutExpired:
            issue = "Vulkan 设备检测超时，请检查显卡驱动"
        except (OSError, subprocess.SubprocessError, ValueError, TypeError):
            issue = "Vulkan 设备检测失败，请检查显卡驱动和运行库"
    return {"ready": False, "issue": issue, "label": issue}


class BridgeState:
    """In-memory config state with external-modification protection."""

    def __init__(self):
        self.error = ""
        self.doc = {}
        self.saved_rules = b""
        self.personal_models = {}
        self.settings = {}
        self.vk_session = VulkanSession()
        self.vk_backend = None
        self._load_initial()

    def _detect_vulkan(self):
        self.vk_backend = _probe_vulkan()

    def _vulkan_state(self):
        if self.vk_backend is None:
            self.vk_backend = {"ready": False, "issue": "", "label": "正在检测", "pending": True}
            threading.Thread(target=self._detect_vulkan, daemon=True).start()
        return self.vk_backend

    def _load_initial(self):
        try:
            policy = Policy(config_path())
            self.error = ""
        except (ValueError, TypeError, KeyError, OSError, AttributeError) as err:
            policy = Policy(FACTORY_RULES)
            self.error = f"个人规则读取失败：{err}"
        self.doc = copy.deepcopy(policy.document)
        self.saved_rules = policy.source_bytes
        self.personal_models = policy.personal_models
        self.settings = read_settings()

    def _installed_models(self):
        result = {}
        all_models = self.doc.get("models", {})
        for kind in ("rife", "upscale", "restore", "temporalfix"):
            entries = []
            for key, model in all_models.get(kind, {}).items():
                installed = False
                try:
                    installed = model_path(kind, registered_filename(kind, model)).is_file()
                except (KeyError, ValueError, TypeError):
                    installed = False
                entries.append({
                    "key": key,
                    "label": model.get("label", key),
                    "installed": installed,
                })
            result[kind] = entries
        return result

    def _hardware_info(self):
        devices = cuda_devices()
        backends = {}
        for kind in ("animejanai", "vfg", "vsr", "vsr_streaming"):
            issue = backend_issue(kind)
            if kind == "animejanai" and not issue:
                issue = _aji_image_issue()
            ready_text = "基础检查通过"
            if not issue and len(devices) > 1 and (dev := cuda_device(kind)):
                ready_text += f" · {dev.name}"
            backends[kind] = {
                "ready": not bool(issue),
                "issue": issue,
                "label": issue or ready_text,
            }
        return {
            "driver_version": nvidia_driver_version(),
            "cuda_driver_api": cuda_driver_api(),
            "devices": [
                {"name": d.name, "capability": [d.capability[0], d.capability[1]], "ordinal": d.ordinal}
                for d in devices
            ],
            "backends": {**backends, "rifecpp": self._vulkan_state()},
        }

    def _performance_data(self):
        for candidate in (ROOT / "assets" / "performance-rtx5090.json", ASSETS / "assets" / "performance-rtx5090.json"):
            if candidate.is_file():
                try:
                    return json.loads(candidate.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    return None
        return None

    def _save_doc_atomic(self, candidate_doc):
        if self.error:
            return False, f"{self.error}\n请在设置中打开规则文件，修正后重新读取。"
        try:
            personal = {**candidate_doc, "models": self.personal_models}
            raw = (json.dumps(personal, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
            temp = RULES.with_name(f".{RULES.name}.{uuid.uuid4().hex}.tmp")
            try:
                temp.write_bytes(raw)
                validated = Policy(temp)
                if validated.document.get("active_pipeline") != candidate_doc.get("active_pipeline"):
                    return False, "指定的流程已不存在，请重新选择。"
                if not RULES.is_file() or RULES.read_bytes() != self.saved_rules:
                    return False, "规则已在外部修改：请点击「重新读取磁盘配置」后再进行本次修改。"
                temp.replace(RULES)
                self.saved_rules = raw
                self.doc = validated.document
            finally:
                temp.unlink(missing_ok=True)
            return True, ""
        except (OSError, ValueError, TypeError, KeyError, AttributeError) as err:
            return False, str(err)

    # ── RPC Methods ──────────────────────────────────────────────────────────

    def bootstrap(self):
        ready, note = filter_status()
        pot = read_potplayer_snapshot(self.vk_session)
        mpv = read_mpv_snapshot()
        return {
            "doc": self.doc,
            "config_error": self.error,
            "settings": self.settings,
            "filter_ready": ready,
            "filter_note": note,
            "renderer": renderer_status(),
            "hardware": self._hardware_info(),
            "models": self._installed_models(),
            "performance": self._performance_data(),
            "telemetry": {"potplayer": pot, "mpv": mpv},
            "paths": {
                "root": str(ROOT),
                "data": str(DATA),
                "userdata": str(USERDATA),
                "user_models": str(USER_MODELS),
                "rules": str(RULES),
                "mpv_script": (ROOT / "mpv" / "frelio.lua").as_posix(),
            },
            "catalog": {
                "modes": MODES,
                "defaults": DEFAULTS,
                "default_target_fps": DEFAULT_TARGET_FPS,
                "rule_bit_depths": RULE_BIT_DEPTHS,
                "min_target_fps": MIN_TARGET_FPS,
                "max_target_fps": MAX_TARGET_FPS,
                "interpolation_factors": list(INTERPOLATION_FACTORS),
                "default_vfg_mode": DEFAULT_VFG_MODE,
                "vfg_mode_labels": VFG_MODE_LABELS,
                "default_rifecpp_level": DEFAULT_RIFECPP_LEVEL,
                "rifecpp_level_labels": RIFECPP_LEVEL_LABELS,
                "default_vsr_quality": DEFAULT_VSR_QUALITY,
                "vsr_quality_labels": VSR_QUALITY_LABELS,
                "default_vsr_source": DEFAULT_VSR_SOURCE,
                "vsr_source_labels": VSR_SOURCE_LABELS,
                "vsr_streaming_qualities": VSR_STREAMING_QUALITIES,
                "vsr_node_labels": VSR_NODE_LABELS,
                "vsr_default_quality": VSR_DEFAULT_QUALITY,
                "default_repair_models": DEFAULT_REPAIR_MODELS,
                "backend_labels": BACKEND_LABELS,
                "potplayer_operations": POTPLAYER_OPERATIONS,
                "reserved_pipeline_ids": sorted(RESERVED_PIPELINE_IDS),
                "resolutions": [list(r) for r in RESOLUTIONS],
                "sd_size": list(SD_SIZE),
            },
        }

    def poll_telemetry(self):
        pot = read_potplayer_snapshot(self.vk_session)
        mpv = read_mpv_snapshot()
        return {
            "potplayer": pot,
            "mpv": mpv,
            "rifecpp": self._vulkan_state(),
            "filter_ready": pot.get("filter_ready", False),
            "filter_note": pot.get("filter_note", ""),
            "renderer": renderer_status(),
        }

    def save_rules(self, doc):
        candidate = copy.deepcopy(self.doc)
        if "pipelines" in doc:
            candidate["pipelines"] = copy.deepcopy(doc["pipelines"])
        if "active_pipeline" in doc:
            candidate["active_pipeline"] = doc["active_pipeline"]
        if "enabled" in doc:
            candidate["enabled"] = doc["enabled"]
        ok, err = self._save_doc_atomic(candidate)
        if not ok:
            return {"ok": False, "error": err}
        return {"ok": True, "doc": self.doc}

    def reload_rules(self):
        try:
            reloaded = Policy(RULES)
            self.doc = copy.deepcopy(reloaded.document)
            self.saved_rules = reloaded.source_bytes
            self.personal_models = reloaded.personal_models
            self.error = ""
            return {
                "ok": True,
                "doc": self.doc,
                "config_error": "",
                "models": self._installed_models(),
            }
        except (OSError, ValueError, TypeError, KeyError, AttributeError) as err:
            self.error = f"个人规则读取失败：{err}"
            return {"ok": False, "error": str(err), "config_error": self.error}

    def set_enabled(self, enabled):
        candidate = copy.deepcopy(self.doc)
        candidate["enabled"] = enabled
        ok, err = self._save_doc_atomic(candidate)
        if not ok:
            return {"ok": False, "error": err, "doc": self.doc}
        return {"ok": True, "doc": self.doc}

    def set_active_pipeline(self, pid):
        candidate = copy.deepcopy(self.doc)
        candidate["active_pipeline"] = pid or "auto"
        ok, err = self._save_doc_atomic(candidate)
        if not ok:
            return {"ok": False, "error": err, "doc": self.doc}
        return {"ok": True, "doc": self.doc}

    def update_setting(self, key, value):
        if key not in DEFAULTS:
            return {"ok": False, "error": f"未知设置项：{key}"}
        if type(value) is not type(DEFAULTS[key]):
            return {"ok": False, "error": f"设置值类型无效：{key}"}
        if key == "vfg_parallel" and value not in VFG_PARALLEL_MODES:
            return {"ok": False, "error": "请选择可用的 VFG 并行模式"}
        if key in ("upscale", "rife") and value not in self.doc["models"][key]:
            return {"ok": False, "error": "请选择已登记的模型"}
        updated = {**self.settings, key: value}
        if key == "interpolation":
            if value.get("node") == "rife":
                model = value.get("model")
                if not isinstance(model, str) or model not in self.doc["models"]["rife"]:
                    return {"ok": False, "error": "请选择已登记的 RIFE 模型"}
                updated.update(rife=model, interpolation={"node": "rife"})
            elif value.get("node") == "vfg" and isinstance(value.get("mode"), str) and value["mode"] in VFG_MODE_LABELS:
                updated["interpolation"] = {"node": "vfg", "mode": value["mode"]}
            else:
                return {"ok": False, "error": "请选择可用的插帧模型或 VFG 档位"}
        try:
            atomic_text(SETTINGS_FILE, json.dumps(updated, ensure_ascii=False, indent=2))
        except OSError as err:
            return {"ok": False, "error": str(err), "settings": self.settings}
        self.settings = updated
        return {"ok": True, "settings": self.settings}

    def change_filter_registration(self, unregister=False, hwnd=0, component="filter"):
        try:
            if component != "filter":
                return {"ok": False, "error": "未知的播放器组件"}
            launched = change_system_filter_registration(hwnd or 0, unregister=bool(unregister))
            ready, note = filter_status()
            return {"ok": True, "launched": bool(launched), "filter_ready": ready, "filter_note": note}
        except OSError as err:
            return {"ok": False, "error": str(err)}

    def get_diagnostics(self):
        pot = read_potplayer_snapshot(self.vk_session)
        mpv = read_mpv_snapshot()
        ready, note = filter_status()
        lines = [f"外部滤镜状态: {note}（就绪: {ready}）"]
        renderer = renderer_status()
        if renderer:
            lines.append(f"Frelio Video Renderer: {renderer['note']}")
        if self.error:
            lines.append(self.error)
        hardware = self._hardware_info()
        lines.append(
            "本机可见 CUDA 设备: "
            + (", ".join(f"#{d['ordinal']} {d['name']}" for d in hardware["devices"]) or "无")
        )
        lines.append(f"NVIDIA 驱动: {hardware['driver_version'] or '未读取到'} · CUDA 驱动 API: {hardware['cuda_driver_api'] or '未读取到'}")
        for kind, title in (("animejanai", "RIFE / AnimeJaNai"), ("vfg", "NVIDIA VFG"), ("vsr", "NVIDIA VSR"),
                            ("rifecpp", "RIFE Vulkan")):
            lines.append(f"{title}: {hardware['backends'][kind]['label']}")
        lines.append(f"统一配置文件: {RULES}")
        if pot.get("delivery_note"):
            lines.append(f"视频交付: {pot['delivery_note']}")
        if pot.get("error"):
            lines.append(f"\nPotPlayer 异常: {pot['error']}")
        if pot.get("libaji_log"):
            lines.append(f"\n=== PotPlayer 原生 CUDA 日志 ===\n{pot['libaji_log']}")
        if pot.get("rifecpp_log"):
            label = "当前播放" if pot.get("running") else "上次播放"
            lines.append(f"\n=== PotPlayer RIFE Vulkan 日志（{label}）===\n{pot['rifecpp_log']}")
        if pot.get("raw_status"):
            lines.append(
                "\n=== Frelio 滤镜状态快照 (data/potplayer/status.json) ===\n"
                + json.dumps(pot["raw_status"], ensure_ascii=False, indent=2)
            )
        if mpv.get("error"):
            lines.append(f"\nmpv 异常: {mpv['error']}")
        if mpv.get("native_stats"):
            lines.append(f"\n=== mpv 原生滤镜日志 ===\n{mpv['native_stats']}")
        if mpv.get("raw_status"):
            lines.append(
                "\n=== mpv 播放状态快照 ===\n"
                + json.dumps(mpv["raw_status"], ensure_ascii=False, indent=2)
            )
        return {"text": "\n".join(lines)}


def handle_request(state, request):
    method = request.get("method", "")
    params = request.get("params") or {}
    if method == "bootstrap":
        return state.bootstrap()
    if method == "poll_telemetry":
        return state.poll_telemetry()
    if method == "save_rules":
        return state.save_rules(params.get("doc") or {})
    if method == "reload_rules":
        return state.reload_rules()
    if method == "set_enabled":
        return state.set_enabled(params.get("enabled", True))
    if method == "set_active_pipeline":
        return state.set_active_pipeline(params.get("active_pipeline", "auto"))
    if method == "update_setting":
        return state.update_setting(params.get("key"), params.get("value"))
    if method == "change_filter_registration":
        return state.change_filter_registration(
            unregister=params.get("unregister", False),
            hwnd=params.get("hwnd", 0),
            component=params.get("component", "filter"),
        )
    if method == "get_diagnostics":
        return state.get_diagnostics()
    if method == "ping":
        return {"ok": True}
    raise ValueError(f"Unknown RPC method: {method}")


def main():
    sys.stdin.reconfigure(encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8")
    state = BridgeState()
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        req_id = None
        try:
            req = json.loads(line)
            req_id = req.get("id")
            result = handle_request(state, req)
            resp = {"id": req_id, "ok": True, "result": result}
        except Exception as err:
            resp = {"id": req_id, "ok": False, "error": str(err)}
        sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    main()
