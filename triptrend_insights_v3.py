"""Pure-pandas helpers for the weekend-first City Hub (no Streamlit, fully testable).
Works on the frame produced by data_store.normalize_price_history / load_city_snapshot."""
from __future__ import annotations

MODULE_VERSION = "5.5"

import re
from datetime import date, datetime, timedelta
from urllib.parse import quote_plus

import numpy as np
import pandas as pd

DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
WEEKEND_DAYS = ["Thursday", "Friday", "Saturday"]


# ---------------- weekends ----------------
def upcoming_weekends(n: int = 6, today: date | None = None) -> list[dict]:
    """Thursday-Saturday weekends starting with the current one (if today is Thu/Fri/Sat) or the next one."""
    today = today or date.today()
    thu = today + timedelta(days=(3 - today.weekday()) % 7) if today.weekday() <= 3 else today - timedelta(days=today.weekday() - 3)
    out = []
    for i in range(n):
        t = thu + timedelta(days=7 * i)
        out.append({"thu": t, "fri": t + timedelta(days=1), "sat": t + timedelta(days=2),
                    "label": f"Thu {t:%d %b} – Sat {t + timedelta(days=2):%d %b}"})
    return out


def data_weekends(df: pd.DataFrame, limit: int = 8) -> list[dict]:
    """Weekends (Thu-Sat) that actually have priced arrivals in the data, newest first."""
    d = df.dropna(subset=["arrival_dt", "Best_Price"])
    d = d[d["arrival_dt"].dt.weekday.isin([3, 4, 5])]
    if d.empty:
        return []
    thu = (d["arrival_dt"].dt.normalize() - pd.to_timedelta(d["arrival_dt"].dt.weekday - 3, unit="D"))
    counts = thu.value_counts().sort_index(ascending=False).head(limit)
    return [{"thu": t.date(), "fri": (t + pd.Timedelta(days=1)).date(), "sat": (t + pd.Timedelta(days=2)).date(),
             "rows": int(n), "label": f"Thu {t:%d %b} – Sat {t + pd.Timedelta(days=2):%d %b}"}
            for t, n in counts.items()]


def weekend_only(df: pd.DataFrame) -> pd.DataFrame:
    return df[df["arrival_dt"].dt.weekday.isin([3, 4, 5])]


def for_weekend(df: pd.DataFrame, weekend: dict | None) -> pd.DataFrame:
    if not weekend:
        return df
    a = df["arrival_dt"].dt.normalize()
    return df[(a >= pd.Timestamp(weekend["thu"])) & (a <= pd.Timestamp(weekend["sat"]))]


def data_freshness(df: pd.DataFrame, today: date | None = None) -> dict:
    today = today or date.today()
    last_arr = df["arrival_dt"].max() if "arrival_dt" in df else pd.NaT
    last_imp = pd.to_datetime(df["Import_Date"].replace("", None), errors="coerce").max() if "Import_Date" in df else pd.NaT
    return {"last_import": None if pd.isna(last_imp) else last_imp.date(),
            "last_arrival": None if pd.isna(last_arr) else last_arr.date(),
            "stale": bool(pd.notna(last_arr) and last_arr.date() < today),
            "days_old": None if pd.isna(last_imp) else (today - last_imp.date()).days}


# ---------------- hotels ----------------
def parse_km(location) -> float | None:
    m = re.search(r"([\d.]+)\s*km", str(location or ""), re.I)
    try:
        return float(m.group(1).rstrip(".")) if m else None
    except ValueError:
        return None


def hotel_table(df: pd.DataFrame) -> pd.DataFrame:
    d = df.dropna(subset=["Best_Price"]).copy()
    if d.empty:
        return pd.DataFrame()
    key = "Hotel_ID" if "Hotel_ID" in d.columns and d["Hotel_ID"].astype(str).str.len().gt(0).any() else "Hotel_Name"
    agg = d.groupby(key)["Best_Price"].agg(avg_price="mean", min_price="min", n="size").round(1)
    idx = d.groupby(key)["Best_Price"].idxmin()
    best = d.loc[idx.values]
    comp = best.get("Best_Company", pd.Series("", index=best.index)).astype(str)
    comp = comp.where(comp.str.strip().ne(""), best["Place1"].astype(str))
    t = pd.DataFrame({"hotel": best["Hotel_Name"].values, "stars": best["Star"].values,
                      "location": best["location"].values, "rate": best["Rate_Val"].values,
                      "best_company": comp.values, "arrival": best["arrival_dt"].values}, index=idx.index).join(agg)
    t["value_score"] = (t["rate"].fillna(0) / t["avg_price"]).round(4)
    t["km"] = t["location"].map(parse_km)
    return t.reset_index(drop=True).sort_values("avg_price").reset_index(drop=True)


