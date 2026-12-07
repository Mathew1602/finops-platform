"""Module 8: consolidated management report (and the final-demo answer).

`build_report` collects, for one month:
  total and annual spend, service / region / department breakdowns, budget
  utilisation (Module 9), the monthly trend, optimisation recommendations and
  savings (Module 7), and whether the 15% reduction target is met.

Exports:
  * `to_csv_zip`  : every table as a CSV inside one ZIP file
  * `to_html`     : a self-contained, printable HTML report. Open it in a
                    browser and use Print -> Save as PDF to get a PDF.
Every export states that the figures are SIMULATED, as the brief requires.
"""

from __future__ import annotations

import datetime as dt
import html
import io
import zipfile

import pandas as pd

from finops import assumptions as A
from finops import billing as B
from finops import budgets as G

DISCLAIMER = ("All spend figures come from a SIMULATED billing dataset (Floci Cost Explorer returns no billing "
              "records). Prices come from the Floci Pricing API where available, otherwise documented reference "
              "prices. Estimates are not an AWS bill: data transfer, taxes, credits and support are excluded. "
              "Recommendations are hypothetical until their performance and availability effects are tested.")


def build_report(billing: pd.DataFrame, month: pd.Timestamp, opt: dict,
                 budgets: dict[str, float] = A.DEPARTMENT_BUDGETS) -> dict:
    """All report sections for `month` as DataFrames plus headline numbers."""
    start, end = B.month_bounds(pd.Timestamp(month))
    m = B.filter_period(billing, start, end)
    total = float(m.cost_usd.sum())
    months = B.full_months(billing)
    prev = [x for x in months if x < pd.Timestamp(month)]
    prev_total = float(B.filter_period(billing, *B.month_bounds(prev[-1])).cost_usd.sum()) if prev else None

    trend = B.monthly(billing)
    trend = trend[trend.month.isin(months)].copy()
    trend["days"] = trend.month.dt.days_in_month
    trend["avg_per_day_usd"] = trend.cost_usd / trend.days

    budget = G.budget_status(billing, month, budgets)
    recs = opt["recommendations"]
    headline = {
        "month": pd.Timestamp(month).strftime("%B %Y"),
        "total_usd": total,
        "annual_run_rate_usd": total * A.MONTHS_PER_YEAR,
        "mom_change_pct": 100 * (total / prev_total - 1) if prev_total else None,
        "company_budget_usd": A.COMPANY_BUDGET,
        "budget_used_pct": 100 * total / A.COMPANY_BUDGET,
        "target_savings_usd": opt["target_savings"],
        "savings_usd": opt["savings_counted"],
        "safe_savings_usd": opt["savings_safe"],
        "reduction_pct": opt["reduction_pct"],
        "safe_reduction_pct": opt["safe_reduction_pct"],
        "optimized_total_usd": opt["optimized_total"],
        "meets_target": opt["meets_target"],
        "safe_meets_target": opt["safe_meets_target"],
        "recommendation_count": int((recs.savings_month_usd > 0).sum()),
    }
    top_service = m.groupby("service").cost_usd.sum().idxmax() if len(m) else "-"
    return {
        "headline": headline,
        "conclusion": conclusion(headline, top_service),
        "by_service": B.by_dimension(m, "service"),
        "by_region": B.by_dimension(m, "region"),
        "by_department": B.by_dimension(m, "department"),
        "budgets": budget,
        "trend": trend,
        "recommendations": recs[["priority", "rule", "problem", "resource", "department", "recommendation",
                                 "current_monthly_usd", "optimized_monthly_usd", "savings_month_usd",
                                 "savings_annual_usd", "performance_risk", "counted", "extrapolated", "evidence"]],
    }


def conclusion(h: dict, top_service: str) -> str:
    """Plain-language answer to the final-demo question."""
    over = h["total_usd"] - h["company_budget_usd"]
    budget_txt = (f"${over:,.0f} over the ${h['company_budget_usd']:,.0f} monthly budget" if over > 0
                  else f"${-over:,.0f} under the ${h['company_budget_usd']:,.0f} monthly budget")
    verdict = ("can meet" if h["safe_meets_target"] else "can meet only with higher-risk changes"
               if h["meets_target"] else "cannot meet")
    return (f"In {h['month']} the organisation spent ${h['total_usd']:,.0f} (simulated), {budget_txt}; "
            f"{top_service} is the largest service. The 15% target means saving ${h['target_savings_usd']:,.0f} "
            f"per month. The recommendations save ${h['savings_usd']:,.0f} ({h['reduction_pct']:.0f}%); those with "
            f"no or low performance risk alone save ${h['safe_savings_usd']:,.0f} ({h['safe_reduction_pct']:.0f}%). "
            f"The organisation therefore {verdict} the 15% target without compromising performance or "
            f"availability, provided each change is tested first.")


# ------------------------------------------------------------------ exports
SECTIONS = ["by_service", "by_region", "by_department", "budgets", "trend", "recommendations"]


