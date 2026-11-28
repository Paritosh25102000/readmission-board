import pandas as pd
import plotly.graph_objects as go
import streamlit as st

import db
import theme

SVI_ROWS = [("svi_overall", "Overall"), ("svi_theme1", "Socioeconomic status"), ("svi_theme2", "Household characteristics"),
            ("svi_theme3", "Racial and ethnic minority status"), ("svi_theme4", "Housing type and transportation")]
IND_ROWS = [("pct_poverty_150", "Below 150% poverty"), ("pct_uninsured", "Uninsured"), ("pct_age65plus", "Aged 65+"),
            ("pct_no_vehicle", "Households with no vehicle"), ("pct_disability", "With a disability"), ("pct_minority", "Minority (SVI definition)")]


def render() -> None:
    theme.grain_strip(db.grain_text(("hrrp", "unplanned", "svi")))
    states = db.query("SELECT DISTINCT state FROM hospitals ORDER BY 1").state.tolist()
    a, b, c = st.columns([1, 3, 2])
    state = a.selectbox("State", states, index=states.index("MA") if "MA" in states else 0)
    only = c.checkbox("Only hospitals with HRRP data", value=True)
    # Most reported conditions first, then most discharges, then name: the default is a hospital with full data.
    hosp = db.query(f"""SELECT h.facility_id, h.facility_name, h.city,
            count(r.err) AS n_rep, coalesce(sum(r.discharges), 0) AS dis
        FROM hospitals h LEFT JOIN hrrp r USING (facility_id) WHERE h.state = ?
        GROUP BY ALL {"HAVING count(r.facility_id) > 0" if only else ""}
        ORDER BY n_rep DESC, dis DESC, h.facility_name""", (state,))
    if hosp.empty:
        st.info("No hospitals match.")
        return
    labels = {r.facility_id: f"{r.facility_name} ({r.city or 'city n/a'}, {r.facility_id})" for r in hosp.itertuples()}
    fid = b.selectbox("Hospital (type to search)", hosp.facility_id, format_func=labels.get)
    row = db.query("SELECT * FROM hospitals WHERE facility_id = ?", (fid,)).iloc[0]
    h = {k: (None if pd.isna(v) else v) for k, v in row.items()}  # pd.NA breaks boolean checks

    st.divider()
    st.subheader(h['facility_name'])
    cols = st.columns([2, 2, 1, 2])
    star = "n/a" if h["star_rating"] is None else f"{int(h['star_rating'])} of 5"
    county = h["county_name"] or (f"{h['county_raw']} (no SVI match)" if h["county_raw"] else "n/a")
    for col, (k, v) in zip(cols, [("Type", h["hospital_type"] or "n/a"), ("Ownership", h["ownership"] or "n/a"),
                                  ("Star rating", star), ("County", county)]):
        col.markdown(f'<div class="label">{k}</div><div>{v}</div>', unsafe_allow_html=True)
    st.write("")

    theme.label("Community context: county SVI (not this hospital's patients)")
    if h['county_fips'] is None:
        st.info("This hospital could not be matched to an SVI county, so no community context is shown.")
    else:
        nat = db.query("SELECT " + ", ".join(f"median({c}) AS {c}" for c, _ in SVI_ROWS + IND_ROWS) + " FROM county_svi").iloc[0]
        left, right = st.columns([3, 2])
        fig = go.Figure()
        names = [n for _, n in SVI_ROWS][::-1]
        fig.add_bar(y=names, x=[h[c] for c, _ in SVI_ROWS][::-1], orientation="h", marker_color=theme.ACCENT, name="This county",
                    hovertemplate="%{y}: %{x:.2f}<extra>This county</extra>")
        fig.add_scatter(y=names, x=[nat[c] for c, _ in SVI_ROWS][::-1], mode="markers", name="Median US county",
                        marker=dict(symbol="line-ns", size=18, line=dict(width=2, color=theme.TEXT)),
                        hovertemplate="%{y}: %{x:.2f}<extra>Median US county</extra>")
        fig.update_xaxes(range=[0, 1], title="SVI percentile rank (0 least, 1 most vulnerable)")
        fig.update_layout(legend=dict(orientation="h", y=1.12), bargap=0.45)
        left.plotly_chart(theme.style(fig, 300), use_container_width=True)
        tbl = [{"Indicator": n, "County (%)": h[c], "US median (%)": round(nat[c], 1)} for c, n in IND_ROWS]
        right.dataframe(theme.display(pd.DataFrame(tbl)), hide_index=True, use_container_width=True)
        st.caption(f"County population {int(h['population']):,}. Source: SVI 2022, county FIPS {h['county_fips']}.")

    st.divider()
    theme.label("HRRP readmission performance by condition")
    r = db.query("""SELECT condition_label, err, predicted_rate, expected_rate, discharges, readmissions, suppressed
                    FROM hrrp WHERE facility_id = ? ORDER BY condition_label""", (fid,))
    if r.empty:
        st.info("This hospital has no HRRP rows (not in the program for FY2026).")
    else:
        view = r.assign(Status=r.suppressed.map({True: "Too few cases", False: "Reported"}))
        view = view.rename(columns={"condition_label": "Condition", "err": "ERR", "predicted_rate": "Predicted rate (%)",
                                    "expected_rate": "Expected rate (%)", "discharges": "Discharges", "readmissions": "Readmissions"})
        left = right = st  # stacked: the table needs full width
        rep = r[~r.suppressed]
        if rep.empty:
            left.info("All conditions have too few cases for a ratio.")
        if len(rep):
            fig = go.Figure(go.Bar(y=rep.condition_label, x=rep.err, orientation="h", marker_color=theme.ACCENT,
                                   hovertemplate="%{y}: ERR %{x:.4f}<extra></extra>"))
            fig.add_vline(x=1.0, line_color=theme.TEXT, line_width=1, line_dash="dot")
            fig.update_xaxes(range=[min(0.8, rep.err.min() - 0.02), max(1.2, rep.err.max() + 0.02)],
                             title="Excess readmission ratio (1.0 = as expected)")
            fig.update_layout(bargap=0.5)
            left.plotly_chart(theme.style(fig, 300), use_container_width=True)
        right.dataframe(theme.display(view[["Condition", "Status", "ERR", "Predicted rate (%)", "Expected rate (%)", "Discharges", "Readmissions"]]),
                        hide_index=True, use_container_width=True)
        st.caption(f"{len(rep)} of {len(r)} conditions reported. Conditions with too few cases show no value; they are not zero. "
                   "Discharges can be blank even when an ERR is published.")

    st.divider()
    theme.label("Unplanned hospital visit measures")
    u = db.query("""SELECT measure_name, score, compared_to_national, denominator, period_start, period_end
                    FROM unplanned_visits WHERE facility_id = ? ORDER BY measure_id""", (fid,))
    if u.empty:
        st.info("No Unplanned Hospital Visits rows for this hospital.")
    else:
        u["Period"] = u.period_start.dt.strftime("%m/%d/%Y") + " to " + u.period_end.dt.strftime("%m/%d/%Y")
        st.dataframe(theme.display(u.rename(columns={"measure_name": "Measure", "score": "Score", "compared_to_national": "Compared to national",
                                       "denominator": "Cases"})[["Measure", "Score", "Compared to national", "Cases", "Period"]]),
                     hide_index=True, use_container_width=True)
        st.caption("Score units differ by measure (rates in percent, EDAC in days per 100 discharges). Blank score means not available.")
