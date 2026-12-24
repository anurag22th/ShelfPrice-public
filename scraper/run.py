"""Scrape every configured store and record the prices that changed.

    python -m scraper.run [--limit N] [--stores a,b] [--new]
"""
import argparse
import csv
import json
import re
import tempfile
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from .adapters import ADAPTERS
from .client import Blocked, PoliteClient

try:
    import fcntl  # not on Windows, where runs are started by hand
except ImportError:
    fcntl = None

NOTHING_TO_DO = 99  # Airflow marks the task as skipped

ROOT = Path(__file__).resolve().parent.parent


def clean_isbn(text):
    """Drop what people type or paste around the digits: "ISBN-13:", dashes, spaces."""
    text = re.sub(r"(?i)^\s*isbn(?:[- ]?13)?\s*:?", "", text)
    return re.sub(r"[\s\u00ad\u2010-\u2015\u2212-]", "", text)


def valid_isbn13(isbn):
    if len(isbn) != 13 or not isbn.isdigit():
        return False
    return sum(int(d) * (3 if i % 2 else 1) for i, d in enumerate(isbn)) % 10 == 0


def load_books(path):
    with open(path, newline="", encoding="utf-8") as handle:
        books = list(csv.DictReader(handle))
    for book in books:
        book["isbn13"] = clean_isbn(book["isbn13"])
        if not valid_isbn13(book["isbn13"]):
            raise ValueError(f"bad ISBN-13 in {path}: {book['isbn13']}")
    return books


def scrape_store(source, books, client):
    """One record per book. Once a store refuses, the rest are marked skipped."""
    adapter = ADAPTERS[source["adapter"]]
    blocked = None
    records = []
    for book in books:
        record = {
            "store": source["name"],
            "country": source["country"],
            "currency": source["currency"],
            "isbn13": book["isbn13"],
            "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "is_simulated": False,
        }
        if blocked:
            record.update(status="skipped", error=blocked)
        else:
            try:
                found = adapter(client, source["base_url"], book["isbn13"])
                record.update(found or {}, status="ok" if found else "not_found")
            except Blocked as error:
                blocked = str(error)
                record.update(status="blocked", error=blocked)
            except Exception as error:  # one bad page must not stop the run
                record.update(status="error", error=f"{type(error).__name__}: {error}")
        records.append(record)
        print(f"{source['name']:<14} {book['isbn13']} {record['status']}"
              f" {record.get('price', record.get('error', ''))}", flush=True)
    return records


# A new record is written only when one of these differs from the last one seen.
TRACKED = ("status", "price", "mrp", "in_stock", "delivery_fee", "condition", "binding")
STALE_AFTER_DAYS = 7


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1, sort_keys=True),
                    encoding="utf-8")


def save_results(out_dir, day, source, records):
    """Update the store's last known prices and log what changed. Returns the changes.

    Failed, blocked and skipped checks say nothing about the price, so they leave
    the last known value alone.
    """
    name = source["name"]
    state_path = out_dir / "state" / f"{name}.json"
    state = read_json(state_path)
    changes = []
    for record in records:
        if record["status"] not in ("ok", "not_found"):
            continue
        isbn = record["isbn13"]
        before = state.get(isbn)
        changed_at = before and before["changed_at"]
        if before is None:
            changed = record["status"] == "ok"  # never listed is not news
        else:
            changed = any(before.get(f) != record.get(f) for f in TRACKED)
        if changed:
            changes.append(record)
        state[isbn] = dict(record, last_checked=day,
                           changed_at=day if changed or not changed_at else changed_at)
    write_json(state_path, state)

    # Which books were checked today, so an unchanged price can be told from a gap.
    run_path = out_dir / "runs" / f"date={day}" / f"{name}.json"
    checked = read_json(run_path)
    checked.update({r["isbn13"]: r["status"] for r in records})
    write_json(run_path, checked)

    if changes:
        path = (out_dir / "changes" / f"date={day}" / f"country={source['country']}"
                / f"{name}.jsonl")
        path.parent.mkdir(parents=True, exist_ok=True)
        day_log = {}
        if path.exists():  # a second run on the same day must not lose the first
            for line in path.read_text(encoding="utf-8").splitlines():
                record = json.loads(line)
                day_log[record["isbn13"]] = record
        day_log.update({r["isbn13"]: r for r in changes})
        path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n"
                                for r in day_log.values()), encoding="utf-8")
    return changes


