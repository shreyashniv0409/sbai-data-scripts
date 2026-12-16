"""
DataSpec: the single way every script in this repo addresses simulated data.

Goal (from the project plan): "Everything addressable by spec, not by
browsing." Nobody should ever need to click through the S3 console to find
a file — fetch/query take a DataSpec and resolve it to S3 key(s) themselves.

CONFIRMED layout (as of 2026-12-16, from the "SmartBeam pump simulation data
on S3: inventory and layout" doc) — this covers SIMULATED data only, under
`raw/simulation/` in `smartbeam-golden-dataset`:

    raw/simulation/
      pump_type=<pump>/
        campaign_id=<campaign name>/
          fault_mode=<FLT-xxxx | healthy>/
            run_id=<run id>/
              metadata.json
              timeseries_batch_000.parquet
              features.parquet
              vibration.parquet   (VSL campaigns only)

STILL UNKNOWN: the layout of real fault-seeded rig data and TestIQ site data
(`sbai-data-lake-prod`). `source="real"` is deliberately NOT modeled below —
build that in once that inventory exists, rather than guessing.
"""

import os
import sys
from dataclasses import dataclass
from typing import Optional

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
for _p in (_THIS_DIR, os.path.join(_THIS_DIR, "..")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import config

SIMULATION_ROOT = "raw/simulation/"

# Confirmed pump folder names (there is also an empty pump_type=three_screw/
# folder on S3 — ignore it, per the inventory doc).
VALID_PUMP_TYPES = ("twin_screw", "triple_screw", "internal_gear", "external_gear")

HEALTHY = "healthy"  # fault_mode value for healthy runs (not "none")

# Known campaign ids per pump, from the 2026-12-16 inventory. This list will
# go stale as new campaigns land — treat it as a helpful default, not a
# hard whitelist; query.py / fetch.py should still accept an arbitrary
# campaign_id and let S3 be the source of truth.
KNOWN_VSL_CAMPAIGNS = {
    "twin_screw": "twin_screw__runlist-v1__rec300s__vsl5x1s-60s__cat1.8.0",
    "triple_screw": "triple_screw__runlist-v1__rec300s__vsl5x1s-60s__cat1.8.0",
    "internal_gear": "internal_gear__runlist-v1__rec300s__vsl5x1s-60s__cat1.8.0",
    "external_gear": "external_gear__runlist-v1__rec300s__vsl5x1s-60s__cat1.8.0",
}


@dataclass(frozen=True)
class DataSpec:
    """
    Addresses simulated data in smartbeam-golden-dataset.

    - pump_type: one of VALID_PUMP_TYPES
    - fault_mode: a fault id like "FLT-0004", or HEALTHY ("healthy")
    - campaign_id: which simulation batch; defaults to the known VSL
      run-list campaign for this pump if not given
    - run_id: optional — a specific run (e.g. "SF_FLT-0004_s060_op06").
      Leave as None to address every run under this fault_mode.
    """

    pump_type: str
    fault_mode: str = HEALTHY
    campaign_id: Optional[str] = None
    run_id: Optional[str] = None

    def __post_init__(self):
        if self.pump_type not in VALID_PUMP_TYPES:
            raise ValueError(
                f"pump_type must be one of {VALID_PUMP_TYPES}, got {self.pump_type!r}"
            )
        if not self.fault_mode:
            raise ValueError(
                f"fault_mode is required (use {HEALTHY!r} for healthy runs)"
            )
        if self.campaign_id is None and self.pump_type not in KNOWN_VSL_CAMPAIGNS:
            raise ValueError(
                f"no default campaign_id known for {self.pump_type!r}; pass one explicitly"
            )

    @property
    def resolved_campaign_id(self) -> str:
        return self.campaign_id or KNOWN_VSL_CAMPAIGNS[self.pump_type]

    @property
    def prefix(self) -> str:
        """The S3 prefix this spec resolves to (a 'directory', not a single key)."""
        parts = [
            SIMULATION_ROOT,
            f"pump_type={self.pump_type}/",
            f"campaign_id={self.resolved_campaign_id}/",
            f"fault_mode={self.fault_mode}/",
        ]
        if self.run_id:
            parts.append(f"run_id={self.run_id}/")
        return "".join(parts)

    def bucket(self) -> str:
        return config.GOLDEN_DATASET_BUCKET.name

    def __str__(self) -> str:
        return (
            f"DataSpec(pump_type={self.pump_type}, campaign_id={self.resolved_campaign_id}, "
            f"fault_mode={self.fault_mode}, run_id={self.run_id})"
        )


def parse_spec_args(
    pump_type: str,
    fault_mode: Optional[str],
    campaign_id: Optional[str] = None,
    run_id: Optional[str] = None,
) -> DataSpec:
    """Helper for CLI entrypoints to build a DataSpec from argparse strings."""
    return DataSpec(
        pump_type=pump_type,
        fault_mode=fault_mode or HEALTHY,
        campaign_id=campaign_id,
        run_id=run_id,
    )
