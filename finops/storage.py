"""Module 13: storage lifecycle and backup cost optimisation.

Storage (S3):
  * `generate_inventory` creates an object inventory (SIMULATED) whose category
    totals match the brief's storage table: application files 200 GB, current
    reports 100 GB, historical reports 500 GB, old logs 300 GB, database
    backups 400 GB. Each object has a size, age and reads per month.
  * Objects are grouped by age and by access frequency.
  * `compare_classes` prices each category in every S3 storage class and marks
    which classes meet the category's retrieval-time requirement.
  * `simulate_policy` applies a lifecycle policy (age-based transitions and
    expiry) to every object and prices the result, including retrieval fees,
    so archive tiers that are read often show their real cost.
  * `push_lifecycle` writes a policy to a Floci S3 bucket and reads it back.

Backup (AWS Backup):
  * `BACKUP_RESOURCES` are the protected resources (SIMULATED). Their sizes are
    chosen so the current 90-day retention costs about the same as the AWS
    Backup line in the synthetic billing data (~$460/month).
  * Backups are incremental: storage = full copy + daily changes x (retention - 1).
  * `compare_retention` prices retention periods (and a grandfather-father-son
    schedule); `register_backup_plan` stores the chosen plan in Floci.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from finops import assumptions as A
from finops import pricing as P
from finops import pricing_models as M
from finops.aws_client import get_client

SRC_SIM = "simulated"


# ================================================================ inventory

@dataclass(frozen=True)
class Category:
    name: str
    total_gb: float
    access: str                     # Frequent | Infrequent | Rare | Periodic (brief labels)
    age_days: tuple[int, int]       # object ages are spread across this range
    reads_per_month: tuple[float, float]   # how many times an object is read in full per month
    allowed_classes: tuple[str, ...]       # classes whose retrieval time meets the business need (assumed)
    prefix: str


CATEGORIES = [
    Category("Application files", 200, "Frequent", (0, 365), (10, 40),
             ("STANDARD", "INTELLIGENT_TIERING"), "app/"),
    Category("Current reports", 100, "Frequent", (0, 30), (5, 20),
             ("STANDARD", "INTELLIGENT_TIERING"), "reports/current/"),
    Category("Historical reports", 500, "Infrequent", (90, 1095), (0.02, 0.3),
             ("STANDARD", "INTELLIGENT_TIERING", "STANDARD_IA", "GLACIER_IR"), "reports/history/"),
    Category("Old logs", 300, "Rare", (180, 1095), (0.0, 0.01),
             ("STANDARD", "INTELLIGENT_TIERING", "STANDARD_IA", "GLACIER_IR", "GLACIER", "DEEP_ARCHIVE"), "logs/"),
    Category("Database backups", 400, "Periodic", (0, 90), (0.02, 0.1),
             ("STANDARD", "INTELLIGENT_TIERING", "STANDARD_IA", "GLACIER_IR", "GLACIER"), "db-backups/"),
]
CATEGORY_BY_NAME = {c.name: c for c in CATEGORIES}

AGE_BUCKETS = [0, 30, 90, 180, 365, 100_000]
AGE_LABELS = ["0-30 days", "31-90 days", "91-180 days", "181-365 days", "Over 1 year"]
ACCESS_BUCKETS = [-1, 0.01, 1, 10, 1e9]
ACCESS_LABELS = ["Rare (<0.01/mo)", "Infrequent (<1/mo)", "Regular (1-10/mo)", "Frequent (>10/mo)"]


def generate_inventory(objects_per_category: int = 250, seed: int = 21) -> pd.DataFrame:
    """One row per object. Sizes are scaled so each category matches its brief total. SIMULATED."""
    rng = np.random.default_rng(seed)
    frames = []
    for c in CATEGORIES:
        n = objects_per_category
        size = rng.lognormal(0, 1.0, n)
        size = size / size.sum() * c.total_gb
        age = rng.integers(c.age_days[0], c.age_days[1] + 1, n)
        lo, hi = c.reads_per_month
        reads = rng.uniform(lo, hi, n)
        if c.access == "Periodic":       # newest backups are read most (restore tests)
            reads = reads * np.where(age < 7, 4, 1)
        # Days since last read: roughly the gap between reads, never more than the object's age.
        last_access = np.minimum(age, np.where(reads > 0, rng.exponential(30 / np.maximum(reads, 1e-3)), age))
        frames.append(pd.DataFrame({
            "key": [f"{c.prefix}obj-{i:04d}" for i in range(n)], "category": c.name, "access_pattern": c.access,
            "size_gb": size.round(4), "age_days": age, "reads_per_month": reads.round(4),
            "last_access_days": last_access.round(0).astype(int),
        }))
    df = pd.concat(frames, ignore_index=True)
    df["storage_class"] = "STANDARD"
    df["source"] = SRC_SIM
    return df


def load_inventory(regenerate: bool = False) -> pd.DataFrame:
    path = A.STORAGE_INVENTORY_CSV
    if regenerate or not path.exists():
        generate_inventory().to_csv(path, index=False)
    return pd.read_csv(path)


def add_groups(inv: pd.DataFrame) -> pd.DataFrame:
    inv = inv.copy()
    inv["age_group"] = pd.cut(inv.age_days, AGE_BUCKETS, labels=AGE_LABELS, right=True, include_lowest=True)
    inv["access_group"] = pd.cut(inv.reads_per_month, ACCESS_BUCKETS, labels=ACCESS_LABELS)
    return inv


def category_summary(inv: pd.DataFrame) -> pd.DataFrame:
    return inv.groupby(["category", "access_pattern"], sort=False).agg(
        objects=("key", "count"), size_gb=("size_gb", "sum"), median_age_days=("age_days", "median"),
        avg_reads_per_month=("reads_per_month", "mean")).reset_index()


# ================================================================ prices

def _class_prices(catalog: pd.DataFrame, region: str) -> pd.DataFrame:
    rows = []
    for cls, (label, latency, min_days, use) in M.S3_TIERS.items():
        s = P.get_price(catalog, "AmazonS3", cls, "storage", P.TERM_OD, region)
        r = P.get_price(catalog, "AmazonS3", cls, "retrieval", P.TERM_OD, region)
        if s:
            rows.append({"storage_class": cls, "tier": label, "storage_price": s.price,
                         "retrieval_price": r.price if r else 0.0, "latency": latency,
                         "min_storage_days": min_days, "price_source": s.source})
    return pd.DataFrame(rows).set_index("storage_class")


def compare_classes(inv: pd.DataFrame, catalog: pd.DataFrame, region: str = A.BASE_REGION) -> pd.DataFrame:
    """Monthly cost of each whole category in each storage class, with a suitability flag."""
    prices = _class_prices(catalog, region)
    rows = []
    for cat_name, g in inv.groupby("category", sort=False):
        c = CATEGORY_BY_NAME[cat_name]
        gb = g.size_gb.sum()
        read_gb = (g.size_gb * g.reads_per_month).sum()
        for cls, p in prices.iterrows():
            storage, retrieval = gb * p.storage_price, read_gb * p.retrieval_price
            rows.append({"category": cat_name, "access_pattern": c.access, "storage_class": cls, "tier": p.tier,
                         "size_gb": gb, "read_gb_month": read_gb, "storage_usd": storage,
                         "retrieval_usd": retrieval, "monthly_usd": storage + retrieval,
                         "latency": p.latency, "min_storage_days": p.min_storage_days,
                         "meets_requirement": cls in c.allowed_classes, "price_source": p.price_source})
    df = pd.DataFrame(rows)
    base = df[df.storage_class == "STANDARD"].set_index("category").monthly_usd
    df["savings_vs_standard_usd"] = df.category.map(base) - df.monthly_usd
    return df


def best_class(classes: pd.DataFrame) -> pd.DataFrame:
    """Cheapest class per category among those that meet its retrieval requirement."""
    ok = classes[classes.meets_requirement]
    return ok.loc[ok.groupby("category", sort=False).monthly_usd.idxmin()].reset_index(drop=True)


# ================================================================ lifecycle policies
# A policy maps category -> {"transitions": [(min age days, class), ...], "expire_days": int | None}.
# Categories not listed stay in S3 Standard. "INTELLIGENT_TIERING" is handled separately.
POLICIES: dict[str, dict] = {
    "Current: everything in S3 Standard": {},
    "Policy A: tier by age": {
        "Historical reports": {"transitions": [(30, "STANDARD_IA"), (90, "GLACIER_IR")]},
        "Old logs": {"transitions": [(90, "GLACIER")]},
        "Database backups": {"transitions": [(30, "STANDARD_IA")]},
    },
    "Policy B: tier, archive and expire": {
        "Historical reports": {"transitions": [(30, "STANDARD_IA"), (90, "GLACIER_IR")]},
        "Old logs": {"transitions": [(90, "GLACIER"), (180, "DEEP_ARCHIVE")], "expire_days": 730},
        "Database backups": {"transitions": [(30, "GLACIER_IR")], "expire_days": 35},
    },
    "Policy C: aggressive archive (risky)": {
        "Historical reports": {"transitions": [(90, "DEEP_ARCHIVE")]},
        "Old logs": {"transitions": [(30, "DEEP_ARCHIVE")], "expire_days": 365},
        "Database backups": {"transitions": [(7, "GLACIER")], "expire_days": 35},
        "Application files": {"transitions": [(90, "STANDARD_IA")]},
    },
    "S3 Intelligent-Tiering for all": {"intelligent_tiering": True},
}
POLICY_NOTES = {
    "Current: everything in S3 Standard": "Baseline: no lifecycle rules.",
    "Policy A: tier by age": "Move ageing reports to Standard-IA then Glacier Instant Retrieval, old logs to "
                             "Glacier Flexible Retrieval and older backups to Standard-IA. Nothing is deleted.",
    "Policy B: tier, archive and expire": "Policy A plus Deep Archive for logs older than 180 days, delete logs "
                                          "after 2 years and database backups after 35 days (matches the backup "
                                          "retention below). Check legal retention rules before expiring data.",
    "Policy C: aggressive archive (risky)": "Shows what goes wrong when archiving ignores access patterns: "
                                            "frequently read objects pay retrieval fees and wait hours.",
    "S3 Intelligent-Tiering for all": "AWS moves objects between tiers by last access (30 days -> infrequent, "
                                      "90 days -> archive instant). Adds a monitoring fee per object.",
}
INTELLIGENT_TIERING_MONITORING_PER_1K_OBJECTS = 0.0025     # $/month per 1,000 objects (assumed list price)
IT_TIER_PRICES = [(0, "STANDARD"), (30, "STANDARD_IA"), (90, "GLACIER_IR")]  # price levels it moves through


def _class_for_age(age: int, transitions: list[tuple[int, str]]) -> str:
    cls = "STANDARD"
    for days, target in sorted(transitions):
        if age >= days:
            cls = target
    return cls


def simulate_policy(inv: pd.DataFrame, policy_name: str, catalog: pd.DataFrame,
                    region: str = A.BASE_REGION) -> pd.DataFrame:
    """Each object's class, monthly cost and risk flags under one policy."""
    policy = POLICIES[policy_name]
    prices = _class_prices(catalog, region)
    out = inv.copy()
    if policy.get("intelligent_tiering"):
        # Objects pay the price of the tier their last access puts them in; no retrieval fee.
        tier = [_class_for_age(d, IT_TIER_PRICES) for d in out.last_access_days]
        out["storage_class"] = "INTELLIGENT_TIERING"
        out["deleted"] = False
        out["storage_usd"] = out.size_gb * prices.loc[tier, "storage_price"].to_numpy()
        out["retrieval_usd"] = 0.0
        out["monitoring_usd"] = INTELLIGENT_TIERING_MONITORING_PER_1K_OBJECTS / 1000
    else:
        classes, deleted = [], []
        for r in out.itertuples():
            rule = policy.get(r.category, {})
            expire = rule.get("expire_days")
            deleted.append(expire is not None and r.age_days >= expire)
            classes.append(_class_for_age(r.age_days, rule.get("transitions", [])))
        out["storage_class"], out["deleted"] = classes, deleted
        p = prices.loc[out.storage_class]
        out["storage_usd"] = np.where(out.deleted, 0.0, out.size_gb * p.storage_price.to_numpy())
        out["retrieval_usd"] = np.where(out.deleted, 0.0,
                                        out.size_gb * out.reads_per_month * p.retrieval_price.to_numpy())
        out["monitoring_usd"] = 0.0
    out["monthly_usd"] = out.storage_usd + out.retrieval_usd + out.monitoring_usd
    # Performance risk: data read at least monthly now sits in a class slower than milliseconds,
    # or in a class the category's requirement does not allow.
    lat = out.storage_class.map(prices.latency).fillna("milliseconds")
    allowed = out.apply(lambda r: r.storage_class in CATEGORY_BY_NAME[r.category].allowed_classes
                        or r.storage_class == "INTELLIGENT_TIERING", axis=1)
    out["performance_risk"] = ~out.deleted & ((lat != "milliseconds") & (out.reads_per_month >= 1) | ~allowed)
    out["policy"] = policy_name
    return out


