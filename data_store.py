"""TripTrend V5 data layer: per-city snapshot files instead of reading Price_History from Google Sheets on every start.

Google Sheets stays the admin/CMS backend (offers, directory, settings, users...).
Price_History is converted once a day (GitHub Action -> build_snapshot.py, or the admin button) into small
gzip-compressed CSV files, one per city, stored in ./data. The site loads only the city it needs.
Detail older than KEEP_DAYS is summarised into weekly statistics that are kept forever.
"""
from __future__ import annotations

MODULE_VERSION = "5.4"

import json
from datetime import datetime, timedelta
from functools import lru_cache
from pathlib import Path

import numpy as np
import pandas as pd

DATA_DIR = Path(__file__).parent / "data"
MANIFEST = DATA_DIR / "manifest.json"
STATS_FILE = DATA_DIR / "price_stats_weekly.csv.gz"
KEEP_DAYS_DEFAULT = 120

COL_MAP = {'Hotel': 'Hotel_Name', 'Rate': 'Rate', 'Star': 'Star', 'P1': 'Price1', 'P2': 'price2', 'P3': 'price3',
           'Place1': 'Place1', 'Place2': 'place2', 'Place3': 'place3', 'ArrivalDay': 'day of arrival',
           'BookingDate': 'date of creat booking', 'Desc': 'Desc', 'Location': 'location',
           'Dist': 'Distance From places'}

NUMERIC = ['Rate', 'Star', 'Price1', 'price2', 'price3', 'Best_Price', 'Rate_Val', 'Value_Score', 'days_before']
DATES = ['booking_dt', 'arrival_dt', 'date of creat booking', 'start book']
# Not stored in the snapshot (the 64-char random Record_Hash alone was ~60% of the file size; the others are
# empty or duplicates that load_city_snapshot() recreates).
DROP_ON_WRITE = ['Record_Hash', 'Desc', 'Desc2', 'Distance From places', 'start book', 'date of creat booking']

# One canonical spelling per city (the Master workbook had Madina + Medina, Zürich + Switzerland, ...).
CITY_ALIASES = {"madina": "Madinah", "medina": "Madinah", "madinah": "Madinah", "almadinah": "Madinah",
                "mecca": "Makkah", "makka": "Makkah", "makkah": "Makkah", "zurich": "Zurich",
                "newyork": "NewYork", "ryadh": "Riyadh", "riyadh": "Riyadh", "bangalore": "Bengaluru",
                "bengaluru": "Bengaluru"}


def canon_city(name) -> str:
    import re
    import unicodedata
    from triptrend_data_engine import normalize_city
    base = normalize_city(str(name))
    key = re.sub(r"[^a-z]", "", unicodedata.normalize("NFKD", base).encode("ascii", "ignore").decode().lower())
    return CITY_ALIASES.get(key, base)


def try_parse_dates(series):
    parsed = pd.to_datetime(series, errors='coerce')
    numeric = pd.to_numeric(series, errors='coerce')
    serial = numeric.between(20000, 80000)
    parsed.loc[serial] = pd.Timestamp('1899-12-30') + pd.to_timedelta(numeric[serial], unit='D')
    return parsed


def fix_mojibake(value):
    """Arabic names saved through the wrong code page look like 'ظپظ†ط¯ظ‚'. Re-decode them when possible."""
    if not isinstance(value, str) or not any(ch in value for ch in "ظطع"):
        return value
    for enc in ("cp1256", "latin-1"):
        try:
            fixed = value.encode(enc).decode("utf-8")
            if fixed != value:
                return fixed
        except (UnicodeEncodeError, UnicodeDecodeError):
            continue
    return value


