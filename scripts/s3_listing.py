"""
Generic S3 "folder" listing helpers, shared by fetch.py and query.py.

S3 has no real folders, but this bucket's keys use a `key=value/` prefix
convention (pump_type=.../campaign_id=.../fault_mode=.../run_id=.../), so
listing with Delimiter="/" gives us folder-like browsing for free — used
for discovery (e.g. "what campaigns exist for this pump?") without needing
to hardcode every campaign name.
"""

from typing import List


def list_subfolders(s3_client, bucket: str, prefix: str) -> List[str]:
    """
    Return the immediate subfolder names directly under `prefix`
    (e.g. for prefix="raw/simulation/pump_type=twin_screw/" this returns
    campaign_id=... folder names, stripped of the trailing slash).
    """
    subfolders = []
    paginator = s3_client.get_paginator("list_objects_v2")
    for page in paginator.paginate(Bucket=bucket, Prefix=prefix, Delimiter="/"):
        for cp in page.get("CommonPrefixes", []):
            full = cp["Prefix"]
            name = full[len(prefix):].rstrip("/")
            if name:
                subfolders.append(name)
    return subfolders


def list_all_keys(s3_client, bucket: str, prefix: str):
    """Yield every key (and its size) under `prefix`, no delimiter — a flat walk."""
    paginator = s3_client.get_paginator("list_objects_v2")
    for page in paginator.paginate(Bucket=bucket, Prefix=prefix):
        for obj in page.get("Contents", []):
            yield obj["Key"], obj["Size"]
