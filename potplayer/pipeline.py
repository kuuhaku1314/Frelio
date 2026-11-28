"""Compile the unified Frelio pipeline internally for PotPlayer's VapourSynth frontend."""

from fractions import Fraction
from hashlib import sha256
import os
from pathlib import Path
import sys
import uuid

import vapoursynth as vs


HERE = Path(__file__).resolve().parent
WORKSPACE = HERE.parent
STATE = WORKSPACE / "data" / "potplayer"

if str(WORKSPACE) not in sys.path:
    sys.path.insert(0, str(WORKSPACE))

from animejanai import render_slots
from engine import atomic_text
from policy import DEFAULTS, Plan, Stage, nodes_for_player, rife_filename, rife_ratio, select_pipeline, upscale_model_key
from potplayer.config import read_document, read_settings


def clip_info(clip):
    return {
        "width": clip.width,
        "height": clip.height,
        "fps": float(clip.fps),
        "format": clip.format.name if clip.format else None,
    }


def _resolve_rife_key(spec, settings):
    key = spec.get("model") or spec.get("rife") or "selected"
    if key == "selected":
        return settings.get("rife", DEFAULTS["rife"])
    return key


def _resolve_upscale_key(spec, clip, settings):
    key = spec.get("model") or spec.get("upscale") or "source"
    return upscale_model_key(key, clip.width, clip.height, settings)


