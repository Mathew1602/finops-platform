# Intelligent Cloud FinOps Platform

Cloud cost management and optimisation platform built with **Floci** (local AWS emulator),
**Python / boto3**, and **Streamlit**.

It implements all **13 modules** of the term project plus two bonus features:

| # | Module | Page | Core code | Floci API used |
|---|--------|------|-----------|----------------|
| 1 | Cloud Service Pricing Explorer | `pages/1_Pricing_Explorer.py` | `finops/pricing.py` | Pricing |
| 2 | Cloud Cost Explorer | `pages/2_Cost_Explorer.py` | `finops/billing.py` | Cost Explorer |
| 3 | Infrastructure Configuration Builder | `pages/3_Infrastructure_Builder.py` | `finops/config_store.py` | - |
| 4 | Infrastructure Cost Estimator | `pages/4_Cost_Estimator.py` | `finops/estimator.py` | Pricing (via catalog) |
| 5 | Pricing Model Comparison | `pages/5_Pricing_Comparison.py` | `finops/pricing_models.py` | Pricing (via catalog) |
| 6 | Workload Simulator | `pages/6_Workload_Simulator.py` | `finops/workload.py` | Pricing (via catalog) |
| 7 | Cost Optimization Engine | `pages/7_Cost_Optimizer.py` | `finops/optimizer.py` | - |
| 8 | Cost Reporting and Visualization | `pages/14_Reports.py` | `finops/reports.py` | - |
| 9 | Budget Management | `pages/9_Budget_Management.py` | `finops/budgets.py` | Budgets |
| 10 | Resource Utilization and Rightsizing | `pages/10_Resource_Utilization.py` | `finops/utilization.py` | CloudWatch |
| 11 | Cost Allocation and Tagging | `pages/11_Cost_Allocation.py` | `finops/allocation.py` | EC2, S3 (tags) |
| 12 | Scaling and Auto Scaling Analysis | `pages/12_Scaling_Analysis.py` | `finops/scaling.py` | Auto Scaling |
| 13 | Storage Lifecycle and Backup | `pages/13_Storage_and_Backup.py` | `finops/storage.py` | S3 lifecycle, Backup |
| Bonus A+B | Cost Forecasting and Anomaly Detection | `pages/15_Forecast_and_Anomalies.py` | `finops/forecast.py` | - |

The Home page (`app.py`) shows an overall cost summary against the $5,000 monthly budget, links
to every module, and the Floci compatibility check. Module 8 is page 14 ("Reports"), as in the
brief's page list, so it comes last: it consolidates every other module.

---

## Setup

### 1. Start Floci

Requires Docker Desktop.

```bash
docker compose up -d          # starts floci/floci:latest-compat on http://localhost:4566
docker compose ps
```

`docker-compose.yml` runs Floci with persistent storage in `./floci-data` (git-ignored).
Only one Floci container can use port 4566 at a time, so stop any other Floci container first.

### 2. Python environment

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

### 3. Check which Floci operations work

```bash
python -m finops.capabilities
```

### 4. Run the dashboard

```bash
streamlit run app.py
```

Open http://localhost:8501. If Floci is not running, the app still works: pages fall back to
reference or simulated data and the "create in Floci" buttons are disabled.

### 5. Run the tests

```bash
python -m pytest -q
```

52 tests. They do not need Floci to be running.

### Configuration

| Variable | Default | Purpose |
|----------|---------|---------|
| `FLOCI_ENDPOINT` | `http://localhost:4566` | Floci endpoint used by every boto3 client |
| `AWS_ACCESS_KEY_ID` / `AWS_SECRET_ACCESS_KEY` | `test` / `test` | Dummy credentials (Floci accepts any) |
| `AWS_DEFAULT_REGION` | `us-east-1` | Default client region |
| `FLOCI_ACCOUNT_ID` | `000000000000` | Account ID Floci reports; the Budgets API needs it |

---

## Final demonstration walkthrough

Scenario: monthly budget $5,000, spend is rising, management wants at least a 15% cut.

