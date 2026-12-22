import logging
import os
import re
from pathlib import Path

import h5py
import numpy as np
import pandas as pd
import polars as pl
import yaml
from scipy.interpolate import interp1d

# Hercules float type for consistent precision
hercules_float_type = np.float32
hercules_complex_type = np.csingle
# Time must stay float64; float32 cannot resolve sub-second steps over long runs
hercules_time_type = np.float64

# Names changed by the v3 nomenclature refactor, see docs/nomenclature.md
RENAMED_KEYS = {
    "output_file": "output_filename",
    "log_file": "log_filename",
    "log_file_name": "log_filename",
    "external_data_file": "external_data_filename",
    "floris_input_file": "floris_input_filename",
    "turbine_file_name": "turbine_filename",
    "cq_table_file": "cq_table_filename",
    "floris_update_time_s": "floris_update_time",
    "capacity": "capacity_rated",
    "rated_capacity": "capacity_rated",
    "rated_turbine_power": "turbine_power_rated",
    "rated_rotor_speed": "rotor_speed_rated",
    "rated_torque": "torque_rated",
    "initial_rpm": "rotor_speed_initial_rpm",
    "filterfreq_rotor_speed": "rotor_speed_filter_frequency",
    "gen_efficiency": "generator_efficiency",
    "max_pitch_rate": "pitch_rate_max",
    "max_torque_rate": "torque_rate_max",
    "ac_power_available": "power_hypothetical",
    "dc_power_available": "DC_power_hypothetical",
    "power_hyp": "power_hypothetical",
    "DC_power_hyp": "DC_power_hypothetical",
    "turbine_powers_hyp": "turbine_powers_hypothetical",
    "dni": "DNI",
    "poa": "POA",
    "aoi": "AOI",
    "charge_rate": "power_charge_max",
    "discharge_rate": "power_discharge_max",
    "max_SOC": "SOC_max",
    "min_SOC": "SOC_min",
    "soc": "SOC",
    "self_discharge_time_constant": "time_constant_self_discharge",
    "eta_bus_to_poi": "(removed, bus-to-POI losses not modeled)",
    "efficiency_bus_to_poi": "(removed, bus-to-POI losses not modeled)",
    "reject": "power_reject",
    "electrolyzer_signal": "power_setpoint (negative for consumption)",
    "power_input_kw": "power_allocated",
    "H2_mfr": "H2_MFR",
    "stacks_on": "stack_count_on",
    "min_stable_load_fraction": "load_stable_min_fraction",
    "ramp_rate_fraction": "ramp_rate_fraction_per_min",
    "run_up_rate_fraction": "run_up_rate_fraction_per_min",
    "hot_startup_time": "startup_time_hot",
    "warm_startup_time": "startup_time_warm",
    "cold_startup_time": "startup_time_cold",
    "min_up_time": "up_time_min",
    "min_down_time": "down_time_min",
    "hot_to_warm_time": "cooldown_time_warm",
    "hot_to_cold_time": "cooldown_time_cold",
    "startup_fuel_fraction": "fuel_startup_fraction",
    "shutdown_fuel_fraction": "fuel_shutdown_fraction",
    "hhv": "HHV",
    "n_total_starts": "start_count",
    "n_hot_starts": "start_count_hot",
    "n_warm_starts": "start_count_warm",
    "n_cold_starts": "start_count_cold",
    "power_available_kw": "(removed, unused)",
    "interconnect_limit": "interconnect_limit_export",
    "allow_grid_power_consumption": "(removed, set plant.interconnect_limit_import)",
}


def check_renamed_keys(section, where):
    """Raise an error if a dictionary uses names changed by the v3 nomenclature refactor.

    Checks the keys of ``section``, its ``initial_conditions`` keys and its
    ``log_channels`` entries.

    Args:
        section (dict): Input dictionary section to check.
        where (str): Description of the section, used in the error message.

    Raises:
        ValueError: If any old names are found.
    """
    names = list(section)
    names += list(section.get("initial_conditions") or {})
    names += [re.sub(r"\.\d{3}$", "", c) for c in section.get("log_channels") or []]
    old = sorted({n for n in names if n in RENAMED_KEYS})
    if old:
        renames = ", ".join(f"'{n}' -> '{RENAMED_KEYS[n]}'" for n in old)
        raise ValueError(
            f"{where} uses names changed in Hercules v3 (see docs/nomenclature.md): {renames}"
        )


