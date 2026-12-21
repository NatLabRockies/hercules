"""Tests for hercules.analysis.plotting."""

import json

import numpy as np
import pytest
from hercules.analysis import plotting

from tests.test_inputs.analysis_output import build_hercules_output

H_DICT = {
    "plant": {"interconnect_limit_export": 1500.0, "interconnect_limit_import": 0.0},
    "solar": {"component_type": "SolarPySAMPVWatts"},
}


def test_plot_timeseries_plotly(tmp_path):
    # Rows: solar power, plant export, LMP. One shaded run of in_peak.
    ho = build_hercules_output(
        tmp_path,
        {
            "solar.power": [0.0, 500.0, 1000.0, 500.0],
            "controller.battery.in_peak": [0.0, 1.0, 1.0, 0.0],
            "external_signals.LMP_RT": [10.0, 20.0, 30.0, 40.0],
        },
        H_DICT,
    )
    fig = plotting.plot_timeseries_plotly(
        ho,
        ["solar.power"],
        shade_columns={"controller.battery.in_peak": "gold"},
        save_file=str(tmp_path / "plot.html"),
    )
    assert (tmp_path / "plot.html").is_file()
    assert fig.layout.height == 3 * 250
    bands = [s for s in fig.layout.shapes if s.yref == "paper"]
    assert len(bands) == 1
    # Shading edges serialize as date strings, and each row has its own legend.
    shapes = json.loads(fig.to_json())["layout"]["shapes"]
    assert shapes[-1]["x0"] == "2024-01-01T00:01:00"
    assert [t.legend for t in fig.data[:4]] == ["legend", "legend2", "legend2", "legend3"]

    with pytest.raises(ValueError, match="not found"):
        plotting.plot_timeseries_plotly(ho, ["missing.power"])


def test_plot_shading_ignores_NaN_and_subsampling(tmp_path):
    # NaN flags are not shaded, and a one-step flag on an odd index survives 2-step bins.
    nan = float("nan")
    ho = build_hercules_output(
        tmp_path,
        {"solar.power": [0.0] * 6, "controller.flag": [nan, 1.0, 0.0, nan, 0.0, 0.0]},
        H_DICT,
    )
    fig = plotting.plot_timeseries_plotly(
        ho, ["solar.power"], plot_dt=120.0, shade_columns={"controller.flag": "gold"}
    )
    bands = [s for s in fig.layout.shapes if s.yref == "paper"]
    assert len(bands) == 1


def test_decimate_minmax():
    # 10001 points in 100 bins of 101: extremes and a spike survive, a NaN inside a bin is
    # skipped, an all-NaN bin becomes a gap, and short inputs are returned unchanged.
    x = np.arange(10_001)
    y = np.sin(x / 100.0)
    y[1234] = 5.0
    y[7777] = -5.0
    y[2020] = np.nan
    y[1010:1111] = np.nan
    xd, yd = plotting._decimate_minmax(x, y, 100)
    assert len(yd) <= 200
    assert np.all(np.diff(xd) >= 0)
    assert xd[np.nanargmax(yd)] == 1234
    assert xd[np.nanargmin(yd)] == 7777
    assert np.all(xd[np.isnan(yd)] == 1010)

    y_short = y[:50]
    assert plotting._decimate_minmax(x[:50], y_short, 100)[1] is y_short


def test_figure_for_range(tmp_path):
    # A 2-hour sub-range at 60 s keeps one extra row at each end and at most n_points per trace.
    n = 1000
    ho = build_hercules_output(
        tmp_path,
        {"solar.power": np.arange(n, dtype=float), "external_signals.LMP_RT": np.ones(n)},
        H_DICT,
    )
    rows, export_row = plotting._resolve_rows(
        ho, ["solar.power"], True, ("external_signals.LMP_RT",), {}
    )
    x_range = ("2024-01-01 02:00:00", "2024-01-01 04:00:00")
    fig = plotting._figure_for_range(ho, x_range, rows, export_row, {}, 40, 250, None)
    assert [t.name for t in fig.data] == [
        "solar.power",
        "plant.power_export",
        "analysis.plant.power_export_POI_limited",
        "external_signals.LMP_RT",
    ]
    assert fig.layout.uirevision == "hercules"
    solar = fig.data[0].y
    assert len(solar) <= 40
    assert solar[0] == 119.0 and solar[-1] == 241.0

    full = plotting._figure_for_range(ho, None, rows, export_row, {}, 40, 250, None).data[0].y
    assert len(full) <= 40
    assert full[0] == 0.0 and full[-1] == n - 1
