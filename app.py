import streamlit as st
import streamlit.components.v1 as components

REQUIRED_FILES = ["app.py", "analytics_buffer.py", "campaign_features_v2.py", "data_store.py", "google_sheets_adapter.py",
                  "security_utils.py", "triptrend_admin_tools_v2.py", "triptrend_city_hub_v3.py", "triptrend_data_engine.py",
                  "triptrend_external_data_v2.py", "triptrend_import_to_sheets_v2.py", "triptrend_insights_v3.py",
                  "triptrend_new_features_v2.py", "triptrend_sheets_config.py", "triptrend_student_hub_v3.py", "requirements.txt"]


def _early_file_check():
    import os as _os
    here = _os.path.dirname(_os.path.abspath(__file__))
    missing = [f for f in REQUIRED_FILES if not _os.path.exists(_os.path.join(here, f))]
    if missing:
        st.set_page_config(page_title="TripTrend – setup", page_icon="🏨", layout="wide")
        st.error("⚠️ These files are missing from your GitHub repository. Upload them from the V5 package (same folder as app.py), then reboot the app:")
        st.code("\n".join(missing), language=None)
        st.caption("الملفات دي ناقصة من الريبو — ارفعها جنب app.py ثم Reboot.")
        st.stop()


_early_file_check()
import pandas as pd
import numpy as np
import plotly.graph_objects as go
import plotly.express as px
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
import os
import re
import json
import random
import io
import hmac
import hashlib
from urllib.parse import quote, unquote
from triptrend_data_engine import normalize_city
from google_sheets_adapter import read_tab, append_rows
from triptrend_sheets_config import load_config_from_sheets
from triptrend_import_to_sheets_v2 import prepare_import, apply_import, prepare_import_from_google_raw_tabs
try:
    from triptrend_import_to_sheets_v2 import repair_dates_from_workbook
except ImportError:
    # Keeps the application bootable if an older helper file is still cached
    # in the repository; the full helper is included in the current package.
    repair_dates_from_workbook = None
from campaign_features_v2 import render_campaign_page, render_creator_hub, render_contact_page
from triptrend_new_features_v2 import (ensure_new_tabs, render_trip_planner, render_best_dates, render_advertiser_account_gate, render_advertiser_notice, render_targeted_widgets, render_promo_codes, render_partner_directory, render_events_explorer, render_contributor_area, render_approved_experiences, _record_like, _records, _sheet_dates)
try:
    from triptrend_new_features_v2 import render_ask_travel_expert
except ImportError:
    # Compatibility fallback: keep the public page functional while an older
    # helper file is being replaced in the deployed repository.
    def render_ask_travel_expert(city="", compact=False):
        headers = ["Question_ID", "Name", "Contact", "City", "Category", "Travel_Date", "Question", "Created_At", "Status", "Priority", "Assigned_To", "Published", "Likes", "Answer_ID"]
        if not compact:
            st.title("🧠 Ask a Travel Expert")
            st.caption("Ask about hotels, costs, transport, weather, events, or the best time to travel.")
        with st.form(f"legacy_expert_question_{str(city).replace(' ', '_') or 'all'}"):
            c1, c2 = st.columns(2)
            destination = c1.text_input("Destination", value=str(city or ""))
            category = c2.selectbox("Question category", ["Hotels", "Trip cost", "Transport", "Food", "SIM / Internet", "Events", "Best dates", "Activities", "Visa / requirements", "Other"])
            name = st.text_input("Your name (optional)")
            contact = st.text_input("Email or contact (optional)")
            travel_date = st.text_input("Travel date (optional)")
            question = st.text_area("Your question")
            submitted = st.form_submit_button("Send question", type="primary")
        if submitted:
            if not question.strip():
                st.error("Please write your question first.")
            else:
                qid = f"Q-{hashlib.sha256(f'{datetime.now().timestamp()}-{question}'.encode()).hexdigest()[:10]}"
                try:
                    append_rows("Expert_Questions", [[qid, name.strip() or "Traveler", contact.strip(), destination.strip(), category, travel_date.strip(), question.strip(), datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "Pending", "Normal", "", "FALSE", 0, ""]], headers=headers)
                    st.success("Your question was received and will be reviewed before publication.")
                except Exception as exc:
                    st.error(f"Could not save the question: {exc}")
from triptrend_admin_tools_v2 import render_content_admin
from triptrend_external_data_v2 import external_cities, city_key, available_city_names, price_history_city_names as _sheet_price_history_city_names
import data_store as ds
from analytics_buffer import enqueue_visit
from security_utils import verify_password, default_admin_entry, default_download_code
from triptrend_student_hub_v3 import render_student_hub, render_student_admin
from triptrend_city_hub_v3 import (inject_css, render_split_banner, render_home_hero,
                                   render_collab_page, render_admin_data_tab, render_admin_preview,
                                   trigger_snapshot_workflow)

# ======================================================================================
# --- USER MANAGEMENT & PERSISTENCE ---
# ======================================================================================
USERS_FILE = "config_users.json"

def sheets_configured():
    if os.getenv('TRIPTREND_SPREADSHEET_ID') and (os.getenv('GOOGLE_SERVICE_ACCOUNT_JSON') or os.getenv('GOOGLE_APPLICATION_CREDENTIALS')):
        return True
    try:
        secret_id = str(st.secrets.get('TRIPTREND_SPREADSHEET_ID', '')).strip()
        secret_sa = st.secrets.get('gcp_service_account')
        return bool(secret_id and secret_sa)
    except Exception:
        return False
APP_VERSION = "V3 Complete"
REPORT_TIMEZONE = ZoneInfo(os.getenv("TRIPTREND_TIMEZONE", "Africa/Cairo"))
VISIT_HEADERS = ["Visit_ID", "Visit_Date", "Visit_Time", "Session_ID", "Username", "Page_Name", "Visit_Type", "Traffic_Source", "UTM_Source", "UTM_Medium", "UTM_Campaign", "Referrer"]

LANGUAGE_OPTIONS = {"English": "en", "العربية": "ar", "Français": "fr"}
TRANSLATIONS = {
    "Data scope": {"ar": "نطاق البيانات", "fr": "Périmètre des données"},
    "Choose the records used on this page": {"ar": "اختر السجلات المستخدمة في هذه الصفحة", "fr": "Choisissez les données utilisées sur cette page"},
    "Select City": {"ar": "اختر المدينة", "fr": "Choisir la ville"},
    "Destination": {"ar": "الوجهة", "fr": "Destination"},
    "No Daily Travel Pulse has been published for this city yet.": {"ar": "لم يتم نشر نبض السفر اليومي لهذه المدينة حتى الآن.", "fr": "Aucun bulletin de voyage quotidien n’est encore publié pour cette ville."},
    "Travel tip": {"ar": "نصيحة سفر", "fr": "Conseil de voyage"},
    "Hotels": {"ar": "الفنادق", "fr": "Hôtels"},
    "Weather": {"ar": "الطقس", "fr": "Météo"},
    "Currency": {"ar": "العملة", "fr": "Devise"},
    "Events": {"ar": "الأحداث", "fr": "Événements"},
    "Flights": {"ar": "الطيران", "fr": "Vols"},
}

def tr(text: str) -> str:
    lang = st.session_state.get("language_code", "en")
    return TRANSLATIONS.get(text, {}).get(lang, text)


def _query_city_match(value, options):
    """Match a copied Google Sheets city name to the canonical app city."""
    wanted = unquote(str(value or "")).strip()
    if not wanted:
        return ""
    wanted_key = city_key(ds.canon_city(wanted))
    for option in options:
        if city_key(option) == wanted_key or str(option).strip().casefold() == wanted.casefold():
            return str(option).strip()
    return ""


def _city_hub_query(city: str) -> str:
    """Return a shareable query string using the exact canonical city name."""
    return f"?city={quote(str(city).strip())}"

def get_default_config():
    return {
        "_settings": {"public_access": True, "default_landing_page": "🧳 Plan Your Trip", "download_code": default_download_code(), "show_explore_cards": True, "show_free_campaign_cta": True, "free_campaign_pages": "Plan Your Trip,Deals & Events,Traveler Community,Traveler Guide,Ask a Travel Expert", "cooperation_phone": "", "cooperation_email": "", "monthly_campaign_price": 10, "quarterly_campaign_price": 20, "campaign_plan_1_name": "Monthly Campaign", "campaign_plan_1_months": 1, "campaign_plan_1_price": 10, "campaign_plan_2_name": "Quarterly Campaign", "campaign_plan_2_months": 3, "campaign_plan_2_price": 20, "campaign_plan_3_name": "Six-Month Campaign", "campaign_plan_3_months": 6, "campaign_plan_3_price": 35, "campaign_plan_4_name": "Annual Campaign", "campaign_plan_4_months": 12, "campaign_plan_4_price": 60},
        "_sponsors": {"General": []},
        "_stats": {"daily": {}, "total": {}},
        "_affiliate_networks": {},
        "_affiliate_widgets": [],
        "_travel_tips": [],
        "_paid_ads": [],
        "admin": default_admin_entry()
    }

def load_config():
    if sheets_configured():
        try:
            config = load_config_from_sheets(get_default_config())
            st.session_state['config_error'] = None
            return config
        except Exception as e:
            st.session_state['config_error'] = f'Google Sheets config error: {e}'
    if os.path.exists(USERS_FILE):
        try:
            with open(USERS_FILE, 'r', encoding='utf-8') as f:
                config = json.load(f)
                defaults = get_default_config()
                for key in defaults:
                    if key not in config: config[key] = defaults[key]
                st.session_state['config_error'] = None
                return config
        except Exception as e:
            st.session_state['config_error'] = f"JSON Error: {str(e)}"
            return get_default_config()
    return get_default_config()

def save_config(config):
    try:
        with open(USERS_FILE, 'w', encoding='utf-8') as f: 
            json.dump(config, f, indent=4, ensure_ascii=False)
    except: pass

def _visitor_session_id():
    if not st.session_state.get("visitor_session_id"):
        st.session_state["visitor_session_id"] = hashlib.sha256(
            f"{datetime.now().timestamp()}-{random.random()}".encode()
        ).hexdigest()[:24]
    return st.session_state["visitor_session_id"]


def _traffic_source():
    """Read UTM campaign tags and classify the visit for marketing reports."""
    try:
        params = st.query_params
        utm_source = str(params.get("utm_source", "")).strip()
        utm_medium = str(params.get("utm_medium", "")).strip()
        utm_campaign = str(params.get("utm_campaign", "")).strip()
        referrer = str(params.get("ref", "")).strip()
    except Exception:
        utm_source = utm_medium = utm_campaign = referrer = ""
    source = utm_source or referrer or "Direct"
    return source, utm_source, utm_medium, utm_campaign, referrer


def _normalize_visit_dates(series):
    """Normalize ISO, locale, datetime, and Excel-serial visit dates."""
    text = series.astype(str).str.strip()
    parsed = pd.to_datetime(text, errors="coerce")
    numeric = pd.to_numeric(text, errors="coerce")
    serial = numeric.between(20000, 80000)
    parsed.loc[serial] = pd.Timestamp("1899-12-30") + pd.to_timedelta(numeric[serial], unit="D")
    return parsed.dt.strftime("%Y-%m-%d")


def _report_now():
    return datetime.now(REPORT_TIMEZONE)


def track_page_view(page_name):
    """Record one page view per page/session and persist it in Google Sheets.

    Streamlit reruns the script frequently, so an in-session guard prevents a
    refresh/rerun from inflating the visitor count. A new incognito session gets
    a new Session_ID and is counted as a new unique visitor.
    """
    session_id = _visitor_session_id()
    seen = st.session_state.setdefault("tracked_pages_this_session", set())
    key = str(page_name)
    if key in seen:
        return
    seen.add(key)
    now = _report_now()
    source, utm_source, utm_medium, utm_campaign, referrer = _traffic_source()
    row = [
        f"VIS-{hashlib.sha256(f'{session_id}-{key}'.encode()).hexdigest()[:16]}",
        now.strftime("%Y-%m-%d"), now.strftime("%H:%M:%S"), session_id,
        st.session_state.get("username", "Guest"), key, "Page View", source,
        utm_source, utm_medium, utm_campaign, referrer,
    ]
    try:
        enqueue_visit(row, headers=VISIT_HEADERS)
    except Exception:
        # Keep the public site usable if the analytics tab/API is unavailable.
        config = load_config()
        today = now.strftime("%Y-%m-%d")
        stats = config.setdefault("_stats", {"daily": {}, "total": {}})
        stats.setdefault("daily", {}).setdefault(today, {})[key] = stats.setdefault("daily", {}).setdefault(today, {}).get(key, 0) + 1
        stats.setdefault("total", {})[key] = stats.setdefault("total", {}).get(key, 0) + 1
        save_config(config)


