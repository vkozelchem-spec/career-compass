
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from staging_manifest import (
    manifest_path,
    build_manifest,
    write_manifest,
    read_manifest,
    verify_manifest,
)


class TestQuarterlyManifest(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(
            dir="ba_quarterly_test"
        )
        self.addCleanup(self.temp_dir.cleanup)

        self.folder = Path(self.temp_dir.name)
        self.candidate = (
            self.folder / "employed_full_through_202606.parquet"
        )
        self.target = manifest_path(self.candidate)

        self.period = "202606"
        self.production_hash = "a" * 64
        self.staging_hash = "b" * 64
        self.row_count = 200

        self.manifest = build_manifest(
            self.period,
            self.production_hash,
            self.staging_hash,
            self.row_count,
        )

    def verify(self):
        verify_manifest(
            self.target,
            self.period,
            self.production_hash,
            self.staging_hash,
            self.row_count,
        )

    def test_manifest_path(self):
        self.assertEqual(
            self.target.name,
            "employed_full_through_202606.manifest.json",
        )

    def test_write_and_read(self):
        write_manifest(self.target, self.manifest)

        self.assertTrue(self.target.is_file())
        self.assertEqual(
            read_manifest(self.target),
            self.manifest,
        )
        self.assertEqual(
            list(self.folder.iterdir()),
            [self.target],
        )

    def test_verify_valid_manifest(self):
        write_manifest(self.target, self.manifest)
        self.verify()

    def test_refuse_overwrite(self):
        write_manifest(self.target, self.manifest)
        original = self.target.read_bytes()

        changed = dict(self.manifest)
        changed["row_count"] = 999

        with self.assertRaises(FileExistsError):
            write_manifest(self.target, changed)

        self.assertEqual(
            self.target.read_bytes(),
            original,
        )

    def test_missing_manifest(self):
        with self.assertRaises(RuntimeError):
            read_manifest(self.target)

    def test_corrupted_json(self):
        self.target.write_text(
            "{invalid JSON",
            encoding="utf-8",
        )

        with self.assertRaises(json.JSONDecodeError):
            read_manifest(self.target)

    def test_invalid_manifest_structure(self):
        invalid_cases = [
            ("manifest_version", 2),
            ("manifest_version", True),
            ("status", "ETL_ERROR"),
            ("reporting_period", "202605"),
            ("reporting_period", "000006"),
            ("production_sha256", "invalid"),
            ("staging_sha256", "x" * 64),
            ("row_count", 0),
            ("row_count", -1),
            ("row_count", True),
            ("row_count", 200.0),
            ("validated_at_utc", "invalid"),
            ("validated_at_utc", "2026-12-17T12:00:00"),
            ("validated_at_utc", "2026-12-17T12:00:00+01:00"),
        ]

        for field, value in invalid_cases:
            with self.subTest(field=field, value=value):
                changed = dict(self.manifest)
                changed[field] = value

                self.target.write_text(
                    json.dumps(changed),
                    encoding="utf-8",
                )

                with self.assertRaises(ValueError):
                    read_manifest(self.target)

    def test_missing_and_extra_fields(self):
        missing = dict(self.manifest)
        del missing["row_count"]

        extra = dict(self.manifest)
        extra["unexpected_field"] = "unexpected"

        for invalid in (missing, extra):
            with self.subTest(manifest=invalid):
                self.target.write_text(
                    json.dumps(invalid),
                    encoding="utf-8",
                )

                with self.assertRaises(ValueError):
                    read_manifest(self.target)

    def test_manifest_mismatches(self):
        mismatches = [
            ("reporting_period", "202609"),
            ("production_sha256", "c" * 64),
            ("staging_sha256", "d" * 64),
            ("row_count", 201),
        ]

        for field, value in mismatches:
            with self.subTest(field=field):
                changed = dict(self.manifest)
                changed[field] = value

                self.target.write_text(
                    json.dumps(changed),
                    encoding="utf-8",
                )

                with self.assertRaisesRegex(
                    ValueError,
                    f"Manifest mismatch: {field}",
                ):
                    self.verify()

    def test_atomic_write_failure(self):
        with patch(
            "staging_manifest.os.link",
            side_effect=OSError("Simulated link failure"),
        ):
            with self.assertRaisesRegex(
                OSError,
                "Simulated link failure",
            ):
                write_manifest(
                    self.target,
                    self.manifest,
                )

        self.assertFalse(self.target.exists())
        self.assertEqual(
            list(self.folder.iterdir()),
            [],
        )


if __name__ == "__main__":
    unittest.main()