def affiliate_url(company: str, hotel: str, city: str, networks: dict) -> str | None:
    """networks = {company: url}. If the URL has {hotel} {city} {sub} placeholders they are filled
    (deep link), otherwise the URL is used as is. Returns None (never a malformed string) when the
    network's stored URL is missing a scheme — st.link_button crashes the whole page on an invalid
    URL, so a typo in Affiliate_Networks (e.g. "www.booking.com" instead of "https://...") must not
    be able to take the site down; the hotel simply gets no Book button instead."""
    company = str(company or "").strip()
    url = networks.get(company)
    if not url:
        low = company.casefold()
        url = next((u for k, u in networks.items() if k.casefold() == low or (low and low in k.casefold())), None)
    if not url:
        return None
    filled = (str(url).strip().replace("{hotel}", quote_plus(str(hotel))).replace("{city}", quote_plus(str(city)))
              .replace("{sub}", quote_plus(f"triptrend-{city}")))
    return filled if filled.lower().startswith(("http://", "https://")) else None


# ---------------- arrival / booking analysis ----------------
def best_arrival_days_raw(df: pd.DataFrame) -> pd.DataFrame:
    d = df.dropna(subset=["Best_Price", "arrival_dt"]).copy()
    if d.empty:
        return pd.DataFrame(columns=["day", "avg_price", "samples"])
    d["day"] = d["arrival_dt"].dt.day_name()
    g = d.groupby("day")["Best_Price"].agg(avg_price="mean", samples="count").reset_index()
    g["day"] = pd.Categorical(g["day"], DAYS, ordered=True)
    return g.sort_values("day").round({"avg_price": 1})


def fair_arrival_index(df: pd.DataFrame, min_hotels: int = 15) -> pd.DataFrame:
    """Like-for-like weekday comparison: every price / that hotel's own average x 100, using only
    hotels seen on 2+ weekdays. Raw averages are biased when other hotels were captured on other days."""
    key = "Hotel_ID" if "Hotel_ID" in df.columns else "Hotel_Name"
    d = df.dropna(subset=["Best_Price", "arrival_dt"]).copy()
    d = d[d["Best_Price"] > 0]
    d["day"] = d["arrival_dt"].dt.day_name()
    multi = d.groupby(key)["day"].nunique()
    d = d[d[key].isin(multi[multi >= 2].index)]
    if d[key].nunique() < min_hotels:
        return pd.DataFrame(columns=["day", "price_index", "hotels", "samples"])
    d["idx"] = d["Best_Price"] / d.groupby(key)["Best_Price"].transform("mean") * 100
    g = d.groupby("day").agg(price_index=("idx", "mean"), hotels=(key, "nunique"), samples=("idx", "size")).reset_index()
    g["day"] = pd.Categorical(g["day"], DAYS, ordered=True)
    return g.sort_values("day").round({"price_index": 1})


def booking_window(df: pd.DataFrame) -> pd.DataFrame:
    d = df.dropna(subset=["Best_Price", "days_before"]).copy()
    d = d[d["days_before"] >= 0]
    if d.empty:
        return pd.DataFrame(columns=["window", "avg_price", "samples"])
    bins = [-1, 3, 7, 14, 21, 30, 60, 10_000]
    labels = ["0-3 days", "4-7", "8-14", "15-21", "22-30", "31-60", "60+"]
    d["window"] = pd.cut(d["days_before"], bins=bins, labels=labels)
    return (d.groupby("window", observed=True)["Best_Price"].agg(avg_price="mean", samples="count")
            .reset_index().round({"avg_price": 1}))


def lead_analysis(df: pd.DataFrame):
    """Booking-window advice only when the same stay dates were captured at several lead times."""
    d = df.dropna(subset=["Best_Price", "days_before"])
    if d["days_before"].nunique() < 2:
        return None
    return booking_window(d)


