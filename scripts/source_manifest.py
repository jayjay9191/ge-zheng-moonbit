"""Check offline Landsat cutouts against separately retained STAC metadata."""
from array import array
import hashlib
import json
from pathlib import Path
import sys
from urllib.parse import unquote, urlsplit


CATALOG_NAME = "sources-stac.json"
STAC = "https://planetarycomputer.microsoft.com/api/stac/v1"
ASSETS = {"red": "red", "nir": "nir08", "qa": "qa_pixel", "saturation": "qa_radsat"}


def catalog_entry(item, url):
    props = item["properties"]
    return {
        "stac": url,
        "date": props["datetime"][:10],
        "epsg": props["proj:epsg"],
        "shape": props["proj:shape"],
        "transform": props["proj:transform"],
        "assets": {role: item["assets"][key]["href"] for role, key in ASSETS.items()},
    }


def capture_window(window, chip):
    """Record row-major little-endian UInt16 band digests for one source window."""
    size = chip["width"] * chip["height"]
    digests = {}
    for role in ASSETS:
        values = chip[role]
        if not isinstance(values, list) or len(values) != size or any(
                type(value) is not int or not 0 <= value <= 65535 for value in values):
            raise ValueError(f"{role}: expected {size} UInt16 samples")
        encoded = array("H", values)
        if sys.byteorder != "little":
            encoded.byteswap()
        digests[role] = hashlib.sha256(encoded).hexdigest()
    return {"window": list(window), "dn_sha256": digests}


def validate_source(entry, chip, official, label):
    scene = chip["scene"]
    stac = urlsplit(entry["stac"])
    if (entry["stac"] != official["stac"] or stac.scheme != "https"
            or unquote(stac.path.rsplit("/", 1)[-1]) != scene):
        raise ValueError(f"{label}: scene does not match the recorded STAC item")
    if (chip["date"] != official["date"]
            or chip["date"].replace("-", "") not in scene.split("_")):
        raise ValueError(f"{label}: scene and capture date disagree")

    if set(entry["assets"]) != set(ASSETS) or set(official["assets"]) != set(ASSETS):
        raise ValueError(f"{label}: incomplete Landsat asset list")
    if len(set(official["assets"].values())) != len(ASSETS):
        raise ValueError(f"{label}: catalog band roles must use distinct assets")
    reference = entry["assets"]["red"]["window"]
    for role, asset in entry["assets"].items():
        source = urlsplit(asset["url"])
        if (asset["url"] != official["assets"][role]
                or source.scheme != "https" or not source.netloc or source.query or source.fragment):
            raise ValueError(f"{label}: {role} does not match the public STAC asset")
        window = asset["window"]
        if not isinstance(window, list) or len(window) != 4 or any(
                type(value) is not int or value < 0 for value in window):
            raise ValueError(f"{label}: source window must contain four nonnegative integers")
        _, _, width, height = window
        if (width, height) != (chip["width"], chip["height"]) or width < 1 or height < 1:
            raise ValueError(f"{label}: source window and chip shape disagree")
        if window != reference:
            raise ValueError(f"{label}: Landsat assets use different source windows")

    rows, columns = official["shape"]
    transform = official["transform"]
    if len(transform) == 9 and transform[6:] == [0, 0, 1]:
        transform = transform[:6]
    if len(transform) != 6:
        raise ValueError(f"{label}: invalid STAC affine transform")
    a, b, c, d, e, f = transform
    col, row, width, height = reference
    if (a, b, d, e) != (30, 0, 0, -30) or chip["cell"] != 30 or chip["epsg"] != official["epsg"]:
        raise ValueError(f"{label}: chip CRS or resolution differs from the STAC grid")
    if col + width > columns or row + height > rows:
        raise ValueError(f"{label}: source window lies outside the STAC grid")
    if (chip["x"], chip["y"]) != (a * col + b * row + c, d * col + e * row + f):
        raise ValueError(f"{label}: chip origin differs from the source window on the STAC grid")
    cutout = official.get("cutout")
    if not isinstance(cutout, dict) or cutout.get("window") != reference:
        raise ValueError(f"{label}: source window differs from the archived cutout")
    if cutout != capture_window(reference, chip):
        raise ValueError(f"{label}: band samples differ from the archived cutout")

    center = entry.get("center_lonlat")
    if center is not None or "center" in official:
        archived_center = official.get("center")
        if (not isinstance(center, list) or len(center) != 2
                or not all(type(value) in (int, float) and -limit <= value <= limit
                           for value, limit in zip(center, (180, 90)))
                or not isinstance(archived_center, dict) or center != archived_center.get("lonlat")):
            raise ValueError(f"{label}: center differs from the archived source request")
        projected = archived_center.get("utm")
        if (not isinstance(projected, list) or len(projected) != 2
                or not all(type(value) in (int, float) for value in projected)):
            raise ValueError(f"{label}: invalid archived projected center")
        x, y = projected
        center_x = chip["x"] + a * (width // 2)
        center_y = chip["y"] + e * (height // 2)
        if not (0 <= x - center_x < a and 0 <= center_y - y < -e):
            raise ValueError(f"{label}: the requested center maps to a different crop window")


def load_pair(root: Path, manifest: Path):
    root = root.resolve()
    entries = json.loads(manifest.read_bytes())
    if not isinstance(entries, list) or len(entries) != 2:
        raise ValueError("Expected two source entries")
    catalog_path = manifest.with_name(CATALOG_NAME)
    if not catalog_path.is_file():
        raise ValueError(f"Missing offline STAC metadata: {catalog_path}")
    catalog = json.loads(catalog_path.read_bytes())
    if not isinstance(catalog, dict):
        raise ValueError("Expected STAC item records by scene")
    paths = []
    chips = []
    for entry in entries:
        path = (root / entry["file"]).resolve()
        if not path.is_relative_to(root):
            raise ValueError("Source file must stay inside the project")
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != entry["sha256"]:
            raise ValueError(f"{path.name}: SHA-256 mismatch")
        chip = json.loads(raw)
        if chip["scene"] not in catalog:
            raise ValueError(f"{path.name}: missing STAC metadata for {chip['scene']}")
        validate_source(entry, chip, catalog[chip["scene"]], path.name)
        paths.append(path)
        chips.append(chip)
    if chips[0]["scene"] == chips[1]["scene"]:
        raise ValueError("A source pair must contain two distinct Landsat scenes")
    return paths, chips
