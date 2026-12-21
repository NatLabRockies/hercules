import logging
import os
import tempfile
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from hercules.utilities import (
    find_time_utc_value,
    interpolate_df,
    load_h_dict_from_text,
    load_hercules_input,
    local_time_to_utc,
    make_unique_name,
    setup_logging,
)


def test_upsampling():
    """
    Test upsampling with interpolate_df function.

    Creates a simple DataFrame with linear values and tests interpolation
    by upsampling (adding more points between existing ones).
    """
    # Create a simple dataframe with time points 0, 2, 4, 6, 8, 10
    # and linear values for 'value' column
    df = pd.DataFrame(
        {
            "time": [0, 2, 4, 6, 8, 10],
            "value": [0, 2, 4, 6, 8, 10],  # Linear function y = x
        }
    )

    # Midpoints will be 1, 3, 5, 7, 9, 11

    # Create new_time with more points (upsampling)
    new_time = np.linspace(0, 10, 11)  # [0, 1, 2, 3, ..., 10]

    # Interpolate
    result = interpolate_df(df, new_time, interpolation_method="averaged_to_instantaneous")

    # Assert time is correct
    assert np.allclose(result["time"], new_time)

    # Assert values are correct
    # Time 0 is before first midpoint, so value should clamp to 0
    # Time 1 is at first midpoint, so value should be 0
    # Time 2 is between first and second midpoint, so value should be 1
    # Time 3 is at second midpoint, so value should be 2
    # ...
    # Time 10 is in between last and second last midpoint, so value should be 9
    expected_values = [0, 0, 1, 2, 3, 4, 5, 6, 7, 8, 9]
    assert np.allclose(result["value"], expected_values), (
        "Interpolated values should match midpoint-corrected "
        "averaged_to_instantaneous output with edge clamping"
    )


def test_downsampling():
    """
    Test downsampling with interpolate_df function.

    Creates a simple DataFrame with a non-linear (quadratic) function
    and tests interpolation by downsampling (using fewer points).
    """

    time_points = np.linspace(0, 10, 11)
    value_points = time_points * 1.7
    df = pd.DataFrame({"time": time_points, "value": value_points})

    # Query at interval midpoints (0.5, 5.5, 9.5) and end points (0, 10)
    new_time = np.array([0.0, 5.0, 5.5, 10.0, 10.5])

    result = interpolate_df(df, new_time, interpolation_method="averaged_to_instantaneous")

    # At the midpoints we should recover the original period values
    expected_values = [
        value_points[0],
        (value_points[4] + value_points[5]) / 2,
        value_points[5],
        (value_points[-2] + value_points[-1]) / 2,
        value_points[-1],
    ]
    assert np.allclose(result["value"], expected_values)


def test_datetime_interpolation():
    """
    Test interpolation of datetime columns with interpolate_df function.

    Creates a DataFrame with a 'time_utc' column containing datetime values
    and tests that datetime interpolation works correctly.
    """
    # Create a simple dataframe with time points and corresponding datetime values
    df = pd.DataFrame(
        {
            "time": [0, 5, 10],
            "value": [10, 20, 30],  # Linear function
            "time_utc": [
                "2023-01-01 00:00:00",
                "2023-01-01 05:00:00",  # 5 hours later
                "2023-01-01 10:00:00",  # 10 hours later
            ],
        }
    )

    # Set time_utc to utc
    df["time_utc"] = pd.to_datetime(df["time_utc"], utc=True)

    # Create new_time points for interpolation
    new_time = np.array([0, 2.5, 5, 7.5, 10])

    # Interpolate
    result = interpolate_df(df, new_time, interpolation_method="averaged_to_instantaneous")

    # Assert time is correct
    assert np.allclose(result["time"], new_time)

    # Assert datetime values are interpolated correctly
    expected_datetimes = pd.to_datetime(
        [
            "2023-01-01 00:00:00",
            "2023-01-01 02:30:00",  # Interpolated value
            "2023-01-01 05:00:00",
            "2023-01-01 07:30:00",  # Interpolated value
            "2023-01-01 10:00:00",
        ],
        utc=True,
    )

    # Assert time interpolated correctly
    assert np.all(result["time_utc"] == expected_datetimes)


