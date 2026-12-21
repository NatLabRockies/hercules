# Output Files

Hercules generates HDF5 output files containing simulation data for analysis and visualization. This page describes the file format, available utilities for reading the data, and how HerculesModel generates these files.

All values in output files represent **instantaneous** quantities at each time step, not period averages. This differs from the convention used by input data files, where timestamps mark the start of a reporting period. See [Time Interpretation](timing.md#time-interpretation-inputs-vs-internal-values) for details on this distinction and the midpoint correction applied during input interpolation.

Every simulation step is written to the output file, so the output time step always equals the simulation time step (`dt_sim`). Data can be downsampled when loaded; see [Downsampling on Load](#downsampling-on-load).

## File Format

Hercules outputs simulation data in HDF5 (Hierarchical Data Format 5) format.

## File Structure

The HDF5 file contains the following structure:

```
hercules_output.h5
├── data/
│   ├── time                    # Simulation time points (seconds)
│   ├── step                    # Simulation step numbers
│   ├── plant_power_export      # Power at the POI, sum of component power (kW)
│   ├── plant_locally_generated_power  # Sum of generator power (kW)
│   ├── components/
│   │   ├── wind_farm.power                   # Wind farm power output
│   │   ├── wind_farm.power_hypothetical               # Uncurtailed wind farm power (if logged)
│   │   ├── wind_farm.wind_speed_mean_background # Farm-average background wind speed
│   │   ├── wind_farm.wind_speed_mean_withwakes   # Farm-average with-wakes wind speed
│   │   ├── wind_farm.wind_direction_mean     # Farm-average wind direction
│   │   ├── wind_farm.turbine_powers.000      # Turbine 0 power (if logged)
│   │   ├── wind_farm.turbine_powers.001      # Turbine 1 power (if logged)
│   │   ├── solar_farm.power                  # Solar farm AC power after control (kW)
│   │   ├── solar_farm.power_hypothetical              # Uncurtailed AC power (kW) (if logged)
│   │   ├── solar_farm.DC_power_hypothetical           # Uncurtailed DC power (kW) (if logged)
│   │   ├── solar_farm.DNI                    # Direct normal irradiance (if logged)
│   │   ├── solar_farm.POA                    # Plane-of-array irradiance (if logged)
│   │   ├── battery.power                     # Battery AC power, discharge positive (if present)
│   │   ├── battery.SOC                       # Battery state of charge (if logged)
│   │   └── ...                               # Other component outputs
│   └── external_signals/
│       └── ...                 # Other external signals
└── metadata/
    ├── h_dict                  # Simulation configuration (JSON string)
    ├── dt_sim                  # Simulation (and output) time step (seconds)
    ├── starttime               # Simulation start time (always 0.0 seconds)
    ├── endtime                 # Simulation end time (duration in seconds)
    ├── start_clock_time        # Simulation start wall clock time
    ├── end_clock_time          # Simulation end wall clock time
    ├── total_time_wall         # Total wall clock time for simulation
    ├── starttime_utc           # Simulation start UTC time (Unix timestamp)
    └── ...                     # Other metadata attributes
```

## Reading Output Files

Hercules provides several utilities in the `utilities` module for reading and analyzing output files:

### Basic Reading

```python
from hercules.utilities import read_hercules_hdf5

# Read entire file
df = read_hercules_hdf5("outputs/hercules_output.h5")
print(df.head())
```

### Subset Reading

For large datasets, you can read only specific columns or time ranges:

```python
from hercules.utilities import read_hercules_hdf5_subset

# Read specific columns
df_subset = read_hercules_hdf5_subset(
    "outputs/hercules_output.h5",
    columns=["wind_farm.power", "wind_farm.wind_speed_mean_background", "solar_farm.power"],
)

# Read specific time range (seconds)
df_time_range = read_hercules_hdf5_subset(
    "outputs/hercules_output.h5",
    time_range=(3600, 7200),  # 1-2 hours into simulation
)

# Combine both filters
df_filtered = read_hercules_hdf5_subset(
    "outputs/hercules_output.h5", columns=["plant.power_export"], time_range=(0, 3600)
)
```

### Metadata Access

```python
from hercules.utilities import get_hercules_metadata

# Get simulation metadata
metadata = get_hercules_metadata("outputs/hercules_output.h5")
print(f"Simulation configuration: {metadata['h_dict']}")
print(f"Start time: {metadata.get('starttime_utc')}")
```

### Convenience Class

For easier access to both data and metadata, you can use the `HerculesOutput` convenience class:

```python
from hercules import HerculesOutput

# Initialize with filename
ho = HerculesOutput("outputs/hercules_output.h5")

# Access metadata with dot notation
print(f"Simulation time step: {ho.dt_sim}")
print(f"Simulation configuration: {ho.h_dict}")

# Access full data
data = ho.df
print(data.head())

# Get subset of data
subset = ho.get_subset(columns=["wind_farm.power", "solar_farm.power"], time_range=(3600, 7200))
```

The `HerculesOutput` class provides a convenient interface while still allowing direct access to the underlying utility functions if needed.

### Downsampling on Load

`HerculesOutput` can downsample the data after loading to reduce memory and speed up analysis:

```python
ho = HerculesOutput("outputs/hercules_output.h5", dt_df=300, downsample_method="mean")
```

- `dt_df` (s) must be a multiple of the file's time step. The row spacing of `ho.df` is stored in `ho.metadata["dt_df"]` (equal to `dt_sim` without downsampling) and is used by `hercules.analysis`.
- `time`, `time_utc` and `step` always mark the start of each interval.
- `"mean"` (default) averages each interval, so values become period averages (the input file convention) and energy is preserved. `"first"` keeps the instantaneous value at the start of each interval.
- A trailing partial interval is dropped.
- Per-step amounts (`<electrolyzer>.H2_output`, `analysis.*_revenue_DA`, `analysis.*_revenue_RT`) are summed over each interval with either method.
- With `"mean"`, missing values are skipped, except in `*_cleared_DA` columns, where they count as 0 (as in two-settlement revenue).
- Controller log columns are downsampled the same way.

POI limiting (`add_POI_limited_columns`) applied to downsampled data is approximate: with `"mean"`, overshoots above `plant.interconnect_limit_export` are averaged out, so the excess is understated; with `"first"`, a single sample can exaggerate or miss an overshoot.

### Saving a Processed Output

`ho.save` writes `ho.df` (including controller and analysis columns) and `ho.metadata` (including `dt_df`) to a Parquet file, which `HerculesOutput` can read back and downsample further:

```python
HerculesOutput("outputs/hercules_output.h5", dt_df=300).save("outputs/hercules_output_5min.parquet")
ho = HerculesOutput("outputs/hercules_output_5min.parquet", dt_df=3600)
```

### Controller Log

If the assigned controller provides a `write_log()` method (e.g. Hycon controllers), Hercules writes its log at the end of the simulation to a pickle file next to the main output, named `<output_stem>_controller_log.pkl` (e.g. `outputs/hercules_output_controller_log.pkl`).

`HerculesOutput` automatically merges this log into `ho.df` when present:

- Controller columns are prefixed with `controller.` (e.g. `controller.battery.power_setpoint`) to avoid collisions with Hercules columns.
- Array-valued signals are expanded to indexed columns (e.g. `controller.wind_farm.turbine_setpoints.000`).
- Rows are aligned on `time`; steps without a controller entry are `NaN`.

Pass `load_controller_log=False` to skip merging. Pickle files can execute arbitrary code when loaded, so only read controller logs from trusted sources.

### Time UTC Reconstruction

The `read_hercules_hdf5()` function automatically reconstructs UTC timestamps for each simulation step using the stored `starttime_utc` metadata:

```python
from hercules.utilities import read_hercules_hdf5

# Read data with reconstructed time_utc
df = read_hercules_hdf5("outputs/hercules_output.h5")
if "time_utc" in df.columns:
    print(f"UTC timestamps available: {df['time_utc'].head()}")
```

The reconstruction formula is:
```python
time_utc = starttime_utc + timedelta(seconds=time)
```

## Backward Compatibility

Hercules maintains backward compatibility with output files created before the timing model changes (prior to version 2.0). Old output files may contain:

- `zero_time_utc` instead of `starttime_utc`
- Different metadata field names

The `HerculesOutput` class and reading utilities automatically handle both old and new formats, so you can read any Hercules output file regardless of when it was created.

```
