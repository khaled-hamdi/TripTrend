from __future__ import annotations

MODULE_VERSION = "5.5"
from datetime import datetime
import uuid
import pandas as pd
import streamlit as st
from google_sheets_adapter import append_rows, read_tab, replace_tab
from triptrend_new_features_v2 import NEW_TAB_HEADERS, _records
import triptrend_insights_v3 as ins


def _append(tab, values):
    append_rows(tab, [values], headers=NEW_TAB_HEADERS.get(tab))


def _set_status(tab, row_index, status):
    st.cache_data.clear()          # always edit the CURRENT sheet, never a cached copy
    rows = read_tab(tab)
    if not rows or row_index + 1 >= len(rows):
        return False
    headers = [str(x).strip() for x in rows[0]]
    body = [(list(r) + [''] * len(headers))[:len(headers)] for r in rows[1:]]
    if 'Status' not in headers:
        return False
    body[row_index][headers.index('Status')] = status
    replace_tab(tab, [headers] + body)
    return True


def _is_pending(value) -> bool:
    """Recognize the status labels used by forms and legacy Sheets tabs."""
    normalized = str(value or '').strip().casefold()
    return normalized in {'', 'new', 'pending', 'pending review', 'submitted', 'awaiting approval', 'under review'} or 'pending' in normalized or 'review' in normalized


def _row_label(row, tab: str) -> str:
    for field in ('Title', 'Offer_Title', 'Campaign_Name', 'Subject', 'Short title', 'Question', 'Comment', 'Message', 'Partner_Name', 'Advertiser_Name', 'Contributor_Name', 'Display_Name', 'Name'):
        value = str(row.get(field, '')).strip()
        if value:
            return value[:90]
    return f'{tab} submission'


def _set_fields(tab, row_index, updates):
    st.cache_data.clear()
    rows = read_tab(tab)
    if not rows or row_index + 1 >= len(rows):
        return False
    headers = [str(x).strip() for x in rows[0]]
    body = [(list(r) + [''] * len(headers))[:len(headers)] for r in rows[1:]]
    for field, value in updates.items():
        if field in headers:
            body[row_index][headers.index(field)] = value
    replace_tab(tab, [headers] + body)
    return True


def _award_contributor_points(contributor_id, amount, reference_id, reason):
    if not str(contributor_id).strip():
        return
    contributors = _records("Contributors")
    if not contributors.empty and "Contributor_ID" in contributors.columns:
        matches = contributors[contributors["Contributor_ID"].astype(str).eq(str(contributor_id))]
        if not matches.empty:
            idx = matches.index[0]
            current = int(float(matches.iloc[0].get("Points", 0) or 0))
            total = current + int(amount)
            level = "New Contributor" if total < 10 else "Travel Contributor" if total < 50 else "Travel Insider" if total < 150 else "City Expert" if total < 500 else "Top Travel Expert"
            _set_fields("Contributors", idx, {"Points": total, "Level": level, "Last_Login": datetime.now().strftime("%Y-%m-%d %H:%M:%S")})
    append_rows("Contributor_Points_Log", [[uuid.uuid4().hex, contributor_id, "Expert Answer", reference_id, amount, "Approved", reason, datetime.now().strftime("%Y-%m-%d %H:%M:%S"), st.session_state.get("username", "admin")]], headers=NEW_TAB_HEADERS["Contributor_Points_Log"])


