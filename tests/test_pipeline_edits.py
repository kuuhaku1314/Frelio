from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from engine import FACTORY_RULES
from pipeline_editor import NODE_TYPES, PipelinesPage, _slugify_id, chain_preview_text, node_chain_token, node_row_label
from policy import (
    DEFAULT_VFG_MODE, DEFAULT_VSR_QUALITY, VFG_MODE_LABELS, VSR_NODE_LABELS, VSR_QUALITY_LABELS, VSR_SOURCE_LABELS,
    Policy, Source, nodes_for_player, select_pipeline,
)


class PipelineEditTest(unittest.TestCase):
    def setUp(self):
        self.policy = Policy(FACTORY_RULES)
        document = self.policy.document
        document["active_pipeline"] = "both"
        self.page = object.__new__(PipelinesPage)
        self.page.store = SimpleNamespace(doc=document, settings={})
        self.page.expanded = {"both"}
        self.page.open_drawer = ("rule", "both", 0)
        self.page._draft_rule = None
        self.page._commit = Mock(return_value=True)
        self.page.refresh = Mock()
        self.page.winfo_toplevel = Mock()

    def test_failed_structural_edits_leave_working_copy_untouched(self):
        page = self.page
        initial = deepcopy(page.store.doc)
        page._commit.return_value = False
        with patch("pipeline_editor.simpledialog.askstring", return_value="新名称"):
            edits = [
                (page._rename_pipeline, "both"), (page._duplicate_pipeline, "both"), (page._create_pipeline,),
                (page._move_pipeline, 0, 1), (page._remove_pipeline_item, "both", "rules", 0),
                (page._remove_pipeline_item, "both", "nodes", 0), (page._delete_pipeline, "both"),
            ]
            for edit, *args in edits:
                with self.subTest(edit=edit.__name__):
                    edit(*args)
                    self.assertEqual(page.store.doc, initial)
                    self.assertEqual(page.open_drawer, ("rule", "both", 0))
                    self.assertEqual(page.expanded, {"both"})

    def test_deleting_manual_pipeline_resets_saved_choice(self):
        self.page._delete_pipeline("both")
        self.assertEqual(self.page.store.doc["active_pipeline"], "auto")
        self.assertNotIn("both", [p["id"] for p in self.page._pipelines()])
        self.assertNotIn(_slugify_id("Auto", set()), {"auto", "original"})

    def test_new_custom_filter_is_inactive_until_configured(self):
        self.page._add_node("both", "vs")
        pipe = self.page._find_pipeline("both")[1]
        node = pipe["nodes"][-1]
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

    def test_vfg_modes_validate_and_show_in_node_and_chain(self):
        page = self.page
        pipe = page._find_pipeline("upscale")[1]
        page._add_node("upscale", "vfg")
        node = pipe["nodes"][-1]
        self.assertEqual(node.pop("mode"), DEFAULT_VFG_MODE)
        self.policy.validate()
        self.assertIn("中（Medium）", node_row_label(node, page.store.doc, {}))
        for mode, label in VFG_MODE_LABELS.items():
            node["mode"] = mode
            self.policy.validate()
            self.assertIn(label, node_chain_token(node, page.store.doc, {}))
            self.assertIn(label, node_row_label(node, page.store.doc, {}))
        for invalid in ("automatic", None, 0, []):
            node["mode"] = invalid
            with self.subTest(mode=invalid), self.assertRaisesRegex(ValueError, "VFG 模型档位"):
                self.policy.validate()

    def test_switching_backend_preserves_order_and_rife_options(self):
        page = self.page
        pipe = page._find_pipeline("both")[1]
        pipe["nodes"] = [
            {"node": "rife", "model": "rife422lite", "factor": 2.5, "scene": 0.22},
            {"node": "upscale", "model": "performance"},
        ]
        original = deepcopy(pipe["nodes"])
        page._switch_potplayer_backend("both", 0)
        mpv, vfg, upscale = pipe["nodes"]
        self.assertEqual(mpv, {**original[0], "player": "mpv"})
        self.assertEqual(vfg["mode"], DEFAULT_VFG_MODE)
        self.assertEqual(vfg["factor"], 2.5)
        for node in (mpv, vfg):
            self.assertIn("固定 2.5×", node_chain_token(node, page.store.doc, {}))
            self.assertIn("固定 2.5×", node_row_label(node, page.store.doc, {}))
        self.assertEqual(upscale, original[1])
        vfg["mode"] = "high"
        page._duplicate_pipeline("both")
        self.assertEqual(page._find_pipeline("both_copy")[1]["nodes"][1]["mode"], "high")
        page._commit.return_value = False
        page._switch_potplayer_backend("both", 1)
        self.assertEqual(pipe["nodes"][1], vfg)
        self.assertEqual(pipe["nodes"][1]["mode"], "high")
        page._commit.return_value = True
        page._switch_potplayer_backend("both", 1)
        self.assertEqual(pipe["nodes"], [{**original[0], "player": "all"}, original[1]])

    def test_rejected_quality_change_restores_previously_saved_mode(self):
        page = self.page
        page._add_node("upscale", "vfg")
        pipe = page._find_pipeline("upscale")[1]
        node = pipe["nodes"][-1]
        card = SimpleNamespace(pipe=pipe, node_titles={id(node): Mock()}, summary=Mock())
        self.assertTrue(page._update_spec(card, node, {"mode": "high"}))
        self.assertIn("高（High）", card.node_titles[id(node)].configure.call_args.kwargs["text"])
        page._commit.return_value = False
        self.assertFalse(page._update_spec(card, node, {"mode": "low"}))
        self.assertEqual(node["mode"], "high")
        self.assertEqual(card.snapshot, pipe)

    def test_vsr_defaults_order_quality_and_portable_roundtrip(self):
        page = self.page
        pipe = page._find_pipeline("both")[1]
        pipe["nodes"] = [{"node": "vfg", "mode": "medium"}]
        page._add_node("both", "vsr")
        vfg, vsr = pipe["nodes"]
        self.assertEqual(vsr.pop("quality"), DEFAULT_VSR_QUALITY)
        self.policy.validate()
        self.assertIn("高（High）", node_chain_token(vsr, page.store.doc, {}))
        self.assertIn("普通片源", node_row_label(vsr, page.store.doc, {}))
        page._reorder_node("both", 1, 0)
        self.assertEqual(pipe["nodes"], [vsr, vfg])
        card = SimpleNamespace(pipe=pipe, node_titles={id(vsr): Mock()}, summary=Mock())
        self.assertTrue(page._update_spec(card, vsr, {"source": "high_bitrate"}))
        self.assertIn(VSR_SOURCE_LABELS["high_bitrate"], chain_preview_text(pipe, page.store.doc, {}))
        for key, name in VSR_QUALITY_LABELS.items():
            self.assertTrue(page._update_spec(card, vsr, {"quality": key}))
            self.policy.validate()
            self.assertIn(name, node_row_label(vsr, page.store.doc, {}))
            self.assertIn(name, chain_preview_text(pipe, page.store.doc, {}))
        page._commit.return_value = False
        self.assertFalse(page._update_spec(card, vsr, {"quality": "low"}))
        self.assertEqual(vsr["quality"], "ultra")
        self.assertFalse(page._update_spec(card, vsr, {"source": "standard"}))
        self.assertEqual(vsr["source"], "high_bitrate")
        page._commit.return_value = True
        page._duplicate_pipeline("both")
        with TemporaryDirectory() as temp:
            path = Path(temp) / "rules.json"
            path.write_text(json.dumps({**page.store.doc, "models": {}}), encoding="utf-8")
            restored = Policy(path)
            copy = next(p for p in restored.pipelines if p["id"] == "both_copy")
            self.assertEqual(nodes_for_player(copy, "potplayer"), [vsr, vfg])
        for invalid in (0, "auto", None, []):
            vsr["source"] = invalid
            with self.subTest(source=invalid), self.assertRaisesRegex(ValueError, "VSR 片源类型"):
                self.policy.validate()
        del vsr["source"]
        for invalid in (0, "auto", None, []):
            vsr["quality"] = invalid
            with self.subTest(quality=invalid), self.assertRaisesRegex(ValueError, "VSR 画质"):
                self.policy.validate()

    def test_vsr_menu_composes_independent_repairs_with_per_node_defaults(self):
        page = self.page
        pipe = page._find_pipeline("both")[1]
        pipe["nodes"] = []
        button, menu = Mock(), Mock()
        button.winfo_rooty.return_value = button.winfo_height.return_value = 0
        with patch("pipeline_editor.fluent_menu", return_value=menu), patch("pipeline_editor.backend_issue", return_value="不可用") as issue:
            page._show_add_node_menu("both", button)
        self.assertEqual([call.args for call in issue.call_args_list].count(("vsr",)), 1)
        options = {call.kwargs["label"]: call.kwargs["command"] for call in menu.add_command.call_args_list if "command" in call.kwargs}
        for kind in ("vsr_denoise", "vsr", "vsr_deblur", "vsr_denoise"):
            options[NODE_TYPES[kind] + "（本机不可用）"]()
            self.assertEqual(pipe["nodes"][-1]["node"], kind)
        for node in (pipe["nodes"][0], pipe["nodes"][2]):
            self.assertEqual(node.pop("quality"), "medium")
            self.assertIn("1× · 中（Medium）", node_chain_token(node, page.store.doc, {}))
            for quality, label in VSR_QUALITY_LABELS.items():
                node["quality"] = quality
                self.policy.validate()
                self.assertIn(label, node_row_label(node, page.store.doc, {}))
            node["source"] = "standard"
            with self.assertRaisesRegex(ValueError, "片源类型仅适用于"):
                self.policy.validate()
            node.pop("source")
        self.assertEqual(pipe["nodes"][-1]["quality"], "medium")
        page._reorder_node("both", 1, 0)
        self.assertEqual([n["node"] for n in nodes_for_player(pipe, "potplayer")],
                         ["vsr", "vsr_denoise", "vsr_deblur", "vsr_denoise"])

    def test_vsr_automatic_backend_and_manual_mpv_bypass(self):
        specific = {"id": "nvidia", "nodes": [{"node": "vsr"}],
                    "rules": [{"if": {"requires_backend": "vsr"}}]}
        fallback = {"id": "other", "nodes": []}
        self.policy.pipelines[:] = [specific, fallback]
        self.policy.document["active_pipeline"] = "auto"
        self.policy.validate()
        source = Source(1920, 1080, 24, 60)
        def match(player):
            return select_pipeline(self.policy.document, width=source.width, height=source.height,
                                   fps=source.fps, player=player)[0]["id"]
        with patch("policy.backend_issue", return_value="") as available:
            self.assertEqual(match("potplayer"), "nvidia")
            available.assert_called_once_with("vsr")
            self.assertEqual(match("mpv"), "other")
            available.assert_called_once_with("vsr")
        with patch("policy.backend_issue", return_value="缺少 VSR 运行库"):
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
        self.assertIn("串流转码前 · 中（Medium）", node_chain_token(node, self.policy.document, {}))
        for quality in ("medium", "ultra"):
            node["quality"] = quality
            self.policy.validate()
        for quality in ("low", "high", None):
            node["quality"] = quality
            with self.subTest(quality=quality), self.assertRaisesRegex(ValueError, "medium、ultra"):
                self.policy.validate()
        del node["quality"]
        params = {"width": 1920, "height": 1080, "fps": 24, "player": "potplayer"}
        with patch("policy.backend_issue", side_effect=lambda key: "需要 RTX 30 系" if key == "vsr_streaming" else "") as issue:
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
        pipe = self.page._find_pipeline("both")[1]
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
