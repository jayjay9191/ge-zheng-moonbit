"""Export the grid already calculated by MoonBit for QGIS, ArcGIS or GDAL."""
import argparse
from datetime import date
import json
from pathlib import Path

import numpy as np
import rasterio
from rasterio.transform import from_origin


def unique_fields(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError(f"Repeated JSON field: {key}")
        obj[key] = value
    return obj


def export(source: Path, output: Path, *, float64: bool = False) -> tuple[Path, ...]:
    grid = json.loads(source.read_bytes(), object_pairs_hook=unique_fields)
    shape = grid["height"], grid["width"]
    if (type(grid["cell"]) is not int or grid["cell"] != 30
            or not all(type(size) is int and 1 <= size <= 2048 for size in shape)
            or type(grid["x"]) is not int or not 0 <= grid["x"] <= 1000000
            or type(grid["y"]) is not int or not 0 <= grid["y"] <= 10000000):
        raise ValueError("A 30 m pixel-grid audit result is required")
    epsg = grid["epsg"]
    if type(epsg) is not int or not (32601 <= epsg <= 32660 or 32701 <= epsg <= 32760):
        raise ValueError("A WGS84 UTM projection is required")
    threshold = grid.get("threshold")
    if type(threshold) not in (float, int) or not 0 < threshold <= 2:
        raise ValueError("Invalid NDVI threshold")
    if type(grid.get("qa_screened")) is not bool:
        raise ValueError("Invalid QA screening flag")
    before, after = (grid.get(key) for key in ("first_scene", "second_scene"))
    if any(not isinstance(scene, str) or not scene.strip() for scene in (before, after)):
        raise ValueError("Both scene identifiers are required before exporting a raster")
    tags = dict(before=before, after=after, threshold=str(threshold),
                qa_screened=str(grid["qa_screened"]).lower())
    for key in ("first_date", "second_date"):
        if key in grid:
            when = grid[key]
            if not isinstance(when, str) or date.fromisoformat(when).isoformat() != when:
                raise ValueError(f"Invalid scene date: {key}")
            tags[key] = when
    excluded = -32768
    if "stability" in grid:
        if "classes" in grid or "delta" in grid:
            raise ValueError("Classification and stability grids must be exported separately")
        scenarios = grid.get("scenarios")
        if not isinstance(scenarios, list):
            raise ValueError("Alignment scenarios are required for a stability raster")
        offsets = [(case["dc"], case["dr"]) for case in scenarios]
        if any(type(dc) is not int or type(dr) is not int for dc, dr in offsets):
            raise ValueError("Alignment scenarios need integer pixel offsets")
        cross = {(0, 0), (0, -1), (0, 1), (-1, 0), (1, 0)}
        square = {(dc, dr) for dc in (-1, 0, 1) for dr in (-1, 0, 1)}
        if (len(offsets), set(offsets)) not in ((5, cross), (9, square)) or offsets[0] != (0, 0):
            raise ValueError("Alignment scenarios must contain the original alignment and supported one-pixel offsets")
        tags.update(offset_count=str(len(offsets)), offsets=json.dumps(offsets, separators=(",", ":")))
        codes = grid["stability"]
        if len(codes) != shape[0] * shape[1] or any(
                type(code) is not int or code not in (-2, -1, 0, 1, 2) for code in codes):
            raise ValueError("Invalid alignment stability raster")
        valid = len(codes) - codes.count(-2)
        unstable = codes.count(2)
        for key, expected in (("valid", valid), ("unstable", unstable)):
            if key in grid and (type(grid[key]) is not int or grid[key] != expected):
                raise ValueError(f"Stability raster disagrees with {key} count")
        invariant = [codes.count(code) for code in (1, -1, 0)]
        base = None
        changed_sum = 0
        for scenario in scenarios:
            counts = [scenario.get(flag) for flag in ("gain", "loss", "stable")]
            if any(type(count) is not int or count < 0 for count in counts) or sum(counts) != valid:
                raise ValueError("Alignment scenario counts disagree with the common valid footprint")
            if any(count < fixed for count, fixed in zip(counts, invariant, strict=True)):
                raise ValueError("Alignment scenario contradicts invariant stability pixels")
            difference = scenario.get("different_from_base")
            if type(difference) is not int or not 0 <= difference <= unstable:
                raise ValueError("Alignment differences exceed the number of unstable pixels")
            if base is None:
                if difference != 0:
                    raise ValueError("Alignment base scenario must have zero differences")
                base = counts
            else:
                class_totals = list(zip(counts, base, invariant, strict=True))
                minimum = sum(max(0, count - original) for count, original, _ in class_totals)
                forced_matches = sum(max(0, count + original - 2 * fixed - unstable)
                                     for count, original, fixed in class_totals)
                if not minimum <= difference <= unstable - forced_matches:
                    raise ValueError("Alignment differences contradict the scenario class counts")
            changed_sum += difference
        if changed_sum < unstable:
            raise ValueError("Stability raster has unstable pixels unaccounted for by the scenarios")
        stability = np.asarray(codes, dtype="int16").reshape(shape)
        stability[stability == -2] = excluded
        layers = [("ndvi-shift-stability.tif", stability, "NDVI alignment stability")]
    else:
        codes, values = grid["classes"], grid["delta"]
        size = shape[0] * shape[1]
        if len(codes) != size or any(
                type(code) is not int or code not in (-2, -1, 0, 1) for code in codes):
            raise ValueError("Invalid NDVI classification raster")
        if len(values) != size or any(
                value is not None and (type(value) not in (float, int) or not -2 <= value <= 2)
                for value in values):
            raise ValueError("Invalid NDVI difference raster")
        for code, value in zip(codes, values, strict=True):
            if (code == -2) != (value is None):
                raise ValueError("Classification and difference masks disagree")
            if value is not None and code != int(value >= threshold) - int(value <= -threshold):
                raise ValueError("Classification disagrees with NDVI difference and threshold")
        classes = np.asarray(codes, dtype="int16").reshape(shape)
        delta = np.asarray([excluded if v is None else v for v in values],
                           dtype="float64" if float64 else "float32").reshape(shape)
        classes[classes == -2] = excluded
        layers = [("ndvi-class.tif", classes, "classification"), ("ndvi-delta.tif", delta, "NDVI delta")]
    output.mkdir(parents=True, exist_ok=True)
    options = dict(driver="GTiff", height=shape[0], width=shape[1], count=1,
                   crs=f"EPSG:{grid['epsg']}", compress="deflate", nodata=excluded,
                   transform=from_origin(grid["x"], grid["y"], grid["cell"], grid["cell"]))
    paths = []
    for name, array, label in layers:
        path = output / name
        with rasterio.open(path, "w", dtype=array.dtype.name, **options) as dest:
            dest.write(array, 1)
            dest.set_band_description(1, label)
            dest.update_tags(**tags)
        paths.append(path)
    return tuple(paths)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("audit_json", type=Path)
    parser.add_argument("output_directory", type=Path)
    parser.add_argument("--float64", action="store_true",
                        help="preserve Double differences for threshold replay with GDAL")
    args = parser.parse_args()
    for path in export(args.audit_json, args.output_directory, float64=args.float64):
        print(path)
