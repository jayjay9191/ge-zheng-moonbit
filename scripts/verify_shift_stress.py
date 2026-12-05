"""Independent offset classifier for five- and nine-position stress tests."""
import argparse
from fractions import Fraction
import json
import math
from pathlib import Path
from random import Random
from struct import pack, unpack
import subprocess
from tempfile import TemporaryDirectory
from source_manifest import CATALOG_NAME, load_pair

ROOT = Path(__file__).resolve().parents[1]
CLI = ("moon", "run", "cmd/main", "--")
SITES = {
    "chaohu": "data",
    "feidong": "data/feidong",
    "nanjing": "data/nanjing",
    "hangzhou": "data/hangzhou",
}
OFFSETS = [(0, 0), (1, 0), (-1, 0), (0, 1), (0, -1)]
DIAGONALS = [(dc, dr) for dc in (1, -1) for dr in (1, -1)]
SAVED_SWEEP_CUTS = (0.10, 0.15, 0.20)


def ndvi(chip, index, screen):
    red, nir = (chip[band][index] for band in ("red", "nir"))
    if not (7273 <= red <= 43636 and 7273 <= nir <= 43636):
        return None
    if screen and (chip["qa"][index] & 63 or chip["saturation"][index] & 2072):
        return None
    return Fraction(11 * (nir - red), 11 * (nir + red) - 160000)


def reference_deltas(a, b, screen, offsets):
    # Derive candidate indices independently from absolute easting and northing.
    dx = (b["x"] - a["x"]) // a["cell"]
    dy = (a["y"] - b["y"]) // a["cell"]
    xs = range(max(0, dx + 1), min(a["width"], dx + b["width"] - 1))
    ys = range(max(0, dy + 1), min(a["height"], dy + b["height"] - 1))
    deltas = []
    for row in ys:
        for col in xs:
            previous = ndvi(a, row * a["width"] + col, screen)
            values = [ndvi(b, (row - dy + dr) * b["width"] + col - dx + dc, screen)
                      for dc, dr in offsets]
            if previous is None or None in values:
                deltas.append(None)
                continue
            # Rational DN calculation, rounded only at the public Double boundary.
            deltas.append([float(value - previous) for value in values])
    return xs, ys, deltas


def reference(a, b, cut, screen, offsets):
    xs, ys, deltas = reference_deltas(a, b, screen, offsets)
    cut = float(cut)
    scans = [[] for _ in offsets]
    codes = []
    for row in deltas:
        if row is None:
            codes.append(-2)
            continue
        verdicts = [int(delta >= cut) - int(delta <= -cut) for delta in row]
        for scan, verdict in zip(scans, verdicts, strict=True):
            scan.append(verdict)
        codes.append(verdicts[0] if len(set(verdicts)) == 1 else 2)
    return xs, ys, scans, codes


def run(*args, ok=True):
    result = subprocess.run([*CLI, *map(str, args)], cwd=ROOT,
                            capture_output=True, encoding="utf-8", timeout=60)
    assert result.returncode == (0 if ok else 2), result.stdout + result.stderr
    return json.loads(result.stdout) if ok else result.stdout


def verify_geotiff(actual, a, b, xs, ys, codes):
    import rasterio
    from export_geotiff import export

    with TemporaryDirectory() as temp:
        directory = Path(temp)
        source = directory / "alignment.json"
        source.write_text(json.dumps(actual), encoding="utf-8")
        path, = export(source, directory)
        with rasterio.open(path) as raster:
            assert raster.crs.to_epsg() == a["epsg"]
            assert raster.shape == (len(ys), len(xs))
            assert tuple(raster.transform)[:6] == (30, 0, a["x"] + 30 * xs.start,
                                                   0, -30, a["y"] - 30 * ys.start)
            assert raster.nodata == -32768
            assert raster.read_masks(1).ravel().tolist() == [0 if value == -2 else 255 for value in codes]
            assert raster.read(1).ravel().tolist() == [-32768 if value == -2 else value for value in codes]
            assert raster.tags()["before"] == a["scene"] and raster.tags()["after"] == b["scene"]


