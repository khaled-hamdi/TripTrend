from __future__ import annotations

MODULE_VERSION = "5.4"

from datetime import datetime, timedelta
import hashlib
import html
import uuid
from typing import Any

import pandas as pd
import streamlit as st

from google_sheets_adapter import append_rows, append_records, read_tab


TAB_HEADERS = {
    "Campaign_Requests": [
        "Request_ID", "Request_Date", "Advertiser_Name", "Contact_Name", "Email", "Phone_or_WhatsApp",
        "Preferred_Contact_Method", "Advertiser_Type", "Category_ID", "Campaign_Type", "Offer_Title",
        "Short_Description", "Full_Description", "Country", "City", "Target_Pages", "Target_Audience", "Language",
        "Start_Date", "End_Date", "Selected_Plan", "Amount", "Currency", "Trial_Request", "Link_URL", "Logo_URL",
        "Image_URL", "Payment_Status", "Payment_Reference", "Payment_Submitted_At", "Payment_Deadline", "Status",
        "Admin_Notes", "Approved_By", "Approved_At",
    ],
    "Engagement_Events": [
        "Event_ID", "Event_Date", "Event_Time", "Event_Type", "Campaign_ID", "Offer_ID",
        "Creator_ID", "Page_Name", "City", "Country", "Session_ID", "Device_Type",
        "Source_Channel", "UTM_Source", "UTM_Medium", "UTM_Campaign",
    ],
    "Feedback_Messages": [
        "Message_ID", "Created_At", "Full_Name", "Email", "Phone_or_WhatsApp",
        "Preferred_Contact_Method", "Message_Type", "Subject", "Message", "Related_City",
        "Related_Campaign_ID", "Related_Offer_ID", "Source_Page", "Status", "Priority",
        "Assigned_To", "Admin_Notes", "First_Response_At", "Resolved_At", "Consent_To_Reply",
    ],
}


@st.cache_data(ttl=60, show_spinner=False)
def _read_records(tab: str) -> pd.DataFrame:
    try:
        rows = read_tab(tab)
    except Exception:
        return pd.DataFrame()
    if not rows or len(rows) < 2:
        return pd.DataFrame()
    headers = [str(x).strip() for x in rows[0]]
    body = rows[1:]
    width = len(headers)
    normalized = [(list(row) + [""] * width)[:width] for row in body]
    return pd.DataFrame(normalized, columns=headers)


def _now() -> datetime:
    return datetime.now()


def _session_id() -> str:
    raw = f"{st.session_state.get('username','visitor')}|{st.session_state.get('session_seed','')}"
    if not st.session_state.get("session_seed"):
        st.session_state["session_seed"] = uuid.uuid4().hex
        raw = f"visitor|{st.session_state['session_seed']}"
    return hashlib.sha256(raw.encode()).hexdigest()[:24]


def _track(event_type: str, campaign_id: str = "", offer_id: str = "", creator_id: str = "", page: str = "", city: str = "") -> None:
    try:
        now = _now()
        append_rows("Engagement_Events", [[
            uuid.uuid4().hex, now.strftime("%Y-%m-%d"), now.strftime("%H:%M:%S"), event_type,
            campaign_id, offer_id, creator_id, page, city, "", _session_id(), "Web", "TripTrend", "", "", "",
        ]], headers=TAB_HEADERS["Engagement_Events"])
    except Exception:
        # Analytics must never break the public page.
        pass


def _safe_date(value: Any):
    parsed = pd.to_datetime(value, errors="coerce")
    try:
        numeric = float(value)
        if 20000 <= numeric <= 80000:
            parsed = pd.Timestamp("1899-12-30") + pd.to_timedelta(numeric, unit="D")
    except Exception:
        pass
    return parsed if not pd.isna(parsed) else pd.NaT


