"""
Integration-style test for upload_fault_seeded.py against a MOCKED S3
bucket (moto), using a local folder structure that mirrors the real,
irregular fault-seeded data: flat CSVs, a severity_*/ subfolder level,
and a single-file "continuous run" folder.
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
from s3_listing import list_all_keys  # noqa: E402
import upload_fault_seeded as ufs  # noqa: E402

BUCKET = config.GOLDEN_DATASET_BUCKET.name

TEST_MAPPING = [
    {
        "local_folder": "02_baseline_30sep_healthy_other_day",
        "pump_type": "triple_screw",
        "fault_mode": "healthy",
        "session_label": "2026-09-30_other_day",
        "note": "healthy baseline, different day",
    },
    {
        "local_folder": "03_fault_coupling_offset_17nov",
        "pump_type": "triple_screw",
        "fault_mode": "coupling_offset",
        "session_label": "2026-11-17",
        "note": "has severity_* subfolders",
    },
    {
        "local_folder": "04_fault_cavitation_low_suction_05oct",
        "pump_type": "triple_screw",
        "fault_mode": "cavitation_low_suction",
        "session_label": "2026-10-05",
        "note": "single continuous transition run",
    },
]


def _make_local_tree(root):
    # Flat folder: 2 CSVs
    flat = os.path.join(root, "02_baseline_30sep_healthy_other_day")
    os.makedirs(flat, exist_ok=True)
    for name in ("30sep_healthy_2990rpm_10.5bar.csv", "30sep_healthy_2990rpm_25.5bar.csv"):
        with open(os.path.join(flat, name), "w") as f:
            f.write("time_s,pressure\n0,10\n1,11\n")

    # Severity-nested folder
    nested = os.path.join(root, "03_fault_coupling_offset_17nov")
    for sev in ("severity_0.375mm", "severity_0.55mm"):
        sev_dir = os.path.join(nested, sev)
        os.makedirs(sev_dir, exist_ok=True)
        with open(os.path.join(sev_dir, f"run_{sev}.csv"), "w") as f:
            f.write("time_s,vibration\n0,0.1\n1,0.2\n")
    # OS junk file that should be ignored
    with open(os.path.join(nested, ".DS_Store"), "w") as f:
        f.write("junk")

    # Single-file continuous-run folder
    single = os.path.join(root, "04_fault_cavitation_low_suction_05oct")
    os.makedirs(single, exist_ok=True)
    with open(os.path.join(single, "cavitation_full_run_2942rpm_healthy_to_recovered.csv"), "w") as f:
        f.write("time_s,suction_pressure\n0,0.5\n1,0.3\n")


def _make_bucket(s3):
    s3.create_bucket(
        Bucket=BUCKET,
        CreateBucketConfiguration={"LocationConstraint": config.AWS_REGION},
    )


@mock_aws
def test_dry_run_uploads_nothing():
    s3 = boto3.client("s3", region_name=config.AWS_REGION)
    _make_bucket(s3)

    with tempfile.TemporaryDirectory() as root:
        _make_local_tree(root)
        for entry in TEST_MAPPING:
            ufs.process_entry(s3, entry, root, execute=False, overwrite=False)

        # nothing should have been written
        all_keys = list(list_all_keys(s3, BUCKET, ufs.CURATED_ROOT))
        assert all_keys == []


@mock_aws
def test_flat_folder_uploads_correctly():
    s3 = boto3.client("s3", region_name=config.AWS_REGION)
    _make_bucket(s3)

    with tempfile.TemporaryDirectory() as root:
        _make_local_tree(root)
        entry = TEST_MAPPING[0]  # the flat healthy folder
        ufs.process_entry(s3, entry, root, execute=True, overwrite=False)

        prefix = ufs.session_prefix("triple_screw", "healthy", "2026-09-30_other_day")
        keys = sorted(k.rsplit("/", 1)[-1] for k, _ in list_all_keys(s3, BUCKET, prefix))
        assert keys == [
            "30sep_healthy_2990rpm_10.5bar.csv",
            "30sep_healthy_2990rpm_25.5bar.csv",
            "metadata.json",
        ]


@mock_aws
def test_severity_subfolders_mirrored_and_junk_ignored():
    s3 = boto3.client("s3", region_name=config.AWS_REGION)
    _make_bucket(s3)

    with tempfile.TemporaryDirectory() as root:
        _make_local_tree(root)
        entry = TEST_MAPPING[1]  # coupling_offset with severity subfolders
        ufs.process_entry(s3, entry, root, execute=True, overwrite=False)

        prefix = ufs.session_prefix("triple_screw", "coupling_offset", "2026-11-17")
        keys = sorted(k[len(prefix):] for k, _ in list_all_keys(s3, BUCKET, prefix))
        assert keys == [
            "metadata.json",
            "severity_0.375mm/run_severity_0.375mm.csv",
            "severity_0.55mm/run_severity_0.55mm.csv",
        ]
        # .DS_Store must NOT have been uploaded
        assert not any(".DS_Store" in k for k in keys)


@mock_aws
def test_metadata_json_content_is_correct():
    s3 = boto3.client("s3", region_name=config.AWS_REGION)
    _make_bucket(s3)

    with tempfile.TemporaryDirectory() as root:
        _make_local_tree(root)
        entry = TEST_MAPPING[2]  # single-file continuous run
        ufs.process_entry(s3, entry, root, execute=True, overwrite=False)

        prefix = ufs.session_prefix("triple_screw", "cavitation_low_suction", "2026-10-05")
        obj = s3.get_object(Bucket=BUCKET, Key=prefix + "metadata.json")
        metadata = json.loads(obj["Body"].read())

        assert metadata["pump_type"] == "triple_screw"
        assert metadata["fault_mode"] == "cavitation_low_suction"
        assert metadata["source_local_folder"] == "04_fault_cavitation_low_suction_05oct"
        assert metadata["operating_points"] is None
        assert metadata["duration_s"] is None
        assert len(metadata["files"]) == 1
        assert metadata["files"][0]["relative_path"] == "cavitation_full_run_2942rpm_healthy_to_recovered.csv"


@mock_aws
def test_refuses_overwrite_without_flag():
    s3 = boto3.client("s3", region_name=config.AWS_REGION)
    _make_bucket(s3)

    with tempfile.TemporaryDirectory() as root:
        _make_local_tree(root)
        entry = TEST_MAPPING[0]

        ufs.process_entry(s3, entry, root, execute=True, overwrite=False)  # first upload OK
        prefix = ufs.session_prefix("triple_screw", "healthy", "2026-09-30_other_day")
        before = sorted(k for k, _ in list_all_keys(s3, BUCKET, prefix))

        # second call without --overwrite should log an error and do nothing more
        ufs.process_entry(s3, entry, root, execute=True, overwrite=False)
        after = sorted(k for k, _ in list_all_keys(s3, BUCKET, prefix))
        assert before == after  # unchanged, no duplicate/overwrite happened

        # with overwrite=True it should proceed without error
        ufs.process_entry(s3, entry, root, execute=True, overwrite=True)


if __name__ == "__main__":
    test_dry_run_uploads_nothing()
    test_flat_folder_uploads_correctly()
    test_severity_subfolders_mirrored_and_junk_ignored()
    test_metadata_json_content_is_correct()
    test_refuses_overwrite_without_flag()
    print("All upload_fault_seeded integration tests passed.")