def verify_class_geotiff(folder):
    import rasterio
    from export_geotiff import export

    paths, (a, b) = load_pair(ROOT, ROOT / folder / "sources.json")
    dx = (b["x"] - a["x"]) // 30
    dy = (a["y"] - b["y"]) // 30
    xs = range(max(0, dx), min(a["width"], dx + b["width"]))
    ys = range(max(0, dy), min(a["height"], dy + b["height"]))
    expected = []
    for row in ys:
        for col in xs:
            before = ndvi(a, row * a["width"] + col, True)
            after = ndvi(b, (row - dy) * b["width"] + col - dx, True)
            expected.append(None if before is None or after is None else float(after - before))

    # An archived pixel at the exact cutoff loses that classification after
    # narrowing if Float32 rounds its magnitude toward zero.
    sample = next(i for i, delta in enumerate(expected)
                  if delta is not None and abs(unpack("f", pack("f", delta))[0]) < abs(delta))
    cut = abs(expected[sample])
    actual = run(*paths, cut)
    classes = [-32768 if delta is None else int(delta >= cut) - int(delta <= -cut)
               for delta in expected]
    masks = [0 if delta is None else 255 for delta in expected]

    with TemporaryDirectory() as temp:
        directory = Path(temp)
        source = directory / "class.json"
        source.write_text(json.dumps(actual), encoding="utf-8")
        class_path, delta_path = export(source, directory)
        for path in (class_path, delta_path):
            with rasterio.open(path) as raster:
                assert raster.crs.to_epsg() == a["epsg"]
                assert raster.shape == (len(ys), len(xs))
                assert tuple(raster.transform)[:6] == (30, 0, a["x"] + 30 * xs.start,
                                                       0, -30, a["y"] - 30 * ys.start)
                assert raster.nodata == -32768
                assert raster.read_masks(1).ravel().tolist() == masks
                samples = raster.read(1).ravel().tolist()
                if path == class_path:
                    assert samples == classes
                else:
                    assert raster.dtypes == ("float32",)
                    for stored, delta in zip(samples, expected, strict=True):
                        if delta is None:
                            assert stored == -32768
                        else:
                            assert abs(stored - delta) < 1e-7
                    assert abs(samples[sample]) < cut and classes[sample] in (-1, 1)
        float32_size = delta_path.stat().st_size

        exact_class, exact_delta = export(source, directory / "exact", float64=True)
        with rasterio.open(exact_class) as labels, rasterio.open(exact_delta) as precise:
            values = precise.read(1).ravel().tolist()
            assert values[sample] == expected[sample], (folder, sample, cut, values[sample])
            assert precise.dtypes == ("float64",)
            assert precise.crs.to_epsg() == a["epsg"]
            assert precise.shape == (len(ys), len(xs))
            assert tuple(precise.transform)[:6] == (30, 0, a["x"] + 30 * xs.start,
                                                    0, -30, a["y"] - 30 * ys.start)
            assert precise.nodata == -32768
            assert precise.read_masks(1).ravel().tolist() == masks
            stored_cut = float(precise.tags()["threshold"])
            assert stored_cut == cut
            assert values == [-32768 if delta is None else delta for delta in expected]
            recovered = [-32768 if not mask else int(delta >= stored_cut) - int(delta <= -stored_cut)
                         for delta, mask in zip(values, masks, strict=True)]
            assert labels.read(1).ravel().tolist() == recovered == classes
        exact_size = exact_delta.stat().st_size
        row, col = divmod(sample, len(xs))
        print(f"PASS {folder} Float64 cutoff {cut!r}, row={row + 1} col={col + 1}: "
              f"{len(expected)} exact GDAL pixels, Float32/Float64 bytes {float32_size}/{exact_size}")
        if folder != "data/nanjing":
            return

        # Both sample values round to Float32 0.5, but only the exact
        # threshold belongs to the gain class in the original JSON.
        boundary = dict(actual, width=2, height=1, threshold=0.5,
                        classes=[0, 1], delta=[math.nextafter(0.5, 0.0), 0.5])
        source.write_text(json.dumps(boundary), encoding="utf-8")
        class_path, delta_path = export(source, directory / "boundary")
        with rasterio.open(class_path) as classes_at_cut, rasterio.open(delta_path) as rounded:
            assert classes_at_cut.read(1).tolist() == [[0, 1]]
            assert rounded.read(1).tolist() == [[0.5, 0.5]]

        sample = next(i for i, mask in enumerate(masks) if mask)
        wrong_class = 0 if actual["classes"][sample] != 0 else 1
        for band, invalid in (("classes", 1.25), ("classes", 65537),
                              ("classes", wrong_class), ("delta", "0.5"),
                              ("delta", float("nan")), ("delta", None)):
            malformed = dict(actual)
            malformed[band] = actual[band].copy()
            malformed[band][sample] = invalid
            source.write_text(json.dumps(malformed), encoding="utf-8")
            destination = directory / "invalid"
            try:
                export(source, destination)
            except ValueError:
                assert not destination.exists()
            else:
                raise AssertionError((band, invalid))
        for name, changes in (
            ("noninteger pixel size", {"cell": 30.0}),
            ("boolean origin", {"x": True}),
            ("non-UTM projection", {"epsg": 4326}),
            ("invalid QA flag", {"qa_screened": "true"}),
            ("mixed audit modes", {"stability": [0, 0]}),
        ):
            invalid = dict(boundary, **changes)
            source.write_text(json.dumps(invalid), encoding="utf-8")
            destination = directory / "invalid"
            try:
                export(source, destination)
            except ValueError:
                assert not destination.exists()
            else:
                raise AssertionError(name)
        invalid = {key: value for key, value in boundary.items() if key not in ("classes", "delta")}
        invalid.update(stability=[0, 0], threshold=0)
        source.write_text(json.dumps(invalid), encoding="utf-8")
        try:
            export(source, directory / "invalid")
        except ValueError:
            assert not (directory / "invalid").exists()
        else:
            raise AssertionError("a stability grid needs a valid threshold")
        print("PASS GeoTIFF rejects invalid metadata and mixed audit grids before writing")


