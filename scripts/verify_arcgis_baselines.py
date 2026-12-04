"""Compare the current CLI against four archived ArcGIS Pro classification grids."""
from pathlib import Path
import argparse
import base64
import hashlib
import json
import subprocess
import zlib

from source_manifest import load_pair


ROOT = Path(__file__).resolve().parents[1]
MANIFESTS = {
    "chaohu": "data/sources.json",
    "feidong": "data/feidong/sources.json",
    "nanjing": "data/nanjing/sources.json",
    "hangzhou": "data/hangzhou/sources.json",
}


def compare_pixels(result, baseline, label):
    """Check shape and every pixel, and locate the first mismatch even with equal counts."""
    if not __debug__:
        raise RuntimeError("enable Python assertions for ArcGIS evidence replay")
    shape = result["height"], result["width"]
    expected = zlib.decompress(base64.b64decode(baseline["classes_zlib_base64"], validate=True))
    assert len(expected) == shape[0] * shape[1], (label, "bad baseline length", shape)
    assert hashlib.sha256(expected).hexdigest() == baseline["classes_sha256"], (label, "bad baseline digest")
    assert all(type(value) is int and value in (-2, -1, 0, 1) for value in result["classes"]), (
        label, "unknown class")
    actual = bytes(value + 2 for value in result["classes"])
    assert len(actual) == len(expected), (label, "unexpected grid length", len(actual), len(expected))
    if actual != expected:
        mismatches = [i for i, (a, b) in enumerate(zip(actual, expected, strict=True)) if a != b]
        first = mismatches[0]
        row, col = divmod(first, shape[1])
        raise AssertionError(
            f"{label}: {len(mismatches)} changed pixels; first at row {row + 1}, column {col + 1}, "
            f"ArcGIS class {expected[first] - 2}, MoonBit class {actual[first] - 2}"
        )
    for key in ("valid", "gain", "loss", "stable", "gain_m2", "loss_m2"):
        value, expected_count = result[key], baseline[key]
        assert type(expected_count) is int, (label, key, expected_count)
        assert (type(value) is int and value == expected_count
                or key.endswith("_m2") and type(value) is str and value == str(expected_count)), (
            label, key, value, expected_count)
    return len(actual)


def check_arcgis_proof(cli=ROOT / "gezheng.js", sites=tuple(MANIFESTS)):
    total = 0
    for site in sites:
        archive = json.loads((ROOT / "docs" / f"{site}-arcgis.json").read_bytes())
        paths, chips = load_pair(ROOT, ROOT / MANIFESTS[site])
        assert archive["schema"] == 1 and archive["site"] == site, site
        assert archive["classification_source"] == "arcgis-spatial-analyst", site
        assert archive["threshold"] == 0.15, site
        assert archive["source_sha256"] == [hashlib.sha256(p.read_bytes()).hexdigest() for p in paths], site
        assert archive["scenes"] == [chip["scene"] for chip in chips], site
        for mode, flags in (("direct", ("--direct",)), ("screened", ())):
            proc = subprocess.run(
                ["node", str(cli), *map(str, paths), str(archive["threshold"]), *flags],
                cwd=ROOT, check=True, capture_output=True, encoding="utf-8",
            )
            result = json.loads(proc.stdout)
            label = f"{site}/{mode}"
            assert archive["shape"] == [result["height"], result["width"]], label
            assert archive["scenes"] == [result["first_scene"], result["second_scene"]], label
            assert archive["origin"] == [result["x"], result["y"]], label
            assert archive["epsg"] == result["epsg"] and archive["cell_m"] == result["cell"], label
            assert result["threshold"] == archive["threshold"], label
            assert result["qa_screened"] is (mode == "screened"), label
            count = compare_pixels(result, archive[mode], label)
            total += count
            print(f"PASS {label}: {count:,} pixels, ArcGIS Pro {archive['arcgis_pro']}")
    print(f"PASS {total:,} archived ArcGIS pixel classifications")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cli", type=Path, default=ROOT / "gezheng.js")
    parser.add_argument("--site", choices=tuple(MANIFESTS), action="append")
    args = parser.parse_args()
    check_arcgis_proof(args.cli.resolve(), args.site or tuple(MANIFESTS))
