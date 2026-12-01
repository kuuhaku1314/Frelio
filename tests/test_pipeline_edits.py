from copy import deepcopy
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from engine import FACTORY_RULES
from pipeline_editor import PipelinesPage, _slugify_id
from policy import Policy, nodes_for_player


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
