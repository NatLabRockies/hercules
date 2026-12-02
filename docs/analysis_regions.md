# Analysis regions

Region market data (seasons, zones, accreditation fractions, capacity prices and time
series) is kept in a YAML file per region and read with `regions.load_region`:

```python
from hercules.analysis.regions import load_region

region = load_region("miso")  # built-in file
region = load_region("my_miso.yaml")  # edited copy, by path
```

Paths in the optional `data_files` are relative to the YAML file. The dict is passed to
`capacity_market` functions and region modules.

## YAML keys

| Key | Contents |
|---|---|
| `name` | Region name (e.g. `MISO`); selects the region's accreditation rules in `enpax_profast` |
| `sources` | Source and vintage of each table |
| `seasons` | Months of each season |
| `zones` | Zone id -> zone attributes (MISO: `subregion` for RA hours, `peak_zone` for peak hours) |
| `accreditation_fraction` | Accredited fraction of rated power by resource class (`solar`, `wind`, `battery`) and season |
| `capacity_price_USD_per_MW_day` | Capacity price by year, zone and season |
| `peak_block_duration_hours` | Length of the daily peak block (h) |
| `data_files` | Optional time-series files, relative to the YAML; for MISO they replace the downloaded time series |

MISO also has `market_time_offset_hours` (EST, -5) and `raw_data_urls` (the MISO files the
time series are built from).

## Capacity market (any region)

`capacity_market.compute_capacity_accredited_seasonal_MW(ho, region, component)` is the
class fraction times the component's rated AC power (`capacity_rated`, or
`power_discharge_max` for storage), capped at `plant.interconnect_limit`.
`compute_capacity_accredited_MW` is the day-weighted mean over seasons and
`compute_revenue_capacity_annual` sums accredited MW x price x days per season. Both accept
seasonal values from a region module.

## MISO

- `miso.add_is_peak_column(ho, zone)` adds `analysis.is_peak`: 1 inside the 4 h block
  starting at each day's forecast (MTLF) peak-load hour of the zone. Raises if any
  simulated market day has no peak-load data.
- `miso.add_RA_hour_columns(ho, zone)` adds `analysis.season` (by the date in EST),
  `analysis.RA_hour` and `analysis.AAOC_hour` for the zone's subregion; NaN outside the
  hours covered by the RA-hour files.
- `miso.compute_capacity_accredited_seasonal_MW(ho, zone, component)` applies MISO's
  hourly availability at a shared POI, with storage served first. Storage keeps the class
  value, scaled down if the storage components' combined `power_discharge_max` exceeds the
  POI. A generator sharing the POI with storage is scaled, per season over the RA hours in
  the simulation, by

  $$\frac{\sum_h \min(P_h, \max(\mathrm{POI} - A_h, 0))}{\sum_h \min(P_h, \mathrm{POI})}$$

  where $P_h$ is the hourly mean `power_hypothetical` of the generators, $A_h$ the
  storage's available discharge (rated `power_discharge_max`, or a logged column passed in
  `storage_available_columns`) and POI the interconnect limit converted to the bus with
  `efficiency_bus_to_poi`. The zone's RA-hour columns are recomputed on each call, and the
  generator case raises if they are NaN anywhere in the simulation.

### MISO time series

The RA hours and daily peak-load hours are not shipped with Hercules. On first use, the
files listed in `raw_data_urls` are downloaded from MISO and the time series are built in
`~/.cache/hercules/miso` (or `$HERCULES_DATA_DIR/miso`). They are rebuilt whenever
`raw_data_urls` changes, so covering newer data, or following a file MISO has moved, only
needs an edit to that list. To build or rebuild by hand:

```bash
python -m hercules.analysis.regions.miso_data            # built-in miso.yaml
python -m hercules.analysis.regions.miso_data my_miso.yaml --force  # edited copy, download again
```

If a download fails (e.g. a blocked network), the error lists each file and where to save
it; files already in `raw/` are not downloaded again. MISO renames its current-year load
file (`dfal_HIST`) daily, so only year-end (`YYYY1231`) files are listed.
