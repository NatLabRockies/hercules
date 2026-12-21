# Analysis

`hercules.analysis` post-processes one Hercules simulation: POI limiting, energy, revenue,
storage metrics, accredited capacity, plotting and the ENPAX/ProFAST hand-off. Every public
function takes a single `HerculesOutput` as its first argument; combining simulations is
left to the user.

```python
from hercules import HerculesOutput
from hercules.analysis import energy_market, utilities

ho = HerculesOutput("outputs/hercules_output.h5")
utilities.add_POI_limited_columns(ho)
energy = utilities.compute_energy_annual_MWh(ho)
revenue = energy_market.compute_revenue_RT_annual(ho)
```

See example 05 (`analyze_outputs.py`) for a complete script.

To reduce memory, load with `HerculesOutput(filename, dt_df=...)` to downsample; analysis
uses `ho.metadata["dt_df"]` as the time step. See
[Downsampling on Load](output_files.md#downsampling-on-load) for the POI-limiting caveat.

## Rules

1. **Logged, not reconstructed.** Anything known during the simulation (prices, offers,
   offer prices, cleared amounts, SOC, peak flags) is logged by Hercules or Hycon and read
   back. Post-processing only computes integrals and aggregates of logged signals,
   settlement (two-settlement revenue, POI limiting), control-independent benchmarks (TBX)
   and region market determinations (RA hours, peak blocks, capacity prices).
2. **POI limiting comes first.** Hercules lets `plant.power_export` exceed
   `plant.interconnect_limit_export`. `utilities.add_POI_limited_columns` adds
   `analysis.plant.power_export_POI_limited`, `analysis.plant.power_export_POI_excess` and
   `analysis.<component>.power_POI_limited`. The cut is taken only from components with
   positive power. It is distributed first by an explicit `curtailment_order` specification, then, if that doesn't exist, the order
   logged by Hycon's supervisory controller
   (`controller.<name>.curtailment_rank_<component>`), and finally if there are no other specifications, it is distributed in proportion to positive power.
   The limited component columns sum to the limited export. A warning is raised when the
   removed energy exceeds `warn_fraction` of the exported energy. Import beyond
   `plant.interconnect_limit_import` is not limited (it would change storage state); a
   warning is raised when it exceeds the same fraction.
3. **Delivered vs physical.** Energy, revenue, capacity factor, capacity market and
   ENPAX/ProFAST functions use the POI-limited columns (and add them if missing). Storage
   metrics use the raw logged signals, since the POI cut does not change what the equipment
   did.
4. **Names.** Columns added by analysis are prefixed `analysis.`. Function names are
   quantity-first with explicit non-default units (`compute_energy_total_MWh`,
   `compute_revenue_RT_annual`). Power is kW, energy kWh unless suffixed (`_MW`, `_MWh`),
   LMPs $/MWh, money `_USD`. Default column names are used only for Hercules channels;
   controller columns (`controller.<name>.<signal>`) are passed explicitly.
5. **Annual values** scale the simulation total by `hours_per_year` (default 8760) over the
   hours represented by the rows of `ho.df`.

## Energy market

- `compute_revenue_RT_*` and `compute_revenue_DA_*` settle all energy at one price; charging
  is a cost.
- `compute_revenue_two_settlement_*(ho, power_column, power_cleared_DA_column)` pays the
  logged cleared DA power at the DA LMP and the deviation (delivered minus cleared) at the
  RT LMP. Returns `(total, DA, RT)`. `add_revenue_two_settlement_columns` adds the per-step
  values as `analysis.<name>_revenue_DA` and `analysis.<name>_revenue_RT`. Cleared DA above
  the POI is not curtailed; the shortfall settles at RT.
- `compute_revenue_TBX_*(ho, power_rated, duration_hours=4, ...)` is the perfect-foresight
  daily arbitrage benchmark, independent of the control. Prices are averaged into
  `block_minutes` blocks (60 for the published hourly TBX, 5 for sub-hourly RT); each day
  discharges in the most expensive `duration_hours` and charges in the cheapest
  `duration_hours / roundtrip_efficiency`. Days with too few blocks are dropped, and with
  `allow_skip` negative days earn 0. `day_timezone` sets the calendar day. `block_minutes`
  shorter than the simulation time step raises.

## Plotting

`plotting.plot_timeseries_plotly(ho, columns, ...)` draws one row per entry of `columns` (a
list entry shares a row), then plant export with its POI-limited value and the interconnect
limit, then the LMPs. `shade_columns` shades 0/1 columns (e.g. a logged peak flag) over all
rows; NaN is not shaded. Each trace keeps the min and max of each time bin, so spikes
survive: by default at most 20000 points per trace, or bins of width `plot_dt` (s). Shading
uses the full-resolution data.

### Interactive exploration

For long, high-resolution outputs (e.g. two years at 1 s), `plotting.serve_timeseries_plotly`
serves the same figure as a [Dash](https://dash.plotly.com) app. This enables the figure to be on a server that can be viewed remotely, which is a good option if the output is too large for local exploration. The full data stays in
Python; on every zoom or pan the visible range is re-decimated to `n_points` (default 2000)
points per trace, so you can go from the whole simulation down to single steps. It takes
the same row arguments as `plot_timeseries_plotly` and blocks until stopped (Ctrl+C).

```python
from hercules import HerculesOutput
from hercules.analysis import plotting

ho = HerculesOutput("outputs/hercules_output.h5")
plotting.serve_timeseries_plotly(ho, ["battery.power", "battery.SOC"], port=8050)
```

The server binds to `127.0.0.1` by default. Dash has no authentication, so do not set
`host="0.0.0.0"` on shared machines. To view a server running on a remote (e.g. HPC compute)
node, forward the port from your machine and open `http://localhost:8050`:

```bash
ssh -N -o ExitOnForwardFailure=yes -L 8050:localhost:8050 -J <user>@<login-node> <user>@<compute-node>
```

`-N` keeps the tunnel open without a shell, so the command appears to hang; leave it running.
If ssh reports `bind [127.0.0.1]:8050: Address already in use`, another process (often an
old tunnel or a local server) holds the port on your machine: stop it (`lsof -i :8050`) or
forward a different local port, e.g. `-L 8051:localhost:8050` and open
`http://localhost:8051`.
