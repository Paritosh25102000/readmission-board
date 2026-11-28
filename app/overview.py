import plotly.graph_objects as go
import streamlit as st

import db
import theme


def render() -> None:
    theme.grain_strip(db.grain_text(("hrrp", "svi")))
    tot = db.query("""SELECT
        (SELECT count(*) FROM hospitals) AS dir_n,
        count(DISTINCT facility_id) AS hrrp_n,
        count(DISTINCT facility_id) FILTER (WHERE err IS NOT NULL) AS with_err,
        count(DISTINCT facility_id) FILTER (WHERE err > 1) AS any_above
        FROM hrrp""").iloc[0]
    c = st.columns(4)
    c[0].metric("Hospitals in directory", f"{tot.dir_n:,}")
    c[1].metric("Hospitals in HRRP", f"{tot.hrrp_n:,}")
    c[2].metric("With at least one ERR", f"{tot.with_err:,}")
    c[3].metric("ERR above 1.0 on any condition", f"{tot.any_above:,}")
    st.caption(f"{tot.any_above / tot.with_err:.0%} of hospitals with at least one reported ERR have an ERR above 1.0 on at least one condition. "
               "With up to six conditions each, this is expected to be high; compare conditions in the table below.")

    theme.label("National summary by condition (non-suppressed ERR only)")
    nat = db.query("""SELECT condition_label AS Condition, count(err) AS "Hospitals reporting (n)",
        count(*) FILTER (WHERE err > 1) AS "ERR above 1.0 (n)",
        round(count(*) FILTER (WHERE err > 1) / count(err), 3) AS "Share above 1.0",
        round(median(err), 4) AS "Median ERR",
        count(*) FILTER (WHERE suppressed) AS "Suppressed (n)"
        FROM hrrp GROUP BY 1 ORDER BY 4 DESC""")
    st.dataframe(theme.display(nat), hide_index=True, use_container_width=True)
    st.divider()

    theme.label("State map")
    conds = db.query("SELECT DISTINCT condition_code, condition_label FROM hrrp ORDER BY 2")
    a, b, c3 = st.columns([2, 2, 2])
    cond = a.selectbox("Condition", conds.condition_code, format_func=dict(zip(conds.condition_code, conds.condition_label)).get)
    metric = b.radio("Metric", ["Share of hospitals with ERR above 1.0", "Median ERR"], horizontal=False)
    min_n = c3.slider("Minimum reporting hospitals per state", 1, 30, 5,
                      help="States with few reporting hospitals give unstable shares.")
    df = db.query("SELECT * FROM state_summary WHERE condition_code = ?", (cond,))
    df = df[df.n_reporting >= min_n]
    col, title = ("share_err_above_1", "Share ERR > 1.0") if metric.startswith("Share") else ("median_err", "Median ERR")
    fig = go.Figure(go.Choropleth(
        locations=df.state, z=df[col], locationmode="USA-states", colorscale=theme.SEQ,
        marker_line_color=theme.BG, marker_line_width=1,
        customdata=df[["n_reporting", "n_err_above_1"]],
        hovertemplate="%{location}<br>" + title + ": %{z}<br>Hospitals reporting (n): %{customdata[0]}<br>ERR above 1.0 (n): %{customdata[1]}<extra></extra>",
        colorbar=dict(title=dict(text=title), thickness=10, outlinewidth=0, tickfont=dict(color=theme.MUTED)),
    ))
    fig.update_geos(scope="usa", bgcolor="rgba(0,0,0,0)", showlakes=False, landcolor="#1c1b18", subunitcolor=theme.BG)
    theme.style(fig, 460)
    st.plotly_chart(fig, use_container_width=True)
    st.caption(f"{len(df)} states with at least {min_n} reporting hospitals shown. Hover for n. Territories without data are not drawn.")

    theme.label("State table")
    t = df[["state", "n_reporting", "n_err_above_1", "share_err_above_1", "median_err", "hospitals_in_state"]].rename(columns={
        "state": "State", "n_reporting": "Reporting (n)", "n_err_above_1": "ERR above 1.0 (n)",
        "share_err_above_1": "Share above 1.0", "median_err": "Median ERR", "hospitals_in_state": "Hospitals in state"})
    st.dataframe(theme.display(t.sort_values("Share above 1.0", ascending=False)), hide_index=True, use_container_width=True)
