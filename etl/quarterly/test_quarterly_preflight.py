import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pandas as pd
import run_quarterly


class TestQuarterlyPreflight(unittest.TestCase):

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

        self.excel = (
            self.raw / "bo-heft-d-0-202606-xlsx.xlsx"
        )
        self.excel.write_bytes(b"Simulated source Excel")

        self.quarter_path = (
            self.staging / "employed_202606_full_kldb.parquet"
        )
        self.final_path = (
            self.staging / "employed_full_through_202606.parquet"
        )

        self.marker = run_quarterly.manifest_path(
            self.final_path
        )

        self.history = pd.DataFrame({
            "report_date": pd.to_datetime(["2026-03-01"]),
            "occupation_level": [3],
            "occupation_code": ["431"],
            "occupation_name": ["Informatik"],
            "qualification": ["Total"],
            "employed": [100],
        })

        self.additional = self.history.copy()
        self.additional["report_date"] = pd.to_datetime(
            ["2026-06-01"]
        )
        self.additional["employed"] = 110

        self.expected = pd.concat(
            [self.history, self.additional],
            ignore_index=True,
        )

        self.history.to_parquet(
            self.production, index=False
        )
        self.production_bytes = self.production.read_bytes()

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
            "inspect_xlsx",
        ), patch.object(
            run_quarterly,
            "parse_workbook",
            return_value=self.additional.copy(),
        ), patch.object(
            run_quarterly,
            "add_level_one",
            side_effect=lambda frame, labels: frame,
        ), patch.object(
            run_quarterly,
            "validate",
        ):
            return run_quarterly.prepare(
                self.history,
                ["202606"],
                1,
            )

    def assert_production_unchanged(self):
        self.assertEqual(
            self.production.read_bytes(),
            self.production_bytes,
        )

    def test_new_staging_ready(self):
        with patch.object(
            run_quarterly,
            "validate_staging",
            wraps=run_quarterly.validate_staging,
        ) as preflight:
            result = self.prepare()

        self.assertEqual(result, "STAGING_READY")
        preflight.assert_called_once()

        self.assertTrue(self.quarter_path.is_file())
        self.assertTrue(self.final_path.is_file())

        self.assertTrue(self.marker.is_file())

        run_quarterly.verify_manifest(
            self.marker,
            "202606",
            run_quarterly.sha256(self.production),
            run_quarterly.sha256(self.final_path),
            len(self.expected),
        )

        pd.testing.assert_frame_equal(
            pd.read_parquet(self.quarter_path),
            self.additional,
            check_exact=True,
        )

        pd.testing.assert_frame_equal(
            pd.read_parquet(self.final_path),
            self.expected,
            check_exact=True,
        )

        self.assert_production_unchanged()
        self.assertEqual(
            list(self.staging.glob("*.tmp")),
            [],
        )

    def test_final_validation_failure(self):
        with patch.object(
            run_quarterly,
            "validate_candidate",
            side_effect=ValueError(
                "Simulated final validation failure"
            ),
        ):
            with self.assertRaisesRegex(
                ValueError,
                "Simulated final validation failure",
            ):
                self.prepare()

        self.assertTrue(self.final_path.is_file())
        self.assertFalse(self.marker.exists())
        self.assert_production_unchanged()

    def test_production_changed_during_preflight(self):
        real_validate = run_quarterly.validate_candidate

        changed = self.history.copy()
        changed.loc[0, "employed"] = 999

        def changing_production(*args, **kwargs):
            result = real_validate(*args, **kwargs)
            changed.to_parquet(
                self.production, index=False
            )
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

        self.assertTrue(self.final_path.is_file())
        self.assertFalse(self.marker.exists())

        pd.testing.assert_frame_equal(
            pd.read_parquet(self.production),
            changed,
            check_exact=True,
        )

        pd.testing.assert_frame_equal(
            pd.read_parquet(self.final_path),
            self.expected,
            check_exact=True,
        )

    def test_manifest_creation_failure(self):
        with patch.object(
            run_quarterly,
            "write_manifest",
            side_effect=OSError(
                "Simulated manifest write failure"
            ),
        ) as manifest_writer:
            with self.assertRaisesRegex(
                OSError,
                "Simulated manifest write failure",
            ):
                self.prepare()

        manifest_writer.assert_called_once()

        self.assertTrue(self.quarter_path.is_file())
        self.assertTrue(self.final_path.is_file())
        self.assertFalse(self.marker.exists())

        pd.testing.assert_frame_equal(
            pd.read_parquet(self.final_path),
            self.expected,
            check_exact=True,
        )

        self.assert_production_unchanged()

        final_bytes = self.final_path.read_bytes()
        quarter_bytes = self.quarter_path.read_bytes()

        with patch(
            "subprocess.run",
            side_effect=AssertionError(
                "Unexpected download"
            ),
        ), patch.object(
            run_quarterly,
            "parse_workbook",
            side_effect=AssertionError(
                "Unexpected transformation"
            ),
        ), patch.object(
            run_quarterly,
            "staging_write",
            side_effect=AssertionError(
                "Unexpected staging write"
            ),
        ), patch.object(
            run_quarterly,
            "write_manifest",
            side_effect=AssertionError(
                "Unexpected manifest creation"
            ),
        ):
            with self.assertRaisesRegex(
                RuntimeError,
                "Parquet exists without manifest",
            ):
                run_quarterly.prepare(
                    self.history,
                    ["202606"],
                    1,
                )

        self.assertEqual(
            self.final_path.read_bytes(),
            final_bytes,
        )
        self.assertEqual(
            self.quarter_path.read_bytes(),
            quarter_bytes,
        )
        self.assertFalse(self.marker.exists())
        self.assert_production_unchanged()

    def test_prepare_then_reuse(self):
        first_result = self.prepare()

        self.assertEqual(first_result, "STAGING_READY")

        final_bytes = self.final_path.read_bytes()
        quarter_bytes = self.quarter_path.read_bytes()
        manifest_bytes = self.marker.read_bytes()

        with patch(
            "subprocess.run",
            side_effect=AssertionError("Unexpected download"),
        ), patch.object(
            run_quarterly,
            "parse_workbook",
            side_effect=AssertionError(
                "Unexpected transformation"
            ),
        ), patch.object(
            run_quarterly,
            "staging_write",
            side_effect=AssertionError(
                "Unexpected staging write"
            ),
        ):
            second_result = run_quarterly.prepare(
                self.history,
                ["202606"],
                1,
            )

        self.assertEqual(
            second_result, "ALREADY_PREPARED"
        )

        self.assertEqual(
            self.final_path.read_bytes(),
            final_bytes,
        )
        self.assertEqual(
            self.quarter_path.read_bytes(),
            quarter_bytes,
        )

        self.assertEqual(
            self.marker.read_bytes(),
            manifest_bytes,
        )

        self.assert_production_unchanged()


if __name__ == "__main__":
    unittest.main()