def _active_offers() -> pd.DataFrame:
    offers = _read_records("Travel_Offers")
    # An approved Campaign_Request is publishable even when the admin has not
    # copied it manually into Travel_Offers yet.
    requests = _read_records("Campaign_Requests")
    if not requests.empty and "Status" in requests.columns:
        approved = requests[requests["Status"].astype(str).str.lower().isin(["approved", "published", "active", "featured"])].copy()
        if not approved.empty:
            mapped = pd.DataFrame({
                "Offer_ID": approved.get("Request_ID", pd.Series(index=approved.index)).astype(str),
                "Offer_Title": approved.get("Offer_Title", pd.Series("Travel campaign", index=approved.index)),
                "Advertiser_Name": approved.get("Advertiser_Name", pd.Series("Travel Partner", index=approved.index)),
                "City": approved.get("City", pd.Series("", index=approved.index)),
                "Description": approved["Short_Description"].where(approved["Short_Description"].astype(str).str.strip().ne(""), approved.get("Campaign_Type", "")) if "Short_Description" in approved.columns else approved.get("Campaign_Type", pd.Series("Approved travel campaign", index=approved.index)),
                "Short_Description": approved.get("Short_Description", pd.Series("", index=approved.index)),
                "Target_Pages": approved.get("Target_Pages", pd.Series("", index=approved.index)),
                "Link_URL": approved.get("Link_URL", approved.get("Website_URL", pd.Series("", index=approved.index))),
                "Status": approved.get("Status", pd.Series("Approved", index=approved.index)),
                "Start_Display_Date": approved.get("Start_Date", pd.Series("", index=approved.index)),
                "End_Display_Date": approved.get("End_Date", pd.Series("", index=approved.index)),
                "Offer_Type": approved.get("Advertiser_Type", pd.Series("Campaign", index=approved.index)),
                "Likes_Total": 0,
            })
            offers = pd.concat([offers, mapped], ignore_index=True) if not offers.empty else mapped
    if offers.empty:
        return offers
    now = pd.Timestamp.now().normalize()
    for col in ("Start_Display_Date", "End_Display_Date", "Campaign_Start_Date", "Campaign_End_Date"):
        if col in offers.columns:
            offers[col] = offers[col].map(_safe_date)
    status = offers.get("Status", pd.Series("Active", index=offers.index)).astype(str).str.lower()
    active = status.isin(["active", "approved", "featured", "paid active", "active trial", ""])
    if "Start_Display_Date" in offers.columns:
        active &= offers["Start_Display_Date"].isna() | (offers["Start_Display_Date"] <= now)
    if "End_Display_Date" in offers.columns:
        active &= offers["End_Display_Date"].isna() | (offers["End_Display_Date"] >= now)
    offers = offers[active].copy()
    # Likes are derived from the durable engagement log, so refresh does not reset them.
    events = _read_records("Engagement_Events")
    if not events.empty and "Event_Type" in events.columns and "Offer_ID" in events.columns:
        likes = events[events["Event_Type"].astype(str).eq("Like")].groupby("Offer_ID").size()
        ids = offers.get("Offer_ID", pd.Series(index=offers.index, dtype=str)).astype(str)
        base = pd.to_numeric(offers.get("Likes_Total", 0), errors="coerce").fillna(0) if "Likes_Total" in offers.columns else pd.Series(0, index=offers.index)
        offers["Likes_Total"] = [max(int(base.loc[i]), int(likes.get(str(v), 0))) for i, v in ids.items()]
    return offers


