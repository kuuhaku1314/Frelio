"""Translate the playback plan and the upstream statistics format."""

from collections import Counter
from pathlib import Path

from policy import MAX_SLOT_MODELS, MODEL_NODES


def native_groups(stages):
    """Partition an ordered plan into slots. RIFE can only be first or last in a slot."""
    start = 0
    spatial_count = 0
    for index, stage in enumerate(stages):
        if stage.kind == "rife":
            split = index > start and index + 1 < len(stages)
        else:
            split = spatial_count == MAX_SLOT_MODELS
        if split:
            yield stages[start:index]
            start, spatial_count = index, 0
        if stage.kind in MODEL_NODES:
            spatial_count += 1
        elif any(s.kind == "temporalfix" for s in stages[index + 1:index + 1 + MAX_SLOT_MODELS]):
            # A slot containing a temporal model would move RIFE behind that model.
            yield stages[start:index + 1]
            start, spatial_count = index + 1, 0
    if start < len(stages):
        yield stages[start:]

def render_slots(plans, *, reuse_held_frames=True):
    lines = ["[global]", "config_version=3", "backend=TensorRT", "logging=yes",
             "native=on", f"reuse_held_frames={'yes' if reuse_held_frames else 'no'}"]
    for slot, (token, plan) in plans.items():
        lines += ["", f"[slot_{slot}]", f"profile_name={token}"]
        spatial = [stage for stage in plan.stages if stage.kind in MODEL_NODES]
        motion = next((stage for stage in plan.stages if stage.kind == "rife"), None)
        if any(len(group) < len(plan.stages) for group in native_groups(plan.stages)):
            raise ValueError("此节点顺序需要多个原生滤镜")
        lines.append(f"chain_1_upscale={'yes' if spatial else 'no'}")
        for count, stage in enumerate(spatial, 1):
            lines.append(f"chain_1_model_{count}_name={Path(stage.model).stem}")
        if motion:
            lines += [
                "chain_1_rife=yes", f"chain_1_rife_model={motion.code}",
                f"chain_1_rife_factor_numerator={plan.ratio.numerator}",
                f"chain_1_rife_factor_denominator={plan.ratio.denominator}",
                f"chain_1_rife_scene_detect_threshold={motion.scene:.5f}",
                f"chain_1_rife_before_upscale={'yes' if plan.stages[0] == motion else 'no'}",
            ]
    return "\n".join(lines) + "\n"


def native_kernels(stats):
    """Count complete kernel records. Model names may themselves contain parentheses."""
    counts = Counter()
    for line in stats.splitlines():
        _, marker, record = line.partition("Native kernels: ")
        if not marker or not record.endswith(")"):
            continue
        depth = 0
        for index in range(len(record) - 1, 0, -1):
            if record[index] == ")":
                depth += 1
            elif record[index] == "(":
                depth -= 1
                if depth == 0:
                    if record[index - 1] == " ":
                        counts[record[:index - 1]] += 1
                    break
    return counts


def stage_backends(stages, stats):
    backends = []
    kernels = native_kernels(stats)
    occurrences = Counter()
    for stage in stages:
        model = Path(stage.model).stem
        # Each use of a model writes its own kernel and application records.
        occurrences[model] += 1
        if stage.kind == "rife":
            applied = f"RIFE v{stage.code} Interpolation"
        elif stage.kind == "temporalfix":
            applied = f"Applied Temporal Model: {model} ("
        else:
            applied = f"Applied Model: {model};"
        if kernels[model] >= occurrences[model]:
            backend = "cuda-native"
        elif stats.count(applied) >= occurrences[model]:
            backend = "unavailable"
        elif "Engine build FAILED" in stats or "No Chains Activated" in stats:
            backend = "inactive"
        else:
            backend = "pending"
        backends.append(backend)
    return tuple(backends)
