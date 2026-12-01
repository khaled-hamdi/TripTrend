from __future__ import annotations

from datetime import datetime
import hashlib
import uuid
import html
import pandas as pd
import streamlit as st

from google_sheets_adapter import read_tab, append_rows, ensure_tab
from triptrend_external_data_v2 import external_events, external_events_for_city, city_prices, city_prices_for_city, external_weather, external_currency, city_key, price_history_city_names, external_cities

# These tabs are created automatically if the connected native Google Sheet is missing them.
NEW_TAB_HEADERS = {
    "Events": ["Event_ID", "City", "Country", "Event_Name", "Event_Type", "Start_Date", "End_Date", "Location", "Description", "Link_URL", "Image_URL", "Status", "Updated_At"],
    "Travel_Experiences": ["Experience_ID", "Contributor_ID", "Contributor_Name", "City", "Country", "Experience_Type", "Title", "Comment", "Value", "Unit", "Experience_Date", "Submitted_At", "Status", "Likes", "Approved_By"],
    "Traveler_Questions": ["Question_ID", "Contributor_ID", "Name", "City", "Question", "Created_At", "Status", "Likes"],
    "Contributor_Answers": ["Answer_ID", "Question_ID", "Contributor_ID", "Contributor_Name", "Answer", "Created_At", "Status", "Likes", "Helpful_Count"],
    "Contributors": ["Contributor_ID", "Username", "Password_or_Hash", "Display_Name", "Email", "Country", "City", "Contributor_Type", "Bio", "Points", "Level", "Status", "Created_At", "Last_Login", "Recovery_Code"],
    "Contributor_Points_Log": ["Point_ID", "Contributor_ID", "Activity_Type", "Reference_ID", "Points", "Status", "Reason", "Created_At", "Approved_By"],
    "Reward_Tiers": ["Tier_ID", "Tier_Name", "Min_Points", "Reward_Type", "Reward_Description", "Active", "Requires_Approval"],
    "Affiliate_Widgets": ["Widget_ID", "Partner_Name", "Category", "City", "Target_Pages", "Placement", "Widget_Type", "Widget_Code", "Affiliate_URL", "Description", "Priority", "Start_Date", "End_Date", "Status", "Promo_Code", "Promo_Text", "Promo_Expires", "Promo_Terms"],
    "Travel_Partners": ["Partner_ID", "Partner_Name", "Partner_Type", "Category", "City", "Country", "Short_Description", "Full_Description", "Phone", "WhatsApp", "Email", "Website_URL", "Facebook_URL", "Instagram_URL", "YouTube_URL", "TikTok_URL", "Offer_Type", "Campaign_Title", "Promo_Code", "Promo_Text", "Promo_Expires", "Listing_Price", "Payment_Status", "Status", "Featured", "Created_At", "Updated_At"],
    "Expert_Questions": ["Question_ID", "Name", "Contact", "City", "Category", "Travel_Date", "Question", "Created_At", "Status", "Priority", "Assigned_To", "Published", "Likes", "Answer_ID"],
    "Expert_Answers": ["Answer_ID", "Question_ID", "Contributor_ID", "Contributor_Name", "Answer", "Data_Summary", "Expert_Notes", "Created_At", "Status", "Helpful_Count", "Report_Count", "Approved_By", "Published"],
    "Data_Requests": ["Request_ID", "Question_ID", "City", "Category", "Description", "Request_Count", "Priority", "Status", "Admin_Notes", "Created_At"],
    "Answer_Engagement": ["Event_ID", "Answer_ID", "Event_Type", "Session_ID", "Contributor_ID", "Created_At", "Source"],
}


@st.cache_data(ttl=600, show_spinner=False)
def ensure_new_tabs():
    """Check/create optional tabs at most once every ten minutes per app worker."""
    for tab, headers in NEW_TAB_HEADERS.items():
        try:
            ensure_tab(tab, headers)
        except Exception:
            # Public pages must still load if an admin has not yet created the tab.
            pass


@st.cache_data(ttl=60, show_spinner=False)
def _records(tab: str) -> pd.DataFrame:
    try:
        rows = read_tab(tab)
    except Exception:
        return pd.DataFrame()
    if not rows or len(rows) < 2:
        return pd.DataFrame(columns=NEW_TAB_HEADERS.get(tab, rows[0] if rows else []))
    headers = [str(x).strip() for x in rows[0]]
    width = len(headers)
    return pd.DataFrame([(list(r) + [""] * width)[:width] for r in rows[1:]], columns=headers)


def _truthy(value):
    return str(value).strip().lower() in {"true", "1", "yes", "active", "on", "approved", "featured"}


def _date(value):
    parsed = _sheet_dates(pd.Series([value])).iloc[0]
    return "" if pd.isna(parsed) else parsed.strftime("%Y-%m-%d")


def _display_date(value, fallback=""):
    """Display Excel/Sheets serial dates as readable dates."""
    parsed = _date(value)
    if parsed:
        return parsed
    return str(fallback or value or "").strip()


def _safe_float(value, default=0.0):
    try:
        return float(value)
    except Exception:
        return default


def _event_rows(city: str) -> pd.DataFrame:
    events = external_events()
    if events.empty:
        events = _records("Events")
    if events.empty:
        return events
    if "Status" in events.columns:
        events = events[events["Status"].astype(str).str.lower().isin(["active", "approved", "featured", ""])].copy()
    if city and "City" in events.columns:
        events = events[events["City"].map(city_key) == city_key(city)]
    return events


def _render_widget(row, key):
    code = str(row.get("Widget_Code", "") or "").strip()
    url = str(row.get("Affiliate_URL", "") or "").strip()
    name = str(row.get("Partner_Name", "Travel Partner"))
    desc = str(row.get("Description", "Useful travel service for your trip."))
    promo_code = str(row.get("Promo_Code", "") or "").strip()
    promo_text = str(row.get("Promo_Text", "") or "").strip()
    promo_expires = str(row.get("Promo_Expires", "") or "").strip()
    promo_terms = str(row.get("Promo_Terms", "") or "").strip()
    with st.container(border=True):
        st.markdown(f"**{name}**")
        st.caption(desc)
        if code:
            # Streamlit components support HTML/iframe snippets supplied by a trusted admin.
            import streamlit.components.v1 as components
            components.html(code, height=220, scrolling=True)
        if url.startswith("http"):
            st.link_button("Explore service", url, key=key)
        if promo_code:
            st.markdown("#### 🎁 Partner promo code")
            if promo_text:
                st.write(promo_text)
            st.code(promo_code, language=None)
            if promo_expires:
                st.caption(f"Valid until: {promo_expires}")
            if promo_terms:
                st.caption(f"Terms: {promo_terms}")


