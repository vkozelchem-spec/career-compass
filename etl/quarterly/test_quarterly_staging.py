import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pandas as pd
import run_quarterly


class TestQuarterlyStaging(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(
            dir="ba_quarterly_test"
        )
        self.addCleanup(self.temp_dir.cleanup)

        self.folder = Path(self.temp_dir.name)
        self.target = self.folder / "test.parquet"

        self.frame = pd.DataFrame({
            "period": ["202606", "202606"],
            "occupation": ["431", "432"],
            "employed": [100, 200],
        })

    def assert_no_temp_files(self):
        self.assertEqual(list(self.folder.glob("*.tmp")), [])

    def test_create_staging(self):
        result = run_quarterly.staging_write(
            self.frame, self.target
        )

        self.assertTrue(self.target.is_file())
        self.assertIn("CREATED", result)

        pd.testing.assert_frame_equal(
            pd.read_parquet(self.target),
            self.frame,
            check_exact=True,
        )

        self.assert_no_temp_files()

    def test_reuse_identical_staging(self):
        run_quarterly.staging_write(
            self.frame, self.target
        )

        original = self.target.read_bytes()

        result = run_quarterly.staging_write(
            self.frame, self.target
        )

        self.assertIn("REUSED", result)
        self.assertEqual(self.target.read_bytes(), original)
        self.assert_no_temp_files()

    def test_refuse_different_staging(self):
        run_quarterly.staging_write(
            self.frame, self.target
        )

        original = self.target.read_bytes()

        changed = self.frame.copy()
        changed.loc[0, "employed"] = 999

        with self.assertRaises(AssertionError):
            run_quarterly.staging_write(
                changed, self.target
            )

        self.assertEqual(self.target.read_bytes(), original)
        self.assert_no_temp_files()

    def test_write_failure(self):
        def broken_write(handle, **kwargs):
            handle.write(b"partial parquet data")
            raise OSError("Simulated write failure")

        with patch.object(
            self.frame,
            "to_parquet",
            side_effect=broken_write,
        ):
            with self.assertRaises(OSError):
                run_quarterly.staging_write(
                    self.frame, self.target
                )

        self.assertFalse(self.target.exists())
        self.assert_no_temp_files()

    def test_readback_failure(self):
        with patch.object(
            run_quarterly.pd.testing,
            "assert_frame_equal",
            side_effect=AssertionError(
                "Simulated validation failure"
            ),
        ):
            with self.assertRaises(AssertionError):
                run_quarterly.staging_write(
                    self.frame, self.target
                )

        self.assertFalse(self.target.exists())
        self.assert_no_temp_files()

    def test_concurrent_target_creation(self):
        real_link = run_quarterly.os.link
        competing_data = b"File created by another process"

        def competing_link(source, target):
            Path(target).write_bytes(competing_data)
            real_link(source, target)

        with patch.object(
            run_quarterly.os,
            "link",
            side_effect=competing_link,
        ):
            with self.assertRaises(FileExistsError):
                run_quarterly.staging_write(
                    self.frame, self.target
                )

        self.assertEqual(
            self.target.read_bytes(), competing_data
        )

        self.assert_no_temp_files()


if __name__ == "__main__":
    unittest.main()