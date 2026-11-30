"""Replay a Landsat pair using ArcGIS Pro Python and compare pixel classifications."""
import argparse
import base64
import hashlib
import json
from pathlib import Path
import zlib

import arcpy
import numpy as np

from replay import ROOT, run
from source_manifest import load_pair

def write_raster(path, pixels, chip, nodata=None):
    cell = chip["cell"]
    corner = arcpy.Point(chip["x"], chip["y"] - chip["height"] * cell)
    arcpy.NumPyArrayToRaster(pixels, corner, cell, cell, nodata).save(str(path))
    arcpy.management.DefineProjection(str(path), arcpy.SpatialReference(chip["epsg"]))


def read_raster(path, chip, nodata=None):
    raster = arcpy.Raster(str(path))
    assert (raster.height, raster.width) == (chip["height"], chip["width"]), path
    assert raster.spatialReference.factoryCode == chip["epsg"], path
    assert (raster.extent.XMin, raster.extent.YMax) == (chip["x"], chip["y"]), path
    assert raster.meanCellWidth == raster.meanCellHeight == chip["cell"], path
    return arcpy.RasterToNumPyArray(raster, nodata_to_value=nodata)


def reflectance(bands, screen):
    red_dn, nir_dn, qa, saturation = bands
    red, nir = (dn.astype("float64") * 0.0000275 - 0.2 for dn in (red_dn, nir_dn))
    total = red + nir
    good = (red >= 0) & (nir >= 0) & (red <= 1) & (nir <= 1) & (total > 0)
    if screen:
        good &= ((qa & 0b111111) == 0) & ((saturation & 0x818) == 0)
    return np.divide(nir - red, total, out=np.full(red.shape, np.nan), where=good)