def _sheet_dates(values):
    """Parse normal dates and Google Sheets/Excel serial dates safely."""
    parsed = pd.to_datetime(values, errors="coerce")
    numeric = pd.to_numeric(values, errors="coerce")
    serial = numeric.between(20000, 80000)
    parsed.loc[serial] = pd.Timestamp("1899-12-30") + pd.to_timedelta(numeric[serial], unit="D")
    return parsed


def render_targeted_widgets(page_name: str, city: str = "", limit: int = 6, category: str = "", placement: str = ""):
    """Render admin-assigned widgets for a specific page and optional city."""
    widgets = _records("Affiliate_Widgets")
    if widgets.empty:
        return
    status = widgets.get("Status", pd.Series("Active", index=widgets.index)).astype(str).str.lower()
    widgets = widgets[status.isin(["active", "featured", "approved"])].copy()
    if city and "City" in widgets.columns:
        city_keys = widgets["City"].astype(str).map(city_key)
        widgets = widgets[(city_keys == "") | (city_keys == city_key(city))]
    if category and "Category" in widgets.columns:
        widgets = widgets[widgets["Category"].astype(str).str.casefold().eq(category.casefold())]
    if placement and "Placement" in widgets.columns:
        placements = widgets["Placement"].astype(str).str.casefold()
        widgets = widgets[placements.eq(placement.casefold()) | placements.eq("all")]
    today = pd.Timestamp.now().normalize()
    if "Start_Date" in widgets.columns:
        start = _sheet_dates(widgets["Start_Date"])
        widgets = widgets[start.isna() | (start <= today)]
    if "End_Date" in widgets.columns:
        end = _sheet_dates(widgets["End_Date"])
        widgets = widgets[end.isna() | (end >= today)]
    if "Target_Pages" in widgets.columns:
        target = widgets["Target_Pages"].astype(str).str.casefold()
        widgets = widgets[target.str.contains(page_name.casefold(), na=False) | target.str.contains("all", na=False)]
    if widgets.empty:
        return
    st.subheader("Useful for this trip" if page_name == "Plan Your Trip" else "Featured partners")
    for i, (_, row) in enumerate(widgets.sort_values("Priority", ascending=True).head(limit).iterrows()):
        _render_widget(row, f"targeted_{city_key(page_name)}_{i}")


def render_promo_codes(city: str = "", limit: int = 12, compact: bool = False):
    """Show active promo codes from every partner category."""
    widgets = _records("Affiliate_Widgets")
    if widgets.empty or "Promo_Code" not in widgets.columns:
        return
    status = widgets.get("Status", pd.Series("Active", index=widgets.index)).astype(str).str.casefold()
    widgets = widgets[status.isin(["active", "featured", "approved"])].copy()
    widgets = widgets[widgets["Promo_Code"].astype(str).str.strip().ne("")]
    if city and "City" in widgets.columns:
        city_keys = widgets["City"].astype(str).map(city_key)
        widgets = widgets[(city_keys == "") | (city_keys == city_key(city))]
    today = pd.Timestamp.now().normalize()
    if "Promo_Expires" in widgets.columns:
        expiry = _sheet_dates(widgets["Promo_Expires"])
        widgets = widgets[expiry.isna() | (expiry >= today)]
    if widgets.empty:
        return
    st.subheader("🎁 Partner promo codes" if not compact else "🎁 Offers & promo codes")
    if not compact:
        st.caption("Shareable discounts from TripTrend partners. Check the terms and expiry before booking.")
        st.text_input("Share this promo page", value="?promos=1", key="share_promo_page")
    cols = st.columns(min(3, len(widgets.head(limit))))
    for i, (_, row) in enumerate(widgets.sort_values("Priority", ascending=True).head(limit).iterrows()):
        with cols[i % len(cols)]:
            with st.container(border=True):
                st.markdown(f"**{row.get('Partner_Name', 'Partner')}**")
                st.caption(str(row.get("Category", "Travel service")))
                if str(row.get("Promo_Text", "")).strip():
                    st.write(str(row.get("Promo_Text")))
                st.code(str(row.get("Promo_Code", "")).strip(), language=None)
                if str(row.get("Promo_Expires", "")).strip():
                    st.caption(f"Valid until: {row.get('Promo_Expires')}")
                if str(row.get("Promo_Terms", "")).strip():
                    st.caption(str(row.get("Promo_Terms")))
                url = str(row.get("Affiliate_URL", "")).strip()
                if url.startswith("http"):
                    st.link_button("Use offer", url, use_container_width=True, key=f"promo_link_{i}_{city_key(str(row.get('Partner_Name', 'partner')))}")