def render_expert_admin():
    st.subheader("🧠 Ask a Travel Expert")
    st.caption("Review visitor questions, approve contributor answers, and track requests for missing data.")
    questions = _records("Expert_Questions")
    answers = _records("Expert_Answers")
    requests = _records("Data_Requests")
    q_pending = questions[questions.get("Status", pd.Series("", index=questions.index)).map(_is_pending)] if not questions.empty else questions
    a_pending = answers[answers.get("Status", pd.Series("", index=answers.index)).map(_is_pending)] if not answers.empty else answers
    r_open = requests[~requests.get("Status", pd.Series("", index=requests.index)).astype(str).str.casefold().isin(["closed", "completed", "rejected"])] if not requests.empty else requests
    def _under_review(frame):
        if frame is None or frame.empty or "Status" not in frame.columns:
            return frame.iloc[0:0] if frame is not None else frame
        return frame[frame["Status"].astype(str).str.strip().str.casefold().eq("under review")]
    q_review = _under_review(q_pending)
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("New questions", len(q_pending) - len(q_review), help="Waiting for you. Questions you marked 'Under review' are counted separately.")
    c2.metric("Under review", len(q_review))
    c3.metric("Pending answers", len(a_pending))
    c4.metric("Open data requests", len(r_open))

    st.markdown("#### Visitor questions")
    if questions.empty:
        st.info("No questions have been submitted yet.")
    else:
        st.dataframe(questions.tail(50), hide_index=True, use_container_width=True)
        if not q_pending.empty:
            choices = {f"{idx}: {_row_label(row, 'Expert_Questions')}"[:120]: idx for idx, row in q_pending.iterrows()}
            selected = st.selectbox("Select a question", list(choices), key="expert_admin_question")
            idx = choices[selected]
            row = q_pending.loc[idx]
            st.info(f"{row.get('Question', '')}\n\nDestination: {row.get('City', '') or 'All cities'} · Category: {row.get('Category', '')}")
            c1, c2 = st.columns(2)
            if c1.button("Mark under review", key="expert_mark_review"):
                if _set_fields("Expert_Questions", idx, {"Status": "Under Review"}): st.cache_data.clear(); st.rerun()
            if c2.button("Close question", key="expert_close_question"):
                if _set_fields("Expert_Questions", idx, {"Status": "Closed"}): st.cache_data.clear(); st.rerun()

    st.markdown("#### Contributor answers")
    if answers.empty:
        st.info("No contributor answers have been submitted yet.")
    else:
        st.dataframe(answers.tail(50), hide_index=True, use_container_width=True)
        if not a_pending.empty:
            choices = {f"{idx}: {_row_label(row, 'Contributor_Answers')}"[:120]: idx for idx, row in a_pending.iterrows()}
            selected = st.selectbox("Select an answer", list(choices), key="expert_admin_answer")
            idx = choices[selected]
            row = a_pending.loc[idx]
            st.write(str(row.get("Answer", "")))
            c1, c2 = st.columns(2)
            if c1.button("✅ Approve and publish answer", key="expert_approve_answer"):
                if _set_fields("Expert_Answers", idx, {"Status": "Approved", "Published": "TRUE", "Approved_By": st.session_state.get("username", "admin")}):
                    _award_contributor_points(row.get("Contributor_ID", ""), 5, row.get("Answer_ID", ""), "Approved helpful expert answer")
                    qid = str(row.get("Question_ID", ""))
                    if not questions.empty and "Question_ID" in questions.columns:
                        matches = questions[questions["Question_ID"].astype(str).eq(qid)]
                        for qidx in matches.index:
                            _set_fields("Expert_Questions", qidx, {"Status": "Answered", "Answer_ID": row.get("Answer_ID", ""), "Published": "TRUE"})
                    st.cache_data.clear(); st.rerun()
            if c2.button("❌ Reject answer", key="expert_reject_answer"):
                if _set_fields("Expert_Answers", idx, {"Status": "Rejected", "Published": "FALSE", "Approved_By": st.session_state.get("username", "admin")}): st.cache_data.clear(); st.rerun()

    st.markdown("#### Requested missing data")
    if requests.empty:
        st.info("No missing-data requests have been created yet.")
    else:
        st.dataframe(requests.tail(50), hide_index=True, use_container_width=True)