def normalize_price_history(rows):
    """rows = raw Price_History values (header row first). Same columns the app has always used."""
    if not rows or len(rows) < 2:
        return pd.DataFrame(), 'Price_History is empty.'
    headers = [str(x).strip() for x in rows[0]]
    width = len(headers)
    raw = pd.DataFrame([(list(r) + [''] * width)[:width] for r in rows[1:]], columns=headers)
    raw = raw.loc[:, ~raw.columns.duplicated()].copy()
    if 'City' not in raw.columns:
        return pd.DataFrame(), 'Price_History is missing City.'
    return normalize_frame(raw)


def normalize_frame(raw: pd.DataFrame):
    raw = raw.copy()
    g = lambda name, default='': raw[name] if name in raw.columns else default
    raw['City'] = raw['City'].map(canon_city)
    raw['Hotel_Name'] = g('Source_Hotel_Name').map(fix_mojibake) if 'Source_Hotel_Name' in raw.columns else ''
    raw['Rate'] = pd.to_numeric(g('Rate', np.nan), errors='coerce')
    raw['Star'] = pd.to_numeric(g('Stars', np.nan), errors='coerce')
    raw['Price1'] = pd.to_numeric(g('Price1', np.nan), errors='coerce')
    raw['price2'] = pd.to_numeric(g('Price2', np.nan), errors='coerce')
    raw['price3'] = pd.to_numeric(g('Price3', np.nan), errors='coerce')
    raw['Place1'], raw['place2'], raw['place3'] = g('Company1'), g('Company2'), g('Company3')
    raw['Rating'] = g('Rating_Label')
    raw['location'] = g('Location')
    raw['Desc'] = g('Description')
    raw['Desc2'] = ''
    raw['Distance From places'] = ''
    raw['booking_dt'] = try_parse_dates(g('Booking_Date', None))
    raw['arrival_dt'] = try_parse_dates(g('Arrival_Date', None))
    # Safety net: triptrend_data_engine.py now rejects these at import time, but older rows already sitting
    # in the Sheet (imported before this fix, or edited by hand) can still have a date with no sensible
    # relationship to the Import_Date of the same row (e.g. a 2001 date on a 2026 import, from a source
    # cell such as "08/22/01" being misread as a two-digit year instead of 22 Aug 2026). Rather than drop
    # the whole price row (losing a real price point), only the implausible date(s) are cleared, so the
    # hotel's price still counts in averages — it just will not appear in arrival-day/lead-time charts.
    imp_dt = try_parse_dates(g('Import_Date', None))
    has_b, has_a = raw['booking_dt'].notna(), raw['arrival_dt'].notna()
    booking_gap = (raw['booking_dt'] - imp_dt).dt.days.abs()
    booking_bad = has_b & (imp_dt.isna() | (booking_gap > 730))
    lead_days = (raw['arrival_dt'] - raw['booking_dt']).dt.days
    order_bad = has_a & has_b & ~lead_days.between(0, 400)
    stale_year_bad = raw['arrival_dt'].dt.year.lt(2024).fillna(False)   # catches rows with no usable Import_Date at all
    bad = booking_bad | order_bad | stale_year_bad
    dropped = int(bad.sum())
    raw.loc[bad, ['booking_dt', 'arrival_dt']] = pd.NaT
    # Keep the original columns readable: Sheets serial numbers (e.g. 46306) become 2026-11-02.
    raw['Booking_Date'] = raw['booking_dt'].dt.strftime('%Y-%m-%d').fillna('')
    raw['Arrival_Date'] = raw['arrival_dt'].dt.strftime('%Y-%m-%d').fillna('')
    raw['day of arrival'] = raw['arrival_dt'].dt.day_name()
    raw['date of creat booking'] = raw['booking_dt']
    raw['start book'] = raw['booking_dt']
    raw['day of book'] = raw['booking_dt'].dt.day_name()
    raw['days_before'] = (raw['arrival_dt'] - raw['booking_dt']).dt.days
    raw['Best_Price'] = pd.to_numeric(g('Best_Price', np.nan) if 'Best_Price' in raw.columns else np.nan,
                                      errors='coerce').where(lambda s: s > 0)
    raw['Rate_Val'] = raw['Rate'].fillna(0)
    raw['Value_Score'] = raw['Rate_Val'] / raw['Best_Price'].replace(0, np.nan)
    imp = try_parse_dates(raw['Import_Date']) if 'Import_Date' in raw.columns else raw['booking_dt']
    raw['Import_Date'] = imp.dt.strftime('%Y-%m-%d').fillna('')
    raw.attrs['dropped_bad_dates'] = dropped
    return raw, None


