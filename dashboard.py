from __future__ import annotations

import json
import time
from pathlib import Path

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

CSV_PATH = Path(__file__).resolve().parent / "anomalies_report.csv"
AUDIT_PATH = Path(__file__).resolve().parent / "anomalies_audit.json"


def load_audit_metadata() -> pd.DataFrame:
    """Read audit records and normalize them for timeline and root-cause merging."""
    if not AUDIT_PATH.exists():
        return pd.DataFrame(columns=["Timestamp", "root_cause", "threshold", "reconstruction_loss", "is_anomaly"])

    records: list[dict] = []
    with AUDIT_PATH.open("r", encoding="utf-8") as handle:
        for line in handle:
            text = line.strip()
            if not text:
                continue
            try:
                payload = json.loads(text)
            except json.JSONDecodeError:
                continue

            if not isinstance(payload, dict):
                continue

            timestamp = payload.get("timestamp") or payload.get("Timestamp") or payload.get("time")
            if not timestamp:
                continue

            records.append(
                {
                    "Timestamp": timestamp,
                    "root_cause": payload.get("root_cause")
                    or payload.get("rootCause")
                    or payload.get("reason")
                    or "Unknown",
                    "threshold": payload.get("threshold"),
                    "reconstruction_loss": payload.get("reconstruction_loss"),
                    "is_anomaly": bool(payload.get("is_anomaly", False)),
                }
            )

    if not records:
        return pd.DataFrame(columns=["Timestamp", "root_cause", "threshold", "reconstruction_loss", "is_anomaly"])

    audit_df = pd.DataFrame(records)
    audit_df["Timestamp"] = pd.to_datetime(audit_df["Timestamp"], errors="coerce")
    return audit_df


def load_telemetry_data() -> pd.DataFrame:
    """Load telemetry CSV and normalize the expected ARES columns."""
    if not CSV_PATH.exists():
        return pd.DataFrame()

    df = pd.read_csv(CSV_PATH)
    if df.empty:
        return df

    expected_columns = [
        "Timestamp",
        "CPU Usage (%)",
        "Latency (ms)",
        "Error Rate (%)",
        "Anomaly Score",
    ]

    missing = [column for column in expected_columns if column not in df.columns]
    if missing:
        return pd.DataFrame()

    df = df.copy()
    df["Timestamp"] = pd.to_datetime(df["Timestamp"], errors="coerce")
    for column in ["CPU Usage (%)", "Latency (ms)", "Error Rate (%)", "Anomaly Score"]:
        df[column] = pd.to_numeric(df[column], errors="coerce")

    df["is_anomaly"] = df["Anomaly Score"].ge(0.8)
    return df.sort_values("Timestamp", ascending=True, na_position="last").reset_index(drop=True)


def build_time_series_figure(df: pd.DataFrame, metric: str, threshold: float, color: str) -> go.Figure:
    """Create a Plotly time-series chart for one metric with anomaly overlays."""
    fig = go.Figure()
    fig.add_trace(
        go.Scatter(
            x=df["Timestamp"],
            y=df[metric],
            mode="lines",
            name=metric,
            line=dict(color=color, width=2),
            hovertemplate="%{x}<br>%{y:.2f}<extra></extra>",
        )
    )

    anomaly_points = df[df["is_anomaly"]].copy()
    if not anomaly_points.empty:
        fig.add_trace(
            go.Scatter(
                x=anomaly_points["Timestamp"],
                y=anomaly_points[metric],
                mode="markers",
                name="Detected anomaly",
                marker=dict(color="red", size=10, symbol="circle"),
                hovertemplate="%{x}<br>%{y:.2f}<extra>Detected anomaly</extra>",
            )
        )

    fig.add_hline(
        y=threshold,
        line_dash="dash",
        line_color="rgba(255, 99, 71, 0.9)",
        annotation_text=f"{metric} threshold: {threshold}",
        annotation_position="top left",
    )

    fig.update_layout(
        title=f"{metric} over time",
        template="plotly_white",
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="left", x=0),
        hovermode="x unified",
        margin=dict(l=10, r=10, t=40, b=10),
    )
    return fig


def apply_auto_refresh() -> None:
    """Use a lightweight native timer to refresh the screen on a cadence."""
    refresh_seconds = st.session_state.get("refresh_seconds", 5)
    st.session_state.setdefault("last_refresh_time", time.monotonic())

    now = time.monotonic()
    if now - st.session_state["last_refresh_time"] >= refresh_seconds:
        st.session_state["last_refresh_time"] = now
        st.rerun()


