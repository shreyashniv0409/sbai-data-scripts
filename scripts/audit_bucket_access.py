"""
Audit who/what can reach the S3 buckets — the groundwork for T-31 (S3
lockdown). Two tiers, because they need different permissions:

Tier 1 — bucket-level checks (should work under PowerUserAccess):
  - bucket policy (resource-based: who/what is explicitly allowed/denied)
  - public access block settings (the account/bucket-level kill switch for
    public access, independent of policy/ACL content)
  - bucket ACL grants (legacy access-control mechanism; look for AllUsers /
    AuthenticatedUsers grantees, which mean public)
  - encryption-at-rest and versioning configuration (not access control,
    but standard "is this locked down properly" checks)

Tier 2 — IAM-wide scan (--scan-iam; needs iam:List*/iam:Get*, which
PowerUserAccess explicitly DENIES by design — AWS reserves IAM admin for a
separate role on purpose). Walks every IAM user/role/group, reads their
attached + inline policies, and flags any statement whose Resource touches
this bucket's ARN (or a wildcard). If you get AccessDenied here, you need
someone with IAM read access (or your AWS account admin) to run this tier,
not a PowerUserAccess session.

Examples:
  python3 audit_bucket_access.py                      # tier 1 only
  python3 audit_bucket_access.py --scan-iam            # tier 1 + tier 2
  python3 audit_bucket_access.py --bucket sbai-datalake-prod
"""