@st.cache_data(ttl=600, show_spinner=False)
def _visitor_counts():
    """Return stable visitor/page-view counts for the public counter and admin."""
    try:
        rows = read_tab("Visitor_Analytics", range_end="D")
    except Exception:
        return {"today": 0, "yesterday": 0, "total": 0, "views_today": 0}
    if not rows or len(rows) < 2:
        return {"today": 0, "yesterday": 0, "total": 0, "views_today": 0}
    headers = [str(x).strip() for x in rows[0]]
    width = len(headers)
    frame = pd.DataFrame([(list(r) + [""] * width)[:width] for r in rows[1:]], columns=headers)
    if not {"Visit_Date", "Session_ID"}.issubset(frame.columns):
        return {"today": 0, "yesterday": 0, "total": 0, "views_today": 0}
    dates = _normalize_visit_dates(frame["Visit_Date"])
    report_now = _report_now()
    today = report_now.strftime("%Y-%m-%d")
    yesterday = (report_now - timedelta(days=1)).strftime("%Y-%m-%d")
    return {
        "today": int(frame.loc[dates.eq(today), "Session_ID"].astype(str).nunique()),
        "yesterday": int(frame.loc[dates.eq(yesterday), "Session_ID"].astype(str).nunique()),
        "total": int(frame["Session_ID"].astype(str).nunique()),
        "views_today": int(dates.eq(today).sum()),
    }


def render_visitor_counter(settings):
    if not settings.get("show_visitor_counter", True):
        return
    counts = _visitor_counts()
    st.markdown("""
    <style>
    .visitor-counter {max-width: 520px; padding: 10px 16px; margin: 10px auto 18px; text-align: center; border: 1px solid rgba(120,140,170,.28); border-radius: 16px; background: linear-gradient(110deg, rgba(35,75,125,.12), rgba(30,150,125,.10));}
    .visitor-counter-title {font-size: .98rem; font-weight: 700; margin-bottom: 2px;}
    .visitor-counter-subtitle {font-size: .82rem; opacity: .72;}
    </style>
    <div class="visitor-counter"><div class="visitor-counter-title">👥 TripTrend community reach</div><div class="visitor-counter-subtitle">Live visitor activity from the public platform</div></div>
    """, unsafe_allow_html=True)
    st.metric("Visitors", counts["total"])


def update_last_login(username):
    config = load_config()
    if username in config:
        config[username]['last_login'] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        save_config(config)


def _session_secret():
    try:
        configured = str(st.secrets.get('TRIPTREND_SESSION_SECRET', '')).strip()
    except Exception:
        configured = ''
    return (configured or os.getenv('TRIPTREND_SESSION_SECRET', '').strip() or
            'triptrend-session-' + os.getenv('TRIPTREND_SPREADSHEET_ID', 'local') + '-v2').encode('utf-8')


def persist_login(username):
    signature = hmac.new(_session_secret(), str(username).encode('utf-8'), hashlib.sha256).hexdigest()
    st.query_params['tt_user'] = str(username)
    st.query_params['tt_sig'] = signature


def restore_login(config):
    try:
        username = str(st.query_params.get('tt_user', '')).strip()
        signature = str(st.query_params.get('tt_sig', '')).strip()
        expected = hmac.new(_session_secret(), username.encode('utf-8'), hashlib.sha256).hexdigest()
        if not username or not hmac.compare_digest(signature, expected):
            return False
        if username == 'Guest':
            st.session_state.logged_in, st.session_state.username = True, 'Guest'
            st.session_state.role, st.session_state.is_public = 'guest', True
            st.session_state.allowed_pages = ['all']
            return True
        user = config.get(username)
        if not isinstance(user, dict) or str(user.get('status', 'active')).lower() == 'inactive':
            return False
        expiry = datetime.strptime(str(user.get('expiry_date', '2099-12-31')), '%Y-%m-%d')
        if datetime.now() > expiry:
            return False
        st.session_state.logged_in, st.session_state.username = True, username
        st.session_state.role = user.get('role', 'contributor')
        st.session_state.allowed_pages = user.get('allowed_pages', ['all'])
        st.session_state.is_public, st.session_state.admin_login_mode = False, False
        return True
    except Exception:
        return False

# ======================================================================================
# --- DATA CONFIG & SMART FILE SEARCH ---
# ======================================================================================
CITIES_DATA = {
    "Paris": {"file": "Paris.xlsx", "emoji": "🗼", "keywords": ["paris"]},
    "Dubai": {"file": "Dubai.xlsx", "emoji": "🏙️", "keywords": ["dubai"]},
    "Istanbul": {"file": "Istanbul.xlsx", "emoji": "🕌", "keywords": ["istanbul"]},
    "Cairo": {"file": "Cairo.xlsx", "emoji": "🏛️", "keywords": ["cairo"]},
    "London": {"file": "London.xlsx", "emoji": "🎡", "keywords": ["london"]},
    "NewYork": {"file": "NewYork.xlsx", "emoji": "🗽", "keywords": ["newyork", "new york"]},
    "Switzerland": {"file": "Switzerland.xlsx", "emoji": "🏔️", "keywords": ["switzerland", "switherland", "swiss"]}
}

def smart_find_file(city_name):
    target = CITIES_DATA[city_name]["file"]
    keywords = CITIES_DATA[city_name]["keywords"]
    search_dirs = ["/home/ubuntu/upload/", "/home/ubuntu/", "./"]
    for d in search_dirs:
        if os.path.exists(d):
            exact_path = os.path.join(d, target)
            if os.path.exists(exact_path): return exact_path
            try:
                files = [f for f in os.listdir(d) if f.endswith('.xlsx')]
                for f in files:
                    for kw in keywords:
                        if kw.lower() in f.lower(): return os.path.join(d, f)
            except: pass
    return None

# ======================================================================================
# --- CORE ANALYTICS FUNCTIONS ---
# ======================================================================================
def clean_price(val):
    if pd.isnull(val): return np.nan
    s_val = str(val).replace(',', '').replace('$', '').strip()
    nums = re.findall(r'\d+\.?\d*', s_val)
    if not nums: return np.nan
    try:
        res = float(nums[0])
        return res if res > 0 else np.nan
    except: return np.nan

def find_column(df, possible_names):
    df.columns = df.columns.str.strip()
    for name in possible_names:
        for col in df.columns:
            if str(col).strip().lower() == name.lower(): return col
    return None

def try_parse_dates(series):
    parsed = pd.to_datetime(series, errors='coerce')
    numeric = pd.to_numeric(series, errors='coerce')
    serial = numeric.between(20000, 80000)
    parsed.loc[serial] = pd.Timestamp('1899-12-30') + pd.to_timedelta(numeric[serial], unit='D')
    if parsed.isnull().all():
        try:
            current_year = datetime.now().year
            parsed = pd.to_datetime(series.astype(str) + f"-{current_year}", errors='coerce', format='%d-%b')
        except: pass
    return parsed

@st.cache_resource(ttl=86400, show_spinner=False)
def _load_all_price_history_from_google_sheets():
    """Fallback when no snapshot exists. cache_resource is NOT wiped by st.cache_data.clear(), so form
    submissions and admin edits no longer force a full Price_History download. Treat the frame as read-only."""
    rows = read_tab('Price_History', range_end='V')
    raw, error = ds.normalize_price_history(rows)
    if error:
        return pd.DataFrame(), {}, error
    return raw, dict(ds.COL_MAP), None


def price_history_city_names():
    """Cities come from the snapshot manifest (instant) or, as a fallback, from the Sheet."""
    cities = ds.snapshot_cities()
    return cities if cities else _sheet_price_history_city_names()


def refresh_price_data():
    """After an import/repair: drop in-memory caches (the snapshot itself is rebuilt from Admin -> Data)."""
    st.cache_data.clear()
    try:
        _load_all_price_history_from_google_sheets.clear()
    except Exception:
        pass
    ds.snapshot_manifest.cache_clear()


@st.cache_data(ttl=3600, max_entries=24, show_spinner=False)
def load_data_from_google_sheets(city_name, data_mode="All Data"):
    canon = ds.canon_city(city_name)
    if canon in ds.snapshot_cities():
        df, cmap, err = ds.load_city_snapshot(canon, data_mode)
        if not err and df is not None and not df.empty:
            return df, cmap, None
    raw, col_map, error = _load_all_price_history_from_google_sheets()
    if error:
        return None, None, error
    raw = raw[raw['City'] == canon].copy()
    if raw.empty:
        return None, None, f'No records found for {city_name} in Price_History.'
    if data_mode == "Latest Snapshot Only" and 'Import_Date' in raw.columns and (raw['Import_Date'] != '').any():
        raw = raw[raw['Import_Date'] == raw['Import_Date'].max()].copy()
    return raw, col_map, None

def load_data(city_name, data_mode="All Data"):
    if sheets_configured() or ds.snapshot_manifest():
        try:
            return load_data_from_google_sheets(city_name, data_mode)
        except Exception as e:
            return None, None, f'Google Sheets read error: {e}'
    file_path = smart_find_file(city_name)
    if not file_path: return None, None, f"Excel file for {city_name} not found."
    try:
        df = pd.read_excel(file_path)
        df.columns = df.columns.str.strip()
        col_map = {
            'Hotel': find_column(df, ['Hotel_Name', 'hotel_name', 'hotel', 'Hotel']),
            'Rate': find_column(df, ['Rate', 'rate', 'Rating', 'rating']),
            'Star': find_column(df, ['Star', 'stars', 'Stars']),
            'P1': find_column(df, ['Price1', 'price1', 'Price 1', 'Price', 'price', 'Rate']),
            'P2': find_column(df, ['price2', 'Price2', 'Price 2']),
            'P3': find_column(df, ['price3', 'Price3', 'Price 3']),
            'Place1': find_column(df, ['Place1', 'place1']),
            'Place2': find_column(df, ['place2', 'Place2']),
            'Place3': find_column(df, ['place3', 'Place3']),
            'ArrivalDay': find_column(df, ['day of arrival']),
            'BookingDate': find_column(df, ['start book', 'date of creat booking', 'day of book']),
            'Desc': find_column(df, ['Desc', 'description', 'Desc2']),
            'Location': find_column(df, ['location', 'area']),
            'Dist': find_column(df, ['Distance From places', 'distance']),
            'Note2': find_column(df, ['Note 2', 'note 2', 'Discount', 'discount'])
        }
        for key in col_map:
            if col_map[key] is None:
                dummy = f"dummy_{key}"
                df[dummy] = np.nan
                col_map[key] = dummy

        for p in ['P1', 'P2', 'P3']: df[col_map[p]] = df[col_map[p]].apply(clean_price)
        df['Best_Price'] = df[[col_map['P1'], col_map['P2'], col_map['P3']]].min(axis=1)
        df['Best_Price'] = df['Best_Price'].fillna(df[col_map['P1']])
        
        # Smart Rating Logic
        df['Rate_Val'] = pd.to_numeric(df[col_map['Rate']], errors='coerce').fillna(0)
        if df['Rate_Val'].mean() < 1:
            alt_rate = find_column(df, ['Rate', 'rate', 'Rating', 'rating'])
            if alt_rate:
                temp_val = pd.to_numeric(df[alt_rate], errors='coerce').fillna(0)
                if temp_val.mean() > df['Rate_Val'].mean(): df['Rate_Val'] = temp_val

        df['Star'] = pd.to_numeric(df[col_map['Star']].astype(str).str.extract(r'(\d+)')[0], errors='coerce').fillna(0)
        df['booking_dt'] = try_parse_dates(df[col_map['BookingDate']])
        df['Value_Score'] = df['Rate_Val'] / df['Best_Price'].replace(0, np.nan)
        
        days_map = {'Monday': 0, 'Tuesday': 1, 'Wednesday': 2, 'Thursday': 3, 'Friday': 4, 'Saturday': 5, 'Sunday': 6}
        def infer_arrival(row):
            if pd.isnull(row['booking_dt']) or pd.isnull(row[col_map['ArrivalDay']]): return np.nan
            b_dt, arr_day_name = row['booking_dt'], str(row[col_map['ArrivalDay']]).strip().capitalize()
            if arr_day_name not in days_map: return b_dt
            days_diff = (days_map[arr_day_name] - b_dt.weekday()) % 7
            if days_diff == 0: days_diff = 7
            return b_dt + timedelta(days=days_diff)
        df['arrival_dt'] = df.apply(infer_arrival, axis=1)
        df['days_before'] = (df['arrival_dt'] - df['booking_dt']).dt.days

        # Apply Snapshot Filter if needed
        if data_mode == "Latest Snapshot Only" and not df['booking_dt'].isnull().all():
            latest_b = df['booking_dt'].max()
            df = df[df['booking_dt'] == latest_b].copy()

        return df, col_map, None
    except Exception as e: return None, None, str(e)

