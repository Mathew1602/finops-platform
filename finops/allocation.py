"""Module 11: cost allocation and resource tagging.

Two halves:
  1. Resource tags (floci_api): create sample EC2 instances and S3 buckets in
     Floci with the brief's tag structure, then read the tags back and check
     compliance. Some resources are deliberately created with missing tags.
     Floci finding: the Resource Groups Tagging API (get_resources) returns no
     resources even when they are tagged, so tags are read per service
     (ec2.describe_instances, s3.get_bucket_tagging).
  2. Cost allocation (simulated): group the synthetic billing records by their
     tag columns. Rows whose tags are missing carry the value "(untagged)".

Required tags (brief): Department, Project, Environment, Owner, CostCenter.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from finops import billing as B
from finops.aws_client import get_client

REQUIRED_TAGS = ["Department", "Project", "Environment", "Owner", "CostCenter"]
# AWS tag key -> column name in the billing dataset
TAG_TO_COLUMN = dict(zip(REQUIRED_TAGS, B.TAG_COLUMNS))
COLUMN_TO_TAG = {v: k for k, v in TAG_TO_COLUMN.items()}
UNTAGGED = B.UNTAGGED
MARKER_TAG = "finops-sample"      # identifies resources this module created


def _tags(dept, project, env, owner, cc) -> dict[str, str]:
    values = dict(zip(REQUIRED_TAGS, [dept, project, env, owner, cc]))
    return {k: v for k, v in values.items() if v}      # None = tag deliberately missing


# Sample resources, matching the departments and the tag gaps in the billing data.
SAMPLE_RESOURCES = [
    # type, name, instance type (EC2 only), tags
    ("ec2", "dev-build-01", "m5.2xlarge", _tags("Development", "DevPlatform", "Development", "DevTeam", "CC1001")),
    ("ec2", "ecom-web-01", "m5.large", _tags("E-commerce", "ECommerce", "Production", "ECommerceTeam", "CC1002")),
    ("ec2", "ecom-worker-01", "c5.xlarge", _tags("E-commerce", "ECommerce", "Production", "ECommerceTeam", "CC1002")),
    ("ec2", "analytics-etl-01", "m5.2xlarge", _tags("Analytics", "DataLake", "Production", "DataTeam", "CC1003")),
    ("ec2", "analytics-dev-01", "t3.xlarge", {}),                                      # no tags at all
    ("ec2", "analytics-dev-02", "t3.large", {}),                                       # no tags at all
    ("ec2", "ecom-staging-01", "m5.large", _tags("E-commerce", "ECommerce", None, None, "CC1002")),
    ("s3", "finops-dev-artifacts", None, _tags("Development", "DevPlatform", "Development", None, None)),
    ("s3", "finops-product-media", None, _tags("E-commerce", "ECommerce", "Production", "ECommerceTeam", "CC1002")),
    ("s3", "finops-datalake-raw", None, _tags("Analytics", "DataLake", "Production", "DataTeam", "CC1003")),
    ("s3", "finops-support-attachments", None, _tags("Customer Services", "SupportDesk", "Production",
                                                     "SupportTeam", "CC1004")),
    ("s3", "finops-backup-vault-copy", None, _tags("IT Operations", "Operations", "Production", "ITTeam", None)),
    ("s3", "finops-tmp-exports", None, {}),                                           # no tags at all
]


# ------------------------------------------------------------------ Floci resources

def create_sample_resources(region: str = "us-east-1") -> dict[str, int]:
    """Create the sample resources in Floci if they are not there yet (safe to run again).

    Every resource also gets a `finops-sample` marker so `read_resource_tags`
    can find this module's resources. For EC2 the marker is the only tag on
    "untagged" instances; S3 buckets keep no marker when untagged, because the
    bucket name prefix identifies them.
    """
    ec2, s3 = get_client("ec2", region), get_client("s3", region)
    existing_ec2 = {r["name"] for r in _ec2_rows(ec2)}
    existing_s3 = {b["Name"] for b in s3.list_buckets().get("Buckets", [])}
    created = {"ec2": 0, "s3": 0}
    for rtype, name, itype, tags in SAMPLE_RESOURCES:
        if rtype == "ec2" and name not in existing_ec2:
            tag_list = [{"Key": "Name", "Value": name}, {"Key": MARKER_TAG, "Value": "true"}]
            tag_list += [{"Key": k, "Value": v} for k, v in tags.items()]
            ec2.run_instances(ImageId="ami-12345678", InstanceType=itype, MinCount=1, MaxCount=1,
                              TagSpecifications=[{"ResourceType": "instance", "Tags": tag_list}])
            created["ec2"] += 1
        elif rtype == "s3" and name not in existing_s3:
            s3.create_bucket(Bucket=name)
            if tags:
                s3.put_bucket_tagging(Bucket=name, Tagging={"TagSet": [{"Key": k, "Value": v}
                                                                       for k, v in tags.items()]})
            created["s3"] += 1
    return created


def _ec2_rows(ec2) -> list[dict]:
    rows = []
    for res in ec2.describe_instances().get("Reservations", []):
        for i in res["Instances"]:
            if i.get("State", {}).get("Name") in ("terminated", "shutting-down"):
                continue
            tags = {t["Key"]: t["Value"] for t in i.get("Tags", [])}
            if MARKER_TAG not in tags:
                continue
            rows.append({"resource_type": "EC2 instance", "resource_id": i["InstanceId"],
                         "name": tags.get("Name", i["InstanceId"]), "tags": tags})
    return rows


def read_resource_tags(region: str = "us-east-1") -> pd.DataFrame:
    """Tags of the sample resources as Floci returns them, one column per required tag."""
    ec2, s3 = get_client("ec2", region), get_client("s3", region)
    rows = _ec2_rows(ec2)
    sample_buckets = {name for rtype, name, _, _ in SAMPLE_RESOURCES if rtype == "s3"}
    for b in s3.list_buckets().get("Buckets", []):
        if b["Name"] not in sample_buckets:
            continue
        try:
            tagset = s3.get_bucket_tagging(Bucket=b["Name"]).get("TagSet", [])
        except s3.exceptions.ClientError:          # NoSuchTagSet: the bucket has no tags
            tagset = []
        rows.append({"resource_type": "S3 bucket", "resource_id": f"arn:aws:s3:::{b['Name']}",
                     "name": b["Name"], "tags": {t["Key"]: t["Value"] for t in tagset}})
    return _tag_frame(rows, B.SRC_API)


def offline_resource_tags() -> pd.DataFrame:
    """The same sample resources without Floci (labelled simulated), for when Floci is down."""
    rows = [{"resource_type": "EC2 instance" if rtype == "ec2" else "S3 bucket", "resource_id": name,
             "name": name, "tags": tags} for rtype, name, _, tags in SAMPLE_RESOURCES]
    return _tag_frame(rows, B.SRC_SIM)


def _tag_frame(rows: list[dict], source: str) -> pd.DataFrame:
    out = []
    for r in rows:
        row = {"resource_type": r["resource_type"], "name": r["name"], "resource_id": r["resource_id"]}
        row.update({t: r["tags"].get(t, "") for t in REQUIRED_TAGS})
        out.append(row)
    df = pd.DataFrame(out, columns=["resource_type", "name", "resource_id", *REQUIRED_TAGS])
    df = tag_compliance(df)
    df["source"] = source
    return df


def tag_compliance(df: pd.DataFrame) -> pd.DataFrame:
    """Add `missing_tags` and `tag_status` (Fully tagged / Incomplete tags / Untagged)."""
    df = df.copy()
    missing = df[REQUIRED_TAGS].apply(lambda r: [t for t in REQUIRED_TAGS if not str(r[t]).strip()], axis=1)
    df["missing_tags"] = missing.map(", ".join)
    df["tag_status"] = missing.map(lambda m: "Untagged" if len(m) == len(REQUIRED_TAGS)
                                   else "Incomplete tags" if m else "Fully tagged")
    return df


# ------------------------------------------------------------------ cost allocation (billing)

def tag_status_of_rows(df: pd.DataFrame) -> pd.Series:
    """Per billing row: Fully tagged / Incomplete tags / Untagged."""
    missing = df[B.TAG_COLUMNS] == UNTAGGED
    status = np.select([missing.all(axis=1), missing.any(axis=1)], ["Untagged", "Incomplete tags"],
                       default="Fully tagged")
    return pd.Series(status, index=df.index)


def allocate(df: pd.DataFrame, by: str) -> pd.DataFrame:
    """Spend per value of one tag column, largest first, with share of total."""
    return B.by_dimension(df, by)


def coverage(df: pd.DataFrame) -> pd.DataFrame:
    """Spend by tag status (how much cost can be fully allocated)."""
    s = df.assign(tag_status=tag_status_of_rows(df)).groupby("tag_status").cost_usd.sum()
    out = s.reindex(["Fully tagged", "Incomplete tags", "Untagged"], fill_value=0).reset_index()
    out["share_pct"] = 100 * out.cost_usd / out.cost_usd.sum() if out.cost_usd.sum() else 0
    return out


def missing_tag_costs(df: pd.DataFrame) -> pd.DataFrame:
    """For each required tag: spend whose rows lack it."""
    rows = []
    for col in B.TAG_COLUMNS:
        m = df[df[col] == UNTAGGED]
        rows.append({"tag": COLUMN_TO_TAG[col], "cost_usd": m.cost_usd.sum(),
                     "share_pct": 100 * m.cost_usd.sum() / df.cost_usd.sum() if len(df) else 0,
                     "services": ", ".join(sorted(m.service.unique()))})
    return pd.DataFrame(rows)


def untagged_detail(df: pd.DataFrame) -> pd.DataFrame:
    """Spend with any missing tag, by account / service / region and which tags are missing."""
    missing = df[B.TAG_COLUMNS] == UNTAGGED
    sub = df[missing.any(axis=1)].copy()
    sub["missing_tags"] = missing[missing.any(axis=1)].apply(
        lambda r: ", ".join(COLUMN_TO_TAG[c] for c in B.TAG_COLUMNS if r[c]), axis=1)
    sub["tag_status"] = tag_status_of_rows(sub)
    return (sub.groupby(["tag_status", "account_id", "department", "service", "region", "missing_tags"])
            .cost_usd.sum().sort_values(ascending=False).reset_index())


def account_owner_hint(df: pd.DataFrame) -> dict[str, str]:
    """Accounts whose tagged spend belongs to a single department (used to trace untagged cost)."""
    tagged = df[df.department != UNTAGGED]
    owners = tagged.groupby("account_id").department.unique()
    return {acct: d[0] for acct, d in owners.items() if len(d) == 1}


def showback(df: pd.DataFrame) -> pd.DataFrame:
    """Department spend after assigning untagged cost back to an owner.

    Untagged cost in an account used by only one department goes to that
    department; the rest is shared in proportion to tagged spend. This is an
    estimate for discussion, not a substitute for fixing the tags.
    """
    hints = account_owner_hint(df)
    tagged = df[df.department != UNTAGGED].groupby("department").cost_usd.sum()
    untagged = df[df.department == UNTAGGED]
    direct = untagged[untagged.account_id.isin(hints)]
    traced = direct.assign(department=direct.account_id.map(hints)).groupby("department").cost_usd.sum()
    rest = untagged[~untagged.account_id.isin(hints)].cost_usd.sum()
    shared = tagged / tagged.sum() * rest if tagged.sum() else tagged * 0
    out = pd.DataFrame({"tagged_usd": tagged, "traced_untagged_usd": traced, "shared_untagged_usd": shared}).fillna(0)
    out["allocated_usd"] = out.sum(axis=1)
    return out.sort_values("allocated_usd", ascending=False).reset_index(names="department")


def allocation_report(df: pd.DataFrame) -> pd.DataFrame:
    """Department x project x environment x owner x cost centre spend, for export."""
    return (df.groupby(B.TAG_COLUMNS).cost_usd.sum().sort_values(ascending=False).reset_index()
            .assign(source=df.source.iloc[0] if len(df) else ""))
