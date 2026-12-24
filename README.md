# ShelfPrice

Compares book prices across online stores and keeps a history of changes. The stores are scraped daily, the files are processed with PySpark into Delta tables, and a Streamlit dashboard shows them.

Needs Python 3.11 or newer. No packages to install.

```
python -m scraper.run --limit 3                 # quick check
python -m scraper.run                           # every book in config/books.csv
python -m scraper.run --stores bookswagon       # one store
```

## Output (in `data/`)

| Path | Contents |
|---|---|
| `changes/date=D/country=C/<store>.jsonl` | Only records whose price, list price, stock, delivery, condition or binding changed, including a book being delisted. No file if nothing changed |
| `runs/date=D/<store>.json` | Which books were checked and the outcome, so an unchanged price can be told from a gap |
| `state/<store>.json` | Last known offer per book |
| `latest_prices.json` | Offers per book, best first. Offers not confirmed for 7 days are left out |

To rebuild daily history: a price holds from its change record onward, for each day the book shows `ok` in `runs/`.

## Books and stores

`config/books.csv` holds 50 books from Amazon.in's Books bestseller list (taken 2026-12-23). It is a fixed list and does not follow the rankings. Stores are in `config/sources.json`.

Several stores' terms forbid scraping; see `docs/feasibility.md` on the `develop` branch. Keep the delays generous.

## Lakehouse (Phase 2)

PySpark turns the collected files into Delta tables under `data/lake/`. It needs Docker Desktop.

```
docker compose build            # once
docker compose run --rm spark   # rebuild the raw, clean and marts tables
```

| Layer | Tables |
|---|---|
| `raw` (`ingest`) | `observations` (change records), `checks` (what was looked at each day) |
| `clean` (`clean`) | `observations` (validated), `rejected` (with reason), `daily_prices` (unchanged days filled in) |
| `marts` (`model`) | `fact_price_daily`, `dim_book`, `dim_store`, `dim_country` |

The jobs read `data/`.

## Airflow (Phase 3)

The `daily_prices` DAG scrapes every enabled store from the laptop, then runs `ingest`, `clean` and `model`. It runs at 04:00 UTC (09:30 India).

1. `docker compose up -d --build airflow`
2. Open http://localhost:8080. The user is `admin`; get the password with
   `docker compose exec airflow cat /opt/airflow/simple_auth_manager_passwords.json.generated`
3. Switch the `daily_prices` DAG on.

If the laptop was off at run time, the DAG runs once when Airflow starts again. Days it never ran stay as gaps, because past prices cannot be fetched.

`docker compose stop` frees the memory.

The `new_books` DAG looks every 5 minutes for books a store has not been asked about, checks only those and rebuilds the tables. Switch it on alongside `daily_prices`.

## Dashboard (Phase 4)

The **Prices** tab searches books and shows every store's offer, and can add a book by ISBN-13 to `config/books.csv`; the `new_books` DAG prices it within about 10 minutes. The **Analytics** tab shows the biggest gaps between stores and each book's price history.

```
docker compose up -d --build dashboard
```

Then open http://localhost:8501.
