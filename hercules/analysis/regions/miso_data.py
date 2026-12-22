"""Build the MISO RA-hour and daily peak-hour time series from MISO's public files.

The files listed under ``raw_data_urls`` in ``miso.yaml`` are downloaded to
``<data dir>/raw`` and the time series are built in ``<data dir>``, which is
``$HERCULES_DATA_DIR/miso`` (default ``~/.cache/hercules/miso``). This runs on first use by
``hercules.analysis.regions.miso`` and again whenever ``raw_data_urls`` changes. To
rebuild by hand::

    python -m hercules.analysis.regions.miso_data [region.yaml] [--force]
"""

import argparse
import datetime
import json
import os
import ssl
import urllib.parse
import urllib.request
from pathlib import Path

import pandas as pd
import truststore

from hercules.analysis.regions.region_data import load_region

OUTPUT_FILES = {"RA_hours": "miso_RA_hours.ftr", "daily_peak_hours": "miso_daily_peak_hours.ftr"}
_RA_COLUMNS = {
    "Seasonal RA Hour_RA Hour Identifier (Central + North)": "RA_central_north",
    "Seasonal RA Hour_RA Hour Identifier (South)": "RA_south",
    "Annual RA Hour (AAOC Hour)_RA Hour Identifier (Central + North)": "AAOC_central_north",
    "Annual RA Hour (AAOC Hour)_RA Hour Identifier (South)": "AAOC_south",
}
_ONE_HOUR = pd.Timedelta(hours=1)


def _data_dir() -> Path:
    """Return the MISO data directory."""
    root = os.environ.get("HERCULES_DATA_DIR")
    return (Path(root) if root else Path.home() / ".cache" / "hercules") / "miso"


def _filename(url: str) -> str:
    """Return the decoded file name at the end of a URL."""
    return Path(urllib.parse.unquote(urllib.parse.urlparse(url).path)).name


def _save(path: Path, write) -> None:
    """Call ``write`` on a temporary path, then move it to ``path``."""
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    write(tmp)
    os.replace(tmp, path)


def _market_tz(region: dict) -> datetime.timezone:
    """Return MISO market time (fixed offset, no daylight saving)."""
    return datetime.timezone(datetime.timedelta(hours=region["market_time_offset_hours"]))


def _read_RA_hours(paths: list[Path], region: dict) -> pd.DataFrame:
    """Read MISO RA-hour spreadsheets into one hourly table.

    Args:
        paths (list[Path]): RA-hour ``.xlsx`` files; a later file wins on shared hours.
        region (dict): MISO region data.

    Returns:
        pd.DataFrame: ``time_utc`` (start of hour) and 0/1 columns ``RA_central_north``,
        ``RA_south``, ``AAOC_central_north`` and ``AAOC_south``, NaN where not covered.

    Raises:
        ValueError: If a file's hours are not evenly spaced or its seasons do not follow
            from the date in market time.
    """
    month_season = {m: season for season, months in region["seasons"].items() for m in months}
    frames = []
    for path in paths:
        raw = pd.read_excel(path, sheet_name="DATA", header=[0, 1])
        raw.columns = [
            "_".join(s for s in map(str, c) if not s.startswith("Unnamed")) for c in raw.columns
        ]
        local = raw["timeest"].dt.tz_localize(_market_tz(region))
        if not (local.sort_values().diff().dropna() == _ONE_HOUR).all():
            raise ValueError(f"{path.name}: hours are not evenly spaced.")
        if not (local.dt.month.map(month_season) == raw["season"]).all():
            raise ValueError(f"{path.name}: seasons do not follow from the date.")
        frame = raw.reindex(columns=list(_RA_COLUMNS)).rename(columns=_RA_COLUMNS).astype(float)
        frame.insert(0, "time_utc", local.dt.tz_convert("UTC"))
        frames.append(frame)
    df = pd.concat(frames).drop_duplicates("time_utc", keep="last")
    return df.sort_values("time_utc").reset_index(drop=True)