def verify_source_manifest():
    manifest = ROOT / "data/nanjing/sources.json"
    load_pair(ROOT, manifest)
    with TemporaryDirectory() as folder:
        altered = Path(folder) / "sources.json"
        altered.with_name(CATALOG_NAME).write_bytes(manifest.with_name(CATALOG_NAME).read_bytes())
        entries = json.loads(manifest.read_bytes())
        cases = [[entries[0], entries[0]]]
        candidate = json.loads(manifest.read_bytes())
        candidate[0]["center_lonlat"] = [0, 0]
        cases.append(candidate)
        for band, column in (("nir", 3671), ("qa", -1)):
            candidate = json.loads(manifest.read_bytes())
            candidate[0]["assets"][band]["window"][0] = column
            cases.append(candidate)
        for candidate in cases:
            altered.write_text(json.dumps(candidate), encoding="utf-8")
            try:
                load_pair(ROOT, altered)
            except ValueError:
                continue
            raise AssertionError("invalid scene pair, band window or crop center was accepted")
    print("PASS archived source pair rejects duplicate scenes, invalid band windows and altered crop centers")


def verify_sweep(paths, a, b, screen, offsets, flags, *, boundary=False):
    xs, ys, grid = reference_deltas(a, b, screen, offsets)
    deltas = [row for row in grid if row is not None]
    cuts = [0.2, 0.1, 0.15, 0.15, 2.0, 0.05]
    if boundary:
        maxima = (max(map(abs, row)) for row in deltas)
        pivot = next(magnitude for magnitude in maxima if 0.0 < magnitude < 2.0)
        prior, following = math.nextafter(pivot, 0.0), math.nextafter(pivot, math.inf)
        cuts.extend((following, pivot, prior, pivot))
    actual = run(*paths, "--shift-sweep", ",".join(map(str, cuts)), *flags)
    assert actual["offsets"] == len(offsets)
    assert actual["qa_screened"] == screen
    assert [row["threshold"] for row in actual["rows"]] == cuts
    assert (actual["x"], actual["y"], actual["width"], actual["height"]) == (
        a["x"] + 30 * xs.start, a["y"] - 30 * ys.start, len(xs), len(ys))
    assert actual["valid"] == len(deltas)
    assert actual["valid_fraction"] == len(deltas) / (len(xs) * len(ys))
    reference_counts = {}
    reference_directions = {}
    for cut, row in zip(cuts, actual["rows"], strict=True):
        if cut not in reference_counts:
            classified = [[int(delta >= cut) - int(delta <= -cut) for delta in values]
                          for values in deltas]
            votes = [set(values) for values in classified]
            reference_counts[cut] = (900 * sum(0 not in v for v in votes),
                                     900 * sum(v != {0} for v in votes),
                                     sum({-1, 1} <= v for v in votes))
            reference_directions[cut] = expected_direction(list(zip(*classified, strict=True)))
        bounds = row["bounds"]
        assert (int(bounds["certain_change_m2"]), int(bounds["possible_change_m2"]),
                bounds["opposite_direction"]) == reference_counts[cut], (cut, row)
        assert row["directional_net"] == reference_directions[cut], (cut, row)
    if boundary:
        assert reference_counts[pivot][1] > reference_counts[following][1]
        print(f"PASS {b['scene']} sweep: cutoff {pivot!r}, both adjacent Doubles and repeated cutoff")
    return reference_directions


