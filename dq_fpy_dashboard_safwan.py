import streamlit as st
import pandas as pd
import numpy as np
import plotly.graph_objects as go
from plotly.subplots import make_subplots
from io import BytesIO

st.set_page_config(page_title="DQ FPY Dashboard", page_icon="📊", layout="wide")

PROCESS_SHEETS = [
    "Cathode Coating",
    "Anode Coating",
    "Cathode Pressing",
    "Anode Pressing",
    "Cathode Slitting",
    "Anode Slitting",
]

META_COLS = {
    "TestDate", "Week", "Production Date", "ProductCName", "MasterLotNo",
    "LotNo", "BatchNo", "ProcessName", "MachineName", "INQty", "OutQty",
    "ScrapQty", "FPY", "Process"
}

st.title("DQ FPY Dashboard")
st.caption("FPY Trend & Defect Pareto Analysis")

@st.cache_data(show_spinner=False)
def load_data(file_bytes):
    xls = pd.ExcelFile(BytesIO(file_bytes))
    all_data = []

    for sheet in PROCESS_SHEETS:
        if sheet not in xls.sheet_names:
            continue

        df = pd.read_excel(xls, sheet_name=sheet)

        required = ["Production Date", "INQty", "OutQty"]
        if not all(c in df.columns for c in required):
            continue

        df["Production Date"] = pd.to_datetime(
            df["Production Date"], errors="coerce"
        ).dt.normalize()

        for col in ["INQty", "OutQty", "ScrapQty"]:
            if col not in df.columns:
                df[col] = 0
            df[col] = pd.to_numeric(df[col], errors="coerce").fillna(0)

        df = df.dropna(subset=["Production Date"])

        # Filter DQ product only
        if "ProductCName" in df.columns:
            df = df[
                df["ProductCName"].astype(str).str.contains(
                    "DQ", case=False, na=False
                )
            ]

        defect_cols = [c for c in df.columns if c not in META_COLS]
        for col in defect_cols:
            df[col] = pd.to_numeric(df[col], errors="coerce").fillna(0)

        df["Process"] = sheet
        all_data.append(df)

    if not all_data:
        return pd.DataFrame()
    return pd.concat(all_data, ignore_index=True)

with st.sidebar:
    st.header("Dashboard Settings")
    uploaded_file = st.file_uploader(
        "Upload Electrode Defect List Excel",
        type=["xlsx"]
    )

if uploaded_file is None:
    st.info("Upload **Electrode Defect List and Output Production.xlsx** to view the dashboard.")
    st.stop()

try:
    data = load_data(uploaded_file.getvalue())
except Exception as exc:
    st.error(f"Unable to read the Excel file: {exc}")
    st.stop()

if data.empty:
    st.error("No DQ production records found in the process sheets.")
    st.stop()

with st.sidebar:
    process = st.selectbox("Select Process", sorted(data["Process"].unique()))
    target_fpy = st.number_input(
        "FPY Target (%)", min_value=0.0, max_value=100.0,
        value=99.0, step=0.1
    )
    interval = st.selectbox(
        "FPY Trend Interval", ["Daily", "Weekly", "Monthly"], index=1
    )
    week_cutoff = st.selectbox(
        "Weekly Cut-off Day",
        ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"],
        index=0,
        help="Choose the last day of each reporting week. Example: Sunday means Monday-Sunday."
    )

process_data = data[data["Process"] == process].copy()

date_min = process_data["Production Date"].min().date()
date_max = process_data["Production Date"].max().date()

with st.sidebar:
    date_range = st.date_input(
        "Production Date",
        value=(date_min, date_max),
        min_value=date_min,
        max_value=date_max
    )
    model_options = sorted(
        process_data["ProductCName"].dropna().astype(str).unique()
    ) if "ProductCName" in process_data.columns else []
    selected_models = st.multiselect(
        "Model", model_options, default=model_options
    )

