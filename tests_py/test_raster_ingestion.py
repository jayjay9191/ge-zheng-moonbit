"""Offline regression checks for optional GeoTIFF and COG input tools."""
from hashlib import sha256
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import MagicMock, Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

try:
    import rasterio
    import requests
except ModuleNotFoundError as error:
    if error.name not in {"rasterio", "requests"}:
        raise
    raise unittest.SkipTest("raster ingestion needs requirements-fetch.txt") from error

import numpy as np
from rasterio.transform import from_origin

import fetch_landsat as fetch
from export_geotiff import export
from pack_local_tiffs import pack


class RasterIngestion(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)

    def write_band(self, label, samples, *, mask=None, scale=1.0, offset=0.0):
        path = self.root / f"{label}.tif"
        with rasterio.open(path, "w", driver="GTiff", width=2, height=1, count=1,
                           dtype="uint16", crs="EPSG:32650",
                           transform=from_origin(300000, 3500000, 30, 30)) as dst:
            dst.write(np.array([samples], dtype=np.uint16), 1)
            dst.scales, dst.offsets = (scale,), (offset,)
            if mask is not None:
                dst.write_mask(np.array([mask], dtype=np.uint8))
        return path

    def test_keeps_raw_landsat_dn_but_preserves_spectral_mask(self):
        bands = {
            "red": self.write_band("red", [8500, 8600], scale=0.0000275, offset=-0.2),
            "nir": self.write_band("nir", [8700, 8800], mask=[0, 255]),
            "qa": self.write_band("qa", [0, 128]),
            "saturation": self.write_band("saturation", [0, 0]),
        }
        result = pack("Landsat", "2024-01-01", bands)
        with self.subTest(band="reflectance"):
            self.assertEqual(result["red"], [8500, 8600])
            self.assertEqual(result["nir"], [0, 8800])
        bands["nir"] = self.write_band("nir-other-scale", [8700, 8800], scale=0.1, offset=0.1)
        with self.subTest(band="rescaled"), self.assertRaisesRegex(ValueError, "scale or offset"):
            pack("Landsat", "2024-01-01", bands)
        bands["nir"] = self.write_band("nir-unmasked", [8700, 8800])
        bands["qa"] = self.write_band("qa-masked", [0, 128], mask=[0, 255])
        with self.subTest(band="masked QA"), self.assertRaisesRegex(ValueError, "masked QA"):
            pack("Landsat", "2024-01-01", bands)

    def test_remote_second_scene_failure_preserves_the_previous_pair(self):
        scenes = ("LC09_L2SP_121038_20240101_02_T1", "LC09_L2SP_121038_20240201_02_T1")
        prior = {"scene-1.json": b"original first", "scene-2.json": b"original second",
                 "sources.json": b"original manifest",
                 fetch.CATALOG_NAME: b"original catalog"}
        for name, data in prior.items():
            (self.root / name).write_bytes(data)

        def read_item(url):
            scene = url.rsplit("/", 1)[-1]
            i = scenes.index(scene)
            return dict(id=scene, properties={"proj:epsg": 32650,
                        "proj:shape": [512, 512],
                        "proj:transform": [30, 0, grid_east, 0, -30, 3500000],
                        "datetime": f"2024-0{i + 1}-01T00:00:00Z"},
                        assets={name: {"href": f"https://example.invalid/{scene}/{name}"}
                                for name in fetch.ASSETS.values()})

        def read_band(href, reference, *args):
            if scenes[1] in href and reject_later:
                raise OSError("second scene unavailable")
            return [8500] * (fetch.SIZE ** 2), {"url": href, "window": [0, 0, fetch.SIZE, fetch.SIZE]}

        with patch.object(fetch, "get_json", side_effect=read_item), \
                patch.object(fetch, "transform", return_value=([301920], [3498080])), \
                patch.object(fetch, "read_band", side_effect=read_band):
            grid_east = 300000
            reject_later = True
            with self.assertRaisesRegex(OSError, "second scene unavailable"):
                fetch.fetch(scenes, output=self.root)
            self.assertEqual({name: (self.root / name).read_bytes() for name in prior}, prior)
            reject_later = False
            grid_east = 300000.25
            with self.assertRaisesRegex(ValueError, "clip origin must be an integer"):
                fetch.fetch(scenes, output=self.root)
            self.assertEqual({name: (self.root / name).read_bytes() for name in prior}, prior)
            grid_east = 300000
            fetch.fetch(scenes, output=self.root)
            manifest = json.loads((self.root / "sources.json").read_bytes())
            self.assertEqual(len(manifest), 2)
            fetched_catalog = json.loads((self.root / fetch.CATALOG_NAME).read_bytes())
            self.assertEqual(set(fetched_catalog), set(scenes))
            for entry, scene in zip(manifest, scenes, strict=True):
                clip = Path(entry["file"]).read_bytes()
                self.assertEqual(sha256(clip).hexdigest(), entry["sha256"])
                self.assertEqual(json.loads(clip)["scene"], scene)

    def test_remote_reader_rejects_float_samples(self):
        path = self.root / "float.tif"
        open_raster = rasterio.open
        with open_raster(path, "w", driver="GTiff", width=1, height=1, count=1,
                         dtype="float32", crs="EPSG:32650",
                         transform=from_origin(300000, 3500000, 30, 30)) as dst:
            dst.write(np.array([[0.1]], dtype=np.float32), 1)
        href = "https://example.invalid/float.tif"
        with patch.object(fetch, "get_json", return_value={"href": href}), \
                patch.object(fetch, "SIZE", 1), \
                patch.object(fetch.rasterio, "open", side_effect=lambda *a, **k: open_raster(path)):
            with self.assertRaisesRegex(ValueError, "untouched UInt16"):
                fetch.read_band(href, (32650, 300000, 3500000), "red")

    def test_http_range_refuses_to_join_two_asset_versions(self):
        def reply(span, etag, content):
            response = MagicMock(status_code=206, headers={"Content-Range": f"bytes {span}/8", "ETag": etag},
                                 content=content)
            response.__enter__.return_value = response
            return response

        for changed in (False, True):
            response_etag = '"after"' if changed else '"before"'
            session = Mock()
            session.get.side_effect = [reply("0-3", '"before"', b"AAAA"), reply("4-7", response_etag, b"BBBB")]
            with self.subTest(changed=changed), patch.object(fetch.requests, "Session", return_value=session), \
                    patch.object(fetch.RangeFile, "block_size", 4), fetch.RangeFile("https://example.invalid") as stream:
                if changed:
                    with self.assertRaisesRegex(OSError, "changed between range requests"):
                        stream.read()
                else:
                    self.assertEqual(stream.read(), b"AAAABBBB")
                self.assertEqual(session.get.call_args_list[1].kwargs["headers"]["If-Range"], '"before"')


