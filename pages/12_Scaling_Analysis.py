"""Module 12: Infrastructure Scaling and Auto Scaling Cost Analysis."""

import numpy as np
import pandas as pd
import plotly.express as px
import streamlit as st

from finops import assumptions as A
from finops import scaling as S
from finops import workload as W
from finops import ui

ui.page_setup("Scaling Analysis", ":material/stacks:")
st.title("Scaling Cost Analysis")
st.caption("Module 12: is it cheaper to run a fixed number of EC2 instances or an auto scaling group that "
           "follows demand during promotional campaigns? Both include the load balancer.")

catalog, api_err = ui.get_catalog()
ui.simulated_notice("Hourly demand and the campaigns are simulated; instance and load balancer prices come from "
                    "the catalog.")

with st.sidebar:
    st.subheader("Infrastructure")
    region = st.selectbox("Region", list(A.REGIONS), format_func=lambda r: f"{r} ({A.REGIONS[r]})")
    types = sorted(catalog[catalog.service == "AmazonEC2"]["product"].unique())
    itype = st.selectbox("Instance type", types, index=types.index(A.WEB_INSTANCE_TYPE)
                         if A.WEB_INSTANCE_TYPE in types else 0)
    capacity = st.number_input("Requests/s per instance", 0.5, 1000.0, A.WEB_INSTANCE_CAPACITY_RPS, 0.5)

model = W.CapacityModel(instance_type=itype, capacity_rps=capacity)
price = S.prices(catalog, itype, region)
if price is None:
    st.error("No price found for this instance type or the load balancer.")
    st.stop()

tab_sim, tab_brief = st.tabs([":material/show_chart: Campaign simulation (hourly)",
                              ":material/table_chart: Brief example (Low 2 / Medium 3 / High 5 / Very high 8)"])

# ------------------------------------------------------------------ hourly simulation
with tab_sim:
    c1, c2, c3 = st.columns(3)
    requests_m = c1.number_input("Normal monthly requests (millions)", 0.5, 500.0, 8.0, 0.5)
    night = c2.slider("Night traffic (vs daily average)", 0.05, 1.0, 0.35, 0.05)
    weekend = c3.slider("Weekend factor", 0.5, 2.0, 1.15, 0.05)
    st.markdown("**Promotional campaigns** (day of month, length and traffic multiplier)")
    camp_df = st.data_editor(pd.DataFrame([vars(c) for c in S.DEFAULT_CAMPAIGNS]), num_rows="dynamic",
                             hide_index=True, width="stretch",
                             column_config={"start_day": st.column_config.NumberColumn("Start day (0-29)",
                                                                                       min_value=0, max_value=29),
                                            "days": st.column_config.NumberColumn("Days", min_value=1, max_value=30),
                                            "multiplier": st.column_config.NumberColumn("Traffic x", min_value=1.0,
                                                                                        step=0.1)})
    campaigns = [S.Campaign(str(r["name"]), int(r.start_day), int(r.days), float(r.multiplier))
                 for _, r in camp_df.dropna().iterrows()]
    profile = S.demand_profile(S.ProfileSpec(requests_m=requests_m, night_factor=night, weekend_factor=weekend,
                                             campaigns=campaigns))
    need = np.maximum(A.MIN_INSTANCES, np.ceil(profile.rps / capacity)).astype(int)   # instances per hour

    c1, c2, c3, c4 = st.columns(4)
    min_i = c1.number_input("ASG minimum", 1, 100, int(need.min()))
    max_i = c2.number_input("ASG maximum", 1, 200, max(int(need.max()), int(need.min())))
    fixed = c3.number_input("Fixed fleet size", 1, 200, int(need.max()),
                            help="Default: enough for the busiest hour, so the fixed fleet never runs short.")
    buffer = c4.number_input("Scaling buffer (extra instances)", 0, 10, 0,
                             help="Extra instances kept to absorb the minutes a scale-out takes.")
    result, hourly = S.compare(profile, model, price, min_i, max_i, fixed, buffer)

    f, a = result["fixed"], result["auto"]
    k1, k2, k3, k4 = st.columns(4)
    k1.metric("Fixed fleet monthly", ui.money(f["monthly_usd"]))
    k2.metric("Auto scaling monthly", ui.money(a["monthly_usd"]))
    k3.metric("Monthly savings", ui.money(result["savings_month_usd"]), f"{result['savings_pct']:.1f}%",
              delta_color="normal" if result["savings_month_usd"] > 0 else "inverse")
    k4.metric("Annual savings", ui.money(result["savings_annual_usd"], 0))
    if f["hours_under_capacity"] or a["hours_under_capacity"]:
        st.warning(f"Capacity shortfall: fixed fleet short in **{f['hours_under_capacity']} h**, auto scaling "
                   f"short in **{a['hours_under_capacity']} h** (demand above the maximum). Users would see slow "
                   "pages or errors in those hours.", icon=":material/warning:")

    st.dataframe(S.summary_table(result), hide_index=True, width="stretch",
                 column_config={"avg_instances": st.column_config.NumberColumn("Avg instances", format="%.2f"),
                                "instance_hours": st.column_config.NumberColumn("Instance-hours", format="%.0f"),
                                **{c: st.column_config.NumberColumn(c.replace("_usd", "").replace("_", " ").title(),
                                                                    format="$%.2f")
                                   for c in ["compute_usd", "lb_usd", "monthly_usd", "annual_usd"]}})

    long = hourly.melt(id_vars=["hour", "day"], value_vars=["required", "fixed", "auto"], var_name="series",
                       value_name="instances")
    fig = px.line(long, x="hour", y="instances", color="series", line_shape="hv",
                  title="Instances per hour: required vs fixed fleet vs auto scaling group",
                  labels={"hour": "Hour of the month"})
    for c in campaigns:
        fig.add_vrect(x0=c.start_day * 24, x1=(c.start_day + c.days) * 24, fillcolor="orange", opacity=0.12,
                      line_width=0, annotation_text=c.name, annotation_position="top left")
    st.plotly_chart(fig, width="stretch")
    st.plotly_chart(px.area(hourly, x="hour", y="rps", title="Simulated demand (requests/second)",
                            labels={"rps": "req/s", "hour": "Hour of the month"}), width="stretch")
    ui.download_csv(hourly, "scaling_hourly.csv", "Download hourly simulation (CSV)")

    st.markdown("#### Register the auto scaling group in Floci")
    st.caption("Stores the group definition (min / max / desired) with the Floci Auto Scaling API and reads it "
               "back. Floci does not run or bill real instances, so costs still come from the simulation above.")
    if st.button("Create / update ASG in Floci", icon=":material/cloud_upload:", disabled=not ui.floci_status()):
        try:
            st.json(S.register_asg(int(min_i), int(max_i), int(min_i), itype, region))
            st.badge("Floci API (actual response)", color="green")
        except Exception as exc:  # noqa: BLE001
            st.error(f"Floci Auto Scaling call failed: {exc}")

