"""TripTrend Student Hub: one section inside the site with three parts that stay separate
(Find Accommodation / Student Community / List Your Property) plus a budget calculator and a moving checklist.

Storage = four small Google-Sheet tabs created on first use. Trust model:
  - Student Experience  : advice from students (never a commercial offer)
  - Verified Provider   : reply/listing from a provider holding a code issued by the admin after checking them
  - Sponsored Offer     : paid/promotional content, always labelled; created by the admin only
"""
from __future__ import annotations

MODULE_VERSION = "5.2"

import hashlib
import hmac
import re
import secrets
import uuid
from datetime import date, datetime, timedelta
from urllib.parse import quote_plus

import pandas as pd
import streamlit as st

from google_sheets_adapter import append_rows

STUDENT_PAGE = "🎓 Student Hub"
SECTIONS = {"stay": "🏠 Find Accommodation", "community": "💬 Community", "list": "➕ List Your Property",
            "provider": "🏢 Provider Area", "budget": "🧮 Budget Calculator", "checklist": "✅ Moving Checklist"}
LEAD_STATUSES = ["New", "Contacted", "Viewing booked", "Rented via TripTrend", "Closed"]
PROPERTY_TYPES = ["Room in shared flat", "Private room", "Studio", "Apartment", "Student residence / dorm", "Other"]
PROVIDER_TYPES = ["Owner", "Real-estate office", "Company / residence operator", "Agent"]
TOPICS = ["Housing", "Area & transport", "Costs", "Contracts & deposits", "University & admission", "Daily life", "Other"]

HEADERS = {
    "Student_Listings": ["Listing_ID", "Provider_ID", "Provider_Name", "Provider_Type", "Contact_WhatsApp", "Link_URL", "City", "Area",
                         "University", "Property_Type", "Price_Monthly", "Currency", "Bills_Included", "Available_From",
                         "Distance_To_Campus_Km", "Description", "Verified", "Sponsored", "Status", "Created_At", "Expires_At", "Admin_Notes"],
    "Student_Posts": ["Post_ID", "Parent_ID", "Created_At", "Author_Name", "Author_Kind", "Student_Status", "University", "City",
                      "Topic", "Title", "Body", "Budget", "Provider_ID", "Link_URL", "Status", "Admin_Notes"],
    "Student_Providers": ["Provider_ID", "Name", "Provider_Type", "Contact", "City", "Code_Hash", "Verified", "Status", "Notes", "Created_At"],
    "Student_Leads": ["Lead_ID", "Created_At", "Listing_ID", "Provider_ID", "Provider_Name", "Student_Name", "Student_Contact", "University",
                      "Move_In", "Budget", "Message", "Consent", "Status", "Notes"],
    "Student_Costs": ["City", "Currency", "Food_Monthly", "Transport_Monthly", "Utilities_Monthly", "Internet_Monthly", "Misc_Monthly", "Notes"],
}

CHECKLIST = {
    "Before you rent": ["Compare at least 3 options and note the total monthly cost (rent + bills)", "Ask what the deposit is and when/how it is returned",
                        "Check the distance and travel time to your university", "Ask who else lives there and how many share the kitchen/bathroom"],
    "Contract": ["Read the full contract before paying anything", "Check the contract length, notice period and renewal terms",
                 "Make sure the landlord/agent name on the contract matches the person you pay", "Get a signed receipt for every payment"],
    "Money & insurance": ["Set up a way to pay rent that leaves a record (bank transfer rather than cash)", "Check whether contents / liability insurance is required or sensible",
                          "Keep a copy of your passport/ID, admission letter and contract in a safe place", "Plan your first-month budget with the Budget Calculator"],
    "Bills & internet": ["Find out which bills are included (electricity, water, gas, internet)", "Ask for the internet speed and provider",
                         "Record meter readings on the day you move in"],
    "Getting around": ["Check the nearest public transport and the student pass options", "Plan your route from home to campus at rush hour"],
    "Move-in": ["Photograph every room and any damage on day one", "Check the locks, heating/cooling, hot water and appliances",
                "Buy or confirm the essentials: bedding, kitchen basics, adapters", "Save emergency numbers and your landlord's contact details"],
}
CHECKLIST_FUTURE = ["Keep your admission/visa timeline in mind when choosing a move-in date",
                    "Avoid paying a large deposit for a place you haven't seen or can't verify (ask for a video call tour)",
                    "Ask current students of your university about the area (Community section)"]

DEFAULT_COSTS = {"Food_Monthly": 200, "Transport_Monthly": 50, "Utilities_Monthly": 60, "Internet_Monthly": 25, "Misc_Monthly": 80}


# ---------------- pure helpers (testable) ----------------
def hash_code(code: str) -> str:
    return hashlib.sha256(str(code).strip().encode()).hexdigest()


def new_provider_code() -> str:
    return "PRV-" + secrets.token_hex(4).upper()


_URL = re.compile(r"(https?://|www\.|\b[a-z0-9-]+\.(com|net|org|io|co|me|ly)\b)", re.I)
_PHONE = re.compile(r"(\+?\d[\d\s().-]{7,}\d)")


def has_contact_details(text: str) -> bool:
    t = str(text or "")
    return bool(_URL.search(t) or _PHONE.search(t) or "@" in t)


def safe_url(u) -> str:
    u = str(u or "").strip()
    return u if u.lower().startswith(("http://", "https://")) else ""


