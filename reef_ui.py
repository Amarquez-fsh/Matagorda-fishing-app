from __future__ import annotations

from html import escape
from typing import Any

import streamlit as st
from fishing.formatting import viewer_tz


def apply_global_styles(day_mode: bool = False) -> None:
    """Global CSS for an app-store-level look. day_mode=True brightens for sun."""
    if day_mode:
        bg = "#F4F7FB"
        card = "#FFFFFF"
        card_border = "#D2DFEC"
        text_primary = "#0F172A"
        text_secondary = "#4B5563"
        accent = "#0EA5E9"
        accent_soft = "#38BDF8"
        faded = "#9CA3AF"
    else:
        bg = "#050B14"
        card = "#091827"
        card_border = "#1F2A3B"
        text_primary = "#F9FAFB"
        text_secondary = "#9CA3AF"
        accent = "#22D3B6"
        accent_soft = "#38BDF8"
        faded = "#6B7280"

    st.markdown(
        f"""
        <style>
        :root {{
            --reef-bg: {bg};
            --reef-card: {card};
            --reef-card-border: {card_border};
            --reef-text-primary: {text_primary};
            --reef-text-secondary: {text_secondary};
            --reef-accent: {accent};
            --reef-accent-soft: {accent_soft};
            --reef-faded: {faded};
        }}

        .stApp {{
            background-color: var(--reef-bg);
        }}

        .block-container {{
            max-width: 1200px;
            padding-top: 2.3rem;
            padding-bottom: 2.3rem;
        }}

        /* Header */

        .reef-header-title {{
            font-size: clamp(1.7rem, 3vw, 2.1rem);
            font-weight: 800;
            letter-spacing: 0.22em;
            text-transform: uppercase;
            color: var(--reef-text-primary);
            margin-bottom: 0.1rem;
        }}

        .reef-header-sub {{
            font-size: 0.83rem;
            letter-spacing: 0.2em;
            text-transform: uppercase;
            color: var(--reef-accent-soft);
            margin-bottom: 0.35rem;
        }}

        .reef-header-meta {{
            font-size: 0.85rem;
            color: var(--reef-text-secondary);
        }}

        /* Section titles */

        .reef-section-title {{
            font-size: 0.9rem;
            letter-spacing: 0.14em;
            text-transform: uppercase;
            font-weight: 700;
            color: var(--reef-text-secondary);
            margin-top: 1.8rem;
            margin-bottom: 0.4rem;
        }}

        /* Tag / pill */

        .reef-pill {{
            display: inline-flex;
            align-items: center;
            padding: 0.15rem 0.55rem;
            border-radius: 999px;
            font-size: 0.75rem;
            font-weight: 600;
            background-color: rgba(34, 211, 182, 0.12);
            color: var(--reef-accent);
            text-transform: uppercase;
            letter-spacing: 0.08em;
        }}

        /* Card grid */

        .reef-grid {{
            display: grid;
            grid-template-columns: repeat(4, minmax(0, 1fr));
            gap: 0.75rem;
            margin-top: 0.3rem;
            margin-bottom: 0.6rem;
        }}

        .reef-card {{
            background-color: var(--reef-card);
            border-radius: 0.9rem;
            border: 1px solid var(--reef-card-border);
            padding: 0.7rem 0.85rem;
        }}

        .reef-card-label {{
            font-size: 0.8rem;
            text-transform: uppercase;
            letter-spacing: 0.09em;
            color: var(--reef-text-secondary);
            margin-bottom: 0.15rem;
        }}

        .reef-card-value {{
            font-size: 1.35rem;
            font-weight: 700;
            color: var(--reef-text-primary);
            margin-bottom: 0.1rem;
            font-variant-numeric: tabular-nums;
        }}

        .reef-card-sub {{
            font-size: 0.78rem;
            color: var(--reef-text-secondary);
        }}

        .reef-card-value.accent {{
            color: var(--reef-accent);
        }}

        .reef-card-value.soft {{
            color: var(--reef-accent-soft);
        }}

        /* Main spot map section */

        .reef-subtitle {{
            font-size: 0.86rem;
            color: var(--reef-text-secondary);
            margin-bottom: 0.35rem;
        }}

        /* Recent list */

        .reef-list-item {{
            font-size: 0.85rem;
            color: var(--reef-text-primary);
            margin-bottom: 0.1rem;
        }}

        .reef-list-sub {{
            font-size: 0.78rem;
            color: var(--reef-text-secondary);
            margin-bottom: 0.15rem;
        }}

        /* Streamlit metric tweaks */

        [data-testid="stMetric"] {{
            background-color: var(--reef-card);
            border-radius: 0.9rem;
            border: 1px solid var(--reef-card-border);
            padding: 0.7rem 0.85rem;
        }}

        [data-testid="stMetricValue"] {{
            color: var(--reef-text-primary);
            font-weight: 700;
            font-size: 1.3rem;
        }}

        [data-testid="stMetricDelta"] {{
            font-size: 0.78rem;
        }}

        /* Buttons */

        .stButton > button {{
            border-radius: 999px;
            font-weight: 600;
            padding-top: 0.45rem;
            padding-bottom: 0.45rem;
        }}

        .stButton > button[kind="primary"] {{
            background-color: var(--reef-accent);
            color: #0F172A;
            border: 1px solid var(--reef-accent-soft);
        }}

        .stButton > button[kind="primary"]:hover {{
            filter: brightness(1.05);
        }}

        .stButton > button:not([kind="primary"]) {{
            background-color: transparent;
            color: var(--reef-text-primary);
            border: 1px solid var(--reef-card-border);
        }}

        .stButton > button:not([kind="primary"]):hover {{
            border-color: var(--reef-accent-soft);
        }}

        /* Sidebar */

        [data-testid="stSidebar"] {{
            background-color: var(--reef-card);
            border-right: 1px solid var(--reef-card-border);
        }}

        /* Mobile tweaks */

        @media (max-width: 900px) {{
            .block-container {{
                padding-left: 1rem;
                padding-right: 1rem;
            }}
            .reef-grid {{
                grid-template-columns: repeat(2, minmax(0, 1fr));
            }}
        }}

        @media (max-width: 600px) {{
            .reef-grid {{
                grid-template-columns: 1fr 1fr;
                gap: 0.65rem;
            }}
        }}

        </style>
        """,
        unsafe_allow_html=True,
    )