if isinstance(date_range, (tuple, list)) and len(date_range) == 2:
    start_date, end_date = date_range
else:
    start_date, end_date = date_min, date_max

process_data = process_data[
    process_data["Production Date"].between(
        pd.Timestamp(start_date), pd.Timestamp(end_date)
    )
]

if selected_models and "ProductCName" in process_data.columns:
    process_data = process_data[
        process_data["ProductCName"].astype(str).isin(selected_models)
    ]

if process_data.empty:
    st.warning("No data for the selected filters.")
    st.stop()

# Calculate weighted FPY using total output / total input
total_input = process_data["INQty"].sum()
total_output = process_data["OutQty"].sum()
total_scrap = process_data["ScrapQty"].sum()
overall_fpy = total_output / total_input * 100 if total_input else 0
scrap_rate = total_scrap / total_input * 100 if total_input else 0

# Overall recorded defect rate = total recorded defect quantity / total input.
kpi_defect_cols = [col for col in process_data.columns if col not in META_COLS]
total_recorded_defects = (
    process_data[kpi_defect_cols]
    .apply(pd.to_numeric, errors="coerce")
    .fillna(0)
    .sum()
    .sum()
) if kpi_defect_cols else 0
overall_defect_rate = total_recorded_defects / total_input * 100 if total_input else 0

c1, c2, c3, c4, c5 = st.columns(5)
c1.metric("Process FPY", f"{overall_fpy:.2f}%")
c2.metric("Overall Defect Rate", f"{overall_defect_rate:.3f}%")
c3.metric("FPY Target", f"{target_fpy:.2f}%")
c4.metric("Total Input", f"{total_input:,.0f}")
c5.metric("Total Output", f"{total_output:,.0f}")

st.divider()

# ---------------- FPY BAR CHART ----------------
trend = process_data.copy()

if interval == "Daily":
    trend["Period"] = trend["Production Date"]
    trend = trend.groupby("Period", as_index=False).agg(
        Input=("INQty", "sum"), Output=("OutQty", "sum")
    )
    trend["Period Label"] = trend["Period"].dt.strftime("%d-%b")
elif interval == "Weekly":
    # Pandas weekly periods are defined by their ending weekday.
    cutoff_code = week_cutoff[:3].upper()
    trend["Week Period"] = trend["Production Date"].dt.to_period(f"W-{cutoff_code}")
    trend["Period"] = trend["Week Period"].apply(lambda p: p.start_time)
    trend["Week End"] = trend["Week Period"].apply(lambda p: p.end_time.normalize())
    trend = trend.groupby(["Period", "Week End"], as_index=False).agg(
        Input=("INQty", "sum"), Output=("OutQty", "sum")
    )
    trend["Period Label"] = (
        trend["Period"].dt.strftime("%d %b") + " - " +
        trend["Week End"].dt.strftime("%d %b")
    )
else:
    trend["Period"] = trend["Production Date"].dt.to_period("M").dt.start_time
    trend = trend.groupby("Period", as_index=False).agg(
        Input=("INQty", "sum"), Output=("OutQty", "sum")
    )
    trend["Period Label"] = trend["Period"].dt.strftime("%b-%Y")

trend["FPY"] = np.where(
    trend["Input"] > 0,
    trend["Output"] / trend["Input"] * 100,
    0
)

st.subheader(f"{process} FPY Trend")

# Dynamic lower axis limit: keep the chart readable without hiding low FPY
lowest_fpy = float(trend["FPY"].min())
axis_min = max(0, min(90, np.floor((lowest_fpy - 2) / 2) * 2))
axis_max = max(102, np.ceil((max(float(trend["FPY"].max()), target_fpy) + 1) / 2) * 2)

fig_fpy = go.Figure()

