"""Validate the repository and build a reproducible ZIP for manual installation."""

import json
import re
from hashlib import sha256
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]
COMPONENT = ROOT / "custom_components" / "auping_connect"


def check(ok, message):
    if not ok:
        raise SystemExit(message)


def main():
    manifest = json.loads((COMPONENT / "manifest.json").read_text())
    hacs = json.loads((ROOT / "hacs.json").read_text())
    version = manifest["version"]
    check(re.fullmatch(r"\d+\.\d+\.\d+", version), "Expected a stable version")
    check(manifest["domain"] == COMPONENT.name, "Wrong integration domain")
    check(manifest["name"] == hacs["name"], "Inconsistent name")
    check(manifest["codeowners"], "Missing code owner")
    check(
        manifest["issue_tracker"] == manifest["documentation"] + "/issues",
        "Check public links",
    )
    check(not hacs.get("zip_release"), "Use repository downloads for Marketplace")
    check((ROOT / "README.md").is_file(), "Missing README")
    dirs = [
        p for p in COMPONENT.parent.iterdir() if p.is_dir() and p.name != "__pycache__"
    ]
    check(dirs == [COMPONENT], "Only one integration may be shipped")
    files = {}
    for p in sorted(COMPONENT.rglob("*")):
        check(not p.is_symlink(), f"Unexpected symbolic link {p}")
        if not p.is_file() or "__pycache__" in p.parts or p.name == ".DS_Store":
            continue
        rel = p.relative_to(COMPONENT)
        allowed = (
            (len(rel.parts) == 1 and p.suffix == ".py")
            or str(rel)
            in {"manifest.json", "strings.json", "services.yaml", "auping-bed-card.js"}
            or (rel.parent == Path("brand") and p.suffix == ".png")
            or (rel.parent == Path("translations") and p.suffix == ".json")
        )
        check(allowed and not p.name.startswith("."), f"Review unexpected file {rel}")
        if p.suffix == ".json":
            json.loads(p.read_bytes())
        files[rel.as_posix()] = p.read_bytes()
    for name in (
        "__init__.py",
        "config_flow.py",
        "translations/en.json",
        "brand/icon.png",
        "services.yaml",
        "auping-bed-card.js",
    ):
        check(name in files, f"Missing {name}")
    if "strings.json" in files:
        check(
            json.loads(files["strings.json"])
            == json.loads(files["translations/en.json"]),
            "English translations and source strings differ",
        )
    target = ROOT / "dist" / f"auping-connect-{version}.zip"
    target.parent.mkdir(exist_ok=True)
    with ZipFile(target, "w") as archive:
        for name, data in files.items():
            item = ZipInfo(f"custom_components/{COMPONENT.name}/{name}")
            item.create_system = 3
            item.external_attr = 0o100644 << 16
            archive.writestr(item, data, compress_type=ZIP_DEFLATED, compresslevel=9)
    with ZipFile(target) as archive:
        check(archive.testzip() is None, "Damaged ZIP")
    print(
        f"{sha256(target.read_bytes()).hexdigest()}  {target.name}  ({len(files)} files)"
    )


if __name__ == "__main__":
    main()
