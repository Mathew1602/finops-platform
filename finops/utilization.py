"""Module 10: resource utilisation and rightsizing analysis.

Data sources:
  * simulated : hourly CPU / memory / network for a sample EC2 fleet, generated
                deterministically and saved to data/utilization_metrics.csv.
  * floci_api : the same metrics published to Floci CloudWatch (put_metric_data)
                and read back (get_metric_statistics), to show the CloudWatch path.
                The values are still simulated; only the storage is Floci.

The fleet is sized so each department's EC2 cost is close to its EC2 spend in
the synthetic billing dataset, so savings found here are comparable with the
Budget and Cost Explorer figures. EC2-01..EC2-04 reproduce the brief's example
(15%, 85%, 20% and 70% CPU).

Rightsizing rules (thresholds in finops/assumptions.py). As the brief requires,
CPU alone never decides: memory, network, peaks and the workload pattern are
checked first.
  1. Possibly unused  : p95 CPU < 5% AND network < 1 Mbps -> stop/terminate after verification
  2. Over-utilised    : p95 CPU >= 90% and average >= 50% -> upsize or auto scale
  3. Spiky / batch    : peaks >= 85% but average < 35%    -> keep size; schedule, auto scale or Spot
  4. Memory-bound     : p95 memory >= 80%                 -> do not downsize on CPU
  5. Under-utilised   : a cheaper type still keeps p95 CPU <= 70% and p95 memory <= 80% -> downsize
  6. Otherwise        : right-sized
EBS volumes with less than 40% of the disk used are flagged as over-provisioned storage.
"""

from __future__ import annotations

import datetime as dt
import math
from dataclasses import asdict, dataclass

import numpy as np
import pandas as pd

from finops import assumptions as A
from finops import pricing as P
from finops.aws_client import get_client

SRC_SIM = "simulated"
SRC_API = "floci_api"
CW_NAMESPACE = "FinOps/EC2"         # custom namespace: AWS/* namespaces are reserved for AWS


@dataclass(frozen=True)
class Instance:
    """One EC2 instance in the sample fleet and the shape of its workload."""
    name: str
    department: str
    environment: str
    region: str
    instance_type: str
    pattern: str            # steady | daily | office_hours | batch | spiky | idle
    cpu_mean: float         # average CPU % over the month (batch/spiky: the base level)
    mem_mean: float         # average memory %
    net_mbps: float         # average network throughput
    ebs_gb: int
    disk_used_pct: float
    cpu_peak: float = 0.0   # batch/spiky only: CPU % during peaks
    fault_tolerant: bool = False    # can tolerate interruption (Spot candidate)
    role: str = ""


