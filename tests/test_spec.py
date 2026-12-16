"""
Smoke tests for the foundation scaffold (T-29). No AWS calls — these only
check that DataSpec addressing (confirmed simulated-data layout) and config
wiring behave as documented.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))

from spec import DataSpec, HEALTHY  # noqa: E402
import config  # noqa: E402


def test_default_fault_mode_is_healthy():
    spec = DataSpec(pump_type="twin_screw")
    assert spec.fault_mode == HEALTHY


def test_default_campaign_resolves():
    spec = DataSpec(pump_type="twin_screw")
    assert "runlist-v1" in spec.resolved_campaign_id


def test_prefix_format():
    spec = DataSpec(
        pump_type="external_gear",
        fault_mode="FLT-0004",
        campaign_id="external_gear__runlist-v1__rec300s__vsl5x1s-60s__cat1.8.0",
        run_id="SF_FLT-0004_s060_op06",
    )
    assert spec.prefix == (
        "raw/simulation/"
        "pump_type=external_gear/"
        "campaign_id=external_gear__runlist-v1__rec300s__vsl5x1s-60s__cat1.8.0/"
        "fault_mode=FLT-0004/"
        "run_id=SF_FLT-0004_s060_op06/"
    )


def test_invalid_pump_type_rejected():
    try:
        DataSpec(pump_type="bogus_pump")
        assert False, "expected ValueError"
    except ValueError:
        pass


def test_bucket_resolves_to_golden_dataset():
    spec = DataSpec(pump_type="twin_screw")
    assert spec.bucket() == config.GOLDEN_DATASET_BUCKET.name


if __name__ == "__main__":
    test_default_fault_mode_is_healthy()
    test_default_campaign_resolves()
    test_prefix_format()
    test_invalid_pump_type_rejected()
    test_bucket_resolves_to_golden_dataset()
    print("All smoke tests passed.")
