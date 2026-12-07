"""Module 8: Cost Reporting and Visualization (page 14 "Reports" in the brief's page list).

Kept as the last page because it consolidates every other module, including
the final-demo answer: can the organisation cut costs by 15%?
"""

import plotly.express as px
import streamlit as st

from finops import assumptions as A
from finops import billing as B
from finops import reports as R
from finops import ui

ui.page_setup("Reports", ":material/summarize:")
st.title("Management Report")
st.caption("Module 8: consolidated financial report for management, with interactive charts and downloadable "
           "CSV and printable HTML (save as PDF) versions.")

billing = ui.get_billing()
opt = ui.run_optimizer()
month = opt["month"]
report = R.build_report(billing, month, opt)
h = report["headline"]
ui.simulated_notice("This report is built from the simulated billing dataset and documented assumptions.")

# ------------------------------------------------------------------ headline
st.subheader(f"Summary for {h['month']}")
k1, k2, k3, k4, k5 = st.columns(5)
k1.metric("Monthly spend", ui.money(h["total_usd"], 0),
          f"{h['mom_change_pct']:+.1f}% MoM" if h["mom_change_pct"] is not None else None, delta_color="inverse")
k2.metric("Annual run rate", ui.money(h["annual_run_rate_usd"], 0))
k3.metric("Budget used", f"{h['budget_used_pct']:.0f}%", f"of {ui.money(h['company_budget_usd'], 0)}",
          delta_color="off")
k4.metric("Estimated savings", ui.money(h["savings_usd"], 0) + "/mo", f"{h['reduction_pct']:.0f}%",
          delta_color="off")
k5.metric("15% target", ui.money(h["target_savings_usd"], 0) + "/mo",
          "met" if h["safe_meets_target"] else "not met without risk",
          delta_color="normal" if h["safe_meets_target"] else "inverse")
(st.success if h["safe_meets_target"] else st.warning)(report["conclusion"], icon=":material/flag:")

# ------------------------------------------------------------------ breakdowns
c1, c2, c3 = st.columns(3)
c1.plotly_chart(px.bar(report["by_service"], x="cost_usd", y="service", orientation="h", title="By service",
                       labels={"cost_usd": "USD", "service": ""}).update_yaxes(autorange="reversed"), width="stretch")
c2.plotly_chart(px.pie(report["by_department"], names="department", values="cost_usd", hole=0.45,
                       title="By department"), width="stretch")
c3.plotly_chart(px.pie(report["by_region"], names="region", values="cost_usd", hole=0.45, title="By region"),
                width="stretch")

c1, c2 = st.columns(2)
with c1:
    t = report["trend"]
    fig = px.bar(t, x="month", y="cost_usd", title="Monthly cost trend", labels={"cost_usd": "USD", "month": ""},
                 hover_data=["avg_per_day_usd"])
    fig.add_scatter(x=t.month, y=t.avg_per_day_usd * A.DAYS_PER_MONTH, mode="lines+markers",
                    name="Average per day x 30.42", line=dict(dash="dot"))
    fig.add_hline(y=A.COMPANY_BUDGET, line_dash="dash", annotation_text="$5,000 budget")
    st.plotly_chart(fig, width="stretch")
    st.caption("Shorter months (February, September) have lower totals; the dotted line normalises by days and "
               "shows the steady increase.")
with c2:
    b = report["budgets"]
    st.plotly_chart(px.bar(b, x="department", y="utilisation_pct", color="status", text_auto=".0f",
                           title="Budget utilisation (%)",
                           color_discrete_map={"Normal": "#2e7d32", "Warning": "#ef6c00",
                                               "Budget reached": "#6a1b9a", "Budget exceeded": "#c62828"},
                           labels={"utilisation_pct": "% of budget", "department": ""})
                    .add_hline(y=100, line_dash="dash"), width="stretch")

st.subheader("Optimisation recommendations and estimated savings")
recs = report["recommendations"]
top = recs[recs.savings_month_usd > 0].head(10)
st.dataframe(top[["priority", "rule", "resource", "recommendation", "savings_month_usd", "savings_annual_usd",
                  "performance_risk"]], hide_index=True, width="stretch",
             column_config={"savings_month_usd": st.column_config.NumberColumn("Monthly saving", format="$%.2f"),
                            "savings_annual_usd": st.column_config.NumberColumn("Annual saving", format="$%.0f")})
st.caption(f"Top 10 of {len(recs)} recommendations. The full list is on the Cost Optimizer page and in the exports.")

# ------------------------------------------------------------------ exports
st.subheader("Download the report")
c1, c2, c3 = st.columns(3)
c1.download_button("Full report (CSV, zipped)", R.to_csv_zip(report), f"finops_report_{month:%Y_%m}.zip",
                   "application/zip", icon=":material/folder_zip:")
c2.download_button("Printable report (HTML -> save as PDF)", R.to_html(report).encode(),
                   f"finops_report_{month:%Y_%m}.html", "text/html", icon=":material/print:")
with c3:
    ui.download_csv(B.filter_period(billing, *B.month_bounds(month)), f"billing_{month:%Y_%m}.csv",
                    "Billing records for the month (CSV)")
st.caption("To get a PDF, open the HTML report in a browser and choose Print -> Save as PDF.")
with st.expander("Report data sources"):
    st.write(R.DISCLAIMER)