class Loader(yaml.SafeLoader):
    """Custom YAML loader supporting !include tags.

    Extends yaml.SafeLoader to include other YAML files within a main YAML file.
    """

    def __init__(self, stream):
        """Initialize Loader with stream.

        Args:
            stream: YAML stream to load from.
        """
        self._root = os.path.split(stream.name)[0]

        super().__init__(stream)

    def include(self, node):
        """Include another YAML file at current location.

        Args:
            node: YAML node containing filename to include.

        Returns:
            dict: Parsed YAML content from included file.
        """
        filename = os.path.join(self._root, self.construct_scalar(node))

        with open(filename, "r") as f:
            return yaml.load(f, self.__class__)


Loader.add_constructor("!include", Loader.include)


def load_yaml(filename, loader=Loader):
    """Load and parse YAML file into dictionary.

    Supports custom YAML tags like !include. If filename is already a dict, returns it unchanged.

    Args:
        filename (Union[str, dict]): Path to YAML file or existing dictionary.
        loader (yaml.Loader, optional): YAML loader class. Defaults to custom Loader.

    Returns:
        dict: Parsed YAML data.
    """
    if isinstance(filename, dict):
        return filename  # filename already yaml dict
    with open(filename) as fid:
        return yaml.load(fid, loader)


def make_unique_name(parent_folder: str | Path, proposed_name: str, input_type: str):
    """Generate a folder or file name that does not already exist in a user-defined parent folder.

    Args:
        parent_folder (str | Path): directory that a folder is expected to be created in.
        proposed_name (str): folder or file name to check for existence and
            to use as the base folder or file description of a new an unique folder or file name.
        input_type (str): Type of input requesting the unique name ["folder" or "file"]

    Returns:
        str: unique directory or file name that does not yet exist in parent_folder.
    """

    # if folder(s) or file(s) exist with the same base name, make a new unique directory name
    # file_base = proposed_fname.split(fext)[0]

    if input_type == "folder":
        existing_files = [f for f in Path(parent_folder).glob(f"**/{proposed_name}*") if f.is_dir()]
    elif input_type == "file":
        # Remove only the .h5 suffix so other periods in the name are preserved.
        if proposed_name.endswith(".h5"):
            proposed_name = proposed_name[:-3]

        existing_files = [
            f for f in Path(parent_folder).glob(f"**/{proposed_name}*") if f.is_file()
        ]
    else:
        raise ValueError(f"Invalid input_type: {input_type}. Must be 'folder' or 'file'.")

    if len(existing_files) == 0:
        return Path(parent_folder) / proposed_name

    # get past numbers that were used to make unique folders by matching
    # folder names against the file base name followed by a number
    past_numbers = [
        int(re.findall(f"{proposed_name}[0-9]+", str(fname))[0].split(proposed_name)[-1])
        for fname in existing_files
        if len(re.findall(f"{proposed_name}[0-9]+", str(fname))) > 0
    ]

    if len(past_numbers) > 0:
        # if multiple folders have the same basename followed by a number,
        # take the maximum unique number and add one
        unique_number = int(max(past_numbers) + 1)
        if input_type == "file":
            proposed_name = f"{proposed_name}{unique_number}"
            return Path(parent_folder) / proposed_name
        return Path(parent_folder) / f"{proposed_name}{unique_number}"
    else:
        # if no folders have the same basename followed by a number,
        # but do have the same basename, then add a zero to the folder basename
        if input_type == "file":
            proposed_name = f"{proposed_name}0"
            return Path(parent_folder) / proposed_name
        return Path(parent_folder) / f"{proposed_name}0"


