"""Schemas, settings and helpers shared by the jobs.

DATA_ROOT holds what the scraper wrote, LAKE_ROOT holds the tables. Moving to S3
later means pointing LAKE_ROOT at an s3a:// path and adding the S3 connector.

The tables sit in three layers:
  raw    the collected files as they are
  clean  validated, one row per key, unchanged days filled in
  marts  the star schema the dashboard reads
"""
import os
from pathlib import Path

from delta import configure_spark_with_delta_pip
from pyspark.sql import SparkSession
from pyspark.sql import types as T

PROJECT = Path(__file__).resolve().parent.parent
BOOKS_CSV = PROJECT / "config" / "books.csv"

RAW, CLEAN, MARTS = "raw", "clean", "marts"

# One change record, as the scraper writes it.
OBSERVATION_SCHEMA = T.StructType(
    [T.StructField(name, T.StringType()) for name in
     ("store", "country", "currency", "isbn13", "fetched_at", "status",
      "url", "title", "binding", "condition")]
    + [T.StructField(name, T.DoubleType()) for name in ("price", "mrp", "delivery_fee")]
    + [T.StructField(name, T.BooleanType()) for name in ("in_stock", "is_simulated")]
)
# A run file: {isbn13: status}.
CHECK_SCHEMA = T.MapType(T.StringType(), T.StringType())

KEY = ["store", "isbn13"]
DATE_IN_PATH = r"date=(\d{4}-\d{2}-\d{2})"
# What people type around the digits of an ISBN.
ISBN_NOISE = r"(?i)^\s*isbn(-?13)?\s*:?|[^0-9]"


def data_root():
    return os.environ.get("DATA_ROOT", str(PROJECT / "data"))


def lake_root():
    return os.environ.get("LAKE_ROOT", str(PROJECT / "data" / "lake"))


def table_path(layer, name):
    return f"{lake_root()}/{layer}/{name}"


def read_table(spark, layer, name):
    return spark.read.format("delta").load(table_path(layer, name))


def write_table(frame, layer, name):
    """Replace the whole table, so running a job twice never duplicates rows."""
    (frame.write.format("delta").mode("overwrite").option("overwriteSchema", "true")
     .save(table_path(layer, name)))


def build_session():
    builder = (
        SparkSession.builder.appName("ShelfPrice").master("local[2]")
        .config("spark.driver.memory", "2g")
        .config("spark.sql.shuffle.partitions", "4")
        .config("spark.sql.session.timeZone", "UTC")
        .config("spark.sql.extensions", "io.delta.sql.DeltaSparkSessionExtension")
        .config("spark.sql.catalog.spark_catalog",
                "org.apache.spark.sql.delta.catalog.DeltaCatalog")
    )
    return configure_spark_with_delta_pip(builder).getOrCreate()