def render_content_admin():
    st.subheader("🧩 Content, Events, Experiences & Partners")
    st.caption("Manage the new travel data from the Admin Panel. Google Sheets remains the backend; no manual sheet editing is required.")
    tabs = st.tabs(["Events", "Traveler Experiences", "Affiliate Widgets", "Contributors", "Moderation", "🧠 Ask Experts"])
    with tabs[0]:
        with st.form("admin_add_event"):
            c1, c2 = st.columns(2)
            city = c1.text_input("City *")
            country = c2.text_input("Country")
            name = c1.text_input("Event name *")
            kind = c2.text_input("Event type")
            start = c1.date_input("Start date")
            end = c2.date_input("End date")
            location = st.text_input("Location")
            desc = st.text_area("Description")
            link = st.text_input("Event link")
            ok = st.form_submit_button("Add event")
        if ok:
            if not city.strip() or not name.strip(): st.error("City and event name are required.")
            else:
                _append("Events", [f"EV-{uuid.uuid4().hex[:8]}", city, country, name, kind, start, end, location, desc, link, "", "Active", datetime.now().strftime("%Y-%m-%d %H:%M:%S")])
                st.success("Event added.")
        events = _records("Events")
        if not events.empty: st.dataframe(events.tail(20), hide_index=True, use_container_width=True)
    with tabs[1]:
        with st.form("admin_add_experience"):
            c1, c2 = st.columns(2)
            contributor = c1.text_input("Contributor name *")
            city = c2.text_input("City *")
            kind = c1.selectbox("Experience type", ["Price", "Weather", "Service", "Hotel", "Transport", "Food", "Activity", "Other"])
            date = c2.date_input("Experience date")
            title = st.text_input("Short title")
            comment = st.text_area("Traveler comment *")
            value = st.text_input("Value (optional)")
            unit = st.text_input("Unit (optional)")
            ok = st.form_submit_button("Add and approve experience")
        if ok:
            if not contributor.strip() or not city.strip() or not comment.strip(): st.error("Contributor, city, and comment are required.")
            else:
                _append("Travel_Experiences", [f"EXP-{uuid.uuid4().hex[:8]}", "", contributor, city, "", kind, title, comment, value, unit, date, datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "Approved", 0, st.session_state.get("username", "admin")])
                st.success("Experience added and approved.")
        exp = _records("Travel_Experiences")
        if not exp.empty: st.dataframe(exp.tail(20), hide_index=True, use_container_width=True)
    with tabs[2]:
        with st.form("admin_add_widget"):
            c1, c2 = st.columns(2)
            partner = c1.text_input("Partner name *")
            category = c2.selectbox("Category", ["Flights", "Hotels", "Car Rentals", "Travel SIM", "Sim Card", "Airport Transfer", "Luggage Storage", "Tours", "Restaurants", "Tour Guides", "Other"])
            city = c1.text_input("City (blank = all cities) — use the exact city name e.g. 'Dubai' so a Weather/Currency widget shows only on that city's page")
            page_choices = ["Plan Your Trip", "Flights", "Best Dates", "Hotel of the Day", "Deal Radar", "Traveler Guide", "Exclusive Deals", "Dashboard"]
            pages = ", ".join(c2.multiselect("Target pages", page_choices, default=["Plan Your Trip"]))
            placement = c1.selectbox("Placement", ["City Hub", "Inline", "Sidebar", "Featured", "Services"])
            widget_type = c2.selectbox("Type", ["Link", "Widget HTML", "Iframe", "Banner"])
            url = st.text_input("Affiliate URL")
            code = st.text_area("Widget/iframe HTML (optional)")
            desc = st.text_input("One-line description")
            promo_code = st.text_input("Promo code (optional)", placeholder="WELCOME10")
            promo_text = st.text_input("Promo description", placeholder="10% off your first booking")
            promo_expires = st.text_input("Promo expiry date (optional)", placeholder="2026-12-31")
            promo_terms = st.text_input("Promo terms (optional)", placeholder="New customers only")
            priority = st.number_input("Priority", min_value=1, value=1, step=1)
            height = st.number_input("Widget height (px) — flight/hotel search forms need 450-600", min_value=100, value=520, step=20)
            start_date = c2.date_input("Start date")
            end_date = c1.date_input("End date")
            ok = st.form_submit_button("Add partner/widget")
        if ok:
            if not partner.strip(): st.error("Partner name is required.")
            elif not url.strip() and not code.strip(): st.error("Provide an affiliate URL or widget code.")
            else:
                if end_date < start_date:
                    st.error("End date cannot be before start date.")
                else:
                    _append("Affiliate_Widgets", [f"WID-{uuid.uuid4().hex[:8]}", partner, category, city, pages, placement, widget_type, code, url, desc, priority, start_date.isoformat(), end_date.isoformat(), "Active", promo_code.strip(), promo_text.strip(), promo_expires.strip(), promo_terms.strip(), int(height)])
                    st.cache_data.clear()
                    st.success("Partner/widget added. It will appear in the selected context.")
        widgets = _records("Affiliate_Widgets")
        if not widgets.empty:
            health = ins.widget_status(widgets)
            hidden = health[~health["visible"]]
            if not hidden.empty:
                st.warning(f"{len(hidden)} widget(s) are NOT visible to visitors:")
                st.dataframe(hidden[["Partner_Name", "Category", "reason"]], hide_index=True, use_container_width=True)
                pick = st.selectbox("Fix a hidden widget", list(hidden.index), format_func=lambda i: f"{hidden.loc[i, 'Partner_Name']} — {hidden.loc[i, 'reason']}", key="widget_fix_pick")
                if st.button("Extend to 2027-12-31 and activate", key="widget_fix_btn"):
                    if _set_fields("Affiliate_Widgets", int(pick), {"End_Date": "2027-12-31", "Status": "Active"}):
                        st.cache_data.clear(); st.success("Widget extended."); st.rerun()
            st.dataframe(widgets.tail(20), hide_index=True, use_container_width=True)
        st.markdown("#### 🗂️ Directory listing (free by default — companies can also add themselves from ?directory=1)")
        with st.form("admin_add_directory_listing"):
            d1, d2 = st.columns(2)
            d_name = d1.text_input("Business / creator name *")
            d_type = d2.selectbox("Partner type", ["Company", "Blogger", "Tour Guide", "Driver", "Restaurant", "Service", "Other"])
            d_category = d1.text_input("Category", value="Travel service")
            d_city = d2.text_input("City (blank = all cities)")
            d_short = d1.text_input("Short description")
            d_full = d2.text_area("Full description")
            d_phone = d1.text_input("Phone / WhatsApp")
            d_email = d2.text_input("Email")
            d_url = d1.text_input("Website URL")
            d_social = d2.text_input("Social link")
            d_offer = d1.text_input("Offer type", value="Free directory listing")
            d_promo = d2.text_input("Promo code (optional)")
            d_promo_text = d1.text_input("Promo text (optional)")
            d_price = d2.number_input("Listing price (0 = free listing)", min_value=0.0, value=0.0, step=1.0)
            d_featured = st.checkbox("Featured listing")
            d_ok = st.form_submit_button("Add directory listing", type="primary")
        if d_ok:
            if not d_name.strip():
                st.error("Business / creator name is required.")
            else:
                now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                _append("Travel_Partners", [f"PART-{uuid.uuid4().hex[:8]}", d_name.strip(), d_type, d_category.strip(), d_city.strip(), "", d_short.strip(), d_full.strip(), d_phone.strip(), d_phone.strip(), d_email.strip(), d_url.strip(), d_social.strip(), "", "", "", d_offer.strip(), "", d_promo.strip(), d_promo_text.strip(), "", d_price, ("Paid" if d_price > 0 else "Free"), "Active", "TRUE" if d_featured else "FALSE", now, now])
                st.cache_data.clear()
                st.success("Directory listing added and published.")
    with tabs[3]:
        contributors = _records("Contributors")
        if contributors.empty: st.info("No contributors yet.")
        else: st.dataframe(contributors.sort_values("Points", ascending=False), hide_index=True, use_container_width=True)
    with tabs[4]:
        st.caption("Review visitor-submitted content here. Select a pending row, then approve or reject it. Changes are written to Google Sheets immediately.")
        moderation_tabs = [
            "Campaign_Requests", "Travel_Experiences", "Feedback_Messages",
            "Traveler_Questions", "Contributor_Answers", "Advertisements",
            "Travel_Offers", "Creator_Offers", "Affiliate_Widgets", "Travel_Partners", "Collaboration_Requests",
        ]
        pending_total = 0
        for tab in moderation_tabs:
            records = _records(tab)
            if not records.empty and 'Status' in records.columns:
                pending_total += int(records['Status'].map(_is_pending).sum())
        st.metric("Pending items awaiting review", pending_total)
        for tab in moderation_tabs:
            st.markdown(f"**{tab}**")
            records = _records(tab)
            if records.empty: st.info("No records.")
            else:
                view = records.tail(50).copy()
                st.dataframe(view, hide_index=True, use_container_width=True)
                if 'Status' in view.columns:
                    pending = view[view['Status'].map(_is_pending)]
                    if not pending.empty:
                        choices = {}
                        for idx, row in pending.iterrows():
                            choices[f"{idx}: {_row_label(row, tab)}"] = idx
                        selected = st.selectbox(f"Select pending {tab} row", list(choices), key=f"moderate_{tab}")
                        idx = choices[selected]
                        c1, c2 = st.columns(2)
                        if c1.button(f"✅ Approve {tab}", key=f"approve_{tab}"):
                            if _set_status(tab, idx, 'Approved'):
                                st.success(f'{tab} item approved.'); st.cache_data.clear(); st.rerun()
                        if c2.button(f"❌ Reject {tab}", key=f"reject_{tab}"):
                            if _set_status(tab, idx, 'Rejected'):
                                st.warning(f'{tab} item rejected.'); st.cache_data.clear(); st.rerun()
                    else:
                        st.caption("No pending items in this tab.")
    with tabs[5]:
        render_expert_admin()