def truthy(v) -> bool:
    return str(v).strip().lower() in {"true", "1", "yes", "y"}


def provider_for_code(providers: pd.DataFrame, code: str):
    """Returns the provider row (Series) when the code matches an active, verified provider."""
    if providers is None or providers.empty or not str(code or "").strip() or "Code_Hash" not in providers.columns:
        return None
    h = hash_code(code)
    for _, r in providers.iterrows():
        if hmac.compare_digest(str(r.get("Code_Hash", "")), h) and truthy(r.get("Verified")) \
                and str(r.get("Status", "Active")).strip().lower() in {"active", ""}:
            return r
    return None


def live_listings(df: pd.DataFrame, today: date | None = None) -> pd.DataFrame:
    if df is None or df.empty:
        return pd.DataFrame(columns=HEADERS["Student_Listings"])
    today = pd.Timestamp(today or date.today())
    d = df[df["Status"].astype(str).str.lower().eq("active")].copy()
    exp = pd.to_datetime(d["Expires_At"].replace("", None), errors="coerce")
    d = d[exp.isna() | (exp >= today)]
    d["_price"] = pd.to_numeric(d["Price_Monthly"], errors="coerce")
    d["_km"] = pd.to_numeric(d["Distance_To_Campus_Km"], errors="coerce")
    return d


def filter_listings(df, city="", university="", max_price=None, ptype="", bills_only=False, verified_only=False, sort="Best match"):
    d = df.copy()
    if city:
        d = d[d["City"].astype(str).str.casefold().eq(city.casefold())]
    if university.strip():
        d = d[d["University"].astype(str).str.contains(university.strip(), case=False, na=False, regex=False)]
    if max_price:
        d = d[d["_price"].le(float(max_price))]
    if ptype and ptype != "All":
        d = d[d["Property_Type"].astype(str).eq(ptype)]
    if bills_only:
        d = d[d["Bills_Included"].map(truthy)]
    if verified_only:
        d = d[d["Verified"].map(truthy)]
    d = d.assign(_spons=d["Sponsored"].map(truthy), _ver=d["Verified"].map(truthy))
    if sort == "Price: low to high":
        d = d.sort_values(["_spons", "_price"], ascending=[False, True])
    elif sort == "Closest to campus":
        d = d.sort_values(["_spons", "_km"], ascending=[False, True])
    elif sort == "Newest":
        d = d.sort_values(["_spons", "Created_At"], ascending=[False, False])
    else:  # best match: sponsored (labelled) first, then verified, then cheaper
        d = d.sort_values(["_spons", "_ver", "_price"], ascending=[False, False, True])
    return d


def student_budget(rent, bills_included=False, food=0, transport=0, utilities=0, internet=0, misc=0, income=0):
    rent, food, transport, misc = [max(0.0, float(x or 0)) for x in (rent, food, transport, misc)]
    utilities = 0.0 if bills_included else max(0.0, float(utilities or 0))
    internet = 0.0 if bills_included else max(0.0, float(internet or 0))
    parts = {"Rent": rent, "Food": food, "Transport": transport, "Utilities": utilities, "Internet": internet, "Other": misc}
    total = sum(parts.values())
    income = max(0.0, float(income or 0))
    return {"parts": parts, "monthly_total": round(total, 2), "yearly_total": round(total * 12, 2),
            "rent_share_pct": round(rent / total * 100, 1) if total else 0.0,
            "income": income, "left_over": round(income - total, 2) if income else None}


def post_label(row) -> str:
    kind = str(row.get("Author_Kind", ""))
    if kind == "Verified Provider":
        return f"✅ Verified Provider · {row.get('Author_Name', '')}"
    if kind == "Sponsored Offer":
        return "📣 Sponsored Offer"
    status = str(row.get("Student_Status", "")).strip()
    uni = str(row.get("University", "")).strip()
    return "🎓 Student Experience" + (f" · {status}" if status else "") + (f" · {uni}" if uni else "")


# ---------------- data access ----------------
def _recs(tab):
    from triptrend_new_features_v2 import _records
    df = _records(tab)
    if df is None or df.empty:
        return pd.DataFrame(columns=HEADERS[tab])
    for c in HEADERS[tab]:
        if c not in df.columns:
            df[c] = ""
    return df


def _save(tab, row):
    append_rows(tab, [row], headers=HEADERS[tab])
    st.cache_data.clear()


def _enabled(settings) -> bool:
    return str(settings.get("student_hub_enabled", True)).strip().lower() not in {"false", "0", "no", "off"}


# ---------------- UI ----------------
def _profile(city_options, listings):
    prof = st.session_state
    with st.expander("👤 About you (helps us show the right questions & places)", expanded=not prof.get("sh_city")):
        c1, c2, c3 = st.columns(3)
        prof["sh_status"] = c1.selectbox("I am", ["Current student", "Future student"], key="sh_status_w")
        cities = sorted(set(list(city_options)) | set(str(x) for x in listings.get("City", []) if str(x).strip()))
        prof["sh_city"] = c2.selectbox("City", [""] + cities, key="sh_city_w")
        prof["sh_uni"] = c3.text_input("University (optional)", key="sh_uni_w")


def _safety_box():
    st.warning("🛡️ **Stay safe:** never pay a deposit before seeing the place (or a live video tour) and a written contract. "
               "Pay only the person named in the contract and keep receipts. TripTrend does not handle payments and does not guarantee any listing; "
               "**Verified Provider** means the TripTrend team checked the provider before issuing a code.")