def render_partner_directory(config=None):
    """Public, filterable directory for companies, creators and travel services."""
    records = _records("Travel_Partners")
    if records.empty:
        records = _records("Affiliate_Widgets")
    # Normalize the permanent-directory schema and the legacy widget schema.
    if "Short_Description" in records.columns and "Description" not in records.columns:
        records["Description"] = records["Full_Description"].where(records["Full_Description"].astype(str).str.strip().ne(""), records["Short_Description"])
    if "Website_URL" in records.columns and "Affiliate_URL" not in records.columns:
        records["Affiliate_URL"] = records["Website_URL"]
    settings = (config or {}).get("_settings", {})
    lifetime_price = settings.get("lifetime_listing_price", 10)
    st.title("🗂️ Travel Partners Directory")
    st.caption("A public index of travel companies, creators and useful services. Select a card to reveal its details below.")
    st.info(f"Lifetime directory listing: **${lifetime_price}** · Contact the TripTrend team for cooperation or publication.")
    if records.empty:
        st.warning("No partner profiles have been published yet.")
        return
    status = records.get("Status", pd.Series("Active", index=records.index)).astype(str).str.casefold()
    records = records[status.isin(["active", "approved", "featured"])].copy()
    records = records[records.get("Partner_Name", pd.Series("", index=records.index)).astype(str).str.strip().ne("")]
    cities = sorted([x for x in records.get("City", pd.Series(dtype=str)).astype(str).unique() if x.strip()])
    categories = sorted([x for x in records.get("Category", pd.Series(dtype=str)).astype(str).unique() if x.strip()])
    partner_types = sorted([x for x in records.get("Partner_Type", pd.Series(dtype=str)).astype(str).unique() if x.strip()])
    offer_types = sorted([x for x in records.get("Offer_Type", pd.Series(dtype=str)).astype(str).unique() if x.strip()])
    c1, c2, c3, c4, c5 = st.columns(5)
    city_filter = c1.selectbox("City", ["All"] + cities, key="directory_city_filter")
    category_filter = c2.selectbox("Activity", ["All"] + categories, key="directory_category_filter")
    type_filter = c3.selectbox("Partner type", ["All"] + partner_types, key="directory_type_filter")
    offer_filter = c4.selectbox("Offer type", ["All"] + offer_types, key="directory_offer_filter")
    query = c5.text_input("Search", key="directory_search")
    shown = records.copy()
    if city_filter != "All" and "City" in shown.columns:
        shown = shown[shown["City"].astype(str).map(city_key).eq(city_key(city_filter))]
    if category_filter != "All" and "Category" in shown.columns:
        shown = shown[shown["Category"].astype(str).eq(category_filter)]
    if type_filter != "All" and "Partner_Type" in shown.columns:
        shown = shown[shown["Partner_Type"].astype(str).eq(type_filter)]
    if offer_filter != "All" and "Offer_Type" in shown.columns:
        shown = shown[shown["Offer_Type"].astype(str).eq(offer_filter)]
    if query.strip():
        mask = shown.astype(str).apply(lambda col: col.str.contains(query.strip(), case=False, na=False)).any(axis=1)
        shown = shown[mask]
    if shown.empty:
        st.info("No matching partner profiles were found.")
        return
    for i, (_, row) in enumerate(shown.head(60).iterrows()):
        name = str(row.get("Partner_Name", "Travel Partner"))
        city = str(row.get("City", "All destinations")) or "All destinations"
        category = str(row.get("Category", "Travel service"))
        title = f"{name} · {city} · {category}"
        with st.expander(title):
            st.write(str(row.get("Description", "")))
            details = []
            for label, field in [("Promo code", "Promo_Code"), ("Offer", "Promo_Text"), ("Expiry", "Promo_Expires"), ("Terms", "Promo_Terms")]:
                value = str(row.get(field, "") or "").strip()
                if value: details.append({"Detail": label, "Information": value})
            if details:
                st.dataframe(pd.DataFrame(details), hide_index=True, use_container_width=True)
            url = str(row.get("Affiliate_URL", "") or "").strip()
            if url.startswith("http"):
                st.link_button("Visit partner", url, key=f"directory_partner_{i}_{city_key(name)}")


def _event_date_series(events):
    for col in ("Start_Date", "Event_Date", "Date", "start_date"):
        if col in events.columns:
            return _sheet_dates(events[col])
    return pd.Series(pd.NaT, index=events.index)


def render_events_explorer():
    """Show destination cards, then upcoming events before a compact past-events section."""
    events = external_events()
    if events.empty:
        events = _records("Events")
    st.subheader("🗺️ Explore events by destination")
    if events.empty or "City" not in events.columns:
        st.info("No events have been added yet.")
        return
    events = events.copy()
    dates = _event_date_series(events)
    events["_event_date"] = dates
    if "Status" in events.columns:
        events = events[events["Status"].astype(str).str.lower().isin(["active", "approved", "featured", ""])].copy()
    # Public event cards show current and future events only. Historical rows
    # remain in Google Sheets for records but are not promoted to visitors.
    events = events[events["_event_date"].isna() | (events["_event_date"] >= pd.Timestamp.now().normalize())].copy()
    city_names = sorted([x for x in events["City"].astype(str).unique() if x.strip()], key=str.casefold)
    if not city_names:
        st.info("No event destinations are available yet.")
        return
    selected = st.session_state.get("event_city_card", city_names[0])
    cols = st.columns(min(4, len(city_names)))
    for i, name in enumerate(city_names):
        subset = events[events["City"].astype(str).map(city_key).eq(city_key(name))]
        upcoming_count = int((subset["_event_date"].isna() | (subset["_event_date"] >= pd.Timestamp.now().normalize())).sum())
        with cols[i % len(cols)]:
            if st.button(f"📍 {name}\n{upcoming_count} upcoming", key=f"event_city_{city_key(name)}", use_container_width=True):
                st.session_state["event_city_card"] = name
                st.rerun()
    selected = st.session_state.get("event_city_card", city_names[0])
    city_events = events[events["City"].astype(str).map(city_key).eq(city_key(selected))].copy()
    today = pd.Timestamp.now().normalize()
    upcoming = city_events[city_events["_event_date"].isna() | (city_events["_event_date"] >= today)].sort_values("_event_date")
    st.markdown(f"### 📅 Upcoming events in {selected}")
    if upcoming.empty:
        st.info("No upcoming events are listed for this destination.")
    else:
        for _, row in upcoming.head(12).iterrows():
            with st.container(border=True):
                title = row.get("Event_Name", row.get("Name", "Event"))
                date_text = _date(row.get("_event_date", "")) or "Date to be announced"
                st.markdown(f"**🎉 {title}** · {date_text}")
                st.caption(f"{row.get('Location', row.get('City_or_Venue', ''))} · {row.get('Cost', row.get('Price', '')) or 'Details available'}")
                if str(row.get("Description", "")).strip(): st.write(row.get("Description"))


def _community_session_id():
    if not st.session_state.get("community_session_id"):
        st.session_state["community_session_id"] = uuid.uuid4().hex
    return st.session_state["community_session_id"]


