"""TripTrend V5 UI blocks: weekend-first home, split banner, City Hub sections, Flights page,
'Partner with us' page and the admin preview/data tools."""
from __future__ import annotations

MODULE_VERSION = "5.6"

import html
import json
import os
import random
import urllib.request
import uuid
from datetime import date, datetime

import pandas as pd
import streamlit as st

import data_store as ds
import triptrend_insights_v3 as ins
from google_sheets_adapter import append_rows, replace_tab

DEFAULT_SITE_URL = "https://triptrends.streamlit.app"
COLLAB_HEADERS = ["Request_ID", "Created_At", "Name", "Business_Type", "City", "Contact", "Interests", "Message",
                  "Status", "Admin_Notes"]

T = {
    "hero_title": {"en": "Where are you going this weekend? 🧳", "ar": "اختار هتروح فين في الويكند 🧳",
                   "fr": "Où partez-vous ce week-end ? 🧳"},
    "hero_sub": {"en": "Compare hotel prices for Thursday–Saturday stays, find the cheapest day, flights, weather and events — in one page.",
                 "ar": "قارن أسعار فنادق الخميس والجمعة والسبت، وأرخص يوم، والطيران والطقس والفعاليات — في صفحة واحدة.",
                 "fr": "Comparez les hôtels du jeudi au samedi, le jour le moins cher, vols, météo et événements."},
    "pick": {"en": "Pick a destination", "ar": "اختار وجهتك", "fr": "Choisissez une destination"},
    "from": {"en": "from", "ar": "من", "fr": "dès"},
    "your_ad": {"en": "Your ad here", "ar": "إعلانك هنا", "fr": "Votre pub ici"},
    "per_month": {"en": "month", "ar": "شهر", "fr": "mois"},
    "three_months": {"en": "3 months", "ar": "3 شهور", "fr": "3 mois"},
    "add_ad": {"en": "Add my ad", "ar": "أضف إعلانك", "fr": "Ajouter ma pub"},
    "sponsored": {"en": "Sponsored", "ar": "إعلان", "fr": "Sponsorisé"},
}


def tx(key: str) -> str:
    lang = st.session_state.get("language_code", "en")
    return T.get(key, {}).get(lang) or T.get(key, {}).get("en", key)


def esc(x) -> str:
    return html.escape(str(x or ""))


def safe_url(u) -> str:
    u = str(u or "").strip()
    return u if u.lower().startswith(("http://", "https://")) else ""


def site_url(settings) -> str:
    return str(settings.get("site_url") or DEFAULT_SITE_URL).rstrip("/")


def plan_prices(settings) -> tuple[str, str]:
    """Banner prices = the campaign prices (plan 1 / plan 2), one source of truth."""
    def num(*keys, default):
        for k in keys:
            try:
                v = float(settings.get(k))
                if v > 0:
                    return f"{v:g}"
            except (TypeError, ValueError):
                continue
        return default
    return (num("campaign_plan_1_price", "monthly_campaign_price", default="10"),
            num("campaign_plan_2_price", "quarterly_campaign_price", default="20"))


def inject_css():
    st.markdown("""
<style>
.block-container{padding-top:1.2rem;max-width:1180px}
.tt-hero{background:linear-gradient(135deg,#0b2545 0%,#13607c 60%,#1fa2a6 100%);color:#fff;border-radius:20px;padding:28px 30px;margin-bottom:14px}
.tt-hero h1{margin:0 0 6px 0;font-size:2.0rem;line-height:1.25;color:#fff}
.tt-hero p{margin:0;opacity:.92;font-size:1.02rem}
.tt-chip{display:inline-block;background:rgba(255,255,255,.16);border-radius:999px;padding:4px 12px;margin:10px 8px 0 0;font-size:.85rem}
.tt-ad{border-radius:14px;padding:12px 16px;min-height:74px}
.tt-ad-cta{background:linear-gradient(135deg,#fff7e0,#ffe9b0);border:1px dashed #d9a400;color:#5a4300}
.tt-ad-live{background:#eef7ff;border:1px solid #b9d9f5;color:#0b3a66}
.tt-ad b{font-size:1.02rem}.tt-ad small{opacity:.8}
.tt-banner{display:grid;gap:10px;margin-bottom:6px}
.tt-banner.n1{grid-template-columns:1fr}.tt-banner.n2{grid-template-columns:1fr 1fr}.tt-banner.n3{grid-template-columns:repeat(3,1fr)}
.tt-slot{display:block;border-radius:14px;padding:10px 14px;text-decoration:none!important;line-height:1.3;overflow:hidden;min-height:68px}
.tt-slot b{display:block;font-size:.98rem}.tt-slot small{display:block;opacity:.8}
.tt-slot span.tt-line{display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden;opacity:.9;font-size:.88rem}
.tt-ad-live{background:#eef7ff;border:1px solid #b9d9f5;color:#0b3a66!important}
.tt-ad-cta{background:linear-gradient(135deg,#fff7e0,#ffe9b0);border:1px dashed #d9a400;color:#5a4300}
@media (max-width:1000px){.tt-banner.n3 .tt-ar{display:none}}
@media (max-width:700px){.tt-banner{grid-template-columns:1fr!important}.tt-banner .tt-slot:nth-child(n+2){display:none}.tt-ar{display:none}}
div[data-testid="stMetric"]{background:#f6f9fb;border-radius:12px;padding:10px 14px}
@media (prefers-color-scheme: dark){div[data-testid="stMetric"]{background:#1a2430}.tt-ad-cta{color:#ffe9b0;background:#3a2d00}.tt-ad-live{background:#10263a;color:#cfe6fb;border-color:#24496b}}
</style>""", unsafe_allow_html=True)