def expected_direction(scans):
    nets = [sum(scan) for scan in scans]
    votes = [set(pixel) for pixel in zip(*scans, strict=True)]
    expected = {
        "aligned_net": nets[0],
        "shared_minimum": min(nets),
        "shared_maximum": max(nets),
        "pixelwise_minimum": sum(map(min, votes)),
        "pixelwise_maximum": sum(map(max, votes)),
    }
    assert expected["pixelwise_minimum"] <= min(nets) <= max(nets) <= expected["pixelwise_maximum"]
    return expected


def verify_direction(actual, scans):
    expected = expected_direction(scans)
    assert actual["directional_net"] == expected
    return expected


def verify_hangzhou_qa(paths, a, b):
    for field in ("epsg", "x", "y", "cell", "width", "height"):
        assert a[field] == b[field], field
    count = a["width"] * a["height"]
    impact = run(*paths, 0.15, "--qa-impact")
    for screen, label in ((False, "unscreened"), (True, "screened")):
        codes = []
        for index in range(count):
            first, second = ndvi(a, index, screen), ndvi(b, index, screen)
            if first is not None and second is not None:
                delta = float(second - first)
                codes.append(int(delta >= 0.15) - int(delta <= -0.15))
        assert impact[label] == dict(
            valid=len(codes), excluded=count - len(codes), gain=codes.count(1),
            loss=codes.count(-1), stable=codes.count(0))
    direct, screened = impact["unscreened"], impact["screened"]
    qa_removed = direct["valid"] - screened["valid"]
    changes_removed = direct["gain"] + direct["loss"] - screened["gain"] - screened["loss"]
    assert impact["qa_added_exclusions"] == qa_removed == 918
    assert impact["changed_removed"] == changes_removed == 336
    print(f"PASS Hangzhou independent QA impact: {qa_removed} extra exclusions, {changes_removed} fewer changes")


def verify_cropped_pairs(args):
    paths, chips = load_pair(ROOT, ROOT / "data/nanjing/sources.json")
    # Crop one date at a time to verify nonzero offsets in both directions.
    width, height, c0, r0 = 119, 121, 3, 2
    offsets = OFFSETS + DIAGONALS
    with TemporaryDirectory() as temp:
        for cropped in (0, 1):
            chip = chips[cropped]
            clipped = dict(chip, width=width, height=height,
                           x=chip["x"] + 30 * c0, y=chip["y"] - 30 * r0)
            for band in ("red", "nir", "qa", "saturation"):
                src = chip[band]
                clipped[band] = [src[row * chip["width"] + col]
                                 for row in range(r0, r0 + height)
                                 for col in range(c0, c0 + width)]
            a, b = (clipped, chips[1]) if cropped == 0 else (chips[0], clipped)
            xs, ys, scans, codes = reference(a, b, Fraction(3, 20), True, offsets)
            path = Path(temp) / f"cropped-{cropped}.json"
            path.write_text(json.dumps(clipped), encoding="utf-8")
            pair = (path, paths[1]) if cropped == 0 else (paths[0], path)
            flags = ["--include-diagonals"]
            actual = run(*pair, 0.15, "--shift-stress", *flags)
            assert actual["stability"] == codes
            verify_direction(actual, scans)
            if args.geotiff:
                verify_geotiff(actual, a, b, xs, ys, codes)
            verify_sweep(pair, a, b, True, offsets, flags)
    print("PASS cropped real pairs with both signs of row and column offsets")