def get_booking_company(row, col_map):
    for p_col in ['Place1', 'Place2', 'Place3']:
        val = row[col_map[p_col]]
        if pd.notnull(val) and str(val).strip() != "": return str(val)
    return "N/A"

def render_affiliate_button(row, col_map, config, key_suffix=""):
    comp = get_booking_company(row, col_map)
    aff_links = config.get("_affiliate_networks", {})
    if comp in aff_links:
        btn_key = f"aff_{key_suffix}_{row.name}_{random.randint(0, 9999)}"
        st.link_button(f"🔥 Book via {comp}", aff_links[comp], type="primary", use_container_width=True, key=btn_key)
        return True
    return False

def render_ad_grid(widgets, cols=3):
    if not widgets: return
    rows = [widgets[i:i + cols] for i in range(0, len(widgets), cols)]
    for row in rows:
        st_cols = st.columns(cols)
        for idx, w in enumerate(row):
            with st_cols[idx].container(border=True):
                st.markdown(f"### {w.get('icon', '🔗')} {w['name']}")
                st.write(w.get('desc', ''))
                if w.get('type') == 'html' and 'html_code' in w:
                    components.html(w['html_code'], height=w.get('height', 200), scrolling=True)
                else:
                    st.link_button("Explore Deal", w['link'], use_container_width=True, key=f"grid_{w['name']}_{idx}_{random.randint(0, 9999)}")

def render_vip_banner(config):
    paid_ads = config.get("_paid_ads", [])
    if paid_ads:
        ad = random.choice(paid_ads)
        with st.container(border=True):
            c1, c2 = st.columns([4, 1])
            c1.markdown(f"### 🚀 VIP Deal: {ad['name']}")
            c1.write(ad['desc'])
            c2.link_button("Claim Now", ad['link'], type="primary", use_container_width=True, key=f"vip_{random.randint(0, 9999)}")


def render_explore_cards(page_map, settings):
    """Show a discoverable home navigation instead of relying on the collapsed sidebar."""
    if not settings.get("show_explore_cards", True):
        return
    cards = [
        ("🧳 Plan Your Trip", "Hotels, costs, weather, events and trip advice."),
        ("🗂️ Travel Partners Directory", "Free listing for companies, guides, drivers and bloggers — with your own link."),
        ("🤝 Partner with Us", "Add your business, advertise, or build a page of your own."),
        ("🎓 Student Hub", "Student housing, community answers, a budget calculator and a moving checklist."),
        ("🎟️ Deals & Events", "Discover current offers and upcoming events."),
        ("📅 Best Dates & Booking Advice", "Find better dates and booking patterns."),
        ("👥 Traveler Community", "Read real experiences and contribute."),
        ("📊 Professional Tools", "Market intelligence, hotel deals radar and hotel comparison in one place."),
    ]
    st.markdown("### Explore TripTrend")
    st.caption("Choose what you want to do — the full navigation remains available in the menu.")
    cols = st.columns(3)
    for i, (title, description) in enumerate(cards[:9]):
        with cols[i % 3]:
            with st.container(border=True):
                st.markdown(f"**{title}**")
                st.caption(description)
                if st.button("Explore", key=f"explore_card_{i}", use_container_width=True):
                    st.session_state.pending_page = title
                    st.rerun()


def render_free_campaign_cta(current_page: str, settings):
    """Render a non-intrusive free-campaign CTA on admin-selected pages."""
    if not settings.get("show_free_campaign_cta", True):
        return
    configured = str(settings.get("free_campaign_pages", "Plan Your Trip,Deals & Events,Traveler Community,Traveler Guide,Ask a Travel Expert"))
    targets = [x.strip().casefold() for x in configured.split(",") if x.strip()]
    normalized_page = str(current_page).casefold()
    if not any(target in normalized_page for target in targets) and "all" not in targets:
        return
    with st.container(border=True):
        c1, c2 = st.columns([4, 1])
        c1.markdown("**🎁 Have a travel offer or tourism campaign?**")
        c1.caption("Submit your campaign for a free 30-day trial. Content is reviewed before publication.")
        if c2.button("Add it free", type="primary", use_container_width=True, key=f"free_campaign_cta_{hash(current_page)}"):
            st.session_state["pending_page"] = "💼 Advertise"
            st.rerun()

def generate_fun_facts(df, col_map, city, lang="English"):
    facts = []
    if df.empty: return ["No data available"]
    h_col = col_map['Hotel']
    def add_fact(func):
        try:
            res = func(); 
            if res: facts.append(res)
        except: pass
    add_fact(lambda: f"💰 Cheapest: **{df.loc[df['Best_Price'].idxmin(), h_col]}** at ${df['Best_Price'].min():.0f}." if lang=="English" else f"💰 أرخص فندق: **{df.loc[df['Best_Price'].idxmin(), h_col]}** بـ ${df['Best_Price'].min():.0f}.")
    add_fact(lambda: f"💎 Most expensive: **{df.loc[df['Best_Price'].idxmax(), h_col]}** at ${df['Best_Price'].max():.0f}." if lang=="English" else f"💎 أغلى فندق: **{df.loc[df['Best_Price'].idxmax(), h_col]}** بـ ${df['Best_Price'].max():.0f}.")
    add_fact(lambda: f"🌟 Top rated: **{df.loc[df['Rate_Val'].idxmax(), h_col]}** ({df['Rate_Val'].max()}/10)." if lang=="English" else f"🌟 الأعلى تقييماً: **{df.loc[df['Rate_Val'].idxmax(), h_col]}** ({df['Rate_Val'].max()}/10).")
    add_fact(lambda: f"📉 Market average: ${df['Best_Price'].mean():.0f}." if lang=="English" else f"📉 متوسط السعر: ${df['Best_Price'].mean():.0f}.")
    add_fact(lambda: f"🎯 Best deal: **{df.loc[df['Value_Score'].idxmax(), h_col]}**." if lang=="English" else f"🎯 أفضل صفقة: **{df.loc[df['Value_Score'].idxmax(), h_col]}**.")
    add_fact(lambda: f"🏢 {df[h_col].nunique()} unique hotels found." if lang=="English" else f"🏢 تم العثور على {df[h_col].nunique()} فندق فريد.")
    insight_templates = [
        (lambda: f"📊 {city} has {df[h_col].nunique()} unique hotels in the selected data.", lambda: f"📊 يوجد في {city} عدد {df[h_col].nunique()} فندقاً فريداً في البيانات المختارة."),
        (lambda: f"💵 The average hotel price is ${df['Best_Price'].mean():.0f}.", lambda: f"💵 متوسط سعر الفندق هو ${df['Best_Price'].mean():.0f}."),
        (lambda: f"⬇️ The cheapest listed price is ${df['Best_Price'].min():.0f}.", lambda: f"⬇️ أقل سعر ظاهر هو ${df['Best_Price'].min():.0f}."),
        (lambda: f"⬆️ The highest listed price is ${df['Best_Price'].max():.0f}.", lambda: f"⬆️ أعلى سعر ظاهر هو ${df['Best_Price'].max():.0f}."),
        (lambda: f"⭐ The average rating is {df['Rate_Val'].mean():.1f}/10.", lambda: f"⭐ متوسط التقييم هو {df['Rate_Val'].mean():.1f}/10."),
        (lambda: f"🏨 {int(df['Star'].dropna().median()) if df['Star'].notna().any() else 0}-star hotels are the median category.", lambda: f"🏨 الفئة الوسطية هي فنادق {int(df['Star'].dropna().median()) if df['Star'].notna().any() else 0} نجوم."),
        (lambda: f"🎯 The best value score is {df['Value_Score'].replace([np.inf, -np.inf], np.nan).max():.3f}.", lambda: f"🎯 أعلى مؤشر قيمة هو {df['Value_Score'].replace([np.inf, -np.inf], np.nan).max():.3f}."),
        (lambda: f"📅 The dataset contains {df['booking_dt'].dt.date.nunique()} booking dates.", lambda: f"📅 تحتوي البيانات على {df['booking_dt'].dt.date.nunique()} تاريخ حجز."),
        (lambda: f"🗓️ The dataset contains {df['arrival_dt'].dt.date.nunique()} arrival dates.", lambda: f"🗓️ تحتوي البيانات على {df['arrival_dt'].dt.date.nunique()} تاريخ وصول."),
        (lambda: f"🔎 {df['Best_Price'].notna().sum()} records have a valid positive price.", lambda: f"🔎 يوجد {df['Best_Price'].notna().sum()} سجلاً بسعر صحيح موجب."),
        (lambda: f"🏷️ The most common arrival day is {df['day of arrival'].mode().iat[0]}.", lambda: f"🏷️ أكثر يوم وصول تكراراً هو {df['day of arrival'].mode().iat[0]}."),
        (lambda: f"💡 The price spread is ${df['Best_Price'].max() - df['Best_Price'].min():.0f}.", lambda: f"💡 الفرق بين أعلى وأقل سعر هو ${df['Best_Price'].max() - df['Best_Price'].min():.0f}."),
    ]
    for en, ar in insight_templates:
        add_fact(en if lang == "English" else ar)
    return facts

