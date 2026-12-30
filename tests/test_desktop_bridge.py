import copy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from frelio import desktop_bridge
from frelio import config
from frelio.engine import FACTORY_RULES


class DesktopBridgeTest(unittest.TestCase):
    def _make_state(self, temp_dir: Path):
        rules_file = temp_dir / "rules.json"
        settings_file = temp_dir / "settings.json"
        factory = json.loads(FACTORY_RULES.read_text(encoding="utf-8-sig"))
        factory["models"] = {k: {} for k in factory["models"]}
        rules_file.write_text(json.dumps(factory, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

        patchers = [
            patch.object(desktop_bridge, "RULES", rules_file),
            patch.object(desktop_bridge, "SETTINGS_FILE", settings_file),
            patch.object(desktop_bridge, "config_path", return_value=rules_file),
            patch.object(desktop_bridge, "read_settings", return_value=dict(desktop_bridge.DEFAULTS)),
            patch.object(desktop_bridge, "filter_status", return_value=(True, "Frelio 滤镜已在 Windows 注册")),
        ]
        for p in patchers:
            p.start()
            self.addCleanup(p.stop)

        state = desktop_bridge.BridgeState()
        return state, rules_file, settings_file

    def test_vulkan_driver_failure_is_isolated(self):
        import subprocess
        for error in (subprocess.TimeoutExpired("probe", 4), subprocess.CalledProcessError(1, "probe")):
            with (self.subTest(error=error), patch.object(desktop_bridge, "rifecpp_file_issue", return_value=""),
                  patch.object(desktop_bridge.subprocess, "run", side_effect=error) as run):
                result = desktop_bridge._probe_vulkan()
                self.assertFalse(result["ready"])
                self.assertIn("Vulkan", result["issue"])
                self.assertLessEqual(run.call_args.kwargs["timeout"], 5)

    def test_pending_vulkan_does_not_block_bootstrap(self):
        from threading import Event
        from time import sleep
        release = Event()

        def detect():
            release.wait(5)
            return {"label": "GPU", "issue": "", "ready": True}
        with (TemporaryDirectory() as tmp, patch.object(desktop_bridge, "_probe_vulkan", side_effect=detect) as probe):
            state, _, _ = self._make_state(Path(tmp))
            try:
                self.assertTrue(state.bootstrap()["hardware"]["backends"]["rifecpp"]["pending"])
                self.assertTrue(state.poll_telemetry()["rifecpp"]["pending"])
            finally:
                release.set()
            for _ in range(100):
                if not state._vulkan_state().get("pending"):
                    break
                sleep(0.01)
            self.assertTrue(state.poll_telemetry()["rifecpp"]["ready"])
            probe.assert_called_once()

    def test_bootstrap_and_save_rules_atomic_with_external_change_guard(self):
        with TemporaryDirectory() as tmp:
            state, rules_file, _ = self._make_state(Path(tmp))
            boot = desktop_bridge.handle_request(state, {"method": "bootstrap"})
            self.assertIn("doc", boot)
            self.assertIn("catalog", boot)
            self.assertIn("hardware", boot)
            self.assertIn("performance", boot)

            # Valid edit commits atomically
            edited = copy.deepcopy(boot["doc"])
            edited["pipelines"][0]["name"] = "测试插帧流程"
            edited["pipelines"][0]["rules"][0]["if"]["bit_depth"] = 10
            res = desktop_bridge.handle_request(state, {"method": "save_rules", "params": {"doc": edited}})
            self.assertTrue(res["ok"])
            self.assertEqual(res["doc"]["pipelines"][0]["name"], "测试插帧流程")
            on_disk = json.loads(rules_file.read_text(encoding="utf-8"))
            self.assertEqual(on_disk["pipelines"][0]["name"], "测试插帧流程")
            self.assertEqual(on_disk["pipelines"][0]["rules"][0]["if"]["bit_depth"], 10)

            # Invalid pipeline edit fails validation and leaves disk untouched
            bad = copy.deepcopy(res["doc"])
            bad["pipelines"][0]["nodes"].append({"node": "vs", "filter": "invalid_no_ns", "enabled": True})
            res_bad = desktop_bridge.handle_request(state, {"method": "save_rules", "params": {"doc": bad}})
            self.assertFalse(res_bad["ok"])
            self.assertIn("命名空间", res_bad["error"])

            # External modification on disk is detected and blocked until reload
            on_disk["pipelines"][0]["name"] = "外部编辑器改名"
            rules_file.write_text(json.dumps(on_disk, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            edited2 = copy.deepcopy(res["doc"])
            edited2["pipelines"][0]["name"] = "桌面端二次改名"
            res_conflict = desktop_bridge.handle_request(state, {"method": "save_rules", "params": {"doc": edited2}})
            self.assertFalse(res_conflict["ok"])
            self.assertIn("外部修改", res_conflict["error"])

            # Reloading picks up external edit cleanly
            reloaded = desktop_bridge.handle_request(state, {"method": "reload_rules"})
            self.assertTrue(reloaded["ok"])
            self.assertEqual(reloaded["doc"]["pipelines"][0]["name"], "外部编辑器改名")

    def test_registration_only_accepts_the_application_components(self):
        with TemporaryDirectory() as tmp, patch.object(desktop_bridge, "change_system_filter_registration", return_value=True) as launch:
            state, _, settings = self._make_state(Path(tmp))
            request = {"method": "change_filter_registration", "params": {"hwnd": 42}}
            self.assertTrue(desktop_bridge.handle_request(state, request)["launched"])
            launch.assert_called_once_with(42, unregister=False)
            request["params"]["component"] = "third-party.ax"
            self.assertFalse(desktop_bridge.handle_request(state, request)["ok"])
            launch.assert_called_once()
            self.assertTrue(state.update_setting("gpu_delivery", False)["ok"])
            self.assertFalse(json.loads(settings.read_bytes())["gpu_delivery"])

    def test_vfg_parallel_preference_is_validated_and_persisted(self):
        with TemporaryDirectory() as tmp:
            state, _, settings = self._make_state(Path(tmp))
            with patch.object(config, "SETTINGS_FILE", settings):
                self.assertEqual(config.read_settings()["vfg_parallel"], "auto")
                for value in ["dual", "single", "auto"]:
                    self.assertTrue(state.update_setting("vfg_parallel", value)["ok"])
                    self.assertEqual(config.read_settings()["vfg_parallel"], value)
                for value in [True, 1, "invalid"]:
                    saved = settings.read_bytes()
                    self.assertFalse(state.update_setting("vfg_parallel", value)["ok"])
                    self.assertEqual(settings.read_bytes(), saved)
                    settings.write_text(json.dumps({"vfg_parallel": value}), encoding="utf8")
                    self.assertEqual(config.read_settings()["vfg_parallel"], "auto")

    def test_quick_toggles_and_settings(self):
        with TemporaryDirectory() as tmp:
            state, _, settings_file = self._make_state(Path(tmp))
            res_en = desktop_bridge.handle_request(state, {"method": "set_enabled", "params": {"enabled": False}})
            self.assertTrue(res_en["ok"])
            self.assertFalse(res_en["doc"]["enabled"])

            res_ap = desktop_bridge.handle_request(
                state, {"method": "set_active_pipeline", "params": {"active_pipeline": "both"}}
            )
            self.assertTrue(res_ap["ok"])
            self.assertEqual(res_ap["doc"]["active_pipeline"], "both")

            res_set = desktop_bridge.handle_request(
                state, {"method": "update_setting", "params": {"key": "reuse_duplicates", "value": False}}
            )
            self.assertTrue(res_set["ok"])
            self.assertFalse(res_set["settings"]["reuse_duplicates"])
            self.assertFalse(json.loads(settings_file.read_text(encoding="utf-8"))["reuse_duplicates"])

            res_unknown = desktop_bridge.handle_request(
                state, {"method": "update_setting", "params": {"key": "nonexistent", "value": 1}}
            )
            self.assertFalse(res_unknown["ok"])

    def test_invalid_edits_and_external_deletion_do_not_replace_personal_files(self):
        with TemporaryDirectory() as tmp:
            state, rules, settings = self._make_state(Path(tmp))
            original = rules.read_bytes()
            self.assertFalse(state.set_active_pipeline("removed")["ok"])
            self.assertFalse(state.set_enabled("false")["ok"])
            self.assertFalse(state.save_rules({"pipelines": [{"id": "invalid", "name": {}}]})["ok"])
            self.assertFalse(state.update_setting("reuse_duplicates", "false")["ok"])
            self.assertFalse(state.update_setting("upscale", "missing")["ok"])
            self.assertFalse(settings.exists())
            self.assertEqual(rules.read_bytes(), original)
            rules.unlink()
            self.assertFalse(state.set_enabled(False)["ok"])
            self.assertFalse(rules.exists())

    def test_interpolation_default_roundtrip_keeps_rife_model_separate(self):
        with TemporaryDirectory() as tmp:
            state, rules, settings = self._make_state(Path(tmp))
            original = rules.read_bytes()
            def choose(value):
                return state.update_setting("interpolation", value)["ok"]
            self.assertTrue(choose({"node": "rife", "model": "rife422lite"}))
            with patch.object(config, "SETTINGS_FILE", settings):
                for mode in ("low", "medium", "high"):
                    self.assertTrue(choose({"node": "vfg", "mode": mode}))
                    saved = config.read_settings()
                    self.assertEqual(saved["interpolation"], {"node": "vfg", "mode": mode})
                    self.assertEqual(saved["rife"], "rife422lite")
                previous = settings.read_bytes()
                self.assertFalse(choose({"node": "vfg", "mode": "ultra"}))
                self.assertFalse(choose({"node": "rife", "model": "missing"}))
                self.assertEqual(settings.read_bytes(), previous)
                self.assertTrue(choose({"node": "rife", "model": "rife425"}))
                self.assertEqual(config.read_settings()["interpolation"], {"node": "rife"})
                settings.write_text('{"rife":"rife422lite"}', encoding="utf-8")
                self.assertEqual(config.read_settings()["rife"], "rife422lite")
                self.assertEqual(config.read_settings()["interpolation"], {"node": "rife"})
            self.assertEqual(rules.read_bytes(), original)


if __name__ == "__main__":
    unittest.main()