def _validate_utc_datetime_string(dt_str, field_name):
    """Validate that a datetime string represents UTC time.

    Accepts:
    - Strings ending with "Z" (explicit UTC in ISO 8601 format)
    - Naive strings with no timezone info (treated as UTC)

    Rejects:
    - Strings with timezone offsets (e.g., "+05:00", "-08:00")

    Args:
        dt_str (str): Datetime string to validate.
        field_name (str): Name of the field being validated (for error messages).

    Returns:
        pd.Timestamp: UTC-aware timestamp.

    Raises:
        ValueError: If string contains timezone offset or is invalid.
    """
    if not isinstance(dt_str, str):
        raise ValueError(f"{field_name} must be a string")

    dt_str_stripped = dt_str.strip()

    # Check for timezone offsets (not allowed since field name implies UTC)
    # Timezone offsets come after 'T' or at the end
    # Pattern matches timezone offsets like +05:00, -08:00, +05:30, etc.
    tz_offset_pattern = r"[+-]\d{2}:\d{2}$|[T][\d:-]*[+-]\d{2}:\d{2}"
    if re.search(tz_offset_pattern, dt_str_stripped):
        raise ValueError(
            f"{field_name} contains a timezone offset (e.g., +05:00, -08:00). "
            f"Since the field is named '{field_name}', it must be UTC time. "
            f"Use 'Z' to explicitly mark UTC (e.g., '2020-01-01T00:00:00Z') "
            f"or use a naive string without timezone info."
        )

    # Parse with utc=True to ensure result is UTC
    try:
        return pd.to_datetime(dt_str, utc=True)
    except (ValueError, TypeError) as e:
        raise ValueError(
            f"{field_name} must be a valid UTC datetime string in ISO 8601 format. "
            f"Accepted formats: 'YYYY-MM-DDTHH:MM:SSZ' (with Z) or "
            f"'YYYY-MM-DDTHH:MM:SS' (naive, treated as UTC). Error: {e}"
        )


def local_time_to_utc(local_time, tz):
    """Convert local time to UTC time string in ISO 8601 format with Z suffix.

    This utility helps users who only know their local time convert it to UTC,
    accounting for daylight saving time automatically. Useful for users less
    familiar with timezones who need to provide UTC timestamps for Hercules
    input files.

    Args:
        local_time (str or pd.Timestamp): Local datetime string or pandas Timestamp.
            Accepts formats like "2025-01-01T00:00:00" or "2025-07-01 00:00:00".
        tz (str): Timezone string using IANA timezone names (e.g., "America/Denver",
            "America/New_York", "Europe/London", "Asia/Tokyo"). Required parameter.

    Returns:
        str: UTC datetime string in ISO 8601 format with Z suffix (e.g.,
            "2025-01-01T07:00:00Z").

    Examples:
        >>> # Midnight Jan 1, 2025 in Mountain Time (MST, UTC-7, no DST)
        >>> local_time_to_utc("2025-01-01T00:00:00", tz="America/Denver")
        '2025-01-01T07:00:00Z'
        >>> # Midnight July 1, 2025 in Mountain Time (MDT, UTC-6, DST in effect)
        >>> local_time_to_utc("2025-07-01T00:00:00", tz="America/Denver")
        '2025-07-01T06:00:00Z'
        >>> # Eastern Time example
        >>> local_time_to_utc("2025-01-01T00:00:00", tz="America/New_York")
        '2025-01-01T05:00:00Z'

    Raises:
        ValueError: If local_time cannot be parsed or tz is invalid or missing.

    Note:
        Common timezone names:
        - US: "America/New_York", "America/Chicago", "America/Denver", "America/Los_Angeles"
        - Europe: "Europe/London", "Europe/Paris", "Europe/Berlin"
        - Asia: "Asia/Tokyo", "Asia/Shanghai", "Asia/Dubai"
        - Pacific: "Pacific/Auckland", "Pacific/Honolulu"

        For a complete list of all available IANA timezone names, see:
        - https://en.wikipedia.org/wiki/List_of_tz_database_time_zones
        - Or in Python: `import zoneinfo; zoneinfo.available_timezones()`
    """
    if tz is None:
        raise ValueError(
            "Timezone parameter 'tz' is required. "
            "Use IANA timezone names like 'America/Denver' or 'Europe/London'. "
            "See https://en.wikipedia.org/wiki/List_of_tz_database_time_zones for valid names."
        )

    # Parse local_time to pandas Timestamp (naive)
    try:
        dt = pd.to_datetime(local_time)
    except (ValueError, TypeError) as e:
        raise ValueError(f"Cannot parse local_time '{local_time}': {e}")

    # Localize naive datetime to the specified timezone
    try:
        dt_localized = dt.tz_localize(tz)
    except Exception as e:
        raise ValueError(
            f"Invalid timezone '{tz}': {e}. "
            "Use IANA timezone names like 'America/Denver' or 'Europe/London'. "
            "See https://en.wikipedia.org/wiki/List_of_tz_database_time_zones for valid names, "
            "or in Python: `import zoneinfo; zoneinfo.available_timezones()`"
        )

    # Convert to UTC
    dt_utc = dt_localized.tz_convert("UTC")

    # Format as ISO 8601 with Z suffix
    # Remove timezone info and add Z manually to match Hercules format
    utc_str = dt_utc.strftime("%Y-%m-%dT%H:%M:%SZ")

    return utc_str