def test_load_hercules_input_valid_file():
    """Test loading the existing test input file.

    Verifies that the function can successfully load and validate
    the existing hercules_input_test.yaml file.
    """
    test_file = "tests/test_inputs/hercules_input_test.yaml"
    result = load_hercules_input(test_file)

    # Check required keys are present
    assert "dt" in result
    assert "starttime_utc" in result
    assert "endtime_utc" in result
    assert "plant" in result

    # Check plant structure
    assert isinstance(result["plant"], dict)
    assert "interconnect_limit_export" in result["plant"]
    assert isinstance(result["plant"]["interconnect_limit_export"], float)
    assert result["plant"]["interconnect_limit_import"] == 0.0

    # Check component configurations
    assert "wind_farm" in result
    assert "solar_farm" in result
    assert result["wind_farm"]["component_type"] == "WindFarm"
    assert result["solar_farm"]["component_type"] == "SolarPySAMPVWatts"

    # Check verbose defaults to False
    assert result["verbose"] is False


def test_load_hercules_input_missing_required_key():
    """Test that missing required key raises ValueError.

    Creates a minimal invalid config missing dt and verifies
    the function raises appropriate error.
    """
    invalid_config = {
        "starttime": 0.0,
        "endtime": 30.0,
        "plant": {"interconnect_limit_export": 30000.0, "interconnect_limit_import": 0.0},
    }

    with tempfile.NamedTemporaryFile(mode="w", suffix=".yaml", delete=False) as f:
        import yaml

        yaml.dump(invalid_config, f)
        temp_file = f.name

    try:
        with pytest.raises(ValueError, match="Required key dt not found"):
            load_hercules_input(temp_file)
    finally:
        os.unlink(temp_file)


def test_load_hercules_input_invalid_plant_structure():
    """Test that invalid plant structure raises ValueError.

    Creates a config with plant as string instead of dict
    and verifies the function raises appropriate error.
    """
    invalid_config = {
        "dt": 1.0,
        "starttime_utc": "2018-05-10 12:31:00",
        "endtime_utc": "2018-05-10 12:31:30",
        "plant": "not_a_dict",
    }

    with tempfile.NamedTemporaryFile(mode="w", suffix=".yaml", delete=False) as f:
        import yaml

        yaml.dump(invalid_config, f)
        temp_file = f.name

    try:
        with pytest.raises(ValueError, match="Plant must be a dictionary"):
            load_hercules_input(temp_file)
    finally:
        os.unlink(temp_file)


def test_load_hercules_input_invalid_component_type():
    """Test that invalid component_type raises ValueError.

    Creates a config with invalid component_type and verifies
    the function raises appropriate error.
    """
    invalid_config = {
        "dt": 1.0,
        "starttime_utc": "2018-05-10 12:31:00",
        "endtime_utc": "2018-05-10 12:31:30",
        "plant": {"interconnect_limit_export": 30000.0, "interconnect_limit_import": 0.0},
        "wind_farm": {"component_type": "InvalidType"},
    }

    with tempfile.NamedTemporaryFile(mode="w", suffix=".yaml", delete=False) as f:
        import yaml

        yaml.dump(invalid_config, f)
        temp_file = f.name

    try:
        with pytest.raises(ValueError, match="wind_farm.*unrecognized component_type"):
            load_hercules_input(temp_file)
    finally:
        os.unlink(temp_file)


def test_load_hercules_input_verbose_default():
    """Test that verbose defaults to False when not specified.

    Creates a minimal config without verbose and verifies
    it defaults to False.
    """
    config_without_verbose = {
        "dt": 1.0,
        "starttime_utc": "2018-05-10 12:31:00",
        "endtime_utc": "2018-05-10 12:31:30",
        "plant": {"interconnect_limit_export": 30000.0, "interconnect_limit_import": 0.0},
    }

    with tempfile.NamedTemporaryFile(mode="w", suffix=".yaml", delete=False) as f:
        import yaml

        yaml.dump(config_without_verbose, f)
        temp_file = f.name

    try:
        result = load_hercules_input(temp_file)
        assert result["verbose"] is False
    finally:
        os.unlink(temp_file)


