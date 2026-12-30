"""Shared runtime paths and AnimeJaNai filter configuration."""

import ctypes
from dataclasses import dataclass
from functools import lru_cache
import os
from pathlib import Path
import shutil
import sys
import uuid


ROOT = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parents[1]
ASSETS = Path(getattr(sys, "_MEIPASS", ROOT))
FACTORY_RULES = ROOT / "config" / "rules.json"
RUNTIME = ROOT / "runtime"
DATA = ROOT / "data"
USERDATA = ROOT / "userdata"
USER_MODELS = USERDATA / "models"
INFERENCE = RUNTIME / "animejanai" / "cuda"
AJI_LIBRARIES = ("aji.dll", "aji_cuda.dll")
MODELS = RUNTIME / "animejanai" / "onnx"
RIFE = RUNTIME / "animejanai" / "rife"
NVIDIA_VFG = RUNTIME / "nvidia-vfg"
RIFECPP = RUNTIME / "rifecpp" / "rifecpp.dll"
RIFECPP_MODEL = "rife-4.25.lite-exits.gguf"
BACKEND_LABELS = {"animejanai": "AnimeJaNai CUDA", "vfg": "NVIDIA VFG（PotPlayer）", "vsr": "NVIDIA VSR（PotPlayer）",
                  "rifecpp": "RIFE Vulkan（PotPlayer）"}


@dataclass(frozen=True)
class CudaDevice:
    name: str
    capability: tuple[int, int]
    ordinal: int = 0

    def supports(self, kind):
        if kind == "vfg":
            return self.capability == (8, 9) or self.capability[0] == 12
        if kind == "vsr_streaming":
            return self.capability[0] in (8, 12)
        if kind == "vsr":
            if self.capability == (7, 5):
                # Turing GTX 16 and Quadro T-series also report SM 7.5 but lack tensor cores.
                name = self.name.upper()
                return "RTX" in name or name.endswith(" T4") or name == "T4"
            return self.capability[0] in (8, 12)
        return kind == "animejanai" and self.capability[0] >= 8


@lru_cache(maxsize=1)
def cuda_devices():
    """Enumerate visible adapters in CUDA order without creating a context."""
    if sys.platform != "win32":
        return ()
    try:
        driver = ctypes.WinDLL("nvcuda.dll", winmode=0x800)  # LOAD_LIBRARY_SEARCH_SYSTEM32
        count = ctypes.c_int()
        if driver.cuInit(0) or driver.cuDeviceGetCount(ctypes.byref(count)):
            return ()
        devices = []
        for ordinal in range(count.value):
            device, major, minor = ctypes.c_int(), ctypes.c_int(), ctypes.c_int()
            name = ctypes.create_string_buffer(256)
            if (driver.cuDeviceGet(ctypes.byref(device), ordinal)
                    or driver.cuDeviceGetName(name, len(name), device)
                    or driver.cuDeviceGetAttribute(ctypes.byref(major), 75, device)
                    or driver.cuDeviceGetAttribute(ctypes.byref(minor), 76, device)):
                continue
            devices.append(CudaDevice(name.value.decode("utf-8", errors="replace"), (major.value, minor.value), ordinal))
        return tuple(devices)
    except (OSError, AttributeError):
        return ()


def cuda_device(kind="animejanai"):
    return next((device for device in cuda_devices() if device.supports(kind)), None)


@lru_cache(maxsize=1)
def cuda_driver_api():
    """Maximum CUDA API supported by the driver, independent of any local toolkit."""
    if sys.platform == "win32":
        try:
            driver = ctypes.WinDLL("nvcuda.dll", winmode=0x800)
            version = ctypes.c_int()
            if driver.cuDriverGetVersion(ctypes.byref(version)) == 0 and version.value > 0:
                return f"{version.value // 1000}.{version.value % 1000 // 10}"
        except (OSError, AttributeError):
            pass
    return ""


def vfx_runtime_available(kind):
    feature = ("libs/nvVFXVideoFrameGeneration.dll",) if kind == "vfg" else (
        "libs/nvVFXVideoSuperRes.dll", "libs/nvngx_vsr.dll")
    return all((NVIDIA_VFG / name).is_file() for name in (
        "frelio-vfg-color.fatbin", "libs/NVVideoEffects.dll", "libs/NVCVImage.dll",
        "libs/cudart64_12.dll", "libs/nvngxruntime.dll", *feature,
    ))


def rifecpp_plugin(core, path=None):
    if not hasattr(core, "rifecpp"):
        core.std.LoadPlugin(str((path or RIFECPP).resolve()))
    return core.rifecpp


