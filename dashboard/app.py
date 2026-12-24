"""Price comparison over the marts tables.

    docker compose up -d dashboard     # http://localhost:8501
"""
import os
import re
from pathlib import Path

import altair as alt
import pandas as pd
import streamlit as st
from deltalake import DeltaTable

from data import add_book, answered, best_per_book, current_offers, matches, read_books

PROJECT = Path(__file__).resolve().parent.parent
LAKE = os.environ.get("LAKE_ROOT", str(PROJECT / "data" / "lake"))
STATE = Path(os.environ.get("DATA_ROOT", PROJECT / "data")) / "state"
BOOKS = Path(os.environ.get("BOOKS_CSV", PROJECT / "config" / "books.csv"))
# A store keeps its colour whichever stores a book happens to have.
COLOURS = {"amazon": "#257de0", "atlantic": "#f47230", "bookchor": "#00b894",
           "bookswagon": "#f2a600", "flipkart": "#ee7fac", "sapnaonline": "#008a17",
          "barnesandnoble": "#257de0", "thriftbooks": "#f47230",
          "worldofbooks": "#257de0", "rarewaves": "#f47230", "books2door": "#00b894"}
COUNTRIES = {"IN": ("India", "₹", "%.0f"), "US": ("United States", "$", "%.2f"),
             "GB": ("United Kingdom", "£", "%.2f")}


NAMES = {"amazon": "Amazon", "atlantic": "Atlantic Books", "bookchor": "Bookchor",
         "bookswagon": "Bookswagon", "flipkart": "Flipkart", "sapnaonline": "SapnaOnline",
         "barnesandnoble": "Barnes & Noble", "thriftbooks": "ThriftBooks",
         "worldofbooks": "World of Books", "rarewaves": "Rarewaves", "books2door": "Books2Door"}


@st.cache_data(ttl=60)
def load(name):
    return DeltaTable(f"{LAKE}/marts/{name}").to_pandas()


def short(title, limit=70):
    """The part of a store title before its sales copy."""
    text = title.split("|")[0].split(":")[0].strip() or title
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


def plain(text):
    """Stop titles and dollar signs being read as Markdown or maths."""
    return re.sub(r"([\\`*_\[\]$#|<>])", r"\\\1", text)


def cash(value):
    return "–" if pd.isna(value) else money + decimals % value


st.set_page_config(page_title="ShelfPrice", page_icon="📚", layout="wide")
st.markdown("""<style>
.block-container {max-width: 1150px; padding-top: 2.5rem;}
[data-testid="stMetric"] {border: 1px solid rgba(128,128,128,.25); border-radius: 12px;
                          padding: 14px 18px;}
.stTabs [data-baseweb="tab"] p {font-size: 1.05rem; font-weight: 600;}
</style>""", unsafe_allow_html=True)

heading, picker = st.columns([3, 2], vertical_alignment="bottom")
heading.title("📚 ShelfPrice")
heading.caption("What each store last asked for the books on your list.")

try:
    fact = load("fact_price_daily")
except Exception as error:
    st.error(f"Could not read the price tables. Run the pipeline first. ({error})")
    st.stop()

# Simulated rows are never mixed with real prices.
fact = fact[~fact["is_simulated"].fillna(False).astype(bool)]
if fact.empty:
    st.warning("There are no prices yet.")
    st.stop()

countries = sorted(fact["country"].unique())
country = picker.radio("Country", countries, horizontal=True,
                       index=countries.index("IN") if "IN" in countries else 0,
                       format_func=lambda c: COUNTRIES.get(c, (c,))[0])
_, money, decimals = COUNTRIES.get(country, (country, "", "%.2f"))
everywhere = fact
fact = fact[fact["country"] == country]
stores = sorted(fact["store"].unique())
offers = current_offers(fact)
# The book list, not the marts tables, so a newly added book shows up at once.
titles = read_books(BOOKS)
offers = offers[offers["isbn13"].isin(titles)]
best = best_per_book(offers)
best["title"] = best["isbn13"].map(titles)

prices_tab, analytics_tab = st.tabs(["🔎 Prices", "📊 Analytics"])

