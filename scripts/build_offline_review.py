"""Build and independently replay a four-site offline acceptance ZIP."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from source_manifest import CATALOG_NAME, load_pair
from verify_arcgis_baselines import MANIFESTS


ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "gezheng.js"
REPLAY = (
    ("verify_arcgis_baselines.py", "--cli", "gezheng.js"),
    ("verify_shift_stress.py", "--cli", "gezheng.js", "--saved-sweeps", "sweeps"),
)


def pack(output):
    commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    files = [
        "gezheng.js", "LICENSE", "data/shift-batch.json", "docs/verification-report.md",
        "格证-实测报告.html", "格证-肥东对照报告.html",
        "scripts/source_manifest.py", "scripts/verify_arcgis_baselines.py",
        "scripts/verify_shift_stress.py",
    ]
    for site, manifest in MANIFESTS.items():
        paths, _ = load_pair(ROOT, ROOT / manifest)
        catalog = Path(manifest).with_name(CATALOG_NAME).as_posix()
        files.extend([manifest, catalog, f"docs/{site}-arcgis.json",
                      *(p.relative_to(ROOT).as_posix() for p in paths)])
    content = {name: (ROOT / name).read_bytes() for name in files}
    batch = subprocess.check_output(
        ["node", str(CLI), "--batch", "data/shift-batch.json", "0.10,0.15,0.20"], cwd=ROOT,
    )
    rows = json.loads(batch)["rows"]
    assert [row["id"] for row in rows] == list(MANIFESTS)
    for row in rows:
        name = "sweeps/" + row["id"] + ".json"
        content[name] = (json.dumps(row["result"], ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    content["START-HERE.md"] = (
        "# 格证四地离线验收\n\n"
        "解压后在目录内运行以下命令。需要 Node.js 24 和 Python 3.10 或更高版本。\n"
        "每地两种 QA 模式均逐像元比较，四地合计 131,072 个分类。另核对 0.10、0.15、0.20 的净变化量。\n\n"
        "```console\n"
        + "".join("python scripts/" + " ".join(command) + "\n" for command in REPLAY)
        + "```\n\n"
        "打开两份 HTML 可查看巢湖和肥东报告。sweeps 保存四地输出，docs 保存独立 ArcGIS 基线。\n\n"
        f"[源代码](https://github.com/jayjay9191/ge-zheng-moonbit/tree/{commit})\n"
    ).encode("utf-8")
    content["SHA256SUMS"] = "".join(
        f"{hashlib.sha256(data).hexdigest()}  {name}\n" for name, data in sorted(content.items())
    ).encode("utf-8")
    output.parent.mkdir(parents=True, exist_ok=True)
    with ZipFile(output, "w") as archive:
        for name, data in sorted(content.items()):
            archive.writestr(ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0)), data, compress_type=ZIP_DEFLATED)


def verify(output):
    with TemporaryDirectory(prefix="gridproof replay ", dir=output.parent) as scratch:
        root = Path(scratch)
        with ZipFile(output) as archive:
            assert archive.testzip() is None
            archive.extractall(root)
        for line in (root / "SHA256SUMS").read_text(encoding="utf-8").splitlines():
            expected, name = line.split("  ", 1)
            assert hashlib.sha256((root / name).read_bytes()).hexdigest() == expected, name
        for args in REPLAY:
            subprocess.run([sys.executable, "scripts/" + args[0], *args[1:]], cwd=root, check=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "_build" / "gridproof-offline-review.zip")
    args = parser.parse_args()
    output = args.output.resolve()
    pack(output)
    verify(output)
    print(f"PASS offline replay {output} ({output.stat().st_size:,} bytes)")
