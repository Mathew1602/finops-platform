"""Module 13: Storage Lifecycle and Backup Cost Optimization."""

import pandas as pd
import plotly.express as px
import streamlit as st

from finops import assumptions as A
from finops import storage as S
from finops import ui

ui.page_setup("Storage and Backup", ":material/inventory_2:")
st.title("Storage and Backup Optimization")
st.caption("Module 13: analyse storage by age and access frequency, compare storage classes, simulate lifecycle "
           "policies and backup retention periods, and estimate the savings.")

catalog, _ = ui.get_catalog()
region = st.sidebar.selectbox("Region", list(A.REGIONS), format_func=lambda r: f"{r} ({A.REGIONS[r]})")


@st.cache_data(show_spinner="Loading storage inventory...")
def inventory():
    return S.add_groups(S.load_inventory())


inv = inventory()
ui.simulated_notice("The object inventory (`data/storage_inventory.csv`) and the backup resources are generated; "
                    "their totals follow the brief's storage table.")
tab_usage, tab_classes, tab_policy, tab_backup = st.tabs(
    [":material/folder: Storage usage", ":material/compare: Storage classes",
     ":material/autorenew: Lifecycle policies", ":material/backup: Backups"])

# ------------------------------------------------------------------ usage
with tab_usage:
    summary = S.category_summary(inv)
    k1, k2, k3 = st.columns(3)
    k1.metric("Stored", f"{inv.size_gb.sum():,.0f} GB")
    k2.metric("Objects", f"{len(inv):,}")
    k3.metric("Cost in S3 Standard", ui.money(S.compare_classes(inv, catalog, region)
                                             .query("storage_class == 'STANDARD'").monthly_usd.sum()) + "/month")
    st.dataframe(summary, hide_index=True, width="stretch",
                 column_config={"size_gb": st.column_config.NumberColumn("GB", format="%.0f"),
                                "avg_reads_per_month": st.column_config.NumberColumn("Avg reads / object / month",
                                                                                     format="%.2f")})
    c1, c2 = st.columns(2)
    by_age = inv.groupby(["age_group", "category"], observed=True).size_gb.sum().reset_index()
    c1.plotly_chart(px.bar(by_age, x="age_group", y="size_gb", color="category", title="Storage by object age",
                           labels={"size_gb": "GB", "age_group": ""}), width="stretch")
    by_acc = inv.groupby(["access_group", "category"], observed=True).size_gb.sum().reset_index()
    c2.plotly_chart(px.bar(by_acc, x="access_group", y="size_gb", color="category",
                           title="Storage by access frequency", labels={"size_gb": "GB", "access_group": ""}),
                    width="stretch")
    st.markdown("**GB by age and access frequency**")
    st.dataframe(pd.crosstab(inv.age_group, inv.access_group, values=inv.size_gb, aggfunc="sum").round(0),
                 width="stretch")
    ui.download_csv(inv.drop(columns=["age_group", "access_group"]), "storage_inventory.csv",
                    "Download inventory (CSV)")

# ------------------------------------------------------------------ storage classes
with tab_classes:
    classes = S.compare_classes(inv, catalog, region)
    best = S.best_class(classes)
    st.caption("Monthly cost of each category in each class, including retrieval fees. A class *meets the "
               "requirement* when its retrieval time suits how the data is used (assumed business rules).")
    st.dataframe(best[["category", "access_pattern", "tier", "monthly_usd", "savings_vs_standard_usd", "latency",
                       "min_storage_days"]], hide_index=True, width="stretch",
                 column_config={"monthly_usd": st.column_config.NumberColumn("Best monthly", format="$%.2f"),
                                "savings_vs_standard_usd": st.column_config.NumberColumn("Saving vs Standard",
                                                                                         format="$%.2f")})
    fig = px.bar(classes, x="category", y="monthly_usd", color="tier", barmode="group",
                 pattern_shape="meets_requirement", pattern_shape_map={True: "", False: "x"},
                 title="Monthly cost per category and class (hatched = does not meet the retrieval requirement)",
                 labels={"monthly_usd": "Monthly USD", "category": ""})
    st.plotly_chart(fig, width="stretch")
    with st.expander("All combinations"):
        st.dataframe(classes, hide_index=True, width="stretch")

