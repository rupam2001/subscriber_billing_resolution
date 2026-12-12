"""Shared Spark helpers: one SparkSession builder with Delta enabled, and lakehouse paths."""
from __future__ import annotations

import logging

from delta import configure_spark_with_delta_pip
from pyspark.sql import SparkSession

import config

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("spark_jobs")


def get_spark(app_name: str) -> SparkSession:
    builder = (
        SparkSession.builder.appName(app_name)
        .master("local[2]")  # 2 cores: the data is small and memory is shared with the whole stack
        .config("spark.driver.memory", config.SPARK_DRIVER_MEMORY)
        .config("spark.sql.extensions", "io.delta.sql.DeltaSparkSessionExtension")
        .config("spark.sql.catalog.spark_catalog", "org.apache.spark.sql.delta.catalog.DeltaCatalog")
        .config("spark.sql.shuffle.partitions", "4")
        .config("spark.sql.session.timeZone", "UTC")
        .config("spark.ui.showConsoleProgress", "false")
    )
    spark = configure_spark_with_delta_pip(builder).getOrCreate()
    spark.sparkContext.setLogLevel("WARN")
    return spark


def path(layer: str, table: str) -> str:
    """lakehouse/<layer>/<table>, e.g. path('silver', 'ledger')."""
    return f"{config.LAKEHOUSE_DIR}/{layer}/{table}"


def pg_connect():
    """Writer connection to the Postgres warehouse (pipelines only; the agent uses copilot_ro)."""
    import psycopg
    return psycopg.connect(host=config.PG_HOST, port=config.PG_INTERNAL_PORT, dbname=config.WAREHOUSE_DB,
                           user=config.WAREHOUSE_USER, password=config.WAREHOUSE_PASSWORD)


def delta_version(spark: SparkSession, p: str) -> int:
    from delta.tables import DeltaTable
    return int(DeltaTable.forPath(spark, p).history(1).collect()[0]["version"])
