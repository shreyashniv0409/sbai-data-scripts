"""
T-27 — Push script. Write new simulated data to S3 (hardcoded write path).

Design note from the project plan: simulated-data writes should be
*hardcoded into this script* (not an arbitrary "push anything" tool), so
that even the "open" tier has a controlled, auditable write path rather
than manual upload. This script only ever writes simulated data under
raw/simulation/ — it has no path for writing real/raw data, by design.

Uploads one run folder (metadata.json, timeseries_batch_000.parquet,
features.parquet, and vibration.parquet if present — VSL campaigns only)
from a local directory to its spec'd S3 location. Refuses to overwrite an
existing run unless --overwrite is passed, since "the campaign folder is
the unit of separation: each simulation batch gets its own campaign_id,
and nothing in one campaign overwrites another" (project inventory doc).
"""

import argparse
import os
import sys

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
for _p in (_THIS_DIR, os.path.join(_THIS_DIR, "..")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import config
from s3_client import setup_logging, check_credentials, get_s3_client
from s3_listing import list_all_keys
from spec import DataSpec, VALID_PUMP_TYPES, HEALTHY

logger = setup_logging()

REQUIRED_FILES = ("metadata.json", "timeseries_batch_000.parquet", "features.parquet")
OPTIONAL_FILES = ("vibration.parquet",)


def push_simulated_run(s3, spec: DataSpec, local_run_dir: str, overwrite: bool = False, dry_run: bool = False):
    """
    Upload one run's files from `local_run_dir` to spec.prefix (which
    already includes run_id/, since spec.run_id is required here).
    """
    if not spec.run_id:
        raise ValueError("push requires a specific run_id (can't push a whole fault_mode)")

    if not os.path.isdir(local_run_dir):
        raise FileNotFoundError(f"local run directory not found: {local_run_dir}")

    missing_required = [f for f in REQUIRED_FILES if not os.path.exists(os.path.join(local_run_dir, f))]
    if missing_required:
        raise FileNotFoundError(
            f"local run directory {local_run_dir} is missing required files: {missing_required}"
        )

    bucket = spec.bucket()
    existing = list(list_all_keys(s3, bucket, spec.prefix))
    if existing and not overwrite:
        raise FileExistsError(
            f"run already exists at s3://{bucket}/{spec.prefix} ({len(existing)} objects). "
            "Pass --overwrite to replace it, or use a different run_id."
        )

    files_to_upload = list(REQUIRED_FILES) + [
        f for f in OPTIONAL_FILES if os.path.exists(os.path.join(local_run_dir, f))
    ]

    uploaded = []
    for filename in files_to_upload:
        local_path = os.path.join(local_run_dir, filename)
        key = spec.prefix + filename
        size = os.path.getsize(local_path)
        if dry_run:
            logger.info("[dry-run] would upload %s (%.1f MB) -> s3://%s/%s", local_path, size / 1e6, bucket, key)
            continue
        logger.info("Uploading %s (%.1f MB) -> s3://%s/%s", local_path, size / 1e6, bucket, key)
        s3.upload_file(local_path, bucket, key)
        uploaded.append(key)

    return uploaded


def main():
    parser = argparse.ArgumentParser(
        description="Push a simulated run to S3 (hardcoded write path, simulated data only)."
    )
    parser.add_argument("--pump-type", required=True, choices=VALID_PUMP_TYPES)
    parser.add_argument("--fault-mode", default=HEALTHY)
    parser.add_argument("--campaign-id", default=None, help="default: known VSL run-list campaign")
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--local-run-dir", required=True, help="local folder holding this run's files")
    parser.add_argument("--overwrite", action="store_true", help="allow replacing an existing run")
    parser.add_argument("--dry-run", action="store_true", help="validate and log, upload nothing")
    args = parser.parse_args()

    if not check_credentials():
        raise SystemExit(1)
    s3 = get_s3_client()

    spec = DataSpec(
        pump_type=args.pump_type,
        fault_mode=args.fault_mode,
        campaign_id=args.campaign_id,
        run_id=args.run_id,
    )
    uploaded = push_simulated_run(s3, spec, args.local_run_dir, overwrite=args.overwrite, dry_run=args.dry_run)
    verb = "Would push" if args.dry_run else "Pushed"
    logger.info("%s %d file(s) to s3://%s/%s", verb, len(uploaded) if uploaded else 0, spec.bucket(), spec.prefix)


if __name__ == "__main__":
    main()
