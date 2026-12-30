"""mpv must isolate concurrent players and release canceled or abandoned plans."""

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from frelio import mpv_direct


class MpvSessionTest(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.base = Path(directory)

    def session(self, token, *, released=False):
        directory = self.base / token
        (directory / "onnx").mkdir(parents=True)
        (directory / "onnx" / "test.onnx").write_bytes(b"weight")
        if released:
            (directory / "released").touch()
        return directory

    def test_cleanup_respects_live_players_and_retired_plans(self):
        current = self.session("10-100-3")
        detached = self.session("10-100-1", released=True)
        previous = self.session("10-100-2")  # Still attached while the new plan compiles.
        other_player = self.session("20-200-1")
        crashed = self.session("30-300-1")  # Killed during model preparation.
        unrelated = self.session("manual")
        for pid in (10, 20, 30):
            (self.base / f"{pid}.json").touch()
        with patch.object(mpv_direct, "_owner_exited", side_effect=lambda pid: pid == 30):
            mpv_direct._reap_sessions(current)
        self.assertFalse(detached.exists() or crashed.exists() or (self.base / "30.json").exists())
        for directory in (current, previous, other_player, unrelated):
            self.assertTrue((directory / "onnx" / "test.onnx").is_file())
        self.assertTrue((self.base / "10.json").is_file() and (self.base / "20.json").is_file())

    def test_planner_failure_is_reported_even_without_plan_file(self):
        raw = {"token": "10-100-3", "error": "无法读取播放计划", "bypassed": True,
               "input": {"width": 1920, "height": 1080, "fps": 24}}
        (self.base / "10.json").write_text(json.dumps(raw), encoding="utf-8")
        with patch.object(mpv_direct, "MPV_DATA", self.base):
            snapshot = mpv_direct.read_snapshot()
        self.assertTrue(snapshot["pass_through"])
        self.assertEqual(snapshot["error"], raw["error"])
        self.assertEqual(snapshot["output"], raw["input"])

    def test_invalid_session_does_not_hide_another_player(self):
        valid = self.session("10-100-1")
        (valid / "plan.json").write_text("{}", encoding="utf-8")
        (self.base / "10.json").write_text(json.dumps({"token": valid.name}), encoding="utf-8")
        bad = self.session("20-200-1")
        with patch.object(mpv_direct, "MPV_DATA", self.base):
            for source, plan in [(42, {}), ({"fps": "24"}, {}), ({}, {"target": {"fps": "48"}}),
                                 ({}, {"stages": [{"kind": "rife", "model": None, "label": "RIFE"}]})]:
                with self.subTest(source=source, plan=plan):
                    (bad / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
                    raw = {"token": bad.name, "input": source}
                    (self.base / "20.json").write_text(json.dumps(raw), encoding="utf-8")
                    self.assertEqual(mpv_direct.read_snapshot()["raw_status"]["token"], valid.name)

    def test_conversion_and_repeated_models_need_separate_evidence(self):
        session = self.session("10-100-1")
        raw = {"token": session.name, "input": {"format": "p010", "fps": 24}, "output_format": "p010"}
        convert = {"kind": "depth8", "model": "", "label": "转 8-bit"}
        repair = {"kind": "restore", "model": "fix.onnx", "label": "修复"}
        plan = {"stages": [convert, repair, repair], "depth_backend": "FFmpeg / CUDA",
                "target": {"bit_depth": 8, "fps": 24}}
        (session / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
        log = session / "native-stats-2.txt"
        entry = "1. Applied Model: fix; New Video Resolution: 1920x1080\n   native kernels: 22 kernels\n"
        with patch.object(mpv_direct, "MPV_DATA", self.base):
            (self.base / "10.json").write_text(json.dumps(raw), encoding="utf-8")
            log.write_text(entry * 2, encoding="utf-8")
            self.assertEqual(mpv_direct.read_snapshot()["output_state"], "target")
            raw["output_format"] = "nv12"
            (self.base / "10.json").write_text(json.dumps(raw), encoding="utf-8")
            log.write_text(entry, encoding="utf-8")
            self.assertEqual(mpv_direct.read_snapshot()["output_state"], "target")
            log.write_text(entry * 2, encoding="utf-8")
            status = mpv_direct.read_snapshot()
            self.assertEqual(status["output_state"], "ready")
            self.assertEqual((status["input"]["bit_depth"], status["output"]["bit_depth"]), (10, 8))
