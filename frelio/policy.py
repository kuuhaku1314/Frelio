"""Portable playback rules and mpv-AnimeJaNai compiler."""

from dataclasses import dataclass
from fractions import Fraction
import json
import math
from pathlib import Path
import re

from frelio.engine import BACKEND_LABELS, FACTORY_RULES, backend_issue, model_path


MODES = {"auto": "自动", "original": "原画", "rife": "只插帧", "upscale": "只超分", "both": "双增强"}
RESERVED_PIPELINE_IDS = {"auto", "original"}
VFG_PARALLEL_MODES = {"auto": 0, "single": 1, "dual": 2}
DEFAULTS = {
    "rife": "rife425", "upscale": "performance", "reuse_duplicates": True,
    "interpolation": {"node": "rife"}, "gpu_delivery": True, "vfg_parallel": "auto",
}
DEFAULT_TARGET_FPS = 60
MIN_TARGET_FPS, MAX_TARGET_FPS = 15, 240
INTERPOLATION_FACTORS = (2, 2.5, 4)
DEFAULT_VFG_MODE = "medium"
VFG_MODE_LABELS = {"low": "低（Low）", "medium": "中（Medium）", "high": "高（High）"}
DEFAULT_RIFECPP_LEVEL = "quality"
RIFECPP_LEVEL_LABELS = {"smooth": "流畅", "balanced": "平衡", "quality": "画质"}
DEFAULT_VSR_QUALITY = "high"
VSR_QUALITY_LABELS = {"low": "低（Low）", "medium": "中（Medium）", "high": "高（High）", "ultra": "极高（Ultra）"}
DEFAULT_VSR_SOURCE = "standard"
VSR_SOURCE_LABELS = {"standard": "普通片源", "high_bitrate": "高码率片源", "streaming": "串流转码前"}
VSR_STREAMING_QUALITIES = {key: VSR_QUALITY_LABELS[key] for key in ("medium", "ultra")}
VSR_NODE_LABELS = {"vsr": "NVIDIA VSR 超分", "vsr_denoise": "NVIDIA VSR 降噪", "vsr_deblur": "NVIDIA VSR 去模糊"}
VSR_DEFAULT_QUALITY = {"vsr": DEFAULT_VSR_QUALITY, "vsr_denoise": "medium", "vsr_deblur": "medium"}

RESOLUTIONS = ((854, 480), (1280, 720), (1920, 1080), (2560, 1440), (3840, 2160))
SD_SIZE = (1280, 720)
RIFE_PLAYERS = {
    "all": frozenset({"mpv", "potplayer"}),
    "mpv": frozenset({"mpv"}),
    "potplayer": frozenset({"potplayer"}),
}

NUMERIC_RULE_FIELDS = {
    "width_min", "width_max", "height_min", "height_max",
    "fps_min", "fps_max",
}
RULE_BIT_DEPTHS = (8, 10)

MODEL_NODES = {"restore", "upscale", "temporalfix"}
MOTION_NODES = {"rife", "vfg", "rifecpp"}
DEFAULT_REPAIR_MODELS = {"restore": "deh264", "temporalfix": "s1"}
MAX_SLOT_MODELS = 4
POTPLAYER_OPERATIONS = {
    "resize": "尺寸缩放", "crop": "画面裁剪", "shader": "vs-placebo 着色器",
    "vs": "自定义 VapourSynth", **VSR_NODE_LABELS,
}
ALLOWED_NODE_KINDS = MODEL_NODES | POTPLAYER_OPERATIONS.keys() | MOTION_NODES | {"depth8"}


@dataclass(frozen=True)
class Source:
    width: int
    height: int
    fps: float
    refresh: float
    bit_depth: int | None = None


@dataclass(frozen=True)
class Plan:
    profile: str
    reason: str
    stages: tuple
    ratio: Fraction = Fraction(1)


@dataclass(frozen=True)
class Stage:
    kind: str
    model: str
    label: str
    code: int = 0
    scene: float = 0.15