# ---------------- top banner (1-3 slots, rotating) ----------------
def _banner_pool(city: str = "") -> list[dict]:
    """Approved campaigns for the banner. A link is optional (an ad without a link is still shown, just not clickable)."""
    try:
        from campaign_features_v2 import _active_offers
        offers = _active_offers()
    except Exception:
        return []
    if offers is None or offers.empty:
        return []
    out = []
    for r in offers.to_dict("records"):
        title = str(r.get("Offer_Title") or r.get("Title") or r.get("Advertiser_Name") or "").strip()
        if not title:
            continue
        ocity = str(r.get("City") or "").strip()
        general = ocity.lower() in {"", "general", "all", "all destinations", "nan"}
        # Match through canon_city on both sides (same alias map the rest of the site uses, e.g. Madina ->
        # Madinah) so an ad set for a city still matches even if typed slightly differently or via an
        # older free-text submission from before the City field became a selectbox.
        # A city-specific ad shows ONLY on that city's own page — never on the home page or any other city
        # (this is what keeps the home banner from filling up as more city-targeted ads are added). A
        # "General" ad (the advertiser picked "All destinations") shows everywhere, including the home page.
        if not general and (not city or ds.canon_city(ocity) != ds.canon_city(city)):
            continue
        out.append({"title": title, "advertiser": str(r.get("Advertiser_Name") or ""), "link": safe_url(r.get("Link_URL")),
                    "desc": str(r.get("Short_Description") or r.get("Description") or "")[:110], "local": bool(city) and not general,
                    "featured": str(r.get("Featured", "")).strip().lower() in {"true", "1", "yes"}})
    # same-city first, then featured, then a fair rotation that changes per visitor and per day
    seed = f"{st.session_state.get('visitor_session_id', 'x')}-{date.today()}"
    random.Random(seed).shuffle(out)
    out.sort(key=lambda o: (not o["local"], not o["featured"]))
    return out


