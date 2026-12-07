"""Home page: overall cloud cost summary and platform status."""

import pandas as pd
import plotly.express as px
import streamlit as st

from finops import billing as B
from finops import ui
from finops.capabilities import probe

ui.page_setup("Home", ":material/home:")
st.title("Intelligent Cloud FinOps Platform")
st.caption("Cloud cost visibility, financial planning and optimisation. "
           "Built with Floci (local AWS emulator), Python/boto3 and Streamlit.")

COMPANY_BUDGET = 5000  # final-demo scenario: monthly cloud budget


@st.cache_data(show_spinner=False)
def billing():
    return B.load_synthetic_billing()


@st.cache_data(ttl=120, show_spinner="Probing Floci operations...")
def capabilities():
    return probe()


df = billing()
ins = B.insights(df)

st.error("Spend figures on this page come from the **simulated billing dataset**, because Floci Cost Explorer "
         "returns no billing records. They are not actual AWS expenditure.", icon=":material/science:")

k1, k2, k3, k4 = st.columns(4)
if "last_month" in ins:
    lm, lv = ins["last_month"]
    k1.metric(f"Spend {lm:%b %Y}", ui.money(lv, 0),
              f"{ins['mom_pct']:+.1f}% MoM" if ins["mom_pct"] is not None else None, delta_color="inverse")
    k2.metric("Monthly budget", ui.money(COMPANY_BUDGET, 0), f"{100 * lv / COMPANY_BUDGET:.0f}% used",
              delta_color="off")
    k3.metric("Over / under budget", ui.money(lv - COMPANY_BUDGET, 0),
              "over budget" if lv > COMPANY_BUDGET else "within budget",
              delta_color="inverse" if lv > COMPANY_BUDGET else "normal")
    k4.metric("15% reduction target", ui.money(lv * 0.85, 0), f"save {ui.money(lv * 0.15, 0)}/month",
              delta_color="off")

c1, c2 = st.columns([3, 2])
with c1:
    m = B.monthly(df, "department")
    fig = px.bar(m, x="month", y="cost_usd", color="department", title="Monthly spend by department (simulated)",
                 labels={"cost_usd": "USD", "month": ""})
    fig.add_hline(y=COMPANY_BUDGET, line_dash="dash", annotation_text="$5,000 budget")
    st.plotly_chart(fig, width="stretch")
with c2:
    svc = B.by_dimension(df[df.date >= df.date.max() - pd.Timedelta(days=30)], "service")
    st.plotly_chart(px.pie(svc, names="service", values="cost_usd", hole=0.5, title="Last 30 days by service"),
                    width="stretch")

st.subheader("Modules")
MODULES = [
    ("pages/1_Pricing_Explorer.py", "1 · Pricing Explorer", ":material/sell:",
     "Retrieve and explore service prices through the Floci Pricing API"),
    ("pages/2_Cost_Explorer.py", "2 · Cost Explorer", ":material/query_stats:",
     "Analyse expenditure by service, region and period; export reports"),
    ("pages/3_Infrastructure_Builder.py", "3 · Infrastructure Builder", ":material/construction:",
     "Configure and save hypothetical cloud environments"),
    ("pages/4_Cost_Estimator.py", "4 · Cost Estimator", ":material/calculate:",
     "Hourly / daily / monthly / annual cost of a scenario"),
    ("pages/5_Pricing_Comparison.py", "5 · Pricing Comparison", ":material/compare_arrows:",
     "On-Demand vs Reserved vs Savings Plans vs Spot; S3 storage tiers"),
    ("pages/6_Workload_Simulator.py", "6 · Workload Simulator", ":material/trending_up:",
     "Infrastructure and cost needed as monthly requests grow"),
    ("pages/7_Cost_Optimizer.py", "7 · Cost Optimizer", ":material/auto_fix_high:",
     "Ranked cost-saving recommendations and the 15% target check"),
    ("pages/9_Budget_Management.py", "9 · Budget Management", ":material/savings:",
     "Departmental budgets, thresholds and warnings (Floci Budgets)"),
    ("pages/10_Resource_Utilization.py", "10 · Resource Utilization", ":material/speed:",
     "CPU / memory analysis and rightsizing (Floci CloudWatch)"),
    ("pages/11_Cost_Allocation.py", "11 · Cost Allocation", ":material/sell:",
     "Spend by department, project and environment; tag compliance"),
    ("pages/12_Scaling_Analysis.py", "12 · Scaling Analysis", ":material/stacks:",
     "Fixed fleet vs auto scaling during campaigns"),
    ("pages/13_Storage_and_Backup.py", "13 · Storage and Backup", ":material/inventory_2:",
     "Storage classes, lifecycle policies and backup retention"),
    ("pages/14_Reports.py", "8 · Reports", ":material/summarize:",
     "Management report with CSV and printable exports"),
    ("pages/15_Forecast_and_Anomalies.py", "Bonus · Forecast & Anomalies", ":material/query_stats:",
     "Cost forecasting and unusual-spend detection"),
]
PER_ROW = 5
for start in range(0, len(MODULES), PER_ROW):
    cols = st.columns(PER_ROW)
    for col, (path, label, icon, desc) in zip(cols, MODULES[start:start + PER_ROW]):
        with col.container(border=True, height="stretch"):
            st.page_link(path, label=label, icon=icon)
            st.caption(desc)

st.subheader("Floci service compatibility")
st.caption("Each operation is called once against the running Floci instance, as the brief requires.")
caps = capabilities()
st.dataframe(caps, hide_index=True, width="stretch",
             column_config={"status": st.column_config.TextColumn("Status")})
