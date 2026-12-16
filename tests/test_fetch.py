"""
Integration-style test for fetch.py's listing + download logic, against a
MOCKED S3 bucket (moto) built to mirror the real pump_type=/campaign_id=/
fault_mode=/run_id= layout. This never touches real AWS.
"""

import os
import sys
import tempfile

import boto3
from moto import mock_aws

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))

import config  # noqa: E402
from spec import DataSpec  # noqa: E402
from s3_listing import list_subfolders, list_all_keys  # noqa: E402
import fetch  # noqa: E402


BUCKET = config.GOLDEN_DATASET_BUCKET.name
CAMPAIGN = "twin_screw__runlist-v1__rec300s__vsl5x1s-60s__cat1.8.0"


def _seed_bucket(s3):
    s3.create_bucket(
        Bucket=BUCKET,
        CreateBucketConfiguration={"LocationConstraint": config.AWS_REGION},
    )
    runs = {
        "healthy": ["H_0001", "H_0002"],
        "FLT-0004": ["SF_FLT-0004_s060_op06"],
    }
    for fault_mode, run_ids in runs.items():
        for run_id in run_ids:
            prefix = (
                f"raw/simulation/pump_type=twin_screw/campaign_id={CAMPAIGN}/"
                f"fault_mode={fault_mode}/run_id={run_id}/"
            )
            s3.put_object(Bucket=BUCKET, Key=prefix + "metadata.json", Body=b'{"ok": true}')
            s3.put_object(Bucket=BUCKET, Key=prefix + "timeseries_batch_000.parquet", Body=b"x" * 1000)
            s3.put_object(Bucket=BUCKET, Key=prefix + "features.parquet", Body=b"y" * 500)
            if fault_mode != "healthy":
                s3.put_object(Bucket=BUCKET, Key=prefix + "vibration.parquet", Body=b"z" * 2000)


@mock_aws
def test_list_campaigns_and_faults_and_runs():
    s3 = boto3.client("s3", region_name=config.AWS_REGION)
    _seed_bucket(s3)

    campaigns = list_subfolders(
        s3, BUCKET, "raw/simulation/pump_type=twin_screw/"
    )
    assert campaigns == [f"campaign_id={CAMPAIGN}"]

    faults = sorted(list_subfolders(
        s3, BUCKET,
        f"raw/simulation/pump_type=twin_screw/campaign_id={CAMPAIGN}/",
    ))
    assert faults == ["fault_mode=FLT-0004", "fault_mode=healthy"]

    runs = sorted(list_subfolders(
        s3, BUCKET,
        f"raw/simulation/pump_type=twin_screw/campaign_id={CAMPAIGN}/fault_mode=healthy/",
    ))
    assert runs == ["run_id=H_0001", "run_id=H_0002"]


@mock_aws
def test_dataspec_prefix_matches_seeded_keys():
    s3 = boto3.client("s3", region_name=config.AWS_REGION)
    _seed_bucket(s3)

    spec = DataSpec(
        pump_type="twin_screw",
        fault_mode="FLT-0004",
        campaign_id=CAMPAIGN,
        run_id="SF_FLT-0004_s060_op06",
    )
    keys = list(list_all_keys(s3, BUCKET, spec.prefix))
    key_names = sorted(k.rsplit("/", 1)[-1] for k, _ in keys)
    assert key_names == [
        "features.parquet",
        "metadata.json",
        "timeseries_batch_000.parquet",
        "vibration.parquet",
    ]


@mock_aws
def test_fetch_downloads_one_run():
    s3 = boto3.client("s3", region_name=config.AWS_REGION)
    _seed_bucket(s3)

    with tempfile.TemporaryDirectory() as tmp:
        args = fetch.argparse.Namespace(
            pump_type="twin_screw",
            fault_mode="FLT-0004",
            campaign_id=CAMPAIGN,
            run_id="SF_FLT-0004_s060_op06",
            output_dir=tmp,
            limit=None,
            dry_run=False,
        )
        fetch.cmd_fetch(args, s3)

        run_dir = os.path.join(
            tmp, "twin_screw", CAMPAIGN, "FLT-0004", "SF_FLT-0004_s060_op06"
        )
        downloaded = sorted(os.listdir(run_dir))
        assert downloaded == [
            "features.parquet",
            "metadata.json",
            "timeseries_batch_000.parquet",
            "vibration.parquet",
        ]
        assert os.path.getsize(os.path.join(run_dir, "timeseries_batch_000.parquet")) == 1000


@mock_aws
def test_fetch_whole_fault_mode_with_limit():
    s3 = boto3.client("s3", region_name=config.AWS_REGION)
    _seed_bucket(s3)

    with tempfile.TemporaryDirectory() as tmp:
        args = fetch.argparse.Namespace(
            pump_type="twin_screw",
            fault_mode="healthy",
            campaign_id=CAMPAIGN,
            run_id=None,
            output_dir=tmp,
            limit=1,
            dry_run=False,
        )
        fetch.cmd_fetch(args, s3)
        fetched_runs = os.listdir(os.path.join(tmp, "twin_screw", CAMPAIGN, "healthy"))
        assert len(fetched_runs) == 1  # --limit 1 respected, even though 2 runs exist


if __name__ == "__main__":
    test_list_campaigns_and_faults_and_runs()
    test_dataspec_prefix_matches_seeded_keys()
    test_fetch_downloads_one_run()
    test_fetch_whole_fault_mode_with_limit()
    print("All fetch integration tests passed.")