import argparse
import json
import os
import sys

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
for _p in (_THIS_DIR, os.path.join(_THIS_DIR, "..")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from botocore.exceptions import ClientError

import config
from s3_client import setup_logging, check_credentials, get_session

logger = setup_logging()


def audit_bucket_policy(s3, bucket):
    print(f"\n--- Bucket policy: {bucket} ---")
    try:
        resp = s3.get_bucket_policy(Bucket=bucket)
        policy = json.loads(resp["Policy"])
        for i, stmt in enumerate(policy.get("Statement", [])):
            print(f"  Statement {i}: Effect={stmt.get('Effect')} "
                  f"Principal={stmt.get('Principal')} Action={stmt.get('Action')} "
                  f"Resource={stmt.get('Resource')}")
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "NoSuchBucketPolicy":
            print("  No bucket policy set (access is governed by IAM policies + ACLs only).")
        else:
            print(f"  Could not read bucket policy: {exc}")


def audit_public_access_block(s3, bucket):
    print(f"\n--- Public access block: {bucket} ---")
    try:
        resp = s3.get_public_access_block(Bucket=bucket)
        cfg = resp["PublicAccessBlockConfiguration"]
        for key, val in cfg.items():
            flag = "OK" if val else "** NOT BLOCKED **"
            print(f"  {key}: {val}  [{flag}]")
        if not all(cfg.values()):
            print("  WARNING: not all public-access-block settings are enabled.")
    except Exception as exc:  # noqa: BLE001
        print(f"  Could not read public access block (may not be configured): {exc}")


def audit_bucket_acl(s3, bucket):
    print(f"\n--- Bucket ACL: {bucket} ---")
    try:
        resp = s3.get_bucket_acl(Bucket=bucket)
        print(f"  Owner: {resp['Owner'].get('DisplayName') or resp['Owner'].get('ID')}")
        for grant in resp.get("Grants", []):
            grantee = grant.get("Grantee", {})
            identifier = grantee.get("URI") or grantee.get("DisplayName") or grantee.get("ID")
            perm = grant.get("Permission")
            flag = ""
            if grantee.get("URI", "").endswith("AllUsers"):
                flag = "  ** PUBLIC — anyone on the internet **"
            elif grantee.get("URI", "").endswith("AuthenticatedUsers"):
                flag = "  ** ANY AWS ACCOUNT, not just yours **"
            print(f"  Grant: {identifier} -> {perm}{flag}")
    except Exception as exc:  # noqa: BLE001
        print(f"  Could not read bucket ACL: {exc}")


def audit_encryption_and_versioning(s3, bucket):
    print(f"\n--- Encryption & versioning: {bucket} ---")
    try:
        resp = s3.get_bucket_encryption(Bucket=bucket)
        rules = resp["ServerSideEncryptionConfiguration"]["Rules"]
        for rule in rules:
            algo = rule.get("ApplyServerSideEncryptionByDefault", {}).get("SSEAlgorithm")
            print(f"  Default encryption: {algo}")
    except Exception as exc:  # noqa: BLE001
        print(f"  No default encryption configured, or could not read it: {exc}")

    try:
        resp = s3.get_bucket_versioning(Bucket=bucket)
        status = resp.get("Status", "Disabled")
        print(f"  Versioning: {status}")
    except Exception as exc:  # noqa: BLE001
        print(f"  Could not read versioning config: {exc}")


# --- Tier 2: IAM-wide scan ------------------------------------------------

def _policy_touches_bucket(doc, bucket_name):
    """Return list of matching statements in a policy document for this bucket."""
    matches = []
    statements = doc.get("Statement", [])
    if isinstance(statements, dict):
        statements = [statements]
    for stmt in statements:
        if stmt.get("Effect") != "Allow":
            continue
        resources = stmt.get("Resource", [])
        if isinstance(resources, str):
            resources = [resources]
        for res in resources:
            if res == "*" or bucket_name in res or res.startswith("arn:aws:s3:::*"):
                matches.append(stmt)
                break
    return matches


def scan_iam_for_bucket_access(bucket_name):
    print(f"\n--- IAM-wide scan for access to {bucket_name} (tier 2) ---")
    session = get_session()
    iam = session.client("iam")

    try:
        paginator = iam.get_paginator("list_users")
        principals = []
        for page in paginator.paginate():
            for user in page["Users"]:
                principals.append(("user", user["UserName"]))
        paginator = iam.get_paginator("list_roles")
        for page in paginator.paginate():
            for role in page["Roles"]:
                principals.append(("role", role["RoleName"]))
    except Exception as exc:  # noqa: BLE001
        print(f"  Could not list IAM principals — you likely lack iam:List* permissions "
              f"under your current role. Ask your AWS account admin to run this tier, "
              f"or grant your role read-only IAM access temporarily.\n  Error: {exc}")
        return

    any_found = False
    for kind, name in principals:
        try:
            if kind == "user":
                attached = iam.list_attached_user_policies(UserName=name)["AttachedPolicies"]
                inline_names = iam.list_user_policies(UserName=name)["PolicyNames"]
                inline_get = lambda pname: iam.get_user_policy(UserName=name, PolicyName=pname)["PolicyDocument"]
            else:
                attached = iam.list_attached_role_policies(RoleName=name)["AttachedPolicies"]
                inline_names = iam.list_role_policies(RoleName=name)["PolicyNames"]
                inline_get = lambda pname: iam.get_role_policy(RoleName=name, PolicyName=pname)["PolicyDocument"]

            for pol in attached:
                version = iam.get_policy(PolicyArn=pol["PolicyArn"])["Policy"]["DefaultVersionId"]
                doc = iam.get_policy_version(PolicyArn=pol["PolicyArn"], VersionId=version)["PolicyVersion"]["Document"]
                matches = _policy_touches_bucket(doc, bucket_name)
                if matches:
                    any_found = True
                    print(f"  {kind} {name}: managed policy {pol['PolicyName']} grants access "
                          f"({len(matches)} matching statement(s))")

            for pname in inline_names:
                doc = inline_get(pname)
                matches = _policy_touches_bucket(doc, bucket_name)
                if matches:
                    any_found = True
                    print(f"  {kind} {name}: inline policy {pname} grants access "
                          f"({len(matches)} matching statement(s))")
        except Exception as exc:  # noqa: BLE001
            print(f"  Could not inspect {kind} {name}: {exc}")

    if not any_found:
        print("  No IAM user/role policies found granting access to this bucket "
              "(besides any found via bucket policy in tier 1).")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--bucket", default=None, help="default: audit both configured buckets")
    parser.add_argument("--scan-iam", action="store_true", help="also run the IAM-wide scan (tier 2)")
    args = parser.parse_args()

    if not check_credentials():
        raise SystemExit(1)

    session = get_session()
    s3 = session.client("s3")

    buckets = [args.bucket] if args.bucket else [b.name for b in config.ALL_BUCKETS]

    for bucket in buckets:
        print(f"\n{'=' * 70}\nBUCKET: {bucket}\n{'=' * 70}")
        audit_bucket_policy(s3, bucket)
        audit_public_access_block(s3, bucket)
        audit_bucket_acl(s3, bucket)
        audit_encryption_and_versioning(s3, bucket)
        if args.scan_iam:
            scan_iam_for_bucket_access(bucket)
        else:
            print("\n(Pass --scan-iam to also check which IAM users/roles have policies "
                  "granting access to this bucket — needs iam:List*/iam:Get* permissions.)")


if __name__ == "__main__":
    main()
