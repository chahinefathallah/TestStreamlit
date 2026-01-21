import streamlit as st
import pandas as pd
import psycopg2
import plotly.express as px
import plotly.graph_objects as go
import holidays

from datetime import date, time, timedelta

st.set_page_config(page_title="Régularité", layout="wide")

# Config
CONN = {
    "host": "localhost",
    "port": 5432,
    "dbname": "keolis",
    "user": "postgres",
    "password": "chahine"
}

HC_TO_SEC = 36  # 1 heure centième = 36 secondes

# Helpers
def daterange(d_start: date, d_end: date):
    """Liste inclusive de dates entre d_start et d_end."""
    if d_end < d_start:
        return []
    return [d_start + timedelta(days=i) for i in range((d_end - d_start).days + 1)]


def weekday_allowed(d: date, groups: list[str]) -> bool:
    """Retourne True si la date appartient aux groupes sélectionnés."""
    wd = d.weekday()  # 0=Mon .. 6=Sun
    if "LàV" in groups and wd in (0, 1, 2, 3, 4):
        return True
    if "Samedi" in groups and wd == 5:
        return True
    if "Dimanche" in groups and wd == 6:
        return True
    return False


def filter_dates_by_groups(dates: list[date], groups: list[str]) -> list[date]:
    return [d for d in dates if weekday_allowed(d, groups)]


def time_to_seconds(t: time) -> int:
    return t.hour * 3600 + t.minute * 60 + t.second

# Data access
@st.cache_data(ttl=300)
def load_stations():
    sql = "SELECT DISTINCT station FROM public.v_passages_enriched ORDER BY station;"
    with psycopg2.connect(**CONN) as conn:
        return pd.read_sql(sql, conn)["station"].tolist()


@st.cache_data(ttl=60)
def load_headways_range(
    d_start: date,
    d_end: date,
    t_start: time,
    t_end: time,
    direction: str,
    station: str,
    limit_rows: int = 200000,
):
    where = [
        "service_day BETWEEN %s AND %s",
        "pass_time::time BETWEEN %s AND %s",
        "headway_sec IS NOT NULL",
        "headway_sec > 0",
    ]
    params = [d_start, d_end, t_start, t_end]

    if direction != "TOUTES":
        where.append("direction = %s")
        params.append(direction)

    if station != "TOUTES":
        where.append("station = %s")
        params.append(station)

    sql = f"""
        SELECT
            service_day,
            pass_time,
            station,
            direction,
            tramway,
            headway_sec
        FROM public.v_headways
        WHERE {" AND ".join(where)}
        ORDER BY pass_time
        LIMIT {int(limit_rows)}
    """

    with psycopg2.connect(**CONN) as conn:
        df = pd.read_sql(sql, conn, params=params)

    if not df.empty:
        df["pass_time"] = pd.to_datetime(df["pass_time"])
        df["service_day"] = pd.to_datetime(df["service_day"]).dt.date

    return df

# Header
st.markdown(
    """
    <div style="
        background:#0b6a78;
        color:white;
        padding:14px 18px;
        border-radius:12px;
        text-align:center;
        font-size:40px;
        font-weight:800;
        margin-bottom:18px;
        box-shadow:0 6px 18px rgba(0,0,0,0.12);">
        Régularité
    </div>
    """,
    unsafe_allow_html=True
)

# Filtres principaux

c1, c2, c3, c4 = st.columns([1.2, 1.2, 1.2, 1.4])

with c1:
    d_start = st.date_input("Date début", value=date(2025, 10, 15))
    d_end = st.date_input("Date fin", value=date(2025, 11, 15))

with c2:
    t_start = st.time_input("Heure début", value=time(5, 0))
    t_end = st.time_input("Heure fin", value=time(23, 30))

with c3:
    # Ligne A 
    line_id = st.selectbox("Numéro de ligne", ["A"], index=0)
    direction = st.selectbox("Direction", ["TOUTES", "ALLER", "RETOUR"])