def verify_synthetic_pairs():
    rng = Random(20261125)

    def chip(scene, day, x, y):
        width, height = rng.randrange(8, 13), rng.randrange(8, 13)
        cells = width * height
        return dict(scene=scene, date=day, epsg=32650, x=x, y=y, cell=30,
                    width=width, height=height,
                    red=[rng.randrange(10000, 28000) for _ in range(cells)],
                    nir=[rng.randrange(10000, 36000) for _ in range(cells)],
                    qa=[rng.choice((1, 2, 4, 8, 16, 32, 64, 128)) if rng.randrange(15) == 0 else 0
                        for _ in range(cells)],
                    saturation=[rng.choice((1, 8, 16, 2048)) if rng.randrange(25) == 0 else 0
                                for _ in range(cells)])

    with TemporaryDirectory() as temp:
        paths = [Path(temp) / name for name in ("before.json", "after.json")]
        for case in range(48):
            a = chip("synthetic-before", "2024-09-09", 300000, 3500000)
            b = chip("synthetic-after", "2024-09-25", a["x"] + rng.randrange(-2, 3) * 30,
                     a["y"] + rng.randrange(-2, 3) * 30)
            for path, data in zip(paths, (a, b), strict=True):
                path.write_text(json.dumps(data), encoding="utf-8")
            screen = case % 3 != 0
            offsets = OFFSETS + DIAGONALS if case % 2 else OFFSETS
            flags = [] if screen else ["--direct"]
            if case % 2:
                flags.append("--include-diagonals")
            verify_sweep(paths, a, b, screen, offsets, flags)
    print("PASS 48 seeded synthetic pairs x 6 thresholds against independent Fraction bounds")


def verify_alignment_boundaries():
    before = dict(scene="boundary-before", date="2024-09-09", epsg=32650,
                  x=300000, y=3500000, width=4, height=4, cell=30,
                  red=[20000] * 16, nir=[20000] * 16, qa=[0] * 16, saturation=[0] * 16)
    after = dict(before, scene="boundary-after", date="2024-09-25", nir=[35000] * 16,
                 qa=[8] + [0] * 15, saturation=[0] * 15 + [2048])
    with TemporaryDirectory() as temp:
        a, b = (Path(temp) / f"{name}.json" for name in ("before", "after"))
        a.write_text(json.dumps(before), encoding="utf-8")
        b.write_text(json.dumps(after), encoding="utf-8")
        cross = run(a, b, 0.15, "--shift-stress", "--min-coverage", 1)
        assert cross["stability"] == [1, 1, 1, 1]
        square = run(a, b, 0.15, "--shift-stress", "--include-diagonals", "--min-coverage", 0.5)
        assert square["stability"] == [-2, 1, 1, -2]
        sweep = run(a, b, "--shift-sweep", "0.15", "--include-diagonals", "--min-coverage", 0.5)
        assert (sweep["valid"], sweep["valid_fraction"]) == (2, 0.5)
        assert sweep["rows"][0]["bounds"] == square["pixelwise_change_bounds"]
        next_fraction = math.nextafter(0.5, math.inf)
        for mode in ((0.15, "--shift-stress"), ("--shift-sweep", "0.15")):
            denied = run(a, b, *mode, "--include-diagonals", "--min-coverage", next_fraction, ok=False)
            assert "2/4 is below minimum" in denied
        direct = run(a, b, 0.15, "--shift-stress", "--include-diagonals", "--direct", "--min-coverage", 1)
        assert direct["stability"] == [1, 1, 1, 1]
        print("PASS alignment coverage accepts exactly 2/4, rejects the next Double and honours direct mode")

        edge = dict(after, x=before["x"] + 90)
        b.write_text(json.dumps(edge), encoding="utf-8")
        assert run(a, b, 0.15, "--summary", "--direct")["valid"] == 4
        assert "no common footprint" in run(a, b, 0.15, "--shift-stress", "--direct", ok=False)
        print("PASS an overlapping edge remains usable for direct comparison but has no offset footprint")

        narrow = dict(before, height=3, **{
            band: before[band][:12] for band in ("red", "nir", "qa", "saturation")
        })
        dark = dict(narrow, scene="boundary-after", date="2024-09-25")
        dark["nir"] = [20000] * 5 + [8000] + [20000] * 6
        a.write_text(json.dumps(narrow), encoding="utf-8")
        b.write_text(json.dumps(dark), encoding="utf-8")
        actual = run(a, b, 0.15, "--shift-stress")
        _, _, scans, _ = reference(narrow, dark, Fraction(3, 20), True, OFFSETS)
        bounds = verify_direction(actual, scans)
        assert (bounds["shared_minimum"], bounds["pixelwise_minimum"]) == (-1, -2)
        print("PASS one dark pixel gives a rigid minimum of -1 and a pixelwise minimum of -2")


