"""Modules 10 and 13: rightsizing rules, storage lifecycle and backup retention."""

import datetime as dt

import pytest

from finops import storage as S
from finops import utilization as U


@pytest.fixture(scope="module")
def analysis(ref_catalog):
    return U.analyze(U.generate_metrics(dt.date(2026, 11, 15)), ref_catalog).set_index("instance")


def test_brief_example_instances(analysis):
    # Brief: EC2-01 15%, EC2-02 85%, EC2-03 20%, EC2-04 70% average CPU
    for name, cpu in {"EC2-01": 15, "EC2-02": 85, "EC2-03": 20, "EC2-04": 70}.items():
        assert abs(analysis.loc[name, "cpu_avg"] - cpu) < 3
    assert analysis.loc["EC2-01", "finding"] == "Under-utilised"
    assert analysis.loc["EC2-03", "finding"] == "Under-utilised"
    assert analysis.loc["EC2-02", "finding"] == "Over-utilised"
    assert analysis.loc["EC2-04", "finding"] == "Right-sized"


def test_cpu_alone_never_decides(analysis):
    # low CPU but memory-bound -> not downsized; batch peaks -> not downsized
    assert analysis.loc["ecom-cache-01", "finding"] == "Memory-bound"
    assert analysis.loc["ecom-cache-01", "compute_savings_usd"] == 0
    assert analysis.loc["analytics-etl-01", "finding"] == "Spiky / batch"
    assert analysis.loc["dev-old-01", "finding"] == "Possibly unused"


def test_downsize_keeps_projected_utilisation_within_targets(analysis):
    from finops import pricing as P
    specs = P.load_ec2_reference().set_index("instance_type")
    for name, r in analysis[analysis.finding == "Under-utilised"].iterrows():
        old, new = specs.loc[r.instance_type], specs.loc[r.recommended_type]
        assert r.cpu_p95 * old.vcpus / new.vcpus <= 70 + 1e-6, name
        assert r.mem_p95 * old.memory_gib / new.memory_gib <= 80 + 1e-6, name
        assert r.recommended_monthly_usd < r.monthly_usd


def test_inventory_matches_brief_storage_table():
    inv = S.generate_inventory()
    totals = inv.groupby("category").size_gb.sum().round(2).to_dict()
    assert totals == {"Application files": 200, "Current reports": 100, "Historical reports": 500,
                      "Old logs": 300, "Database backups": 400}


def test_lifecycle_policies(ref_catalog):
    pol, sims = S.compare_policies(S.generate_inventory(), ref_catalog)
    p = pol.set_index("policy")
    base = p.loc["Current: everything in S3 Standard"]
    assert abs(base.monthly_usd - 1500 * 0.023) < 0.01      # object sizes are rounded to 4 dp
    # at least two storage optimisation scenarios save money without performance risk
    safe = pol[(pol.savings_month_usd > 0) & (pol.risk_gb == 0)]
    assert len(safe) >= 2
    # archiving frequently read data is flagged and can cost more
    assert p.loc["Policy C: aggressive archive (risky)", "risk_gb"] > 0


def test_backup_storage_formula():
    # 100 GB, 2% daily change, 30 days -> 100 + 100 x 0.02 x 29 = 158 GB
    assert abs(S.backup_storage_gb(100, 2, 30) - 158) < 1e-9
    # a monthly copy holds at most one full copy
    assert S.backup_storage_gb(100, 10, 1, monthly=1) == 200


def test_shorter_retention_saves(ref_catalog):
    s = S.retention_summary(S.compare_retention(ref_catalog)).set_index("option")
    assert s.loc["90 days (current)", "savings_vs_current_usd"] == 0
    assert s.loc["35 days", "savings_vs_current_usd"] > 0
    assert s.loc["365 days", "savings_vs_current_usd"] < 0