# ---------------- campaign requests: repair + link editor ----------------
LEGACY_CAMPAIGN_HEADERS = ["Request_ID", "Request_Date", "Advertiser_Name", "Contact_Name", "Email", "Phone_or_WhatsApp", "Advertiser_Type",
                           "Campaign_Type", "Offer_Title", "Country", "City", "Target_Pages", "Selected_Plan", "Amount", "Currency",
                           "Trial_Request", "Start_Date", "End_Date", "Payment_Status", "Payment_Reference", "Status", "Admin_Notes",
                           "Approved_By", "Approved_At"]
_KNOWN_STATUS = {"pending review", "approved", "rejected", "under review", "published", "active", "featured"}


def realign_campaign_rows(rows):
    """Rows saved by the old form (24 values in a fixed order) sit under the wrong headers in a wider sheet.
    Returns (fixed_rows, number_fixed). Admin edits made later (Status / Approved_By ...) are kept."""
    if not rows or len(rows) < 2:
        return rows, 0
    headers = [str(h).strip() for h in rows[0]]
    n = len(headers)
    if n <= 24 or "Status" not in headers or headers[20] == "Status":
        return rows, 0
    pos = {h: i for i, h in enumerate(headers)}
    out, fixed = [rows[0]], 0
    for r in rows[1:]:
        r = (list(r) + [""] * n)[:n]
        legacy = dict(zip(LEGACY_CAMPAIGN_HEADERS, r[:24]))
        if str(r[0]).startswith("REQ-") and str(r[20]).strip().lower() in _KNOWN_STATUS and str(r[pos["Offer_Title"]]).strip() != str(legacy["Offer_Title"]).strip():
            for k in ("Status", "Admin_Notes", "Approved_By", "Approved_At"):
                v = str(r[pos[k]]).strip()
                if v:
                    legacy[k] = r[pos[k]]            # keep what the admin changed after submission
            if not str(legacy.get("Trial_Request", "")).strip():
                legacy["Trial_Request"] = ""
            new = [legacy.get(h, "") for h in headers]
            out.append(new)
            fixed += 1
        else:
            out.append(r)
    return out, fixed


