"""Exercise differences that aggregate statistics cannot reveal."""
import base64
from collections import Counter
import hashlib
from pathlib import Path
import sys
import unittest
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from verify_arcgis_baselines import compare_pixels


class ArcGISComparisonTest(unittest.TestCase):
    def setUp(self):
        pixels = bytes([0, 1, 2, 3])
        metrics = {
            "valid": 3, "gain": 1, "loss": 1, "stable": 1,
            "gain_m2": 900, "loss_m2": 900,
        }
        self.baseline = {
            **metrics,
            "classes_zlib_base64": base64.b64encode(zlib.compress(pixels)).decode(),
            "classes_sha256": hashlib.sha256(pixels).hexdigest(),
        }
        self.actual = {
            **metrics,
            "width": 2, "height": 2, "classes": [-2, -1, 0, 1],
            "gain_m2": "900", "loss_m2": "900",
        }

    def test_exact_grid_with_moonbit_integer_area_strings(self):
        self.assertEqual(compare_pixels(self.actual, self.baseline, "fixture"), 4)

    def test_equal_totals_do_not_hide_a_spatial_permutation(self):
        changed = {**self.actual, "classes": [-2, 1, 0, -1]}
        self.assertEqual(Counter(changed["classes"]), Counter(self.actual["classes"]))
        with self.assertRaisesRegex(AssertionError, "2 changed pixels; first at row 1, column 2"):
            compare_pixels(changed, self.baseline, "fixture")

    def test_distinguishes_stable_land_from_excluded_pixel(self):
        changed = {**self.actual, "classes": [0, -1, 0, 1]}
        with self.assertRaisesRegex(AssertionError, "ArcGIS class -2, MoonBit class 0"):
            compare_pixels(changed, self.baseline, "fixture")

    def test_refuses_corrupted_baseline_digest(self):
        broken = {**self.baseline, "classes_sha256": "0" * 64}
        with self.assertRaisesRegex(AssertionError, "bad baseline digest"):
            compare_pixels(self.actual, broken, "fixture")

    def test_refuses_truncated_cli_grid(self):
        changed = {**self.actual, "classes": self.actual["classes"][:-1]}
        with self.assertRaisesRegex(AssertionError, "unexpected grid length"):
            compare_pixels(changed, self.baseline, "fixture")

    def test_catches_wrong_area_even_when_classes_match(self):
        changed = {**self.actual, "loss_m2": "0"}
        with self.assertRaisesRegex(AssertionError, "loss_m2"):
            compare_pixels(changed, self.baseline, "fixture")
