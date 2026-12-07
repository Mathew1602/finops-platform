"""Module 7: rule-based cost optimisation engine.

The engine reads what the other modules found and turns it into ranked,
costed recommendations, then checks them against the final-demo target
(cut the monthly bill by at least 15%).

Rules (brief's optimisation table, plus two common extras marked *):
    R1  Unused EC2 instances            -> stop or terminate after verification   (Module 10)
    R2  Under-utilised EC2 instances    -> downsize                                (Module 10)
    R3  Excessive storage (EBS)         -> shrink over-provisioned volumes         (Module 10)
    R4  Demand at specific times        -> schedule non-production instances       (Module 10 patterns)
    R5  Continuous high-cost workloads  -> commitment-based pricing (EC2 + RDS)    (Modules 5, 10, billing)
    R6* Fault-tolerant batch workloads  -> Spot instances                          (Modules 5, 10)
    R7  Infrequently accessed S3 data   -> lifecycle policy / storage class        (Module 13)
    R8  Unnecessary backups             -> shorter retention                       (Module 13)
    R9  Missing resource tags           -> implement cost allocation tags          (Module 11)
    R10 High compute demand at peaks    -> auto scaling for the web tier           (Modules 10, 12)

No double counting: each EC2 instance goes through the rules in order
(terminate -> downsize -> schedule / commit / Spot), and every later rule is
priced on the cost left after the earlier ones. Storage and backup savings
are the % saving Module 13 found, applied to the S3 and AWS Backup spend in
the billing data (an extrapolation, labelled as such).

Every recommendation is hypothetical until its performance and availability
effects are tested, as the brief requires. Each one carries a performance
risk level, and the target check is shown with and without risky items.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from finops import allocation as L
from finops import assumptions as A
from finops import billing as B
from finops import pricing as P
from finops import storage as S
from finops import utilization as U

RISK_ORDER = {"None": 0, "Low": 1, "Medium": 2, "High": 3}
WEB_TIER = ["EC2-02", "ecom-web-02", "ecom-web-03"]   # the storefront fleet, candidates for auto scaling


@dataclass
class Settings:
    """Choices the user can change on the page."""
    storage_policy: str = "Policy B: tier, archive and expire"
    backup_option: str = "35 days"
    schedule_non_production: bool = True
    use_commitments: bool = True
    use_spot: bool = True
    web_tier_autoscaling: bool = True
    max_risk: str = "Medium"            # recommendations above this risk are listed but not counted


def _rec(rule, problem, resource, department, service, action, current, optimized, risk, evidence, module,
         extrapolated=False) -> dict:
    return {"rule": rule, "problem": problem, "resource": resource, "department": department, "service": service,
            "recommendation": action, "current_monthly_usd": current, "optimized_monthly_usd": optimized,
            "savings_month_usd": current - optimized, "performance_risk": risk, "evidence": evidence,
            "source_module": module, "extrapolated": extrapolated}


# ------------------------------------------------------------------ EC2 rules (per instance, in order)

def _hourly_price(catalog, itype, region, term=P.TERM_OD) -> float | None:
    q = P.get_price(catalog, "AmazonEC2", itype, "Linux", term, region)
    return q.price if q else None


def ec2_plan(util: pd.DataFrame, catalog: pd.DataFrame, s: Settings) -> tuple[pd.DataFrame, list[dict]]:
    """Per-instance optimised configuration and the EC2 recommendations behind it."""
    recs, plan = [], []
    for r in util.itertuples():
        itype, cost, hours, model = r.instance_type, r.monthly_usd, A.HOURS_PER_MONTH, "On-Demand"
        steps = []

        # R1 unused -> terminate (after verification)
        if r.finding == "Possibly unused":
            recs.append(_rec("R1 Unused EC2", "Unused EC2 instance", r.instance, r.department, "EC2",
                             r.recommendation, r.monthly_usd + r.ebs_monthly_usd, 0.0, "Low",
                             f"p95 CPU {r.cpu_p95:.1f}%, network {r.net_avg_mbps:.2f} Mbps for 30 days", "Module 10"))
            plan.append({"instance": r.instance, "department": r.department, "environment": r.environment,
                         "original_type": r.instance_type, "original_monthly_usd": r.monthly_usd,
                         "optimized_type": "(terminated)", "hours_per_month": 0, "pricing_model": "-",
                         "optimized_monthly_usd": 0.0, "changes": "terminate"})
            continue

        # R2 under-utilised -> downsize
        if r.finding == "Under-utilised":
            recs.append(_rec("R2 Rightsizing", "Under-utilised EC2 instance", r.instance, r.department, "EC2",
                             r.recommendation, cost, r.recommended_monthly_usd, "Low",
                             f"p95 CPU {r.cpu_p95:.0f}%, p95 memory {r.mem_p95:.0f}% on {r.instance_type}",
                             "Module 10"))
            itype, cost = r.recommended_type, r.recommended_monthly_usd
            steps.append(f"downsize to {itype}")

        od_rate = _hourly_price(catalog, itype, r.region) or cost / A.HOURS_PER_MONTH

        # R4 schedule non-production instances that only work in office hours
        if s.schedule_non_production and r.environment != "Production" and r.pattern in ("office_hours", "idle"):
            new = od_rate * A.OFFICE_HOURS_PER_MONTH
            recs.append(_rec("R4 Scheduling", "Non-production instance runs 24/7 but is used in office hours",
                             r.instance, r.department, "EC2",
                             f"Stop outside 08:00-20:00 on weekdays ({A.OFFICE_HOURS_PER_MONTH} h/month)",
                             cost, new, "Low", f"Busy only on weekdays 08:00-20:00 (pattern: {r.pattern})",
                             "Module 10"))
            cost, hours = new, A.OFFICE_HOURS_PER_MONTH
            steps.append("office-hours schedule")

        # R6 Spot for interruption-tolerant batch / CI work
        elif s.use_spot and r.fault_tolerant:
            spot = _hourly_price(catalog, itype, r.region, P.TERM_SPOT)
            if spot:
                new = spot * hours
                recs.append(_rec("R6 Spot", "Interruption-tolerant batch workload on On-Demand", r.instance,
                                 r.department, "EC2", f"Run on Spot {itype} with a retry-on-interruption setup",
                                 cost, new, "Medium", f"{r.role}; peaks {r.cpu_max:.0f}% CPU in short bursts",
                                 "Modules 5, 10"))
                cost, model = new, "Spot"
                steps.append("Spot")

        # R5 commitment for steady production instances (not the auto scaling web tier)
        elif (s.use_commitments and r.environment == "Production" and r.pattern in ("steady", "daily")
              and not (s.web_tier_autoscaling and r.instance in WEB_TIER)):
            ri = _hourly_price(catalog, itype, r.region, P.TERM_RI_1YR) or \
                od_rate * (1 - A.RESERVED_1YR_NO_UPFRONT_DISCOUNT)
            new = ri * A.HOURS_PER_MONTH
            recs.append(_rec("R5 Commitment", "Continuous production workload on On-Demand", r.instance,
                             r.department, "EC2", f"1-year Reserved Instance / Savings Plan for {itype}",
                             cost, new, "Low", f"Runs 730 h/month, {r.pattern} load (avg CPU {r.cpu_avg:.0f}%)",
                             "Modules 5, 10"))
            cost, model = new, "Reserved 1yr"
            steps.append("1-yr commitment")

        plan.append({"instance": r.instance, "department": r.department, "environment": r.environment,
                     "original_type": r.instance_type, "original_monthly_usd": r.monthly_usd,
                     "optimized_type": itype, "hours_per_month": hours, "pricing_model": model,
                     "optimized_monthly_usd": cost, "changes": ", ".join(steps) or "no change"})

        # R3 over-provisioned EBS volume (separate line item)
        if r.ebs_savings_usd > 0:
            recs.append(_rec("R3 Excessive storage", "Over-provisioned EBS volume", r.instance, r.department, "EBS",
                             f"Shrink the volume from {r.ebs_gb} GB to about {r.recommended_ebs_gb} GB",
                             r.ebs_monthly_usd, r.ebs_monthly_usd - r.ebs_savings_usd, "Low",
                             f"Only {r.disk_used_pct:.0f}% of the disk is used", "Module 10"))
    return pd.DataFrame(plan), recs


def web_tier_autoscaling(metrics: pd.DataFrame, util: pd.DataFrame, catalog: pd.DataFrame,
                         target_cpu: float = A.RIGHTSIZE_TARGET_CPU) -> dict | None:
    """R10: replace the fixed web tier with an auto scaling group, using its own hourly CPU.

    Load per hour = sum of (CPU% x vCPUs) across the tier. The group runs just
    enough instances to keep each at or below `target_cpu`, never fewer than MIN_INSTANCES.
    """
    tier = util[util.instance.isin(WEB_TIER)]
    if tier.empty or tier.instance_type.nunique() != 1:
        return None
    itype, region = tier.instance_type.iloc[0], tier.region.iloc[0]
    vcpus = float(tier.vcpus.iloc[0])
    m = metrics[metrics.instance.isin(WEB_TIER)].copy()
    m["load_vcpu"] = m.cpu_pct / 100 * vcpus
    load = m.groupby("timestamp").load_vcpu.sum()
    need = np.maximum(A.MIN_INSTANCES, np.ceil(load / (vcpus * target_cpu / 100))).astype(int)
    rate = _hourly_price(catalog, itype, region)
    fixed_n = len(tier)
    fixed = fixed_n * rate * A.HOURS_PER_MONTH
    auto = need.mean() * rate * A.HOURS_PER_MONTH
    return {"instance_type": itype, "fixed_instances": fixed_n, "fixed_usd": fixed, "auto_usd": auto,
            "avg_instances": float(need.mean()), "min": int(need.min()), "max": int(need.max()),
            "hours_short_fixed": int((need > fixed_n).sum()), "hours": len(need)}


# ------------------------------------------------------------------ run everything

def run(billing: pd.DataFrame, month: pd.Timestamp, util: pd.DataFrame, metrics: pd.DataFrame,
        catalog: pd.DataFrame, s: Settings = Settings(), inventory: pd.DataFrame | None = None) -> dict:
    """All recommendations, the optimised EC2 plan and the target check for `month`."""
    start, end = B.month_bounds(pd.Timestamp(month))
    bill = B.filter_period(billing, start, end)
    current_total = float(bill.cost_usd.sum())
    by_service = bill.groupby("service").cost_usd.sum()

    plan, recs = ec2_plan(util, catalog, s)

    # R10 auto scaling for the storefront web tier
    if s.web_tier_autoscaling:
        a = web_tier_autoscaling(metrics, util, catalog)
        if a:
            recs.append(_rec("R10 Auto scaling", "Fixed web tier: overloaded at peaks, idle at night",
                             ", ".join(WEB_TIER), "E-commerce", "EC2",
                             f"Auto scaling group {a['min']}-{a['max']} x {a['instance_type']} "
                             f"(average {a['avg_instances']:.1f} instances)",
                             a["fixed_usd"], a["auto_usd"], "None",
                             f"Fixed {a['fixed_instances']} instances were short of capacity in "
                             f"{a['hours_short_fixed']} of {a['hours']} hours (EC2-02 p95 CPU 100%)",
                             "Modules 10, 12"))
            plan.loc[plan.instance.isin(WEB_TIER), "changes"] = "auto scaling group"
            share = a["auto_usd"] / a["fixed_usd"] if a["fixed_usd"] else 1
            plan.loc[plan.instance.isin(WEB_TIER), "optimized_monthly_usd"] *= share
            plan.loc[plan.instance.isin(WEB_TIER), "pricing_model"] = "On-Demand (auto scaled)"

    # R5 RDS commitment: steady production databases in the billing data
    if s.use_commitments:
        rds = bill[(bill.service == "RDS") & (bill.environment == "Production")].cost_usd.sum()
        if rds > 0:
            d = A.RDS_RESERVED_1YR_DISCOUNT
            recs.append(_rec("R5 Commitment", "Continuous production database on On-Demand", "orders-db (RDS)",
                             "E-commerce", "RDS", "1-year Reserved DB instance", rds, rds * (1 - d), "Low",
                             f"Production RDS runs 24/7; {d:.0%} assumed RI discount", "Module 5, billing"))

    # R7 storage lifecycle: Module 13's % saving applied to billing S3 spend
    inv = inventory if inventory is not None else S.load_inventory()
    pol, _ = S.compare_policies(inv, catalog, names=[next(iter(S.POLICIES)), s.storage_policy])
    p = pol[pol.policy == s.storage_policy].iloc[0]
    s3_spend = float(by_service.get("S3", 0.0))
    risk = "None" if p.risk_gb == 0 else "High"
    recs.append(_rec("R7 Storage lifecycle", "Infrequently accessed S3 data kept in S3 Standard", "All S3 buckets",
                     "All", "S3", f"Apply lifecycle '{s.storage_policy}'", s3_spend,
                     s3_spend * (1 - p.savings_pct / 100), risk,
                     f"Module 13 inventory: {p.savings_pct:.0f}% saving, {p.risk_gb:,.0f} GB at performance risk",
                     "Module 13", extrapolated=True))

    # R8 backup retention: Module 13's % saving applied to billing AWS Backup spend
    ret = S.retention_summary(S.compare_retention(catalog))
    opt = ret[ret.option == s.backup_option].iloc[0]
    bk_spend = float(by_service.get("AWS Backup", 0.0))
    if opt.savings_pct > 0:
        recs.append(_rec("R8 Backup retention", "Backups kept longer than the business needs", "AWS Backup plans",
                         "IT Operations", "AWS Backup", f"Change daily backup retention from 90 days to {opt.option}",
                         bk_spend, bk_spend * (1 - opt.savings_pct / 100), "Medium",
                         f"Module 13: {opt.savings_pct:.0f}% less backup storage; oldest restore point becomes "
                         f"{opt.oldest_restore_point} (needs business approval)", "Module 13", extrapolated=True))

    # R9 missing tags: no direct saving; impact = spend that cannot be allocated
    cov = L.coverage(bill).set_index("tag_status").cost_usd
    unalloc = float(cov.get("Untagged", 0) + cov.get("Incomplete tags", 0))
    recs.append(_rec("R9 Cost allocation tags", "Missing or incomplete resource tags", "Untagged resources", "All",
                     "All", "Enforce the 5 required tags (tag policy + tagging at launch)", 0.0, 0.0, "None",
                     f"${unalloc:,.0f}/month cannot be fully allocated to a department/project/owner",
                     "Module 11"))

    df = pd.DataFrame(recs)
    df["counted"] = df.performance_risk.map(RISK_ORDER) <= RISK_ORDER[s.max_risk]
    df = df.sort_values(["savings_month_usd"], ascending=False).reset_index(drop=True)
    df.insert(0, "priority", range(1, len(df) + 1))
    df["savings_annual_usd"] = df.savings_month_usd * A.MONTHS_PER_YEAR
    df["source"] = "simulated"

    counted = df[df.counted].savings_month_usd.sum()
    safe = df[df.performance_risk.isin(["None", "Low"])].savings_month_usd.sum()
    target = current_total * A.COST_REDUCTION_TARGET
    return {
        "recommendations": df, "plan": plan, "month": pd.Timestamp(month),
        "current_total": current_total, "by_service": by_service, "target_savings": target,
        "savings_counted": counted, "savings_safe": safe,
        "optimized_total": current_total - counted,
        "reduction_pct": 100 * counted / current_total if current_total else 0.0,
        "safe_reduction_pct": 100 * safe / current_total if current_total else 0.0,
        "meets_target": counted >= target, "safe_meets_target": safe >= target,
        "fleet_vs_billing_ec2": (util.monthly_usd.sum(), float(by_service.get("EC2", 0.0))),
    }


def service_comparison(result: dict) -> pd.DataFrame:
    """Original vs optimised monthly spend per service (counted recommendations only)."""
    cur = result["by_service"].rename("original_usd")
    recs = result["recommendations"]
    sav = recs[recs.counted & (recs.service != "All")].groupby("service").savings_month_usd.sum()
    sav = sav.rename({"EBS": "EC2"}).groupby(level=0).sum()      # EBS volumes are billed under EC2 here
    out = pd.concat([cur, sav.rename("savings_usd")], axis=1).fillna(0)
    out["optimized_usd"] = out.original_usd - out.savings_usd
    return out.sort_values("original_usd", ascending=False).reset_index(names="service")


def default_inputs(catalog: pd.DataFrame, billing: pd.DataFrame) -> tuple[pd.Timestamp, pd.DataFrame, pd.DataFrame]:
    """(last complete month, Module 10 analysis, metrics) with the default datasets."""
    month = B.full_months(billing)[-1]
    metrics = U.load_metrics(billing.date.max().date())
    return month, U.analyze(metrics, catalog), metrics