class Runner:
    def __init__(self, document, base, settings=None):
        self.document = document
        self.base = base
        self.settings = settings or read_settings()
        self.core = vs.core
        self.log_id = uuid.uuid4().hex[:12]

    def path(self, value):
        return (self.base / value).resolve()

    def resize(self, clip, spec):
        ratio = min(1, spec["width"] / clip.width, spec["height"] / clip.height)
        if ratio == 1:
            return clip, "pass-through"
        xalign = 1 << clip.format.subsampling_w
        yalign = 1 << clip.format.subsampling_h
        width = int(clip.width * ratio) // xalign * xalign
        height = int(clip.height * ratio) // yalign * yalign
        methods = {
            "spline36": self.core.resize.Spline36,
            "bicubic": self.core.resize.Bicubic,
            "lanczos": self.core.resize.Lanczos,
        }
        method = spec.get("method", "spline36")
        return methods[method](clip, width=width, height=height), f"VapourSynth {method}"

    def crop(self, clip, spec):
        args = {edge: spec.get(edge, 0) for edge in ("left", "right", "top", "bottom")}
        return self.core.std.CropRel(clip, **args), "VapourSynth std.CropRel"

    def detect_cuts(self, clip, threshold):
        if threshold is None or clip.num_frames < 2:
            return clip
        next_frame = clip.std.DuplicateFrames(frames=clip.num_frames - 1).std.Trim(first=1)
        stats = self.core.std.PlaneStats(clip, next_frame)
        cut = self.core.std.SetFrameProps(clip, _SceneChangeNext=1)
        steady = self.core.std.SetFrameProps(clip, _SceneChangeNext=0)

        def mark_cut(n, f):
            return cut if f.props["PlaneStatsDiff"] > threshold else steady

        return self.core.std.FrameEval(clip, mark_cut, prop_src=stats, clip_src=[cut, steady])

    def native(self, clip, motion, spatial, refresh, index):
        before = clip_info(clip)
        ratio = rife_ratio(motion, float(clip.fps), refresh) if motion else Fraction(1)
        if not spatial and ratio == 1:
            return clip, None

        model_ids = {}
        models = self.document["models"]
        plan_stages = []
        scene = (motion or {}).get("scene") or 0.15
        if ratio != 1:
            key = _resolve_rife_key(motion, self.settings)
            meta = models["rife"].get(key)
            if meta is None:
                meta = next(iter(models["rife"].values()))
                key = next(iter(models["rife"]))
            code = int(meta["code"])
            model_ids["rife"] = key
            plan_stages.append(Stage("rife", rife_filename(code), meta["label"], code, scene))
        if spatial:
            key = _resolve_upscale_key(spatial, clip, self.settings)
            if key not in models["upscale"]:
                key = DEFAULTS["upscale"]
            meta = models["upscale"][key]
            model_ids["upscale"] = key
            plan_stages.append(Stage("upscale", meta["file"], meta["label"]))
        stage = {
            "node": "libaji", "backend": "libaji / CUDA native", "input": before, "output": before,
            **model_ids, "factor": float(ratio),
            "models": [{"kind": model.kind, "label": model.label, "kernel": Path(model.model).stem}
                       for model in plan_stages],
        }

        runtime = WORKSPACE / "runtime" / "animejanai"
        for model in plan_stages:
            folder = "rife" if model.kind == "rife" else "onnx"
            if not (runtime / folder / model.model).is_file():
                stage.update(backend="unavailable", error=f"缺少模型 {model.label}")
                return clip, stage
        if clip.format.id not in (vs.YUV420P8, vs.YUV420P10) or clip.fps <= 0 or clip.width % 2 or clip.height % 2:
            stage.update(backend="unavailable", error="需要宽高为偶数的 8-bit 或 10-bit YUV420 和已知帧率")
            return clip, stage

        if not hasattr(self.core, "frelio_aji"):
            self.core.std.LoadPlugin(str(STATE / "frelio_libaji.dll"))
        plan = Plan("libaji", "", tuple(plan_stages), ratio)
        content = render_slots({1: ("Frelio PotPlayer", plan)})
        key = sha256(content.encode("utf-8")).hexdigest()[:16]
        config = STATE / "libaji-configs" / f"{key}.conf"
        if not config.exists():
            config.parent.mkdir(parents=True, exist_ok=True)
            atomic_text(config, content)

        log_dir = STATE / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        log_name = f"libaji-{os.getpid()}-{self.log_id}-{index}.txt"
        options = {
            "library": str(runtime / "inference" / "aji.dll"), "config": str(config),
            "models": str(runtime / "onnx"), "rife": str(runtime / "rife"),
            "stats": str(log_dir / log_name), "ratio_num": ratio.numerator, "ratio_den": ratio.denominator,
        }
        for model in plan_stages:
            arg = "rife_model" if model.kind == "rife" else "upscale"
            options[arg] = Path(model.model).stem
        source = self.detect_cuts(clip, scene) if ratio != 1 else clip
        output = self.core.frelio_aji.Native(source, **options)
        stage.update(output=clip_info(output), log=log_name)
        return output, stage

    def shader(self, clip, spec):
        if not hasattr(self.core, "placebo"):
            self.core.std.LoadPlugin(str(self.path(self.document["placebo_plugin"])))
        if clip.format.color_family != vs.YUV:
            raise ValueError("The GLSL node requires YUV input")
        source_format = clip.format
        format16 = source_format.replace(sample_type=vs.INTEGER, bits_per_sample=16)
        input16 = self.core.resize.Point(clip, format=format16.id)
        op = self.core.placebo.Shader
        args = {
            "width": clip.width, "height": clip.height,
            **spec.get("args", {}), "shader": str(self.path(spec["file"])),
        }
        output = op(input16, **args)
        return self.core.resize.Bicubic(output, format=source_format.id), "Vulkan / vs-placebo"

    def plugin(self, clip, spec):
        namespace, function = spec["filter"].split(".", 1)
        operation = getattr(getattr(self.core, namespace), function)
        return operation(clip, **spec.get("args", {})), spec["filter"]

    def build(self, clip, refresh, profile=None, display=""):
        if not clip.format or not clip.width or not clip.height:
            raise ValueError("The pipeline needs a constant-size, constant-format input")

        pipe, reason = select_pipeline(
            self.document,
            width=clip.width,
            height=clip.height,
            fps=float(clip.fps),
            override=profile,
        )
        profile_id = pipe["id"] if pipe is not None else "original"
        nodes = nodes_for_player(pipe, "potplayer") if pipe is not None else []

        original = clip
        stages = []
        i = 0

        while i < len(nodes):
            spec = nodes[i]
            kind = spec["node"]
            before = clip_info(clip)

            if kind in {"rife", "upscale"}:
                motion = spec if kind == "rife" else None
                spatial = spec if kind == "upscale" else None
                if motion and i + 1 < len(nodes) and nodes[i + 1]["node"] == "upscale":
                    spatial = nodes[i + 1]
                    i += 1
                clip, stage = self.native(clip, motion, spatial, refresh, i)
                if stage is not None:
                    stages.append(stage)
            elif kind == "resize":
                clip, backend = self.resize(clip, spec)
                stages.append({"node": "resize", "backend": backend, "input": before, "output": clip_info(clip)})
            elif kind == "crop":
                clip, backend = self.crop(clip, spec)
                stages.append({"node": "crop", "backend": backend, "input": before, "output": clip_info(clip)})
            elif kind == "shader":
                clip, backend = self.shader(clip, spec)
                stages.append({"node": "shader", "backend": backend, "input": before, "output": clip_info(clip)})
            elif kind == "vs":
                clip, backend = self.plugin(clip, spec)
                stages.append({"node": "vs", "backend": backend, "input": before, "output": clip_info(clip)})
            else:
                raise ValueError(f"Unknown node: {kind}")

            if not isinstance(clip, vs.VideoNode):
                raise TypeError(f"{kind} did not return a video clip")
            i += 1

        return clip, {
            "profile": profile_id,
            "reason": reason,
            "input": clip_info(original),
            "output": clip_info(clip),
            "refresh": refresh,
            "stages": stages,
            "pass_through": clip is original,
        }


def run(clip, refresh=60.0, config=None, profile=None, display=""):
    doc = read_document(config)
    base = Path(config).parent if config else HERE
    return Runner(doc, base).build(clip, refresh, profile, display=display)
