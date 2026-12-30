from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from frelio.engine import FACTORY_RULES
from frelio.mpv_direct import depth8_filter, pixel_bit_depth, playback_groups, write_plan
from frelio.policy import (
    DEFAULTS,
    DEFAULT_VFG_MODE,
    DEFAULT_VSR_QUALITY,
    VFG_MODE_LABELS,
    VSR_NODE_LABELS,
    VSR_QUALITY_LABELS,
    Policy,
    Source,
    nodes_for_player,
    select_pipeline,
)


class PipelinePolicyTest(unittest.TestCase):
    def setUp(self):
        self.policy = Policy(FACTORY_RULES)

    def _pipe(self, pid):
        return next(p for p in self.policy.pipelines if p["id"] == pid)

    def test_fps_boundaries_allow_directshow_tick_rounding_without_changing_the_rate(self):
        pro = self._pipe("rtx5090_pro")
        pro["enabled"] = True
        with patch("frelio.policy.backend_issue", return_value=""):
            for limit, ticks in ((24, 416666), (23.976, 417083), (30, 333333)):
                pro["rules"][0]["if"].update(fps_min=limit, fps_max=limit)
                for period, expected in ((ticks, True), (ticks + 1, True), (ticks - 2, False), (ticks + 3, False)):
                    with self.subTest(limit=limit, period=period):
                        pipe, _ = select_pipeline(self.policy.document, width=1920, height=1080,
                                                  fps=10_000_000 / period)
                        self.assertEqual(pipe is pro, expected)

    def test_new_shader_can_be_saved_disabled_and_invalid_node_settings_are_rejected(self):
        pipe = self._pipe("both")
        pipe["nodes"] = [{"node": "shader", "file": "", "enabled": False}]
        self.policy.validate()
        self.assertEqual(nodes_for_player(pipe, "potplayer"), [])
        for invalid in ({"node": "shader", "file": ""}, {"node": "rife", "factor": 2, "max_fps": 60},
                        {"node": "vfg", "scene": True}, {"node": "resize", "width": 960.5, "height": 540},
                        {"node": "resize", "width": 960, "height": 540, "method": "unknown"}):
            pipe["nodes"] = [invalid]
            with self.subTest(node=invalid), self.assertRaises(ValueError):
                self.policy.validate()

    def test_bit_depth_rule_matches_decoder_input_on_both_players(self):
        ten = {"id": "ten", "nodes": [{"node": "upscale"}], "rules": [{"if": {"bit_depth": 10, "width_max": 1920}}]}
        eight = {"id": "eight", "nodes": [], "rules": [{"if": {"bit_depth": 8}}]}
        fallback = {"id": "other", "nodes": [], "rules": []}
        self.policy.pipelines[:] = [ten, eight, fallback]
        self.policy.validate()
        for depth, width, want in [(8, 1920, eight), (10, 1920, ten), (10, 3840, fallback),
                                  (12, 1920, fallback), (None, 1920, fallback)]:
            with self.subTest(depth=depth, width=width):
                pipe, reason = select_pipeline(self.policy.document, width=width, height=1080, fps=24, bit_depth=depth)
                self.assertIs(pipe, want)
                source = Source(width, 1080, 24, 60, depth)
                self.assertEqual(self.policy.resolve(source, "auto", {}).profile, want["id"])
                if depth in (8, 10) and width == 1920:
                    self.assertIn(f"{depth}-bit", reason)
        ten["rules"][0]["enabled"] = False
        self.assertIs(select_pipeline(self.policy.document, width=1920, height=1080, fps=24, bit_depth=8)[0], ten)
        for invalid in ("10", 10.0, True, None, 12):
            ten["rules"][0]["if"]["bit_depth"] = invalid
            with self.assertRaisesRegex(ValueError, "位深"):
                self.policy.validate()

    def test_mpv_component_depth_for_software_and_hardware_formats(self):
        for fmt, depth in (("nv12", 8), ("yuv420p", 8), ("yuvj444p", 8), ("p010", 10),
                           ("p010le", 10), ("yuv420p10le", 10), ("yuv422p10", 10),
                           ("gbrp10", 10), ("p016", 16), ("yuv420p12", 12), ("cuda", None), ("", None)):
            with self.subTest(fmt=fmt):
                self.assertEqual(pixel_bit_depth(fmt), depth)

    def test_mpv_depth_conversion_preserves_order_and_skips_eight_bit(self):
        pipe = self._pipe("both")
        pipe["nodes"] = [{"node": "upscale"}, {"node": "depth8"}, {"node": "depth8"},
                         {"node": "rife", "model": "rife425", "factor": 2}]
        for bits, groups in ((10, [["upscale"], ["depth8"], ["rife"]]), (8, [["upscale", "rife"]])):
            with self.subTest(bits=bits), patch("frelio.policy.model_path") as path:
                path.return_value.is_file.return_value = True
                plan = self.policy.resolve(Source(1920, 1080, 24, 60, bits), pipe["id"], {})
                self.assertEqual([[s.kind for s in g] for g in playback_groups(plan.stages)], groups)
        self.assertEqual(depth8_filter("p010le", "cuda")[0], "scale_cuda=format=nv12")
        self.assertIn("yuv422p", depth8_filter("yuv422p10", "")[0])
        with self.assertRaisesRegex(ValueError, "NVDEC"):
            depth8_filter("p010", "d3d11")

    def test_mpv_only_requests_eight_bit_native_output_for_an_active_conversion(self):
        with TemporaryDirectory() as temp:
            base = Path(temp)
            rules = base / "rules.json"
            doc = self.policy.document
            doc["models"] = {}
            doc["pipelines"] = [{"id": "convert", "nodes": [{"node": "depth8"}, {"node": "upscale"}]}]
            rules.write_text(json.dumps(doc), encoding="utf-8")
            with (patch("frelio.mpv_direct.MPV_DATA", base), patch("frelio.mpv_direct.config_path", return_value=rules),
                  patch("frelio.mpv_direct.read_settings", return_value=DEFAULTS), patch("frelio.mpv_direct.backend_issue", return_value=""),
                  patch("frelio.mpv_direct.native_model_dirs", return_value=(base, base)), patch("frelio.policy.model_path") as model):
                model.return_value.is_file.return_value = True
                for fmt, active in (("p010", True), ("nv12", False)):
                    write_plan("0-1-1", 1920, 1080, 24, 60, fmt, "cuda")
                    plan = json.loads((base / "0-1-1/plan.json").read_text(encoding="utf-8"))
                    self.assertNotIn("error", plan, plan)
                    self.assertEqual("frelio_depth8" in plan["labels"], active)
                    self.assertEqual("output-444=%2%no" in plan["filter"], active)
                    self.assertEqual(plan["target"].get("bit_depth"), 8 if active else None)

    def test_factory_1080p_double_enhancement_selects_one_motion_backend(self):
        for player, has_vfg, profile, motion in [
            ("potplayer", True, "both", "vfg"),
            ("potplayer", False, "both_rife", "rife"),
            ("mpv", True, "both_rife", "rife"),
        ]:
            with self.subTest(player=player, has_vfg=has_vfg), patch(
                "frelio.policy.backend_issue", side_effect=lambda kind: "VFG 不可用" if kind == "vfg" and not has_vfg else ""
            ):
                pipe, _ = select_pipeline(self.policy.document, player=player, width=1920, height=1080, fps=24)
                self.assertEqual(pipe["id"], profile)
                nodes = nodes_for_player(pipe, player)
                self.assertEqual([n["node"] for n in nodes], ["upscale", motion])
                self.assertEqual(nodes[1]["target_fps"], 60)
                if motion == "vfg":
                    self.assertEqual(nodes[1]["mode"], "high")

    def test_new_custom_filter_is_inactive_until_configured(self):
        pipe = self._pipe("both")
        node = {"node": "vs", "filter": "", "args": {}, "enabled": False}
        pipe["nodes"].append(node)
        self.policy.validate()
        self.assertNotIn(node, nodes_for_player(pipe, "potplayer"))
        node["enabled"] = True
        with self.assertRaisesRegex(ValueError, "命名空间"):
            self.policy.validate()
        node["filter"] = "std.PlaneStats"
        node["args"] = []
        with self.assertRaisesRegex(ValueError, "args"):
            self.policy.validate()
        node["args"] = {}
        self.policy.validate()
        self.assertIn(node, nodes_for_player(pipe, "potplayer"))

    def test_vfg_modes_validate(self):
        pipe = self._pipe("upscale")
        node = {"node": "vfg", "mode": DEFAULT_VFG_MODE, "target_fps": 60, "enabled": True}
        pipe["nodes"].append(node)
        self.policy.validate()
        node.pop("mode")
        self.policy.validate()
        for mode in VFG_MODE_LABELS:
            node["mode"] = mode
            self.policy.validate()
        for invalid in ("automatic", None, 0, []):
            node["mode"] = invalid
            with self.subTest(mode=invalid), self.assertRaisesRegex(ValueError, "VFG 模型档位"):
                self.policy.validate()

    def test_vsr_defaults_order_quality_and_portable_roundtrip(self):
        pipe = self._pipe("both")
        vfg = {"node": "vfg", "mode": "medium"}
        vsr = {"node": "vsr", "quality": DEFAULT_VSR_QUALITY, "source": "high_bitrate"}
        pipe["nodes"] = [vsr, vfg]
        self.policy.validate()
        for key in VSR_QUALITY_LABELS:
            vsr["quality"] = key
            self.policy.validate()
        with TemporaryDirectory() as temp:
            path = Path(temp) / "rules.json"
            doc = deepcopy(self.policy.document)
            doc["pipelines"].append({**deepcopy(pipe), "id": "both_copy", "name": "副本"})
            path.write_text(json.dumps({**doc, "models": {}}), encoding="utf-8")
            restored = Policy(path)
            copied = next(p for p in restored.pipelines if p["id"] == "both_copy")
            self.assertEqual(nodes_for_player(copied, "potplayer"), [vsr, vfg])
        for invalid in (0, "auto", None, []):
            vsr["source"] = invalid
            with self.subTest(source=invalid), self.assertRaisesRegex(ValueError, "VSR 片源类型"):
                self.policy.validate()
        del vsr["source"]
        for invalid in (0, "auto", None, []):
            vsr["quality"] = invalid
            with self.subTest(quality=invalid), self.assertRaisesRegex(ValueError, "VSR 画质"):
                self.policy.validate()

    def test_vsr_repairs_validate_independently(self):
        pipe = self._pipe("both")
        denoise = {"node": "vsr_denoise", "quality": "medium"}
        deblur = {"node": "vsr_deblur", "quality": "medium"}
        vsr = {"node": "vsr", "quality": "high"}
        pipe["nodes"] = [vsr, denoise, deblur]
        self.policy.validate()
        self.assertEqual([n["node"] for n in nodes_for_player(pipe, "potplayer")], ["vsr", "vsr_denoise", "vsr_deblur"])
        for node in (denoise, deblur):
            for quality in VSR_QUALITY_LABELS:
                node["quality"] = quality
                self.policy.validate()
            node["source"] = "standard"
            with self.assertRaisesRegex(ValueError, "片源类型仅适用于"):
                self.policy.validate()
            node.pop("source")

    def test_vsr_automatic_backend_and_manual_mpv_bypass(self):
        specific = {"id": "nvidia", "nodes": [{"node": "vsr"}], "rules": [{"if": {"requires_backend": "vsr"}}]}
        fallback = {"id": "other", "nodes": []}
        self.policy.pipelines[:] = [specific, fallback]
        self.policy.document["active_pipeline"] = "auto"
        self.policy.validate()
        source = Source(1920, 1080, 24, 60)

        def match(player):
            return select_pipeline(
                self.policy.document, width=source.width, height=source.height, fps=source.fps, player=player
            )[0]["id"]

        with patch("frelio.policy.backend_issue", return_value="") as available:
            self.assertEqual(match("potplayer"), "nvidia")
            available.assert_called_once_with("vsr")
            self.assertEqual(match("mpv"), "other")
            available.assert_called_once_with("vsr")
        with patch("frelio.policy.backend_issue", return_value="缺少 VSR 运行库"):
            self.assertEqual(match("potplayer"), "other")
        for kind, label in VSR_NODE_LABELS.items():
            specific["nodes"][0]["node"] = kind
            mpv = self.policy.resolve(source, "nvidia", {})
            self.assertFalse(mpv.stages)
            self.assertIn(f"mpv 无法执行「{label}」", mpv.reason)
            self.assertIn("原画直通", mpv.reason)
        specific["nodes"][0]["enabled"] = False
        self.assertNotIn("无法执行", self.policy.resolve(source, "nvidia", {}).reason)

    def test_streaming_vsr_limits_quality_and_uses_the_matching_backend(self):
        node = {"node": "vsr", "source": "streaming"}
        first = {"id": "stream", "nodes": [node], "rules": [{"if": {"requires_backend": "vsr"}}]}
        second = {"id": "fallback", "nodes": []}
        self.policy.pipelines[:] = [first, second]
        self.policy.document["active_pipeline"] = "auto"
        self.policy.validate()
        for quality in ("medium", "ultra"):
            node["quality"] = quality
            self.policy.validate()
        for quality in ("low", "high", None):
            node["quality"] = quality
            with self.subTest(quality=quality), self.assertRaisesRegex(ValueError, "medium、ultra"):
                self.policy.validate()
        del node["quality"]
        params = {"width": 1920, "height": 1080, "fps": 24, "player": "potplayer"}
        with patch(
            "frelio.policy.backend_issue", side_effect=lambda key: "需要 RTX 30 系" if key == "vsr_streaming" else ""
        ) as issue:
            self.assertIs(select_pipeline(self.policy.document, **params)[0], second)
            issue.assert_called_once_with("vsr_streaming")
            node["enabled"] = False
            self.assertIs(select_pipeline(self.policy.document, **params)[0], first)
            issue.assert_called_with("vsr")
            node["enabled"] = True
            first["rules_enabled"] = False
            issue.reset_mock()
            self.assertIs(select_pipeline(self.policy.document, **params)[0], first)
            issue.assert_not_called()

    def test_motion_nodes_are_exclusive_per_player(self):
        pipe = self._pipe("both")
        rife = {"node": "rife", "player": "mpv"}
        vfg = {"node": "vfg"}
        pipe["nodes"] = [rife, vfg]
        self.policy.validate()
        self.assertEqual(nodes_for_player(pipe, "potplayer"), [vfg])
        self.assertEqual(nodes_for_player(pipe, "mpv"), [rife])
        rife["player"] = "all"
        with self.assertRaisesRegex(ValueError, "RIFE 或 VFG"):
            self.policy.validate()
        vfg["enabled"] = False
        self.policy.validate()


if __name__ == "__main__":
    unittest.main()
