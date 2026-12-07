"""Module 6: Cloud Workload Simulator."""

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

from finops import assumptions as A
from finops import config_store as C
from finops import workload as W
from finops import ui

ui.page_setup("Workload Simulator", ":material/trending_up:")
st.title("Cloud Workload Simulator")
st.caption("Module 6: how changes in demand affect cloud expenditure. Monthly requests are turned into the "
           "infrastructure they need, then priced with the Module 4 estimator.")

catalog, _ = ui.get_catalog()
ui.simulated_notice("The workload levels and the capacity model are assumptions; prices come from the catalog.")

# ------------------------------------------------------------------ inputs
with st.sidebar:
    st.subheader("Capacity model")
    region = st.selectbox("Region", list(A.REGIONS), format_func=lambda r: f"{r} ({A.REGIONS[r]})")
    types = sorted(catalog[catalog.service == "AmazonEC2"]["product"].unique())
    model = W.CapacityModel(
        instance_type=st.selectbox("Web instance type", types, index=types.index(A.WEB_INSTANCE_TYPE)
                                   if A.WEB_INSTANCE_TYPE in types else 0),
        capacity_rps=st.number_input("Requests/s per instance", 0.5, 1000.0, A.WEB_INSTANCE_CAPACITY_RPS, 0.5,
                                     help="Sustained rate one instance serves at about 70% CPU (assumed)."),
        peak_to_average=st.number_input("Peak / average traffic", 1.0, 10.0, A.PEAK_TO_AVERAGE, 0.5),
        min_instances=st.number_input("Minimum instances", 1, 10, A.MIN_INSTANCES,
                                      help="Two instances in two Availability Zones for availability."),
        multi_az_db=st.toggle("RDS Multi-AZ", True),
    )

st.subheader("Workload levels")
st.caption("Edit the monthly requests (millions) to change the workload. The defaults are the brief's e-commerce "
           "table. Add rows for more periods.")
workload = st.data_editor(
    W.BRIEF_WORKLOAD[["period", "requests_m"]], num_rows="dynamic", hide_index=True, width="stretch",
    column_config={"period": st.column_config.TextColumn("Period", required=True),
                   "requests_m": st.column_config.NumberColumn("Monthly requests (millions)", min_value=0.01,
                                                               step=0.5, required=True)})
workload = workload.dropna()
if workload.empty:
    st.stop()

summary, lines = W.simulate(workload, model, catalog, region)

# ------------------------------------------------------------------ results
peak = summary.loc[summary.monthly_usd.idxmax()]
low = summary.loc[summary.monthly_usd.idxmin()]
k1, k2, k3, k4 = st.columns(4)
k1.metric("Lowest month", ui.money(low.monthly_usd, 0), low.period, delta_color="off")
k2.metric("Highest month", ui.money(peak.monthly_usd, 0), peak.period, delta_color="off")
k3.metric("Demand growth", f"{summary.requests_m.max() / summary.requests_m.min():.0f}x")
k4.metric("Cost growth", f"{summary.monthly_usd.max() / summary.monthly_usd.min():.1f}x",
          help="Cost grows more slowly than demand because the minimum fleet and fixed costs are shared.")

st.subheader("Infrastructure required and cost per period")
svc_cols = [c for c in summary.columns if c.endswith("_usd") and c not in ("monthly_usd", "annual_usd")]
st.dataframe(summary[["period", "requests_m", "level", "avg_rps", "peak_rps", "web_instances", "db_class",
                      *svc_cols, "monthly_usd", "cost_per_m_requests"]], hide_index=True, width="stretch",
             column_config={
                 "requests_m": st.column_config.NumberColumn("Requests (M)", format="%.1f"),
                 "avg_rps": st.column_config.NumberColumn("Avg req/s", format="%.1f"),
                 "peak_rps": st.column_config.NumberColumn("Peak req/s", format="%.1f"),
                 "web_instances": st.column_config.NumberColumn("Web instances"),
                 "db_class": "Database",
                 **{c: st.column_config.NumberColumn(c.replace("_usd", "").upper(), format="$%.0f") for c in svc_cols},
                 "monthly_usd": st.column_config.NumberColumn("Monthly total", format="$%.2f"),
                 "cost_per_m_requests": st.column_config.NumberColumn("$ per 1M requests", format="$%.2f"),
             })