def test_load_hercules_input_external_data_without_file():
    """Test that external_data without external_data_filename is silently ignored.

    Verifies that if external_data is specified but external_data_filename is missing,
    the external_data key is removed (treated as blank).
    """
    import tempfile

    import yaml

    config = {
        "dt": 1.0,
        "starttime_utc": "2020-01-01T00:00:00Z",
        "endtime_utc": "2020-01-01T00:15:50Z",
        "plant": {"interconnect_limit_export": 30000.0, "interconnect_limit_import": 0.0},
        "external_data": {
            "log_channels": ["channel1", "channel2"],
            # Note: external_data_filename is missing
        },
    }

    with tempfile.NamedTemporaryFile(mode="w", suffix=".yaml", delete=False) as f:
        yaml.dump(config, f)
        temp_file = f.name

    try:
        result = load_hercules_input(temp_file)

        # Verify that external_data was removed (treated as blank)
        assert "external_data" not in result
    finally:
        os.unlink(temp_file)


def test_load_h_dict_from_text_valid_file():
    """Test loading h_dict from a text file created by _save_h_dict_as_text.

    Creates a sample h_dict, saves it to a text file using the same format
    as _save_h_dict_as_text, then loads it back and verifies the content
    matches the original.
    """
    # Create a sample h_dict similar to what would be used in Hercules
    sample_h_dict = {
        "dt": 1.0,
        "starttime": 0.0,
        "endtime": 3600.0,
        "plant": {
            "interconnect_limit_export": 30000.0,
            "interconnect_limit_import": 0.0,
            "location": "test_site",
        },
        "wind_farm": {"component_type": "WindFarm", "capacity_rated": 100.0},
        "solar_farm": {"component_type": "SolarPySAMPVWatts", "capacity_rated": 50.0},
        "verbose": False,
        "time": 1800.0,
        "step": 1800,
        "external_signals": {"wind_speed": 8.5, "solar_irradiance": 750.0},
    }

    # Create a temporary file and write the h_dict in the same format as _save_h_dict_as_text
    with tempfile.NamedTemporaryFile(mode="w", suffix=".txt", delete=False) as f:
        f.write(str(sample_h_dict))
        temp_file = f.name

    try:
        # Load the h_dict back from the file
        result = load_h_dict_from_text(temp_file)

        # Verify all keys and values match the original
        assert result == sample_h_dict

        # Verify specific nested structures
        assert result["plant"]["interconnect_limit_export"] == 30000.0
        assert result["plant"]["location"] == "test_site"
        assert result["wind_farm"]["component_type"] == "WindFarm"
        assert result["solar_farm"]["capacity_rated"] == 50.0
        assert result["external_signals"]["wind_speed"] == 8.5

    finally:
        os.unlink(temp_file)


def test_load_h_dict_from_text_file_not_found():
    """Test that FileNotFoundError is raised when file doesn't exist."""
    with pytest.raises(FileNotFoundError, match="Could not find file"):
        load_h_dict_from_text("nonexistent_file.txt")


def test_load_h_dict_from_text_invalid_content():
    """Test that ValueError is raised when file contains invalid content.

    Creates a file with invalid Python dictionary syntax and verifies
    the function raises appropriate error.
    """
    invalid_content = "This is not a valid Python dictionary"

    with tempfile.NamedTemporaryFile(mode="w", suffix=".txt", delete=False) as f:
        f.write(invalid_content)
        temp_file = f.name

    try:
        with pytest.raises(ValueError, match="Could not parse dictionary"):
            load_h_dict_from_text(temp_file)
    finally:
        os.unlink(temp_file)


def test_load_h_dict_from_text_not_a_dict():
    """Test that ValueError is raised when file contains valid Python but not a dict.

    Creates a file with a valid Python literal that is not a dictionary
    and verifies the function raises appropriate error.
    """
    not_a_dict_content = "[1, 2, 3, 4, 5]"  # Valid Python list, not a dict

    with tempfile.NamedTemporaryFile(mode="w", suffix=".txt", delete=False) as f:
        f.write(not_a_dict_content)
        temp_file = f.name

    try:
        with pytest.raises(ValueError, match="File content does not represent a valid dictionary"):
            load_h_dict_from_text(temp_file)
    finally:
        os.unlink(temp_file)


