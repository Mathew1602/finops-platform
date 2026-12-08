"""Bonus features A + B: Cost Forecasting and Cost Anomaly Detection."""

import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

from finops import assumptions as A
from finops import forecast as F
from finops import ui

ui.page_setup("Forecast and Anomalies", ":material/query_stats:")
st.title("Cost Forecasting and Anomaly Detection")
st.caption("Bonus features: predict future cloud expenditure and flag unusual daily spending. Floci does not "
           "support Cost Explorer `get_cost_forecast`, so both are calculated from the billing records.")

df = ui.get_billing()
ui.simulated_notice("Forecasts and anomalies are calculated from the synthetic billing dataset.")
tab_fc, tab_an = st.tabs([":material/timeline: Forecast", ":material/crisis_alert: Anomalies"])

# ------------------------------------------------------------------ forecast
with tab_fc:
    c1, c2, c3 = st.columns(3)
    method = c1.selectbox("Method", F.METHODS)
    months = c2.slider("Months ahead", 1, 12, 3)
    scope = c3.selectbox("Scope", ["All spend"] + sorted(df.department.unique()))
    data = df if scope == "All spend" else df[df.department == scope]
    budget = A.COMPANY_BUDGET if scope == "All spend" else A.DEPARTMENT_BUDGETS.get(scope)

    daily, monthly = F.forecast(data, months, method)
    fig = go.Figure()
    act = daily[daily.kind == "actual"]
    fc = daily[daily.kind == "forecast"]
    fig.add_scatter(x=act.date, y=act.cost_usd, name="Actual (simulated)", mode="lines", line=dict(width=1))
    fig.add_scatter(x=act.date, y=act.fitted, name="Fitted trend", mode="lines", line=dict(dash="dot"))
    fig.add_scatter(x=fc.date, y=fc.cost_usd, name="Forecast", mode="lines", line=dict(width=3))
    fig.update_layout(title=f"Daily spend and {method.lower()} forecast", yaxis_title="USD / day")
    st.plotly_chart(fig, width="stretch")

    st.dataframe(monthly.drop(columns=["source"]), hide_index=True, width="stretch",
                 column_config={"month": st.column_config.DateColumn("Month", format="MMM YYYY"),
                                **{c: st.column_config.NumberColumn(c.replace("_usd", "").replace("_", " "),
                                                                    format="$%.0f")
                                   for c in ["actual_to_date_usd", "forecast_usd", "low_usd", "high_usd"]}})
    if budget:
        breach = F.first_breach(monthly, budget)
        if breach is not None:
            st.warning(f"Forecast spend for **{scope}** passes its ${budget:,.0f} monthly budget in "
                       f"**{breach:%B %Y}**.", icon=":material/warning:")
        else:
            st.success(f"Forecast spend for **{scope}** stays within its ${budget:,.0f} monthly budget.")

    st.markdown("#### Backtest: forecast the last complete month from the months before it")
    bt = [b for b in (F.backtest(data, m) for m in F.METHODS) if b]
    if bt:
        st.dataframe(bt, hide_index=True, width="stretch",
                     column_config={"month": st.column_config.DateColumn(format="MMM YYYY"),
                                    "actual_usd": st.column_config.NumberColumn(format="$%.0f"),
                                    "forecast_usd": st.column_config.NumberColumn(format="$%.0f"),
                                    "error_pct": st.column_config.NumberColumn("Error", format="%+.1f%%")})
    ui.download_csv(monthly, "cost_forecast.csv", "Download forecast (CSV)")
    st.caption("Linear regression fits a straight line to daily spend; compound growth fits a constant % growth; "
               "the moving average assumes spend stays at the last 30 days' level. The range is a 95% band "
               "assuming independent daily noise.")

# ------------------------------------------------------------------ anomalies
with tab_an:
    c1, c2, c3 = st.columns(3)
    level = c1.selectbox("Check spend by", ["Department + service", "Service", "Total"])
    ratio = c2.slider("Flag when cost is at least x expected", 1.2, 5.0, 1.5, 0.1)
    z = c3.slider("... and more than z standard deviations above", 1.0, 6.0, 3.0, 0.5)
    by = {"Department + service": ["department", "service"], "Service": ["service"], "Total": None}[level]
    an = F.detect_anomalies(df, by, ratio=ratio, z=z)
    st.metric("Anomalies found", len(an), f"{ui.money(an.excess_usd.sum(), 0)} above expected" if len(an) else None,
              delta_color="off")
    if an.empty:
        st.success("No unusual days with these settings.")
    else:
        st.dataframe(an, hide_index=True, width="stretch",
                     column_config={"date": st.column_config.DateColumn(format="DD MMM YYYY"),
                                    **{c: st.column_config.NumberColumn(c.replace("_usd", ""), format="$%.2f")
                                       for c in ["cost_usd", "expected_usd", "std_usd", "excess_usd"]},
                                    "ratio": st.column_config.NumberColumn("x expected", format="%.1fx"),
                                    "z_score": st.column_config.NumberColumn(format="%.1f")})
        pick = an.iloc[0]
        mask = True
        for col in by or []:
            mask = mask & (df[col] == pick[col])
        series = (df[mask] if by else df).groupby("date").cost_usd.sum().reset_index()
        title = " / ".join(str(pick[c]) for c in by) if by else "Total spend"
        fig = px.line(series, x="date", y="cost_usd", title=f"Largest anomaly: {title}",
                      labels={"cost_usd": "USD / day", "date": ""})
        fig.add_scatter(x=[pick.date], y=[pick.cost_usd], mode="markers", marker=dict(size=14, color="red"),
                        name="Anomaly")
        st.plotly_chart(fig, width="stretch")
        ui.download_csv(an, "cost_anomalies.csv", "Download anomalies (CSV)", key="an_csv")
    st.caption("Expected = median of the previous 28 days for the same group. The brief's example (average $100, "
               "today $250) is 2.5x expected and is flagged. The synthetic dataset contains three injected spikes: "
               "a runaway Athena job, a promotion-day EC2 surge and a backup misconfiguration.")