fig_fpy.add_trace(go.Bar(
    x=trend["Period Label"],
    y=trend["FPY"],
    name="FPY",
    marker=dict(
        color="#4472C4",
        line=dict(color="#244A86", width=1)
    ),
    text=[f"{v:.2f}%" for v in trend["FPY"]],
    textposition="outside",
    textfont=dict(size=13, color="#202020", family="Arial"),
    cliponaxis=False,
    hovertemplate="<b>%{x}</b><br>FPY: %{y:.2f}%<extra></extra>"
))

fig_fpy.add_hline(
    y=target_fpy,
    line=dict(color="#F28C00", width=3),
    annotation_text=f"TARGET {target_fpy:.2f}%",
    annotation_position="top left",
    annotation_font=dict(size=13, color="#D96B00")
)

fig_fpy.update_layout(
    height=500,
    template="plotly_white",
    font=dict(family="Arial", size=13, color="#222222"),
    yaxis=dict(
        title="FPY (%)",
        range=[axis_min, axis_max],
        ticksuffix="%",
        dtick=2,
        tickfont=dict(size=13, color="#222222"),
        title_font=dict(size=15, color="#222222"),
        showgrid=True,
        gridcolor="#D0D0D0",
        gridwidth=1,
        zeroline=False
    ),
    xaxis=dict(
        title="Production Period",
        tickfont=dict(size=13, color="#222222"),
        title_font=dict(size=15, color="#222222"),
        showgrid=False,
        automargin=True
    ),
    showlegend=False,
    margin=dict(t=85, b=75, l=75, r=35),
    plot_bgcolor="#FFFFFF",
    paper_bgcolor="#FFFFFF",
    bargap=0.22
)

st.plotly_chart(
    fig_fpy,
    use_container_width=True,
    config={
        "displaylogo": False,
        "toImageButtonOptions": {
            "format": "png",
            "filename": "DQ_FPY_Trend",
            "scale": 2
        }
    }
)

# ---------------- DEFECT PARETO + SELECTED DEFECT TREND ----------------
st.divider()
st.subheader(f"{process} Defect Pareto & Defect Trend")

defect_cols = [
    col for col in process_data.columns
    if col not in META_COLS
]
pareto = pd.DataFrame()
defect_trend_export = pd.DataFrame()