def build_latest(out_dir, day, books):
    """Last known offers for each listed book, cheapest first."""
    titles = {b["isbn13"]: b.get("title") for b in books}
    oldest = (date.fromisoformat(day) - timedelta(days=STALE_AFTER_DAYS)).isoformat()
    offers = {}
    for path in sorted((out_dir / "state").glob("*.json")):
        for isbn, record in read_json(path).items():
            if isbn in titles and record["status"] == "ok" and record["last_checked"] >= oldest:
                offers.setdefault((record["country"], isbn), []).append(record)
    result = []
    for (country, isbn), found in sorted(offers.items()):
        # In stock first, then confirmed-new copies, then price plus delivery.
        # Unknown delivery counts as 0.
        found.sort(key=lambda o: (o["in_stock"] is False, o.get("condition") != "new",
                                  o["price"] + (o["delivery_fee"] or 0)))
        result.append({"country": country, "isbn13": isbn,
                       "title": titles[isbn] or found[0]["title"], "offers": found})
    return {"date": day, "books": result}


def unchecked_books(out_dir, store, books):
    """Books this store has never been asked about, whatever the answer was."""
    checked = set()
    for path in out_dir.glob(f"runs/date=*/{store}.json"):
        checked.update(read_json(path))
    return [b for b in books if b["isbn13"] not in checked]


def lock(wait):
    """One scrape at a time, so no store gets two visitors. None if already taken."""
    handle = open(Path(tempfile.gettempdir()) / "book-scrape.lock", "w")
    if fcntl:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
        except BlockingIOError:
            handle.close()
            return None
    return handle  # held until the process ends


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, help="only the first N books")
    parser.add_argument("--stores", help="comma-separated store names")
    parser.add_argument("--where", choices=("github", "laptop"),
                        help="only the stores that run there")
    parser.add_argument("--new", action="store_true",
                        help="only books a store has not been asked about yet")
    parser.add_argument("--out", type=Path, default=ROOT / "data")
    args = parser.parse_args()

    sources = json.loads((ROOT / "config" / "sources.json").read_text(encoding="utf-8"))
    if args.stores:
        wanted = set(args.stores.split(","))
        unknown = wanted - {s["name"] for s in sources}
        if unknown:
            parser.error(f"unknown store(s): {', '.join(sorted(unknown))}")
        sources = [s for s in sources if s["name"] in wanted]
    else:
        sources = [s for s in sources if s.get("enabled", True)]
    if args.where:
        sources = [s for s in sources if s.get("runs_on", "github") == args.where]

    books = load_books(ROOT / "config" / "books.csv")[: args.limit]
    day = datetime.now(timezone.utc).date().isoformat()

    held = lock(wait=not args.new)
    if held is None:
        raise SystemExit(NOTHING_TO_DO)  # the run in progress comes first
    wanted_books = {s["name"]: unchecked_books(args.out, s["name"], books) if args.new else books
                    for s in sources}
    if args.new:
        sources = [s for s in sources if wanted_books[s["name"]]]
        if not sources:
            raise SystemExit(NOTHING_TO_DO)

    def run_one(source):
        client = PoliteClient(source["delay_seconds"], source["max_requests"])
        records = scrape_store(source, wanted_books[source["name"]], client)
        changes = save_results(args.out, day, source, records)
        return source["name"], records, len(changes)

    # Stores run side by side; each one is still visited one request at a time.
    with ThreadPoolExecutor(max_workers=len(sources) or 1) as pool:
        results = list(pool.map(run_one, sources))

    latest = build_latest(args.out, day, books)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "latest_prices.json").write_text(
        json.dumps(latest, ensure_ascii=False, indent=1), encoding="utf-8")

    print("\nstore          ok  not_found  error  blocked/skipped  changed")
    for name, records, changed in results:
        count = lambda *s: sum(r["status"] in s for r in records)
        print(f"{name:<14}{count('ok'):>3}{count('not_found'):>11}{count('error'):>7}"
              f"{count('blocked', 'skipped'):>17}{changed:>9}")
    # A new book that no store lists is an answer, not a failure.
    if not args.new and not any(r["status"] == "ok" for _, records, _ in results for r in records):
        raise SystemExit("no prices collected")


if __name__ == "__main__":
    main()