def test_load_hercules_input_utc_validation():
    """Test UTC datetime string validation.

    Verifies that:
    - Strings with 'Z' are accepted
    - Naive strings are accepted
    - Strings with timezone offsets are rejected
    """
    # Test accepted formats: explicit UTC with Z
    valid_config_z = {
        "dt": 1.0,
        "starttime_utc": "2020-01-01T00:00:00Z",
        "endtime_utc": "2020-01-01T01:00:00Z",
        "plant": {"interconnect_limit_export": 30000.0, "interconnect_limit_import": 0.0},
    }
    result = load_hercules_input_from_dict(valid_config_z)
    assert isinstance(result["starttime_utc"], pd.Timestamp)
    assert result["starttime_utc"].tz is not None

    # Test accepted formats: naive string (treated as UTC)
    valid_config_naive = {
        "dt": 1.0,
        "starttime_utc": "2020-01-01T00:00:00",
        "endtime_utc": "2020-01-01T01:00:00",
        "plant": {"interconnect_limit_export": 30000.0, "interconnect_limit_import": 0.0},
    }
    result = load_hercules_input_from_dict(valid_config_naive)
    assert isinstance(result["starttime_utc"], pd.Timestamp)
    assert result["starttime_utc"].tz is not None

    # Test rejected formats: timezone offset (positive)
    invalid_config_positive_offset = {
        "dt": 1.0,
        "starttime_utc": "2020-01-01T00:00:00+05:00",
        "endtime_utc": "2020-01-01T01:00:00+05:00",
        "plant": {"interconnect_limit_export": 30000.0, "interconnect_limit_import": 0.0},
    }
    with pytest.raises(ValueError, match="contains a timezone offset"):
        load_hercules_input_from_dict(invalid_config_positive_offset)

    # Test rejected formats: timezone offset (negative)
    invalid_config_negative_offset = {
        "dt": 1.0,
        "starttime_utc": "2020-01-01T00:00:00-08:00",
        "endtime_utc": "2020-01-01T01:00:00-08:00",
        "plant": {"interconnect_limit_export": 30000.0, "interconnect_limit_import": 0.0},
    }
    with pytest.raises(ValueError, match="contains a timezone offset"):
        load_hercules_input_from_dict(invalid_config_negative_offset)

    # Test rejected formats: UTC offset (even +00:00 should use Z)
    invalid_config_utc_offset = {
        "dt": 1.0,
        "starttime_utc": "2020-01-01T00:00:00+00:00",
        "endtime_utc": "2020-01-01T01:00:00+00:00",
        "plant": {"interconnect_limit_export": 30000.0, "interconnect_limit_import": 0.0},
    }
    with pytest.raises(ValueError, match="contains a timezone offset"):
        load_hercules_input_from_dict(invalid_config_utc_offset)


def load_hercules_input_from_dict(h_dict):
    """Helper function to test hercules input validation from a dictionary."""
    with tempfile.NamedTemporaryFile(mode="w", suffix=".yaml", delete=False) as f:
        import yaml

        yaml.dump(h_dict, f)
        temp_file = f.name

    try:
        return load_hercules_input(temp_file)
    finally:
        os.unlink(temp_file)


def test_load_hercules_input_old_names_raise():
    """Old (pre-nomenclature) input keys and log channels raise an error naming the new key."""
    config = {
        "dt": 1.0,
        "starttime_utc": "2020-01-01T00:00:00Z",
        "endtime_utc": "2020-01-01T01:00:00Z",
        "plant": {"interconnect_limit_export": 30000.0, "interconnect_limit_import": 0.0},
        "battery": {
            "component_type": "BatteryDynamic",
            "charge_rate": 50.0,
            "log_channels": ["power", "soc"],
        },
    }
    with pytest.raises(ValueError, match="'charge_rate' -> 'power_charge_max'.*'soc' -> 'SOC'"):
        load_hercules_input_from_dict(config)


def test_load_hercules_input_efficiency_bus_to_poi_removed():
    """plant.efficiency_bus_to_poi was removed and is rejected with a clear error."""
    config = {
        "dt": 1.0,
        "starttime_utc": "2020-01-01T00:00:00Z",
        "endtime_utc": "2020-01-01T01:00:00Z",
        "plant": {
            "interconnect_limit_export": 30000.0,
            "interconnect_limit_import": 0.0,
            "efficiency_bus_to_poi": 0.97,
        },
    }
    with pytest.raises(ValueError, match="efficiency_bus_to_poi.*removed"):
        load_hercules_input_from_dict(config)