# ---------------- weekly statistics (kept forever) ----------------
def _week_start(ts: pd.Series) -> pd.Series:
    d = pd.to_datetime(ts, errors='coerce')
    return (d - pd.to_timedelta(d.dt.weekday, unit='D')).dt.strftime('%Y-%m-%d')


def weekly_stats(df: pd.DataFrame) -> pd.DataFrame:
    cols = ['city', 'week_start', 'arrival_dow', 'rows', 'hotels', 'avg_price', 'median_price', 'min_price',
            'avg_rate', 'avg_lead']
    d = df.dropna(subset=['Best_Price', 'arrival_dt']).copy()
    if d.empty:
        return pd.DataFrame(columns=cols)
    d['week_start'] = _week_start(d['Import_Date'])
    d['arrival_dow'] = d['arrival_dt'].dt.day_name()
    g = d.groupby(['City', 'week_start', 'arrival_dow'])
    out = g.agg(rows=('Best_Price', 'size'), hotels=('Hotel_ID' if 'Hotel_ID' in d else 'Hotel_Name', 'nunique'),
                avg_price=('Best_Price', 'mean'), median_price=('Best_Price', 'median'),
                min_price=('Best_Price', 'min'), avg_rate=('Rate', 'mean'), avg_lead=('days_before', 'mean'))
    out = out.round(2).reset_index().rename(columns={'City': 'city'})
    return out[cols]


def merge_stats(existing: pd.DataFrame, new: pd.DataFrame) -> pd.DataFrame:
    """Idempotent: for the same city/week/day keep whichever version saw more rows
    (so a later purge of old Sheet rows can never shrink the archive)."""
    if existing is None or existing.empty:
        return new
    both = pd.concat([existing, new], ignore_index=True)
    both = both.sort_values('rows', ascending=False).drop_duplicates(['city', 'week_start', 'arrival_dow'])
    return both.sort_values(['city', 'week_start', 'arrival_dow']).reset_index(drop=True)


def archived_stats(city: str | None = None) -> pd.DataFrame:
    try:
        s = pd.read_csv(STATS_FILE)
    except Exception:
        return pd.DataFrame(columns=['city', 'week_start', 'arrival_dow', 'rows', 'hotels', 'avg_price',
                                     'median_price', 'min_price', 'avg_rate', 'avg_lead'])
    return s[s['city'].astype(str).str.casefold() == str(city).casefold()] if city else s


# ---------------- build ----------------
def build_snapshot(rows, out_dir: Path = DATA_DIR, keep_days: int = KEEP_DAYS_DEFAULT, today=None) -> dict:
    df, err = normalize_price_history(rows)
    if err:
        raise RuntimeError(err)
    return build_snapshot_from_frame(df, out_dir, keep_days, today)