def _record_like(item_id: str, page: str, city: str = "") -> bool:
    """Persist one like per browser session and award one contributor point."""
    events = _records("Engagement_Events")
    session_id = _community_session_id()
    if not events.empty and {"Event_Type", "Offer_ID", "Session_ID"}.issubset(events.columns):
        duplicate = events[(events["Event_Type"].astype(str).eq("Like")) & (events["Offer_ID"].astype(str).eq(item_id)) & (events["Session_ID"].astype(str).eq(session_id))]
        if not duplicate.empty:
            return False
    now = datetime.now()
    try:
        append_rows("Engagement_Events", [[uuid.uuid4().hex, now.strftime("%Y-%m-%d"), now.strftime("%H:%M:%S"), "Like", item_id, "", "", page, city, "", session_id, "Web", "TripTrend", "", "", ""]], headers=["Event_ID", "Event_Date", "Event_Time", "Event_Type", "Offer_ID", "Campaign_ID", "Creator_ID", "Page_Name", "City", "Country", "Session_ID", "Device_Type", "Source_Channel", "UTM_Source", "UTM_Medium", "UTM_Campaign"])
        contributor_id = st.session_state.get("contributor_id", "")
        if contributor_id:
            append_rows("Contributor_Points_Log", [[uuid.uuid4().hex, contributor_id, "Like", item_id, 1, "Approved", "Useful community interaction", now.strftime("%Y-%m-%d %H:%M:%S"), "system"]], headers=NEW_TAB_HEADERS["Contributor_Points_Log"])
        _records.clear()
        return True
    except Exception:
        return False


def render_contributor_area(city: str = ""):
    """Public contributor entry point: account, structured experience, and one-time likes."""
    st.subheader("🤝 Share your travel experience")
    st.caption("Create a contributor account to submit structured advice and earn points from approved contributions and useful likes.")
    if not st.session_state.get("contributor_id"):
        with st.expander("Contributor login / create account", expanded=False):
            mode = st.radio("Account", ["Login", "Create account"], horizontal=True, key="contributor_mode")
            username = st.text_input("Username", key="contributor_username")
            password = st.text_input("Password", type="password", key="contributor_password")
            if mode == "Create account":
                display = st.text_input("Display name")
            if st.button(mode, key="contributor_account_action"):
                if not username.strip() or not password:
                    st.error("Username and password are required.")
                else:
                    contributors = _records("Contributors")
                    if mode == "Create account":
                        if not contributors.empty and contributors.get("Username", pd.Series(dtype=str)).astype(str).str.casefold().eq(username.casefold()).any():
                            st.error("This username is already registered.")
                        else:
                            cid = f"CON-{uuid.uuid4().hex[:10]}"
                            append_rows("Contributors", [[cid, username, hashlib.sha256(password.encode()).hexdigest(), display or username, "", "", city, "Traveler", "", 0, "New", "Active", datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "", ""]], headers=NEW_TAB_HEADERS["Contributors"])
                            st.session_state["contributor_id"] = cid
                            st.session_state["contributor_name"] = display or username
                            st.success("Account created. You can now submit experiences.")
                    elif not contributors.empty:
                        match = contributors[contributors.get("Username", pd.Series(dtype=str)).astype(str).eq(username)]
                        if not match.empty and str(match.iloc[0].get("Password_or_Hash", "")) == hashlib.sha256(password.encode()).hexdigest():
                            st.session_state["contributor_id"] = str(match.iloc[0].get("Contributor_ID"))
                            st.session_state["contributor_name"] = str(match.iloc[0].get("Display_Name", username))
                            st.success("Logged in as contributor.")
                        else: st.error("Invalid contributor credentials.")
    if st.session_state.get("contributor_id"):
        city_options = price_history_city_names() or external_cities()
        city_options = list(dict.fromkeys([str(x).strip() for x in city_options if str(x).strip()]))
        general_label = "General / All cities"
        form_city_options = [general_label] + city_options
        default_city = city if city in city_options else general_label
        with st.form("public_experience_form"):
            selected_city = st.selectbox("City (optional)", form_city_options, index=form_city_options.index(default_city) if default_city in form_city_options else 0)
            exp_city = "" if selected_city == general_label else selected_city
            kind = st.selectbox("Topic", ["Hotel", "Flight", "Prices", "Food", "Weather", "Transport", "Event", "Tour Guide", "Driver", "Other"])
            score = st.slider("Your rating", 1, 10, 8)
            title = st.text_input("Short title")
            comment = st.text_area("Your experience")
            submitted = st.form_submit_button("Publish for review")
        if submitted:
            if not comment.strip(): st.error("Your experience is required.")
            else:
                eid = f"EXP-{uuid.uuid4().hex[:10]}"
                append_rows("Travel_Experiences", [[eid, st.session_state["contributor_id"], st.session_state.get("contributor_name", "Traveler"), exp_city, "", kind, title, comment, score, "/10", datetime.now().strftime("%Y-%m-%d"), datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "Pending Review", 0, ""]], headers=NEW_TAB_HEADERS["Travel_Experiences"])
                append_rows("Contributor_Points_Log", [[uuid.uuid4().hex, st.session_state["contributor_id"], "Experience", eid, 1, "Pending", "Submitted travel experience", datetime.now().strftime("%Y-%m-%d %H:%M:%S"), ""]], headers=NEW_TAB_HEADERS["Contributor_Points_Log"])
                _records.clear(); st.success("Submitted for admin review. You earned a pending contribution point.")


def render_approved_experiences(city: str = "", limit: int = 20):
    """Display only approved visitor experiences, optionally filtered by canonical city."""
    exp = _records("Travel_Experiences")
    if exp.empty:
        st.info("No approved traveler experiences are available yet.")
        return
    if "Status" in exp.columns:
        exp = exp[exp["Status"].astype(str).str.casefold().isin(["approved", "active", "featured"])].copy()
    if city and "City" in exp.columns:
        exp = exp[exp["City"].astype(str).map(city_key).eq(city_key(city))].copy()
    if exp.empty:
        st.info("No approved traveler experiences are available for this destination yet.")
        return
    for i, (_, row) in enumerate(exp.tail(limit).iloc[::-1].iterrows()):
        with st.container(border=True):
            author = row.get("Contributor_Name", "Traveler")
            title = row.get("Title", "Travel experience")
            st.markdown(f"**{title}** · {author}")
            st.write(str(row.get("Comment", "")))
            st.caption(f"{row.get('Experience_Type', 'Travel experience')} · {row.get('City') or 'All cities'} · {_display_date(row.get('Experience_Date', ''), row.get('Submitted_At', ''))}")