def render_split_banner(settings, page: str = "", city: str = ""):
    """Wide banner above every page. 1-3 slots (default 2), English first then Arabic; the Arabic line is hidden on small
    screens and phones show only the first slot. More ads than slots rotate between visitors; 'See all offers' lists everyone."""
    monthly, quarterly = plan_prices(settings)
    try:
        slots = max(1, min(3, int(float(settings.get("banner_slots", 2)))))
    except (TypeError, ValueError):
        slots = 2
    pool = _banner_pool(city)
    shown = pool[:slots]
    free_slots = slots - len(shown)
    cells = []
    for o in shown:
        inner = (f"<small>📣 Sponsored<span class='tt-ar'> · إعلان</span>{' · ' + esc(o['advertiser']) if o['advertiser'] else ''}</small>"
                 f"<b>{esc(o['title'])}</b>" + (f"<span class='tt-line'>{esc(o['desc'])}</span>" if o["desc"] else ""))
        cells.append(f"<a class='tt-slot tt-ad-live' href='{esc(o['link'])}' target='_blank' rel='noopener noreferrer sponsored'>{inner}</a>" if o["link"]
                     else f"<div class='tt-slot tt-ad-live'>{inner}</div>")
    for _ in range(free_slots):
        cells.append(f"<div class='tt-slot tt-ad-cta'><small>📢 Advertise here<span class='tt-ar'> · إعلانك هنا</span></small>"
                     f"<b>Your ad here — ${esc(monthly)} / month · ${esc(quarterly)} / 3 months</b>"
                     f"<span class='tt-line tt-ar'>أضف إعلانك هنا — {esc(monthly)}$ شهريًا · {esc(quarterly)}$ لـ 3 شهور</span></div>")
    st.markdown(f"<div class='tt-banner n{slots}'>{''.join(cells)}</div>", unsafe_allow_html=True)
    overflow = len(pool) - len(shown)
    if free_slots or overflow > 0:
        c1, c2, _sp = st.columns([2, 2, 6])
        if free_slots and c1.button(f"📢 {tx('add_ad')}", key=f"banner_cta_{page}", use_container_width=True):
            st.session_state["pending_page"] = "💼 Advertise"
            st.rerun()
        if overflow > 0 and c2.button(f"See all offers (+{overflow})", key=f"banner_all_{page}", use_container_width=True):
            st.session_state["pending_page"] = "🎟️ Deals & Events"
            st.rerun()


# ---------------- home hero ----------------
def render_home_hero(city_options, settings, emoji_for=lambda c: "📍"):
    summaries = ds.city_summaries()
    weekends = ins.upcoming_weekends(8)
    labels = [w["label"] for w in weekends]
    st.markdown(f"""<div class='tt-hero'><h1>{esc(tx('hero_title'))}</h1><p>{esc(tx('hero_sub'))}</p>
<span class='tt-chip'>🏨 Hotels</span><span class='tt-chip'>✈️ Flights</span><span class='tt-chip'>🌦️ Weather</span><span class='tt-chip'>🎟️ Events</span></div>""",
                unsafe_allow_html=True)
    pick = st.selectbox("📅 اختار الويكند · Pick your weekend", labels, key="weekend_label")
    st.session_state["sel_weekend"] = weekends[labels.index(pick)]
    st.markdown(f"#### {tx('pick')}")
    cols = st.columns(4)
    for i, city in enumerate(city_options):
        s = summaries.get(city, {})
        label = f"{emoji_for(city)} {city}" + (f" · {tx('from')} ${s['min_price']:,.0f}" if s.get("min_price") else "")
        if cols[i % 4].button(label, key=f"hero_city_{i}", use_container_width=True):
            st.session_state["hub_city"] = city
            st.session_state["planner_city"] = city
            st.query_params["city"] = city
            st.rerun()


def render_share(url: str, label: str = "🔗 Share", text: str = "TripTrend"):
    """One 'Share' button instead of a raw link: copy box + WhatsApp / Telegram / Facebook."""
    from urllib.parse import quote_plus
    box = st.popover(label) if hasattr(st, "popover") else st.expander(label)
    with box:
        st.caption("Copy the link:")
        st.code(url, language=None)
        k = abs(hash(url)) % 10**8
        c1, c2, c3 = st.columns(3)
        c1.link_button("WhatsApp", f"https://wa.me/?text={quote_plus(text + ' ' + url)}", key=f"shr_wa_{k}")
        c2.link_button("Telegram", f"https://t.me/share/url?url={quote_plus(url)}&text={quote_plus(text)}", key=f"shr_tg_{k}")
        c3.link_button("Facebook", f"https://www.facebook.com/sharer/sharer.php?u={quote_plus(url)}", key=f"shr_fb_{k}")


def render_share_box(city: str, settings):
    base = site_url(settings)
    render_share(f"{base}/?city={city.replace(' ', '%20')}", f"🔗 Share {city}", f"Weekend hotels in {city} on TripTrend")


# ---------------- City Hub sections ----------------
def render_freshness(df: pd.DataFrame):
    """Visitors only get the plain 'snapshot' note. The extraction date lives in Admin -> Data."""
    f = ins.data_freshness(df)
    old = (f["days_old"] or 0) > 45
    st.caption("Prices are snapshots, not live quotes." + (" Some of this data is older — check the price on the booking site." if old else ""))


