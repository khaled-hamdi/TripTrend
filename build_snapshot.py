"""Build per-city snapshot files (./data) from the Price_History tab.

    python build_snapshot.py                 # needs TRIPTREND_SPREADSHEET_ID + GOOGLE_SERVICE_ACCOUNT_JSON
    python build_snapshot.py --keep-days 120
    python build_snapshot.py --xlsx TripTrend_Master_Complete.xlsx     # offline, from the master workbook
"""
import argparse
import json

import pandas as pd

import data_store as ds

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--keep-days", type=int, default=ds.KEEP_DAYS_DEFAULT)
    ap.add_argument("--xlsx", help="Build from a local master workbook instead of Google Sheets")
    a = ap.parse_args()
    if a.xlsx:
        x = pd.read_excel(a.xlsx, sheet_name="Price_History")
        rows = [list(x.columns)] + x.astype(object).where(pd.notna(x), "").values.tolist()
    else:
        from google_sheets_adapter import read_tab
        rows = read_tab("Price_History", range_end="V")
    man = ds.build_snapshot(rows, keep_days=a.keep_days)
    total = sum(c["bytes"] for c in man["cities"].values())
    print(json.dumps({k: v for k, v in man.items() if k != "cities"}, indent=2))
    print(f"{len(man['cities'])} cities, {sum(c['rows'] for c in man['cities'].values()):,} detail rows, {total/1e6:.2f} MB")