def _lead_form(row, key):
    lid = str(row.get("Listing_ID", ""))
    with st.expander("📩 Request a viewing"):
        with st.form(f"sh_lead_{lid}", clear_on_submit=True):
            a, b = st.columns(2)
            name = a.text_input("Your name / nickname *", key=f"{key}_n")
            contact = b.text_input("WhatsApp or email *", key=f"{key}_c")
            move_in = a.text_input("Move-in date (YYYY-MM-DD)", key=f"{key}_d")
            budget = b.text_input("Your budget / month", key=f"{key}_b")
            msg = st.text_area("Message (optional)", max_chars=400, key=f"{key}_m")
            consent = st.checkbox("I agree to share my contact details with this provider so they can reply.", key=f"{key}_ok")
            go = st.form_submit_button("Send request", type="primary")
        if go:
            if st.session_state.get("sh_lead_count", 0) >= 5:
                st.error("You have sent several requests already. Please wait for the providers to reply.")
            elif not (name.strip() and contact.strip() and consent):
                st.error("Please add your name, a contact and tick the consent box.")
            else:
                _save("Student_Leads", [f"LEAD-{uuid.uuid4().hex[:8]}", datetime.now().strftime("%Y-%m-%d %H:%M:%S"), lid,
                                        row.get("Provider_ID", ""), row.get("Provider_Name", ""), name.strip(), contact.strip(),
                                        st.session_state.get("sh_uni", ""), move_in.strip(), budget.strip(), msg.strip(), "TRUE", "New", ""])
                st.session_state["sh_lead_count"] = st.session_state.get("sh_lead_count", 0) + 1
                st.success("Request sent. The provider will contact you.")


def _card(row, key, hide_direct=False):
    with st.container(border=True):
        chips = []
        if truthy(row.get("Sponsored")):
            chips.append("📣 Sponsored Offer")
        chips.append("✅ Verified Provider" if truthy(row.get("Verified")) else "⚪ Not verified")
        st.caption(" · ".join(chips))
        price = row.get("_price")
        st.markdown(f"**{row.get('Property_Type', '')} · {row.get('Area', '') or row.get('City', '')}**"
                    + (f" — {price:,.0f} {row.get('Currency', '')}/month" if pd.notna(price) else ""))
        meta = [str(row.get("City", ""))]
        if pd.notna(row.get("_km")):
            meta.append(f"{row['_km']:g} km to campus")
        if str(row.get("University", "")).strip():
            meta.append(str(row["University"]))
        meta.append("bills included" if truthy(row.get("Bills_Included")) else "bills not included")
        if str(row.get("Available_From", "")).strip():
            meta.append(f"available {row['Available_From']}")
        st.caption(" · ".join(meta))
        st.write(str(row.get("Description", ""))[:260])
        st.caption(f"Listed by {row.get('Provider_Name', '')} ({row.get('Provider_Type', '')})")
        direct = not hide_direct or truthy(row.get("Sponsored"))        # the lead form is the contact route when direct contact is hidden
        c1, c2 = st.columns(2)
        wa = "".join(ch for ch in str(row.get("Contact_WhatsApp", "")) if ch.isdigit())
        if wa and direct:
            c1.link_button("💬 WhatsApp", f"https://wa.me/{wa}?text={quote_plus('Hi, I found your place on TripTrend Student Hub.')}", key=f"{key}_wa")
        if safe_url(row.get("Link_URL")):
            c2.link_button("🔗 Details", safe_url(row["Link_URL"]), key=f"{key}_lnk")
        _lead_form(row, key)


def _section_stay(city_options, listings, settings=None):
    st.subheader("Find accommodation")
    st.caption("Search is independent of the Community: only listings from providers appear here.")
    live = live_listings(listings)
    if live.empty:
        st.info("No listings yet in this area. Property owners and offices can add theirs for free in **List Your Property**.")
        return
    c1, c2, c3, c4 = st.columns(4)
    cities = [""] + sorted(set(live["City"].astype(str)) - {""})
    default_city = st.session_state.get("sh_city", "")
    city = c1.selectbox("City", cities, index=cities.index(default_city) if default_city in cities else 0, key="sh_f_city")
    uni = c2.text_input("University", value=st.session_state.get("sh_uni", ""), key="sh_f_uni")
    ptype = c3.selectbox("Type", ["All"] + PROPERTY_TYPES, key="sh_f_type")
    maxp = c4.number_input("Max price / month (0 = any)", min_value=0, value=0, step=50, key="sh_f_max")
    d1, d2, d3 = st.columns(3)
    bills = d1.checkbox("Bills included", key="sh_f_bills")
    ver = d2.checkbox("Verified providers only", key="sh_f_ver")
    sort = d3.selectbox("Sort", ["Best match", "Price: low to high", "Closest to campus", "Newest"], key="sh_f_sort")
    res = filter_listings(live, city, uni, maxp or None, ptype, bills, ver, sort)
    st.caption(f"{len(res)} listing(s)")
    hide = str((settings or {}).get("student_hide_direct_contact", "")).strip().lower() in {"true", "1", "yes"}
    for i, (_, row) in enumerate(res.head(20).iterrows()):
        _card(row, f"sh_card_{i}", hide)
    if res.empty:
        st.info("Nothing matches. Try removing a filter — or ask the Community about the area.")
    _safety_box()