# ------------------------------------------------------------------ lifecycle
with tab_policy:
    pol, sims = S.compare_policies(inv, catalog, region)
    base = pol.iloc[0]
    best_safe = pol[(pol.risk_gb == 0)].sort_values("monthly_usd").iloc[0]
    k1, k2, k3 = st.columns(3)
    k1.metric("Current monthly", ui.money(base.monthly_usd))
    k2.metric("Best policy without performance risk", best_safe.policy.split(":")[0])
    k3.metric("Its savings", ui.money(best_safe.savings_month_usd), f"{best_safe.savings_pct:.0f}%")
    st.dataframe(pol, hide_index=True, width="stretch",
                 column_config={**{c: st.column_config.NumberColumn(c.replace("_usd", "").replace("_", " "),
                                                                    format="$%.2f")
                                   for c in ["storage_usd", "retrieval_usd", "monitoring_usd", "monthly_usd",
                                             "savings_month_usd", "annual_savings_usd"]},
                                "savings_pct": st.column_config.NumberColumn("Savings %", format="%.1f%%"),
                                "risk_gb": st.column_config.NumberColumn("GB at performance risk", format="%.0f"),
                                "stored_gb": st.column_config.NumberColumn(format="%.0f"),
                                "deleted_gb": st.column_config.NumberColumn(format="%.0f")})
    risky = pol[pol.risk_gb > 0]
    if not risky.empty:
        st.warning("These policies put data that is read often into slow or unsuitable classes: "
                   + ", ".join(f"**{p}** ({g:,.0f} GB)" for p, g in zip(risky.policy, risky.risk_gb))
                   + ". Retrieval fees and hours-long restores can outweigh the storage saving.",
                   icon=":material/warning:")
    st.plotly_chart(px.bar(pol, x="policy", y=["storage_usd", "retrieval_usd", "monitoring_usd"],
                           title="Monthly cost by policy", labels={"value": "USD", "policy": "", "variable": ""}),
                    width="stretch")
    pick = st.selectbox("Inspect a policy", pol.policy, index=2)
    st.caption(S.POLICY_NOTES[pick])
    sub = sims[sims.policy == pick]
    mix = sub[~sub.deleted].groupby(["category", "storage_class"]).size_gb.sum().reset_index()
    st.plotly_chart(px.bar(mix, x="category", y="size_gb", color="storage_class",
                           title=f"Where the data sits under '{pick}' (deleted data not shown)",
                           labels={"size_gb": "GB", "category": ""}), width="stretch")
    st.markdown("**As S3 lifecycle rules**")
    st.json(S.lifecycle_rules(pick), expanded=False)
    if st.button("Apply these rules to a Floci S3 bucket", icon=":material/cloud_upload:",
                 disabled=not ui.floci_status()):
        try:
            stored = S.push_lifecycle(pick)
            st.success(f"Floci stored {len(stored)} lifecycle rules on bucket `{S.DEMO_BUCKET}`:")
            st.json(stored, expanded=False)
        except Exception as exc:  # noqa: BLE001
            st.error(f"put_bucket_lifecycle_configuration failed: {exc}")
    ui.download_csv(pol, "lifecycle_policy_comparison.csv", "Download policy comparison (CSV)", key="pol_csv")

# ------------------------------------------------------------------ backups
with tab_backup:
    st.caption("Protected resources are backed up daily with incremental copies: storage = one full copy + "
               "daily changes x (retention - 1). Today every plan keeps 90 days.")
    res_df = pd.DataFrame([vars(r) for r in S.BACKUP_RESOURCES])
    st.dataframe(res_df, hide_index=True, width="stretch")
    ret = S.compare_retention(catalog, region)
    summ = S.retention_summary(ret)
    cur = summ[summ.option.str.contains("current")].iloc[0]
    k1, k2, k3 = st.columns(3)
    k1.metric("Current backup cost (90 days)", ui.money(cur.monthly_usd) + "/month")
    k2.metric("Backup storage", f"{cur.backup_gb:,.0f} GB")
    opt35 = summ[summ.option == "35 days"].iloc[0]
    k3.metric("Saving with 35-day retention", ui.money(opt35.savings_vs_current_usd), f"{opt35.savings_pct:.0f}%")
    st.dataframe(summ, hide_index=True, width="stretch",
                 column_config={"backup_gb": st.column_config.NumberColumn("Backup GB", format="%.0f"),
                                "monthly_usd": st.column_config.NumberColumn("Monthly", format="$%.2f"),
                                "savings_vs_current_usd": st.column_config.NumberColumn("Saving vs current",
                                                                                        format="$%.2f"),
                                "savings_pct": st.column_config.NumberColumn("Saving %", format="%.0f%%")})
    st.plotly_chart(px.bar(ret, x="option", y="monthly_usd", color="resource",
                           title="Monthly backup cost by retention option", labels={"monthly_usd": "USD",
                                                                                    "option": ""}), width="stretch")
    st.info("Shorter retention saves money but limits how far back you can restore. A grandfather-father-son "
            "schedule keeps long-term restore points but costs more than daily-only retention here, because each "
            "weekly and monthly copy holds many days of changes. Choose retention from recovery requirements "
            "(and any legal rules) first, then optimise cost.", icon=":material/info:")
    choice = st.selectbox("Register a retention option as an AWS Backup plan in Floci", summ.option, index=2)
    if st.button("Create backup plan in Floci", icon=":material/cloud_upload:", disabled=not ui.floci_status()):
        try:
            plans = pd.DataFrame(S.register_backup_plan(choice))
            ui.source_badges(plans)
            st.dataframe(plans, hide_index=True, width="stretch")
        except Exception as exc:  # noqa: BLE001
            st.error(f"create_backup_plan failed: {exc}")
    ui.download_csv(ret, "backup_retention_comparison.csv", "Download retention comparison (CSV)", key="ret_csv")

ui.assumptions_panel({
    "Storage prices": "S3 per-GB-month and retrieval prices from the catalog; request and transfer fees excluded",
    "Reads": "Each read retrieves the whole object once",
    "Intelligent-Tiering": f"Monitoring ${S.INTELLIGENT_TIERING_MONITORING_PER_1K_OBJECTS}/1,000 objects/month; "
                           "tiers by days since last access",
    "Minimum storage duration": "Shown per class; early-deletion charges not modelled",
    "Backups": "Incremental daily copies; weekly copy = 7 days of changes, monthly = 30 days (capped at a full copy)",
    "Backup cold storage": "EBS only, after 30 days",
})