def render_campaign_tools():
    with st.expander("🛠️ Campaign requests — fix wrong columns / add the missing link", expanded=False):
        st.caption("If a campaign was approved but does not appear, or its data sits under the wrong column titles, use this. "
                   "Old submissions did not save the link or the description. / لو الإعلان اتوافق عليه وماظهرش، أو بياناته في أعمدة غلط، استخدم الأداة دي.")
        # This used to clear EVERY cache and re-read the sheet on every single Admin page view (whether or
        # not this expander was opened), which was a major cause of hitting Google's 60-reads/minute quota.
        # Now it only reads when the admin explicitly asks it to.
        if st.button("🔍 Check campaign requests now", key="campaign_tools_scan"):
            st.cache_data.clear()
            try:
                st.session_state["campaign_tools_rows"] = read_tab("Campaign_Requests")
            except Exception as exc:
                st.error(f"Could not read Campaign_Requests right now (Google Sheets may be rate-limited — wait a minute and try again): {exc}")
                st.session_state.pop("campaign_tools_rows", None)
        rows = st.session_state.get("campaign_tools_rows")
        if rows is None:
            st.caption("Not checked yet — click the button above.")
            return
        if not rows or len(rows) < 2:
            st.info("No campaign requests yet.")
            return
        fixed_rows, n_fix = realign_campaign_rows(rows)
        if n_fix:
            st.warning(f"{n_fix} request(s) were saved under the wrong column titles.")
            headers = fixed_rows[0]
            show = pd.DataFrame([[r[headers.index(c)] if c in headers else "" for c in ("Request_ID", "Advertiser_Name", "Offer_Title", "City", "Status")] for r in fixed_rows[1:]],
                                columns=["Request_ID", "Advertiser", "Offer title", "City", "Status"])
            st.dataframe(show, hide_index=True, use_container_width=True)
            ok = st.checkbox("I made a copy of the Google Sheet first", key="campaign_fix_backup")
            if st.button(f"Fix {n_fix} request(s)", disabled=not ok, key="campaign_fix_btn"):
                replace_tab("Campaign_Requests", fixed_rows)
                st.session_state.pop("campaign_tools_rows", None)
                st.success("Fixed. Now add each ad's link below, then it can appear at the top of the site.")
                st.rerun()
        else:
            st.success("All requests are in the right columns.")
        records = _records("Campaign_Requests")
        if records.empty:
            return
        st.session_state.setdefault("campaign_tools_rows", rows)
        st.markdown("**Add or change an ad's link and text**")
        pick = st.selectbox("Request", list(records.index), key="campaign_edit_pick",
                            format_func=lambda i: f"{records.loc[i].get('Request_ID', '')} · {records.loc[i].get('Offer_Title', '')} · {records.loc[i].get('Status', '')}")
        cur = records.loc[pick]
        link = st.text_input("Link (https://…)", value=str(cur.get("Link_URL", "")), key="campaign_edit_link")
        short = st.text_input("Short text shown in the banner (max 160 characters)", value=str(cur.get("Short_Description", "")), max_chars=160, key="campaign_edit_short")
        title = st.text_input("Title", value=str(cur.get("Offer_Title", "")), key="campaign_edit_title")
        if st.button("Save", key="campaign_edit_save"):
            if link.strip() and not link.strip().lower().startswith(("http://", "https://")):
                st.error("The link must start with https://")
            elif _set_fields("Campaign_Requests", int(pick), {"Link_URL": link.strip(), "Short_Description": short.strip(), "Offer_Title": title.strip()}):
                st.success("Saved.")
                st.rerun()
