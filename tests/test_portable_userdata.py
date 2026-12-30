"""Transfer personal data between two freshly extracted versions."""

import copy
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

from frelio import engine
from frelio import policy
from frelio import config


class PortableDataTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.factory = json.loads(engine.FACTORY_RULES.read_text(encoding="utf-8"))

    def write(self, relative, document):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(document, ensure_ascii=False), encoding="utf-8")
        return path

    def test_personal_folder_copied_to_a_fresh_release(self):
        old = copy.deepcopy(self.factory)
        old["models"] = {kind: {} for kind in self.factory["models"]}
        personal = {"label": "我的 2×", "file": "my-upscaler.onnx"}
        old["models"]["upscale"]["mine"] = personal
        old["active_pipeline"] = "mine"
        old["pipelines"] = [
            {"id": "disabled", "name": "手动", "enabled": False, "rules_enabled": False, "rules": [],
             "nodes": [{"node": "upscale", "model": "balanced", "enabled": True}]},
            {"id": "mine", "name": "自定义", "enabled": True, "rules_enabled": True,
             "rules": [{"name": "高清", "enabled": True, "if": {"width_max": 1920}}],
             "nodes": [{"node": "upscale", "model": "mine", "enabled": True},
                       {"node": "rife", "model": "rife425", "enabled": True, "target_fps": 60}]},
        ]
        rules = self.write("first/userdata/rules.json", old)
        original_bytes = rules.read_bytes()
        template = self.write("first/rules.json", self.factory)
        with patch.object(policy, "FACTORY_RULES", template):
            p = policy.Policy(rules)
            self.assertEqual(rules.read_bytes(), original_bytes)
            self.assertEqual(p.pipelines, old["pipelines"])
            self.assertEqual(p.document["active_pipeline"], "mine")
            self.assertEqual(p.models["upscale"]["mine"], personal)
            self.assertIn("balanced", p.models["upscale"])
            portable = {**p.document, "models": p.personal_models}
        self.assertEqual(portable["models"]["upscale"], {"mine": personal})
        self.write("first/userdata/rules.json", portable)
        second = self.root / "second"
        shutil.copytree(rules.parent, second / "userdata")
        future = copy.deepcopy(self.factory)
        future["models"]["upscale"].pop("balanced")
        future["models"]["upscale"]["new"] = {"label": "最新名称", "file": "new.onnx"}
        future["models"]["upscale"]["mine"] = {"label": "同 ID 的新模型", "file": "other.onnx"}
        with patch.object(policy, "FACTORY_RULES", self.write("second/rules.json", future)):
            p = policy.Policy(second / "userdata/rules.json")
            self.assertEqual(p.pipelines, old["pipelines"])
            self.assertEqual(p.models["upscale"]["mine"], personal)
            self.assertEqual(p.models["upscale"]["new"]["label"], "最新名称")
            self.assertNotIn("balanced", p.models["upscale"])
            self.assertEqual(p.personal_models, portable["models"])
            plan = p.resolve(policy.Source(1920, 1080, 24, 60), "disabled", {})
            self.assertFalse(plan.stages)
            self.assertIn("balanced", plan.reason)

    def test_first_open_and_personal_model_files(self):
        user = self.root / "userdata"
        weights = user / "models"
        template = self.write("rules.json", self.factory)
        with (patch.object(config, "UNIFIED_CONFIG", user / "rules.json"),
              patch.object(config, "UNIFIED_TEMPLATE", template), patch.object(config, "USER_MODELS", weights)):
            config_file = config.config_path()
            self.assertTrue((weights / "onnx").is_dir() and (weights / "rife").is_dir())
            initial = json.loads(config_file.read_text(encoding="utf-8"))
            self.assertEqual(initial["pipelines"], self.factory["pipelines"])
            combined = next(p for p in initial["pipelines"] if p["id"] == "both")
            pot = policy.nodes_for_player(combined, "potplayer")
            self.assertEqual([n["node"] for n in pot], ["upscale", "vfg"])
            self.assertEqual((pot[1]["mode"], pot[1]["target_fps"]), ("high", 60))
            self.assertEqual([n["node"] for n in policy.nodes_for_player(combined, "mpv")], ["upscale", "rife"])
            self.assertFalse(any(initial["models"].values()))
            config_file.write_text("already copied", encoding="utf-8")
            self.assertEqual(config.config_path().read_text(encoding="utf-8"), "already copied")
        bundled = self.root / "runtime" / "onnx"
        bundled.mkdir(parents=True)
        (bundled / "built.onnx").write_bytes(b"bundled")
        (weights / "onnx" / "my.onnx").write_bytes(b"personal")
        (weights / "rife" / "rife_v4.24.onnx").write_bytes(b"personal motion")
        stages = [policy.Stage("restore", "my.onnx", "my"), policy.Stage("upscale", "built.onnx", "built"),
                  policy.Stage("rife", "rife_v4.24.onnx", "motion", 424)]
        session = self.root / "session"
        session.mkdir()
        with (patch.object(engine, "MODELS", bundled), patch.object(engine, "RIFE", bundled.parent / "rife"),
              patch.object(engine, "USER_MODELS", weights), patch.object(engine.os, "link", side_effect=OSError)):
            onnx, rife = engine.native_model_dirs(session, stages)
        self.assertEqual((onnx / "my.onnx").read_bytes(), b"personal")
        self.assertEqual((onnx / "built.onnx").read_bytes(), b"bundled")
        self.assertEqual((rife / "rife_v4.24.onnx").read_bytes(), b"personal motion")

    @unittest.skipUnless(sys.platform == "win32", "Windows desktop")
    def test_external_model_registration_survives_desktop_autosave(self):
        from frelio import desktop_bridge

        document = {**self.factory, "models": {}}
        rules = self.write("userdata/rules.json", document)
        self.enterContext(patch.object(desktop_bridge, "RULES", rules))
        self.enterContext(patch.object(desktop_bridge, "config_path", return_value=rules))
        self.enterContext(patch.object(desktop_bridge, "read_settings", return_value=policy.DEFAULTS))
        self.enterContext(patch.object(desktop_bridge, "filter_status", return_value=(False, "")))
        store = desktop_bridge.BridgeState()
        model = {"mine": {"file": "custom.onnx", "label": "自定义修复"}}
        self.write("userdata/rules.json", {**document, "models": {"restore": model}})
        edited = rules.read_bytes()
        self.assertFalse(store.set_enabled(False)["ok"])
        self.assertEqual(rules.read_bytes(), edited)
        self.assertTrue(store.reload_rules()["ok"])
        self.assertTrue(store.set_enabled(False)["ok"])
        self.assertTrue(store.set_enabled(True)["ok"])
        self.assertEqual(json.loads(rules.read_bytes())["models"]["restore"], model)

    @unittest.skipUnless(sys.platform == "win32", "Windows desktop")
    def test_invalid_personal_rules_survive_until_reloaded(self):
        from frelio import desktop_bridge

        rules = self.write("userdata/rules.json", {})
        broken = b'{"pipelines":'
        rules.write_bytes(broken)
        self.enterContext(patch.object(desktop_bridge, "RULES", rules))
        self.enterContext(patch.object(desktop_bridge, "config_path", return_value=rules))
        self.enterContext(patch.object(desktop_bridge, "read_settings", return_value=policy.DEFAULTS))
        self.enterContext(patch.object(desktop_bridge, "filter_status", return_value=(True, "")))
        store = desktop_bridge.BridgeState()
        self.assertTrue(store.error)
        self.assertFalse(store.set_enabled(False)["ok"])
        self.assertEqual(rules.read_bytes(), broken)
        fixed = {**self.factory, "models": {}}
        self.write("userdata/rules.json", fixed)
        self.assertTrue(store.reload_rules()["ok"])
        self.assertFalse(store.error)
        self.assertTrue(store.set_enabled(False)["ok"])
        saved = json.loads(rules.read_bytes())
        self.assertFalse(saved["enabled"])
        self.assertEqual(saved["models"], {})