def build_snapshot_from_frame(df: pd.DataFrame, out_dir: Path = DATA_DIR, keep_days: int = KEEP_DAYS_DEFAULT,
                              today=None) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    today = pd.Timestamp(today or datetime.now()).normalize()
    cutoff = today - pd.Timedelta(days=int(keep_days))
    cutoff = cutoff - pd.Timedelta(days=cutoff.weekday())      # never split a week
    cut = cutoff.strftime('%Y-%m-%d')
    stats_path = out_dir / 'price_stats_weekly.csv.gz'
    old = df[(df['Import_Date'] != '') & (df['Import_Date'] < cut)]
    try:
        existing = pd.read_csv(stats_path)
    except Exception:
        existing = pd.DataFrame()
    stats = merge_stats(existing, weekly_stats(old)) if not old.empty else existing
    if stats is not None and not stats.empty:
        stats.to_csv(stats_path, index=False, compression='gzip')
    # NOTE: old rows are archived in the statistics but ALSO kept when a city has nothing newer,
    # so a city never disappears just because its last import is old.
    recent = df[(df['Import_Date'] == '') | (df['Import_Date'] >= cut)]
    have = set(recent['City'].unique())
    for c in set(df['City'].unique()) - have:
        last = df[df['City'] == c]['Import_Date'].max()
        recent = pd.concat([recent, df[(df['City'] == c) & (df['Import_Date'] == last)]])
    for f in out_dir.glob('city_*.csv.gz'):
        f.unlink()
    manifest = {'built_at': datetime.utcnow().isoformat(timespec='seconds') + 'Z', 'keep_days': int(keep_days),
                'detail_from': cut, 'dropped_bad_dates': int(df.attrs.get('dropped_bad_dates', 0)),
                'archived_stat_rows': 0 if stats is None else int(len(stats)), 'cities': {}}
    for city, part in recent.groupby('City'):
        path = out_dir / f'city_{city}.csv.gz'
        part.drop(columns=[c for c in DROP_ON_WRITE if c in part.columns]).to_csv(
            path, index=False, compression='gzip', date_format='%Y-%m-%d')
        latest = part[part['Import_Date'] == part['Import_Date'].max()].dropna(subset=['Best_Price'])
        wk = latest[latest['arrival_dt'].dt.weekday.isin([3, 4, 5])]
        use = wk if len(wk) >= 20 else latest
        hotel_avg = use.groupby('Hotel_ID' if 'Hotel_ID' in use else 'Hotel_Name')['Best_Price'].mean()
        manifest['cities'][str(city)] = {
            'rows': int(len(part)), 'bytes': int(path.stat().st_size),
            'latest_import': str(part['Import_Date'].max()),
            'hotels': int(hotel_avg.size), 'avg_price': round(float(hotel_avg.mean()), 1) if hotel_avg.size else None,
            'min_price': round(float(hotel_avg.min()), 1) if hotel_avg.size else None,
            'weekend_data': bool(len(wk) >= 20)}
    (out_dir / 'manifest.json').write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding='utf-8')
    snapshot_manifest.cache_clear()
    return manifest


# ---------------- read ----------------
@lru_cache(maxsize=4)
def _manifest_cached(mtime: float):
    try:
        return json.loads(MANIFEST.read_text(encoding='utf-8'))
    except Exception:
        return None


def snapshot_manifest():
    try:
        return _manifest_cached(MANIFEST.stat().st_mtime)
    except OSError:
        return None


snapshot_manifest.cache_clear = _manifest_cached.cache_clear  # type: ignore[attr-defined]


def snapshot_cities() -> list[str]:
    m = snapshot_manifest()
    return sorted(m['cities']) if m else []


def city_summaries() -> dict:
    m = snapshot_manifest()
    return m['cities'] if m else {}


def load_city_snapshot(city: str, data_mode: str = 'All Data'):
    """Same return contract as the old Google-Sheets loader: (df, col_map, error)."""
    name = canon_city(city)
    path = DATA_DIR / f'city_{name}.csv.gz'
    if not path.exists():
        return None, None, f'No snapshot for {city}.'
    df = pd.read_csv(path, dtype=str, keep_default_na=False)
    for c in NUMERIC:
        if c in df.columns:
            df[c] = pd.to_numeric(df[c], errors='coerce')
    for c in DATES:
        if c in df.columns:
            df[c] = pd.to_datetime(df[c], errors='coerce')
    df['Desc'] = ''
    df['Desc2'] = ''
    df['Distance From places'] = ''
    if 'booking_dt' in df.columns:
        df['start book'] = df['booking_dt']
        df['date of creat booking'] = df['booking_dt']
    if data_mode == 'Latest Snapshot Only' and 'Import_Date' in df.columns and (df['Import_Date'] != '').any():
        df = df[df['Import_Date'] == df['Import_Date'].max()]
    return df.reset_index(drop=True), dict(COL_MAP), None


