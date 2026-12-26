"""Orchestrate BA Germany quarterly Employed ETL; never publish production.

From the repository root:
    python etl/quarterly/run_quarterly.py              # discovery / plan ONLY
    python etl/quarterly/run_quarterly.py --prepare    # prepare staging ONLY

Default is read-only: it does not download or write files. --prepare may
write XLSX and Parquet files ONLY under ba_quarterly_test/{raw,processed}.
Production publication must be run separately using publish_quarterly.py.
"""
from __future__ import annotations

import argparse
import os
import sys
import tempfile
import zipfile
from pathlib import Path

import pandas as pd
import requests

from discover_quarterly import REPO, START_URL, parse_page
from download_quarterly import RAW
from publish_quarterly import (
    REAL_PRODUCTION,
    REAL_STAGING,
    check_frame,
    sha256,
    validate_candidate,
)

from staging_manifest import (
    manifest_path,
    build_manifest,
    write_manifest,
    read_manifest,
    verify_manifest,
)

from transform_quarterly import (
    LABELS_PATH, add_level_one, parse_workbook, validate,
)


def inspect_xlsx(path: Path) -> None:
    """Verify the downloaded (or reused) XLSX is structurally valid."""
    if path.is_symlink():
        raise RuntimeError(f"Refusing symlinked Excel: {path}")
    if not path.is_file() or path.stat().st_size == 0 or not zipfile.is_zipfile(path):
        raise ValueError(f"Missing, empty, or invalid XLSX: {path}")
    with zipfile.ZipFile(path) as archive:
        if "xl/workbook.xml" not in archive.namelist() or archive.testzip() is not None:
            raise ValueError(f"Corrupt XLSX: {path}")


def existing_dates() -> tuple[pd.DataFrame, str, set[str]]:
    if not REAL_PRODUCTION.is_file() or REAL_PRODUCTION.is_symlink():
        raise FileNotFoundError(f"Safe production Parquet not found: {REAL_PRODUCTION}")
    history = pd.read_parquet(REAL_PRODUCTION)
    periods = check_frame(history, "Production")
    latest = periods.max().end_time.strftime("%Y%m")
    # The reporting date is the 1st of each quarter's final month (03/06/09/12).
    present = set(history["report_date"].dt.strftime("%Y%m"))
    if latest != max(present):
        raise ValueError("Latest period calculation disagrees with source dates")
    return history, latest, present


def discover_until_boundary(latest: str, max_pages: int) -> tuple[dict[str, str], list[int]]:
    """Read BA catalogue until the latest production quarter has been seen.

    This avoids hard-coding BA's changing pagination identifiers and avoids
    interpreting a truncated catalogue scan as evidence that no files exist.
    """
    pending: dict[int, str] = {1: START_URL}
    visited: set[int] = set()
    found: dict[str, str] = {}
    reached_boundary = False
    with requests.Session() as session:
        session.headers.update({"User-Agent": "Mozilla/5.0 (compatible; CareerCompass-ETL/1.0)"})
        while pending and len(visited) < max_pages:
            number = min(pending)
            url = pending.pop(number)
            if number in visited:
                continue
            response = session.get(url, timeout=30)

            if response.status_code == 429:
                print(
                    "BA HTTP 429: "
                    f"Retry-After={response.headers.get('Retry-After', 'not provided')}; "
                    f"Date={response.headers.get('Date', 'not provided')}",
                    flush=True,
                )

            response.raise_for_status()
            on_page, pagination = parse_page(response.text, response.url)
            print(f"Page {number}: HTTP {response.status_code}, Germany Excel: "
                  f"{', '.join(sorted(on_page, reverse=True)) or '(none)'}")
            if number == 1 and not on_page:
                raise RuntimeError("No Germany Excel on first BA page; check catalogue structure")
            for period, file_url in on_page.items():
                if period in found and found[period] != file_url:
                    raise RuntimeError(f"Conflicting BA links for {period}")
                found[period] = file_url
            visited.add(number)
            if latest in on_page:
                reached_boundary = True
                break
            for next_number, next_url in pagination.items():
                if next_number not in visited and next_number not in pending:
                    pending[next_number] = next_url
    if not reached_boundary:
        raise RuntimeError(
            f"Stopped after {len(visited)} page(s) without finding existing "
            f"latest quarter {latest}. Catalogue may be incomplete or BA changed "
            "its format. No preparation will run. Try --pages with a higher limit."
        )
    return found, sorted(visited)


def next_reporting_month(period: str) -> str:
    month = pd.Period(period, freq="M")
    if month.month not in (3, 6, 9, 12):
        raise ValueError(f"Not a quarterly reporting month: {period}")
    return (month + 3).strftime("%Y%m")


def missing_periods(found: dict[str, str], latest: str) -> list[str]:
    missing = sorted(period for period in found if period > latest)
    if missing:
        expected = next_reporting_month(latest)
        for period in missing:
            if period != expected:
                raise RuntimeError(
                    f"Gap in discovered quarters: expected {expected}, got {period}; "
                    "not preparing a partial dataset"
                )
            expected = next_reporting_month(period)
    return missing


