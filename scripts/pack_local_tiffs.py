"""Package four local Landsat UInt16 GeoTIFF bands into a MoonBit input chip."""
import argparse
from datetime import date
import json
from math import floor
from pathlib import Path

import rasterio


def read_landsat_band(src, label, *, window=None):
    if src.count != 1 or src.dtypes[0] != "uint16" or src.nodata not in (None, 0):
        raise ValueError(f"{label}: expected one untouched UInt16 band with fill value 0")
    reflectance = label in ("red", "nir")
    encoding = src.scales[0], src.offsets[0]
    if encoding != (1.0, 0.0) and not (reflectance and encoding == (0.0000275, -0.2)):
        raise ValueError(f"{label}: unsupported Landsat scale or offset")
    values = src.read(1, window=window, masked=True)
    if reflectance:
        # In the chip format a zero in either reflectance band is always NoData.
        return values.filled(0)
    if values.mask.any():
        raise ValueError(f"{label}: masked QA pixels cannot be stored as valid bit flags")
    return values.data


def pack(scene, date_text, paths):
    date_text = date.fromisoformat(date_text).isoformat()
    if not scene.strip():
        raise ValueError("Scene ID is required")
    if len({path.resolve() for path in paths.values()}) != len(paths):
        raise ValueError("Different Landsat roles require separate band files")
    bands = {}
    grid = None
    for label, path in paths.items():
        with rasterio.open(path) as src:
            epsg = src.crs.to_epsg() if src.crs else None
            t = src.transform
            if (epsg is None or epsg // 100 not in (326, 327) or not 1 <= epsg % 100 <= 60
                    or (t.a, t.b, t.d, t.e) != (30, 0, 0, -30)
                    or not 0 <= t.c <= 1000000 or not 0 <= t.f <= 10000000
                    or floor(t.c) != t.c or floor(t.f) != t.f):
                raise ValueError(f"{label}: expected a north-up 30 m WGS84 UTM grid")
            current = (epsg, int(t.c), int(t.f), src.width, src.height)
            if not 1 <= src.width <= 2048 or not 1 <= src.height <= 2048:
                raise ValueError(f"{label}: crop to at most 2048 × 2048 before packing")
            if grid is not None and current != grid:
                raise ValueError(f"{label}: all four bands must have identical grids")
            grid = current
            bands[label] = read_landsat_band(src, label).ravel().tolist()
    epsg, x, y, width, height = grid
    return dict(scene=scene, date=date_text, epsg=epsg, x=x, y=y, width=width,
                height=height, cell=30, **bands)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scene", required=True)
    parser.add_argument("--date", required=True)
    for flag in ("red", "nir", "qa", "saturation"):
        parser.add_argument("--" + flag, required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    result = pack(args.scene, args.date,
                  {key: getattr(args, key) for key in ("red", "nir", "qa", "saturation")})
    args.output.write_text(json.dumps(result, separators=(",", ":")), encoding="utf-8")
