"""Protect evidence types and the static packager's write boundary."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts.export_replays import evidence_signature
from scripts import package_site


class EvidenceTests(unittest.TestCase):
    def test_number_cannot_be_replaced_by_boolean_or_string(self):
        expected = {"metrics": {"inserted": 1, "rejected": 0}}
        for replacement in (True, "1", 1.0):
            with self.subTest(replacement=repr(replacement)):
                changed = {"metrics": {"inserted": replacement, "rejected": 0}}
                self.assertNotEqual(evidence_signature(expected), evidence_signature(changed))

    def test_different_file_bytes_are_allowed_but_changed_hash_relationships_are_not(self):
        before = {"backup_before_sha256": "a" * 64, "backup_after_sha256": "a" * 64}
        portable = {"backup_before_sha256": "b" * 64, "backup_after_sha256": "b" * 64}
        changed = {"backup_before_sha256": "b" * 64, "backup_after_sha256": "c" * 64}
        self.assertEqual(evidence_signature(before), evidence_signature(portable))
        self.assertNotEqual(evidence_signature(before), evidence_signature(changed))


class PackageTests(unittest.TestCase):
    def test_existing_asset_symlink_cannot_overwrite_a_file_outside_output(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "web").mkdir()
            (root / "dist").mkdir()
            for name in package_site.FILES:
                (root / "web" / name).write_text("fixture", encoding="utf-8")
            protected = root / "keep.txt"
            protected.write_text("preserved", encoding="utf-8")
            (root / "dist" / "index.html").symlink_to(protected)
            with patch.object(package_site, "ROOT", root), self.assertRaises(SystemExit):
                package_site.main()
            self.assertEqual(protected.read_text(encoding="utf-8"), "preserved")


if __name__ == "__main__":
    unittest.main()