def render_daily_pulse_summary(city: str):
    """Show the former Daily Travel Pulse as a compact city summary."""
    pulse = _records("Daily_Travel_Pulse")
    if pulse.empty:
        return
    if "City" in pulse.columns:
        pulse = pulse[pulse["City"].astype(str).map(city_key).eq(city_key(city))].copy()
    if pulse.empty:
        return
    date_col = next((c for c in ["Date", "Pulse_Date", "Updated_At"] if c in pulse.columns), None)
    if date_col:
        pulse["_pulse_date"] = _sheet_dates(pulse[date_col])
        pulse = pulse.sort_values("_pulse_date", ascending=False)
    row = pulse.iloc[0]
    headline = str(row.get("Headline", row.get("Title", "Today's travel update")) or "Today's travel update")
    with st.container(border=True):
        st.subheader("📰 TripTrend Today")
        st.caption(headline)
        items = [("Hotels", "Hotel_Summary"), ("Weather", "Weather_Summary"), ("Currency", "Currency_Summary"), ("Events", "Event_Summary"), ("Travel tip", "Tip")]
        shown = [(label, str(row.get(col, "")).strip()) for label, col in items if str(row.get(col, "")).strip()]
        if shown:
            st.dataframe(pd.DataFrame(shown, columns=["Topic", "Today's update"]), hide_index=True, use_container_width=True)