def _read_daily_peak_hours(paths: list[Path], region: dict) -> pd.DataFrame:
    """Find the start of each day's peak forecast (MTLF) load hour by zone.

    Args:
        paths (list[Path]): MISO "Historical Daily Forecast and Actual Load by Local
            Resource Zone" (``dfal_HIST``) files.
        region (dict): MISO region data.

    Returns:
        pd.DataFrame: ``time_utc`` (start of the peak hour) and ``zone``, one row per zone
        and market day.
    """
    frames = []
    for path in paths:
        raw = pd.read_excel(path, header=None)
        # The header row follows a preamble; repeated header rows inside are dropped below (AI)
        header = raw.index[raw.iloc[:, 0].astype(str).str.strip() == "MarketDay"][0]
        table = raw.iloc[header + 1 :].set_axis(raw.iloc[header].tolist(), axis=1)
        df = pd.DataFrame(
            {
                "day": pd.to_datetime(table["MarketDay"], errors="coerce"),
                "hour_ending": pd.to_numeric(table["HourEnding"], errors="coerce"),
                "zone": table["LoadResource Zone"].astype(str).str.strip(),
                "MTLF": pd.to_numeric(table["MTLF (MWh)"], errors="coerce"),
            }
        )
        frames.append(df.dropna())
    data = pd.concat(frames, ignore_index=True).drop_duplicates(["day", "hour_ending", "zone"])
    peaks = data.loc[data.groupby(["zone", "day"])["MTLF"].idxmax()]
    start = peaks["day"] + pd.to_timedelta(peaks["hour_ending"] - 1, unit="h")
    time_utc = start.dt.tz_localize(_market_tz(region)).dt.tz_convert("UTC")
    out = pd.DataFrame({"time_utc": time_utc, "zone": peaks["zone"]})
    return out.sort_values(["zone", "time_utc"]).reset_index(drop=True)


def build(region: dict | None = None, force: bool = False) -> None:
    """Download the raw MISO files and build the MISO time series in the data directory.

    Raw files already in ``<data dir>/raw`` are not downloaded again, so a file that cannot
    be downloaded can be saved there by hand.

    Args:
        region (dict | None): Region data with ``raw_data_urls``. Defaults to
            ``load_region("miso")``.
        force (bool): Download all raw files again. Defaults to False.

    Raises:
        RuntimeError: If any raw file could not be downloaded.
    """
    region = region or load_region("miso")
    urls = region["raw_data_urls"]
    raw_dir = _data_dir() / "raw"
    raw_dir.mkdir(parents=True, exist_ok=True)

    failed = []
    # The OS trust store also covers networks that inspect TLS traffic (AI)
    context = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    for url in [url for group in urls.values() for url in group]:
        path = raw_dir / _filename(url)
        if path.is_file() and not force:
            continue
        print(f"Downloading {url}")
        try:
            with urllib.request.urlopen(url, context=context, timeout=300) as response:
                data = response.read()
        except OSError as err:
            failed.append(f"  {url}\n    -> {path}\n    ({err})")
            continue
        _save(path, lambda tmp: tmp.write_bytes(data))
    if failed:
        raise RuntimeError(
            "Could not download the MISO files below. Save each one (e.g. from a browser) to "
            "the path shown, or fix its URL in raw_data_urls, then rerun "
            "`python -m hercules.analysis.regions.miso_data`.\n" + "\n".join(failed)
        )

    paths = {name: [raw_dir / _filename(url) for url in group] for name, group in urls.items()}
    tables = {
        "RA_hours": _read_RA_hours(paths["RA_hours"], region),
        "daily_peak_hours": _read_daily_peak_hours(paths["daily_peak_hours"], region),
    }
    for name, df in tables.items():
        _save(_data_dir() / OUTPUT_FILES[name], df.to_feather)
    (_data_dir() / "manifest.json").write_text(json.dumps(urls, indent=2))

    print(f"Built MISO time series in {_data_dir()}")
    ra = tables["RA_hours"]
    for hour_type in ("RA", "AAOC"):
        covered = ra.loc[ra[f"{hour_type}_south"].notna(), "time_utc"]
        print(f"  {hour_type} hours: [{covered.min()}, {covered.max() + _ONE_HOUR})")
    peaks = tables["daily_peak_hours"]["time_utc"]
    print(f"  Daily peak hours: {peaks.min().date()} to {peaks.max().date()}")


def _get_data_file(region: dict, name: str) -> str:
    """Return the path of a MISO time series, building the data directory if needed.

    Uses ``region["data_files"][name]`` instead if it is given.
    """
    if name in region.get("data_files", {}):
        return region["data_files"][name]
    path = _data_dir() / OUTPUT_FILES[name]
    manifest = _data_dir() / "manifest.json"
    if (
        not path.is_file()
        or not manifest.is_file()
        or json.loads(manifest.read_text()) != region["raw_data_urls"]
    ):
        build(region)
    return str(path)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Build the MISO time series.")
    parser.add_argument("region", nargs="?", default="miso", help="Region name or YAML path")
    parser.add_argument("--force", action="store_true", help="Download all raw files again")
    args = parser.parse_args()
    build(load_region(args.region), args.force)