| Step | Page | What to show |
|------|------|--------------|
| 1. Explore pricing | 1 Pricing Explorer | Floci Pricing API vs reference prices |
| 2. Analyse spend | 2 Cost Explorer | Floci CE returns $0, so the simulated dataset is used (clearly labelled) |
| 3. Most expensive services | 2 Cost Explorer, Home | EC2, then S3 and RDS |
| 4. Spend vs budget | 9 Budget Management | October: Development and IT Operations over budget, E-commerce in warning, company at 115% |
| 5. Utilisation | 10 Resource Utilization | EC2-01..04 from the brief; CPU, memory and network together |
| 6. Rightsizing | 10 Resource Utilization | Downsizing candidates; the memory-bound cache is *not* downsized |
| 7. Workload growth | 6 Workload Simulator | 1M to 25M requests: 2 to 8 instances, cost grows about 4x |
| 8. Fixed vs auto scaling | 12 Scaling Analysis | Campaign month: auto scaling saves about 55% |
| 9. Storage and backup | 13 Storage and Backup | Lifecycle policies save 46-60%; 35-day backup retention saves 41% |
| 10. Recommendations | 7 Cost Optimizer | 30+ ranked recommendations from 10 rules |
| 11. Potential savings | 7 Cost Optimizer | $2,420/month (42%); low-risk items alone $2,001 (35%), so the 15% target ($861) is met |
| 12. Management report | 14 Reports | Conclusion, charts, CSV zip and printable HTML (save as PDF) |

Before presenting, click once: *Create / update budgets* (page 9), *Create sample resources*
(page 11), *Create / update ASG* (page 12), *Apply these rules* and *Create backup plan*
(page 13), and *Publish to CloudWatch* (page 10, takes about a minute).

---

## Floci compatibility findings

Results of `python -m finops.capabilities` and manual tests against `floci/floci:latest-compat`:

| Service | Operation | Result |
|---------|-----------|--------|
| Pricing | `describe_services` | Supported. Only **AmazonEC2, AmazonS3, AWSLambda** |
| Pricing | `get_attribute_values` | Supported (8 EC2 instance types, 5 locations) |
| Pricing | `get_products` | Supported, but only **5 seeded SKUs**, all us-east-1 On-Demand (t3.micro, m5.large, c5.large, S3 Standard, Lambda requests) |
| Pricing | `get_products` for RDS / DynamoDB / ELB | `InvalidParameterException: Invalid ServiceCode` |
| Cost Explorer | `get_cost_and_usage` | Supported, but **every amount is $0.00** |
| Cost Explorer | `get_dimension_values` | Supported (36 services) |
| Cost Explorer | `get_tags` | Supported, no data |
| Cost Explorer | `get_cost_forecast` | **Unsupported** (`UnknownOperationException`), so forecasts are calculated locally |
| Budgets | `create_budget`, `describe_budgets`, `describe_notifications_for_budget`, `delete_budget` | Supported, including cost filters and notifications, but **actual spend is always $0** |
| CloudWatch | `put_metric_data`, `get_metric_statistics`, `get_metric_data` | Supported. Requests with more than about **20 data points** (with dimensions) fail with `SerializationException`, and writes slow down as stored data grows |
| EC2 | `run_instances` with tags, `describe_instances`, `terminate_instances` | Supported |
| S3 | `create_bucket`, `put/get_bucket_tagging`, `put/get_bucket_lifecycle_configuration` | Supported |
| Resource Groups Tagging | `get_resources` | Responds, but returns **no resources even when they are tagged**, so tags are read per service |
| Backup | `create_backup_plan`, `list_backup_plans`, `get_backup_plan` | Supported |
| Auto Scaling | launch configurations, `create/update/describe_auto_scaling_groups` | Supported (stores the definition; no real instances or billing) |

Because of this, the platform uses Floci data first and falls back to clearly labelled
reference or simulated data. Where Floci only stores definitions (budgets, tags, auto scaling
groups, lifecycle rules, backup plans), the pages create them in Floci and read them back, and
the figures come from simulated data.

---

## Data sources and labelling

Every table carries a `source` / `price_source` column, and every page shows a coloured badge
or a red **SIMULATED DATA** banner:

| Label | Meaning |
|-------|---------|
| `floci_api` | Actual response from the Floci API |
| `reference_assumption` | Documented reference price (`data/reference/`), **not** retrieved from an API |
| `region_derived` | us-east-1 price × documented region multiplier |
| `simulated` | Generated record (billing, utilisation, storage, demand). **Not actual AWS expenditure or measurements** |
| `user_defined` | Hypothetical configuration entered in the Infrastructure Builder |

### Sample datasets