def build_recent_anomalies_table(df: pd.DataFrame, audit_df: pd.DataFrame) -> pd.DataFrame:
    """Merge audit metadata and keep the most recent anomaly rows for the table."""
    recent = df[df["is_anomaly"]].copy()
    if recent.empty:
        return recent

    recent = recent.sort_values("Timestamp", ascending=False).head(10).copy()

    if not audit_df.empty:
        merged = recent.merge(
            audit_df[["Timestamp", "root_cause"]].drop_duplicates(),
            on="Timestamp",
            how="left",
        )
        recent = merged

    recent["Severity"] = recent["Anomaly Score"].apply(
        lambda score: "Critical"
        if score >= 0.95
        else "High"
        if score >= 0.85
        else "Medium"
    )
    recent["root_cause"] = recent.get("root_cause", "Unknown").fillna("Unknown")
    return recent[[
        "Timestamp",
        "CPU Usage (%)",
        "Latency (ms)",
        "Error Rate (%)",
        "Anomaly Score",
        "Severity",
        "root_cause",
    ]].reset_index(drop=True)


def highlight_severity(value: str) -> str:
    """Return a DataFrame cell style based on anomaly severity."""
    if value == "Critical":
        return "background-color: #ff4d4d; color: white; font-weight: bold"
    if value == "High":
        return "background-color: #ffb347; color: black; font-weight: bold"
    if value == "Medium":
        return "background-color: #ffd966; color: black; font-weight: bold"
    return "background-color: #eaf2ff; color: black"


def main() -> None:
    st.set_page_config(page_title="ARES Platform - Live Anomaly Control Center", layout="wide")
    st.title("ARES Platform - Live Anomaly Control Center")

    with st.sidebar:
        st.header("Live controls")
        refresh_seconds = st.slider("Auto-refresh interval (seconds)", min_value=2, max_value=10, value=5, step=1)
        st.session_state["refresh_seconds"] = refresh_seconds
        st.caption("The dashboard automatically refreshes to show recent metrics and anomalies.")
        if st.button("Refresh now"):
            st.rerun()

    apply_auto_refresh()

    df = load_telemetry_data()
    audit_df = load_audit_metadata()

    if df.empty or df["Timestamp"].dropna().empty:
        st.warning("No telemetry data found. Run monitor_live.ps1 to start ingestion.")
        st.stop()

    if not audit_df.empty:
        audit_df = audit_df.dropna(subset=["Timestamp"]).copy()
        audit_df["Timestamp"] = pd.to_datetime(audit_df["Timestamp"], errors="coerce")

    df["is_anomaly"] = df["Anomaly Score"].ge(0.8)

    total_anomalies = int(df["is_anomaly"].sum())
    avg_cpu = float(df["CPU Usage (%)"].mean()) if not df["CPU Usage (%)"].empty else 0.0
    avg_latency = float(df["Latency (ms)"].mean()) if not df["Latency (ms)"].empty else 0.0
    avg_error_rate = float(df["Error Rate (%)"].mean()) if not df["Error Rate (%)"].empty else 0.0

    metrics = st.columns(4)
    metrics[0].metric("Total Anomalies Detected", total_anomalies)
    metrics[1].metric("Avg CPU Usage (%)", f"{avg_cpu:.2f}")
    metrics[2].metric("Avg Latency (ms)", f"{avg_latency:.2f}")
    metrics[3].metric("Avg Error Rate (%)", f"{avg_error_rate:.2f}")

    chart_columns = st.columns(1)
    with chart_columns[0]:
        st.plotly_chart(
            build_time_series_figure(df, "CPU Usage (%)", threshold=85, color="#4C78A8"),
            use_container_width=True,
        )
        st.plotly_chart(
            build_time_series_figure(df, "Latency (ms)", threshold=1500, color="#F58518"),
            use_container_width=True,
        )
        st.plotly_chart(
            build_time_series_figure(df, "Error Rate (%)", threshold=10, color="#54A24B"),
            use_container_width=True,
        )

    recent_table = build_recent_anomalies_table(df, audit_df)
    if recent_table.empty:
        st.info("No anomaly records are currently available in the telemetry feed.")
    else:
        recent_table["root_cause"] = recent_table["root_cause"].fillna("Unknown")
        styled_table = recent_table.style.applymap(highlight_severity, subset=["Severity"])
        st.subheader("Recent anomaly events")
        st.dataframe(styled_table, use_container_width=True, hide_index=True)

    st.caption(f"Telemetry window: {df['Timestamp'].min()} to {df['Timestamp'].max()}")


if __name__ == "__main__":
    main()

"""
Run the dashboard locally:
    streamlit run dashboard.py
"""