def render_weekend_picker(city: str, df: pd.DataFrame):
    """One control for the whole hub. Returns (calendar_weekend, price_weekend):
    calendar_weekend drives weather and events; price_weekend is the closest weekend that has prices."""
    weekends = ins.upcoming_weekends(8)
    labels = [w["label"] for w in weekends]
    pick = st.selectbox("📅 Choose your weekend", labels, key="weekend_label")
    cal = weekends[labels.index(pick)]
    st.session_state["sel_weekend"] = cal
    have = ins.data_weekends(df, 40) if not df.empty else []
    if not have:
        return cal, None
    exact = next((w for w in have if w["thu"] == cal["thu"]), None)
    if exact:
        return cal, exact
    nearest = min(have, key=lambda w: abs((w["thu"] - cal["thu"]).days))
    st.info(f"No prices were captured for **{cal['label']}** yet — showing the closest weekend with prices: **{nearest['label']}**.")
    return cal, nearest


def weekend_weather(city: str, weekend: dict | None, weather: pd.DataFrame) -> list[dict]:
    if weather is None or weather.empty or not weekend or "City" not in weather.columns:
        return []
    from triptrend_external_data_v2 import city_key
    w = weather[weather["City"].map(city_key).eq(city_key(city))]
    out = []
    for label, d in (("Thu", weekend["thu"]), ("Fri", weekend["fri"]), ("Sat", weekend["sat"])):
        hit = w[w.get("Forecast_Date", pd.Series(dtype=str)).astype(str).eq(str(d))] if "Forecast_Date" in w.columns else w.iloc[0:0]
        if hit.empty and "Day" in w.columns:
            hit = w[pd.to_numeric(w["Day"], errors="coerce").eq(d.day)]
        if not hit.empty:
            r = hit.iloc[-1]
            out.append({"day": f"{label} {d:%d}", "max": r.get("Temperature_Max"), "min": r.get("Temperature_Min")})
    return out


def render_hotels_block(city: str, sel: pd.DataFrame, config: dict):
    h = ins.hotel_table(sel)
    if h.empty:
        st.info("No priced hotels for this selection yet.")
        return h
    nets = config.get("_affiliate_networks", {})
    # affiliate_url() returns Python None when a hotel has no usable affiliate link, but assigning a list
    # containing None into a pandas column can silently turn it into float NaN instead — and `if nan:` is
    # TRUE in Python (NaN is truthy), so the "if r['Book']:" guard below would pass and st.link_button
    # would receive a NaN, crashing the whole page with a TypeError. Normalising to "" here removes any
    # ambiguity: "" is reliably falsy and LinkColumn renders it as blank either way.
    h["Book"] = pd.Series([ins.affiliate_url(c, n, city, nets) for c, n in zip(h["best_company"], h["hotel"])],
                          index=h.index, dtype="object").fillna("")
    top = h[h["rate"].fillna(0) > 0].sort_values("value_score", ascending=False).head(3)
    st.markdown("#### 🏆 Best value for this weekend")
    cols = st.columns(max(1, len(top)))
    for col, (_, r) in zip(cols, top.iterrows()):
        with col.container(border=True):
            st.markdown(f"**{esc(r['hotel'])}**")
            st.caption(f"{'★' * int(r['stars']) if pd.notna(r['stars']) else ''} · {esc(r['location'])}")
            st.metric("Avg / night", f"${r['avg_price']:,.0f}", help=f"Rating {r['rate']}")
            if isinstance(r["Book"], str) and r["Book"]:
                st.link_button(f"Book on {r['best_company']} ↗", r["Book"], use_container_width=True)
    st.markdown("#### 🏨 All hotels")
    sort_opts = ["Price", "Rating", "Best value"] + (["Closest to centre / landmark"] if h["km"].notna().any() else [])
    c1, c2, c3 = st.columns([2, 2, 2])
    sort = c1.radio("Sort by", sort_opts, horizontal=True, key=f"hub_sort_{city}")
    stars = c2.multiselect("Stars", sorted(h["stars"].dropna().unique()), key=f"hub_stars_{city}")
    q = c3.text_input("Search hotel", key=f"hub_q_{city}")
    v = h
    if stars:
        v = v[v["stars"].isin(stars)]
    if q:
        v = v[v["hotel"].astype(str).str.contains(q, case=False, na=False)]
    order = {"Price": ("avg_price", True), "Rating": ("rate", False), "Best value": ("value_score", False),
             "Closest to centre / landmark": ("km", True)}[sort]
    v = v.sort_values(order[0], ascending=order[1])
    cols_show = ["hotel", "stars", "location", "rate", "avg_price", "min_price", "best_company", "Book"]
    st.dataframe(v[cols_show].head(150), hide_index=True, use_container_width=True, column_config={
        "hotel": "Hotel", "stars": "★", "location": "Area", "rate": "Rating",
        "avg_price": st.column_config.NumberColumn("Avg $/night", format="$%.0f"),
        "min_price": st.column_config.NumberColumn("Lowest $", format="$%.0f"),
        "best_company": "Cheapest on", "Book": st.column_config.LinkColumn("Book", display_text="Book now ↗")})
    st.caption(f"Showing {min(len(v), 150)} of {len(v):,} hotels.")
    return h


