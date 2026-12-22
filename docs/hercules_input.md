# Hercules Input Files

Hercules input files are YAML configuration files that define simulation parameters and component configurations. These files are processed by the `load_hercules_input()` function in `utilities.py` to create the `h_dict` structure that drives the simulation.

## Overview

Input files use YAML format for readability and flexibility. The `Loader` class in `utilities.py` extends the standard YAML loader to support `!include` tags, allowing you to reference external files within your configuration.

## Structure

The input file structure mirrors the `h_dict` structure documented in the [h_dict page](h_dict.md). Key sections include:

- **Top level parameters**: `dt`, `starttime_utc`, `endtime_utc` (see [timing](timing.md) for details)
- **Plant configuration**: `interconnect_limit_export`, `interconnect_limit_import`
- **Plant component sections**: any number of user-named sections, each containing a `component_type` key that identifies the component class to use (see [Component Names, Types, and Categories](component_types.md))
- **External data**: `external_data` for external time series data (e.g., LMP prices, weather forecasts)
- **Optional settings**: `verbose`, `name`, `description`, `output_filename`


## Loading Process

The `load_hercules_input()` function in `utilities.py` performs comprehensive validation:

1. Loads the YAML file using the custom `Loader` class
2. Validates required keys (`dt`, `starttime_utc`, `endtime_utc`, `plant`)
3. Parses and validates UTC datetime strings for `starttime_utc` and `endtime_utc`
4. Computes derived values: `starttime` (always 0.0) and `endtime` (duration in seconds)
5. Ensures `plant.interconnect_limit_export` and `plant.interconnect_limit_import` are present and numeric, and the import limit is non-negative
6. Validates component configurations and types
7. Sets defaults for optional parameters (e.g., `verbose: False`)

## Example

```yaml
# Input YAML for hercules

name: example_simulation
description: Wind and Solar Farm Simulation

dt: 1.0
starttime_utc: "2020-01-01T00:00:00Z"  # Simulation start in UTC
endtime_utc: "2020-01-01T00:15:50Z"    # Simulation end (15 min 50 sec later)
verbose: False

plant:
  interconnect_limit_export: 30000  # kW
  interconnect_limit_import: 0  # kW

wind_farm:  # User-chosen component_name; component_type determines the class
  component_type: WindFarm
  wake_method: dynamic
  floris_input_filename: inputs/floris_input.yaml
  wind_input_filename: inputs/wind_input.csv
  turbine_filename: inputs/turbine_filter_model.yaml
  log_filename: log_wind_sim.log
  log_channels:
    - power
    - wind_speed_mean_background
    - wind_speed_mean_withwakes
    - wind_direction_mean
  floris_update_time: 30.0

solar_farm:  # User-chosen component_name
  component_type: SolarPySAMPVWatts
  solar_input_filename: inputs/solar_input.csv
  lat: 39.7442
  lon: -105.1778
  elev: 1829
  system_capacity: 10000  # kW (10 MW)
  tilt: 0  # degrees
  # use_resource_solar_dt: true  # optional; default true. See solar_pv.md.
  log_channels:
    - power
    - DNI
    - POA
    - AOI
  initial_conditions:
    power: 2000  # kW
    DNI: 1000
    POA: 1000

battery:  # User-chosen component_name
  component_type: BatteryDynamic
  energy_capacity: 10000  # kWh
  power_charge_max: 2500  # kW
  power_discharge_max: 2500  # kW
  # SOC_max: 1.0  # default; set < 1 to model degradation
  # SOC_min: 0.0  # default; set > 0 to model degradation
  log_channels:
    - power
    - SOC
    - power_setpoint
  initial_conditions:
    SOC: 0.5

controller:
  # Controller configuration here

output_dir: outputs
output_filename: hercules_output.h5
```

## External Data Configuration

Hercules supports loading external time series data from CSV files (e.g., electricity prices, weather forecasts, or other external signals). This data becomes available to controllers through `h_dict["external_signals"]`.

### Format

```yaml
external_data:
  external_data_filename: path/to/data.csv
  log_channels:
    - LMP_RT
    - wind_forecast
```

**Key features:**
- `external_data_filename`: Path to CSV file with `time_utc` column and data columns
- `log_channels`: Optional list of channels to log to HDF5 output
  - If **omitted**: all channels are logged (default behavior)
  - If **empty list** (`log_channels: []`): no channels are logged
  - If **non-empty list**: only listed channels are written to HDF5
  - **Important**: All channels are always available to the controller via `h_dict["external_signals"]`, regardless of `log_channels`

The pre-v3 top-level `external_data_file` key is no longer accepted.

### External Data File Format

