"""Tests for hercules.analysis.regions (region YAML loading and MISO rules)."""

import datetime

import numpy as np
import pandas as pd
import pytest
import yaml
from hercules.analysis.regions import load_region, miso, miso_data
from openpyxl import Workbook

from tests.test_inputs.analysis_output import build_hercules_output

H_DICT = {
    "plant": {"interconnect_limit_export": 100.0, "interconnect_limit_import": 0.0},
    "solar": {"component_type": "SolarPySAMPVWatts", "capacity_rated": 150.0},
    "battery": {"component_type": "BatteryReservoir", "power_discharge_max": 50.0},
}


def _miso_region(tmp_path):
    """Return MISO region data reading small time series written to tmp_path.

    RA hours cover 2023-06-19 (UTC), with 20:00 an RA hour in the south subregion only.
    Peak zone LRZ8_9_10 has a daily peak at 2023-09-01 21:00 UTC.
    """
    hours = pd.date_range("2023-06-19T00:00Z", periods=24, freq="h")
    RA_hours = pd.DataFrame({"time_utc": hours, "RA_central_north": 0.0, "AAOC_south": 0.0})
    RA_hours["RA_south"] = (hours == pd.Timestamp("2023-06-19T20:00Z")).astype(float)
    RA_hours["AAOC_central_north"] = 0.0
    RA_hours.to_feather(tmp_path / "RA_hours.ftr")
    peaks = pd.DataFrame({"time_utc": [pd.Timestamp("2023-09-01T21:00Z")], "zone": "LRZ8_9_10"})
    peaks.to_feather(tmp_path / "daily_peak_hours.ftr")

    region = load_region("miso")
    region["data_files"] = {
        "RA_hours": str(tmp_path / "RA_hours.ftr"),
        "daily_peak_hours": str(tmp_path / "daily_peak_hours.ftr"),
    }
    return region


def test_load_region_by_name_and_path(tmp_path):
    # The built-in MISO file loads by name; an edited copy loads by path.
    region = load_region("miso")
    assert region["zones"][8]["subregion"] == "south"
    assert region["capacity_price_USD_per_MW_day"][2026][8]["summer"] == 384.10
    assert set(region["raw_data_urls"]) == {"RA_hours", "daily_peak_hours"}

    region["capacity_price_USD_per_MW_day"][2026][8]["summer"] = 1.0
    region["data_files"] = {}
    path = tmp_path / "my_miso.yaml"
    path.write_text(yaml.safe_dump(region))
    assert load_region(str(path))["capacity_price_USD_per_MW_day"][2026][8]["summer"] == 1.0

    with pytest.raises(FileNotFoundError):
        load_region("not_a_region")


def test_miso_is_peak_column(tmp_path):
    # Zone 8 (peak zone LRZ8_9_10) has a daily peak at 2023-09-01 21:00 UTC, which starts a
    # 4 h block; hourly rows from 20:00 are flagged 21:00 through 00:00.
    start = pd.Timestamp("2023-09-01T20:00Z").timestamp()
    ho = build_hercules_output(
        tmp_path, {"solar.power": [0.0] * 6}, H_DICT, dt=3600.0, starttime_utc=start
    )
    miso.add_is_peak_column(ho, zone=8, region=_miso_region(tmp_path))
    np.testing.assert_array_equal(ho.df["analysis.is_peak"], [0, 1, 1, 1, 1, 0])


def test_miso_is_peak_column_outside_data_raises(tmp_path):
    # A simulation with no peak-load data must fail rather than report all non-peak.
    start = pd.Timestamp("2100-01-01T00:00Z").timestamp()
    ho = build_hercules_output(
        tmp_path, {"solar.power": [0.0] * 2}, H_DICT, dt=3600.0, starttime_utc=start
    )
    with pytest.raises(ValueError, match="No peak-load data"):
        miso.add_is_peak_column(ho, zone=8, region=_miso_region(tmp_path))