c1, c2 = st.columns(2)
with c1:
    # Workload growth against expenditure (two y axes)
    fig = go.Figure()
    fig.add_bar(x=summary.period, y=summary.monthly_usd, name="Monthly cost (USD)", yaxis="y1")
    fig.add_scatter(x=summary.period, y=summary.requests_m, name="Requests (millions)", yaxis="y2",
                    mode="lines+markers")
    fig.update_layout(title="Workload growth vs expenditure", yaxis=dict(title="USD"),
                      yaxis2=dict(title="Requests (M)", overlaying="y", side="right"), legend=dict(orientation="h"))
    st.plotly_chart(fig, width="stretch")
with c2:
    by_svc = lines.groupby(["period", "service"], sort=False).monthly_usd.sum().reset_index()
    st.plotly_chart(px.bar(by_svc, x="period", y="monthly_usd", color="service", title="Cost by service per period",
                           labels={"monthly_usd": "Monthly USD", "period": ""}), width="stretch")

st.subheader("Low vs medium vs high workload")
levels = W.compare_levels(model, catalog, region)
st.plotly_chart(px.bar(levels, x="period", y="monthly_usd", text_auto="$.0f",
                       hover_data=["requests_m", "web_instances", "db_class"],
                       labels={"period": "Workload level", "monthly_usd": "Monthly USD"},
                       title="One example workload per level (2M, 8M, 15M, 25M requests)"), width="stretch")
st.dataframe(levels[["period", "requests_m", "web_instances", "db_class", "monthly_usd", "annual_usd",
                     "cost_per_m_requests"]].rename(columns={"period": "level"}), hide_index=True, width="stretch",
             column_config={c: st.column_config.NumberColumn(format="$%.2f")
                            for c in ["monthly_usd", "annual_usd", "cost_per_m_requests"]})
st.info("Doubling demand does not double cost: the minimum fleet, the load balancer hour charge and the database "
        "are shared, so the cost per million requests falls as traffic grows. Cost jumps in steps when another "
        "instance or a larger database class is needed.", icon=":material/insights:")

c1, c2 = st.columns(2)
with c1:
    ui.download_csv(summary, "workload_simulation.csv", "Download simulation (CSV)")
with c2:
    pick = st.selectbox("Save one period as an Infrastructure Builder scenario", summary.period)
    if st.button("Save scenario", icon=":material/save:"):
        row = summary[summary.period == pick].iloc[0]
        scn = W.build_scenario(row.requests_m, model, region)
        scn["name"] = C.unique_name(f"Workload {pick} ({row.requests_m:g}M requests)")
        C.save_scenario(scn)
        st.success(f"Saved **{scn['name']}**. Open it in the Cost Estimator or Infrastructure Builder.")

with st.expander("Capacity model assumptions", icon=":material/info:"):
    st.table(model.as_table())
    st.markdown(
        "- Average req/s = monthly requests / (730 h x 3,600 s); peak = average x peak factor.\n"
        "- Web instances = ceil(peak req/s / req/s per instance), never below the minimum.\n"
        "- Database class steps up with the level: " +
        ", ".join(f"{k} = {v}" for k, v in W.DB_CLASS_BY_LEVEL.items()) + ".\n"
        "- ALB capacity units follow the average request rate; S3 storage and GET requests grow with traffic.")
ui.assumptions_panel({"Pricing model": "On-Demand", "Region": region, "Billing period": "1 month = 730 h"})