def test_load_hercules_input_interconnect_limits():
    """Old interconnect keys raise renamed-key errors; a negative import limit is rejected."""
    base = {
        "dt": 1.0,
        "starttime_utc": "2020-01-01T00:00:00Z",
        "endtime_utc": "2020-01-01T01:00:00Z",
    }
    with pytest.raises(ValueError, match="'interconnect_limit' -> 'interconnect_limit_export'"):
        load_hercules_input_from_dict({**base, "plant": {"interconnect_limit": 100.0}})

    plant = {"interconnect_limit_export": 100.0, "interconnect_limit_import": 0.0}
    battery = {"component_type": "BatteryDynamic", "allow_grid_power_consumption": True}
    with pytest.raises(ValueError, match="allow_grid_power_consumption.*interconnect_limit_import"):
        load_hercules_input_from_dict({**base, "plant": plant, "battery": battery})

    plant = {"interconnect_limit_export": 100.0, "interconnect_limit_import": -1.0}
    with pytest.raises(ValueError, match="must be non-negative"):
        load_hercules_input_from_dict({**base, "plant": plant})

    plant = {"interconnect_limit_export": 100.0, "interconnect_limit_import": float("nan")}
    with pytest.raises(ValueError, match="must be non-negative"):
        load_hercules_input_from_dict({**base, "plant": plant})


# ==================== INTERPOLATION COMPARISON TESTS ====================


# ==================== find_time_utc_value TESTS ====================


def test_find_time_utc_interpolates_midpoint():
    """Interpolates UTC between two points at the midpoint time."""
    df = pd.DataFrame(
        {
            "time": [0.0, 10.0],
            "time_utc": pd.to_datetime(
                [
                    "2023-01-01 00:00:00+00:00",
                    "2023-01-01 00:00:10+00:00",
                ],
                utc=True,
            ),
        }
    )

    mid = find_time_utc_value(df, 5.0)
    assert mid == pd.Timestamp("2023-01-01 00:00:05", tz="UTC")


def test_find_time_utc_extrapolates_before_range():
    """Extrapolates UTC for a time before the first sample."""
    df = pd.DataFrame(
        {
            "time": [0.0, 10.0],
            "time_utc": pd.to_datetime(
                [
                    "2023-01-01 00:00:00+00:00",
                    "2023-01-01 00:00:10+00:00",
                ],
                utc=True,
            ),
        }
    )

    # 1 second per unit time -> time=-5 yields -5 seconds from start
    t = find_time_utc_value(df, -5.0)
    assert t == pd.Timestamp("2022-12-31 23:59:55", tz="UTC")


def test_find_time_utc_extrapolates_after_range():
    """Extrapolates UTC for a time after the last sample."""
    df = pd.DataFrame(
        {
            "time": [0.0, 10.0],
            "time_utc": pd.to_datetime(
                [
                    "2023-01-01 00:00:00+00:00",
                    "2023-01-01 00:00:10+00:00",
                ],
                utc=True,
            ),
        }
    )

    t = find_time_utc_value(df, 15.0)
    assert t == pd.Timestamp("2023-01-01 00:00:15", tz="UTC")


def test_interpolate_df_with_large_dataset():
    """Test interpolate_df with larger datasets.

    Creates a larger DataFrame to verify the function works correctly
    with datasets using the polars backend.
    """
    # Create a larger dataset (>1000 rows to trigger polars path)
    n_points = 1500
    time_orig = np.linspace(0, 1000, n_points)

    # Create multiple columns with different patterns
    df = pd.DataFrame(
        {
            "time": time_orig,
            "wind_speed": 8 + 4 * np.sin(time_orig / 50) + np.random.normal(0, 0.5, n_points),
            "wind_direction": 180 + 45 * np.cos(time_orig / 30) + np.random.normal(0, 5, n_points),
            "temperature": 20 + 10 * np.sin(time_orig / 100) + np.random.normal(0, 1, n_points),
            "pressure": 1013 + 10 * np.cos(time_orig / 80) + np.random.normal(0, 2, n_points),
        }
    )

    # Add a datetime column
    start_time = pd.Timestamp("2023-01-01 00:00:00", tz="UTC")
    df["time_utc"] = start_time + pd.to_timedelta(df["time"], unit="h")

    # Create new time points (downsampling to 500 points)
    new_time = np.linspace(0, 1000, 500)

    # Interpolate
    result = interpolate_df(df, new_time, interpolation_method="averaged_to_instantaneous")

    # Verify result has the correct shape and columns
    assert len(result) == len(new_time)
    assert list(result.columns) == list(df.columns)
    assert np.allclose(result["time"], new_time)


