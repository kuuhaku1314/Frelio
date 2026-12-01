"""mpv must isolate concurrent players and release canceled or abandoned plans."""

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import mpv_direct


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