def render_best_days_block(city: str, df_all: pd.DataFrame):
    st.markdown("### 📅 Cheapest arrival & booking days")
    archived = ds.archived_stats(city)
    fair = ins.fair_arrival_index(df_all)
    raw = ins.merge_archived_days(ins.best_arrival_days_raw(df_all), archived)
    if not fair.empty:
        best = fair.loc[fair["price_index"].idxmin()]
        st.success(f"Like-for-like, the cheapest arrival day in **{city}** is **{best['day']}** "
                   f"(index {best['price_index']:.0f}; 100 = a hotel's usual price).")
        wk = fair[fair["day"].astype(str).isin(ins.WEEKEND_DAYS)]
        if len(wk) >= 2:
            cw, dw = wk.loc[wk["price_index"].idxmin()], wk.loc[wk["price_index"].idxmax()]
            gap = (dw["price_index"] - cw["price_index"]) / dw["price_index"] * 100 if dw["price_index"] else 0
            st.info(f"🗓️ **Inside your weekend (Thu–Sat):** arriving on **{cw['day']}** is about **{gap:.0f}% cheaper** than **{dw['day']}**.")
        st.bar_chart(fair.set_index("day")["price_index"])
        st.caption(f"Each price is compared with the same hotel's own average — {int(fair['hotels'].max()):,} hotels seen on 2+ weekdays.")
    elif not raw.empty:
        best = raw.loc[raw["avg_price"].idxmin()]
        st.info(f"Cheapest recorded arrival day: **{best['day']}** (avg ${best['avg_price']:,.0f}). Raw averages — they become "
                "like-for-like once the same hotels are captured on several days.")
        st.bar_chart(raw.set_index("day")["avg_price"])
    if not archived.empty:
        st.caption(f"Includes {int(archived['rows'].sum()):,} older prices kept as weekly statistics.")
    win = ins.lead_analysis(df_all)
    if win is None:
        st.info("🗓️ **Best booking day / window:** needs the same stay dates captured at different lead times "
                "(e.g. 25, 18, 11 and 4 days before). All prices so far were captured at one lead time, so TripTrend does not guess.")
    else:
        st.markdown("**Cheapest booking window**")
        st.bar_chart(win.set_index("window")["avg_price"])


def render_weather_events(city: str, weekend: dict | None, events: pd.DataFrame, weather: pd.DataFrame):
    st.markdown("### 🌦️ Weather & 🎟️ Events")
    # A live weather widget configured for this exact city (Admin -> Affiliate Widgets, Category "Weather",
    # City = this city) takes priority over the stored-data forecast below. Each city needs its own widget
    # (e.g. weatherwidget.io's embed code is generated per city), so this follows the city filter that
    # already exists for all other widgets rather than trying to template one generic snippet.
    from triptrend_new_features_v2 import render_targeted_widgets
    has_weather_widget = render_targeted_widgets("Plan Your Trip", city, limit=1, category="Weather", ignore_pages=True, title="")
    if not has_weather_widget:
        ww = weekend_weather(city, weekend, weather)
        if ww:
            cols = st.columns(len(ww))
            for c, w in zip(cols, ww):
                c.metric(w["day"], f"{w['max']}° / {w['min']}°")
        else:
            st.caption("No forecast stored for these dates yet.")
    render_targeted_widgets("Plan Your Trip", city, limit=1, category="Currency", ignore_pages=True, title="")
    if events is None or events.empty:
        st.caption("No events listed for this city yet.")
        return
    ev = events.copy()
    src = ev["Date"] if "Date" in ev.columns else ev.get("Event_Date", pd.Series("", index=ev.index))
    ev["_d"], ev["_weekly"] = ins.event_dates(src.astype(object))
    today = pd.Timestamp.now().normalize()
    ev = ev[ev["_d"].notna() & (ev["_d"] >= today)]          # never show past events
    if ev.empty:
        st.caption("No upcoming events listed for this city.")
        return
    ev["When"] = ev.apply(lambda r: ("Every " + r["_d"].day_name()) if r["_weekly"] else f"{r['_d']:%a %d %b}", axis=1)
    cols = [c for c in ["Event_Name", "When", "Time", "Cost", "City_or_Venue"] if c in ev.columns]
    if weekend:
        mask = (ev["_d"] >= pd.Timestamp(weekend["thu"])) & (ev["_d"] <= pd.Timestamp(weekend["sat"]))
        if mask.any():
            st.markdown(f"**On {weekend['label']}**")
            st.dataframe(ev[mask].sort_values("_d")[cols].head(15), hide_index=True, use_container_width=True)
    st.markdown("**Coming up**")
    st.dataframe(ev.sort_values("_d")[cols].head(15), hide_index=True, use_container_width=True)