| File | Description |
|------|-------------|
| `data/reference/ec2_instances.csv` | EC2 specs and On-Demand / Reserved / Spot prices for ~860 instance types (course EC2 dataset) |
| `data/reference/reference_prices.yaml` | Hand-documented us-east-1 list prices for S3, EBS, EFS, Lambda, DynamoDB, RDS, ElastiCache, ELB, CloudFront, Route 53, SQS, SNS, ECS, EKS, Athena, Glue, Backup and CloudWatch |
| `data/synthetic_billing.csv` | 12 months of **simulated** daily billing records (see below) |
| `data/utilization_metrics.csv` | 30 days of **simulated** hourly CPU, memory and network for a 21-instance EC2 fleet (Module 10) |
| `data/storage_inventory.csv` | **Simulated** inventory of 1,250 S3 objects matching the brief's storage table (Module 13) |
| `data/scenarios/*.json` | Saved infrastructure scenarios (three examples included) |

All generated datasets are deterministic (fixed seeds) and are created automatically if missing.

### Synthetic billing dataset (Module 2)

Generated by `finops.billing.generate_synthetic_billing(seed=42)`, which is deterministic.

- Five departments from the project scenario, each using its listed services
  (Development: EC2/S3; E-commerce: EC2/RDS/S3/ELB; Analytics: EC2/S3/Athena;
  Customer Services: Lambda/DynamoDB/S3; IT Operations: CloudWatch/Backup).
- Tag columns (the brief's tagging structure): `department`, `project`, `environment`, `owner`,
  `cost_center`, plus `account_id`.
- Some resources have missing tags (`TAG_GAPS`), shown as `(untagged)`: Analytics development EC2
  has no tags at all, and Development S3, the E-commerce staging load balancer and IT Operations
  CloudWatch lack some tags. About 14% of spend has at least one missing tag.
- Regions: us-east-1, eu-west-1, us-west-2.
- Monthly growth per service (storage +4.5%/mo, backup +6%/mo, others 2–3.5%/mo), weekday
  patterns, ±6% daily noise, and three injected cost spikes (Analytics Athena, E-commerce EC2,
  IT Operations Backup), which the anomaly detector finds.
- Calibrated so the last full month (October 2026) is about **$5,740**, above the $5,000 budget.
  Against the department budgets, Development (108%) and IT Operations (109%) are over budget
  and E-commerce (84%) is in the warning band.
- Monthly totals dip in February and September only because those months are shorter; spend
  per day rises every month. The Reports page shows both.

Regenerate it from the Cost Explorer sidebar or with
`python -c "from finops.billing import load_synthetic_billing as l; l(regenerate=True)"`.
Regenerating keeps the file's date range, so it reproduces the same records. Tick
*Extend to yesterday* (or pass `extend_to_today=True`) to move the range forward, which changes the figures.

### Utilisation dataset (Module 10)

A sample EC2 fleet (`finops.utilization.FLEET`) whose On-Demand cost per department is close to
each department's EC2 spend in the billing data (about $2,430 vs $2,500), so rightsizing savings
can be applied to the bill. EC2-01 to EC2-04 reproduce the brief's example (15%, 85%, 20% and 70%
CPU). Workload patterns: steady, daily cycle, office hours, nightly batch, spiky CI builds, idle.

### Storage and backup data (Module 13)

The object inventory matches the brief's table: application files 200 GB, current reports 100 GB,
historical reports 500 GB, old logs 300 GB, database backups 400 GB, each with ages and reads per
month. The backed-up resources (`BACKUP_RESOURCES`) are sized so the current 90-day retention costs
about the same as the AWS Backup line in the billing data (~$460/month).

---

## Cost calculation assumptions

All constants are in `finops/assumptions.py`. Each estimate page also shows them in an
*Assumptions and exclusions* panel.

| Item | Assumption |
|------|-----------|
| Hours per month | 730 (8,760 / 12) |
| Days per month | 30.42 |
| Annual cost | monthly × 12 |
| Base region | us-east-1. Other regions use multipliers (eu-west-1 ×1.07, eu-central-1 ×1.15, ca-central-1 ×1.10, ap-southeast-1 ×1.20) |
| EC2 Reserved 1yr | From `ec2_instances.csv` where present, else 36% discount |
| EC2 Reserved 3yr All Upfront | 60% discount; upfront = effective rate × 26,280 h |
| Compute Savings Plan | 1yr 28%, 3yr 50% discount |
| Spot | Minimum observed spot price from the dataset, else 70% discount |
| RDS | Multi-AZ = ×2 instance and storage; Reserved 1yr = 35% discount; PostgreSQL priced as MySQL |
| Lambda | Requests + GB-seconds, no free tier |
| Commitments | Billed for all 730 h/month, whatever the utilisation, and for whole 1- or 3-year terms (a 6-month need still pays 12 months of a 1-year commitment) |
| **Excluded** | Data transfer, free tier, taxes, credits, support plans, and any requests not entered |