def test_miso_RA_hour_columns(tmp_path):
    # 2023-06-19 20:00 UTC is a summer RA hour in the south subregion only.
    start = pd.Timestamp("2023-06-19T20:00Z").timestamp()
    ho = build_hercules_output(tmp_path, {"solar.power": [0.0]}, H_DICT, starttime_utc=start)
    region = _miso_region(tmp_path)
    miso.add_RA_hour_columns(ho, zone=8, region=region)
    assert ho.df["analysis.RA_hour"][0] == 1
    assert ho.df["analysis.season"][0] == "summer"
    miso.add_RA_hour_columns(ho, zone=1, region=region)
    assert ho.df["analysis.RA_hour"][0] == 0


def test_miso_shared_POI_accreditation(tmp_path):
    # One summer RA hour: 80 kW of solar behind a 100 kW POI with a 50 kW battery served
    # first, so solar keeps min(80, 100 - 50) / min(80, 100) = 0.625 of its summer value.
    # The battery and the other seasons keep the class-level value.
    start = pd.Timestamp("2023-06-19T20:00Z").timestamp()
    columns = {"solar.power_hypothetical": [80.0], "controller.battery.offer_RT": [20.0]}
    ho = build_hercules_output(tmp_path, columns, H_DICT, starttime_utc=start)
    region = _miso_region(tmp_path)
    fractions = region["accreditation_fraction"]

    solar = miso.compute_capacity_accredited_seasonal_MW(ho, 8, "solar", region)
    assert solar["summer"] == pytest.approx(fractions["solar"]["summer"] * 0.1 * 0.625)
    assert solar["winter"] == pytest.approx(fractions["solar"]["winter"] * 0.1)
    battery = miso.compute_capacity_accredited_seasonal_MW(ho, 8, "battery", region)
    assert battery["summer"] == pytest.approx(fractions["battery"]["summer"] * 0.05)

    # With the battery's logged availability (20 kW) the 80 kW of solar fits under the POI.
    solar = miso.compute_capacity_accredited_seasonal_MW(
        ho, 8, "solar", region, {"battery": "controller.battery.offer_RT"}
    )
    assert solar["summer"] == pytest.approx(fractions["solar"]["summer"] * 0.1)

    # Zone 1 has no RA hour here; stale zone 1 columns must not be reused for zone 8.
    miso.add_RA_hour_columns(ho, zone=1, region=region)
    solar = miso.compute_capacity_accredited_seasonal_MW(ho, 8, "solar", region)
    assert solar["summer"] == pytest.approx(fractions["solar"]["summer"] * 0.1 * 0.625)


def test_miso_shared_POI_multiple_storage(tmp_path):
    # Two batteries offering 25 kW each leave 50 kW of the 100 kW POI: solar keeps
    # min(80, 50) / 80. The two 100 kW batteries share the POI, each keeping 100 / 200.
    start = pd.Timestamp("2023-06-19T20:00Z").timestamp()
    battery = {"component_type": "BatteryReservoir", "power_discharge_max": 100.0}
    h_dict = {
        "plant": {"interconnect_limit_export": 100.0, "interconnect_limit_import": 0.0},
        "solar": H_DICT["solar"],
        "battery_1": battery,
        "battery_2": battery,
    }
    columns = {"solar.power_hypothetical": [80.0], "controller.offer": [25.0]}
    ho = build_hercules_output(tmp_path, columns, h_dict, starttime_utc=start)
    region = _miso_region(tmp_path)
    fractions = region["accreditation_fraction"]

    available = {"battery_1": "controller.offer", "battery_2": "controller.offer"}
    solar = miso.compute_capacity_accredited_seasonal_MW(ho, 8, "solar", region, available)
    assert solar["summer"] == pytest.approx(fractions["solar"]["summer"] * 0.1 * 0.625)
    battery = miso.compute_capacity_accredited_seasonal_MW(ho, 8, "battery_1", region)
    assert battery["summer"] == pytest.approx(fractions["battery"]["summer"] * 0.1 * 0.5)