FLEET: list[Instance] = [
    # ---- Development (billing EC2 about $820/month)
    Instance("dev-build-01", "Development", "Development", "us-east-1", "m5.2xlarge", "office_hours",
             9, 22, 15, 500, 18, role="Build server"),
    Instance("dev-box-01", "Development", "Development", "us-east-1", "t3.large", "office_hours", 9, 55, 5, 100, 62,
             role="Developer workstation"),
    Instance("dev-box-02", "Development", "Development", "us-east-1", "t3.large", "office_hours", 7, 50, 4, 100, 55,
             role="Developer workstation"),
    Instance("dev-box-03", "Development", "Development", "us-east-1", "t3.large", "office_hours", 8, 58, 5, 100, 60,
             role="Developer workstation"),
    Instance("dev-box-04", "Development", "Development", "us-east-1", "t3.large", "office_hours", 6, 48, 3, 100, 35,
             role="Developer workstation"),
    Instance("dev-ci-runner", "Development", "Development", "us-east-1", "c5.xlarge", "spiky", 12, 35, 20, 200, 45,
             cpu_peak=95, fault_tolerant=True, role="CI build runner"),
    Instance("dev-test-01", "Development", "Development", "us-east-1", "m5.large", "office_hours", 5, 28, 3, 80, 30,
             role="Test environment"),
    Instance("dev-old-01", "Development", "Development", "us-east-1", "t3.xlarge", "idle", 1, 9, 0.2, 200, 12,
             role="Legacy prototype (owner unknown)"),
    # ---- E-commerce (billing EC2 about $1,140/month). EC2-01..04 = brief example.
    Instance("EC2-01", "E-commerce", "Production", "us-east-1", "m5.large", "daily", 15, 30, 8, 50, 50,
             role="Admin portal"),
    Instance("EC2-02", "E-commerce", "Production", "us-east-1", "m5.large", "daily", 85, 70, 60, 50, 55,
             role="Checkout web server"),
    Instance("EC2-03", "E-commerce", "Production", "us-east-1", "m5.xlarge", "daily", 20, 32, 25, 50, 50,
             role="Catalog API"),
    Instance("EC2-04", "E-commerce", "Production", "us-east-1", "m5.xlarge", "daily", 70, 60, 40, 50, 55,
             role="Order API"),
    Instance("ecom-web-02", "E-commerce", "Production", "us-east-1", "m5.large", "daily", 58, 55, 45, 50, 52,
             role="Storefront web server"),
    Instance("ecom-web-03", "E-commerce", "Production", "us-east-1", "m5.large", "daily", 55, 54, 42, 50, 50,
             role="Storefront web server"),
    Instance("ecom-cache-01", "E-commerce", "Production", "us-east-1", "r5.large", "steady", 8, 86, 30, 50, 40,
             role="Session cache (memory-heavy)"),
    Instance("ecom-search-01", "E-commerce", "Production", "us-east-1", "m5.2xlarge", "daily", 12, 30, 15, 300, 70,
             role="Search index"),
    Instance("ecom-worker-01", "E-commerce", "Production", "eu-west-1", "c5.xlarge", "steady", 48, 45, 20, 100, 60,
             role="EU order worker"),
    # ---- Analytics (billing EC2 about $545/month incl. the untagged dev instances)
    Instance("analytics-etl-01", "Analytics", "Production", "us-west-2", "m5.2xlarge", "batch", 6, 40, 30, 500, 65,
             cpu_peak=94, fault_tolerant=True, role="Nightly ETL"),
    Instance("analytics-query-01", "Analytics", "Production", "us-west-2", "c5.large", "daily", 35, 50, 10, 100, 58,
             role="Dashboard queries"),
    Instance("analytics-dev-01", "Analytics", "Development", "us-west-2", "t3.xlarge", "office_hours", 4, 18, 2, 100,
             25, role="Data-science notebook"),
    Instance("analytics-dev-02", "Analytics", "Development", "us-west-2", "t3.large", "office_hours", 5, 30, 2, 50, 40,
             role="Data-science notebook"),
]


def fleet_table() -> pd.DataFrame:
    return pd.DataFrame([asdict(i) for i in FLEET])


# ------------------------------------------------------------------ simulated metrics

def _shape(inst: Instance, ts: pd.DatetimeIndex, rng: np.random.Generator) -> np.ndarray:
    """CPU % per hour for one instance's workload pattern."""
    h = np.asarray(ts.hour)
    weekday = np.asarray(ts.day_of_week < 5)
    n = len(ts)
    if inst.pattern == "idle":
        cpu = np.full(n, inst.cpu_mean)
    elif inst.pattern == "steady":
        cpu = np.full(n, inst.cpu_mean)
    elif inst.pattern == "daily":                       # busiest mid-afternoon, quiet at night
        cpu = inst.cpu_mean * (1 - 0.2 * np.cos(2 * np.pi * (h - 3) / 24))
    elif inst.pattern == "office_hours":                # busy 08:00-20:00 on weekdays only
        on = weekday & (h >= 8) & (h < 20)
        busy_share = on.mean()
        idle_level = 1.5
        busy_level = (inst.cpu_mean - idle_level * (1 - busy_share)) / busy_share
        cpu = np.where(on, busy_level, idle_level)
    elif inst.pattern == "batch":                       # nightly job 01:00-04:00
        cpu = np.where((h >= 1) & (h < 4), inst.cpu_peak, inst.cpu_mean)
    elif inst.pattern == "spiky":                       # builds at random hours, mostly in the day
        p = np.where(weekday & (h >= 9) & (h < 19), 0.25, 0.03)
        cpu = np.where(rng.random(n) < p, inst.cpu_peak, inst.cpu_mean)
    else:
        raise ValueError(inst.pattern)
    return cpu * rng.lognormal(0, 0.08, n)


