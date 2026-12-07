"""Module 10: Resource Utilization and Rightsizing Analysis."""

import plotly.express as px
import streamlit as st

from finops import assumptions as A
from finops import utilization as U
from finops import ui

ui.page_setup("Resource Utilization", ":material/speed:")
st.title("Resource Utilization and Rightsizing")
st.caption("Module 10: find under-utilised and over-provisioned EC2 instances from CPU, memory and network data, "
           "recommend alternative instance types and estimate the savings.")

catalog, _ = ui.get_catalog()
billing = ui.get_billing()
end = billing.date.max().date()


@st.cache_data(show_spinner="Loading utilisation metrics...")
def metrics(end_date):
    return U.load_metrics(end_date)


@st.cache_data(show_spinner=False)
def analysis(m, cat):
    return U.analyze(m, cat)


m = metrics(end)
a = analysis(m, catalog)
ui.simulated_notice("CPU, memory and network values are generated (`data/utilization_metrics.csv`), 30 days of "
                    "hourly data for a sample fleet.")
ui.source_badges(["simulated"] + a.price_source.unique().tolist())

# ------------------------------------------------------------------ KPIs
savings = a.savings_month_usd.sum()
k1, k2, k3, k4 = st.columns(4)
k1.metric("Instances analysed", len(a))
k2.metric("Fleet monthly cost", ui.money(a.monthly_usd.sum() + a.ebs_monthly_usd.sum(), 0))
k3.metric("Rightsizing opportunities", int(a.finding.isin(["Under-utilised", "Possibly unused"]).sum()))
k4.metric("Potential monthly savings", ui.money(savings, 0), f"{ui.money(savings * 12, 0)}/year", delta_color="off")

c1, c2 = st.columns([3, 2])
with c1:
    fig = px.scatter(a, x="cpu_p95", y="mem_p95", size="monthly_usd", color="finding", hover_name="instance",
                     hover_data=["instance_type", "cpu_avg", "role"],
                     labels={"cpu_p95": "p95 CPU %", "mem_p95": "p95 memory %"},
                     title="CPU vs memory (bubble = monthly cost)")
    fig.add_vline(x=A.RIGHTSIZE_TARGET_CPU, line_dash="dot", annotation_text="CPU target")
    fig.add_hline(y=A.RIGHTSIZE_TARGET_MEM, line_dash="dot", annotation_text="memory target")
    st.plotly_chart(fig, width="stretch")
with c2:
    st.plotly_chart(px.bar(a[a.savings_month_usd > 0].sort_values("savings_month_usd"), x="savings_month_usd",
                           y="instance", orientation="h", color="finding", title="Estimated monthly savings",
                           labels={"savings_month_usd": "USD / month", "instance": ""}), width="stretch")

# ------------------------------------------------------------------ table
st.subheader("Rightsizing analysis")
findings = st.multiselect("Show findings", sorted(a.finding.unique()), default=sorted(a.finding.unique()))
view = a[a.finding.isin(findings)]
st.dataframe(view[["instance", "role", "department", "instance_type", "vcpus", "memory_gib", "cpu_avg", "cpu_p95",
                   "cpu_max", "mem_p95", "net_avg_mbps", "monthly_usd", "finding", "recommended_type",
                   "recommended_monthly_usd", "savings_month_usd", "recommendation", "notes"]],
             hide_index=True, width="stretch",
             column_config={**{c: st.column_config.NumberColumn(c.replace("_", " "), format="%.0f%%")
                               for c in ["cpu_avg", "cpu_p95", "cpu_max", "mem_p95"]},
                            "net_avg_mbps": st.column_config.NumberColumn("Network Mbps", format="%.1f"),
                            **{c: st.column_config.NumberColumn(c.replace("_usd", "").replace("_", " "),
                                                                format="$%.2f")
                               for c in ["monthly_usd", "recommended_monthly_usd", "savings_month_usd"]}})
ui.download_csv(a, "rightsizing_analysis.csv", "Download analysis (CSV)")