def rife_filename(code):
    if code == 4262:
        return "rife_v4.26_heavy.onnx"
    digits = str(code)
    suffix = "_lite" if len(digits) == 4 else ""
    return f"rife_v{digits[0]}.{digits[1:3]}{suffix}.onnx"


def registered_filename(kind, model):
    return rife_filename(int(model["code"])) if kind == "rife" else model["file"]


def resolve_rife(spec, models, settings):
    key = spec.get("model", settings.get("rife", DEFAULTS["rife"]))
    return key, models.get(key)


def vsr_default_quality(kind, source=DEFAULT_VSR_SOURCE):
    return "medium" if kind == "vsr" and source == "streaming" else VSR_DEFAULT_QUALITY[kind]


def vsr_quality_options(source):
    return VSR_STREAMING_QUALITIES if source == "streaming" else VSR_QUALITY_LABELS


def upscale_model_key(key, width, height, settings):
    if key == "source" and width <= SD_SIZE[0] and height <= SD_SIZE[1]:
        return "sd"
    if key == "source":
        return settings.get("upscale", DEFAULTS["upscale"])
    return key


def resolve_model(spec, models, width, height, settings):
    kind = spec["node"]
    if kind in DEFAULT_REPAIR_MODELS:
        key = spec.get("model", DEFAULT_REPAIR_MODELS[kind])
    else:
        key = upscale_model_key(spec.get("model", "source"), width, height, settings)
    return key, models[kind].get(key)


def interpolation_players(node):
    if node["node"] in {"vfg", "rifecpp"}:
        return RIFE_PLAYERS["potplayer"]
    if node["node"] == "rife":
        return RIFE_PLAYERS.get(node.get("player", "all"))
    return frozenset()


def nodes_for_player(pipe, player):
    return [
        node for node in pipe["nodes"]
        if node.get("enabled", True)
        and (node["node"] not in MOTION_NODES or player in interpolation_players(node))
    ]


def mpv_required_operation(node, width=None, height=None):
    """Return the PotPlayer-only operation that mpv would need for this input."""
    kind = node["node"]
    if kind == "resize" and width is not None and width <= node["width"] and height <= node["height"]:
        return None
    if kind == "crop" and not any(node.get(edge, 0) for edge in ("left", "top", "right", "bottom")):
        return None
    return POTPLAYER_OPERATIONS.get(kind)


def rife_ratio(node, fps, refresh):
    if fps <= 0:
        return Fraction(1)
    if node.get("factor") in INTERPOLATION_FACTORS:
        return Fraction(node["factor"])
    target = node.get("target_fps")
    cap = node.get("max_fps")
    if target is None and cap is not None:
        hz = round(refresh) if abs(refresh - round(refresh)) < 0.02 else refresh
        target = hz / math.ceil(hz / cap) if hz > 0 else cap
        if target < fps * 1.02:
            return Fraction(1)
    if target is None:
        target = DEFAULT_TARGET_FPS
    if target <= fps:
        return Fraction(1)
    return Fraction(min(8, target / fps)).limit_denominator(1001)


def validate_condition_dict(conditions):
    if not isinstance(conditions, dict):
        raise ValueError("规则条件必须是对象")
    for key, value in conditions.items():
        if key == "bit_depth":
            if type(value) is not int or value not in RULE_BIT_DEPTHS:
                raise ValueError("视频位深请选择 8-bit 或 10-bit")
            continue
        if key == "requires_backend":
            if type(value) is not str or value not in BACKEND_LABELS:
                raise ValueError("规则所需后端无效")
            continue
        if (key not in NUMERIC_RULE_FIELDS
                or type(value) not in {float, int}
                or not math.isfinite(value)
                or value < 0):
            raise ValueError(f"无效的规则条件 {key}")
        if key.startswith(("width_", "height_")) and type(value) is not int:
            raise ValueError(f"宽高条件需使用整数：{key}")
    for field in ("width", "height", "fps"):
        lo, hi = conditions.get(f"{field}_min"), conditions.get(f"{field}_max")
        if lo is not None and hi is not None and lo > hi:
            raise ValueError(f"规则上限小于下限：{field}")