def load_hercules_input(filename):
    """Load and validate Hercules input file.

    Loads YAML file and validates input structure, required keys, and data types.

    Args:
        filename (str): Path to Hercules input YAML file.

    Returns:
        dict: Validated Hercules input configuration with computed starttime/endtime.

    Raises:
        ValueError: If required keys missing, invalid data types, or incorrect structure.
    """
    h_dict = load_yaml(filename)

    # Define valid keys
    required_keys = ["dt", "starttime_utc", "endtime_utc", "plant"]
    # Lazy import to avoid circular dependency
    from hercules.component_registry import VALID_COMPONENT_TYPES

    valid_component_types = list(VALID_COMPONENT_TYPES)
    other_keys = [
        "name",
        "description",
        "logging",
        "controller",
        "verbose",
        "output_dir",
        "output_filename",
        "auto_increment_filenames",
        "external_data",
        "output_use_compression",
        "output_buffer_size",
    ]

    # Discover component entries: any top-level dict entry containing "component_type"
    component_names = [
        key for key, val in h_dict.items() if isinstance(val, dict) and "component_type" in val
    ]

    # Reject names changed by the v3 nomenclature refactor
    check_renamed_keys({k: v for k, v in h_dict.items() if k != "log_channels"}, filename)
    for key in ["plant", "logging", "external_data"]:
        if isinstance(h_dict.get(key), dict):
            check_renamed_keys(
                {k: v for k, v in h_dict[key].items() if k != "log_channels"},
                f"{key} in input file {filename}",
            )
    for key in component_names:
        check_renamed_keys(h_dict[key], f"{key} in input file {filename}")
        for sub_key, sub_val in h_dict[key].items():
            if isinstance(sub_val, dict) and "component_type" in sub_val:
                check_renamed_keys(sub_val, f"{key}.{sub_key} in input file {filename}")

    # Validate required keys
    for key in required_keys:
        if key not in h_dict:
            raise ValueError(f"Required key {key} not found in input file {filename}")

    # Validate and convert starttime_utc and endtime_utc to pandas Timestamps
    # If they're already Timestamps (e.g., from test h_dicts), use them directly
    if isinstance(h_dict["starttime_utc"], pd.Timestamp):
        starttime_utc = h_dict["starttime_utc"]
    else:
        starttime_utc = _validate_utc_datetime_string(h_dict["starttime_utc"], "starttime_utc")

    if isinstance(h_dict["endtime_utc"], pd.Timestamp):
        endtime_utc = h_dict["endtime_utc"]
    else:
        endtime_utc = _validate_utc_datetime_string(h_dict["endtime_utc"], "endtime_utc")

    # Validate endtime_utc is after starttime_utc
    if endtime_utc <= starttime_utc:
        raise ValueError(f"endtime_utc must be after starttime_utc in input file {filename}")

    # Store UTC timestamps in h_dict
    h_dict["starttime_utc"] = starttime_utc
    h_dict["endtime_utc"] = endtime_utc

    # Validate plant structure
    if not isinstance(h_dict["plant"], dict):
        raise ValueError(f"Plant must be a dictionary in input file {filename}")

    for key in ["interconnect_limit_export", "interconnect_limit_import"]:
        if key not in h_dict["plant"]:
            raise ValueError(f"Plant must contain an {key} key in input file {filename}")
        if not isinstance(h_dict["plant"][key], (float, int)):
            raise ValueError(f"plant.{key} must be a number in input file {filename}")

    import_limit = h_dict["plant"]["interconnect_limit_import"]
    if np.isnan(import_limit) or import_limit < 0:
        raise ValueError(
            f"plant.interconnect_limit_import must be non-negative (.inf for no limit) "
            f"in input file {filename}"
        )

    # Pass through optional power setpoint schedule
    if "power_setpoint_schedule" in h_dict["plant"]:
        schedule = h_dict["plant"]["power_setpoint_schedule"]
        if not isinstance(schedule, dict):
            raise ValueError(
                f"power_setpoint_schedule must be a dictionary in input file {filename}"
            )
        if "time" not in schedule or "power_setpoint_fraction" not in schedule:
            raise ValueError(
                f"power_setpoint_schedule must contain 'time' and 'power_setpoint_fraction' keys "
                f"in input file {filename}"
            )
        if len(schedule["time"]) != len(schedule["power_setpoint_fraction"]):
            raise ValueError(
                f"'time' and 'power_setpoint_fraction' lists in power_setpoint_schedule "
                f"must be the same length in input file {filename}"
            )
        # Validate time and power_setpoint types
        if not all(isinstance(t, (float, int)) for t in schedule["time"]):
            raise ValueError(
                f"All entries in power_setpoint_schedule 'time' list must be floats or ints "
                f"in input file {filename}"
            )
        if not all(
            isinstance(p, (float, int, list, tuple)) for p in schedule["power_setpoint_fraction"]
        ):
            raise ValueError(
                f"All entries in power_setpoint_schedule 'power_setpoint_fraction' list "
                f"must be floats, ints, lists, or tuples in input file {filename}"
            )

    if "log_every_n" in h_dict:
        raise ValueError(
            f"log_every_n was removed in Hercules v3 (found in input file {filename}). "
            "Every simulation step is now logged; handle any downsampling in postprocessing."
        )

    # Validate all keys are valid: required, known other keys, or a discovered component entry
    for key in h_dict:
        if key not in required_keys + component_names + other_keys:
            raise ValueError(
                f'Key "{key}" is not a recognised key in input file {filename}. '
                "If this is a plant component, ensure it contains a 'component_type' field."
            )

    # Disallow pre-defined start/end; derive from UTC + dt policy
    if ("starttime" in h_dict) or ("endtime" in h_dict):
        raise ValueError("starttime/endtime must not be provided; they are derived from *_utc")

    # Validate component structures (component_names entries already have component_type,
    # but we still check each is a dict for safety)
    for key in component_names:
        if not isinstance(h_dict[key], dict):
            raise ValueError(f"{key} must be a dictionary in input file {filename}")

    # Set verbose default and validate
    if "verbose" not in h_dict:
        h_dict["verbose"] = False
    elif not isinstance(h_dict["verbose"], bool):
        raise ValueError(f"Verbose must be a boolean in input file {filename}")

    # Set auto_increment_filenames default and validate
    if "auto_increment_filenames" not in h_dict:
        h_dict["auto_increment_filenames"] = False
    elif not isinstance(h_dict["auto_increment_filenames"], bool):
        raise ValueError(f"auto_increment_filenames must be a boolean in input file {filename}")

    # Validate no components have verbose key
    for key in component_names:
        if "verbose" in h_dict[key]:
            raise ValueError(f"{key} cannot include a verbose key in input file {filename}")

    # Validate component types (component_type presence already guaranteed by discovery)
    for key in component_names:
        if h_dict[key]["component_type"] not in valid_component_types:
            raise ValueError(
                f'"{key}" has an unrecognized component_type '
                f'"{h_dict[key]["component_type"]}" in input file {filename}. '
                f"Available types: {sorted(valid_component_types)}"
                "(Did you forget to add a new component_type to the COMPONENT_REGISTRY?)"
            )

    # Validate external_data structure if present
    if "external_data" in h_dict:
        if not isinstance(h_dict["external_data"], dict):
            raise ValueError(f"external_data must be a dictionary in input file {filename}")

        # If external_data_filename is not specified, treat external_data as blank (remove it)
        if "external_data_filename" not in h_dict["external_data"]:
            h_dict.pop("external_data")
        else:
            # Validate and set default for log_channels
            # (only if external_data_filename is present)
            if "log_channels" in h_dict["external_data"]:
                log_channels = h_dict["external_data"]["log_channels"]
                # Allow None (from backward compatibility conversion) or list
                if log_channels is not None and not isinstance(log_channels, list):
                    raise ValueError(
                        f"external_data log_channels must be a list or None "
                        f"in input file {filename}"
                    )
                # None means log all, empty list means log nothing,
                # non-empty list means log only those
            else:
                # If not specified, default to None (log all channels)
                h_dict["external_data"]["log_channels"] = None

    return h_dict