def verify_saved_sweep(paths, saved, site):
    assert tuple(row["threshold"] for row in saved["rows"]) == SAVED_SWEEP_CUTS, (
        f"{site}: offline sweep must contain exactly the required thresholds {SAVED_SWEEP_CUTS}")
    cuts = ",".join(map(str, SAVED_SWEEP_CUTS))
    actual = run(*paths, "--shift-sweep", cuts, "--include-diagonals")
    assert actual == saved, f"{site}: offline sweep differs from CLI replay"
    print(f"PASS {site} saved sweep: {len(saved['rows'])} rows match the CLI")


def main():
    global CLI
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cli", type=Path, help="use a prebuilt JavaScript CLI with Node.js")
    parser.add_argument("--site", choices=SITES, help="verify only the selected Landsat site")
    parser.add_argument("--quick", action="store_true", help="verify nine-position QA (Nanjing by default)")
    parser.add_argument("--saved-sweeps", type=Path, metavar="DIR",
                        help="also compare the CLI output with named sweep JSON files from the offline bundle")
    parser.add_argument("--geotiff", action="store_true", help="also verify the exported raster through GDAL")
    args = parser.parse_args()
    if not __debug__:
        parser.error("enable Python assertions (remove -O or PYTHONOPTIMIZE)")
    if args.cli is not None:
        cli = args.cli.resolve()
        if not cli.is_file():
            parser.error(f"JavaScript CLI not found: {cli}")
        CLI = ("node", str(cli))
    verify_source_manifest()
    selected_site = args.site or ("nanjing" if args.quick else None)
    sites = (selected_site,) if selected_site else tuple(SITES)
    for site in sites:
        folder = SITES[site]
        paths, (a, b) = load_pair(ROOT, ROOT / folder / "sources.json")
        if args.saved_sweeps is not None:
            saved = json.loads((args.saved_sweeps / f"{site}.json").read_bytes())
            verify_saved_sweep(paths, saved, site)
        if folder == SITES["hangzhou"]:
            verify_hangzhou_qa(paths, a, b)
        for screen in (True, False):
            for diagonals in (False, True):
                if args.quick and not (screen and diagonals):
                    continue
                offsets = OFFSETS + DIAGONALS if diagonals else OFFSETS
                xs, ys, scans, codes = reference(a, b, Fraction(3, 20), screen, offsets)
                flags = [] if screen else ["--direct"]
                if diagonals:
                    flags.append("--include-diagonals")
                actual = run(*paths, 0.15, "--shift-stress", *flags)
                assert actual["stability"] == codes
                if args.geotiff:
                    verify_geotiff(actual, a, b, xs, ys, codes)
                valid = len(scans[0])
                assert actual["valid"] == valid
                directions = verify_sweep(paths, a, b, screen, offsets, flags,
                                          boundary=screen and diagonals)
                assert actual["width"] == len(xs) and actual["height"] == len(ys)
                assert actual["x"] == a["x"] + xs.start * 30
                assert actual["y"] == a["y"] - ys.start * 30
                assert actual["epsg"] == a["epsg"] and actual["cell"] == 30
                assert [(s["dc"], s["dr"]) for s in actual["scenarios"]] == offsets
                for scenario, scan in zip(actual["scenarios"], scans, strict=True):
                    assert (scenario["gain"], scenario["loss"], scenario["stable"]) == (
                        scan.count(1), scan.count(-1), scan.count(0))
                    assert scenario["different_from_base"] == sum(
                        x != y for x, y in zip(scan, scans[0], strict=True))
                areas = [900 * (scan.count(1) + scan.count(-1)) for scan in scans]
                assert (int(actual["min_change_m2"]), int(actual["max_change_m2"])) == (min(areas), max(areas))
                assert actual["unstable"] == codes.count(2)
                votes = [set(pixel) for pixel in zip(*scans, strict=True)]
                lower = 900 * sum(0 not in vote for vote in votes)
                upper = 900 * sum(bool(vote - {0}) for vote in votes)
                flips = sum({-1, 1} <= vote for vote in votes)
                bounds = actual["pixelwise_change_bounds"]
                assert (int(bounds["certain_change_m2"]), int(bounds["possible_change_m2"]),
                        bounds["opposite_direction"]) == (lower, upper, flips)
                assert lower <= min(areas) <= max(areas) <= upper
                expected_net = verify_direction(actual, scans)
                if folder == SITES["hangzhou"] and screen and diagonals:
                    assert valid == 13294
                    assert (expected_net["aligned_net"], expected_net["shared_minimum"],
                            expected_net["shared_maximum"]) == (248, -9, 465)
                    assert directions[0.15] == expected_net
                    low = directions[0.05]
                    assert (low["aligned_net"], low["shared_minimum"], low["shared_maximum"]) == (-428, -428, 377)
                    print("PASS Hangzhou aligned net changes from -428 at 0.05 to +248 at 0.15")
                print(f"{folder} QA={screen} offsets={len(offsets)}: {valid} valid, "
                      f"{codes.count(2)} unstable, pixelwise bounds {lower}..{upper} m^2, {flips} sign flips")
                print(f"  signed net pixels: {expected_net}")
                if diagonals:
                    if not args.quick:
                        assert valid <= axial_valid
                    extra = sum(len(set(row[:5])) == 1 and len(set(row)) > 1
                                for row in zip(*scans, strict=True))
                    print(f"  same nine-position footprint: {extra} newly unstable due to diagonals")
                else:
                    axial_valid = valid
    if args.geotiff:
        for site in sites:
            verify_class_geotiff(SITES[site])
    verify_alignment_boundaries()
    if args.quick:
        print(f"\n{selected_site} · 原位与偏移 · QA 开启 · 九种取样 · 净变化像元")
        print("阈值 | 原位净变化 | 整图统一偏移范围")
        for cut in (0.05, 0.15, 0.20):
            outcome = directions[cut]
            print(f"{cut:.2f} | 原位 {outcome['aligned_net']:+d} | "
                  f"{outcome['shared_minimum']:+d} 至 {outcome['shared_maximum']:+d}")
    if selected_site:
        return
    verify_cropped_pairs(args)
    verify_synthetic_pairs()
    paths, _ = load_pair(ROOT, ROOT / "data/feidong/sources.json")
    assert "below minimum" in run(*paths, 0.15, "--shift-stress", "--min-coverage", 1, ok=False)
    assert "choose only one" in run(*paths, 0.15, "--shift-stress", "--summary", ok=False)
    assert "requires --shift-stress" in run(*paths, 0.15, "--include-diagonals", ok=False)
    assert "requires comma-separated thresholds" in run(*paths, "--shift-sweep", ok=False)
    assert "NDVI threshold" in run(*paths, "--shift-sweep", "0.1,0", ok=False)
    assert "choose only one" in run(*paths, "--shift-sweep", "0.1", "--summary", ok=False)


if __name__ == "__main__":
    main()