def render_trip_planner(city: str, data_loader, data_mode: str, config: dict):
    st.title(f"🧳 Plan Your Trip: {city}")
    st.caption("A compact city snapshot combining hotel intelligence, travel costs, events, and verified traveler experiences.")
    render_daily_pulse_summary(city)
    visit_date = st.date_input("📅 Visit / arrival date", value=datetime.now().date(), key=f"visit_date_{city}")
    details_key = f"planner_details_loaded_{city_key(city)}"
    if not st.session_state.get(details_key, False):
        st.info("Choose a destination and load the full intelligence only when you need hotel prices, weather, events, costs, and traveler content.")
        if st.button("⚡ Load full trip intelligence", type="primary", use_container_width=True, key=f"load_trip_details_{city_key(city)}"):
            st.session_state[details_key] = True
            st.rerun()
        return

    df, cmap, err = data_loader(city, data_mode)
    hotel_available = not (err or df is None or df.empty)
    if not hotel_available:
        st.info(err or "Hotel data is not available yet. Showing the available city data below.")
        df = pd.DataFrame()

    # The planner must use the selected arrival date when history contains real dates.
    selected_df = df
    if hotel_available and "arrival_dt" in df.columns:
        arrival = pd.to_datetime(df["arrival_dt"], errors="coerce")
        exact = df[arrival.dt.date == visit_date]
        if not exact.empty:
            selected_df = exact
        else:
            weekday = df[arrival.dt.day_name().eq(visit_date.strftime("%A"))]
            if not weekday.empty:
                selected_df = weekday
                st.info(f"No exact hotel records were found for {visit_date.isoformat()}; showing the historical **{visit_date.strftime('%A')}** pattern instead.")
            else:
                st.info(f"No hotel records were found for {visit_date.isoformat()}. Showing the available historical range instead.")
    prices = pd.to_numeric(selected_df.get("Best_Price", pd.Series(dtype=float)), errors="coerce").dropna()
    hotels_from = prices.min() if not prices.empty else None
    hotel_avg = prices.mean() if not prices.empty else None

    events = external_events_for_city(city)
    if events.empty:
        events = _event_rows(city)
    weather = external_weather()
    currency = external_currency()
    city_costs = city_prices_for_city(city)
    if city_costs.empty:
        city_costs = city_prices()
    food = _records("Food_Prices")
    transport = _records("Transport_Prices")
    activities = _records("Activities")

    cards = st.columns(4)
    cards[0].metric("🏨 Hotels from", f"${hotels_from:,.0f}" if hotels_from is not None else "N/A")
    cards[1].metric("📊 Typical hotel", f"${hotel_avg:,.0f}" if hotel_avg is not None else "N/A")
    cards[2].metric("📅 Events", int(len(events)))
    cards[3].metric("🧾 Hotel records", int(len(selected_df)) if hotel_available else "N/A")

    st.subheader("Quick Snapshot")
    snapshot = []
    if not weather.empty:
        w = weather[weather.get("City", pd.Series(dtype=str)).map(city_key).eq(city_key(city))] if "City" in weather.columns else weather
        if "Forecast_Date" in w.columns:
            chosen = w[w["Forecast_Date"].astype(str).eq(str(visit_date))]
            if not chosen.empty:
                w = chosen
            elif "Day" in w.columns:
                # The Weather tab stores day numbers (6, 7, 8...) under each
                # city, without a month. Match the selected calendar day
                # directly instead of relying on the parser's fallback month.
                day_values = pd.to_numeric(w["Day"], errors="coerce")
                chosen = w[day_values.eq(visit_date.day)]
                if not chosen.empty:
                    w = chosen
        if not w.empty:
            r = w.iloc[-1]
            snapshot.append({"Item": "Weather", "Summary": f"High {r.get('Temperature_Max', '—')}° / Low {r.get('Temperature_Min', '—')}°"})
    if not currency.empty:
        valid_currency = currency.dropna(subset=["Dollar"]) if "Dollar" in currency.columns else currency
        snapshot.append({"Item": "Currency", "Summary": f"{len(valid_currency)} currency rates vs USD"})
    if not city_costs.empty:
        city_cost_snapshot = city_costs[city_costs["City"].astype(str).str.casefold().eq(city.casefold())]
        for name, category in [("Food", "restaurant|food"), ("Transport", "transport")]:
            part = city_cost_snapshot[city_cost_snapshot["Category"].astype(str).str.casefold().str.contains(category, na=False)]
            if not part.empty:
                vals = pd.to_numeric(part["Price_Value"], errors="coerce").dropna()
                snapshot.append({"Item": name, "Summary": f"{vals.min():,.2f}–{vals.max():,.2f}" if not vals.empty else "Data available"})
    for name, table, value_col in [("Activities", activities, "Price")]:
        if not table.empty:
            vals = pd.to_numeric(table.get(value_col, table.get("Price_From", pd.Series(dtype=float))), errors="coerce").dropna()
            snapshot.append({"Item": name, "Summary": f"${vals.min():,.0f}–${vals.max():,.0f}" if not vals.empty else "Data available"})
    if snapshot:
        st.dataframe(pd.DataFrame(snapshot), hide_index=True, use_container_width=True)
    else:
        st.info("Additional city information is being collected. You can help by sharing your travel experience.")

    st.subheader("📅 Events in this destination")
    if events.empty:
        st.info("No active events have been added for this city yet.")
    else:
        cols = [c for c in ["Event_Name", "Date", "Event_Date", "Time", "Cost", "City_or_Venue"] if c in events.columns]
        st.dataframe(events[cols].head(20), hide_index=True, use_container_width=True)

    st.subheader("🧾 City price snapshot")
    selected_costs = city_costs[city_costs["City"].map(city_key).eq(city_key(city))] if not city_costs.empty else pd.DataFrame()
    if selected_costs.empty:
        st.info("No city-cost records were found for this destination.")
    else:
        price_cols = [c for c in ["Item_Name", "Raw_Price", "Raw_Range", "Category", "Currency"] if c in selected_costs.columns]
        st.dataframe(selected_costs[price_cols].head(30), hide_index=True, use_container_width=True)

    st.subheader("💰 Trip Cost Calculator — estimated range")
    c1, c2, c3 = st.columns(3)
    nights = c1.slider("Nights", 1, 30, 5)
    travelers = c2.slider("Travelers", 1, 10, 2)
    style = c3.selectbox("Travel style", ["Budget", "Comfort", "Premium"])
    multipliers = {"Budget": (0.75, 1.0), "Comfort": (1.0, 1.45), "Premium": (1.45, 2.25)}
    low_mult, high_mult = multipliers[style]
    base_hotel = (hotel_avg or hotels_from or 100) * nights * max(1, travelers / 2)
    known_ranges = {"Hotels": (base_hotel * low_mult, base_hotel * high_mult)}
    if not city_costs.empty:
        selected_costs = city_costs[city_costs["City"].astype(str).str.casefold().eq(city.casefold())]
        if not selected_costs.empty:
            food = selected_costs[selected_costs["Category"].astype(str).str.casefold().str.contains("restaurant|food", na=False)]
            transport = selected_costs[selected_costs["Category"].astype(str).str.casefold().str.contains("transport", na=False)]
    for key, table in [("Food", food), ("Transport", transport), ("Activities", activities)]:
        vals = pd.to_numeric(table.get("Price", table.get("Price_From", pd.Series(dtype=float))), errors="coerce").dropna() if not table.empty else pd.Series(dtype=float)
        if not vals.empty:
            factor = travelers if key == "Activities" else nights * travelers
            known_ranges[key] = (vals.min() * factor, vals.max() * factor)
    total_low = sum(x[0] for x in known_ranges.values())
    total_high = sum(x[1] for x in known_ranges.values())
    st.metric("Estimated trip cost", f"${total_low:,.0f} – ${total_high:,.0f}")
    st.caption("This is a range based on available hotel, service, and traveler-contributed data—not a fixed quote.")
    st.dataframe(pd.DataFrame([{"Item": k, "Low": round(v[0]), "High": round(v[1])} for k, v in known_ranges.items()]), hide_index=True, use_container_width=True)

    exp = _records("Travel_Experiences")
    if not exp.empty and "City" in exp.columns:
        exp = exp[exp["City"].astype(str).map(city_key).isin(["", city_key(city)])]
    if not exp.empty and "Status" in exp.columns:
        exp = exp[exp["Status"].astype(str).str.casefold().isin(["approved", "active", "featured"])]
    st.subheader("👥 Traveler Experiences")
    if exp.empty:
        st.info("No approved traveler experiences are available yet.")
    else:
        for i, (_, row) in enumerate(exp.head(10).iterrows()):
            with st.container(border=True):
                st.markdown(f"**{row.get('Contributor_Name', 'Traveler')}** · {_display_date(row.get('Experience_Date', ''), row.get('Submitted_At', ''))}")
                st.write(str(row.get("Comment", row.get("Title", ""))))
                exp_id = str(row.get("Experience_ID", f"experience-{i}"))
                event_rows = _records("Engagement_Events")
                likes = int(((event_rows.get("Event_Type", pd.Series(dtype=str)).astype(str).eq("Like")) & event_rows.get("Offer_ID", pd.Series(dtype=str)).astype(str).eq(exp_id)).sum()) if not event_rows.empty else int(float(row.get("Likes", 0) or 0))
                st.caption(f"{row.get('Experience_Type', 'Travel experience')} · {row.get('City', city)} · ♥ {likes}")
                if st.button(f"♥ Like ({likes})", key=f"experience_like_{exp_id}_{i}"):
                    if _record_like(exp_id, "Plan Your Trip", city):
                        st.success("Thanks — your like was counted once for this session.")
                    else:
                        st.info("You already liked this contribution from this session.")

    st.markdown("---")
    render_ask_travel_expert(city, compact=True)

    render_contributor_area(city)

    render_targeted_widgets("Plan Your Trip", city, limit=6)
    render_promo_codes(city, limit=6, compact=True)


def _expert_session_id():
    if not st.session_state.get("expert_session_id"):
        st.session_state["expert_session_id"] = uuid.uuid4().hex
    return st.session_state["expert_session_id"]


def _expert_event(answer_id: str, event_type: str) -> bool:
    events = _records("Answer_Engagement")
    session_id = _expert_session_id()
    if not events.empty and {"Answer_ID", "Event_Type", "Session_ID"}.issubset(events.columns):
        duplicate = events[(events["Answer_ID"].astype(str).eq(answer_id)) &
                            (events["Event_Type"].astype(str).eq(event_type)) &
                            (events["Session_ID"].astype(str).eq(session_id))]
        if not duplicate.empty:
            return False
    try:
        append_rows("Answer_Engagement", [[uuid.uuid4().hex, answer_id, event_type, session_id,
            st.session_state.get("contributor_id", ""), datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "Web"]],
            headers=NEW_TAB_HEADERS["Answer_Engagement"])
        _records.clear()
        return True
    except Exception:
        return False