def test_read_hercules_hdf5_external_signals():
    """Test reading external signals from HDF5 file.

    Creates a mock HDF5 file with external signals and verifies
    they are correctly read and added to the DataFrame.
    """
    import h5py

    with tempfile.NamedTemporaryFile(suffix=".h5", delete=False) as f:
        temp_file = f.name

    try:
        # Create mock HDF5 file with external signals
        with h5py.File(temp_file, "w") as f:
            # Create basic data structure
            f.create_group("data")
            metadata = f.create_group("metadata")

            # Add starttime_utc metadata (required)
            import pandas as pd

            starttime_utc = pd.to_datetime("2018-05-10 12:31:00", utc=True)
            metadata.attrs["starttime_utc"] = starttime_utc.timestamp()

            # Add basic time data
            f["data/time"] = np.array([0, 1, 2])
            f["data/step"] = np.array([0, 1, 2])
            f["data/clock_time"] = np.array([0.0, 1.0, 2.0])

            # Add plant data
            f["data/plant_power_export"] = np.array([100, 200, 300])
            f["data/plant_locally_generated_power"] = np.array([90, 180, 270])

            # Add components group (required)
            f.create_group("data/components")

            # Add external signals
            external_signals_group = f.create_group("data/external_signals")
            external_signals_group["external_signals.wind_speed"] = np.array([8.5, 9.0, 8.8])
            external_signals_group["external_signals.temperature"] = np.array([20.0, 21.0, 20.5])

        # Read the file
        from hercules.utilities import read_hercules_hdf5

        result = read_hercules_hdf5(temp_file)

        # Verify external signals are present
        assert "external_signals.wind_speed" in result.columns
        assert "external_signals.temperature" in result.columns

        # Verify values are correct
        np.testing.assert_array_equal(result["external_signals.wind_speed"], [8.5, 9.0, 8.8])
        np.testing.assert_array_equal(result["external_signals.temperature"], [20.0, 21.0, 20.5])

    finally:
        os.unlink(temp_file)


def test_local_time_to_utc_with_timezone():
    """Test local_time_to_utc with explicit timezone.

    Tests conversion of local time to UTC with daylight saving time handling.
    """
    # Midnight Jan 1, 2025 in Mountain Time (MST, UTC-7, no DST)
    result_jan = local_time_to_utc("2025-01-01T00:00:00", tz="America/Denver")
    assert result_jan == "2025-01-01T07:00:00Z"

    # Midnight July 1, 2025 in Mountain Time (MDT, UTC-6, DST)
    result_july = local_time_to_utc("2025-07-01T00:00:00", tz="America/Denver")
    assert result_july == "2025-07-01T06:00:00Z"

    # Test with different timezone (Eastern Time)
    # Midnight Jan 1, 2025 in Eastern Time (EST, UTC-5, no DST)
    result_eastern_jan = local_time_to_utc("2025-01-01T00:00:00", tz="America/New_York")
    assert result_eastern_jan == "2025-01-01T05:00:00Z"

    # Midnight July 1, 2025 in Eastern Time (EDT, UTC-4, DST)
    result_eastern_july = local_time_to_utc("2025-07-01T00:00:00", tz="America/New_York")
    assert result_eastern_july == "2025-07-01T04:00:00Z"


def test_local_time_to_utc_with_pandas_timestamp():
    """Test local_time_to_utc with pandas Timestamp input."""
    dt = pd.Timestamp("2025-01-01T00:00:00")
    result = local_time_to_utc(dt, tz="America/Denver")
    assert result == "2025-01-01T07:00:00Z"


def test_local_time_to_utc_with_different_formats():
    """Test local_time_to_utc with different datetime string formats."""
    # ISO format with T
    result1 = local_time_to_utc("2025-01-01T00:00:00", tz="America/Denver")
    assert result1 == "2025-01-01T07:00:00Z"

    # ISO format with space
    result2 = local_time_to_utc("2025-01-01 00:00:00", tz="America/Denver")
    assert result2 == "2025-01-01T07:00:00Z"

    # Date only (defaults to midnight)
    result3 = local_time_to_utc("2025-01-01", tz="America/Denver")
    assert result3 == "2025-01-01T07:00:00Z"


