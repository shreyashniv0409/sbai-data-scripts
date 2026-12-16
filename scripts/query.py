"""
T-28 — Query/slice script. Slice across simulated datasets for training.

Builds a manifest (CSV) of every run matching a set of filters — pump
type(s), campaign(s), fault mode(s), and optionally a severity range read
from each run's metadata.json — without downloading the (large) parquet
files. Training code reads the manifest and calls fetch.py for the runs
it actually needs.

--use-athena prints an equivalent Athena SQL query instead of scanning S3
directly. This is a template only: no Glue/Athena table exists over this
data yet, so it can't be executed as-is — set that up first (CREATE
EXTERNAL TABLE pointed at raw/simulation/ with partition keys pump_type,
campaign_id, fault_mode, run_id) if query volume grows enough that
listing+reading metadata.json per run becomes too slow.

Examples:
  python3 query.py --pump-type twin_screw --pump-type triple_screw \\
      --fault-mode FLT-0004 --fault-mode healthy --output manifest.csv
  python3 query.py --pump-type external_gear --min-severity 0.4 --max-severity 0.8
  python3 query.py --pump-type twin_screw --use-athena
"""

import argparse
import csv
import json
import os
import sys

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
for _p in (_THIS_DIR, os.path.join(_THIS_DIR, "..")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import config
from s3_client import setup_logging, check_credentials, get_s3_client
from s3_listing import list_subfolders, list_all_keys
from spec import DataSpec, VALID_PUMP_TYPES

logger = setup_logging()

MANIFEST_FIELDS = [
    "pump_type",
    "campaign_id",
    "fault_mode",
    "run_id",
    "severity",
    "s3_prefix",
    "has_vibration",
]


def _campaigns_for_pump(s3, bucket, pump_type, requested):
    if requested:
        return requested
    prefix = f"raw/simulation/pump_type={pump_type}/"
    return [
        name.replace("campaign_id=", "")
        for name in list_subfolders(s3, bucket, prefix)
    ]


def _fault_modes_for_campaign(s3, bucket, pump_type, campaign_id, requested):
    if requested:
        return requested
    prefix = f"raw/simulation/pump_type={pump_type}/campaign_id={campaign_id}/"
    return [
        name.replace("fault_mode=", "")
        for name in list_subfolders(s3, bucket, prefix)
    ]


def _read_metadata(s3, bucket, run_prefix):
    key = run_prefix + "metadata.json"
    try:
        obj = s3.get_object(Bucket=bucket, Key=key)
        return json.loads(obj["Body"].read())
    except s3.exceptions.NoSuchKey:
        logger.warning("No metadata.json at %s", key)
        return {}
    except Exception as exc:  # noqa: BLE001
        logger.warning("Could not read/parse %s: %s", key, exc)
        return {}


def _severity_of(metadata: dict):
    # metadata.json holds "fault id and severity" per the inventory doc, but
    # the exact key name isn't pinned down there — try the common spellings.
    for key in ("severity", "fault_severity", "severity_level"):
        if key in metadata:
            try:
                return float(metadata[key])
            except (TypeError, ValueError):
                return None
    return None


def build_manifest(s3, args):
    bucket = config.GOLDEN_DATASET_BUCKET.name
    pump_types = args.pump_type or list(VALID_PUMP_TYPES)
    rows = []
    scanned = 0

    for pump_type in pump_types:
        campaigns = _campaigns_for_pump(s3, bucket, pump_type, args.campaign_id)
        for campaign_id in campaigns:
            fault_modes = _fault_modes_for_campaign(s3, bucket, pump_type, campaign_id, args.fault_mode)
            for fault_mode in fault_modes:
                fault_prefix = (
                    f"raw/simulation/pump_type={pump_type}/campaign_id={campaign_id}/"
                    f"fault_mode={fault_mode}/"
                )
                run_names = sorted(list_subfolders(s3, bucket, fault_prefix))
                for run_name in run_names:
                    if args.limit is not None and scanned >= args.limit:
                        logger.info("Reached --limit %d runs scanned, stopping.", args.limit)
                        return rows
                    run_id = run_name.replace("run_id=", "")
                    run_prefix = f"{fault_prefix}run_id={run_id}/"
                    scanned += 1

                    metadata = _read_metadata(s3, bucket, run_prefix)
                    severity = _severity_of(metadata)

                    if args.min_severity is not None and (severity is None or severity < args.min_severity):
                        continue
                    if args.max_severity is not None and (severity is None or severity > args.max_severity):
                        continue

                    keys = [k for k, _ in list_all_keys(s3, bucket, run_prefix)]
                    has_vibration = any(k.endswith("vibration.parquet") for k in keys)

                    rows.append({
                        "pump_type": pump_type,
                        "campaign_id": campaign_id,
                        "fault_mode": fault_mode,
                        "run_id": run_id,
                        "severity": severity,
                        "s3_prefix": run_prefix,
                        "has_vibration": has_vibration,
                    })
    return rows


def print_athena_sql(args):
    conditions = []
    if args.pump_type:
        vals = ", ".join(f"'{p}'" for p in args.pump_type)
        conditions.append(f"pump_type IN ({vals})")
    if args.campaign_id:
        vals = ", ".join(f"'{c}'" for c in args.campaign_id)
        conditions.append(f"campaign_id IN ({vals})")
    if args.fault_mode:
        vals = ", ".join(f"'{f}'" for f in args.fault_mode)
        conditions.append(f"fault_mode IN ({vals})")
    if args.min_severity is not None:
        conditions.append(f"severity >= {args.min_severity}")
    if args.max_severity is not None:
        conditions.append(f"severity <= {args.max_severity}")

    where = " AND ".join(conditions) if conditions else "1=1"
    print(
        "-- NOTE: no Glue/Athena table exists over raw/simulation/ yet.\n"
        "-- This is a template for once one is created, partitioned by\n"
        "-- pump_type, campaign_id, fault_mode, run_id.\n"
        "SELECT pump_type, campaign_id, fault_mode, run_id, severity\n"
        "FROM smartbeam_golden_dataset.simulation_runs\n"
        f"WHERE {where};"
    )


def main():
    parser = argparse.ArgumentParser(
        description="Slice across simulated datasets by filters, for training.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--pump-type", action="append", default=[], choices=VALID_PUMP_TYPES, help="repeatable")
    parser.add_argument("--campaign-id", action="append", default=[], help="repeatable")
    parser.add_argument("--fault-mode", action="append", default=[], help="repeatable, e.g. FLT-0004")
    parser.add_argument("--min-severity", type=float, default=None)
    parser.add_argument("--max-severity", type=float, default=None)
    parser.add_argument("--limit", type=int, default=None, help="cap number of runs scanned")
    parser.add_argument("--output", default="manifest.csv")
    parser.add_argument(
        "--use-athena",
        action="store_true",
        help="print an Athena SQL template instead of scanning S3 directly",
    )
    args = parser.parse_args()

    if args.use_athena:
        print_athena_sql(args)
        return

    if not check_credentials():
        raise SystemExit(1)
    s3 = get_s3_client()

    rows = build_manifest(s3, args)
    with open(args.output, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=MANIFEST_FIELDS)
        writer.writeheader()
        writer.writerows(rows)

    logger.info("Wrote %d matching run(s) to %s", len(rows), args.output)


if __name__ == "__main__":
    main()
