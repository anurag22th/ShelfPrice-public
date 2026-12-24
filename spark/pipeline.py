"""Run ingest, clean and model in one Spark session.

    python -m spark.pipeline                  # all steps
    python -m spark.pipeline clean            # one step
"""
import sys
from pathlib import Path

from . import clean, ingest, model
from .utils import CLEAN, MARTS, RAW, build_session, data_root, read_table


JOBS = {"ingest": ingest, "clean": clean, "model": model}
# step: (layer it writes, tables to count)
TABLES = {"ingest": (RAW, ("observations", "checks")),
          "clean": (CLEAN, ("daily_prices", "rejected")),
          "model": (MARTS, ("fact_price_daily", "dim_book"))}


def main():
    steps = sys.argv[1:] or list(JOBS)
    missing = [d for d in ("changes", "runs") if not (Path(data_root()) / d).is_dir()]
    if missing:
        raise SystemExit(f"nothing to load: run the scraper first (no {', '.join(missing)})")
    spark = build_session()
    for step in steps:
        JOBS[step].run(spark)
    print("\nrows per table")
    for step in steps:
        layer, names = TABLES[step]
        for name in names:
            print(f"  {layer}.{name:<18}{read_table(spark, layer, name).count():>8}")
    spark.stop()


if __name__ == "__main__":
    main()