if defect_cols:
    # Defect analysis follows the same dashboard interval as the FPY trend.
    pareto_interval = interval
    defect_period_data = process_data.copy()

    if pareto_interval == "Daily":
        defect_period_data["Period Start"] = defect_period_data["Production Date"]
        defect_period_data["Period End"] = defect_period_data["Production Date"]
        defect_period_data["Period Label"] = (
            defect_period_data["Production Date"].dt.strftime("%d-%b-%Y")
        )

    elif pareto_interval == "Weekly":
        cutoff_code = week_cutoff[:3].upper()
        defect_period_data["Week Period"] = (
            defect_period_data["Production Date"].dt.to_period(f"W-{cutoff_code}")
        )
        defect_period_data["Period Start"] = defect_period_data["Week Period"].apply(
            lambda period: period.start_time.normalize()
        )
        defect_period_data["Period End"] = defect_period_data["Week Period"].apply(
            lambda period: period.end_time.normalize()
        )
        defect_period_data["Period Label"] = (
            defect_period_data["Period Start"].dt.strftime("%d %b") + " - " +
            defect_period_data["Period End"].dt.strftime("%d %b %Y")
        )

    else:
        defect_period_data["Period Start"] = (
            defect_period_data["Production Date"].dt.to_period("M").dt.start_time
        )
        defect_period_data["Period End"] = (
            defect_period_data["Production Date"].dt.to_period("M").dt.end_time.dt.normalize()
        )
        defect_period_data["Period Label"] = (
            defect_period_data["Production Date"].dt.strftime("%b-%Y")
        )

    period_options = (
        defect_period_data[["Period Start", "Period End", "Period Label"]]
        .drop_duplicates()
        .sort_values("Period Start")
        .reset_index(drop=True)
    )

    selected_period_label = st.selectbox(
        f"Select {pareto_interval.lower()} for Pareto",
        period_options["Period Label"].tolist(),
        index=len(period_options) - 1,
        key="pareto_selected_period"
    )

    selected_period = period_options[
        period_options["Period Label"] == selected_period_label
    ].iloc[0]

    selected_period_data = defect_period_data[
        (defect_period_data["Period Start"] == selected_period["Period Start"]) &
        (defect_period_data["Period End"] == selected_period["Period End"])
    ].copy()

    # Pareto for the selected day/week/month.
    period_defect_qty = (
        selected_period_data[defect_cols]
        .apply(pd.to_numeric, errors="coerce")
        .fillna(0)
        .sum()
        .sort_values(ascending=False)
    )
    period_defect_qty = period_defect_qty[period_defect_qty > 0]

    if not period_defect_qty.empty:
        pareto = period_defect_qty.rename("Defect Qty").reset_index()
        pareto.columns = ["Defect Type", "Defect Qty"]

        period_input = selected_period_data["INQty"].sum()
        pareto["Defect Rate (%)"] = (
            pareto["Defect Qty"] / period_input * 100 if period_input else 0
        )
        period_total_defect = pareto["Defect Qty"].sum()
        pareto["Cumulative (%)"] = (
            pareto["Defect Qty"].cumsum() / period_total_defect * 100
            if period_total_defect else 0
        )

        chart_pareto = pareto.head(15).copy()
        fig_pareto = make_subplots(specs=[[{"secondary_y": True}]])

        fig_pareto.add_trace(
            go.Bar(
                x=chart_pareto["Defect Type"],
                y=chart_pareto["Defect Rate (%)"],
                name="Defect Rate",
                marker=dict(color="#4472C4",
                            line=dict(color="#244A86", width=1)),
                text=[f"{value:.2f}%" for value in chart_pareto["Defect Rate (%)"]],
                textposition="outside",
                textfont=dict(size=13, color="#202020", family="Arial"),
                cliponaxis=False,
                hovertemplate="<b>%{x}</b><br>Defect rate: %{y:.3f}%<extra></extra>"
            ),
            secondary_y=False
        )
        fig_pareto.add_trace(
            go.Scatter(
                x=chart_pareto["Defect Type"],
                y=chart_pareto["Cumulative (%)"],
                name="Cumulative %",
                mode="lines+markers+text",
                line=dict(color="#F28C00", width=3),
                marker=dict(size=9, color="#F28C00"),
                text=[f"{value:.1f}%" for value in chart_pareto["Cumulative (%)"]],
                textposition="top center",
                textfont=dict(size=12, color="#C65F00", family="Arial"),
                cliponaxis=False,
                hovertemplate="<b>%{x}</b><br>Cumulative: %{y:.1f}%<extra></extra>"
            ),
            secondary_y=True
        )

        max_rate = float(chart_pareto["Defect Rate (%)"].max())
        rate_axis_max = max(0.1, np.ceil(max_rate * 1.25 * 100) / 100)

        fig_pareto.update_layout(
            title=f"Defect Pareto – {selected_period_label}",
            height=560,
            template="plotly_white",
            font=dict(family="Arial", size=13, color="#222222"),
            hovermode="x unified",
            legend=dict(orientation="h", yanchor="bottom", y=1.02,
                        xanchor="left", x=0,
                        font=dict(size=13, color="#222222")),
            margin=dict(t=100, b=150, l=75, r=85),
            plot_bgcolor="#FFFFFF",
            paper_bgcolor="#FFFFFF",
            bargap=0.22
        )
        fig_pareto.update_yaxes(
            title_text="Defect Rate (%)", range=[0, rate_axis_max],
            ticksuffix="%", tickfont=dict(size=12, color="#222222"),
            title_font=dict(size=14, color="#222222"),
            showgrid=True, gridcolor="#D6D6D6", zeroline=False,
            secondary_y=False
        )
        fig_pareto.update_yaxes(
            title_text="Cumulative Contribution (%)", range=[0, 110],
            dtick=20, ticksuffix="%",
            tickfont=dict(size=12, color="#222222"),
            title_font=dict(size=14, color="#222222"),
            showgrid=False, secondary_y=True
        )
        fig_pareto.update_xaxes(
            title_text="Defect Type", tickangle=-35,
            tickfont=dict(size=12, color="#222222"),
            title_font=dict(size=14, color="#222222"),
            showgrid=False, automargin=True
        )

        st.plotly_chart(
            fig_pareto,
            use_container_width=True,
            config={
                "displaylogo": False,
                "toImageButtonOptions": {
                    "format": "png",
                    "filename": f"{process.replace(' ', '_')}_Defect_Pareto",
                    "scale": 2
                }
            }
        )
        st.dataframe(
            pareto.style.format({
                "Defect Qty": "{:,.0f}",
                "Defect Rate (%)": "{:.3f}%",
                "Cumulative (%)": "{:.1f}%"
            }),
            use_container_width=True,
            hide_index=True
        )
    else:
        st.info(f"No defect quantity found for {selected_period_label}.")

    # Extra bar chart: select one defect and see its daily/weekly/monthly trend.
    st.divider()
    st.subheader(f"{process} – Individual Defect Trend")

    defect_totals = (
        defect_period_data[defect_cols]
        .apply(pd.to_numeric, errors="coerce")
        .fillna(0)
        .sum()
        .sort_values(ascending=False)
    )
    available_defects = defect_totals[defect_totals > 0].index.tolist()

    if available_defects:
        selected_defect = st.selectbox(
            "Select Defect Type",
            available_defects,
            index=0,
            key="individual_defect_select"
        )

        defect_trend_export = (
            defect_period_data.groupby(
                ["Period Start", "Period End", "Period Label"],
                as_index=False
            ).agg(
                Defect_Qty=(selected_defect, "sum"),
                Input_Qty=("INQty", "sum")
            )
            .sort_values("Period Start")
        )
        defect_trend_export = defect_trend_export.rename(
            columns={"Defect_Qty": "Defect Qty", "Input_Qty": "Input Qty"}
        )
        defect_trend_export["Defect Rate (%)"] = np.where(
            defect_trend_export["Input Qty"] > 0,
            defect_trend_export["Defect Qty"] /
            defect_trend_export["Input Qty"] * 100,
            0
        )

        fig_defect_trend = make_subplots(specs=[[{"secondary_y": True}]])
        fig_defect_trend.add_trace(
            go.Bar(
                x=defect_trend_export["Period Label"],
                y=defect_trend_export["Defect Qty"],
                name="Defect Quantity",
                marker=dict(color="#4472C4", line=dict(color="#244A86", width=1)),
                text=[f"{value:,.0f}" for value in defect_trend_export["Defect Qty"]],
                textposition="outside",
                textfont=dict(size=12, color="#202020", family="Arial"),
                cliponaxis=False,
                hovertemplate="<b>%{x}</b><br>Defect Qty: %{y:,.0f}<extra></extra>"
            ),
            secondary_y=False
        )
        fig_defect_trend.add_trace(
            go.Scatter(
                x=defect_trend_export["Period Label"],
                y=defect_trend_export["Defect Rate (%)"],
                name="Defect Rate (%)",
                mode="lines+markers+text",
                line=dict(color="#F28C00", width=3),
                marker=dict(size=8, color="#F28C00"),
                text=[f"{value:.3f}%" for value in defect_trend_export["Defect Rate (%)"]],
                textposition="top center",
                textfont=dict(size=11, color="#C65F00", family="Arial"),
                cliponaxis=False,
                hovertemplate="<b>%{x}</b><br>Defect Rate: %{y:.3f}%<extra></extra>"
            ),
            secondary_y=True
        )

        qty_max = float(defect_trend_export["Defect Qty"].max())
        rate_max = float(defect_trend_export["Defect Rate (%)"].max())
        fig_defect_trend.update_layout(
            title=f"{selected_defect} – {pareto_interval} Trend",
            height=470,
            template="plotly_white",
            font=dict(family="Arial", size=13, color="#222222"),
            hovermode="x unified",
            legend=dict(orientation="h", yanchor="bottom", y=1.02,
                        xanchor="left", x=0,
                        font=dict(size=12, color="#222222")),
            margin=dict(t=85, b=110, l=70, r=80),
            plot_bgcolor="#FFFFFF",
            paper_bgcolor="#FFFFFF",
            bargap=0.25
        )
        fig_defect_trend.update_xaxes(
            title_text=f"Production {pareto_interval}",
            tickangle=-90 if pareto_interval == "Daily" else -45,
            tickfont=dict(size=12, color="#222222"),
            title_font=dict(size=14, color="#222222"),
            showgrid=False,
            automargin=True
        )
        fig_defect_trend.update_yaxes(
            title_text="Defect Quantity",
            range=[0, max(1, qty_max * 1.25)],
            tickfont=dict(size=12, color="#222222"),
            title_font=dict(size=14, color="#222222"),
            showgrid=True,
            gridcolor="#D6D6D6",
            zeroline=False,
            secondary_y=False
        )
        fig_defect_trend.update_yaxes(
            title_text="Defect Rate (%)",
            range=[0, max(0.01, rate_max * 1.35)],
            ticksuffix="%",
            tickfont=dict(size=12, color="#222222"),
            title_font=dict(size=14, color="#222222"),
            showgrid=False,
            zeroline=False,
            secondary_y=True
        )
        st.plotly_chart(
            fig_defect_trend,
            use_container_width=True,
            config={
                "displaylogo": False,
                "toImageButtonOptions": {
                    "format": "png",
                    "filename": f"{selected_defect.replace(' ', '_')}_Trend",
                    "scale": 2
                }
            }
        )

        st.dataframe(
            defect_trend_export[
                ["Period Label", "Input Qty", "Defect Qty", "Defect Rate (%)"]
            ].style.format({
                "Input Qty": "{:,.0f}",
                "Defect Qty": "{:,.0f}",
                "Defect Rate (%)": "{:.3f}%"
            }),
            use_container_width=True,
            hide_index=True
        )
    else:
        st.info("No defect data available for the selected filters.")