def _num(v) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def _section_list(providers, settings):
    st.subheader("List your property")
    st.caption("Free for owners, real-estate offices and student-residence operators. Providers with a verification code are published immediately and get the ✅ badge; others are reviewed first.")
    with st.form("sh_list_form", clear_on_submit=True):
        a, b = st.columns(2)
        pname = a.text_input("Your name / office / company *")
        ptype_p = b.selectbox("You are", PROVIDER_TYPES)
        wa = a.text_input("WhatsApp (with country code) *")
        link = b.text_input("Website or listing link (optional, https://…)")
        city = a.text_input("City *")
        area = b.text_input("Area / neighbourhood")
        uni = a.text_input("Nearest university")
        km = b.number_input("Distance to campus (km, 0 = unknown)", min_value=0.0, value=0.0, step=0.5)
        ptype = a.selectbox("Property type", PROPERTY_TYPES)
        price = b.number_input("Monthly price *", min_value=0.0, value=0.0, step=10.0)
        cur = a.text_input("Currency", value="USD")
        avail = b.text_input("Available from (YYYY-MM-DD)")
        bills = st.checkbox("Bills (electricity/water/internet) included")
        desc = st.text_area("Description * (what's included, rules, deposit, contract length)", max_chars=900)
        code = st.text_input("Verification code (optional — gives the ✅ badge)", type="password")
        agree = st.checkbox("I confirm the information is accurate and I am allowed to offer this property.")
        ok = st.form_submit_button("Publish listing", type="primary")
    if ok:
        if not (pname.strip() and wa.strip() and city.strip() and price > 0 and len(desc.strip()) >= 20 and agree):
            st.error("Please fill the required fields (description at least 20 characters), a price above 0, and tick the confirmation.")
        elif link.strip() and not safe_url(link):
            st.error("The link must start with https://")
        else:
            prov = provider_for_code(providers, code) if code.strip() else None
            if code.strip() and prov is None:
                st.error("This verification code is not valid. Remove it to submit for review, or contact us for a code.")
                return
            now = datetime.now()
            _save("Student_Listings", [f"LST-{uuid.uuid4().hex[:8]}", "" if prov is None else prov["Provider_ID"], pname.strip(), ptype_p,
                                       wa.strip(), link.strip(), city.strip(), area.strip(), uni.strip(), ptype, price, cur.strip() or "USD",
                                       "TRUE" if bills else "FALSE", avail.strip(), km or "", desc.strip(),
                                       "TRUE" if prov is not None else "FALSE", "FALSE",
                                       "Active" if prov is not None else "Pending Review", now.strftime("%Y-%m-%d %H:%M:%S"),
                                       (now + timedelta(days=60)).strftime("%Y-%m-%d"), ""])
            st.success("Published! ✅" if prov is not None else "Received — it will appear after a quick review.")
    st.markdown("---")
    from triptrend_city_hub_v3 import plan_prices
    monthly, quarterly = plan_prices(settings or {})
    lead_fee = _num((settings or {}).get("student_lead_fee"))
    commission = _num((settings or {}).get("student_commission_pct"))
    st.markdown("#### Plans for providers")
    st.markdown(f"- **Free listing** — appears in search after a quick review.\n"
                f"- **✅ Verified** — free once the TripTrend team checks you: published instantly, can reply in the Community, and gets the **Provider Area** (your student requests).\n"
                f"- **📣 Featured (Sponsored)** — shown first and always labelled: **${monthly} / month · ${quarterly} / 3 months** (same price as campaigns).")
    if lead_fee or commission:
        terms = []
        if lead_fee:
            terms.append(f"**${lead_fee:g} per student request** (pay-per-lead)")
        if commission:
            terms.append(f"**{commission:g}% of the first month's rent** for a rental that started through TripTrend (commission partners, by written agreement)")
        st.markdown("- **Partner terms** — " + " or ".join(terms) + ". Contact us from *Partner with Us*.")
    st.markdown("**Want more visibility?** A **Sponsored** placement (always labelled) is available at the same price as a campaign.")
    if st.button("📢 See advertising plans", key="sh_to_ads"):
        st.session_state["pending_page"] = "💼 Advertise"
        st.rerun()
    st.caption("Need a verification code? Contact us from **Partner with Us**.")


