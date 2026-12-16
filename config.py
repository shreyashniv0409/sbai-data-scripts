"""
Central configuration for all S3 data-access scripts.

Nothing sensitive lives here. Bucket names are not secret; credentials are
never read from this file — they come from the standard boto3 credential
chain (env vars / ~/.aws/credentials / instance role).

Bucket names and the simulated-data layout are now CONFIRMED (2026-12-16
inventory doc, saved to the project as s3_simulation_data_inventory.md).
The layout of real fault-seeded rig data and TestIQ data in these same
buckets is still UNCONFIRMED — get that inventory before relying on any
"real" data path.
"""

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class BucketConfig:
    name: str
    description: str


# --- Buckets -----------------------------------------------------------

GOLDEN_DATASET_BUCKET = BucketConfig(
    name=os.environ.get("SB_GOLDEN_DATASET_BUCKET", "smartbeam-golden-dataset"),
    description=(
        "region ap-south-1. Confirmed: simulated FMU/OpenModelica data lives "
        "under raw/simulation/ (see scripts/spec.py for the full layout). "
        "Fault-seeded REAL rig data is also said to live in this bucket, "
        "mixed in, but its path/prefix is not yet confirmed."
    ),
)

DATA_LAKE_BUCKET = BucketConfig(
    name=os.environ.get("SB_DATA_LAKE_BUCKET", "sbai-data-lake-prod"),
    description="TestIQ real-world site data. Layout not yet confirmed.",
)

ALL_BUCKETS = [GOLDEN_DATASET_BUCKET, DATA_LAKE_BUCKET]

# --- Source tiers --------------------------------------------------------
# "real" data is the sensitive tier T-31 will eventually lock to VPC-only
# access. "simulated" stays open / locally readable. spec.py currently only
# models "simulated" (confirmed layout); "real" is intentionally left
# unmodeled until its S3 layout is known.

SOURCE_SIMULATED = "simulated"
SOURCE_REAL = "real"
VALID_SOURCES = (SOURCE_SIMULATED, SOURCE_REAL)

# --- Local output roots --------------------------------------------------

FETCH_OUTPUT_DIR = os.environ.get("SB_FETCH_OUTPUT_DIR", "./data/fetched")
CURATED_OUTPUT_DIR = os.environ.get(
    "SB_CURATED_OUTPUT_DIR", "./fault-seeding-curated"
)

# --- AWS session ---------------------------------------------------------

AWS_PROFILE = os.environ.get("AWS_PROFILE")  # None -> default credential chain
AWS_REGION = os.environ.get("AWS_DEFAULT_REGION", "ap-south-1")  # confirm actual region
