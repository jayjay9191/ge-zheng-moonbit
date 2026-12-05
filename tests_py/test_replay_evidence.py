"""Check that plausible but damaged evidence cannot pass the reference replay."""
import base64
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import zlib

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))

from replay import verify
from verify_arcgis_baselines import compare_pixels
from verify_shift_stress import verify_saved_sweep


class ReplayEvidence(unittest.TestCase):
    def test_reports_accept_stable_grids_and_no_qa_example(self):
        grid = dict(width=1, height=1, x=300000, y=3500000, valid=1,
                    ndvi_before=[0], ndvi_after=[0], delta=[0], water_code=[0],
                    before_reason=[0], after_reason=[0], classes=[0],
                    gain=0, loss=0, gain_m2="0", loss_m2="0", excluded=0,
                    overlap=1, valid_fraction=1, reference_max_error=0,
                    both_nonwater_valid=1, both_nonwater_gain=0, both_nonwater_loss=0)
        sources = [{"stac": "https://example.invalid/scene"}] * 2
        with TemporaryDirectory() as folder:
            root = Path(folder)
            scripts = root / "scripts"
            scripts.mkdir()
            for name in ("replay.py", "source_manifest.py", "render_report.py", "render_land.py"):
                shutil.copyfile(SCRIPTS / name, scripts / name)
            fixtures = {
                "data/sources.json": sources, "data/feidong/sources.json": sources,
                "results/change.json": grid, "results/feidong/direct.json": grid,
                "results/feidong/screened.json": grid,
                "results/summary.json": dict(change=grid, same=grid, half={"exit_code": 2}, sensitivity={}),
                "results/feidong/summary.json": dict(sensitivity=[], qa_removed=0, qa_removed_above_threshold=0),
            }
            for name, payload in fixtures.items():
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps(payload), encoding="utf-8")
            for script, report, expected in (
                ("render_report.py", "格证-实测报告.html", "没有达到上升阈值的像元。"),
                ("render_land.py", "格证-肥东对照报告.html", 'id="example" type="button" hidden'),
            ):
                with self.subTest(script=script):
                    result = subprocess.run([sys.executable, "-B", scripts / script], cwd=root,
                                            capture_output=True, encoding="utf-8", timeout=15)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertIn(expected, (root / report).read_text(encoding="utf-8"))

    def test_saved_sweep_requires_all_fixed_thresholds_in_order(self):
        full = {"rows": [{"threshold": value} for value in (0.1, 0.15, 0.2)]}
        with patch("verify_shift_stress.run", return_value=full) as replay:
            for rows in (full["rows"][:1], full["rows"][::-1], full["rows"] + full["rows"][:1]):
                with self.assertRaisesRegex(AssertionError, "required thresholds"):
                    verify_saved_sweep(("before", "after"), {"rows": rows}, "fixture")
            replay.assert_not_called()
            verify_saved_sweep(("before", "after"), full, "fixture")
            replay.assert_called_once_with("before", "after", "--shift-sweep", "0.1,0.15,0.2", "--include-diagonals")

    def test_replay_rejects_changed_qa_and_source_metadata(self):
        a = dict(scene="first", date="2024-01-01", epsg=32650, x=300000, y=3500000,
                 width=2, height=1, cell=30, red=[8500, 8500], nir=[8500, 8500],
                 qa=[8, 0], saturation=[0, 0])
        b = dict(a, scene="second", date="2024-01-02", qa=[0, 0])
        qa = dict(fill=0, cloud=0, shadow=0, snow=0, saturated=0, unusable_signal=0, terrain_occluded=0)
        result = dict(x=a["x"], y=a["y"], width=2, height=1, epsg=32650, cell=30,
                      first_scene=a["scene"], second_scene=b["scene"], threshold=0.15,
                      first_date=a["date"], second_date=b["date"], qa_screened=True,
                      before_reason=[2, 0], after_reason=[0, 0],
                      first_qa=dict(qa, cloud=1), second_qa=qa,
                      ndvi_before=[None, 0], ndvi_after=[0, 0], delta=[None, 0],
                      water_code=[-1, 0], classes=[-2, 0], excluded=1, valid=1,
                      valid_fraction=0.5, stable=1, loss=0, gain=0, overlap=2,
                      mean_delta=0.0, max_abs_delta=0.0,
                      gain_m2="0", loss_m2="0", both_nonwater_valid=1,
                      before_only_water=0, after_only_water=0, both_water=0,
                      both_nonwater_gain=0, both_nonwater_loss=0)
        self.assertEqual(verify(result, a, b, 0.15), 0.0)
        for key, forged in (("before_reason", [0, 0]), ("after_reason", []),
                            ("first_qa", qa), ("first_scene", "wrong"),
                            ("second_date", "wrong"), ("epsg", 32601), ("cell", 15),
                            ("threshold", 0.16), ("valid_fraction", 0.75),
                            ("mean_delta", -1.0), ("max_abs_delta", -1.0), ("gain_m2", 0.9),
                            ("classes", [-2, False])):
            with self.subTest(key=key), self.assertRaises(AssertionError):
                verify(dict(result, **{key: forged}), a, b, 0.15)

    def test_arcgis_replay_rejects_coercible_wrong_types(self):
        pixels = b"\x03"
        baseline = dict(classes_zlib_base64=base64.b64encode(zlib.compress(pixels)).decode(),
                        classes_sha256=hashlib.sha256(pixels).hexdigest(),
                        valid=1, gain=1, loss=0, stable=0, gain_m2=900, loss_m2=0)
        result = dict(classes=[1], height=1, width=1, valid=1, gain=1, loss=0,
                      stable=0, gain_m2="900", loss_m2="0")
        self.assertEqual(compare_pixels(result, baseline, "fixture"), 1)
        for key, forged in (("classes", [True]), ("gain", 1.9), ("gain_m2", 900.9),
                            ("valid", "1"), ("loss_m2", "+0")):
            with self.subTest(key=key), self.assertRaises(AssertionError):
                compare_pixels(dict(result, **{key: forged}), baseline, "fixture")
