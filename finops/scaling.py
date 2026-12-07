"""Module 12: fixed infrastructure versus auto scaling.

A fixed fleet must be sized for the busiest hour, so it pays for peak capacity
all month. An auto scaling group follows demand between a minimum and maximum
instance count, so it pays only for the instance-hours each hour needs.

Steps:
  1. `demand_profile` builds an hourly request rate for one month: a daily
     cycle, busier weekends, and promotional campaigns (SIMULATED).
  2. Each hour needs `workload.required_instances(rps)` instances.
  3. `compare` prices both approaches, including the load balancer, and counts
     hours where either one has too little capacity (a performance risk).

`level_mix_compare` reproduces the brief's simpler example (Low 2, Medium 3,
High 5, Very high 8 instances) from the share of hours spent at each level.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from finops import assumptions as A
from finops import pricing as P
from finops import workload as W
from finops.aws_client import get_client

# Brief's Module 12 example: instances required at each workload level.
BRIEF_LEVEL_INSTANCES = {"Low": 2, "Medium": 3, "High": 5, "Very high": 8}
# Assumed share of a month's hours at each level (editable on the page).
DEFAULT_LEVEL_HOURS_PCT = {"Low": 50, "Medium": 30, "High": 15, "Very high": 5}


@dataclass
class Campaign:
    """A promotional campaign that multiplies traffic for a few days."""
    name: str
    start_day: int          # 0-based day of the month
    days: int
    multiplier: float


DEFAULT_CAMPAIGNS = [Campaign("Weekend flash sale", 8, 2, 2.0), Campaign("Month-end promotion", 24, 4, 2.6)]


@dataclass
class ProfileSpec:
    requests_m: float = 8.0         # normal monthly volume before campaigns (millions)
    days: int = 30
    night_factor: float = 0.35      # traffic at 4 am relative to the daily average
    weekend_factor: float = 1.15
    noise: float = 0.05
    seed: int = 7
    campaigns: list[Campaign] = field(default_factory=lambda: list(DEFAULT_CAMPAIGNS))


def demand_profile(spec: ProfileSpec) -> pd.DataFrame:
    """Hourly request rate (rps) for one month. SIMULATED.

    Daily cycle: a cosine with its low at 04:00 and high at 16:00, scaled so the
    average day (before campaigns) carries `requests_m / days-per-month` requests.
    """
    rng = np.random.default_rng(spec.seed)
    hours = np.arange(spec.days * 24)
    hour_of_day, day = hours % 24, hours // 24
    # cosine between night_factor and (2 - night_factor), averaging 1.0
    amp = 1 - spec.night_factor
    daily = 1 - amp * np.cos(2 * np.pi * (hour_of_day - 4) / 24)
    weekend = np.where(day % 7 >= 5, spec.weekend_factor, 1.0)
    weekend = weekend / weekend.mean()                      # keep the monthly volume unchanged
    campaign = np.ones_like(hours, dtype=float)
    labels = np.array([""] * len(hours), dtype=object)
    for c in spec.campaigns:
        on = (day >= c.start_day) & (day < c.start_day + c.days)
        campaign[on] *= c.multiplier
        labels[on] = c.name
    noise = rng.lognormal(0, spec.noise, len(hours))
    rps = W.average_rps(spec.requests_m) * daily * weekend * campaign * noise
    return pd.DataFrame({"hour": hours, "day": day + 1, "hour_of_day": hour_of_day, "rps": rps,
                         "campaign": labels, "source": "simulated"})


@dataclass
class ScalingPrices:
    instance_hourly: float
    alb_hourly: float
    lcu_hourly: float
    source: str


def prices(catalog: pd.DataFrame, instance_type: str, region: str) -> ScalingPrices | None:
    ec2 = P.get_price(catalog, "AmazonEC2", instance_type, "Linux", P.TERM_OD, region)
    alb = P.get_price(catalog, "AWSELB", "application", "hours", P.TERM_OD, region)
    lcu = P.get_price(catalog, "AWSELB", "application", "lcu", P.TERM_OD, region)
    if not (ec2 and alb and lcu):
        return None
    return ScalingPrices(ec2.price, alb.price, lcu.price, ec2.source)


def compare(profile: pd.DataFrame, model: W.CapacityModel, price: ScalingPrices,
            min_instances: int, max_instances: int, fixed_instances: int | None = None,
            scale_buffer: int = 0, lb_for_fixed: bool = True) -> tuple[dict, pd.DataFrame]:
    """Price a fixed fleet and an auto scaling group over `profile`.

    fixed_instances: None = size the fixed fleet for the busiest hour.
    scale_buffer:    extra instances the group keeps above the computed need,
                     to absorb the few minutes a scale-out takes.
    Monthly figures are scaled from the profile's hours to 730 h.
    """
    hourly = profile.copy()
    need = np.maximum(model.min_instances, np.ceil(hourly.rps / model.capacity_rps)).astype(int)
    hourly["required"] = need
    fixed = int(fixed_instances if fixed_instances is not None else need.max())
    hourly["fixed"] = fixed
    hourly["auto"] = np.clip(need + scale_buffer, min_instances, max_instances)
    hourly["lcu"] = np.maximum(hourly.rps / model.rps_per_lcu, 0.1)

    scale = A.HOURS_PER_MONTH / len(hourly)               # profile hours -> one 730 h month
    lb = (price.alb_hourly * len(hourly) + price.lcu_hourly * hourly.lcu.sum()) * scale

    def side(col: str, uses_lb: bool) -> dict:
        inst_hours = hourly[col].sum() * scale
        short = hourly.required > hourly[col]
        compute = inst_hours * price.instance_hourly
        lb_cost = lb if uses_lb else 0.0
        return {"instance_hours": inst_hours, "compute_usd": compute, "lb_usd": lb_cost,
                "monthly_usd": compute + lb_cost, "annual_usd": (compute + lb_cost) * A.MONTHS_PER_YEAR,
                "hours_under_capacity": int(short.sum()),
                "avg_instances": hourly[col].mean(), "peak_instances": int(hourly[col].max())}

    fixed_s, auto_s = side("fixed", lb_for_fixed), side("auto", True)
    savings = fixed_s["monthly_usd"] - auto_s["monthly_usd"]
    result = {
        "fixed": fixed_s, "auto": auto_s, "fixed_instances": fixed,
        "savings_month_usd": savings, "savings_annual_usd": savings * A.MONTHS_PER_YEAR,
        "savings_pct": 100 * savings / fixed_s["monthly_usd"] if fixed_s["monthly_usd"] else 0.0,
        "peak_required": int(need.max()), "min_required": int(need.min()),
    }
    return result, hourly


def summary_table(result: dict) -> pd.DataFrame:
    rows = []
    for key, label in [("fixed", f"Fixed fleet ({result['fixed_instances']} instances)"),
                       ("auto", "Auto scaling group")]:
        r = result[key]
        rows.append({"approach": label, "avg_instances": r["avg_instances"], "peak_instances": r["peak_instances"],
                     "instance_hours": r["instance_hours"], "compute_usd": r["compute_usd"], "lb_usd": r["lb_usd"],
                     "monthly_usd": r["monthly_usd"], "annual_usd": r["annual_usd"],
                     "hours_under_capacity": r["hours_under_capacity"]})
    return pd.DataFrame(rows)


def level_mix_compare(level_hours_pct: dict[str, float], level_instances: dict[str, int],
                      instance_hourly: float, fixed_instances: int | None = None) -> pd.DataFrame:
    """The brief's example: fixed fleet at peak size vs instances that follow the level.

    level_hours_pct: share of the month (0-100) spent at each level; should total 100.
    """
    fixed = fixed_instances or max(level_instances.values())
    total_pct = sum(level_hours_pct.values()) or 1
    rows = []
    for level, pct in level_hours_pct.items():
        hours = A.HOURS_PER_MONTH * pct / total_pct
        n = level_instances[level]
        rows.append({"level": level, "hours": hours, "auto_instances": n, "fixed_instances": fixed,
                     "auto_usd": hours * n * instance_hourly, "fixed_usd": hours * fixed * instance_hourly,
                     "under_capacity": n > fixed})
    df = pd.DataFrame(rows)
    df["savings_usd"] = df.fixed_usd - df.auto_usd
    return df


# ------------------------------------------------------------------ Floci Auto Scaling
ASG_NAME = "finops-web-asg"
LAUNCH_CONFIG = "finops-web-lc"


def register_asg(min_size: int, max_size: int, desired: int, instance_type: str,
                 region: str = A.BASE_REGION) -> dict:
    """Create (or update) the web tier's auto scaling group in Floci and read it back.

    Floci stores the group definition; it does not run real instances or bill
    for them, so costs still come from `compare`.
    """
    asg = get_client("autoscaling", region)
    existing = asg.describe_launch_configurations(LaunchConfigurationNames=[LAUNCH_CONFIG])
    if not existing.get("LaunchConfigurations"):
        asg.create_launch_configuration(LaunchConfigurationName=LAUNCH_CONFIG, ImageId="ami-12345678",
                                        InstanceType=instance_type)
    groups = asg.describe_auto_scaling_groups(AutoScalingGroupNames=[ASG_NAME]).get("AutoScalingGroups", [])
    if groups:
        asg.update_auto_scaling_group(AutoScalingGroupName=ASG_NAME, MinSize=min_size, MaxSize=max_size,
                                      DesiredCapacity=desired)
    else:
        asg.create_auto_scaling_group(AutoScalingGroupName=ASG_NAME, LaunchConfigurationName=LAUNCH_CONFIG,
                                      MinSize=min_size, MaxSize=max_size, DesiredCapacity=desired,
                                      AvailabilityZones=[f"{region}a", f"{region}b"],
                                      Tags=[{"Key": "Department", "Value": "E-commerce",
                                             "PropagateAtLaunch": True}])
    g = asg.describe_auto_scaling_groups(AutoScalingGroupNames=[ASG_NAME])["AutoScalingGroups"][0]
    return {k: g.get(k) for k in ("AutoScalingGroupName", "MinSize", "MaxSize", "DesiredCapacity",
                                  "LaunchConfigurationName", "AvailabilityZones")}


def recommended_bounds(result: dict) -> tuple[int, int]:
    """Min = quietest-hour need; max = busiest-hour need (both from the profile)."""
    return result["min_required"], max(result["peak_required"], result["min_required"])
