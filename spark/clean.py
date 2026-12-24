"""Clean: validated, one row per key, and unchanged days filled back in."""
from pyspark.sql import Window
from pyspark.sql import functions as F

from .utils import CLEAN, KEY, RAW, read_table, write_table


def split_valid(observations):
    """Return (good rows, rejected rows with the reason)."""
    reason = (
        F.when(F.col("observed_date").isNull() | F.col("store").isNull(), "missing date or store")
        .when(~F.coalesce(F.col("isbn13").rlike(r"^\d{13}$"), F.lit(False)), "bad isbn")
        .when(~F.coalesce(F.col("status").isin("ok", "not_found"), F.lit(False)), "bad status")
        .when((F.col("status") == "ok")
              & (F.col("price").isNull() | (F.col("price") <= 0)), "bad price")
    )
    marked = observations.withColumn("reject_reason", reason)
    good = marked.filter(F.col("reject_reason").isNull()).drop("reject_reason")
    return good, marked.filter(F.col("reject_reason").isNotNull())


def latest_per_day(observations):
    newest = Window.partitionBy(*KEY, "observed_date").orderBy(F.col("fetched_at").desc())
    return (observations.withColumn("n", F.row_number().over(newest))
            .filter("n = 1").drop("n")
            # A list price below the selling price is a reading error.
            .withColumn("mrp", F.when(F.col("mrp") >= F.col("price"), F.col("mrp"))))


def daily_prices(observations, checks):
    """A price holds from its change record onward, on each day the check was ok."""
    values = [c for c in observations.columns if c not in KEY + ["observed_date", "source_file"]]
    changes = observations.select(
        *KEY, F.col("observed_date").alias("date"),
        F.struct(*values).alias("seen"), F.lit(0).alias("is_check"))
    looked = checks.select(
        *KEY, F.col("check_date").alias("date"),
        F.lit(None).cast(changes.schema["seen"].dataType).alias("seen"),
        F.lit(1).alias("is_check"), F.col("status").alias("check_status"))
    so_far = (Window.partitionBy(*KEY).orderBy("date", "is_check")
              .rowsBetween(Window.unboundedPreceding, Window.currentRow))
    return (changes.withColumn("check_status", F.lit(None).cast("string"))
            .unionByName(looked)
            .withColumn("last", F.last("seen", ignorenulls=True).over(so_far))
            .filter((F.col("is_check") == 1) & (F.col("check_status") == "ok")
                    & (F.col("last.status") == "ok"))
            .select("date", *KEY, "last.*")
            .drop("status"))


def run(spark):
    good, rejected = split_valid(read_table(spark, RAW, "observations"))
    good = latest_per_day(good)
    write_table(good, CLEAN, "observations")
    write_table(rejected, CLEAN, "rejected")
    write_table(daily_prices(good, read_table(spark, RAW, "checks")),
                CLEAN, "daily_prices")