# ------------------------------------------------------------------ brief example
with tab_brief:
    st.caption("The brief's table: instances required at each workload level. Enter how many hours of the month "
               "the application spends at each level.")
    edit = st.data_editor(pd.DataFrame({"level": list(S.BRIEF_LEVEL_INSTANCES),
                                        "required_instances": list(S.BRIEF_LEVEL_INSTANCES.values()),
                                        "share_of_hours_pct": list(S.DEFAULT_LEVEL_HOURS_PCT.values())}),
                          hide_index=True, width="stretch", disabled=["level"])
    if abs(edit.share_of_hours_pct.sum() - 100) > 0.01:
        st.warning(f"Shares add up to {edit.share_of_hours_pct.sum():.0f}%; they are scaled to 100%.")
    mix = S.level_mix_compare(dict(zip(edit.level, edit.share_of_hours_pct)),
                              dict(zip(edit.level, edit.required_instances)), price.instance_hourly)
    lb = price.alb_hourly * A.HOURS_PER_MONTH
    fixed_total, auto_total = mix.fixed_usd.sum() + lb, mix.auto_usd.sum() + lb
    k1, k2, k3 = st.columns(3)
    k1.metric(f"Fixed ({int(mix.fixed_instances.iloc[0])} instances, 730 h)", ui.money(fixed_total))
    k2.metric("Auto scaling", ui.money(auto_total))
    k3.metric("Savings", ui.money(fixed_total - auto_total),
              f"{100 * (fixed_total - auto_total) / fixed_total:.1f}%" if fixed_total else None)
    st.dataframe(mix, hide_index=True, width="stretch",
                 column_config={c: st.column_config.NumberColumn(format="$%.2f")
                                for c in ["auto_usd", "fixed_usd", "savings_usd"]})
    st.plotly_chart(px.bar(mix.melt(id_vars="level", value_vars=["fixed_usd", "auto_usd"]), x="level", y="value",
                           color="variable", barmode="group", labels={"value": "Monthly USD", "level": ""},
                           title=f"Compute cost per level ({itype})"), width="stretch")
    st.caption(f"Both include one ALB at ${price.alb_hourly}/h (${lb:,.2f}/month). Capacity units are the same "
               "for both, because they depend on traffic, not on the instance count, so they are left out here.")

ui.assumptions_panel({
    "Pricing model": "On-Demand for both approaches",
    "Instance price": f"{itype}: ${price.instance_hourly:.4f}/h ({price.source})",
    "Load balancer": f"ALB ${price.alb_hourly}/h + ${price.lcu_hourly}/LCU-h; LCU = req/s / {A.ALB_RPS_PER_LCU:g}",
    "Auto scaling": "Instances follow the hourly need instantly (plus buffer); real scale-out takes minutes",
    "Monthly scaling": "Profile hours scaled to 730 h",
})
