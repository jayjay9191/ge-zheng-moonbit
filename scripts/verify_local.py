"""Build from MoonBit source and exercise both offline cases and the CLI."""
import json
from pathlib import Path
import tempfile
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
RESULT = ROOT / "gezheng.js"
PAIR = ("data/feidong/scene-1.json", "data/feidong/scene-2.json", "0.15")


def cli(*flags):
    return subprocess.run(["node", str(RESULT), *PAIR, *flags], cwd=ROOT,
                          capture_output=True, text=True, encoding="utf-8")


def check_features():
    summary = cli("--summary")
    full = cli()
    assert summary.returncode == full.returncode == 0, (summary.stderr, full.stderr)
    small = json.loads(summary.stdout)
    large = json.loads(full.stdout)
    for name in ("valid", "gain", "loss", "gain_m2", "loss_m2", "first_qa", "second_qa"):
        assert small[name] == large[name], name
    assert "classes" not in small and "before_reason" not in small
    pixel = cli("--inspect", "10", "14")
    assert pixel.returncode == 0, pixel.stdout
    value = json.loads(pixel.stdout)
    assert value["qa_before"] & 8 and value["reason_before"] == 2 and value["delta"] is None
    denied = cli("--min-coverage", "0.70")
    assert denied.returncode == 2 and "11257/16384" in denied.stdout, denied.stdout
    source = (ROOT / PAIR[0]).read_text(encoding="utf-8")
    with tempfile.TemporaryDirectory(dir=ROOT / "_build") as scratch:
        duplicated = Path(scratch) / "duplicate-key.json"
        duplicated.write_text('{"width":1,' + source.lstrip()[1:], encoding="utf-8")
        bad = subprocess.run(["node", str(RESULT), str(duplicated), PAIR[1], PAIR[2]],
                             cwd=ROOT, capture_output=True, text=True, encoding="utf-8")
        assert bad.returncode == 2 and "INPUT ERROR" in bad.stdout, bad.stdout


def main():
    subprocess.run(["moon", "test"], check=True, cwd=ROOT)
    subprocess.run(["moon", "build", "--release", "--target", "js"], check=True, cwd=ROOT)
    shutil.copyfile(ROOT / "_build/js/release/build/cmd/main/main.js", RESULT)
    check_features()
    check_batch()
    check_arcgis_proof()
    for script in ("replay.py", "replay_land.py", "render_report.py", "render_land.py"):
        subprocess.run([sys.executable, "-X", "utf8", str(ROOT / "scripts" / script)],
                       cwd=ROOT, check=True, stdout=subprocess.DEVNULL)
        print(f"PASS {script}", flush=True)
    print("PASS coverage floor, single-pixel evidence, summary parity and both offline cases")


def check_batch():
    def execute(*args):
        return subprocess.run(["node", str(RESULT), *map(str, args)], cwd=ROOT,
                              capture_output=True, text=True, encoding="utf-8")

    official = ROOT / "data/shift-batch.json"
    records = json.loads(official.read_bytes())
    assert [row["id"] for row in records] == ["chaohu", "feidong", "nanjing", "hangzhou"]
    with tempfile.TemporaryDirectory(dir=ROOT / "_build") as scratch:
        manifest = Path(scratch) / "batch.json"
        cuts = "0.15,0.2,0.15"
        clean = execute("--batch", official, cuts)
        assert clean.returncode == 0, clean.stdout + clean.stderr
        missing = {**records[0], "id": "missing", "before": str(Path(scratch) / "absent.json")}
        manifest.write_text(json.dumps([records[0], missing, *records[1:], records[0], {"id": "bad"}]), encoding="utf-8")
        batch = execute("--batch", manifest, cuts)
        assert batch.returncode == 1, batch.stdout + batch.stderr
        result = json.loads(batch.stdout)
        assert (result["succeeded"], result["failed"]) == (4, 3)
        assert [row["id"] for row in result["rows"]] == ["chaohu", "missing", "feidong", "nanjing",
                                                        "hangzhou", "chaohu", "bad"]
        assert [row["index"] for row in result["rows"]] == list(range(1, 8))
        assert "cannot read input file" in result["rows"][1]["error"]
        assert "duplicate pair id" in result["rows"][5]["error"]
        assert "error" in result["rows"][6]
        successful = [row for row in result["rows"] if "result" in row]
        assert [row["result"] for row in successful] == [row["result"] for row in json.loads(clean.stdout)["rows"]]
        for row, original in zip(successful, records, strict=True):
            single = execute(original["before"], original["after"], "--shift-sweep", cuts, "--include-diagonals")
            assert single.returncode == 0, single.stdout + single.stderr
            assert row["result"] == json.loads(single.stdout), row["id"]
        for invalid in ("[]", "{}", "["):
            manifest.write_text(invalid, encoding="utf-8")
            assert execute("--batch", manifest, cuts).returncode == 2
        manifest.write_text('[{"id":"first","id":"second","before":"a","after":"b"}]', encoding="utf-8")
        assert execute("--batch", manifest, cuts).returncode == 2
        manifest.write_text(json.dumps([missing, 7]), encoding="utf-8")
        rejected = execute("--batch", manifest, cuts)
        assert rejected.returncode == 1, rejected.stdout + rejected.stderr
        outcomes = json.loads(rejected.stdout)
        assert (outcomes["succeeded"], outcomes["failed"]) == (0, 2)
        assert [row["id"] for row in outcomes["rows"]] == ["missing", "row 2"]
        assert all("error" in row for row in outcomes["rows"])
        assert execute("--batch", official, "0.15,0").returncode == 2
    print("PASS mixed four-site batch matches single-pair output and retains the failed row")


def check_arcgis_proof():
    recorded = json.loads((ROOT / "docs/nanjing-arcgis.json").read_bytes())
    for mode, flags in (("direct", ("--direct",)), ("screened", ())):
        result = subprocess.run(
            ["node", str(RESULT), "data/nanjing/scene-1.json", "data/nanjing/scene-2.json",
             "0.15", "--summary", *flags], cwd=ROOT, check=True, capture_output=True, encoding="utf-8")
        fresh = json.loads(result.stdout)
        assert recorded["shape"] == [fresh["height"], fresh["width"]]
        assert recorded["scenes"] == [fresh["first_scene"], fresh["second_scene"]]
        assert recorded["epsg"] == fresh["epsg"] and recorded["cell_m"] == fresh["cell"]
        for key in ("valid", "gain", "loss", "stable", "gain_m2", "loss_m2"):
            assert recorded[mode][key] == int(fresh[key]), key
    print("PASS current CLI agrees with both archived Nanjing ArcGIS validation modes")


if __name__ == "__main__":
    main()
