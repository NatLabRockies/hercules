"""Plotting of a single Hercules simulation.

Functions are named for their plotting library (e.g. ``plot_timeseries_plotly``).
"""

import re
import socket
import webbrowser
from pathlib import Path

import numpy as np
import pandas as pd
import plotly.graph_objects as go
from dash import Dash, dcc, Input, no_update, Output
from plotly.subplots import make_subplots

from hercules.analysis.utilities import (
    _interconnect_limit_export,
    _require_default_index,
    add_POI_limited_columns,
    POWER_EXPORT_POI_LIMITED,
)
from hercules.hercules_output import HerculesOutput

MAX_POINTS = 20000


def _shading_shapes(times: pd.Series, flags: pd.Series, color: str) -> list[dict]:
    """Return one translucent full-height rectangle per run of 1s in ``flags`` (NaN is 0)."""
    padded = np.concatenate(([0], (flags.to_numpy() == 1).astype(int), [0]))
    edges = np.diff(padded)
    shapes = []
    for start, end in zip(np.where(edges == 1)[0], np.where(edges == -1)[0], strict=True):
        shapes.append(
            {
                "type": "rect",
                "xref": "x",
                "yref": "paper",
                "x0": times.iloc[start],
                "x1": times.iloc[min(end, len(times) - 1)],
                "y0": 0,
                "y1": 1,
                "fillcolor": color,
                "opacity": 0.15,
                "line": {"width": 0},
                "layer": "below",
            }
        )
    return shapes