# ---------------- Partner with us ----------------
def render_collab_page(config: dict, settings: dict, city_options):
    monthly, quarterly = plan_prices(settings)
    st.markdown("""<div class='tt-hero'><h1>🤝 تعاون معنا · Partner with TripTrend</h1>
<p>أضف شركتك مجانًا، أو أعلن، أو اطلب صفحة خاصة بك — ونكبّر البيزنس مع بعض.<br>Add your business for free, advertise, or build a page of your own.</p></div>""",
                unsafe_allow_html=True)
    cards = [("🗂️ أضف شركتك مجانًا", "Free directory listing with your own link — companies, guides, drivers, bloggers, affiliate pages.", "🗂️ Travel Partners Directory"),
             (f"📢 أعلن (${monthly}/شهر · ${quarterly}/3 شهور)", "Banner + campaign cards on the pages travellers use to choose their weekend.", "💼 Advertise"),
             ("✈️ صفحتك الخاصة", "Your own TripTrend page: profile, offers and links — shareable as ?partner=your-name.", None),
             ("💡 فكرة أو اقتراح", "Co-branded city guides, weekend packages, price-widgets for your website, data reports for hotels…", None)]
    cols = st.columns(2)
    for i, (title, body, target) in enumerate(cards):
        with cols[i % 2].container(border=True):
            st.markdown(f"**{title}**")
            st.caption(body)
            if target and st.button("Open", key=f"collab_card_{i}"):
                st.session_state["pending_page"] = target
                st.rerun()
    st.markdown("---")
    st.subheader("Tell us what you have in mind")
    with st.form("collab_form", clear_on_submit=True):
        a, b = st.columns(2)
        name = a.text_input("Name / business *")
        btype = b.selectbox("You are", ["Travel company", "Hotel / apartment", "Tour guide", "Driver / transport",
                                        "Blogger / creator", "Affiliate page owner", "Travel agency", "Other"])
        city = a.selectbox("City (optional)", ["All"] + list(city_options))
        contact = b.text_input("WhatsApp / email *")
        interests = st.multiselect("I'm interested in", ["Free directory listing", "Advertising", "My own page",
                                                         "A website like this for my business", "Affiliate / revenue share",
                                                         "Data & reports", "Other idea"])
        msg = st.text_area("Your idea or message", max_chars=1200)
        ok = st.form_submit_button("Send", type="primary")
    if ok:
        if not name.strip() or not contact.strip():
            st.error("Name and contact are required.")
        else:
            try:
                append_rows("Collaboration_Requests", [[f"COL-{uuid.uuid4().hex[:8]}", datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                             name.strip(), btype, city, contact.strip(), ", ".join(interests), msg.strip(), "Pending Review", ""]],
                            headers=COLLAB_HEADERS)
                st.success("Received — we will contact you. شكرًا!")
            except Exception as exc:
                st.error(f"Could not save the request: {exc}")
    phone, email = str(settings.get("cooperation_phone", "")).strip(), str(settings.get("cooperation_email", "")).strip()
    digits = "".join(ch for ch in phone if ch.isdigit())
    if digits or email:
        st.caption("Or contact us directly (the phone number is WhatsApp only — no calls):")
        c1, c2 = st.columns(2)
        if digits:
            c1.link_button("WhatsApp only", f"https://wa.me/{digits}")
        if email:
            c2.link_button("Email", f"mailto:{email}")
    render_share(f"{site_url(settings)}/?collab=1", "🔗 Share this page", "Partner with TripTrend")