@lru_cache(maxsize=1)
def vulkan_devices(plugin_path):
    """Probe once per runtime, without building an interpolation graph."""
    try:
        import vapoursynth as vs
    except (ImportError, OSError):
        return (), "无法加载 VapourSynth 运行库"
    try:
        names = rifecpp_plugin(vs.core, plugin_path).Devices()
    except (vs.Error, OSError, AttributeError, TypeError) as error:
        return (), f"无法枚举 Vulkan 设备：{error}"
    if isinstance(names, str):
        names = [names]
    devices = tuple(str(name) for name in names or () if name)
    return devices, "" if devices else "没有可用的 Vulkan 显卡，请检查显卡驱动"


def rifecpp_file_issue():
    # Retime is in the VS bridge and does not require a CUDA device.
    for path in (RIFECPP, RIFECPP.parent / "models" / RIFECPP_MODEL, DATA / "potplayer" / "frelio_libaji.dll"):
        if not path.is_file():
            return f"缺少 {path.name}，请重新解压完整发行包"
    return ""


def backend_issue(kind, device=None):
    if kind == "rifecpp":
        return rifecpp_file_issue() or vulkan_devices(RIFECPP)[1]
    device = device or cuda_device(kind)
    if device is None and not cuda_devices():
        return "未检测到可用的 NVIDIA CUDA 设备"
    if device is None or not device.supports(kind):
        return {"vfg": "需要 RTX 40 或 50 系显卡", "vsr": "需要支持 VSR 的 RTX 20、30、40 或 50 系显卡",
                "vsr_streaming": "NVIDIA VSR 串流模式需要 RTX 30、40 或 50 系显卡"}.get(
            kind, "需要 RTX 30 系或更新的显卡")
    if kind in ("vfg", "vsr", "vsr_streaming"):
        effect = "vfg" if kind == "vfg" else "vsr"
        if not vfx_runtime_available(effect):
            return f"缺少 NVIDIA {effect.upper()} 运行库，请重新解压完整发行包"
    elif kind == "animejanai":
        api = cuda_driver_api()
        if api and int(api.split(".")[0]) < 13:
            return f"驱动仅支持 CUDA {api}，请更新 NVIDIA 驱动（R580 或更新）"
        for name in AJI_LIBRARIES:
            if not (INFERENCE / name).is_file():
                return f"缺少 {name}，请重新完整解压发行包"
        # The dispatcher tries TensorRT first if the two backends share a directory.
        if (INFERENCE / "aji_trt.dll").exists():
            return "CUDA 目录混入了 aji_trt.dll，请将发行包解压到新目录"
    return ""


def atomic_text(path, content, *, overwrite=True):
    temp = path.with_name(f"{path.name}.{uuid.uuid4().hex}.new")
    try:
        temp.write_text(content, encoding="utf-8")
        if overwrite:
            temp.replace(path)
        else:
            try:
                if os.name == "nt":
                    temp.rename(path)  # Windows refuses to replace an existing destination.
                else:
                    os.link(temp, path)
            except FileExistsError:
                pass
    finally:
        temp.unlink(missing_ok=True)


def model_path(kind, filename):
    folder = RIFE if kind == "rife" else MODELS
    shipped = folder / filename
    return shipped if shipped.is_file() else USER_MODELS / folder.name / filename


def filter_option(config, stats, *, models, rife, label, keep_420=False):
    options = {
        "lib": INFERENCE / "aji.dll", "conf": config, "stats": stats,
        "model-dir": models, "rife-model-dir": rife, "stream-mode": "normal", "slot": 1,
    }
    if keep_420:
        options["output-444"] = "no"
    # mpv's length-quoted syntax preserves the colon in absolute drive paths.
    filter_string = f"@{label}:animejanai"
    for key, value in options.items():
        value = str(value)
        filter_string += f":{key}=%{len(value.encode('utf-8'))}%{value}"
    return filter_string


def native_model_dirs(session, stages):
    # Each slot takes a single directory even when it mixes built-in and personal models.
    models, rife = session / "onnx", session / "rife"
    for directory in (models, rife):
        directory.mkdir(exist_ok=True)
    for stage in stages:
        source = model_path(stage.kind, stage.model)
        dest = (rife if stage.kind == "rife" else models) / stage.model
        if not dest.exists():
            try:
                os.link(source, dest)
            except OSError:
                temp = dest.with_name(f"{dest.name}.{uuid.uuid4().hex}.tmp")
                try:
                    shutil.copyfile(source, temp)
                    temp.replace(dest)
                finally:
                    temp.unlink(missing_ok=True)
    return models, rife


if __name__ == "__main__" and sys.argv[1:] == ["--probe-vulkan"]:
    import json

    print(json.dumps(vulkan_devices(RIFECPP)))
