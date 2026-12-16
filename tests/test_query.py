"""
Integration-style test for query.py's manifest-building logic, against a
MOCKED S3 bucket (moto).
"""

import csv
import json
import os
import sys
import tempfile

import boto3
from moto import mock_aws

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))

import config  # noqa: E402
import query  # noqa: E402

BUCKET = config.GOLDEN_DATASET_BUCKET.name
CAMPAIGN = "twin_screw__runlist-v1__rec300s__vsl5x1s-60s__cat1.8.0"


def _seed(s3):
    s3.create_bucket(
        Bucket=BUCKET,
        CreateBucketConfiguration={"LocationConstraint": config.AWS_REGION},
    )
    runs = [
        ("healthy", "H_0001", None, False),
        ("FLT-0004", "SF_FLT-0004_s020_op01", 0.2, True),
        ("FLT-0004", "SF_FLT-0004_s060_op06", 0.6, True),
        ("FLT-0004", "SF_FLT-0004_s090_op09", 0.9, True),
    ]
    for fault_mode, run_id, severity, has_vib in runs:
        prefix = (
            f"raw/simulation/pump_type=twin_screw/campaign_id={CAMPAIGN}/"
            f"fault_mode={fault_mode}/run_id={run_id}/"
        )
        meta = {"run_id": run_id}
        if severity is not None:
            meta["severity"] = severity
        s3.put_object(Bucket=BUCKET, Key=prefix + "metadata.json", Body=json.dumps(meta).encode())
        s3.put_object(Bucket=BUCKET, Key=prefix + "timeseries_batch_000.parquet", Body=b"x")
        s3.put_object(Bucket=BUCKET, Key=prefix + "features.parquet", Body=b"y")
        if has_vib:
            s3.put_object(Bucket=BUCKET, Key=prefix + "vibration.parquet", Body=b"z")


@mock_aws
def test_manifest_includes_all_runs_with_no_filters():
    s3 = boto3.client("s3", region_name=config.AWS_REGION)
    _seed(s3)

    args = query.argparse.Namespace(
        pump_type=["twin_screw"], campaign_id=[CAMPAIGN], fault_mode=[],
        min_severity=None, max_severity=None, limit=None,
    )
    rows = query.build_manifest(s3, args)
    assert len(rows) == 4
    assert {r["fault_mode"] for r in rows} == {"healthy", "FLT-0004"}


@mock_aws
def test_severity_filter_narrows_results():
    s3 = boto3.client("s3", region_name=config.AWS_REGION)
    _seed(s3)

    args = query.argparse.Namespace(
        pump_type=["twin_screw"], campaign_id=[CAMPAIGN], fault_mode=["FLT-0004"],
        min_severity=0.5, max_severity=None, limit=None,
    )
    rows = query.build_manifest(s3, args)
    run_ids = sorted(r["run_id"] for r in rows)
    assert run_ids == ["SF_FLT-0004_s060_op06", "SF_FLT-0004_s090_op09"]


@mock_aws
def test_has_vibration_flag_correct():
    s3 = boto3.client("s3", region_name=config.AWS_REGION)
    _seed(s3)

    args = query.argparse.Namespace(
        pump_type=["twin_screw"], campaign_id=[CAMPAIGN], fault_mode=["healthy"],
        min_severity=None, max_severity=None, limit=None,
    )
    rows = query.build_manifest(s3, args)
    assert len(rows) == 1
    assert rows[0]["has_vibration"] is False


@mock_aws
def test_manifest_written_to_csv():
    s3 = boto3.client("s3", region_name=config.AWS_REGION)
    _seed(s3)

    args = query.argparse.Namespace(
        pump_type=["twin_screw"], campaign_id=[CAMPAIGN], fault_mode=[],
        min_severity=None, max_severity=None, limit=None,
    )
    rows = query.build_manifest(s3, args)

    with tempfile.TemporaryDirectory() as tmp:
        out_path = os.path.join(tmp, "manifest.csv")
        with open(out_path, "w", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=query.MANIFEST_FIELDS)
            writer.writeheader()
            writer.writerows(rows)

        with open(out_path) as f:
            read_back = list(csv.DictReader(f))
        assert len(read_back) == 4


if __name__ == "__main__":
    test_manifest_includes_all_runs_with_no_filters()
    test_severity_filter_narrows_results()
    test_has_vibration_flag_correct()
    test_manifest_written_to_csv()
    print("All query integration tests passed.")
