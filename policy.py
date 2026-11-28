"""Unified pipeline catalog (v3) and mpv-AnimeJaNai compiler."""

import copy
from dataclasses import dataclass
from fractions import Fraction
import json
import math
from pathlib import Path
import re

from engine import ASSETS, DATA, MODELS, RIFE


MODES = {"auto": "自动", "original": "原画", "rife": "只插帧", "upscale": "只超分", "both": "双增强"}
DEFAULTS = {
    "rife": "rife425", "upscale": "performance", "volume": 100,
    "screen": None, "folder": "", "sync": "auto",
}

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

ALLOWED_NODE_KINDS = {"rife", "upscale", "resize", "crop", "shader", "vs", "libaji"}


@dataclass(frozen=True)
class Source:
    width: int
    height: int
    fps: float
    refresh: float
    display: str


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


def upscale_model_key(key, width, height, settings):
    if key == "source" and width <= SD_SIZE[0] and height <= SD_SIZE[1]:
        return "sd"
    if key in {"source", "selected"}:
        return settings.get("upscale", DEFAULTS["upscale"])
    return key


def nodes_for_player(pipe, player):
    return [
        node for node in pipe["nodes"]
        if node.get("enabled", True)
        and (node["node"] != "rife" or player in RIFE_PLAYERS[node.get("player", "all")])
    ]


def rife_ratio(node, fps, refresh):
    if fps <= 0:
        return Fraction(1)
    if node.get("factor") in (2, 4):
        return Fraction(node["factor"])
    target = node.get("target_fps")
    if target is None:
        cap = node.get("max_fps") or 150
        hz = round(refresh) if abs(refresh - round(refresh)) < 0.02 else refresh
        target = hz / math.ceil(hz / cap) if hz > 0 else cap
        if target < fps * 1.02:
            return Fraction(1)
    if target <= fps:
        return Fraction(1)
    return Fraction(min(8, target / fps)).limit_denominator(1001)


def _normalize_nodes(nodes):
    """Expand a fused libaji declaration into portable RIFE and upscale nodes."""
    result = []
    for raw in nodes or []:
        spec = copy.deepcopy(raw)
        kind = spec.get("node")
        if kind == "libaji":
            enabled = bool(spec.get("enabled", True))
            result.append({
                "node": "rife",
                "model": spec.get("rife", "selected"),
                "factor": spec.get("factor", 2),
                "scene": spec.get("scene", 0.15),
                "enabled": enabled,
            })
            result.append({
                "node": "upscale",
                "model": spec.get("upscale", "source"),
                "enabled": enabled,
            })
        else:
            spec.setdefault("enabled", True)
            result.append(spec)
    return result


def validate_condition_dict(conditions):
    if not isinstance(conditions, dict):
        raise ValueError("规则条件必须是对象")
    for key, value in conditions.items():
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


def match_conditions(conditions, *, width, height, fps):
    fields = {"width": width, "height": height, "fps": fps}
    for key, value in conditions.items():
        field, boundary = key.rsplit("_", 1)
        actual = fields[field]
        if (boundary == "min" and actual < value) or (boundary == "max" and actual > value):
            return False
    return True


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

    return " · ".join(parts) if parts else "匹配所有视频"


def enabled_rules(pipe):
    if not pipe.get("rules_enabled", True):
        return []
    return [rule for rule in pipe.get("rules", []) if rule.get("enabled", True)]


def select_pipeline(document, *, width, height, fps, override=None):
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

    for pipe in pipelines:
        if not pipe.get("enabled", True):
            continue
        rules = enabled_rules(pipe)
        if not rules:
            return pipe, "匹配所有视频"
        for rule in rules:
            if match_conditions(rule.get("if", {}), width=width, height=height, fps=fps):
                rule_name = rule.get("name") or format_rule_conditions(rule.get("if", {}))
                return pipe, rule_name
    return None, "未匹配规则"


