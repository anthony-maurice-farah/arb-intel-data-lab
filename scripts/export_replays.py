#!/usr/bin/env python3
"""Run the Python scenarios and export the static explorer's evidence."""

import argparse
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from arb_lab.scenarios import build_catalog  # noqa: E402

DIGEST_KEYS = {"backup_before_sha256", "backup_after_sha256"}


def portable_evidence(value):
    """Ignore physical SQLite file bytes while preserving digest relationships.

    SQLite's file header includes its library version. Actual backup hashes can
    differ between platforms despite identical restored rows. Map each distinct
    hash to a stable identity, preserving equality/change relationships, while
    comparing every other recorded value exactly.
    """
    digests = {}

    def walk(item, key=None):
        if key in DIGEST_KEYS and item is not None:
            if not isinstance(item, str) or not re.fullmatch(r"[0-9a-f]{64}", item):
                raise ValueError("Backup evidence contains an invalid SHA-256 digest")
            return digests.setdefault(item, f"verified-file-{len(digests) + 1}")
        if isinstance(item, dict):
            return {k: walk(v, k) for k, v in item.items()}
        if isinstance(item, list):
            return [walk(v) for v in item]
        return item

    return walk(value)


def evidence_signature(value):
    """Compare JSON types as well as values (Python considers True equal to 1)."""
    return json.dumps(portable_evidence(value), sort_keys=True, ensure_ascii=False, allow_nan=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Verify committed replay evidence against fresh runs")
    args = parser.parse_args()
    output = ROOT / "web" / "replays.json"
    catalog = build_catalog()
    if args.check:
        recorded = json.loads(output.read_text(encoding="utf-8"))
        if evidence_signature(recorded) != evidence_signature(catalog):
            raise SystemExit("Replay evidence differs. Run python scripts/export_replays.py and review the diff.")
        print(f"Verified {len(catalog['scenarios'])} recorded scenarios against fresh Python runs.")
        return
    output.parent.mkdir(exist_ok=True)
    output.write_text(json.dumps(catalog, indent=2, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8")
    print(f"Exported {len(catalog['scenarios'])} Python scenario traces to web/replays.json.")


if __name__ == "__main__":
    main()
