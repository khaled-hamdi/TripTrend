"""TripTrend V5 UI blocks: weekend-first home, split banner, City Hub sections, Flights page,
'Partner with us' page and the admin preview/data tools."""
from __future__ import annotations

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
from google_sheets_adapter import append_rows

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
div[data-testid="stMetric"]{background:#f6f9fb;border-radius:12px;padding:10px 14px}
@media (prefers-color-scheme: dark){div[data-testid="stMetric"]{background:#1a2430}.tt-ad-cta{color:#ffe9b0;background:#3a2d00}.tt-ad-live{background:#10263a;color:#cfe6fb;border-color:#24496b}}
</style>""", unsafe_allow_html=True)


# ---------------- banner (two halves) ----------------
def _banner_offers(limit: int = 2) -> list[dict]:
    try:
        from campaign_features_v2 import _active_offers
        offers = _active_offers()
    except Exception:
        return []
    if offers is None or offers.empty:
        return []
    o = offers.copy()
    if "Featured" in o.columns:
        o = o.assign(_f=o["Featured"].astype(str).str.lower().isin(["true", "1", "yes"])).sort_values("_f", ascending=False)
    rows = o.head(8).to_dict("records")
    random.Random(st.session_state.get("visitor_session_id", "x")).shuffle(rows)
    out = []
    for r in rows:
        link = safe_url(r.get("Link_URL"))
        title = str(r.get("Offer_Title") or r.get("Title") or "").strip()
        if title and link:
            out.append({"title": title, "advertiser": str(r.get("Advertiser_Name") or ""), "link": link,
                        "desc": str(r.get("Short_Description") or r.get("Description") or "")[:110],
                        "city": str(r.get("City") or "")})
        if len(out) >= limit:
            break
    return out


def render_split_banner(settings, page: str = ""):
    """Wide banner split in two. Each half = a paid campaign when one is live, otherwise the 'Your ad here' call."""
    monthly, quarterly = plan_prices(settings)
    offers = _banner_offers(2)
    cols = st.columns(2)
    for i, col in enumerate(cols):
        with col:
            if i < len(offers):
                o = offers[i]
                st.markdown(f"<div class='tt-ad tt-ad-live'><small>📣 {esc(tx('sponsored'))}"
                            f"{' · ' + esc(o['advertiser']) if o['advertiser'] else ''}</small><br><b>{esc(o['title'])}</b>"
                            f"<br><small>{esc(o['desc'])}</small></div>", unsafe_allow_html=True)
                st.link_button("Open ↗", o["link"], use_container_width=True)
            else:
                st.markdown(f"<div class='tt-ad tt-ad-cta'><small>📢 {esc(tx('your_ad'))}</small><br>"
                            f"<b>${esc(monthly)} / {esc(tx('per_month'))} · ${esc(quarterly)} / {esc(tx('three_months'))}</b>"
                            f"<br><small>أضف إعلانك هنا — مسافرين بيقارنوا أسعار الفنادق</small></div>", unsafe_allow_html=True)
                if st.button(f"📢 {tx('add_ad')}", key=f"banner_cta_{i}_{page}", use_container_width=True):
                    st.session_state["pending_page"] = "💼 Advertise"
                    st.rerun()


# ---------------- home hero ----------------
def render_home_hero(city_options, settings, emoji_for=lambda c: "📍"):
    weekends = ins.upcoming_weekends(1)
    summaries = ds.city_summaries()
    st.markdown(f"""<div class='tt-hero'><h1>{esc(tx('hero_title'))}</h1><p>{esc(tx('hero_sub'))}</p>
<span class='tt-chip'>📅 {esc(weekends[0]['label'])}</span><span class='tt-chip'>🏨 Hotels</span>
<span class='tt-chip'>✈️ Flights</span><span class='tt-chip'>🌦️ Weather</span><span class='tt-chip'>🎟️ Events</span></div>""",
                unsafe_allow_html=True)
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


def render_share_box(city: str, settings):
    base = site_url(settings)
    st.caption("🔗 رابط المدينة للمشاركة / Share this destination")
    st.code(f"{base}/?city={city.replace(' ', '%20')}", language=None)


# ---------------- City Hub sections ----------------
def render_freshness(df: pd.DataFrame):
    f = ins.data_freshness(df)
    if f["last_import"]:
        msg = f"🕒 Prices captured on **{f['last_import']:%d %b %Y}**" + (f" ({f['days_old']} days ago)" if f["days_old"] else "")
        (st.warning if (f["days_old"] or 0) > 14 else st.caption)(msg + ". Prices are snapshots, not live quotes.")


def render_weekend_picker(city: str, df: pd.DataFrame):
    weekends = ins.data_weekends(df, 8)
    if not weekends:
        return None
    labels = ["All weekends"] + [f"{w['label']}  ({w['rows']:,} prices)" for w in weekends]
    pick = st.selectbox("📅 Weekend", labels, index=1 if len(labels) > 1 else 0, key=f"weekend_pick_{city}")
    return None if pick == labels[0] else weekends[labels.index(pick) - 1]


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
    h["Book"] = [ins.affiliate_url(c, n, city, nets) for c, n in zip(h["best_company"], h["hotel"])]
    top = h[h["rate"].fillna(0) > 0].sort_values("value_score", ascending=False).head(3)
    st.markdown("#### 🏆 Best value for this weekend")
    cols = st.columns(max(1, len(top)))
    for col, (_, r) in zip(cols, top.iterrows()):
        with col.container(border=True):
            st.markdown(f"**{esc(r['hotel'])}**")
            st.caption(f"{'★' * int(r['stars']) if pd.notna(r['stars']) else ''} · {esc(r['location'])}")
            st.metric("Avg / night", f"${r['avg_price']:,.0f}", help=f"Rating {r['rate']}")
            if r["Book"]:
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
    ww = weekend_weather(city, weekend, weather)
    st.markdown("### 🌦️ Weather & 🎟️ Events this weekend")
    if ww:
        cols = st.columns(len(ww))
        for c, w in zip(cols, ww):
            c.metric(w["day"], f"{w['max']}° / {w['min']}°")
    else:
        st.caption("No forecast stored for these dates yet.")
    if events is None or events.empty:
        st.caption("No events listed for this city yet.")
        return
    ev = events.copy()
    ev["_d"] = ins._dates(ev.get("Date", ev.get("Event_Date")).astype(object))   # handles Sheets serial numbers
    if weekend:
        mask = (ev["_d"] >= pd.Timestamp(weekend["thu"])) & (ev["_d"] <= pd.Timestamp(weekend["sat"]))
        this = ev[mask]
    else:
        this = ev.iloc[0:0]
    cols = [c for c in ["Event_Name", "Date", "Time", "Cost", "City_or_Venue"] if c in ev.columns]
    if not this.empty:
        st.markdown("**On this weekend**")
        st.dataframe(this[cols].head(15), hide_index=True, use_container_width=True)
    upcoming = ev[ev["_d"] >= pd.Timestamp.now().normalize()] if ev["_d"].notna().any() else ev
    st.markdown("**Upcoming events**")
    st.dataframe(upcoming.sort_values("_d")[cols].head(15) if not upcoming.empty else ev[cols].head(15),
                 hide_index=True, use_container_width=True)


# ---------------- Flights page ----------------
def render_flights_page(city_options, render_widgets):
    st.title("✈️ Flights")
    st.write("طيران + فنادق في رحلة واحدة. بحث مباشر من شركائنا — الأسعار والتوافر عندهم.")
    if not render_widgets("Flights", "", limit=3, category="Flights", ignore_pages=True):
        st.info("No flight widget is active. Admin → Preview shows why (e.g. an expired widget).")
    st.markdown("#### Flying to…")
    city = st.selectbox("Destination", ["—"] + list(city_options), key="flights_city")
    if city != "—":
        st.session_state["hub_city"] = city
        if st.button(f"🏨 See {city} weekend hotels", key="flights_to_hub"):
            st.session_state["pending_page"] = "🧳 Plan Your Trip"
            st.session_state["planner_city"] = city
            st.query_params["city"] = city
            st.rerun()
    render_widgets("Flights", city if city != "—" else "", limit=4, exclude_category="Flights")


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
        st.caption("Or contact us directly:")
        c1, c2 = st.columns(2)
        if digits:
            c1.link_button("WhatsApp", f"https://wa.me/{digits}")
        if email:
            c2.link_button("Email", f"mailto:{email}")
    st.code(f"{site_url(settings)}/?collab=1", language=None)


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
    st.subheader("🗄️ Data snapshot")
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
    st.info("**Old data:** detailed rows older than the window become weekly statistics (arrival-day charts keep using them). "
            "After a build shows the archive count, you can delete those old rows from the Price_History sheet to free space — "
            "the statistics are already stored in the repository.")


def render_admin_preview(config, settings, city_options, render_widgets, widgets_df):
    st.subheader("👀 Preview & diagnostics")
    st.markdown("**Share links**")
    base = site_url(settings)
    links = [("Home", f"{base}/"), ("Directory (free)", f"{base}/?directory=1"), ("Partner with us", f"{base}/?collab=1"),
             ("Flights", f"{base}/?flights=1"), ("Student Hub", f"{base}/?student=1"), ("Student Community", f"{base}/?student=community"), ("Advertise", f"{base}/?ads=1")] + [(c, f"{base}/?city={c.replace(' ', '%20')}") for c in city_options]
    st.dataframe(pd.DataFrame(links, columns=["Page", "Link"]), hide_index=True, use_container_width=True)
    st.markdown("**Banner**")
    render_split_banner(settings, "preview")
    st.markdown("**Why is a widget (not) showing?**")
    status = ins.widget_status(widgets_df)
    st.dataframe(status[["Partner_Name", "Category", "City", "Pages", "visible", "reason"]] if not status.empty else status,
                 hide_index=True, use_container_width=True)
    c1, c2 = st.columns(2)
    page = c1.selectbox("Page", ["Plan Your Trip", "Flights", "Best Dates", "Hotel of the Day", "Deal Radar"], key="prev_page")
    city = c2.selectbox("City", [""] + list(city_options), key="prev_city")
    st.markdown(f"**Widgets that visitors would see on '{page}'" + (f" · {city}" if city else "") + "**")
    render_widgets(page, city, limit=6)