# ---------------- admin: preview + data ----------------
def trigger_snapshot_workflow() -> tuple[bool, str]:
    """Optional: start the GitHub Action from the admin panel (needs GITHUB_TOKEN + GITHUB_REPO secrets)."""
    def sec(name):
        try:
            v = str(st.secrets.get(name, "")).strip()
        except Exception:
            v = ""
        return v or os.getenv(name, "").strip()
    token, repo, branch = sec("GITHUB_TOKEN"), sec("GITHUB_REPO"), sec("GITHUB_BRANCH") or "main"
    if not token or not repo:
        return False, "Add GITHUB_TOKEN and GITHUB_REPO (owner/repo) to Streamlit secrets to enable this button."
    req = urllib.request.Request(f"https://api.github.com/repos/{repo}/actions/workflows/daily_snapshot.yml/dispatches",
                                 data=json.dumps({"ref": branch}).encode(), method="POST",
                                 headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
                                          "X-GitHub-Api-Version": "2022-11-28"})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return r.status in (200, 204), f"GitHub answered {r.status}. The build takes ~1 minute, then the app redeploys."
    except Exception as exc:
        return False, f"GitHub request failed: {exc}"


def render_admin_data_tab(settings, read_price_rows):
    st.subheader("🗄️ Step 2 — Publish the prices to the site")
    st.caption("Step 1 (above, 'Daily import') saves your Excel into Google Sheets. Visitors do NOT read the Sheet — they read fast files built from it. "
               "Run this step after every import. / الخطوة 1 بترفع الإكسيل للشيت، والخطوة 2 بتحوّله لملفات سريعة للزوار.")
    m = ds.snapshot_manifest()
    if not m:
        st.warning("No snapshot in ./data yet — the app is reading Price_History from Google Sheets (slow). Build one below.")
    else:
        c1, c2, c3, c4 = st.columns(4)
        c1.metric("Cities", len(m["cities"]))
        c2.metric("Detail rows", f"{sum(v['rows'] for v in m['cities'].values()):,}")
        c3.metric("Size", f"{sum(v['bytes'] for v in m['cities'].values()) / 1e6:.2f} MB")
        c4.metric("Archived weekly stats", f"{m.get('archived_stat_rows', 0):,}")
        st.caption(f"Built {m['built_at']} · detailed rows kept from {m['detail_from']} (older rows are summarised, never lost) · "
                   f"{m.get('dropped_bad_dates', 0)} rows with impossible dates were skipped.")
        st.dataframe(pd.DataFrame(m["cities"]).T.reset_index().rename(columns={"index": "city"}), hide_index=True, use_container_width=True)
    a, b = st.columns(2)
    if a.button("▶️ Run the GitHub build now (permanent)", key="gh_build"):
        ok, msg = trigger_snapshot_workflow()
        (st.success if ok else st.warning)(msg)
    if b.button("⚡ Rebuild here now (until next deploy)", key="local_build"):
        try:
            man = ds.build_snapshot(read_price_rows(), keep_days=int(settings.get("snapshot_keep_days", ds.KEEP_DAYS_DEFAULT)))
            st.cache_data.clear()
            st.success(f"Built {len(man['cities'])} cities. The change is live now; the GitHub build makes it permanent.")
        except Exception as exc:
            st.error(f"Build failed: {exc}")
    if m:
        import io
        import zipfile
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            for f in sorted(ds.DATA_DIR.glob("*")):
                z.write(f, f.name)
        st.download_button("⬇️ Download the data files (zip)", buf.getvalue(), file_name="triptrend_data.zip", key="dl_snapshot",
                           help="No GitHub secrets needed: unzip and upload these files into the 'data' folder of your repository.")
    st.info("**Old data:** detailed rows older than the window become weekly statistics (arrival-day charts keep using them). "
            "After a build shows the archive count, you can delete those old rows from the Price_History sheet to free space — "
            "the statistics are already stored in the repository.")

    st.markdown("---")
    st.subheader("🩺 Step 3 — Check for impossible dates already in the sheet")
    st.caption("Looks for Booking_Date/Arrival_Date values that make no sense next to that row's own Import_Date — "
               "for example a date typed as '08/22/01' that gets misread as the year 2001 instead of 2026. Such a row's "
               "price is kept, but its date is cleared so it cannot distort 'cheapest day' charts. "
               "/ بيدوّر على تواريخ غلط في الشيت، ويمسح التاريخ بس، ويسيب السعر.")
    if st.button("🔍 Scan Price_History for impossible dates", key="date_health_scan"):
        st.session_state["date_health_rows"] = read_price_rows()
        st.session_state["date_health"] = ds.price_date_health(st.session_state["date_health_rows"])
    health = st.session_state.get("date_health")
    if health:
        if health["bad_rows"] == 0:
            st.success(f"No impossible dates found in {health['total_rows']:,} rows. ✅")
        else:
            st.warning(f"{health['bad_rows']:,} of {health['total_rows']:,} rows have an impossible date.")
            if not health["by_city"].empty:
                st.caption("By city and source file — this tells you which daily import to double-check:")
                st.dataframe(health["by_city"], hide_index=True, use_container_width=True)
            st.caption("A sample of the affected rows:")
            st.dataframe(health["sample"], hide_index=True, use_container_width=True)
            ok = st.checkbox("I made a copy of the Google Sheet first", key="date_health_backup")
            if st.button(f"🧹 Clear the date on these {health['bad_rows']:,} row(s) (prices are kept)", disabled=not ok, key="date_health_clear"):
                fixed_rows = ds.clear_price_date_health(st.session_state["date_health_rows"], health)
                replace_tab("Price_History", fixed_rows)
                st.session_state.pop("date_health", None)
                st.session_state.pop("date_health_rows", None)
                st.success("Done. Rebuild the snapshot above so the site stops using the old dates.")
                st.rerun()