# ---------------- diagnostics for dates already sitting in the Sheet ----------------
def price_date_health(rows) -> dict:
    """Finds Price_History rows whose Booking_Date/Arrival_Date make no sense against that row's own
    Import_Date (see normalize_frame for why). Reports where the bad rows come from so the admin can see
    which daily file needs re-checking, and returns enough to let an admin tool blank just those two
    columns in place (via row_index, 1-based INCLUDING the header row, matching a Sheets range)."""
    if not rows or len(rows) < 2:
        return {"total_rows": 0, "bad_rows": 0, "by_city": pd.DataFrame(), "sample": pd.DataFrame(), "bad_row_indexes": []}
    headers = [str(x).strip() for x in rows[0]]
    width = len(headers)
    body = [(list(r) + [''] * width)[:width] for r in rows[1:]]
    raw = pd.DataFrame(body, columns=headers)
    g = lambda name: raw[name] if name in raw.columns else pd.Series('', index=raw.index)
    booking_dt, arrival_dt, imp_dt = try_parse_dates(g('Booking_Date')), try_parse_dates(g('Arrival_Date')), try_parse_dates(g('Import_Date'))
    has_b, has_a = booking_dt.notna(), arrival_dt.notna()
    booking_gap = (booking_dt - imp_dt).dt.days.abs()
    booking_bad = has_b & (imp_dt.isna() | (booking_gap > 730))
    lead_days = (arrival_dt - booking_dt).dt.days
    order_bad = has_a & has_b & ~lead_days.between(0, 400)
    bad = (booking_bad | order_bad).fillna(False)
    out = {"total_rows": len(raw), "bad_rows": int(bad.sum())}
    if not bad.any():
        out["by_city"], out["sample"], out["bad_row_indexes"] = pd.DataFrame(), pd.DataFrame(), []
        return out
    city_col = 'City' if 'City' in raw.columns else None
    file_col = 'Source_File' if 'Source_File' in raw.columns else None
    group_cols = [c for c in (city_col, file_col) if c]
    out["by_city"] = (raw.loc[bad, group_cols].assign(Rows=1).groupby(group_cols, dropna=False)['Rows'].count()
                      .reset_index().sort_values('Rows', ascending=False)) if group_cols else pd.DataFrame()
    show_cols = [c for c in ('City', 'Source_Hotel_Name', 'Hotel_Name', 'Import_Date', 'Booking_Date', 'Arrival_Date', 'Source_File') if c in raw.columns]
    out["sample"] = raw.loc[bad, show_cols].head(30)
    out["bad_row_indexes"] = [i + 2 for i in raw.index[bad]]     # +2 = header row + 1-based
    out["headers"] = headers
    out["booking_col"] = headers.index('Booking_Date') if 'Booking_Date' in headers else None
    out["arrival_col"] = headers.index('Arrival_Date') if 'Arrival_Date' in headers else None
    return out


def clear_price_date_health(rows, health: dict):
    """Blanks ONLY the Booking_Date/Arrival_Date cells for the rows price_date_health flagged. Prices and
    every other column are untouched. Returns the full row set ready for google_sheets_adapter.replace_tab."""
    bad_idx = {i - 2 for i in health.get("bad_row_indexes", [])}       # back to 0-based body index
    bcol, acol = health.get("booking_col"), health.get("arrival_col")
    out = [list(rows[0])]
    width = len(rows[0])
    for i, r in enumerate(rows[1:]):
        r = (list(r) + [''] * width)[:width]
        if i in bad_idx:
            if bcol is not None:
                r[bcol] = ''
            if acol is not None:
                r[acol] = ''
        out.append(r)
    return out