with c4:
    stations = ["TOUTES"] + load_stations()
    default_station = "Nationale" if "Nationale" in stations else "TOUTES"
    station = st.selectbox("Station", stations, index=stations.index(default_station))
    excluded_stations = st.multiselect(
        "Exclure stations",
        options=[s for s in stations if s != "TOUTES"],
        default=[],
        key="excluded_stations",
    )

# Validations basiques
if d_end < d_start:
    st.error("La date fin doit être >= date début.")
    st.stop()

if time_to_seconds(t_end) < time_to_seconds(t_start):
    st.error("Heure fin < Heure début : créneau sur 2 jours non géré.")
    st.stop()


# Jours (chips/toggles) + Exclusions dates + Jours fériés

st.markdown("### Filtres calendrier")

try:
    selected_day_groups = st.segmented_control(
        "Jours",
        options=["LàV", "Samedi", "Dimanche"],
        default=["LàV"],
        selection_mode="multi",
        key="day_groups",
    )
except Exception:
    selected_day_groups = st.multiselect(
        "Jours",
        ["LàV", "Samedi", "Dimanche"],
        default=["LàV"],
        key="day_groups",
    )

if not selected_day_groups:
    st.warning("Sélectionne au moins un groupe de jours (LàV / Samedi / Dimanche).")
    st.stop()

all_dates = daterange(d_start, d_end)
eligible_dates = filter_dates_by_groups(all_dates, selected_day_groups)

# Init session state exclusions
if "excluded_dates" not in st.session_state:
    st.session_state["excluded_dates"] = []

# Nettoyage automatique si changement de jours
st.session_state["excluded_dates"] = [
    d for d in st.session_state["excluded_dates"] if d in eligible_dates
]

# Détection jours fériés FRANCE sur la plage 
fr_holidays = holidays.country_holidays("FR", years=range(d_start.year, d_end.year + 1))
holidays_in_range = [d for d in eligible_dates if d in fr_holidays]

exclude_holidays = st.toggle(
    "Exclure automatiquement les jours fériés",
    value=False,
    help="Détecte les jours fériés FR dans la plage sélectionnée et les retire du calcul.",
    key="exclude_holidays",
)

# Si toggle activé : ajouter jours fériés aux exclusions (sans doublons)
if exclude_holidays and holidays_in_range:
    merged = set(st.session_state["excluded_dates"]) | set(holidays_in_range)
    st.session_state["excluded_dates"] = sorted(list(merged))

# Bouton reset exclusions
btn_col1, btn_col2 = st.columns([1, 4])
with btn_col1:
    if st.button("Réinitialiser exclusions"):
        st.session_state["excluded_dates"] = []

with btn_col2:
    excluded_dates = st.multiselect(
        "Dates à exclure (dans la plage sélectionnée)",
        options=eligible_dates,
        default=st.session_state["excluded_dates"],
        key="excluded_dates",
    )

# Info UX fériés 
if exclude_holidays and holidays_in_range:
    preview = ", ".join([f"{d} ({fr_holidays.get(d)})" for d in holidays_in_range[:6]])
    if len(holidays_in_range) > 6:
        preview += " ..."
    st.caption(f"Jours fériés détectés : {preview}")

st.markdown("---")

# Paramètres de calcul (on calcule en hc)

p1, p2, p3 = st.columns([1.2, 1.0, 1.2])

with p1:
    target_hc = st.number_input("Intervalle attendu (hc)", value=10.00, step=0.25, min_value=0.01)

with p2:
    tolerance_sec = st.number_input("Tolérance (sec)", value=120, step=10, min_value=0)

with p3:
    limit_rows = st.slider("Limite lignes", 5000, 300000, 120000, 5000)

target_sec = int(round(float(target_hc) * HC_TO_SEC))
H_HIGH = target_sec + int(tolerance_sec)
H_LOW = max(1, target_sec - int(tolerance_sec))  # optionnel

# Load data

df_raw = load_headways_range(
    d_start=d_start,
    d_end=d_end,
    t_start=t_start,
    t_end=t_end,
    direction=direction,
    station=station,
    limit_rows=limit_rows,
)

if df_raw.empty:
    st.warning("Aucune donnée sur cette plage / créneau.")
    st.stop()