def header(center_lat: float, center_lon: float, day_mode: bool) -> None:
    tz, tz_name = viewer_tz()
    now_local = st.session_state.get("reef_now_local")
    if not now_local:
        from datetime import datetime, timezone
        now_local = datetime.now(timezone.utc).astimezone(tz)
        st.session_state["reef_now_local"] = now_local

    mode_label = "DAYLIGHT" if day_mode else "NIGHT"

    st.markdown(
        f"""
        <div style="display:flex;justify-content:space-between;align-items:flex-start;gap:0.75rem;margin-bottom:0.7rem;">
          <div>
            <div class="reef-header-title">REEF IQ</div>
            <div class="reef-header-sub">PRIVATE FISHING INTELLIGENCE</div>
            <div class="reef-header-meta">
              Center: {center_lat:.3f}, {center_lon:.3f}
              &nbsp;·&nbsp; {now_local:%A, %b %d}
              &nbsp;·&nbsp; {now_local:%-I:%M %p} {tz_name}
            </div>
          </div>
          <div style="text-align:right;">
            <div class="reef-pill">{escape(mode_label)} MODE</div>
          </div>
        </div>
        """,
        unsafe_allow_html=True,
    )


def section_title(label: str) -> None:
    st.markdown(
        f'<div class="reef-section-title">{escape(str(label))}</div>',
        unsafe_allow_html=True,
    )


def condition_cards(cards: list[dict[str, Any]]) -> None:
    """Render a responsive grid of condition cards. Each card: label, value, sub."""
    html_parts = ['<div class="reef-grid">']
    for card in cards:
        label = escape(str(card.get("label", "")))
        value = escape(str(card.get("value", "—")))
        sub = escape(str(card.get("sub", "")))
        style = card.get("style", "")

        vclass = "reef-card-value"
        if style == "accent":
            vclass += " accent"
        elif style == "soft":
            vclass += " soft"

        html_parts.append(
            f"""
            <div class="reef-card">
              <div class="reef-card-label">{label}</div>
              <div class="{vclass}">{value}</div>
              <div class="reef-card-sub">{sub}</div>
            </div>
            """
        )
    html_parts.append("</div>")
    st.markdown("".join(html_parts), unsafe_allow_html=True)
