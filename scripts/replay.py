
"""Offline regression and independent integer-ratio reference for the bundled chips."""
import json
from collections import Counter
from fractions import Fraction
from pathlib import Path
import subprocess
import sys
from time import perf_counter

from source_manifest import load_pair

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
OUT = ROOT / "results"


def run(first, second, cutoff, direct=False):
    start = perf_counter()
    result = subprocess.run(["node", str(ROOT / "gezheng.js"), str(first), str(second),
                             str(cutoff), *(["--direct"] if direct else [])], check=False, capture_output=True, encoding="utf-8")
    return result, round((perf_counter() - start) * 1000, 1)


def reference_reason(chip, i, screen_qa):
    qa = chip["qa"][i] if screen_qa else 0
    r, n = chip["red"][i], chip["nir"][i]
    if r == 0 or n == 0 or qa & 1:
        return 1
    for mask, reason in ((14, 2), (16, 3), (32, 4)):
        if qa & mask:
            return reason
    if screen_qa and chip["saturation"][i] & 0b11000:
        return 5
    if screen_qa and chip["saturation"][i] & (1 << 11):
        return 7
    return 0 if 7273 <= r <= 43636 and 7273 <= n <= 43636 else 6


def ndvi_ratio(chip, i):
    r, n = chip["red"][i], chip["nir"][i]
    a, b = 11 * r - 80000, 11 * n - 80000
    return Fraction(b - a, a + b)


def reference(chip, i, screen_qa=True):
    return None if reference_reason(chip, i, screen_qa) else ndvi_ratio(chip, i)


def locations(chip):
    return {
        (chip["x"] + col * chip["cell"], chip["y"] - row * chip["cell"]):
            row * chip["width"] + col
        for row in range(chip["height"]) for col in range(chip["width"])
    }


def verify(result, a, b, threshold, screen_qa=True):
    if not __debug__:
        raise RuntimeError("enable Python assertions for evidence replay")
    assert result["qa_screened"] is screen_qa
    assert result["first_scene"] == a["scene"] and result["second_scene"] == b["scene"]
    assert result["first_date"] == a["date"] and result["second_date"] == b["date"]
    assert result["epsg"] == a["epsg"] == b["epsg"]
    assert result["cell"] == a["cell"] == b["cell"]
    cut = float(threshold)
    assert type(result["threshold"]) in (int, float) and result["threshold"] == cut
    first, second = locations(a), locations(b)
    points = [point for point in first if point in second]
    count = len(points)
    xs, ys = zip(*points)
    assert (result["x"], result["y"]) == (min(xs), max(ys))
    assert (result["width"], result["height"]) == (len(set(xs)), len(set(ys)))
    for key in ("ndvi_before", "ndvi_after", "delta", "water_code", "classes", "before_reason", "after_reason"):
        assert len(result[key]) == count, key
    counts = {-2: 0, -1: 0, 0: 0, 1: 0}
    reasons = Counter(), Counter()
    max_error = 0.0
    delta_sum = 0.0
    largest_delta = 0.0
    water_counts = [0, 0, 0, 0]
    land_change = {-1: 0, 0: 0, 1: 0}
    for i, point in enumerate(points):
        ia, ib = first[point], second[point]
        before_reason = reference_reason(a, ia, screen_qa)
        after_reason = reference_reason(b, ib, screen_qa)
        for key, reason, totals in zip(("before_reason", "after_reason"),
                                       (before_reason, after_reason), reasons, strict=True):
            actual_reason = result[key][i]
            assert type(actual_reason) is int and actual_reason == reason, (key, i)
            totals[reason] += 1
        x = None if before_reason else ndvi_ratio(a, ia)
        y = None if after_reason else ndvi_ratio(b, ib)
        for field, value in (("ndvi_before", x), ("ndvi_after", y)):
            actual = result[field][i]
            if value is None:
                assert actual is None, (field, i)
            else:
                assert actual == float(value), (field, i, actual, float(value))
        if x is None or y is None:
            label = -2
            assert result["water_code"][i] == -1
            assert result["delta"][i] is None, i
        else:
            d = float(y - x)
            delta_sum += d
            largest_delta = max(largest_delta, abs(d))
            label = int(d >= cut) - int(d <= -cut)
            a_is_water = bool(a["qa"][ia] & 128)
            b_is_water = bool(b["qa"][ib] & 128)
            code = int(a_is_water) + 2 * int(b_is_water)
            assert code == result["water_code"][i]
            water_counts[code] += 1
            if code == 0:
                land_change[label] += 1
            err = abs(d - result["delta"][i])
            assert err == 0.0, (i, err)
            max_error = max(max_error, err)
        assert type(result["classes"][i]) is int and result["classes"][i] == label, i
        counts[label] += 1
    assert [result[k] for k in ("excluded", "loss", "stable", "gain")] == [
        counts[k] for k in (-2, -1, 0, 1)]
    assert result["overlap"] == count
    assert result["valid"] == count - counts[-2]
    assert result["valid_fraction"] == (count - counts[-2]) / count
    qa_fields = ("fill", "cloud", "shadow", "snow", "saturated", "unusable_signal", "terrain_occluded")
    for key, totals in zip(("first_qa", "second_qa"), reasons, strict=True):
        assert set(result[key]) == set(qa_fields), key
        for i, name in enumerate(qa_fields, 1):
            actual_count = result[key][name]
            assert type(actual_count) is int and actual_count == totals[i], (key, name)
    valid = count - counts[-2]
    assert result["mean_delta"] == delta_sum / valid
    assert result["max_abs_delta"] == largest_delta
    for key, expected_area in (("gain_m2", counts[1] * 900), ("loss_m2", counts[-1] * 900)):
        area = result[key]
        assert type(area) in (int, str) and str(area) == str(expected_area), (key, area, expected_area)
    keys = ("both_nonwater_valid", "before_only_water", "after_only_water", "both_water")
    assert [result[k] for k in keys] == water_counts
    assert result["both_nonwater_gain"] == land_change[1]
    assert result["both_nonwater_loss"] == land_change[-1]
    return max_error