def _offer_card(row: pd.Series, idx: int, page_name: str = "Monthly Travel Offers", compact: bool = False) -> None:
    offer_id = str(row.get("Offer_ID", row.get("Campaign_ID", f"offer-{idx}")))
    title = str(row.get("Offer_Title", row.get("Title", "Travel Offer")))
    advertiser = str(row.get("Advertiser_Name", "Travel Partner"))
    city = str(row.get("City", "All destinations"))
    desc = str(row.get("Short_Description", row.get("Description", "Discover this travel offer.")))
    price = str(row.get("Price_From", "Contact for price"))
    with st.container(border=True):
        c1, c2 = st.columns([4, 1])
        with c1:
            st.markdown(f"### {html.escape(title)}")
            st.caption(f"{advertiser} · {city}")
            st.write(desc)
            st.write(f"**From:** {price} {row.get('Currency', 'USD')}")
        with c2:
            likes = int(float(row.get("Likes_Total", 0) or 0)) if str(row.get("Likes_Total", "")).strip() else 0
            events = _read_records("Engagement_Events")
            session_id = _session_id()
            already_liked = False
            if not events.empty and {"Event_Type", "Offer_ID", "Session_ID"}.issubset(events.columns):
                already_liked = not events[(events["Event_Type"].astype(str).eq("Like")) & (events["Offer_ID"].astype(str).eq(offer_id)) & (events["Session_ID"].astype(str).eq(session_id))].empty
            if st.button(f"♥ {likes} {'Liked' if already_liked else 'Like'}", key=f"like_{offer_id}_{idx}", disabled=already_liked):
                _track("Like", offer_id=offer_id, page=page_name, city=city)
                st.cache_data.clear()
                st.success("Liked once for this session.")
            link = str(row.get("Link_URL", "")).strip()
            if link.startswith("http"):
                if st.button("View Details", key=f"details_{offer_id}_{idx}"):
                    _track("Details_View", offer_id=offer_id, page=page_name, city=city)
                    st.session_state[f"show_offer_{offer_id}"] = True
                st.link_button("Book / Contact", link, key=f"book_{offer_id}_{idx}")
            st.markdown(f"[🔗 Share this campaign](?campaign={offer_id})")
        if st.session_state.get(f"show_offer_{offer_id}"):
            _track("Offer_View", offer_id=offer_id, page=page_name, city=city)
            st.info(str(row.get("Full_Description", row.get("Long_Description", desc))))
            st.caption("Campaign performance is based on aggregate TripTrend activity and is not a guaranteed booking count.")


def _campaign_plans(config=None):
    settings = (config or {}).get("_settings", {})
    plans = [("Free Trial - 30 Days", 0, 0)]
    for i in range(1, 5):
        name = str(settings.get(f"campaign_plan_{i}_name", "")).strip()
        if not name:
            continue
        try:
            months = int(settings.get(f"campaign_plan_{i}_months", 0))
            price = float(settings.get(f"campaign_plan_{i}_price", 0))
        except Exception:
            continue
        if months > 0 and price >= 0:
            plans.append((f"{name} - ${price:g} ({months} months)", months, price))
    return plans


def render_campaign_page(public_offer_id: str = "", config=None, mode: str = "all", city_options=()) -> None:
    """mode: "all" (gallery + form, legacy) · "gallery" (live offers only) · "submit" (the advertiser form only)."""
    if mode != "submit":
        st.title("📣 Monthly Travel Offers & Campaigns")
        st.write("Discover current travel programs, services, creator campaigns, and city offers.")
    offers = _active_offers()
    if public_offer_id:
        offers = offers[offers.get("Offer_ID", pd.Series(dtype=str)).astype(str).eq(str(public_offer_id))]
        if offers.empty:
            st.warning("This campaign is no longer available or has not been published.")
            return
        st.info("Public campaign page — share this link on social media.")
        _offer_card(offers.iloc[0], 0, page_name="Public Campaign")
        return
    if mode == "submit":
        offers = offers.iloc[0:0]
    if offers.empty and mode != "submit":
        st.info("No active offers are published yet. Be the first to create a campaign.")
    elif not offers.empty:
        c1, c2, c3 = st.columns(3)
        cities = sorted([x for x in offers.get("City", pd.Series(dtype=str)).dropna().astype(str).unique() if x])
        types = sorted([x for x in offers.get("Offer_Type", pd.Series(dtype=str)).dropna().astype(str).unique() if x])
        city = c1.selectbox("Destination", ["All"] + cities)
        offer_type = c2.selectbox("Offer type", ["All"] + types)
        sort_by = c3.selectbox("Sort by", ["Featured", "Most liked", "Newest"])
        shown = offers.copy()
        if city != "All" and "City" in shown.columns:
            shown = shown[shown["City"].astype(str).eq(city)]
        if offer_type != "All" and "Offer_Type" in shown.columns:
            shown = shown[shown["Offer_Type"].astype(str).eq(offer_type)]
        if sort_by == "Most liked" and "Likes_Total" in shown.columns:
            shown["_likes"] = pd.to_numeric(shown["Likes_Total"], errors="coerce").fillna(0)
            shown = shown.sort_values("_likes", ascending=False)
        elif sort_by == "Featured" and "Featured" in shown.columns:
            shown = shown.sort_values("Featured", ascending=False)
        for idx, (_, row) in enumerate(shown.head(30).iterrows()):
            _offer_card(row, idx)
    if mode == "gallery":
        if st.button("📢 Advertise your own campaign", key="gallery_to_advertise"):
            st.session_state["pending_page"] = "💼 Advertise"
            st.rerun()
        return
    if mode != "submit":
        st.markdown("---")
    st.subheader("Create your campaign")
    plan_labels = [x[0] for x in _campaign_plans(config)]
    st.caption("Submit one form for a free 30-day trial or choose one of the administrator-configured campaign plans. Your content is reviewed before publication.")
    if mode == "submit":
        st.session_state["show_campaign_form"] = True
    elif st.button("Create Your Campaign", type="primary"):
        st.session_state["show_campaign_form"] = True
    if st.session_state.get("show_campaign_form"):
        _render_campaign_form(config, plan_labels, city_options)


