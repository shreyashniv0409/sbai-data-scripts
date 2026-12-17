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
| `sbai-datalake-prod` | TestIQ real-world site data | raw/sensitive |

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
│   ├── dataset_register.py      # T-30 — DONE: living Excel register of what exists / trained / pending
│   ├── fault_seed_mapping.json   # local-folder -> fault_mode/session_label mapping (triple_screw curation)
│   ├── upload_fault_seeded.py    # T-32 — DONE: upload curated real fault-seeded CSVs to S3
│   ├── audit_bucket_access.py    # T-31 prep — who/what can reach each bucket (policy/ACL/public-block + optional IAM scan)
│   └── curate_fault_seeding.py  # superseded by upload_fault_seeded.py — kept as the original stub, unused
├── fault-seeding-curated/      # unused — curation now goes straight to S3, not a local staging folder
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

**Real fault-seeded data (triple_screw rig)** lives under a different
prefix in the same bucket, and its layout is *not* uniform — see the
"Curated fault-seeded data" section below. **TestIQ data**
(`sbai-datalake-prod`) is still completely uninventoried.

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

# Build/refresh the dataset register (one row per pump+campaign+fault_mode, run counts, vibration flag)
python3 dataset_register.py --output dataset_register.xlsx
# Re-run later, carrying forward anything you've hand-typed into status/notes:
python3 dataset_register.py --output dataset_register.xlsx --existing dataset_register.xlsx
```

**On `dataset_register.py`'s `status` column:** S3 has no concept of "trained" — that
column is yours to maintain by hand in the spreadsheet (pending / trained /
in_progress, or whatever labels you want). Re-running the script never
overwrites what you've typed there for rows that still exist; it only adds
`pending` for genuinely new pump/campaign/fault_mode combinations that
showed up on S3 since your last run.

Every entrypoint that touches S3 checks AWS credentials first
(`s3_client.check_credentials`) and fails with a clear message rather than a
raw boto3 traceback if none are configured.

## Curated fault-seeded data (real, triple_screw)

Real fault-seeded rig data is **not** uniform the way simulated data is —
some fault folders are flat CSVs (one per operating condition), one has
`severity_*/` subfolders, one is a single continuous transition run. Rather
than forcing one shape onto all of it, `upload_fault_seeded.py` renames only
the top two levels into the standard convention and mirrors everything else
(subfolders, filenames) exactly as it exists locally:

```
s3://smartbeam-golden-dataset/curated/seeded_fault/
  pump_type=triple_screw/
    fault_mode=<fault>/
      <session_label>/
        <...exact local subtree...>
        metadata.json   <- written by the script: pump_type, fault_mode,
                           session_label, source_local_folder, uploaded_at,
                           file list. operating_points/duration_s left null
                           for manual fill-in.
```

The local-folder → `fault_mode`/session_label mapping lives in
`scripts/fault_seed_mapping.json` (edit/extend it for new folders as they
show up). Usage:

```bash
cd scripts

# Preview everything first — writes nothing
python3 upload_fault_seeded.py --local-root ~/smartbeam_data/demo-data --dry-run

# Test with the smallest folder before trusting it with everything
python3 upload_fault_seeded.py --local-root ~/smartbeam_data/demo-data \
    --only 02_baseline_30sep_healthy_other_day --execute

# Everything, once the first one looks right in the S3 console
python3 upload_fault_seeded.py --local-root ~/smartbeam_data/demo-data --execute
```

Refuses to overwrite an existing session folder on S3 unless `--overwrite`
is passed. `--dry-run` (the default — `--execute` opts into real uploads)
still checks for and warns about pre-existing data at the target prefix.

**Not yet handled:** TestIQ data, and any fault-seeded data for a pump other
than `triple_screw` (the mapping file only has `triple_screw` entries).

## Auditing bucket access (T-31 prep)

`audit_bucket_access.py` is the groundwork for locking S3 down. Two tiers:

- **Tier 1** (bucket-level: policy, public-access-block, ACL grants,
  encryption, versioning) — works under a `PowerUserAccess`-style role,
  since these are S3 reads.
- **Tier 2** (`--scan-iam`: walks every IAM user/role and flags policies
  granting access to the bucket) — needs `iam:List*`/`iam:Get*`, which
  `PowerUserAccess` **explicitly denies by AWS design**. If you get
  `AccessDenied` here, you need an account admin (or a role with IAM read)
  to run this tier — it's not something your current SSO role can do.

```bash
python3 audit_bucket_access.py                    # tier 1, both buckets
python3 audit_bucket_access.py --bucket smartbeam-golden-dataset --scan-iam
```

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
python3 ../tests/test_dataset_register.py
python3 ../tests/test_upload_fault_seeded.py
python3 ../tests/test_audit_bucket_access.py
```

All 22 tests pass as of this build. They prove the listing/fetch/push/query/
register/upload/audit *logic* is correct — they do not prove the documented
layout is still accurate; re-run `fetch.py list-campaigns` etc. against the
real bucket periodically to catch drift. `fetch.py`/`query.py`/`push.py`/
`dataset_register.py` have also been run against the live bucket and
confirmed working (2026-12-16); `upload_fault_seeded.py` and
`audit_bucket_access.py` are moto-tested only so far, not yet run live.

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

TestIQ data layout is still unconfirmed and out of scope for now.

Build order (from the project's T-26–T-32 plan):
1. **T-29 — this repo** (done)
2. **T-26 — fetch script** (done, simulated data; live-tested)
3. **T-27 — push script** (done, simulated data; moto-tested only, not live-tested)
4. **T-28 — query/slice script** (done, simulated data; live-tested)
5. **T-32 — fault-seeded curation** (done: `upload_fault_seeded.py`, triple_screw; moto-tested, not yet run live)
6. **T-30 — dataset register** (done, simulated data; live-tested)
7. **T-31 — S3 lockdown policy** (in progress: `audit_bucket_access.py` built for the access-mapping groundwork; actual lockdown policy not yet written)
