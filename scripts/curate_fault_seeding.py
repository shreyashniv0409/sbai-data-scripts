"""
T-32 — Fault-seeded curation. Build fault-seeding-curated/: one folder per
fault, curated data + metadata file (operating points, duration, pump type).

STUB: scaffolding only, built as part of T-29. Full implementation is T-32.

NOTE: this task is specifically about curating REAL fault-seeded rig data
(per the project doc). The confirmed S3 layout in spec.py covers SIMULATED
data only — the real-data layout is still unknown, so this script can't be
finished until that inventory exists.
"""

import argparse
import json
import os
import sys

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
for _p in (_THIS_DIR, os.path.join(_THIS_DIR, "..")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import config


def write_fault_metadata(
    fault_dir: str,
    pump_type: str,
    fault: str,
    operating_points: list,
    duration_seconds: float,
):
    """
    Write the per-fault metadata.json that replaces "I remember we seeded
    that around 2pm" with a documented, queryable record.
    """
    meta = {
        "pump_type": pump_type,
        "fault": fault,
        "operating_points": operating_points,
        "duration_seconds": duration_seconds,
    }
    os.makedirs(fault_dir, exist_ok=True)
    with open(os.path.join(fault_dir, "metadata.json"), "w") as f:
        json.dump(meta, f, indent=2)


def main():
    parser = argparse.ArgumentParser(
        description="Curate fault-seeded data into fault-seeding-curated/."
    )
    parser.add_argument("--fault", required=True)
    parser.add_argument("--pump-type", required=True)
    parser.add_argument("--output-root", default=config.CURATED_OUTPUT_DIR)
    args = parser.parse_args()
    raise NotImplementedError("T-32: implement the pull-and-curate logic")


if __name__ == "__main__":
    main()
