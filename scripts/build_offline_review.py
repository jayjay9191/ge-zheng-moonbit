"""Build and independently replay a four-site offline acceptance ZIP."""
import argparse
import hashlib
import json
import shutil
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from source_manifest import CATALOG_NAME, load_pair
from verify_arcgis_baselines import MANIFESTS


ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "gezheng.js"
REPORTS = ("replay.py", "render_report.py", "replay_land.py", "render_land.py")
REPLAY = (
    ("verify_arcgis_baselines.py", "--cli", "gezheng.js"),
    ("verify_shift_stress.py", "--cli", "gezheng.js", "--saved-sweeps", "sweeps"),
)


def prepare():
    subprocess.run(["git", "-c", "core.safecrlf=false", "diff", "--quiet", "HEAD"], cwd=ROOT, check=True)
    stray = subprocess.check_output(["git", "ls-files", "--others", "--exclude-standard"], cwd=ROOT)
    if stray:
        raise ValueError("Build the acceptance package from a checkout without untracked files")
    subprocess.run(["moon", "build", "--release", "--target", "js"], cwd=ROOT, check=True)
    shutil.copyfile(ROOT / "_build/js/release/build/cmd/main/main.js", CLI)
    regenerate_reports(ROOT)


def regenerate_reports(root):
    for script in REPORTS:
        subprocess.run([sys.executable, "-X", "utf8", "scripts/" + script], cwd=root, check=True)


def pack(output):
    commit, tree = subprocess.check_output(
        ["git", "rev-parse", "HEAD", "HEAD^{tree}"], cwd=ROOT, text=True
    ).splitlines()
    files = [
        "gezheng.js", "LICENSE", "data/shift-batch.json", "docs/verification-report.md",
        "格证-实测报告.html", "格证-肥东对照报告.html", "试跑.cmd",
        *("scripts/" + script for script in REPORTS),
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
    if [row["id"] for row in rows] != list(MANIFESTS):
        raise ValueError("Batch output is missing an expected acceptance site")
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
        "源码提交和 Git tree 见 SOURCE.txt。\n"
    ).encode("utf-8")
    content["SOURCE.txt"] = (
        "Repository: https://github.com/jayjay9191/ge-zheng-moonbit\n"
        f"Commit: {commit}\nGit tree: {tree}\n"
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
            if archive.testzip() is not None:
                raise ValueError("Invalid acceptance archive")
            members = set(archive.namelist())
            archive.extractall(root)
        sums = dict(
            reversed(line.split("  ", 1))
            for line in (root / "SHA256SUMS").read_text(encoding="utf-8").splitlines()
        )
        if set(sums) != members - {"SHA256SUMS"}:
            raise ValueError("Package checksum list is incomplete")
        for name, expected in sums.items():
            if hashlib.sha256((root / name).read_bytes()).hexdigest() != expected:
                raise ValueError(f"Checksum mismatch: {name}")
        for args in REPLAY:
            subprocess.run([sys.executable, "scripts/" + args[0], *args[1:]], cwd=root, check=True)
        regenerate_reports(root)
        for banner in ("格证-实测报告.html", "格证-肥东对照报告.html"):
            if hashlib.sha256((root / banner).read_bytes()).hexdigest() != sums[banner]:
                raise ValueError(f"Offline report differs after replay: {banner}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "_build" / "gridproof-offline-review.zip")
    args = parser.parse_args()
    output = args.output.resolve()
    prepare()
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="gridproof build ", dir=output.parent) as scratch:
        staged = Path(scratch) / output.name
        pack(staged)
        verify(staged)
        staged.replace(output)
    print(f"PASS offline replay {output} ({output.stat().st_size:,} bytes)")