def _minmax_indices(blocks: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Return the argmin and argmax of each row, ignoring NaN (an all-NaN row gives 0)."""
    i_min = blocks.argmin(axis=1)
    i_max = blocks.argmax(axis=1)
    # argmin/argmax return the first NaN, so only rows with NaN need the slow path (AI)
    nan_rows = np.isnan(blocks[np.arange(len(blocks)), i_min])
    if nan_rows.any():
        sub = blocks[nan_rows]
        nan = np.isnan(sub)
        i_min[nan_rows] = np.where(nan, np.inf, sub).argmin(axis=1)
        i_max[nan_rows] = np.where(nan, -np.inf, sub).argmax(axis=1)
    return i_min, i_max


def _decimate_minmax(x: np.ndarray, y: np.ndarray, n_bins: int) -> tuple[np.ndarray, np.ndarray]:
    """Keep the min and max of each of ``n_bins`` equal bins of ``y``, in time order.

    NaN is ignored within a bin; an all-NaN bin yields NaN (a gap). Inputs with at most
    ``n_bins`` points are returned unchanged.

    Args:
        x (np.ndarray): Sample positions (e.g. times).
        y (np.ndarray): Values.
        n_bins (int): Number of bins; the output has at most ``2 * n_bins`` points.

    Returns:
        tuple[np.ndarray, np.ndarray]: Decimated ``x`` and ``y``.
    """
    n = len(y)
    if n <= n_bins:
        return x, y
    width = -(-n // n_bins)
    n_full = n // width
    i_min, i_max = _minmax_indices(y[: n_full * width].reshape(n_full, width))
    if n_full * width < n:
        tail = np.full((1, width), np.nan)
        tail[0, : n - n_full * width] = y[n_full * width :]
        tail_min, tail_max = _minmax_indices(tail)
        i_min = np.append(i_min, tail_min)
        i_max = np.append(i_max, tail_max)
    offsets = np.arange(len(i_min)) * width
    i_min += offsets
    i_max += offsets
    idx = np.column_stack((np.minimum(i_min, i_max), np.maximum(i_min, i_max))).ravel()
    return x[idx], y[idx]


def _resolve_rows(
    ho: HerculesOutput,
    columns: list,
    show_power_export: bool,
    LMP_columns: tuple[str, ...],
    shade_columns: dict[str, str],
) -> tuple[list[list[str]], int | None]:
    """Return the plot rows and the 1-based row of the plant export (None if not shown).

    Adds the POI-limited columns if the export row is shown and they are missing.

    Raises:
        ValueError: If ``ho.df`` has a non-default index or a column is missing.
    """
    _require_default_index(ho)
    rows = [[c] if isinstance(c, str) else list(c) for c in columns]
    export_row = None
    if show_power_export:
        if POWER_EXPORT_POI_LIMITED not in ho.df.columns:
            add_POI_limited_columns(ho)
        rows.append(["plant.power_export", POWER_EXPORT_POI_LIMITED])
        export_row = len(rows)
    LMP_row = [c for c in LMP_columns if c in ho.df.columns]
    if LMP_row:
        rows.append(LMP_row)
    missing = [c for c in [*sum(rows, []), *shade_columns] if c not in ho.df.columns]
    if missing:
        raise ValueError(f"Columns not found in ho.df: {missing}")
    return rows, export_row


def _build_figure(
    ho: HerculesOutput,
    df: pd.DataFrame,
    rows: list[list[str]],
    export_row: int | None,
    shade_columns: dict[str, str],
    n_bins: int,
    height_per_row: int,
    title: str | None,
) -> go.Figure:
    """Build the stacked figure from ``df``, min/max-decimating each trace to ``n_bins``.

    Shading is computed from the full-resolution ``df``.
    """
    # Naive UTC times, matching the naive range strings plotly sends back (AI)
    times = df["time_utc"].dt.tz_localize(None)
    shapes = []
    for column, color in shade_columns.items():
        shapes += _shading_shapes(times, df[column], color)

    fig = make_subplots(rows=len(rows), cols=1, shared_xaxes=True, vertical_spacing=0.03)
    # One legend per row, placed beside that row (AI)
    legends = [f"legend{i}" if i > 1 else "legend" for i in range(1, len(rows) + 1)]
    for i, row in enumerate(rows, start=1):
        for column in row:
            x, y = _decimate_minmax(times.to_numpy(), df[column].to_numpy(), n_bins)
            fig.add_trace(
                go.Scatter(x=x, y=y, name=column, mode="lines", legend=legends[i - 1]),
                row=i,
                col=1,
            )
    if export_row is not None:
        fig.add_hline(
            y=_interconnect_limit_export(ho),
            line_dash="dash",
            line_color="gray",
            row=export_row,
            col=1,
        )

    for column, color in shade_columns.items():
        fig.add_trace(
            go.Scatter(x=[None], y=[None], mode="markers", name=column, marker_color=color),
            row=1,
            col=1,
        )
    for i, legend in enumerate(legends, start=1):
        top = fig.get_subplot(i, 1).yaxis.domain[1]
        fig.layout[legend] = {"x": 1.01, "xanchor": "left", "y": top, "yanchor": "top"}
    fig.update_layout(
        shapes=list(fig.layout.shapes) + shapes,
        height=height_per_row * len(rows),
        title=title,
        hovermode="x unified",
        hoverlabel_namelength=-1,
    )
    fig.update_xaxes(title_text="Time (UTC)", row=len(rows), col=1)
    return fig


def _figure_for_range(
    ho: HerculesOutput,
    x_range: tuple[str, str] | None,
    rows: list[list[str]],
    export_row: int | None,
    shade_columns: dict[str, str],
    n_points: int,
    height_per_row: int,
    title: str | None,
) -> go.Figure:
    """Build the server figure for ``x_range`` (naive UTC strings; None is the full range).

    Keeps one row beyond each end so lines reach the plot edges, and decimates each trace
    to at most ``n_points`` points.
    """
    df = ho.df
    if x_range is not None:
        start, end = (pd.Timestamp(v, tz="UTC") for v in x_range)
        i_start = max(df["time_utc"].searchsorted(start) - 1, 0)
        i_end = df["time_utc"].searchsorted(end, side="right") + 1
        df = df.iloc[i_start:i_end]
    fig = _build_figure(
        ho, df, rows, export_row, shade_columns, n_points // 2, height_per_row, title
    )
    fig.update_layout(uirevision="hercules")
    return fig


def plot_timeseries_plotly(
    ho: HerculesOutput,
    columns: list = (),
    date_range: tuple[str, str] | None = None,
    plot_dt: float | None = None,
    show_power_export: bool = True,
    LMP_columns: tuple[str, ...] = ("external_signals.LMP_DA", "external_signals.LMP_RT"),
    shade_columns: dict[str, str] | None = None,
    height_per_row: int = 250,
    title: str | None = None,
    save_file: str | None = None,
    open_browser: bool = False,
) -> go.Figure:
    """Plot columns of one simulation as plotly rows that share the time axis.

    Rows, top to bottom: one per entry of ``columns``; then (optionally) plant export with its
    POI-limited value and the export limit; then the LMP columns that exist.

    Args:
        ho (HerculesOutput): Hercules output.
        columns (list): One row per entry; an entry that is a list puts several columns in
            one row. Defaults to no extra rows.
        date_range (tuple[str, str] | None): Inclusive first and last UTC dates
            (``"YYYY-MM-DD"``). Defaults to None (whole simulation).
        plot_dt (float | None): Bin width (s); each trace keeps the min and max of each bin.
            Defaults to None, which keeps at most 20000 points per trace.
        show_power_export (bool): Add the ``plant.power_export`` row (kW). Defaults to True.
        LMP_columns (tuple[str, ...]): LMP columns ($/MWh) for the price row. Defaults to
            ``external_signals.LMP_DA`` and ``external_signals.LMP_RT``.
        shade_columns (dict[str, str] | None): 0/1 columns to shade over all rows, mapped to
            a color, e.g. ``{"controller.battery.in_peak": "gold"}``. NaN is not shaded.
            Defaults to None.
        height_per_row (int): Figure height per row (px). Defaults to 250.
        title (str | None): Figure title. Defaults to None.
        save_file (str | None): HTML file to write. Defaults to None.
        open_browser (bool): Open ``save_file`` in a browser. Defaults to False.

    Returns:
        go.Figure: The figure.

    Raises:
        ValueError: If a column is missing or ``date_range`` selects no rows.
    """
    shade_columns = shade_columns or {}
    rows, export_row = _resolve_rows(ho, columns, show_power_export, LMP_columns, shade_columns)

    df = ho.df
    if date_range is not None:
        times = pd.DatetimeIndex(df["time_utc"])
        start = pd.Timestamp(date_range[0], tz="UTC")
        end = pd.Timestamp(date_range[1], tz="UTC") + pd.Timedelta(days=1)
        df = df[(times >= start) & (times < end)]
        if df.empty:
            raise ValueError(f"date_range {date_range} selects no rows.")
    if plot_dt is None:
        n_bins = MAX_POINTS // 2
    else:
        width = max(round(plot_dt / float(ho.metadata["dt_df"])), 1)
        n_bins = -(-len(df) // width)
    fig = _build_figure(ho, df, rows, export_row, shade_columns, n_bins, height_per_row, title)

    if save_file is not None:
        fig.write_html(save_file)
        if open_browser:
            webbrowser.open(Path(save_file).resolve().as_uri())
    return fig


def serve_timeseries_plotly(
    ho: HerculesOutput,
    columns: list = (),
    show_power_export: bool = True,
    LMP_columns: tuple[str, ...] = ("external_signals.LMP_DA", "external_signals.LMP_RT"),
    shade_columns: dict[str, str] | None = None,
    height_per_row: int = 250,
    title: str | None = None,
    n_points: int = 2000,
    port: int = 8050,
    host: str = "127.0.0.1",
) -> None:
    """Serve the ``plot_timeseries_plotly`` figure as a Dash app that re-decimates on zoom. This
    enables interactive plot viewing where the plot is hosted on a remote server which can be
    accessed through a terminal. The backend of the plot provides the correct data slice for the
    current view.

    The full-resolution ``ho.df`` stays in Python; on every zoom or pan the visible range is
    min/max-decimated to at most ``n_points`` points per trace and sent to the browser.
    Blocks until stopped. Dash has no authentication, so keep the default ``host`` on shared
    machines and reach a remote server through SSH port forwarding.

    Args:
        ho (HerculesOutput): Hercules output.
        columns (list): As in ``plot_timeseries_plotly``. Defaults to no extra rows.
        show_power_export (bool): Add the ``plant.power_export`` row (kW). Defaults to True.
        LMP_columns (tuple[str, ...]): LMP columns ($/MWh) for the price row. Defaults to
            ``external_signals.LMP_DA`` and ``external_signals.LMP_RT``.
        shade_columns (dict[str, str] | None): 0/1 columns to shade, mapped to a color.
            Defaults to None.
        height_per_row (int): Figure height per row (px). Defaults to 250.
        title (str | None): Figure title. Defaults to None.
        n_points (int): Maximum points per trace sent to the browser. Defaults to 2000.
        port (int): Server port. Defaults to 8050.
        host (str): Address to bind. Defaults to ``"127.0.0.1"`` (local only).

    Raises:
        ValueError: If a column is missing.
    """
    shade_columns = shade_columns or {}
    rows, export_row = _resolve_rows(ho, columns, show_power_export, LMP_columns, shade_columns)
    figure_args = (rows, export_row, shade_columns, n_points, height_per_row, title)
    full_figure = _figure_for_range(ho, None, *figure_args)

    app = Dash(__name__)
    app.layout = dcc.Graph(id="timeseries", figure=full_figure)

    @app.callback(
        Output("timeseries", "figure"),
        Input("timeseries", "relayoutData"),
        prevent_initial_call=True,
    )
    def _on_relayout(relayout):
        relayout = relayout or {}
        for key, value in relayout.items():
            axis, _, attr = key.partition(".")
            if not re.fullmatch(r"xaxis\d*", axis):
                continue
            if attr == "autorange":
                return full_figure
            if attr == "range":
                return _figure_for_range(ho, value, *figure_args)
            if attr == "range[0]":
                x_range = (value, relayout[f"{axis}.range[1]"])
                return _figure_for_range(ho, x_range, *figure_args)
        return no_update

    print(f"Serving on http://{host}:{port} (Ctrl+C to stop)")
    print(
        f"Remote: ssh -N -o ExitOnForwardFailure=yes -L {port}:localhost:{port} "
        f"{socket.gethostname()} "
        f"(add -J <login-node> if needed), then open http://localhost:{port}"
    )
    app.run(host=host, port=port, debug=False)
