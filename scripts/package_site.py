#!/usr/bin/env python3
"""Package only the static explorer and its synthetic replay evidence."""

from pathlib import Path
import shutil

ROOT = Path(__file__).resolve().parents[1]
FILES = ("index.html", "styles.css", "app.js", "favicon.svg", "replays.json")


def main():
    for name in FILES:
        path = ROOT / "web" / name
        if not path.is_file() or path.is_symlink():
            raise SystemExit(f"Missing or invalid web asset: {name}")
    output = ROOT / "dist"
    if output.is_symlink():
        raise SystemExit("Refusing to write to a symlinked output directory")
    output.mkdir(exist_ok=True)
    for existing in output.iterdir():
        if existing.is_symlink():
            raise SystemExit("Refusing to overwrite a symlink in static output")
        if existing.is_file() and existing.name not in FILES:
            existing.unlink()
        elif existing.is_dir():
            raise SystemExit("Unexpected directory in static output; review it before packaging")
    for name in FILES:
        shutil.copyfile(ROOT / "web" / name, output / name)
    print(f"Packaged {len(FILES)} static assets in dist/.")


if __name__ == "__main__":
    main()