def test_miso_oversized_storage_capped_at_POI_once(tmp_path):
    # A 200 kW battery behind a 100 kW POI is accredited on 100 kW, not 50 kW.
    h_dict = {
        "plant": {"interconnect_limit_export": 100.0, "interconnect_limit_import": 0.0},
        "battery": {"component_type": "BatteryReservoir", "power_discharge_max": 200.0},
    }
    ho = build_hercules_output(tmp_path, {"battery.power": [0.0]}, h_dict)
    fractions = load_region("miso")["accreditation_fraction"]
    battery = miso.compute_capacity_accredited_seasonal_MW(ho, 8, "battery")
    assert battery["summer"] == pytest.approx(fractions["battery"]["summer"] * 0.1)


def test_miso_shared_POI_outside_RA_coverage_raises(tmp_path):
    # Without RA-hour data the shared-POI rule cannot be applied.
    start = pd.Timestamp("2100-06-19T20:00Z").timestamp()
    columns = {"solar.power_hypothetical": [80.0]}
    ho = build_hercules_output(tmp_path, columns, H_DICT, starttime_utc=start)
    with pytest.raises(ValueError, match="RA-hour data"):
        miso.compute_capacity_accredited_seasonal_MW(ho, 8, "solar", _miso_region(tmp_path))


def test_miso_shared_POI_no_RA_hours_keeps_class_value(tmp_path):
    # A covered hour that is not an RA hour keeps the class-level value without needing
    # solar.power_hypothetical.
    start = pd.Timestamp("2023-06-19T10:00Z").timestamp()
    ho = build_hercules_output(tmp_path, {"solar.power": [0.0]}, H_DICT, starttime_utc=start)
    region = _miso_region(tmp_path)
    solar = miso.compute_capacity_accredited_seasonal_MW(ho, 8, "solar", region)
    fractions = region["accreditation_fraction"]["solar"]
    assert solar["summer"] == pytest.approx(fractions["summer"] * 0.1)


def test_miso_data_readers(tmp_path):
    # Small files laid out like MISO's: 2023-06-19 15:00 EST (20:00 UTC) is a south RA hour
    # in a file without AAOC columns; zone LRZ8_9_10 peaks at hour ending 17 EST
    # (start 21:00 UTC) on 2023-09-01, after a preamble and with a repeated header row.
    region = load_region("miso")
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "DATA"
    sheet.append([None, None, "Seasonal RA Hour", "Seasonal RA Hour"])
    sheet.append(
        ["timeest", "season", "RA Hour Identifier (Central + North)", "RA Hour Identifier (South)"]
    )
    sheet.append([datetime.datetime(2023, 6, 19, 15), "summer", 0, 1])
    sheet.append([datetime.datetime(2023, 6, 19, 16), "summer", 0, 0])
    workbook.save(tmp_path / "RA.xlsx")

    RA_hours = miso_data._read_RA_hours([tmp_path / "RA.xlsx"], region)
    assert RA_hours["time_utc"][0] == pd.Timestamp("2023-06-19T20:00Z")
    assert RA_hours["RA_south"].tolist() == [1.0, 0.0]
    assert RA_hours["AAOC_south"].isna().all()

    header = ["MarketDay", "HourEnding", "LoadResource Zone", "MTLF (MWh)"]
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(["Historical Daily Forecast and Actual Load"])
    sheet.append(header)
    sheet.append([datetime.datetime(2023, 9, 1), 16, "LRZ8_9_10", 100.0])
    sheet.append(header)
    sheet.append([datetime.datetime(2023, 9, 1), 17, "LRZ8_9_10", 120.0])
    sheet.append([datetime.datetime(2023, 9, 1), 18, "LRZ8_9_10", 110.0])
    workbook.save(tmp_path / "dfal.xlsx")

    peaks = miso_data._read_daily_peak_hours([tmp_path / "dfal.xlsx"], region)
    assert peaks["time_utc"].tolist() == [pd.Timestamp("2023-09-01T21:00Z")]
    assert peaks["zone"].tolist() == ["LRZ8_9_10"]
