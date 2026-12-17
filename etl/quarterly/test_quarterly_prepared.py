
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pandas as pd
import run_quarterly


class TestQuarterlyPrepared(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(
            dir="ba_quarterly_test"
        )
        self.addCleanup(self.temp_dir.cleanup)

        self.folder = Path(self.temp_dir.name)

        self.production = self.folder / "production.parquet"
        self.raw = self.folder / "raw"
        self.staging = self.folder / "processed"

        self.raw.mkdir()
        self.staging.mkdir()

        self.target = (
            self.staging / "employed_full_through_202606.parquet"
        )

        self.history = pd.DataFrame({
            "report_date": pd.to_datetime(["2026-03-01"]),
            "occupation_level": [3],
            "occupation_code": ["431"],
            "occupation_name": ["Informatik"],
            "qualification": ["Total"],
            "employed": [100],
        })

        additional = self.history.copy()
        additional["report_date"] = pd.to_datetime(["2026-06-01"])
        additional["employed"] = 110

        self.candidate = pd.concat(
            [self.history, additional],
            ignore_index=True,
        )

        self.history.to_parquet(self.production, index=False)
        self.candidate.to_parquet(self.target, index=False)

        self.production_bytes = self.production.read_bytes()
        self.candidate_bytes = self.target.read_bytes()

        paths = patch.multiple(
            run_quarterly,
            REAL_PRODUCTION=self.production,
            REAL_STAGING=self.staging,
            RAW=self.raw,
        )
        paths.start()
        self.addCleanup(paths.stop)

    def prepare(self):
        with patch(
            "subprocess.run",
            side_effect=AssertionError("Unexpected download"),
        ), patch.object(
            run_quarterly,
            "parse_workbook",
            side_effect=AssertionError("Unexpected transformation"),
        ), patch.object(
            run_quarterly,
            "staging_write",
            side_effect=AssertionError("Unexpected staging write"),
        ):
            return run_quarterly.prepare(
                self.history,
                ["202606"],
                1,
            )

    def assert_files_unchanged(self):
        self.assertEqual(
            self.production.read_bytes(),
            self.production_bytes,
        )
        self.assertEqual(
            self.target.read_bytes(),
            self.candidate_bytes,
        )
        self.assertEqual(list(self.raw.iterdir()), [])
        self.assertEqual(
            list(self.staging.iterdir()),
            [self.target],
        )

    def test_already_prepared(self):
        result = self.prepare()

        self.assertEqual(result, "ALREADY_PREPARED")
        self.assert_files_unchanged()

    def test_modified_historical_data(self):
        changed = self.candidate.copy()
        changed.loc[0, "employed"] = 999
        changed.to_parquet(self.target, index=False)

        self.candidate_bytes = self.target.read_bytes()

        with self.assertRaises(AssertionError):
            self.prepare()

        self.assert_files_unchanged()

    def test_wrong_reporting_quarter(self):
        changed = self.candidate.copy()
        changed.loc[1, "report_date"] = pd.Timestamp("2026-09-01")
        changed.to_parquet(self.target, index=False)

        self.candidate_bytes = self.target.read_bytes()

        with self.assertRaises(ValueError):
            self.prepare()

        self.assert_files_unchanged()

    def test_corrupted_staging(self):
        self.target.write_bytes(b"Invalid Parquet data")
        self.candidate_bytes = self.target.read_bytes()

        with self.assertRaises(ValueError):
            self.prepare()

        self.assert_files_unchanged()

    def test_production_snapshot_mismatch(self):
        changed = self.history.copy()
        changed.loc[0, "employed"] = 999
        changed.to_parquet(self.production, index=False)

        self.production_bytes = self.production.read_bytes()

        with self.assertRaises(AssertionError):
            self.prepare()

        self.assert_files_unchanged()

    def test_production_changed_during_validation(self):
        real_validate = run_quarterly.validate_candidate

        changed = self.history.copy()
        changed.loc[0, "employed"] = 999

        def changing_production(*args, **kwargs):
            result = real_validate(*args, **kwargs)
            changed.to_parquet(self.production, index=False)
            return result

        with patch.object(
            run_quarterly,
            "validate_candidate",
            side_effect=changing_production,
        ):
            with self.assertRaisesRegex(
                RuntimeError,
                "Production changed during staging validation",
            ):
                self.prepare()

        pd.testing.assert_frame_equal(
            pd.read_parquet(self.production),
            changed,
            check_exact=True,
        )
        self.assertEqual(
            self.target.read_bytes(),
            self.candidate_bytes,
        )

    def test_staging_changed_during_validation(self):
        real_validate = run_quarterly.validate_candidate

        changed = self.candidate.copy()
        changed.loc[1, "employed"] = 999

        def changing_staging(*args, **kwargs):
            result = real_validate(*args, **kwargs)
            changed.to_parquet(self.target, index=False)
            return result

        with patch.object(
            run_quarterly,
            "validate_candidate",
            side_effect=changing_staging,
        ):
            with self.assertRaisesRegex(
                RuntimeError,
                "Staging changed during validation",
            ):
                self.prepare()

        pd.testing.assert_frame_equal(
            pd.read_parquet(self.target),
            changed,
            check_exact=True,
        )
        self.assertEqual(
            self.production.read_bytes(),
            self.production_bytes,
        )


if __name__ == "__main__":
    unittest.main()