def _render_campaign_form(config=None, plan_labels=None, city_options=()) -> None:
    with st.form("campaign_request_form"):
        name = st.text_input("Advertiser or creator name *")
        contact = st.text_input("Contact person *")
        email = st.text_input("Email")
        phone = st.text_input("Phone or WhatsApp")
        advertiser_type = st.selectbox("Advertiser type", ["Company", "Blogger", "Service", "Tour Guide", "Driver", "Hotel", "Other"])
        campaign_type = st.selectbox("Campaign type", ["Tour Package", "Hotel Offer", "Travel Service", "Creator Campaign", "Seasonal Campaign", "Other"])
        title = st.text_input("Offer or campaign title *")
        ALL_DEST = "\U0001F30D All destinations (general ad)"
        # A selectbox (not free text) so the ad reliably matches the site's own city pages — a typo in free
        # text used to mean the ad silently never appeared anywhere except the general/home banner.
        city_pick = st.selectbox("City / destination this ad targets *", [ALL_DEST] + list(city_options),
                                 key="campaign_form_city",
                                 help="Choose the exact destination page this ad should appear on, or 'All destinations' "
                                      "to show it on the home page and every city as a general ad.")
        city = "General" if city_pick == ALL_DEST else city_pick
        country = st.text_input("Country")
        details = st.text_area("Description and details *")
        plans = _campaign_plans(config)
        labels = plan_labels or [x[0] for x in plans]
        plan = st.selectbox("Choose your plan", labels)
        start = st.date_input("Requested start date")
        link = st.text_input("Website or booking link")
        submitted = st.form_submit_button("Submit for Review", type="primary")
    if submitted:
        if not name.strip() or not title.strip() or not details.strip():
            st.error("Please complete the required fields.")
            return
        plan_map = {label: (months, price) for label, months, price in plans}
        trial = plan.startswith("Free")
        months, amount = plan_map.get(plan, (0, 0))
        end_date = (pd.to_datetime(start) + pd.DateOffset(months=int(months))).date().isoformat() if months else ""
        record = {
            "Request_ID": f"REQ-{uuid.uuid4().hex[:10]}", "Request_Date": _now().strftime("%Y-%m-%d %H:%M:%S"),
            "Advertiser_Name": name, "Contact_Name": contact, "Email": email, "Phone_or_WhatsApp": phone,
            "Advertiser_Type": advertiser_type, "Campaign_Type": campaign_type, "Offer_Title": title,
            "Short_Description": details.strip()[:160], "Full_Description": details.strip(),
            "Country": country, "City": city, "Target_Pages": "Monthly Travel Offers", "Start_Date": str(start),
            "End_Date": end_date, "Selected_Plan": plan, "Amount": amount, "Currency": "USD", "Trial_Request": trial,
            "Link_URL": link.strip(), "Payment_Status": "Pending Payment" if not trial else "Not Required",
            "Status": "Pending Review",
        }
        try:
            # written by header NAME, so any column order in the sheet is safe
            append_records("Campaign_Requests", [record], default_headers=TAB_HEADERS["Campaign_Requests"])
            st.success("Your campaign request was submitted for review.")
            if not trial:
                st.info("Payment is reviewed manually. The campaign is not published until payment is confirmed.")
        except Exception as exc:
            st.error(f"Could not submit the request: {exc}")


