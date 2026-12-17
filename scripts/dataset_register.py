"""
T-30 — Dataset register. Excel record of what exists, trained vs. pending.

Scans S3 live (no hardcoded counts) and writes one row per
(pump_type, campaign_id, fault_mode): how many runs exist, whether that
fault_mode has vibration data, and a `status` column (trained / pending /
in_progress — free text, yours to set).

This script does NOT know what's been trained — there's no S3 signal for
that. Instead it's designed to be re-run safely: if an existing register
file is passed in (--existing), it carries over whatever you'd already
typed into `status` and `notes` for rows that still match, and only adds
`status=pending` for genuinely new rows (new campaigns/fault_modes that
showed up on S3 since the last run). Re-running this never erases your
manual tracking.

Examples:
  # First run — everything starts pending
  python3 dataset_register.py --output dataset_register.xlsx

  # Later — refresh counts, keep whatever you've marked as trained
  python3 dataset_register.py --output dataset_register.xlsx --existing dataset_register.xlsx
"""

import argparse
import os
import sys

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
for _p in (_THIS_DIR, os.path.join(_THIS_DIR, "..")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

import config
from s3_client import setup_logging, check_credentials, get_s3_client
from s3_listing import list_subfolders, list_all_keys
from spec import VALID_PUMP_TYPES

logger = setup_logging()

COLUMNS = [
    "pump_type",
    "campaign_id",
    "fault_mode",
    "run_count",
    "has_vibration",
    "status",   # pending | trained | in_progress | ... (free text, user-maintained)
    "notes",    # free text, user-maintained
]

DEFAULT_STATUS = "pending"


def _pump_prefix(pump_type: str) -> str:
    return f"raw/simulation/pump_type={pump_type}/"


def _campaign_prefix(pump_type: str, campaign_id: str) -> str:
    return f"{_pump_prefix(pump_type)}campaign_id={campaign_id}/"


def _fault_has_vibration(s3, bucket, fault_prefix, run_names, sample_size=1):
    """
    Spot-check a few runs under this fault_mode for a vibration.parquet file,
    rather than scanning every file of every run (VSL campaigns can have
    tens of thousands of runs). A fault_mode is uniform within a campaign —
    VSL campaigns record vibration for every run, non-VSL campaigns for none.
    """
    for run_name in run_names[:sample_size]:
        run_prefix = f"{fault_prefix}{run_name}/"
        keys = [k for k, _ in list_all_keys(s3, bucket, run_prefix)]
        if any(k.endswith("vibration.parquet") for k in keys):
            return True
    return False


def scan_bucket(s3, pump_types):
    bucket = config.GOLDEN_DATASET_BUCKET.name
    rows = []
    for pump_type in pump_types:
        campaigns = [
            name.replace("campaign_id=", "")
            for name in list_subfolders(s3, bucket, _pump_prefix(pump_type))
        ]
        for campaign_id in sorted(campaigns):
            campaign_prefix = _campaign_prefix(pump_type, campaign_id)
            fault_modes = [
                name.replace("fault_mode=", "")
                for name in list_subfolders(s3, bucket, campaign_prefix)
            ]
            for fault_mode in sorted(fault_modes):
                fault_prefix = f"{campaign_prefix}fault_mode={fault_mode}/"
                run_names = list_subfolders(s3, bucket, fault_prefix)
                has_vibration = _fault_has_vibration(s3, bucket, fault_prefix, run_names)
                rows.append({
                    "pump_type": pump_type,
                    "campaign_id": campaign_id,
                    "fault_mode": fault_mode,
                    "run_count": len(run_names),
                    "has_vibration": has_vibration,
                    "status": DEFAULT_STATUS,
                    "notes": "",
                })
                logger.info(
                    "%s / %s / %s: %d runs (vibration=%s)",
                    pump_type, campaign_id, fault_mode, len(run_names), has_vibration,
                )
    return rows


def _row_key(row):
    return (row["pump_type"], row["campaign_id"], row["fault_mode"])


def load_existing_statuses(path):
    """Returns {(pump_type, campaign_id, fault_mode): {"status": ..., "notes": ...}}."""
    if not path or not os.path.exists(path):
        return {}
    wb = load_workbook(path)
    ws = wb.active
    header = [cell.value for cell in ws[1]]
    try:
        idx = {name: header.index(name) for name in COLUMNS}
    except ValueError as exc:
        logger.warning("Existing register %s has an unexpected header (%s) — ignoring it.", path, exc)
        return {}

    carried = {}
    for row in ws.iter_rows(min_row=2, values_only=True):
        if row[idx["pump_type"]] is None:
            continue
        key = (row[idx["pump_type"]], row[idx["campaign_id"]], row[idx["fault_mode"]])
        carried[key] = {
            "status": row[idx["status"]] or DEFAULT_STATUS,
            "notes": row[idx["notes"]] or "",
        }
    return carried


def merge_statuses(rows, carried):
    new_rows = 0
    for row in rows:
        prior = carried.get(_row_key(row))
        if prior:
            row["status"] = prior["status"]
            row["notes"] = prior["notes"]
        else:
            new_rows += 1
    return new_rows


def write_register(rows, output_path):
    wb = Workbook()
    ws = wb.active
    ws.title = "dataset_register"

    ws.append(COLUMNS)
    header_font = Font(bold=True, color="FFFFFF")
    header_fill = PatternFill(start_color="2F5597", end_color="2F5597", fill_type="solid")
    for col_idx in range(1, len(COLUMNS) + 1):
        cell = ws.cell(row=1, column=col_idx)
        cell.font = header_font
        cell.fill = header_fill

    for row in rows:
        ws.append([row[col] for col in COLUMNS])

    ws.freeze_panes = "A2"
    ws.auto_filter.ref = f"A1:{get_column_letter(len(COLUMNS))}{len(rows) + 1}"

    widths = {"pump_type": 16, "campaign_id": 55, "fault_mode": 14, "run_count": 11,
              "has_vibration": 13, "status": 14, "notes": 40}
    for i, col in enumerate(COLUMNS, start=1):
        ws.column_dimensions[get_column_letter(i)].width = widths.get(col, 15)

    wb.save(output_path)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--pump-type", action="append", default=[], choices=VALID_PUMP_TYPES,
                         help="repeatable; default: all four pumps")
    parser.add_argument("--output", default="dataset_register.xlsx")
    parser.add_argument("--existing", default=None,
                         help="path to a previous register to carry status/notes forward from "
                              "(defaults to --output, if it already exists)")
    args = parser.parse_args()

    if not check_credentials():
        raise SystemExit(1)
    s3 = get_s3_client()

    pump_types = args.pump_type or list(VALID_PUMP_TYPES)
    rows = scan_bucket(s3, pump_types)

    existing_path = args.existing or args.output
    carried = load_existing_statuses(existing_path)
    new_rows = merge_statuses(rows, carried)

    write_register(rows, args.output)
    logger.info(
        "Wrote %d row(s) to %s (%d new, %d carried forward from %s)",
        len(rows), args.output, new_rows, len(rows) - new_rows,
        existing_path if carried else "(none found)",
    )


if __name__ == "__main__":
    main()