def _published_expert_pairs(city: str = ""):
    questions = _records("Expert_Questions")
    answers = _records("Expert_Answers")
    if questions.empty or answers.empty:
        return pd.DataFrame()
    approved = answers[answers.get("Status", pd.Series("", index=answers.index)).astype(str).str.casefold().isin(["approved", "published", "active"])].copy()
    if "Published" in answers.columns:
        published = answers["Published"].astype(str).str.casefold().isin(["true", "yes", "1", "published"])
        approved = approved[published | answers["Status"].astype(str).str.casefold().isin(["approved", "published", "active"])]
    if approved.empty:
        return pd.DataFrame()
    if city and "City" in questions.columns:
        questions = questions[questions["City"].astype(str).map(city_key).isin(["", city_key(city)])]
    if questions.empty:
        return pd.DataFrame()
    return questions.merge(approved, left_on="Question_ID", right_on="Question_ID", suffixes=("_question", "_answer"))


def render_ask_travel_expert(city: str = "", compact: bool = False):
    """Public questions, approved answers, helpful votes, and contributor answer form."""
    if not compact:
        st.title("🧠 Ask a Travel Expert")
        st.caption("Ask about hotels, costs, transport, weather, events, or the best time to travel. Answers are reviewed before publication.")
    city_options = price_history_city_names() or external_cities()
    city_options = list(dict.fromkeys([str(x).strip() for x in city_options if str(x).strip()]))
    with st.form(f"expert_question_form_{city_key(city) if city else 'general'}"):
        c1, c2 = st.columns(2)
        selected_city = c1.selectbox("Destination", ["General / All cities"] + city_options,
            index=(city_options.index(city) + 1 if city in city_options else 0))
        category = c2.selectbox("Question category", ["Hotels", "Trip cost", "Transport", "Food", "SIM / Internet", "Events", "Best dates", "Activities", "Visa / requirements", "Other"])
        name = st.text_input("Your name (optional)")
        contact = st.text_input("Email or contact (optional)")
        travel_date = st.text_input("Travel date (optional)", placeholder="Example: 15–20 October")
        question = st.text_area("Your question", placeholder="What would you like help planning?")
        needs_data = st.checkbox("I could not find this information on the website", value=False)
        submitted = st.form_submit_button("Send question", type="primary")
    if submitted:
        if not question.strip():
            st.error("Please write your question first.")
        else:
            qid = f"Q-{uuid.uuid4().hex[:10]}"
            qcity = "" if selected_city == "General / All cities" else selected_city
            append_rows("Expert_Questions", [[qid, name.strip() or "Traveler", contact.strip(), qcity, category,
                travel_date.strip(), question.strip(), datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "Pending", "Normal", "", "FALSE", 0, ""]], headers=NEW_TAB_HEADERS["Expert_Questions"])
            if needs_data:
                append_rows("Data_Requests", [[f"REQ-{uuid.uuid4().hex[:10]}", qid, qcity, category, question.strip(), 1, "Normal", "Open", "", datetime.now().strftime("%Y-%m-%d %H:%M:%S")]], headers=NEW_TAB_HEADERS["Data_Requests"])
            _records.clear()
            st.success("Your question was received. An expert or approved contributor will answer it after review.")

    pairs = _published_expert_pairs(city)
    if not pairs.empty:
        st.subheader("💬 Helpful answers from travelers and experts")
        engagement = _records("Answer_Engagement")
        for i, (_, row) in enumerate(pairs.tail(8).iloc[::-1].iterrows()):
            answer_id = str(row.get("Answer_ID", f"answer-{i}"))
            helpful = int(((engagement.get("Answer_ID", pd.Series(dtype=str)).astype(str).eq(answer_id)) & engagement.get("Event_Type", pd.Series(dtype=str)).astype(str).eq("Helpful")).sum()) if not engagement.empty else 0
            reports = int(((engagement.get("Answer_ID", pd.Series(dtype=str)).astype(str).eq(answer_id)) & engagement.get("Event_Type", pd.Series(dtype=str)).astype(str).eq("Report")).sum()) if not engagement.empty else 0
            with st.container(border=True):
                st.markdown(f"**{row.get('Question_question', row.get('Question', 'Traveler question'))}**")
                st.write(str(row.get("Answer", "")))
                author = row.get("Contributor_Name", "Travel contributor")
                st.caption(f"Answered by {author} · {row.get('City_question', row.get('City', 'All destinations'))} · Helpful {helpful}")
                c1, c2 = st.columns(2)
                if c1.button(f"👍 Helpful ({helpful})", key=f"expert_helpful_{answer_id}_{i}"):
                    if _expert_event(answer_id, "Helpful"): st.success("Thanks — your feedback was counted.")
                    else: st.info("You already rated this answer in this session.")
                if c2.button(f"⚑ Report ({reports})", key=f"expert_report_{answer_id}_{i}"):
                    if _expert_event(answer_id, "Report"): st.warning("Thanks. The answer was reported for review.")

    if st.session_state.get("contributor_id"):
        pending = _records("Expert_Questions")
        if not pending.empty:
            pending = pending[pending.get("Status", pd.Series("", index=pending.index)).astype(str).str.casefold().isin(["pending", "new", "under review", ""])]
        if not pending.empty:
            st.subheader("✍️ Answer a traveler question")
            choices = {f"{idx}: {str(r.get('Question', ''))[:90]}": idx for idx, r in pending.tail(30).iterrows()}
            selected = st.selectbox("Choose a question", list(choices), key=f"expert_answer_select_{city_key(city) or 'all'}")
            qrow = pending.loc[choices[selected]]
            answer_text = st.text_area("Your answer", key=f"expert_answer_text_{city_key(city) or 'all'}")
            if st.button("Submit answer for review", key=f"expert_answer_submit_{city_key(city) or 'all'}"):
                if not answer_text.strip():
                    st.error("Write an answer first.")
                else:
                    aid = f"ANS-{uuid.uuid4().hex[:10]}"
                    append_rows("Expert_Answers", [[aid, qrow.get("Question_ID", ""), st.session_state.get("contributor_id", ""), st.session_state.get("contributor_name", "Contributor"), answer_text.strip(), "", "", datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "Pending Review", 0, 0, "", "FALSE"]], headers=NEW_TAB_HEADERS["Expert_Answers"])
                    append_rows("Contributor_Points_Log", [[uuid.uuid4().hex, st.session_state.get("contributor_id", ""), "Expert Answer", aid, 1, "Pending", "Submitted an answer for review", datetime.now().strftime("%Y-%m-%d %H:%M:%S"), ""]], headers=NEW_TAB_HEADERS["Contributor_Points_Log"])
                    st.success("Your answer was submitted for review.")