def _section_community(providers, city_options):
    st.subheader("Student community")
    st.caption("Questions and real experiences. **Student Experience** = advice from students (not an offer). "
               "**Verified Provider** = a checked company/owner. **Sponsored Offer** = paid, always labelled.")
    posts = _recs("Student_Posts")
    live = posts[posts["Status"].astype(str).str.lower().eq("active")] if not posts.empty else posts
    c1, c2, c3 = st.columns(3)
    cities = [""] + sorted(set(live["City"].astype(str)) - {""} | set(city_options))
    dc = st.session_state.get("sh_city", "")
    city = c1.selectbox("City", cities, index=cities.index(dc) if dc in cities else 0, key="sh_c_city")
    topic = c2.selectbox("Topic", ["All"] + TOPICS, key="sh_c_topic")
    q = c3.text_input("Search", key="sh_c_q")
    with st.expander("➕ Ask a question", expanded=False):
        with st.form("sh_ask_form", clear_on_submit=True):
            a, b = st.columns(2)
            nick = a.text_input("Nickname (don't use your full name)")
            t = b.selectbox("Topic", TOPICS, key="sh_ask_topic")
            title = st.text_input("Your question *", max_chars=140)
            body = st.text_area("Details (budget, area, dates…)", max_chars=700)
            budget = st.text_input("Budget (optional)")
            ask = st.form_submit_button("Post question", type="primary")
        if ask:
            if not title.strip():
                st.error("Please write your question.")
            else:
                flagged = has_contact_details(title + " " + body)
                _save("Student_Posts", [f"PST-{uuid.uuid4().hex[:8]}", "", datetime.now().strftime("%Y-%m-%d %H:%M:%S"), nick.strip() or "Student",
                                        "Student Experience", st.session_state.get("sh_status", ""), st.session_state.get("sh_uni", ""),
                                        st.session_state.get("sh_city", ""), t, title.strip(), body.strip(), budget.strip(), "", "",
                                        "Pending Review" if flagged else "Active", ""])
                st.success("Question sent for a quick check (it contained contact details)." if flagged else "Posted!")
    questions = live[live["Parent_ID"].astype(str).eq("")] if not live.empty else live
    if city:
        questions = questions[questions["City"].astype(str).str.casefold().eq(city.casefold()) | questions["City"].astype(str).eq("")]
    if topic != "All":
        questions = questions[questions["Topic"].astype(str).eq(topic)]
    if q.strip():
        questions = questions[(questions["Title"].astype(str) + " " + questions["Body"].astype(str)).str.contains(q.strip(), case=False, na=False, regex=False)]
    if questions.empty:
        st.info("No questions here yet — ask the first one.")
        return
    questions = questions.assign(_s=questions["Author_Kind"].eq("Sponsored Offer")).sort_values(["_s", "Created_At"], ascending=[False, False])
    for i, (_, qrow) in enumerate(questions.head(15).iterrows()):
        replies = live[live["Parent_ID"].astype(str).eq(str(qrow["Post_ID"]))].sort_values("Created_At")
        with st.expander(f"{qrow['Title']}  ·  {len(replies)} repl{'y' if len(replies) == 1 else 'ies'}", expanded=(i == 0)):
            st.caption(f"{post_label(qrow)} · {qrow['City'] or '—'} · {qrow['Topic']}")
            st.write(str(qrow["Body"]))
            if str(qrow["Author_Kind"]) == "Sponsored Offer" and safe_url(qrow["Link_URL"]):
                st.link_button("Open offer ↗", safe_url(qrow["Link_URL"]), key=f"sh_sp_{qrow['Post_ID']}")
            for _, r in replies.iterrows():
                with st.container(border=True):
                    st.caption(post_label(r))
                    st.write(str(r["Body"]))
            with st.form(f"sh_reply_{qrow['Post_ID']}", clear_on_submit=True):
                who = st.selectbox("I'm replying as", ["Student (current)", "Student (future)", "Property provider"], key=f"sh_who_{qrow['Post_ID']}")
                nm = st.text_input("Nickname / company name", key=f"sh_nm_{qrow['Post_ID']}")
                code = st.text_input("Provider verification code (providers only)", type="password", key=f"sh_code_{qrow['Post_ID']}")
                msg = st.text_area("Your reply", max_chars=700, key=f"sh_msg_{qrow['Post_ID']}")
                send = st.form_submit_button("Reply")
            if send:
                if not msg.strip():
                    st.error("Write a reply first.")
                elif who == "Property provider":
                    prov = provider_for_code(providers, code)
                    if prov is None:
                        st.error("Only Verified Providers can reply as a provider. Ask us for a verification code (Partner with Us), "
                                 "or reply as a student if you are one.")
                    else:
                        _save("Student_Posts", [f"PST-{uuid.uuid4().hex[:8]}", qrow["Post_ID"], datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                                                prov["Name"], "Verified Provider", "", "", qrow["City"], qrow["Topic"], "", msg.strip(), "",
                                                prov["Provider_ID"], "", "Active", ""])
                        st.success("Reply posted as Verified Provider.")
                else:
                    flagged = has_contact_details(msg)
                    _save("Student_Posts", [f"PST-{uuid.uuid4().hex[:8]}", qrow["Post_ID"], datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                                            nm.strip() or "Student", "Student Experience", "Current student" if "current" in who else "Future student",
                                            st.session_state.get("sh_uni", ""), qrow["City"], qrow["Topic"], "", msg.strip(), "", "", "",
                                            "Pending Review" if flagged else "Active", ""])
                    st.success("Reply sent for a quick check (it contained contact details)." if flagged else "Reply posted!")