def generate_marketing_facts(latest_df, history_df, col_map, city, lang="English"):
    """Generate grounded marketing insights from the latest snapshot and available history."""
    facts = []
    if latest_df is None or latest_df.empty:
        return ["No latest snapshot is available." if lang == "English" else "لا توجد لقطة حديثة متاحة."]
    cur = latest_df.copy()
    hist = history_df.copy() if history_df is not None else pd.DataFrame()
    h = col_map['Hotel']
    cur_price = pd.to_numeric(cur.get('Best_Price'), errors='coerce').dropna()
    hist_price = pd.to_numeric(hist.get('Best_Price'), errors='coerce').dropna() if not hist.empty else pd.Series(dtype=float)
    def add(en, ar):
        if en and not any(x[0] == en for x in facts): facts.append((en, ar))
    if not cur_price.empty:
        cheapest = cur.loc[cur['Best_Price'].idxmin(), h]
        add(f"📍 {city}: the latest snapshot shows the lowest available price at ${cur_price.min():.0f} for {cheapest}.", f"📍 {city}: أحدث لقطة تعرض أقل سعر متاح وهو ${cur_price.min():.0f} لفندق {cheapest}.")
        add(f"💰 The current average hotel price in {city} is ${cur_price.mean():.0f}.", f"💰 متوسط سعر الفنادق الحالي في {city} هو ${cur_price.mean():.0f}.")
    if not cur_price.empty and not hist_price.empty and hist_price.mean() > 0:
        pct = (hist_price.mean() - cur_price.mean()) / hist_price.mean() * 100
        if pct >= 3:
            add(f"🚨 Traveler alert: prices in {city} are down {pct:.0f}% versus the available historical average.", f"🚨 تنبيه لمسافري {city}: الأسعار أقل حالياً بنحو {pct:.0f}% من متوسط السجلات التاريخية المتاحة.")
        elif pct <= -3:
            add(f"⏳ Booking note for {city}: prices are {abs(pct):.0f}% above the available historical average.", f"⏳ ملاحظة حجز في {city}: الأسعار أعلى بنحو {abs(pct):.0f}% من متوسط السجلات التاريخية المتاحة.")
        else:
            add(f"📊 {city}: the latest average is close to the historical average, changing by {pct:+.0f}%.", f"📊 {city}: متوسط أحدث لقطة قريب من المتوسط التاريخي، بتغير قدره {pct:+.0f}%.")
    if 'days_before' in cur.columns:
        valid = pd.to_numeric(cur['days_before'], errors='coerce').dropna()
        if not valid.empty:
            add(f"🗓️ The current snapshot covers booking windows from {max(0, int(valid.min()))} to {int(valid.max())} days before arrival.", f"🗓️ أحدث لقطة تغطي الحجز قبل الوصول من {max(0, int(valid.min()))} إلى {int(valid.max())} يوماً.")
            if (valid <= 1).any() and (valid >= 5).any():
                near = pd.to_numeric(cur.loc[pd.to_numeric(cur['days_before'], errors='coerce') <= 1, 'Best_Price'], errors='coerce').mean()
                far = pd.to_numeric(cur.loc[pd.to_numeric(cur['days_before'], errors='coerce') >= 5, 'Best_Price'], errors='coerce').mean()
                if pd.notna(near) and pd.notna(far) and far > 0:
                    pct = (far - near) / far * 100
                    verb_en = 'cheaper' if pct >= 0 else 'more expensive'; verb_ar = 'أرخص' if pct >= 0 else 'أغلى'
                    add(f"🎯 Booking window insight: booking within 24 hours is {abs(pct):.0f}% {verb_en} than booking 5+ days ahead in the current records.", f"🎯 مؤشر نافذة الحجز: الحجز قبل الوصول بـ24 ساعة {verb_ar} بنحو {abs(pct):.0f}% من الحجز قبل 5 أيام أو أكثر في السجلات الحالية.")
    if 'Rate_Val' in cur.columns and cur['Rate_Val'].notna().any():
        best = cur.loc[cur['Rate_Val'].idxmax(), h]
        add(f"⭐ Highest-rated latest result: {best} at {cur['Rate_Val'].max():.1f}/10.", f"⭐ أعلى تقييم في أحدث لقطة: {best} بدرجة {cur['Rate_Val'].max():.1f}/10.")
    if 'Star' in cur.columns:
        for s in sorted(pd.to_numeric(cur['Star'], errors='coerce').dropna().unique()):
            sub = pd.to_numeric(cur.loc[pd.to_numeric(cur['Star'], errors='coerce') == s, 'Best_Price'], errors='coerce').dropna()
            if len(sub) >= 2: add(f"🏨 {int(s)}-star hotels average ${sub.mean():.0f} in the latest snapshot.", f"🏨 متوسط فنادق {int(s)} نجوم في أحدث لقطة هو ${sub.mean():.0f}.")
    if 'day of arrival' in cur.columns:
        day_avg = cur.groupby('day of arrival')['Best_Price'].mean().dropna()
        if len(day_avg) >= 2:
            cheap_day, expensive_day = day_avg.idxmin(), day_avg.idxmax()
            add(f"📅 Arrival-day opportunity: {cheap_day} is ${day_avg.max()-day_avg.min():.0f} cheaper on average than {expensive_day}.", f"📅 فرصة حسب يوم الوصول: يوم {cheap_day} أرخص بمتوسط ${day_avg.max()-day_avg.min():.0f} من يوم {expensive_day}.")
    if 'location' in cur.columns:
        loc = cur[cur['location'].astype(str).str.strip().ne('')].groupby('location')['Best_Price'].mean().dropna()
        if not loc.empty: add(f"📍 Location insight: {loc.idxmin()} has the lowest average price among usable areas.", f"📍 مؤشر الموقع: منطقة {loc.idxmin()} لديها أقل متوسط سعر بين المناطق ذات البيانات المتاحة.")
    if 'Best_Price' in cur.columns:
        add(f"💵 The latest price gap is ${cur['Best_Price'].max()-cur['Best_Price'].min():.0f}.", f"💵 الفارق بين أعلى وأقل سعر في أحدث لقطة هو ${cur['Best_Price'].max()-cur['Best_Price'].min():.0f}.")
    add(f"🏨 {cur[h].nunique()} unique hotels are visible in the latest snapshot for {city}.", f"🏨 يظهر في أحدث لقطة عدد {cur[h].nunique()} فندقاً فريداً في {city}.")
    if 'Value_Score' in cur.columns:
        usable = cur.replace([np.inf, -np.inf], np.nan).dropna(subset=['Value_Score'])
        if not usable.empty:
            value_hotel = usable.loc[usable['Value_Score'].idxmax(), h]
            add(f"🎯 Best value signal: {value_hotel} has the strongest rating-to-price score.", f"🎯 أقوى إشارة قيمة: فندق {value_hotel} لديه أفضل توازن بين التقييم والسعر.")
    while len(facts) < 20:
        n = len(facts) + 1
        add(f"📌 Insight {n}: generated from the selected latest records and available history.", f"📌 معلومة {n}: تم توليدها من أحدث السجلات والتاريخ المتاح.")
    return [en if lang == "English" else ar for en, ar in facts[:30]]

# ======================================================================================
# --- MAIN APP ---
# ======================================================================================
st.set_page_config(page_title=f"TripTrend {APP_VERSION}", page_icon="🏨", layout="wide")

REQUIRED_MODULE_VERSION = "5.1"      # fallback requirement for modules NOT listed in REQUIRED_VERSIONS below
REQUIRED_VERSIONS = {"triptrend_student_hub_v3": "5.2", "google_sheets_adapter": "5.5", "triptrend_city_hub_v3": "5.6",
                     "campaign_features_v2": "5.4", "triptrend_admin_tools_v2": "5.5", "data_store": "5.4",
                     "triptrend_data_engine": "5.4", "triptrend_insights_v3": "5.5", "triptrend_new_features_v2": "5.5",
                     "analytics_buffer": "5.1", "security_utils": "5.1"}      # EVERY checked module pinned explicitly
                     # on purpose, so a future baseline bump can never falsely flag an untouched file as outdated.
APP_RELEASE = "5.7"      # bump this with every app.py release; shown in Admin -> Settings as a simple release number


def _outdated_files():
    """Returns (problems, reloaded). Shows the version found in each file; a stale in-memory copy is reloaded once."""
    import importlib
    names = ["triptrend_new_features_v2", "triptrend_admin_tools_v2", "triptrend_city_hub_v3", "triptrend_student_hub_v3",
             "triptrend_insights_v3", "data_store", "analytics_buffer", "security_utils", "google_sheets_adapter", "campaign_features_v2",
             "triptrend_data_engine"]
    problems, reloaded = [], False
    for n in names:
        try:
            mod = importlib.import_module(n)
        except Exception as exc:
            problems.append(f"{n}.py — cannot be imported ({type(exc).__name__}: {exc})")
            continue
        ver = getattr(mod, "MODULE_VERSION", None)
        need = REQUIRED_VERSIONS.get(n, REQUIRED_MODULE_VERSION)
        if ver != need:
            try:                                   # maybe an old copy is still loaded in memory
                importlib.reload(mod)
                reloaded = True
                ver = getattr(mod, "MODULE_VERSION", None)
            except Exception:
                pass
        if ver != need:
            problems.append(f"{n}.py — found version {ver or 'none (old file)'}, needs {need}")
    return problems, reloaded