def render_creator_hub() -> None:
    st.title("🎥 TripTrend Creator Hub")
    st.write("Discover travel bloggers and creators across Facebook, Instagram, YouTube, TikTok, and X.")
    creators = _read_records("Creators")
    profiles = _read_records("Creator_Profiles")
    content = _read_records("Creator_Content")
    if creators.empty:
        st.info("No creator profiles are published yet.")
        return
    for idx, (_, creator) in enumerate(creators.head(50).iterrows()):
        cid = str(creator.get("Creator_ID", idx))
        with st.container(border=True):
            st.subheader(str(creator.get("Creator_Name", "Travel Creator")))
            st.write(str(creator.get("Bio", creator.get("Primary_Niche", "Travel content creator"))))
            if not profiles.empty and "Creator_ID" in profiles.columns:
                prof = profiles[profiles["Creator_ID"].astype(str) == cid]
                for _, p in prof.iterrows():
                    url = str(p.get("Profile_URL", ""))
                    if url.startswith("http"):
                        st.link_button(str(p.get("Platform", "Profile")), url)
            if not content.empty and "Creator_ID" in content.columns:
                st.markdown("**Featured topics**")
                st.dataframe(content[content["Creator_ID"].astype(str) == cid].head(5), hide_index=True, use_container_width=True)


def render_contact_page() -> None:
    st.title("✉️ Contact, Feedback & Support")
    st.write("Send a question, complaint, suggestion, campaign request, or report about an offer.")
    with st.form("feedback_form"):
        name = st.text_input("Your name *")
        email = st.text_input("Email")
        contact = st.text_input("Phone or WhatsApp")
        kind = st.selectbox("Message type", ["Question", "Complaint", "Suggestion", "Report an Offer", "Technical Issue", "Partnership", "Other"])
        subject = st.text_input("Subject")
        message = st.text_area("Message *", height=160)
        city = st.text_input("Related city, if any")
        consent = st.checkbox("I agree that TripTrend may use my contact details to reply.")
        submitted = st.form_submit_button("Send Message", type="primary")
    if submitted:
        if not name.strip() or not message.strip() or not consent:
            st.error("Please enter your name and message and allow us to reply.")
            return
        try:
            append_rows("Feedback_Messages", [[
                f"MSG-{uuid.uuid4().hex[:10]}", _now().strftime("%Y-%m-%d %H:%M:%S"), name, email, contact,
                "Email" if email else "Phone", kind, subject, message, city, "", "", st.session_state.get("current_page", "Contact"),
                "New", "Normal", "", "", "", "", True,
            ]], headers=TAB_HEADERS["Feedback_Messages"])
            st.success("Your message was sent successfully.")
        except Exception as exc:
            st.error(f"Could not send your message: {exc}")


def render_public_campaign_report(offer_id: str) -> None:
    offers = _read_records("Travel_Offers")
    if offers.empty or "Offer_ID" not in offers.columns:
        st.info("Public report is not available yet.")
        return
    row = offers[offers["Offer_ID"].astype(str) == str(offer_id)]
    if row.empty:
        st.info("Campaign not found.")
        return
    row = row.iloc[0]
    events = _read_records("Engagement_Events")
    if events.empty:
        st.info("The campaign report will appear after the first interactions.")
        return
    events = events[events.get("Offer_ID", pd.Series(dtype=str)).astype(str) == str(offer_id)]
    counts = events.get("Event_Type", pd.Series(dtype=str)).value_counts()
    st.subheader(f"Campaign Performance: {row.get('Offer_Title', 'Travel Offer')}")
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Views", int(counts.get("Offer_View", 0) + counts.get("Details_View", 0)))
    c2.metric("Likes", int(counts.get("Like", 0)))
    c3.metric("Clicks", int(counts.get("Booking_Click", 0) + counts.get("Ad_Click", 0)))
    c4.metric("Updated", _now().strftime("%Y-%m-%d"))
    st.caption("Aggregate TripTrend activity only; these figures are not guaranteed bookings.")