def _section_provider(providers, listings, leads):
    from triptrend_admin_tools_v2 import _set_fields
    st.subheader("Provider area")
    st.caption("For verified providers: see the students who asked about your places and manage your listings. Use the verification code we gave you.")
    code = st.text_input("Your verification code", type="password", key="sh_prov_code")
    if not code.strip():
        st.info("No code yet? Ask for verification from **Partner with Us** — it is free once we have checked you.")
        return
    prov = provider_for_code(providers, code)
    if prov is None:
        st.error("This code is not valid or the provider is disabled.")
        return
    pid = str(prov["Provider_ID"])
    mine = listings[listings["Provider_ID"].astype(str).eq(pid)] if not listings.empty else listings
    my_leads = leads[leads["Provider_ID"].astype(str).eq(pid)] if not leads.empty else leads
    st.success(f"Welcome, {prov['Name']} ✅")
    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Listings", len(mine))
    m2.metric("Student requests", len(my_leads))
    m3.metric("New", int(my_leads["Status"].astype(str).eq("New").sum()) if not my_leads.empty else 0)
    m4.metric("Rented via TripTrend", int(my_leads["Status"].astype(str).eq("Rented via TripTrend").sum()) if not my_leads.empty else 0)
    if not mine.empty:
        st.markdown("**Your listings**")
        st.dataframe(mine[["Listing_ID", "City", "Area", "Property_Type", "Price_Monthly", "Status", "Sponsored", "Expires_At"]], hide_index=True, use_container_width=True)
        pick = st.selectbox("Listing", list(mine.index), format_func=lambda i: f"{mine.loc[i, 'Listing_ID']} · {mine.loc[i, 'Area'] or mine.loc[i, 'City']} · {mine.loc[i, 'Status']}", key="sh_prov_listing")
        a, b = st.columns(2)
        if a.button("⏸/▶ Pause or resume", key="sh_prov_pause"):
            cur = str(mine.loc[pick, "Status"]).lower()
            _set_fields("Student_Listings", int(pick), {"Status": "Paused" if cur == "active" else "Active"}); st.cache_data.clear(); st.rerun()
        if b.button("🔄 Renew for 60 days", key="sh_prov_renew"):
            _set_fields("Student_Listings", int(pick), {"Expires_At": (date.today() + timedelta(days=60)).isoformat(), "Status": "Active"}); st.cache_data.clear(); st.rerun()
    st.markdown("**Student requests**")
    if my_leads.empty:
        st.caption("No requests yet.")
        return
    st.dataframe(my_leads[["Created_At", "Listing_ID", "Student_Name", "Student_Contact", "University", "Move_In", "Budget", "Message", "Status"]].sort_values("Created_At", ascending=False),
                 hide_index=True, use_container_width=True)
    lpick = st.selectbox("Update a request", list(my_leads.index), format_func=lambda i: f"{my_leads.loc[i, 'Student_Name']} · {my_leads.loc[i, 'Status']}", key="sh_prov_lead")
    new_status = st.selectbox("New status", LEAD_STATUSES, key="sh_prov_status")
    if st.button("Save status", key="sh_prov_status_btn"):
        _set_fields("Student_Leads", int(lpick), {"Status": new_status}); st.cache_data.clear(); st.rerun()
    st.caption("Please keep statuses honest — 'Rented via TripTrend' is used for partner billing.")


def _section_budget(city_options):
    st.subheader("Student budget calculator")
    costs = _recs("Student_Costs")
    cities = sorted(set(costs["City"].astype(str)) - {""}) if not costs.empty else []
    c1, c2, c3 = st.columns(3)
    city = c1.selectbox("City", (cities + [x for x in city_options if x not in cities]) or ["—"], key="sh_b_city")
    ref = costs[costs["City"].astype(str).str.casefold().eq(str(city).casefold())] if not costs.empty else costs
    base = dict(DEFAULT_COSTS)
    cur = "USD"
    if not ref.empty:
        r = ref.iloc[-1]
        for k in base:
            try:
                base[k] = float(r[k])
            except (TypeError, ValueError):
                pass
        cur = str(r.get("Currency") or "USD")
        st.caption(f"Reference costs for {city}: {r.get('Notes', '') or 'set by TripTrend'}")
    else:
        st.caption("Starting estimates only (not real prices for your city) — replace them with your own numbers.")
    cur = c2.text_input("Currency", value=cur, key="sh_b_cur")
    rent = c3.number_input("Monthly rent", min_value=0.0, value=400.0, step=10.0, key="sh_b_rent")
    bills = st.checkbox("Bills & internet are included in the rent", key="sh_b_bills")
    d1, d2, d3, d4, d5 = st.columns(5)
    food = d1.number_input("Food", min_value=0.0, value=float(base["Food_Monthly"]), step=10.0, key="sh_b_food")
    trans = d2.number_input("Transport", min_value=0.0, value=float(base["Transport_Monthly"]), step=5.0, key="sh_b_trans")
    util = d3.number_input("Utilities", min_value=0.0, value=float(base["Utilities_Monthly"]), step=5.0, key="sh_b_util")
    net = d4.number_input("Internet / phone", min_value=0.0, value=float(base["Internet_Monthly"]), step=5.0, key="sh_b_net")
    misc = d5.number_input("Other", min_value=0.0, value=float(base["Misc_Monthly"]), step=10.0, key="sh_b_misc")
    income = st.number_input("Monthly money available (allowance / scholarship / job) — optional", min_value=0.0, value=0.0, step=50.0, key="sh_b_inc")
    r = student_budget(rent, bills, food, trans, util, net, misc, income)
    m1, m2, m3 = st.columns(3)
    m1.metric("Monthly budget", f"{r['monthly_total']:,.0f} {cur}")
    m2.metric("Per year", f"{r['yearly_total']:,.0f} {cur}")
    m3.metric("Rent share", f"{r['rent_share_pct']:.0f}%")
    st.bar_chart(pd.Series(r["parts"]))
    if r["left_over"] is not None:
        (st.success if r["left_over"] >= 0 else st.error)(f"{'Left over' if r['left_over'] >= 0 else 'Shortfall'}: {abs(r['left_over']):,.0f} {cur} per month")
    st.caption("A common rule of thumb is to keep rent well under half of what you can spend — adjust to your situation. Estimates only.")


