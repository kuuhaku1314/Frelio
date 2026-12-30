"""Compile the unified Frelio pipeline internally for PotPlayer's VapourSynth frontend."""

from fractions import Fraction
from functools import partial
from hashlib import sha256
import math
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import uuid

import vapoursynth as vs


HERE = Path(__file__).resolve().parent
WORKSPACE = HERE.parent
STATE = WORKSPACE / "data" / "potplayer"
BRIDGE = STATE / "frelio_libaji.dll"

if str(WORKSPACE) not in sys.path:
    sys.path.insert(0, str(WORKSPACE))

from frelio import engine
from frelio.animejanai import render_slots
from frelio.engine import INFERENCE, MODELS, NVIDIA_VFG, RIFE, USERDATA, atomic_text, backend_issue, cuda_device, model_path, native_model_dirs
from frelio.policy import (
    DEFAULTS, DEFAULT_RIFECPP_LEVEL, DEFAULT_VFG_MODE, DEFAULT_VSR_SOURCE, MAX_SLOT_MODELS, MODEL_NODES, RULE_BIT_DEPTHS,
    VFG_PARALLEL_MODES, VSR_NODE_LABELS, Plan, Stage, nodes_for_player, resolve_model, resolve_rife, rife_filename, rife_ratio,
    select_pipeline, vsr_default_quality,
)
from frelio.config import read_document, read_settings

SURFACE_ABI = 1
ABI_MISMATCH_NOTE = "显存直通接口版本不匹配，已改用普通交付。请重新注册同一版本的滤镜和渲染器。"
VFG_SDK_MODES = {"low": 0, "medium": 1, "high": 2}
VSR_SDK_LOW_MODE = {"standard": 1, "vsr_denoise": 8, "vsr_deblur": 12, "high_bitrate": 16}
VSR_QUALITY_OFFSET = {"low": 0, "medium": 1, "high": 2, "ultra": 3}


def clip_info(clip):
    return {
        "width": clip.width,
        "height": clip.height,
        "fps": float(clip.fps),
        "format": clip.format.name if clip.format else None,
        "bit_depth": clip.format.bits_per_sample if clip.format else None,
    }


def graph_model_dirs(stages, paths):
    spatial = {path.parent for stage, path in zip(stages, paths) if stage.kind != "rife"}
    rife = next((path.parent for stage, path in zip(stages, paths) if stage.kind == "rife"), RIFE)
    if len(spatial) <= 1:
        return next(iter(spatial), MODELS), rife
    # libaji takes a single spatial-model directory per slot. Keep a mixed slot fused.
    temp = TemporaryDirectory(prefix="models-", dir=STATE, ignore_cleanup_errors=True)
    try:
        directories = native_model_dirs(Path(temp.name), stages)
        vs.register_on_destroy(temp.cleanup)
        return directories
    except Exception:
        temp.cleanup()
        raise


