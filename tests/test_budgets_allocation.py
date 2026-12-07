"""Modules 9 and 11: budget status and cost allocation."""

import datetime as dt

import pandas as pd

from finops import allocation as L
from finops import assumptions as A
from finops import billing as B
from finops import budgets as G

START, END = dt.date(2025, 12, 1), dt.date(2026, 11, 15)


def _billing():
    return B.generate_synthetic_billing(START, END)


def test_brief_thresholds():
    assert G.status(49) == "Normal"
    assert G.status(79.9) == "Normal"
    assert G.status(80) == "Warning"
    assert G.status(99.94) == "Warning"
    assert G.status(99.96) == "Budget reached"     # rounds to 100.0%
    assert G.status(100.0) == "Budget reached"
    assert G.status(100.2) == "Budget exceeded"


def test_october_statuses_match_dataset_design():
    t = G.budget_status(_billing(), pd.Timestamp("2026-10-01"), A.DEPARTMENT_BUDGETS).set_index("department")
    assert t.loc["Development", "status"] == "Budget exceeded"
    assert t.loc["IT Operations", "status"] == "Budget exceeded"
    assert t.loc["E-commerce", "status"] == "Warning"
    assert t.loc["Analytics", "status"] == "Normal"
    assert t.loc[G.COMPANY, "status"] == "Budget exceeded"          # over the $5,000 company budget
    assert not t.attrs["partial"]


def test_partial_month_forecast():
    t = G.budget_status(_billing(), pd.Timestamp("2026-11-01"), A.DEPARTMENT_BUDGETS)
    assert t.attrs["partial"] and t.attrs["days_covered"] == 15
    row = t.set_index("department").loc["Development"]
    assert abs(row.forecast_usd - row.actual_usd / 15 * 30) < 1e-6


def test_company_total_includes_untagged_spend():
    df = _billing()
    t = G.budget_status(df, pd.Timestamp("2026-10-01"), A.DEPARTMENT_BUDGETS).set_index("department")
    month = B.filter_period(df, "2026-10-01", "2026-10-31")
    assert abs(t.loc[G.COMPANY, "actual_usd"] - month.cost_usd.sum()) < 1e-6
    assert t.attrs["unallocated_usd"] > 0


def test_coverage_adds_up_and_showback_reallocates_everything():
    df = B.filter_period(_billing(), "2026-10-01", "2026-10-31")
    cov = L.coverage(df)
    assert abs(cov.cost_usd.sum() - df.cost_usd.sum()) < 1e-6
    assert set(cov.tag_status) == {"Fully tagged", "Incomplete tags", "Untagged"}
    sb = L.showback(df)
    assert abs(sb.allocated_usd.sum() - df.cost_usd.sum()) < 1e-6
    assert L.UNTAGGED not in set(sb.department)


def test_tag_compliance_of_sample_resources():
    tags = L.offline_resource_tags()
    counts = tags.tag_status.value_counts()
    assert counts["Untagged"] == 3 and counts["Incomplete tags"] == 3 and counts["Fully tagged"] == 7
    staging = tags.set_index("name").loc["ecom-staging-01"]
    assert staging.missing_tags == "Environment, Owner"