with prices_tab:
    query = st.text_input("Search", placeholder="🔎 Search by title or ISBN",
                          label_visibility="collapsed")
    found = sorted((i for i, t in titles.items() if matches(query, i, t)), key=titles.get)
    if not found:
        st.info("No book on the list matches. You can add it below.")
    else:
        rows = pd.DataFrame({"isbn13": found, "title": [short(titles[i]) for i in found]}).merge(
            best[["isbn13", "store", "total_price"]], on="isbn13", how="left")
        rows["store"] = rows["store"].map(NAMES)
        st.caption(f"{len(found)} of {len(titles)} books. Click a row's left edge to see every store.")
        picked = st.dataframe(
            rows[["title", "total_price", "store", "isbn13"]],
            hide_index=True, use_container_width=True, height=280,
            on_select="rerun", selection_mode="single-row",
            column_config={
                "title": st.column_config.TextColumn("Book", width="large"),
                "total_price": st.column_config.NumberColumn("Best price", format=money + decimals),
                "store": "Best store",
                "isbn13": "ISBN"}).selection.rows
        isbn = found[picked[0]] if picked and picked[0] < len(found) else found[0]
        mine = offers[offers["isbn13"] == isbn]

        with st.container(border=True):
            st.subheader(plain(short(titles[isbn], 110)))
            st.caption(f"ISBN {isbn} · {plain(titles[isbn])}")
            if mine.empty and answered(STATE, isbn, country):
                others = sorted(COUNTRIES.get(c, (c,))[0]
                                for c in everywhere[everywhere["isbn13"] == isbn]["country"].unique()
                                if c != country)
                st.info(f"No store checked in {COUNTRIES.get(country, (country,))[0]} lists this ISBN."
                        + (f" It has prices in: {', '.join(others)}." if others else ""))
            elif mine.empty:
                st.info("No price yet. A new book is usually priced within about 10 minutes.")
            else:
                top = mine.iloc[0]
                summary = best[best["isbn13"] == isbn].iloc[0]
                one, two, three = st.columns(3)
                one.metric("Best price", cash(top["total_price"]))
                two.metric("Where", NAMES.get(top["store"], top["store"]))
                three.metric("Cheapest to dearest, new copies", cash(summary["gap"]))
                table = mine.assign(
                    store=mine["store"].map(NAMES).fillna(mine["store"]),
                    delivery=mine["delivery_fee"].map(lambda v: "Not stated" if pd.isna(v) else cash(v)),
                    listed=mine["mrp"].map(cash),
                    condition=mine["condition"].fillna("unverified").str.capitalize(),
                    stock=mine["in_stock"].map({True: "✅ In stock", False: "❌ Sold out"}))
                st.dataframe(
                    table[["store", "price", "delivery", "listed", "condition", "stock", "date"]],
                    hide_index=True, use_container_width=True,
                    column_config={
                        "store": "Store",
                        "price": st.column_config.NumberColumn("Price", format=money + decimals),
                        "delivery": "Delivery",
                        "listed": "List price",
                        "condition": "Condition", "stock": "Stock",
                        "date": st.column_config.DateColumn("Last checked", format="D MMM YYYY")})
                st.caption("Ranked by stock, then new copies, then price plus delivery where the "
                           "store states it (unknown counts as 0).")

    with st.expander("➕ Add a book"):
        with st.form("add", clear_on_submit=False):
            left, right = st.columns([1, 2])
            new_isbn = left.text_input("ISBN-13", placeholder="978-…")
            new_title = right.text_input("Title")
            if st.form_submit_button("Add to the list", type="primary"):
                try:
                    added = add_book(BOOKS, new_isbn, new_title)
                except ValueError as error:
                    st.error(str(error))
                else:
                    st.success(f"Added {added}. Prices usually appear within about 10 minutes.")

with analytics_tab:
    dates = pd.to_datetime(fact["date"])
    one, two, three, four = st.columns(4)
    one.metric("Books with a price", len(best))
    two.metric("Stores", offers["store"].nunique())
    three.metric("Days of history", dates.nunique())
    four.metric("Latest prices", f"{dates.max():%d %b %Y}")

    st.header("Biggest price gaps")
    st.caption("Dearest minus cheapest, across in-stock new copies.")
    gaps = best[best["gap"] > 0].nlargest(10, "gap")
    if gaps.empty:
        st.info("No book is priced differently at two stores yet.")
    else:
        gaps = gaps.assign(book=gaps["title"].map(lambda t: short(t, 45)),
                           label=gaps["gap"].map(cash), where=gaps["store"].map(NAMES))
        bars = alt.Chart(gaps).encode(
            x=alt.X("gap:Q", title=f"Gap ({money})"),
            y=alt.Y("book:N", sort="-x", title=None, axis=alt.Axis(labelLimit=320)))
        st.altair_chart(
            (bars.mark_bar(color="#257de0", cornerRadiusEnd=4, height=18).encode(
                tooltip=[alt.Tooltip("title:N", title="Book"),
                         alt.Tooltip("label:N", title="Gap"),
                         alt.Tooltip("where:N", title="Best store")])
             + bars.mark_text(align="left", dx=6, color="gray").encode(text="label:N")),
            use_container_width=True)

    st.header("Price history")
    if not best.empty:
        ordered = best.sort_values("title")["isbn13"]
        chosen = st.selectbox("Book", ordered, format_func=lambda i: short(titles[i], 90), key="history_book")
        history = fact[fact["isbn13"] == chosen].assign(date=lambda d: pd.to_datetime(d["date"]))
        history["store"] = history["store"].map(NAMES).fillna(history["store"])
        if history["date"].nunique() < 2:
            st.caption("Only one day so far. Lines appear once there are two.")
        st.altair_chart(
            alt.Chart(history).mark_line(strokeWidth=2, point=alt.OverlayMarkDef(size=80)).encode(
                x=alt.X("yearmonthdate(date):T", title=None, axis=alt.Axis(format="%d %b")),
                y=alt.Y("total_price:Q", title=f"Price ({money})", scale=alt.Scale(zero=False)),
                color=alt.Color("store:N", title="Store",
                                scale=alt.Scale(domain=[NAMES.get(n, n) for n in stores],
                                                range=[COLOURS.get(n, "#6a4ce2") for n in stores])),
                tooltip=[alt.Tooltip("date:T", title="Date"), alt.Tooltip("store:N", title="Store"),
                         alt.Tooltip("total_price:Q", title=f"Price ({money})", format=".2f")]),
            use_container_width=True)
        with st.expander("History as a table"):
            st.dataframe(history.pivot_table(index="date", columns="store", values="total_price"),
                         use_container_width=True)