def setup_logging(
    logger_name="hercules",
    log_filename="log_hercules.log",
    console_output=True,
    console_prefix=None,
    log_level=logging.INFO,
    logging_dir=Path("outputs"),
):
    """Set up logging to file and console with flexible configuration.

    This function provides a unified interface for setting up logging across all
    Hercules components. It supports both simple filenames (with automatic 'outputs'
    directory creation) and full file paths. Console output is optional and can be
    customized with a prefix.

    Args:
        logger_name (str, optional): Name for the logger instance. Defaults to "hercules".
        log_filename (str, optional): Log file name or full path. Defaults to "log_hercules.log".
        console_output (bool, optional): Enable console output. Defaults to True.
        console_prefix (str, optional): Prefix for console messages. If None, uses
            logger_name in uppercase. Defaults to None.
        log_level (int, optional): Logging level (e.g., logging.INFO, logging.DEBUG).
            Defaults to logging.INFO.
        logging_dir (str | Path): Folder to save log file to

    Returns:
        logging.Logger: Configured logger instance.


    """

    if Path(log_filename).suffix != ".log":
        log_filename += ".log"

    # Determine the log file path
    if os.sep not in log_filename and "/" not in log_filename:
        # Simple filename - use outputs directory
        os.makedirs(logging_dir, exist_ok=True)
        log_file_path = os.path.join(logging_dir, log_filename)
    else:
        # Partial path, use as subdirectories within logging_dir
        log_file_parts = log_filename.split("/")
        log_fpath_parts = [logging_dir] + log_file_parts
        log_file_path = Path(*log_fpath_parts)
        log_dir = Path(log_file_path).parent.absolute()
        log_dir.mkdir(parents=True, exist_ok=True)

    # Get the logger
    logger = logging.getLogger(logger_name)

    # Clear any existing handlers to avoid duplicates
    for handler in logger.handlers[:]:
        logger.removeHandler(handler)

    if isinstance(log_level, str):
        log_level_int = logging.getLevelName(log_level.upper())
        logger.setLevel(log_level_int)
    else:
        logger.setLevel(log_level)

    # Add file handler
    file_handler = logging.FileHandler(log_file_path, mode="w")
    file_handler.setFormatter(logging.Formatter("%(asctime)s - %(levelname)s - %(message)s"))
    logger.addHandler(file_handler)

    # Add console handler if requested
    if console_output:
        console_handler = logging.StreamHandler()
        # Use provided prefix or default to logger name in uppercase
        prefix = console_prefix if console_prefix is not None else logger_name.upper()
        console_handler.setFormatter(
            logging.Formatter(f"[{prefix}] %(asctime)s - %(levelname)s - %(message)s")
        )
        logger.addHandler(console_handler)

    return logger


