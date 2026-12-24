"""The questions the dashboard asks of the marts tables. No Streamlit here."""
import csv
import json
import re

import pandas as pd

STALE_AFTER_DAYS = 7  # same rule as the scraper's latest_prices.json
NEW = "new"


def current_offers(fact):
    """Each store's last known price per book, if recent enough, best first.

    Order: in stock, then confirmed new, then price plus delivery (unknown
    delivery counts as 0).
    """
    fact = fact.assign(date=pd.to_datetime(fact["date"]))
    newest = fact.sort_values("date").groupby(["country", "store", "isbn13"]).tail(1)
    newest = newest[newest["date"] >= fact["date"].max() - pd.Timedelta(days=STALE_AFTER_DAYS)]
    ranked = newest.assign(out=newest["in_stock"].eq(False), not_new=newest["condition"].ne(NEW))
    ranked = ranked.sort_values(["country", "isbn13", "out", "not_new", "total_price", "store"])
    return ranked.drop(columns=["out", "not_new"]).reset_index(drop=True)


def best_per_book(offers):
    """One row per book: the best offer, and the spread between comparable offers.

    Only in-stock, confirmed-new offers are compared for the spread.
    """
    best = offers.groupby(["country", "isbn13"], sort=False).head(1).set_index(["country", "isbn13"])
    comparable = offers[offers["condition"].eq(NEW) & ~offers["in_stock"].eq(False)]
    spread = comparable.groupby(["country", "isbn13"])["total_price"].agg(["min", "max", "count"])
    best = best.join(spread)
    best["gap"] = (best["max"] - best["min"]).where(best["count"] > 1)
    best["stores"] = best["count"].fillna(0).astype(int)
    return best.drop(columns=["min", "max", "count"]).reset_index()


def clean_isbn(text):
    """Drop what people type or paste around the digits: "ISBN-13:", dashes, spaces."""
    text = re.sub(r"(?i)^\s*isbn(?:[- ]?13)?\s*:?", "", text)
    return re.sub(r"[\s\u00ad\u2010-\u2015\u2212-]", "", text)


def read_books(path):
    """The list the scraper works through: {isbn13: title}."""
    with open(path, newline="", encoding="utf-8") as handle:
        return {clean_isbn(row["isbn13"]): row["title"] for row in csv.DictReader(handle)}


def matches(query, isbn, title):
    """Every word typed must appear in the title or ISBN, in any order."""
    text = f"{title} {isbn}".lower()
    return all(word in text for word in query.lower().split())


def add_book(path, isbn, title):
    """Append a book to the list. Returns the cleaned ISBN, or raises ValueError."""
    isbn = clean_isbn(isbn)
    title = " ".join(title.split())
    if not (len(isbn) == 13 and isbn.isascii() and isbn.isdigit()
            and isbn.startswith(("978", "979"))
            and sum(int(d) * (3 if i % 2 else 1) for i, d in enumerate(isbn)) % 10 == 0):
        raise ValueError("That is not a valid ISBN-13. Check the number under the barcode.")
    if not title:
        raise ValueError("Enter the book's title.")
    if isbn in read_books(path):
        raise ValueError("That book is already on the list.")
    with open(path, "rb") as handle:
        ends_cleanly = handle.read().endswith(b"\n")
    with open(path, "a", newline="", encoding="utf-8") as handle:
        if not ends_cleanly:
            handle.write("\r\n")
        csv.writer(handle).writerow([isbn, title])
    return isbn


def answered(state_dir, isbn, country):
    """Whether any store in this country has answered about the book, found or not."""
    return any(json.loads(path.read_text(encoding="utf-8")).get(isbn, {}).get("country") == country
               for path in state_dir.glob("*.json"))
