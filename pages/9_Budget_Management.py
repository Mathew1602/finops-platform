"""Module 9: Cloud Budget Management."""

import pandas as pd
import plotly.express as px
import streamlit as st

from finops import assumptions as A
from finops import budgets as G
from finops import ui

ui.page_setup("Budget Management", ":material/savings:")
st.title("Budget Management")
st.caption("Module 9: monthly departmental budgets, thresholds, utilisation and warnings. Budgets are created "
           "in the Floci AWS Budgets API; spend comes from the simulated billing dataset.")

df = ui.get_billing()
ui.simulated_notice("Spend is from the synthetic billing dataset, because Floci's Budgets API reports $0 actual "
                    "spend.")

# ------------------------------------------------------------------ budgets and thresholds
with st.sidebar:
    st.subheader("Thresholds (% of budget)")
    notice = st.number_input("Notice", 1, 100, A.BUDGET_THRESHOLDS[0])
    warn = st.number_input("Warning", 1, 100, A.BUDGET_THRESHOLDS[1])
    reached = st.number_input("Budget reached", 1, 200, A.BUDGET_THRESHOLDS[2])
    thresholds = [notice, warn, reached]
    company_budget = st.number_input("Company monthly budget ($)", 0, 1_000_000, A.COMPANY_BUDGET, 100)

st.subheader("Monthly budgets")
st.caption("Defaults are the brief's departmental budgets. Edit an amount to see the status change.")
edited = st.data_editor(pd.DataFrame({"department": list(A.DEPARTMENT_BUDGETS),
                                      "monthly_budget_usd": list(A.DEPARTMENT_BUDGETS.values())}),
                        hide_index=True, width="stretch", disabled=["department"],
                        column_config={"monthly_budget_usd": st.column_config.NumberColumn(
                            "Monthly budget", format="$%d", min_value=0)})
budgets = dict(zip(edited.department, edited.monthly_budget_usd.astype(float)))

months = G.month_options(df)
month = st.selectbox("Month", months, format_func=lambda m: m.strftime("%B %Y"),
                     index=1 if len(months) > 1 else 0,
                     help="The newest month is incomplete, so it also shows a month-end forecast.")
table = G.budget_status(df, month, budgets, company_budget, thresholds)
partial = table.attrs["partial"]
if partial:
    st.info(f"{month:%B %Y} is incomplete: {table.attrs['days_covered']} of {table.attrs['days_in_month']} days. "
            "Forecast = spend so far / days covered x days in month.", icon=":material/schedule:")

# ------------------------------------------------------------------ status cards
cols = st.columns(len(table))
for col, r in zip(cols, table.itertuples()):
    with col.container(border=True):
        st.markdown(f"**{r.department}**")
        st.metric("Spend" if not partial else "Spend to date", ui.money(r.actual_usd, 0),
                  f"{r.utilisation_pct:.0f}% of {ui.money(r.budget_usd, 0)}", delta_color="off")
        ui.status_badge(r.status)
        if partial:
            st.caption(f"Forecast: {ui.money(r.forecast_usd, 0)} ({r.forecast_pct:.0f}%)")

for level, msg in G.warnings(table):
    getattr(st, level)(msg, icon={"error": ":material/error:", "warning": ":material/warning:",
                                  "info": ":material/info:"}[level])

st.subheader("Budget performance")
show = table[["department", "budget_usd", "actual_usd", "remaining_usd", "utilisation_pct", "status"]
             + (["forecast_usd", "forecast_pct", "forecast_status"] if partial else [])]
st.dataframe(show, hide_index=True, width="stretch",
             column_config={"budget_usd": st.column_config.NumberColumn("Budget", format="$%.0f"),
                            "actual_usd": st.column_config.NumberColumn("Actual", format="$%.2f"),
                            "remaining_usd": st.column_config.NumberColumn("Remaining", format="$%.2f"),
                            "utilisation_pct": st.column_config.ProgressColumn("Utilisation", format="%.1f%%",
                                                                               min_value=0, max_value=150),
                            "forecast_usd": st.column_config.NumberColumn("Month-end forecast", format="$%.0f"),
                            "forecast_pct": st.column_config.NumberColumn("Forecast %", format="%.0f%%")})

c1, c2 = st.columns(2)
with c1:
    dept = table[table.department != G.COMPANY]
    fig = px.bar(dept, x="department", y=["actual_usd"], barmode="group", title="Spend vs budget",
                 labels={"value": "USD", "department": ""})
    fig.add_scatter(x=dept.department, y=dept.budget_usd, mode="markers", marker_symbol="line-ew-open",
                    marker=dict(size=40, line=dict(width=3)), name="Budget")
    st.plotly_chart(fig, width="stretch")
with c2:
    hist = G.history(df, budgets, company_budget)
    fig = px.line(hist, x="month", y="utilisation_pct", color="department", markers=True,
                  title="Budget utilisation by month (complete months)",
                  labels={"utilisation_pct": "% of budget", "month": ""})
    for t, name in zip(thresholds, ["notice", "warning", "reached"]):
        fig.add_hline(y=t, line_dash="dot", annotation_text=f"{t}% {name}")
    st.plotly_chart(fig, width="stretch")

ui.download_csv(show.assign(month=f"{month:%Y-%m}", source="simulated spend"), f"budgets_{month:%Y_%m}.csv",
                "Download budget report (CSV)")

st.markdown("#### Threshold rules")
st.table(pd.DataFrame({"Utilisation": [f"Below {warn}%", f"{warn}% to below {reached}%", f"Exactly {reached}%",
                                       f"Above {reached}%"],
                       "Status": ["Normal (notice at %d%%)" % notice, "Warning", "Budget reached",
                                  "Budget exceeded"]}))

# ------------------------------------------------------------------ Floci Budgets API
st.divider()
st.subheader("Floci AWS Budgets API")
st.caption("Creates one monthly COST budget per department (scoped by the Department tag) plus the company "
           "budget, each with ACTUAL alerts at every threshold and a FORECASTED alert at 100%, then reads them back.")
c1, c2 = st.columns([1, 3])
online = ui.floci_status()
if c1.button("Create / update budgets in Floci", icon=":material/cloud_upload:", disabled=not online):
    try:
        n = G.sync_budgets(budgets, company_budget, thresholds)
        c2.success(f"Created {n} budgets in Floci.")
    except Exception as exc:  # noqa: BLE001
        c2.error(f"create_budget failed: {exc}")
if online:
    try:
        stored = G.read_budgets()
        if stored.empty:
            st.info("No budgets in Floci yet. Click the button to create them.")
        else:
            ui.source_badges(stored)
            st.dataframe(stored, hide_index=True, width="stretch",
                         column_config={"limit_usd": st.column_config.NumberColumn("Limit", format="$%.0f"),
                                        "floci_actual_spend_usd": st.column_config.NumberColumn(
                                            "Actual spend (Floci)", format="$%.2f")})
            st.caption("Floci stores the budgets and notifications but always reports $0 actual spend, which is "
                       "why the status above uses the simulated billing data.")
    except Exception as exc:  # noqa: BLE001
        st.error(f"describe_budgets failed: {exc}")
else:
    st.warning("Floci is offline, so budgets cannot be created in the Budgets API.")
