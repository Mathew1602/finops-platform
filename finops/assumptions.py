"""Central place for every documented cost-calculation assumption.

Every number here is an assumption, not a measurement. The UI shows these
values on the Cost Estimator and Pricing Comparison pages so a reader can
check how each figure was produced.
"""

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
REFERENCE_DIR = DATA_DIR / "reference"
PRICING_CACHE_DIR = DATA_DIR / "pricing_cache"
SCENARIO_DIR = DATA_DIR / "scenarios"
SYNTHETIC_BILLING_CSV = DATA_DIR / "synthetic_billing.csv"

# ---------------------------------------------------------------- time
HOURS_PER_MONTH = 730          # AWS convention: 8,760 h / 12
DAYS_PER_MONTH = 30.42         # 365 / 12
MONTHS_PER_YEAR = 12
HOURS_PER_YEAR = HOURS_PER_MONTH * MONTHS_PER_YEAR

# ---------------------------------------------------------------- regions
# Floci's Pricing API (and the reference catalog) only carry us-east-1 prices.
# Other regions are derived with these multipliers. They approximate the
# typical public-price premium per region. They are NOT retrieved prices.
REGIONS = {
    "us-east-1": "US East (N. Virginia)",
    "us-east-2": "US East (Ohio)",
    "us-west-2": "US West (Oregon)",
    "ca-central-1": "Canada (Central)",
    "eu-west-1": "EU (Ireland)",
    "eu-central-1": "EU (Frankfurt)",
    "ap-southeast-1": "Asia Pacific (Singapore)",
}
LOCATION_TO_REGION = {v: k for k, v in REGIONS.items()}

REGION_PRICE_MULTIPLIER = {
    "us-east-1": 1.00,
    "us-east-2": 1.00,
    "us-west-2": 1.00,
    "ca-central-1": 1.10,
    "eu-west-1": 1.07,
    "eu-central-1": 1.15,
    "ap-southeast-1": 1.20,
}
BASE_REGION = "us-east-1"

# ---------------------------------------------------------------- pricing models
# Used only when the Pricing API / reference data has no explicit rate.
RESERVED_1YR_NO_UPFRONT_DISCOUNT = 0.36    # vs On-Demand, if not in dataset
RESERVED_3YR_ALL_UPFRONT_DISCOUNT = 0.60
SAVINGS_PLAN_1YR_DISCOUNT = 0.28           # Compute Savings Plan, no upfront
SAVINGS_PLAN_3YR_DISCOUNT = 0.50
SPOT_DEFAULT_DISCOUNT = 0.70               # if no spot price in dataset
RDS_RESERVED_1YR_DISCOUNT = 0.35
RDS_MULTI_AZ_FACTOR = 2.0                  # standby doubles instance + storage

# ---------------------------------------------------------------- exclusions
EXCLUSIONS = [
    "Data transfer out / inter-AZ / inter-region traffic",
    "AWS Free Tier allowances",
    "Taxes, credits, enterprise discounts",
    "Support plans",
    "Snapshot and request charges not entered in the configuration",
]

GENERAL_ASSUMPTIONS = {
    "Hours per month": f"{HOURS_PER_MONTH} (8,760 h / 12)",
    "Days per month": f"{DAYS_PER_MONTH} (365 / 12)",
    "Annual cost": "Monthly cost x 12",
    "Base pricing region": "us-east-1 (other regions = base x region multiplier)",
    "Currency": "USD",
    "Default pricing model": "On-Demand",
}

# ================================================================ Modules 6-13
# Data files written by the later modules (all SIMULATED, generated deterministically).
UTILIZATION_CSV = DATA_DIR / "utilization_metrics.csv"      # Module 10
STORAGE_INVENTORY_CSV = DATA_DIR / "storage_inventory.csv"  # Module 13

# ---------------------------------------------------------------- budgets (Module 9)
# Monthly budgets from the project brief. The company budget comes from the
# final-demo scenario and is tracked as a sixth, company-wide budget.
DEPARTMENT_BUDGETS = {
    "Development": 1000,
    "E-commerce": 3000,
    "Analytics": 1500,
    "Customer Services": 800,
    "IT Operations": 700,
}
COMPANY_BUDGET = 5000
COST_REDUCTION_TARGET = 0.15        # final demo: cut spend by at least 15%
# Brief thresholds (% of budget): 50 normal, 80 warning, 100 reached, >100 exceeded.
BUDGET_THRESHOLDS = [50, 80, 100]

# ---------------------------------------------------------------- capacity (Modules 6 + 12)
# How many requests one web instance can serve. Assumed, not measured: chosen so
# the brief's workload table (1M-25M requests/month) needs the brief's Module 12
# instance counts (Low 2, Medium 3, High 5, Very high 8).
WEB_INSTANCE_TYPE = "m5.large"
WEB_INSTANCE_CAPACITY_RPS = 4.0     # sustained requests/second per instance at ~70% CPU
PEAK_TO_AVERAGE = 3.0               # busiest hour carries 3x the average request rate
MIN_INSTANCES = 2                   # two instances (two AZs) for availability
ALB_RPS_PER_LCU = 25.0              # ALB LCU ~ 25 new connections/s; 1 request = 1 connection (assumed)
SECONDS_PER_MONTH = HOURS_PER_MONTH * 3600

# ---------------------------------------------------------------- rightsizing (Module 10)
RIGHTSIZE_TARGET_CPU = 70.0         # size so that p95 CPU would sit at or below this
RIGHTSIZE_TARGET_MEM = 80.0         # ... and p95 memory at or below this
IDLE_CPU_P95 = 5.0                  # p95 CPU below this AND low network = possibly unused
IDLE_NETWORK_MBPS = 1.0
OVERUTILIZED_CPU_P95 = 90.0
RIGHTSIZE_FAMILIES = ["t3", "m5", "c5", "r5"]   # candidate families for a replacement type
EBS_LOW_USE_PCT = 40.0              # disk used below this = over-provisioned EBS volume
EBS_TARGET_USE_PCT = 70.0           # shrink the volume so usage would be about this

# ---------------------------------------------------------------- optimisation (Module 7)
OFFICE_HOURS_PER_MONTH = 260        # 12 h x 5 days x 52 weeks / 12, for scheduled non-production
