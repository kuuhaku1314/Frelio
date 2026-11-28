"""Translate the playback plan and the upstream statistics format."""

from pathlib import Path


def render_slots(plans):
    lines = ["[global]", "config_version=3", "backend=TensorRT", "logging=yes",
             "native=on", "reuse_held_frames=yes"]
    for slot, (token, plan) in plans.items():
        lines += ["", f"[slot_{slot}]", f"profile_name={token}"]
        upscalers = [stage for stage in plan.stages if stage.kind == "upscale"]
        motion = next((stage for stage in plan.stages if stage.kind == "rife"), None)
        lines.append(f"chain_1_upscale={'yes' if upscalers else 'no'}")
        for count, stage in enumerate(upscalers, 1):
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


def stage_backends(plan, stats, failed):
    backends = []
    for stage in plan.stages if plan else ():
        model = Path(stage.model).stem
        applied = (f"RIFE v{stage.code} Interpolation" in stats if stage.kind == "rife"
                   else f"Applied Model: {model};" in stats)
        if failed:
            backend = "failed"
        elif f"Native kernels: {model} (" in stats:
            backend = "cuda-native"
        elif applied:
            backend = "unavailable"
        elif "Engine build FAILED" in stats or "No Chains Activated" in stats:
            backend = "inactive"
        else:
            backend = "pending"
        backends.append(backend)
    return tuple(backends)