def generate_metrics(end: dt.date, days: int = 30, seed: int = 10) -> pd.DataFrame:
    """Hourly CPU %, memory % and network Mbps per instance for `days` ending on `end`. SIMULATED."""
    rng = np.random.default_rng(seed)
    ts = pd.date_range(end=pd.Timestamp(end) + pd.Timedelta(hours=23), periods=days * 24, freq="h")
    frames = []
    for inst in FLEET:
        cpu = np.clip(_shape(inst, ts, rng), 0.2, 100)
        rel = cpu / max(cpu.mean(), 0.1)                 # network and memory follow the CPU shape a little
        mem = np.clip(inst.mem_mean * (0.93 + 0.07 * rel) * rng.lognormal(0, 0.02, len(ts)), 1, 99)
        net = np.clip(inst.net_mbps * rel * rng.lognormal(0, 0.1, len(ts)), 0, None)
        frames.append(pd.DataFrame({"timestamp": ts, "instance": inst.name, "cpu_pct": cpu.round(2),
                                    "mem_pct": mem.round(2), "network_mbps": net.round(3)}))
    df = pd.concat(frames, ignore_index=True)
    df["source"] = SRC_SIM
    return df


def load_metrics(end: dt.date, regenerate: bool = False) -> pd.DataFrame:
    """Load data/utilization_metrics.csv, generating it on first use (like the billing dataset)."""
    path = A.UTILIZATION_CSV
    if regenerate or not path.exists():
        generate_metrics(end).to_csv(path, index=False)
    return pd.read_csv(path, parse_dates=["timestamp"])


# ------------------------------------------------------------------ analysis

def _monthly_cost(catalog: pd.DataFrame, instance_type: str, region: str) -> tuple[float, str]:
    q = P.get_price(catalog, "AmazonEC2", instance_type, "Linux", P.TERM_OD, region)
    return (q.price * A.HOURS_PER_MONTH, q.source) if q else (float("nan"), "missing")


def _candidates(catalog: pd.DataFrame, region: str) -> pd.DataFrame:
    """Instance types (in RIGHTSIZE_FAMILIES) with specs and monthly On-Demand cost in `region`."""
    ref = P.load_ec2_reference()
    ref = ref[ref.family.isin(A.RIGHTSIZE_FAMILIES)].copy()
    ref["monthly_usd"] = [_monthly_cost(catalog, t, region)[0] for t in ref.instance_type]
    return ref.dropna(subset=["monthly_usd"])


def suggest_type(spec: pd.Series, cpu_p95: float, cpu_avg: float, mem_p95: float, current_cost: float,
                 candidates: pd.DataFrame) -> pd.Series | None:
    """Cheapest type that keeps projected p95 CPU <= target and p95 memory <= target.

    Projected utilisation scales with capacity: new CPU% = old CPU% x old vCPUs / new vCPUs.
    Burstable t3 types are allowed only when the projected average CPU stays under
    20% (roughly their baseline), so CPU credits are not exhausted.
    """
    need_vcpu = spec.vcpus * cpu_p95 / A.RIGHTSIZE_TARGET_CPU
    need_mem = spec.memory_gib * mem_p95 / A.RIGHTSIZE_TARGET_MEM
    ok = candidates[(candidates.vcpus >= need_vcpu) & (candidates.memory_gib >= need_mem)
                    & (candidates.monthly_usd < current_cost - 0.01)].copy()
    if ok.empty:
        return None
    projected_avg = cpu_avg * spec.vcpus / ok.vcpus
    ok = ok[(ok.family != "t3") | (projected_avg < 20)]
    return None if ok.empty else ok.sort_values("monthly_usd").iloc[0]