def staging_write(frame: pd.DataFrame, target: Path) -> str:
    """Atomically create staging. Never overwrite existing files."""
    if target.is_symlink():
        raise RuntimeError(f"Refusing symlinked staging file: {target}")

    if target.exists():
        pd.testing.assert_frame_equal(
            pd.read_parquet(target), frame, check_exact=True
        )
        return f"REUSED (verified): {target}"

    temp_path = None

    try:
        # Write to a unique temporary file in the same directory.
        with tempfile.NamedTemporaryFile(
            mode="wb",
            prefix=f".{target.name}.",
            suffix=".tmp",
            dir=target.parent,
            delete=False,
        ) as handle:
            temp_path = Path(handle.name)
            frame.to_parquet(handle, index=False)
            handle.flush()
            os.fsync(handle.fileno())

        # Verify the complete file before exposing its final name.
        pd.testing.assert_frame_equal(
            pd.read_parquet(temp_path), frame, check_exact=True
        )

        # Atomic creation without overwriting an existing target.
        os.link(temp_path, target)

        return f"CREATED (read-back PASS): {target}"

    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)



def verify_stage_locations() -> None:
    test_root = REPO / "ba_quarterly_test"
    for path in (test_root, RAW, REAL_STAGING):
        if path.is_symlink():
            raise RuntimeError(f"Refusing symlinked staging directory: {path}")
    if RAW.resolve() == REAL_PRODUCTION.parent.resolve() or REAL_STAGING.resolve() == REAL_PRODUCTION.parent.resolve():
        raise RuntimeError("Staging cannot coincide with production directory")

def validate_staging(
    history: pd.DataFrame,
    final_path: Path,
    period: str,
    original_hash: str,
) -> tuple[str, str, int]:
    """Validate staging and return verified metadata."""
    verify_stage_locations()

    if final_path.is_symlink() or not final_path.is_file():
        raise RuntimeError(f"Invalid staging file: {final_path}")

    candidate_hash_before = sha256(final_path)

    _, production_hash, candidate_hash, row_count = validate_candidate(
        REAL_PRODUCTION,
        final_path,
        history,
        check_frame(history, "Production snapshot"),
        pd.Period(period, freq="M"),
    )

    if production_hash != original_hash or sha256(REAL_PRODUCTION) != original_hash:
        raise RuntimeError("Production changed during staging validation")

    if candidate_hash != candidate_hash_before or sha256(final_path) != candidate_hash_before:
        raise RuntimeError("Staging changed during validation")

    return production_hash, candidate_hash, row_count

