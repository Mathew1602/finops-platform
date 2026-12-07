"""Module 11: Cost Allocation and Resource Tagging."""

import pandas as pd
import plotly.express as px
import streamlit as st

from finops import allocation as L
from finops import billing as B
from finops import ui

ui.page_setup("Cost Allocation", ":material/sell:")
st.title("Cost Allocation and Resource Tagging")
st.caption("Module 11: understand expenditure by department, project and environment using cost allocation tags, "
           "and find resources with missing or incomplete tags.")

df = ui.get_billing()
tab_cost, tab_tags = st.tabs([":material/pie_chart: Cost allocation (billing records)",
                              ":material/label: Resource tags (Floci)"])

# ================================================================== cost allocation
with tab_cost:
    ui.simulated_notice("Cost records are from the synthetic billing dataset; missing tags show as `(untagged)`.")
    months = B.full_months(df)
    period = st.selectbox("Period", ["Last complete month", "Last 3 complete months", "All data"])
    if period == "Last complete month" and months:
        data = B.filter_period(df, *B.month_bounds(months[-1]))
        label = months[-1].strftime("%B %Y")
    elif period == "Last 3 complete months" and len(months) >= 3:
        data = B.filter_period(df, months[-3], B.month_bounds(months[-1])[1])
        label = f"{months[-3]:%b} - {months[-1]:%b %Y}"
    else:
        data, label = df, "all data"

    cov = L.coverage(data).set_index("tag_status")
    total = data.cost_usd.sum()
    k1, k2, k3, k4 = st.columns(4)
    k1.metric(f"Spend ({label})", ui.money(total, 0))
    k2.metric("Fully tagged", f"{cov.loc['Fully tagged', 'share_pct']:.1f}%")
    k3.metric("Incomplete tags", ui.money(cov.loc["Incomplete tags", "cost_usd"], 0),
              f"{cov.loc['Incomplete tags', 'share_pct']:.1f}%", delta_color="off")
    k4.metric("Untagged", ui.money(cov.loc["Untagged", "cost_usd"], 0),
              f"{cov.loc['Untagged', 'share_pct']:.1f}% unallocated", delta_color="off")

    c1, c2, c3 = st.columns(3)
    for col, dim, title in [(c1, "department", "Expenditure by department"),
                            (c2, "project", "Expenditure by project"),
                            (c3, "environment", "Expenditure by environment")]:
        col.plotly_chart(px.pie(L.allocate(data, dim), names=dim, values="cost_usd", hole=0.45, title=title),
                         width="stretch")

    dim = st.segmented_control("Allocate by", ["department", "project", "environment", "owner", "cost_center"],
                               default="department")
    alloc = L.allocate(data, dim or "department")
    st.dataframe(alloc, hide_index=True, width="stretch",
                 column_config={"cost_usd": st.column_config.NumberColumn("Spend", format="$%.2f"),
                                "share_pct": st.column_config.ProgressColumn("Share", format="%.1f%%",
                                                                             min_value=0, max_value=100)})

    m = B.monthly(data, "department")
    st.plotly_chart(px.bar(m, x="month", y="cost_usd", color="department", title="Monthly spend by Department tag",
                           labels={"cost_usd": "USD", "month": ""}), width="stretch")

    st.subheader("Spend with missing tags")
    c1, c2 = st.columns([2, 3])
    with c1:
        st.dataframe(L.missing_tag_costs(data), hide_index=True, width="stretch",
                     column_config={"cost_usd": st.column_config.NumberColumn("Spend without this tag",
                                                                              format="$%.2f"),
                                    "share_pct": st.column_config.NumberColumn("Share", format="%.1f%%")})
    with c2:
        st.dataframe(L.untagged_detail(data), hide_index=True, width="stretch",
                     column_config={"cost_usd": st.column_config.NumberColumn("Spend", format="$%.2f")})

    st.subheader("Showback including untagged spend")
    st.caption("Untagged spend in an account used by only one department is traced back to it; any rest is shared "
               "in proportion to tagged spend. An estimate for discussion, not a substitute for fixing the tags.")
    sb = L.showback(data)
    st.dataframe(sb, hide_index=True, width="stretch",
                 column_config={c: st.column_config.NumberColumn(c.replace("_usd", "").replace("_", " "),
                                                                 format="$%.2f") for c in sb.columns if c.endswith("usd")})
    report = L.allocation_report(data)
    ui.download_csv(report, "cost_allocation_report.csv", "Download cost allocation report (CSV)")

# ================================================================== resource tags in Floci
with tab_tags:
    st.caption("Creates sample EC2 instances and S3 buckets in Floci with the required tags (some deliberately "
               "incomplete), then reads the tags back. Required tags: " + ", ".join(L.REQUIRED_TAGS) + ".")
    online = ui.floci_status()
    c1, c2 = st.columns([1, 3])
    if c1.button("Create sample resources in Floci", icon=":material/add_circle:", disabled=not online):
        try:
            made = L.create_sample_resources()
            c2.success(f"Created {made['ec2']} EC2 instances and {made['s3']} S3 buckets "
                       "(existing ones are kept).")
        except Exception as exc:  # noqa: BLE001
            c2.error(f"Creating resources failed: {exc}")

    tags = pd.DataFrame()
    if online:
        try:
            tags = L.read_resource_tags()
        except Exception as exc:  # noqa: BLE001
            st.error(f"Reading tags from Floci failed: {exc}")
    if tags.empty:
        st.info("No sample resources in Floci yet (or Floci is offline). Showing the planned resources instead.")
        tags = L.offline_resource_tags()
    ui.source_badges(tags)

    counts = tags.tag_status.value_counts()
    k1, k2, k3 = st.columns(3)
    k1.metric("Fully tagged", int(counts.get("Fully tagged", 0)))
    k2.metric("Incomplete tags", int(counts.get("Incomplete tags", 0)))
    k3.metric("Untagged", int(counts.get("Untagged", 0)))

    status_filter = st.multiselect("Show", ["Fully tagged", "Incomplete tags", "Untagged"],
                                   default=["Incomplete tags", "Untagged"])
    st.dataframe(tags[tags.tag_status.isin(status_filter)], hide_index=True, width="stretch")
    st.plotly_chart(px.histogram(tags, x="resource_type", color="tag_status", barmode="group",
                                 title="Tag compliance by resource type"), width="stretch")
    ui.download_csv(tags, "resource_tag_compliance.csv", "Download tag compliance (CSV)", key="tags_csv")
    st.info("Floci finding: the Resource Groups Tagging API (`get_resources`) returns no resources even when they "
            "are tagged, so tags are read per service: `ec2.describe_instances` and `s3.get_bucket_tagging`.",
            icon=":material/info:")