def _section_checklist():
    st.subheader("Moving checklist")
    future = st.session_state.get("sh_status") == "Future student"
    groups = dict(CHECKLIST)
    if future:
        groups = {"Before you travel": CHECKLIST_FUTURE, **groups}
    total = done = 0
    remaining = []
    for g, items in groups.items():
        st.markdown(f"**{g}**")
        for i, item in enumerate(items):
            on = st.checkbox(item, key=f"sh_ck_{g}_{i}")
            total += 1
            done += 1 if on else 0
            if not on:
                remaining.append(f"[ ] {item}")
    st.progress(done / total if total else 0.0, text=f"{done}/{total} done")
    st.download_button("⬇️ Download what's left", "\n".join(remaining) or "All done!", file_name="moving_checklist.txt")
    st.caption("General guidance only — rules about deposits and contracts differ by country.")


def render_student_hub(config, settings, city_options):
    st.markdown("""<div class='tt-hero'><h1>🎓 Student Hub</h1><p>Find your place. Connect. Feel at home. —
أسكن، اسأل، وابدأ بميزانية واضحة.</p></div>""", unsafe_allow_html=True)
    listings = _recs("Student_Listings")
    providers = _recs("Student_Providers")
    leads = _recs("Student_Leads") if st.session_state.get("sh_section") == SECTIONS["provider"] else pd.DataFrame()
    # ?student=community opens that section directly
    token = str(st.query_params.get("student", "")).strip().lower()
    if token in SECTIONS and not st.session_state.get("sh_deeplinked"):
        st.session_state["sh_section"] = SECTIONS[token]
        st.session_state["sh_deeplinked"] = True
    _profile(city_options, listings)
    section = st.radio("Section", list(SECTIONS.values()), horizontal=True, key="sh_section", label_visibility="collapsed")
    if section == SECTIONS["stay"]:
        _section_stay(city_options, listings, settings)
    elif section == SECTIONS["community"]:
        _section_community(providers, city_options)
    elif section == SECTIONS["list"]:
        _section_list(providers, settings)
    elif section == SECTIONS["provider"]:
        _section_provider(providers, listings, _recs("Student_Leads"))
    elif section == SECTIONS["budget"]:
        _section_budget(city_options)
    else:
        _section_checklist()
    base = str(settings.get("site_url") or "https://triptrends.streamlit.app").rstrip("/")
    from triptrend_city_hub_v3 import render_share
    render_share(f"{base}/?student=1", "🔗 Share Student Hub", "Student housing, community and budget tools")