def analyze(metrics: pd.DataFrame, catalog: pd.DataFrame) -> pd.DataFrame:
    """One row per instance: utilisation statistics, classification, recommendation and savings."""
    stats = metrics.groupby("instance").agg(
        cpu_avg=("cpu_pct", "mean"), cpu_p95=("cpu_pct", lambda s: s.quantile(0.95)), cpu_max=("cpu_pct", "max"),
        mem_avg=("mem_pct", "mean"), mem_p95=("mem_pct", lambda s: s.quantile(0.95)),
        net_avg=("network_mbps", "mean"), source=("source", "first"))
    specs = P.load_ec2_reference().set_index("instance_type")
    cand_cache: dict[str, pd.DataFrame] = {}
    ebs_q = P.get_price(catalog, "AmazonEBS", "gp3", "storage", P.TERM_OD, A.BASE_REGION)
    ebs_price = ebs_q.price if ebs_q else 0.08

    rows = []
    for inst in FLEET:
        if inst.name not in stats.index:
            continue
        s = stats.loc[inst.name]
        spec = specs.loc[inst.instance_type]
        cost, price_src = _monthly_cost(catalog, inst.instance_type, inst.region)
        ebs_cost = inst.ebs_gb * ebs_price
        rec_type, rec_cost = inst.instance_type, cost
        notes = []

        if s.cpu_p95 < A.IDLE_CPU_P95 and s.net_avg < A.IDLE_NETWORK_MBPS:
            finding = "Possibly unused"
            action = "Stop or terminate after verifying with the owner (snapshot the volume first)"
            rec_type, rec_cost = "(stopped)", 0.0
        elif s.cpu_p95 >= A.OVERUTILIZED_CPU_P95 and s.cpu_avg >= 50:
            finding = "Over-utilised"
            action = "Keep or upsize; consider auto scaling so peaks do not slow users down"
        elif s.cpu_max >= 85 and s.cpu_avg < 35:
            finding = "Spiky / batch"
            action = ("Keep the size (peaks need it). Schedule it to run only when needed"
                      + (", or use Spot because the job tolerates interruption" if inst.fault_tolerant else ""))
        elif s.mem_p95 >= A.RIGHTSIZE_TARGET_MEM:
            finding = "Memory-bound"
            action = "Do not downsize on CPU alone: memory is the constraint. Keep and monitor"
        else:
            cands = cand_cache.setdefault(inst.region, _candidates(catalog, inst.region))
            best = suggest_type(spec, s.cpu_p95, s.cpu_avg, s.mem_p95, cost, cands)
            if best is not None:
                finding = "Under-utilised"
                rec_type, rec_cost = best.instance_type, float(best.monthly_usd)
                proj_cpu = s.cpu_p95 * spec.vcpus / best.vcpus
                proj_mem = s.mem_p95 * spec.memory_gib / best.memory_gib
                action = (f"Downsize to {rec_type} (projected p95 CPU {proj_cpu:.0f}%, "
                          f"p95 memory {proj_mem:.0f}%); test before changing production")
            else:
                finding = "Right-sized"
                action = "No change"

        # Over-provisioned EBS volume (independent of the instance finding).
        new_ebs_gb = inst.ebs_gb
        if inst.disk_used_pct < A.EBS_LOW_USE_PCT and rec_type != "(stopped)":
            new_ebs_gb = max(8, math.ceil(inst.ebs_gb * inst.disk_used_pct / A.EBS_TARGET_USE_PCT))
            notes.append(f"EBS {inst.ebs_gb} GB is {inst.disk_used_pct:.0f}% used: shrink to about {new_ebs_gb} GB")
        if rec_type == "(stopped)":
            new_ebs_gb = 0
        ebs_saving = (inst.ebs_gb - new_ebs_gb) * ebs_price

        rows.append({
            "instance": inst.name, "role": inst.role, "department": inst.department,
            "environment": inst.environment, "region": inst.region, "instance_type": inst.instance_type,
            "vcpus": spec.vcpus, "memory_gib": spec.memory_gib, "pattern": inst.pattern,
            "cpu_avg": s.cpu_avg, "cpu_p95": s.cpu_p95, "cpu_max": s.cpu_max,
            "mem_avg": s.mem_avg, "mem_p95": s.mem_p95, "net_avg_mbps": s.net_avg,
            "monthly_usd": cost, "ebs_gb": inst.ebs_gb, "disk_used_pct": inst.disk_used_pct,
            "ebs_monthly_usd": ebs_cost, "finding": finding, "recommendation": action,
            "recommended_type": rec_type, "recommended_monthly_usd": rec_cost,
            "compute_savings_usd": cost - rec_cost, "recommended_ebs_gb": new_ebs_gb,
            "ebs_savings_usd": ebs_saving, "savings_month_usd": cost - rec_cost + ebs_saving,
            "fault_tolerant": inst.fault_tolerant, "notes": "; ".join(notes),
            "price_source": price_src, "source": s.source,
        })
    return pd.DataFrame(rows)


