"""Scrape the stores, then rebuild the lakehouse tables."""
from datetime import datetime, timedelta

from airflow.providers.standard.operators.bash import BashOperator
from airflow.sdk import DAG

# new_books rebuilds the same tables, so only one rebuild may run at a time.
LOCKED = "flock /tmp/book-pipeline.lock python -m spark.pipeline"

with DAG(
    dag_id="daily_prices",
    schedule="0 4 * * *",  # 09:30 in India
    start_date=datetime(2026, 12, 1),
    catchup=False,  # a missed day is run once; old prices cannot be scraped again
    max_active_runs=1,
    default_args={"retries": 2, "retry_delay": timedelta(minutes=10)},
) as dag:

    def step(task_id, command, **options):
        return BashOperator(task_id=task_id, bash_command=f"cd /app && {command}", **options)

    # Retrying this would request every page again, so it gets one retry.
    scrape = step("scrape_laptop_stores", "python -m scraper.run --where laptop", retries=1)
    ingest = step("ingest", f"{LOCKED} ingest", trigger_rule="all_done")
    clean = step("clean", f"{LOCKED} clean")
    model = step("model", f"{LOCKED} model")

    # If scraping fails, the tables are still rebuilt from whatever did arrive.
    scrape >> ingest >> clean >> model