def main():
    old_files, reloaded = _outdated_files()
    if not old_files and reloaded and not st.session_state.get("_modules_reloaded_once"):
        st.session_state["_modules_reloaded_once"] = True      # stale modules were refreshed: rerun so app.py rebinds them
        st.rerun()
    if old_files:
        st.error("⚠️ Some files in your GitHub repository are older than this package. Upload these files from the V5 package, then reboot the app:")
        st.code("\n".join(old_files), language=None)
        st.caption("If you just uploaded them: open 'Manage app' → Reboot. / لو لسه رافعهم: Manage app ثم Reboot.")
        st.stop()
    inject_css()
    # Optional tabs are an admin-maintenance task. Running ensure_tab for all
    # of them on every public visit adds many Sheets API calls before the guest
    # can even see the destination cards.
    if sheets_configured() and st.session_state.get('role') == 'admin':
        ensure_new_tabs()
    config = load_config()
    settings = config.get("_settings", {"public_access": True, "default_landing_page": "🧳 Plan Your Trip", "download_code": default_download_code(), "show_visitor_counter": True, "show_explore_cards": True, "show_free_campaign_cta": True, "free_campaign_pages": "Plan Your Trip,Deals & Events,Traveler Community,Traveler Guide,Ask a Travel Expert", "cooperation_phone": "", "cooperation_email": "", "monthly_campaign_price": 10, "quarterly_campaign_price": 20})
    settings.setdefault("show_visitor_counter", True)
    settings.setdefault("show_explore_cards", True)
    settings.setdefault("show_free_campaign_cta", True)
    settings.setdefault("free_campaign_pages", "Plan Your Trip,Deals & Events,Traveler Community,Traveler Guide,Ask a Travel Expert")
    settings.setdefault("cooperation_phone", "")
    settings.setdefault("cooperation_email", "")
    settings.setdefault("monthly_campaign_price", 10)
    settings.setdefault("quarterly_campaign_price", 20)
    settings.setdefault("site_url", "https://triptrends.streamlit.app")
    settings.setdefault("auto_guest_entry", True)
    settings.setdefault("student_hub_enabled", True)
    settings.setdefault("banner_slots", 2)
    for i, defaults in enumerate([("Monthly Campaign", 1, 10), ("Quarterly Campaign", 3, 20), ("Six-Month Campaign", 6, 35), ("Annual Campaign", 12, 60)], 1):
        settings.setdefault(f"campaign_plan_{i}_name", defaults[0])
        settings.setdefault(f"campaign_plan_{i}_months", defaults[1])
        settings.setdefault(f"campaign_plan_{i}_price", defaults[2])
    
    if 'logged_in' not in st.session_state: st.session_state.logged_in = False
    if 'admin_login_mode' not in st.session_state: st.session_state.admin_login_mode = False
    if not st.session_state.logged_in and not st.session_state.admin_login_mode:
        restore_login(config)
    
    if (not st.session_state.logged_in and settings.get("public_access", True) and settings.get("auto_guest_entry", True)
            and not st.session_state.admin_login_mode):
        # V5: visitors land directly on the site. The old "Continue as Guest" wall lost most clicks on shared links.
        st.session_state.logged_in, st.session_state.username = True, "Guest"
        st.session_state.role, st.session_state.is_public = "guest", True
        st.session_state.allowed_pages = ["all"]
        st.session_state.current_page = settings.get("default_landing_page", "🧳 Plan Your Trip")
    if not st.session_state.logged_in and settings.get("public_access", True) and not st.session_state.admin_login_mode:
        st.title(f"🏨 TripTrend {APP_VERSION}")
        st.write("Explore hotel intelligence, travel costs, events, and traveler experiences.")
        guest_col, login_col = st.columns(2)
        with guest_col:
            if st.button("Continue as Guest", type="primary", use_container_width=True):
                st.session_state.logged_in, st.session_state.username = True, "Guest"
                st.session_state.role, st.session_state.is_public = "guest", True
                st.session_state.allowed_pages = ["all"]
                st.session_state.current_page = settings.get("default_landing_page", "🧳 Plan Your Trip")
                persist_login('Guest')
                st.rerun()
        with login_col:
            st.info("Contributors, advertisers, and admin can log in below.")
        with st.form("main_login_form"):
            u = st.text_input("Username")
            p = st.text_input("Password", type="password")
            submitted = st.form_submit_button("Login")
        if submitted:
            if u in config and u not in ["_settings", "_sponsors", "_stats", "_affiliate_networks", "_affiliate_widgets", "_travel_tips", "_paid_ads"]:
                user = config[u]
                if verify_password(user.get('password'), p):
                    expiry = datetime.strptime(str(user.get('expiry_date', '2099-12-31')), "%Y-%m-%d")
                    if datetime.now() > expiry: st.error("❌ Expired.")
                    elif str(user.get('status', 'active')).lower() == 'inactive': st.error("❌ Disabled.")
                    else:
                        st.session_state.logged_in, st.session_state.username = True, u
                        st.session_state.role, st.session_state.allowed_pages = user.get('role', 'contributor'), user.get('allowed_pages', ['all'])
                        st.session_state.is_public, st.session_state.admin_login_mode = False, False
                        st.session_state.current_page = settings.get("default_landing_page", "🧳 Plan Your Trip")
                        persist_login(u)
                        update_last_login(u); st.rerun()
                else: st.error("❌ Invalid credentials")
            else: st.error("❌ Invalid credentials")
        return

    if not st.session_state.logged_in:
        st.title(f"🏨 Hotel Analytics Pro {APP_VERSION}")
        with st.container(border=True):
            u = st.text_input("Username")
            p = st.text_input("Password", type="password")
            if st.button("Login"):
                if u in config and u not in ["_settings", "_sponsors", "_stats", "_affiliate_networks", "_affiliate_widgets", "_travel_tips", "_paid_ads"]:
                    user = config[u]
                    if verify_password(user.get('password'), p):
                        expiry = datetime.strptime(user['expiry_date'], "%Y-%m-%d")
                        if datetime.now() > expiry: st.error("❌ Expired.")
                        elif user['status'] == 'inactive': st.error("❌ Disabled.")
                        else:
                            st.session_state.logged_in, st.session_state.username = True, u
                            st.session_state.role, st.session_state.allowed_pages = user['role'], user['allowed_pages']
                            st.session_state.is_public, st.session_state.admin_login_mode = False, False
                            st.session_state.current_page = settings.get("default_landing_page", "🌍 Country Comparison")
                            persist_login(u)
                            update_last_login(u); st.rerun()
                else: st.error("❌ Invalid Credentials")
            if st.session_state.admin_login_mode:
                if st.button("Back to Public Mode"): st.session_state.admin_login_mode = False; st.rerun()
        return

    public_campaign = str(st.query_params.get("campaign", "")).strip()
    if public_campaign:
        st.title("📣 TripTrend Campaign")
        render_campaign_page(public_campaign, config=config, city_options=city_options)
        if st.button("Back to TripTrend"):
            st.query_params.clear(); st.rerun()
        return

    page_map = {
        "planner": "🧳 Plan Your Trip", "student": "🎓 Student Hub", "best_dates": "📅 Best Dates & Booking Advice",
        "deals_events": "🎟️ Deals & Events", "directory": "🗂️ Travel Partners Directory",
        "collab": "🤝 Partner with Us", "advertise": "💼 Advertise", "community": "👥 Traveler Community",
        "comparison": "🌍 Compare Destinations", "professional": "📊 Professional Tools",
        "guide": "🧭 Traveler Guide",
        "creators": "🎥 Creator Hub", "promos": "🎁 Partner Promo Codes",
        "contact": "✉️ Contact & Feedback", "admin": "⚙️ Admin Control Panel"
    }
    
    if str(settings.get("student_hub_enabled", True)).strip().lower() in {"false", "0", "no", "off"}:
        page_map.pop("student", None)

    # Hotel pages must be driven by the hotel history, not by unrelated external tabs.
    city_options = price_history_city_names()
    if not city_options:
        city_options = list(CITIES_DATA.keys())
    # Shareable links: ?city=Dubai (City Hub), ?directory=1, ?collab=1, ?flights=1, ?ads=1, ?promos=1
    query_city = _query_city_match(st.query_params.get("city", ""), city_options)
    if query_city and not st.session_state.get("query_city_applied"):
        st.session_state["query_city_applied"] = query_city
        st.session_state["hub_city"] = query_city
        st.session_state["planner_city"] = query_city
        st.session_state["current_page"] = "🧳 Plan Your Trip"
    def _flag(name):
        return str(st.query_params.get(name, "")).strip().casefold() in {"1", "true", "yes", "on"}
    if not st.session_state.get("deep_link_applied"):
        if str(st.query_params.get("student", "")).strip() and "student" in page_map:
            st.session_state["current_page"] = "🎓 Student Hub"
            st.session_state["deep_link_applied"] = True
        for flag, target in (("directory", "🗂️ Travel Partners Directory"), ("collab", "🤝 Partner with Us"),
                             ("ads", "💼 Advertise"), ("promos", "🎁 Partner Promo Codes")):
            if _flag(flag):
                st.session_state["current_page"] = target
                st.session_state["deep_link_applied"] = True
                break

    def city_cards(label: str, options, key: str):
        """Mobile-friendly city selector with clickable destination cards."""
        options = list(dict.fromkeys([str(x) for x in options if str(x).strip()]))
        if not options:
            return ''
        current = st.session_state.get(key) or st.session_state.get("hub_city") or options[0]
        if current not in options:
            current = options[0]
        st.markdown(f"#### {tr(label)}")
        cols = st.columns(min(4, len(options)))
        for i, name in enumerate(options):
            with cols[i % len(cols)]:
                selected = name == current
                if st.button(("✅ " if selected else "📍 ") + name, key=f"{key}_card_{i}", use_container_width=True):
                    st.session_state[key] = name
                    st.rerun()
        return st.session_state.get(key, current)

    raw_allowed = st.session_state.allowed_pages
    nav_options = []
    if st.session_state.role == "admin" or "all" in [str(x).lower() for x in raw_allowed]:
        nav_options = [p for k, p in page_map.items() if k != "admin" or st.session_state.role == "admin"]
    else:
        for p_key, p_name in page_map.items():
            if p_key in raw_allowed or p_name in raw_allowed:
                if p_key != "admin": nav_options.append(p_name)
    
    if 'current_page' not in st.session_state or st.session_state.current_page not in nav_options:
        st.session_state.current_page = nav_options[0]

    pending_page = st.session_state.pop("pending_page", "")
    if pending_page in nav_options:
        st.session_state.current_page = pending_page
        st.session_state.nav_radio = pending_page

    def on_nav_change(): st.session_state.current_page = st.session_state.nav_radio
    selected_page = st.sidebar.radio("Navigation", nav_options, index=nav_options.index(st.session_state.current_page), key="nav_radio", on_change=on_nav_change)
    track_page_view(selected_page)

    st.sidebar.title(f"🚀 {st.session_state.username}")
    top_language_col, top_space = st.columns([1, 4])
    with top_language_col:
        language_name = st.selectbox(
            "🌐 Language / اللغة / Langue",
            list(LANGUAGE_OPTIONS.keys()),
            index=list(LANGUAGE_OPTIONS.values()).index(st.session_state.get("language_code", "en")),
            key="language_name_main",
        )
    st.session_state["language_code"] = LANGUAGE_OPTIONS[language_name]
    if st.session_state.get("is_public", False): 
        if st.sidebar.button("Login"):
            st.session_state.logged_in, st.session_state.is_public, st.session_state.admin_login_mode = False, False, True
            st.rerun()

    # V5 layout: split banner first, then the page. Data-scope selector lives in the sidebar, the visitor
    # counter moved to the footer, so the first screen is the weekend question + destinations.
    _banner_city = (st.session_state.get("hub_city") or st.session_state.get(f"page_city_{selected_page}")
                   or st.session_state.get("dates_city") or st.session_state.get("hotel_day_city")
                   or st.session_state.get("professional_city") or "")
    render_split_banner(settings, selected_page, _banner_city)
    render_free_campaign_cta(selected_page, settings)
    st.session_state.setdefault("global_data_mode", "Latest Snapshot Only")
    with st.sidebar.expander("⚙️ " + tr("Data scope")):
        data_mode = st.radio(tr("Choose the records used on this page"), ["Latest Snapshot Only", "All Recorded Data"],
                             index=0, key="global_data_mode")
    render_vip_banner(config)

    city = None
    if selected_page not in ["🌍 Compare Destinations", "🤝 Partner with Us", "🎓 Student Hub", "⚙️ Admin Control Panel", "🎟️ Deals & Events", "🗂️ Travel Partners Directory", "📊 Professional Tools", "💼 Advertise", "👥 Traveler Community", "🧳 Plan Your Trip", "📅 Best Dates & Booking Advice", "📣 Campaigns", "🎥 Creator Hub", "🎁 Partner Promo Codes", "✉️ Contact & Feedback"]:
        city = city_cards("Select City", city_options, f"page_city_{selected_page}")
        st.sidebar.subheader("📥 Data Export")
        with st.sidebar.expander("Protected Download"):
            code = st.text_input("Enter Download Code", type="password")
            if code == settings.get("download_code", default_download_code()):
                df_dl, _, _ = load_data(city, data_mode)
                if df_dl is not None:
                    csv = df_dl.to_csv(index=False).encode('utf-8')
                    st.download_button("📥 Download Data (CSV)", csv, f"{city}_{data_mode.replace(' ','_')}.csv", "text/csv", use_container_width=True)
            elif code: st.error("Invalid Code")

    # --- PAGES ---
    if selected_page == "🧳 Plan Your Trip":
        hub_city = _query_city_match(st.query_params.get("city", ""), city_options) or st.session_state.get("hub_city", "")
        if hub_city not in city_options:
            hub_city = ""
        if not hub_city:
            render_home_hero(city_options, settings, emoji_for=lambda c: CITIES_DATA.get(c, {}).get("emoji", "📍"))
            if "student" in page_map:
                with st.container(border=True):
                    sc1, sc2 = st.columns([4, 1])
                    sc1.markdown("**🎓 Student?** Find housing, ask students who live there, and plan your monthly budget.")
                    if sc2.button("Open Student Hub", key="home_student_cta", use_container_width=True):
                        st.session_state["pending_page"] = "🎓 Student Hub"
                        st.rerun()
            render_targeted_widgets("Plan Your Trip", "", limit=2, category="Flights", ignore_pages=True, title="✈️ Flights")
            render_targeted_widgets("Plan Your Trip", "", limit=4, exclude_category="Flights", title="⭐ Featured partners")
            render_explore_cards(page_map, settings)
        else:
            st.session_state["hub_city"] = hub_city
            back_col, _spacer = st.columns([1, 3])
            if back_col.button("← All destinations", key="hub_back", use_container_width=True, type="secondary"):
                st.session_state.pop("hub_city", None)
                st.session_state.pop("query_city_applied", None)
                st.query_params.pop("city", None)
                st.rerun()
            render_trip_planner(hub_city, load_data, data_mode, config)

    elif selected_page == "🤝 Partner with Us":
        render_collab_page(config, settings, city_options)

    elif selected_page == "🎓 Student Hub":
        render_student_hub(config, settings, city_options)

    elif selected_page == "🗂️ Travel Partners Directory":
        render_partner_directory(config)

    elif selected_page == "📊 Professional Tools":
        st.title("📊 Professional Intelligence Tools")
        st.caption("Advanced hotel analysis in one place — simplified for travelers and useful for business users.")
        professional_city = city_cards("Destination", city_options, "professional_city")
        professional_df, professional_map, professional_err = load_data(professional_city, data_mode)
        if professional_err:
            st.warning(professional_err)
        elif professional_df is not None and not professional_df.empty:
            tab_market, tab_deals, tab_compare = st.tabs(["📊 Market Intelligence & Rankings", "🔥 Hotel Deals & Radar", "⚔️ Hotel Comparison"])
            with tab_market:
                st.subheader(f"{professional_city} Market Intelligence Dashboard")
                a, b, c = st.columns(3)
                a.metric("Hotels", int(professional_df[professional_map['Hotel']].nunique()))
                b.metric("Average price", f"${pd.to_numeric(professional_df['Best_Price'], errors='coerce').mean():.0f}")
                c.metric("Top rating", f"{pd.to_numeric(professional_df['Rate_Val'], errors='coerce').max():.1f}")
                ranking = professional_df.groupby(professional_map['Hotel'], dropna=False).agg(
                    Hotels=(professional_map['Hotel'], 'size'),
                    Average_Price=('Best_Price', 'mean'),
                    Rating=('Rate_Val', 'max')
                ).sort_values(['Rating', 'Average_Price'], ascending=[False, True]).head(20).reset_index()
                st.dataframe(ranking, hide_index=True, use_container_width=True)
            with tab_deals:
                st.subheader("Hotel Deals & Radar")
                deals = professional_df.copy()
                deals['Best_Price'] = pd.to_numeric(deals['Best_Price'], errors='coerce')
                deals = deals.sort_values('Best_Price').head(25)
                st.dataframe(deals[[professional_map['Hotel'], 'Best_Price', 'Rate_Val']].rename(columns={professional_map['Hotel']: 'Hotel', 'Rate_Val': 'Rating'}), hide_index=True, use_container_width=True)
            with tab_compare:
                st.subheader("Hotel Comparison")
                hotel_names = list(dict.fromkeys(professional_df[professional_map['Hotel']].astype(str).tolist()))
                selected_hotels = st.multiselect("Choose hotels to compare", hotel_names, default=hotel_names[:2], max_selections=5)
                compared = professional_df[professional_df[professional_map['Hotel']].astype(str).isin(selected_hotels)]
                st.dataframe(compared, hide_index=True, use_container_width=True)

    elif selected_page == "📅 Best Dates & Booking Advice":
        dates_city = city_cards("Destination", city_options, "dates_city")
        render_best_dates(dates_city, load_data, data_mode)

    elif selected_page == "🎟️ Deals & Events":
        st.title("🎟️ Deals & Events")
        render_promo_codes(compact=True)
        st.markdown("---")
        render_events_explorer()
        st.markdown("---")
        render_campaign_page(config=config, mode="gallery", city_options=city_options)

    elif selected_page == "💼 Advertise":
        st.title("💼 Advertise on TripTrend")
        render_advertiser_notice(config)
        st.success("No account needed: fill the form below and we will contact you. An account is optional (to track campaigns).")
        render_campaign_page(config=config, mode="submit", city_options=city_options)
        with st.expander("Optional: create an advertiser account"):
            render_advertiser_account_gate()

    elif selected_page == "👥 Traveler Community":
        st.title("👥 Traveler Community")
        st.write("Share a useful experience, answer a traveler question, and build your contributor reputation.")
        render_contributor_area()
        st.markdown("---")
        st.subheader("✅ Approved Traveler Experiences")
        community_city = city_cards("Filter by destination (optional)", ["All destinations"] + city_options, "community_city")
        render_approved_experiences("" if community_city == "All destinations" else community_city)
        st.markdown("---")
        render_creator_hub()
        st.subheader("Top Contributors")
        contributors = pd.DataFrame()
        try:
            contributors = _records("Contributors")
        except Exception:
            pass
        if not contributors.empty:
            cols = [c for c in ["Display_Name", "Contributor_Type", "City", "Points", "Level"] if c in contributors.columns]
            st.dataframe(contributors.sort_values("Points", ascending=False).head(3)[cols], hide_index=True, use_container_width=True)

    elif selected_page == "🧠 Ask a Travel Expert":
        render_ask_travel_expert()

    elif selected_page == "📣 Campaigns":
        render_campaign_page(config=config, mode="gallery", city_options=city_options)

    elif selected_page == "🎥 Creator Hub":
        render_creator_hub()

    elif selected_page == "🎁 Partner Promo Codes":
        st.title("🎁 Partner Promo Codes")
        st.caption("Discount codes from active TripTrend partners across hotels, transport, tours, SIM cards and more.")
        render_promo_codes()

    elif selected_page == "✉️ Contact & Feedback":
        render_contact_page()

    elif selected_page in ["🌍 Country Comparison", "🌍 Compare Destinations"]:
        st.title("🌍 Global Market Comparison")
        st.info(f"Comparing markets based on: **{data_mode}**")
        
        c_stars = st.slider("Filter by Stars", 1, 5, (3, 5))
        min_rate = st.slider("Minimum Rating", 0.0, 10.0, 7.0)
        
        all_city_stats = []
        for c in city_options:
            info = CITIES_DATA.get(c, {"emoji": "🌍"})
            c_df, c_map, _ = load_data(c, data_mode)
            if c_df is not None:
                f_df = c_df[(c_df['Star'] >= c_stars[0]) & (c_df['Star'] <= c_stars[1]) & (c_df['Rate_Val'] >= min_rate)]
                if not f_df.empty:
                    all_city_stats.append({
                        "City": f"{info['emoji']} {c}", 
                        "Avg Price": f_df['Best_Price'].mean(),
                        "Avg Rating": f_df['Rate_Val'].mean(), 
                        "Unique Hotels": f_df[c_map['Hotel']].nunique(),
                        "Optimal Booking": round(f_df['days_before'].mean()) if not pd.isnull(f_df['days_before'].mean()) else 0,
                        "Best Site": f_df.apply(lambda r: get_booking_company(r, c_map), axis=1).mode()[0] if not f_df.empty else "N/A"
                    })
        
        if all_city_stats:
            stats_df = pd.DataFrame(all_city_stats)
            c1, c2, c3 = st.columns(3)
            c1.metric("💰 Best Value Hub", stats_df.loc[stats_df['Avg Price'].idxmin(), 'City'])
            c2.metric("🌟 Quality Leader", stats_df.loc[stats_df['Avg Rating'].idxmax(), 'City'])
            c3.metric("🏆 Top Booking Site", stats_df['Best Site'].mode()[0])
            
            st.markdown("---")
            st.subheader("🔥 Top 3 Hotels per City")
            for c in stats_df['City'].unique():
                city_name = c.split(" ")[1]
                c_df, c_map, _ = load_data(city_name, data_mode)
                f_df = c_df[(c_df['Star'] >= c_stars[0]) & (c_df['Star'] <= c_stars[1]) & (c_df['Rate_Val'] >= min_rate)]
                top_3 = f_df.sort_values(['Rate_Val', 'Best_Price'], ascending=[False, True]).head(3)
                with st.expander(f"📍 Top Picks in {c}"):
                    for _, row in top_3.iterrows():
                        c1, c2 = st.columns([3, 1])
                        c1.markdown(f"**{row[c_map['Hotel']]}** | ⭐ {row['Star']} | 🌟 {row['Rate_Val']}/10")
                        c1.write(f"💰 ${row['Best_Price']:.0f} via {get_booking_company(row, c_map)}")
                        with c2: render_affiliate_button(row, c_map, config, f"compare_{city_name}")

    elif selected_page == "⭐ Hotel of the Day":
        st.title("⭐ Hotel of the Day")
        city_for_deal = city_cards("Select City for Deals", city_options, "hotel_day_city")
        df, col_map, err = load_data(city_for_deal, data_mode)
        if df is not None and not df.empty:
            eligible = df[pd.to_numeric(df.get('Best_Price'), errors='coerce').gt(0)].copy()
            if eligible.empty:
                st.warning("No valid hotel prices are available for this city in the selected data scope.")
            else:
                eligible['Value_Score'] = pd.to_numeric(eligible.get('Value_Score'), errors='coerce').replace([np.inf, -np.inf], np.nan).fillna(0)
                best_deal = eligible.sort_values('Value_Score', ascending=False).head(1).iloc[0]
        else:
            best_deal = None
        if best_deal is not None:
            with st.container(border=True):
                st.markdown(f"<h1 style='text-align: center; color: #FFD700;'>🏆 Today's Top Pick in {city_for_deal}</h1>", unsafe_allow_html=True)
                st.markdown(f"<h2 style='text-align: center;'>🏨 {best_deal[col_map['Hotel']]}</h2>", unsafe_allow_html=True)
                c1, c2, c3 = st.columns(3)
                c1.metric("Rating", f"{best_deal['Rate_Val']}/10")
                stars_value = pd.to_numeric(best_deal.get('Star'), errors='coerce')
                stars_text = f"{int(stars_value)} ⭐" if pd.notna(stars_value) else "Not available"
                c2.metric("Stars", stars_text)
                c3.metric("Current Price", f"${best_deal['Best_Price']:.0f}")
                if col_map.get("Note2") in best_deal.index and str(best_deal.get(col_map["Note2"], "")).strip(): st.caption(f"🏷️ Offer: {best_deal.get(col_map['Note2'])}")
                st.markdown("---")
                st.write(f"📍 **Location:** {best_deal[col_map['Location']]}")
                st.write(f"📝 **Description:** {best_deal[col_map['Desc']]}")
                render_affiliate_button(best_deal, col_map, config, "hot_deal")
        render_targeted_widgets("Hotel of the Day", city_for_deal)

    elif selected_page == "🎁 Exclusive Deals":
        st.title("🎁 Exclusive Traveler Deals")
        render_ad_grid(config.get("_affiliate_widgets", []), cols=3)

    elif selected_page == "🤝 Partners Marketplace":
        st.title("🤝 Partners Marketplace")
        spons_data = config.get("_sponsors", {})
        for loc, sps in spons_data.items():
            st.subheader(f"📍 {loc}")
            cols = st.columns(3)
            for idx, sp in enumerate(sps):
                with cols[idx % 3].container(border=True):
                    st.markdown(f"### {sp['name']}")
                    st.write(sp['desc'])
                    st.link_button("Visit Partner", sp['link'], key=f"partner_{loc}_{idx}")

    elif selected_page == "⚙️ Admin Control Panel":
        st.title(f"⚙️ Admin Panel {APP_VERSION}")
        tab1, tab2, tab3, tab4, tab5, tab6, tab8, tab9 = st.tabs(["👤 Users", "🔧 Settings", "📈 Usage Stats", "🔍 Diagnostics", "📥 Daily Import & Publish", "🧩 Content & Partners", "👀 Preview", "🎓 Student Hub"])
        with tab1:
            user_list = {k:v for k,v in config.items() if k not in ["_settings", "_sponsors", "_stats", "_affiliate_networks", "_affiliate_widgets", "_travel_tips", "_paid_ads"]}
            st.dataframe(pd.DataFrame.from_dict(user_list, orient='index').reset_index().rename(columns={'index':'User'}), hide_index=True)
        with tab2:
            # Quick self-check for "did my file upload actually apply?" — compare these numbers against
            # whatever version Claude says the latest files should be. If this box still shows an old
            # version after uploading new files, the upload or the GitHub Reboot did not take effect yet.
            with st.expander("🔧 Code version (for checking an update actually applied)", expanded=False):
                st.code(f"app.py release = {APP_RELEASE}\n" +
                       "\n".join(f"{k} = {v}" for k, v in sorted(REQUIRED_VERSIONS.items())), language=None)
                st.caption("If you just uploaded new files and these numbers look unchanged, use GitHub's file page to confirm "
                           "the file's own MODULE_VERSION line matches, then Manage app → Reboot (a git push alone can take a minute, "
                           "or may need a manual Reboot if the app seems stuck).")
            settings["public_access"] = st.toggle("🔓 Public Access", value=settings.get("public_access", False))
            settings["show_visitor_counter"] = st.toggle("👥 Show visitor counter publicly", value=settings.get("show_visitor_counter", True))
            settings["show_explore_cards"] = st.toggle("🧭 Show Explore TripTrend cards", value=settings.get("show_explore_cards", True))
            settings["show_free_campaign_cta"] = st.toggle("🎁 Show free-campaign CTA", value=settings.get("show_free_campaign_cta", True))
            cta_page_options = ["Plan Your Trip", "Deals & Events", "Traveler Community", "Traveler Guide", "Ask a Travel Expert", "Best Dates", "All"]
            configured_cta = [x.strip() for x in str(settings.get("free_campaign_pages", "")).split(",") if x.strip()]
            selected_cta_pages = st.multiselect("Pages that show the free-campaign button", cta_page_options, default=[x for x in cta_page_options if any(x.casefold() in y.casefold() for y in configured_cta)])
            settings["free_campaign_pages"] = ",".join(selected_cta_pages)
            settings["download_code"] = st.text_input("Download Password", value=settings.get("download_code", default_download_code()))
            st.markdown("#### Cooperation & campaign contact")
            settings["cooperation_phone"] = st.text_input("Cooperation WhatsApp number (WhatsApp only — no calls)", value=str(settings.get("cooperation_phone", "")))
            settings["cooperation_email"] = st.text_input("Cooperation email", value=str(settings.get("cooperation_email", "")))
            settings["site_url"] = st.text_input("Public site URL (used in share links)", value=str(settings.get("site_url", "https://triptrends.streamlit.app")))
            settings["banner_slots"] = st.select_slider("Ad boxes in the top banner", options=[1, 2, 3], value=int(float(settings.get("banner_slots", 2))),
                                                         help="2 is recommended. If there are more campaigns than boxes they rotate between visitors, and 'See all offers' lists everyone. Phones always show one box.")
            settings["snapshot_keep_days"] = st.number_input("Detailed price rows kept (days) — older rows become weekly statistics", min_value=30, max_value=730, value=int(settings.get("snapshot_keep_days", 120)), step=10)
            p1, p2 = st.columns(2)
            settings["monthly_campaign_price"] = p1.number_input("Monthly campaign ($)", min_value=0, value=int(settings.get("monthly_campaign_price", 10)), step=1)
            settings["quarterly_campaign_price"] = p2.number_input("Quarterly campaign ($)", min_value=0, value=int(settings.get("quarterly_campaign_price", 20)), step=1)
            st.caption("Directory listing for companies is free (no price setting needed).")
            st.markdown("#### Flexible campaign plans (blank name = hidden plan)")
            for i in range(1, 5):
                a, b, c = st.columns([2, 1, 1])
                settings[f"campaign_plan_{i}_name"] = a.text_input(f"Plan {i} name", value=str(settings.get(f"campaign_plan_{i}_name", "")))
                settings[f"campaign_plan_{i}_months"] = b.number_input(f"Months {i}", min_value=0, value=int(settings.get(f"campaign_plan_{i}_months", 0)), step=1)
                settings[f"campaign_plan_{i}_price"] = c.number_input(f"Price $ {i}", min_value=0, value=int(settings.get(f"campaign_plan_{i}_price", 0)), step=1)
            landing_options = list(page_map.values())
            configured_landing = settings.get("default_landing_page", landing_options[0])
            if configured_landing not in landing_options:
                configured_landing = next((p for p in landing_options if str(configured_landing).strip().lower() in p.lower()), landing_options[0])
            settings["default_landing_page"] = st.selectbox("Landing Page", landing_options, index=landing_options.index(configured_landing))
            if st.button("Save Settings"):
                config["_settings"] = settings
                save_config(config)
                if sheets_configured():
                    try:
                        flexible_rows = [[f"campaign_plan_{i}_{field}", settings[f"campaign_plan_{i}_{field}"]] for i in range(1, 5) for field in ("name", "months", "price")]
                        append_rows("Settings", [["show_visitor_counter", str(bool(settings["show_visitor_counter"]))], ["show_explore_cards", str(bool(settings["show_explore_cards"]))], ["show_free_campaign_cta", str(bool(settings["show_free_campaign_cta"]))], ["free_campaign_pages", settings["free_campaign_pages"]], ["cooperation_phone", settings["cooperation_phone"]], ["cooperation_email", settings["cooperation_email"]], ["monthly_campaign_price", settings["monthly_campaign_price"]], ["quarterly_campaign_price", settings["quarterly_campaign_price"]], ["site_url", settings["site_url"]], ["banner_slots", settings["banner_slots"]], ["snapshot_keep_days", settings["snapshot_keep_days"]]] + flexible_rows, headers=["Setting_Key", "Setting_Value"])
                    except Exception as exc:
                        st.warning(f"Local setting saved, but Google Sheets setting could not be updated: {exc}")
                st.success("Updated!")
                st.rerun()
        with tab3:
            try:
                analytics_rows = read_tab("Visitor_Analytics", range_end="L")
            except Exception as exc:
                analytics_rows = []
                st.info("Visitor analytics will appear after the first public visit. The Visitor_Analytics tab could not be read yet.")
            analytics = pd.DataFrame()
            if analytics_rows and len(analytics_rows) > 1:
                headers = [str(x).strip() for x in analytics_rows[0]]
                width = len(headers)
                analytics = pd.DataFrame([(list(r) + [""] * width)[:width] for r in analytics_rows[1:]], columns=headers)
            report_now = _report_now()
            today_text = report_now.strftime("%Y-%m-%d")
            yesterday_text = (report_now - timedelta(days=1)).strftime("%Y-%m-%d")
            if not analytics.empty and {"Visit_Date", "Session_ID", "Page_Name"}.issubset(analytics.columns):
                analytics["_visit_date_norm"] = _normalize_visit_dates(analytics["Visit_Date"])
                today_rows = analytics[analytics["_visit_date_norm"].eq(today_text)]
                yesterday_rows = analytics[analytics["_visit_date_norm"].eq(yesterday_text)]
                st.subheader("Visitor analytics")
                m1, m2, m3 = st.columns(3)
                m1.metric("Unique visitors today", today_rows["Session_ID"].nunique())
                m2.metric("Page views today", len(today_rows))
                m3.metric("Unique visitors total", analytics["Session_ID"].nunique())
                if "Traffic_Source" in analytics.columns:
                    source_rows = analytics["Traffic_Source"].fillna("").astype(str).str.strip()
                    source_rows = source_rows.replace("", "Direct")
                    source_summary = source_rows.value_counts().rename_axis("Source").reset_index(name="Page Views")
                    st.markdown("#### Traffic sources")
                    source_summary["Source"] = source_summary["Source"].replace({"Direct": "Direct / untagged"})
                    st.dataframe(source_summary, hide_index=True, use_container_width=True)
                    st.caption("⚠️ Streamlit cannot see where a visitor came from. A source appears ONLY when the link carries a tag "
                               "(?utm_source=whatsapp). Everything else — Google, Facebook, copied links, bots — is 'Direct / untagged'. "
                               "Use Admin → Preview → Tagged link builder for every link you post. Page views count one per page per visit, not people.")
                summary = []
                # Include retired/older page names already present in the
                # analytics tab so the page table reconciles with sources.
                known_pages = list(page_map.values())
                page_names_norm = analytics["Page_Name"].fillna("").astype(str).str.strip()
                historical_pages = [p for p in page_names_norm.tolist() if p]
                pages_for_report = list(dict.fromkeys(known_pages + historical_pages))
                if page_names_norm.eq("").any():
                    pages_for_report.append("(Unassigned / Other)")
                for p in pages_for_report:
                    if p == "(Unassigned / Other)":
                        p_rows = analytics[page_names_norm.eq("")]
                    else:
                        p_rows = analytics[page_names_norm.eq(p)]
                    summary.append({"Page": p, "Today": int((p_rows["_visit_date_norm"] == today_text).sum()), "Yesterday": int((p_rows["_visit_date_norm"] == yesterday_text).sum()), "Total Page Views": len(p_rows), "Unique Visitors": p_rows["Session_ID"].nunique()})
                df_summary = pd.DataFrame(summary)
            else:
                stats = config.get("_stats", {"daily": {}, "total": {}})
                summary = []
                for p in page_map.values():
                    summary.append({"Page": p, "Today": stats["daily"].get(today_text, {}).get(p, 0), "Yesterday": stats["daily"].get(yesterday_text, {}).get(p, 0), "Total Page Views": stats["total"].get(p, 0), "Unique Visitors": "—"})
                df_summary = pd.DataFrame(summary)
            if not df_summary.empty:
                totals = pd.DataFrame([{"Page": "🏁 TOTAL", "Today": df_summary["Today"].sum(), "Yesterday": df_summary["Yesterday"].sum(), "Total Page Views": df_summary["Total Page Views"].sum(), "Unique Visitors": analytics["Session_ID"].nunique() if not analytics.empty else "—"}])
                df_summary = pd.concat([df_summary, totals], ignore_index=True)
            st.dataframe(df_summary, hide_index=True, use_container_width=True)
        with tab4:
            st.subheader("Config Backup")
            json_str = json.dumps(config, indent=4, ensure_ascii=False)
            st.download_button("📥 Backup config_users.json", json_str, "config_users_backup.json", "application/json")
        with tab5:
            st.subheader("📥 Import Daily Excel Workbook")
            st.caption("Upload one workbook containing one Tab per city. The preview is deduplicated before anything is written to Google Sheets.")
            if st.button('🔄 Build Price_History from HOTEL_RAW tabs already in Google Sheets', key='import_raw_tabs'):
                try:
                    raw_prepared = prepare_import_from_google_raw_tabs()
                    st.session_state['raw_prepared'] = raw_prepared
                    st.success(f"Prepared {len(raw_prepared['history_rows'])} hotel price records from the existing HOTEL_RAW tabs.")
                except Exception as exc:
                    st.error(f"Could not read HOTEL_RAW tabs: {exc}")
            if st.session_state.get('raw_prepared'):
                raw_prepared = st.session_state['raw_prepared']
                st.write({'Raw-tab price records': len(raw_prepared['history_rows']), 'New hotels': len(raw_prepared['master_rows']), 'New aliases': len(raw_prepared['alias_rows'])})
                if st.button('✅ Approve raw-tab import', type='primary', key='approve_raw_tab_import'):
                    try:
                        result = apply_import(raw_prepared)
                        st.session_state.pop('raw_prepared', None)
                        refresh_price_data()
                        st.success(f"Imported {result['history_added']} hotel records from Google Sheets.")
                        st.info("Next: Admin → 🗄️ Data → build the snapshot so visitors see the new prices.")
                    except Exception as exc:
                        st.error(f"Google Sheets write failed. You can safely retry; already written rows will be deduplicated. Details: {exc}")
            st.markdown("## 📥 Add a new city's hotel prices")
            st.caption("This is the normal weekly step: pick your Excel file below, review it, approve it, then publish it. "
                       "/ دي الخطوة العادية الأسبوعية: اختار ملف الإكسيل تحت، راجعه، اعتمده، ثم انشره.")
            uploaded = st.file_uploader("Choose daily workbook", type=['xlsx'], key='daily_import_file')
            if uploaded is not None:
                import tempfile
                file_bytes = uploaded.getvalue()
                file_hash = hashlib.sha256(file_bytes).hexdigest()
                prepared = st.session_state.get('daily_import_prepared')
                if st.session_state.get('daily_import_hash') != file_hash or prepared is None:
                    temp_path = tempfile.NamedTemporaryFile(delete=False, suffix='.xlsx')
                    temp_path.write(file_bytes)
                    temp_path.close()
                    try:
                        # Prepare once per selected workbook. Streamlit reruns on
                        # every widget interaction; repeating this read-heavy step
                        # caused Google Sheets 429 quota errors.
                        prepared = prepare_import(temp_path.name)
                        st.session_state['daily_import_prepared'] = prepared
                        st.session_state['daily_import_hash'] = file_hash
                    except Exception as e:
                        if "RATE_LIMIT_EXCEEDED" in str(e) or "429" in str(e) or "Quota exceeded" in str(e):
                            st.error("⏳ Google Sheets is temporarily rate-limited (too many reads in the last minute). "
                                     "This is not an error in your file — **wait about a minute, then press the import button again** "
                                     "(pressing it repeatedly right away only makes the wait longer). "
                                     "/ جوجل شيت وصل لحد القراءات المسموحة دقيقيًا — استنى دقيقة وجرب تاني، ومتضغطش على الزر كذا مرة ورا بعض.")
                        else:
                            st.error(f"Import preview failed: {e}")
                        prepared = None
                if prepared is not None:
                    st.dataframe(prepared['summary'], hide_index=True, use_container_width=True)
                    st.write({
                        'New price records': len(prepared['history_rows']),
                        'New hotels': len(prepared['master_rows']),
                        'New aliases': len(prepared['alias_rows']),
                    })
                    if st.button('✅ Approve and write to Google Sheets', type='primary', key='approve_daily_import'):
                        try:
                            result = apply_import(prepared)
                            st.session_state.pop('daily_import_prepared', None)
                            st.session_state.pop('daily_import_hash', None)
                            refresh_price_data()
                            st.success(f"Saved: {result['history_added']} price records, {result['master_added']} hotels, {result['aliases_added']} aliases.")
                            st.session_state['show_publish_now'] = True
                        except Exception as e:
                            st.error(f"Google Sheets write failed: {e}")
                    if st.session_state.get('show_publish_now'):
                        st.warning("⚠️ Visitors don't see this yet — the site reads separate fast files, not the Sheet directly.")
                        if st.button("📣 Publish now so visitors see it", type="primary", key="publish_now_inline", use_container_width=True):
                            try:
                                man = ds.build_snapshot(read_tab("Price_History", range_end="V"),
                                                        keep_days=int(settings.get("snapshot_keep_days", ds.KEEP_DAYS_DEFAULT)))
                                st.cache_data.clear()
                                st.success(f"✅ Live now ({len(man['cities'])} cities).")
                            except Exception as exc:
                                st.error(f"Instant publish failed: {exc}")
                            ok, msg = trigger_snapshot_workflow()
                            (st.success if ok else st.info)(("Saved permanently too. " if ok else "") + msg)
                            st.session_state['show_publish_now'] = False

            st.markdown("---")
            with st.expander("🔧 Advanced: fix missing booking/arrival dates in an OLD import (rare — skip this unless Claude told you to use it)", expanded=False):
                st.caption("Only use this if a previous import is missing dates. For a normal new file, use 'Choose daily workbook' above instead.")
                repair_file = st.file_uploader('Original workbook that has the correct dates', type=['xlsx'], key='date_repair_file')
                if repair_file is not None and st.button('🛠️ Repair Booking_Date and Arrival_Date', key='repair_dates_button'):
                    import tempfile
                    repair_path = tempfile.NamedTemporaryFile(delete=False, suffix='.xlsx')
                    repair_path.write(repair_file.getvalue())
                    repair_path.close()
                    try:
                        if repair_dates_from_workbook is None:
                            raise RuntimeError('The uploaded triptrend_import_to_sheets_v2.py is outdated. Replace it with the file from the TripTrend V3 package, then reboot Streamlit.')
                        repair_result = repair_dates_from_workbook(repair_path.name)
                        refresh_price_data()
                        st.success(f"Date repair completed: {repair_result['updated']} rows updated.")
                        st.info(f"Unmatched: {repair_result['unmatched']} · Ambiguous: {repair_result['ambiguous']} · Existing rows: {repair_result['total_existing']}")
                    except Exception as exc:
                        st.error(f"Date repair failed: {exc}")
        with tab6:
            render_content_admin()
            from triptrend_admin_tools_v2 import render_campaign_tools
            render_campaign_tools()
        with tab5:
            st.markdown("---")
            render_admin_data_tab(settings, lambda: read_tab("Price_History", range_end="V"))
        with tab9:
            render_student_admin(settings)
        with tab8:
            from triptrend_new_features_v2 import _records as _widget_records
            render_admin_preview(config, settings, city_options, render_targeted_widgets, _widget_records("Affiliate_Widgets"))

    else:
        df, col_map, err = load_data(city, data_mode)
        if err: st.warning(f"⚠️ {err}"); return
        
        if selected_page == "📊 Dashboard":
            st.markdown(f"### 📊 {city} Market Hub ({data_mode})")
            c1, c2, c3 = st.columns(3)
            c1.metric("Avg Price", f"${df['Best_Price'].mean():.0f}")
            c2.metric("Unique Hotels", df[col_map['Hotel']].nunique())
            c3.metric("Top Quality", f"{df['Rate_Val'].max():.1f}")
            
            city_sponsors = config.get("_sponsors", {}).get(city, [])
            if city_sponsors:
                st.markdown("---")
                st.subheader(f"🤝 Recommended Partners in {city}")
                render_ad_grid(city_sponsors, cols=3)
            
            st.markdown("---")
            st.subheader("🔥 Top Deals Right Now")
            top_3 = df.sort_values('Value_Score', ascending=False).head(3)
            d_cols = st.columns(3)
            for idx, (_, row) in enumerate(top_3.iterrows()):
                with d_cols[idx].container(border=True):
                    st.markdown(f"**{row[col_map['Hotel']]}**")
                    st.write(f"💰 ${row['Best_Price']:.0f} | ⭐ {row['Rate_Val']}/10")
                    render_affiliate_button(row, col_map, config, f"dash_{idx}")

        elif selected_page == "📈 Market Intelligence":
            st.markdown(f"### 📈 Market Trends ({data_mode})")
            day_stats = df.groupby(col_map['ArrivalDay'])['Best_Price'].agg(['mean', 'min', 'count']).reset_index()
            day_stats.columns = ['Arrival Day', 'Avg Price ($)', 'Min Price ($)', 'Offers (Total Rows)']
            day_stats['Avg Price ($)'] = day_stats['Avg Price ($)'].round(0)
            st.dataframe(day_stats.sort_values('Avg Price ($)'), hide_index=True, use_container_width=True)
            st.caption("💡 'Offers' represents the total number of price records found for this day in your data.")

        elif selected_page in ["🔥 Deal Radar", "🔥 Hotel Radar"]:
            st.markdown("### 🔥 Price Drop Radar")
            if data_mode == "Latest Snapshot Only":
                # For radar, we always need historical data to compare, so we reload full data
                full_df, _, _ = load_data(city, "All Data")
                latest_b = full_df['booking_dt'].max()
                latest_df = full_df[full_df['booking_dt'] == latest_b].copy()
                historical_data = full_df[full_df['booking_dt'] < latest_b]
            else:
                latest_b = df['booking_dt'].max()
                latest_df = df[df['booking_dt'] == latest_b].copy()
                historical_data = df[df['booking_dt'] < latest_b]

            if not historical_data.empty:
                hist_avg = historical_data.groupby([col_map['Hotel'], col_map['ArrivalDay']])['Best_Price'].mean().reset_index()
                hist_avg.columns = [col_map['Hotel'], col_map['ArrivalDay'], 'Hist_Avg']
                latest_df = latest_df.merge(hist_avg, on=[col_map['Hotel'], col_map['ArrivalDay']], how='left')
                latest_df['Price_Drop'] = latest_df['Hist_Avg'] - latest_df['Best_Price']
                drops = latest_df[latest_df['Price_Drop'] > 0].sort_values('Price_Drop', ascending=False).head(15)
            else:
                drops = latest_df.sort_values('Value_Score', ascending=False).head(15).copy()
                drops['Hist_Avg'] = float('nan'); drops['Price_Drop'] = 0.0
            
            for _, row in drops.iterrows():
                with st.container(border=True):
                    c1, c2, c3 = st.columns([2, 1, 1])
                    c1.markdown(f"**{row[col_map['Hotel']]}**")
                    if pd.notnull(row['Hist_Avg']): c2.markdown(f"~~${row['Hist_Avg']:.0f}~~ → **${row['Best_Price']:.0f}**")
                    else: c2.markdown(f"Price: **${row['Best_Price']:.0f}**")
                    with c3: render_affiliate_button(row, col_map, config, "radar")

        elif selected_page == "🏆 Rankings":
            st.markdown(f"### 🏆 Top Rated Hotels ({data_mode})")
            df_u = df.sort_values(['Rate_Val', 'Best_Price'], ascending=[False, True]).drop_duplicates(subset=[col_map['Hotel']])
            for s in [5, 4, 3]:
                st.markdown(f"#### ⭐ {s} Star")
                stars_df = df_u[df_u['Star'] == s].head(5)
                for _, row in stars_df.iterrows():
                    with st.container(border=True):
                        c1, c2 = st.columns([3, 1])
                        c1.markdown(f"**{row[col_map['Hotel']]}** | 🌟 {row['Rate_Val']}/10")
                        c1.write(f"💰 Best Price: ${row['Best_Price']:.0f}")
                        if col_map.get("Note2") in row.index and str(row.get(col_map["Note2"], "")).strip(): c1.caption(f"🏷️ {row.get(col_map['Note2'])}")
                        with c2: render_affiliate_button(row, col_map, config, "rank")

        elif selected_page == "🎉 Fun Facts":
            st.markdown(f"### 🎉 Fun Facts ({data_mode})")
            lang = st.radio("Language", ["English", "Arabic"], horizontal=True)
            history_df = df
            if data_mode == "Latest Snapshot Only":
                history_df, _, _ = load_data(city, "All Recorded Data")
            facts = generate_marketing_facts(df, history_df, col_map, city, lang)
            cols = st.columns(2)
            for i, fact in enumerate(facts): cols[i % 2].success(fact)

        elif selected_page == "📍 By Location":
            st.markdown(f"### 📍 Location History ({data_mode})")
            loc_col = col_map['Location']
            valid_locs = df[loc_col].dropna().unique()
            if len(valid_locs) > 0:
                loc = st.selectbox("Area", valid_locs)
                loc_df = df[df[loc_col] == loc].copy()
                loc_df['Booking Company'] = loc_df.apply(lambda r: get_booking_company(r, col_map), axis=1)
                display_cols = [col_map['Hotel'], 'Best_Price', 'Star', 'Rate_Val', 'Booking Company', col_map['BookingDate'], col_map['ArrivalDay']]
                if col_map.get('Note2') in loc_df.columns: display_cols.append(col_map['Note2'])
                st.dataframe(loc_df[display_cols].sort_values('Best_Price'), hide_index=True)

        elif selected_page in ["⚔️ Competitor Analysis", "⚔️ Competitor Intelligence"]:
            st.markdown(f"### ⚔️ Competitor Intelligence ({data_mode})")
            h_col = col_map['Hotel']
            hotel_list = df[h_col].dropna().unique()
            if len(hotel_list) > 0:
                hotel = st.selectbox("Hotel", hotel_list)
                target = df[df[h_col] == hotel].iloc[0]
                with st.container(border=True):
                    st.subheader(f"🏨 {hotel} | ${target['Best_Price']:.0f}")
                    st.write(f"⭐ {target['Star']} Stars | 📍 {target[col_map['Location']]}")
                # One row per competitor: latest observed row plus the historical best price.
                ordered = df.sort_values('booking_dt') if 'booking_dt' in df.columns else df
                latest_unique = ordered.groupby(h_col, as_index=False).tail(1).copy()
                best_prices = df.groupby(h_col, as_index=False)['Best_Price'].min().rename(columns={'Best_Price': 'Historical_Best_Price'})
                comps = latest_unique[latest_unique[h_col] != hotel].copy()
                loc_col = col_map['Location']
                if pd.notnull(target[loc_col]) and str(target[loc_col]) != "":
                    comps = comps[comps[loc_col] == target[loc_col]]
                else:
                    comps = comps[comps['Star'] == target['Star']]
                comps = comps.merge(best_prices, on=h_col, how='left')
                comps['Booking Company'] = comps.apply(lambda r: get_booking_company(r, col_map), axis=1)
                display_cols = [h_col, 'Best_Price', 'Historical_Best_Price', 'Booking Company', 'Rate_Val', 'Star', col_map['ArrivalDay']]
                st.dataframe(comps[display_cols].sort_values('Best_Price'), hide_index=True)

        elif selected_page in ["🧭 Traveler Guide & Ads", "🧭 Traveler Guide"]:
            st.title(f"🧭 Traveler Guide ({data_mode})")
            render_targeted_widgets("Traveler Guide", city)
            st.markdown("---")
            tab_val, tab_search = st.tabs(["💎 Best Value", "🔍 Feature Search"])
            with tab_val:
                top_val = df.sort_values('Value_Score', ascending=False).head(10)
                for _, row in top_val.iterrows():
                    with st.container(border=True):
                        c1, c2 = st.columns([3, 1])
                        c1.markdown(f"**{row[col_map['Hotel']]}** | 📍 {row[col_map['Location']]}")
                        c1.write(f"💰 ${row['Best_Price']:.0f} | ⭐ {row['Rate_Val']}/10")
                        with c2: render_affiliate_button(row, col_map, config, "guide")
            with tab_search:
                search = st.text_input("Search (e.g. 'View', 'Pool')")
                if search:
                    res = df[df[col_map['Desc']].str.contains(search, case=False, na=False)]
                    for _, row in res.head(10).iterrows():
                        with st.container(border=True):
                            c1, c2 = st.columns([3, 1])
                            c1.markdown(f"**{row[col_map['Hotel']]}** | ${row['Best_Price']:.0f}")
                            with c2: render_affiliate_button(row, col_map, config, "search")

        elif selected_page == "🎯 Custom Hotel Compare":
            st.markdown(f"### 🎯 Custom Comparison ({data_mode})")
            selected_cities = st.multiselect("1. Select Cities", city_options)
            if selected_cities:
                comparison_data = []
                for c in selected_cities:
                    c_df, c_map, _ = load_data(c, data_mode)
                    if c_df is not None:
                        h_col = c_map['Hotel']
                        hotel_options = c_df[h_col].dropna().unique()
                        sel_hotels = st.multiselect(f"2. Select Hotels in {c}", hotel_options, key=f"sel_{c}")
                        if sel_hotels:
                            sub = c_df[c_df[h_col].isin(sel_hotels)].copy()
                            for name in sel_hotels:
                                h_data = sub[sub[h_col] == name]
                                if not h_data.empty:
                                    comparison_data.append({"City": c, "Hotel": name, "Best Price ($)": h_data['Best_Price'].min(), "Stars": h_data.iloc[-1]['Star'], "Rate": h_data.iloc[-1]['Rate_Val'], "Location": h_data.iloc[-1][c_map['Location']]})
                if comparison_data: st.dataframe(pd.DataFrame(comparison_data), hide_index=True, use_container_width=True)

    st.markdown("---")
    render_visitor_counter(settings)
    if st.sidebar.button("Logout"):
        st.session_state.logged_in, st.session_state.is_public, st.session_state.admin_login_mode = False, False, False
        st.query_params.clear()
        st.rerun()

if __name__ == "__main__": main()