### Modules 6-13

| Item | Assumption |
|------|-----------|
| Capacity model (M6, M12) | One m5.large serves 4 requests/s at ~70% CPU; peak hour = 3× average; minimum 2 instances (two AZs). Chosen so the brief's 8M / 15M / 25M requests need 3 / 5 / 8 instances (Module 12 table) |
| Load balancer | ALB hours + capacity units; 1 LCU per 25 requests/s |
| Workload database | RDS class steps up with the level: db.t3.medium (Low), db.m5.large (Medium/High), db.m5.xlarge (Very high) |
| Budgets (M9) | Brief's department budgets; company budget $5,000. Below 80% Normal (notice at 50%), 80% to <100% Warning, 100% Budget reached, above 100% Budget exceeded. Partial month: forecast = spend to date / days × days in month |
| Rightsizing (M10) | Downsize only if a cheaper type keeps projected p95 CPU ≤ 70% and p95 memory ≤ 80%. Possibly unused: p95 CPU < 5% and network < 1 Mbps. Burstable t3 only if projected average CPU < 20%. EBS volumes under 40% used are shrunk to ~70% use |
| Scheduling (M7) | Non-production instances run 260 h/month (weekdays 08:00-20:00) |
| Storage (M13) | Each read retrieves the whole object; request and transfer fees excluded; Intelligent-Tiering monitoring $0.0025 per 1,000 objects |
| Backups (M13) | Incremental: full copy + daily change × (retention − 1); a weekly copy holds 7 days of change, a monthly copy 30 (capped at a full copy) |
| Optimizer (M7) | Rules applied per instance in order (terminate → downsize → schedule / commit / Spot), so nothing is counted twice. Storage and backup savings = Module 13's % saving × billing S3 / Backup spend (marked *extrapolated*). Each recommendation has a performance risk level; the 15% target is checked with and without risky items |
| Forecast (bonus) | Linear regression, compound growth or 30-day moving average on daily spend; 95% band from residuals. Anomaly = at least 1.5× the 28-day median **and** more than 3 standard deviations above it |

An estimate is not an AWS bill. Every optimisation recommendation is hypothetical until its
performance and availability effects are tested.

---

## Reports

The Reports page (Module 8) exports:

- **Full report (CSV, zipped)**: headline figures, breakdowns by service / region / department,
  budget utilisation, monthly trend and recommendations, one CSV each.
- **Printable report (HTML)**: a self-contained page with the conclusion, charts and tables.
  Open it in a browser and use *Print → Save as PDF* to get a PDF.

Most other pages also have their own CSV download.

---

## Project structure

```
finops-platform/
├── app.py                      # Home page
├── pages/                      # Streamlit pages (one per module; 14 = Reports, 15 = bonus)
├── finops/
│   ├── aws_client.py           # boto3 clients -> Floci
│   ├── capabilities.py         # Floci operation probe
│   ├── assumptions.py          # every documented constant
│   ├── pricing.py              # M1: Pricing API, catalog, cache, lookup
│   ├── billing.py              # M2: Cost Explorer + synthetic billing + analysis
│   ├── config_store.py         # M3: scenario schema + JSON storage
│   ├── estimator.py            # M4: cost calculation
│   ├── pricing_models.py       # M5: OD / RI / SP / Spot / S3 tiers
│   ├── workload.py             # M6: capacity model + workload simulation
│   ├── optimizer.py            # M7: rule-based optimisation engine + 15% target check
│   ├── reports.py              # M8: management report + CSV / HTML export
│   ├── budgets.py              # M9: budget status, forecasts, Floci Budgets
│   ├── utilization.py          # M10: utilisation metrics, rightsizing, Floci CloudWatch
│   ├── allocation.py           # M11: tag compliance, cost allocation, Floci tags
│   ├── scaling.py              # M12: fixed vs auto scaling, Floci Auto Scaling
│   ├── storage.py              # M13: S3 lifecycle + backup retention, Floci S3 / Backup
│   ├── forecast.py             # Bonus: forecasting + anomaly detection
│   └── ui.py                   # shared Streamlit helpers
├── data/                       # reference prices, generated datasets, scenarios, price cache
├── tests/                      # pytest suite (52 tests)
├── docker-compose.yml          # Floci
└── requirements.txt
```