def render_best_dates(city: str, data_loader, data_mode: str):
    st.title(f"📅 Best Dates & Booking Advice — {city}")
    visit_date = st.date_input("📅 Planned arrival date", value=datetime.now().date(), key=f"best_dates_visit_{city}")
    df, cmap, err = data_loader(city, data_mode)
    if err or df is None or df.empty:
        st.warning(err or "Historical hotel data is not available.")
        return
    p = pd.to_numeric(df.get("Best_Price"), errors="coerce")
    valid = df.assign(_price=p).dropna(subset=["_price"])
    if valid.empty:
        st.info("More valid prices are needed for a recommendation.")
        return
    if "arrival_dt" in valid.columns:
        valid["Arrival Day"] = pd.to_datetime(valid["arrival_dt"], errors="coerce").dt.day_name()
    else:
        valid["Arrival Day"] = valid.get(cmap.get("ArrivalDay"), "Unknown")
    by_day = valid.groupby("Arrival Day")['_price'].agg(['mean', 'count']).dropna().sort_values("mean")
    st.subheader("Best Arrival Days")
    if len(by_day) >= 2:
        cheap, expensive = by_day.index[0], by_day.index[-1]
        saving = by_day.iloc[-1]['mean'] - by_day.iloc[0]['mean']
        pct = saving / by_day.iloc[-1]['mean'] * 100 if by_day.iloc[-1]['mean'] else 0
        st.success(f"Historically, **{cheap}** was about ${saving:,.0f} ({pct:.0f}%) cheaper than **{expensive}** in the selected records.")
        st.dataframe(by_day.reset_index().rename(columns={"mean": "Average Price", "count": "Records"}).round(0), hide_index=True, use_container_width=True)
    else:
        st.info(f"More arrival-day history is needed to compare days fairly. Current selection: {visit_date.strftime(chr(37)+chr(65))}.")
    if "days_before" in valid.columns:
        valid["Booking Window"] = pd.cut(pd.to_numeric(valid["days_before"], errors="coerce"), [-1, 1, 3, 7, 14, 30, 9999], labels=["0–1", "2–3", "4–7", "8–14", "15–30", "31+"])
        window = valid.groupby("Booking Window", observed=False)['_price'].agg(['mean', 'count']).dropna()
        st.subheader("Booking Window")
        if not window.empty:
            best = window['mean'].idxmin()
            window_prices = valid.loc[valid["Booking Window"] == best, "_price"].dropna()
            sample_size = len(window_prices)
            if sample_size >= 5:
                low = window_prices.quantile(0.25)
                high = window_prices.quantile(0.75)
                median = window_prices.median()
                range_text = f"${low:,.0f}–${high:,.0f}"
                st.info(f"Best observed booking window: **{best} days before arrival**. Typical historical range: **{range_text}** · Median: **${median:,.0f}** · Based on **{sample_size} records**. This is not a guaranteed future price.")
            else:
                st.info(f"Best observed booking window: **{best} days before arrival**. Only **{sample_size} records** are available, so a reliable price range is not shown yet. This is not a guaranteed future price.")
            st.dataframe(window.reset_index().rename(columns={"mean": "Average Price", "count": "Records"}).round(0), hide_index=True, use_container_width=True)
    st.subheader("Golden Window & Move Your Trip")
    if len(by_day) >= 3:
        st.write(f"**Golden Window:** Prefer the lowest-priced arrival-day pattern, currently **{by_day.index[0]}**.")
        st.write(f"**Move Your Trip:** Moving from {by_day.index[-1]} to {by_day.index[0]} could save about **${(by_day.iloc[-1]['mean'] - by_day.iloc[0]['mean']):,.0f}** on average.")
    else:
        st.info(f"A Golden Window needs more distinct historical arrival dates for {visit_date.strftime(chr(37)+chr(65))}.")


def render_advertiser_account_gate():
    if st.session_state.get("role") in {"admin", "advertiser", "contributor"}:
        return True
    st.info("To create or manage an advertising campaign, create an advertiser account or log in. Guests can still browse all public content.")
    with st.form("advertiser_signup"):
        username = st.text_input("Choose username")
        password = st.text_input("Choose password", type="password")
        email = st.text_input("Recovery email (recommended)")
        submitted = st.form_submit_button("Create advertiser account")
    if submitted:
        if not username.strip() or not password.strip():
            st.error("Username and password are required.")
        else:
            try:
                append_rows("Users", [[f"USR-{uuid.uuid4().hex[:8]}", username.strip(), password, "advertiser", "deals|campaigns|contact", "", "2099-12-31", "active", email]], headers=["User_ID", "Username", "Password_or_Hash", "Role", "Allowed_Pages", "Last_Login", "Expiry_Date", "Status", "Notes"])
                st.success("Account created. You can now log in from the main screen.")
            except Exception as exc:
                st.error(f"Could not create account: {exc}")
    return False


def render_advertiser_notice(config=None):
    settings = (config or {}).get("_settings", {})
    monthly = settings.get("monthly_campaign_price", 10)
    quarterly = settings.get("quarterly_campaign_price", 20)
    lifetime = settings.get("lifetime_listing_price", 10)
    configured_paypal = str(settings.get("paypal_email") or "").strip()
    paypal_email = configured_paypal if configured_paypal and "replace-with" not in configured_paypal.casefold() else "marketandsellbuy@gmail.com"
    phone = str(settings.get("cooperation_phone", "")).strip()
    email = str(settings.get("cooperation_email", "")).strip()
    st.info(f"Campaign pricing: **${monthly} for one month** or **${quarterly} for three months**. Every approved new campaign receives a **30-day free trial**. A lifetime directory listing is **${lifetime}**. Payment method: **PayPal — {paypal_email}**. Contact us for cooperation, partnerships, or a custom campaign.")
    contacts = []
    if phone: contacts.append(f"📞 {phone}")
    if email: contacts.append(f"✉️ {email}")
    if contacts:
        st.success("Cooperation contact: " + " · ".join(contacts))
