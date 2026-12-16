"""
T-26 — Fetch script. Pull simulated S3 data by spec: pump type, fault mode,
campaign, optionally a specific run.

Addresses ONLY simulated data (confirmed layout under
raw/simulation/pump_type=.../campaign_id=.../fault_mode=.../run_id=.../ in
smartbeam-golden-dataset). Real fault-seeded/TestIQ data is handled
separately, once its own S3 layout is inventoried.

Subcommands:
  list-campaigns   list campaign_id folders for a pump
  list-faults      list fault_mode folders for a pump + campaign
  list-runs        list run_id folders for a pump + campaign + fault_mode
  fetch            download one run, or every run under a fault_mode

Examples:
  python3 fetch.py list-campaigns --pump-type twin_screw
  python3 fetch.py list-faults --pump-type twin_screw \\
      --campaign-id twin_screw__runlist-v1__rec300s__vsl5x1s-60s__cat1.8.0
  python3 fetch.py fetch --pump-type external_gear --fault-mode FLT-0004 \\
      --run-id SF_FLT-0004_s060_op06
  python3 fetch.py fetch --pump-type external_gear --fault-mode FLT-0004 \\
      --limit 5 --dry-run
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
from s3_listing import list_subfolders, list_all_keys
from spec import DataSpec, VALID_PUMP_TYPES, HEALTHY, SIMULATION_ROOT

logger = setup_logging()


def _pump_prefix(pump_type: str) -> str:
    return f"{SIMULATION_ROOT}pump_type={pump_type}/"


def _campaign_prefix(pump_type: str, campaign_id: str) -> str:
    return f"{_pump_prefix(pump_type)}campaign_id={campaign_id}/"


def cmd_list_campaigns(args, s3):
    prefix = _pump_prefix(args.pump_type)
    for name in sorted(list_subfolders(s3, config.GOLDEN_DATASET_BUCKET.name, prefix)):
        print(name.replace("campaign_id=", ""))


def cmd_list_faults(args, s3):
    prefix = _campaign_prefix(args.pump_type, args.campaign_id)
    for name in sorted(list_subfolders(s3, config.GOLDEN_DATASET_BUCKET.name, prefix)):
        print(name.replace("fault_mode=", ""))


def cmd_list_runs(args, s3):
    campaign_prefix = _campaign_prefix(args.pump_type, args.campaign_id)
    prefix = f"{campaign_prefix}fault_mode={args.fault_mode}/"
    for name in sorted(list_subfolders(s3, config.GOLDEN_DATASET_BUCKET.name, prefix)):
        print(name.replace("run_id=", ""))


def _run_folders_for_spec(s3, spec: DataSpec):
    """
    Yield (run_id, run_prefix) pairs this spec covers: just the one run if
    spec.run_id is set, otherwise every run under spec's fault_mode.
    """
    if spec.run_id:
        yield spec.run_id, spec.prefix
        return

    bucket = spec.bucket()
    for name in sorted(list_subfolders(s3, bucket, spec.prefix)):
        run_id = name.replace("run_id=", "")
        yield run_id, f"{spec.prefix}run_id={run_id}/"


def cmd_fetch(args, s3):
    spec = DataSpec(
        pump_type=args.pump_type,
        fault_mode=args.fault_mode,
        campaign_id=args.campaign_id,
        run_id=args.run_id,
    )
    bucket = spec.bucket()
    output_root = args.output_dir or config.FETCH_OUTPUT_DIR

    run_count = 0
    total_bytes = 0
    for run_id, run_prefix in _run_folders_for_spec(s3, spec):
        if args.limit is not None and run_count >= args.limit:
            logger.info("Reached --limit %d runs, stopping.", args.limit)
            break

        keys = list(list_all_keys(s3, bucket, run_prefix))
        run_bytes = sum(size for _, size in keys)
        total_bytes += run_bytes
        run_count += 1

        local_run_dir = os.path.join(
            output_root,
            spec.pump_type,
            spec.resolved_campaign_id,
            spec.fault_mode,
            run_id,
        )

        if args.dry_run:
            logger.info(
                "[dry-run] %s -> %d files, %.1f MB -> %s",
                run_id, len(keys), run_bytes / 1e6, local_run_dir,
            )
            continue

        os.makedirs(local_run_dir, exist_ok=True)
        for key, size in keys:
            filename = key.rsplit("/", 1)[-1]
            local_path = os.path.join(local_run_dir, filename)
            if os.path.exists(local_path) and os.path.getsize(local_path) == size:
                logger.debug("Skipping existing %s (size matches)", local_path)
                continue
            logger.info("Downloading %s (%.1f MB) -> %s", key, size / 1e6, local_path)
            s3.download_file(bucket, key, local_path)

    unit = "run" if run_count == 1 else "runs"
    verb = "Would fetch" if args.dry_run else "Fetched"
    logger.info(
        "%s %d %s, %.1f MB total, under %s",
        verb, run_count, unit, total_bytes / 1e6, output_root,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)

    p_lc = sub.add_parser("list-campaigns", help="list campaign_id folders for a pump")
    p_lc.add_argument("--pump-type", required=True, choices=VALID_PUMP_TYPES)

    p_lf = sub.add_parser("list-faults", help="list fault_mode folders")
    p_lf.add_argument("--pump-type", required=True, choices=VALID_PUMP_TYPES)
    p_lf.add_argument("--campaign-id", required=True)

    p_lr = sub.add_parser("list-runs", help="list run_id folders")
    p_lr.add_argument("--pump-type", required=True, choices=VALID_PUMP_TYPES)
    p_lr.add_argument("--campaign-id", required=True)
    p_lr.add_argument("--fault-mode", required=True)

    p_f = sub.add_parser("fetch", help="download one run, or every run under a fault_mode")
    p_f.add_argument("--pump-type", required=True, choices=VALID_PUMP_TYPES)
    p_f.add_argument("--fault-mode", default=HEALTHY)
    p_f.add_argument("--campaign-id", default=None, help="default: known VSL run-list campaign")
    p_f.add_argument("--run-id", default=None, help="omit to fetch every run under fault-mode")
    p_f.add_argument("--output-dir", default=None, help=f"default: {config.FETCH_OUTPUT_DIR}")
    p_f.add_argument("--limit", type=int, default=None, help="cap number of runs fetched")
    p_f.add_argument("--dry-run", action="store_true", help="list what would be fetched, download nothing")

    args = parser.parse_args()

    if not check_credentials():
        raise SystemExit(1)
    s3 = get_s3_client()

    {
        "list-campaigns": cmd_list_campaigns,
        "list-faults": cmd_list_faults,
        "list-runs": cmd_list_runs,
        "fetch": cmd_fetch,
    }[args.command](args, s3)


if __name__ == "__main__":
    main()
