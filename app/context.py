import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

import db
import theme

SVI_CHOICES = {"svi_overall": "Overall SVI", "svi_theme1": "Theme 1: socioeconomic status",
               "svi_theme2": "Theme 2: household characteristics", "svi_theme3": "Theme 3: racial and ethnic minority status",
               "svi_theme4": "Theme 4: housing type and transportation"}
ALL = "ALL"


def spearman(x, y) -> float:
    return float(pd.Series(x).rank().corr(pd.Series(y).rank()))


def render() -> None:
    theme.grain_strip(db.grain_text(("hrrp", "svi")))
    conds = db.query("SELECT DISTINCT condition_code, condition_label FROM hrrp ORDER BY 2")
    opts = [ALL] + conds.condition_code.tolist()
    names = {ALL: "All conditions (discharge-weighted)", **dict(zip(conds.condition_code, conds.condition_label))}
    states = db.query("SELECT DISTINCT state FROM hospitals WHERE svi_overall IS NOT NULL ORDER BY 1").state.tolist()
    a, b, c, d = st.columns([2, 2, 2, 1])
    cond = a.selectbox("Condition", opts, format_func=names.get)
    svi = b.selectbox("SVI measure", list(SVI_CHOICES), format_func=SVI_CHOICES.get)
    sel = c.multiselect("States (blank = all)", states)
    min_dis = d.number_input("Min discharges", 0, 1000, 25, step=5)

    where, params = "r.err IS NOT NULL AND r.discharges >= ? AND h." + svi + " IS NOT NULL", [int(min_dis)]
    if sel:
        where += f" AND h.state IN ({','.join('?' * len(sel))})"
        params += sel
    if cond == ALL:
        sql = f"""SELECT h.facility_name, h.state, h.{svi} AS svi, sum(r.err * r.discharges) / sum(r.discharges) AS err,
                  sum(r.discharges) AS discharges, count(*) AS conditions
                  FROM hrrp r JOIN hospitals h USING (facility_id) WHERE {where}
                  GROUP BY h.facility_id, h.facility_name, h.state, h.{svi}"""
    else:
        sql = f"""SELECT h.facility_name, h.state, h.{svi} AS svi, r.err, r.discharges, 1 AS conditions
                  FROM hrrp r JOIN hospitals h USING (facility_id) WHERE {where} AND r.condition_code = ?"""
        params.append(cond)
    df = db.query(sql, tuple(params))
    if len(df) < 3:
        st.info("Fewer than 3 hospitals match these filters.")
        return

    x, y = df.svi.to_numpy(float), df.err.to_numpy(float)
    slope, icpt = np.polyfit(x, y, 1)
    fig = go.Figure(go.Scatter(
        x=x, y=y, mode="markers", name="Hospitals",
        marker=dict(color=theme.ACCENT, opacity=0.55, size=df.discharges, sizemode="area",
                    sizeref=2.0 * df.discharges.max() / (16.0 ** 2), sizemin=3, line=dict(width=0)),
        customdata=df[["facility_name", "state", "discharges", "conditions"]],
        hovertemplate="%{customdata[0]} (%{customdata[1]})<br>SVI rank %{x:.2f}, ERR %{y:.3f}<br>Discharges %{customdata[2]}<extra></extra>"))
    xs = np.array([x.min(), x.max()])
    fig.add_scatter(x=xs, y=slope * xs + icpt, mode="lines", name="Linear trend", line=dict(color=theme.TEXT, width=1.5, dash="dot"), hoverinfo="skip")
    fig.add_hline(y=1.0, line_color=theme.MUTED, line_width=1)
    fig.update_xaxes(title=f"County {SVI_CHOICES[svi]} percentile rank (higher = more vulnerable)", range=[0, 1])
    fig.update_yaxes(title="Excess readmission ratio" + (" (discharge-weighted)" if cond == ALL else ""))
    fig.update_layout(legend=dict(orientation="h", y=1.08))
    st.plotly_chart(theme.style(fig, 500), use_container_width=True)

    pear = float(np.corrcoef(x, y)[0, 1])
    st.markdown(f"**n = {len(df):,} hospitals** ({names[cond]}, min {int(min_dis)} discharges). "
                f"Pearson r = {pear:.2f}, Spearman rho = {spearman(x, y):.2f}. Linear trend slope: {slope:+.3f} ERR per full SVI range. "
                "Marker size is discharges.")
    theme.caveat("Descriptive, not causal. SVI describes the hospital's county, not the hospital's own patient population, "
                 "so reading a county-level pattern as a patient-level one is an ecological fallacy. Hospitals differ in case mix, "
                 "size and referral patterns that this view does not control for. Rows with an ERR but no published discharge "
                 "count are excluded by the minimum-discharges filter.")