def compare_policies(inv: pd.DataFrame, catalog: pd.DataFrame, region: str = A.BASE_REGION,
                     names: list[str] | None = None) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(summary per policy, per-object results for every policy)."""
    names = names or list(POLICIES)
    sims = pd.concat([simulate_policy(inv, n, catalog, region) for n in names], ignore_index=True)
    s = sims.groupby("policy", sort=False).agg(
        stored_gb=("size_gb", lambda x: x[~sims.loc[x.index, "deleted"]].sum()),
        deleted_gb=("size_gb", lambda x: x[sims.loc[x.index, "deleted"]].sum()),
        storage_usd=("storage_usd", "sum"), retrieval_usd=("retrieval_usd", "sum"),
        monitoring_usd=("monitoring_usd", "sum"), monthly_usd=("monthly_usd", "sum"),
        risk_gb=("size_gb", lambda x: x[sims.loc[x.index, "performance_risk"]].sum())).reset_index()
    base = s.loc[s.policy == names[0], "monthly_usd"].iloc[0]
    s["savings_month_usd"] = base - s.monthly_usd
    s["savings_pct"] = 100 * s.savings_month_usd / base if base else 0.0
    s["annual_savings_usd"] = s.savings_month_usd * A.MONTHS_PER_YEAR
    s["notes"] = s.policy.map(POLICY_NOTES)
    return s, sims


# ---------------------------------------------------------------- Floci S3 lifecycle
DEMO_BUCKET = "finops-storage-lifecycle-demo"


def lifecycle_rules(policy_name: str) -> list[dict]:
    """The policy as S3 lifecycle rules (one rule per category prefix)."""
    rules = []
    for cat_name, rule in POLICIES[policy_name].items():
        if cat_name == "intelligent_tiering":
            return [{"ID": "all-to-intelligent-tiering", "Status": "Enabled", "Filter": {"Prefix": ""},
                     "Transitions": [{"Days": 0, "StorageClass": "INTELLIGENT_TIERING"}]}]
        r = {"ID": CATEGORY_BY_NAME[cat_name].prefix.strip("/").replace("/", "-"), "Status": "Enabled",
             "Filter": {"Prefix": CATEGORY_BY_NAME[cat_name].prefix},
             "Transitions": [{"Days": d, "StorageClass": cls} for d, cls in rule.get("transitions", [])]}
        if rule.get("expire_days"):
            r["Expiration"] = {"Days": rule["expire_days"]}
        rules.append(r)
    return rules


def push_lifecycle(policy_name: str) -> list[dict]:
    """Write the policy to a demo bucket in Floci and return the rules Floci stores."""
    s3 = get_client("s3")
    if DEMO_BUCKET not in {b["Name"] for b in s3.list_buckets().get("Buckets", [])}:
        s3.create_bucket(Bucket=DEMO_BUCKET)
    rules = lifecycle_rules(policy_name)
    if not rules:                        # baseline: no rules
        s3.delete_bucket_lifecycle(Bucket=DEMO_BUCKET)
        return []
    s3.put_bucket_lifecycle_configuration(Bucket=DEMO_BUCKET, LifecycleConfiguration={"Rules": rules})
    return s3.get_bucket_lifecycle_configuration(Bucket=DEMO_BUCKET).get("Rules", [])


# ================================================================ backups

@dataclass(frozen=True)
class BackupResource:
    name: str
    resource_type: str          # EBS | RDS | DynamoDB  (AWS Backup warm-storage price key)
    department: str
    size_gb: float
    daily_change_pct: float     # share of the data that changes each day (incremental backup size)
    current_retention_days: int


BACKUP_RESOURCES = [
    BackupResource("orders-db (RDS)", "RDS", "E-commerce", 300, 3.0, 90),
    BackupResource("EC2 fleet volumes (EBS)", "EBS", "IT Operations", 2500, 2.0, 90),
    BackupResource("support-tickets (DynamoDB)", "DynamoDB", "Customer Services", 60, 5.0, 90),
]

# Retention options to compare: (label, daily copies kept, weekly copies, monthly copies, cold after days)
RETENTION_OPTIONS = [
    ("7 days", 7, 0, 0, None),
    ("14 days", 14, 0, 0, None),
    ("35 days", 35, 0, 0, None),
    ("90 days (current)", 90, 0, 0, None),
    ("365 days", 365, 0, 0, None),
    ("GFS: 7 daily + 4 weekly + 12 monthly", 7, 4, 12, None),
    ("90 days, EBS to cold storage after 30", 90, 0, 0, 30),
]


def backup_storage_gb(size_gb: float, daily_change_pct: float, daily: int, weekly: int = 0,
                      monthly: int = 0) -> float:
    """Incremental backup storage: one full copy plus the changes each kept copy holds.

    A daily copy holds 1 day of change, a weekly copy 7 days, a monthly copy
    30 days (each capped at a full copy).
    """
    c = daily_change_pct / 100
    gb = size_gb + size_gb * c * max(daily - 1, 0)
    gb += weekly * size_gb * min(1.0, c * 7)
    gb += monthly * size_gb * min(1.0, c * 30)
    return gb


def compare_retention(catalog: pd.DataFrame, region: str = A.BASE_REGION,
                      resources: list[BackupResource] = BACKUP_RESOURCES) -> pd.DataFrame:
    """Monthly backup storage cost per resource and retention option."""
    cold = P.get_price(catalog, "AWSBackup", "cold_storage", "EBS", P.TERM_OD, region)
    rows = []
    for res in resources:
        warm = P.get_price(catalog, "AWSBackup", "warm_storage", res.resource_type, P.TERM_OD, region)
        for label, daily, weekly, monthly, cold_after in RETENTION_OPTIONS:
            gb = backup_storage_gb(res.size_gb, res.daily_change_pct, daily, weekly, monthly)
            cold_gb = 0.0
            if cold_after and res.resource_type == "EBS" and cold and daily > cold_after:
                # copies older than `cold_after` days (their incremental share) move to the cold tier
                cold_gb = res.size_gb * res.daily_change_pct / 100 * (daily - cold_after)
            cost = (gb - cold_gb) * warm.price + cold_gb * (cold.price if cold else 0)
            restore_window = f"{daily + 7 * weekly + 30 * monthly} days"
            rows.append({"resource": res.name, "resource_type": res.resource_type, "department": res.department,
                         "option": label, "backup_gb": gb, "cold_gb": cold_gb, "monthly_usd": cost,
                         "oldest_restore_point": restore_window,
                         "is_current": daily == res.current_retention_days and not (weekly or monthly or cold_after),
                         "price_source": warm.source})
    df = pd.DataFrame(rows)
    cur = df[df.is_current].set_index("resource").monthly_usd
    df["savings_vs_current_usd"] = df.resource.map(cur) - df.monthly_usd
    return df


def retention_summary(ret: pd.DataFrame) -> pd.DataFrame:
    s = ret.groupby("option", sort=False).agg(backup_gb=("backup_gb", "sum"), monthly_usd=("monthly_usd", "sum"),
                                              savings_vs_current_usd=("savings_vs_current_usd", "sum"),
                                              oldest_restore_point=("oldest_restore_point", "first")).reset_index()
    cur = s.loc[s.option.str.contains("current"), "monthly_usd"].iloc[0]
    s["savings_pct"] = 100 * s.savings_vs_current_usd / cur if cur else 0.0
    return s


def register_backup_plan(option_label: str) -> list[dict]:
    """Store the chosen retention as an AWS Backup plan in Floci and list the plans Floci holds."""
    daily, weekly, monthly, cold_after = next((d, w, m, c) for lbl, d, w, m, c in RETENTION_OPTIONS
                                              if lbl == option_label)
    bk = get_client("backup")
    name = "finops-" + "".join(ch if ch.isalnum() else "-" for ch in option_label.lower()).strip("-")[:40]
    for p in bk.list_backup_plans().get("BackupPlansList", []):
        if p["BackupPlanName"].startswith("finops-"):
            bk.delete_backup_plan(BackupPlanId=p["BackupPlanId"])

    def rule(rule_name, cron, days, cold=None):
        lc = {"DeleteAfterDays": days}
        if cold:
            lc["MoveToColdStorageAfterDays"] = cold
        return {"RuleName": rule_name, "TargetBackupVaultName": "Default", "ScheduleExpression": cron,
                "Lifecycle": lc}

    rules = [rule("daily", "cron(0 5 * * ? *)", daily, cold_after)]
    if weekly:
        rules.append(rule("weekly", "cron(0 5 ? * SUN *)", weekly * 7))
    if monthly:
        rules.append(rule("monthly", "cron(0 5 1 * ? *)", monthly * 30))
    bk.create_backup_plan(BackupPlan={"BackupPlanName": name, "Rules": rules})
    out = []
    for p in bk.list_backup_plans().get("BackupPlansList", []):
        detail = bk.get_backup_plan(BackupPlanId=p["BackupPlanId"])["BackupPlan"]
        for r in detail.get("Rules", []):
            out.append({"plan": p["BackupPlanName"], "rule": r["RuleName"], "schedule": r.get("ScheduleExpression"),
                        "delete_after_days": r.get("Lifecycle", {}).get("DeleteAfterDays"),
                        "cold_after_days": r.get("Lifecycle", {}).get("MoveToColdStorageAfterDays"),
                        "source": "floci_api"})
    return out