st.warning("A low CPU figure alone does not make an instance unnecessary. Each finding also checks memory, "
           "network and peak usage. For example, **ecom-cache-01** has under 10% CPU but is memory-bound, and the "
           "batch servers peak above 90%, so neither is downsized. Treat every recommendation as hypothetical until "
           "it has been tested against workload peaks and application requirements.", icon=":material/rule:")

# ------------------------------------------------------------------ trends
st.subheader("Utilisation over time")
pick = st.multiselect("Instances", a.instance.tolist(), default=["EC2-01", "EC2-02", "EC2-03", "EC2-04"])
if pick:
    sub = m[m.instance.isin(pick)]
    c1, c2 = st.columns(2)
    c1.plotly_chart(px.line(sub, x="timestamp", y="cpu_pct", color="instance", title="CPU % (hourly)",
                            labels={"cpu_pct": "CPU %", "timestamp": ""}), width="stretch")
    c2.plotly_chart(px.line(sub, x="timestamp", y="mem_pct", color="instance", title="Memory % (hourly)",
                            labels={"mem_pct": "Memory %", "timestamp": ""}), width="stretch")
    st.caption("EC2-01 to EC2-04 reproduce the brief's example dataset (15%, 85%, 20% and 70% average CPU).")

# ------------------------------------------------------------------ CloudWatch
st.divider()
st.subheader("Floci CloudWatch")
st.caption(f"Publishes the latest hours of CPU and memory to Floci CloudWatch (namespace `{U.CW_NAMESPACE}`) "
           "with put_metric_data, then reads them back with get_metric_statistics. The values are still the "
           "simulated ones; this shows the CloudWatch collection path. Floci accepts about 20 points per call, "
           "so publishing takes a little while.")
online = ui.floci_status()
c1, c2 = st.columns([1, 3])
days = c1.select_slider("Days to publish", [1, 2, 3], 1, disabled=not online)
if c1.button("Publish to CloudWatch", icon=":material/cloud_upload:", disabled=not online):
    bar = c2.progress(0.0, "Publishing...")
    try:
        n = U.publish_to_cloudwatch(m, days, progress=lambda f: bar.progress(f, "Publishing..."))
        bar.progress(1.0, f"Published {n:,} data points.")
    except Exception as exc:  # noqa: BLE001
        c2.error(f"put_metric_data failed: {exc}")
if online and st.button("Read back from CloudWatch", icon=":material/cloud_download:"):
    try:
        cw = U.read_from_cloudwatch(days)
        if cw.empty:
            st.info("No CloudWatch data yet. Publish first.")
        else:
            ui.source_badges(cw)
            summary = cw.groupby(["instance", "metric"]).agg(points=("average", "size"), avg=("average", "mean"),
                                                             max=("maximum", "max")).reset_index()
            st.dataframe(summary, hide_index=True, width="stretch",
                         column_config={"avg": st.column_config.NumberColumn(format="%.1f%%"),
                                        "max": st.column_config.NumberColumn(format="%.1f%%")})
    except Exception as exc:  # noqa: BLE001
        st.error(f"get_metric_statistics failed: {exc}")

ui.assumptions_panel({
    "Pricing": "On-Demand Linux, 730 h/month; EBS gp3",
    "Under-utilised": f"A cheaper type keeps projected p95 CPU <= {A.RIGHTSIZE_TARGET_CPU:.0f}% and p95 memory <= "
                      f"{A.RIGHTSIZE_TARGET_MEM:.0f}% (projection scales with vCPUs / memory)",
    "Possibly unused": f"p95 CPU < {A.IDLE_CPU_P95:.0f}% and network < {A.IDLE_NETWORK_MBPS:g} Mbps",
    "Burstable t3": "Only suggested when projected average CPU stays under 20% (CPU credit baseline)",
    "Candidate families": ", ".join(A.RIGHTSIZE_FAMILIES),
    "EBS": f"Volumes under {A.EBS_LOW_USE_PCT:.0f}% used are shrunk to about {A.EBS_TARGET_USE_PCT:.0f}% use",
})