def test_local_time_to_utc_invalid_timezone():
    """Test local_time_to_utc with invalid timezone raises error."""
    with pytest.raises(ValueError, match="Invalid timezone"):
        local_time_to_utc("2025-01-01T00:00:00", tz="Invalid/Timezone")


def test_local_time_to_utc_invalid_datetime():
    """Test local_time_to_utc with invalid datetime string raises error."""
    with pytest.raises(ValueError, match="Cannot parse local_time"):
        local_time_to_utc("invalid-datetime", tz="America/Denver")


def test_local_time_to_utc_missing_timezone():
    """Test local_time_to_utc with missing timezone parameter raises error."""
    with pytest.raises(ValueError, match="Timezone parameter 'tz' is required"):
        local_time_to_utc("2025-01-01T00:00:00", tz=None)


def test_local_time_to_utc_returns_z_suffix():
    """Test that local_time_to_utc returns string with Z suffix."""
    result = local_time_to_utc("2025-01-01T00:00:00", tz="America/Denver")
    assert result.endswith("Z")
    assert "T" in result
    assert len(result) == 20  # Format: YYYY-MM-DDTHH:MM:SSZ


def test_make_unique_h5_name_preserves_other_periods():
    """Test unique HDF5 names retain periods before the .h5 extension."""
    with tempfile.TemporaryDirectory() as tmpdir:
        (Path(tmpdir) / "simulation.v2.h5").touch()

        unique_name = make_unique_name(tmpdir, "simulation.v2.h5", "file")

        assert unique_name.name == "simulation.v20"


def test_setup_logging_basic():
    """Test basic setup_logging with default parameters."""
    with tempfile.TemporaryDirectory() as tmpdir:
        # Change to temp directory for this test
        original_cwd = os.getcwd()
        try:
            os.chdir(tmpdir)

            # Call setup_logging with defaults
            logger = setup_logging()

            # Verify logger was created
            assert logger is not None
            assert logger.name == "hercules"
            assert logger.level == logging.INFO

            # Verify handlers were added
            assert len(logger.handlers) == 2  # file + console

            # Verify outputs directory was created
            assert Path("outputs").exists()
            assert Path("outputs/log_hercules.log").exists()

            # Test logging works
            logger.info("Test message")

            # Read log file
            with open("outputs/log_hercules.log") as f:
                content = f.read()
                assert "Test message" in content

        finally:
            # Clean up logger handlers
            for handler in logger.handlers[:]:
                handler.close()
                logger.removeHandler(handler)
            os.chdir(original_cwd)


def test_setup_logging_overwrites_existing_log_file():
    """Test that a new logging setup replaces existing log file contents."""
    with tempfile.TemporaryDirectory() as tmpdir:
        log_path = Path(tmpdir) / "run.log"
        log_path.write_text("old run contents\n")

        logger = setup_logging(
            logger_name="overwrite_log_test",
            log_filename=log_path.name,
            logging_dir=tmpdir,
            console_output=False,
        )
        logger.info("new run contents")

        contents = log_path.read_text()
        assert "new run contents" in contents
        assert "old run contents" not in contents

        for handler in logger.handlers[:]:
            handler.close()
            logger.removeHandler(handler)


def test_setup_logging_custom_logger_name():
    """Test setup_logging with custom logger name."""
    with tempfile.TemporaryDirectory() as tmpdir:
        original_cwd = os.getcwd()
        try:
            os.chdir(tmpdir)

            logger = setup_logging(logger_name="wind_farm", log_filename="log_wind.log")

            assert logger.name == "wind_farm"
            assert Path("outputs/log_wind.log").exists()

            # Test prefix in console handler (not file handler)
            console_handler = [
                h
                for h in logger.handlers
                if isinstance(h, logging.StreamHandler) and not isinstance(h, logging.FileHandler)
            ][0]
            formatter_str = console_handler.formatter._fmt
            assert "[WIND_FARM]" in formatter_str

        finally:
            for handler in logger.handlers[:]:
                handler.close()
                logger.removeHandler(handler)
            os.chdir(original_cwd)


def test_setup_logging_no_console_output():
    """Test setup_logging with console output disabled."""
    with tempfile.TemporaryDirectory() as tmpdir:
        original_cwd = os.getcwd()
        try:
            os.chdir(tmpdir)

            logger = setup_logging(console_output=False)

            # Should only have file handler
            assert len(logger.handlers) == 1
            assert isinstance(logger.handlers[0], logging.FileHandler)

        finally:
            for handler in logger.handlers[:]:
                handler.close()
                logger.removeHandler(handler)
            os.chdir(original_cwd)


