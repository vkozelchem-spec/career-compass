from __future__ import annotations
import re
import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path


MANIFEST_VERSION = 1


def manifest_path(candidate: Path) -> Path:
    """Return the manifest path for a staging Parquet."""
    return candidate.with_suffix(".manifest.json")


def build_manifest(
    period: str,
    production_hash: str,
    staging_hash: str,
    row_count: int,
) -> dict:
    """Build metadata for successfully validated staging."""
    return {
        "manifest_version": MANIFEST_VERSION,
        "status": "STAGING_READY",
        "reporting_period": period,
        "production_sha256": production_hash,
        "staging_sha256": staging_hash,
        "row_count": row_count,
        "validated_at_utc": datetime.now(timezone.utc).isoformat(),
    }

def write_manifest(target: Path, manifest: dict) -> None:
    """Atomically create a manifest without overwriting."""

    if target.is_symlink() or target.exists():
        raise FileExistsError(
            f"Refusing to overwrite manifest: {target}"
        )

    temp_path = None

    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            prefix=f".{target.name}.",
            suffix=".tmp",
            dir=target.parent,
            delete=False,
        ) as handle:
            temp_path = Path(handle.name)

            json.dump(
                manifest,
                handle,
                indent=2,
                ensure_ascii=False,
            )
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())

        with temp_path.open(
            "r", encoding="utf-8"
        ) as handle:
            restored = json.load(handle)

        if restored != manifest:
            raise ValueError(
                "Manifest read-back validation failed"
            )

        os.link(temp_path, target)

    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)

def read_manifest(target: Path) -> dict:
    """Read and validate the structure of a staging manifest."""

    if target.is_symlink() or not target.is_file():
        raise RuntimeError(
            f"Missing or unsafe manifest: {target}"
        )

    with target.open("r", encoding="utf-8") as handle:
        manifest = json.load(handle)

    required_fields = {
        "manifest_version",
        "status",
        "reporting_period",
        "production_sha256",
        "staging_sha256",
        "row_count",
        "validated_at_utc",
    }

    if not isinstance(manifest, dict):
        raise ValueError("Manifest must be a JSON object")

    if set(manifest) != required_fields:
        raise ValueError("Invalid manifest fields")

    if (
        type(manifest["manifest_version"]) is not int
        or manifest["manifest_version"] != MANIFEST_VERSION
    ):
        raise ValueError("Unsupported manifest version")

    if manifest["status"] != "STAGING_READY":
        raise ValueError("Invalid manifest status")

    period = manifest["reporting_period"]

    if (
        not isinstance(period, str)
        or re.fullmatch(r"[0-9]{4}(03|06|09|12)", period) is None
        or period.startswith("0000")
    ):
        raise ValueError("Invalid manifest reporting period")

    for field in ("production_sha256", "staging_sha256"):
        value = manifest[field]

        if (
            not isinstance(value, str)
            or re.fullmatch(r"[0-9a-f]{64}", value) is None
        ):
            raise ValueError(f"Invalid manifest hash: {field}")

    if (
        type(manifest["row_count"]) is not int
        or manifest["row_count"] <= 0
    ):
        raise ValueError("Invalid manifest row count")

    timestamp = manifest["validated_at_utc"]

    if not isinstance(timestamp, str):
        raise ValueError("Invalid manifest timestamp")

    validated_at = datetime.fromisoformat(timestamp)

    if validated_at.utcoffset() != timezone.utc.utcoffset(None):
        raise ValueError("Manifest timestamp must be UTC")

    return manifest

def verify_manifest(
    target: Path,
    period: str,
    production_hash: str,
    staging_hash: str,
    row_count: int,
) -> None:
    """Verify manifest against validated staging metadata."""

    manifest = read_manifest(target)

    expected = {
        "reporting_period": period,
        "production_sha256": production_hash,
        "staging_sha256": staging_hash,
        "row_count": row_count,
    }

    for field, expected_value in expected.items():
        if manifest[field] != expected_value:
            raise ValueError(
                f"Manifest mismatch: {field}; "
                f"expected {expected_value}, "
                f"found {manifest[field]}"
            )