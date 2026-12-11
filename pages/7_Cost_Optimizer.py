"""Module 7: Intelligent Cost Optimization Engine."""

import plotly.express as px
import streamlit as st

from finops import assumptions as A
from finops import optimizer as O
from finops import storage as S
from finops import ui

ui.page_setup("Cost Optimizer", ":material/auto_fix_high:")
st.title("Cost Optimization Engine")
st.caption("Module 7: a rule-based engine that reads the findings of the other modules, recommends cost-saving "
           "actions, estimates and ranks the savings, and checks the 15% cost-reduction target.")

# ------------------------------------------------------------------ settings
with st.sidebar:
    st.subheader("Optimisation choices")
    policy = st.selectbox("Storage lifecycle policy", list(S.POLICIES)[1:], index=1)
    backup = st.selectbox("Backup retention", [o[0] for o in S.RETENTION_OPTIONS if "current" not in o[0]], index=2)
    sched = st.toggle("Schedule non-production instances", True)
    commit = st.toggle("Commitment pricing for steady workloads", True)
    spot = st.toggle("Spot for interruption-tolerant jobs", True)
    asg = st.toggle("Auto scaling for the web tier", True)
    max_risk = st.select_slider("Count recommendations up to risk", ["None", "Low", "Medium", "High"], "Medium",
                                help="Riskier recommendations are still listed, but not counted in the savings.")

res = ui.run_optimizer(policy, backup, sched, commit, spot, asg, max_risk)
recs, plan = res["recommendations"], res["plan"]
# ------------------------------------------------------------------ target check
target_pct = A.COST_REDUCTION_TARGET * 100
k1, k2, k3, k4 = st.columns(4)
k1.metric(f"Current spend ({res['month']:%b %Y})", ui.money(res["current_total"], 0))
k2.metric("Identified savings / month", ui.money(res["savings_counted"], 0), f"-{res['reduction_pct']:.1f}%",
          delta_color="inverse")
k3.metric("Optimised monthly spend", ui.money(res["optimized_total"], 0),
          f"budget {ui.money(A.COMPANY_BUDGET, 0)}", delta_color="off")
k4.metric(f"{target_pct:.0f}% target", ui.money(res["target_savings"], 0) + "/month",
          "met" if res["meets_target"] else "not met", delta_color="normal" if res["meets_target"] else "inverse")

if res["safe_meets_target"]:
    st.success(f"**The {target_pct:.0f}% target can be met without performance or availability risk.** "
               f"Recommendations with no or low performance risk alone save {ui.money(res['savings_safe'], 0)} "
               f"per month ({res['safe_reduction_pct']:.1f}%), against a target of "
               f"{ui.money(res['target_savings'], 0)}.", icon=":material/task_alt:")
elif res["meets_target"]:
    st.warning(f"The target is met only when medium-risk recommendations are included. Low-risk items save "
               f"{res['safe_reduction_pct']:.1f}%.", icon=":material/warning:")
else:
    st.error(f"The selected recommendations save {res['reduction_pct']:.1f}%, short of the {target_pct:.0f}% "
             "target.", icon=":material/error:")

# ------------------------------------------------------------------ recommendations
st.subheader("Recommendations ranked by financial impact")
c1, c2 = st.columns([3, 2])
with c1:
    by_rule = recs[recs.counted].groupby("rule").savings_month_usd.sum().sort_values().reset_index()
    by_rule["effect"] = by_rule.savings_month_usd.map(lambda v: "Cost increase" if v < 0 else "Saving")
    by_rule["label"] = by_rule.savings_month_usd.map(lambda v: f"-${-v:,.0f}" if v < 0 else f"${v:,.0f}")
    fig = px.bar(by_rule, x="savings_month_usd", y="rule", orientation="h", text="label", color="effect",
                 color_discrete_map={"Saving": "#2a66c4", "Cost increase": "#e0533d"},
                 title="Monthly savings by rule", labels={"savings_month_usd": "USD / month", "rule": "", "effect": ""})
    fig.update_traces(textposition="outside", cliponaxis=False)
    fig.update_yaxes(categoryorder="array", categoryarray=by_rule.rule.tolist())
    fig.add_vline(x=0, line_width=1, line_color="#888")
    st.plotly_chart(fig, width="stretch")
    if (by_rule.savings_month_usd < 0).any():
        st.caption("Red bars cost more than today: auto scaling adds capacity the fixed web tier lacks at peak "
                   "hours, so it fixes a performance problem rather than saving money.")