def _match_rule(conditions, width, height, fps, bit_depth, player, nodes):
    if "bit_depth" in conditions and conditions["bit_depth"] != bit_depth:
        return False, ""
    fields = {"width": width, "height": height, "fps": fps}
    for key, value in conditions.items():
        if key not in NUMERIC_RULE_FIELDS:
            continue
        field, boundary = key.rsplit("_", 1)
        actual = fields[field]
        # DirectShow expresses a frame period in 100 ns ticks. Adjacent rounded
        # periods can put the same nominal rate on either side of an inclusive limit.
        if field == "fps" and actual > 0 and value > 0 and abs(1 / actual - 1 / value) <= 1e-7:
            continue
        if (boundary == "min" and actual < value) or (boundary == "max" and actual > value):
            return False, ""
    if required := conditions.get("requires_backend"):
        if required in {"vfg", "vsr", "rifecpp"} and player != "potplayer":
            return False, f"{BACKEND_LABELS[required]} 仅支持 PotPlayer"
        if required == "vsr" and any(node["node"] == "vsr" and node.get("enabled", True)
                                     and node.get("source") == "streaming" for node in nodes):
            required = "vsr_streaming"
        if issue := backend_issue(required):
            return False, issue
    return True, ""


def format_rule_conditions(conditions):
    parts = []

    w_min, w_max = conditions.get("width_min"), conditions.get("width_max")
    h_min, h_max = conditions.get("height_min"), conditions.get("height_max")
    for label, lo, hi in (("宽", w_min, w_max), ("高", h_min, h_max)):
        if lo is not None and hi is not None:
            parts.append(f"{label} {lo}–{hi}")
        elif lo is not None:
            parts.append(f"{label} ≥ {lo}")
        elif hi is not None:
            parts.append(f"{label} ≤ {hi}")

    def _num(v):
        return str(int(v)) if int(v) == v else str(v)

    f_min, f_max = conditions.get("fps_min"), conditions.get("fps_max")
    if f_min is not None and f_max is not None:
        end = "至低于 58" if f_max == 57.999 else f"至 {_num(f_max)}"
        parts.append(f"{_num(f_min)} {end} fps")
    elif f_min is not None:
        parts.append(f"≥ {_num(f_min)} fps")
    elif f_max is not None:
        parts.append("< 58 fps" if f_max == 57.999 else f"≤ {_num(f_max)} fps")

    if depth := conditions.get("bit_depth"):
        parts.append(f"{depth}-bit")
    if required := conditions.get("requires_backend"):
        parts.append(f"{BACKEND_LABELS[required]} 可用")
    return " · ".join(parts) if parts else "匹配所有视频"


def enabled_rules(pipe):
    if not pipe.get("rules_enabled", True):
        return []
    return [rule for rule in pipe.get("rules", []) if rule.get("enabled", True)]


def select_pipeline(document, *, width, height, fps, bit_depth=None, player="potplayer", override=None):
    """Unified matching engine shared by all playback frontends.

    - Global disabled (`enabled=False`) without manual override -> inactive (passthrough).
    - Manual override (`override` or `active_pipeline != "auto"`) -> find pipeline by id or passthrough.
    - Auto match -> scan enabled pipelines top-to-bottom. A pipeline with no enabled rules
      accepts every input. Otherwise at least one enabled rule must match.
    """
    pipelines = document.get("pipelines", [])
    requested = override if override is not None else document.get("active_pipeline", "auto")

    if override is None and not document.get("enabled", True):
        return None, "增强已关闭"

    if requested == "original":
        return None, "手动选择"

    if requested and requested != "auto":
        pipe = next((p for p in pipelines if p["id"] == requested), None)
        if pipe is not None:
            return pipe, "手动选择"
        return None, f"未找到流程 {requested}，原画直通"

    skipped = ""
    for pipe in pipelines:
        if not pipe.get("enabled", True):
            continue
        rules = enabled_rules(pipe)
        if not rules:
            return pipe, skipped + "匹配所有视频"
        issue = ""
        for rule in rules:
            conditions = rule.get("if", {})
            matches, unavailable = _match_rule(conditions, width, height, fps, bit_depth, player, pipe["nodes"])
            if matches:
                return pipe, skipped + (rule.get("name") or format_rule_conditions(conditions))
            issue = unavailable or issue
        if issue:
            skipped = f"跳过「{pipe.get('name') or pipe['id']}」（{issue}），"
    return None, skipped + "未匹配规则"