def to_csv_zip(report: dict) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        head = pd.DataFrame({"metric": list(report["headline"]), "value": list(report["headline"].values())})
        z.writestr("00_headline.csv", head.to_csv(index=False))
        for i, key in enumerate(SECTIONS, start=1):
            z.writestr(f"{i:02d}_{key}.csv", report[key].assign(source="simulated").to_csv(index=False))
        z.writestr("README.txt", DISCLAIMER + "\n\n" + report["conclusion"] + "\n")
    return buf.getvalue()


def _table(df: pd.DataFrame, money: list[str] = (), pct: list[str] = (), max_rows: int = 40) -> str:
    fmt = {c: (lambda v: f"${v:,.2f}") for c in money if c in df}
    fmt.update({c: (lambda v: f"{v:.1f}%") for c in pct if c in df})
    return df.head(max_rows).to_html(index=False, border=0, classes="t", formatters=fmt, na_rep="-",
                                     escape=True)


def _bars(df: pd.DataFrame, label: str, value: str) -> str:
    """Simple horizontal bar chart in plain HTML (prints without JavaScript)."""
    top = df[value].max() or 1
    rows = "".join(f"<tr><td>{html.escape(str(r[label]))}</td><td><div class='bar' style='width:"
                   f"{100 * r[value] / top:.1f}%'></div></td><td>${r[value]:,.0f}</td></tr>"
                   for _, r in df.iterrows())
    return f"<table class='bars'>{rows}</table>"


def to_html(report: dict) -> str:
    h = report["headline"]
    status = "MEETS" if h["safe_meets_target"] else ("MEETS (with risk)" if h["meets_target"] else "DOES NOT MEET")
    kpis = [("Monthly spend", f"${h['total_usd']:,.0f}"), ("Annual run rate", f"${h['annual_run_rate_usd']:,.0f}"),
            ("Budget used", f"{h['budget_used_pct']:.0f}% of ${h['company_budget_usd']:,.0f}"),
            ("Identified savings", f"${h['savings_usd']:,.0f}/mo ({h['reduction_pct']:.0f}%)"),
            ("15% target", f"${h['target_savings_usd']:,.0f}/mo: {status}")]
    kpi_html = "".join(f"<div class='kpi'><div class='k'>{k}</div><div class='v'>{v}</div></div>" for k, v in kpis)
    b = report["budgets"][["department", "budget_usd", "actual_usd", "remaining_usd", "utilisation_pct", "status"]]
    recs = report["recommendations"]
    recs = recs[recs.savings_month_usd != 0][["priority", "rule", "resource", "recommendation", "savings_month_usd",
                                              "performance_risk", "counted"]]
    return f"""<!DOCTYPE html><html><head><meta charset="utf-8">
<title>Cloud FinOps management report - {h['month']}</title>
<style>
body{{font-family:-apple-system,Segoe UI,Helvetica,Arial,sans-serif;margin:32px;color:#1f2933;font-size:13px}}
h1{{margin:0 0 4px}} h2{{margin-top:28px;border-bottom:1px solid #ccd;padding-bottom:4px}}
.note{{background:#fdecea;border-left:4px solid #c0392b;padding:8px 12px;margin:12px 0}}
.concl{{background:#eef6ee;border-left:4px solid #2e7d32;padding:8px 12px}}
.kpis{{display:flex;gap:12px;flex-wrap:wrap}} .kpi{{border:1px solid #ccd;border-radius:6px;padding:8px 12px}}
.k{{color:#667;font-size:11px}} .v{{font-size:16px;font-weight:600}}
table.t{{border-collapse:collapse;width:100%;margin-top:6px}} .t th,.t td{{padding:4px 6px;border-bottom:1px solid #eee;
text-align:left}} .t th{{background:#f4f6f8}}
table.bars{{width:100%}} .bars td:first-child{{width:22%}} .bars td:last-child{{width:12%;text-align:right}}
.bar{{background:#4a7dc9;height:12px;border-radius:2px}}
@media print{{body{{margin:12mm}} h2{{page-break-after:avoid}}}}
</style></head><body>
<h1>Cloud FinOps management report</h1>
<div>{h['month']} &middot; generated {dt.date.today():%d %b %Y}</div>
<div class="note"><b>Simulated data.</b> {html.escape(DISCLAIMER)}</div>
<div class="kpis">{kpi_html}</div>
<h2>Conclusion</h2><div class="concl">{html.escape(report['conclusion'])}</div>
<h2>Expenditure by service</h2>{_bars(report['by_service'], 'service', 'cost_usd')}
<h2>Expenditure by department</h2>{_bars(report['by_department'], 'department', 'cost_usd')}
<h2>Expenditure by region</h2>{_bars(report['by_region'], 'region', 'cost_usd')}
<h2>Budget utilisation</h2>{_table(b, ['budget_usd', 'actual_usd', 'remaining_usd'], ['utilisation_pct'])}
<h2>Monthly cost trend</h2>{_table(report['trend'][['month', 'cost_usd', 'days', 'avg_per_day_usd']]
                                  .assign(month=lambda d: d.month.dt.strftime('%b %Y')),
                                  ['cost_usd', 'avg_per_day_usd'])}
<h2>Optimisation recommendations</h2>{_table(recs, ['savings_month_usd'])}
</body></html>"""
