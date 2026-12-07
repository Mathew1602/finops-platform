"""Module 7 optimiser, Module 8 report, bonus forecast / anomalies."""

import datetime as dt
import io
import zipfile

import pandas as pd
import pytest

from finops import billing as B
from finops import forecast as F
from finops import optimizer as O
from finops import reports as R
from finops import storage as S
from finops import utilization as U

START, END = dt.date(2025, 12, 1), dt.date(2026, 11, 15)


@pytest.fixture(scope="module")
def billing():
    return B.generate_synthetic_billing(START, END)


@pytest.fixture(scope="module")
def result(billing, ref_catalog):
    metrics = U.generate_metrics(END)
    util = U.analyze(metrics, ref_catalog)
    return O.run(billing, pd.Timestamp("2026-10-01"), util, metrics, ref_catalog, inventory=S.generate_inventory())


def test_at_least_five_recommendations_ranked(result):
    recs = result["recommendations"]
    assert (recs.savings_month_usd > 0).sum() >= 5
    assert recs.rule.str[:3].nunique() >= 8                        # most rules fire
    assert recs.savings_month_usd.is_monotonic_decreasing          # ranked by financial impact


def test_no_double_counting_per_instance(result):
    plan = result["plan"]
    recs = result["recommendations"]
    # R1 (terminate) also saves the instance's EBS volume and R10 covers the web tier, so leave both out.
    ec2 = recs[(recs.service == "EC2") & ~recs.rule.str.startswith(("R1 ", "R10"))]
    # Downsize / schedule / commit / Spot savings equal original minus optimised cost, instance by instance
    non_web = plan[~plan.instance.isin(O.WEB_TIER) & (plan.optimized_type != "(terminated)")]
    assert abs(ec2.savings_month_usd.sum()
               - (non_web.original_monthly_usd.sum() - non_web.optimized_monthly_usd.sum())) < 0.01


def test_target_check(result):
    assert abs(result["target_savings"] - 0.15 * result["current_total"]) < 1e-6
    assert result["meets_target"] == (result["savings_counted"] >= result["target_savings"])
    assert result["savings_safe"] <= result["savings_counted"] + 1e-6


def test_risk_filter_reduces_counted_savings(billing, ref_catalog):
    metrics = U.generate_metrics(END)
    util = U.analyze(metrics, ref_catalog)
    low = O.run(billing, pd.Timestamp("2026-10-01"), util, metrics, ref_catalog, O.Settings(max_risk="Low"),
                inventory=S.generate_inventory())
    assert not low["recommendations"].query("performance_risk == 'Medium'").counted.any()


def test_report_exports(billing, result):
    rep = R.build_report(billing, pd.Timestamp("2026-10-01"), result)
    z = zipfile.ZipFile(io.BytesIO(R.to_csv_zip(rep)))
    assert "00_headline.csv" in z.namelist() and "06_recommendations.csv" in z.namelist()
    html = R.to_html(rep)
    assert "Simulated data" in html and "15% target" in html
    assert "15% target" in rep["conclusion"]


def test_forecast_backtest_is_close(billing):
    for method in F.METHODS:
        bt = F.backtest(billing, method)
        assert abs(bt["error_pct"]) < 10, method


def test_anomaly_detection_finds_injected_spikes(billing):
    an = F.detect_anomalies(billing, ["department", "service"])
    found = set(zip(an.department, an.service))
    assert {("Analytics", "Athena"), ("E-commerce", "EC2"), ("IT Operations", "AWS Backup")} <= found


def test_brief_anomaly_example():
    days = pd.date_range("2026-01-01", periods=40)
    cost = [100.0 + (i % 3) for i in range(39)] + [250.0]
    df = pd.DataFrame({"date": days, "cost_usd": cost})
    an = F.detect_anomalies(df)
    assert list(an.date) == [days[-1]]