def main():
    OUT.mkdir(exist_ok=True)
    (first, second), (a, b) = load_pair(ROOT, DATA / "sources.json")
    shifted = OUT / "half-pixel-input.json"
    shifted.write_text(json.dumps({**a, "x": a["x"] + 15}, separators=(",", ":")), encoding="utf-8")
    results = {}
    for name, after, after_payload in (("same", first, a), ("half", shifted, None), ("change", second, b)):
        run_result, duration = run(first, after, 0.15)
        if name == "half":
            assert run_result.returncode != 0 and "east 15 m" in run_result.stdout, run_result
            results[name] = {"status": "blocked", "message": run_result.stdout.strip(),
                             "exit_code": run_result.returncode, "run_ms": duration}
            continue
        assert run_result.returncode == 0, run_result
        output = json.loads(run_result.stdout)
        error = verify(output, a, after_payload, 0.15)
        if name == "same":
            assert output["gain"] == output["loss"] == output["max_abs_delta"] == 0
        (OUT / f"{name}.json").write_text(run_result.stdout, encoding="utf-8")
        results[name] = {k: v for k, v in output.items() if k not in ("classes", "delta", "ndvi_before", "ndvi_after", "water_code", "before_reason", "after_reason")}
        results[name].update(status="ok", reference_max_error=error, run_ms=duration)
    sensitivity = {}
    for cutoff in (0.10, 0.20):
        trial, _ = run(first, second, cutoff)
        assert trial.returncode == 0, trial
        payload = json.loads(trial.stdout)
        verify(payload, a, b, cutoff)
        sensitivity[str(cutoff)] = {k: payload[k] for k in ("gain", "loss", "stable", "both_nonwater_gain", "both_nonwater_loss")}
    results["sensitivity"] = sensitivity
    (OUT / "summary.json").write_text(json.dumps(results, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps(results, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()

