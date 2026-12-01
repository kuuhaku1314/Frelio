from copy import deepcopy
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from engine import FACTORY_RULES
from pipeline_editor import PipelinesPage, _slugify_id, node_chain_token, node_row_label
from policy import DEFAULT_VFG_MODE, VFG_MODE_LABELS, Policy, nodes_for_player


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
            {"node": "rife", "model": "rife422lite", "factor": 4, "scene": 0.22},
            {"node": "upscale", "model": "performance"},
        ]
        original = deepcopy(pipe["nodes"])
        page._switch_potplayer_backend("both", 0)
        mpv, vfg, upscale = pipe["nodes"]
        self.assertEqual(mpv, {**original[0], "player": "mpv"})
        self.assertEqual(vfg["mode"], DEFAULT_VFG_MODE)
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
