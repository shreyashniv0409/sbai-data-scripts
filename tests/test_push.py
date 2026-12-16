"""
Integration-style test for push.py against a MOCKED S3 bucket (moto).
"""

import json
import os
import sys
import tempfile

import boto3
from moto import mock_aws

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))

import config  # noqa: E402
from spec import DataSpec  # noqa: E402
from s3_listing import list_all_keys  # noqa: E402
import push  # noqa: E402

BUCKET = config.GOLDEN_DATASET_BUCKET.name
CAMPAIGN = "twin_screw__runlist-v1__rec300s__vsl5x1s-60s__cat1.8.0"


def _make_bucket(s3):
    s3.create_bucket(
        Bucket=BUCKET,
        CreateBucketConfiguration={"LocationConstraint": config.AWS_REGION},
    )


def _make_local_run(tmp, with_vibration=True):
    run_dir = os.path.join(tmp, "local_run")
    os.makedirs(run_dir, exist_ok=True)
    with open(os.path.join(run_dir, "metadata.json"), "w") as f:
        json.dump({"run_id": "H_0099"}, f)
    with open(os.path.join(run_dir, "timeseries_batch_000.parquet"), "wb") as f:
        f.write(b"t" * 1000)
    with open(os.path.join(run_dir, "features.parquet"), "wb") as f:
        f.write(b"f" * 500)
    if with_vibration:
        with open(os.path.join(run_dir, "vibration.parquet"), "wb") as f:
            f.write(b"v" * 2000)
    return run_dir


@mock_aws
def test_push_uploads_all_present_files():
    s3 = boto3.client("s3", region_name=config.AWS_REGION)
    _make_bucket(s3)

    with tempfile.TemporaryDirectory() as tmp:
        run_dir = _make_local_run(tmp, with_vibration=True)
        spec = DataSpec(pump_type="twin_screw", fault_mode="healthy", campaign_id=CAMPAIGN, run_id="H_0099")

        uploaded = push.push_simulated_run(s3, spec, run_dir)
        assert len(uploaded) == 4

        keys = sorted(k.rsplit("/", 1)[-1] for k, _ in list_all_keys(s3, BUCKET, spec.prefix))
        assert keys == ["features.parquet", "metadata.json", "timeseries_batch_000.parquet", "vibration.parquet"]


@mock_aws
def test_push_skips_vibration_when_absent():
    s3 = boto3.client("s3", region_name=config.AWS_REGION)
    _make_bucket(s3)

    with tempfile.TemporaryDirectory() as tmp:
        run_dir = _make_local_run(tmp, with_vibration=False)
        spec = DataSpec(pump_type="twin_screw", fault_mode="healthy", campaign_id=CAMPAIGN, run_id="H_0098")

        uploaded = push.push_simulated_run(s3, spec, run_dir)
        assert len(uploaded) == 3
        keys = sorted(k.rsplit("/", 1)[-1] for k, _ in list_all_keys(s3, BUCKET, spec.prefix))
        assert "vibration.parquet" not in keys


@mock_aws
def test_push_refuses_missing_required_file():
    s3 = boto3.client("s3", region_name=config.AWS_REGION)
    _make_bucket(s3)

    with tempfile.TemporaryDirectory() as tmp:
        run_dir = os.path.join(tmp, "incomplete_run")
        os.makedirs(run_dir)
        with open(os.path.join(run_dir, "metadata.json"), "w") as f:
            f.write("{}")
        # missing timeseries_batch_000.parquet and features.parquet

        spec = DataSpec(pump_type="twin_screw", fault_mode="healthy", campaign_id=CAMPAIGN, run_id="H_0097")
        try:
            push.push_simulated_run(s3, spec, run_dir)
            assert False, "expected FileNotFoundError"
        except FileNotFoundError:
            pass


@mock_aws
def test_push_refuses_overwrite_without_flag():
    s3 = boto3.client("s3", region_name=config.AWS_REGION)
    _make_bucket(s3)

    with tempfile.TemporaryDirectory() as tmp:
        run_dir = _make_local_run(tmp)
        spec = DataSpec(pump_type="twin_screw", fault_mode="healthy", campaign_id=CAMPAIGN, run_id="H_0096")

        push.push_simulated_run(s3, spec, run_dir)  # first upload OK
        try:
            push.push_simulated_run(s3, spec, run_dir)  # second upload without --overwrite
            assert False, "expected FileExistsError"
        except FileExistsError:
            pass

        # with overwrite=True it should succeed
        uploaded = push.push_simulated_run(s3, spec, run_dir, overwrite=True)
        assert len(uploaded) == 4


if __name__ == "__main__":
    test_push_uploads_all_present_files()
    test_push_skips_vibration_when_absent()
    test_push_refuses_missing_required_file()
    test_push_refuses_overwrite_without_flag()
    print("All push integration tests passed.")
