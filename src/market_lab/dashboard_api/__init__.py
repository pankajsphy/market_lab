"""FastAPI backend for the React indicator-explorer dashboard.

See `app.py` for the two HTTP endpoints and `chart_service.py` for the
orchestration that turns a symbol + selected indicator ids into a fully
composed Plotly figure, reusing `core.plotly_charts.build_interactive_chart`
exactly as the Streamlit screener does.
"""