class Policy:
    """Validates the unified pipeline document and compiles plans for the mpv frontend."""

    def __init__(self, path):
        self.document = json.loads(path.read_text(encoding="utf-8-sig"))
        if self.document.get("schema_version") != 3:
            raise ValueError("规则文件需要使用 schema_version 3")
        self.models = self.document["models"]
        self.pipelines = self.document["pipelines"]
        self.validate()

    @property
    def profiles(self):
        result = {"original": []}
        for pipe in self.pipelines:
            result[pipe["id"]] = pipe["nodes"]
        return result

    def validate(self):
        for kind in ("rife", "upscale"):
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
            self.document["enabled"] = True

        seen = set()
        for pipe in self.pipelines:
            if not isinstance(pipe, dict):
                raise ValueError("流程项格式无效")
            pid = pipe.get("id")
            if not isinstance(pid, str) or not pid.strip() or pid == "original" or pid in seen:
                raise ValueError(f"无效或重复的流程标识：{pid!r}")
            seen.add(pid)
            pipe.setdefault("name", MODES.get(pid, pid))
            pipe.setdefault("enabled", True)
            pipe.setdefault("rules_enabled", True)
            pipe.setdefault("rules", [])
            pipe.setdefault("nodes", [])
            if not isinstance(pipe["enabled"], bool) or not isinstance(pipe["rules_enabled"], bool):
                raise ValueError(f"流程 {pid} 的启用开关必须为布尔值")
            if not isinstance(pipe["rules"], list) or not isinstance(pipe["nodes"], list):
                raise ValueError(f"流程 {pid} 的规则或节点列表格式无效")

            pipe["nodes"] = _normalize_nodes(pipe["nodes"])
            rife_players = set()
            for node in pipe["nodes"]:
                if not isinstance(node, dict) or node.get("node") not in ALLOWED_NODE_KINDS:
                    raise ValueError(f"流程 {pid} 包含未知节点 {node!r}")
                node.setdefault("enabled", True)
                kind = node["node"]
                if kind == "rife":
                    players = RIFE_PLAYERS.get(node.get("player", "all"))
                    if players is None:
                        raise ValueError(f"流程 {pid} 包含无效的 RIFE 播放器选项")
                    if node["enabled"]:
                        if players & rife_players:
                            raise ValueError(f"流程 {pid} 中，每个播放器只能启用一个 RIFE 节点")
                        rife_players.update(players)
                    model_key = node.get("model", "selected")
                    if model_key not in self.models["rife"].keys() | {"selected"} and type(model_key) is not int:
                        raise ValueError(f"流程 {pid} 的 RIFE 模型 {model_key!r} 未注册")
                    if "factor" in node and node["factor"] is not None:
                        if type(node["factor"]) is not int or node["factor"] not in (2, 4):
                            raise ValueError(f"流程 {pid} 的固定插帧倍率仅支持 2× 或 4×")
                    if "max_fps" in node and node["max_fps"] is not None:
                        if not (15 <= node["max_fps"] <= 240):
                            raise ValueError(f"流程 {pid} 的帧率上限需在 15–240 之间")
                    target = node.get("target_fps")
                    if target is not None:
                        if type(target) is not int or not 15 <= target <= 240:
                            raise ValueError(f"流程 {pid} 的固定帧率需为 15–240 的整数")
                        if node.get("factor") is not None or node.get("max_fps") is not None:
                            raise ValueError(f"流程 {pid} 的固定帧率只能单独使用")
                    scene = node.get("scene", 0.15)
                    if scene is not None and not (0 < scene <= 1):
                        raise ValueError(f"流程 {pid} 的切镜阈值需在 (0, 1] 之间")
                elif kind == "upscale":
                    model_key = node.get("model", "source")
                    if model_key not in self.models["upscale"].keys() | {"source", "selected"}:
                        raise ValueError(f"流程 {pid} 的超分模型 {model_key!r} 未注册")
                elif kind == "resize":
                    if node.get("width", 0) <= 0 or node.get("height", 0) <= 0:
                        raise ValueError(f"流程 {pid} 的缩放宽高必须大于零")
                elif kind == "crop":
                    for edge in ("left", "top", "right", "bottom"):
                        val = node.get(edge, 0)
                        if type(val) is not int or val < 0:
                            raise ValueError(f"流程 {pid} 的裁剪值不能为负数")
                elif kind == "shader" and not str(node.get("file", "")).strip():
                    raise ValueError(f"流程 {pid} 的着色器节点缺少文件路径")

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
            override=override,
        )
        if pipe is None:
            return Plan("original", reason, (), Fraction(1))

        # Internally adapt the unified node list to mpv's native AnimeJaNai slot constraints:
        # up to 4 upscale nodes + at most 1 rife node placed at start or end.
        enabled_nodes = nodes_for_player(pipe, "mpv")
        stages, skipped = [], []
        ratio = Fraction(1)
        rife_stage = None
        rife_first = True
        upscale_stages = []

        for node in enabled_nodes:
            kind = node["node"]
            if kind == "rife":
                if source.fps <= 0:
                    skipped.append("无法读取源帧率，跳过插帧")
                    continue
                target_ratio = rife_ratio(node, source.fps, source.refresh)
                if target_ratio == 1:
                    skipped.append("源帧率已够，跳过插帧")
                    continue
                key = node.get("model", "selected")
                key = settings["rife"] if key == "selected" else key
                models = self.models["rife"]
                default = models.get(DEFAULTS["rife"]) or next(iter(models.values()))
                model = models.get(key, default)
                code = int(model["code"])
                if not (RIFE / rife_filename(code)).is_file():
                    skipped.append(f"缺少 {model['label']}")
                    continue
                ratio = target_ratio
                rife_stage = Stage("rife", rife_filename(code), model["label"], code, node.get("scene") or 0.15)
                rife_first = len(upscale_stages) == 0
            elif kind == "upscale":
                if len(upscale_stages) >= 4:
                    skipped.append("mpv 最多串联 4 个超分节点")
                    continue
                key = upscale_model_key(node.get("model", "source"), source.width, source.height, settings)
                model = self.models["upscale"].get(key, self.models["upscale"][DEFAULTS["upscale"]])
                if not (MODELS / model["file"]).is_file():
                    skipped.append(f"缺少 {model['label']}")
                    continue
                upscale_stages.append(Stage("upscale", model["file"], model["label"]))
            else:
                # VapourSynth-only nodes (resize/crop/shader/vs) are silently ignored by mpv native slot.
                continue

        if rife_stage is not None:
            stages = ([rife_stage] + upscale_stages) if rife_first else (upscale_stages + [rife_stage])
        else:
            stages = upscale_stages

        if skipped:
            reason += " · " + " · ".join(skipped)
        return Plan(pipe["id"], reason, tuple(stages), ratio)
