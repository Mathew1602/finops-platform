"""Module 9: departmental budgets, thresholds, utilisation and warnings.

Data sources:
  * floci_api : budget definitions created in and read back from the Floci
                AWS Budgets API (create_budget / describe_budgets /
                describe_notifications_for_budget).
  * simulated : spend comes from the synthetic billing dataset (Module 2),
                because Floci's Budgets API reports $0 actual spend.

Status rules (brief thresholds, % of budget used):
    below 80%      Normal   (an informational notice at 50%)
    80% to <100%   Warning
    exactly 100%   Budget reached
    above 100%     Budget exceeded

For the latest, still incomplete month the page also shows a month-end
forecast: month-to-date spend / days covered x days in month. Real AWS Budgets
offers the same idea as "forecasted" alerts.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from finops import assumptions as A
from finops import billing as B
from finops.aws_client import FLOCI_ACCOUNT_ID, get_client

COMPANY = "Company total"
BUDGET_PREFIX = "finops-"


def status(pct: float, thresholds: list[float] = A.BUDGET_THRESHOLDS) -> str:
    """Brief status for a utilisation percentage. thresholds = [notice, warning, reached]."""
    _, warning, reached = thresholds
    pct = round(pct, 1)             # 99.96% counts as 100.0% "reached", not "warning"
    if pct > reached:
        return "Budget exceeded"
    if pct >= reached:
        return "Budget reached"
    if pct >= warning:
        return "Warning"
    return "Normal"


def month_options(df: pd.DataFrame) -> list[pd.Timestamp]:
    """Every month in the data, newest first (the newest may be partial)."""
    return sorted(df.date.dt.to_period("M").dt.to_timestamp().unique(), reverse=True)


def budget_status(df: pd.DataFrame, month: pd.Timestamp, budgets: dict[str, float],
                  company_budget: float = A.COMPANY_BUDGET,
                  thresholds: list[float] = A.BUDGET_THRESHOLDS) -> pd.DataFrame:
    """Budget vs spend for each department in `month`, plus a company-total row.

    Untagged spend has no department budget, so it appears only in the company total.
    """
    start, end = B.month_bounds(pd.Timestamp(month))
    m = B.filter_period(df, start, end)
    days_in_month = end.day
    days_covered = m.date.nunique()
    spend = m.groupby("department").cost_usd.sum()

    rows = [(dept, float(spend.get(dept, 0.0)), float(limit)) for dept, limit in budgets.items()]
    unallocated = float(spend.drop(list(budgets), errors="ignore").sum())
    rows.append((COMPANY, float(spend.sum()), float(company_budget)))

    out = []
    for dept, actual, limit in rows:
        forecast = actual / days_covered * days_in_month if days_covered else 0.0
        pct = 100 * actual / limit if limit else np.nan
        f_pct = 100 * forecast / limit if limit else np.nan
        out.append({
            "department": dept, "budget_usd": limit, "actual_usd": actual,
            "remaining_usd": limit - actual, "utilisation_pct": pct,
            "status": status(pct, thresholds),
            "passed_notice": pct >= thresholds[0],
            "forecast_usd": forecast, "forecast_pct": f_pct, "forecast_status": status(f_pct, thresholds),
        })
    table = pd.DataFrame(out)
    table.attrs.update({"month": f"{pd.Timestamp(month):%Y-%m}", "days_covered": days_covered,
                        "days_in_month": days_in_month, "partial": days_covered < days_in_month,
                        "unallocated_usd": unallocated})
    return table


def history(df: pd.DataFrame, budgets: dict[str, float], company_budget: float = A.COMPANY_BUDGET) -> pd.DataFrame:
    """Utilisation % per department for every complete month (for the trend chart)."""
    full = B.full_months(df)
    m = B.monthly(df, "department")
    m = m[m.month.isin(full)]
    rows = m[m.department.isin(budgets)].copy()
    rows["budget_usd"] = rows.department.map(budgets)
    total = m.groupby("month", as_index=False).cost_usd.sum().assign(department=COMPANY, budget_usd=company_budget)
    out = pd.concat([rows, total], ignore_index=True)
    out["utilisation_pct"] = 100 * out.cost_usd / out.budget_usd
    return out


def warnings(table: pd.DataFrame) -> list[tuple[str, str]]:
    """(level, message) pairs for the page. level is error / warning / info."""
    msgs = []
    partial = table.attrs.get("partial", False)
    for r in table.itertuples():
        if r.status == "Budget exceeded":
            msgs.append(("error", f"**{r.department}** has exceeded its budget: ${r.actual_usd:,.0f} of "
                                  f"${r.budget_usd:,.0f} ({r.utilisation_pct:.0f}%), over by ${-r.remaining_usd:,.0f}."))
        elif r.status == "Budget reached":
            msgs.append(("error", f"**{r.department}** has reached 100% of its budget."))
        elif r.status == "Warning":
            msgs.append(("warning", f"**{r.department}** is at {r.utilisation_pct:.0f}% of its budget "
                                    f"(${r.remaining_usd:,.0f} left)."))
        if partial and r.status not in ("Budget exceeded", "Budget reached") \
                and r.forecast_status in ("Budget exceeded", "Budget reached"):
            msgs.append(("warning", f"**{r.department}** is forecast to reach ${r.forecast_usd:,.0f} by month end "
                                    f"({r.forecast_pct:.0f}% of budget)."))
    if table.attrs.get("unallocated_usd", 0) > 0:
        msgs.append(("info", f"${table.attrs['unallocated_usd']:,.0f} of spend has no Department tag, so it counts "
                             "only against the company budget. See Cost Allocation."))
    return msgs


# ------------------------------------------------------------------ Floci AWS Budgets

def _budget_name(dept: str) -> str:
    return BUDGET_PREFIX + dept.lower().replace(" ", "-")


def sync_budgets(budgets: dict[str, float], company_budget: float = A.COMPANY_BUDGET,
                 thresholds: list[float] = A.BUDGET_THRESHOLDS) -> int:
    """Create (or recreate) one monthly COST budget per department plus the company budget in Floci.

    Department budgets are scoped with a cost filter on the Department tag, as
    they would be in AWS. Each budget gets ACTUAL notifications at every
    threshold and a FORECASTED notification at 100%. Returns the number created.
    """
    client = get_client("budgets")
    existing = {b["BudgetName"] for b in client.describe_budgets(AccountId=FLOCI_ACCOUNT_ID).get("Budgets", [])}
    items = [(dept, limit, {"TagKeyValue": [f"user:Department${dept}"]}) for dept, limit in budgets.items()]
    items.append((COMPANY, company_budget, {}))
    notifications = [{"NotificationType": "ACTUAL", "ComparisonOperator": "GREATER_THAN", "Threshold": float(t),
                      "ThresholdType": "PERCENTAGE"} for t in thresholds]
    notifications.append({"NotificationType": "FORECASTED", "ComparisonOperator": "GREATER_THAN",
                          "Threshold": 100.0, "ThresholdType": "PERCENTAGE"})
    for dept, limit, cost_filter in items:
        name = _budget_name(dept)
        if name in existing:          # recreate so a changed amount or threshold is applied
            client.delete_budget(AccountId=FLOCI_ACCOUNT_ID, BudgetName=name)
        budget = {"BudgetName": name, "BudgetLimit": {"Amount": f"{limit:.2f}", "Unit": "USD"},
                  "TimeUnit": "MONTHLY", "BudgetType": "COST"}
        if cost_filter:
            budget["CostFilters"] = cost_filter
        client.create_budget(AccountId=FLOCI_ACCOUNT_ID, Budget=budget,
                             NotificationsWithSubscribers=[
                                 {"Notification": n, "Subscribers": [{"SubscriptionType": "EMAIL",
                                                                      "Address": "finops-team@example.com"}]}
                                 for n in notifications])
    return len(items)


def read_budgets() -> pd.DataFrame:
    """Budgets stored in Floci with their limits, spend as Floci reports it, and notifications."""
    client = get_client("budgets")
    rows = []
    for b in client.describe_budgets(AccountId=FLOCI_ACCOUNT_ID).get("Budgets", []):
        if not b["BudgetName"].startswith(BUDGET_PREFIX):
            continue
        notes = client.describe_notifications_for_budget(AccountId=FLOCI_ACCOUNT_ID,
                                                         BudgetName=b["BudgetName"]).get("Notifications", [])
        actual = b.get("CalculatedSpend", {}).get("ActualSpend", {}).get("Amount", "0")
        rows.append({
            "budget_name": b["BudgetName"], "limit_usd": float(b["BudgetLimit"]["Amount"]),
            "time_unit": b.get("TimeUnit"), "cost_filters": str(b.get("CostFilters", {}) or "-"),
            "floci_actual_spend_usd": float(actual),
            "notifications": ", ".join(f"{n['NotificationType'].title()} >{n['Threshold']:g}%" for n in notes),
            "source": B.SRC_API,
        })
    return pd.DataFrame(rows)