def booking_weekday(df: pd.DataFrame) -> pd.DataFrame:
    d = df.dropna(subset=["Best_Price", "booking_dt"]).copy()
    d["day"] = d["booking_dt"].dt.day_name()
    g = d.groupby("day")["Best_Price"].agg(avg_price="mean", samples="count").reset_index()
    g["day"] = pd.Categorical(g["day"], DAYS, ordered=True)
    return g.sort_values("day").round({"avg_price": 1})


def merge_archived_days(live: pd.DataFrame, archived: pd.DataFrame) -> pd.DataFrame:
    parts = []
    if live is not None and not live.empty:
        parts.append(live.rename(columns={"samples": "rows"})[["day", "avg_price", "rows"]])
    if archived is not None and not archived.empty:
        parts.append(archived.rename(columns={"arrival_dow": "day"})[["day", "avg_price", "rows"]])
    if not parts:
        return pd.DataFrame(columns=["day", "avg_price", "samples"])
    m = pd.concat(parts)
    m["w"] = m["avg_price"] * m["rows"]
    g = m.groupby("day", observed=True).agg(w=("w", "sum"), samples=("rows", "sum")).reset_index()
    g["avg_price"] = (g["w"] / g["samples"]).round(1)
    g["day"] = pd.Categorical(g["day"], DAYS, ordered=True)
    return g.sort_values("day")[["day", "avg_price", "samples"]]


# ---------------- widgets ----------------
def _dates(series: pd.Series) -> pd.Series:
    parsed = pd.to_datetime(series.replace("", None), errors="coerce")
    numeric = pd.to_numeric(series, errors="coerce")
    serial = numeric.between(20000, 80000)
    parsed.loc[serial] = pd.Timestamp("1899-12-30") + pd.to_timedelta(numeric[serial], unit="D")
    return parsed


def widget_status(widgets: pd.DataFrame, today: pd.Timestamp | None = None) -> pd.DataFrame:
    """Per-widget visibility with the reason, for the Admin preview ('why is it not showing?')."""
    today = (today or pd.Timestamp.now()).normalize()
    if widgets is None or widgets.empty:
        return pd.DataFrame(columns=["Widget_ID", "Partner_Name", "visible", "reason"])
    w = widgets.copy()
    status = w.get("Status", pd.Series("Active", index=w.index)).astype(str).str.lower()
    sd = _dates(w["Start_Date"]) if "Start_Date" in w else pd.Series(pd.NaT, index=w.index)
    ed = _dates(w["End_Date"]) if "End_Date" in w else pd.Series(pd.NaT, index=w.index)
    reasons = []
    for i in w.index:
        if status[i] not in ("active", "featured", "approved"):
            reasons.append(f"Status is '{status[i]}'")
        elif pd.notna(ed[i]) and ed[i] < today:
            reasons.append(f"Expired on {ed[i].date()}")
        elif pd.notna(sd[i]) and sd[i] > today:
            reasons.append(f"Starts on {sd[i].date()}")
        else:
            reasons.append("OK")
    return pd.DataFrame({"Widget_ID": w.get("Widget_ID", ""), "Partner_Name": w.get("Partner_Name", ""),
                         "Category": w.get("Category", ""), "City": w.get("City", ""), "Pages": w.get("Target_Pages", ""),
                         "visible": [r == "OK" for r in reasons], "reason": reasons}, index=w.index)