class Policy:
    """Validates the unified pipeline document and compiles plans for the mpv frontend."""

    def __init__(self, path):
        self.source_bytes = path.read_bytes()
        self.document = json.loads(self.source_bytes.decode("utf-8-sig"))
        if self.document.get("schema_version") != 4:
            raise ValueError("规则文件需要使用 schema_version 4")
        template = self.document if path == FACTORY_RULES else json.loads(FACTORY_RULES.read_text(encoding="utf-8-sig"))
        self.personal_models = {} if path == FACTORY_RULES else self.document.get("models", {})
        if not isinstance(self.personal_models, dict):
            raise ValueError("个人模型登记必须是对象")
        self.models = {}
        for kind, factory in template["models"].items():
            personal = self.personal_models.get(kind, {})
            if not isinstance(personal, dict):
                raise ValueError(f"{kind} 的模型登记必须是对象")
            self.models[kind] = {**factory, **personal}
        self.document["models"] = self.models
        self.pipelines = self.document["pipelines"]
        self.validate()

    def validate(self):
        for kind in ("rife", "upscale", *DEFAULT_REPAIR_MODELS):
            for key, model in self.models[kind].items():
                if not key or not isinstance(model["label"], str) or not model["label"].strip():
                    raise ValueError("模型必须有标识和名称")
                if kind == "rife":
                    if not re.fullmatch(r"[1-9]\d\d1?|4262", str(model["code"])):
                        raise ValueError(f"{key} 的 RIFE 版本码无效")
                else:
                    file = model["file"]
                    if not re.fullmatch(r"[^/\\:\r\n]+\.onnx", file) or Path(file).name != file:
                        raise ValueError(f"{key} 应使用模型目录中的 ONNX 文件名")
        if not {"sd", DEFAULTS["upscale"]} <= self.models["upscale"].keys() or not self.models["rife"]:
            raise ValueError("模型表需要保留默认超分模型和至少一个插帧模型")

        if not isinstance(self.pipelines, list):
            raise ValueError("pipelines 必须是数组")

        self.document.setdefault("enabled", True)
        if not isinstance(self.document["enabled"], bool):
            raise ValueError("视频增强开关必须为布尔值")

        seen = set()
        for pipe in self.pipelines:
            if not isinstance(pipe, dict):
                raise ValueError("流程项格式无效")
            pid = pipe.get("id")
            if not isinstance(pid, str) or not pid.strip() or pid in RESERVED_PIPELINE_IDS or pid in seen:
                raise ValueError(f"无效或重复的流程标识：{pid!r}")
            seen.add(pid)
            pipe.setdefault("name", MODES.get(pid, pid))
            if not isinstance(pipe["name"], str):
                raise ValueError(f"流程 {pid} 的名称必须是文本")
            pipe.setdefault("enabled", True)
            pipe.setdefault("rules_enabled", True)
            pipe.setdefault("rules", [])
            pipe.setdefault("nodes", [])
            if not isinstance(pipe["enabled"], bool) or not isinstance(pipe["rules_enabled"], bool):
                raise ValueError(f"流程 {pid} 的启用开关必须为布尔值")
            if not isinstance(pipe["rules"], list) or not isinstance(pipe["nodes"], list):
                raise ValueError(f"流程 {pid} 的规则或节点列表格式无效")

            motion_players = set()
            for node in pipe["nodes"]:
                if not isinstance(node, dict) or node.get("node") not in ALLOWED_NODE_KINDS:
                    raise ValueError(f"流程 {pid} 包含未知节点 {node!r}")
                node.setdefault("enabled", True)
                kind = node["node"]
                if not isinstance(node["enabled"], bool):
                    raise ValueError(f"流程 {pid} 的节点开关必须为布尔值")
                if kind in {"shader", "vs"} and not isinstance(node.get("args", {}), dict):
                    raise ValueError(f"流程 {pid} 的节点参数 args 必须是对象")
                if kind in MOTION_NODES:
                    players = interpolation_players(node)
                    if players is None:
                        raise ValueError(f"流程 {pid} 包含无效的 RIFE 播放器选项")
                    if node["enabled"]:
                        if players & motion_players:
                            raise ValueError(f"流程 {pid} 中，每个播放器只能启用一个插帧节点（RIFE 或 VFG）")
                        motion_players.update(players)
                    if kind == "rife":
                        model_key = node.get("model", DEFAULTS["rife"])
                        if not isinstance(model_key, str) or not model_key.strip():
                            raise ValueError(f"流程 {pid} 的 RIFE 模型标识无效")
                    elif kind == "rifecpp":
                        level = node.get("level", DEFAULT_RIFECPP_LEVEL)
                        if not isinstance(level, str) or level not in RIFECPP_LEVEL_LABELS:
                            raise ValueError(f"流程 {pid} 的 RIFE Vulkan 档位须为 smooth、balanced 或 quality")
                    else:
                        mode = node.get("mode", DEFAULT_VFG_MODE)
                        if not isinstance(mode, str) or mode not in VFG_MODE_LABELS:
                            raise ValueError(f"流程 {pid} 的 VFG 模型档位须为 low、medium 或 high")
                    factor = node.get("factor")
                    if factor is not None and (type(factor) not in (int, float) or factor not in INTERPOLATION_FACTORS):
                        raise ValueError(f"流程 {pid} 的固定插帧倍率仅支持 2×、2.5× 或 4×")
                    if "max_fps" in node and node["max_fps"] is not None:
                        if factor is not None:
                            raise ValueError(f"流程 {pid} 的固定倍率和帧率上限不能同时使用")
                        if type(node["max_fps"]) not in (int, float) or not (MIN_TARGET_FPS <= node["max_fps"] <= MAX_TARGET_FPS):
                            raise ValueError(f"流程 {pid} 的帧率上限需在 15–240 之间")
                    target = node.get("target_fps")
                    if target is not None:
                        if type(target) is not int or not MIN_TARGET_FPS <= target <= MAX_TARGET_FPS:
                            raise ValueError(f"流程 {pid} 的固定帧率需为 15–240 的整数")
                        if node.get("factor") is not None or node.get("max_fps") is not None:
                            raise ValueError(f"流程 {pid} 的固定帧率只能单独使用")
                    scene = node.get("scene", 0.15)
                    if scene is not None and (type(scene) not in (float, int) or not 0 < scene <= 1):
                        raise ValueError(f"流程 {pid} 的切镜阈值需在 (0, 1] 之间")
                elif kind == "upscale":
                    model_key = node.get("model", "source")
                    if not isinstance(model_key, str) or not model_key.strip():
                        raise ValueError(f"流程 {pid} 的超分模型标识无效")
                elif kind in VSR_NODE_LABELS:
                    source = node.get("source", DEFAULT_VSR_SOURCE)
                    if kind == "vsr":
                        if not isinstance(source, str) or source not in VSR_SOURCE_LABELS:
                            raise ValueError(f"流程 {pid} 的 VSR 片源类型须为 standard、high_bitrate 或 streaming")
                    elif "source" in node:
                        raise ValueError(f"流程 {pid} 的片源类型仅适用于 VSR 超分节点")
                    quality = node.get("quality", vsr_default_quality(kind, source))
                    options = vsr_quality_options(source)
                    if not isinstance(quality, str) or quality not in options:
                        raise ValueError(f"流程 {pid} 的 VSR 画质档位可选 {'、'.join(options)}")
                elif kind in DEFAULT_REPAIR_MODELS:
                    key = node.get("model", DEFAULT_REPAIR_MODELS[kind])
                    if not isinstance(key, str) or not key.strip():
                        raise ValueError(f"流程 {pid} 的修复模型标识无效")
                elif kind == "resize":
                    if any(type(node.get(key)) is not int or node[key] <= 0 for key in ("width", "height")):
                        raise ValueError(f"流程 {pid} 的缩放宽高必须为正整数")
                    if node.get("method", "spline36") not in ("spline36", "bicubic", "lanczos"):
                        raise ValueError(f"流程 {pid} 的缩放算法无效")
                elif kind == "crop":
                    for edge in ("left", "top", "right", "bottom"):
                        val = node.get(edge, 0)
                        if type(val) is not int or val < 0:
                            raise ValueError(f"流程 {pid} 的裁剪值不能为负数")
                elif kind == "shader":
                    path = node.get("file", "")
                    if not isinstance(path, str) or (node["enabled"] and not path.strip()):
                        raise ValueError(f"流程 {pid} 的着色器节点缺少文件路径")
                elif kind == "vs":
                    name = node.get("filter", "")
                    if name or node["enabled"]:
                        parts = name.split(".") if isinstance(name, str) else []
                        if len(parts) != 2 or not all(part.isidentifier() for part in parts):
                            raise ValueError(f"流程 {pid} 的 VapourSynth 滤镜需填写 命名空间.函数，例如 std.PlaneStats")

            for rule in pipe["rules"]:
                if not isinstance(rule, dict) or not isinstance(rule.get("name", ""), str):
                    raise ValueError(f"流程 {pid} 包含无效规则")
                rule.setdefault("enabled", True)
                if not isinstance(rule["enabled"], bool):
                    raise ValueError(f"流程 {pid} 的规则开关必须为布尔值")
                validate_condition_dict(rule.get("if", {}))

        active = self.document.get("active_pipeline", "auto")
        if active not in {"auto", "original"} and active not in seen:
            self.document["active_pipeline"] = "auto"

    def resolve(self, source, mode, settings):
        override = None if mode == "auto" else mode
        pipe, reason = select_pipeline(
            self.document,
            width=source.width,
            height=source.height,
            fps=source.fps,
            bit_depth=source.bit_depth,
            player="mpv",
            override=override,
        )
        if pipe is None:
            return Plan("original", reason, (), Fraction(1))

        enabled_nodes = nodes_for_player(pipe, "mpv")
        stages, skipped = [], []
        ratio = Fraction(1)
        width, height = source.width, source.height
        depth = source.bit_depth

        for node in enabled_nodes:
            kind = node["node"]
            if kind == "depth8":
                if depth == 10:
                    stages.append(Stage("depth8", "", "10-bit 转 8-bit"))
                    depth = 8
            elif kind == "rife":
                if source.fps <= 0:
                    skipped.append("无法读取源帧率，跳过插帧")
                    continue
                target_ratio = rife_ratio(node, source.fps, source.refresh)
                if target_ratio == 1:
                    skipped.append("源帧率已够，跳过插帧")
                    continue
                key, model = resolve_rife(node, self.models["rife"], settings)
                if model is None:
                    skipped.append(f"缺少模型登记 {key}")
                    continue
                code = int(model["code"])
                if not model_path("rife", rife_filename(code)).is_file():
                    skipped.append(f"缺少 {model['label']}")
                    continue
                ratio = target_ratio
                stages.append(Stage("rife", rife_filename(code), model["label"], code, node.get("scene") or 0.15))
            elif kind in MODEL_NODES:
                key, model = resolve_model(node, self.models, width, height, settings)
                if model is None:
                    skipped.append(f"缺少模型登记 {key}")
                    continue
                if not model_path(kind, model["file"]).is_file():
                    skipped.append(f"缺少 {model['label']}")
                    continue
                stages.append(Stage(kind, model["file"], model["label"]))
                if kind == "upscale":
                    width *= 2
                    height *= 2
            elif operation := mpv_required_operation(node, width, height):
                return Plan(pipe["id"], f"{reason} · mpv 无法执行「{operation}」，已原画直通", ())

        if skipped:
            reason += " · " + " · ".join(skipped)
        return Plan(pipe["id"], reason, tuple(stages), ratio)
