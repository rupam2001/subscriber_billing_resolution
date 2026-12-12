"""Data-quality checks on silver. Results go to meta.dq_results; any failure exits non-zero (red task).

    python -m spark_jobs.dq
"""
import sys
import uuid

from spark_jobs.common import get_spark, log, path, pg_connect

if __name__ == "__main__":
    spark = get_spark("dq")
    for t in ("ledger", "tickets", "subscribers"):
        spark.read.format("delta").load(path("silver", t)).createOrReplaceTempView(t)
    q = lambda sql: spark.sql(sql).collect()[0][0]  # noqa: E731
    checks = [
        ("silver.ledger", "row_count_gt_0", 0 if q("select count(*) from ledger") > 0 else 1),
        ("silver.tickets", "row_count_gt_0", 0 if q("select count(*) from tickets") > 0 else 1),
        ("silver.ledger", "no_null_keys", q("select count(*) from ledger where txn_id is null or subscriber_id is null")),
        ("silver.tickets", "no_null_keys", q("select count(*) from tickets where ticket_id is null or subscriber_id is null")),
        ("silver.ledger", "no_negative_debits", q("select count(*) from ledger where txn_type like '%DEBIT' and amount < 0")),
        ("silver.ledger", "no_duplicate_txn_id", q("select count(*) - count(distinct txn_id) from ledger")),
        ("silver.tickets", "subscriber_exists",
         q("select count(*) from tickets t left anti join subscribers s on t.subscriber_id = s.subscriber_id")),
    ]
    run_id = uuid.uuid4().hex[:12]
    with pg_connect() as c:
        for table, check, failing in checks:
            c.execute("insert into meta.dq_results (run_id, table_name, check_name, passed, failing_rows) values (%s,%s,%s,%s,%s)",
                      (run_id, table, check, failing == 0, failing))
    failed = [f"{t}.{c} ({n})" for t, c, n in checks if n]
    log.info("dq run %s: %d checks, %d failed%s", run_id, len(checks), len(failed), (": " + ", ".join(failed)) if failed else "")
    spark.stop()
    sys.exit(1 if failed else 0)