def test_setup_logging_custom_console_prefix():
    """Test setup_logging with custom console prefix."""
    with tempfile.TemporaryDirectory() as tmpdir:
        original_cwd = os.getcwd()
        try:
            os.chdir(tmpdir)

            logger = setup_logging(logger_name="solar", console_prefix="SOLAR_PV")

            # Find console handler (not file handler)
            console_handler = [
                h
                for h in logger.handlers
                if isinstance(h, logging.StreamHandler) and not isinstance(h, logging.FileHandler)
            ][0]
            formatter_str = console_handler.formatter._fmt
            assert "[SOLAR_PV]" in formatter_str

        finally:
            for handler in logger.handlers[:]:
                handler.close()
                logger.removeHandler(handler)
            os.chdir(original_cwd)


def test_setup_logging_full_path():
    """Test setup_logging with full file path and use_outputs_dir=False."""
    with tempfile.TemporaryDirectory() as tmpdir:
        log_filename = str(Path(tmpdir) / "custom_logs" / "test.log")
        log_dir = Path(log_filename).parent
        log_fname = Path(log_filename).name
        logger = setup_logging(logger_name="battery", log_filename=log_fname, logging_dir=log_dir)

        # Verify log file was created at specified path
        assert Path(log_filename).exists()
        assert Path(log_filename).parent.name == "custom_logs"

        # Test logging
        logger.info("Battery test message")
        with open(log_filename) as f:
            content = f.read()
            assert "Battery test message" in content

        # Clean up
        for handler in logger.handlers[:]:
            handler.close()
            logger.removeHandler(handler)


def test_setup_logging_custom_log_level():
    """Test setup_logging with custom log level."""
    with tempfile.TemporaryDirectory() as tmpdir:
        original_cwd = os.getcwd()
        try:
            os.chdir(tmpdir)

            logger = setup_logging(log_level=logging.DEBUG)

            assert logger.level == logging.DEBUG

            # Test that debug messages are logged
            logger.debug("Debug message")
            with open("outputs/log_hercules.log") as f:
                content = f.read()
                assert "Debug message" in content

        finally:
            for handler in logger.handlers[:]:
                handler.close()
                logger.removeHandler(handler)
            os.chdir(original_cwd)


def test_setup_logging_clears_existing_handlers():
    """Test that setup_logging clears existing handlers to avoid duplicates."""
    with tempfile.TemporaryDirectory() as tmpdir:
        original_cwd = os.getcwd()
        try:
            os.chdir(tmpdir)

            # Create logger twice
            logger1 = setup_logging(logger_name="test_logger")
            num_handlers_first = len(logger1.handlers)

            logger2 = setup_logging(logger_name="test_logger")
            num_handlers_second = len(logger2.handlers)

            # Should have same number of handlers (old ones cleared)
            assert num_handlers_first == num_handlers_second
            assert logger1 is logger2  # Same logger instance

        finally:
            for handler in logger1.handlers[:]:
                handler.close()
                logger1.removeHandler(handler)
            os.chdir(original_cwd)


def test_setup_logging_multiple_loggers():
    """Test that multiple loggers can be created with different names."""
    with tempfile.TemporaryDirectory() as tmpdir:
        original_cwd = os.getcwd()
        try:
            os.chdir(tmpdir)

            logger1 = setup_logging(logger_name="logger1", log_filename="log1.log")
            logger2 = setup_logging(logger_name="logger2", log_filename="log2.log")

            # Verify they are different loggers
            assert logger1 is not logger2
            assert logger1.name == "logger1"
            assert logger2.name == "logger2"

            # Verify separate log files
            logger1.info("Message from logger1")
            logger2.info("Message from logger2")

            with open("outputs/log1.log") as f:
                content1 = f.read()
                assert "Message from logger1" in content1
                assert "Message from logger2" not in content1

            with open("outputs/log2.log") as f:
                content2 = f.read()
                assert "Message from logger2" in content2
                assert "Message from logger1" not in content2

        finally:
            for handler in logger1.handlers[:]:
                handler.close()
                logger1.removeHandler(handler)
            for handler in logger2.handlers[:]:
                handler.close()
                logger2.removeHandler(handler)
            os.chdir(original_cwd)