def select_widgets(widgets: pd.DataFrame, page: str, city: str = "", category: str = "", placement: str = "",
                   today: pd.Timestamp | None = None, limit: int = 6, ignore_pages: bool = False,
                   exclude_category: str = "") -> pd.DataFrame:
    """Tolerant of empty/NaN cells and bad dates. Returns the rows to render, sorted by Priority."""
    if widgets is None or widgets.empty:
        return widgets if widgets is not None else pd.DataFrame()
    today = (today or pd.Timestamp.now()).normalize()
    ok = widget_status(widgets, today)["visible"]
    w = widgets[ok.reindex(widgets.index).fillna(False)].copy()
    if city and "City" in w.columns:
        wc = w["City"].fillna("").astype(str).str.replace(r"[^a-z0-9]", "", regex=True, case=False).str.lower()
        target = re.sub(r"[^a-z0-9]", "", city.lower())
        w = w[wc.isin(["", "nan", "none", "all", "alldestinations", target])]
    if category and "Category" in w.columns:
        w = w[w["Category"].astype(str).str.casefold().eq(category.casefold())]
    if exclude_category and "Category" in w.columns:
        w = w[~w["Category"].astype(str).str.casefold().eq(exclude_category.casefold())]
    if placement and "Placement" in w.columns:
        pl = w["Placement"].astype(str).str.casefold()
        w = w[pl.eq(placement.casefold()) | pl.eq("all") | pl.eq("") | pl.eq("nan")]
    if not ignore_pages and "Target_Pages" in w.columns:
        tp = w["Target_Pages"].fillna("all").astype(str).str.casefold()
        w = w[tp.str.contains(page.casefold(), regex=False) | tp.str.contains("all", regex=False) | tp.eq("") | tp.eq("nan")]
    if "Priority" in w.columns:
        w = w.assign(_p=pd.to_numeric(w["Priority"], errors="coerce").fillna(9)).sort_values("_p").drop(columns="_p")
    return w.head(limit)


# ---------------- event dates (the sheet holds 'Wed, Dec 9', 'Friday • 1:30 AM GMT+2', serial numbers...) ----------------
_MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}
_WDAYS = {d: i for i, d in enumerate(["mon", "tue", "wed", "thu", "fri", "sat", "sun"])}
_YEARLESS = re.compile(r"^(?:(mon|tue|wed|thu|fri|sat|sun)[a-z]*\.?,?\s+)?(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+(\d{1,2})$", re.I)
_WEEKDAY_ONLY = re.compile(r"^(mon|tue|wed|thu|fri|sat|sun)[a-z]*$", re.I)


def _clean_event_text(value) -> str:
    t = str(value if value is not None else "").strip()
    try:                                   # 'â€¢' = a bullet saved with the wrong code page
        t = t.encode("cp1252").decode("utf-8") if "â" in t else t
    except (UnicodeEncodeError, UnicodeDecodeError):
        pass
    return re.split(r"\s*[•·|]\s*|\s+at\s+\d", t)[0].strip()


def parse_event_date(value, today: date | None = None):
    """Returns (date or None, recurring_weekly: bool).
    - Excel/Sheets serial numbers and ISO dates are read directly.
    - 'Wed, Dec 9' has no year: use the year (last/this/next) whose weekday matches, closest to today.
    - A bare weekday ('Friday', 'Friday • 1:30 AM') is a weekly event: next occurrence."""
    today = today or date.today()
    if isinstance(value, (pd.Timestamp, datetime)):
        return pd.Timestamp(value).date(), False
    if isinstance(value, (int, float)) and not isinstance(value, bool) and 20000 <= float(value) <= 80000:
        return (pd.Timestamp("1899-12-30") + pd.to_timedelta(float(value), unit="D")).date(), False
    t = _clean_event_text(value)
    if not t or t.lower() in {"nan", "none", "tbd", "tba"}:
        return None, False
    if re.fullmatch(r"\d{4}-\d{1,2}-\d{1,2}.*", t):
        d = pd.to_datetime(t[:10], errors="coerce")
        return (None if pd.isna(d) else d.date()), False
    m = _YEARLESS.match(t)
    if m:
        wd, mon, day = m.group(1), _MONTHS[m.group(2).lower()], int(m.group(3))
        cands = []
        for y in (today.year - 1, today.year, today.year + 1):
            try:
                c = date(y, mon, day)
            except ValueError:
                continue
            if wd is None or c.weekday() == _WDAYS[wd.lower()]:
                cands.append(c)
        if cands:
            return min(cands, key=lambda c: abs((c - today).days)), False
    w = _WEEKDAY_ONLY.match(t)
    if w:
        target = _WDAYS[w.group(1).lower()]
        return today + timedelta(days=(target - today.weekday()) % 7), True
    d = pd.to_datetime(t, errors="coerce")
    return (None if pd.isna(d) else d.date()), False


def event_dates(series: pd.Series, today: date | None = None):
    """(dates Series of Timestamps/NaT, recurring Series of bool)."""
    parsed = [parse_event_date(v, today) for v in series.tolist()]
    dates = pd.Series([pd.NaT if p[0] is None else pd.Timestamp(p[0]) for p in parsed], index=series.index)
    return dates, pd.Series([p[1] for p in parsed], index=series.index)
