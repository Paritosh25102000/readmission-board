"""Hospital Readmission Context Board. Run: streamlit run app/streamlit_app.py"""
import streamlit as st

import ask
import context
import db
import drilldown
import overview
import theme

st.set_page_config(page_title="Hospital Readmission Context Board", layout="wide")
theme.inject()

st.title("Hospital Readmission Context Board")
st.markdown('<div class="sub">Which hospitals have readmission performance worse than expected, and what community context do they sit in? '
            'A view for quality and care-management operations.</div><div class="byline">Built by Paritosh Raikar</div>', unsafe_allow_html=True)

t1, t2, t3, t4 = st.tabs(["Overview", "Hospital drilldown", "Context", "Ask the data"])
with t1:
    overview.render()
with t2:
    drilldown.render()
with t3:
    context.render()
with t4:
    ask.render()

st.divider()
q = db.query("SELECT n, total, pct FROM data_quality WHERE check_name = 'hospital_county_matched'").iloc[0]
src = db.sources()
st.markdown(
    '<div class="foot"><b>Sources</b>: '
    f'<a href="{src["hrrp"]["source_url"]}">CMS Hospital Readmissions Reduction Program</a>, '
    f'<a href="{src["unplanned"]["source_url"]}">CMS Unplanned Hospital Visits</a>, '
    f'<a href="{src["general"]["source_url"]}">CMS Hospital General Information</a>, '
    f'<a href="{src["svi"]["source_url"]}">CDC/ATSDR Social Vulnerability Index 2022</a>.<br>'
    f'<b>County join</b>: {int(q.n):,} of {int(q.total):,} hospitals ({q.pct}%) matched to an SVI county by state and normalized county name; '
    'the rest (mostly Connecticut, Puerto Rico, DC, territories and misspelled counties) have no community context.<br>'
    '<b>Limitations</b>: hospital-level aggregates only, no patient data and no prediction. The data lags the present by years. '
    'ERR above 1.0 means more readmissions than expected given CMS risk adjustment; it is not the HRRP payment penalty and says nothing about cause. '
    'SVI is county-level context, not the hospital\'s patient population (ecological fallacy). Suppressed values are shown as too few cases, never zero.'
    '</div>', unsafe_allow_html=True)
