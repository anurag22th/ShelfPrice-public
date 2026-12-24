"""Model: build the marts, a small star schema for the website and dashboard."""
from pyspark.sql import Window
from pyspark.sql import functions as F

from .utils import BOOKS_CSV, CLEAN, ISBN_NOISE, MARTS, read_table, write_table


def fact_price_daily(daily):
    return daily.select(
        "date", "country", "store", "isbn13", "price", "mrp", "delivery_fee",
        (F.col("price") + F.coalesce("delivery_fee", F.lit(0.0))).alias("total_price"),
        F.col("delivery_fee").isNotNull().alias("delivery_known"),
        F.round((1 - F.col("price") / F.col("mrp")) * 100, 1).alias("discount_pct"),
        "in_stock", "condition", "is_simulated")


def dim_book(books, daily):
    newest = Window.partitionBy("isbn13").orderBy(F.col("date").desc(), "store")
    binding = (daily.filter(F.col("binding").isNotNull())
               .withColumn("n", F.row_number().over(newest))
               .filter("n = 1").select("isbn13", "binding"))
    return books.join(binding, "isbn13", "left")


def check_unique(fact):
    duplicates = fact.groupBy("date", "store", "isbn13").count().filter("count > 1").count()
    if duplicates:
        raise ValueError(f"{duplicates} duplicate date/store/isbn rows in fact_price_daily")


def run(spark):
    daily = read_table(spark, CLEAN, "daily_prices")
    fact = fact_price_daily(daily)
    check_unique(fact)
    write_table(fact, MARTS, "fact_price_daily")

    books = spark.read.option("header", "true").option("escape", '"').csv(
        str(BOOKS_CSV))
    # Same cleaning as the scraper, for ISBNs typed into the file with dashes.
    books = books.withColumn("isbn13", F.regexp_replace("isbn13", ISBN_NOISE, ""))
    write_table(dim_book(books, daily), MARTS, "dim_book")
    write_table(daily.select("store", "country").distinct(), MARTS, "dim_store")
    write_table(daily.select("country", "currency").distinct(), MARTS, "dim_country")
