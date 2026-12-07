"""Modules 6 and 12: capacity model, workload simulation, fixed vs auto scaling."""

from finops import assumptions as A
from finops import scaling as S
from finops import workload as W


def test_brief_workload_needs_brief_instance_counts():
    # Brief Module 12 table: Low 2, Medium 3, High 5, Very high 8 (8M, 15M, 25M requests)
    m = W.CapacityModel()
    need = {r: W.required_instances(W.average_rps(r) * m.peak_to_average, m) for r in (1, 2, 8, 15, 25)}
    assert need == {1: 2, 2: 2, 8: 3, 15: 5, 25: 8}


def test_levels():
    assert [W.level_for(x) for x in (1, 5, 15, 25)] == ["Low", "Medium", "High", "Very high"]


def test_simulation_cost_grows_slower_than_demand(ref_catalog):
    summary, lines = W.simulate(W.BRIEF_WORKLOAD, W.CapacityModel(), ref_catalog)
    assert len(summary) == 6 and not lines.empty
    assert summary.monthly_usd.is_monotonic_increasing
    last = summary.iloc[-1]
    assert last.requests_growth_x == 25 and 1 < last.cost_growth_x < 25
    assert (summary.source == "simulated").all()


def test_profile_keeps_monthly_volume_without_campaigns():
    p = S.demand_profile(S.ProfileSpec(requests_m=10, campaigns=[], noise=0.0))
    assert abs(p.rps.mean() - W.average_rps(10)) / W.average_rps(10) < 0.01


def test_auto_scaling_never_costs_more_than_peak_sized_fixed_fleet(ref_catalog):
    m = W.CapacityModel()
    price = S.prices(ref_catalog, m.instance_type, A.BASE_REGION)
    prof = S.demand_profile(S.ProfileSpec())
    result, hourly = S.compare(prof, m, price, min_instances=2, max_instances=20)
    assert result["fixed"]["hours_under_capacity"] == 0          # sized for the busiest hour
    assert result["auto"]["hours_under_capacity"] == 0
    assert result["auto"]["monthly_usd"] <= result["fixed"]["monthly_usd"]
    assert result["fixed"]["lb_usd"] == result["auto"]["lb_usd"] > 0   # load balancer included in both


def test_undersized_fixed_fleet_reports_shortfall(ref_catalog):
    m = W.CapacityModel()
    price = S.prices(ref_catalog, m.instance_type, A.BASE_REGION)
    result, _ = S.compare(S.demand_profile(S.ProfileSpec()), m, price, 2, 20, fixed_instances=2)
    assert result["fixed"]["hours_under_capacity"] > 0


def test_level_mix_brief_example():
    df = S.level_mix_compare({"Low": 50, "Medium": 30, "High": 15, "Very high": 5}, S.BRIEF_LEVEL_INSTANCES, 0.1)
    assert abs(df.hours.sum() - A.HOURS_PER_MONTH) < 1e-6
    assert (df.fixed_instances == 8).all()
    # fixed: 8 x 730 x 0.1 ; auto: weighted instance-hours
    assert abs(df.fixed_usd.sum() - 8 * 730 * 0.1) < 1e-6
    assert abs(df.auto_usd.sum() - (2 * .5 + 3 * .3 + 5 * .15 + 8 * .05) * 730 * 0.1) < 1e-6