raw_count = len(df_raw)


# Filtres qui affectent les calculs 

df = df_raw.copy()

# 1) Jours sélectionnés (via dates éligibles)
df = df[df["service_day"].isin(eligible_dates)]

# 2) Exclusions stations
if excluded_stations:
    df = df[~df["station"].isin(excluded_stations)]

# 3) Exclusion dates
if excluded_dates:
    df = df[~df["service_day"].isin(excluded_dates)]

filtered_count = len(df)

if df.empty:
    st.warning("Aucune donnée après filtres (jours / dates exclues / stations exclues).")
    st.stop()

df = df.sort_values("pass_time").copy()

# Petit diagnostic lisible
used_days = sorted(df["service_day"].unique())
st.caption(
    f"Données : {raw_count:,} → {filtered_count:,} après filtres | "
    f"Jours analysés : {len(used_days)} | "
    f"Du {used_days[0]} au {used_days[-1]}".replace(",", " ")
)

# =========================================================
# Calcul régularité
# =========================================================
df["is_regular"] = df["headway_sec"] <= H_HIGH
df["is_gap"] = df["headway_sec"] > H_HIGH
df["is_bunching"] = df["headway_sec"] < H_LOW  # optionnel

reg = float(df["is_regular"].mean())

# =========================================================
# KPI 
# =========================================================
k1, k2, k3, k4 = st.columns(4)
k1.metric("Régularité", f"{reg*100:.2f}%")
k2.metric("Nb intervalles", f"{len(df):,}".replace(",", " "))
k3.metric("Retards (gaps)", f"{int(df['is_gap'].sum()):,}".replace(",", " "))
k4.metric("Avances (optionnel)", f"{int(df['is_bunching'].sum()):,}".replace(",", " "))

st.caption(
    f"Ligne {line_id} | Cible = {target_sec}s | Seuil max = {H_HIGH}s | "
    f"Période = {d_start} → {d_end} | Créneau = {t_start}–{t_end} | "
    f"Jours = {', '.join(selected_day_groups)}"
)

st.markdown("---")


# =========================================================
# Table + Graphs
# =========================================================
left, right = st.columns([1.6, 1.0])

with left:
    st.subheader("Succession des passages (station d’observation = arrivée)")
    show = df.copy()
    show["headway_min"] = (show["headway_sec"] / 60).round(2)
    show = show.rename(columns={"station": "Station d’observation (arrivée)"})
    show = show[[
        "service_day", "pass_time", "tramway",
        "Station d’observation (arrivée)", "direction",
        "headway_sec", "headway_min",
        "is_regular", "is_gap", "is_bunching"
    ]]
    st.dataframe(show, use_container_width=True, height=420)

with right:
    st.subheader("Courbe headway vs seuil")

    fig = go.Figure()
    fig.add_trace(go.Scatter(
        x=df["pass_time"],
        y=df["headway_sec"],
        mode="lines+markers",
        name="Headway (sec)"
    ))
    fig.add_trace(go.Scatter(
        x=df["pass_time"],
        y=[H_HIGH] * len(df),
        mode="lines",
        name="Seuil max"
    ))

    gaps = df[df["is_gap"]]
    if not gaps.empty:
        fig.add_trace(go.Scatter(
            x=gaps["pass_time"],
            y=gaps["headway_sec"],
            mode="markers",
            name="Gaps"
        ))

    fig.update_layout(height=320, margin=dict(l=10, r=10, t=10, b=10))
    st.plotly_chart(fig, use_container_width=True)

    st.subheader("Répartition")
    pie_df = pd.DataFrame({
        "type": ["Régulier", "Retards", "Avances"],
        "count": [int(df["is_regular"].sum()), int(df["is_gap"].sum()), int(df["is_bunching"].sum())]
    })
    pie_df = pie_df[pie_df["count"] > 0]

    fig_pie = px.pie(pie_df, names="type", values="count", hole=0.45, title="")
    fig_pie.update_layout(height=320, margin=dict(l=10, r=10, t=10, b=10))
    st.plotly_chart(fig_pie, use_container_width=True)