def close_logging(logger):
    """Close all handlers for logger to prevent resource warnings.

    Args:
        logger (logging.Logger): Logger instance to close.
    """
    if logger:
        for handler in logger.handlers[:]:
            handler.close()
            logger.removeHandler(handler)


_VALID_INTERPOLATION_METHODS = {
    "averaged_to_instantaneous",
    "instantaneous_to_instantaneous",
}


def interpolate_df(df, new_time, interpolation_method):
    """Interpolate DataFrame values to match new time axis.

    The ``interpolation_method`` parameter controls how numeric columns are
    resampled onto ``new_time``:

    - ``"averaged_to_instantaneous"``: Input values are period averages whose
      timestamps mark the **start** of each period.  Each value is assigned to
      the midpoint of its interval and then linearly interpolated.  Use for
      wind speed, solar irradiance, and similar time-averaged signals.
    - ``"instantaneous_to_instantaneous"``: Input values already represent
      instantaneous measurements.  Standard linear interpolation is performed
      directly on the original timestamps with no midpoint shift.

    Datetime columns (e.g. ``time_utc``) are always linearly interpolated on
    the raw timestamps regardless of the chosen method, because they map
    simulation time to wall-clock time directly.

    Note:
        A dedicated zero-order-hold (ZOH) mode is intentionally not provided.
        If you need step/piecewise-constant behaviour (e.g. LMP prices that
        should be held constant across each reporting interval), pre-process
        the input DataFrame to include an extra row at the end of each
        interval carrying the same value, and then call this function with
        ``"instantaneous_to_instantaneous"``.  Linear interpolation between
        each pair of identical endpoints reproduces the ZOH shape.  See
        ``hercules.grid.grid_utilities.generate_locational_marginal_price_dataframe_from_gridstatus``
        for an example of this endpoint-insertion pattern.

    Args:
        df (pd.DataFrame): DataFrame with 'time' column and data columns.
        new_time (array-like): New time points for interpolation.
        interpolation_method (str): One of ``"averaged_to_instantaneous"`` or
            ``"instantaneous_to_instantaneous"``.

    Returns:
        pd.DataFrame: DataFrame with new time axis and interpolated data columns.

    """
    if interpolation_method not in _VALID_INTERPOLATION_METHODS:
        raise ValueError(
            f"Unknown interpolation_method '{interpolation_method}'. "
            f"Must be one of {sorted(_VALID_INTERPOLATION_METHODS)}."
        )

    new_time = np.asarray(new_time)

    # Separate datetime and non-datetime columns for different processing
    datetime_cols = []
    numeric_cols = []

    for col in df.columns:
        if col != "time":
            if pd.api.types.is_datetime64_any_dtype(df[col]):
                datetime_cols.append(col)
            else:
                numeric_cols.append(col)

    # Sort by "time" once up front so that np.interp (which requires
    # strictly-increasing x-coordinates) sees monotonic input for every
    # column.  Applying the sort in one place keeps numeric and datetime
    # columns consistently ordered.
    df_pl = pl.from_pandas(df).sort("time")
    result_pl = pl.DataFrame({"time": new_time})

    time_values = df_pl["time"].to_numpy()

    if interpolation_method == "averaged_to_instantaneous":
        x_coords = _compute_interval_midpoints(time_values)
    else:
        x_coords = time_values

    for col in numeric_cols:
        col_values = df_pl[col].to_numpy()
        interpolated_values = np.interp(new_time, x_coords, col_values).astype(hercules_float_type)
        result_pl = result_pl.with_columns(pl.lit(interpolated_values).alias(col))

    # Process datetime columns (use the same sorted frame as numeric cols)
    for col in datetime_cols:
        datetime_values = df_pl[col].to_pandas().astype("int64").values / 10**9

        # Interpolate timestamps (datetime precision doesn't need float32 constraint)
        interpolated_timestamps = np.interp(new_time, time_values, datetime_values)

        # Convert back to datetime and add to result
        interpolated_datetimes = pd.to_datetime(interpolated_timestamps, unit="s", utc=True)
        result_pl = result_pl.with_columns(pl.Series(col, interpolated_datetimes))

    # Convert back to pandas DataFrame
    return result_pl.to_pandas()


