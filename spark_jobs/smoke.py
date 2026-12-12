"""Phase 1 smoke test: write and read back a tiny Delta table.  python -m spark_jobs.smoke"""
from spark_jobs.common import get_spark, log, path

if __name__ == "__main__":
    spark = get_spark("smoke")
    p = path("_smoke", "hello")
    spark.createDataFrame([(1, "delta works")], ["id", "msg"]).write.format("delta").mode("overwrite").save(p)
    n = spark.read.format("delta").load(p).count()
    log.info("smoke: wrote and read %d row(s) at %s", n, p)
    spark.stop()
