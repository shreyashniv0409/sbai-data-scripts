"""
Upload curated real fault-seeded data (triple_screw rig) to S3, renaming the
top-level local folders into the standard key=value convention while
mirroring everything underneath exactly as-is.

Why "mirror, don't restructure": the local folders are NOT uniform —
some are flat CSVs (one per operating condition), one has severity_*
subfolders, one is a single continuous transition run. Rather than forcing
all of these into one artificial shape, this script only renames the top
two levels (fault_mode= and a session label) and copies whatever is below
that unchanged, filenames included (the filenames themselves carry useful
info — operating condition, rpm, pressure — that would be lost by renaming).

Target layout:
  s3://smartbeam-golden-dataset/curated/seeded_fault/
    pump_type=<pump_type>/
      fault_mode=<fault_mode>/
        <session_label>/
          <...exact local subtree: csvs, severity_*/ subfolders, etc...>
          metadata.json   <- written by this script, not part of your local data

metadata.json records: pump_type, fault_mode, session_label, the original
local folder name (for traceability), when it was uploaded, and the full
file list with sizes. `operating_points` and `duration_s` are left null —
there's no way to derive those from folder/file names alone; fill them in
by hand once you've looked at the CSVs, or tell me the convention and I'll
add auto-extraction.

Safety:
  - Dry-run by default. Pass --execute to actually upload anything.
  - Refuses to overwrite an existing session folder unless --overwrite.
  - --only <local_folder_name> to upload just one mapping entry at a time
    (useful for testing with the smallest folder first).

Examples:
  # See exactly what would happen, no local path needed to be right yet
  python3 upload_fault_seeded.py --local-root ~/smartbeam_data/demo-data --dry-run

  # Test with the smallest folder first (2 files)
  python3 upload_fault_seeded.py --local-root ~/smartbeam_data/demo-data \\
      --only 02_baseline_30sep_healthy_other_day --execute

  # Everything, once you've checked the first one landed correctly
  python3 upload_fault_seeded.py --local-root ~/smartbeam_data/demo-data --execute
"""

import argparse
import json
import os
import sys
from datetime import datetime, timezone

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
for _p in (_THIS_DIR, os.path.join(_THIS_DIR, "..")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import config
from s3_client import setup_logging, check_credentials, get_s3_client
from s3_listing import list_all_keys

logger = setup_logging()

CURATED_ROOT = "curated/seeded_fault/"
DEFAULT_MAPPING_PATH = os.path.join(_THIS_DIR, "fault_seed_mapping.json")

IGNORE_FILENAMES = {".DS_Store", "Thumbs.db"}


def load_mapping(path):
    with open(path) as f:
        return json.load(f)


def _walk_files(local_folder_path):
    """Yield (relative_path, absolute_path, size_bytes) for every real file
    under local_folder_path, skipping OS junk files."""
    for root, _dirs, files in os.walk(local_folder_path):
        for filename in sorted(files):
            if filename in IGNORE_FILENAMES or filename.startswith("."):
                continue
            abs_path = os.path.join(root, filename)
            rel_path = os.path.relpath(abs_path, local_folder_path)
            yield rel_path.replace(os.sep, "/"), abs_path, os.path.getsize(abs_path)


def session_prefix(pump_type, fault_mode, session_label):
    return f"{CURATED_ROOT}pump_type={pump_type}/fault_mode={fault_mode}/{session_label}/"


def process_entry(s3, entry, local_root, execute, overwrite):
    local_folder = entry["local_folder"]
    local_path = os.path.join(local_root, local_folder)
    pump_type = entry["pump_type"]
    fault_mode = entry["fault_mode"]
    session_label = entry["session_label"]
    prefix = session_prefix(pump_type, fault_mode, session_label)
    bucket = config.GOLDEN_DATASET_BUCKET.name

    if not os.path.isdir(local_path):
        logger.error("Local folder not found, skipping: %s", local_path)
        return

    files = list(_walk_files(local_path))
    if not files:
        logger.warning("No files found under %s, skipping", local_path)
        return

    total_bytes = sum(size for _, _, size in files)

    # Check for pre-existing data even in dry-run mode, so the preview warns
    # you about a collision before you ever pass --execute.
    existing = list(list_all_keys(s3, bucket, prefix))
    if existing and not overwrite:
        logger.error(
            "Refusing to upload %s -> s3://%s/%s : %d object(s) already exist there. "
            "Pass --overwrite to replace.",
            local_folder, bucket, prefix, len(existing),
        )
        return

    verb = "Would upload" if not execute else "Uploading"
    logger.info(
        "%s %s -> s3://%s/%s  (%d files, %.1f MB)%s",
        verb, local_folder, bucket, prefix, len(files), total_bytes / 1e6,
        f"  [note: {entry['note']}]" if entry.get("note") else "",
    )

    if not execute:
        for rel_path, _abs_path, size in files:
            logger.info("  [dry-run] %s (%.2f MB) -> s3://%s/%s%s", rel_path, size / 1e6, bucket, prefix, rel_path)
        return

    for rel_path, abs_path, size in files:
        key = prefix + rel_path
        logger.info("  Uploading %s (%.2f MB) -> s3://%s/%s", rel_path, size / 1e6, bucket, key)
        s3.upload_file(abs_path, bucket, key)

    metadata = {
        "pump_type": pump_type,
        "fault_mode": fault_mode,
        "session_label": session_label,
        "source_local_folder": local_folder,
        "uploaded_at": datetime.now(timezone.utc).isoformat(),
        "note": entry.get("note", ""),
        "files": [
            {"relative_path": rel_path, "size_bytes": size}
            for rel_path, _abs_path, size in files
        ],
        "operating_points": None,  # fill in by hand once reviewed
        "duration_s": None,        # fill in by hand once reviewed
    }
    metadata_key = prefix + "metadata.json"
    s3.put_object(
        Bucket=bucket,
        Key=metadata_key,
        Body=json.dumps(metadata, indent=2).encode(),
        ContentType="application/json",
    )
    logger.info("  Wrote metadata -> s3://%s/%s", bucket, metadata_key)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--local-root", required=True, help="path to the folder containing the 6 fault folders")
    parser.add_argument("--mapping", default=DEFAULT_MAPPING_PATH, help="path to fault_seed_mapping.json")
    parser.add_argument("--only", default=None, help="process just this one local_folder name from the mapping")
    parser.add_argument("--execute", action="store_true", help="actually upload (default: dry-run, uploads nothing)")
    parser.add_argument("--overwrite", action="store_true", help="allow replacing an existing session folder on S3")
    args = parser.parse_args()

    if not check_credentials():
        raise SystemExit(1)
    s3 = get_s3_client()

    mapping = load_mapping(args.mapping)
    if args.only:
        mapping = [e for e in mapping if e["local_folder"] == args.only]
        if not mapping:
            logger.error("No mapping entry found for --only %r", args.only)
            raise SystemExit(1)

    if not args.execute:
        logger.info("DRY RUN — nothing will be uploaded. Pass --execute to actually upload.")

    for entry in mapping:
        process_entry(s3, entry, args.local_root, args.execute, args.overwrite)


if __name__ == "__main__":
    main()