def prepare(history: pd.DataFrame, new: list[str], pages: int) -> str:
    verify_stage_locations()
    original_hash = sha256(REAL_PRODUCTION)

    # Verify that the in-memory history still matches production.
    current_history = pd.read_parquet(REAL_PRODUCTION)
    pd.testing.assert_frame_equal(
        current_history,
        history,
        check_exact=True,
        check_dtype=True,
    )
    if sha256(REAL_PRODUCTION) != original_hash:
        raise RuntimeError("Production changed during snapshot verification")

      # Check whether the required staging candidate already exists.
    final_path = REAL_STAGING / f"employed_full_through_{new[-1]}.parquet"
    marker = manifest_path(final_path)

    if marker.is_symlink():
        raise RuntimeError(f"Refusing symlinked manifest: {marker}")

    if marker.exists() and not final_path.is_file():
        raise RuntimeError(f"Manifest exists without staging: {marker}")
    if final_path.is_symlink():
        raise RuntimeError(f"Refusing symlinked staging file: {final_path}")

    if final_path.exists():
        if not final_path.is_file():
            raise RuntimeError(f"Invalid staging file: {final_path}")

        if not marker.is_file():
            raise RuntimeError(
                f"Incomplete staging: Parquet exists without manifest: "
                f"{final_path}"
            )

        print(f"EXISTING STAGING FOUND: {final_path}")

        read_manifest(marker)

        production_hash, candidate_hash, row_count = validate_staging(
            history, final_path, new[-1], original_hash
        )

        verify_manifest(
            marker,
            new[-1],
            production_hash,
            candidate_hash,
            row_count,
        )

        if sha256(REAL_PRODUCTION) != production_hash:
            raise RuntimeError(
                "Production changed during manifest verification"
            )

        if sha256(final_path) != candidate_hash:
            raise RuntimeError(
                "Staging changed during manifest verification"
            )

        print(f"MANIFEST VERIFIED: {marker}")
        print("ALREADY PREPARED: existing staging passed validation")
        print("Production unchanged: SHA256 PASS")
        print("NOT PUBLISHED: publication requires a separate explicit command")
        return "ALREADY_PREPARED"

    source_frames: list[tuple[str, pd.DataFrame]] = []
    for period in new:
        excel = RAW / f"bo-heft-d-0-{period}-xlsx.xlsx"
        if excel.exists():
            inspect_xlsx(excel)
            print(f"REUSED source XLSX: {excel}")
        else:
            # Delegate download safety to the tested download_quarterly.py.
            # It refuses overwrite and validates the XLSX ZIP before saving.
            import subprocess
            command = [sys.executable, str(REPO / "etl" / "quarterly" / "download_quarterly.py"),
                       "--period", period, "--pages", str(pages)]
            subprocess.run(command, cwd=REPO, check=True)
            inspect_xlsx(excel)

        frame = add_level_one(parse_workbook(excel, period), LABELS_PATH)
        validate(frame, period)
        frame["report_date"] = frame["report_date"].astype(history["report_date"].dtype)
        if frame.columns.tolist() != history.columns.tolist():
            raise ValueError(f"Column mismatch in quarter {period}")
        if not frame.dtypes.equals(history.dtypes):
            raise ValueError(f"Dtype mismatch in quarter {period}")
        source_frames.append((period, frame))
        print(f"TRANSFORM PASS: {period} / {len(frame):,} rows")
    combined = pd.concat([history, *(frame for _, frame in source_frames)], ignore_index=True)
    check_frame(combined, "Combined staging")
    if len(combined) != len(history) + sum(len(frame) for _, frame in source_frames):
        raise ValueError("Combined row count mismatch")
    pd.testing.assert_frame_equal(combined.iloc[:len(history)].reset_index(drop=True),
                                  history.reset_index(drop=True), check_exact=True)
    if sha256(REAL_PRODUCTION) != original_hash:
        raise RuntimeError("Production changed during preparation; refusing staging writes")

    verify_stage_locations()
    REAL_STAGING.mkdir(parents=True, exist_ok=True)
    # Reuse/verify existing quarter staging; all writes restricted to ba_quarterly_test.
    for period, frame in source_frames:
        path = REAL_STAGING / f"employed_{period}_full_kldb.parquet"
        print(staging_write(frame, path))
    final_path = REAL_STAGING / f"employed_full_through_{new[-1]}.parquet"
    print(staging_write(combined, final_path))

    print("FINAL STAGING VALIDATION")

    production_hash, candidate_hash, row_count = validate_staging(
        history, final_path, new[-1], original_hash
    )

    manifest = build_manifest(
        new[-1],
        production_hash,
        candidate_hash,
        row_count,
    )

    verify_stage_locations()

    if sha256(REAL_PRODUCTION) != production_hash:
        raise RuntimeError("Production changed before manifest creation")

    if sha256(final_path) != candidate_hash:
        raise RuntimeError("Staging changed before manifest creation")

    write_manifest(marker, manifest)

    verify_manifest(
        marker,
        new[-1],
        production_hash,
        candidate_hash,
        row_count,
    )

    if sha256(REAL_PRODUCTION) != production_hash:
        raise RuntimeError("Production changed during manifest creation")

    if sha256(final_path) != candidate_hash:
        raise RuntimeError("Staging changed during manifest creation")

    print(f"MANIFEST CREATED AND VERIFIED: {marker}")

    print(f"STAGING READY: {len(combined):,} rows, through {new[-1]}")
    print("Production unchanged: SHA256 PASS")
    print("NOT PUBLISHED: publication requires a separate explicit command")
    return "STAGING_READY"


def main() -> None:
    parser = argparse.ArgumentParser(description="BA quarterly Employed: safe orchestration")
    parser.add_argument("--pages", type=int, default=10,
                        help="Maximum catalogue pages (default: 10); stop when newest existing quarter is found")
    parser.add_argument("--prepare", action="store_true",
                        help="Download/transform into ba_quarterly_test only; NEVER publish")
    args = parser.parse_args()
    if not 1 <= args.pages <= 100:
        parser.error("--pages must be between 1 and 100")
    print("MODE:", "PREPARE STAGING ONLY" if args.prepare else "READ-ONLY DISCOVERY / PLAN")
    history, latest, _ = existing_dates()
    print(f"Production: {len(history):,} rows, latest {latest}")
    found, checked = discover_until_boundary(latest, args.pages)
    print("Pages checked:", checked)
    new = missing_periods(found, latest)
    if not new:
        print("NO NEW QUARTERS: nothing to prepare")
        print("Production untouched; no files downloaded or modified")
        print("ETL_STATUS=NO_UPDATE", flush=True)
        return
    print("Missing quarters:", ", ".join(new))
    if not args.prepare:
        print("READ-ONLY: nothing downloaded or modified. Use --prepare to stage the update.")
        print("ETL_STATUS=NEW_QUARTER", flush=True)
        return
    status = prepare(history, new, args.pages)

    if status not in ("STAGING_READY", "ALREADY_PREPARED"):
        raise RuntimeError(f"Unexpected preparation status: {status!r}")

    print(f"ETL_STATUS={status}", flush=True)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print("ETL_STATUS=ETL_ERROR", flush=True)
        raise SystemExit(f"QUARTERLY ETL STOPPED: {type(exc).__name__}: {exc}") from exc