def _compute_interval_midpoints(time_values):
    """Compute the midpoints of consecutive time intervals.

    For start-of-period timestamps, each value is best represented at the
    center of its interval.  The last interval width is assumed equal to the
    preceding one.

    Args:
        time_values (np.ndarray): Sorted array of start-of-period timestamps.

    Returns:
        np.ndarray: Array of interval midpoints, same length as *time_values*.
    """
    # Allow the edge case of a single time value by returning the time value itself
    if len(time_values) < 2:
        return time_values
    # Compute midpoints
    midpoints = np.empty_like(time_values, dtype=hercules_time_type)
    midpoints[:-1] = (time_values[:-1] + time_values[1:]) / 2.0
    midpoints[-1] = (
        time_values[-1] + (time_values[-1] - time_values[-2]) / 2.0
    )  # Last interval is equal to the previous one
    return midpoints


def find_time_utc_value(df, time_value, time_column="time", time_utc_column="time_utc"):
    """Return UTC timestamp at a given time value via linear interpolation or extrapolation.

    This function maps a numeric simulation time to a UTC timestamp by linearly
    interpolating between rows in ``df``. If ``time_value`` lies outside the
    range of ``time_column``, linear extrapolation is performed.

    Args:
        df (pd.DataFrame): Input DataFrame containing time and UTC columns.
        time_value (float): Time at which to compute the UTC value.
        time_column (str, optional): Name of the numeric time column. Defaults to "time".
        time_utc_column (str, optional): Name of the UTC datetime column. Defaults to "time_utc".

    Returns:
        pd.Timestamp: UTC-aware timestamp corresponding to ``time_value``.
    """
    if time_column not in df.columns or time_utc_column not in df.columns:
        raise ValueError(f"DataFrame must contain '{time_column}' and '{time_utc_column}' columns")

    # Drop rows with missing values in either column, then sort by time
    df_valid = (
        df[[time_column, time_utc_column]]
        .dropna(subset=[time_column, time_utc_column])
        .sort_values(time_column)
    )

    if len(df_valid) < 2:
        raise ValueError("At least two valid rows are required for interpolation/extrapolation")

    # Extract arrays for interpolation. Convert datetimes to seconds since epoch (UTC)
    time_values = df_valid[time_column].to_numpy()
    utc_ns = df_valid[time_utc_column].astype("int64").to_numpy()  # nanoseconds since epoch
    utc_seconds = utc_ns.astype(np.float64) / 1e9

    # Linear interpolation/extrapolation
    f = interp1d(
        time_values,
        utc_seconds,
        kind="linear",
        bounds_error=False,
        fill_value="extrapolate",
        assume_sorted=True,
    )
    sec = float(f(time_value))
    return pd.to_datetime(sec, unit="s", utc=True)