# ------------------------------------------------------------------ Floci CloudWatch

def publish_to_cloudwatch(metrics: pd.DataFrame, days: int = 1, progress=None) -> int:
    """Publish the last `days` of hourly CPU and memory to Floci CloudWatch.

    Timestamps are shifted so the newest point is the current hour (CloudWatch
    expects recent data). Floci rejects large requests, so points are sent 20 at
    a time. `progress(fraction)` is called after each batch. Returns points sent.
    """
    cw = get_client("cloudwatch")
    recent = metrics[metrics.timestamp > metrics.timestamp.max() - pd.Timedelta(days=days)]
    now = pd.Timestamp.now(tz="UTC").floor("h")
    shift = now - recent.timestamp.max().tz_localize("UTC")
    points = []
    for r in recent.itertuples():
        ts = (r.timestamp.tz_localize("UTC") + shift).to_pydatetime()
        dims = [{"Name": "InstanceId", "Value": r.instance}]
        points.append({"MetricName": "CPUUtilization", "Dimensions": dims, "Timestamp": ts,
                       "Value": float(r.cpu_pct), "Unit": "Percent"})
        points.append({"MetricName": "MemoryUtilization", "Dimensions": dims, "Timestamp": ts,
                       "Value": float(r.mem_pct), "Unit": "Percent"})
    batch = 20
    for i in range(0, len(points), batch):
        cw.put_metric_data(Namespace=CW_NAMESPACE, MetricData=points[i:i + batch])
        if progress:
            progress(min(1.0, (i + batch) / len(points)))
    return len(points)


def read_from_cloudwatch(days: int = 1) -> pd.DataFrame:
    """Hourly average and maximum per instance and metric, read back from Floci CloudWatch."""
    cw = get_client("cloudwatch")
    end = pd.Timestamp.now(tz="UTC").ceil("h") + pd.Timedelta(hours=1)
    start = end - pd.Timedelta(days=days, hours=2)
    rows = []
    for inst in FLEET:
        for metric in ("CPUUtilization", "MemoryUtilization"):
            r = cw.get_metric_statistics(Namespace=CW_NAMESPACE, MetricName=metric,
                                         Dimensions=[{"Name": "InstanceId", "Value": inst.name}],
                                         StartTime=start.to_pydatetime(), EndTime=end.to_pydatetime(),
                                         Period=3600, Statistics=["Average", "Maximum"])
            for p in r.get("Datapoints", []):
                rows.append({"timestamp": p["Timestamp"], "instance": inst.name, "metric": metric,
                             "average": p["Average"], "maximum": p["Maximum"], "source": SRC_API})
    return pd.DataFrame(rows)
