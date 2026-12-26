import sys
import unittest
from io import StringIO
from contextlib import redirect_stdout
from unittest.mock import patch

import pandas as pd
import run_quarterly


class TestQuarterlyStatus(unittest.TestCase):

    def test_new_quarter(self):
        history = pd.DataFrame()

        found = {
            "202512": "mock_december.xlsx",
            "202603": "mock_march.xlsx",
            "202606": "mock_june.xlsx",
        }

        output = StringIO()

        with (
            patch.object(sys, "argv", ["run_quarterly.py"]),
            patch.object(
                run_quarterly,
                "existing_dates",
                return_value=(history, "202603", {"202603"}),
            ),
            patch.object(
                run_quarterly,
                "discover_until_boundary",
                return_value=(found, [1]),
            ),
            patch.object(run_quarterly, "prepare") as prepare,
            redirect_stdout(output),
        ):
            run_quarterly.main()

        result = output.getvalue()

        self.assertIn("Missing quarters: 202606", result)
        self.assertIn("ETL_STATUS=NEW_QUARTER", result)
        self.assertNotIn("ETL_STATUS=NO_UPDATE", result)
        self.assertNotIn("ETL_STATUS=ETL_ERROR", result)
        prepare.assert_not_called()

        print(result)

    def test_etl_error(self):
            import runpy
            import requests

            output = StringIO()

            with (
                patch.object(sys, "argv", ["run_quarterly.py"]),
                patch("pandas.read_parquet"),
                patch(
                    "publish_quarterly.check_frame",
                    side_effect=requests.ConnectionError(
                        "Simulated ETL failure"
                    ),
                ),
                redirect_stdout(output),
            ):
                with self.assertRaises(SystemExit) as exc:
                    runpy.run_module(
                        "run_quarterly",
                        run_name="__main__",
                    )

            result = output.getvalue()

            self.assertIn("ETL_STATUS=ETL_ERROR", result)
            self.assertNotIn("ETL_STATUS=NO_UPDATE", result)
            self.assertNotIn("ETL_STATUS=NEW_QUARTER", result)
            self.assertIn(
                "Simulated ETL failure",
                str(exc.exception),
            )

            print(result)
            print(exc.exception)

    def test_staging_ready(self):
        history = pd.DataFrame()

        found = {
            "202603": "mock_march.xlsx",
            "202606": "mock_june.xlsx",
        }

        output = StringIO()

        with (
            patch.object(
                sys,
                "argv",
                ["run_quarterly.py", "--prepare"],
            ),
            patch.object(
                run_quarterly,
                "existing_dates",
                return_value=(history, "202603", {"202603"}),
            ),
            patch.object(
                run_quarterly,
                "discover_until_boundary",
                return_value=(found, [1]),
            ),
            patch.object(
                run_quarterly,
                "prepare",
                return_value="STAGING_READY",
            ) as prepare,
            redirect_stdout(output),
        ):
            run_quarterly.main()

        result = output.getvalue()

        statuses = [
            line for line in result.splitlines()
            if line.startswith("ETL_STATUS=")
        ]

        self.assertEqual(
            statuses,
            ["ETL_STATUS=STAGING_READY"],
        )

        prepare.assert_called_once_with(
            history, ["202606"], 10
        )

        print(result)

    def test_already_prepared(self):
        history = pd.DataFrame()

        found = {
            "202603": "mock_march.xlsx",
            "202606": "mock_june.xlsx",
        }

        output = StringIO()

        with (
            patch.object(
                sys,
                "argv",
                ["run_quarterly.py", "--prepare"],
            ),
            patch.object(
                run_quarterly,
                "existing_dates",
                return_value=(history, "202603", {"202603"}),
            ),
            patch.object(
                run_quarterly,
                "discover_until_boundary",
                return_value=(found, [1]),
            ),
            patch.object(
                run_quarterly,
                "prepare",
                return_value="ALREADY_PREPARED",
            ) as prepare,
            redirect_stdout(output),
        ):
            run_quarterly.main()

        result = output.getvalue()

        statuses = [
            line for line in result.splitlines()
            if line.startswith("ETL_STATUS=")
        ]

        self.assertEqual(
            statuses,
            ["ETL_STATUS=ALREADY_PREPARED"],
        )

        prepare.assert_called_once_with(
            history, ["202606"], 10
        )

        print(result)

    def test_no_update(self):
        history = pd.DataFrame()

        found = {
            "202512": "mock_december.xlsx",
            "202603": "mock_march.xlsx",
        }

        output = StringIO()

        with (
            patch.object(
                sys,
                "argv",
                ["run_quarterly.py", "--prepare"],
            ),
            patch.object(
                run_quarterly,
                "existing_dates",
                return_value=(history, "202603", {"202603"}),
            ),
            patch.object(
                run_quarterly,
                "discover_until_boundary",
                return_value=(found, [1]),
            ),
            patch.object(run_quarterly, "prepare") as prepare,
            redirect_stdout(output),
        ):
            run_quarterly.main()

        result = output.getvalue()

        statuses = [
            line for line in result.splitlines()
            if line.startswith("ETL_STATUS=")
        ]

        self.assertEqual(
            statuses,
            ["ETL_STATUS=NO_UPDATE"],
        )

        prepare.assert_not_called()

        print(result)

    def test_prepare_error(self):
        history = pd.DataFrame()

        found = {
            "202603": "mock_march.xlsx",
            "202606": "mock_june.xlsx",
        }

        output = StringIO()

        with (
            patch.object(
                sys,
                "argv",
                ["run_quarterly.py", "--prepare"],
            ),
            patch.object(
                run_quarterly,
                "existing_dates",
                return_value=(history, "202603", {"202603"}),
            ),
            patch.object(
                run_quarterly,
                "discover_until_boundary",
                return_value=(found, [1]),
            ),
            patch.object(
                run_quarterly,
                "prepare",
                side_effect=RuntimeError(
                    "Simulated preparation failure"
                ),
            ) as prepare,
            redirect_stdout(output),
        ):
            with self.assertRaises(RuntimeError) as exc:
                run_quarterly.main()

        self.assertIn(
            "Simulated preparation failure",
            str(exc.exception),
        )

        statuses = [
            line for line in output.getvalue().splitlines()
            if line.startswith("ETL_STATUS=")
        ]

        self.assertEqual(statuses, [])

        prepare.assert_called_once_with(
            history, ["202606"], 10
        )

        print(output.getvalue())
        print(exc.exception)

    def test_unexpected_prepare_status(self):
        history = pd.DataFrame()

        found = {
            "202603": "mock_march.xlsx",
            "202606": "mock_june.xlsx",
        }

        output = StringIO()

        with (
            patch.object(
                sys,
                "argv",
                ["run_quarterly.py", "--prepare"],
            ),
            patch.object(
                run_quarterly,
                "existing_dates",
                return_value=(history, "202603", {"202603"}),
            ),
            patch.object(
                run_quarterly,
                "discover_until_boundary",
                return_value=(found, [1]),
            ),
            patch.object(
                run_quarterly,
                "prepare",
                return_value="UNKNOWN_STATUS",
            ) as prepare,
            redirect_stdout(output),
        ):
            with self.assertRaises(RuntimeError) as exc:
                run_quarterly.main()

        self.assertIn(
            "Unexpected preparation status: 'UNKNOWN_STATUS'",
            str(exc.exception),
        )

        statuses = [
            line for line in output.getvalue().splitlines()
            if line.startswith("ETL_STATUS=")
        ]

        self.assertEqual(statuses, [])

        prepare.assert_called_once_with(
            history, ["202606"], 10
        )

        print(output.getvalue())
        print(exc.exception)

if __name__ == "__main__":
    unittest.main()