class GeoTiffExport(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.source = self.root / "audit.json"
        self.grid = dict(width=1, height=1, cell=30, epsg=32650, x=300000, y=3500000,
                         first_scene="before", second_scene="after", qa_screened=True, threshold=0.15)

    def write_result(self, result):
        self.source.write_text(json.dumps(result), encoding="utf-8")

    def test_missing_required_metadata_does_not_leave_partial_tiffs(self):
        audit = dict(self.grid, classes=[0], delta=[0.0])
        del audit["first_scene"]
        self.write_result(audit)
        output = self.root / "gis"
        with self.assertRaises((ValueError, KeyError)):
            export(self.source, output)
        self.assertEqual(list(output.glob("*.tif")), [])

    def test_utm_origins_match_core_coordinate_limits(self):
        for key, outside in (("x", -1), ("x", 1000001), ("y", -1), ("y", 10000001)):
            with self.subTest(key=key, value=outside):
                self.write_result(dict(self.grid, classes=[0], delta=[0.0], **{key: outside}))
                output = self.root / f"gis-{key}-{outside}"
                with self.assertRaises(ValueError):
                    export(self.source, output)
                self.assertEqual(list(output.glob("*.tif")), [])

    def test_stability_geotiff_records_five_and_nine_offset_experiments(self):
        cardinal = [(0, 0), (1, 0), (-1, 0), (0, 1), (0, -1)]
        diagonals = [(1, 1), (1, -1), (-1, 1), (-1, -1)]
        results = []
        for offsets in (cardinal, cardinal + diagonals):
            scenarios = [dict(dc=dc, dr=dr, gain=0, loss=0, stable=1, different_from_base=0)
                         for dc, dr in offsets]
            self.write_result(dict(self.grid, stability=[0], scenarios=scenarios))
            paths = export(self.source, self.root / f"offsets-{len(offsets)}")
            with rasterio.open(paths[0]) as dataset:
                tags = dataset.tags()
                self.assertEqual(int(tags["offset_count"]), len(offsets))
                self.assertEqual(json.loads(tags["offsets"]), [list(pair) for pair in offsets])
                results.append((dataset.read(1).tolist(), tags))
        self.assertEqual(results[0][0], results[1][0])
        self.assertNotEqual(results[0][1], results[1][1])

    def test_stability_raster_reconciles_invariant_pixels_with_every_scenario(self):
        offsets = [(0, 0), (1, 0), (-1, 0), (0, 1), (0, -1)]
        scenarios = [dict(dc=dc, dr=dr, gain=int(dc == 1), loss=0,
                          stable=int(dc != 1), different_from_base=int(dc == 1))
                     for dc, dr in offsets]
        original = dict(self.grid, stability=[2], valid=1, unstable=1, scenarios=scenarios)
        self.write_result(original)
        with rasterio.open(export(self.source, self.root / "genuine")[0]) as dataset:
            self.assertEqual(dataset.read(1).tolist(), [[2]])
        for name, alterations in (
            ("counts", dict(stability=[0], unstable=0)),
            ("changes", dict(scenarios=[dict(case, different_from_base=0) for case in scenarios])),
        ):
            with self.subTest(name=name):
                self.write_result(dict(original, **alterations))
                output = self.root / name
                with self.assertRaisesRegex(ValueError, "Stability|Alignment"):
                    export(self.source, output)
                self.assertFalse(output.exists())
