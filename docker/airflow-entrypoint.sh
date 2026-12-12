#!/usr/bin/env bash
# Start Airflow: migrate the metadata DB, create the admin user, run scheduler + webserver.
set -euo pipefail
airflow db migrate
airflow users create --role Admin --username "${AIRFLOW_USER:-admin}" --password "${AIRFLOW_PASSWORD:-admin}" \
  --firstname Admin --lastname User --email admin@example.com >/dev/null 2>&1 || true
# One heavy task (Spark JVM or embedding model) at a time: dag_02 and dag_03 start together.
airflow pools set heavy 1 "one Spark job or model at a time" >/dev/null
airflow scheduler &
exec airflow webserver
