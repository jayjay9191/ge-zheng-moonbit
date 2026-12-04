"""Check that the archived chip, source window, and source band roles agree."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from source_manifest import load_pair


class SourceManifestTest(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        shutil.copytree(ROOT / "data", self.root / "data")
        self.manifest = self.root / "data/hangzhou/sources.json"
        self.entries = json.loads(self.manifest.read_bytes())

    def write_manifest(self, entries):
        self.manifest.write_text(json.dumps(entries), encoding="utf-8")

    def test_original_archives_pass_without_network(self):
        for folder in ("data", "data/feidong", "data/nanjing", "data/hangzhou"):
            with self.subTest(folder=folder):
                paths, chips = load_pair(self.root, self.root / folder / "sources.json")
                self.assertEqual(len(paths), 2)
                self.assertNotEqual(chips[0]["scene"], chips[1]["scene"])

    def test_refuses_real_assets_assigned_to_wrong_band_roles(self):
        for case in ("repeat_red", "swap_red_and_nir"):
            entries = deepcopy(self.entries)
            for entry in entries:
                assets = entry["assets"]
                if case == "repeat_red":
                    for role in ("nir", "qa", "saturation"):
                        assets[role]["url"] = assets["red"]["url"]
                else:
                    assets["red"]["url"], assets["nir"]["url"] = assets["nir"]["url"], assets["red"]["url"]
            self.write_manifest(entries)
            with self.subTest(case=case), self.assertRaises(ValueError):
                load_pair(self.root, self.manifest)

    def test_refuses_both_chip_origins_shifted_even_with_updated_hashes(self):
        for entry in self.entries:
            path = self.root / entry["file"]
            chip = json.loads(path.read_bytes())
            chip["x"] += chip["cell"]
            raw = json.dumps(chip, separators=(",", ":")).encode("utf-8")
            path.write_bytes(raw)
            entry["sha256"] = hashlib.sha256(raw).hexdigest()
        self.write_manifest(self.entries)
        with self.assertRaises(ValueError):
            load_pair(self.root, self.manifest)

    def test_refuses_a_shared_shift_of_all_source_band_windows(self):
        for entry in self.entries:
            for asset in entry["assets"].values():
                asset["window"][0] += 1
        self.write_manifest(self.entries)
        with self.assertRaises(ValueError):
            load_pair(self.root, self.manifest)

    def test_refuses_moving_both_origins_and_windows_with_the_original_pixels(self):
        for entry in self.entries:
            path = self.root / entry["file"]
            chip = json.loads(path.read_bytes())
            chip["x"] += chip["cell"]
            raw = json.dumps(chip, separators=(",", ":")).encode("utf-8")
            path.write_bytes(raw)
            entry["sha256"] = hashlib.sha256(raw).hexdigest()
            for asset in entry["assets"].values():
                asset["window"][0] += 1
        self.write_manifest(self.entries)
        with self.assertRaises(ValueError):
            load_pair(self.root, self.manifest)

    def test_refuses_changed_pixels_even_with_updated_manifest_digest(self):
        entry = self.entries[0]
        source = self.root / entry["file"]
        chip = json.loads(source.read_bytes())
        chip["red"][0] += 1
        raw = json.dumps(chip, separators=(",", ":")).encode("utf-8")
        source.write_bytes(raw)
        entry["sha256"] = hashlib.sha256(raw).hexdigest()
        self.write_manifest(self.entries)
        with self.assertRaisesRegex(ValueError, "band samples differ"):
            load_pair(self.root, self.manifest)