def render_admin_preview(config, settings, city_options, render_widgets, widgets_df):
    st.subheader("👀 Preview & tools")
    base = site_url(settings)
    links = [("Home", f"{base}/"), ("Directory (free)", f"{base}/?directory=1"), ("Partner with us", f"{base}/?collab=1"),
             ("Student Hub", f"{base}/?student=1"), ("Student Community", f"{base}/?student=community"),
             ("Advertise", f"{base}/?ads=1")] + [(c, f"{base}/?city={c.replace(' ', '%20')}") for c in city_options]
    st.markdown("**1) Share links**")
    st.dataframe(pd.DataFrame(links, columns=["Page", "Link"]), hide_index=True, use_container_width=True)

    st.markdown("**2) Tagged link builder** — so 'Traffic sources' can tell you where visitors come from")
    st.caption("Streamlit cannot see the website a visitor came from. Add a tag to every link you post (WhatsApp, Instagram, Facebook…); the tag is what appears in Traffic sources.")
    c1, c2, c3 = st.columns(3)
    page = c1.selectbox("Link to", [p for p, _ in links], key="tag_page")
    src = c2.text_input("Source (e.g. whatsapp, instagram, facebook, email)", value="whatsapp", key="tag_src")
    camp = c3.text_input("Campaign (optional)", value="", key="tag_camp")
    url = dict(links)[page]
    from urllib.parse import quote_plus
    sep = "&" if "?" in url else "?"
    st.code(f"{url}{sep}utm_source={quote_plus(src.strip() or 'direct')}" + (f"&utm_campaign={quote_plus(camp.strip())}" if camp.strip() else ""), language=None)

    st.markdown("**3) Top banner** (what visitors see right now)")
    render_split_banner(settings, "preview")

    st.markdown("**4) Widget status**")
    st.caption("✅ visible = shown to visitors. Hidden = not shown, with the reason (for example the End_Date has passed). "
               "To fix: Content & Partners → Affiliate widgets → 'Extend'. / الويدجت المخفي مش بيظهر للزوار — السبب مكتوب جنبه.")
    status = ins.widget_status(widgets_df)
    st.dataframe(status[["Partner_Name", "Category", "City", "Pages", "visible", "reason"]] if not status.empty else status,
                 hide_index=True, use_container_width=True)

    st.markdown("**5) Preview a page's widgets**")
    c1, c2 = st.columns(2)
    page_w = c1.selectbox("Page", ["Plan Your Trip", "Best Dates", "Hotel of the Day", "Deal Radar"], key="prev_page")
    city = c2.selectbox("City", [""] + list(city_options), key="prev_city")
    st.caption("Flights block (embedded under the weekend picker):")
    if not render_widgets(page_w, city, limit=2, category="Flights", ignore_pages=True):
        st.warning("No flights widget is visible. Check the status table above.")
    st.caption("Featured partners block (under the hotels):")
    render_widgets(page_w, city, limit=6, exclude_category="Flights")
