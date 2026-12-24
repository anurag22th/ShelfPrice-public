"""Price books added since the last run, without rescraping the rest."""
from datetime import datetime, timedelta

from airflow.providers.standard.operators.bash import BashOperator
from airflow.sdk import DAG

with DAG(
    dag_id="new_books",
    schedule="*/5 * * * *",
    start_date=datetime(2026, 12, 1),
    catchup=False,
    max_active_runs=1,
    default_args={"retries": 1, "retry_delay": timedelta(minutes=2)},
) as dag:
    # Ends as "skipped" when there is no new book, or the daily scrape is running.
    scrape = BashOperator(task_id="scrape_new_books",
                          bash_command="cd /app && python -m scraper.run --where laptop --new")
    rebuild = BashOperator(task_id="rebuild_tables",
                           bash_command="cd /app && flock /tmp/book-pipeline.lock python -m spark.pipeline")

    scrape >> rebuild
