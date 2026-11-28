"""Look and feel: injected CSS, Plotly styling, shared page furniture."""
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

BG, PANEL, TEXT, MUTED, HAIR, ACCENT = "#0e0e0c", "#171714", "#ece6da", "#8d887c", "#2a2926", "#c8643c"
# One hue, dark to light: magnitude only.
SEQ = [[0.0, "#2b1f19"], [0.5, "#8a4527"], [1.0, "#f0a878"]]

CSS = f"""
<style>
@import url('https://fonts.googleapis.com/css2?family=Fraunces:opsz,wght@9..144,300;9..144,400;9..144,500&display=swap');
h1, h2, h3 {{ font-family: 'Fraunces', Georgia, 'Times New Roman', serif !important; font-weight: 400 !important; letter-spacing: -0.01em; }}
h1 {{ font-size: 2.3rem !important; margin-bottom: 0 !important; }}
.block-container {{ padding-top: 2.5rem; max-width: 1180px; }}
hr {{ border-color: {HAIR} !important; }}
.label {{ font-variant: small-caps; letter-spacing: .09em; color: {MUTED}; font-size: .85rem; }}
.sub {{ color: {MUTED}; font-size: 1.02rem; margin: .1rem 0 .2rem 0; }}
.byline {{ color: {MUTED}; font-size: .78rem; letter-spacing: .04em; }}
.grain {{ border-top: 1px solid {HAIR}; border-bottom: 1px solid {HAIR}; padding: .55rem 0; margin: .8rem 0 1.2rem 0; color: {MUTED}; font-size: .82rem; }}
.grain b {{ font-variant: small-caps; letter-spacing: .09em; color: {TEXT}; font-weight: 500; margin-right: .5rem; }}
.caveat {{ border-left: 2px solid {ACCENT}; padding: .1rem 0 .1rem .8rem; color: {MUTED}; font-size: .85rem; margin: .6rem 0; }}
.foot {{ color: {MUTED}; font-size: .8rem; }}
.foot a {{ color: {TEXT}; }}
[data-testid="stMetricValue"] {{ font-family: 'Fraunces', Georgia, serif; font-weight: 400; }}
[data-testid="stMetricLabel"] p {{ font-variant: small-caps; letter-spacing: .08em; color: {MUTED}; }}
button[data-baseweb="tab"] {{ font-variant: small-caps; letter-spacing: .08em; }}
[data-testid="stAlert"] {{ background: {PANEL} !important; border: 0 !important; border-left: 2px solid {ACCENT} !important; border-radius: 0 !important; }}
[data-testid="stAlert"] * {{ color: {TEXT} !important; background: transparent !important; }}
[data-testid="stAlert"] svg {{ display: none; }}
code, pre {{ font-family: ui-monospace, 'SF Mono', Menlo, monospace !important; }}
</style>
"""


def inject() -> None:
    st.markdown(CSS, unsafe_allow_html=True)


def display(df):
    """Display copy: gaps read 'n/a'. Numeric columns without gaps stay numeric (sortable); columns with
    gaps become text, because the grid would otherwise print 'None'. Source data is untouched."""
    out = df.copy()
    for c in out.columns:
        if out[c].isna().any():
            out[c] = out[c].map(lambda v: "n/a" if pd.isna(v) else (f"{v:.10g}" if isinstance(v, (int, float)) else v)).astype(object)
    return out


def label(text: str) -> None:
    st.markdown(f'<div class="label">{text}</div>', unsafe_allow_html=True)


def grain_strip(text: str) -> None:
    st.markdown(f'<div class="grain"><b>Data grain</b>{text}</div>', unsafe_allow_html=True)


def caveat(text: str) -> None:
    st.markdown(f'<div class="caveat">{text}</div>', unsafe_allow_html=True)


def style(fig: go.Figure, height: int = 420) -> go.Figure:
    fig.update_layout(
        height=height, paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
        font=dict(color=TEXT, family="sans-serif", size=12), margin=dict(l=10, r=10, t=30, b=10),
        hoverlabel=dict(bgcolor=PANEL, bordercolor=HAIR, font_color=TEXT),
        xaxis=dict(gridcolor=HAIR, zerolinecolor=HAIR, linecolor=HAIR),
        yaxis=dict(gridcolor=HAIR, zerolinecolor=HAIR, linecolor=HAIR),
    )
    return fig
