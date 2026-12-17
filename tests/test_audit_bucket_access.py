"""
Tests for audit_bucket_access.py's tier-1 (bucket-level) checks, against a
mocked S3 bucket (moto) in a few different configurations: locked down,
publicly readable via ACL, and with a bucket policy present.
"""

import json
import os
import sys
from io import StringIO
from contextlib import redirect_stdout

import boto3
from moto import mock_aws

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))

import config  # noqa: E402
import audit_bucket_access as audit  # noqa: E402

BUCKET = config.GOLDEN_DATASET_BUCKET.name


def _make_bucket(s3):
    s3.create_bucket(
        Bucket=BUCKET,
        CreateBucketConfiguration={"LocationConstraint": config.AWS_REGION},
    )


@mock_aws
def test_no_bucket_policy_reports_cleanly():
    s3 = boto3.client("s3", region_name=config.AWS_REGION)
    _make_bucket(s3)

    buf = StringIO()
    with redirect_stdout(buf):
        audit.audit_bucket_policy(s3, BUCKET)
    output = buf.getvalue()
    assert "No bucket policy set" in output


@mock_aws
def test_bucket_policy_statements_are_printed():
    s3 = boto3.client("s3", region_name=config.AWS_REGION)
    _make_bucket(s3)
    policy = {
        "Version": "2012-10-17",
        "Statement": [{
            "Effect": "Allow",
            "Principal": {"AWS": "arn:aws:iam::885662727143:role/TrainingRole"},
            "Action": ["s3:GetObject"],
            "Resource": f"arn:aws:s3:::{BUCKET}/*",
        }],
    }
    s3.put_bucket_policy(Bucket=BUCKET, Policy=json.dumps(policy))

    buf = StringIO()
    with redirect_stdout(buf):
        audit.audit_bucket_policy(s3, BUCKET)
    output = buf.getvalue()
    assert "TrainingRole" in output
    assert "s3:GetObject" in output


@mock_aws
def test_public_access_block_flags_unblocked_settings():
    s3 = boto3.client("s3", region_name=config.AWS_REGION)
    _make_bucket(s3)
    s3.put_public_access_block(
        Bucket=BUCKET,
        PublicAccessBlockConfiguration={
            "BlockPublicAcls": True,
            "IgnorePublicAcls": True,
            "BlockPublicPolicy": False,  # intentionally left open
            "RestrictPublicBuckets": True,
        },
    )

    buf = StringIO()
    with redirect_stdout(buf):
        audit.audit_public_access_block(s3, BUCKET)
    output = buf.getvalue()
    assert "NOT BLOCKED" in output
    assert "WARNING: not all public-access-block settings are enabled" in output


@mock_aws
def test_public_access_block_all_enabled_no_warning():
    s3 = boto3.client("s3", region_name=config.AWS_REGION)
    _make_bucket(s3)
    s3.put_public_access_block(
        Bucket=BUCKET,
        PublicAccessBlockConfiguration={
            "BlockPublicAcls": True,
            "IgnorePublicAcls": True,
            "BlockPublicPolicy": True,
            "RestrictPublicBuckets": True,
        },
    )

    buf = StringIO()
    with redirect_stdout(buf):
        audit.audit_public_access_block(s3, BUCKET)
    output = buf.getvalue()
    assert "NOT BLOCKED" not in output
    assert "WARNING" not in output


@mock_aws
def test_acl_flags_public_grant():
    s3 = boto3.client("s3", region_name=config.AWS_REGION)
    _make_bucket(s3)
    s3.put_bucket_acl(Bucket=BUCKET, ACL="public-read")

    buf = StringIO()
    with redirect_stdout(buf):
        audit.audit_bucket_acl(s3, BUCKET)
    output = buf.getvalue()
    assert "PUBLIC" in output


@mock_aws
def test_policy_touches_bucket_matches_exact_and_wildcard():
    exact_doc = {
        "Statement": [{
            "Effect": "Allow",
            "Resource": f"arn:aws:s3:::{BUCKET}/*",
        }]
    }
    wildcard_doc = {
        "Statement": [{
            "Effect": "Allow",
            "Resource": "*",
        }]
    }
    deny_doc = {
        "Statement": [{
            "Effect": "Deny",
            "Resource": f"arn:aws:s3:::{BUCKET}/*",
        }]
    }
    unrelated_doc = {
        "Statement": [{
            "Effect": "Allow",
            "Resource": "arn:aws:s3:::some-other-bucket/*",
        }]
    }
    assert len(audit._policy_touches_bucket(exact_doc, BUCKET)) == 1
    assert len(audit._policy_touches_bucket(wildcard_doc, BUCKET)) == 1
    assert len(audit._policy_touches_bucket(deny_doc, BUCKET)) == 0  # Deny shouldn't count as "grants access"
    assert len(audit._policy_touches_bucket(unrelated_doc, BUCKET)) == 0


if __name__ == "__main__":
    test_no_bucket_policy_reports_cleanly()
    test_bucket_policy_statements_are_printed()
    test_public_access_block_flags_unblocked_settings()
    test_public_access_block_all_enabled_no_warning()
    test_acl_flags_public_grant()
    test_policy_touches_bucket_matches_exact_and_wildcard()
    print("All audit_bucket_access tests passed.")