def spatial_classes(gis, chip, mode, threshold, nodata):
    from arcpy.sa import BitwiseAnd, Con

    def ndvi(scene):
        bands = ("red", "nir", "qa", "saturation")
        red, nir, qa, saturation = [
            arcpy.Raster(str(gis / f"scene-{scene}-{band}.tif")) for band in bands
        ]
        red, nir = (layer * 0.0000275 - 0.2 for layer in (red, nir))
        total = red + nir
        valid = (red >= 0) & (red <= 1) & (nir >= 0) & (nir <= 1) & (total > 0)
        if mode == "screened":
            valid = valid & (BitwiseAnd(qa, 63) == 0) & (BitwiseAnd(saturation, 0x818) == 0)
        return Con(valid, (nir - red) / total)

    path = gis / f"{mode}-spatial-class.tif"
    with arcpy.EnvManager(workspace=str(gis)):
        delta = ndvi(2) - ndvi(1)
        classes = Con(delta >= threshold, 1, Con(delta <= -threshold, -1, 0))
        classes.save(str(path))
    return read_raster(path, chip, nodata)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--site", choices=("chaohu", "feidong", "nanjing", "hangzhou"), default="feidong")
    parser.add_argument("--output-dir", type=Path, help="Directory for ArcGIS rasters and verification.json")
    parser.add_argument("--spatial-analyst", action="store_true",
                        help="Independently classify both QA modes with Esri Map Algebra")
    args = parser.parse_args()
    if args.spatial_analyst and arcpy.CheckExtension("Spatial") != "Available":
        parser.error("--spatial-analyst requires an available Spatial Analyst license")
    data = ROOT / "data"
    if args.site != "chaohu":
        data = data / args.site
    out = ROOT / "results" / args.site
    paths, chips = load_pair(ROOT, data / "sources.json")
    chip = chips[0]
    assert all(chip[key] == chips[1][key] for key in ("x", "y", "width", "height", "cell", "epsg"))
    gis = args.output_dir or out / "arcgis"
    gis.mkdir(parents=True, exist_ok=True)
    arcpy.env.overwriteOutput = True
    bands = []
    for i, scene in enumerate(chips, 1):
        group = []
        for name in ("red", "nir", "qa", "saturation"):
            path = gis / f"scene-{i}-{name}.tif"
            original = np.asarray(scene[name], dtype="uint16").reshape(scene["height"], scene["width"])
            write_raster(path, original, scene)
            pixels = read_raster(path, scene)
            np.testing.assert_array_equal(pixels, original)
            group.append(pixels)
        bands.append(group)
    proof = {
        "schema": 1,
        "site": args.site,
        "arcgis_pro": arcpy.GetInstallInfo()["Version"],
        "classification_source": "arcgis-spatial-analyst" if args.spatial_analyst else "arcgis-raster-numpy-float64",
        "threshold": 0.15,
        "shape": [chip["height"], chip["width"]],
        "origin": [chip["x"], chip["y"]],
        "epsg": chip["epsg"],
        "cell_m": chip["cell"],
        "scenes": [scene["scene"] for scene in chips],
        "source_sha256": [hashlib.sha256(path.read_bytes()).hexdigest() for path in paths],
        "pixel_encoding": "row-major uint8: 0 nodata, 1 loss, 2 stable, 3 gain; zlib + base64",
    }
    examples = {}
    for name, screen in (("direct", False), ("screened", True)):
        old, new = (reflectance(group, screen) for group in bands)
        delta = new - old
        good = np.isfinite(delta)
        nodata = -32768
        classes = np.where(good, (delta >= 0.15).astype("int16") - (delta <= -0.15), nodata)
        result, _ = run(*paths, 0.15, direct=not screen)
        assert result.returncode == 0, result.stdout + result.stderr
        moonbit = json.loads(result.stdout)
        baseline = np.asarray(moonbit["classes"]).reshape(classes.shape)
        np.testing.assert_array_equal(classes, np.where(baseline == -2, nodata, baseline))
        expected_delta = np.asarray(moonbit["delta"], dtype="float64").reshape(delta.shape)
        np.testing.assert_allclose(delta, expected_delta, rtol=0, atol=1e-12)
        for raster_name, values in (("ndvi-class", classes), ("ndvi-delta", np.where(good, delta, nodata).astype("float32"))):
            peer = out / "gis" / name / f"{raster_name}.tif"
            if args.site == "feidong" and peer.is_file():
                np.testing.assert_array_equal(read_raster(peer, chip, nodata), values)
            path = gis / f"{name}-{raster_name}.tif"
            write_raster(path, values, chip, nodata)
            np.testing.assert_array_equal(read_raster(path, chip, nodata), values)
        count = {"valid": int(good.sum()), "gain": int((classes == 1).sum()),
                 "loss": int((classes == -1).sum()), "stable": int((classes == 0).sum())}
        count.update(gain_m2=count["gain"] * chip["cell"] ** 2, loss_m2=count["loss"] * chip["cell"] ** 2)
        assert all(count[k] == int(moonbit[k]) for k in count)
        class_raster = read_raster(gis / f"{name}-ndvi-class.tif", chip, nodata)
        if args.spatial_analyst:
            spatial = spatial_classes(gis, chip, name, proof["threshold"], nodata)
            np.testing.assert_array_equal(spatial, class_raster)
            class_raster = spatial
        pixels = np.where(class_raster == nodata, 0, class_raster + 2).astype("uint8").tobytes()
        proof[name] = {
            **count,
            "max_delta_error": float(np.max(np.abs(delta[good] - expected_delta[good]))),
            "classes_sha256": hashlib.sha256(pixels).hexdigest(),
            "classes_zlib_base64": base64.b64encode(zlib.compress(pixels)).decode(),
        }
        if screen:
            row, col = np.argwhere(classes == 1)[0]
            examples["retained_gain"] = (int(row), int(col))
    if args.site == "feidong":
        examples["masked_cloud"] = (9, 13)
    else:
        row, col = np.argwhere(~good & ((bands[0][2] & 8) != 0))[0]
        examples["masked_cloud"] = (int(row), int(col))
    row, col = examples["masked_cloud"]
    assert classes[row, col] == -32768 and bands[0][2][row, col] & 8
    for key, (row, col) in examples.items():
        proof[key] = {"row": row + 1, "column": col + 1, "before_qa": int(bands[0][2][row, col]),
                      "screened_delta": float(delta[row, col]) if good[row, col] else None}
    report = json.dumps(proof, indent=2) + "\n"
    (gis / "verification.json").write_text(report, encoding="utf-8")
    if args.spatial_analyst:
        arcpy.management.ClearWorkspaceCache(str(gis))
    print(report, end="")


if __name__ == "__main__":
    main()
