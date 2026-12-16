# smartbeam-data-scripts

Foundation repo for SmartBeam's S3 data-access scripts (T-26 fetch, T-27 push,
T-28 query/slice, T-32 fault-seeded curation), built as part of the Data & IP
Protection project (T-26–T-32).

## Why this exists

Today, raw fault-seeded and TestIQ data flows into S3 with no access tiering
and is pulled by hand, one file at a time. This repo gives every data access
path a single, scripted, spec-driven entry point — "addressable by spec, not
by browsing" — so that:

- Nobody hand-copies files out of the S3 stream.
- Every read/write path is auditable and reproducible.
- The eventual S3 lockdown (T-31: VPC-restricted IAM for raw data) can be
  applied *after* these scripts exist, without blocking anyone's workflow,
  because training/fetch programs — not people — will be the only thing
  touching raw data going forward.

## Buckets

| Bucket | Contents | Tier |
|---|---|---|
| `smartbeam-golden-dataset` | OpenModelica simulated data + fault-seeded real rig data (currently mixed) | simulated = open, real = raw/sensitive |
| `sbai-data-lake-prod` | TestIQ real-world site data | raw/sensitive |

Raw/real data (fault-seeded + TestIQ) is the tier T-31 will eventually lock to
VPC-only, programmatic access. Simulated data stays open and locally readable;
writes to it are hardcoded into `scripts/push.py` rather than manual upload.

## Layout

```
smartbeam-data-scripts/
├── config.py                  # bucket names, prefix conventions, env handling
├── requirements.txt            # runtime deps
├── requirements-dev.txt         # + moto, for running tests without real AWS
├── scripts/
│   ├── s3_client.py           # shared boto3 session/client factory + credential check
│   ├── s3_listing.py          # generic S3 "folder" listing helpers (list_subfolders, list_all_keys)
│   ├── spec.py                # DataSpec: pump/campaign/fault/run addressing (simulated data, confirmed layout)
│   ├── fetch.py                # T-26 — DONE: list-campaigns/list-faults/list-runs/fetch
│   ├── push.py                 # T-27 — DONE: upload one run (simulated only, overwrite-protected)
│   ├── query.py                 # T-28 — DONE: build a filtered manifest.csv across runs
│   └── curate_fault_seeding.py  # T-32 — DEFERRED (real fault-seeded data, handled separately)
├── fault-seeding-curated/      # output of T-32, one subfolder per fault (deferred)
└── tests/                      # moto-mocked integration tests, no real AWS needed
```

## Addressing convention

All scripts address **simulated** data by **spec**, not by path-browsing.
This layout is **confirmed** (2026-12-16 inventory, saved to the project as
`s3_simulation_data_inventory.md`):

```
s3://smartbeam-golden-dataset/raw/simulation/
  pump_type=<pump>/            twin_screw | triple_screw | internal_gear | external_gear
    campaign_id=<campaign>/    e.g. external_gear__runlist-v1__rec300s__vsl5x1s-60s__cat1.8.0
      fault_mode=<fault>/      e.g. FLT-0004, or "healthy"
        run_id=<run>/          e.g. SF_FLT-0004_s060_op06
          metadata.json
          timeseries_batch_000.parquet
          features.parquet
          vibration.parquet    (VSL campaigns only)
```

A spec is `pump_type` + `fault_mode` + optional `campaign_id` (defaults to
the known VSL run-list campaign for that pump) + optional `run_id` (a
specific run; omit to address every run under that fault_mode). See
`scripts/spec.py` for the `DataSpec` dataclass.

**Not yet modeled:** real fault-seeded rig data and TestIQ data
(`sbai-data-lake-prod`) — their S3 layout hasn't been inventoried yet. T-32
(fault-seeded curation) and anything touching real data can't be finished
until that exists.

## Running scripts

Run entrypoints directly from inside `scripts/` (not as `-m scripts.xxx` from
the repo root — the path bootstrap in each file is set up for direct
execution):

```bash
cd scripts

# Discover what's there (no hardcoding needed)
python3 fetch.py list-campaigns --pump-type twin_screw
python3 fetch.py list-faults --pump-type twin_screw --campaign-id <campaign>
python3 fetch.py list-runs --pump-type twin_screw --campaign-id <campaign> --fault-mode FLT-0004

# Fetch one run, or every run under a fault mode (--limit caps it; --dry-run previews)
python3 fetch.py fetch --pump-type external_gear --fault-mode FLT-0004 --run-id SF_FLT-0004_s060_op06
python3 fetch.py fetch --pump-type external_gear --fault-mode FLT-0004 --limit 5 --dry-run

# Push a new simulated run (refuses to overwrite unless --overwrite)
python3 push.py --pump-type twin_screw --fault-mode healthy --run-id H_0099 \
    --local-run-dir /path/to/local/run --dry-run

# Build a filtered manifest for training (reads metadata.json per run; no parquet downloads)
python3 query.py --pump-type twin_screw --fault-mode FLT-0004 --min-severity 0.4 --output manifest.csv

# Or print an Athena SQL template for the same filter (table not yet set up — see query.py docstring)
python3 query.py --pump-type twin_screw --fault-mode FLT-0004 --use-athena
```

Every entrypoint that touches S3 checks AWS credentials first
(`s3_client.check_credentials`) and fails with a clear message rather than a
raw boto3 traceback if none are configured.

## Running tests

No real AWS needed — tests run against a mocked S3 (moto) seeded with keys
in the real layout:

```bash
pip install --break-system-packages -r requirements-dev.txt
cd scripts
python3 ../tests/test_spec.py
python3 ../tests/test_fetch.py
python3 ../tests/test_push.py
python3 ../tests/test_query.py
```

All 13 tests pass as of this build. They prove the listing/fetch/push/query
*logic* is correct against the documented layout — they do not prove the
documented layout is still accurate; re-run `fetch.py list-campaigns` etc.
against the real bucket periodically to catch drift.

## Credentials

These scripts use boto3's standard credential chain (env vars, `~/.aws/credentials`,
or an instance/task role when run inside AWS). No credentials are stored in
this repo. Set via environment variables, e.g.:

```
export AWS_PROFILE=smartbeam
export AWS_DEFAULT_REGION=ap-south-1   # confirm actual region
```

## Status

This repo was built and reviewed locally. Logic for fetch/push/query is
verified with moto-mocked S3 tests (13/13 passing) against the real,
confirmed layout — but **not yet run against the live bucket**, since no AWS
credentials were available in the build environment. Before trusting it on
real data: run `fetch.py list-campaigns` / `list-faults` / `list-runs`
against the real bucket first and confirm they match what you see in the S3
console, then try a small `fetch.py fetch --limit 1 --dry-run`.

The real fault-seeded/TestIQ data layout is still unconfirmed and out of
scope for now (handled separately) — `curate_fault_seeding.py` stays a stub
until that inventory exists.

Build order (from the project's T-26–T-32 plan):
1. **T-29 — this repo** (done)
2. **T-26 — fetch script** (done, simulated data)
3. **T-27 — push script** (done, simulated data)
4. **T-28 — query/slice script** (done, simulated data)
5. T-32 — fault-seeded curation (deferred — real data)
6. T-30 — dataset register
7. T-31 — S3 lockdown policy (deliberately last)