def load_h_dict_from_text(filename):
    """Load h_dict from text file created by _save_h_dict_as_text.

    Reads Python dictionary representation from text file and converts back to dict.

    Args:
        filename (str): Path to text file containing h_dict representation.

    Returns:
        dict: Reconstructed h_dict dictionary.

    Raises:
        FileNotFoundError: If file does not exist.
        ValueError: If file content cannot be parsed as valid Python dictionary.
    """

    try:
        with open(filename, "r") as f:
            content = f.read().strip()

        # Create a safe namespace with only numpy functions we expect
        safe_namespace = {
            "np": np,
            "array": np.array,
            "float64": np.float64,
            "float32": np.float32,
            "int64": np.int64,
            "True": True,
            "False": False,
            "None": None,
            "inf": np.inf,  # Added line
            "range": range,
        }

        # Use eval with the safe namespace to handle numpy objects
        # This is safe because we control the namespace
        h_dict = eval(content, {"__builtins__": {}}, safe_namespace)

        # Validate that we got a dictionary
        if not isinstance(h_dict, dict):
            raise ValueError(f"File content does not represent a valid dictionary: {filename}")

        return h_dict

    except FileNotFoundError:
        raise FileNotFoundError(f"Could not find file: {filename}")
    except (ValueError, SyntaxError, NameError) as e:
        raise ValueError(f"Could not parse dictionary from file {filename}: {str(e)}")


def read_hercules_hdf5(filename):
    """Read Hercules HDF5 output file.

    Converts HDF5 file to pandas DataFrame with original output format structure.

    Args:
        filename (str): Path to Hercules HDF5 output file.

    Returns:
        pd.DataFrame: Simulation data with original output format columns.
    """
    with h5py.File(filename, "r") as f:
        # Read time data
        data = {
            "time": f["data/time"][:],
            "step": f["data/step"][:],
        }

        # Reconstruct time_utc using starttime_utc (required)
        if "starttime_utc" not in f["metadata"].attrs:
            raise ValueError(f"starttime_utc not found in metadata attributes in file {filename}")
        starttime_utc = pd.to_datetime(f["metadata"].attrs["starttime_utc"], unit="s", utc=True)
        time = pd.to_timedelta(data["time"], unit="s")
        data["time_utc"] = starttime_utc + time

        # Read plant data
        if "plant_power_export" not in f["data"]:
            raise ValueError(
                f"{filename} was written by Hercules before v3 (no plant_power_export dataset); "
                "rerun the simulation with the current version."
            )
        data["plant.power_export"] = f["data/plant_power_export"][:]
        data["plant.locally_generated_power"] = f["data/plant_locally_generated_power"][:]

        # Read component data
        components_group = f["data/components"]
        for dataset_name in components_group.keys():
            data[dataset_name] = components_group[dataset_name][:]

        # Read external signals
        if "external_signals" in f["data"]:
            for dataset_name in f["data/external_signals"].keys():
                data[dataset_name] = f["data/external_signals"][dataset_name][:]

    return pd.DataFrame(data)


def get_hercules_metadata(filename):
    """Read Hercules HDF5 output file metadata.

    Args:
        filename (str): Path to Hercules HDF5 output file.

    Returns:
        dict: Simulation metadata including h_dict and simulation info.
    """
    with h5py.File(filename, "r") as f:
        metadata = {}

        # Read h_dict from JSON string
        if "h_dict" in f["metadata"].attrs:
            import json

            metadata["h_dict"] = json.loads(f["metadata"].attrs["h_dict"])

        # Read simulation info
        for key, value in f["metadata"].attrs.items():
            if key != "h_dict":
                metadata[key] = value

    return metadata
