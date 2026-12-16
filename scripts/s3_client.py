"""
Shared boto3 session/client factory.

Every script in this repo should get its S3 client from here, rather than
calling boto3.client("s3") directly, so that:
  - credential/profile/region handling is in one place
  - it's trivial to later swap in a VPC-endpoint-only or role-assumed
    client once T-31 (S3 lockdown) lands, without touching fetch/push/query.
"""

import logging
import os
import sys

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
for _p in (_THIS_DIR, os.path.join(_THIS_DIR, "..")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import boto3
from botocore.config import Config as BotoConfig

import config

logger = logging.getLogger("smartbeam_data_scripts")


def setup_logging(level=logging.INFO):
    if logger.handlers:
        return logger
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(
        logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    )
    logger.addHandler(handler)
    logger.setLevel(level)
    return logger


def get_session() -> boto3.Session:
    kwargs = {"region_name": config.AWS_REGION}
    if config.AWS_PROFILE:
        kwargs["profile_name"] = config.AWS_PROFILE
    return boto3.Session(**kwargs)


def get_s3_client():
    session = get_session()
    return session.client(
        "s3",
        config=BotoConfig(retries={"max_attempts": 5, "mode": "standard"}),
    )


def get_s3_resource():
    session = get_session()
    return session.resource("s3")


def check_credentials() -> bool:
    """
    Cheap sanity check: can we reach STS with whatever credentials are
    configured? Scripts should call this up front and fail with a clear
    message rather than a deep boto3 traceback.
    """
    try:
        session = get_session()
        sts = session.client("sts")
        identity = sts.get_caller_identity()
        logger.info(
            "AWS identity OK: account=%s arn=%s",
            identity.get("Account"),
            identity.get("Arn"),
        )
        return True
    except Exception as exc:  # noqa: BLE001 - we want to catch and report any failure
        logger.error("Could not verify AWS credentials: %s", exc)
        return False