class Runner:
    def __init__(self, document, base, settings=None, *, probe=False, packed=0):
        self.document = document
        self.base = base
        self.settings = settings or read_settings()
        self.reuse_duplicates = self.settings.get("reuse_duplicates", DEFAULTS["reuse_duplicates"])
        self.core = vs.core
        self.probe = probe
        self.gpu_delivery = self.settings.get("gpu_delivery", DEFAULTS["gpu_delivery"])
        self.packed = packed if not probe and self.gpu_delivery else 0
        self.device = None
        self.log_id = uuid.uuid4().hex[:12]

    def path(self, value):
        personal = USERDATA / value
        if personal.is_file():
            return personal.resolve()
        return (self.base / value).resolve()

    def resize(self, clip, spec):
        ratio = min(1, Fraction(spec["width"], clip.width), Fraction(spec["height"], clip.height))
        if ratio == 1:
            return clip, "pass-through"
        xalign = 1 << clip.format.subsampling_w
        yalign = 1 << clip.format.subsampling_h
        width = int(clip.width * ratio) // xalign * xalign
        height = int(clip.height * ratio) // yalign * yalign
        if not width or not height:
            raise ValueError("目标宽高太小，无法保持宽高比和色度采样对齐")
        methods = {
            "spline36": self.core.resize.Spline36,
            "bicubic": self.core.resize.Bicubic,
            "lanczos": self.core.resize.Lanczos,
        }
        method = spec.get("method", "spline36")
        return methods[method](clip, width=width, height=height), f"VapourSynth {method}"

    def crop(self, clip, spec):
        args = {edge: spec.get(edge, 0) for edge in ("left", "right", "top", "bottom")}
        if not any(args.values()):
            return clip, "pass-through"
        return self.core.std.CropRel(clip, **args), "VapourSynth std.CropRel"

    def depth8(self, clip, _spec):
        if clip.format.bits_per_sample != 10:
            return clip, "pass-through"
        output_format = clip.format.replace(bits_per_sample=8)
        return self.core.resize.Point(clip, format=output_format.id, dither_type="ordered"), "VapourSynth / zimg"

    def rifecpp(self, clip, spec, *, refresh, log):
        ratio = rife_ratio(spec, float(clip.fps), refresh)
        if ratio == 1:
            return clip, "pass-through"
        if issue := backend_issue("rifecpp"):
            raise ValueError(issue)
        backend = "rife.cpp"
        rate = clip.fps * ratio
        if self.probe:
            # Format negotiation needs the output rate, not a network for every candidate.
            return self.core.std.AssumeFPS(clip, fpsnum=rate.numerator, fpsden=rate.denominator), backend
        # Preserve exactly the probed phase grid. rife.cpp 0.2.1's factor path
        # can overflow adding adjacent 100 ns fractions. Request pixels by rate
        # and derive durations from the original intervals, including VFR gaps.
        retime = self.native_plugin().Retime
        output = engine.rifecpp_plugin(self.core).RIFE(
            clip, fps_num=rate.numerator, fps_den=rate.denominator,
            level=spec.get("level", DEFAULT_RIFECPP_LEVEL), realtime=0.7, status=str(log))
        return retime(output, source=clip, ratio_num=ratio.numerator, ratio_den=ratio.denominator), backend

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

    def native_plugin(self):
        if not hasattr(self.core, "frelio_aji"):
            self.core.std.LoadPlugin(str(BRIDGE))
        return self.core.frelio_aji

    def log_path(self, kind, index):
        directory = STATE / "logs"
        directory.mkdir(parents=True, exist_ok=True)
        return directory / f"{kind}-{os.getpid()}-{self.log_id}-{index}.txt"

    def video_super_res(self, clip, spec, index):
        kind = spec["node"]
        family = spec.get("source", DEFAULT_VSR_SOURCE) if kind == "vsr" else kind
        quality = spec.get("quality", vsr_default_quality(kind, family))
        if family == "streaming":
            sdk_mode = {"medium": 21, "ultra": 23}[quality]
        else:
            sdk_mode = VSR_SDK_LOW_MODE[family] + VSR_QUALITY_OFFSET[quality]
        before = clip_info(clip)
        stage = {"node": kind, "quality": quality, "sdk_mode": sdk_mode,
                 "backend": "NVIDIA VSR / CUDA", "input": before, "output": before}
        if kind == "vsr":
            stage["source"] = family
        required = "vsr_streaming" if family == "streaming" else "vsr"
        device = self.device if self.device and self.device.supports(required) else cuda_device(required)
        issue = backend_issue(required, device)
        if issue:
            stage.update(backend="unavailable", error=issue, preflight_blocked=True)
            return clip, stage
        if clip.format.id not in (vs.YUV420P8, vs.YUV420P10) or clip.width % 2 or clip.height % 2:
            # DirectShow probes multiple decoder formats; P016 must not disconnect a usable NV12/P010 graph.
            stage.update(backend="unavailable", error="NVIDIA VSR 需要宽高为偶数的 8-bit 或 10-bit YUV420")
            return clip, stage
        try:
            log = self.log_path(kind, index)
            fallback = clip
            if kind == "vsr":
                fallback = self.core.resize.Bicubic(clip, width=clip.width * 2, height=clip.height * 2)
            output = self.native_plugin().VideoSuperRes(
                clip, fallback=fallback, runtime=str(NVIDIA_VFG), quality=sdk_mode,
                device=device.ordinal, stats=str(log), reuse_duplicates=self.reuse_duplicates,
            )
        except (vs.Error, OSError, AttributeError) as error:
            stage.update(backend="unavailable", error=str(error), preflight_blocked=True)
            return clip, stage
        stage.update(output=clip_info(output), device={"ordinal": device.ordinal, "name": device.name}, log=log.name)
        return output, stage

    def native(self, clip, motion, model_nodes, refresh, index, *, terminal=False, share=False):
        before = clip_info(clip)
        ratio = rife_ratio(motion, float(clip.fps), refresh) if motion else Fraction(1)
        if not model_nodes and ratio == 1:
            return clip, None

        model_ids = {}
        def missing_registration(kind, key):
            return clip, {
                "node": "libaji", "backend": "unavailable", "error": f"缺少模型登记 {key}",
                "input": before, "output": before, "factor": float(ratio), "preflight_blocked": True,
                "models": [{"kind": kind, "label": str(key), "kernel": ""}],
            }

        models = self.document["models"]
        plan_stages = []
        display_models = []
        use_vfg = ratio != 1 and motion.get("node") == "vfg"
        scene = (motion or {}).get("scene") or 0.15
        if use_vfg:
            mode = motion.get("mode", DEFAULT_VFG_MODE)
            display_models.append({"kind": "vfg", "mode": mode, "label": f"NVIDIA VFG {mode.title()}", "kernel": "nvidia_vfg"})
        elif ratio != 1:
            key, meta = resolve_rife(motion, models["rife"], self.settings)
            if meta is None:
                return missing_registration("rife", key)
            code = int(meta["code"])
            model_ids["rife"] = key
            plan_stages.append(Stage("rife", rife_filename(code), meta["label"], code, scene))
        scale = 1
        model_names = []
        for spec in model_nodes:
            kind = spec["node"]
            key, meta = resolve_model(spec, models, clip.width * scale, clip.height * scale, self.settings)
            if meta is None:
                return missing_registration(kind, key)
            model_ids[kind] = key
            plan_stages.append(Stage(kind, meta["file"], meta["label"]))
            model_names.append(Path(meta["file"]).stem)
            if kind == "upscale":
                scale *= 2
        stage = {
            "node": "libaji", "backend": "NVIDIA VFG / CUDA" if use_vfg else "libaji / CUDA native",
            "input": before, "output": before,
            **model_ids, "factor": float(ratio),
            "models": display_models + [
                {"kind": model.kind, "label": model.label, "kernel": Path(model.model).stem} for model in plan_stages
            ],
        }

        backend = "vfg" if use_vfg else "animejanai"
        device = self.device or cuda_device(backend)
        issue = backend_issue(backend, device)
        if issue:
            stage.update(backend="unavailable", error=issue, preflight_blocked=True)
            return clip, stage
        stage["device"] = {"ordinal": device.ordinal, "name": device.name}

        paths = [model_path(model.kind, model.model) for model in plan_stages]
        for model, path in zip(plan_stages, paths):
            if not path.is_file():
                stage.update(backend="unavailable", error=f"缺少模型 {model.label}", preflight_blocked=True)
                return clip, stage
        if clip.format.id not in (vs.YUV420P8, vs.YUV420P10) or clip.fps <= 0 or clip.width % 2 or clip.height % 2:
            stage.update(backend="unavailable", error="需要宽高为偶数的 8-bit 或 10-bit YUV420 和已知帧率")
            return clip, stage

        plan = Plan("libaji", "", tuple(plan_stages), ratio)
        content = render_slots({1: ("Frelio PotPlayer", plan)}, reuse_held_frames=self.reuse_duplicates)
        key = sha256(content.encode("utf-8")).hexdigest()[:16]
        config = STATE / "libaji-configs" / f"{key}.conf"
        try:
            if not config.exists():
                config.parent.mkdir(parents=True, exist_ok=True)
                atomic_text(config, content)
            log = self.log_path("libaji", index)
            model_dir, rife_dir = graph_model_dirs(plan_stages, paths)
        except OSError as error:
            stage.update(backend="unavailable", error=str(error), preflight_blocked=True)
            return clip, stage
        options = {
            "library": str(INFERENCE / "aji.dll"), "config": str(config),
            "models": str(model_dir), "rife": str(rife_dir),
            "device": device.ordinal,
            "stats": str(log), "ratio_num": ratio.numerator, "ratio_den": ratio.denominator,
            "reuse_duplicates": self.reuse_duplicates,
        }
        if "rife" in model_ids:
            options["rife_code"] = plan_stages[0].code
        if model_names:
            options.update(upscale=model_names, spatial_scale=scale)
        temporal_radius = 3 * sum(model.kind == "temporalfix" for model in plan_stages)
        if temporal_radius:
            options["temporal_radius"] = temporal_radius
            stage["temporal_radius"] = temporal_radius
        elif self.reuse_duplicates and ratio == 1 and scale > 1:
            stage["held_lookahead"] = 2
        if use_vfg:
            options["vfg"] = str(NVIDIA_VFG)
            options["vfg_mode"] = VFG_SDK_MODES[mode]
        if use_vfg or temporal_radius:
            options["probe"] = self.probe
        source = self.detect_cuts(clip, scene) if ratio != 1 else clip
        terminal_motion = terminal and not model_nodes and ratio > 1
        negotiated = self.packed == clip.format.bits_per_sample
        share_requested = share and os.getenv("FRELIO_SURFACES", "1" if negotiated else "0") == "1"
        if (share_requested or (terminal_motion and negotiated)) and self.surface_compatible is None:
            # Validate before allocating the upstream cache, once per graph.
            try:
                self.surface_compatible = self.native_plugin().SurfaceVersion() == SURFACE_ABI
            except (vs.Error, OSError, AttributeError):
                self.surface_compatible = False
        packed = terminal_motion and negotiated and self.surface_compatible
        if terminal_motion and negotiated and not packed:
            stage["delivery_issue"] = ABI_MISMATCH_NOTE
        if packed:
            options["packed"] = 5
            if use_vfg:
                parallel = self.settings.get("vfg_parallel", DEFAULTS["vfg_parallel"])
                options["vfg_parallel"] = VFG_PARALLEL_MODES[parallel]
                stage["vfg_parallel"] = parallel
        if share_requested and self.surface_compatible:
            options["share_output"] = 1
        try:
            output = self.native_plugin().Native(source, **options)
        except (vs.Error, OSError, AttributeError) as error:
            stage.update(backend="unavailable", error=str(error), log=log.name, preflight_blocked=True)
            return clip, stage
        if terminal_motion:
            stage["gpu_delivery"] = self.gpu_delivery
        if packed:
            stage["terminal_depth"] = self.packed
            stage.update(output={**before, "fps": float(output.fps)}, log=log.name)
        else:
            stage.update(output=clip_info(output), log=log.name)
        return output, stage

    def shader(self, clip, spec):
        shader = self.path(spec["file"])
        if not shader.is_file():
            raise FileNotFoundError(f"找不到着色器文件 {shader}")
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
            **spec.get("args", {}), "shader": str(shader),
        }
        output = op(input16, **args)
        return self.core.resize.Bicubic(output, format=source_format.id), "Vulkan / vs-placebo"

    def plugin(self, clip, spec):
        namespace, function = spec["filter"].split(".", 1)
        operation = getattr(getattr(self.core, namespace), function)
        return operation(clip, **spec.get("args", {})), spec["filter"]

    def build(self, clip, refresh, profile=None):
        if not clip.format or not clip.width or not clip.height:
            raise ValueError("The pipeline needs a constant-size, constant-format input")

        source_params = dict(width=clip.width, height=clip.height, fps=float(clip.fps),
                             player="potplayer", override=profile)
        depth = clip.format.bits_per_sample
        pipe, reason = select_pipeline(self.document, bit_depth=depth, **source_params)
        profile_id = pipe["id"] if pipe is not None else "original"
        nodes = nodes_for_player(pipe, "potplayer") if pipe is not None else []
        self.surface_compatible = None
        self.device = None
        if any(n["node"] in MODEL_NODES or n["node"] in {"rife", "vfg"} for n in nodes):
            wants_vfg = any(n["node"] == "vfg" for n in nodes)
            backend = "vfg" if wants_vfg and not backend_issue("vfg") else "animejanai"
            self.device = cuda_device(backend)
        elif any(n["node"] == "vsr" and n.get("source") == "streaming" for n in nodes):
            self.device = cuda_device("vsr_streaming")

        original = clip
        stages = []
        i = 0

        while i < len(nodes):
            spec = nodes[i]
            kind = spec["node"]
            before = clip_info(clip)

            if kind in VSR_NODE_LABELS:
                clip, stage = self.video_super_res(clip, spec, i)
                stages.append(stage)
            elif kind in {"rife", "vfg"} or kind in MODEL_NODES:
                motion = spec if kind in {"rife", "vfg"} else None
                start = i + 1 if motion else i
                end = start
                if kind != "vfg" or not backend_issue("animejanai", self.device):
                    while (end < len(nodes) and end - start < MAX_SLOT_MODELS
                           and nodes[end]["node"] in MODEL_NODES):
                        end += 1
                if motion and any(node["node"] == "temporalfix" for node in nodes[start:end]):
                    end = start
                next_motion = end < len(nodes) and nodes[end]["node"] in {"rife", "vfg"}
                if next_motion and os.getenv("FRELIO_SURFACES") != "1":
                    next_motion = end + 1 == len(nodes) and rife_ratio(nodes[end], float(clip.fps), refresh) > 1
                clip, stage = self.native(clip, motion, nodes[start:end], refresh, i,
                                          terminal=end == len(nodes), share=next_motion)
                if stage and stage.get("error") and end - i > 1:
                    # One unavailable backend or missing model should not disable its neighbours.
                    for index in range(i, end):
                        node = nodes[index]
                        is_model = node["node"] in MODEL_NODES
                        clip, part = self.native(clip, None if is_model else node, [node] if is_model else [],
                                                 refresh, f"{i}-{index}")
                        if part:
                            stages.append(part)
                elif stage:
                    stages.append(stage)
                i = end - 1
            else:
                log = self.log_path(kind, i) if kind == "rifecpp" else None
                operation = {"depth8": self.depth8, "resize": self.resize, "crop": self.crop,
                             "shader": self.shader, "vs": self.plugin,
                             "rifecpp": partial(self.rifecpp, refresh=refresh, log=log)}[kind]
                try:
                    output, backend = operation(clip, spec)
                    if (not isinstance(output, vs.VideoNode) or not output.format or not output.width
                            or not output.height or output.fps <= 0):
                        raise ValueError("节点需要输出固定尺寸和格式、帧率已知的单路视频")
                except (vs.Error, OSError, AttributeError, KeyError, TypeError, ValueError) as error:
                    stages.append({"node": kind, "backend": "unavailable", "input": before, "output": before,
                                   "error": str(error), "preflight_blocked": True})
                else:
                    if output is not clip:
                        clip = output
                        stages.append({"node": kind, "backend": backend, "input": before, "output": clip_info(clip)})
                        if log:
                            stages[-1]["log"] = log.name
            i += 1

        source_radius = 0
        for stage in stages:
            lookahead = stage.get("temporal_radius") or stage.get("held_lookahead")
            if lookahead and not stage.get("error"):
                source_radius += math.ceil(lookahead * float(original.fps) / stage["input"]["fps"])
        disconnect = clip is original and all(stage.get("preflight_blocked") for stage in stages)
        if disconnect and self.probe:
            # A disconnect during DirectShow negotiation vetoes every decoder format.
            # Offer passthrough for this candidate if another depth could use a different pipeline.
            for other_depth in RULE_BIT_DEPTHS:
                if other_depth != depth:
                    other, _ = select_pipeline(self.document, bit_depth=other_depth, **source_params)
                    other_nodes = nodes_for_player(other, "potplayer") if other else []
                    converts = other_depth == 10 and any(node["node"] == "depth8" for node in other_nodes)
                    if other_nodes and (other is not pipe or converts):
                        disconnect = False
                        break
        return clip, {
            "profile": profile_id,
            "reason": reason,
            "input": clip_info(original),
            "output": stages[-1]["output"] if stages and stages[-1].get("terminal_depth") else clip_info(clip),
            "refresh": refresh,
            "stages": stages,
            "source_radius": source_radius,
            "pass_through": clip is original,
            "disconnect": disconnect,
        }


def run(clip, refresh=60.0, config=None, profile=None, *, probe=False, packed=0):
    try:
        doc = read_document(config)
    except (OSError, ValueError, TypeError, AttributeError, KeyError, OverflowError) as error:
        # A broken user file must not turn the playback script into an error overlay.
        stream = clip_info(clip)
        return clip, {
            "profile": "original", "reason": "个人规则读取失败", "error": str(error),
            "input": stream, "output": stream, "refresh": refresh, "stages": [],
            "source_radius": 0, "pass_through": True, "disconnect": True,
        }
    base = Path(config).parent if config else HERE
    return Runner(doc, base, probe=probe, packed=packed).build(clip, refresh, profile)
