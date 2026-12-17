"""
Integration-style test for dataset_register.py against a MOCKED S3 bucket
(moto). Covers: fresh scan, vibration detection, and status carried forward
across a re-run (the "living register" behavior).
"""

import os
import sys
import tempfile

import boto3
from moto import mock_aws

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))

import config  # noqa: E402
import dataset_register as reg  # noqa: E402

BUCKET = config.GOLDEN_DATASET_BUCKET.name
TWIN_CAMPAIGN = "twin_screw__runlist-v1__rec300s__vsl5x1s-60s__cat1.8.0"
TRIPLE_CAMPAIGN = "triple_screw_vsl_v3_5min"  # non-VSL style name, on purpose


def _put_run(s3, prefix, with_vibration):
    s3.put_object(Bucket=BUCKET, Key=prefix + "metadata.json", Body=b"{}")
    s3.put_object(Bucket=BUCKET, Key=prefix + "timeseries_batch_000.parquet", Body=b"x")
    s3.put_object(Bucket=BUCKET, Key=prefix + "features.parquet", Body=b"y")
    if with_vibration:
        s3.put_object(Bucket=BUCKET, Key=prefix + "vibration.parquet", Body=b"z")


def _seed(s3):
    s3.create_bucket(
        Bucket=BUCKET,
        CreateBucketConfiguration={"LocationConstraint": config.AWS_REGION},
    )
    # twin_screw: VSL campaign, 2 healthy runs + 1 FLT-0004 run, all with vibration
    for run_id in ("H_0001", "H_0002"):
        _put_run(
            s3,
            f"raw/simulation/pump_type=twin_screw/campaign_id={TWIN_CAMPAIGN}/fault_mode=healthy/run_id={run_id}/",
            with_vibration=True,
        )
    _put_run(
        s3,
        f"raw/simulation/pump_type=twin_screw/campaign_id={TWIN_CAMPAIGN}/fault_mode=FLT-0004/run_id=SF_FLT-0004_s060_op06/",
        with_vibration=True,
    )
    # triple_screw: non-VSL campaign, 1 healthy run, no vibration
    _put_run(
        s3,
        f"raw/simulation/pump_type=triple_screw/campaign_id={TRIPLE_CAMPAIGN}/fault_mode=healthy/run_id=H_0001/",
        with_vibration=False,
    )


@mock_aws
def test_fresh_scan_counts_and_vibration_flags():
    s3 = boto3.client("s3", region_name=config.AWS_REGION)
    _seed(s3)

    rows = reg.scan_bucket(s3, ["twin_screw", "triple_screw"])
    by_key = {reg._row_key(r): r for r in rows}

    assert by_key[("twin_screw", TWIN_CAMPAIGN, "healthy")]["run_count"] == 2
    assert by_key[("twin_screw", TWIN_CAMPAIGN, "healthy")]["has_vibration"] is True
    assert by_key[("twin_screw", TWIN_CAMPAIGN, "FLT-0004")]["run_count"] == 1
    assert by_key[("triple_screw", TRIPLE_CAMPAIGN, "healthy")]["has_vibration"] is False
    # fresh scan: everything defaults to pending
    assert all(r["status"] == reg.DEFAULT_STATUS for r in rows)


@mock_aws
def test_write_and_reload_register_file():
    s3 = boto3.client("s3", region_name=config.AWS_REGION)
    _seed(s3)
    rows = reg.scan_bucket(s3, ["twin_screw", "triple_screw"])

    with tempfile.TemporaryDirectory() as tmp:
        out_path = os.path.join(tmp, "register.xlsx")
        reg.write_register(rows, out_path)
        assert os.path.exists(out_path)

        carried = reg.load_existing_statuses(out_path)
        assert len(carried) == len(rows)
        for key, val in carried.items():
            assert val["status"] == reg.DEFAULT_STATUS


@mock_aws
def test_status_carried_forward_on_rescan():
    s3 = boto3.client("s3", region_name=config.AWS_REGION)
    _seed(s3)

    with tempfile.TemporaryDirectory() as tmp:
        out_path = os.path.join(tmp, "register.xlsx")

        # First run: fresh
        rows1 = reg.scan_bucket(s3, ["twin_screw", "triple_screw"])
        reg.write_register(rows1, out_path)

        # User hand-edits the file: marks twin_screw healthy as trained
        from openpyxl import load_workbook
        wb = load_workbook(out_path)
        ws = wb.active
        header = [c.value for c in ws[1]]
        status_col = header.index("status") + 1
        notes_col = header.index("notes") + 1
        for row in ws.iter_rows(min_row=2):
            if row[0].value == "twin_screw" and row[2].value == "healthy":
                row[status_col - 1].value = "trained"
                row[notes_col - 1].value = "used in v1 model"
        wb.save(out_path)

        # New run lands on S3 (a new fault_mode for twin_screw)
        _put_run(
            s3,
            f"raw/simulation/pump_type=twin_screw/campaign_id={TWIN_CAMPAIGN}/fault_mode=FLT-0007/run_id=SF_FLT-0007_s050_op03/",
            with_vibration=True,
        )

        # Re-scan and merge
        rows2 = reg.scan_bucket(s3, ["twin_screw", "triple_screw"])
        carried = reg.load_existing_statuses(out_path)
        new_count = reg.merge_statuses(rows2, carried)
        reg.write_register(rows2, out_path)

        by_key = {reg._row_key(r): r for r in rows2}
        # Hand-edited status survived the re-scan
        assert by_key[("twin_screw", TWIN_CAMPAIGN, "healthy")]["status"] == "trained"
        assert by_key[("twin_screw", TWIN_CAMPAIGN, "healthy")]["notes"] == "used in v1 model"
        # Untouched rows still default to pending
        assert by_key[("triple_screw", TRIPLE_CAMPAIGN, "healthy")]["status"] == "pending"
        # The brand-new fault_mode is the one new row
        assert by_key[("twin_screw", TWIN_CAMPAIGN, "FLT-0007")]["status"] == "pending"
        assert new_count == 1


if __name__ == "__main__":
    test_fresh_scan_counts_and_vibration_flags()
    test_write_and_reload_register_file()
    test_status_carried_forward_on_rescan()
    print("All dataset_register integration tests passed.")