else:
    st.info("No defect columns found in this process sheet.")

# ---------------- DOWNLOAD ----------------
st.divider()
st.subheader("Download Data")

summary = trend.copy()
summary["Process"] = process
output = BytesIO()
with pd.ExcelWriter(output, engine="openpyxl") as writer:
    process_data.to_excel(writer, sheet_name="Filtered Raw Data", index=False)
    summary.to_excel(writer, sheet_name="FPY Trend", index=False)
    if defect_cols and not pareto.empty:
        pareto.to_excel(writer, sheet_name="Defect Pareto", index=False)
    if not defect_trend_export.empty:
        defect_trend_export.to_excel(
            writer, sheet_name="Individual Defect Trend", index=False
        )
output.seek(0)

st.download_button(
    "Download Report (Excel)",
    data=output.getvalue(),
    file_name=f"DQ_{process.replace(' ', '_')}_FPY_Report.xlsx",
    mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
)

st.caption(
    "FPY = total OutQty ÷ total INQty × 100. "
    "Defect rate = defect quantity ÷ total INQty × 100. "
    "Pareto cumulative contribution = cumulative defect quantity ÷ total defect quantity × 100."
)


st.markdown(
    """
    <div style="text-align:center; color:#888888; font-size:13px;
                padding:18px 0 8px 0; border-top:1px solid #333333;
                margin-top:28px;">
        Powered by <strong>Safwan</strong>
    </div>
    """,
    unsafe_allow_html=True
)