# ---------------- admin ----------------
def render_student_admin(settings=None):
    from triptrend_admin_tools_v2 import _set_fields
    st.subheader("🎓 Student Hub admin")
    st.info("**How it works (3 steps)**\n\n"
            "1️⃣ **Verified providers** — a landlord/office you checked yourself. You create a code for them; with it their listings go live at once and carry the ✅ badge.\n\n"
            "2️⃣ **Review queue** — anything that needs your OK appears here: listings from providers without a code, and student posts that contain a phone/link/email. Approve or Reject.\n\n"
            "3️⃣ **Sponsored content** — paid offers you add yourself; they are always labelled 'Sponsored Offer'.\n\n"
            "4️⃣ **Student requests & billing** — every 'Request a viewing' lands here per provider; set a fee per request or a commission %.\n\n"
            "1) مزوّد موثّق: بتراجعه إنت وتديله كود · 2) طابور المراجعة: اللي محتاج موافقتك · 3) إعلان مدفوع: بتضيفه إنت وبيظهر مكتوب عليه Sponsored.")
    providers, listings, posts = _recs("Student_Providers"), _recs("Student_Listings"), _recs("Student_Posts")
    pend_l = listings[listings["Status"].astype(str).str.lower().eq("pending review")] if not listings.empty else listings
    pend_p = posts[posts["Status"].astype(str).str.lower().eq("pending review")] if not posts.empty else posts
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Listings", len(listings)); c2.metric("Pending listings", len(pend_l))
    c3.metric("Posts", len(posts)); c4.metric("Pending posts", len(pend_p))

    st.markdown("#### ✅ Verified providers")
    st.caption("Check the provider yourself first (ID, ownership or office registration), then press the button. The code is shown ONCE — send it to them privately.")
    with st.form("sh_new_provider", clear_on_submit=True):
        a, b = st.columns(2)
        name = a.text_input("Provider name *"); ptype = b.selectbox("Type", PROVIDER_TYPES, key="sh_adm_ptype")
        contact = a.text_input("Contact"); city = b.text_input("City"); notes = st.text_input("What you checked (notes)")
        go = st.form_submit_button("Verify & create code")
    if go and name.strip():
        code = new_provider_code()
        _save("Student_Providers", [f"PRV-{uuid.uuid4().hex[:6].upper()}", name.strip(), ptype, contact.strip(), city.strip(),
                                    hash_code(code), "TRUE", "Active", notes.strip(), datetime.now().strftime("%Y-%m-%d")])
        st.success(f"Give this code to {name.strip()}:")
        st.code(code, language=None)
    if not providers.empty:
        st.dataframe(providers.drop(columns=["Code_Hash"], errors="ignore"), hide_index=True, use_container_width=True)
        pick = st.selectbox("Provider", list(providers.index), format_func=lambda i: f"{providers.loc[i, 'Name']} ({providers.loc[i, 'Status']})", key="sh_adm_prov")
        if st.button("Disable / enable provider", key="sh_adm_prov_btn"):
            cur = str(providers.loc[pick, "Status"]).lower()
            _set_fields("Student_Providers", int(pick), {"Status": "Disabled" if cur == "active" else "Active"}); st.cache_data.clear(); st.rerun()

    st.markdown("#### 🔎 Review queue")
    for label, tab, frame in (("Listings", "Student_Listings", pend_l), ("Posts & replies", "Student_Posts", pend_p)):
        if frame.empty:
            st.caption(f"No pending {label.lower()}.")
            continue
        title_col = "Description" if tab == "Student_Listings" else "Body"
        pick = st.selectbox(f"Pending {label.lower()}", list(frame.index), format_func=lambda i, f=frame, c=title_col: f"{str(f.loc[i, c])[:90]}", key=f"sh_q_{tab}")
        a, b = st.columns(2)
        if a.button("Approve", key=f"sh_ok_{tab}"):
            _set_fields(tab, int(pick), {"Status": "Active"}); st.cache_data.clear(); st.rerun()
        if b.button("Reject", key=f"sh_no_{tab}"):
            _set_fields(tab, int(pick), {"Status": "Rejected"}); st.cache_data.clear(); st.rerun()

    st.markdown("#### 📣 Sponsored content (paid — always labelled)")
    with st.form("sh_sponsored", clear_on_submit=True):
        a, b = st.columns(2)
        sc = a.text_input("City"); stitle = b.text_input("Title *")
        sbody = st.text_area("Offer text *", max_chars=500); slink = st.text_input("Link (https://…)")
        sgo = st.form_submit_button("Publish Sponsored Offer")
    if sgo and stitle.strip() and sbody.strip():
        _save("Student_Posts", [f"PST-{uuid.uuid4().hex[:8]}", "", datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "Sponsor", "Sponsored Offer", "", "",
                                sc.strip(), "Housing", stitle.strip(), sbody.strip(), "", "", slink.strip(), "Active", ""])
        st.success("Published.")
    if not listings.empty:
        st.markdown("**Mark a listing as Sponsored** (after the provider pays the campaign price)")
        pk = st.selectbox("Listing", list(listings.index), format_func=lambda i: f"{listings.loc[i, 'Provider_Name']} · {listings.loc[i, 'City']} · {listings.loc[i, 'Status']}", key="sh_adm_list")
        if st.button("Toggle Sponsored", key="sh_adm_spons"):
            _set_fields("Student_Listings", int(pk), {"Sponsored": "FALSE" if truthy(listings.loc[pk, "Sponsored"]) else "TRUE"}); st.cache_data.clear(); st.rerun()

    st.markdown("#### 📩 Student requests & billing")
    st.caption("Every 'Request a viewing' is stored here. Use it to see which provider receives how many students — the basis for pay-per-lead or commission invoices.")
    leads = _recs("Student_Leads")
    fee = _num((settings or {}).get("student_lead_fee"))
    if leads.empty:
        st.caption("No requests yet.")
    else:
        g = leads.groupby("Provider_Name").agg(Requests=("Lead_ID", "count"), Rented=("Status", lambda x: int((x == "Rented via TripTrend").sum()))).reset_index()
        if fee:
            g["Amount due (leads)"] = g["Requests"] * fee
        st.dataframe(g, hide_index=True, use_container_width=True)
        st.download_button("⬇️ Download all requests (CSV)", leads.to_csv(index=False), file_name="student_leads.csv", key="sh_dl_leads")
    st.markdown("**Business model settings**")
    with st.form("sh_model", clear_on_submit=False):
        a, b, c = st.columns(3)
        lf = a.number_input("Fee per student request (USD, 0 = free)", min_value=0.0, value=_num((settings or {}).get("student_lead_fee")), step=1.0)
        cm = b.number_input("Commission % of first month's rent (0 = none)", min_value=0.0, max_value=100.0, value=_num((settings or {}).get("student_commission_pct")), step=1.0)
        hd = c.checkbox("Hide direct WhatsApp on listings (students must use the request form)", value=str((settings or {}).get("student_hide_direct_contact", "")).strip().lower() in {"true", "1", "yes"})
        save = st.form_submit_button("Save")
    if save:
        append_rows("Settings", [["student_lead_fee", lf], ["student_commission_pct", cm], ["student_hide_direct_contact", str(bool(hd))]])
        st.success("Saved. Visitors see the new terms on 'List Your Property'.")

    st.markdown("#### 💰 City cost references (optional, for the Budget Calculator)")
    with st.form("sh_costs", clear_on_submit=True):
        a, b, c = st.columns(3)
        cc = a.text_input("City *"); cur = b.text_input("Currency", "USD"); note = c.text_input("Source / note")
        d = st.columns(5)
        vals = [d[i].number_input(n, min_value=0.0, value=float(v), key=f"sh_cost_{n}") for i, (n, v) in enumerate([("Food", 200), ("Transport", 50), ("Utilities", 60), ("Internet", 25), ("Other", 80)])]
        cgo = st.form_submit_button("Save costs")
    if cgo and cc.strip():
        _save("Student_Costs", [cc.strip(), cur.strip() or "USD", *vals, note.strip()])
        st.success("Saved.")