with c2:
    risk = recs[recs.counted].groupby("performance_risk").savings_month_usd.sum().reset_index()
    st.plotly_chart(px.pie(risk, names="performance_risk", values="savings_month_usd", hole=0.5,
                           title="Savings by performance risk"), width="stretch")

st.dataframe(recs[["priority", "rule", "problem", "resource", "department", "recommendation", "current_monthly_usd",
                   "optimized_monthly_usd", "savings_month_usd", "savings_annual_usd", "performance_risk", "counted",
                   "extrapolated", "evidence"]], hide_index=True, width="stretch",
             column_config={**{c: st.column_config.NumberColumn(c.replace("_usd", "").replace("_", " "),
                                                                format="$%.2f")
                               for c in ["current_monthly_usd", "optimized_monthly_usd", "savings_month_usd",
                                         "savings_annual_usd"]},
                            "counted": st.column_config.CheckboxColumn("Counted"),
                            "extrapolated": st.column_config.CheckboxColumn(
                                "Extrapolated", help="Module 13's % saving applied to the S3 / Backup spend in "
                                                     "the billing data.")})
ui.download_csv(recs, "optimization_recommendations.csv", "Download recommendations (CSV)")

# ------------------------------------------------------------------ original vs optimised
st.subheader("Original vs optimised infrastructure")
svc = O.service_comparison(res)
c1, c2 = st.columns(2)
with c1:
    st.plotly_chart(px.bar(svc.melt(id_vars="service", value_vars=["original_usd", "optimized_usd"]), x="service",
                           y="value", color="variable", barmode="group", title="Monthly spend by service",
                           labels={"value": "USD", "service": ""}), width="stretch")
with c2:
    st.dataframe(svc, hide_index=True, width="stretch",
                 column_config={c: st.column_config.NumberColumn(c.replace("_usd", ""), format="$%.2f")
                                for c in ["original_usd", "savings_usd", "optimized_usd"]})
st.markdown("**EC2 fleet: instance by instance**")
st.dataframe(plan, hide_index=True, width="stretch",
             column_config={"original_monthly_usd": st.column_config.NumberColumn("Original", format="$%.2f"),
                            "optimized_monthly_usd": st.column_config.NumberColumn("Optimised", format="$%.2f")})
fleet, bill_ec2 = res["fleet_vs_billing_ec2"]
st.caption(f"The sample fleet (Module 10) costs {ui.money(fleet, 0)}/month On-Demand, close to the "
           f"{ui.money(bill_ec2, 0)} of EC2 in the billing data, so its savings are applied to the bill directly.")

st.info("Every recommendation is **hypothetical** until its performance and availability effects are tested, "
        "as the brief requires. Rules are applied in order per instance (terminate, downsize, then schedule / "
        "commit / Spot), so savings are not counted twice.", icon=":material/science:")

with st.expander("Optimisation rules", icon=":material/rule:"):
    st.markdown("""
| Rule | Problem | Recommendation | Evidence from |
|---|---|---|---|
| R1 | Unused EC2 instances | Stop or terminate after verification | Module 10 |
| R2 | Under-utilised EC2 instances | Downsize | Module 10 |
| R3 | Excessive storage | Shrink over-provisioned EBS volumes | Module 10 |
| R4 | Compute needed only at specific times | Schedule non-production instances | Module 10 |
| R5 | Continuous high-cost workloads | Commitment-based pricing (EC2, RDS) | Modules 5, 10 |
| R6 | Interruption-tolerant batch jobs | Spot instances | Modules 5, 10 |
| R7 | Infrequently accessed S3 data | Lifecycle policy / storage class | Module 13 |
| R8 | Unnecessary backups | Review retention | Module 13 |
| R9 | Missing resource tags | Implement cost allocation tags | Module 11 |
| R10 | High compute demand at peaks | Auto scaling | Modules 10, 12 |
""")
ui.assumptions_panel({
    "Baseline": f"Simulated spend for {res['month']:%B %Y}, the last complete month",
    "Commitments": f"EC2 1-yr Reserved rate from the catalog; RDS {A.RDS_RESERVED_1YR_DISCOUNT:.0%} discount",
    "Scheduling": f"{A.OFFICE_HOURS_PER_MONTH} h/month (weekdays 08:00-20:00)",
    "Storage and backup": "Module 13 % saving applied to billing S3 / AWS Backup spend (extrapolated)",
    "Risk levels": "None / Low: no expected effect on performance or availability; Medium: needs design work "
                   "(Spot retries) or business approval (shorter restore window); High: likely user impact",
})
