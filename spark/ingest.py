"""Ingest: load the collected files into the raw layer as they are, plus where each row came from."""
from pyspark.sql import functions as F

from .utils import (CHECK_SCHEMA, DATE_IN_PATH, OBSERVATION_SCHEMA, RAW,
                    data_root, write_table)


def observations(spark):
    """One row per change record."""
    return (spark.read.schema(OBSERVATION_SCHEMA)
            .option("recursiveFileLookup", "true").option("pathGlobFilter", "*.jsonl")
            .json(f"{data_root()}/changes")
            .withColumn("source_file", F.input_file_name())
            .withColumn("observed_date",
                        F.to_date(F.regexp_extract("source_file", DATE_IN_PATH, 1))))


def checks(spark):
    """One row per book, store and day it was looked at."""
    return (spark.read.option("recursiveFileLookup", "true")
            .option("pathGlobFilter", "*.json")
            .text(f"{data_root()}/runs", wholetext=True)
            .withColumn("source_file", F.input_file_name())
            .select(
                F.to_date(F.regexp_extract("source_file", DATE_IN_PATH, 1)).alias("check_date"),
                F.regexp_extract("source_file", r"([^/]+)\.json$", 1).alias("store"),
                F.explode(F.from_json("value", CHECK_SCHEMA)).alias("isbn13", "status"),
                "source_file"))


def run(spark):
    write_table(observations(spark), RAW, "observations")
    write_table(checks(spark), RAW, "checks")