The CSV file must contain:
- A `time_utc` column with UTC timestamps in ISO 8601 format. Unlike wind/solar/SCADA/playback inputs (which are treated as start-of-period period averages), external data values are treated as **instantaneous** samples at their timestamps and are upsampled to the simulation time grid via `"instantaneous_to_instantaneous"` (linear interpolation). If you need zero-order-hold (piecewise-constant) behaviour -- e.g. for LMP prices -- pre-process the file to include an extra row at the end of each interval carrying the previous value; see [Achieving zero-order-hold (ZOH) behaviour](timing.md#achieving-zero-order-hold-zoh-behaviour) and the [`generate_locational_marginal_price_dataframe_from_gridstatus`](../hercules/grid/grid_utilities.py) helper.
- One or more data columns with external signals. Note that the names of the other columns are arbitrary; any column names will be carried forward and interpolated. However, the values must be floats. Additionally, some controllers and plotting utilities that work on external signals may require specific column names like `LMP_RT`, `LMP_DA`, `wind_forecast`, etc.

Example `lmp_data.csv`:
```csv
time_utc,LMP_RT,LMP_DA,wind_forecast
2024-06-24T16:59:08Z,25.5,20.0,12.3
2024-06-24T17:04:08Z,26.1,20.0,12.5
2024-06-24T17:09:08Z,27.3,20.0,12.8
...
```

Hercules automatically interpolates external data to match the simulation time step.

### Usage in Controllers

All external data channels are accessible in the controller through `h_dict["external_signals"]`:

```python
class MyController:
    def step(self, h_dict):
        # Access external signals (all channels available)
        lmp_rt = h_dict["external_signals"]["LMP_RT"]
        lmp_da = h_dict["external_signals"]["LMP_DA"]
        wind_forecast = h_dict["external_signals"]["wind_forecast"]

        # Use signals for control logic
        if lmp_rt < 15:
            h_dict["battery"]["power_setpoint"] = -10000  # charge
        elif lmp_rt > 35:
            h_dict["battery"]["power_setpoint"] = 10000  # discharge
        else:
            h_dict["battery"]["power_setpoint"] = 0

        return h_dict
```

Even if `log_channels` only specifies `["LMP_RT"]`, the controller can still access all channels. The `log_channels` setting only controls what gets written to the HDF5 output file.

### Selective Logging Examples

**Example 1: Log all channels (default)**
```yaml
external_data:
  external_data_filename: data.csv
  # log_channels not specified → logs all channels
```

**Example 2: Log specific channels**
```yaml
external_data:
  external_data_filename: data.csv
  log_channels:
    - LMP_RT
    - wind_forecast
  # Only logs LMP_RT and wind_forecast (but all channels available to controller)
```

**Example 3: Log no channels**
```yaml
external_data:
  external_data_filename: data.csv
  log_channels: []  # Empty list → logs nothing (but all channels available to controller)
```

This is useful when you want external data available for control decisions but don't need it saved in the output file.

## Output Configuration Options

Hercules supports several output configuration options to optimize file size and write performance.

Every simulation step is logged to the output file; the logging time step always equals the simulation time step `dt`. To reduce output size limit `log_channels`, or downsample during post-processing.

### output_folder
Specifies where the Hercules output files should be written. This is an optional input. If it is not specified, then the output file will be written in a folder called `outputs` in the run directory.

### output_filename
Specifies the output file name. Hercules automatically ensures the file has a `.h5` extension for HDF5 format. This is an optional input. Note that this input only specifies the output file name. If you include a folder in this input, Hercules will ignore all previous entries except the last file name, and will write the output to the output folder location.

### output_use_compression
Controls HDF5 compression (default: True). Disable for faster writes if storage space is not a concern.

### output_buffer_size
Controls the memory buffer size for writing data (default: 50000 rows). Larger buffers improve performance but use more memory.

### Example with Output Configuration

```yaml
# Advanced output configuration example
dt: 1.0
starttime_utc: "2020-06-15T12:00:00Z"
endtime_utc: "2020-06-15T13:00:00Z"  # 1 hour simulation

output_filename: my_simulation.h5
output_use_compression: true
output_buffer_size: 10000

plant:
  interconnect_limit_export: 5000
  interconnect_limit_import: 0

wind_farm:
  component_type: WindFarm
  wake_method: dynamic
  floris_input_filename: inputs/floris_input.yaml
  wind_input_filename: inputs/wind_input.csv
  turbine_filename: inputs/turbine_filter_model.yaml
  log_channels:
    - power
    - wind_speed_mean_background
    - wind_speed_mean_withwakes
    - wind_direction_mean
  floris_update_time: 30.0

controller:
```

## Validation

The `load_hercules_input()` function performs strict validation on input files to catch configuration errors early. This includes checking for:

- Required keys at the top level (`dt`, `starttime_utc`, `endtime_utc`, `plant`)
- Valid UTC datetime strings (ISO 8601 format) for `starttime_utc` and `endtime_utc`
  - Accepts: strings ending with "Z" (explicit UTC) or naive strings (no timezone)
  - Rejects: strings with timezone offsets (e.g., `+05:00`, `-08:00`) since the field must be UTC
- Logical time ordering (`endtime_utc` must be after `starttime_utc`)
- Valid component types and configurations
- Numeric validation for timing and power parameters
- File existence checks for referenced input files
- Component-specific validation (e.g., `log_channels` must be a list of valid channel names)

Invalid configurations will raise descriptive `ValueError` exceptions to help with debugging.
